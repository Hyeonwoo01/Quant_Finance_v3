"""실적 변화·보고서 반응·주식 수 변화 신호: 손으로 계산한 값과 같은지, 판단 시각 뒤의 정보가 섞이지 않는지. 합성 데이터."""
import json
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd
import pytest

from collectors.opendart_events import SERIES_EVENTS, event_records
from collectors.opendart_history import SERIES_REPORT_INDEX, index_records, report_rows
from core.calendar_align import dart_available_at, kr_decision_cutoff
from core.source_registry import default_registry
from feature_store import change_features as C
from orchestration.krx_daily import sessions_between
from storage.pit_store import PITFileStore, by_period_month

T = pd.Timestamp
FLOW = ("amt", "prev", "cum", "prev_cum")


def report(year, code, first, oi, *, corp="c1", stock="000001", ni=None, assets=1000.0, fs="CFS", fixed=None):
    """보고서 한 건. oi·ni = (이번 3개월, 1년 전 3개월, 이번 누적, 1년 전 누적). 사업보고서는 앞의 두 값이 한 해 금액이다.
    first = 최초 접수일, fixed = 마지막 정정일 (없으면 최초 접수일)."""
    row = {"corp_code": corp, "stock_code": stock, "bsns_year": year, "reprt_code": code, "fs_div": fs, "assets_amt": assets,
           "bt_available_at": dart_available_at(date.fromisoformat(fixed or first))}
    for k, v in (("op_income", oi), ("net_income", ni or oi)):
        row.update({f"{k}_{n}": float(x) for n, x in zip(FLOW, (*v, np.nan, np.nan)[:4])})
    return row, (corp, stock, first)


def tables(*reports):
    fin = pd.DataFrame([r for r, _ in reports])
    end = {"11013": "03-31", "11012": "06-30", "11014": "09-30", "11011": "12-31"}
    first = pd.DataFrame([(c, T(f"{r['bsns_year']}-{end[r['reprt_code']]}"), s, T(d)) for r, (c, s, d) in reports],
                         columns=["corp_code", "end", "code", "first_dt"])
    return C.prepare_reports(fin, first)


YEAR = (report(2020, "11013", "2020-05-15", (30, 10, 30, 10), ni=(12, 20, 12, 20)),
        report(2020, "11012", "2020-08-14", (50, 40, 80, 50)),
        report(2020, "11014", "2020-11-13", (10, 30, 90, 80)),
        report(2020, "11011", "2021-03-31", (150, 100), assets=2000.0))


def at(reports, day):
    e = C.earnings_at(reports, T(day), kr_decision_cutoff(T(day)))
    return None if e.empty else e.set_index("code").loc["000001"]


def test_quarterly_change_and_acceleration():
    r = tables(*YEAR)
    assert at(r, "2020-05-15") is None                                   # 접수 당일에는 아직 쓰지 못한다
    q1 = at(r, "2020-05-18")
    assert q1["oi_change"] == pytest.approx(0.02) and q1["ni_change"] == pytest.approx(-0.008) and np.isnan(q1["oi_accel"])
    assert at(r, "2020-08-14")["oi_change"] == pytest.approx(0.02)       # 반기보고서는 다음 거래일부터
    q2 = at(r, "2020-08-18")
    assert q2["oi_change"] == pytest.approx(0.01) and q2["oi_accel"] == pytest.approx(-0.01)
    q4 = at(r, "2021-04-01")                                             # 4분기 = (150 − 90) − (100 − 80) = 40
    assert q4["oi_change"] == pytest.approx(40 / 2000) and q4["oi_accel"] == pytest.approx(0.02 - (-0.02))


def test_reports_older_than_100_days_are_not_news():
    r = tables(*YEAR)
    assert at(r, "2021-02-19") is not None and (T("2021-02-19") - T("2020-11-13")).days == 98
    assert at(r, "2021-02-22") is None                                   # 101일째
    late = tables(*YEAR[:1], report(2020, "11012", "2020-08-14", (50, 40, 80, 50), fixed="2020-12-10"))
    assert at(late, "2020-08-18")["oi_change"] == pytest.approx(0.02)    # 값이 확정되기 전에는 앞 분기를 쓴다
    assert at(late, "2020-12-11") is None                                # 정정일이 아니라 최초 접수일부터 센다


