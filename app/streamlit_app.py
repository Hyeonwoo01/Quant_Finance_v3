"""화면 시작 파일. 저장소 루트에서 실행한다: streamlit run app/streamlit_app.py"""
import sys
from pathlib import Path

import streamlit as st

HERE = Path(__file__).resolve().parent
if str(HERE.parent) not in sys.path:           # Streamlit은 이 파일의 폴더만 찾으므로 저장소 루트를 더한다
    sys.path.insert(0, str(HERE.parent))
from app.fresh_code import forget_old_code     # noqa: E402  (위에서 더한 경로가 있어야 찾는다)

forget_old_code()
st.set_page_config(page_title="한국 주식 순위 예측", page_icon=":material/leaderboard:")
st.html(HERE / "style.css")
chat = st.Page("views/chat.py", title="AI에게 묻기")
page = st.navigation([st.Page("views/results.py", title="모델 성적", default=True),
                      st.Page("views/forecast.py", title="이번 달 예측"),
                      st.Page("views/company.py", title="회사별 실적과 공시"),
                      chat], position="top")
page.run()
if page is not chat:                           # 대화 화면은 맨 아래로 내려가므로 이 글이 답을 밀어낸다. 그 화면은 같은 내용을 위에 적는다
    st.divider()
    st.caption("모델 성적과 예측은 한국거래소 통계정보를 사용한 결과입니다. 재무와 공시는 금융감독원 전자공시시스템(DART) 자료입니다. "
               "검증 기록이며 투자 권유가 아닙니다.")
