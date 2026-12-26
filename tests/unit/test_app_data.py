"""화면이 쓰는 자료와 표현 (app/). 파일은 실제 저장 코드로 만들고(tests/fixtures/app_files.py) 네트워크는 쓰지 않는다."""
import json
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

from app import live_forecasts
from app import public_data as P
from app.company_results import chart
from app.formatting import change, money, pairs_right, plain_markdown
from collectors.base_client import RequestFailed
from core.data_contracts import PermissionDenied
from core.source_registry import default_registry
from evaluation.forecast_audit import ForecastLedger, ForecastRecord
from evaluation.live_judgement import MODEL_ID as H3
from feature_store.change_features import earnings_at, prepare_reports
from feature_store.fundamental_features import load_fin_hist
from orchestration.dart_history import daily_file
from orchestration.live_forecast import MODELS
from storage.pit_store import PITFileStore, record_to_json, write_parquet
from storage.visibility import PRIVATE_MARKER
from tests.fixtures.app_files import DARA, GANA, FakeClient, build, report, statement

ROOT = Path(__file__).resolve().parents[2]
EOK = 10**8


@pytest.fixture
def files(tmp_path, monkeypatch):
    """data 브랜치 대신 작은 시험 자료를 내려받게 한다."""
    client = FakeClient(build(tmp_path))
    monkeypatch.setattr(P, "BaseClient", lambda *a, **k: client)
    monkeypatch.setattr(P, "FIRST", "2026-10")
    monkeypatch.setattr(P, "FIN_YEARS", (2025, 2026))
    return client


def reports(*rows) -> pd.DataFrame:
    """(연도, 분기, 연결구분, 접수번호, 자산, 매출, 매출 누적) → 보고서 표."""
    df = pd.DataFrame([dict(zip(("year", "quarter", "fs_div", "rcept_no", "assets", "revenue", "revenue_cum"), r)) for r in rows])
    return df.assign(corp=GANA).reindex(columns=P.REPORT_COLUMNS).astype(dict.fromkeys(P.REPORT_COLUMNS[5:], float))


# ---------- 화면의 성적 = 가이드에 기록한 성적 ----------

def test_results_on_screen_are_the_recorded_ones():
    r = json.loads((ROOT / "app/model_results.json").read_text(encoding="utf-8"))
    guide = (ROOT / "docs/MASTER_GUIDE.md").read_text(encoding="utf-8")
    def signed(x, digits, unit=""):
        return f"{x:+.{digits}f}{unit}".replace("-", "−")
    for name, label in (("H1", "H1 ens"), ("H2", "H2 mlp")):
        model = r["price_models"][name]
        for v in model.values():
            assert (f"| {label} | {v['ic']:.4f} | {v['net']:.4f} ({v['net_t']:.2f}) |") in guide
            assert f"| {signed(v['excess'], 1, '%')} | {signed(v['style'], 1, '%')} | {signed(v['pick'], 1, '%')} (" in guide
            assert f"[{signed(v['edge_low'], 1, '%')}, {signed(v['edge_high'], 1, '%')}]" in guide
        yearly = [*model["dev"]["yearly"].values(), *model["after"]["yearly"].values()]
        assert f"| {label} | " + " | ".join(f"{x:.4f}" for x in yearly) + " |" in guide
    assert f"초과수익 연율 +{r['vault']['excess']}%이지만 단측 p {r['vault']['p']}" in guide
    assert f"GBM {r['direction']['hit']}%로, 항상 다수 쪽(상승)을 찍는 기준 {r['direction']['always_up']}%" in guide
    new = r["new_model"]
    for name, t in new["trials"].items():
        assert f"| `{name}` | " + " | ".join(f"{x:.4f}" for x in t["yearly"].values()) + " |" in guide
        for text in (f"{signed(t['net'], 4)} (t {t['net_t']:.2f})", ", ".join(signed(x, 4) for x in t["eras"]),
                     ", ".join(signed(t["mix_gain"][k], 1, "%p") for k in ("base", "conservative")),
                     f"{signed(t['after'], 4)} (t {t['after_t']:.2f})"):
            assert text in guide
    assert new["trials"][new["chosen"]]["passed"] and f"→ {new['total_trials']}" in guide
    added = new["trials"]["chg_ridge_ev"]                                      # 합격했지만 나아진 정도가 기준에 못 미쳐 고르지 않은 모델
    assert f"| {signed(added['gain'], 4)} (t {added['gain_t']:.2f}) |" in guide and f"t가 {new['needed_gain_t']}보다 크면" in guide
    assert added["gain_t"] < new["needed_gain_t"] and new["chosen"] == "chg_ridge"


