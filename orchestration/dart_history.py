"""OpenDART 과거 재무 채우기 실행 (2015년~). 공개 data 브랜치에 Parquet로 저장한다 (OpenDART는 재배포 허용).

    python -m orchestration.dart_history --data-dir data [--start 2015-01-01] [--end 2026-11-15] [--from-index]

1. 정기공시 목록(list.json, pblntf_ty=A)을 3개월 창으로 모두 훑는다 → 시리즈 dart_periodic_index
2. 12월 결산 표준 보고서의 (사업연도, 보고서 코드)마다 회사 100개씩 다중회사 주요계정 → 시리즈 dart_fin_hist
   가용 시각 규칙은 collectors/opendart_history.py (마지막 재무 변경일 다음 세션 08:30).
   API가 2015 사업연도부터라, 그 전 연도의 늦은 제출은 목록에만 남기고 값은 받지 않는다.
목록 훑기가 빠짐없이 끝나면 state/dart_history_scan.json에 기간을 남긴다. --from-index는 그 기간 안에서만
저장된 목록을 다시 써 값 받기만 한다 (훑기에 두 시간 가까이 걸려서).
"""
import argparse
import json
import logging
import os
import sys
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

from collectors.base_client import BudgetExhausted, CallBudget, CollectorError
from collectors.opendart import OpenDartClient, OpenDartError
from collectors.opendart_history import (SERIES_FIN_HIST, SERIES_REPORT_INDEX, fin_records, fin_values, index_records,
                                         last_change, period_end_of, report_rows, rows_from_records, windows)
from core.repro import code_version
from core.source_registry import OPENDART_FINANCIALS, OPENDART_LIST, default_registry
from storage.manifests import BatchManifest
from storage.pit_store import AppendResult, PITFileStore, by_period_month
from storage.raw_store import RawStore, sha256_hex

KST = ZoneInfo("Asia/Seoul")
HISTORY_SERIES = (SERIES_REPORT_INDEX, SERIES_FIN_HIST)


RETRIES, RETRY_WAIT = 3, 60.0          # JSON이 아닌 응답(점검 페이지 등)·연결 오류는 기다렸다 다시 묻는다
FIRST_VALUE_YEAR = 2015                # 다중회사 주요계정 API가 주는 첫 사업연도 (그 전 연도의 늦은 제출은 목록에만 남긴다)
SCAN_STATE = "state/dart_history_scan.json"


def daily_file(rec) -> str:
    """매일 갱신(orchestration/dart_refresh.py)이 쓰는 파일: 받은 달마다 하나. 숫자로 시작하는 연도·분기 파일보다 이름이
    뒤라서, 원본이 연도 파일에 있어도 정정본보다 먼저 읽힌다."""
    return f"daily-{rec.ingested_at_utc:%Y-%m}"


