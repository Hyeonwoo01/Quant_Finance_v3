"""실적 변화·주식 수 변화·희석/환원 공시를 쓰는 새 모델(H3 후보)의 시험.

    python -m evaluation.change_model --data-dir private_data --public-dir public_data --check    # 신호만 점검
    python -m evaluation.change_model --data-dir private_data --public-dir public_data [--stage 2]

계획·신호·합격 기준은 가이드 8-5 '재무·공시를 쓰는 새 모델의 시험 계획'에 결과를 보기 전에 적었다. 여기서는 그대로 계산만 한다.
- 1단계 (시행 2개): chg_avg = 네 묶음의 순위 평균(학습 없음), chg_ridge = 같은 신호 다섯 개의 Ridge
- 2단계 (시행 1개): chg_ridge_ev = 1단계에서 뽑힌 chg_ridge에 희석·환원 공시 신호 두 개를 더한 것. 같은 기준으로 판정하고,
  통과해도 짝지은 차이의 t가 1.65보다 클 때만 chg_ridge를 바꾼다. 공시 목록을 빠짐없이 받기 전에는 돌지 않는다
- 재는 값: 판단일마다 점수와 수익률의 순위 양쪽에서 시가총액·변동성과 H1·H2 점수를 뺀 뒤의 상관 (factor_neutral.neutral_ic)
- 합격: 1) 2018-01~2024-09 평균 0.01 이상, NW t 2.5 이상  2) 세 시기 평균이 모두 0보다 큼
        3) H1과 섞은 포트폴리오의 비용 후 연수익률이 H1 혼자보다 1%p 넘게 낮지 않음 (base·conservative)
        4) 2024-11~2026-09 평균 0.01 이상. 1~3을 통과한 모델만 계산하므로, 떨어지면 이 구간의 성적은 보지 않는다
- H1·H2의 점수는 사전 등록과 같은 방법으로 재현하고, 기록된 IC와 0.002 넘게 다르면 결론을 내지 않는다.
--check는 수익률을 쓰지 않는다: 신호가 붙은 비율과 주식 수 규칙이 맞물린 건수를 내고, 판단일 몇 개에서 그 시각까지 공개된
자료만 남기고 다시 계산해도 신호가 같은지 본다.
출력은 비율·건수·모델 성능 요약뿐이다 (시세·종목별 값 없음).
"""
import argparse
import time
from datetime import date

import numpy as np
import pandas as pd

from collectors.opendart_events import missing_months
from core.calendar_align import KR_VENUE, calendar
from engines.prediction_engine import PARAMS, fit_predict
from evaluation import factor_neutral as F
from evaluation import portfolio_eval
from evaluation import vault_eval as V
from evaluation.costs import SCENARIOS
from evaluation.costs import VERSION as COST_VERSION
from evaluation.coverage_report import DELIST_GAP_DAYS
from evaluation.experiment_registry import ExperimentRegistry, data_snapshot_id
from evaluation.metrics import rank_ic
from evaluation.run_experiment import ATTRIBUTION
from evaluation.walkforward import make_folds, split
from feature_store import change_features as C
from feature_store.corp_links import load_links
from feature_store.fundamental_features import load_fin_hist
from feature_store.price_panel import load_price_panel

RIDGES = {"chg_ridge": tuple(C.SIGNALS), "chg_ridge_ev": (*C.SIGNALS, *C.EVENT_SIGNALS)}
TRIALS = {1: ("chg_avg", "chg_ridge"), 2: ("chg_ridge_ev",)}     # 단계마다 새로 시험하는 모델 (시행 수에 넣는다)
STAGE1 = "chg_ridge"                                             # 1단계에서 뽑힌 모델. 2단계에서 다시 계산해 비교한다
H1, H2 = (name for _, name, _ in V.CANDIDATES)
CONTROLS = F.STYLE + (H1, H2)
TRAIN_FROM, FIRST_TEST = date(2016, 6, 1), date(2018, 1, 1)      # 분기 실적 신호가 처음 생기는 때, 첫 검증 판단
EMBARGO_SESSIONS = 5
SEGMENTS = {"2018~2019": (2018, 2019), "2020~2021": (2020, 2021), "2022~2024-09": (2022, 2024)}
IC_MIN, T_MIN, LOSS_MAX = 0.01, 2.5, 0.01
GAIN_T_MIN = 1.65                                                # 2단계 모델로 바꾸려면 1단계 모델보다 이만큼 뚜렷이 나아야 한다
JUDGED_COSTS = ("base", "conservative")
AUDIT_DAYS = 6                                                   # 미래 정보가 섞였는지 다시 계산해 볼 판단일 수