# ---------- 재무·공시 ----------

def test_past_and_daily_files_make_one_quarterly_table(files):
    fin, events = P.load_financials(), P.load_events()
    companies, filings = P.load_recent(datetime(2026, 11, 20))
    assert companies[["name", "code"]].values.tolist() == [["가나전자", "000010"], ["다라정밀", "000020"]]     # 비상장은 뺀다
    merged = P.merge_reports(fin[fin["corp"] == GANA], P.latest_reports(GANA), GANA)
    q = P.quarterly(merged)
    assert [str(p) for p in q.index] == ["2025Q1", "2025Q2", "2025Q3", "2025Q4", "2026Q1", "2026Q2", "2026Q3"]
    assert (q["revenue"] / EOK).tolist() == [100, 110, 120, 130, 105, 115, 125]          # 4분기 = 460 − 330, 3분기는 연결 125 (별도 80 아님)
    assert (q["op_income"] / EOK).round(6).tolist() == [10, 11, 12, 13, 10.5, 11.5, 13]
    assert q["net_income"].iloc[-1] == 9 * EOK                      # 현금흐름표의 순이익 25억 원은 누적이라 쓰지 않는다
    assert q["net_income"].iloc[:-1].isna().all() and q["rcept_no"].iloc[-1] == "20261116000001"
    assert P.annual(merged)["revenue"].tolist() == [460 * EOK]
    assert P.latest_reports(DARA).empty and P.with_gaps(P.quarterly(P.latest_reports(DARA))).empty

    assert events[["corp", "kind", "name"]].values.tolist() == [[GANA, "자사주 매입", "자기주식취득결정"]]
    assert events["date"].iloc[0] == date(2026, 10, 15)
    kinds = dict(zip(filings["name"], filings["kind"]))
    assert kinds == {"[기재정정]주요사항보고서(유상증자결정)": "유상증자", "최대주주변경": ""}


def test_reports_collected_daily_are_shown_and_the_latest_version_wins(files, tmp_path, monkeypatch):
    """매일 갱신이 받은 달 파일도 읽는다. 재무제표를 매일 모으지 않는 코스닥 회사의 최근 분기는 여기에만 있다."""
    first, fixed = (report(DARA, 2026, "11014", amount, 90)[0] for amount in (30, 33))
    later = datetime(2027, 1, 5, tzinfo=timezone.utc)
    fixed = replace(fixed, revision_id="fixed", supersedes_revision_id=first.revision_id, ingested_at_utc=later, available_at_utc=later)
    old = replace(report(GANA, 2026, "11012", 118, 223)[0], revision_id="gana", ingested_at_utc=later, available_at_utc=later)
    PITFileStore(tmp_path, default_registry(), partitions={P.SERIES_FIN_HIST: daily_file}).append([first, fixed, old])
    names = [f"{P.SERIES_FIN_HIST}/daily-{m}.jsonl" for m in ("2026-11", "2027-01")]                  # 12월은 새 보고서가 없었음
    files.files |= {n: (tmp_path / "pit_versions" / n).read_bytes() for n in names}
    monkeypatch.setattr(P, "FIN_DAILY_FROM", "2026-11")
    fin = P.load_financials(datetime(2027, 1, 20, tzinfo=timezone.utc))
    q = P.quarterly(fin[fin["corp"] == DARA])
    assert [str(p) for p in q.index] == ["2026Q3"] and (q["revenue"] / EOK).tolist() == [33]          # 정정한 값
    assert (P.quarterly(fin[fin["corp"] == GANA])["revenue"] / EOK).iloc[-1] == 118                   # 연도 파일의 값보다 나중에 받은 값
    asked = [n for n in files.asked if "daily-" in n]
    assert sorted(asked) == [f"{P.SERIES_FIN_HIST}/daily-{m}.jsonl" for m in ("2026-11", "2026-12", "2027-01")]


