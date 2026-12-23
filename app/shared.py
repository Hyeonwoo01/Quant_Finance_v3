"""여러 화면이 함께 쓰는 자료와 비밀번호. 내려받은 표는 서버에 한 벌만 두고 모든 방문자가 같이 읽는다 (고치지 않는다)."""
import hmac
import time

import streamlit as st

from app import live_forecasts, public_data
from app.private_prices import PriceFiles
from assistant.tools import PitTools
from collectors.base_client import CollectorError


@st.cache_resource(ttl="1d", show_spinner="회사 실적을 내려받는 중입니다. 처음에는 10초쯤 걸립니다.")
def _financials():
    return public_data.load_financials()


@st.cache_resource(ttl="1d", show_spinner="지난 공시를 내려받는 중입니다.")
def _events():
    return public_data.load_events()


@st.cache_resource(ttl="2h", show_spinner="최근 공시를 내려받는 중입니다.")
def _recent() -> tuple:
    return public_data.load_recent()


@st.cache_resource(ttl="2h", max_entries=300, show_spinner="최근 재무제표를 내려받는 중입니다.")
def _latest_reports(corp: str):
    return public_data.latest_reports(corp)


@st.cache_resource(ttl="1h", show_spinner="예측 기록을 읽는 중입니다.")
def _forecast(token: str):
    return live_forecasts.load(token)


@st.cache_resource(ttl="2h", show_spinner=False)
def assistant_tools() -> PitTools:
    """AI가 부르는 조회 도구. 자료 파일은 물어볼 때 내려받는다."""
    folder, fetch = public_data.assistant_files()
    return PitTools(folder, fetch=fetch)


@st.cache_resource(ttl="2h", max_entries=300, show_spinner=False)
def _company(corp: str) -> tuple:
    """고유번호 → (이름, 종목코드)"""
    found = assistant_tools().find_company(corp)["matches"]
    return (found[0]["corp_name"], found[0]["stock_code"]) if found else ("이 회사", "")


@st.cache_resource(max_entries=1, show_spinner=False)
def _price_files(token: str) -> PriceFiles:
    return PriceFiles(token)


def _load(loader, *args):
    try:
        return loader(*args)
    except CollectorError:                     # 실패는 캐시에 남지 않으므로 새로고침하면 다시 받는다
        st.error("자료를 내려받지 못했습니다. 잠시 뒤 새로고침해 주세요.")
        st.stop()


def financials():
    """모든 회사의 과거 정기보고서"""
    return _load(_financials)


def events():
    """과거 사건 공시"""
    return _load(_events)


def recent() -> tuple:
    """(회사 목록, 최근 공시)"""
    return _load(_recent)


def _reports(corp: str):
    past = _financials()
    return public_data.merge_reports(past[past["corp"] == corp], _latest_reports(corp), corp)


def reports(corp: str):
    """한 회사의 정기보고서 표. 과거 자료에 매일 모으는 최신 보고서를 합친다."""
    return _load(_reports, corp)


def reports_to_draw(corp: str):
    """AI의 답 아래에 그릴 (회사 이름, 종목코드, 정기보고서 표). 내려받지 못하면 None. 그래프 하나 때문에 대화까지 멈추지 않게 한다."""
    try:
        return *_company(corp), _reports(corp)
    except CollectorError:
        return None


# ---------- 비밀번호로 여는 화면 ----------

def secret(name: str):
    """Streamlit Secrets에 넣은 값. 없으면 None. 토큰과 API 키에 한글이 섞여 있으면 안내문의 예시 글자를 그대로 둔 것이다.
    그런 값은 요청에 실을 수 없으므로 넣지 않은 것으로 본다."""
    try:
        value = st.secrets.get(name)
    except FileNotFoundError:                  # secrets.toml 없이 띄운 화면
        return None
    if value is None or name == "APP_PASSWORD":
        return None if value is None else str(value)         # 따옴표 없이 적은 숫자 비밀번호도 받는다
    value = str(value).strip()
    return value if value.isascii() and value.isprintable() else None


def unlocked() -> bool:
    return bool(secret("APP_PASSWORD")) and st.session_state.get("unlocked", False)


def require_password(reason: str) -> None:
    """비밀번호를 맞힐 때까지 아래 내용을 보이지 않는다. 한 번 맞히면 이 방문 동안 다른 화면도 열린다."""
    if unlocked():
        return
    st.write(reason)
    with st.form("unlock", border=False):
        typed = st.text_input("비밀번호", type="password")
        if st.form_submit_button("열기", type="primary"):
            if hmac.compare_digest(typed.encode(), secret("APP_PASSWORD").encode()):
                st.session_state["unlocked"] = True
                st.rerun()
            time.sleep(1)                      # 비밀번호를 빠르게 여러 번 넣어 보지 못하게
            st.error("비밀번호가 맞지 않습니다.")
    st.stop()


def connected(*names: str) -> bool:
    """이 화면에 필요한 값이 Secrets에 모두 있는가. 없으면 무엇을 넣어야 하는지 알려 준다."""
    missing = [n for n in ("APP_PASSWORD", *names) if not secret(n)]
    if missing:
        st.info(f"아직 연결하지 않은 화면입니다. 앱 설정의 Secrets에 실제 값을 넣으면 열립니다: {', '.join(missing)}")
    return not missing


def forecast():
    """가장 최근 예측. 토큰과 비밀번호를 모두 넣은 화면에서만 읽고, 아니면 None."""
    token = secret("FORECAST_TOKEN")
    if not (token and secret("APP_PASSWORD")):
        return None
    found = _load(_forecast, token)
    if found is None:
        _forecast.clear()                      # 토큰의 권한을 고치면 기다리지 않고 바로 읽히게
    return found


def price_files():
    """주가 파일. 토큰을 넣고 비밀번호로 연 화면에서만 읽고, 아니면 None."""
    token = secret("FORECAST_TOKEN")
    return _price_files(token) if token and unlocked() else None