def test_fourth_quarter_needs_a_matching_nine_month_report():
    annual = dict(assets=2000.0)
    ok = [*YEAR[:3], report(2020, "11011", "2021-03-31", (150, 100), **annual)]
    for bad in (dict(annual, fs="OFS"), dict(assets=2000.0 * 1000)):     # 연결·별도가 다르거나 단위가 다름
        r = at(tables(*YEAR[:3], report(2020, "11011", "2021-03-31", (150, 100), **bad)), "2021-04-01")
        assert np.isnan(r["oi_change"]) and np.isnan(r["oi_accel"])      # 앞 분기로 되돌아가지 않고 비운다
    assert np.isnan(at(tables(ok[-1]), "2021-04-01")["oi_change"])       # 3분기 보고서가 없음
    assert not np.isnan(at(tables(*ok), "2021-04-01")["oi_change"])


def test_first_filing_is_the_earliest_receipt(tmp_path):
    def row(name, no, day, corp="00000001", stock="000001"):
        return {"corp_code": corp, "corp_name": "회사", "stock_code": stock, "report_nm": name, "rcept_no": no, "rcept_dt": day}
    rows, _ = report_rows([row("[첨부추가]사업보고서 (2020.12)", "20210331000001", "20210331"),
                           row("[기재정정]사업보고서 (2020.12)", "20210601000002", "20210601"),
                           row("사업보고서 (2020.12)", "20210322000003", "20210322", "00000002", "")], keep_unlisted=True)
    store = PITFileStore(tmp_path, default_registry(), partitions={SERIES_REPORT_INDEX: by_period_month},
                         parquet_series=(SERIES_REPORT_INDEX,))
    store.append(index_records(rows, contract_id="opendart_list_v1", raw_sha="a" * 64,
                               ingested_at_utc=datetime(2026, 11, 16, tzinfo=timezone.utc), latest=lambda k: None))
    first = C.load_first_filings(tmp_path, {"00000002": "000002"}).set_index("code")      # 상장폐지 회사는 연결표로 잇는다
    assert first.loc["000001", "first_dt"] == T("2021-03-31") and first.loc["000002", "first_dt"] == T("2021-03-22")
    assert first.loc["000001", "end"] == T("2020-12-31")


def stock(shares, factors, code="000001"):
    n = len(shares)
    days = pd.DatetimeIndex([T(d) for d in sessions_between(date(2018, 1, 2), date(2021, 12, 30))][:n])
    return pd.DataFrame({"code": code, "date": days, "shares": np.asarray(shares, dtype=float), "factor": factors, "volume": 1.0})


def growth(events, n=600, halt=()):
    """events: {세션: (주식 수 배율, 조정 계수)}, halt: 거래가 멈춘 세션 → 세션별 1년 주식 수 변화와 건수."""
    shares, factor = np.full(n, 1e6), np.ones(n)
    for i, (k, f) in events.items():
        shares[i:] *= k
        factor[i] = f
    p, log = stock(shares, factor), []
    p.loc[list(halt), "volume"] = 0.0
    return C.share_growth(p, log)["share_growth"].to_numpy(), log


@pytest.mark.parametrize("name, events, expected", [
    ("액면분할", {300: (5, 1 / 5)}, {}),
    ("주식병합", {300: (1 / 10, 10)}, {}),
    ("무상증자: 권리락 15세션 뒤 상장", {300: (1, 0.5), 315: (2, 1)}, {}),
    ("주식배당: 배당락 75세션 뒤 상장, 기준가 반올림", {300: (1, 0.972), 375: (1.03, 1)}, {}),
    ("유상증자: 공짜 몫만 뺀다", {300: (1, 0.9), 330: (1.3, 1)}, {330: np.log(1.3 * 0.9)}),
    ("전환사채 전환", {300: (1.05, 1)}, {300: np.log(1.05)}),
    ("자사주 소각", {300: (0.95, 1)}, {300: np.log(0.95)}),
    ("인적분할은 소각이 아니다", {300: (0.6, 1.1)}, {}),
    ("배당락과 상장 사이의 작은 전환", {300: (1, 0.95), 320: (1.01, 1), 370: (1.0526, 1)}, {320: np.log(1.01)}),
    ("권리락만 있고 상장이 없음", {300: (1, 0.9)}, {}),
    ("권리락 뒤 130세션이 넘어 늘어난 주식은 다른 증자", {300: (1, 0.9), 440: (1.2, 1)}, {440: np.log(1.2)}),
])
def test_share_growth_counts_only_real_issuance(name, events, expected):
    g, _ = growth(events)
    want = np.zeros(600)
    for i, v in expected.items():
        want[i:i + C.WINDOW] += v                                        # 일어난 날부터 정확히 252세션 동안만 보인다
    assert np.isnan(g[:C.WINDOW]).all()
    assert np.allclose(g[C.WINDOW:], want[C.WINDOW:], atol=0.005), name


