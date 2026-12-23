"""화면에만 띄우는 주가: 필요한 날만 받아 이어 붙이고, AI에는 값을 돌려주지 않는다."""
import asyncio
import json
from datetime import date

import pytest
from mcp import Client

from app import private_prices
from app.private_prices import PriceFiles, price_tool
from assistant.mcp_server import build_server
from assistant.tools import PitTools
from collectors.krx_openapi import SERIES_KRX_BASE
from tests.fixtures import price_files

D = {n: date(2026, 12, n) for n in (15, 16, 17, 18, 21)}


@pytest.fixture
def repo(tmp_path):
    return price_files.FakeRepo(price_files.build(tmp_path / "pit_versions"))


def test_history_joins_both_sources_and_fixes_prices_before_a_split(repo):
    df = PriceFiles("t", client=repo).history("000010", D[15], D[21])
    assert df["day"].tolist() == list(D.values()) and set(df["name"]) == {"가나전자"}
    assert df["close"].tolist() == [71357, 72461, 14593, 14671, 14507]                 # 18일은 KRX, 21일은 금융위
    assert df["series"].tolist() == [SERIES_KRX_BASE] * 4 + ["fsc_krx_base"]
    assert df["rebased"].tolist() == [False, False, True, False, False]
    assert df["price"].tolist()[2:] == [14593, 14671, 14507] and df["price"].iloc[1] == 14492        # 분할한 날의 기준가
    assert df["price"].iloc[0] == pytest.approx(71357 * 14492 / 72461)


def test_history_keeps_prices_as_traded_when_nothing_happened(repo):
    files = PriceFiles("t", client=repo)
    before = files.history("000010", D[15], D[16])
    assert before["price"].tolist() == before["close"].tolist() == [71357, 72461]
    assert set(files.history("000015", D[15], D[21])["name"]) == {"가나전자우"}            # 숫자가 겹치는 다른 종목과 섞이지 않는다
    gap = files.history("100010", D[15], D[21])                                           # 17일 자료가 없는 종목
    assert gap["day"].tolist() == [D[15], D[16], D[18], D[21]] and not gap["rebased"].any()
    assert gap["price"].tolist() == [3331, 3337, 3319, 3371]
    assert files.history("999999", D[15], D[21]).empty


def test_each_day_is_downloaded_once_and_new_days_appear_after_an_hour(repo, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(private_prices.time, "monotonic", lambda: clock[0])
    files = PriceFiles("t", client=repo)
    files.history("000010", D[17], D[21])
    assert sum("blobs" in a for a in repo.asked) == 3 and len(repo.asked) == 6             # 목록 세 번, 고른 사흘
    files.history("000015", D[17], D[21])
    assert len(repo.asked) == 6
    day = repo.series[SERIES_KRX_BASE].pop("2026-12-18.parquet")
    assert D[18] in files.days()
    clock[0] += private_prices.LIST_SECONDS
    assert files.days()[D[18]][0] == "fsc_krx_base" and len(repo.asked) == 9
    assert day


def call(files, shown, **args):
    """화면이 하는 대로 도구를 MCP 서버에 더해 부른다. (오류인가, 모델이 받는 글, 도구 목록)"""
    async def go():
        async with Client(build_server(PitTools("없는 폴더"), [price_tool(files, shown)])) as c:
            tools = {t.name: t for t in (await c.list_tools()).tools}
            result = await c.call_tool("show_stock_price", args)
            return result.is_error, result.content[0].text, tools
    return asyncio.run(go())


def test_tool_keeps_values_on_the_screen(repo):
    shown = {}
    failed, text, tools = call(PriceFiles("t", client=repo), shown, stock_code="000010", start="2026-12-15")
    assert not failed and shown["000010"]["close"].iloc[-1] == 14507
    assert json.loads(text)["shown"] is True and set(json.loads(text)) == {"shown", "stock_code", "note"}
    assert "값은 돌려주지 않는다" in tools["show_stock_price"].description
    assert set(tools["show_stock_price"].input_schema["required"]) == {"stock_code", "start"}


@pytest.mark.parametrize("args, why", [
    (dict(stock_code="999999", start="2026-12-15"), "이 기간에 없다"),
    (dict(stock_code="000010", start="2026-12-23"), "2026-12-21까지다"),                    # 아직 들어오지 않은 날
    (dict(stock_code="000010", start="2025-12-01"), "1년까지만"),
    (dict(stock_code="삼성전자", start="2026-12-15"), "stock_code"),
])
def test_tool_tells_the_model_how_to_ask_again(repo, args, why):
    shown = {}
    failed, text, _ = call(PriceFiles("t", client=repo), shown, **args)
    assert failed and why in text and shown == {}


@pytest.mark.parametrize("status, why", [(404, "FORECAST_TOKEN"), (401, "FORECAST_TOKEN"), (503, "잠시 뒤")])
def test_reading_problems_are_explained_on_the_screen(status, why):
    shown = {}
    failed, text, _ = call(PriceFiles("t", client=price_files.FakeRepo({}, status)), shown, stock_code="000010", start="2026-12-15")
    assert failed and "이유는 화면에" in text and why in shown["000010"] and "FORECAST" not in text


def test_outside_clients_never_get_the_price_tool():
    async def names():
        async with Client(build_server("없는 폴더")) as c:
            return {t.name for t in (await c.list_tools()).tools}
    assert "show_stock_price" not in asyncio.run(names())