def signals_of(stage: int) -> dict:
    return C.SIGNALS if stage == 1 else {**C.SIGNALS, **C.EVENT_SIGNALS}


def load(data_dir, public_dir, stage: int, *, loader, vault_start: date, last_decision: date, details: dict = None) -> tuple:
    """(판단 표 + 신호, 2024-11 이후 판단일). 마지막 판단의 청산일까지만 읽는다. details를 주면 점검용 자료를 담는다."""
    gaps = {t: len(m) for t, m in missing_months(public_dir).items() if m} if stage == 2 else {}
    if gaps and details is None:
        raise RuntimeError(f"과거 사건 공시 목록을 다 받지 못해 시험하지 않음 (남은 달: {gaps})")
    end = calendar(KR_VENUE).session_offset(pd.Timestamp(last_decision), V.H).date()
    panel = loader(data_dir, V.START, end)
    dev_dates, after_dates = V.decision_dates(panel, vault_start)
    df = V.build(panel, dev_dates.append(after_dates))
    links = load_links(data_dir)
    fin, first = load_fin_hist(public_dir, links), C.load_first_filings(public_dir, links)
    filings = C.load_filings(public_dir, links) if stage == 2 else None
    recent, log = df[df["date"] >= pd.Timestamp(TRAIN_FROM)], []
    df = df.join(C.signals_at(recent, panel, fin, first, filings, log))
    if details is not None:
        codes = np.sort(panel["code"].to_numpy())                               # 신호 계산이 쓰는 종목·날짜 순서의 행 번호 → 종목
        details.update(gaps=gaps, filings=filings, shares=[(codes[row], row, size, what, wait) for row, size, what, wait in log],
                       audit=audit(df.loc[recent.index], list(signals_of(stage)), panel, fin, first, filings))
    last_seen = panel.groupby("code")["date"].max()
    df["delisted"] = df["code"].map(last_seen < panel["date"].max() - pd.Timedelta(days=DELIST_GAP_DAYS))
    return df, after_dates


# ---------- 신호 점검 (수익률을 쓰지 않는다) ----------

def audit(df: pd.DataFrame, signals: list, panel: pd.DataFrame, fin: pd.DataFrame, first: pd.DataFrame, filings: pd.DataFrame = None) -> list:
    """판단일마다 그 시각까지 공개된 자료만 남기고 다시 계산한 신호와 비교: [(판단일, 비교한 값, 다른 값)]."""
    days, out = sorted(df["date"].unique()), []
    for i in sorted(set(np.linspace(0, len(days) - 1, AUDIT_DAYS).round().astype(int))):
        g = df[df["date"] == days[i]]
        cutoff = g["decision_time_utc"].iloc[0]
        again = C.signals_at(g, panel[panel["bt_available_at"] <= cutoff], fin[fin["bt_available_at"] <= cutoff],
                             first[first["first_dt"] < days[i]], None if filings is None else filings[filings["bt_available_at"] <= cutoff])
        same = np.isclose(again[signals].to_numpy(dtype=float), g[signals].to_numpy(dtype=float), rtol=0, atol=1e-9, equal_nan=True)
        out.append((str(pd.Timestamp(days[i]).date()), same.size, int((~same).sum())))
    return out


