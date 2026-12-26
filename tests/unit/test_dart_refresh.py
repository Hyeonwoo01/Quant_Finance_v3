"""정기보고서 목록과 과거 재무의 매일 갱신: 이어 훑기, 늦게 오는 값, 정정, 빠진 자료를 다 받은 것으로 적지 않기."""
import json
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlparse

import pandas as pd
import pytest

from collectors.opendart_history import SERIES_FIN_HIST, SERIES_REPORT_INDEX
from evaluation.experiment_registry import data_snapshot_id
from feature_store.change_features import load_first_filings
from feature_store.fundamental_features import load_fin_hist
from orchestration import dart_refresh as R
from orchestration.dart_history import SCAN_STATE, HistoryRun
from tests.unit.test_dart_history import acct, lrow
from tests.unit.test_opendart import client

UTC = timezone.utc
DAY0 = date(2026, 8, 20)                                             # 한꺼번에 훑은 목록의 끝
Q3 = (2026, "11014")


class Dart:
    """날마다 내용이 바뀌는 가짜 API. filings: 공시 목록, values: (회사, 연도, 보고서) → (접수번호, 매출)."""

    def __init__(self):
        self.filings, self.values, self.calls = [], {}, []
        self.lost_rows, self.broken = 0, set()                       # 목록에서 빠지는 행 수, 점검 페이지를 주는 기능

    def __call__(self, url, params, timeout, headers=None):
        name = urlparse(url).path.rsplit("/", 1)[-1]
        self.calls.append((name, dict(params)))
        if name in self.broken:
            return 200, {}, b"<html>maintenance</html>"
        if name == "list.json":
            rows = [r for r in self.filings if params["bgn_de"] <= r["rcept_dt"] <= params["end_de"]]
            body = {"page_no": 1, "total_page": 1, "total_count": len(rows) + self.lost_rows, "list": rows}
        else:
            key = int(params["bsns_year"]), params["reprt_code"]
            rows = [{**acct(c, "CFS", "매출액", 0, rcept=v[0]), "stock_code": c[2:], "thstrm_amount": str(v[1])}
                    for c in params["corp_code"].split(",") if (v := self.values.get((c, *key)))]
            body = {"list": rows}
        return 200, {}, json.dumps({"status": "000" if rows else "013", "message": "", **body}, ensure_ascii=False).encode()

    def asked(self) -> list:
        """이번에 값을 물은 (연도, 보고서, 회사들). 부를 때마다 비운다."""
        out = [(int(p["bsns_year"]), p["reprt_code"], p["corp_code"].split(",")) for n, p in self.calls if n != "list.json"]
        self.calls.clear()
        return out


def corp(i):
    return f"{i:08d}"


def filed(i, day, name="분기보고서 (2026.09)", no=1, stock=None):
    return lrow(corp(i), f"{i:06d}" if stock is None else stock, name, f"{day:%Y%m%d}{no:06d}", f"{day:%Y%m%d}")


@pytest.fixture
def world(tmp_path):
    """(가짜 API, 접수일 end의 다음 날 새벽 2시(KST)에 도는 실행을 만드는 함수). 반기보고서까지는 한꺼번에 받아 두었다."""
    api = Dart()
    api.filings = [filed(1, date(2026, 8, 14), "반기보고서 (2026.06)")]
    api.values = {(corp(1), 2026, "11012"): ("20260814000001", 100)}
    def on(end, cls=R.RefreshRun):
        return cls(client(api, max_calls=500), tmp_path, now=lambda: datetime(end.year, end.month, end.day, 17, tzinfo=UTC),
                   version="t", log=lambda s: None, sleep=lambda s: None)
    assert on(DAY0, HistoryRun).run(date(2026, 1, 1), DAY0).counts["fin_added"] == 1
    api.asked()
    return api, on


def state(root):
    return json.loads((root / SCAN_STATE).read_text())


def revenue(root, code):
    """저장된 매출의 모든 버전 [(쓸 수 있게 된 날, 매출)]."""
    f = load_fin_hist(root)
    f = f[(f["stock_code"] == code) & (f["reprt_code"] == "11014")]
    return [(t.tz_convert("Asia/Seoul").date(), v) for t, v in zip(f["bt_available_at"], f["revenue_amt"])]


