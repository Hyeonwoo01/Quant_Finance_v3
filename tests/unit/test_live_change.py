"""H3 실전 기록: 시험에서 고른 모델과 같은 점수를 내는지, 자료가 모자라면 기록하지 않는지, H1·H2와 따로 기록하는지, 판정 규칙. 합성 자료."""
import json
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from core.calendar_align import kr_decision_cutoff
from engines.prediction_engine import fit_predict
from evaluation import change_model as M
from evaluation import factor_neutral as F
from evaluation import live_judgement as J
from evaluation import vault_eval as V
from evaluation.forecast_audit import KST, ForecastLedger, ForecastRecord
from evaluation.targets import build_targets
from evaluation.walkforward import make_folds, split
from feature_store import change_features as C
from feature_store.price_features import features_at
from orchestration import live_change as L
from orchestration import live_forecast as lf
from orchestration.dart_history import SCAN_STATE
from orchestration.krx_daily import sessions_between
from storage.visibility import PRIVATE_MARKER
from tests.unit.test_change_model import world
from tests.unit.test_live_forecast import style_panel

UTC = timezone.utc
D = date(2020, 12, 1)                                                # 화요일. 전 거래일은 11-30, 필요한 종가는 11-27
NIGHT = datetime(2020, 11, 30, 16, tzinfo=UTC)                       # 12-01 01:00 KST
PANEL, FIN, FIRST, _ = world(0.002)
quiet = lambda s: None


@pytest.fixture
def stores(tmp_path, monkeypatch):
    """(비공개 저장소, 공개 자료). 공개 자료는 D 전날 접수분까지 다 물었다."""
    (tmp_path / PRIVATE_MARKER).write_text("private\n")
    public = tmp_path / "public"
    (public / SCAN_STATE).parent.mkdir(parents=True)
    (public / SCAN_STATE).write_text(json.dumps({"start": "2015-01-01", "end": "2020-11-30", "valued_end": "2020-11-30"}))
    monkeypatch.setattr(L, "load_fin_hist", lambda public, links: FIN)
    monkeypatch.setattr(L, "load_first_filings", lambda public, links: FIRST)
    return tmp_path, public


def upto(day):
    return lambda d, s, e: PANEL[PANEL["date"] <= pd.Timestamp(day)]


def go(stores, now=NIGHT, last="2020-11-30", **kw):
    return L.forecast(*stores, now, **{"loader": upto(last), "log": quiet, "clock": lambda: now, **kw})


def test_model_is_the_one_chosen_in_the_trial():
    assert L.SIGNALS == tuple(C.SIGNALS) == M.RIDGES[M.STAGE1] and L.TRAIN_FROM == pd.Timestamp(M.TRAIN_FROM)
    assert L.EMBARGO_SESSIONS == M.EMBARGO_SESSIONS and J.KNOWN == tuple(m for m, _ in lf.MODELS)
    assert J.MODEL_ID == L.MODEL_ID == "H3_chg_ridge_v1" and (J.DECISIONS, J.IC_MIN, J.T_MIN) == (24, 0.01, 1.65)


def test_live_scores_equal_the_trials_scores(stores, monkeypatch):
    """시험은 모든 판단을 한 번에 만들고 실전은 판단 전날까지의 시세로 만든다. 같은 판단이면 점수가 같아야 한다."""
    dates, _ = V.decision_dates(PANEL, date(2020, 12, 31))
    df = V.build(PANEL, dates)
    df = df.join(C.signals_at(df, PANEL, FIN, FIRST))
    folds = make_folds(df["date"], first_test=date(2019, 6, 3), vault_start=date(2020, 12, 31), test_months=6, embargo_sessions=M.EMBARGO_SESSIONS)
    assert len(folds) == 4
    for f in folds[::3]:                                                             # 1분기 보고서 뒤, 3분기 보고서 뒤
        train, test = split(df, f)
        test = test[test["date"] == f.test_start]
        want = fit_predict("ridge", train, test, list(M.RIDGES[M.STAGE1]), target="ret").set_index("code")["score"]
        r = L.predict(PANEL[PANEL["date"] < f.test_start], *stores, f.test_start.date())
        assert (r["status"], r["train"], r["universe"], r["fresh"], r["reports"]) == ("ok", len(train), len(test), 1.0, 1.0)
        pd.testing.assert_series_equal(r["p"].set_index("code")["score"].sort_index(), want.sort_index())
        assert want.nunique() > 50
    monkeypatch.setattr(L, "TRAIN_FROM", pd.Timestamp("2019-01-01"))                  # 합성 시세는 진짜 시작일(2016-06)보다 늦게 시작한다
    r = L.predict(PANEL[PANEL["date"] < f.test_start], *stores, f.test_start.date())
    assert r["train"] == (train["date"] >= "2019-01-01").sum() < len(train)