def check_filings(d: pd.DataFrame, details: dict) -> list:
    f, names = details["filings"], list(C.EVENT_SIGNALS)
    year = d["date"].dt.year
    return [f"과거 사건 공시 목록에서 아직 받지 못한 달: {details['gaps'] or '없음'}",
            f"[새 결정 공시 건수 (정정 제외, 접수 연도)] 종목코드를 모르는 공시 {np.mean(f['code'] == ''):.1%}",
            f.groupby([f["event"], f["first_dt"].dt.year]).size().unstack(fill_value=0).to_string(),
            f"[최근 {C.EVENT_WINDOW.days}일 안에 공시가 있는 종목의 비율]", d[names].groupby(year).mean().round(3).T.to_string(),
            "[나중에 상장폐지된 종목(True)과 생존 종목]", d[names].groupby(d["delisted"]).mean().round(3).T.to_string()]


def check(df: pd.DataFrame, details: dict) -> str:
    d = df[df["date"] >= pd.Timestamp(TRAIN_FROM)]
    has = d[list(C.SIGNALS)].notna()

    def share(by):
        return has.groupby(by).mean().round(2).T.to_string()
    lines = [f"신호 점검: 판단일 {d['date'].nunique()}개, {len(d):,}행 (수익률은 쓰지 않음)", "[달마다 신호가 있는 비율]", share(d["date"].dt.month),
             "[연도마다]", share(d["date"].dt.year), "[나중에 상장폐지된 종목(True)과 생존 종목]", share(d["delisted"])]
    g = d["share_growth"].dropna()
    lines.append(f"주식 수 변화: 1% 넘게 늘어남 {np.mean(g > 0.01):.1%}, 줄어듦 {np.mean(g < -0.01):.1%}, 그 사이 {np.mean(g.abs() <= 0.01):.1%} | "
                 "로그 변화의 분위 " + ", ".join(f"{q:.1%} {v:+.2f}" for q, v in g.quantile([0.001, 0.01, 0.05, 0.5, 0.95, 0.99, 0.999]).items()))
    ev = pd.DataFrame(details["shares"], columns=["code", "row", "size", "what", "wait"])
    size = pd.cut(ev["size"].abs(), [0, 0.01, 0.05, 0.2, np.inf], labels=["1% 이하", "~5%", "~20%", "20% 초과"])
    lines += ["[조정 계수와 주식 수가 맞물린 건수 (계수 −: 분할·권리락, +: 병합. left·split_off는 주식 수 변화)]",
              ev.groupby([ev["what"], np.where(ev["size"] < 0, "−", "+"), size], observed=False).size().unstack().to_string()]
    for what in ("later", "halted"):
        wait = ev.loc[ev["what"] == what, "wait"]
        if len(wait):
            lines.append(f"{what}: 계수에서 주식 수 변화까지 세션 수 중앙값 {wait.median():.0f}, 10~90% {wait.quantile(0.1):.0f}~{wait.quantile(0.9):.0f}, "
                         f"최소 {wait.min()}, 최대 {wait.max()}")
    # 짝이 없어 버린 5% 넘는 계수 가운데, 크기가 맞는 주식 수 변화가 가까이 남아 있는 것 (규칙이 놓친 짝)
    lone, moved = ev[(ev["what"] == "dropped") & (ev["size"].abs() > 0.05)], ev[ev["what"].isin(["left", "split_off"])]
    near = lone.merge(moved, on="code", suffixes=("", "_moved"))
    near["gap"] = near["row"] - near["row_moved"]
    near = near[(near["size"] * near["size_moved"] < 0) & (near["gap"].abs() <= C.LISTING_WAIT)
                & ((near["size"] + near["size_moved"]).abs() <= 0.1 * near["size_moved"].abs() + 0.005)]
    lines += [f"버린 5% 초과 계수 {len(lone)}건 중 앞뒤 {C.LISTING_WAIT}세션 안에 크기가 맞는 주식 수 변화가 남은 것 {near['row'].nunique()}건 (gap = 계수 − 변화, 세션)",
              near.groupby(["what_moved", np.where(near["size"] < 0, "−", "+")])["gap"].describe()[["count", "min", "25%", "50%", "75%", "max"]].to_string()
              if len(near) else ""]
    lines += check_filings(d, details) if details["filings"] is not None else []
    lines += ["[신호끼리의 순위 상관]", C.signed_ranks(d, signals_of(1 if details["filings"] is None else 2)).corr().round(2).to_string(),
              "[그 시각까지 공개된 자료만으로 다시 계산한 신호와 비교]",
              *(f"  {day}: 값 {n:,}개 중 다른 값 {bad:,}개" for day, n, bad in details["audit"]), ATTRIBUTION]
    return "\n".join(lines)


