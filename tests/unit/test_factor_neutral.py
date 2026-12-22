"""소형주·저변동성 효과를 뺀 예측력: 심어 둔 효과만 빠지는지, 초과수익이 정확히 나뉘는지, 예측을 그대로 재현하는지. 합성 데이터."""
import hashlib
from datetime import date

import numpy as np
import pandas as pd
import pytest

from core.calendar_align import kr_decision_cutoff
from evaluation import factor_neutral as F
from evaluation import portfolio_eval, vault_eval
from evaluation.costs import SCENARIOS
from evaluation.experiment_registry import ExperimentRegistry
from evaluation.select_candidates import trials
from evaluation.statistical_tests import nw_t
from orchestration.krx_daily import sessions_between
from storage.visibility import PRIVATE_MARKER


def cross_sections(n_dates=60, n=1000, seed=0):
    """판단일마다 종목 n개. 수익률 = 시장 + 규모·변동성의 비선형 효과(상호작용 포함, 크기는 달마다 다름) + 무관한 신호 x + 잡음."""
    rng = np.random.default_rng(seed)
    parts = []
    for d in pd.bdate_range("2016-01-04", periods=n_dates, freq="21B"):
        size, vol, x = rng.uniform(size=(3, n))
        style = 1.5 * (1 - size) ** 2 - 1.5 * vol ** 3 + 1.5 * (1 - size) * (1 - vol)
        parts.append(pd.DataFrame({
            "date": d, "code": [f"{i:06d}" for i in range(n)], "log_mktcap": 20 + 5 * size, "vol_63": 0.01 + 0.05 * vol,
            "vol_21": 0.01 + 0.05 * np.clip(vol + rng.normal(0, 0.1, n), 0, 1.5), "style": style, "x": x,
            "ret": rng.normal(0, 0.05) + rng.normal(0.02, 0.02) * style + 0.05 * (x - 0.5) + rng.normal(0, 0.1, n)}))
    return pd.concat(parts, ignore_index=True)


def test_only_the_controlled_effects_are_removed():
    p = cross_sections()
    p["mixed"] = p["style"] + p["x"]
    p["low_vol"] = -p["vol_63"]
    out = F.summarize_ic(F.neutral_ic(p, ["style", "x", "mixed", "low_vol"], F.CONTROLS["size_vol"]))
    # 규모·변동성만으로 만든 점수: 원래 IC는 크지만 빼고 나면 0 (직선이 아닌 관계와 상호작용까지 빠진다)
    assert out["style"]["ic"]["mean"] > 0.1 and abs(out["style"]["rest"]["mean"]) < 0.005
    assert out["style"]["explained_share"] > 0.95 and out["style"]["score_r2"] > 0.97
    # 무관한 신호: 그대로 남는다 (수익률의 잡음이 줄어 조금 커진다)
    assert out["x"]["neutral"]["mean"] == pytest.approx(out["x"]["ic"]["mean"], abs=0.01) and out["x"]["ic"]["mean"] > 0.06
    assert abs(out["x"]["explained_share"]) < 0.1 and out["x"]["score_r2"] < 0.02
    # 섞인 점수: 남는 몫이 무관한 신호의 몫과 같다
    assert out["mixed"]["neutral"]["mean"] == pytest.approx(out["x"]["neutral"]["mean"], abs=0.01)
    assert 0.3 < out["mixed"]["explained_share"] < 0.9
    # 통제하지 않은 효과는 빠지지 않는다: 규모만 빼면 저변동성 효과가 남는다
    size_only = F.summarize_ic(F.neutral_ic(p, ["low_vol"], F.CONTROLS["size"]))
    assert size_only["low_vol"]["neutral"]["mean"] > 0.05 > 0.02 > abs(out["low_vol"]["rest"]["mean"])


def test_missing_controls_get_their_own_group():
    p = cross_sections(n_dates=12, n=400)
    p.loc[p.index % 10 == 0, "vol_63"] = np.nan
    p.loc[p.index % 7 == 0, "ret"] = np.nan
    t = F.neutral_ic(p, ["x"], F.CONTROLS["size_vol"])
    assert t[["ic", "rest", "neutral", "r2"]].notna().all().all() and len(t) == 12


def tradable(p):
    """포트폴리오 평가에 필요한 열. 거래정지·상장폐지·상한가·용량 부족을 조금씩 섞는다."""
    p = p.assign(entry_open=45_000.0, market="KOSPI", entry_no_trade=False, entry_limit_up=False, exit_no_trade=False,
                 exit_limit_down=False, no_exit_row=False, ret_delist=np.nan, ret_mark=np.nan, log_adv_21=np.log(1e11))
    i = p.index
    p.loc[i % 97 == 0, "entry_limit_up"] = True
    p.loc[i % 89 == 0, "log_adv_21"] = np.log(1e6)
    p.loc[i % 83 == 0, ["exit_no_trade", "ret", "ret_mark"]] = [True, np.nan, -0.2]
    p.loc[i % 379 == 0, ["no_exit_row", "ret", "ret_mark"]] = [True, np.nan, np.nan]       # 마지막 종가도 없음 → −100%
    return p


