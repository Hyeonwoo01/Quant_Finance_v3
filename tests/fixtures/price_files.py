"""주가 화면 시험용 비공개 저장소 흉내. 실제 수집·저장 코드로 하루치 기준가 파일을 만들고 GitHub API처럼 답한다. 값은 꾸민 숫자다.

가나전자(000010)는 2026-12-17에 5대 1로 액면분할했다. 12월 21일은 금융위 자료에만 있고, 18일은 두 공급원에 다 있다.
"""
import hashlib
import json
from datetime import date, datetime, timezone
from types import SimpleNamespace

from collectors import fsc_krx, krx_openapi
from collectors.base_client import RequestFailed
from core.source_registry import FSC_KRX_STOCK_PRICE, KRX_OPENAPI_STOCK
from storage.pit_store import write_parquet

NAMES = {"000010": "가나전자", "000015": "가나전자우", "100010": "마바상사"}
# 날짜 → {종목코드: (종가, 전일대비)}
KRX = {date(2026, 12, 15): {"000010": (71357, 357), "000015": (50123, 0), "100010": (3331, 1)},
       date(2026, 12, 16): {"000010": (72461, 1104), "000015": (50123, 0), "100010": (3337, 6)},
       date(2026, 12, 17): {"000010": (14593, 101), "000015": (50123, 0)},
       date(2026, 12, 18): {"000010": (14671, 78), "000015": (50123, 0), "100010": (3319, -8)}}
FSC = {date(2026, 12, 18): {"000010": (99999, 0)},                       # 두 공급원이 다르면 어느 쪽을 읽었는지 드러난다
       date(2026, 12, 21): {"000010": (14507, -164), "000015": (50123, 0), "100010": (3371, 52)}}
SAVE = dict(raw_sha="h", ingested_at_utc=datetime(2026, 12, 22, 5, 0, tzinfo=timezone.utc), latest=lambda key: None)


def krx_rows(day, prices):
    return [{"ISU_CD": c, "BAS_DD": f"{day:%Y%m%d}", "ISU_NM": NAMES[c], "MKT_NM": "KOSPI", "TDD_CLSPRC": f"{p:,}", "CMPPREVDD_PRC": f"{chg:,}"}
            for c, (p, chg) in prices.items()]


def fsc_rows(day, prices):
    return [{"isinCd": f"KR7{c}00{i}", "srtnCd": f"A{c}", "basDt": f"{day:%Y%m%d}", "itmsNm": NAMES[c], "mrktCtg": "KOSPI", "clpr": str(p),
             "vs": str(chg)} for i, (c, (p, chg)) in enumerate(prices.items())]


def build(tmp) -> dict:
    """{시리즈: {파일 이름: 내용}}"""
    out = {}
    for module, series, contract, rows, table in (
            (krx_openapi, krx_openapi.SERIES_KRX_BASE, KRX_OPENAPI_STOCK, krx_rows, KRX),
            (fsc_krx, fsc_krx.SERIES_BASE, FSC_KRX_STOCK_PRICE, fsc_rows, FSC)):
        for day, prices in table.items():
            records, counts = module.base_records(rows(day, prices), day, contract_id=contract.contract_id, **SAVE)
            assert counts["bad_rows"] == 0
            path = tmp / series / f"{day}.parquet"
            write_parquet(path, records)
            out.setdefault(series, {})[path.name] = path.read_bytes()
    return out


class FakeRepo:
    """GitHub API 대신: 폴더 목록 → 파일 목록 → 파일 내용. status를 정하면 모든 요청이 그 오류로 끝난다."""

    def __init__(self, series: dict, status: int = None):
        self.series, self.status, self.asked = series, status, []

    def get(self, path: str, params: dict):
        self.asked.append(path)
        if self.status:
            raise RequestFailed("시험", self.status, 1)
        kind, sha = path.rsplit("/", 1)
        if path == "contents/pit_versions":
            return self._json([{"name": s, "sha": s, "type": "dir"} for s in self.series])
        if kind == "git/trees":
            return self._json({"tree": [{"path": n, "sha": self.sha(b)} for n, b in self.series[sha].items()], "truncated": False})
        body = next(b for files in self.series.values() for b in files.values() if self.sha(b) == sha)
        return SimpleNamespace(body=body)

    @staticmethod
    def sha(body: bytes) -> str:
        return hashlib.sha1(body).hexdigest()

    @staticmethod
    def _json(value):
        return SimpleNamespace(json=lambda: json.loads(json.dumps(value)))