def test_fourth_quarter_is_left_blank_when_reports_do_not_match():
    def q4(**third):
        q3 = {"fs_div": "CFS", "assets": 1000, **third}
        rows = reports((2025, 3, q3["fs_div"], "1", q3["assets"], 120, 330), (2025, 4, "CFS", "2", 1000, 460, None))
        return P.quarterly(rows)["revenue"].iloc[-1]
    assert q4() == 130
    assert pd.isna(q4(fs_div="OFS")) and pd.isna(q4(assets=10)) and pd.isna(q4(assets=None))
    alone = P.quarterly(reports((2025, 4, "CFS", "2", 1000, 460, None)))
    assert pd.isna(alone["revenue"].iloc[0])
    gaps = P.with_gaps(P.quarterly(reports((2025, 1, "CFS", "1", 1000, 100, 100), (2025, 3, "CFS", "2", 1000, 120, 330))))
    assert len(gaps) == 3 and pd.isna(gaps["revenue"].iloc[1])      # 빠진 2분기를 붙여 그리지 않는다
    drawn = chart(gaps, "revenue", str, "KRW").to_dict()
    assert drawn["mark"]["invalid"] == "show" and len(next(iter(drawn["datasets"].values()))) == 3      # 기본값이면 2분기 자리가 사라진다


def test_quarters_agree_with_the_models_earnings_signal(tmp_path):
    """같은 보고서로 화면의 분기 실적과 모델의 실적 신호(change_features)를 따로 계산해 서로 맞는지 본다."""
    nine, year = {2024: 300, 2025: 330}, {2024: 420, 2025: 480}
    path = tmp_path / "pit_versions" / "dart_fin_hist" / "2025-01.parquet"
    path.parent.mkdir(parents=True)
    write_parquet(path, [r for y in (2024, 2025) for r in [
        *report(GANA, y, "11014", 110 + y - 2024, nine[y], 105, nine.get(y - 1, 290)),
        *report(GANA, y, "11011", year[y], None, year.get(y - 1, 400))]])
    q = P.quarterly(P.read_financials({"a": path.read_bytes()}))["op_income"]
    fin = load_fin_hist(tmp_path).assign(**{f"net_income_{k}": float("nan") for k in ("amt", "cum", "prev", "prev_cum")})
    first = pd.DataFrame({"corp_code": GANA, "end": pd.to_datetime(["2025-09-30", "2025-12-31"]),
                          "first_dt": pd.to_datetime(["2025-11-14", "2026-03-20"])})
    day = pd.Timestamp("2026-04-01")
    signal = earnings_at(prepare_reports(fin, first), day, pd.Timestamp("2027-01-01", tz="UTC")).iloc[0]
    assert signal["oi_change"] * 1000 * EOK == pytest.approx(q["2025Q4"] - q["2024Q4"]) == pytest.approx(3 * EOK)


def daily_reports(rcept_no, end, rows) -> pd.DataFrame:
    """매일 모으는 재무제표 하나를 저장 형식으로 적었다가 화면 코드로 읽은 표."""
    records = statement(GANA, rcept_no, end, rows)
    return P.read_latest({"a": "\n".join(json.dumps(record_to_json(r)) for r in records).encode()})


def test_financial_companies_operating_income_is_found_in_the_daily_report():
    """금융회사는 영업이익의 계정 ID가 다르고, 과거 자료에는 영업이익이 아예 없다."""
    daily = daily_reports("1", date(2026, 9, 30), [("CFS", "IS", "ifrs-full_ProfitLossFromOperatingActivities", "영업이익", 20, 60),
                                                   ("CFS", "IS", "ifrs-full_ProfitLoss", "분기순이익", 15, 45)])
    past = reports((2026, 3, "CFS", "1", 1000, None, None)).assign(net_income=15 * EOK, net_income_cum=45 * EOK)
    q = P.quarterly(P.merge_reports(past, daily, GANA)).iloc[-1]                              # 같은 보고서가 두 자료에 모두 있다
    assert q["op_income"] == 20 * EOK and q["net_income"] == 15 * EOK