# ---------- 점수와 성적 ----------

def score(sample: pd.DataFrame, registered: list, folds: list, models, log=print) -> tuple:
    """(models의 점수까지 붙인 검증 표본, H1·H2의 원래 IC). registered = 사전 등록과 같은 폴드, folds = 새 Ridge의 폴드."""
    p = F.predict(sample, registered, log, placebo=False)
    ic = {m: float(rank_ic(p, m).mean()) for m in (H1, H2)}
    scored = []
    for f in folds:
        train, test = split(sample, f)
        train = train[train["date"] >= pd.Timestamp(TRAIN_FROM)]
        fitted = {m: fit_predict("ridge", train, test, list(RIDGES[m]), target="ret")["score"].to_numpy() for m in models if m in RIDGES}
        scored.append(test[["date", "code"]].assign(**fitted))
    p = p.merge(pd.concat(scored), on=["date", "code"], validate="1:1")
    return (p.assign(chg_avg=C.average_score(p)) if "chg_avg" in models else p), ic


def pct(p: pd.DataFrame, name: str) -> pd.Series:
    return p.groupby("date")[name].rank(pct=True)


def portfolio(p: pd.DataFrame, s: pd.Series, scenario) -> pd.DataFrame:
    return portfolio_eval.long_only(p.assign(score=s), h=V.H, top=V.TOP, keep=V.KEEP, notional=V.NOTIONAL, scenario=scenario)


def measure(p: pd.DataFrame, models) -> dict:
    """모델마다 원래 IC, 규모·변동성만 뺀 IC, H1·H2까지 뺀 IC(판정에 쓰는 값), 시기별 평균, 포트폴리오."""
    main, style = F.neutral_ic(p, models, CONTROLS), F.neutral_ic(p, models, F.STYLE)
    out = {}
    for m in models:
        t = main[main["score"] == m].set_index("date")
        by_year = t["neutral"].groupby(t.index.year)
        out[m] = {"ic": F._stat(t["ic"]), "style_neutral": F._stat(style.loc[style["score"] == m, "neutral"]), "neutral": F._stat(t["neutral"]),
                  "by_year": {int(y): round(float(v), 4) for y, v in by_year.mean().items()},
                  "segments": {k: float(t.loc[(t.index.year >= a) & (t.index.year <= b), "neutral"].mean()) for k, (a, b) in SEGMENTS.items()},
                  "corr": {c: float(rank_ic(p, m, c).mean()) for c in CONTROLS},
                  "series": {"dates": [str(d.date()) for d in t.index], "neutral": t["neutral"].round(6).tolist()}}
        out[m]["portfolio"], out[m]["blend_minus_h1"] = {}, {}
        for sc in SCENARIOS:
            alone = portfolio(p, p[m], sc)
            blend, h1 = (portfolio_eval.summarize(portfolio(p, s, sc), h=V.H) for s in ((pct(p, H1) + pct(p, m)) / 2, p[H1]))
            out[m]["portfolio"][sc.name] = {"alone": portfolio_eval.summarize(alone, h=V.H), "blend": blend, "h1": h1}
            out[m]["blend_minus_h1"][sc.name] = blend["ann_net"] - h1["ann_net"]
            if sc.name == "base":
                out[m]["excess_base"] = {"dates": [str(d.date()) for d in alone["date"]], "excess_base": alone["excess"].round(6).tolist()}
    return out