def test_new_reports_are_added_to_the_daily_file(world, tmp_path):
    api, on = world
    before = data_snapshot_id(tmp_path, (SERIES_FIN_HIST, SERIES_REPORT_INDEX))
    api.filings += [filed(1, date(2026, 11, 13)), filed(2, date(2026, 11, 16)), filed(3, date(2026, 11, 16), stock="")]
    api.values |= {(corp(i), *Q3): (f"202611{d}000001", 10 * i) for i, d in ((1, 13), (2, 16), (3, 16))}
    m = on(date(2026, 11, 16)).refresh(date(2026, 11, 16))
    assert m.status == "ok" and (m.counts["index_added"], m.counts["fin_added"]) == (3, 3)
    lists = [p for n, p in api.calls if n == "list.json"]
    assert [(p["bgn_de"], p["end_de"]) for p in lists] == [("20260813", "20261110"), ("20261111", "20261116")]    # 일주일 겹쳐 이어서
    assert "corp_cls" not in lists[0] and lists[0]["pblntf_ty"] == "A"
    assert api.asked() == [(*Q3, [corp(1), corp(2), corp(3)])]                       # 이미 받은 반기보고서는 묻지 않는다. 비상장은 묻는다
    assert {p.name for p in (tmp_path / "pit_versions" / SERIES_FIN_HIST).iterdir()} == {"2026-01.parquet", "daily-2026-11.jsonl"}
    assert (state(tmp_path)["start"], state(tmp_path)["end"], state(tmp_path)["valued_end"]) == ("2026-01-01", "2026-11-16", "2026-11-16")
    # 모델이 읽는 자료에도 바로 들어온다. 접수 다음 거래일부터 쓸 수 있다
    assert revenue(tmp_path, "000001") == [(date(2026, 11, 16), 10)] and revenue(tmp_path, "000002") == [(date(2026, 11, 17), 20)]
    assert load_first_filings(tmp_path).set_index("code").loc["000002", "first_dt"] == pd.Timestamp("2026-11-16")
    assert data_snapshot_id(tmp_path, (SERIES_FIN_HIST, SERIES_REPORT_INDEX)) != before
    again = on(date(2026, 11, 16)).refresh(date(2026, 11, 16))                       # 같은 날 또 돌려도 그대로
    assert again.status == "ok" and again.counts["index_added"] == 0 and api.asked() == []


def test_values_that_arrive_late_are_asked_for_two_weeks(world, tmp_path):
    api, on = world
    api.filings += [filed(1, date(2026, 11, 16)), filed(2, date(2026, 11, 16))]
    assert on(date(2026, 11, 16)).refresh(date(2026, 11, 16)).counts["value_empty_batches"] == 1
    assert state(tmp_path)["valued_end"] == "2026-11-16"                             # 물어봤으므로 다 물은 날은 넘어간다
    api.values[corp(1), *Q3] = ("20261116000001", 10)
    api.asked()
    m = on(date(2026, 11, 17)).refresh(date(2026, 11, 17))
    assert api.asked() == [(*Q3, [corp(1), corp(2)])] and (m.counts["fin_added"], m.counts["companies_missing"]) == (1, 1)
    asked = {d: (on(d).refresh(d), api.asked())[1] for d in (date(2026, 11, 30), date(2026, 12, 1))}
    assert asked == {date(2026, 11, 30): [(*Q3, [corp(2)])], date(2026, 12, 1): []}  # 끝내 안 오는 값은 그만 묻는다


