"""실전 예측 기록 (H3) — 재무·공시 신호를 쓰는 모델을 H1·H2와 따로 기록한다 (가이드 7-10, 판정 규칙은 8-5).

    python -m orchestration.live_change --check                                                       # 지금 기록할 차례인가
    python -m orchestration.live_change --data-dir private_data --public-dir public_data --forecast   # 예측 기록
    python -m orchestration.live_change --data-dir private_data --public-dir public_data --dry-run 2026-11-02   # 점검 (기록 안 함)

- 모델: 8-5 1단계의 chg_ridge 그대로 (신호 다섯 개, H1과 같은 Ridge 설정, 2016-06 판단부터 학습, embargo 5세션).
  판단일·타깃·유니버스·학습 격자·장부는 H1·H2(orchestration/live_forecast.py)와 같고, 정산과 성적 요약도 그쪽이 함께 한다.
- 시험에서는 D 전날까지 접수된 보고서를 썼다. 실전에서도 그 보고서까지 받은 뒤에 기록하므로 차례는 D 전 마지막 평일이 지난
  00:00 KST부터 D 09:00까지다.
- 자료가 빠진 채 기록하지 않는다. 보고서를 다 묻지 못했거나 값이 있는 종목이 적으면 no_reports, D−2 종가가 모자라면 stale이다.
  워크플로는 no_reports면 orchestration/dart_refresh.py로 이어 받고 한 번 더 부른다.
- 출력은 건수뿐이다 (시세 값·성적 없음). 기록은 비공개 저장소에만 쓴다.
"""
import argparse
import json
import sys
import tempfile
import time
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd

from collectors.opendart_history import SERIES_FIN_HIST, SERIES_REPORT_INDEX
from core.calendar_align import KR_VENUE, calendar, kr_decision_cutoff
from engines.prediction_engine import fit_predict
from evaluation.experiment_registry import data_snapshot_id
from evaluation.forecast_audit import KST, ForecastLedger, session_start_after
from evaluation.live_judgement import MODEL_ID
from feature_store.change_features import load_first_filings, prepare_reports, signals_at
from feature_store.corp_links import load_links
from feature_store.fundamental_features import load_fin_hist
from feature_store.price_panel import load_price_panel
from orchestration import live_forecast as L
from orchestration.dart_history import SCAN_STATE
from storage.visibility import PRIVATE_MARKER

# 시험에서 고른 모델의 고정값이다. 바꾸면 새 모델이므로 model_id를 새로 붙인다 (가이드 8-5)
SIGNALS = ("oi_change", "ni_change", "oi_accel", "report_return", "share_growth")
TRAIN_FROM = pd.Timestamp("2016-06-01")
EMBARGO_SESSIONS = 5
REPORT_SHARE = 0.9                                   # 최근 정기보고서의 값을 가진 종목이 이보다 적으면 기록하지 않음
REPORT_AGE = pd.Timedelta(days=270)                  # 기말이 이보다 오래된 보고서는 세지 않음 (보고서를 더 내지 않는 회사)


def filings_day(d: date) -> date:
    """D 판단에 쓰는 마지막 접수일: D 전 마지막 평일. 거래소가 쉬는 12월 31일에도 보고서가 접수된다."""
    return (pd.Timestamp(d) - pd.offsets.BDay(1)).date()


def next_decision(now_utc: datetime) -> tuple:
    """(D, 지금 D를 기록할 차례인가). 차례 = H1·H2의 차례이고, D 전 마지막 평일도 지났다."""
    d, due = L.next_decision(now_utc)
    return d, due and now_utc.astimezone(KST).date() > filings_day(d)


def reports_through(public_dir) -> date:
    """목록과 값을 빠짐없이 물은 마지막 접수일 (dart_refresh의 valued_end). 기록이 없으면 아주 옛날."""
    p = Path(public_dir) / SCAN_STATE
    done = json.loads(p.read_text(encoding="utf-8")).get("valued_end") if p.exists() else None
    return date.fromisoformat(done) if done else date.min


def report_share(te: pd.DataFrame, fin: pd.DataFrame, first: pd.DataFrame, d: date) -> float:
    """유니버스 종목의 가장 최근 정기보고서 가운데, 그 값을 D 판단 시각에 쓸 수 있는 비율."""
    day = pd.Timestamp(d)
    last = first[first["code"].isin(te["code"]) & (first["first_dt"] < day) & (first["end"] > day - REPORT_AGE)]
    last = last.sort_values("end").drop_duplicates("code", keep="last")
    seen = prepare_reports(fin[fin["bt_available_at"] <= kr_decision_cutoff(day)], first)
    have = set(zip(seen["corp_code"], seen["end"]))
    return sum(k in have for k in zip(last["corp_code"], last["end"])) / len(last) if len(last) else 0.0


def predict(panel: pd.DataFrame, data_dir, public_dir, d: date) -> dict:
    """D의 예측과 자료 상태. 자료가 모자라면 학습하지 않는다 (status가 stale이나 no_reports)."""
    links = load_links(data_dir)
    fin, first = load_fin_hist(public_dir, links), load_first_filings(public_dir, links)
    te, fresh = L.decision_rows(panel, d)
    share = report_share(te, fin, first, d)
    out = {"decision": str(d), "universe": len(te), "fresh": fresh, "reports": share}
    if fresh < L.FRESH_SHARE or share < REPORT_SHARE:
        return {**out, "status": "stale" if fresh < L.FRESH_SHARE else "no_reports"}
    tr = L.training_rows(panel, d)
    label_before = kr_decision_cutoff(calendar(KR_VENUE).session_offset(pd.Timestamp(d), -EMBARGO_SESSIONS))
    tr = tr[(tr["date"] >= TRAIN_FROM) & (pd.to_datetime(tr["label_available_at"], utc=True) < label_before)]
    rows = pd.concat([tr, te], ignore_index=True)
    rows = rows.join(signals_at(rows, panel, fin, first)[list(SIGNALS)])
    p = fit_predict("ridge", rows.iloc[:len(tr)], rows.iloc[len(tr):], list(SIGNALS), target="ret")
    return {**out, "status": "ok", "train": len(tr), "te": te, "p": p}


