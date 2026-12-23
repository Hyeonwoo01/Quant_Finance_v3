"""종목의 종가: 비공개 저장소의 하루치 기준가 파일(orchestration/krx_daily.py)에서 물어본 기간만 내려받는다.

이용 조건이 시세를 다른 사람에게 주는 것을 막으므로, 값은 비밀번호로 연 화면에만 그린다. AI는 종목과 기간만 고르고 값을 받지 않는다.
받은 파일은 메모리에만 두고 디스크와 로그에 남기지 않는다. Streamlit을 쓰지 않으므로 화면 없이 시험할 수 있다.
"""
import io
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from functools import lru_cache
from typing import Annotated, Optional

import pandas as pd
import pyarrow.compute as pc
import pyarrow.parquet as pq
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from collectors.base_client import BaseClient, CollectorError
from collectors.fsc_krx import SERIES_BASE as SERIES_FSC_BASE
from collectors.krx_openapi import SERIES_KRX_BASE
from feature_store.price_panel import SOURCES, short_code

REPO_URL = "https://api.github.com/repos/Hyeonwoo01/Quant_Finance_v3_private"
LONGEST = timedelta(days=366)                  # 한 번에 띄우는 기간. 하루가 파일 하나(약 0.1MB)라 길수록 오래 걸린다
KEPT_FILES = 400                               # 다시 받지 않게 메모리에 남겨 두는 파일 수 (약 40MB)
LIST_SECONDS = 3600                            # 새로 들어온 날이 있는지 다시 보는 간격
SOURCE_NAMES = {SERIES_KRX_BASE: "“한국거래소 통계정보”", SERIES_FSC_BASE: "금융위원회 주식시세정보(공공데이터포털)"}      # 화면에 밝히는 출처


class PriceFiles:
    """비공개 저장소의 하루치 기준가 파일들. 종가 = 기준가 + 전일대비라서 이 파일만으로 종가와 조정 계수를 모두 얻는다."""

    def __init__(self, token: str, client: BaseClient = None):
        self.client = client or BaseClient(REPO_URL, max_retries=2, backoff_cap=4.0, timeout=20.0, headers={
            "Authorization": f"Bearer {token}", "Accept": "application/vnd.github.raw+json"})
        self._body = lru_cache(KEPT_FILES)(lambda sha: self.client.get(f"git/blobs/{sha}", {}).body)
        self._days, self._list_again = {}, 0.0

    def days(self) -> dict:
        """{거래일: (시세 공급원, 파일의 sha)}. 두 공급원에 다 있는 날은 모델과 같이 앞의 것을 쓴다 (price_panel.SOURCES)."""
        if time.monotonic() >= self._list_again:
            folders = {f["name"]: f["sha"] for f in self.client.get("contents/pit_versions", {}).json()}
            found = {}
            for source in reversed(SOURCES):
                if source[1] in folders:
                    files = self.client.get(f"git/trees/{folders[source[1]]}", {}).json()["tree"]
                    found |= {date.fromisoformat(f["path"][:10]): (source[1], f["sha"]) for f in files if f["path"].endswith(".parquet")}
            self._days, self._list_again = found, time.monotonic() + LIST_SECONDS
        return self._days

    def _read(self, sha: str, code: str):
        """하루치 파일에서 한 종목의 (기준가와 전일대비, 이름). 없으면 None."""
        t = pq.read_table(io.BytesIO(self._body(sha)), columns=["entity_id", "value_json", "attributes", "quality_status"])
        found = None
        for r in t.filter(pc.match_substring(t["attributes"], code)).to_pylist():
            attributes = json.loads(r["attributes"])
            if r["quality_status"] == "valid" and short_code(r["entity_id"], attributes) == code:
                found = json.loads(json.loads(r["value_json"])), attributes["name"]       # 뒤에 오는 행이 최신 버전
        return found

    def history(self, code: str, start: date, end: date) -> pd.DataFrame:
        """거래일마다 한 행: day, close(그날 종가), base(그날 기준가), price(마지막 날 기준으로 고친 종가), rebased(기준가가 바뀐 날), name, series.
        기준가는 액면분할·증자 등이 있는 날에만 앞날 종가와 다르다. 그 비율만큼 앞의 가격을 고쳐야 그래프가 이어진다."""
        days = sorted(d for d in self.days() if start <= d <= end)
        with ThreadPoolExecutor(16) as pool:
            found = list(pool.map(lambda d: self._read(self._days[d][1], code), days))
        df = pd.DataFrame([(i, d, f[0]["base"] + f[0]["chg"], f[0]["base"], f[1], self._days[d][0])
                           for i, (d, f) in enumerate(zip(days, found)) if f], columns=["n", "day", "close", "base", "name", "series"])
        ratio = (df["base"] / df["close"].shift()).where(df["n"].diff() == 1, 1.0)         # 앞날 자료가 빠졌으면 고치지 않는다
        df["price"] = df["close"] * ratio[::-1].cumprod()[::-1].shift(-1, fill_value=1.0)
        return df.assign(rebased=ratio != 1).drop(columns="n")


def price_tool(files: PriceFiles, shown: dict):
    """AI가 부르는 도구를 만든다. 그릴 표는 shown에 종목코드마다 담고(실패하면 이유를 적은 글), AI에는 띄웠다는 사실만 돌려준다."""

    def show_stock_price(
            stock_code: Annotated[str, Field(pattern="^[0-9A-Z]{6}$", description="6자리 종목코드 (find_company 결과의 stock_code). 우선주는 우선주의 코드")],
            start: Annotated[date, Field(description="첫날 (YYYY-MM-DD). 기간을 말하지 않았거나 지금 주가를 물으면 기준 시각의 석 달 전")],
            end: Annotated[Optional[date], Field(description="마지막 날 (YYYY-MM-DD). 비우면 가장 최근 거래일")] = None) -> dict:
        """한 종목의 종가와 그래프를 사용자 화면에 띄운다. 이용 조건 때문에 주가 값은 돌려주지 않는다. 한 번에 1년까지 띄운다.
        사용자가 주가를 물으면 이 도구를 부르고, 답에는 어느 회사의 어느 기간을 띄웠는지만 쓴다. 여러 회사면 회사마다 부른다."""
        try:
            days = files.days()
            first, last = min(days), min(end or date.max, max(days))
            if last - start > LONGEST:
                raise ToolError("한 번에 1년까지만 띄울 수 있다. 기간을 줄여 다시 부른다.")
            table = files.history(stock_code, start, last)
        except CollectorError as e:
            shown[stock_code] = ("주가를 읽지 못했습니다. FORECAST_TOKEN이 만료되지 않았는지, 비공개 저장소를 골라 Contents 읽기 권한을 준 토큰인지 "
                                 "확인해 주세요." if getattr(e, "status", None) in (401, 403, 404) else
                                 "주가를 내려받지 못했습니다. 잠시 뒤 다시 물어봐 주세요.")
            raise ToolError("주가 파일을 읽지 못해 띄우지 못했다. 이유는 화면에 나온다.") from None
        if table.empty:
            raise ToolError(f"{stock_code}의 시세가 이 기간에 없다. 종목코드와 기간을 확인한다. 모아 둔 시세는 {first}부터 {max(days)}까지다.")
        shown[stock_code] = table
        return {"shown": True, "stock_code": stock_code, "note": "그래프를 화면에 띄웠다. 값은 화면에만 있으므로 답에 주가 숫자나 오르내림을 쓰지 않는다."}

    return show_stock_price
