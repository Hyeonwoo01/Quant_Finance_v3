"""과거 사건 공시 채우기: 보고서명으로 회사 자신의 사건만 가리고, 끝난 달을 기억해 이어받는다."""
import json
from datetime import date, datetime, timezone
from urllib.parse import urlparse

import pytest

from collectors.opendart_events import SERIES_EVENTS, event_name, event_records, missing_months
from core.availability import backtest_available_at
from core.calendar_align import dart_available_at
from orchestration import dart_events
from orchestration.dart_events import EventRun
from storage.pit_store import read_parquet
from tests.unit.test_opendart import client

NOW = datetime(2026, 12, 22, 7, 0, tzinfo=timezone.utc)


def row(name, rcept_no="20200103000001", day="20200103", corp="00000001", stock="000001", rm=""):
    return {"corp_code": corp, "corp_name": "회사", "stock_code": stock, "corp_cls": "E", "report_nm": name,
            "rcept_no": rcept_no, "flr_nm": "회사", "rcept_dt": day, "rm": rm}


@pytest.mark.parametrize("name, event, tags", [
    ("주요사항보고서(유상증자결정)", "rights_issue", []),
    ("[기재정정]주요사항보고서(전환사채권발행결정)   ", "convertible", ["기재정정"]),
    ("주요사항보고서(자기주식취득신탁계약체결결정)", "buyback_trust", []),
    ("주식소각결정", "cancellation", []),
    ("연결재무제표기준영업(잠정)실적(공정공시)              ", "prelim_earnings", []),
    ("유상증자결정(종속회사의주요경영사항)", None, []),                       # 자회사의 결정
    ("주요사항보고서(유상증자결정)(자회사의 주요경영사항)", None, []),
    ("주식소각결정(상환전환우선주)", None, []),
    ("자기주식취득신탁계약해지결정", None, []),
    ("사업보고서 (2019.12)", None, []),
])
def test_only_the_companys_own_events_are_kept(name, event, tags):
    recs = event_records([row(name)], contract_id="opendart_list_v1", raw_sha="a" * 64, ingested_at_utc=NOW)
    assert [json.loads(r.value)["event"] for r in recs] == ([event] if event else [])
    if event:
        assert json.loads(recs[0].value)["tags"] == tags


def test_record_uses_the_next_session_and_drops_future_remarks():
    # 2020-01-03(금) 접수 → 다음 세션 1/6(월) 08:30. 비고의 "정"(나중에 정정됨)은 그때 알 수 없던 정보라 옮기지 않는다
    rec, = event_records([row("주식소각결정", stock="", rm="정")], contract_id="opendart_list_v1", raw_sha="a" * 64,
                         ingested_at_utc=NOW)
    assert rec.provider_available_at_utc == dart_available_at(date(2020, 1, 3)).to_pydatetime()
    assert backtest_available_at(rec) == datetime(2020, 1, 5, 23, 30, tzinfo=timezone.utc)
    assert set(json.loads(rec.value)) == {"event", "report_nm", "tags", "rcept_dt", "stock_code"}
    assert event_name("[첨부추가][기재정정] 주요사항보고서( 유상증자결정 )") == ("유상증자결정", ("첨부추가", "기재정정"))


class FakeList:
    """유형·달마다 공시 두 건. short에 적은 (유형, 달)은 총 건수보다 한 건 적게 준다."""

    def __init__(self, short=()):
        self.calls, self.short = [], set(short)

    def __call__(self, url, params, timeout, headers=None):
        assert urlparse(url).path.endswith("/list.json") and "corp_cls" not in params
        t, month = params.get("pblntf_detail_ty") or params["pblntf_ty"], params["bgn_de"][:6]
        self.calls.append((t, params["pblntf_ty"], params["bgn_de"], params["end_de"]))
        name = {"B": "주요사항보고서(유상증자결정)", "I002": "영업(잠정)실적(공정공시)", "I001": "주식소각결정"}[t]
        k = {"B": 1, "I002": 2, "I001": 3}[t]
        rows = [row(name, f"{month}10{k:06d}", f"{month}10"), row("그 밖의 공시", f"{month}11{k:06d}", f"{month}11")]
        if (t, month) in self.short:
            rows = rows[:1]
        body = {"status": "000", "message": "", "page_no": 1, "total_page": 1, "total_count": 2, "list": rows}
        return 200, {}, json.dumps(body, ensure_ascii=False).encode()


@pytest.fixture
def three_months(monkeypatch):
    monkeypatch.setattr(dart_events, "FIRST", "2020-01")
    monkeypatch.setattr(dart_events, "LAST", "2020-03")


def run(fake, path, minutes=10.0, clock=lambda: 0.0):
    return EventRun(client(fake, max_calls=500), path, now=lambda: NOW, version="t", log=lambda s: None, retry_wait=0,
                    sleep=lambda s: None, clock=clock).run(minutes)


def test_scan_finishes_every_month_once(tmp_path, three_months):
    fake = FakeList()
    m = run(fake, tmp_path)
    assert m.status == "ok" and m.counts["months"] == 9 and m.counts["added"] == 9 and m.counts["rows"] == 18
    assert fake.calls[1] == ("B", "B", "20200201", "20200229") and fake.calls[-1] == ("I001", "I", "20200301", "20200331")
    recs = [r for f in sorted((tmp_path / "pit_versions" / SERIES_EVENTS).glob("*.parquet")) for r in read_parquet(f)]
    assert len(recs) == 9 and {r.observation_period_start for r in recs} == {date(2020, i, 10) for i in (1, 2, 3)}
    again = FakeList()
    assert run(again, tmp_path).status == "ok" and again.calls == []          # 끝난 달은 다시 묻지 않는다


def test_incomplete_month_is_asked_again(tmp_path, three_months):
    m = run(FakeList(short=[("I002", "202002")]), tmp_path)
    assert m.counts["months"] == 8 and any("I002" in w for w in m.warnings)   # 받은 것은 저장하되 끝난 달로 적지 않는다
    again = FakeList()
    m2 = run(again, tmp_path)
    assert again.calls == [("I002", "I", "20200201", "20200229")] and m2.counts["unchanged"] == 1


def test_time_limit_stops_before_the_next_month(tmp_path, three_months):
    ticks = iter(range(0, 10_000, 60))                                         # 시계를 볼 때마다 1분씩 지난다
    m = run(FakeList(), tmp_path, minutes=3.0, clock=lambda: next(ticks))
    assert m.counts["months"] == 2                                             # 0분에 시작, 1·2분째는 받고 3분째에 멈춤
    done = json.loads((tmp_path / dart_events.SCAN_STATE).read_text())
    assert done == {"B": ["2020-01", "2020-02"], "I002": [], "I001": []}
    gaps = missing_months(tmp_path)                                            # 시험은 세 유형 142개월이 모두 끝나야 돈다
    assert len(gaps["B"]) == 140 and "2020-02" not in gaps["B"] and len(gaps["I001"]) == len(missing_months(tmp_path / "없음")["B"]) == 142