def test_answers_of_the_last_5_sessions_are_not_learned(stores):
    """시험은 판단일도 21세션 간격이라 embargo에 걸리는 표본이 없었다. 실전은 그달 첫 거래일에 판단하므로 걸리는 달이 있다."""
    days = sorted(PANEL["date"].unique())
    for shift, newest, learned in ((7, "2020-10-21", True), (8, "2020-10-22", False)):          # 학습 격자를 옮겨 그 경계에 놓는다
        panel = PANEL[(PANEL["date"] >= days[shift]) & (PANEL["date"] < pd.Timestamp(D))]
        known = lf.training_rows(panel, D)
        assert known["date"].max() == pd.Timestamp(newest)                           # 10-22 판단의 정답은 11-24(5세션 전)부터 쓸 수 있다
        assert L.predict(panel, *stores, D)["train"] == len(known) - (0 if learned else (known["date"] == newest).sum())


def test_window_opens_when_the_last_filing_day_is_over():
    days = sessions_between(date(2025, 12, 1), date(2027, 3, 10))
    firsts = [d for prev, d in zip(days, days[1:]) if prev.month != d.month]
    opens = {}
    for d in firsts:
        opens[d] = datetime.combine(L.filings_day(d) + timedelta(days=1), datetime.min.time(), KST).astimezone(UTC)
        assert L.next_decision(opens[d] - timedelta(minutes=1)) == (d, False) and L.next_decision(opens[d]) == (d, True)
        assert lf.next_decision(opens[d]) == (d, True)                               # H1·H2의 차례 안에 있어야 같은 실행이 부른다
        assert L.next_decision(kr_decision_cutoff(d).to_pydatetime()) == (d, True)
    start = {d: opens[d].astimezone(KST).strftime("%m-%d %H:%M") for d in opens}
    assert start[date(2027, 1, 4)] == "01-02 00:00"                                  # 거래소가 쉬는 12-31·1-1의 접수분까지 기다린다
    assert start[date(2027, 2, 1)] == "01-30 00:00" and start[date(2027, 3, 2)] == "03-02 00:00"
    assert L.next_decision(datetime(2027, 1, 4, 23, tzinfo=UTC)) == (date(2027, 1, 5), False)      # 둘째 거래일


def test_records_once_and_apart_from_h1_and_h2(stores):
    root, _ = stores
    lines = []
    r = go(stores, log=lines.append)
    ledger = ForecastLedger(root)
    f = ledger.forecasts()
    assert r["status"] == "recorded" and r["records"] == len(f) == r["universe"] > 90 and {x.model_id for x in f} == {L.MODEL_ID}
    cut = kr_decision_cutoff(D).to_pydatetime()
    assert {(x.decision_time_utc, x.data_cutoff_utc <= cut, x.created_at_utc, x.holding_period_sessions) for x in f} == {(cut, True, NIGHT, 21)}
    assert len({x.feature_snapshot_id for x in f}) == 1 and "+" in f[0].feature_snapshot_id and max(x.rank_pct for x in f) == 1
    assert "최근 정기보고서 값 보유 100%" in lines[-1] and not any(x.ticker in lines[-1] for x in f)     # 로그에는 종목이 없다
    assert go(stores)["status"] == "already"
    assert lf.forecast(root, NIGHT, loader=upto("2020-11-30"), log=quiet, clock=lambda: NIGHT)["status"] == "recorded"     # H3가 먼저여도
    assert {x.model_id for x in ledger.forecasts()} == {L.MODEL_ID, *J.KNOWN}
    assert lf.forecast(root, NIGHT, loader=None, log=quiet, clock=lambda: NIGHT)["status"] == "already"
    p = root / "forecast_audit/forecasts/2020-11.jsonl"                             # H1·H2만 기록된 뒤에도 H3를 기록한다
    p.write_text("".join(x for x in p.read_text(encoding="utf-8").splitlines(True) if L.MODEL_ID not in x), encoding="utf-8")
    assert go(stores)["status"] == "recorded"


