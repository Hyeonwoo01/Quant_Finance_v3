"""회사별 실적·공시 화면. 주소의 ?code=005930으로 회사를 바로 열 수 있다."""
import pandas as pd
import streamlit as st

from app import shared
from app.company_results import BARS, nothing, notes, period_name, show_item, show_table
from app.formatting import CURRENCIES, korean_date
from app.public_data import CURRENCY_SINCE, FILING_URL, FOREIGN_CURRENCY, ITEMS, OTHER_FISCAL_YEAR, by_period, late_quarter

DEFAULT = "005930"


def show_results(corp: str) -> None:
    st.header("실적")
    reports = shared.reports(corp)
    other_year, currency = corp in OTHER_FISCAL_YEAR, FOREIGN_CURRENCY.get(corp, "KRW")
    if other_year:
        reports = reports[reports["quarter"] == 4]
        st.info("12월에 결산하지 않거나 여섯 달마다 결산하는 회사는 분기를 달력에 맞출 수 없어 사업연도별 실적만 보여 줍니다. "
                "아직 모으지 못한 보고서가 있을 수 있습니다.")
    if reports.empty:
        st.write("보여 줄 수 있는 정기보고서가 없습니다. 아래 공시에서 원문을 찾아 주세요.")
        return
    with st.container(horizontal=True):
        unit = "연간" if other_year else st.segmented_control("단위", list(BARS), default="분기", required=True, label_visibility="collapsed")
        span = st.segmented_control("기간", ["최근", "전체"], default="최근", required=True, label_visibility="collapsed")
    table = by_period(reports, unit)
    if nothing(table):
        st.info(f"모아 둔 보고서로는 {'한 해' if unit == '연간' else '분기별'} 실적을 알 수 없는 회사입니다. 아래 공시에서 원문을 찾아 주세요.")
        return
    if currency != "KRW":
        since = CURRENCY_SINCE.get(corp)
        st.info(f"보고서를 {CURRENCIES[currency]}로 내는 회사입니다. 금액도 보고서에 적힌 {CURRENCIES[currency]} 그대로입니다."
                + (f" {period_name(pd.Period(since))}에 통화를 바꿔 그 뒤만 보여 줍니다." if since else ""))
    if not other_year and (late := late_quarter(reports)):
        st.caption(f"{period_name(late)} 보고서는 아직 모으지 못했습니다.")
    for item in ITEMS:
        show_item(table, item, currency, BARS[unit] if span == "최근" else len(table))
    with st.expander("표로 보기"):
        show_table(table, currency)
    st.caption(notes(unit))


def show_filings(corp: str, events: pd.DataFrame, filings: pd.DataFrame) -> None:
    st.header("공시")
    which = st.segmented_control("공시 종류", ["증자·자사주·잠정 실적", "최근 공시 전체"], default="증자·자사주·잠정 실적", required=True,
                                 label_visibility="collapsed")
    recent = filings[filings["corp"] == corp]
    if which == "최근 공시 전체":
        table = recent[["date", "name", "filer", "rcept_no"]].rename(columns={"filer": "제출인"})
        st.write(f"{korean_date(filings['date'].min())}부터 매일 모은 공시입니다.")
    else:
        table = pd.concat([events[events["corp"] == corp], recent[recent["kind"] != ""]])[["date", "kind", "name", "rcept_no"]]
        table = table.rename(columns={"kind": "종류"})
        st.write("유상증자와 전환사채, 신주인수권부사채, 교환사채는 주식 수를 늘릴 수 있습니다. 자사주 매입과 주식 소각은 주주에게 돌려주는 "
                 "결정입니다. 2015년부터 모았습니다.")
    if table.empty:
        st.info("해당하는 공시가 없습니다.")
        return
    table = table.sort_values("rcept_no", ascending=False).assign(rcept_no=lambda t: FILING_URL + t["rcept_no"])
    st.dataframe(table.rename(columns={"date": "접수일", "name": "공시 이름", "rcept_no": "원문"}), hide_index=True,
                 height=min(420, 38 + 35 * len(table)),
                 column_config={"접수일": st.column_config.DateColumn(format="YYYY-MM-DD", width=105),
                                "원문": st.column_config.LinkColumn(display_text="DART에서 보기", width=115)})


def show() -> None:
    st.title("회사별 실적과 공시")
    reports, events, (companies, filings) = shared.financials(), shared.events(), shared.recent()
    names = dict(zip(companies["code"], companies["name"]))
    if "company" not in st.session_state:
        wanted = st.query_params.get("code", DEFAULT)
        st.session_state["company"] = wanted if wanted in names else DEFAULT
    code = st.selectbox("회사 이름이나 종목코드로 찾기", list(names), format_func=lambda c: f"{names[c]} {c}", key="company")
    st.query_params["code"] = code
    corp = companies.loc[companies["code"] == code, "corp"].iloc[0]
    if shared.unlocked() and (f := shared.forecast()):
        ranks = f["ranks"]
        if code in ranks.index:
            r = ranks.loc[code]
            st.write(f"**{f['decision'].month}월 예측** {len(ranks):,}개 종목 가운데 H1 {r['H1']:,}위, H2 {r['H2']:,}위")
        else:
            st.write(f"**{f['decision'].month}월 예측** 거래가 적거나 거래한 지 1년이 안 돼 예측하지 않은 종목입니다.")
    show_results(corp)
    show_filings(corp, events, filings)
    last = pd.Timestamp(reports["rcept_no"].str[:8].max())
    st.caption("공시와 코스피 회사의 정기보고서는 매일 모읍니다. "
               f"코스닥 회사의 정기보고서는 {last.year}년 {last.month}월에 모은 것이라 최근 분기가 빠진 회사가 많습니다.")


show()