def test_share_growth_logs_events_and_separates_stocks():
    _, log = growth({300: (1, 0.5), 315: (2, 1), 400: (3, 1 / 3), 450: (1, 0.9), 500: (0.7, 1)})
    assert [(row, what, wait) for row, _, what, wait in log] == [
        (300, "later", 15), (400, "same_day", 0), (500, "split_off", 0), (450, "dropped", 0)]
    assert [(row, what) for row, _, what, _ in growth({300: (1.2, 1)})[1]] == [(300, "left")]
    a, b = stock([1e6] * 300, np.ones(300)), stock([5e6] * 300, np.ones(300), code="000002")
    assert (C.share_changes(pd.concat([a, b], ignore_index=True)) == 0).all()      # 종목이 바뀌는 곳은 증자가 아니다
    gap = stock([1e6, np.nan, 2e6, 2e6], np.ones(4))
    assert C.share_changes(gap) == pytest.approx([0, 0, np.log(2), 0])             # 주식 수가 빈 날을 건너 잇는다


def test_changes_made_while_trading_is_halted_are_counted_on_the_day_it_resumes():
    halt = range(298, 304)
    g, log = growth({300: (5, 1), 304: (1, 1 / 5)}, halt=halt)                       # 분할: 멈춘 동안 주식 수가 먼저 바뀜
    assert np.allclose(g[252:], 0) and [x[2:] for x in log] == [("halted", -4)]       # 1년 뒤 기준점이 그 기간에 걸려도 0
    g, _ = growth({300: (0.9, 1), 304: (1, 1 / 0.9)}, halt=halt)                     # 작은 무상감자는 소각이 아니다
    assert np.allclose(g[252:], 0)
    g, _ = growth({300: (1 / 10, 1), 302: (2, 1), 304: (1, 10)}, halt=halt)          # 감자 뒤 출자전환: 감자만 빠진다
    assert np.allclose(g[252:304], 0) and np.allclose(g[304:556], np.log(2)) and np.allclose(g[556:], 0)
    g, log = growth({300: (1.2, 1), 304: (5, 1 / 5)}, halt=halt)                     # 전환과 분할이 함께면 크기가 맞는 쪽에 붙인다
    assert np.allclose(g[304:556], np.log(1.2)) and [x[2] for x in log] == ["same_day", "left"]
    g, _ = growth({300: (1 / 10, 1), 302: (0.9, 1), 304: (1, 1 / 0.9)}, halt=halt)   # 계수는 크기가 가장 가까운 변화에 붙인다
    assert np.allclose(g[252:], 0)
    g, _ = growth({300: (5, 1)}, halt=range(300, 600))                               # 다시 거래되지 않으면 세지 않는다
    assert np.allclose(g[252:], 0)
    a, b = stock([1e6] * 5 + [2e6] * 5, np.ones(10)), stock([1e6] * 10, np.ones(10), code="000002")
    a.loc[5:, "volume"] = 0.0
    assert (C.share_changes(pd.concat([a, b], ignore_index=True)) == 0).all()        # 다음 종목으로 넘어가지 않는다
    # 거래 중에 전환된 주식은 나중의 권리락으로 지우지 않는다. 권리락은 자기 상장(340)을 기다린다
    g, _ = growth({300: (1.2, 1), 310: (1, 1 / 1.18), 340: (1.18, 1)}, halt=range(305, 308))
    assert np.allclose(g[300:552], np.log(1.2)) and np.allclose(g[552:], 0)


