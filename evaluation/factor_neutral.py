"""소형주·저변동성 효과를 뺀 예측력 (가이드 7-8: 요인 노출로 설명되는 수익을 실력으로 보고하지 않는다).

    python -m evaluation.factor_neutral --data-dir private_data

질문: H1(ens)·H2(mlp)의 예측력은 "작은 종목·덜 흔들리는 종목이 더 오른다"는 알려진 효과를 다시 찾은 것인가, 빼도 남는가.

- **예측은 고치지 않고 재현한다.** 모델·피처·폴드·embargo가 Vault 사전 등록과 같고, 기록된 Rank IC와 대조한다.
  새 모델이나 전략을 고르지 않으므로 다중검정의 시행 수에 넣지 않는다 (기록의 kind = factor_neutral).
- **구간:** dev = 개발 구간의 검증 폴드 (2016-01 ~ 2024-10). 후보를 고르는 데 쓴 구간이라 숫자가 후하다.
  after = 2024-11-01 ~ 2026-09-28. 후보를 고정한 뒤의 구간이고, 2026-11-24 Vault 평가 뒤 개발 데이터가 됐다 (가이드 8-5).
  후보를 다시 판정하지 않는다. 그 뒤 판단일은 새 검증 구간이라 쓰지 않는다.
- **빼는 방법:** 판단일마다 점수 순위와 수익률 순위를 통제 변수에 회귀하고 남은 부분끼리 상관을 잰다 (neutral).
  통제 변수는 시가총액 10분위마다 다시 63일 변동성 10분위로 나눈 100칸과, 시가총액·63일·21일 변동성 각각의 10분위와 순위다.
  직선이 아니라 칸으로 빼므로 비선형 관계와 두 효과의 상호작용도 함께 빠진다.
- **나누는 방법:** 원래 IC = 통제 변수로 설명되는 부분 + 나머지(rest). 설명된 비율은 1 − rest / IC다.
- **점검용 모델 (이름_sv):** 같은 모델에 시가총액·변동성 세 피처만 준 것. 후보가 아니다. 통제가 완전하면 이 모델의
  나머지는 0이어야 하므로, 여기에 남은 값은 칸으로 다 빼지 못하고 샌 양이다. 원래 모델이 이보다 더 남겨야 다른 피처의
  예측력이다. 두 모델의 IC와 수익의 차이는 다른 피처 10개가 더한 몫이다.
- **수익:** Long-only 상위 10%의 비용 후 초과수익 = 스타일(시가총액·변동성이 비슷한 종목들의 평균 − 유니버스 평균)
  + 현금 + 종목 선택(보유 종목 − 비슷한 종목들의 평균) − 비용. 시장·소형주·저변동성 수익률로 회귀한 알파도 낸다.

판정 (2026-12-22, 실제 시세의 결과를 보기 전에 적음):
  0. 재현 점검: 원래 IC가 기록된 값과 0.002 이내. 벗어나면 다른 예측을 잰 것이므로 결론을 내지 않는다.
  1. 통제 점검: 점검용 모델의 rest가 그 모델 원래 IC의 10% 이하 (dev). 넘으면 결론을 내지 않고 통제부터 고친다.
  2. 순위 예측력: 구간마다 neutral 평균의 NW t > 1.65이고 (Vault 채택 기준 3과 같은 문턱), rest가 점검용 모델의 rest보다
     크면(차이의 NW t > 1.65) 남은 것으로 본다. 두 번째 조건은 합성 시세로 미리 돌려 보고 넣었다: 규모·변동성 효과만 있는
     시장에서도 새는 양 때문에 neutral의 t가 2.5까지 나왔고, 차이의 t는 0.1을 넘지 않았다 (시드 3개 × 모델 2개).
  3. 수익: 구간마다 base 비용에서 (종목 선택 − 비용) 평균의 95% 블록 부트스트랩 하한 > 0이면 남은 것으로 본다. 비용을 모두
     종목 선택이 부담한다고 보는 엄격한 기준이다.
  after는 판단일이 23개라 작은 효과를 확인할 힘이 없다. after에서 못 넘은 것은 효과가 없다는 증거가 아니다.
출력은 모델 성능 요약뿐이다 (시세·종목별 값 없음).
"""
import argparse
import time
from datetime import date

