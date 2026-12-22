"""과거 사건 공시 (2015년~): 증자·사채 발행, 자사주 취득·소각, 잠정실적. 계약: opendart_list_v1.

공시 목록(list.json)을 유형별로 받아 보고서명으로 사건을 가린다 (가이드 5-6·8-5). 본문은 받지 않으므로 금액은 없다.
- 회사 자신의 결정만 남긴다. "(종속회사의 주요경영사항)"처럼 다른 말이 붙은 공시는 이름이 달라 빠진다.
- 정정·첨부 꼬리표는 tags에 남긴다. 같은 사건을 두 번 세지 않는 것은 쓰는 쪽의 몫이다.
- 목록의 비고(rm)는 "나중에 정정·철회됨"을 알려 주는 미래 정보라 옮기지 않는다 (원본 응답에는 있다).
- 접수 사실은 바뀌지 않으므로 공급자 시각은 접수일 다음 세션 08:30이다 (목록에는 접수 시각이 없다).
"""
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional

import pandas as pd

from collectors.opendart import parse_rcept_dt, split_tags
from collectors.opendart_history import SOURCE_URL
from core.calendar_align import dart_available_at, first_kr_cutoff_at_or_after
from core.pit_schema import PITRecord

SERIES_EVENTS = "dart_events"
EVENTS = {"유상증자결정": "rights_issue", "유무상증자결정": "rights_issue", "전환사채권발행결정": "convertible",
          "신주인수권부사채권발행결정": "warrant_bond", "교환사채권발행결정": "exchangeable",
          "자기주식취득결정": "buyback", "자기주식취득신탁계약체결결정": "buyback_trust", "자기주식처분결정": "treasury_sale",
          "주식소각결정": "cancellation", "영업(잠정)실적(공정공시)": "prelim_earnings",
          "연결재무제표기준영업(잠정)실적(공정공시)": "prelim_earnings"}
TYPES = ("B", "I002", "I001")                      # 주요사항보고, 공정공시, 수시공시
FIRST, LAST = "2015-01", "2026-10"                 # 받는 접수월. 그 뒤 공시는 매일 수집(dart_filings)에 있다
SCAN_STATE = "state/dart_events_scan.json"         # 유형마다 목록을 빠짐없이 받은 달
_MAJOR = re.compile(r"^주요사항보고서\((.+)\)$")


def finished_months(data_dir) -> dict:
    p = Path(data_dir) / SCAN_STATE
    d = json.loads(p.read_text()) if p.exists() else {}
    return {t: list(d.get(t, [])) for t in TYPES}


def missing_months(data_dir) -> dict:
    """유형마다 아직 다 받지 못한 달. 모두 비어 있어야 과거 사건 공시를 빠짐없이 가진 것이다."""
    months = [str(m) for m in pd.period_range(FIRST, LAST, freq="M")]
    return {t: [m for m in months if m not in done] for t, done in finished_months(data_dir).items()}


def event_name(report_nm: str) -> tuple[str, tuple]:
    """보고서명 → (빈칸과 '주요사항보고서(…)' 껍데기를 뗀 이름, 꼬리표)."""
    name, tags = split_tags(report_nm)
    name = re.sub(r"\s+", "", name)
    m = _MAJOR.match(name)
    return (m.group(1) if m else name), tags


def event_records(rows: Iterable[dict], *, contract_id: str, raw_sha: str, ingested_at_utc: datetime) -> list:
    """공시 목록 행 → 사건 공시 레코드 (접수 한 건 = 레코드 하나). 사건이 아닌 공시는 뺀다."""
    out = []
    for r in rows:
        name, tags = event_name(r.get("report_nm", ""))
        event: Optional[str] = EVENTS.get(name)
        if event is None:
            continue
        corp, rcept_no, day = r["corp_code"].strip(), r["rcept_no"].strip(), parse_rcept_dt(r["rcept_dt"])
        prov = dart_available_at(day).to_pydatetime()
        value = json.dumps({"event": event, "report_nm": name, "tags": list(tags), "rcept_dt": day.isoformat(),
                            "stock_code": (r.get("stock_code") or "").strip()}, ensure_ascii=False, sort_keys=True)
        out.append(PITRecord(
            entity_id=corp, series_id=SERIES_EVENTS, metric_id=f"event|{rcept_no}", revision_id=f"{corp}|{rcept_no}",
            available_at_utc=max(prov, first_kr_cutoff_at_or_after(ingested_at_utc).to_pydatetime()),
            ingested_at_utc=ingested_at_utc, value=value, unit="json", source_provider="OpenDART", raw_payload_hash=raw_sha,
            license_contract_id=contract_id, observation_period_start=day, observation_period_end=day,
            provider_available_at_utc=prov, source_document_id=rcept_no, source_url=SOURCE_URL,
            attributes=json.dumps({"corp_name": (r.get("corp_name") or "").strip()}, ensure_ascii=False)))
    return out
