"""실전 예측 기록 — 매달 첫 거래일(D)의 판단을 D 09:00 전에 미리 남기고, 정답이 나오면 정산한다 (가이드 7-10).

    python -m orchestration.live_forecast --data-dir private_data --check     # 지금 예측할 차례인가 (데이터 없이)
    python -m orchestration.live_forecast --data-dir private_data --forecast  # 예측 기록 (차례가 아니면 건너뜀)
    python -m orchestration.live_forecast --data-dir private_data --settle    # 정답이 나온 예측 정산 + 실전 성적 요약
    python -m orchestration.live_forecast --data-dir private_data --dry-run 2026-11-02   # 지난 판단일로 점검 (기록 안 함)

Vault 이후의 새 검증 데이터다. Vault 사전 등록(docs/VAULT_PREREGISTRATION.md)의 후보 두 개를 같은 설정으로 기록한다:
H1 = ens(ridge+gbm), H2 = mlp, 시세 피처 price_v1, 타깃 RET_21D (D 시가 진입, D+21세션 시가 청산).
재무·공시를 쓰는 H3는 orchestration/live_change.py가 따로 기록하고, 정산과 성적 요약은 여기서 세 모델을 함께 한다.

- 판단 시각은 D 08:30 KST이고 그때 쓸 수 있는 시세는 D−2 종가까지다 (백테스트와 같은 가용 시각 규칙).
  그 종가를 받을 수 있는 D−1 13:00 KST부터 차례로 본다. GitHub 예약 실행이 몇 시간씩 늦어서 D 새벽까지 여러 번
  시도하고, 처음 성공한 한 번만 기록한다 (이미 기록이 있으면 건너뜀).
- **소급 기록 금지:** D 09:00(장 시작) 뒤에는 장부가 기록을 거부한다. 그 달은 빠진 달로 남는다.
- **오래된 데이터로 몰래 예측하지 않는다:** 유니버스의 90% 이상이 D−2 종가를 갖고 있지 않으면 (아직 수집 전)
  기록하지 않고 다음 시도로 넘긴다.
- 학습: D 판단 시각 전에 정답이 나온 행만 (purge) + 판단일 5개 embargo. 판단일 격자는 실험과 같다
  (패널 첫 세션부터 21세션마다). 유니버스·필터도 실험과 같다.
- 성적은 유니버스 평균뿐 아니라 시가총액·변동성이 비슷한 종목과도 비교한다. 2016~2024년 백테스트의 초과수익은
  소형주·저변동성 효과였으므로(가이드 8-5), 유니버스 평균과만 비교하면 그 효과를 종목 선택 실력으로 읽게 된다.
- 출력은 건수·성적 요약뿐이다 (시세 값 없음). 기록은 비공개 저장소에만 쓴다.
"""
import argparse
import hashlib
import sys
import tempfile
import time
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from collectors.fsc_krx import provider_available_at
from core.calendar_align import KR_VENUE, calendar, kr_decision_cutoff
from engines.prediction_engine import combine, fit_predict
from evaluation.experiment_registry import data_snapshot_id, list_hash
from evaluation.factor_neutral import STYLE, peer_mean
from evaluation.forecast_audit import KST, ForecastLedger, ForecastRecord, session_start_after
from evaluation.live_judgement import added_ic, report
from evaluation.metrics import rank_ic
from evaluation.portfolio_eval import outcome_return
from evaluation.targets import build_targets
from feature_store.price_features import FEATURES, features_at, market_state
from feature_store.price_panel import load_price_panel
from storage.visibility import PRIVATE_MARKER

START = date(2010, 1, 1)
H = 21
LIQUIDITY_PCT, MIN_HISTORY = 0.2, 252
EMBARGO = 5                  # 판단일 수. Vault 평가와 같은 H1·H2의 고정값이다. 바꾸면 새 모델이므로 model_id를 새로 붙인다
MODELS = (("H1_ens_price_v1", ("ridge", "gbm")), ("H2_mlp_price_v1", ("mlp",)))
FRESH_SHARE = 0.9            # 유니버스 중 D−2 종가를 가진 비율이 이보다 낮으면 기록하지 않음
TOP = 0.1