import numpy as np
import pandas as pd

from core.calendar_align import KR_VENUE, calendar
from engines.prediction_engine import combine, fit_predict
from evaluation import portfolio_eval
from evaluation import vault_eval as V
from evaluation.costs import SCENARIOS
from evaluation.costs import VERSION as COST_VERSION
from evaluation.experiment_registry import ExperimentRegistry, data_snapshot_id
from evaluation.metrics import rank_ic
from evaluation.run_experiment import ATTRIBUTION
from evaluation.statistical_tests import block_bootstrap_ci, nw_t
from evaluation.walkforward import make_folds, split
from feature_store.price_features import FEATURE_VERSION, FEATURES
from feature_store.price_panel import load_price_panel

KIND = "factor_neutral"
TARGET = "RET_21D"
FIRST_TEST = date(2016, 1, 1)
LAST_DECISION = date(2026, 9, 28)          # Vault 평가의 마지막 판단일
SIZE, VOL, VOL_SHORT = "log_mktcap", "vol_63", "vol_21"
STYLE = (SIZE, VOL, VOL_SHORT)
LIQ, MOM = ("log_adv_21", "turnover_21"), ("mom_252_21", "mom_21")
CONTROLS = {"size": (SIZE,), "vol": (VOL, VOL_SHORT), "size_vol": STYLE,
            "size_vol_liq": STYLE + LIQ, "size_vol_liq_mom": STYLE + LIQ + MOM}
MAIN = "size_vol"                          # 판정에 쓰는 통제. 나머지는 참고
PEERS = {"peer": CONTROLS[MAIN], "peer_size": CONTROLS["size"], "peer_vol": CONTROLS["vol"]}
BINS = 10
PLACEBO = "_sv"
MODELS = tuple(name for _, name, _ in V.CANDIDATES)
REPRO_TOL, LEAK_MAX, T_MIN = 0.002, 0.1, 1.65
PER_YEAR = 252 / V.H


# ---------- 통제 변수 빼기 ----------

def _bin(x: pd.Series, n: int = None) -> pd.Series:
    """순위로 나눈 n분위 (0부터). 값이 없으면 -1."""
    return np.floor((x.rank(method="first") - 1) * (n or BINS) / max(int(x.notna().sum()), 1)).fillna(-1).astype(int)


def design(g: pd.DataFrame, cols) -> np.ndarray:
    """한 판단일의 통제 행렬: 변수마다 10분위 더미와 순위, 시가총액과 변동성은 10×10 칸 더미까지."""
    groups = [_bin(g[c]) for c in cols]
    if SIZE in cols and VOL in cols:
        size = _bin(g[SIZE])
        groups.append(size * (BINS + 1) + g[VOL].groupby(size).transform(_bin))
    dummies = [pd.get_dummies(b).to_numpy(dtype=float) for b in groups]
    ranks = (g[list(cols)].rank(pct=True) - 0.5).fillna(0.0).to_numpy()
    return np.column_stack([np.ones(len(g)), *dummies, ranks])


def _corr(a: np.ndarray, b: np.ndarray) -> float:
    if len(a) < 20 or a.std() < 1e-9 or b.std() < 1e-9:
        return float("nan")
    return float(np.corrcoef(a, b)[0, 1])


