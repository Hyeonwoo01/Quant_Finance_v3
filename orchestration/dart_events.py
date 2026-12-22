"""과거 사건 공시 채우기 실행 (2015-01~2026-10). 공개 data 브랜치에 Parquet로 저장한다 (OpenDART는 재배포 허용).

    python -m orchestration.dart_events --data-dir data [--minutes 170]

유형(주요사항보고 B → 공정공시 I002 → 수시공시 I001)과 접수월마다 공시 목록을 모두 받고, 끝난 달을
state/dart_events_scan.json에 남긴다. 시간이나 호출 수가 다 되면 멈추고 다음 실행이 남은 달부터 잇는다.
시장 구분으로 거르지 않는다 (지금 상장폐지된 회사가 빠지지 않게). 2026-11-02부터의 공시는 매일 수집(dart_filings)에 있다.
원본 응답도 모두 저장하므로, 다른 사건이 필요하면 API를 다시 부르지 않고 원본에서 만들 수 있다.
"""
import argparse
import json
import logging
import os
import sys
import time
from collections import Counter
from datetime import datetime, timezone

import pandas as pd

from collectors.base_client import BudgetExhausted, CallBudget, CollectorError
from collectors.opendart import OpenDartClient, OpenDartError
from collectors.opendart_events import EVENTS, SERIES_EVENTS, event_name, event_records
from core.source_registry import OPENDART_LIST
from orchestration.dart_history import HistoryRun
from storage.manifests import BatchManifest
from storage.pit_store import PITFileStore, by_period_month

TYPES = ("B", "I002", "I001")
FIRST, LAST = "2015-01", "2026-10"
SCAN_STATE = "state/dart_events_scan.json"
SIMILAR = ("증자결정", "사채권발행", "자기주식", "소각결정", "잠정")        # 사건과 비슷한데 가려내지 못한 이름을 로그에서 확인한다


class EventRun(HistoryRun):
    def __init__(self, client, data_dir, *, clock=time.monotonic, **kw):
        super().__init__(client, data_dir, **kw)
        self.clock = clock
        self.pit = PITFileStore(self.data_dir, self.registry, partitions={SERIES_EVENTS: by_period_month},
                                parquet_series=(SERIES_EVENTS,))
        self.state = self.data_dir / SCAN_STATE

    def done(self) -> dict:
        d = json.loads(self.state.read_text()) if self.state.exists() else {}
        return {t: list(d.get(t, [])) for t in TYPES}

    def _month(self, t: str, month: pd.Period, m: BatchManifest, others: Counter) -> bool:
        """한 유형·한 달. 목록을 빠짐없이 받았으면 True."""
        got = self._retry(f"공시 목록 {t} {month}", lambda: self.client.list_filings(
            month.start_time.date(), month.end_time.date(), None, pblntf_ty=t[0], detail_ty=t if len(t) > 1 else None), m)
        if got is None:
            return False
        pages, problem = got
        recs = []
        for p in pages:
            if not p.rows:
                continue
            ref = self.raw.put(contract_id=OPENDART_LIST.contract_id, source_id=OPENDART_LIST.source_id,
                               response=p.response, request_id=m.run_id)
            recs += event_records(p.rows, contract_id=OPENDART_LIST.contract_id, raw_sha=ref.sha256, ingested_at_utc=self.now())
            m.count("rows", len(p.rows))
            others.update(n for n in (event_name(r.get("report_nm", ""))[0] for r in p.rows)
                          if n not in EVENTS and any(w in n for w in SIMILAR))
        res = self.pit.append(recs)
        m.count("added", res.added)
        m.count("unchanged", res.unchanged)
        self.log(f"{t} {month}: 공시 {sum(len(p.rows) for p in pages):,}건 중 사건 {len(recs):,}건"
                 + ("" if problem is None else " (빠진 쪽이 있어 다시 받을 달로 남김)"))
        if res.conflicts:
            m.warnings.append(f"{t} {month}: 같은 접수번호인데 내용이 달라 쓰지 않은 공시 {len(res.conflicts)}건")
        if problem:
            m.warnings.append(problem)
        return problem is None

    def run(self, minutes: float) -> BatchManifest:
        started, stop_at = self.now(), self.clock() + minutes * 60
        m = BatchManifest.start(run_id=f"{started:%Y%m%dT%H%M%SZ}-events", contract=OPENDART_LIST, code_version=self.version,
                                now=started, target={"types": list(TYPES), "months": [FIRST, LAST]})
        done, others = self.done(), Counter()
        todo = [(t, p) for t in TYPES for p in pd.period_range(FIRST, LAST, freq="M") if str(p) not in done[t]]
        try:
            for t, month in todo:
                if self.clock() >= stop_at:
                    self.log(f"{minutes:g}분이 지나 멈춤")
                    break
                if self._month(t, month, m, others):
                    done[t] = sorted([*done[t], str(month)])
                    self.state.parent.mkdir(parents=True, exist_ok=True)
                    self.state.write_text(json.dumps(done, indent=1) + "\n")
                    m.count("months")
        except BudgetExhausted as e:
            m.warnings.append(f"{e} — 나머지는 다음 실행으로")
        except (OpenDartError, CollectorError) as e:
            m.errors.append(f"{type(e).__name__}: {e}"[:300])
        total = len(pd.period_range(FIRST, LAST, freq="M"))
        self.log("끝난 달: " + ", ".join(f"{t} {len(done[t])}/{total}" for t in TYPES))
        self.log(f"비슷하지만 사건에 넣지 않은 이름: {others.most_common(25)}")
        m.finish(self.now())
        m.write(self.data_dir)
        return m


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data-dir", default="data")
    ap.add_argument("--minutes", type=float, default=170, help="이 시간이 지나면 새 달을 시작하지 않는다")
    ap.add_argument("--max-calls", type=int, default=12000)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    key = os.environ.get("DART_API_KEY", "").strip()
    if not key:
        print("DART_API_KEY 환경변수가 없음", file=sys.stderr)
        return 2
    from orchestration.opendart_daily import DAILY_CALL_CAP, daily_budget, record_calls
    started = datetime.now(timezone.utc)
    max_calls = daily_budget(args.data_dir, started, args.max_calls)   # 같은 날 매일 수집과 합쳐 하루 상한 안에서
    if max_calls < 100:
        print(f"오늘(KST) OpenDART 호출이 하루 상한 {DAILY_CALL_CAP}건에 가까워 실행하지 않음", file=sys.stderr)
        return 1
    client = OpenDartClient(key, budget=CallBudget(max_calls))
    try:
        m = EventRun(client, args.data_dir).run(args.minutes)
    finally:
        record_calls(args.data_dir, started, client.budget.used)
    print(f"과거 사건 공시 채우기: {m.status} {dict(m.counts)}")
    for w in m.warnings[:10]:
        print("경고:", w)
    for e in m.errors[:10]:
        print("오류:", e)
    print(f"호출 {client.budget.used}회 / 상한 {client.budget.max_calls}회")
    return 0 if m.status != "failed" else 1


if __name__ == "__main__":
    sys.exit(main())