def test_nothing_is_recorded_without_the_needed_data(stores, monkeypatch):
    root, public = stores
    state = public / SCAN_STATE
    full = state.read_text()
    for text in (full.replace('"valued_end": "2020-11-30"', '"valued_end": "2020-11-27"'), '{"start": "2015-01-01", "end": "2020-11-30"}'):
        state.write_text(text)
        assert go(stores, loader=None)["status"] == "no_reports"                      # 시세를 읽기 전에 끝난다
    state.unlink()
    assert go(stores, loader=None)["status"] == "no_reports"
    state.write_text(full)
    assert go(stores, last="2020-11-26")["status"] == "stale"                         # 11-27 종가 없음
    monkeypatch.setattr(L, "load_fin_hist", lambda public, links: missing_q3(0.15))
    r = go(stores)
    assert r["status"] == "no_reports" and r["reports"] == pytest.approx(0.85, abs=0.06)
    assert go(stores, now=datetime(2020, 11, 30, 14, 59, tzinfo=UTC), loader=None)["status"] == "not_due"      # 11-30 23:59 KST
    assert ForecastLedger(root).forecasts() == []
    monkeypatch.setattr(L, "load_fin_hist", lambda public, links: missing_q3(0.05))
    ticks = iter([datetime(2020, 12, 1, 0, 1, tzinfo=UTC)])
    assert go(stores, clock=lambda: next(ticks))["status"] == "late" and ForecastLedger(root).forecasts() == []     # 계산 중에 장이 열림
    assert go(stores)["status"] == "recorded"


def missing_q3(share):
    """종목의 share만큼은 3분기 보고서의 값이 아직 없다 (접수는 됨)."""
    codes = sorted(FIN["stock_code"].unique())
    lost = set(np.random.default_rng(1).permutation(codes)[:round(share * len(codes))])
    return FIN[~(FIN["stock_code"].isin(lost) & (FIN["bsns_year"] == 2020) & (FIN["reprt_code"] == "11014"))]


def test_report_share_counts_only_reports_usable_at_the_decision():
    te = pd.DataFrame({"code": ["000001", "000002", "000003", "000004", "000005", "000006"]})
    end = {"q2": pd.Timestamp("2020-06-30"), "q3": pd.Timestamp("2020-09-30"), "old": pd.Timestamp("2020-03-31") - pd.Timedelta(days=91)}
    filed = pd.Timestamp("2020-11-13")
    first = pd.DataFrame([("c1", end["q3"], "000001", filed), ("c2", end["q2"], "000002", filed), ("c2", end["q3"], "000002", filed),
                          ("c3", end["q3"], "000003", filed), ("c4", end["old"], "000004", pd.Timestamp("2020-03-30")),
                          ("c5", end["q2"], "000005", pd.Timestamp("2020-08-14")), ("c5", end["q3"], "000005", pd.Timestamp(D)),
                          ("c9", end["q3"], "000009", filed)], columns=["corp_code", "end", "code", "first_dt"])
    seen, late = kr_decision_cutoff(pd.Timestamp("2020-11-16")), kr_decision_cutoff(pd.Timestamp("2020-12-02"))
    fin = pd.DataFrame([("c1", 2020, "11014", seen), ("c2", 2020, "11012", seen), ("c3", 2020, "11014", late), ("c4", 2019, "11011", seen),
                        ("c5", 2020, "11012", seen)], columns=["corp_code", "bsns_year", "reprt_code", "bt_available_at"])
    # 1 있음 · 2 앞 분기 값만 있음 · 3 판단 뒤에야 쓸 수 있음 · 4 오래된 보고서뿐이라 세지 않음 · 5 3분기는 당일 접수라 2분기가 최근 · 6 보고서 없음
    assert L.report_share(te, fin, first, D) == pytest.approx(2 / 4)
    assert L.report_share(te[te["code"] == "000006"], fin, first, D) == 0.0


def test_dry_run_checks_a_past_decision_without_recording(stores):
    root, public = stores
    lines = []
    leaving = sorted(PANEL["code"].unique())[:20]                                    # 판단일부터 거래되지 않는 종목도 판단할 때는 있었다
    later = PANEL[~(PANEL["code"].isin(leaving) & (PANEL["date"] >= "2020-06-01"))]
    r = L.dry_run(root, public, date(2020, 6, 1), loader=lambda d, s, e: later, log=lines.append)
    assert r["te"]["code"].isin(leaving).any()
    assert r["status"] == "ok" and r["records"] == r["universe"] > 0 and r["fresh"] == 1.0 and not (root / "forecast_audit").exists()
    assert len(lines) == 1 and not any(w in lines[0] for w in ("IC", "수익", *r["te"]["code"].head()))