def neutral_ic(p: pd.DataFrame, scores, cols) -> pd.DataFrame:
    """판단일·점수마다: ic(원래 Rank IC), rest(통제 변수로 설명되지 않는 부분, ic와 같은 단위), neutral(점수와 수익률
    양쪽에서 통제 변수를 뺀 순위 상관), r2(점수 순위 중 통제 변수로 설명되는 비율), neutral_size1~5(시가총액 5분위 안)."""
    rows = []
    for d, g in p.groupby("date"):
        ok = g["ret"].notna().to_numpy()
        Y = g.loc[ok, [*scores, "ret"]].rank()
        Y = ((Y - Y.mean()) / Y.std(ddof=0)).to_numpy()
        Z = design(g, cols)[ok]                                   # 칸은 판단 시점의 유니버스 전체로 나눈다
        coef, _, k, _ = np.linalg.lstsq(Z, Y, rcond=None)
        E, n = Y - Z @ coef, len(Y)
        dof = (n - 1) / (n - k) if n > k else float("nan")        # 칸이 많을수록 우연히 설명되는 몫을 되돌린다
        size5 = _bin(g[SIZE], 5).to_numpy()[ok]
        ret, ret_e = Y[:, -1], E[:, -1]
        for j, s in enumerate(scores):
            e = E[:, j]
            rows.append({"date": d, "score": s, "ic": float(np.mean(Y[:, j] * ret)), "rest": float(np.mean(e * ret) * dof),
                         "neutral": _corr(e, ret_e), "r2": float(1 - np.mean(e * e) * dof),
                         **{f"neutral_size{q + 1}": _corr(e[size5 == q], ret_e[size5 == q]) for q in range(5)}})
    return pd.DataFrame(rows)


def _stat(x) -> dict:
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    return {"mean": float(x.mean()) if len(x) else float("nan"), "t_nw": nw_t(x, 1),
            "ci95": list(block_bootstrap_ci(x, block=V.BOOT_BLOCK)), "n": len(x)}


def summarize_ic(t: pd.DataFrame) -> dict:
    out = {}
    for s, g in t.groupby("score"):
        out[s] = {"ic": _stat(g["ic"]), "neutral": _stat(g["neutral"]), "rest": _stat(g["rest"]),
                  "explained_share": float(1 - g["rest"].mean() / g["ic"].mean()), "score_r2": float(g["r2"].mean()),
                  **{f"{k}_by_year": {int(y): round(float(v), 4) for y, v in g.groupby(g["date"].dt.year)[k].mean().items()}
                     for k in ("ic", "neutral")},
                  "neutral_by_size": [round(float(g[f"neutral_size{q}"].mean()), 4) for q in range(1, 6)]}
    return out


# ---------- 포트폴리오 초과수익 나누기 ----------

def peer_mean(g: pd.DataFrame, r: np.ndarray, pool: np.ndarray, cols=STYLE) -> np.ndarray:
    """한 판단일의 종목마다 통제 변수가 비슷한 종목들의 평균 손익. 평균은 pool인 종목으로만 내고 값은 모든 종목에 붙인다.
    실전 정산(orchestration.live_forecast)도 이 함수를 쓴다."""
    Z = design(g, cols)
    return Z @ np.linalg.lstsq(Z[pool], r[pool], rcond=None)[0]


def style_benchmark(p: pd.DataFrame) -> tuple:
    """모델과 상관없는 부분. (종목마다 시가총액·변동성이 비슷한 종목들의 평균 손익 peer와 두 변수의 백분위, 판단일마다
    유니버스 평균과 요인 수익률). 평균은 모두 진입할 수 있는 종목으로 낸다 (portfolio_eval의 기준과 같음).
    peer_size·peer_vol은 시가총액만, 변동성만 비슷한 종목들의 평균이다 (설명용)."""
    pct = p.groupby("date")[[SIZE, VOL]].rank(pct=True)
    stocks = p[["date", "code"]].assign(r=portfolio_eval.outcome_return(p), size_pct=pct[SIZE], vol_pct=pct[VOL])
    pool = portfolio_eval.enterable(p) & np.isfinite(stocks["r"])
    factors = []
    for d, g in p.groupby("date"):
        ok, r = pool[g.index].to_numpy(), stocks.loc[g.index, "r"].to_numpy()
        for name, cols in PEERS.items():
            stocks.loc[g.index, name] = peer_mean(g, r, ok, cols)
        x = stocks.loc[g.index[ok]]
        low_high = {c: x.loc[x[c] <= 0.3, "r"].mean() - x.loc[x[c] > 0.7, "r"].mean() for c in ("size_pct", "vol_pct")}
        factors.append({"date": d, "pool_mean": x["r"].mean(), "small_big": low_high["size_pct"], "low_high_vol": low_high["vol_pct"]})
    return stocks.drop(columns="r"), pd.DataFrame(factors)