def test_filings_are_new_decisions_of_the_company_only(tmp_path):
    def row(name, no, day="20210104", corp="00000001", stock="000001"):
        return {"corp_code": corp, "corp_name": "회사", "stock_code": stock, "report_nm": name, "rcept_no": no, "rcept_dt": day, "rm": "정"}
    rows = [row("주요사항보고서(유상증자결정)", "1"), row("[기재정정]주요사항보고서(유상증자결정)", "2", "20210301"),
            row("[첨부정정]주요사항보고서(유상증자결정)", "3", "20210302"), row("[첨부추가]주요사항보고서(전환사채권발행결정)", "4"),
            row("주요사항보고서(교환사채권발행결정)", "5"), row("주요사항보고서(자기주식처분결정)", "6"), row("영업(잠정)실적(공정공시)", "7"),
            row("주요사항보고서(자기주식취득신탁계약체결결정)", "8", corp="00000002", stock=""), row("주식소각결정", "9", corp="00000003", stock="")]
    store = PITFileStore(tmp_path, default_registry(), partitions={SERIES_EVENTS: by_period_month}, parquet_series=(SERIES_EVENTS,))
    store.append(event_records(rows, contract_id="opendart_list_v1", raw_sha="a" * 64, ingested_at_utc=datetime(2026, 12, 22, tzinfo=timezone.utc)))
    f = C.load_filings(tmp_path, {"00000002": "000002"})
    assert sorted(zip(f["code"], f["event"], f["signal"])) == [("", "cancellation", "payout"), ("000001", "convertible", "dilution"),
                                                               ("000001", "rights_issue", "dilution"), ("000002", "buyback_trust", "payout")]
    assert (f["bt_available_at"] == dart_available_at(date(2021, 1, 4))).all()      # 접수 다음 세션 08:30
    assert C.load_filings(tmp_path / "없음").empty


def test_filing_signals_cover_exactly_the_last_183_days():
    day = T("2021-07-05")                                                          # 월요일
    filed = {"000001": day - pd.Timedelta(days=183), "000002": day - pd.Timedelta(days=184),
             "000003": T("2021-07-02"), "000004": day}                             # 금요일 접수는 월요일 08:30부터, 당일 접수는 아직
    f = pd.DataFrame([(c, "convertible", "dilution", d, dart_available_at(d.date())) for c, d in filed.items()]
                     + [("000005", "buyback", "payout", T("2021-06-01"), dart_available_at(date(2021, 6, 1)))],
                     columns=["code", "event", "signal", "first_dt", "bt_available_at"])
    assert C.recent_filers(f, day, kr_decision_cutoff(day)) == {"dilution": {"000001", "000003"}, "payout": {"000005"}}
    assert C.recent_filers(f, day, kr_decision_cutoff(day) - pd.Timedelta(minutes=1))["dilution"] == {"000001"}


def price_panel(r, market, start=date(2020, 1, 2)):
    """r: (세션, 종목)의 하루 로그 수익률."""
    n, k = r.shape
    days = [T(d) for d in sessions_between(start, date(2024, 12, 30))][:n + 2]
    close = 10_000 * np.exp(np.cumsum(r, axis=0))
    p = pd.DataFrame({"date": np.repeat(days[:n], k), "code": np.tile([f"{i:06d}" for i in range(k)], n), "close": close.ravel(),
                      "base": (close / np.exp(r)).ravel(), "market": np.tile(market, n), "volume": 1.0,
                      "bt_available_at": np.repeat([kr_decision_cutoff(d) for d in days[2:]], k), "shares": 1e6, "factor": 1.0})
    return p.sort_values(["code", "date"], ignore_index=True)


def test_report_return_covers_the_filing_day_and_the_next_session():
    r = np.random.default_rng(0).normal(0, 0.02, (40, 4))
    p = price_panel(r, ["KOSPI", "KOSPI", "KOSDAQ", "KOSDAQ"])
    days = list(pd.DatetimeIndex(sorted(p["date"].unique())))
    friday = next(i for i, d in enumerate(days) if d.weekday() == 4 and i > 5)
    first = pd.DataFrame({"corp_code": ["a", "b"], "code": ["000001", "000002"], "end": T("2019-12-31"),
                          "first_dt": [days[10], days[friday] + pd.Timedelta(days=1)]})          # 거래일 접수, 토요일 접수
    out = C.report_returns(p, first).set_index("code")
    ex = r - np.column_stack([r[:, :2].mean(1)] * 2 + [r[:, 2:].mean(1)] * 2)                    # 같은 시장 평균을 뺀 값
    assert out.loc["000001", "report_return"] == pytest.approx(ex[10, 1] + ex[11, 1])
    assert out.loc["000002", "report_return"] == pytest.approx(ex[friday + 1, 2])
    # 다음 세션(11)의 종가는 13번째 세션 08:30부터 쓸 수 있다. 그 전에는 비운다
    seen = lambda i: C.report_return_at(out.reset_index(), days[i], kr_decision_cutoff(days[i])).set_index("code")["report_return"]
    assert "000001" not in seen(10).index and np.isnan(seen(12)["000001"]) and seen(13)["000001"] == out.loc["000001", "report_return"]