def parts(p: pd.DataFrame, signals: dict) -> dict:
    """신호·묶음 하나하나의 성적 (보고만 하고 신호 선택에 쓰지 않는다)."""
    x = pd.concat([p, C.signed_ranks(p, signals).add_prefix("s_"), C.bundle_scores(p).add_prefix("b_")], axis=1)
    names = [f"s_{s}" for s in signals] + [f"b_{b}" for b in C.BUNDLES]
    t = F.neutral_ic(x, names, CONTROLS)
    return {n: {"ic": F._stat(g["ic"]), "neutral": F._stat(g["neutral"])} for n, g in t.groupby("score")}


def judge(dev: dict, after=lambda m: None) -> dict:
    """합격 기준 (가이드 8-5). after(모델)는 앞의 세 기준을 모두 통과한 모델에만 부른다."""
    out = {}
    for m, v in dev.items():
        r = {"clear": bool(v["neutral"]["mean"] >= IC_MIN and v["neutral"]["t_nw"] >= T_MIN),
             "steady": bool(all(x > 0 for x in v["segments"].values())),
             "harmless": bool(all(v["blend_minus_h1"][sc] >= -LOSS_MAX for sc in JUDGED_COSTS)), "after": None}
        if r["clear"] and r["steady"] and r["harmless"]:
            r["after_stat"] = after(m)
            r["after"] = bool(r["after_stat"]["mean"] >= IC_MIN)
        r["pass"] = bool(r["after"])
        out[m] = r
    passed = [m for m in out if out[m]["pass"]]
    return {"models": out, "chosen": max(passed, key=lambda m: dev[m]["neutral"]["mean"], default=None)}


def gain(p: pd.DataFrame, models) -> dict:
    """2단계 모델의 (H1·H2까지 뺀) IC − 1단계에서 뽑힌 모델의 IC, 판단일마다 짝지은 차이."""
    t = F.neutral_ic(p, [STAGE1, *models], CONTROLS).pivot(index="date", columns="score", values="neutral")
    return {m: F._stat(t[m] - t[STAGE1]) for m in models}


def final_choice(passed, gains: dict) -> str:
    """2단계 뒤에 쓸 모델: 새 모델이 네 기준을 통과했고(passed) 1단계 모델보다 뚜렷이 나을 때만 바꾼다."""
    return passed if passed and gains[passed]["t_nw"] > GAIN_T_MIN else STAGE1