def split_excess(res: pd.DataFrame, holdings: list, stocks: pd.DataFrame, factors: pd.DataFrame) -> pd.DataFrame:
    """판단일마다 비용 후 초과수익 = style + cash_drag + selection − cost (정확히 더해진다)."""
    h = pd.concat(holdings).merge(stocks, on=["date", "code"], validate="1:1").merge(factors, on="date")
    w = h["w"]
    parts = pd.DataFrame({"date": h["date"], "w": w, "selection": w * (h["r"] - h["peer"]),
                          **{k.replace("peer", "style"): w * (h[k] - h["pool_mean"]) for k in PEERS},
                          "size_pct": w * h["size_pct"], "vol_pct": w * h["vol_pct"]}).groupby("date").sum()
    parts[["size_pct", "vol_pct"]] = parts[["size_pct", "vol_pct"]].div(parts["w"], axis=0)
    out = res[["date", "cost", "net", "bench", "excess"]].merge(factors, on="date").merge(parts.reset_index(), on="date", validate="1:1")
    out["cash_drag"] = -(1 - out["w"]) * out["pool_mean"]
    assert len(out) == len(res) and np.allclose(out["pool_mean"], out["bench"])
    assert np.allclose(out["style"] + out["cash_drag"] + out["selection"] - out["cost"], out["excess"])
    return out


def ols_nw(y: np.ndarray, X: np.ndarray, lags: int = 1) -> tuple:
    """OLS 계수와 Newey-West t (Bartlett 가중, 소표본 자유도 보정)."""
    n, k = X.shape
    inv = np.linalg.inv(X.T @ X)
    b = inv @ X.T @ y
    u = X * (y - X @ b)[:, None]
    s = u.T @ u
    for j in range(1, lags + 1):
        c = u[j:].T @ u[:-j]
        s += (1 - j / (lags + 1)) * (c + c.T)
    return b, b / np.sqrt(np.diag(inv @ s @ inv) * n / (n - k))


def summarize_portfolio(x: pd.DataFrame) -> dict:
    """연 환산은 판단일 평균 × 12 (항목이 그대로 더해지게 복리로 계산하지 않는다)."""
    net_sel = _stat(x["selection"] - x["cost"])
    b, t = ols_nw(x["net"].to_numpy(), np.column_stack([np.ones(len(x)), x[["bench", "small_big", "low_high_vol"]]]))
    year = (x["selection"] - x["cost"]).groupby(pd.to_datetime(x["date"]).dt.year).sum()
    return {**{k: float(x[k].mean() * PER_YEAR) for k in ("excess", "style", "style_size", "style_vol", "cash_drag", "selection", "cost")},
            "excess_t": nw_t(x["excess"], 1), "style_t": nw_t(x["style"], 1), "selection_t": nw_t(x["selection"], 1),
            "selection_net": net_sel["mean"] * PER_YEAR, "selection_net_t": net_sel["t_nw"],
            "selection_net_ci95": [v * PER_YEAR for v in net_sel["ci95"]], "selection_net_by_year": {int(k): round(float(v), 4) for k, v in year.items()},
            "size_pct": float(x["size_pct"].mean()), "vol_pct": float(x["vol_pct"].mean()),
            "alpha": float(b[0] * PER_YEAR), "alpha_t": float(t[0]),
            "beta": dict(zip(("market", "small_big", "low_high_vol"), (float(v) for v in b[1:]))), "periods": len(x)}


# ---------- 예측 재현 ----------

