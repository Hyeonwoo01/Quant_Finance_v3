"""정기보고서 목록(dart_periodic_index)과 과거 재무(dart_fin_hist)를 어제 접수분까지 이어 받는다.

    python -m orchestration.dart_refresh --data-dir data [--max-calls 2000]

opendart-daily가 매번 수집보다 먼저 돌린다. 규칙은 가이드 4-3 '과거 재무의 매일 갱신'에 있다.
1. 목록: 지난번에 훑은 날부터 OVERLAP_DAYS 겹쳐 어제(KST)까지 정기공시 전체를 다시 훑는다.
2. 값: 마지막 재무 변경(최초 제출·[기재정정])이 최근 RECHECK_DAYS 안에 접수된 보고서 가운데, 저장된 값이 없거나 그 접수보다
   이른 것만 묻는다. 값이 늦게 올라오거나 끝내 올라오지 않는 보고서를 그동안 다시 묻게 된다.
3. 빠진 것이 없을 때만 상태 파일의 end(목록)와 valued_end(값)를 어제로 옮긴다.
   H3의 실전 기록(orchestration/live_change.py)은 valued_end를 보고 자료가 다 들어왔는지 정한다.
새 레코드는 받은 달마다 한 파일(daily-YYYY-MM.jsonl)에 덧붙인다.
"""
import argparse
import json
import logging
import os
import sys
from datetime import date, datetime, timedelta, timezone

from collectors.base_client import CallBudget, CollectorError
from collectors.opendart import OpenDartClient, OpenDartError
from collectors.opendart_history import SERIES_REPORT_INDEX, rows_from_records
from core.source_registry import OPENDART_FINANCIALS
from orchestration.dart_history import KST, HistoryRun
from orchestration.opendart_daily import daily_budget, record_calls
from storage.manifests import BatchManifest

OVERLAP_DAYS = 7                 # 이미 훑은 기간도 다시 본다 (늦게 목록에 오른 접수)
RECHECK_DAYS = 14                # 접수 뒤 이만큼은 값이 없거나 옛 값인 보고서를 다시 묻는다


class RefreshRun(HistoryRun):
    refreshing = True

    def valued_end(self) -> date:
        """값까지 다 물은 마지막 접수일. 매일 갱신이 처음이면 한꺼번에 채운 목록의 끝."""
        st = self.state()
        return date.fromisoformat(st.get("valued_end", st["end"]))

    def refresh(self, end: date) -> BatchManifest:
        started = self.now()
        m = BatchManifest.start(run_id=f"{started:%Y%m%dT%H%M%SZ}-refresh", contract=OPENDART_FINANCIALS,
                                code_version=self.version, now=started, target={"end": str(end)})
        try:
            if self.state() is None:
                m.errors.append("목록을 처음부터 훑은 기록이 없음 — opendart-daily의 history 모드를 먼저 실행")
            else:
                self._refresh(end, m)
        except (OpenDartError, CollectorError) as e:             # 호출 상한에 걸린 것도 여기로 온다
            m.errors.append(f"{type(e).__name__}: {e}"[:300])
        m.finish(self.now())
        m.write(self.data_dir)
        return m

    def _refresh(self, end: date, m: BatchManifest) -> None:
        scanned, valued = date.fromisoformat(self.state()["end"]), self.valued_end()
        self.scan(scanned - timedelta(days=OVERLAP_DAYS), end, m)
        if m.counts.get("skipped_units"):                        # 정정을 놓치면 정정된 값을 정정 전 날짜로 저장할 수 있다
            m.errors.append("공시 목록에 빠진 부분이 있어 값을 묻지 않음 — 다음 실행에서 다시")
            return
        rows = rows_from_records(self.pit.iter_records([SERIES_REPORT_INDEX]))
        self.save_state(end=str(max(end, scanned)), valued_end=str(valued), completed_at_utc=self.now().isoformat(), rows=len(rows))
        last = {r.key: r for r in rows if r.changes_financials}  # 접수 순서라 보고서마다 마지막 재무 변경이 남는다
        recent = {k for k, r in last.items() if r.rcept_dt > valued - timedelta(days=RECHECK_DAYS)}
        self.fetch_values([r for r in rows if r.key in recent], m,
                          enough=lambda key, rec: json.loads(rec.attributes)["api_rcept_no"] >= last[key].rcept_no)
        if m.counts.get("skipped_units"):
            m.errors.append("값을 묻지 못한 묶음이 있음 — 다음 실행에서 다시")
            return
        self.save_state(valued_end=str(max(end, valued)))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data-dir", default="data")
    ap.add_argument("--max-calls", type=int, default=2000, help="평소에는 수십 번, 보고서가 몰리는 때도 200번 안쪽")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    key = os.environ.get("DART_API_KEY", "").strip()
    if not key:
        print("DART_API_KEY 환경변수가 없음", file=sys.stderr)
        return 2
    started = datetime.now(timezone.utc)
    end = started.astimezone(KST).date() - timedelta(days=1)
    client = OpenDartClient(key, budget=CallBudget(max(1, daily_budget(args.data_dir, started, args.max_calls))))
    run = RefreshRun(client, args.data_dir)
    try:
        m = run.refresh(end)
    finally:
        record_calls(args.data_dir, started, client.budget.used)
    print(f"과거 재무 매일 갱신 ({end}까지): {m.status} {dict(m.counts)}, 호출 {client.budget.used}회")
    for w in m.warnings[:10]:
        print("경고:", w)
    for e in m.errors[:10]:
        print("오류:", e)
    if run.state() is not None and run.valued_end() >= end:      # 오늘 앞선 실행이 이미 다 받았으면 이번 실패는 빠진 것이 없다
        return 0
    print(f"{end} 접수분까지 다 받지 못함", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