def test_exit_codes_show_a_month_that_was_not_recorded(monkeypatch, capsys):
    def run(status, *extra):
        monkeypatch.setattr(L, "forecast", lambda data_dir, public_dir: {"status": status})
        return L.main(["--forecast", *extra])
    assert [run(s) for s in ("recorded", "already", "not_due", "no_reports", "stale", "late")] == [0, 0, 0, 0, 1, 1]
    assert run("no_reports", "--require-fresh") == 1 and run("recorded", "--require-fresh") == 0
    assert "status=no_reports\n" in capsys.readouterr().out
    monkeypatch.setattr(L, "dry_run", lambda *a: {"status": "no_reports"})
    assert L.main(["--dry-run", "2020-12-01"]) == 1


# ---------- 판정 ----------

def series(values):
    return pd.Series(values, index=pd.date_range("2027-01-04", periods=len(values), freq="30D"), dtype=float)


def test_verdict_uses_only_the_first_24_decisions():
    good, noise = 0.03, np.tile([0.02, -0.02], 30)
    first = good + noise[:24]
    assert J.judge(series(first[:23]))["passed"] is None and "판단 23번" in J.report(series(first[:23]))
    r = J.judge(series(first))
    assert r["passed"] is True and r["mean"] == pytest.approx(0.03) and "통과" in J.report(series(first))
    assert J.judge(series([*first, *[-1.0] * 12])) == r                              # 나중 판단이 결과를 바꾸지 않는다
    bad = J.judge(series([*(noise[:24] / 10 + 0.009), *[1.0] * 12]))
    assert bad["passed"] is False and bad["t_nw"] > 1.65                             # 뚜렷해도 0.01에 못 미치면 떨어진다
    weak = series(0.02 + np.tile([0.2, 0.2, -0.2, -0.2], 6))
    assert J.judge(weak)["mean"] == pytest.approx(0.02) and J.judge(weak)["passed"] is False and "확인하지 못함" in J.report(weak)
    assert J.report(series([])) == ""


def test_added_ic_of_live_records_is_the_trials_measure(tmp_path, monkeypatch):
    """정산된 실전 기록에서 재는 값이 시험의 '뺀 IC'와 같은 계산인지, 세 모델이 모두 정산된 판단만 세는지."""
    (tmp_path / PRIVATE_MARKER).write_text("private\n")
    monkeypatch.setattr(F, "BINS", 5)
    entry, later, now = pd.Timestamp("2020-11-02"), pd.Timestamp("2020-12-01"), datetime(2020, 12, 5, tzinfo=UTC)
    p, s = style_panel(entry, n=250)
    h1, h2 = J.KNOWN
    s = pd.DataFrame({"code": s["code"], h1: s["style"], h2: np.random.default_rng(5).random(len(s)),
                      J.MODEL_ID: s["alpha"].rank(pct=True) + s["style"].rank(pct=True)})
    ledger, lines = ForecastLedger(tmp_path), []

    def record(model_id, day):
        cut = kr_decision_cutoff(day).to_pydatetime()
        ledger.record_many([ForecastRecord(
            forecast_id=f"{day.date()}:{model_id}:{c}", created_at_utc=cut - timedelta(hours=9), decision_time_utc=cut, model_id=model_id, ticker=c,
            data_cutoff_utc=cut - timedelta(hours=9), target_definition_id="RET_21D", holding_period_sessions=lf.H, score=float(v), rank_pct=float(k))
            for c, v, k in zip(s["code"], s[model_id], s[model_id].rank(pct=True))])

    def settle():
        lf.settle(tmp_path, now, loader=lambda d, a, b: p, log=lines.append)
    for m in (h1, h2, J.MODEL_ID):                                                   # 아직 정산 전인 다음 판단
        record(m, later)
    record(h1, entry)
    record(h2, entry)
    settle()
    assert J.added_ic(p, ledger).empty and "뺀 IC" not in " ".join(lines)
    record(J.MODEL_ID, entry)
    settle()
    ic = J.added_ic(p, ledger)
    assert ic.index.tolist() == [entry] and lines[-1] == J.report(ic) and "(판단 1번)" in lines[-1]
    x = build_targets(p, horizons=(lf.H,)).query("date == @entry")[["date", "code", "ret"]]
    x = x.merge(features_at(p, x[["date", "code"]].assign(decision_time_utc=kr_decision_cutoff(entry)))[["date", "code", *F.STYLE]]).merge(s)
    t = F.neutral_ic(x, [J.MODEL_ID], (*F.STYLE, h1, h2)).iloc[0]
    assert ic.iloc[0] == pytest.approx(t["neutral"]) and t["ic"] - t["neutral"] > 0.1 < ic.iloc[0]        # 규모·변동성이 만든 몫은 빠진다
    assert len(M.CONTROLS) == len((*F.STYLE, h1, h2)) and M.CONTROLS[:3] == F.STYLE