def test_correction_becomes_a_new_version(world, tmp_path):
    """정정 전 값은 정정본을 받을 때까지 남고, 정정본은 실제로 받은 뒤부터 쓴다."""
    api, on = world
    api.filings += [filed(1, date(2026, 11, 16))]
    api.values[corp(1), *Q3] = ("20261116000001", 10)
    on(date(2026, 11, 16)).refresh(date(2026, 11, 16))
    kept = lambda: sum(len(p.read_text().splitlines()) for p in (tmp_path / "raw/opendart_fnltt/index").iterdir())
    raw = kept()
    api.filings += [filed(1, date(2026, 12, 10), "[기재정정]분기보고서 (2026.09)"), filed(1, date(2026, 12, 11), "[첨부정정]분기보고서 (2026.09)")]
    api.asked()
    m = on(date(2026, 12, 11)).refresh(date(2026, 12, 11))                           # API는 아직 정정 전 값을 준다
    assert api.asked() == [(*Q3, [corp(1)])] and m.counts["fin_unchanged"] == 1 and len(revenue(tmp_path, "000001")) == 1
    assert kept() == raw                                                             # 새 값이 없는 응답은 원본도 남기지 않는다
    api.values[corp(1), *Q3] = ("20261210000001", 7)
    m = on(date(2026, 12, 13)).refresh(date(2026, 12, 13))                           # 월요일 02:00 KST에 받음
    assert m.counts["fin_revised"] == 1
    assert revenue(tmp_path, "000001") == [(date(2026, 11, 17), 10), (date(2026, 12, 14), 7)]
    assert kept() == raw + 1
    api.asked()
    on(date(2026, 12, 14)).refresh(date(2026, 12, 14))
    assert api.asked() == []                                                         # 정정본을 받았으면 더 묻지 않는다


def test_corrections_of_different_years_share_one_daily_file(world, tmp_path):
    """정정된 옛 보고서와 새 보고서가 같은 달 파일에 섞여도 다음 날 이어서 돈다."""
    api, on = world
    api.filings += [filed(1, date(2026, 8, 19), "사업보고서 (2025.12)")]
    api.values[corp(1), 2025, "11011"] = ("20260819000001", 400)
    on(DAY0, HistoryRun).run(date(2026, 1, 1), DAY0)                                 # 2025년 것은 2025년 Parquet에
    api.filings += [filed(1, date(2026, 11, 13)), filed(1, date(2026, 11, 13), "[기재정정]사업보고서 (2025.12)", no=2)]
    api.values |= {(corp(1), *Q3): ("20261113000001", 10), (corp(1), 2025, "11011"): ("20261113000002", 390)}
    assert on(date(2026, 11, 13)).refresh(date(2026, 11, 13)).counts["fin_added"] == 2
    api.filings += [filed(2, date(2026, 11, 16))]
    api.values[corp(2), *Q3] = ("20261116000001", 20)
    api.asked()
    m = on(date(2026, 11, 16)).refresh(date(2026, 11, 16))
    assert m.status == "ok" and m.counts["fin_added"] == 1 and api.asked() == [(*Q3, [corp(2)])]
    f = load_fin_hist(tmp_path)
    assert f[f["reprt_code"] == "11011"]["revenue_amt"].tolist() == [400, 390]


def test_incomplete_data_is_not_marked_as_complete(world, tmp_path):
    api, on = world
    api.filings += [filed(1, date(2026, 11, 13)), filed(2, date(2026, 11, 16))]
    api.values |= {(corp(i), *Q3): (f"202611{d}000001", 10) for i, d in ((1, 13), (2, 16))}
    day = date(2026, 11, 16)
    api.lost_rows = 1                                                                # 목록의 쪽이 모자람
    m = on(day).refresh(day)
    assert m.status == "failed" and "값을 묻지 않음" in m.errors[0] and api.asked() == []
    assert state(tmp_path)["end"] == str(DAY0) and "valued_end" not in state(tmp_path)
    api.lost_rows, api.broken = 0, {"fnlttMultiAcnt.json"}                           # 목록은 다 왔지만 값을 묻지 못함
    m = on(day).refresh(day)
    assert m.status == "failed" and (state(tmp_path)["end"], state(tmp_path)["valued_end"]) == (str(day), str(DAY0))
    api.broken, later = set(), day + timedelta(days=30)                              # 한참 뒤에 이어도 그 사이 보고서를 빠뜨리지 않는다
    assert on(later).refresh(later).counts["fin_added"] == 2 and state(tmp_path)["valued_end"] == str(later)