def records(r: dict, d: date, created: datetime, snapshot: str) -> list:
    return L.model_records(MODEL_ID, d, r["te"], r["p"], SIGNALS, created, snapshot)


def forecast(data_dir, public_dir, now_utc: datetime = None, *, loader=load_price_panel, log=print,
             clock=lambda: datetime.now(timezone.utc)) -> dict:
    now_utc = now_utc or clock()
    d, due = next_decision(now_utc)
    if not due:
        log(f"다음 세션 {d}을 기록할 차례가 아님 (그달 첫 거래일만, 접수일 {filings_day(d)}이 지난 00:00 KST부터) — 건너뜀")
        return {"status": "not_due", "decision": str(d)}
    open_utc = session_start_after(now_utc)                      # D 09:00 KST
    ledger = ForecastLedger(data_dir)
    if L.is_recorded(ledger, d, [MODEL_ID]):
        log(f"{d} 판단은 이미 기록됨 — 건너뜀")
        return {"status": "already", "decision": str(d)}
    if reports_through(public_dir) < filings_day(d):
        log(f"정기보고서를 {reports_through(public_dir)} 접수분까지만 받음 ({filings_day(d)}까지 필요) — 기록하지 않음")
        return {"status": "no_reports", "decision": str(d)}
    r = predict(loader(data_dir, L.START, now_utc.astimezone(KST).date()), data_dir, public_dir, d)
    have = f"D−2 종가 보유 {r['fresh']:.0%}, 최근 정기보고서 값 보유 {r['reports']:.0%}"
    if r["status"] != "ok":
        log(f"{d} 판단에 쓸 자료가 모자람 ({have}, 기준 {L.FRESH_SHARE:.0%}·{REPORT_SHARE:.0%}) — 기록하지 않음")
        return r
    snapshot = f"{data_snapshot_id(data_dir)}+{data_snapshot_id(public_dir, (SERIES_FIN_HIST, SERIES_REPORT_INDEX))}"
    created = clock()                                            # 학습이 끝난 실제 기록 시각
    if created >= open_utc:
        log(f"{d} 장이 이미 열림 — 소급 기록 금지라 기록하지 않음 (그달은 빠진 달)")
        return {"status": "late", "decision": str(d)}
    n = ledger.record_many(records(r, d, created, snapshot))
    log(f"{d} 판단 기록: {MODEL_ID} 종목 {n:,}개 (학습 {r['train']:,}행, {have}, 기록 시각 {created:%Y-%m-%d %H:%M} UTC, "
        f"장 시작 {open_utc:%Y-%m-%d %H:%M} UTC 전)")
    return {**r, "status": "recorded", "records": n}


def dry_run(data_dir, public_dir, d: date, *, loader=load_price_panel, log=print) -> dict:
    """지난 판단일 d의 예측을 실제 자료로 계산하고 장부의 검사까지 거치되 기록하지 않는다. 시세는 d 전날까지만 쓴다.
    정산은 모델과 상관없이 같은 코드라 live_forecast의 점검이 확인한다. 건수만 출력한다."""
    t0 = time.time()
    panel = loader(data_dir, L.START, d)
    r = predict(panel[panel["date"] < pd.Timestamp(d)], data_dir, public_dir, d)
    n = 0
    if r["status"] == "ok":
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / PRIVATE_MARKER).touch()
            before_open = kr_decision_cutoff(pd.Timestamp(d)).to_pydatetime()
            n = ForecastLedger(tmp).record_many(records(r, d, before_open, "dry_run"))
    log(f"점검(기록 안 함) {d}: {r['status']}, 학습 {r.get('train', 0):,}행, 유니버스 {r['universe']:,}종목, 만든 기록 {n:,}건, "
        f"D−2 종가 보유 {r['fresh']:.0%}, 최근 정기보고서 값 보유 {r['reports']:.0%}, {time.time() - t0:.0f}초")
    return {**r, "records": n}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data-dir", default="private_data")
    ap.add_argument("--public-dir", default="public_data")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true")
    g.add_argument("--forecast", action="store_true")
    g.add_argument("--dry-run", metavar="YYYY-MM-DD", help="지난 판단일의 예측을 계산만 하고 기록하지 않음")
    ap.add_argument("--require-fresh", action="store_true",
                    help="--forecast에서 정기보고서가 모자라면 실패로 끝냄 (이어 받은 뒤의 마지막 시도용)")
    args = ap.parse_args(argv)
    if args.dry_run:
        r = dry_run(args.data_dir, args.public_dir, date.fromisoformat(args.dry_run))
        return 0 if r["status"] == "ok" else 1
    if args.check:
        d, due = next_decision(datetime.now(timezone.utc))
        print(f"due={'true' if due else 'false'}")
        print(f"decision={d}")
        return 0
    r = forecast(args.data_dir, args.public_dir)
    print(f"status={r['status']}")                  # 워크플로가 읽는다 (no_reports면 이어 받고 다시 부른다)
    return 1 if r["status"] in ("late", "stale") or (r["status"] == "no_reports" and args.require_fresh) else 0


if __name__ == "__main__":
    sys.exit(main())
