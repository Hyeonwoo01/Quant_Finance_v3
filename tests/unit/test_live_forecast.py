"""실전 예측 기록: 그달 첫 거래일만, D 09:00 전에만, D−2 종가가 없으면 기록 안 함, 정산과 요약. 합성 데이터."""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from collectors.fsc_krx import provider_available_at
from core.calendar_align import kr_decision_cutoff
from evaluation import factor_neutral as F
from evaluation.forecast_audit import ForecastLedger, ForecastRecord
from evaluation.portfolio_eval import outcome_return
from evaluation.targets import build_targets
from feature_store.price_features import row_features
from orchestration import live_forecast as lf
from orchestration.krx_daily import published_sessions, sessions_between
from storage.visibility import PRIVATE_MARKER
from tests.unit.test_walkforward import synth_panel

UTC = timezone.utc
PANEL = synth_panel(n_codes=60)


def upto(day):
    return lambda d, s, e, **kw: PANEL[PANEL["date"] <= pd.Timestamp(day)]


def test_next_decision_is_first_session_of_month():
    assert lf.next_decision(datetime(2020, 10, 30, 12, tzinfo=UTC)) == (date(2020, 11, 2), True)   # 금요일 밤 KST
    assert lf.next_decision(datetime(2020, 11, 2, 1, tzinfo=UTC)) == (date(2020, 11, 3), False)    # 장 시작 뒤
    assert lf.two_sessions_before(date(2020, 11, 2)) == date(2020, 10, 29)


def test_due_starts_when_the_close_it_needs_can_be_collected(monkeypatch, capsys):
    """예약이 늦어 D−1 오전에 돌면 수집기도 D−2 종가를 받지 않는다. 그때 시도하면 늘 실패하므로, 차례는 수집기가 그 종가를 받기 시작할 때부터다."""
    days = sessions_between(date(2025, 12, 1), date(2027, 1, 10))
    firsts = [d for prev, d in zip(days, days[1:]) if prev.month != d.month]
    assert len(firsts) == 13 and firsts[-1] == date(2027, 1, 4)
    for d in firsts:
        need = lf.two_sessions_before(d)
        ready = provider_available_at(need)
        early = ready - timedelta(minutes=1)
        assert lf.next_decision(early) == (d, False) and published_sessions(early, 1) < [need]
        assert lf.next_decision(ready) == (d, True) and published_sessions(ready, 1) == [need]
        assert lf.next_decision(kr_decision_cutoff(d).to_pydatetime()) == (d, True)          # D 08:30까지 이어진다

    def check(*at):
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(*at, tzinfo=UTC)
        monkeypatch.setattr(lf, "datetime", Clock)
        assert lf.main(["--check"]) == 0
        return capsys.readouterr().out
    assert check(2026, 12, 30, 1, 45) == "due=false\ndecision=2027-01-04\n"                 # 12-30 10:45 KST (12-29 종가 전)
    assert check(2026, 12, 30, 15, 5) == "due=true\ndecision=2027-01-04\n"


def test_forecast_records_once_before_open_and_settles(tmp_path):
    (tmp_path / PRIVATE_MARKER).write_text("private\n")
    now = datetime(2020, 10, 30, 12, tzinfo=UTC)
    r = lf.forecast(tmp_path, now, loader=upto("2020-10-30"), log=lambda s: None, clock=lambda: now)
    assert r["status"] == "recorded" and r["records"] == 2 * r["universe"]
    f = ForecastLedger(tmp_path).forecasts()
    assert {x.model_id for x in f} == {"H1_ens_price_v1", "H2_mlp_price_v1"}
    assert all(x.data_cutoff_utc <= x.decision_time_utc and x.score is not None for x in f)
    assert lf.forecast(tmp_path, now, loader=upto("2020-10-30"), log=lambda s: None, clock=lambda: now)["status"] == "already"
    # 장 시작(11-02 09:00 KST = 00:00 UTC) 뒤에 만든 기록은 장부가 거부 (다른 디렉터리에서)
    late = tmp_path / "late"
    late.mkdir()
    (late / PRIVATE_MARKER).write_text("private\n")
    r_late = lf.forecast(late, now, loader=upto("2020-10-30"), log=lambda s: None,
                         clock=lambda: datetime(2020, 11, 2, 0, 30, tzinfo=UTC))
    assert r_late["status"] == "late" and ForecastLedger(late).forecasts() == []
    ticks = iter([now, datetime(2020, 11, 2, 0, 1, tzinfo=UTC)])                    # 학습 중에 장이 열린 경우
    assert lf.forecast(late, now, loader=upto("2020-10-30"), log=lambda s: None, clock=lambda: next(ticks))["status"] == "late"
    with pytest.raises(ValueError, match="소급 기록 금지"):                         # 장부 자체도 거부 (이중 장치)
        ForecastLedger(late).record_many([ForecastRecord(
            forecast_id="x", created_at_utc=datetime(2020, 11, 2, 0, 30, tzinfo=UTC),
            decision_time_utc=datetime(2020, 11, 1, 23, 30, tzinfo=UTC),
            data_cutoff_utc=datetime(2020, 10, 30, 4, tzinfo=UTC), ticker="000001", model_id="m",
            target_definition_id="RET_21D", holding_period_sessions=21)])
    s = lf.settle(tmp_path, datetime(2020, 12, 20, tzinfo=UTC), loader=upto("2020-12-30"), log=lambda s: None)
    assert s["settled_dates"] == 1
    summ = lf.summary(ForecastLedger(tmp_path))
    assert set(summ["model"]) == {"H1_ens_price_v1", "H2_mlp_price_v1"} and summ["ic"].notna().all()


