"""새 모델 시험(1·2단계): 합격 기준을 적힌 대로 적용하는지, 심어 둔 실적 효과를 찾는지, 떨어지면 마지막 구간을 보지 않는지. 합성 데이터."""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from core.calendar_align import dart_available_at
from evaluation import change_model as M
from evaluation import factor_neutral as F
from evaluation.experiment_registry import ExperimentRegistry
from evaluation.select_candidates import trials
from feature_store import change_features as C
from storage.visibility import PRIVATE_MARKER
from tests.unit.test_factor_neutral import cross_sections, style_panel, tradable


def dev(mean=0.02, t=3.0, segments=(0.01, 0.01, 0.01), base=0.0, conservative=0.0, stress=-0.5):
    return {"neutral": {"mean": mean, "t_nw": t}, "segments": dict(zip(M.SEGMENTS, segments)),
            "blend_minus_h1": {"base": base, "conservative": conservative, "stress": stress}}


def judged(v, after=0.02):
    asked = []

    def look(m):
        asked.append(m)
        return {"mean": after, "t_nw": 1.0, "n": 23}
    r = M.judge({"chg_avg": v}, look)
    return r["models"]["chg_avg"]["pass"], bool(asked), r["chosen"]


def test_all_four_conditions_are_needed():
    assert judged(dev()) == (True, True, "chg_avg")
    assert judged(dev(mean=0.01, t=2.5, base=-0.01, conservative=-0.01), after=0.01) == (True, True, "chg_avg")      # 경계값은 통과
    for bad in (dict(mean=0.0099), dict(t=2.49), dict(segments=(0.03, 0.03, 0.0)), dict(base=-0.0101), dict(conservative=-0.0101),
                dict(mean=float("nan")), dict(segments=(0.03, float("nan"), 0.03)), dict(base=float("nan"))):
        assert judged(dev(**bad)) == (False, False, None), bad                  # 떨어지면 마지막 구간을 계산하지도 않는다
    assert judged(dev(), after=0.0099) == (False, True, None)
    two = M.judge({"chg_avg": dev(mean=0.02), "chg_ridge": dev(mean=0.03)}, lambda m: {"mean": 0.02, "t_nw": 1.0, "n": 23})
    assert two["chosen"] == "chg_ridge"


def test_measured_ic_excludes_what_h1_and_h2_already_know(monkeypatch):
    monkeypatch.setattr(F, "BINS", 5)
    p = tradable(cross_sections(n_dates=30, n=500))
    p["date"] = p["date"].map(dict(zip(sorted(p["date"].unique()), pd.bdate_range("2018-01-02", periods=30, freq="21B"))))
    rng = np.random.default_rng(3)
    p[M.H1], p[M.H2] = p["style"] + p["x"], p["style"]                          # H1은 이미 x를 안다
    fresh = rng.uniform(size=len(p))
    p["ret"] = p["ret"] + 0.05 * (fresh - 0.5)
    p["same"], p["new"] = p["x"] + p["style"], fresh
    out = M.measure(p, ["same", "new"])
    assert out["same"]["style_neutral"]["mean"] > 0.05 and abs(out["same"]["neutral"]["mean"]) < 0.02
    assert out["new"]["neutral"]["mean"] > 0.06 and out["new"]["neutral"]["t_nw"] > 4
    by_date = pd.Series(out["new"]["series"]["neutral"], index=pd.to_datetime(out["new"]["series"]["dates"]))
    assert by_date.index.year.max() == 2020 and np.isnan(out["new"]["segments"]["2022~2024-09"])
    for k, years in (("2018~2019", (2018, 2019)), ("2020~2021", (2020, 2021))):
        assert out["new"]["segments"][k] == pytest.approx(by_date[by_date.index.year.isin(years)].mean(), abs=1e-5)
    x = out["new"]["portfolio"]["base"]
    assert out["new"]["blend_minus_h1"]["base"] == pytest.approx(x["blend"]["ann_net"] - x["h1"]["ann_net"]) and x["blend"] != x["alone"]