def test_whole_year_amounts_never_become_a_quarter():
    """9월에 결산하는 회사의 9월 보고서는 사업보고서라 한 해 금액이다. 3분기로 그리면 네 배쯤 큰 막대가 된다."""
    september = daily_reports("2", date(2026, 9, 30), [("CFS", "IS", "ifrs-full_Revenue", "매출액", 480, None)])
    assert P.quarterly(september)["revenue"].isna().all() and P.annual(september).empty
    for quarter, before in ((3, (2026, 2)), (1, (2025, 4))):                                 # 9월, 3월 결산: 앞 분기까지의 누적이 있으면 뺀다
        r = reports((*before, "CFS", "1", 1000, 90, 300), (2026, quarter, "CFS", "2", 1000, 480, None))
        assert P.quarterly(r)["revenue"].tolist() == [90, 180]
    december = daily_reports("3", date(2026, 12, 31), [("CFS", "IS", "ifrs-full_Revenue", "매출액", 480, None)])
    assert P.annual(december)["revenue"].tolist() == [480 * EOK]


def test_first_quarter_counts_even_when_the_cumulative_column_is_blank(tmp_path):
    """강원랜드의 2016년 1분기 보고서처럼 1분기 금액만 적고 누적 칸은 비운 보고서가 있다."""
    path = tmp_path / "2025-01.parquet"
    write_parquet(path, report(GANA, 2025, "11013", 100))
    assert P.quarterly(P.read_financials({"a": path.read_bytes()}))["revenue"].tolist() == [100 * EOK]


def test_late_quarter_names_a_report_that_should_already_be_here():
    june = reports((2026, 1, "CFS", "1", 1000, 1, 1), (2026, 2, "CFS", "2", 1000, 1, 2))
    september, year = reports((2026, 3, "CFS", "3", 1000, 1, 3)), reports((2026, 4, "CFS", "4", 1000, 4, None))
    assert P.late_quarter(june, date(2026, 11, 14)) is None                    # 3분기 보고서를 내는 마지막 날
    assert str(P.late_quarter(june, date(2026, 11, 15))) == "2026Q3" and P.late_quarter(september, date(2026, 12, 23)) is None
    assert P.late_quarter(september, date(2027, 3, 31)) is None                # 사업보고서는 90일
    assert str(P.late_quarter(september, date(2027, 4, 1))) == "2026Q4" and P.late_quarter(year, date(2027, 5, 15)) is None


def test_later_report_wins_and_currency_changes_cut_the_past():
    old = reports((2023, 3, "CFS", "20231114000001", 1000, 5, 15), (2024, 1, "CFS", "20240515000001", 1000, 7, 7))
    corrected = reports((2024, 1, "CFS", "20240901000001", 1000, 8, 8))
    assert P.merge_reports(old, corrected, GANA).set_index("quarter")["revenue"].to_dict() == {3: 5, 1: 8}
    assert P.merge_reports(corrected, old, GANA).set_index("quarter")["revenue"].to_dict() == {3: 5, 1: 8}
    bobcat = P.merge_reports(old, corrected, "01032486")            # 2023년 4분기부터 달러
    assert bobcat["year"].tolist() == [2024]
    assert set(P.CURRENCY_SINCE) <= set(P.FOREIGN_CURRENCY)


def test_download_tolerates_only_files_named_optional():
    client = FakeClient({"a": b"1"})
    assert P.download(["a", "b"], optional={"b"}, client=client) == {"a": b"1"}
    with pytest.raises(RequestFailed):
        P.download(["a", "b"], client=client)

    class Down:
        def get(self, name, params):
            raise RequestFailed("HTTP 503", 503, 3)
    with pytest.raises(RequestFailed):
        P.download(["b"], optional={"b"}, client=Down())            # 서버 오류는 '없음'으로 보지 않는다


def test_prices_can_never_be_read_into_the_page():
    row = {"license_contract_id": "krx_openapi_stock_v1", "ingested_at_utc": "x"}
    with pytest.raises(PermissionDenied):
        P.read_filings({"a": json.dumps(row).encode()})


def test_assistant_files_are_fetched_once_and_only_when_asked(files):
    folder, fetch = P.assistant_files()
    assert files.asked == [] and not (folder / "pit_versions").exists()
    for _ in range(2):
        fetch("dart_fs", GANA)
        fetch("dart_fs", DARA)                                      # 없는 파일도 한 번만 묻는다
    assert files.asked == [f"dart_fs/{GANA}.jsonl", f"dart_fs/{DARA}.jsonl"]
    assert [p.name for p in (folder / "pit_versions/dart_fs").iterdir()] == [f"{GANA}.jsonl"]
    del fetch
    assert not folder.exists()                                      # 쓰는 곳이 없어지면 폴더도 지워진다