class HistoryRun:
    refreshing = False                 # 매일 갱신이면 처음부터 매일 파일에 쓴다

    def __init__(self, client, data_dir, *, now=lambda: datetime.now(timezone.utc), version=None, log=print,
                 sleep=None, retry_wait: float = RETRY_WAIT):
        import time as _time
        self.client, self.data_dir, self.now, self.log = client, Path(data_dir), now, log
        self.sleep, self.retry_wait = sleep or _time.sleep, retry_wait
        self.registry = default_registry()
        self.version = version or code_version()
        self.raw = RawStore(self.data_dir, self.registry)
        self.pit = PITFileStore(self.data_dir, self.registry, partitions={s: by_period_month for s in HISTORY_SERIES},
                                parquet_series=HISTORY_SERIES)
        self.daily = PITFileStore(self.data_dir, self.registry, partitions={s: daily_file for s in HISTORY_SERIES})

    def _daily_parts(self, series_id: str) -> list:
        return [(series_id, p.stem) for p in (self.data_dir / "pit_versions" / series_id).glob("daily-*.jsonl")]

    def _save(self, recs: list, store) -> AppendResult:
        """매일 갱신이 시작된 뒤에는 한꺼번에 채우는 실행도 매일 파일에 쓴다. 연도 파일에 넣으면 매일 파일에 있는
        원본보다 정정본이 먼저 읽힌다."""
        if not recs:
            return AppendResult(0, 0)
        started = self.refreshing or self._daily_parts(recs[0].series_id)
        return (self.daily if started else self.pit).append(recs, store=store)

    def _stored_values(self, year: int):
        """그 사업연도의 저장된 값 (연도 파일의 분할 기준은 관측 시작 월인 1월)."""
        store = self.pit.load(parts=[(SERIES_FIN_HIST, f"{year}-01")])
        for rec in self.pit.iter_records(parts=self._daily_parts(SERIES_FIN_HIST)):
            if rec.observation_period_start.year == year:        # 매일 파일에는 여러 해가 섞여 있다
                store.append(rec)
        return store

    def _save_values(self, r, year: int, code: str, changes: dict, store, m: BatchManifest) -> tuple:
        """주요계정 응답 하나에서 새로 나온 값을 저장한다. 새 값이 없으면 원본도 남기지 않는다 (매일 다시 묻는 보고서가 많다).
        반환: (응답에 든 회사, 저장한 건수, fin_records의 건수)"""
        vals = fin_values(r.rows)
        recs, counts = fin_records(vals, year, code, period_end_of(year, code), changes, contract_id=OPENDART_FINANCIALS.contract_id,
                                   raw_sha=sha256_hex(r.response.body), ingested_at_utc=self.now(), latest=store.latest)
        if recs:
            self.raw.put(contract_id=OPENDART_FINANCIALS.contract_id, source_id=OPENDART_FINANCIALS.source_id,
                         response=r.response, request_id=m.run_id)
        return vals, self._save(recs, store).added, counts

    def _retry(self, what: str, fn, m: BatchManifest):
        """일시 오류는 다시 시도하고, 그래도 안 되면 None (그 단위만 건너뛰고 경고). 인증·한도 오류는 그대로 올린다."""
        for i in range(RETRIES):
            try:
                return fn()
            except OpenDartError as e:
                if e.status not in ("parse", "800", "900"):          # 인증키·한도 등은 다시 물어도 소용없다
                    raise
                err = e
            except CollectorError as e:
                if isinstance(e, BudgetExhausted):
                    raise
                err = e
            m.count("retries")
            self.sleep(self.retry_wait * (i + 1))
        m.warnings.append(f"{what}: {type(err).__name__} {err} — {RETRIES}번 시도 뒤 건너뜀 (다음 실행에서 다시)")
        m.count("skipped_units")
        return None

    def scan(self, start: date, end: date, m: BatchManifest) -> list:
        rows, counts = [], Counter()
        store = self.pit.load([SERIES_REPORT_INDEX])
        for bgn, fin in windows(start, end):
            got_pages = self._retry(f"공시 목록 {bgn}~{fin}",
                                    lambda: self.client.list_filings(bgn, fin, None, pblntf_ty="A"), m)
            if got_pages is None:
                continue
            pages, problem = got_pages
            if problem:                                          # 쪽이 모자라면 이 기간은 다 훑은 것이 아니다
                m.warnings.append(problem)
                m.count("skipped_units")
            for p in pages:
                if not p.rows:
                    continue
                ref = self.raw.put(contract_id=OPENDART_LIST.contract_id, source_id=OPENDART_LIST.source_id,
                                   response=p.response, request_id=m.run_id)
                got, c = report_rows(p.rows, keep_unlisted=True)
                counts.update(c)
                recs = index_records(got, contract_id=OPENDART_LIST.contract_id, raw_sha=ref.sha256,
                                     ingested_at_utc=self.now(), latest=store.latest)
                m.count("index_added", self._save(recs, store).added)
                rows += got
            m.count("list_windows")
        for k, v in counts.items():
            m.count(k, v)
        return rows

    def reindex_from_raw(self, m: BatchManifest) -> int:
        """저장된 공시 목록 원본(raw/opendart_list)에서 정기보고서 행을 다시 만들어, 목록에 없는 것(예: 예전에
        건너뛴 종목코드 없는 회사)을 더한다. API를 부르지 않는다."""
        import gzip
        d = self.data_dir / "raw" / OPENDART_LIST.source_id / "objects"
        uniq, pages = {}, 0
        for f in sorted(d.rglob("*.gz")) if d.exists() else []:
            body = json.loads(gzip.decompress(f.read_bytes()).decode("utf-8"))
            if body.get("status") != "000":
                continue
            pages += 1
            got, _ = report_rows(body.get("list", []), keep_unlisted=True)
            for r in got:
                uniq.setdefault(r.rcept_no, (r, f.name.removesuffix(".gz")))    # 원본 해시 = 파일 이름
        store = self.pit.load([SERIES_REPORT_INDEX])
        recs = []
        for r, sha in uniq.values():
            recs += index_records([r], contract_id=OPENDART_LIST.contract_id, raw_sha=sha,
                                  ingested_at_utc=self.now(), latest=store.latest)
        res = self._save(recs, store)
        m.count("raw_pages", pages)
        m.count("index_added_from_raw", res.added)
        self.log(f"원본 {pages}페이지에서 정기보고서 {len(uniq):,}건, 목록에 새로 더함 {res.added:,}건")
        return res.added

    def fetch_values(self, rows: list, m: BatchManifest, *, enough=None) -> None:
        """rows에 든 보고서의 값을 묻는다. enough(보고서 키, 저장된 레코드)가 참인 보고서는 다시 묻지 않는다 (기본: 모두 묻는다)."""
        changes = last_change(rows)
        keys = {r.key for r in rows}
        by_period: dict[tuple, list] = {}
        for corp, year, code in keys:
            if year < FIRST_VALUE_YEAR:
                m.count("value_skipped_pre_api_year")
                continue
            by_period.setdefault((year, code), []).append(corp)
        stores: dict[int, object] = {}
        for (year, code), corps in sorted(by_period.items()):
            corps = sorted(set(corps))
            period_end = period_end_of(year, code)
            if year not in stores:
                stores = {year: self._stored_values(year)}
            store = stores[year]
            if enough:
                have = {c: store.latest((c, SERIES_FIN_HIST, f"fin|{code}", date(year, 1, 1), period_end, None)) for c in corps}
                corps = [c for c in corps if have[c] is None or not enough((c, year, code), have[c])]
                m.count("value_already_stored", len(have) - len(corps))
            for i in range(0, len(corps), 100):
                batch = corps[i:i + 100]
                r = self._retry(f"주요계정 {year} {code} {i // 100 + 1}번째 묶음",
                                lambda: self.client.multi_account(batch, year, code), m)
                m.count("value_calls")
                if r is None:
                    continue
                if not r.rows:
                    m.count("value_empty_batches")
                    continue
                vals, added, c = self._save_values(r, year, code, changes, store, m)
                m.count("companies_returned", len(vals))
                m.count("companies_missing", len(set(batch) - set(vals)))
                m.count("fin_added", added)
                for k, v in c.items():
                    if v:
                        m.count(f"fin_{k}", v)
            self.log(f"  {year} {code}: 회사 {len(corps)}개")

    def state(self) -> Optional[dict]:
        """빠짐없이 훑은 목록의 기간(start·end)과, 매일 갱신이 값까지 다 물은 날(valued_end). 훑은 적이 없으면 None."""
        p = self.data_dir / SCAN_STATE
        return json.loads(p.read_text()) if p.exists() else None

    def save_state(self, **changes) -> None:
        p = self.data_dir / SCAN_STATE
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({**(self.state() or {}), **changes}, indent=1) + "\n")

    def rows_from_index(self, start: date, end: date, m: BatchManifest) -> Optional[list]:
        """이전 실행이 빠짐없이 끝낸 목록 훑기(상태 파일)가 start부터 덮으면, 저장된 목록에서 정기보고서 행을
        다시 만든다 (끝은 훑은 날까지로 줄인다). start를 덮지 못하면 None (목록을 다시 훑어야 한다)."""
        st = self.state()
        if st is None or date.fromisoformat(st["start"]) > start:
            return None
        if date.fromisoformat(st["end"]) < end:                # 훑은 날까지만 쓴다 (그 뒤 접수분은 매일 수집이 맡는다)
            end = date.fromisoformat(st["end"])
            m.warnings.append(f"저장된 공시 목록이 {end}까지라 그날까지만 씀")
        rows = [r for r in rows_from_records(self.pit.iter_records([SERIES_REPORT_INDEX])) if start <= r.rcept_dt <= end]
        m.count("index_rows_reused", len(rows))
        return rows

    def fill_single(self, rows: list, m: BatchManifest, limit: Optional[int] = None,
                    years: Optional[tuple] = None) -> None:
        """다중회사 주요계정이 값을 주지 않은 (종목코드 있는 회사, 연도, 보고서)를 단일회사 주요계정으로 다시 묻는다.
        가용 시각 규칙은 같다 (마지막 재무 변경일 기준). limit: 이번에 물을 최대 건수 (시험용)."""
        changes = last_change(rows)
        lo, hi = years or (FIRST_VALUE_YEAR, 9999)
        keys = sorted({r.key for r in rows if r.stock_code and max(lo, FIRST_VALUE_YEAR) <= r.key[1] <= hi},
                      key=lambda k: (k[1], k[2], k[0]))
        if limit is not None:                                     # 시험: 여러 회사·연도가 섞이게 고정 시드로 섞는다
            import random
            random.Random(0).shuffle(keys)
            keys = sorted(keys[: limit * 50], key=lambda k: (k[1], k[2], k[0]))   # 저장 여부는 아래에서 걸러짐
        stores: dict = {}
        asked = 0
        for corp, year, code in keys:
            if limit is not None and asked >= limit:
                break
            if year not in stores:
                stores = {year: self._stored_values(year)}
            store = stores[year]
            period_end = period_end_of(year, code)
            if store.latest((corp, SERIES_FIN_HIST, f"fin|{code}", date(year, 1, 1), period_end, None)) is not None:
                continue
            asked += 1
            r = self._retry(f"단일 주요계정 {corp} {year} {code}", lambda: self.client.single_account(corp, year, code), m)
            m.count("single_calls")
            if r is None or not r.rows:
                m.count("single_empty")
                continue
            _, added, c = self._save_values(r, year, code, changes, store, m)
            m.count("single_fin_added", added)
            if c.get("no_accounts"):
                m.count("single_no_accounts", c["no_accounts"])
        self.log(f"단일회사 주요계정으로 다시 물음 {asked:,}건: 값 받음 {m.counts.get('single_fin_added', 0):,}, "
                 f"빈 응답 {m.counts.get('single_empty', 0):,}")

    def run(self, start: date, end: date, *, from_index: bool = False, only_missing: bool = False,
            reindex_raw: bool = False, single: bool = False, single_limit: Optional[int] = None,
            single_years: Optional[tuple] = None) -> BatchManifest:
        started = self.now()
        m = BatchManifest.start(run_id=f"{started:%Y%m%dT%H%M%SZ}-history", contract=OPENDART_FINANCIALS,
                                code_version=self.version, now=started, target={"start": str(start), "end": str(end)})
        try:
            if reindex_raw:
                self.reindex_from_raw(m)
            rows = self.rows_from_index(start, end, m) if from_index else None
            if from_index and rows is None:
                m.errors.append("저장된 공시 목록이 이 기간을 빠짐없이 덮는다는 기록이 없음 — from_index 없이 다시 실행")
            else:
                if rows is None:
                    rows = self.scan(start, end, m)
                    if not m.counts.get("skipped_units"):
                        self.save_state(start=str(start), end=str(end), completed_at_utc=self.now().isoformat(), rows=len(rows))
                years = Counter(r.key[1] for r in rows)
                self.log(f"정기보고서 {len(rows):,}건 (연도별 {dict(sorted(years.items()))})")
                if m.counts.get("skipped_units"):
                    # 목록에 빠진 기간이 있으면 그 기간의 [기재정정]을 놓쳐, 정정된 값을 정정 전 날짜로 저장할 수 있다
                    m.errors.append("공시 목록에 빠진 기간이 있어 값 받기를 하지 않음 (가용 시각이 이르게 잡힐 위험) — 다시 실행")
                elif single:
                    self.fill_single(rows, m, limit=single_limit, years=single_years)
                else:                                            # only_missing: 저장된 값의 정정은 확인하지 않는다
                    self.fetch_values(rows, m, enough=(lambda key, rec: True) if only_missing else None)
        except BudgetExhausted as e:
            m.warnings.append(f"{e} — 나머지는 다음 실행으로")
        except (OpenDartError, CollectorError) as e:
            m.errors.append(f"{type(e).__name__}: {e}"[:300])
        m.finish(self.now())
        m.write(self.data_dir)
        return m


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data-dir", default="data")
    ap.add_argument("--start", default="2015-01-01")
    ap.add_argument("--end", default=None, help="기본: 어제 (KST)")
    ap.add_argument("--max-calls", type=int, default=9000)
    ap.add_argument("--from-index", action="store_true",
                    help="공시 목록을 다시 훑지 않고, 이전에 빠짐없이 끝낸 훑기의 저장본으로 값만 받는다")
    ap.add_argument("--only-missing", action="store_true", help="이미 저장된 (회사, 연도, 보고서)는 건너뛴다")
    ap.add_argument("--reindex-raw", action="store_true", help="저장된 공시 목록 원본에서 목록을 다시 만든다 (API 호출 없음)")
    ap.add_argument("--single", action="store_true", help="다중회사 API가 값을 안 준 보고서를 단일회사 주요계정으로 다시 묻기")
    ap.add_argument("--single-limit", type=int, default=None, help="--single로 물을 최대 건수 (시험용)")
    ap.add_argument("--single-years", default=None, help="--single로 물을 사업연도 범위 (예: 2016-2025)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    key = os.environ.get("DART_API_KEY", "").strip()
    if not key:
        print("DART_API_KEY 환경변수가 없음", file=sys.stderr)
        return 2
    end = date.fromisoformat(args.end) if args.end else datetime.now(KST).date() - timedelta(days=1)
    from orchestration.opendart_daily import DAILY_CALL_CAP, daily_budget, record_calls
    started = datetime.now(timezone.utc)
    max_calls = daily_budget(args.data_dir, started, args.max_calls)   # 같은 날 매일 수집과 합쳐 하루 상한 안에서
    if max_calls < 100:
        print(f"오늘(KST) OpenDART 호출이 하루 상한 {DAILY_CALL_CAP}건에 가까워 실행하지 않음", file=sys.stderr)
        return 1
    client = OpenDartClient(key, budget=CallBudget(max_calls))
    try:
        m = HistoryRun(client, args.data_dir).run(date.fromisoformat(args.start), end, from_index=args.from_index,
                                                 only_missing=args.only_missing, reindex_raw=args.reindex_raw,
                                                 single=args.single, single_limit=args.single_limit,
                                                 single_years=tuple(int(x) for x in args.single_years.split("-")) if args.single_years else None)
    finally:
        record_calls(args.data_dir, started, client.budget.used)
    print(f"과거 재무 채우기: {m.status} {dict(m.counts)}")
    for w in m.warnings[:10]:
        print("경고:", w)
    for e in m.errors[:10]:
        print("오류:", e)
    print(f"호출 {client.budget.used}회 / 상한 {client.budget.max_calls}회")
    return 0 if m.status != "failed" else 1


if __name__ == "__main__":
    sys.exit(main())