def world(effect, seed=0, event_effect=0.0):
    """분기 보고서의 이익 변화 z가 접수 뒤 60세션 동안 수익률을 effect만큼 끌고 가는 시세와 보고서.
    희석 공시를 낸 종목은 그 뒤 120세션 동안 날마다 event_effect만큼 덜 오른다."""
    panel = style_panel(n_codes=130, start=date(2017, 1, 2), end=date(2021, 3, 31), seed=seed)
    panel["shares"], rng = 1e6, np.random.default_rng(seed + 1)
    days, codes = pd.DatetimeIndex(sorted(panel["date"].unique())), sorted(panel["code"].unique())
    drift = pd.DataFrame(0.0, index=days, columns=codes)
    fin, first = [], []
    for y in range(2017, 2021):
        for reprt, end, filed in (("11013", f"{y}-03-31", f"{y}-05-15"), ("11012", f"{y}-06-30", f"{y}-08-14"), ("11014", f"{y}-09-30", f"{y}-11-13")):
            z, i = rng.normal(size=len(codes)), days.searchsorted(pd.Timestamp(filed), side="right")
            drift.iloc[i:i + 60] += effect * z
            for c, v in zip(codes, z):
                amt = {f"{k}_{n}": x for k in ("op_income", "net_income") for n, x in (("amt", 50 * v), ("prev", 0.0), ("cum", 50 * v), ("prev_cum", 0.0))}
                fin.append({"corp_code": f"c{c}", "stock_code": c, "bsns_year": y, "reprt_code": reprt, "fs_div": "CFS", "assets_amt": 1000.0,
                            "bt_available_at": dart_available_at(date.fromisoformat(filed)), **amt})
                first.append((f"c{c}", pd.Timestamp(end), c, pd.Timestamp(filed)))
    filings = []
    for c in codes:
        for i in sorted(rng.choice(len(days) - 130, size=3, replace=False)):
            filings.append((c, "convertible", "dilution", days[i], dart_available_at(days[i].date())))
            drift.iloc[i + 1:i + 121, codes.index(c)] -= event_effect
        filings.append((c, "buyback", "payout", days[(37 * int(c)) % (len(days) - 5)], dart_available_at(days[(37 * int(c)) % (len(days) - 5)].date())))
    add = drift.cumsum().stack().rename("add").rename_axis(["date", "code"])
    level = np.exp(panel.join(add, on=["date", "code"])["add"])
    before = np.exp(panel.join(drift.cumsum().shift(1, fill_value=0.0).stack().rename("b").rename_axis(["date", "code"]), on=["date", "code"])["b"])
    for col, k in (("open", before), ("high", level), ("low", before), ("close", level), ("base", before), ("mktcap", level), ("value", level)):
        panel[col] = panel[col] * k
    panel["high"], panel["low"] = panel[["open", "close"]].max(axis=1), panel[["open", "close"]].min(axis=1)
    return (panel, pd.DataFrame(fin), pd.DataFrame(first, columns=["corp_code", "end", "code", "first_dt"]),
            pd.DataFrame(filings, columns=["code", "event", "signal", "first_dt", "bt_available_at"]))


@pytest.fixture
def light(monkeypatch, tmp_path):
    """H1·H2의 학습은 다른 시험에서 확인하므로 여기서는 가벼운 Ridge로 바꾸고, 폴드마다 몇 번 예측하는지 센다."""
    (tmp_path / PRIVATE_MARKER).write_text("private\n")
    real, used = F.fit_predict, []

    def cheap(m, train, test, feats, target):
        used.append((m, test["date"].min()))
        return real("ridge", train, test, feats[:{"ridge": 13, "gbm": 9, "mlp": 6}[m]], target)
    monkeypatch.setattr(F, "fit_predict", cheap)
    monkeypatch.setattr(F, "BINS", 3)
    monkeypatch.setattr(M, "SEGMENTS", {"2019": (2019, 2019)})                    # 합성 시세의 검증 구간은 2019-04~11뿐이다
    return tmp_path, used