def test_halted_and_delisted_stocks_stay_in_live_results(tmp_path):
    """청산 전에 거래정지·상장폐지된 종목을 성적에서 빼면 손실이 사라진다. 진입일에 거래가 없던 종목만 뺀다."""
    (tmp_path / PRIVATE_MARKER).write_text("private\n")
    now = datetime(2020, 10, 30, 12, tzinfo=UTC)
    lf.forecast(tmp_path, now, loader=upto("2020-10-30"), log=lambda s: None, clock=lambda: now)
    ledger = ForecastLedger(tmp_path)
    m = "H1_ens_price_v1"
    order = [f.ticker for f in sorted((f for f in ledger.forecasts() if f.model_id == m), key=lambda f: -f.rank_pct)]
    halted, delisted, no_entry = order[:3]
    entry, exit_ = pd.Timestamp("2020-11-02"), pd.Timestamp("2020-12-01")
    p = PANEL[~((PANEL["code"] == delisted) & (PANEL["date"] >= "2020-11-16"))].copy()
    stop = ((p["code"] == halted) & (p["date"] >= "2020-11-16")) | ((p["code"] == no_entry) & (p["date"] == entry))
    p.loc[stop, ["open", "volume"]] = 0
    settle = lambda t, day: lf.settle(tmp_path, t, loader=lambda d, s, e: p[p["date"] <= day], log=lambda s: None)
    # 청산일 자료는 받았지만 아직 정답을 쓸 수 없는 때: 상장폐지 종목만 먼저 정산하지 않는다
    assert settle(datetime(2020, 12, 2, 6, tzinfo=UTC), "2020-12-02")["settled_dates"] == 0 and ledger.evaluations() == []
    assert settle(datetime(2020, 12, 5, tzinfo=UTC), "2020-12-03")["settled_dates"] == 1
    ev = {e["forecast_id"].split(":")[2]: e for e in ledger.evaluations() if f":{m}:" in e["forecast_id"]}
    assert all(ev[c]["realized_return"] is None for c in (halted, delisted, no_entry))
    o = p.set_index(["code", "date"])["open"]
    c = p[p["date"] <= exit_].groupby("code")["close"].last()
    for code in (halted, delisted):                                                # 마지막 가격으로 평가 (기업행위 없음)
        assert ev[code]["marked_return"] == pytest.approx(c[code] / o[code, entry] - 1)
    assert ev[no_entry]["marked_return"] is None and ev[no_entry]["flags"]["entry_no_trade"]
    s = lf.summary(ledger).set_index("model").loc[m]
    assert (s["n"], s["marked"], s["no_entry"], s["unsettled"]) == (len(order) - 1, 2, 1, 0)
    r = pd.Series({k: e["marked_return"] if e["realized_return"] is None else e["realized_return"] for k, e in ev.items()},
                  dtype=float).drop(no_entry)
    top = [k for i, k in enumerate(order) if 1 - i / len(order) > 1 - lf.TOP and k != no_entry]
    assert halted in top and s["top_minus_all"] == pytest.approx(r[top].mean() - r.mean())


