"""이번 달 예측 화면. 종목별 순위는 비밀번호를 넣어야 열린다."""
import pandas as pd
import streamlit as st

from app import shared
from app.formatting import korean_date
from app.live_forecasts import stock_name


def show() -> None:
    st.title("이번 달 예측")
    st.write("매달 첫 거래일 장이 열리기 전에 종목마다 점수를 매겨 기록합니다. 한 달 뒤 주가가 얼마일지가 아니라, 다른 종목보다 더 오를 것으로 "
             "본 순서입니다. 21거래일 뒤 실제 순위와 맞춰 봅니다.")
    if not shared.connected("FORECAST_TOKEN"):
        return
    f = shared.forecast()
    if f is None:
        st.info("예측 기록을 읽지 못했습니다. FORECAST_TOKEN이 만료되지 않았는지, 비공개 저장소를 골라 Contents 읽기 권한을 준 토큰인지 "
                "확인해 주세요.")
        return
    ranks, at = f["ranks"], f["recorded_at"]
    st.write(f"**{korean_date(f['decision'])} 판단**입니다. {korean_date(at)} {at:%H시 %M분}에 {len(ranks):,}개 종목으로 기록했습니다. "
             "장이 열린 뒤에는 기록을 고치거나 새로 넣을 수 없습니다.")
    shared.require_password("종목별 순위는 비밀번호를 넣어야 볼 수 있습니다. 비용을 뺀 수익이 아직 확인되지 않아 모두에게 공개하지 않습니다.")
    companies, _ = shared.recent()
    names = dict(zip(companies["code"], companies["name"]))
    table = pd.DataFrame({"종목": [stock_name(c, names) for c in ranks.index], "종목코드": ranks.index,
                          "H1 순위": ranks["H1"].to_numpy(), "H2 순위": ranks["H2"].to_numpy()})
    find = st.text_input("종목 찾기", placeholder="이름이나 종목코드", icon=":material/search:").replace(" ", "").lower()
    if find:
        name = table["종목"].str.replace(" ", "").str.lower()
        table = table[name.str.contains(find, regex=False) | (table["종목코드"].str.lower() == find)]
    if table.empty:
        st.info("이번 달 예측에 없는 종목입니다. 거래가 적은 종목과 거래한 지 1년이 안 된 종목은 예측하지 않습니다.")
        return
    st.dataframe(table, hide_index=True, height=min(560, 38 + 35 * len(table)),
                 column_config={c: st.column_config.NumberColumn(format="localized") for c in ("H1 순위", "H2 순위")})
    st.caption("1위가 가장 더 오를 것으로 본 종목입니다. H1과 H2는 다른 모델이라 순위가 다를 수 있습니다. 맞히는 힘은 두 종목 중 더 오를 쪽을 "
               "100번에 53번꼴로 고르는 정도라, 한두 종목을 고르는 데 쓰기에는 약합니다.")


show()