def run(data_dir, public_dir, stage: int, *, loader=load_price_panel, registered_first: date = F.FIRST_TEST, first_test: date = FIRST_TEST,
        vault_start: date = V.VAULT_START, last_decision: date = F.LAST_DECISION, log=print) -> dict:
    t0, trial, signals = time.time(), TRIALS[stage], signals_of(stage)
    models = trial if stage == 1 else (STAGE1, *trial)
    df, after_dates = load(data_dir, public_dir, stage, loader=loader, vault_start=vault_start, last_decision=last_decision)
    log(f"표본 {len(df):,}행, 판단일 {df['date'].nunique()}일 ({time.time() - t0:.0f}초)")
    vault = pd.Timestamp(vault_start)
    dev = df[(df["date"] < vault) & (df["exit_date"] < vault)]                  # 청산이 구간 안에 있는 판단만 (개발 실험과 같음)

    def folds(sample, first, stop, **embargo):
        return make_folds(sample["date"], first_test=first, vault_start=stop, test_months=V.TEST_MONTHS, **embargo)
    old, new = dict(embargo_sessions=0, embargo_decisions=V.EMBARGO), dict(embargo_sessions=EMBARGO_SESSIONS)
    new_folds = folds(dev, first_test, vault_start, **new)
    p, ic = score(dev, folds(dev, registered_first, vault_start, **old), new_folds, models, log)
    registry = ExperimentRegistry(data_dir)
    recorded = F.recorded_ic(registry.all())

    def compare(period, ic):
        return {m: {"ic": ic[m], "recorded": recorded.get((period, m)),
                    "same": bool((period, m) in recorded and abs(ic[m] - recorded[period, m]) <= F.REPRO_TOL)} for m in (H1, H2)}
    replay = {"dev": compare("dev", ic)}
    result, single, gains = measure(p, models), parts(p, signals), {} if stage == 1 else {"dev": gain(p, trial)}
    log(f"개발 구간 계산 끝 ({time.time() - t0:.0f}초)")
    later = {}

    def after(m):
        if not later:                                                           # 통과한 모델이 있을 때만 이 구간을 계산한다
            stop = (after_dates[-1] + pd.Timedelta(days=1)).date()
            later["p"], ic = score(df, folds(df, vault_start, stop, **old), folds(df, vault_start, stop, **new), models, log)
            replay["after"] = compare("after", ic)
            if stage == 2:
                gains["after"] = gain(later["p"], trial)
        t = F.neutral_ic(later["p"], [m], CONTROLS)
        return F._stat(t["neutral"])

    def replayed():
        return all(x["same"] for v in replay.values() for x in v.values())
    verdict = judge({m: result[m] for m in trial}, after) if replayed() else None      # 앞 구간이 기록과 다르면 뒤 구간을 열지 않는다
    if not replayed():
        verdict = None
    elif stage == 2:
        verdict["chosen"] = final_choice(verdict["chosen"], gains["dev"])
    out = {"kind": f"change_model_stage{stage}", "target_definition_id": F.TARGET, "models": list(trial),
           "feature_schema_version": C.CHANGE_VERSION if stage == 1 else f"{C.CHANGE_VERSION}+{C.EVENT_VERSION}",
           "features": list(signals), "hyperparameters": {m: PARAMS["ridge"] for m in trial if m in RIDGES}, "cost_model_version": COST_VERSION,
           "data_snapshot_id": data_snapshot_id(data_dir),
           "public_snapshot_id": data_snapshot_id(public_dir, ("dart_fin_hist", "dart_periodic_index") + (("dart_events",) if stage == 2 else ())),
           "universe": {"liquidity_pct": V.LIQUIDITY_PCT, "min_history": V.MIN_HISTORY, "every_sessions": V.H}, "train_start": str(TRAIN_FROM),
           "fold_definition": {"type": "expanding", "test_months": V.TEST_MONTHS, "first_test": str(first_test), "vault_start": str(vault_start),
                               "embargo_sessions": EMBARGO_SESSIONS, "embargo_unit": "krx_sessions",
                               "folds": [[str(f.test_start.date()), str(f.test_end.date())] for f in new_folds]},
           "portfolio": {"type": "long_only_top", "version": portfolio_eval.VERSION, "top": V.TOP, "keep": V.KEEP, "notional_krw": V.NOTIONAL,
                         "results": {m: {sc: x["alone"] for sc, x in result[m]["portfolio"].items()} for m in trial}},
           "series": {m: result[m].pop("excess_base") for m in models},
           "change_model": {"stage": stage, "controls": list(CONTROLS), "dates": int(p["date"].nunique()), "first": str(p["date"].min().date()),
                            "last": str(p["date"].max().date()), "replay": replay, "dev": result, "parts": single, "gain": gains, "verdict": verdict}}
    out["series"] = {m: out["series"][m] for m in trial}
    out["experiment_id"] = registry.record(out)["experiment_id"]
    out["prior_trials_same_target"] = registry.count_trials(F.TARGET)
    return out


