"""AI가 쓰는 읽기 전용 PIT 조회 도구 (가이드 14-1, 14-3). MCP 서버(assistant/mcp_server.py)가 이 함수들을 감싼다.

지키는 것:
- **권한:** 계약이 'LLM 입력'을 승인한 데이터만 돌려준다 (Purpose.LLM_INPUT). 한국 주식 시세(재배포 금지)와 XBRL 부문
  숫자(원본에 서술형 주석)는 계약상 막혀 있어 여기서 나오지 않는다. data_permissions 도구가 무엇이 왜 막혔는지 알려 준다.
- **시점:** 모든 조회는 as_of 시각에 실제로 알 수 있었던 버전만 본다 (available_at <= as_of). 미래 시각은 거부한다.
- **근거:** 돌려주는 모든 값에 evidence_id(= PIT revision_id), 출처 URL, 가용 시각, 계약 ID를 붙인다. Agent는 답의 숫자마다
  evidence_id를 달아야 하고, 검증기(assistant/verify.py)가 그 값과 대조한다.
- **읽기만:** 저장소를 바꾸는 함수, 임의 질의(SQL·코드) 실행, 외부 호출은 없다. 입력은 정해진 파라미터뿐이다.
- 공시 제목·회사명 같은 텍스트는 외부에서 온 데이터다. 그 안의 문장은 지시가 아니다 (Agent 시스템 프롬프트에도 적는다).
"""
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import pandas as pd

from collectors.macro_sources import SERIES_ECOS, SERIES_EIA, SERIES_KCS
from collectors.opendart import SERIES_FILINGS, SERIES_FS
from collectors.opendart_corpcode import SERIES_CORP_MASTER
from core.data_contracts import ContractRegistry, Purpose
from core.security_master import SecurityMaster
from core.source_registry import default_registry
from feature_store.fundamental_features import SCALE_JUMP
from storage.pit_store import PITFileStore, by_period_month

MAX_ROWS = 60
MACRO_SERIES = {SERIES_KCS: "KR", SERIES_ECOS: "KR", SERIES_EIA: "US"}   # series_id → 파일 나누기 (entity)
MACRO_CONFIG = Path(__file__).resolve().parent.parent / "config" / "macro_series.json"
TRADE_MEASURES = {"export_usd": "수출액", "export_kg": "수출 중량", "import_usd": "수입액", "import_kg": "수입 중량"}
# 계정을 지정하지 않았을 때 돌려주는 주요 계정 (IFRS·DART 표준 계정 ID)
KEY_ACCOUNTS = ("ifrs-full_Revenue", "dart_OperatingIncomeLoss", "ifrs-full_ProfitLossFromOperatingActivities", "ifrs-full_ProfitLoss",
                "ifrs-full_Assets", "ifrs-full_Liabilities", "ifrs-full_Equity")
# 흔히 쓰는 말이 가리키는 표준 계정. 회사마다 적는 이름이 달라 이름만으로는 놓친다: 코스피 회사 셋 중 하나는 매출을 '수익'이나
# '영업수익'으로 적고, 분기보고서의 순이익은 '분기순이익'인 곳이 많고, 금융회사의 영업이익은 계정 ID도 다르다
PLAIN_NAMES = {"매출액?|영업수익|수익": ("ifrs-full_Revenue",),
               "영업(이익|손익|손실)": ("dart_OperatingIncomeLoss", "ifrs-full_ProfitLossFromOperatingActivities"),
               "순(이익|손익|손실)": ("ifrs-full_ProfitLoss",)}
RESULTS = frozenset(a for ids in PLAIN_NAMES.values() for a in ids)       # 매출·영업이익·순이익
INCOME = ("IS", "CIS")                                                   # 손익계산서, 포괄손익계산서
ATTRIBUTION = {"OpenDART": "출처: 금융감독원 전자공시시스템(DART)", "KCS": "출처: 관세청, 공공데이터포털",
               "BOK": "출처: 한국은행 ECOS", "EIA": "Source: U.S. Energy Information Administration"}


class ToolError(ValueError):
    """잘못된 입력 (모델에 오류로 돌려준다)."""