def test_excess_return_splits_into_style_and_selection():
    p = tradable(cross_sections(n_dates=48, n=700))
    benchmark, got = F.style_benchmark(p), {}
    for score in ("style", "x"):
        held = []
        res = portfolio_eval.long_only(p.assign(score=p[score]), h=21, keep=0.2, scenario=SCENARIOS[0], holdings=held)
        x = F.split_excess(res, held, *benchmark)            # 항목의 합이 초과수익과 같은지는 함수 안에서 확인한다
        assert len(x) == len(res) == p["date"].nunique()
        got[score] = F.summarize_portfolio(x)
    style, alpha = got["style"], got["x"]
    assert style["style"] > 0.2 and abs(style["selection"]) < 0.05 and style["selection_net_ci95"][0] < 0
    assert style["size_pct"] < 0.3 and style["vol_pct"] < 0.4                 # 작고 덜 흔들리는 종목을 들고 있다
    assert alpha["selection"] > 0.1 > 0.05 > abs(alpha["style"]) and alpha["selection_net_ci95"][0] > 0
    assert alpha["size_pct"] == pytest.approx(0.5, abs=0.05)
    assert 0.1 < min(style["style_size"], style["style_vol"]) and max(style["style_size"], style["style_vol"]) < style["style"]
    assert sum(alpha["selection_net_by_year"].values()) == pytest.approx(alpha["selection_net"] * alpha["periods"] / 12, abs=1e-3)
    assert alpha["alpha_t"] > 3 > 1 > style["alpha_t"]                        # 요인 회귀로도 같은 결론


def test_ols_nw_matches_mean_test():
    x = np.random.default_rng(3).normal(0.3, 1, 80)
    b, t = F.ols_nw(x, np.ones((80, 1)))
    assert b[0] == pytest.approx(x.mean()) and t[0] == pytest.approx(nw_t(x, 1) * np.sqrt(79 / 80))


def test_recorded_ic_uses_only_the_same_predictions():
    def rec(ic, **kw):
        r = {"target_definition_id": "RET_21D", "feature_schema_version": "price_v1", "train_start": None,
             "universe": {"liquidity_pct": 0.2, "min_history": 252, "every_sessions": 21},
             "fold_definition": {"first_test": "2016-01-01", "embargo_sessions": 5}, "metrics": {"ens": {"ic_mean": ic}}}
        return {**r, **kw}
    records = [rec(0.0973), rec(0.5, feature_schema_version="price_v2"), rec(0.5, train_start="2016-04-01"),
               rec(0.5, target_definition_id="RET_5D"), rec(0.5, universe={"every_sessions": 5}),
               rec(0.5, fold_definition={"first_test": "2016-01-01", "embargo_sessions": 5, "embargo_unit": "krx_sessions"}),
               {"kind": "vault_evaluation", "vault": {"results": {"H1": {"model": "ens", "metrics": {"ic_mean": 0.0857}}}}},
               {"kind": "factor_neutral", "target_definition_id": "RET_21D"}]
    assert F.recorded_ic(records) == {("dev", "ens"): 0.0973, ("after", "ens"): 0.0857}


def test_leftover_must_exceed_what_the_style_only_model_leaves():
    """규모·변동성만 쓴 점검용 모델만큼만 남았으면 통제에서 샌 것이지 예측력이 아니다."""
    def period(neutral_t, beyond_t, leak=0.03, rec=0.1001, low=0.01):
        ic = lambda rest: {"ic": {"mean": 0.1}, "rest": {"mean": rest}, "neutral": {"t_nw": neutral_t}}
        return {"recorded_ic": dict.fromkeys(F.MODELS, rec),
                "ic": {F.MAIN: {**{m: ic(0.05) for m in F.MODELS}, **{m + F.PLACEBO: ic(0.1 * leak) for m in F.MODELS}}},
                "beyond_placebo": {m: {"rest": {"t_nw": beyond_t}} for m in F.MODELS},
                "portfolio": {m: {"base": {"selection_net_ci95": [low, 0.1]}} for m in F.MODELS}}
    j = F.judge({"dev": period(5, 4), "after": period(2.5, 0.1, low=-0.01)})["ens"]
    assert j["rank"] == {"dev": True, "after": False} and j["money"] == {"dev": True, "after": False}
    assert j["control_ok"] and j["reproduced"] == {"dev": True, "after": True}
    bad = F.judge({"dev": period(5, 4, leak=0.2, rec=0.11)})["ens"]
    assert not bad["control_ok"] and bad["reproduced"] == {"dev": False}
    for t in ((float("nan"), 4), (4, float("nan"))):                          # 값을 못 구했으면 남았다고 하지 않는다
        assert F.judge({"dev": period(*t)})["ens"]["rank"] == {"dev": False}


