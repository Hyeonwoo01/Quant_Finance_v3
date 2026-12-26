"""화면이 쓰는 공개 자료: data 브랜치의 재무·공시 파일을 내려받아 표로 만든다. 출처: 금융감독원 전자공시시스템(DART).

저장소를 통째로 받지 않고 필요한 파일만 받는다. 공개 표시가 허용된 계약의 자료만 읽는다 (core.source_registry).
Streamlit을 쓰지 않으므로 화면 없이 시험할 수 있다.
"""
import io
import json
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from threading import Lock
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from collectors.base_client import BaseClient, RequestFailed
from collectors.opendart import SERIES_FILINGS, SERIES_FS
from collectors.opendart_corpcode import SERIES_CORP_MASTER
from collectors.opendart_events import EVENTS, FIRST, LAST, SERIES_EVENTS, event_name
from collectors.opendart_history import SERIES_FIN_HIST
from core.data_contracts import Purpose
from core.source_registry import default_registry
from feature_store.fundamental_features import SCALE_JUMP

DATA_URL = "https://raw.githubusercontent.com/Hyeonwoo01/Quant_Finance_v3/data/pit_versions"
FILING_URL = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo="
KST = ZoneInfo("Asia/Seoul")
FIN_YEARS = range(2015, 2027)                   # 과거 재무를 한꺼번에 받은 사업연도. 그 뒤 새 보고서는 매일 파일에만 들어온다
FIN_DAILY_FROM = "2026-12"                      # 매일 갱신(orchestration/dart_refresh.py)을 시작한 달
ITEMS = {"revenue": "매출", "op_income": "영업이익", "net_income": "순이익"}
ACCOUNT_IDS = {"ifrs-full_Revenue": "revenue", "dart_OperatingIncomeLoss": "op_income", "ifrs-full_ProfitLoss": "net_income",
               "ifrs-full_ProfitLossFromOperatingActivities": "op_income",         # 금융회사의 영업이익. 앞의 계정과 함께 쓰는 회사는 없다
               "ifrs-full_Assets": "assets"}                      # 매일 모으는 재무제표(dart_fs)의 표준 계정
QUARTERS = {"11013": 1, "11012": 2, "11014": 3, "11011": 4}       # 보고서 종류 → 분기 (사업보고서 = 4)
REPORT_COLUMNS = ["corp", "year", "quarter", "fs_div", "rcept_no", "assets", *(n for k in ITEMS for n in (k, f"{k}_cum"))]
KINDS = {"rights_issue": "유상증자", "convertible": "전환사채", "warrant_bond": "신주인수권부사채", "exchangeable": "교환사채",
         "buyback": "자사주 매입", "buyback_trust": "자사주 매입 신탁", "treasury_sale": "자사주 처분",
         "cancellation": "주식 소각", "prelim_earnings": "잠정 실적"}

# dart_fin_hist의 알려진 한계 (2026-12-22 검토). 자료에 결산월과 통화가 없어 해당 회사를 DART 고유번호로 적어 둔다.
# 자료를 고치면 이 목록도 없앤다.
OTHER_FISCAL_YEAR = frozenset((                # 12월 결산이 아니거나 여섯 달씩 결산하는 회사: 분기 순서가 어긋난다
    "00103644 00120872 00125576 00134316 00136341 00138747 00139685 00154718 00231691 00323868 00356839 00367385 "
    "00441243 00442455 00480525 00533793 00533836 00800084 00814786 00818472 00877174 00939942 01105621 01170962 "
    "01258428 01276594 01442966 01444380 01475609 01510489 01576102").split())
FOREIGN_CURRENCY = {corp: currency for currency, corps in {       # 보고서를 외화로 낸 회사
    "USD": "00138516 00781202 00783246 00838500 00956028 01032486 01165739 01245062 01416235 01442115 01510489 01511558 02031369",
    "CNY": "00695464 00786331 00790121 00799070 00800084 00823687 00842327 01107665 01139266 01160512 01168143 01169434 "
           "01170962 01236286 01328639",
    "HKD": "00599230 00722500"}.items() for corp in corps.split()}
CURRENCY_SINCE = {"00138516": "2019Q1", "00783246": "2024Q1", "01032486": "2023Q4", "01416235": "2022Q1"}   # 중간에 통화를 바꾼 회사


# ---------- 내려받기 ----------

