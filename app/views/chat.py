"""AI에게 묻기 화면. 저장소의 어시스턴트(assistant/)를 그대로 쓴다. 질문마다 API 비용이 들어 비밀번호를 넣어야 열린다.

주가는 AI에 보내지 않는다. AI가 종목과 기간을 고르면 프로그램이 비공개 저장소에서 읽어 이 화면에 그린다 (app/private_prices.py).
"""
import altair as alt
import pandas as pd
import streamlit as st

from app import shared
from app.formatting import korean_date, plain_markdown
from app.private_prices import SOURCE_NAMES, price_tool
from assistant.agent import ask_sync
from assistant.llm_backends import provider_errors

PROVIDERS = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}      # 둘 다 있으면 앞의 것을 쓴다
EXAMPLES = ("삼성전자의 최근 분기 영업이익은?", "한국은행 기준금리는 지금 몇 퍼센트야?", "반도체 수출은 최근 석 달 동안 어떻게 변했어?")
PRICE_EXAMPLE = "삼성전자의 최근 석 달 주가를 보여 줘"
REMEMBER = 3                                    # 이어서 물을 수 있게 함께 보내는 앞선 질문과 답의 수
STEPS = {"find_company": "회사를 찾는 중", "search_dart_filings": "공시를 찾는 중", "get_financials": "재무제표를 읽는 중",
         "list_macro_series": "산업·거시 지표를 찾는 중", "get_macro_series": "산업·거시 지표를 읽는 중",
         "data_permissions": "이용 조건을 확인하는 중", "show_stock_price": "주가를 불러오는 중",
         "submit_answer": "답을 근거와 맞춰 보는 중"}
VERDICTS = {"VERIFIED": ("확인", True, "답에 쓴 숫자를 근거와 맞춰 봤고 모두 맞습니다."),
            "WARNING": ("주의", False, "근거와 다르거나 확인하지 못한 부분이 있습니다. 아래 근거를 열어 확인해 주세요."),
            "ABSTAINED": ("보류", False, "모아 둔 자료로는 답할 수 없어 답을 보류했습니다.")}
CHECKS = {"VERIFIED": "맞음", "WARNING": "확인 필요", "ABSTAINED": "근거 없음"}
AVATARS = {"user": ":material/person:", "assistant": ":material/find_in_page:"}