def predict(df: pd.DataFrame, folds: list, log=print, placebo: bool = True) -> pd.DataFrame:
    """폴드마다 H1·H2와 (placebo면) 점검용 모델의 점수를 붙인 검증 표본."""
    parts_needed = sorted({m for _, _, parts in V.CANDIDATES for m in parts})
    out = []
    for f in folds:
        tr, te = split(df, f)
        te = te.copy()
        for tag, feats in (("", FEATURES), (PLACEBO, STYLE))[: 1 + placebo]:
            cache = {m: fit_predict(m, tr, te, list(feats), target="ret") for m in parts_needed}
            for _, name, parts in V.CANDIDATES:
                q = combine([cache[m] for m in parts]) if len(parts) > 1 else cache[parts[0]]
                te[name + tag] = q["score"].to_numpy()
        out.append(te)
        log(f"  폴드 {f.fold_id}: 검증 {f.test_start.date()}~{f.test_end.date()}, 학습 {len(tr):,}행, 검증 {len(te):,}행")
    return pd.concat(out, ignore_index=True)


def recorded_ic(records: list) -> dict:
    """실험 기록에 남은 같은 예측의 Rank IC 평균: {(구간, 모델): 값}."""
    setting = {"liquidity_pct": V.LIQUIDITY_PCT, "min_history": V.MIN_HISTORY, "every_sessions": V.H}
    out = {}
    for r in records:
        if r.get("kind") == V.KIND:
            out.update({("after", x["model"]): x["metrics"]["ic_mean"] for x in r["vault"]["results"].values()})
        elif (r.get("kind") is None and r.get("target_definition_id") == TARGET and r.get("universe") == setting
              and r.get("feature_schema_version") == FEATURE_VERSION and not r.get("train_start")
              and r["fold_definition"].get("first_test") == str(FIRST_TEST)
              and "embargo_unit" not in r["fold_definition"]):               # 판단일 5개를 띄우던 기록만
            out.update({("dev", m): v["ic_mean"] for m, v in r["metrics"].items()})
    return out


# ---------- 판정과 실행 ----------

def judge(periods: dict) -> dict:
    """맨 위 문서에 결과를 보기 전에 적은 규칙."""
    out = {}
    for m in MODELS:
        pl = periods["dev"]["ic"][MAIN][m + PLACEBO]
        leak = pl["rest"]["mean"] / pl["ic"]["mean"]
        same = {k: None if v["recorded_ic"][m] is None else
                bool(abs(v["ic"][MAIN][m]["ic"]["mean"] - v["recorded_ic"][m]) <= REPRO_TOL) for k, v in periods.items()}
        rank = {k: bool(v["ic"][MAIN][m]["neutral"]["t_nw"] > T_MIN and v["beyond_placebo"][m]["rest"]["t_nw"] > T_MIN)
                for k, v in periods.items()}
        money = {k: bool(v["portfolio"][m]["base"]["selection_net_ci95"][0] > 0) for k, v in periods.items()}
        out[m] = {"reproduced": same, "control_leak": float(leak), "control_ok": bool(abs(leak) <= LEAK_MAX), "rank": rank, "money": money}
    return out