def next_decision(now_utc: datetime) -> tuple:
    """(D, 지금 D를 예측할 차례인가). D = 지금 이후 처음 시작하는(09:00 KST) KRX 세션.
    차례 = D가 그달 첫 거래일이고, 판단에 쓸 D−2 종가를 받을 수 있는 시각(D−1 13:00 KST)이 지났다.
    그 전에는 수집기도 그 종가를 받지 않으므로, 예약이 늦어 D−1 오전에 돈 실행이 시도하면 늘 실패한다."""
    start = session_start_after(now_utc)                          # 다음 세션 09:00 KST (UTC)
    d = pd.Timestamp(start).tz_convert(KST).date()
    cal = calendar(KR_VENUE)
    prev = cal.previous_session(pd.Timestamp(d)).date()
    return d, prev.month != d.month and now_utc >= provider_available_at(two_sessions_before(d))


def two_sessions_before(d: date) -> date:
    cal = calendar(KR_VENUE)
    return cal.previous_session(cal.previous_session(pd.Timestamp(d))).date()


def training_dates(panel: pd.DataFrame, d: date):
    sessions = pd.DatetimeIndex(sorted(panel["date"].unique()))
    return sessions[sessions < pd.Timestamp(d)][::H]


def _filters(df: pd.DataFrame) -> pd.DataFrame:
    ok = (df["history"] >= MIN_HISTORY) & df["traded"].fillna(False).astype(bool) & df["log_adv_21"].notna()
    df = df[ok].copy()
    q = df.groupby("date")["log_adv_21"].transform(lambda s: s.quantile(LIQUIDITY_PCT))
    return df[df["log_adv_21"] >= q].copy()


def _keys(panel: pd.DataFrame) -> list:
    return ["date", "code"] + (["market"] if "market" in panel else [])


def training_rows(panel: pd.DataFrame, d: date) -> pd.DataFrame:
    """실험과 같은 격자에서 D 판단 시각 전에 정답이 나온 행 (embargo는 모델마다 다르므로 부르는 쪽에서 뺀다)."""
    tdates = training_dates(panel, d)
    g = panel[panel["date"].isin(tdates)][_keys(panel)].copy()
    g["decision_time_utc"] = g["date"].map({x: kr_decision_cutoff(pd.Timestamp(x)) for x in tdates})
    tr = market_state(features_at(panel, g)).merge(build_targets(panel, horizons=(H,)), on=["date", "code"], how="inner")
    tr = _filters(tr)
    lab = pd.to_datetime(tr["label_available_at"], utc=True)
    return tr[lab.notna() & (lab < kr_decision_cutoff(pd.Timestamp(d)))]


def decision_rows(panel: pd.DataFrame, d: date) -> tuple:
    """(D의 예측 표본, D−2 종가를 가진 비율). D의 행은 아직 없으므로 마지막 세션에 행이 있는 종목을 유니버스로 한다."""
    u = panel[panel["date"] == panel["date"].max()][_keys(panel)].copy()
    u["date"] = pd.Timestamp(d)
    u["decision_time_utc"] = kr_decision_cutoff(pd.Timestamp(d))
    te = market_state(features_at(panel, u))
    want = pd.Timestamp(two_sessions_before(d))
    fresh = float((te["feature_date"] == want).mean()) if len(te) else 0.0
    return _filters(te).reset_index(drop=True), fresh


def build_live(panel: pd.DataFrame, d: date) -> tuple:
    """(학습 표본, D의 예측 표본, 신선도 비율)."""
    tr = training_rows(panel, d)
    keep_dates = sorted(tr["date"].unique())
    if len(keep_dates) > EMBARGO:
        tr = tr[tr["date"] <= keep_dates[-1 - EMBARGO]]
    return tr.reset_index(drop=True), *decision_rows(panel, d)


def model_records(model_id: str, d: date, te: pd.DataFrame, p: pd.DataFrame, features, created: datetime, snapshot: str) -> list:
    """한 모델의 종목마다 예측 기록 하나. te = D의 예측 표본, p = 그 표본의 fit_predict 결과."""
    cut = kr_decision_cutoff(pd.Timestamp(d)).to_pydatetime()
    data_cutoff = pd.to_datetime(te["bt_available_at"], utc=True).max().to_pydatetime()
    uni = hashlib.sha256("\n".join(sorted(te["code"])).encode()).hexdigest()[:16]
    rk = p["score"].rank(pct=True)
    return [ForecastRecord(
        forecast_id=f"{d}:{model_id}:{row['code']}", created_at_utc=created, decision_time_utc=cut,
        data_cutoff_utc=data_cutoff, ticker=row["code"], model_id=model_id, target_definition_id="RET_21D",
        holding_period_sessions=H, predicted_probability=None if pd.isna(row["prob"]) else float(row["prob"]),
        feature_snapshot_id=snapshot, feature_hash=list_hash(list(features)), universe_snapshot_id=uni,
        score=float(row["score"]), rank_pct=float(rk.loc[i])) for i, row in p.iterrows()]


