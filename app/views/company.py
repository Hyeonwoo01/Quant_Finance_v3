"""회사별 실적·공시 화면. 주소의 ?code=005930으로 회사를 바로 열 수 있다."""
from functools import partial

import altair as alt
import pandas as pd
import streamlit as st

from app import shared
from app.formatting import CURRENCIES, change, korean_date, money
from app.public_data import (CURRENCY_SINCE, FILING_URL, FOREIGN_CURRENCY, ITEMS, OTHER_FISCAL_YEAR, annual, quarterly,
                             with_gaps)

DEFAULT = "005930"
SHORT = {"분기": 12, "연간": 10}                # 기본으로 보여 주는 막대 수
BASIS = {"CFS": "연결", "OFS": "별도"}


def period_name(p: pd.Period) -> str:
    return f"{p.year}년 {p.quarter}분기" if p.freqstr.startswith("Q") else f"{p.year}년"


def chart(table: pd.DataFrame, item: str, amount, currency: str) -> alt.Chart:
    """막대 하나가 분기(연도) 하나. 막대가 많으면 해가 바뀌는 곳에만 연도를 적고, 좁은 화면에서는 '3분기'를 '3'으로 줄인다."""
    scale, unit = next(((s, u) for s, u in ((1e12, "조"), (1e8, "억")) if table[item].abs().max() >= s), (1e4, "만"))
    rows = pd.DataFrame({"시작": table.index.to_timestamp(), "기간": [period_name(p) for p in table.index],
                         "값": table[item].to_numpy() / scale, "금액": [amount(v) if pd.notna(v) else "" for v in table[item]]})
    quarters = table.index.freqstr.startswith("Q")
    first = "timeFormat(datum.value, '%q') == '1'"
    label = ("timeFormat(datum.value, '%Y')" if not quarters else
             f"{first} ? timeFormat(datum.value, '%Y') : ''" if len(rows) > 16 else
             f"[timeFormat(datum.value, width < 480 ? '%q' : '%q분기'), {first} ? timeFormat(datum.value, '%Y년') : '']")
    return alt.Chart(rows).mark_bar(cornerRadiusEnd=4, size=alt.ExprRef(f"min(22, 0.7 * width / {len(rows)})")).encode(
        x=alt.X(f"{'yearquarter' if quarters else 'year'}(시작):O", title=None,
                axis=alt.Axis(labelAngle=0, ticks=False, domain=False, labelPadding=6, labelExpr=label, labelOverlap=False)),
        y=alt.Y("값:Q", title=f"{unit} {CURRENCIES[currency]}",
                axis=alt.Axis(tickCount=3, domain=False, minExtent=52, format=",~r", titleAngle=0, titleAlign="left",
                              titleAnchor="end", titleY=-10, titleX=-52)),
        tooltip=["기간", "금액"]).properties(height=190)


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
        unit = "연간" if other_year else st.segmented_control("단위", list(SHORT), default="분기", required=True, label_visibility="collapsed")
        span = st.segmented_control("기간", ["최근", "전체"], default="최근", required=True, label_visibility="collapsed")
    table = with_gaps(annual(reports) if unit == "연간" else quarterly(reports))
    if table.empty:
        st.info("사업보고서가 아직 없는 회사입니다.")
        return
    if currency != "KRW":
        since = CURRENCY_SINCE.get(corp)
        st.info(f"보고서를 {CURRENCIES[currency]}로 내는 회사입니다. 금액도 보고서에 적힌 {CURRENCIES[currency]} 그대로입니다."
                + (f" {period_name(pd.Period(since))}에 통화를 바꿔 그 뒤만 보여 줍니다." if since else ""))
    amount, shown, step = partial(money, currency=currency), table.tail(SHORT[unit]) if span == "최근" else table, 1 if unit == "연간" else 4
    for item, name in ITEMS.items():
        known = shown[item].dropna()
        if known.empty:
            st.write(f"**{name}** 보고서에 이 항목이 없습니다.")
            continue
        last = known.index[-1]
        yoy = change(known.iloc[-1], table[item].get(last - step, float("nan")))
        st.write(f"**{name}** {period_name(last)} {amount(known.iloc[-1])}" + (f", 1년 전보다 {yoy}" if yoy else ""))
        st.altair_chart(chart(shown, item, amount, currency), alt=f"{period_name(shown.index[0])}부터 {period_name(shown.index[-1])}까지의 {name}")
    with st.expander("표로 보기"):
        t = table[table["rcept_no"].notna()].iloc[::-1]
        st.dataframe(pd.DataFrame({"기간": [period_name(p) for p in t.index],
                                   **{n: [amount(v) if pd.notna(v) else "" for v in t[k]] for k, n in ITEMS.items()},
                                   "기준": t["fs_div"].map(BASIS).to_numpy(), "원문": (FILING_URL + t["rcept_no"]).to_numpy()}),
                     hide_index=True, column_config={"원문": st.column_config.LinkColumn(display_text="보고서 보기")})
    st.caption("보고서에 적힌 금액이며, 고쳐서 다시 낸 보고서가 있으면 고친 값입니다. "
               + ("" if unit == "연간" else "4분기는 사업보고서의 한 해 금액에서 3분기까지의 누적을 뺀 값입니다."))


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
    (reports, events), (companies, filings) = shared.history(), shared.recent()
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
    st.caption(f"공시와 코스피 회사의 정기보고서는 매일 모읍니다. 코스닥 회사의 정기보고서는 {korean_date(last)}까지 접수된 것만 있습니다.")


show()