def standard_accounts(name: Optional[str]) -> tuple:
    """'매출', '당기순이익(손실)'처럼 흔히 쓰는 이름 → 표준 계정 ID. '매출원가'처럼 다른 계정이면 빈 값."""
    plain = re.sub(r"\s|\(.*?\)", "", name or "")
    return next((ids for words, ids in PLAIN_NAMES.items() if re.fullmatch(f"(연결|별도|당기|분기|반기|누적)*({words})", plain)), ())


def _basis(statement: str, stored: str, interim: bool) -> str:
    """저장된 '당기'가 실제로 어느 기간의 금액인가. 손익계산서의 '당기'는 분기·반기보고서(interim)에서만 석 달 금액이고, 사업보고서에서는
    사업연도 전체 금액이다. 현금흐름표에는 석 달 금액이 없어 분기·반기보고서의 '당기'도 사업연도 시작부터의 누적이다."""
    if statement == "BS":
        return stored                               # 기말 잔액
    if not interim:
        return "사업연도"
    return "당기누적" if statement == "CF" else stored


def _last_quarters(rows: list, assets: dict) -> list:
    """사업보고서에는 마지막 석 달 금액이 없다. 사업연도 금액에서 석 달 전 보고서의 누적을 뺀 행을 만든다. 화면의 분기별 그래프와 같은
    규칙이라(app/public_data.quarterly) 두 보고서의 자산이 SCALE_JUMP배 넘게 다르면 단위가 어긋난 것으로 보고 만들지 않는다."""
    results = [r for r in rows if r["statement"] in INCOME and r["account_id"] in RESULTS]
    totals, out = {(r["account_id"], r["unit"], r["period_end"]): r for r in results if r["basis"] == "당기누적"}, []
    for r in results:
        if r["basis"] != "사업연도":
            continue
        end = r["period_end"]
        before = _iso((pd.Timestamp(end) - pd.offsets.MonthEnd(3)).date())
        q, scale = totals.get((r["account_id"], r["unit"], before)), assets.get(end, 0) / (assets.get(before) or float("inf"))
        if q and 1 / SCALE_JUMP < scale < SCALE_JUMP:
            out.append({**r, "basis": "당기", "value": r["value"] - q["value"], "evidence_id": f"{r['evidence_id']}|마지막 석 달",
                        "derivation": f"사업보고서의 사업연도 금액에서 {before}까지의 누적을 뺀 값", "derived_from": [r["evidence_id"], q["evidence_id"]],
                        "available_at_utc": max(r["available_at_utc"], q["available_at_utc"])})
    return out


def parse_as_of(as_of: Optional[str], now: Optional[datetime] = None) -> datetime:
    """ISO 8601 시각(시간대 필수) → UTC. 비우면 지금. 미래 시각은 거부 (아직 알 수 없는 정보)."""
    now = now or datetime.now(timezone.utc)
    if not as_of:
        return now
    try:
        t = datetime.fromisoformat(as_of.replace("Z", "+00:00"))
    except ValueError:
        raise ToolError(f"as_of 형식 오류: {as_of!r} (예: 2026-11-12T08:30:00+09:00)") from None
    if t.tzinfo is None:
        raise ToolError("as_of에 시간대가 없음 (예: +09:00 또는 Z)")
    t = t.astimezone(timezone.utc)
    if t > now + timedelta(minutes=1):
        raise ToolError(f"as_of({t.isoformat()})가 현재보다 미래 — 아직 알 수 없는 정보는 조회하지 않는다")
    return t


def macro_labels() -> dict:
    """시리즈 이름 → 사람이 읽는 이름 (수집 설정의 label). 저장된 이름에는 품목이나 통계 이름이 빠진 것이 있다
    (HS8542는 '세부 품목 20개 합계', 수출물가지수 반도체는 '반도체')."""
    c = json.loads(MACRO_CONFIG.read_text(encoding="utf-8"))
    return {**{f"{SERIES_KCS}:HS{h['code']}|{m}": f"{h['label']} {name}"
               for h in c["kcs"]["hs_codes"] for m, name in TRADE_MEASURES.items()},
            **{f"{SERIES_ECOS}:{s['stat']}/{s['item']}|value": s["label"] for s in c["ecos"]["series"]},
            **{f"{SERIES_EIA}:{s['series']}|value": s["label"] for s in c["eia"]["series"]}}


def _corp_code(v: str) -> str:
    """모델이 넣은 고유번호. 파일 이름에 쓰이므로 8자리 숫자만 받는다."""
    if not re.fullmatch(r"\d{8}", v or "", re.ASCII):
        raise ToolError(f"corp_code는 8자리 숫자여야 한다: {v!r} (find_company로 확인)")
    return v