def download(names, optional=frozenset(), client: BaseClient = None) -> dict:
    """{파일 이름: 내용}. 여러 파일을 함께 받는다. optional에 든 파일만 없어도 된다 (아직 만들어지지 않은 달)."""
    client = client or BaseClient(DATA_URL, max_retries=3, backoff_cap=8.0, timeout=20.0)

    def get(name):
        try:
            return client.get(name, {}).body
        except RequestFailed as e:
            if e.status == 404 and name in optional:
                return None
            raise

    with ThreadPoolExecutor(16) as pool:
        return {n: b for n, b in zip(names, pool.map(get, names)) if b is not None}


def assistant_files(client: BaseClient = None) -> tuple:
    """(폴더, fetch): AI 도구(assistant.tools.PitTools)가 물어본 파일만 그때 한 번 폴더에 내려받는다. 없는 달은 건너뛴다.
    fetch가 폴더를 붙들고 있다가, 더 쓰는 곳이 없으면 폴더도 지워진다."""
    folder, seen, lock = tempfile.TemporaryDirectory(prefix="qf-assistant-", ignore_cleanup_errors=True), set(), Lock()

    def fetch(series_id: str, part: str) -> None:
        name = f"{series_id}/{part}.jsonl"
        with lock:
            if name in seen:
                return
            for n, body in download([name], optional={name}, client=client).items():
                path = Path(folder.name) / "pit_versions" / n
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
            seen.add(name)

    return Path(folder.name), fetch


def _require_display(contract_ids) -> None:
    registry = default_registry()
    for c in set(contract_ids):
        registry.require(c, Purpose.PUBLIC_DISPLAY)


def _parquet_rows(files: dict):
    for body in files.values():
        t = pq.read_table(io.BytesIO(body), columns=["entity_id", "metric_id", "value_json", "attributes",
                                                     "observation_period_end", "source_document_id", "license_contract_id"])
        _require_display(t["license_contract_id"].to_pylist())
        yield from zip(*(t[c].to_pylist() for c in t.column_names[:-1]))


def _jsonl_rows(files: dict) -> list:
    rows = [json.loads(line) for body in files.values() for line in body.decode("utf-8").splitlines() if line]
    _require_display(r["license_contract_id"] for r in rows)
    return sorted(rows, key=lambda r: r["ingested_at_utc"])        # 뒤에 오는 행이 최신 버전


# ---------- 표 만들기 ----------

def read_companies(files: dict) -> pd.DataFrame:
    """corp, name, code. 회사마다 최신 이름 (가나다순)."""
    latest = {r["entity_id"]: json.loads(r["value"]) for r in _jsonl_rows(files)}
    df = pd.DataFrame([(c, v["corp_name"], v["stock_code"]) for c, v in latest.items() if v["stock_code"]],
                      columns=["corp", "name", "code"])
    return df.sort_values(["name", "code"], ignore_index=True)


def read_financials(files: dict, daily: dict = None) -> pd.DataFrame:
    """보고서마다 한 행: corp, year, quarter, fs_div(연결 CFS·별도 OFS), rcept_no, assets, 항목(분기 금액)과 항목_cum(누적).
    files는 한꺼번에 받은 연도 파일, daily는 그 뒤 매일 받은 달 파일이다. 같은 보고서가 여럿이면 나중에 받은 값을 쓴다."""
    rows = [(corp, metric, json.loads(value), attributes, end.year) for corp, metric, value, attributes, end, _ in _parquet_rows(files)]
    rows += [(r["entity_id"], r["metric_id"], r["value"], r["attributes"], int(r["observation_period_end"][:4]))
             for r in _jsonl_rows(daily or {})]
    out = []
    for corp, metric, value, attributes, year in rows:
        v, rcept_no = json.loads(value), json.loads(attributes)["api_rcept_no"]
        a = v["accounts"]
        out.append((corp, year, QUARTERS[metric.split("|")[-1]], v.get("fs_div"), rcept_no, a.get("assets", {}).get("amt"),
                    *(a.get(k, {}).get(s) for k in ITEMS for s in ("amt", "cum"))))
    df = pd.DataFrame(out, columns=REPORT_COLUMNS).astype(dict.fromkeys(REPORT_COLUMNS[5:], float))
    for k in ITEMS:                                               # 1분기는 분기 금액이 곧 누적이다 (누적 칸을 비운 보고서가 있다)
        df[f"{k}_cum"] = df[f"{k}_cum"].where(df["quarter"] != 1, df[k])
    return df.drop_duplicates(["corp", "year", "quarter"], keep="last")