def test_one_unreadable_amount_does_not_stop_the_rest(world, tmp_path):
    api, on = world
    api.filings += [filed(1, date(2026, 11, 16)), filed(2, date(2026, 11, 16))]
    api.values |= {(corp(1), *Q3): ("20261116000001", "1.5"), (corp(2), *Q3): ("20261116000001", 20)}
    m = on(date(2026, 11, 16)).refresh(date(2026, 11, 16))
    assert m.status == "ok" and (m.counts["fin_unreadable"], m.counts["fin_added"]) == (1, 1)
    assert revenue(tmp_path, "000001") == [] and len(revenue(tmp_path, "000002")) == 1


def test_bulk_modes_continue_in_the_daily_files(world, tmp_path):
    """매일 갱신이 시작된 뒤 한꺼번에 채우는 모드를 돌려도 같은 값이 두 번 들어가거나 정정본이 원본보다 먼저 읽히지 않는다."""
    api, on = world
    api.filings += [filed(1, date(2026, 11, 16)), filed(2, date(2026, 11, 16))]
    api.values[corp(1), *Q3] = ("20261116000001", 10)
    day = date(2026, 11, 16)
    on(day).refresh(day)
    old = {p.name: p.stat().st_size for s in (SERIES_FIN_HIST, SERIES_REPORT_INDEX) for p in (tmp_path / "pit_versions" / s).glob("*.parquet")}
    api.values |= {(corp(1), *Q3): ("20261116000001", 11), (corp(2), *Q3): ("20261116000001", 20)}
    api.asked()
    m = on(day, HistoryRun).run(date(2026, 1, 1), day, from_index=True, only_missing=True)
    assert m.counts["fin_added"] == 1 and (*Q3, [corp(2)]) in api.asked()
    m = on(day + timedelta(days=1), HistoryRun).run(date(2026, 1, 1), day)           # 목록부터 모두 다시
    assert (m.status, m.counts["index_added"], m.counts["fin_revised"], m.counts["fin_added"]) == ("ok", 0, 1, 1)
    assert [v for _, v in revenue(tmp_path, "000001")] == [10, 11] and [v for _, v in revenue(tmp_path, "000002")] == [20]
    assert len(HistoryRun(None, tmp_path, version="t").pit.load()) == 3 + 4          # 접수 3건과 값 4건. 겹치거나 순서가 어긋나면 읽다가 멈춘다
    assert old == {p.name: p.stat().st_size for s in (SERIES_FIN_HIST, SERIES_REPORT_INDEX) for p in (tmp_path / "pit_versions" / s).glob("*.parquet")}
    assert state(tmp_path)["valued_end"] == str(day)


def test_run_fails_only_while_yesterday_is_missing(world, tmp_path, monkeypatch, capsys):
    api, _ = world

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 16, 17, tzinfo=UTC)                            # 11-17 02:00 KST → 11-16 접수분까지
    monkeypatch.setattr(R, "datetime", Clock)
    monkeypatch.setattr(R, "OpenDartClient", lambda key, budget: client(api, max_calls=budget.max_calls))
    monkeypatch.setenv("DART_API_KEY", "k")
    monkeypatch.setattr(HistoryRun.__init__, "__kwdefaults__", {**HistoryRun.__init__.__kwdefaults__, "sleep": lambda s: None})
    run = lambda root=tmp_path: R.main(["--data-dir", str(root)])
    api.broken = {"list.json"}
    assert run() == 1 and "2026-11-16 접수분까지 다 받지 못함" in capsys.readouterr().err
    api.broken = set()
    assert run() == 0 and "2026-11-16까지): ok" in capsys.readouterr().out
    api.broken = {"list.json"}
    assert run() == 0 and "failed" in capsys.readouterr().out                        # 오늘 앞선 실행이 이미 다 받았다
    assert run(tmp_path / "empty") == 1 and "history 모드를 먼저" in capsys.readouterr().out
    used = json.loads((tmp_path / "state" / "opendart_calls.json").read_text())
    assert used == {"2026-11-17": len(api.calls)}                                    # 하루 호출 수에 함께 센다