def run(data_dir, *, loader=load_price_panel, first_test: date = FIRST_TEST, vault_start: date = V.VAULT_START,
        last_decision: date = LAST_DECISION, log=print) -> dict:
    t0 = time.time()
    end = calendar(KR_VENUE).session_offset(pd.Timestamp(last_decision), V.H).date()      # 마지막 판단의 청산일까지만 읽는다
    panel = loader(data_dir, V.START, end)
    dev_dates, after_dates = V.decision_dates(panel, vault_start)
    df = V.build(panel, dev_dates.append(after_dates))
    del panel
    vault = pd.Timestamp(vault_start)
    dev = df[(df["date"] < vault) & (df["exit_date"] < vault)]                 # 개발 실험처럼 청산이 구간 안에 있는 판단만
    fold = dict(test_months=V.TEST_MONTHS, embargo_sessions=0, embargo_decisions=V.EMBARGO)
    samples = {"dev": (dev, make_folds(dev["date"], first_test=first_test, vault_start=vault_start, **fold)),
               "after": (df, make_folds(df["date"], first_test=vault_start,
                                        vault_start=(after_dates[-1] + pd.Timedelta(days=1)).date(), **fold))}
    log(f"표본 {len(df):,}행, 판단일 {df['date'].nunique()}일 ({time.time() - t0:.0f}초)")
    registry = ExperimentRegistry(data_dir)
    recorded, periods, series = recorded_ic(registry.all()), {}, {}
    names = [m + tag for m in MODELS for tag in ("", PLACEBO)]
    for period, (sample, folds) in samples.items():
        p = predict(sample, folds, log)
        tables = {c: neutral_ic(p, names, cols) for c, cols in CONTROLS.items()}
        benchmark, portfolio, chosen = style_benchmark(p), {m: {} for m in names}, {}
        for m in names:
            for sc in SCENARIOS:
                held = []
                res = portfolio_eval.long_only(p.assign(score=p[m]), h=V.H, top=V.TOP, keep=V.KEEP, notional=V.NOTIONAL,
                                               scenario=sc, holdings=held)
                x = split_excess(res, held, *benchmark)
                portfolio[m][sc.name] = summarize_portfolio(x)
                if sc.name == "base":
                    chosen[m] = x.set_index("date")
        wide = tables[MAIN].pivot(index="date", columns="score", values=["ic", "rest"])
        periods[period] = {
            "first": str(p["date"].min().date()), "last": str(p["date"].max().date()), "dates": int(p["date"].nunique()),
            "ic": {c: summarize_ic(t) for c, t in tables.items()},
            "style_ic": {c: _stat(rank_ic(p, c)) for c in STYLE},             # 소형주·저변동성 효과 자체 (음수 = 작을수록 오름)
            "factor_return": {k: _stat(benchmark[1][k] * PER_YEAR) for k in ("small_big", "low_high_vol")},
            "tilt": {m: {c: float(rank_ic(p, m, c).mean()) for c in STYLE} for m in MODELS},     # 점수와의 순위 상관
            "beyond_placebo": {m: {**{k: _stat(wide[k][m] - wide[k][m + PLACEBO]) for k in ("ic", "rest")},
                                   "excess": _stat(chosen[m]["excess"] - chosen[m + PLACEBO]["excess"])} for m in MODELS},
            "portfolio": portfolio, "recorded_ic": {m: recorded.get((period, m)) for m in MODELS}}
        t = tables[MAIN]
        series[period] = {m: {"dates": [str(d.date()) for d in t.loc[t["score"] == m, "date"]],
                              **{k: t.loc[t["score"] == m, k].round(6).tolist() for k in ("ic", "rest", "neutral")},
                              **{k: chosen[m][k].round(6).tolist() for k in ("style", "selection", "cost")}} for m in MODELS}
        log(f"{period}: 계산 끝 ({time.time() - t0:.0f}초)")
    out = {"kind": KIND, "target_definition_id": TARGET, "data_snapshot_id": data_snapshot_id(data_dir),
           "feature_schema_version": FEATURE_VERSION, "cost_model_version": COST_VERSION,
           "neutral": {"controls": CONTROLS, "main": MAIN, "bins": BINS, "portfolio_version": portfolio_eval.VERSION,
                       "periods": periods, "judgement": judge(periods), "by_decision": series}}
    out["experiment_id"] = registry.record(out)["experiment_id"]
    return out