def style_panel(entry, n=600, seed=0):
    """시가총액·변동성이 종목마다 다른 시세. entry부터는 작고 덜 흔들리는 종목이 더 오르고(style), 그와 무관하게 고른
    10%도 더 오른다(alpha). 판단 때 아직 모르는 entry 하루 전부터 시가총액이 크게 바뀐 종목을 섞는다."""
    rng = np.random.default_rng(seed)
    days = [pd.Timestamp(d) for d in sessions_between(date(2019, 9, 2), date(2020, 12, 4))]
    codes, held = [f"{i:06d}" for i in range(n)], np.array([d >= entry for d in days])[:, None]
    size, vol = rng.permutation(n) / n, rng.permutation(n) / n
    style, alpha = (1 - size) * (1 - vol), (rng.permutation(n) < n // 10).astype(float)
    drift = held * (0.5 * style + 0.15 * alpha) / lf.H
    close = 45_000 * np.exp(np.cumsum(drift + (0.004 + 0.02 * vol) * rng.normal(size=(len(days), n)), axis=0))
    base = np.vstack([np.full(n, 45_000.0), close[:-1]])
    known = np.array([d < days[days.index(entry) - 1] for d in days])[:, None]
    shares = np.exp(12 + 5 * size) * np.where(known | (rng.random(n) < 0.5), 1.0, 100.0)
    p = pd.DataFrame({"date": np.repeat(days, n), "code": np.tile(codes, len(days)), "open": base.ravel(), "close": close.ravel(),
                      "base": base.ravel(), "volume": 1_000_000, "mktcap": (shares * close).ravel(), "market": "KOSPI", "factor": 1.0,
                      "bt_available_at": np.repeat([kr_decision_cutoff(days[min(i + 2, len(days) - 1)]) for i in range(len(days))], n)})
    p["high"], p["low"], p["value"] = p[["open", "close"]].max(axis=1), p[["open", "close"]].min(axis=1), p["volume"] * p["close"]
    return p, pd.DataFrame({"code": codes, "style": style, "alpha": alpha + rng.random(n) * 1e-3})


def test_live_results_separate_style_from_stock_selection(tmp_path):
    """소형주·저변동성만 고른 모델은 유니버스보다 많이 벌어도 비슷한 종목보다는 벌지 못한 것으로 나와야 한다."""
    (tmp_path / PRIVATE_MARKER).write_text("private\n")
    entry, prev2 = pd.Timestamp("2020-11-02"), pd.Timestamp("2020-10-29")
    p, scores = style_panel(entry)
    halted, delisted, no_entry, gone, hole = "000000", "000001", "000002", "000003", "000004"
    p = p[~(((p["code"] == delisted) & (p["date"] >= "2020-11-16")) | ((p["code"] == gone) & (p["date"] >= entry))
            | ((p["code"] == hole) & (p["date"] == entry)))].copy()
    p.loc[((p["code"] == halted) & (p["date"] >= "2020-11-16")) | ((p["code"] == no_entry) & (p["date"] == entry)), ["open", "volume"]] = 0
    cut, ledger = kr_decision_cutoff(entry).to_pydatetime(), ForecastLedger(tmp_path)
    ledger.record_many([ForecastRecord(
        forecast_id=f"{entry.date()}:{m}:{c}", created_at_utc=cut - timedelta(hours=9), decision_time_utc=cut,
        data_cutoff_utc=cut - timedelta(hours=9), ticker=c, model_id=m, target_definition_id="RET_21D", holding_period_sessions=lf.H,
        score=float(v), rank_pct=float(r)) for m in ("style", "alpha") for c, v, r in zip(scores["code"], scores[m], scores[m].rank(pct=True))])
    for d in ("2020-12-04", "2020-12-07"):                           # 아직 정산할 때가 아닌 판단: 시세의 마지막 날, 시세가 없는 다음 날
        nxt = kr_decision_cutoff(pd.Timestamp(d)).to_pydatetime()
        ledger.record_many([ForecastRecord(
            forecast_id=f"{d}:style:000005", created_at_utc=nxt - timedelta(hours=9), decision_time_utc=nxt,
            data_cutoff_utc=nxt - timedelta(hours=9), ticker="000005", model_id="style", target_definition_id="RET_21D",
            holding_period_sessions=lf.H, score=1.0, rank_pct=1.0)])
    lines = []
    assert lf.settle(tmp_path, datetime(2020, 12, 5, tzinfo=UTC), loader=lambda d, s, e: p, log=lines.append)["settled_dates"] == 1
    # 남은 6건: 전날까지만 거래된 종목 2 + 판단일 시세만 빠진 종목 2(자료를 확인할 일) + 아직 정산할 때가 아닌 판단 2
    assert lines[0].endswith("남은 예측 6건 (판단일 전에 시세가 끝나 살 수 없던 종목 2건 포함)")
    s = lf.summary(ledger).set_index("model")
    assert s.loc["style", "top_minus_all"] > 0.15 and abs(s.loc["style", "top_minus_peer"]) < 0.03
    assert s.loc["alpha", "top_minus_peer"] > 0.1 and abs(s.loc["alpha", "top_minus_all"] - s.loc["alpha", "top_minus_peer"]) < 0.03
    assert "비슷한 종목 대비" in lines[-1] and "규모·변동성 쏠림" in lines[-1]
    # 저장한 값: 판단 때 알던 D−2의 시가총액·변동성으로 묶은 평균. 뒤에 바뀐 시가총액은 쓰지 않는다
    known = row_features(p[p["date"] <= prev2]).query("date == @prev2")[["code", *F.STYLE]]
    g = build_targets(p, horizons=(lf.H,)).query("date == @entry").merge(known, on="code").reset_index(drop=True)
    r = outcome_return(g).to_numpy()
    pool = (g["code"] != no_entry).to_numpy()                       # 거래정지·상장폐지는 평가 손익으로 넣고 살 수 없던 종목만 뺀다
    ev = {e["forecast_id"].split(":", 1)[1]: e["peer_return"] for e in ledger.evaluations()}
    want = F.peer_mean(g, r, pool)
    for m in ("style", "alpha"):
        assert [ev[f"{m}:{c}"] for c in g["code"]] == pytest.approx(want)
    assert want[pool].mean() == pytest.approx(r[pool].mean())       # 그래서 두 초과수익의 차이가 규모·변동성 쏠림의 몫이 된다


def test_missed_forecast_exits_nonzero(monkeypatch):
    """기록하지 못한 채 성공으로 끝나면 워크플로가 초록이라 빠진 달을 모른다."""
    def run(status, *extra):
        monkeypatch.setattr(lf, "forecast", lambda data_dir: {"status": status})
        return lf.main(["--forecast", *extra])
    assert [run(s) for s in ("recorded", "already", "not_due", "stale", "late")] == [0, 0, 0, 0, 1]
    assert run("stale", "--require-fresh") == 1 and run("recorded", "--require-fresh") == 0


def test_workflow_steps_that_pipe_to_tee_use_pipefail():
    """GitHub의 기본 셸에는 pipefail이 없어 "python … | tee"에서 python이 실패해도 단계가 성공한다."""
    for p in (Path(__file__).parents[2] / ".github" / "workflows").glob("*.yml"):
        s = p.read_text(encoding="utf-8")
        assert "| tee" not in s or "shell: bash" in s, p.name


def test_stale_data_or_not_due_records_nothing(tmp_path):
    (tmp_path / PRIVATE_MARKER).write_text("private\n")
    now = datetime(2020, 10, 30, 12, tzinfo=UTC)
    r = lf.forecast(tmp_path, now, loader=upto("2020-10-28"), log=lambda s: None, clock=lambda: now)   # 10-29 종가 없음
    assert r["status"] == "stale" and ForecastLedger(tmp_path).forecasts() == []
    r2 = lf.forecast(tmp_path, datetime(2020, 10, 20, 12, tzinfo=UTC), loader=upto("2020-10-20"), log=lambda s: None)
    assert r2["status"] == "not_due"
    early = datetime(2020, 10, 30, 1, 45, tzinfo=UTC)                                       # 첫 거래일 판단이지만 10-29 종가를 받기 전
    assert lf.forecast(tmp_path, early, loader=None, log=lambda s: None, clock=lambda: early)["status"] == "not_due"


def test_dry_run_computes_without_recording(tmp_path):
    (tmp_path / PRIVATE_MARKER).write_text("private\n")
    lines = []
    gone = PANEL["code"].isin(sorted(PANEL["code"].unique())[:5]) & (PANEL["date"] >= "2020-11-02")       # 판단일에 상장폐지
    r = lf.dry_run(tmp_path, date(2020, 11, 2), log=lines.append,
                   loader=lambda d, s, e: PANEL[~gone & (PANEL["date"] <= "2020-12-30")])
    assert r["scores_ok"] and r["fresh"] == 1.0 and r["universe"] > 0
    assert r["settled"] + r["gone"] == 2 * r["universe"] and r["unsettled"] == r["gone"] > 0 == r["no_peer"]   # 정산까지 해 본다
    assert len(lines) == 2 and not any(w in " ".join(lines) for w in ("Rank IC", "%/판단"))         # 성적은 출력하지 않는다
    assert not (tmp_path / "forecast_audit").exists()
    r = lf.dry_run(tmp_path, date(2020, 11, 2), loader=upto("2020-11-30"), log=lambda s: None)     # 아직 정답이 없는 판단일
    assert (r["settled"], r["unsettled"], r["gone"]) == (0, 2 * r["universe"], 0)