def _records(d: date, te: pd.DataFrame, cache: dict, created: datetime, snapshot: str) -> list:
    """H1·H2의 기록. cache: 모델 이름 → fit_predict 결과."""
    recs = []
    for model_id, parts in MODELS:
        p = combine([cache[m] for m in parts]) if len(parts) > 1 else cache[parts[0]]
        recs += model_records(model_id, d, te, p, FEATURES, created, snapshot)
    return recs


def is_recorded(ledger: ForecastLedger, d: date, model_ids) -> bool:
    """D 판단이 이 모델의 이름으로 이미 기록됐는가. H1·H2와 H3는 따로 기록하므로 서로의 기록은 보지 않는다."""
    ids = tuple(f"{d}:{m}:" for m in model_ids)
    return any(f.forecast_id.startswith(ids) for f in ledger.forecasts())


def forecast(data_dir, now_utc: datetime = None, *, loader=load_price_panel, log=print,
             clock=lambda: datetime.now(timezone.utc)) -> dict:
    now_utc = now_utc or clock()
    d, due = next_decision(now_utc)
    if not due:
        log(f"다음 세션 {d}을 예측할 차례가 아님 (그달 첫 거래일만, D−2 종가를 받을 수 있는 D−1 13:00 KST부터) — 건너뜀")
        return {"status": "not_due", "decision": str(d)}
    open_utc = session_start_after(now_utc)                      # D 09:00 KST
    if clock() >= open_utc:
        log(f"{d} 장이 이미 열림 — 소급 기록 금지라 기록하지 않음")
        return {"status": "late", "decision": str(d)}
    ledger = ForecastLedger(data_dir)
    if is_recorded(ledger, d, [m for m, _ in MODELS]):
        log(f"{d} 판단은 이미 기록됨 — 건너뜀")
        return {"status": "already", "decision": str(d)}
    panel = loader(data_dir, START, now_utc.astimezone(KST).date())
    tr, te, fresh = build_live(panel, d)
    if fresh < FRESH_SHARE:
        log(f"{d} 판단에 필요한 {two_sessions_before(d)} 종가가 유니버스의 {fresh:.0%}에만 있음 (기준 {FRESH_SHARE:.0%}) "
            f"— 수집 전으로 보고 기록하지 않음 (다음 시도에서 다시)")
        return {"status": "stale", "decision": str(d), "fresh": fresh}
    needed = sorted({m for _, parts in MODELS for m in parts})
    cache = {m: fit_predict(m, tr, te, list(FEATURES), target="ret") for m in needed}
    snap = data_snapshot_id(data_dir)
    created = clock()                                            # 학습이 끝난 실제 기록 시각
    if created >= open_utc:
        log(f"{d} 학습 중에 장이 열림 — 소급 기록 금지라 기록하지 않음 (그달은 빠진 달)")
        return {"status": "late", "decision": str(d)}
    recs = _records(d, te, cache, created, snap)
    n = ledger.record_many(recs)
    log(f"{d} 판단 기록: 모델 {len(MODELS)}개 × 종목 {len(te):,}개 = {n:,}건 (학습 {len(tr):,}행, "
        f"D−2 종가 보유 {fresh:.0%}, 기록 시각 {created:%Y-%m-%d %H:%M} UTC, "
        f"장 시작 {session_start_after(recs[0].data_cutoff_utc):%Y-%m-%d %H:%M} UTC 전)")
    return {"status": "recorded", "decision": str(d), "records": n, "universe": len(te)}


