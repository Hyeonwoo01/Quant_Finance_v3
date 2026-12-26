"""H3 실전 기록의 판정 (가이드 8-5 'H3의 실전 판정 규칙', 첫 기록 전인 2026-12-26에 적음).

- 재는 값은 시험(evaluation/change_model.py)과 같은 '이미 아는 것을 뺀 IC'다: 판단일마다 점수 순위와 수익률 순위 양쪽에서
  시가총액·변동성과 실전에 기록된 H1·H2 점수를 빼고, 남은 것끼리의 상관을 잰다 (factor_neutral.neutral_ic).
- 세 모델의 기록이 모두 정산된 판단만 센다. 처음 24번으로 한 번 판정하고, 나중 판단을 더해 결과를 바꾸지 않는다.
- 그 전의 값은 보고만 한다.
"""
import pandas as pd

from core.calendar_align import kr_decision_cutoff
from evaluation.factor_neutral import STYLE, _stat, neutral_ic
from evaluation.forecast_audit import ForecastLedger
from feature_store.price_features import features_at

MODEL_ID = "H3_chg_ridge_v1"
KNOWN = ("H1_ens_price_v1", "H2_mlp_price_v1")
DECISIONS, IC_MIN, T_MIN = 24, 0.01, 1.65


def added_ic(panel: pd.DataFrame, ledger: ForecastLedger) -> pd.Series:
    """판단일 → H1·H2와 시가총액·변동성을 뺀 H3의 IC. 세 모델이 모두 정산된 판단만 낸다 (판단일 순)."""
    result = {e["forecast_id"]: e["realized_return"] for e in ledger.evaluations()}
    t = pd.DataFrame([(f.decision_day, f.ticker, f.model_id, f.score, f.forecast_id in result, result.get(f.forecast_id))
                      for f in ledger.forecasts() if f.model_id in (*KNOWN, MODEL_ID)],
                     columns=["date", "code", "model", "score", "settled", "ret"]).astype({"settled": bool, "ret": float})
    models = t[t["settled"]].groupby("date")["model"].nunique()
    t = t[t["date"].isin(models.index[models == len(KNOWN) + 1])]
    if t.empty:
        return pd.Series(dtype=float)
    p = t.pivot(index=["date", "code"], columns="model", values="score").dropna().reset_index()
    p = p.merge(t.loc[t["model"] == MODEL_ID, ["date", "code", "ret"]], on=["date", "code"], validate="1:1")
    recent = panel[panel["date"] >= p["date"].min() - pd.Timedelta(days=365)]          # 변동성은 63일까지만 쓴다
    grid = p[["date", "code"]].assign(decision_time_utc=p["date"].map({d: kr_decision_cutoff(d) for d in p["date"].unique()}))
    p = p.merge(features_at(recent, grid)[["date", "code", *STYLE]], on=["date", "code"], validate="1:1")
    return neutral_ic(p, [MODEL_ID], (*STYLE, *KNOWN)).set_index("date")["neutral"].sort_index()


def judge(ic: pd.Series) -> dict:
    """처음 24번의 평균과 NW t. 24번이 차기 전에는 passed가 None이다."""
    s = _stat(ic.iloc[:DECISIONS])
    return {"n": min(len(ic), DECISIONS), "mean": s["mean"], "t_nw": s["t_nw"],
            "passed": bool(s["mean"] >= IC_MIN and s["t_nw"] > T_MIN) if len(ic) >= DECISIONS else None}


def report(ic: pd.Series) -> str:
    """정산 로그에 남길 한 줄. 세 모델이 모두 정산된 판단이 아직 없으면 빈 글."""
    if ic.empty:
        return ""
    r = judge(ic)
    head = f"{MODEL_ID}: 시가총액·변동성과 H1·H2 점수를 뺀 IC 평균 {r['mean']:+.4f}"
    if r["passed"] is None:
        return f"{head} (판단 {r['n']}번). 판정은 {DECISIONS}번이 정산되면 한 번 한다. 지금 값은 참고만 한다"
    return (f"{head} (처음 {DECISIONS}번, NW t {r['t_nw']:.2f}) → {'통과' if r['passed'] else '확인하지 못함'} "
            f"(기준: 평균 {IC_MIN} 이상이고 t {T_MIN} 초과)")
