"""임시 확인: 비공개 저장소의 실제 시세로 AI에게 묻기의 주가 화면이 그려지는지 본다. 모델 호출은 없다(대본대로 답하는 가짜 모델).

로그가 공개되므로 시세 값은 찍지 않는다. 날짜 수, 공급원, 그래프와 표가 있는지만 찍고, 오류도 종류와 위치만 찍는다.
"""
import json
import os
import time
import traceback
from collections import Counter
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace as NS

from streamlit.testing.v1 import AppTest

from app import private_prices
from app.private_prices import SERIES_FSC_BASE, SERIES_KRX_BASE, PriceFiles
from assistant import agent
from assistant.llm_backends import CLAUDE_MODEL, ClaudeBackend

TOKEN = os.environ["TOKEN"]


def files_check():
    files = PriceFiles(TOKEN)
    t = time.time()
    days = files.days()
    last = max(days)
    print(f"날짜 목록 {time.time() - t:.1f}초 | {len(days)}일, {min(days)} ~ {last}", dict(Counter(s for s, _ in days.values())))
    for code, back in (("005930", 91), ("005930", 365), ("005935", 91), ("000660", 91), ("247540", 91)):
        t = time.time()
        table = files.history(code, last - timedelta(days=back), last)
        want = sum(last - timedelta(days=back) <= d for d in days)
        good = bool(len(table)) and bool((table["close"] > 0).all() and (table["price"] > 0).all() and table["name"].map(bool).all())
        print(f"{code} {back}일 | {len(table)}/{want}거래일, {dict(Counter(table['series']))}, 값과 이름이 모두 있음 {good}, "
              f"기준가가 바뀐 날 {int(table['rebased'].sum())}, {time.time() - t:.1f}초")
    return files, last


def fsc_check(krx, last):
    """한국거래소 시세가 끝난 뒤를 미리 본다: 금융위 파일만으로도 같은 표가 나오는지."""
    both = private_prices.SOURCES
    private_prices.SOURCES = tuple(s for s in both if s[1] == SERIES_FSC_BASE)
    try:
        files = PriceFiles(TOKEN)
        days = files.days()
        if not days:
            print("금융위만 | 파일이 없음")
            return
        print(f"금융위만 | {len(days)}일, {min(days)} ~ {max(days)}")
        for code in ("005930", "005935", "247540"):
            a = files.history(code, last - timedelta(days=60), last).set_index("day")
            b = krx.history(code, last - timedelta(days=60), last).set_index("day")
            b = b[b["series"] == SERIES_KRX_BASE]
            same = a.index.intersection(b.index)
            print(f"{code} | 금융위 {len(a)}일, 겹치는 날 {len(same)}, 종가가 같은 날 {int((a.loc[same, 'close'] == b.loc[same, 'close']).sum())}, "
                  f"기준가가 같은 날 {int((a.loc[same, 'base'] == b.loc[same, 'base']).sum())}")
    finally:
        private_prices.SOURCES = both


def page_check(last):
    calls = []

    def block(i, name, **args):
        return NS(type="tool_use", id=i, name=name, input=args)

    async def create(**kw):
        calls.append(json.dumps(kw, default=lambda o: o.__dict__, ensure_ascii=False))
        content = ([block("p", "show_stock_price", stock_code="005930", start=str(last - timedelta(days=91)))] if len(calls) == 1 else
                   [block("s", "submit_answer", status="ANSWERED", answer="삼성전자의 주가를 화면에 띄웠습니다.", abstain_reason=None, counter_evidence=None, claims=[])])
        return NS(content=content, stop_reason="tool_use", model=kw["model"], usage=NS(input_tokens=1, output_tokens=1))

    async def close():
        pass

    llm = NS(beta=NS(messages=NS(create=create)), close=close)
    agent.make_backend = lambda provider, *, model, system, client, api_key: ClaudeBackend(llm, CLAUDE_MODEL, system=system)
    at = AppTest.from_file(str(Path(__file__).resolve().parent / "streamlit_app.py"), default_timeout=120)
    for k, v in (("APP_PASSWORD", "확인용"), ("ANTHROPIC_API_KEY", "k"), ("FORECAST_TOKEN", TOKEN)):
        at.secrets[k] = v
    at = at.run().switch_page("views/chat.py").run()
    at.text_input[0].set_value("확인용")
    at = at.button[0].click().run()
    t = time.time()
    at = next(b for b in at.button if b.label == "삼성전자의 최근 석 달 주가를 보여 줘").click().run()
    kinds = [e.type for e in at.chat_message[-1]] if at.chat_message else []
    print(f"화면 | {time.time() - t:.1f}초, 오류 {len(at.exception)}, 경고 {len(at.warning) + len(at.error)}, 그래프 {kinds.count('vega_lite_chart')}, "
          f"종가 {[m.label for m in at.metric]}, 표 {[len(d.value) for d in at.dataframe]}행, 순서 {kinds}")
    secret = {str(int(v)) for d in at.dataframe for v in d.value["종가"]}
    print("AI에 보낸 글에 시세가 들어감", sum(v in text or f"{int(v):,}" in text for v in secret for text in calls))


try:
    page_files, latest = files_check()
    fsc_check(page_files, latest)
    page_check(latest)
except Exception as e:
    print("실패", type(e).__name__, getattr(e, "status", ""), [f"{os.path.basename(f.filename)}:{f.lineno}" for f in traceback.extract_tb(e.__traceback__)][-6:])
    raise SystemExit(1)