def report(out: dict) -> str:
    c = out["change_model"]

    def s(x):
        return f"{x['mean']:+.4f} (t {x['t_nw']:.2f})"
    lines = [f"새 모델 {c['stage']}단계 시험 {out['experiment_id']}: 판단일 {c['dates']}개 ({c['first']} ~ {c['last']}), 타깃 {out['target_definition_id']}",
             "H1·H2 재현: " + ", ".join(f"[{k}] {m} IC {x['ic']:+.4f}, 기록 " + ("없음" if x["recorded"] is None else f"{x['recorded']:+.4f}")
                                      + (" (일치)" if x["same"] else " (다름)") for k, v in c["replay"].items() for m, x in v.items())]
    for m, v in c["dev"].items():
        lo, hi = v["neutral"]["ci95"]
        lines += [f"[{m}]", f"  원래 IC {s(v['ic'])} | 규모·변동성을 뺀 IC {s(v['style_neutral'])} | H1·H2까지 뺀 IC {s(v['neutral'])}, 95% [{lo:+.4f}, {hi:+.4f}]",
                  "  시기별: " + ", ".join(f"{k} {x:+.4f}" for k, x in v["segments"].items()) + f" | 연도별 {v['by_year']}",
                  "  점수와의 순위 상관: " + ", ".join(f"{k} {x:+.2f}" for k, x in v["corr"].items())]
        for sc, x in v["portfolio"].items():
            lines.append(f"  [{sc}] 비용 후 연수익률: H1 {x['h1']['ann_net']:+.1%}, H1과 섞으면 {x['blend']['ann_net']:+.1%} (차이 {v['blend_minus_h1'][sc]:+.1%}p), "
                         f"새 점수만 {x['alone']['ann_net']:+.1%} | 유니버스 {x['h1']['ann_bench']:+.1%} | 회전율 H1 {x['h1']['avg_turnover']:.2f}, "
                         f"섞음 {x['blend']['avg_turnover']:.2f}, 새 점수만 {x['alone']['avg_turnover']:.2f}")
    for k, v in c["gain"].items():
        lines += [f"[{k}] {m} − {STAGE1}: 뺀 IC의 차이 {s(x)}, 95% [{x['ci95'][0]:+.4f}, {x['ci95'][1]:+.4f}]" for m, x in v.items()]
    lines.append("신호·묶음별 (보고만): " + " | ".join(f"{n} 원래 {s(v['ic'])} 뺀 뒤 {s(v['neutral'])}" for n, v in c["parts"].items()))
    if c["verdict"] is None:
        lines.append("판정: H1·H2의 점수가 기록과 달라 결론을 내지 않는다")
    else:
        mark = {True: "통과", False: "미달", None: "계산하지 않음"}
        for m, r in c["verdict"]["models"].items():
            seen = f" ({s(r['after_stat'])}, 판단일 {r['after_stat']['n']}개)" if r["after"] is not None else ""
            lines.append(f"판정 {m}: 1 뚜렷함 {mark[r['clear']]}, 2 시기별 {mark[r['steady']]}, 3 수익 {mark[r['harmless']]}, "
                         f"4 다른 구간 {mark[r['after']]}{seen} → {'합격' if r['pass'] else '불합격'}")
        lines.append(f"선택: {c['verdict']['chosen'] or '없음'}")
    lines += [f"같은 타깃 누적 시행 {out['prior_trials_same_target']}개", ATTRIBUTION, "재무·공시: 금융감독원 전자공시시스템(DART)"]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--public-dir", required=True)
    ap.add_argument("--stage", type=int, choices=sorted(TRIALS), default=2)
    ap.add_argument("--check", action="store_true", help="신호가 붙은 비율과 건수, 미래 정보 검사만 (수익률을 쓰지 않고 기록하지 않음)")
    args = ap.parse_args(argv)
    if args.check:
        details: dict = {}
        df, _ = load(args.data_dir, args.public_dir, args.stage, loader=load_price_panel, vault_start=V.VAULT_START,
                     last_decision=F.LAST_DECISION, details=details)
        print(check(df.drop(columns=[c for c in df if c.startswith("ret")]), details))
        return 1 if any(bad for _, _, bad in details["audit"]) else 0
    print(report(run(args.data_dir, args.public_dir, args.stage)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