def use(monkeypatch, fin, first, filings, missing=()):
    monkeypatch.setattr(M, "load_fin_hist", lambda public, links: fin)
    monkeypatch.setattr(C, "load_first_filings", lambda public, links: first)
    monkeypatch.setattr(C, "load_filings", lambda public, links: filings)
    monkeypatch.setattr(M, "missing_months", lambda public: {"B": list(missing), "I001": []})


def go(tmp_path, monkeypatch, effect, stage=1, event_effect=0.0):
    panel, *tables = world(effect, event_effect=event_effect)
    use(monkeypatch, *tables)
    seen = {}

    def loader(data_dir, start, end):
        seen["end"] = end
        return panel[panel["date"] <= pd.Timestamp(end)]
    kw = dict(loader=loader, registered_first=date(2018, 4, 2), first_test=date(2018, 7, 2), vault_start=date(2019, 12, 2),
              last_decision=date(2020, 11, 30), log=lambda s: None)
    return M.run(tmp_path, tmp_path, stage, **kw), kw, seen


def remember(tmp_path, out, after=None):
    """재현과 대조할 기록. after = 마지막 구간의 기록 (사전 등록 평가)."""
    ic = {m: x["ic"] for m, x in out["change_model"]["replay"]["dev"].items()}
    if after:
        ExperimentRegistry(tmp_path).record({"kind": M.V.KIND, "vault": {"results": {m: {"model": m, "metrics": {"ic_mean": v}} for m, v in after.items()}}})
    ExperimentRegistry(tmp_path).record({"target_definition_id": "RET_21D", "feature_schema_version": "price_v1", "metrics": {m: {"ic_mean": v} for m, v in ic.items()},
                                         "universe": {"liquidity_pct": 0.2, "min_history": 252, "every_sessions": 21}, "fold_definition": {"first_test": "2016-01-01"}})


@pytest.mark.filterwarnings("ignore:invalid value encountered")
def test_planted_earnings_effect_is_found_and_the_last_period_is_opened_once(light, monkeypatch):
    tmp_path, used = light
    out, kw, seen = go(tmp_path, monkeypatch, effect=0.004)
    c = out["change_model"]
    assert c["verdict"] is None and "결론을 내지 않는다" in M.report(out)        # 기록과 대조할 수 없으면 판정하지 않는다
    assert all(d < pd.Timestamp("2019-12-02") for _, d in used)                  # 그때는 마지막 구간도 보지 않는다
    assert c["last"] == "2019-10-02"                                             # 11-04 판단은 12-03에 청산하므로 개발 구간에서 뺀다
    assert c["dev"]["chg_avg"]["neutral"]["mean"] > 0.05 and c["parts"]["s_oi_change"]["neutral"]["t_nw"] > 2
    assert abs(c["parts"]["s_share_growth"]["neutral"]["mean"]) < 0.02 or np.isnan(c["parts"]["s_share_growth"]["neutral"]["mean"])

    remember(tmp_path, out)
    c = M.run(tmp_path, tmp_path, 1, **kw)["change_model"]
    assert c["verdict"] is None and not any(x["same"] for x in c["replay"]["after"].values())     # 마지막 구간의 재현도 대조한다
    remember(tmp_path, out, after={m: x["ic"] for m, x in c["replay"]["after"].items()})
    n = len(used)
    out = M.run(tmp_path, tmp_path, 1, **kw)
    v = out["change_model"]["verdict"]
    assert v["chosen"] in M.TRIALS[1] and v["models"][v["chosen"]]["after_stat"]["mean"] > 0.05
    late = [d for _, d in used[n:] if d >= pd.Timestamp("2019-12-02")]
    assert len(late) == 3                                                       # 두 모델이 통과해도 한 번만 예측한다 (모델 3개 × 폴드 1개)
    assert out["series"].keys() == set(M.TRIALS[1]) and out["prior_trials_same_target"] == 6        # 실행마다 시행 2개
    assert {t["model"] for t in trials(ExperimentRegistry(tmp_path).all())} == set(M.TRIALS[1])     # 후보 선택 집계에도 들어간다
    text = M.report(out)
    assert "합격" in text and "전자공시시스템" in text and "000001" not in text
    assert seen["end"] == F.calendar(F.KR_VENUE).session_offset(pd.Timestamp("2020-11-30"), 21).date()