def read_latest(files: dict) -> pd.DataFrame:
    """매일 모으는 재무제표(코스피, 회사마다 파일 하나)를 read_financials와 같은 표로. 연결이 있으면 연결, 없으면 별도.
    현금흐름표(CF)는 '당기'라고 적혀 있어도 연초부터의 누적이라 쓰지 않는다."""
    reports = {}
    for r in _jsonl_rows(files):
        fs_div, sheet, account, _, basis = (r["metric_id"].split("|") + [""] * 5)[:5]
        year, month, _ = map(int, r["observation_period_end"].split("-"))
        if month % 3 or sheet not in ("BS", "IS", "CIS") or account not in ACCOUNT_IDS or basis not in ("당기", "당기누적"):
            continue
        row = reports.setdefault((r["entity_id"], year, month // 3, fs_div), {})
        row[ACCOUNT_IDS[account] + ("_cum" if basis == "당기누적" else "")] = r["value"]
        row["rcept_no"] = max(row.get("rcept_no", ""), r["source_document_id"])
    df = pd.DataFrame([dict(zip(("corp", "year", "quarter", "fs_div"), k)) | v for k, v in reports.items()], columns=REPORT_COLUMNS)
    return df.astype(dict.fromkeys(REPORT_COLUMNS[5:], float)).sort_values("fs_div").drop_duplicates(["corp", "year", "quarter"])


def read_events(files: dict) -> pd.DataFrame:
    """과거 사건 공시 (2015-01 ~ LAST): corp, date, kind, name, rcept_no."""
    out = []
    for corp, _, value, _, day, rcept_no in _parquet_rows(files):
        v = json.loads(json.loads(value))
        out.append((corp, day, KINDS[v["event"]], "".join(f"[{t}]" for t in v["tags"]) + v["report_nm"], rcept_no))
    return pd.DataFrame(out, columns=["corp", "date", "kind", "name", "rcept_no"])


def read_filings(files: dict) -> pd.DataFrame:
    """매일 모은 공시 (LAST 다음 달부터): corp, date, kind(사건이 아니면 빈칸), name, filer, rcept_no."""
    latest = {r["source_document_id"]: r for r in _jsonl_rows(files)}
    out = []
    for no, r in latest.items():
        v = json.loads(r["value"])
        name = " ".join(v["report_nm"].split())
        out.append((r["entity_id"], r["observation_period_start"], KINDS.get(EVENTS.get(event_name(name)[0]), ""), name,
                    v["flr_nm"], no))
    df = pd.DataFrame(out, columns=["corp", "date", "kind", "name", "filer", "rcept_no"])
    return df.assign(date=pd.to_datetime(df["date"]).dt.date)


# ---------- 회사 하나 ----------

def latest_reports(corp: str) -> pd.DataFrame:
    """한 회사의 매일 모으는 재무제표. 코스닥 회사처럼 모으지 않는 회사는 빈 표."""
    name = f"{SERIES_FS}/{corp}.jsonl"
    return read_latest(download([name], optional={name}))


def merge_reports(history: pd.DataFrame, latest: pd.DataFrame, corp: str) -> pd.DataFrame:
    """과거 자료와 매일 모으는 자료를 합친다. 같은 분기는 나중에 접수된 보고서를 쓴다. 통화를 바꾼 회사는 바꾼 뒤만 남긴다.
    같은 보고서가 두 자료에 모두 있으면 매일 모으는 쪽을 쓴다 (금융회사의 영업이익은 그쪽에만 있다)."""
    r = pd.concat([history, latest]).sort_values("rcept_no", kind="stable").drop_duplicates(["year", "quarter"], keep="last")
    since = pd.Period(CURRENCY_SINCE.get(corp, "1900Q1"))
    return r[(r["year"] * 4 + r["quarter"]) >= since.year * 4 + since.quarter]


def whole_year(reports: pd.DataFrame) -> pd.Series:
    """금액이 사업연도 전체 값인 사업보고서인가. 분기·반기보고서에는 누적 금액이 함께 있고 사업보고서에는 없다."""
    return reports[[f"{k}_cum" for k in ITEMS]].isna().all(axis=1)


def quarterly(reports: pd.DataFrame) -> pd.DataFrame:
    """회사 하나의 분기 실적 (색인: 분기). 분기·반기 보고서의 금액은 석 달 값이고, 사업보고서의 마지막 분기 = 사업연도 금액 − 앞 분기까지의
    누적이다 (12월 결산이면 4분기). 두 보고서의 연결·별도가 다르거나 자산이 20배 넘게 다르거나 앞 분기의 누적이 없으면 비운다.
    모델의 실적 신호(change_features), AI가 읽는 값(assistant/tools._last_quarters)과 같은 규칙이다."""
    r = reports.set_index(pd.PeriodIndex.from_fields(year=reports["year"], quarter=reports["quarter"], freq="Q")).sort_index()
    before = r.reindex(r.index - 1)
    scale = r["assets"].where(r["assets"] > 0).to_numpy() / before["assets"].where(before["assets"] > 0).to_numpy()
    same = (r["fs_div"].to_numpy() == before["fs_div"].to_numpy()) & (scale < SCALE_JUMP) & (scale > 1 / SCALE_JUMP)
    out = {k: np.where(whole_year(r), np.where(same, r[k] - before[f"{k}_cum"].to_numpy(), np.nan), r[k]) for k in ITEMS}
    return pd.DataFrame({**out, "fs_div": r["fs_div"].to_numpy(), "rcept_no": r["rcept_no"].to_numpy()}, index=r.index)


def annual(reports: pd.DataFrame) -> pd.DataFrame:
    """회사 하나의 연간 실적 (색인: 사업연도). 사업보고서에 적힌 금액이다."""
    r = reports[(reports["quarter"] == 4) & whole_year(reports)].sort_values("year")
    return r.set_index(pd.PeriodIndex(r["year"].astype(str), freq="Y"))[[*ITEMS, "fs_div", "rcept_no"]]


def with_gaps(table: pd.DataFrame) -> pd.DataFrame:
    """처음부터 끝까지 빠진 기간도 빈 행으로 넣는다 (차트에서 빠진 분기를 붙여 그리지 않게)."""
    return table.reindex(pd.period_range(table.index[0], table.index[-1], freq=table.index.freq)) if len(table) else table


def by_period(reports: pd.DataFrame, unit: str) -> pd.DataFrame:
    """그래프와 표에 쓸 실적. unit은 '분기' 또는 '연간'."""
    return with_gaps(annual(reports) if unit == "연간" else quarterly(reports))


def late_quarter(reports: pd.DataFrame, today: date = None):
    """낼 때가 지났는데 아직 모으지 못한 분기 가운데 가장 최근 것. 없으면 None. 보고서는 분기가 끝나고 45일, 사업보고서는 90일 안에 낸다."""
    today = today or datetime.now(KST).date()
    now = pd.Period(today, freq="Q")
    due = next(q for q in (now - 1, now - 2) if today > q.end_time.date() + timedelta(days=90 if q.quarter == 4 else 45))
    return due if (reports["year"] * 4 + reports["quarter"]).max() < due.year * 4 + due.quarter else None


# ---------- 한꺼번에 ----------

def months(first: str, last: str) -> list:
    return [str(m) for m in pd.period_range(first, last, freq="M")]


def load_financials(now: datetime = None) -> pd.DataFrame:
    """모든 회사의 정기보고서. 새로 들어온 보고서가 없는 달은 매일 파일이 없다."""
    daily = [f"{SERIES_FIN_HIST}/daily-{m}.jsonl" for m in months(FIN_DAILY_FROM, f"{now or datetime.now(KST):%Y-%m}")]
    return read_financials(download([f"{SERIES_FIN_HIST}/{y}-01.parquet" for y in FIN_YEARS]), download(daily, optional=frozenset(daily)))


def load_events() -> pd.DataFrame:
    """과거 사건 공시 (한 번 모은 자료)."""
    return read_events(download([f"{SERIES_EVENTS}/{m}.parquet" for m in months(FIRST, LAST)]))


def load_recent(now: datetime = None) -> tuple:
    """매일 늘어나는 자료: (회사 목록, 최근 공시)."""
    this_month = f"{now or datetime.now(KST):%Y-%m}"
    daily = [f"{SERIES_FILINGS}/{m}.jsonl" for m in months(LAST, this_month)[1:]]
    companies = download([f"{SERIES_CORP_MASTER}/all.jsonl"])
    return read_companies(companies), read_filings(download(daily, optional=daily[-1:]))