def tokens(steps: list) -> str:
    """모델을 몇 번 불렀고 토큰을 얼마나 썼는지 (비용을 가늠하는 데 쓴다)."""
    used = [s["usage"] for s in steps]
    read = sum(u.get(k) or 0 for u in used for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
    return f"모델 {steps[-1]['model']}을 {len(steps)}번 불러 입력 {read:,}토큰, 출력 {sum(u.get('output_tokens') or 0 for u in used):,}토큰을 썼습니다."


def price_chart(table: pd.DataFrame) -> alt.LayerChart:
    """종가를 이은 선 하나. 가장 가까운 거래일의 값을 함께 보인다."""
    days = table["day"]
    rows = pd.DataFrame({"시각": [f"{d}T00:00" for d in days], "값": table["price"], "날짜": [korean_date(d) for d in days],
                         "종가": [f"{v:,.0f}원" for v in table["price"]],
                         "전일 대비": [f"{v:+.2%}" for v in table["close"] / table["base"] - 1]})
    span = (days.iloc[-1] - days.iloc[0]).days
    ticks = {"interval": "week", "step": 1} if span <= 45 else {"interval": "month", "step": 1 if span <= 200 else 2}
    label = ("timeFormat(datum.value, '%-m월 %-d일')" if span <= 45 else
             "timeFormat(datum.value, timeFormat(datum.value, '%-m') == '1' ? '%Y년 %-m월' : '%-m월')")
    near = alt.selection_point(nearest=True, on="pointerover", clear="pointerout", encodings=["x"], empty=False)
    line = alt.Chart(rows).mark_line(strokeWidth=2).encode(
        x=alt.X("시각:T", title=None, axis=alt.Axis(tickCount=ticks, labelExpr=label, grid=False, ticks=False, domain=False, labelPadding=6)),
        y=alt.Y("값:Q", title="원", scale=alt.Scale(zero=False),
                axis=alt.Axis(tickCount=4, domain=False, minExtent=60, format=",.0f", titleAngle=0, titleAlign="left", titleAnchor="end",
                              titleY=-10, titleX=-60)))
    cursor = alt.Chart(rows).mark_rule(color="#8593ab").encode(
        x="시각:T", opacity=alt.condition(near, alt.value(1), alt.value(0)), tooltip=["날짜", "종가", "전일 대비"]).add_params(near)
    return (cursor + line + line.mark_point(size=70, filled=True, opacity=1).transform_filter(near)).properties(height=200)


def show_price(code: str, table) -> None:
    """종목 하나의 최근 종가와 그래프. 읽지 못했으면 표 대신 이유가 온다.

    새 답이 나오면 화면이 맨 아래로 내려간다. 그래프 아래에 글을 더하면 그래프가 위로 밀려 보이지 않으므로 표만 둔다.
    """
    if isinstance(table, str):
        st.warning(table)
        return
    last, first = table.iloc[-1], table.iloc[0]
    change, several = int(last["close"] - last["base"]), len(table) > 1
    st.markdown(f"**{last['name']}** {code}"
                + (f", {korean_date(first['day'])}부터 {last['price'] / first['price'] - 1:+.1%}" if several else ""))
    fixed = table.loc[table["rebased"], "day"]
    if len(fixed):
        st.caption(f"{', '.join(map(korean_date, fixed))}에 액면분할이나 증자 등으로 기준가가 바뀌어 그 전 가격은 바뀐 기준에 맞춰 고쳤습니다.")
    price, chart = st.columns([1, 2])
    with price:
        st.metric(f"{korean_date(last['day'])} 종가", f"{last['close']:,}원", f"{change:+,}원 ({change / last['base']:+.2%})",
                  delta_color="red" if change > 0 else "blue", delta_description="전일 대비")
        st.caption("실시간 시세가 아니라 다음 거래일 오후에 들어오는 종가입니다. "
                   f"{', '.join(SOURCE_NAMES[s] for s in table['series'].unique())}를 사용한 결과입니다.")
    if several:
        chart.altair_chart(price_chart(table), alt=f"{last['name']}의 {korean_date(first['day'])}부터 {korean_date(last['day'])}까지 종가")
        with st.expander("표로 보기"):
            t = table.iloc[::-1]
            st.dataframe(pd.DataFrame({"날짜": t["day"], "종가": t["price"].round().astype(int), "전일 대비": t["close"] / t["base"] * 100 - 100}),
                         hide_index=True, column_config={"날짜": st.column_config.DateColumn(format="YYYY-MM-DD"),
                                                         "종가": st.column_config.NumberColumn(format="localized"),
                                                         "전일 대비": st.column_config.NumberColumn(format="%+.2f%%")})


def show_answer(r: dict) -> None:
    """AI의 답과 근거를 먼저, 프로그램이 그린 주가를 끝에 보인다."""
    if r["submission"] is None:
        st.warning(f"답을 만들지 못했습니다. 질문을 더 좁혀 다시 물어봐 주세요. ({r['error']})")
    else:
        show_submission(r)
    for code, table in r.get("prices", {}).items():
        show_price(code, table)


def show_submission(r: dict) -> None:
    answer, check = r["submission"], r["verification"]
    st.markdown(plain_markdown(answer["answer"]))
    if answer.get("abstain_reason"):
        st.markdown(f"**보류한 이유** {plain_markdown(answer['abstain_reason'])}")
    if answer.get("counter_evidence"):
        st.markdown(f"**함께 볼 점** {plain_markdown(answer['counter_evidence'])}")
    stamp, passed, meaning = VERDICTS[check["status"]]
    claims = check["claims"]
    if passed and not claims:                                             # 숫자를 쓰지 않은 답은 맞춰 볼 것도 없다
        st.caption(tokens(r["steps"]))
        return
    st.html(f'<div class="verdict"><span class="stamp {"stamp-pass" if passed else "stamp-open"}">{stamp}</span><span>{meaning}</span></div>')
    with st.expander(f"근거 {len(claims)}개" if claims else "사용량"):
        lines = [f"**{CHECKS[c['status']]}** {plain_markdown(' '.join([c['text'], *(f'({p})' for p in c['problems'])]))}"
                 + (f" [원문]({c['source_url']})" if c["source_url"] else "") for c in claims]
        lines += map(plain_markdown, check["notes"])
        if lines:
            st.markdown("\n".join(f"- {line}" for line in lines))
        sources = sorted({c["attribution"] for c in claims if c.get("attribution")})
        st.caption(" ".join([*(f"{s}." for s in sources), tokens(r["steps"])]))


def answer(question: str, history: list):
    """질문 하나에 답을 받는다. 실패하면 이유를 보여 주고 None."""
    provider = next(p for p, key in PROVIDERS.items() if shared.secret(key))
    auth, rate, status, connection = provider_errors(provider)
    past = [(h["question"], h["submission"]["answer"]) for h in history if h["submission"]][-REMEMBER:]      # 주가 표는 넣지 않는다
    files, prices = shared.price_files(), {}
    with st.status("질문을 읽는 중") as box:
        try:
            return ask_sync(question, source=shared.assistant_tools(), provider=provider, api_key=shared.secret(PROVIDERS[provider]),
                            history=past, on_tool=lambda name: box.update(label=STEPS.get(name, "자료를 찾는 중")),
                            screen_tools=[price_tool(files, prices)] if files else []).to_dict() | {"prices": prices}
        except auth:
            problem = f"API 키가 맞지 않습니다. Secrets에 넣은 {PROVIDERS[provider]}를 확인해 주세요."
        except rate:
            problem = "모델 호출 한도를 넘었습니다. 잠시 뒤 다시 물어봐 주세요."
        except status as e:
            problem = f"모델 API가 요청을 받지 않았습니다. HTTP {e.status_code}: {e.message[:200]}"
        except connection:
            problem = "모델 API에 연결하지 못했습니다. 잠시 뒤 다시 물어봐 주세요."
        box.update(label="답을 받지 못했습니다", state="error")
    st.error(problem)
    return None


def pick(question: str) -> None:
    st.session_state["picked"] = question


def show() -> None:
    st.title("AI에게 묻기")
    st.write("모아 둔 공시, 재무제표, 산업·거시 지표에서 근거를 찾아 답합니다. 답에 쓴 숫자는 프로그램이 근거와 다시 맞춰 봅니다.")
    prices = bool(shared.secret("FORECAST_TOKEN"))
    st.caption("재무제표는 코스피 회사의 2026년 3분기 보고서부터, 공시는 2026년 11월 접수분부터 있는 금융감독원 전자공시시스템(DART) 자료입니다. "
               + ("주가를 물으면 종가 그래프를 화면에 띄웁니다. 이용 조건 때문에 주가 숫자는 AI에 보내지 않습니다. " if prices else
                  "주가는 이용 조건 때문에 AI에 넣지 않아 답하지 못합니다. ")
               + "검증 기록이며 투자 권유가 아닙니다.")
    if not any(shared.secret(key) for key in PROVIDERS.values()):
        shared.connected("ANTHROPIC_API_KEY")
        return
    if not shared.connected():
        return
    shared.require_password("질문할 때마다 AI 사용료가 들어서 비밀번호를 넣어야 쓸 수 있습니다.")
    history = st.session_state.setdefault("chat", [])
    for turn in history:
        with st.chat_message("user", avatar=AVATARS["user"]):
            st.markdown(plain_markdown(turn["question"]))
        with st.chat_message("assistant", avatar=AVATARS["assistant"]):
            show_answer(turn)
    question = (st.chat_input(f"공시, 재무,{' 주가,' if prices else ''} 지표를 물어보세요", max_chars=500)
                or st.session_state.pop("picked", None))
    if question:
        with st.chat_message("user", avatar=AVATARS["user"]):
            st.markdown(plain_markdown(question))
        with st.chat_message("assistant", avatar=AVATARS["assistant"]):
            result = answer(question, history)
        if result:
            history.append(result)
            st.rerun()
    asked = {turn["question"] for turn in history}
    left = [e for e in (*([PRICE_EXAMPLE] if prices else []), *EXAMPLES) if e not in asked]
    with st.container(horizontal=True):
        for example in left[:1] if history else left:                     # 답 아래에는 한 줄에 들어가게 하나만. 줄이 늘면 답이 화면 위로 밀린다
            st.button(example, on_click=pick, args=(example,))
        if history:
            st.button("대화 지우기", type="tertiary", on_click=history.clear)


show()