def style_panel(n_codes=130, start=date(2017, 1, 2), end=date(2021, 3, 31), seed=0):
    """작은 종목·덜 흔들리는 종목이 더 오르고, 종목마다 지속되는 기대수익도 있는 시세."""
    rng = np.random.default_rng(seed)
    days = [pd.Timestamp(d) for d in sessions_between(start, end)]
    t, codes = len(days), [f"{c:06d}" for c in range(n_codes)]
    size, vol = rng.uniform(size=(2, n_codes))
    r = 0.0008 * (0.5 - size) + 0.0008 * (0.5 - vol) + rng.normal(0, 0.0008, n_codes) + (0.008 + 0.03 * vol) * rng.normal(size=(t, n_codes))
    close = 10_000 * np.exp(np.cumsum(r, axis=0))
    base = np.vstack([np.full(n_codes, 10_000.0), close[:-1]])
    volume = rng.integers(1_000, 100_000, size=(t, n_codes))
    cut = [kr_decision_cutoff(days[min(i + 2, t - 1)]) for i in range(t)]
    p = pd.DataFrame({"date": np.repeat(days, n_codes), "code": np.tile(codes, t), "open": (base * np.exp(rng.normal(0, 0.003, (t, n_codes)))).ravel(),
                      "close": close.ravel(), "volume": volume.ravel(), "base": base.ravel(), "bt_available_at": np.repeat(cut, n_codes)})
    p["high"], p["low"] = p[["open", "close"]].max(axis=1), p[["open", "close"]].min(axis=1)
    p["value"], p["mktcap"] = p["volume"] * p["close"], np.tile(np.exp(5 * size), t) * 1e6 * p["close"]
    p["market"], p["factor"], p["ret_cc"] = "KOSPI", 1.0, p["close"] / p["base"] - 1
    return p


@pytest.mark.filterwarnings("ignore:Got `batch_size`")
def test_run_reproduces_the_vault_predictions_without_reading_later_prices(tmp_path, monkeypatch):
    (tmp_path / PRIVATE_MARKER).write_text("private\n")
    monkeypatch.setattr(F, "BINS", 3)                          # 종목이 130개뿐이라 칸을 줄인다
    vault_start, first_test = date(2019, 12, 1), date(2019, 4, 1)
    panel, seen = style_panel(), {}

    def loader(data_dir, start, end):
        seen["end"] = end
        return panel[panel["date"] <= pd.Timestamp(end)]
    sessions = pd.DatetimeIndex(panel["date"].unique())
    after = sessions[sessions >= pd.Timestamp(vault_start)][::21]
    last = after[11]                                           # 패널에는 이 뒤 판단일의 시세도 있다
    assert last < after[-2]
    exit_day = sessions[sessions.get_loc(last) + 21]

    doc = tmp_path / "prereg.md"
    doc.write_text("**상태: 확정 (테스트)**", encoding="utf-8")
    vault = vault_eval.run(tmp_path, loader=lambda d, s, e: panel[panel["date"] <= exit_day], vault_start=vault_start, prereg_path=doc,
                           prereg_sha=hashlib.sha256(doc.read_bytes()).hexdigest(), log=lambda s: None)
    out = F.run(tmp_path, loader=loader, first_test=first_test, vault_start=vault_start, last_decision=last.date(), log=lambda s: None)

    assert seen["end"] == exit_day.date()                      # 마지막 판단의 청산일까지만 읽는다
    dev, aft = out["neutral"]["periods"]["dev"], out["neutral"]["periods"]["after"]
    assert (aft["first"], aft["last"], aft["dates"]) == (str(after[0].date()), str(last.date()), 12)
    assert sessions[sessions.get_loc(pd.Timestamp(dev["last"])) + 21] < pd.Timestamp(vault_start)      # 청산도 개발 구간 안
    for h in ("H1", "H2"):                                     # Vault 평가와 같은 예측, 같은 포트폴리오
        r = vault["vault"]["results"][h]
        assert aft["ic"][F.MAIN][r["model"]]["ic"]["mean"] == pytest.approx(r["metrics"]["ic_mean"], abs=1e-9)
        assert aft["recorded_ic"][r["model"]] == pytest.approx(r["metrics"]["ic_mean"])
        assert aft["portfolio"][r["model"]]["base"]["excess"] == pytest.approx(np.mean(r["series"]["excess_base"]) * 12)
        assert out["neutral"]["judgement"][r["model"]]["reproduced"] == {"dev": None, "after": True}

    registry = ExperimentRegistry(tmp_path)                    # 새 시행이 아니므로 다중검정 집계와 후보 선택에 들어가지 않는다
    assert [r.get("kind") for r in registry.all()] == ["vault_evaluation", "factor_neutral"]
    assert registry.count_trials("RET_21D") == 0 and trials(registry.all()) == []
    text = F.report(out)
    assert "판정" in text and "한국거래소 통계정보" in text and "000001" not in text