def dry_run(data_dir, d: date, *, loader=load_price_panel, log=print) -> dict:
    """지난 판단일 d를 실제 데이터로 끝까지 계산해 보되 기록하지 않는다 (실행 시간·데이터 신선도 점검용).
    예측에는 d 전날까지의 패널만 쓴다 (그때 있었던 자료만). 정답이 나온 판단일이면 임시 장부로 정산까지 해 본다.
    성적은 출력하지 않고 건수만 낸다 (새 검증 구간의 결과를 미리 보지 않게)."""
    t0 = time.time()
    panel = loader(data_dir, START, d)
    panel = panel[panel["date"] < pd.Timestamp(d)]
    tr, te, fresh = build_live(panel, d)
    needed = sorted({m for _, parts in MODELS for m in parts})
    cache = {m: fit_predict(m, tr, te, list(FEATURES), target="ret") for m in needed}
    ok = all(cache[m]["score"].notna().all() for m in needed)
    log(f"점검(기록 안 함) {d}: 학습 {len(tr):,}행, 유니버스 {len(te):,}종목, D−2 종가 보유 {fresh:.0%}, "
        f"점수 {'정상' if ok else '결측 있음'}, {time.time() - t0:.0f}초")
    out = {"train": len(tr), "universe": len(te), "fresh": fresh, "scores_ok": ok}
    del panel, tr                                                # 전체 패널을 다시 읽기 전에 메모리를 비운다
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / PRIVATE_MARKER).touch()
        ledger = ForecastLedger(tmp)
        ledger.record_many(_records(d, te, cache, kr_decision_cutoff(pd.Timestamp(d)).to_pydatetime(), "dry_run"))
        r = settle(tmp, loader=lambda _, start, end: loader(data_dir, start, end), log=lambda s: None)
        ev = ledger.evaluations()
        out.update(settled=len(ev), unsettled=len(ledger.pending()), gone=r["gone"],
                   marked=sum(e["marked_return"] is not None for e in ev), no_peer=sum(e["peer_return"] is None for e in ev))
    log(f"정산 점검(기록 안 함) {d}: 정산 {out['settled']:,}건, 미정산 {out['unsettled']:,}건(판단일 전에 시세가 끝나 살 수 없던 "
        f"종목 {out['gone']:,}건 포함), 거래정지·상장폐지 평가 {out['marked']:,}건, 비슷한 종목 평균이 없는 기록 "
        f"{out['no_peer']:,}건, {time.time() - t0:.0f}초 (성적은 출력하지 않음)")
    return out


def peer_returns(panel: pd.DataFrame, targets: pd.DataFrame, forecasts: list) -> dict:
    """(종목, 판단 세션) → 시가총액·변동성이 비슷한 종목들의 평균 손익. 청산 세션이 지난 판단만 낸다.

    비슷한 종목은 판단 시각에 알 수 있던 값으로 정하고 계산은 가이드 8-5의 분석과 같다 (factor_neutral.peer_mean).
    평균에는 요약의 유니버스 평균과 같은 종목이 들어간다 (진입일에 거래가 없던 종목만 뺌)."""
    universe = {(f.ticker, f.decision_day) for f in forecasts}
    days = {d for _, d in universe}
    x = targets[targets["date"].isin(days)]
    x = x[[k in universe for k in zip(x["code"], x["date"])]]
    if x.empty:
        return {}
    recent = panel[panel["date"] >= x["date"].min() - pd.Timedelta(days=365)]      # 63일 변동성까지만 쓰므로 1년치면 충분하다
    grid = x[["date", "code"]].assign(decision_time_utc=x["date"].map({d: kr_decision_cutoff(d) for d in days}))
    x = x.merge(features_at(recent, grid)[["date", "code", *STYLE]], on=["date", "code"], validate="1:1")
    out = {}
    for _, g in x.groupby("date"):
        r = outcome_return(g).to_numpy(dtype=float)
        pool = ~g["entry_no_trade"].to_numpy(dtype=bool) & np.isfinite(r)
        out.update(zip(zip(g["code"], g["date"]), peer_mean(g, r, pool)))
    return out


def summary(ledger: ForecastLedger) -> pd.DataFrame:
    """정산된 판단마다 모델별 Rank IC, 상위 10% 평균 − 유니버스 평균(top_minus_all), 상위 10%의 비슷한 종목 대비
    수익(top_minus_peer). 모두 비용 전이다. top_minus_all − top_minus_peer는 상위 10%의 규모·변동성 쏠림에서 온 몫이다.

    Rank IC는 백테스트처럼 실현값(시가→시가)이 있는 종목으로 잰다. 상위 10%와 유니버스 평균에는 거래정지·상장폐지
    종목도 평가 손익으로 넣는다 (빼면 손실이 성적에서 사라진다). 진입일에 거래가 없어 살 수 없던 종목은 뺀다.
    n = 수익률에 들어간 종목, marked = 그중 평가 손익을 쓴 종목, no_entry = 살 수 없던 종목, unsettled = 미정산."""
    ev = {e["forecast_id"]: e for e in ledger.evaluations()}
    rows = []
    for f in ledger.forecasts():
        if f.score is None:
            continue
        e = ev.get(f.forecast_id)
        rows.append({"date": f.forecast_id.split(":")[0], "model": f.model_id, "score": f.score, "rank_pct": f.rank_pct,
                     "settled": e is not None, "no_entry": e is not None and e["flags"]["entry_no_trade"],
                     "ret": e["realized_return"] if e else None, "marked": e["marked_return"] if e else None,
                     "peer": e.get("peer_return") if e else None})
    out = []
    for (d, m), g in pd.DataFrame(rows).groupby(["date", "model"]) if rows else ():
        g = g.astype({"ret": float, "marked": float, "peer": float})
        r = g["ret"].fillna(g["marked"])[~g["no_entry"]].dropna()
        if r.empty:                                                  # 아직 정산 전인 판단
            continue
        top = r.index[g.loc[r.index, "rank_pct"] > 1 - TOP]
        out.append({"date": d, "model": m, "ic": float(rank_ic(g).iloc[0]), "top_minus_all": float(r[top].mean() - r.mean()),
                    "top_minus_peer": float((r[top] - g.loc[top, "peer"]).mean(skipna=False)),
                    "n": len(r), "marked": int(g["marked"].notna().sum()), "no_entry": int(g["no_entry"].sum()),
                    "unsettled": int((~g["settled"]).sum())})
    cols = ["date", "model", "ic", "top_minus_all", "top_minus_peer", "n", "marked", "no_entry", "unsettled"]
    return pd.DataFrame(out, columns=cols).sort_values(["model", "date"]).reset_index(drop=True)