def _iso(v) -> Optional[str]:
    if v is None or (isinstance(v, float) and pd.isna(v)) or v is pd.NaT:
        return None
    return v.isoformat() if hasattr(v, "isoformat") else str(v)


@dataclass
class PitTools:
    data_dir: Path
    registry: ContractRegistry = None
    now: callable = None
    fetch: callable = None        # fetch(series_id, part): 조회 전에 부른다. 화면은 여기서 필요한 파일만 data_dir에 내려받는다

    def __post_init__(self):
        self.data_dir = Path(self.data_dir)
        self.registry = self.registry or default_registry()
        self.now = self.now or (lambda: datetime.now(timezone.utc))
        self.labels = macro_labels()
        self.store = PITFileStore(self.data_dir, self.registry,
                                  partitions={SERIES_FILINGS: by_period_month, SERIES_CORP_MASTER: lambda r: "all"})

    # ---------- 공통 ----------
    def _query(self, as_of: datetime, series_id: str, parts: list, entity_id: Optional[str] = None) -> pd.DataFrame:
        for p in parts if self.fetch else ():
            self.fetch(series_id, p)
        existing = [p for p in parts if (self.data_dir / "pit_versions" / series_id / f"{p}.jsonl").exists()]
        if not existing:
            return pd.DataFrame()
        st = self.store.load(parts=[(series_id, p) for p in existing])
        return st.query_as_of(as_of, Purpose.LLM_INPUT, entity_id=entity_id, series_id=series_id)

    def _evidence(self, r) -> dict:
        c = self.registry.get(r.license_contract_id)
        return {"evidence_id": r.revision_id, "available_at_utc": _iso(r.available_at_utc),
                "source_url": r.source_url, "contract_id": r.license_contract_id,
                "attribution": ATTRIBUTION.get(r.source_provider, r.source_provider) if c and c.attribution_required else None}

    def _macro_label(self, series: str, r) -> str:
        return self.labels.get(series) or json.loads(r.attributes or "{}").get("label", "")

    def _header(self, as_of: datetime, tool: str, **params) -> dict:
        return {"tool": tool, "as_of_utc": as_of.isoformat(), "params": params,
                "note": "available_at_utc <= as_of_utc 인 버전만, LLM 입력이 허용된 데이터만 포함"}

    # ---------- 도구 ----------
    def data_permissions(self) -> dict:
        """등록된 데이터 계약별로 AI가 읽을 수 있는지와 그 근거."""
        rows = []
        for cid in sorted(c.contract_id for c in self._contracts()):
            c = self.registry.get(cid)
            rows.append({"contract_id": cid, "provider": c.provider, "data": c.series_or_endpoint,
                         "llm_input_allowed": self.registry.is_allowed(cid, Purpose.LLM_INPUT),
                         "public_display_allowed": self.registry.is_allowed(cid, Purpose.PUBLIC_DISPLAY),
                         "basis": c.permission_reference})
        return {"tool": "data_permissions", "contracts": rows,
                "note": "llm_input_allowed=false인 데이터는 도구가 돌려주지 않는다. 그 데이터에 대한 질문은 답을 보류해야 한다"}

    def _contracts(self):
        from core.source_registry import REGISTERED_CONTRACTS
        return REGISTERED_CONTRACTS

    def find_company(self, query: str, as_of: Optional[str] = None, limit: int = 10) -> dict:
        """회사명 일부, 6자리 종목코드 또는 8자리 DART 고유번호로 회사를 찾는다. as_of 시점의 매핑만."""
        t = parse_as_of(as_of, self.now())
        q = (query or "").strip()
        if not q:
            raise ToolError("query가 비어 있음")
        df = self._query(t, SERIES_CORP_MASTER, ["all"])
        out = self._header(t, "find_company", query=q)
        if df.empty:
            sm = SecurityMaster.from_records([])
            out.update(matches=[], status="BEFORE_COVERAGE",
                       message="이 시점에는 종목 식별자 매핑이 없다 (수집 시작 전). 회사를 특정할 수 없음")
            return out
        sm = SecurityMaster.from_records([_row_to_record(r) for r in df.itertuples()])
        matches = []
        for r in df.itertuples():
            d = json.loads(r.value)
            if not d["stock_code"]:
                continue
            if q in (d["stock_code"], r.entity_id) or q.replace(" ", "") in d["corp_name"].replace(" ", ""):
                exact = q in (d["stock_code"], r.entity_id) or q.replace(" ", "") == d["corp_name"].replace(" ", "")
                matches.append((not exact, len(d["corp_name"]), {"corp_code": r.entity_id, "corp_name": d["corp_name"],
                                "stock_code": d["stock_code"], **self._evidence(r)}))
        matches.sort(key=lambda m: (m[0], m[1]))
        out.update(matches=[m[2] for m in matches[:max(1, min(limit, 20))]], total_matches=len(matches),
                   status="OK" if matches else "NOT_FOUND", coverage_start_utc=_iso(sm.coverage_start_utc))
        return out

    def search_dart_filings(self, corp_code: str, as_of: Optional[str] = None, lookback_days: int = 30,
                            keyword: Optional[str] = None, limit: int = 20) -> dict:
        """한 회사의 공시 목록 (접수일이 as_of 기준 lookback_days 안이고, as_of에 이용 가능했던 것만)."""
        t, corp_code = parse_as_of(as_of, self.now()), _corp_code(corp_code)
        lookback_days = max(1, min(int(lookback_days), 366))
        start = (t - timedelta(days=lookback_days)).date()
        months = sorted({f"{d:%Y-%m}" for d in pd.date_range(start, t.date(), freq="D")})
        df = self._query(t, SERIES_FILINGS, months, entity_id=corp_code)
        rows = []
        for r in df.itertuples():
            d = json.loads(r.value)
            rcept_dt = r.observation_period_start
            if rcept_dt is None or rcept_dt < start:
                continue
            if keyword and keyword not in d["report_nm"]:
                continue
            rows.append({"rcept_no": r.source_document_id, "rcept_dt": _iso(rcept_dt), "report_nm": d["report_nm"],
                         "filer": d["flr_nm"], "remark": d["rm"], "corp_name": d["corp_name"], **self._evidence(r)})
        rows.sort(key=lambda x: x["rcept_no"], reverse=True)
        out = self._header(t, "search_dart_filings", corp_code=corp_code, lookback_days=lookback_days, keyword=keyword)
        out.update(filings=rows[:max(1, min(limit, MAX_ROWS))], total=len(rows),
                   untrusted_text=["report_nm", "filer", "remark", "corp_name"])
        return out

    def get_financials(self, corp_code: str, as_of: Optional[str] = None, account_query: Optional[str] = None,
                       consolidation: str = "CFS", statement: Optional[str] = None) -> dict:
        """정기보고서 재무제표 값 (as_of에 이용 가능했던 최신 버전).

        consolidation: CFS(연결) 또는 OFS(별도). statement: BS·IS·CIS·CF 중 하나(선택).
        account_query: 계정명 일부 또는 계정 ID(예: '영업이익', 'ifrs-full_Revenue'). 비우면 주요 계정.
            매출·영업이익·순이익은 회사가 다른 이름으로 적었어도 손익계산서의 표준 계정으로 찾는다.
        basis: '당기'는 그 분기 석 달 금액(재무상태표는 기말 잔액), '당기누적'은 사업연도 시작부터의 누적, '사업연도'는 사업연도 전체 금액.
            사업보고서가 있으면 마지막 석 달 금액도 계산해 '당기'로 더한다 (derivation에 계산 방법).
        """
        t, corp_code = parse_as_of(as_of, self.now()), _corp_code(corp_code)
        if consolidation not in ("CFS", "OFS"):
            raise ToolError("consolidation은 CFS(연결) 또는 OFS(별도)")
        if statement and statement not in ("BS", "IS", "CIS", "CF"):
            raise ToolError("statement는 BS·IS·CIS·CF 중 하나")
        df = self._query(t, SERIES_FS, [corp_code], entity_id=corp_code)
        lines = [((r.metric_id.split("|") + [""] * 5)[:5], _iso(r.observation_period_end), r) for r in df.itertuples()]
        # 손익계산서에 누적 금액이 있으면 분기·반기보고서, 없으면 사업보고서다 (2026-12-23까지 모은 1,583묶음에 예외 없음)
        interim = {(fs, end) for (fs, sj, _, _, basis), end, _ in lines if sj in INCOME and basis.startswith("당기누적")}
        assets = {end: r.value for (fs, sj, aid, _, _), end, r in lines if (fs, sj, aid) == (consolidation, "BS", "ifrs-full_Assets")}
        rows, reports, standard = [], {}, standard_accounts(account_query)
        for (fs_div, sj, aid, anm, basis), end, r in lines:
            reports.setdefault(r.source_document_id, {"rcept_no": r.source_document_id, "period_end": end})
            if fs_div != consolidation or (statement and sj != statement):
                continue
            if account_query:
                if (account_query not in aid and account_query.replace(" ", "") not in anm.replace(" ", "")
                        and not (aid in standard and sj in INCOME)):
                    continue
            elif aid not in KEY_ACCOUNTS:
                continue
            rows.append({"corp_code": corp_code, "consolidation": fs_div, "statement": sj, "account_id": aid, "account_name": anm,
                         "basis": _basis(sj, basis.split("#")[0], (fs_div, end) in interim), "period_end": end,
                         "value": r.value, "unit": r.unit, "rcept_no": r.source_document_id, **self._evidence(r)})
        rows += _last_quarters(rows, assets)
        rows.sort(key=lambda x: (x["period_end"] or "", x["statement"], x["account_id"], x["basis"]), reverse=True)
        out = self._header(t, "get_financials", corp_code=corp_code, account_query=account_query,
                           consolidation=consolidation, statement=statement)
        out.update(rows=rows[:MAX_ROWS], total=len(rows), reports=sorted(reports.values(), key=lambda x: x["rcept_no"]),
                   status="OK" if rows else ("NO_DATA" if df.empty else "NO_MATCH"),
                   message=None if rows else ("이 시점에 이용 가능한 재무제표가 없다 (수집 대상은 유가증권시장 정기보고서)"
                                             if df.empty else "조건에 맞는 계정이 없다 (account_query·consolidation 확인)"))
        return out

    def list_macro_series(self, as_of: Optional[str] = None) -> dict:
        """조회할 수 있는 산업·거시 시리즈 목록 (관세청·한국은행 ECOS·미국 EIA)."""
        t = parse_as_of(as_of, self.now())
        series = []
        for sid, part in MACRO_SERIES.items():
            df = self._query(t, sid, [part])
            for metric, g in df.groupby("metric_id") if not df.empty else []:
                name, last = f"{sid}:{metric}", g.iloc[-1]
                series.append({"series": name, "label": self._macro_label(name, last), "unit": last["unit"],
                               "observations": len(g), "last_period_end": _iso(g["observation_period_end"].max())})
        out = self._header(t, "list_macro_series")
        out.update(series=sorted(series, key=lambda s: s["series"]))
        return out

    def get_macro_series(self, series: str, as_of: Optional[str] = None, last_n: int = 12) -> dict:
        """한 시리즈의 최근 관측값 (series는 list_macro_series의 이름, 예: 'bok_ecos:722Y001/0101000|value')."""
        t = parse_as_of(as_of, self.now())
        sid, _, metric = (series or "").partition(":")
        if sid not in MACRO_SERIES or not metric:
            raise ToolError(f"알 수 없는 시리즈 {series!r} — list_macro_series로 이름을 확인")
        df = self._query(t, sid, [MACRO_SERIES[sid]])
        df = df[df.metric_id == metric] if not df.empty else df
        rows = []
        for r in df.sort_values("observation_period_end").tail(max(1, min(int(last_n), MAX_ROWS))).itertuples():
            rows.append({"period_start": _iso(r.observation_period_start), "period_end": _iso(r.observation_period_end),
                         "value": r.value, "unit": r.unit,
                         "label": self._macro_label(series, r), **self._evidence(r)})
        out = self._header(t, "get_macro_series", series=series, last_n=last_n)
        out.update(rows=rows, status="OK" if rows else "NO_DATA",
                   availability_rule="공급원이 발표 시각을 주지 않아, 실제로 받은 뒤 첫 08:30 KST 컷오프부터 이용 가능")
        return out


def _row_to_record(r):
    """query_as_of 결과 행 → PITRecord (SecurityMaster용)."""
    from core.pit_schema import PITRecord
    from dataclasses import fields
    return PITRecord(**{f.name: getattr(r, f.name) for f in fields(PITRecord)})