def report(out: dict) -> str:
    n = out["neutral"]
    lines = [f"소형주·저변동성 효과를 뺀 예측력 {out['experiment_id']} (통제: 시가총액 × 변동성 {n['bins']}×{n['bins']}칸 + 21일 변동성)"]

    def s(x, fmt="+.4f"):
        return f"{x['mean']:{fmt}} (t {x['t_nw']:.2f})"
    for name, v in n["periods"].items():
        lines.append(f"[{name}] 판단일 {v['dates']}개 ({v['first']} ~ {v['last']}) | 변수 자체의 IC: "
                     + ", ".join(f"{c} {s(x)}" for c, x in v["style_ic"].items()) + " | 상·하위 30% 수익률 차이(연): "
                     + ", ".join(f"{k} {s(x, '+.1%')}" for k, x in v["factor_return"].items()))
        for m in MODELS:
            ic, pl, rec = v["ic"][MAIN][m], v["ic"][MAIN][m + PLACEBO], v["recorded_ic"][m]
            lo, hi = ic["neutral"]["ci95"]
            lines.append(f"  {m}: 원래 IC {s(ic['ic'])}, 기록된 값 {'없음' if rec is None else format(rec, '+.4f')} | "
                         "점수와의 순위 상관: " + ", ".join(f"{c} {x:+.2f}" for c, x in v["tilt"][m].items()))
            lines.append(f"    뺀 뒤 IC {s(ic['neutral'])}, 95% [{lo:+.4f}, {hi:+.4f}] | 원래 IC 중 규모·변동성으로 설명된 비율 "
                         f"{ic['explained_share']:.0%}, 나머지 {s(ic['rest'])} | 점수 순위가 규모·변동성으로 설명되는 비율 {ic['score_r2']:.0%}")
            more, own = v["beyond_placebo"][m], v["portfolio"][m + PLACEBO]["base"]
            lines.append(f"    점검용 모델(규모·변동성만): IC {s(pl['ic'])}, 나머지 {s(pl['rest'])}, [base] 비용 후 초과 연 {own['excess']:+.1%}, "
                         f"선택 {own['selection']:+.1%} | 원래 모델 − 점검용: IC {s(more['ic'])}, 나머지 {s(more['rest'])}, "
                         f"비용 후 초과 연 {more['excess']['mean'] * PER_YEAR:+.1%} (t {more['excess']['t_nw']:.2f})")
            lines.append("    통제별 뺀 뒤 IC: " + ", ".join(f"{c} {s(v['ic'][c][m]['neutral'])}" for c in CONTROLS))
            lines.append(f"    연도별 원래 IC {ic['ic_by_year']}")
            lines.append(f"    연도별 뺀 뒤 IC {ic['neutral_by_year']}")
            lines.append(f"    시가총액 5분위별 뺀 뒤 IC (작은 종목부터) {ic['neutral_by_size']}")
            for sc, r in v["portfolio"][m].items():
                lo, hi = r["selection_net_ci95"]
                lines.append(f"    [{sc}] 비용 후 초과 연 {r['excess']:+.1%} (t {r['excess_t']:.2f}) = 스타일 {r['style']:+.1%} (t {r['style_t']:.2f}) "
                             f"+ 현금 {r['cash_drag']:+.1%} + 종목 선택 {r['selection']:+.1%} (t {r['selection_t']:.2f}) − 비용 {r['cost']:.1%} | "
                             f"선택 − 비용 {r['selection_net']:+.1%} (t {r['selection_net_t']:.2f}), 95% [{lo:+.1%}, {hi:+.1%}] | "
                             f"요인 회귀 알파 {r['alpha']:+.1%} (t {r['alpha_t']:.2f})")
            r = v["portfolio"][m]["base"]
            lines.append(f"    보유 종목 평균 위치: 시가총액 백분위 {r['size_pct']:.0%}, 변동성 백분위 {r['vol_pct']:.0%} (50%가 유니버스 평균) | "
                         "회귀 계수 " + ", ".join(f"{k} {b:+.2f}" for k, b in r["beta"].items()))
            lines.append(f"    [base] 스타일 몫: 시가총액만으로 {r['style_size']:+.1%}, 변동성만으로 {r['style_vol']:+.1%}, 함께 {r['style']:+.1%} | "
                         f"연도별 선택 − 비용 {r['selection_net_by_year']}")
    lines.append("판정 (결과를 보기 전에 정한 규칙):")
    for m, j in n["judgement"].items():
        ok = "충분" if j["control_ok"] else "부족 → 결론 보류"
        same = ", ".join(f"{k} {'기록 없음' if x is None else '일치' if x else '다름 → 결론 보류'}" for k, x in j["reproduced"].items())
        mark = lambda d: ", ".join(f"{k} {'남음' if x else '확인 안 됨'}" for k, x in d.items())
        lines.append(f"  {m}: 재현 {same} | 통제 {ok} (점검용 모델에 남은 비율 {j['control_leak']:.0%}) | 순위 예측력 {mark(j['rank'])} | 수익 {mark(j['money'])}")
    lines.append(ATTRIBUTION)
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data-dir", required=True)
    args = ap.parse_args(argv)
    print(report(run(args.data_dir)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