def test_halted_stocks_do_not_move_the_market_average():
    r = np.array([[0.0, 0.0, 0.0], [0.0, 0.04, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]])
    p = price_panel(r, ["KOSPI"] * 3)
    p.loc[p["code"] == "000002", "volume"] = 0.0
    first = pd.DataFrame({"corp_code": ["a"], "code": ["000000"], "end": T("2019-12-31"), "first_dt": [sorted(p["date"].unique())[1]]})
    assert C.report_returns(p, first)["report_return"].iloc[0] == pytest.approx(-0.02)            # 0.04를 셋이 아니라 둘로 나눈다


def random_reports(codes, rng, start=2019, years=2):
    out = []
    for c in codes:
        for y in range(start, start + years):
            cum = np.zeros(2)
            for q, (code, day) in enumerate((("11013", f"{y}-05-15"), ("11012", f"{y}-08-14"), ("11014", f"{y}-11-13"),
                                             ("11011", f"{y + 1}-03-30"))):
                v = rng.normal(0, 50, 2)
                cum += v
                vals = (*cum, np.nan, np.nan) if q == 3 else (*v, *cum)
                late = f"{T(day) + pd.Timedelta(days=int(rng.integers(20, 200))):%Y-%m-%d}" if rng.random() < 0.2 else None
                out.append(report(y, code, day, vals, corp=f"c{c}", stock=c, fixed=late))
    return out


def test_later_information_never_changes_a_signal():
    """판단 시각에 볼 수 없는 보고서와 시세를 지워도 신호가 같다."""
    rng = np.random.default_rng(1)
    p = price_panel(rng.normal(0, 0.02, (560, 12)), ["KOSPI", "KOSDAQ"] * 6, start=date(2019, 1, 2))
    n = len(p)
    p["shares"] = 1e6 * np.exp(pd.Series(np.where(rng.random(n) < 0.02, rng.normal(0, 0.05, n), 0)).groupby(p["code"]).cumsum())
    p.loc[rng.random(n) < 0.01, "factor"] = 0.97
    reports = random_reports(sorted(p["code"].unique()), rng)
    fin = pd.DataFrame([r for r, _ in reports])
    first = tables(*reports)[["corp_code", "end", "stock_code", "first_dt"]].rename(columns={"stock_code": "code"})
    days = pd.DatetimeIndex(sorted(p["date"].unique()))
    picks = days[[330, 345, 402, 470, 533, 558]]
    df = pd.DataFrame([(d, c, kr_decision_cutoff(d), days[days.get_loc(d) - 2]) for d in picks for c in sorted(p["code"].unique())],
                      columns=["date", "code", "decision_time_utc", "feature_date"])
    full = C.signals_at(df, p, fin, first)
    assert list(full.columns) == list(C.SIGNALS) and full.index.equals(df.index) and full.notna().mean().min() > 0.5
    shuffled = C.signals_at(df.sample(frac=1, random_state=0), p, fin, first)                    # 행 순서와 색인을 지킨다
    pd.testing.assert_frame_equal(shuffled.sort_index(), full)
    for d in picks:
        cut = kr_decision_cutoff(d)
        only = C.signals_at(df[df["date"] == d], p[p["bt_available_at"] <= cut], fin[fin["bt_available_at"] <= cut],
                            first[first["first_dt"] < d])
        pd.testing.assert_frame_equal(only, full[df["date"] == d])


def test_average_score_weights_bundles_equally_and_centres_missing():
    df = pd.DataFrame({"date": T("2020-01-02"), "oi_change": [1.0, 2, 3, 4], "ni_change": [4.0, 3, 2, 1], "oi_accel": np.nan,
                       "report_return": [np.nan, 1.0, 2.0, np.nan], "share_growth": [0.0, 0.0, 0.1, -0.1]})
    s = C.average_score(df)
    # 실적 두 순위는 서로 지워져 0.125, 속도는 결측이라 0, 반응은 두 종목만, 주식 수는 적게 늘수록 높다
    assert s.tolist() == pytest.approx([(0.125 + 0 + 0 - 0.125) / 4, (0.125 + 0 + 0 - 0.125) / 4,
                                        (0.125 + 0 + 0.5 - 0.5) / 4, (0.125 + 0 + 0 + 0.25) / 4])
    assert set(sum(C.BUNDLES.values(), ())) == set(C.SIGNALS) and json.dumps(C.SIGNALS)