@pytest.mark.filterwarnings("ignore:invalid value encountered")
def test_without_an_effect_the_last_period_stays_closed(light, monkeypatch):
    tmp_path, used = light
    remember(tmp_path, go(tmp_path, monkeypatch, effect=0.0)[0])
    used.clear()
    out, _, _ = go(tmp_path, monkeypatch, effect=0.0)
    v = out["change_model"]["verdict"]
    assert v["chosen"] is None and all(r["after"] is None for r in v["models"].values())
    assert used and all(d < pd.Timestamp("2019-12-02") for _, d in used)
    assert "계산하지 않음" in M.report(out)


@pytest.fixture
def replayed(light, monkeypatch):
    """H1·H2 재현 대조는 위의 1단계 시험에서 확인하므로, 2단계 시험에서는 늘 맞는 것으로 둔다."""
    monkeypatch.setattr(F, "recorded_ic", lambda records: {(k, m): 0.0 for k in ("dev", "after") for m in (M.H1, M.H2)})
    monkeypatch.setattr(F, "REPRO_TOL", 1.0)
    return light[0]


@pytest.mark.filterwarnings("ignore:invalid value encountered")
def test_stage_two_is_one_trial_compared_with_the_same_first_model(replayed, monkeypatch):
    c1 = go(replayed, monkeypatch, effect=0.004)[0]["change_model"]
    out = go(replayed, monkeypatch, effect=0.004, stage=2)[0]
    c = out["change_model"]
    assert out["models"] == ["chg_ridge_ev"] and out["features"][-2:] == ["dilution", "payout"] and set(out["series"]) == {"chg_ridge_ev"}
    assert out["prior_trials_same_target"] == 2 + 1                                # 1단계 2개 + 2단계 1개
    old, new = (c["dev"][m]["neutral"]["mean"] for m in ("chg_ridge", "chg_ridge_ev"))
    assert old == c1["dev"]["chg_ridge"]["neutral"]["mean"]                       # 비교 대상은 1단계와 같은 점수다
    assert c["gain"]["dev"]["chg_ridge_ev"]["mean"] == pytest.approx(new - old)
    assert set(c["verdict"]["models"]) == {"chg_ridge_ev"}                         # 이미 판정한 1단계 모델은 다시 판정하지 않는다
    passed = "chg_ridge_ev" if c["verdict"]["models"]["chg_ridge_ev"]["pass"] else None
    assert passed and c["verdict"]["chosen"] == M.final_choice(passed, c["gain"]["dev"])


def test_the_simpler_model_stays_unless_the_gain_is_clear():
    # 효과가 없어도 평균은 우연히 높게 나올 수 있으므로 짝지은 차이의 t로 정한다
    for t, chosen in ((3.0, "chg_ridge_ev"), (1.66, "chg_ridge_ev"), (1.65, "chg_ridge"), (-2.0, "chg_ridge"), (float("nan"), "chg_ridge")):
        assert M.final_choice("chg_ridge_ev", {"chg_ridge_ev": {"mean": 0.002, "t_nw": t}}) == chosen
    assert M.final_choice(None, {"chg_ridge_ev": {"mean": 0.1, "t_nw": 9.0}}) == "chg_ridge"            # 네 기준에서 떨어지면 바꾸지 않는다


@pytest.mark.filterwarnings("ignore:invalid value encountered")
def test_stage_two_adopts_planted_filing_effect(replayed, monkeypatch):
    out = go(replayed, monkeypatch, effect=0.004, stage=2, event_effect=0.004)[0]
    c = out["change_model"]
    assert c["verdict"]["chosen"] == "chg_ridge_ev" and c["parts"]["s_dilution"]["neutral"]["mean"] > 0.05
    assert c["gain"]["dev"]["chg_ridge_ev"]["mean"] > 0.02 and "after" in c["gain"]
    assert "2단계" in M.report(out) and "chg_ridge_ev − chg_ridge" in M.report(out)


