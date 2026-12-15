"""산업·거시 공공 데이터 매일 수집 (관세청·한국은행 ECOS·미국 EIA). 설정: config/macro_series.json.

공급원마다 키가 있을 때만 돌고, 원본 응답(인증키 가림)과 PIT 레코드, 수집 기록을 남긴다. 한 공급원이 실패해도
다른 공급원은 계속한다. 인증키는 환경변수(DATA_GO_KR_KEY·ECOS_API_KEY·EIA_API_KEY)에서만 읽고 출력하지 않는다.

사용: python -m orchestration.macro_daily --data-dir data [--check | --probe]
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
from collectors.macro_sources import (BOK_ORG_NAMES, SERIES_ECOS, SERIES_EIA, SERIES_KCS, EcosClient, EiaClient,
                                      KcsClient, SourceError, kcs_rows, observation_records, parse_kcs)
from core.repro import code_version
from core.source_registry import BOK_ECOS, EIA, KCS_ITEMTRADE, default_registry
from storage.manifests import BatchManifest
from storage.pit_store import PITFileStore
from storage.raw_store import RawStore

KST = ZoneInfo("Asia/Seoul")
CONFIG = Path(__file__).resolve().parent.parent / "config" / "macro_series.json"
KEY_ENV = {"kcs": "DATA_GO_KR_KEY", "ecos": "ECOS_API_KEY", "eia": "EIA_API_KEY"}


def _months_back(today: date, n: int) -> tuple[str, str]:
    y, m = today.year, today.month - n
    while m <= 0:
        y, m = y - 1, m + 12
    return f"{y}{m:02d}", f"{today:%Y%m}"


def _month_windows(today: date, n: int, size: int = 12) -> list[tuple[str, str]]:
    """n개월 전부터 이번 달까지를 size개월 이하 구간으로 나눈다. 관세청 API는 한 번에 1년 이내만 조회할 수 있다."""
    y, m = today.year, today.month - n
    while m <= 0:
        y, m = y - 1, m + 12
    months = []
    while (y, m) <= (today.year, today.month):
        months.append(f"{y}{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return [(months[i], months[min(i + size, len(months)) - 1]) for i in range(0, len(months), size)]


class MacroRun:
    def __init__(self, data_dir, keys: dict, *, config: Optional[dict] = None, registry=None, max_calls: int = 300,
                 now=lambda: datetime.now(timezone.utc), version: Optional[str] = None, http_kw: Optional[dict] = None):
        self.data_dir = Path(data_dir)
        self.keys = {k: v for k, v in keys.items() if v}
        self.config = config or json.loads(CONFIG.read_text(encoding="utf-8"))
        self.registry = registry or default_registry()
        self.budget = CallBudget(max_calls)
        self.now, self.version, self.http_kw = now, version or code_version(), dict(http_kw or {})
        self.raw = RawStore(self.data_dir, self.registry)
        self.pit = PITFileStore(self.data_dir, self.registry)

    def _client(self, name):
        cls = {"kcs": KcsClient, "ecos": EcosClient, "eia": EiaClient}[name]
        return cls(self.keys[name], budget=self.budget, **self.http_kw)

    def _store(self, m: BatchManifest, contract, series_id: str, entity_id: str, provider: str, resp, obs, label: str,
               source_url: str):
        ref = self.raw.put(contract_id=contract.contract_id, source_id=contract.source_id, response=resp)
        store = self.pit.load(parts=[(series_id, entity_id)])
        recs, same = observation_records(obs, series_id=series_id, entity_id=entity_id, provider=provider,
                                         contract_id=contract.contract_id, raw_sha=ref.sha256,
                                         ingested_at_utc=self.now(), source_url=source_url, latest=store.latest)
        res = self.pit.append(recs, store=store)
        m.requests.append({"series": label, "params": resp.params, "http_status": resp.status, "sha256": ref.sha256,
                           "observations": len(obs), "added": res.added})
        m.count("added", res.added)
        m.count("unchanged", res.unchanged + same)
        m.count("series")
        if res.conflicts:
            m.warnings.append(f"{label}: 같은 revision_id인데 내용이 다름 {list(res.conflicts)[:5]}")

    def _guard(self, m: BatchManifest, label: str, fn) -> bool:
        """한 시리즈 실행. 인증 오류·예산 소진이면 False(그 공급원 중단)."""
        try:
            fn()
            return True
        except BudgetExhausted as e:
            m.errors.append(f"{label}: {e}")
            return False
        except SourceError as e:
            if e.no_data:
                m.warnings.append(f"{label}: 데이터 없음 ({e.code})")
                return True
            m.errors.append(f"{label}: {e}")
            return not e.auth
        except (CollectorError, ValueError, KeyError) as e:
            m.errors.append(f"{label}: {type(e).__name__}: {e}"[:300])
            return True

    def run_kcs(self, run_id: str) -> BatchManifest:
        cfg = self.config["kcs"]
        m = BatchManifest.start(run_id=run_id, contract=KCS_ITEMTRADE, code_version=self.version, now=self.now(),
                                target={"hs_codes": [h["code"] for h in cfg["hs_codes"]]})
        c = self._client("kcs")
        windows = _month_windows(self.now().astimezone(KST).date(), cfg.get("months_back", 14))
        stop = False
        for h in cfg["hs_codes"]:
            for start, end in windows:                            # 한 번에 1년 이내만 조회 가능
                def one(h=h, start=start, end=end):
                    resp, obs = c.itemtrade(h["code"], start, end)
                    self._store(m, KCS_ITEMTRADE, SERIES_KCS, "KR", "KCS", resp, obs,
                                f"HS{h['code']} {h['label']} {start}~{end}",
                                "https://www.data.go.kr/data/15101609/openapi.do")
                if not self._guard(m, f"HS{h['code']} {start}~{end}", one):
                    stop = True
                    break
            if stop:
                break
        m.finish(self.now())
        m.write(self.data_dir)
        return m

    def run_ecos(self, run_id: str) -> BatchManifest:
        cfg = self.config["ecos"]
        m = BatchManifest.start(run_id=run_id, contract=BOK_ECOS, code_version=self.version, now=self.now(),
                                target={"series": [f"{s['stat']}/{s['item']}" for s in cfg["series"]]})
        c = self._client("ecos")
        today = self.now().astimezone(KST).date()
        orgs: dict = {}
        for s in cfg["series"]:
            def one(s=s):
                if s["stat"] not in orgs:
                    _, org, name = c.table_org(s["stat"])
                    orgs[s["stat"]] = org
                if orgs[s["stat"]] not in BOK_ORG_NAMES:
                    m.warnings.append(f"{s['stat']}: 통계작성기관이 '{orgs[s['stat']]}'라 받지 않음 (한국은행 작성 통계만, 약관 제5조)")
                    m.count("skipped_org")
                    return
                back = s.get("back", 24)
                if s["cycle"] == "D":
                    start, end = f"{today - timedelta(days=back):%Y%m%d}", f"{today:%Y%m%d}"
                else:
                    start, end = _months_back(today, back)
                resp, obs = c.search(s["stat"], s["cycle"], start, end, s["item"])
                self._store(m, BOK_ECOS, SERIES_ECOS, "KR", "BOK", resp, obs, f"{s['stat']}/{s['item']} {s['label']}",
                            "https://ecos.bok.or.kr/")
            if not self._guard(m, f"{s['stat']}/{s['item']}", one):
                break
        m.finish(self.now())
        m.write(self.data_dir)
        return m

    def run_ecos_history(self, run_id: str) -> BatchManifest:
        """설정에 history_rule이 있는 ECOS 금리를 처음부터 받아 발표 시각 규칙을 붙여 bok_ecos_hist에 쌓는다
        (collectors/ecos_history.py). 다시 돌리면 같은 값은 건너뛴다."""
        from collectors.ecos_history import SERIES_ECOS_HIST, START, history_records
        hist = [s for s in self.config["ecos"]["series"] if s.get("history_rule")]
        m = BatchManifest.start(run_id=run_id, contract=BOK_ECOS, code_version=self.version, now=self.now(),
                                target={"series": [f"{s['stat']}/{s['item']} {s['history_rule']}" for s in hist]})
        c = self._client("ecos")
        pit = PITFileStore(self.data_dir, self.registry, parquet_series={SERIES_ECOS_HIST})
        today = self.now().astimezone(KST).date()
        for s in hist:
            def one(s=s):
                _, org, _ = c.table_org(s["stat"])
                if org not in BOK_ORG_NAMES:
                    m.warnings.append(f"{s['stat']}: 통계작성기관이 '{org}'라 받지 않음")
                    return
                end = f"{today:%Y%m%d}" if s["cycle"] == "D" else f"{today:%Y%m}"
                resp, obs = c.search(s["stat"], s["cycle"], START[s["cycle"]], end, s["item"])
                ref = self.raw.put(contract_id=BOK_ECOS.contract_id, source_id=BOK_ECOS.source_id, response=resp)
                store = pit.load(parts=[(SERIES_ECOS_HIST, "KR")])
                recs, same = history_records(obs, rule=s["history_rule"], contract_id=BOK_ECOS.contract_id,
                                             raw_sha=ref.sha256, ingested_at_utc=self.now(),
                                             source_url="https://ecos.bok.or.kr/", latest=store.latest)
                res = pit.append(recs, store=store)
                first = min((o.period_end for o in obs if o.value is not None), default=None)
                m.requests.append({"series": f"{s['stat']}/{s['item']} {s['label']}", "http_status": resp.status,
                                   "sha256": ref.sha256, "observations": len(obs), "added": res.added,
                                   "first_period": str(first)})
                m.count("added", res.added)
                m.count("unchanged", res.unchanged + same)
            if not self._guard(m, f"{s['stat']}/{s['item']}", one):
                break
        m.finish(self.now())
        m.write(self.data_dir)
        return m

    def run_eia(self, run_id: str) -> BatchManifest:
        cfg = self.config["eia"]
        m = BatchManifest.start(run_id=run_id, contract=EIA, code_version=self.version, now=self.now(),
                                target={"series": [s["series"] for s in cfg["series"]]})
        c = self._client("eia")
        start = f"{self.now().date() - timedelta(weeks=cfg.get('weeks_back', 26)):%Y-%m-%d}"
        for s in cfg["series"]:
            def one(s=s):
                resp, obs = c.series(s["route"], s["series"], s["frequency"], start)
                self._store(m, EIA, SERIES_EIA, "US", "EIA", resp, obs, f"{s['series']} {s['label']}",
                            f"https://www.eia.gov/opendata/browser/{s['route']}")
            if not self._guard(m, s["series"], one):
                break
        m.finish(self.now())
        m.write(self.data_dir)
        return m

    def ok_earlier_today(self, m: BatchManifest) -> Optional[str]:
        """같은 공급원이 같은 날(KST) 앞선 실행에서 성공했으면 그 run_id. 매일 다시 받는 목적(그날의 값·정정 관측)은
        이미 이뤘으므로, 뒤 실행의 일시적 실패(공급자 서버 장애 등)를 수집 실패로 표시하지 않는 데 쓴다."""
        day = m.started_at_utc.astimezone(KST).date()
        root = self.data_dir / "manifests" / m.source_id
        for d in (day - timedelta(days=1), day):                  # KST 하루는 UTC 날짜 두 개에 걸친다
            for f in sorted((root / f"{d:%Y-%m-%d}").glob("*.json")):
                try:
                    prev = json.loads(f.read_text(encoding="utf-8"))
                    started = datetime.fromisoformat(prev["started_at_utc"])
                except (OSError, ValueError, KeyError):
                    continue
                if (prev.get("run_id") != m.run_id and prev.get("status") == "ok" and started < m.started_at_utc
                        and started.astimezone(KST).date() == day):
                    return prev["run_id"]
        return None

    def run(self) -> dict:
        run_id = f"{self.now():%Y%m%dT%H%M%SZ}"
        out = {}
        for name, fn in (("kcs", self.run_kcs), ("ecos", self.run_ecos), ("eia", self.run_eia)):
            out[name] = fn(run_id) if name in self.keys else None
        return out

    # ---------- 점검 ----------
    def check(self) -> list[str]:
        """저장 없이 공급원마다 작은 호출 하나로 인증키·연결을 확인한다."""
        lines, today = [], self.now().astimezone(KST).date()
        tests = {
            "kcs": lambda c: f"관측 {len(c.itemtrade('8542', *_months_back(today, 2))[1])}개",
            "ecos": lambda c: "기준금리 통계표 작성기관 %r" % (c.table_org("722Y001")[1],),
            "eia": lambda c: f"관측 {len(c.series('petroleum/stoc/wstk', 'WCESTUS1', 'weekly', f'{today - timedelta(days=21)}', 5)[1])}개",
        }
        for name, env in KEY_ENV.items():
            if name not in self.keys:
                lines.append(f"{name}: {env} 없음")
                continue
            try:
                lines.append(f"{name}: 정상 ({tests[name](self._client(name))})")
            except (CollectorError, ValueError) as e:
                lines.append(f"{name}: 실패 — {e}")
        return lines

    def probe(self) -> list[str]:
        """응답 구조 확인용 (저장 없음): 관세청 첫 행 필드, ECOS 품목 코드 후보, EIA 첫 행 필드."""
        lines, today = [], self.now().astimezone(KST).date()
        if "kcs" in self.keys:
            c = self._client("kcs")
            windows = _month_windows(today, self.config["kcs"].get("months_back", 14))
            for h in self.config["kcs"]["hs_codes"]:
                for start, end in windows:                        # 수집과 같은 조회 구간으로 행 구조·총계 대조 확인
                    try:
                        r = c.raw(h["code"], start, end)
                        rows = kcs_rows(r.body)
                        months = [x for x in rows if "." in x["period"]]
                        lines.append(f"[kcs] HS{h['code']} {start}~{end} 행 {len(rows)}개, 월 {len({x['period'] for x in months})}개, "
                                     f"코드 자릿수 {dict(Counter(len(x['hs']) for x in months))}, "
                                     f"총계 행 {[(x['hs'], x['expDlr']) for x in rows if '.' not in x['period']]}")
                        exp = [o for o in parse_kcs(r.body, h["code"]) if o.metric == "export_usd"]
                        lines.append("[kcs]   월별 수출(억 달러): "
                                     + ", ".join(f"{o.period_end:%y-%m} {o.value / 1e8:,.1f}" for o in exp))
                    except (CollectorError, ValueError) as e:
                        lines.append(f"[kcs] HS{h['code']} {start}~{end} 실패 — {e}")
        if "ecos" in self.keys:
            c = self._client("ecos")
            for stat in self.config["ecos"].get("probe_tables", []):
                try:
                    _, org, name = c.table_org(stat)
                    _, rows = c.items(stat, 1, 1000)
                    lines.append(f"[ecos] {stat} {name} 작성기관 {org!r} 품목 {len(rows)}행")
                    kws = self.config["ecos"].get("probe_keywords", [])
                    for row in rows:
                        if row.get("CYCLE") == "M" and any(k in (row.get("ITEM_NAME") or "") for k in kws):
                            lines.append(f"   {row['ITEM_CODE']} (상위 {row.get('P_ITEM_CODE')}) {row['ITEM_NAME']} "
                                         f"{row.get('START_TIME')}~{row.get('END_TIME')} {row.get('UNIT_NAME')}")
                except (CollectorError, ValueError) as e:
                    lines.append(f"[ecos] {stat} 실패 — {e}")
        if "eia" in self.keys:
            c = self._client("eia")
            for s in self.config["eia"]["series"]:
                try:
                    r, obs = c.series(s["route"], s["series"], s["frequency"], f"{today - timedelta(days=30)}", 3)
                    lines.append(f"[eia] {s['series']} HTTP {r.status}, 관측 {len(obs)}개: {obs[:2]}")
                except (CollectorError, ValueError) as e:
                    lines.append(f"[eia] {s['series']} 실패 — {e}")
        return lines


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data-dir", default=os.environ.get("QF_DATA_DIR", "data"))
    ap.add_argument("--check", action="store_true", help="저장 없이 인증키·연결만 확인")
    ap.add_argument("--probe", action="store_true", help="저장 없이 응답 구조와 품목 코드 후보 출력")
    ap.add_argument("--ecos-history", action="store_true", help="ECOS 금리 과거 채우기 (발표 시각 규칙, bok_ecos_hist)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    keys = {name: os.environ.get(env, "").strip() for name, env in KEY_ENV.items()}
    if not any(keys.values()):
        print("인증키가 하나도 없음 (DATA_GO_KR_KEY·ECOS_API_KEY·EIA_API_KEY)", file=sys.stderr)
        return 2
    run = MacroRun(args.data_dir, keys)
    if args.ecos_history:
        if not keys.get("ecos"):
            print("ECOS_API_KEY 없음", file=sys.stderr)
            return 2
        m = run.run_ecos_history(datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-ecos-history")
        print(f"ECOS 과거 채우기: {m.status} {m.counts}")
        for r in m.requests:
            print(f"  {r['series']}: 관측 {r['observations']}개 (첫 기간 {r['first_period']}), 추가 {r['added']}")
        for w in m.warnings[:10] + m.errors[:10]:
            print(f"  {w}")
        return 1 if m.status == "failed" else 0
    if args.check or args.probe:
        lines = run.check() if args.check else run.probe()
        print("\n".join(lines))
        return 1 if any("실패" in ln for ln in lines) else 0
    res = run.run()
    failed = False
    for name, m in res.items():
        if m is None:
            print(f"{name}: {KEY_ENV[name]} 없음 — 건너뜀")
            continue
        print(f"{name}: {m.status} {m.counts}")
        for w in m.warnings[:10]:
            print(f"  경고: {w}")
        for e in m.errors[:10]:
            print(f"  오류: {e}")
        if m.status == "failed":
            earlier = run.ok_earlier_today(m)
            if earlier:
                print(f"  오늘(KST) 앞선 실행 {earlier}에서 이미 성공 — 이번 실패는 수집 실패로 표시하지 않음")
            else:
                failed = True
    print(f"호출 {run.budget.used}회")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