def settle(data_dir, now_utc: datetime = None, *, loader=load_price_panel, log=print) -> dict:
    now_utc = now_utc or datetime.now(timezone.utc)
    ledger = ForecastLedger(data_dir)
    days = {f.decision_day for f in ledger.pending()}
    gone, h3 = 0, None
    if not days:
        log("정산할 예측 없음")
    else:
        panel = loader(data_dir, START, now_utc.astimezone(KST).date())
        targets = build_targets(panel, horizons=(H,))
        peers = peer_returns(panel, targets, [f for f in ledger.forecasts() if f.decision_day in days])
        done = ledger.settle(targets, now_utc, peers=peers)
        # 전날까지만 거래된 종목(상장폐지 등)은 판단일 시세가 없어 계속 남는다. 살 수 없었으므로 성적에도 들어가지 않는다
        left, last = ledger.pending(), panel.groupby("code")["date"].max()
        gone = sum(last.get(f.ticker, last.max()) < f.decision_day <= last.max() for f in left)
        log(f"정산 {len(done):,}건, 남은 예측 {len(left):,}건 (판단일 전에 시세가 끝나 살 수 없던 종목 {gone:,}건 포함)")
        h3 = report(added_ic(panel, ledger))
    s = summary(ledger)
    for m, g in s.groupby("model"):
        every, peer = g["top_minus_all"].mean(), g["top_minus_peer"].mean()
        log(f"{m}: 정산된 판단 {len(g)}개, Rank IC 평균 {g['ic'].mean():.4f}, 상위 10% − 유니버스 평균(비용 전) {every:+.2%}/판단 "
            f"= 시가총액·변동성이 비슷한 종목 대비 {peer:+.2%} + 규모·변동성 쏠림 {every - peer:+.2%}, 종목 {g['n'].sum():,}건 "
            f"(거래정지·상장폐지 평가 {g['marked'].sum():,}건 포함), 진입 불가 {g['no_entry'].sum():,}건, "
            f"미정산 {g['unsettled'].sum():,}건")
    if h3:
        log(h3)
    return {"settled_dates": int(s["date"].nunique()) if len(s) else 0, "gone": gone}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data-dir", default="private_data")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true")
    g.add_argument("--forecast", action="store_true")
    g.add_argument("--settle", action="store_true")
    g.add_argument("--dry-run", metavar="YYYY-MM-DD", help="지난 판단일의 예측과 정산을 계산만 하고 기록·성적 출력은 하지 않음")
    ap.add_argument("--require-fresh", action="store_true",
                    help="--forecast에서 D−2 종가가 아직 없으면 실패로 끝냄 (수집을 다시 돌린 뒤의 마지막 시도용)")
    args = ap.parse_args(argv)
    if args.dry_run:
        dry_run(args.data_dir, date.fromisoformat(args.dry_run))
        return 0
    if args.check:
        d, due = next_decision(datetime.now(timezone.utc))
        print(f"due={'true' if due else 'false'}")
        print(f"decision={d}")
        return 0
    if args.forecast:
        r = forecast(args.data_dir)
        print(f"status={r['status']}")              # 워크플로가 읽는다 (stale이면 KRX 수집을 직접 실행하고 다시 예측)
        # late = 계산 중에 장이 열려 그달 기록을 놓침. 성공으로 끝내면 빠진 달을 아무도 모른다
        return 1 if r["status"] == "late" or (r["status"] == "stale" and args.require_fresh) else 0
    settle(args.data_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
