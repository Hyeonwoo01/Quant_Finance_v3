"""AI에게 묻기 화면. 저장소의 어시스턴트(assistant/)를 그대로 쓴다. 질문마다 API 비용이 들어 비밀번호를 넣어야 열린다."""
import streamlit as st

from app import shared
from app.formatting import plain_markdown
from assistant.agent import ask_sync
from assistant.llm_backends import provider_errors

PROVIDERS = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}      # 둘 다 있으면 앞의 것을 쓴다
EXAMPLES = ("삼성전자의 최근 분기 영업이익은?", "반도체 수출은 최근 석 달 동안 어떻게 변했어?", "한국은행 기준금리는 지금 몇 퍼센트야?")
REMEMBER = 3                                    # 이어서 물을 수 있게 함께 보내는 앞선 질문과 답의 수
STEPS = {"find_company": "회사를 찾는 중", "search_dart_filings": "공시를 찾는 중", "get_financials": "재무제표를 읽는 중",
         "list_macro_series": "산업·거시 지표를 찾는 중", "get_macro_series": "산업·거시 지표를 읽는 중",
         "data_permissions": "이용 조건을 확인하는 중", "submit_answer": "답을 근거와 맞춰 보는 중"}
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


def show_answer(r: dict) -> None:
    answer, check = r["submission"], r["verification"]
    if answer is None:
        st.warning(f"답을 만들지 못했습니다. 질문을 더 좁혀 다시 물어봐 주세요. ({r['error']})")
        return
    st.markdown(plain_markdown(answer["answer"]))
    if answer.get("abstain_reason"):
        st.markdown(f"**보류한 이유** {plain_markdown(answer['abstain_reason'])}")
    if answer.get("counter_evidence"):
        st.markdown(f"**함께 볼 점** {plain_markdown(answer['counter_evidence'])}")
    stamp, passed, meaning = VERDICTS[check["status"]]
    st.html(f'<div class="verdict"><span class="stamp {"stamp-pass" if passed else "stamp-open"}">{stamp}</span><span>{meaning}</span></div>')
    claims = check["claims"]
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
    past = [(h["question"], h["submission"]["answer"]) for h in history if h["submission"]][-REMEMBER:]
    with st.status("질문을 읽는 중") as box:
        try:
            return ask_sync(question, source=shared.assistant_tools(), provider=provider, api_key=shared.secret(PROVIDERS[provider]),
                            history=past, on_tool=lambda name: box.update(label=STEPS.get(name, "자료를 찾는 중"))).to_dict()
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


def show() -> None:
    st.title("AI에게 묻기")
    st.write("모아 둔 공시, 재무제표, 산업·거시 지표에서 근거를 찾아 답합니다. 답에 쓴 숫자는 프로그램이 근거와 다시 맞춰 봅니다.")
    st.caption("재무제표는 코스피 회사의 2026년 3분기 보고서부터, 공시는 2026년 11월 접수분부터 있습니다. 주가는 이용 조건 때문에 AI에 넣지 "
               "않아 답하지 못합니다.")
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
    question = st.chat_input("공시, 재무, 산업·거시 지표에 대해 물어보세요", max_chars=500)
    if not history and not question:
        with st.container(horizontal=True):
            clicked = [e for e in EXAMPLES if st.button(e)]
        question = clicked[0] if clicked else None
    if question:
        with st.chat_message("user", avatar=AVATARS["user"]):
            st.markdown(plain_markdown(question))
        with st.chat_message("assistant", avatar=AVATARS["assistant"]):
            result = answer(question, history)
        if result:
            history.append(result)
            st.rerun()
    if history and st.button("대화 지우기", type="tertiary"):
        history.clear()
        st.rerun()


show()
