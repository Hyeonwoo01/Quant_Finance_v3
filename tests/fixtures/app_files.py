"""화면(app/) 시험용 공개 자료 파일. 실제 수집·저장 코드로 만들어 화면이 읽는 형식과 어긋나지 않게 한다. 값은 꾸민 숫자다.

- 가나전자(00000001, 000010, 12월 결산): 2025년 1~4분기와 2026년 1·2분기는 과거 자료, 3분기는 매일 모으는 자료에만 있음
- 다라정밀(00000002, 000020): 재무 없음, 공시만 있음
"""
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from collectors.base_client import RequestFailed
from collectors.opendart import SERIES_FILINGS, FilingRef, filing_record, fs_records
from collectors.opendart_corpcode import SERIES_CORP_MASTER, master_records
from collectors.opendart_events import SERIES_EVENTS, event_records
from collectors.opendart_history import SERIES_FIN_HIST, fin_records, fin_values, period_end_of
from core.source_registry import OPENDART_CORPCODE, OPENDART_FINANCIALS, OPENDART_LIST, default_registry
from storage.pit_store import PITFileStore, by_period_month, write_parquet

GANA, DARA = "00000001", "00000002"
NOW = datetime(2026, 11, 20, 3, 0, tzinfo=timezone.utc)
SAVE = dict(raw_sha="h", ingested_at_utc=NOW)
# (연도, 보고서): 분기 금액, 누적 금액 (억 원). 사업보고서는 한 해 금액만 있다. 영업이익은 매출의 1/10
REVENUE = {(2025, "11013"): (100, 100), (2025, "11012"): (110, 210), (2025, "11014"): (120, 330), (2025, "11011"): (460, None),
           (2026, "11013"): (105, 105), (2026, "11012"): (115, 220)}


def won(eok, scale=1.0):
    return "" if eok is None else f"{round(eok * scale * 10**8):,}"


def report(corp, year, code, amount, cum=None, prev=None, prev_cum=None, *, fs="CFS", assets=1000):
    """과거 자료의 보고서 하나 (OpenDART 주요계정 응답 → 레코드): 매출, 영업이익, 자산총계. 순이익은 일부러 넣지 않는다."""
    base = {"rcept_no": f"{period_end_of(year, code):%Y%m%d}00000{corp[-1]}", "reprt_code": code, "bsns_year": str(year),
            "corp_code": corp, "stock_code": f"0000{corp[-1]}0", "fs_div": fs}
    rows = [{**base, "sj_div": "IS", "account_nm": name, "thstrm_amount": won(amount, k), "thstrm_add_amount": won(cum, k),
             "frmtrm_amount": won(prev, k), "frmtrm_add_amount": won(prev_cum, k)} for name, k in (("매출액", 1), ("영업이익", 0.1))]
    rows.append({**base, "sj_div": "BS", "account_nm": "자산총계", "thstrm_amount": won(assets)})
    return fin_records(fin_values(rows), year, code, period_end_of(year, code), {}, contract_id=OPENDART_FINANCIALS.contract_id,
                       latest=lambda key: None, **SAVE)[0]


def statement(corp, rcept_no, end, rows):
    """매일 모으는 재무제표. rows: (연결구분, 재무제표, 계정 ID, 계정명, 당기, 당기누적)."""
    ref = FilingRef(rcept_no, corp, date(2026, 11, 16), end)
    out = []
    for fs, sheet, account_id, name, amount, cum in rows:
        row = {"sj_div": sheet, "account_id": account_id, "account_nm": name, "thstrm_amount": won(amount),
               "thstrm_add_amount": won(cum), "currency": "KRW"}
        out += fs_records([row], filing=ref, fs_div=fs, contract_id=OPENDART_FINANCIALS.contract_id, latest=lambda key: None, **SAVE).records
    return out


def filing(corp, day, name, no):
    return {"corp_code": corp, "corp_name": "회사", "stock_code": "", "corp_cls": "Y", "report_nm": name, "rcept_no": f"{day}{no:06d}",
            "flr_nm": "회사", "rcept_dt": day, "rm": ""}


Q3_2026 = [("CFS", "IS", "ifrs-full_Revenue", "매출액", 125, 345), ("CFS", "IS", "dart_OperatingIncomeLoss", "영업이익", 13, 35),
           ("CFS", "IS", "ifrs-full_ProfitLoss", "분기순이익", 9, 25), ("CFS", "CF", "ifrs-full_ProfitLoss", "분기순이익", 25, None),
           ("CFS", "BS", "ifrs-full_Assets", "자산총계", 1000, None), ("OFS", "IS", "ifrs-full_Revenue", "매출액", 80, 230)]


def build(tmp) -> dict:
    """{파일 이름: 내용}. 이름은 data 브랜치의 pit_versions 아래 경로."""
    history = {y: [r for (year, code), (amt, cum) in REVENUE.items() if year == y for r in report(GANA, year, code, amt, cum)]
               for y in (2025, 2026)}
    events = event_records([filing(GANA, "20261015", "주요사항보고서(자기주식취득결정)", 1), filing(DARA, "20261016", "임시주주총회결과", 2)],
                           contract_id=OPENDART_LIST.contract_id, **SAVE)
    for name, records in [*((f"{SERIES_FIN_HIST}/{y}-01", r) for y, r in history.items()), (f"{SERIES_EVENTS}/2026-10", events)]:
        path = tmp / "pit_versions" / f"{name}.parquet"
        path.parent.mkdir(parents=True, exist_ok=True)
        write_parquet(path, records)
    companies = [{"corp_code": GANA, "corp_name": "가나전자", "stock_code": "000010", "modify_date": "20260101"},
                 {"corp_code": DARA, "corp_name": "다라정밀", "stock_code": "000020", "modify_date": "20260101"},
                 {"corp_code": "00000003", "corp_name": "비상장", "stock_code": "", "modify_date": "20260101"}]
    with patch("collectors.opendart_corpcode.MIN_LISTED", 1):          # 잘린 파일을 막는 하한 (시험 자료는 회사가 셋뿐)
        master, _ = master_records(companies, [], contract_id=OPENDART_CORPCODE.contract_id, raw_sha="h", ingested_at_utc=NOW)
    daily = [filing(GANA, "20261118", "[기재정정]주요사항보고서(유상증자결정)", 3), filing(DARA, "20261119", "최대주주변경", 4)]
    PITFileStore(tmp, default_registry(), partitions={SERIES_FILINGS: by_period_month, SERIES_CORP_MASTER: lambda r: "all"}).append([
        *master, *(filing_record(r, contract_id=OPENDART_LIST.contract_id, **SAVE) for r in daily),
        *statement(GANA, "20261116000001", date(2026, 9, 30), Q3_2026)])
    root = tmp / "pit_versions"
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


class FakeClient:
    """BaseClient 대신: 파일이 없으면 404. 아직 없는 달의 매일 공시는 빈 파일로 답한다 (시험하는 날짜와 무관하게)."""

    def __init__(self, files):
        self.files, self.asked = files, []

    def get(self, name, params):
        self.asked.append(name)
        if name in self.files:
            return SimpleNamespace(body=self.files[name])
        if name.startswith(f"{SERIES_FILINGS}/"):
            return SimpleNamespace(body=b"")
        raise RequestFailed(f"{name}: HTTP 404", 404, 1)