def test_stage_two_waits_for_the_complete_filing_list(light, monkeypatch):
    panel, *tables = world(0.0)
    use(monkeypatch, *tables, missing=["2024-05"])
    with pytest.raises(RuntimeError, match="다 받지 못해"):
        M.run(light[0], light[0], 2, loader=lambda d, s, e: panel, log=lambda s: None)


def test_ridge_learns_only_from_dates_with_quarterly_signals(monkeypatch):
    days = pd.bdate_range("2015-01-05", "2018-12-31", freq="21B")
    rng = np.random.default_rng(0)
    s = pd.concat([pd.DataFrame({"date": d, "code": [f"{i:06d}" for i in range(30)], "ret": rng.normal(size=30), "label_available_at": d + pd.Timedelta(days=33),
                                 **{k: rng.normal(size=30) for k in C.SIGNALS}}) for d in days], ignore_index=True)
    s["label_available_at"] = s["label_available_at"].dt.tz_localize("UTC")
    seen = []

    def spy(model, train, test, feats, target):
        seen.append((model, train["date"].min(), train["date"].max(), feats))
        return test[["date", "code"]].assign(score=0.0)
    monkeypatch.setattr(M, "fit_predict", spy)
    monkeypatch.setattr(F, "predict", lambda sample, folds, log, placebo: sample.assign(**{M.H1: 1.0 * sample.index, M.H2: -1.0 * sample.index}))
    folds = M.make_folds(s["date"], first_test=M.FIRST_TEST, vault_start=date(2019, 1, 1), embargo_sessions=M.EMBARGO_SESSIONS)
    p, _ = M.score(s, [], folds, M.TRIALS[1], lambda x: None)
    (model, lo, hi, feats), = seen
    assert model == "ridge" and feats == list(C.SIGNALS) and lo >= pd.Timestamp("2016-06-01")
    assert hi + pd.Timedelta(days=33) < pd.Timestamp("2018-01-01")               # 정답이 나온 표본만
    assert p["date"].min() >= pd.Timestamp("2018-01-01") and {"chg_avg", "chg_ridge"} <= set(p)


def test_check_prints_counts_without_returns(light, monkeypatch):
    tmp_path, _ = light
    panel, *tables = world(0.0)
    use(monkeypatch, *tables, missing=["2015-01", "2015-02"])                                        # 점검은 다 모이기 전에도 볼 수 있다
    panel.loc[(panel["code"] == "000003") & (panel["date"] >= "2019-01-02"), "shares"] *= 1.5       # 증자 한 건
    i = panel.index[(panel["code"] == "000004") & (panel["date"] == "2019-03-04")]
    panel.loc[i, "factor"] = 0.9                                                                     # 상장이 없는 권리락
    panel = panel[(panel["code"] != "000005") | (panel["date"] < "2020-01-02")]                      # 상장폐지
    details = {}
    kw = dict(loader=lambda d, s, e: panel, vault_start=date(2019, 12, 2), last_decision=date(2020, 11, 30))
    df, _ = M.load(tmp_path, tmp_path, 2, details=details, **kw)
    assert df.loc[df["code"] == "000005", "delisted"].all() and not df.loc[df["code"] == "000003", "delisted"].any()
    text = M.check(df.drop(columns=[c for c in df if c.startswith("ret")]), details)
    assert "dropped" in text and "IC" not in text and "000003" not in text and "판단일" in text
    assert "받지 못한 달: {'B': 2}" in text and "convertible" in text and "payout" in text
    assert len(details["audit"]) == M.AUDIT_DAYS and all(n > 400 and bad == 0 for _, n, bad in details["audit"])

    monkeypatch.setattr(M, "AUDIT_DAYS", 12)
    for name in ("earnings_at", "recent_filers"):                                # 아직 접수되지 않은 보고서나 공시를 쓰면 검사가 잡는다
        honest = getattr(C, name)
        with monkeypatch.context() as leak:
            leak.setattr(C, name, lambda t, day, cutoff: honest(t, day, cutoff + pd.Timedelta(days=30)))
            M.load(tmp_path, tmp_path, 2, details=details, **kw)
        assert sum(bad for _, _, bad in details["audit"]) > 0, name