# ---------- 실전 예측 ----------

def record(day, model, code, rank_pct):
    decision = datetime(2026, 12, day, tzinfo=timezone.utc) - timedelta(minutes=30)          # 08:30 KST
    recorded = decision - timedelta(hours=11)                                                # 전날 21:30 KST
    return ForecastRecord(f"{day}:{model}:{code}", recorded, decision, recorded, code, model, "RET_21D", 21, rank_pct=rank_pct)


def test_only_the_latest_decision_is_ranked(tmp_path):
    (tmp_path / PRIVATE_MARKER).write_text("test\n")
    h1, h2 = (m for m, _ in MODELS)
    ForecastLedger(tmp_path).record_many([
        record(1, h1, "005930", 1.0), record(1, h2, "005930", 1.0),
        *(record(2, m, c, p) for m, pcts in ((h1, (0.5, 1.0, 0.25)), (h2, (1.0, 0.25, 0.5)))
          for c, p in zip(("005930", "005935", "000010"), pcts)),
        record(3, H3, "005930", 0.1)])                                                       # H3만 기록된 날로 넘어가지 않는다
    client = FakeClient({p.name: p.read_bytes() for p in (tmp_path / "forecast_audit/forecasts").iterdir()})
    f = live_forecasts.load("token", datetime(2026, 12, 23), client)
    assert f["decision"] == date(2026, 12, 2) and f"{f['recorded_at']:%m-%d %H:%M}" == "12-01 21:30"
    assert f["ranks"].to_dict("index") == {"005935": {"H1": 1, "H2": 3}, "005930": {"H1": 2, "H2": 1}, "000010": {"H1": 3, "H2": 2}}
    assert live_forecasts.load("token", datetime(2027, 6, 1), client) is None                # 최근 석 달에 기록이 없음
    for status, outcome in ((401, None), (403, None), (500, RequestFailed)):                 # 토큰 문제와 서버 문제를 구별한다
        class Refuses:
            def get(self, name, params):
                raise RequestFailed(f"HTTP {status}", status, 1)
        if outcome is None:
            assert live_forecasts.load("token", datetime(2026, 12, 23), Refuses()) is None
        else:
            with pytest.raises(outcome):
                live_forecasts.load("token", datetime(2026, 12, 23), Refuses())
    assert set(live_forecasts.MODEL_IDS) == {h1, h2}
    names = {"005930": "삼성전자"}
    assert [live_forecasts.stock_name(c, names) for c in ("005930", "005935", "999999")] == ["삼성전자", "삼성전자 우선주", "999999"]


# ---------- 표현 ----------

def test_amounts_and_changes_read_naturally():
    assert money(133_873_412_345_678) == "133조 8,734억 원" and money(6_181_770_000, "USD") == "61억 8,177만 달러"
    assert money(-36_614_872_000) == "-366억 원" and money(5_430_000) == "543만 원" and money(0) == "0 원"
    assert money(1_000_000_000_000) == "1조 원" and money(99_995_000_000) == "1,000억 원"
    assert [change(*x) for x in ((125, 120), (80, 100), (5, -3), (-5, 3), (-5, -3), (5, 0), (5, float("nan")), (300, 10))] == [
        "+4%", "-20%", "흑자 전환", "적자 전환", "적자 지속", "", "", "+2,900%"]


def test_rank_correlation_in_plain_words():
    assert [pairs_right(ic) for ic in (-1, 0, 1)] == pytest.approx([0, 0.5, 1], abs=1e-6)
    assert round(pairs_right(0.0857) * 100) == 53 and round(pairs_right(0.0425) * 100) == 51
    assert pairs_right(0.04) == pytest.approx(0.5133, abs=1e-4)


def test_ai_text_cannot_make_formulas_or_links():
    assert plain_markdown("$1~$2 [여기](https://x)") == r"\$1\~\$2 \[여기\](https://x)"
    assert plain_markdown("**굵게**\n- 목록") == "**굵게**\n- 목록" and plain_markdown(None) == ""
