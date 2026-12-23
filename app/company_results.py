"""회사 실적을 그리는 부분. 회사별 실적과 공시 화면과 AI에게 묻기 화면이 같은 그래프와 표를 쓴다."""
from functools import partial

import altair as alt
import pandas as pd
import streamlit as st

from app.formatting import CURRENCIES, change, money
from app.public_data import FILING_URL, ITEMS

BARS = {"분기": 12, "연간": 10}                 # 기본으로 보여 주는 막대 수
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
    bar = dict(cornerRadiusEnd=4, size=alt.ExprRef(f"min(22, 0.7 * width / {len(rows)})"), invalid="show")     # 값이 없는 분기도 자리를 비워 둔다
    return alt.Chart(rows).mark_bar(**bar).encode(
        x=alt.X(f"{'yearquarter' if quarters else 'year'}(시작):O", title=None,
                axis=alt.Axis(labelAngle=0, ticks=False, domain=False, labelPadding=6, labelExpr=label, labelOverlap=False)),
        y=alt.Y("값:Q", title=f"{unit} {CURRENCIES[currency]}",
                axis=alt.Axis(tickCount=3, domain=False, minExtent=52, format=",~r", titleAngle=0, titleAlign="left",
                              titleAnchor="end", titleY=-10, titleX=-52)),
        tooltip=["기간", "금액"]).properties(height=190)


def nothing(table: pd.DataFrame) -> bool:
    """그릴 금액이 하나도 없는 표인가."""
    return bool(table[list(ITEMS)].isna().all(axis=None))


def show_item(table: pd.DataFrame, item: str, currency: str, bars: int) -> None:
    """항목 하나: 가장 최근 금액과 1년 전보다 얼마나 달라졌는지를 한 줄로 적고, 최근 bars개 기간을 막대로 그린다."""
    name, amount, shown = ITEMS[item], partial(money, currency=currency), table.tail(bars)
    known = shown[item].dropna()
    if known.empty:
        st.write(f"**{name}** 모아 둔 자료에 최근 금액이 없습니다.")
        return
    last = known.index[-1]
    yoy = change(known.iloc[-1], table[item].get(last - (4 if last.freqstr.startswith("Q") else 1), float("nan")))
    line = f"**{name}** {period_name(last)} {amount(known.iloc[-1])}" + (f", 1년 전보다 {yoy}" if yoy else "")
    if table[item].count() == 1:                # 금융회사의 영업이익처럼 과거 자료에 없는 항목. 막대 하나로는 추이를 볼 수 없다
        st.write(f"{line}. 다른 기간의 값은 모아 둔 자료에 없습니다.")
        return
    st.write(line)
    st.altair_chart(chart(shown, item, amount, currency), alt=f"{period_name(shown.index[0])}부터 {period_name(shown.index[-1])}까지의 {name}")


def show_table(table: pd.DataFrame, currency: str) -> None:
    """모든 기간의 매출, 영업이익, 순이익과 보고서 원문 (최근 것부터)."""
    t = table[table["rcept_no"].notna()].iloc[::-1]
    st.dataframe(pd.DataFrame({"기간": [period_name(p) for p in t.index],
                               **{n: [money(v, currency) if pd.notna(v) else "" for v in t[k]] for k, n in ITEMS.items()},
                               "기준": t["fs_div"].map(BASIS).to_numpy(), "원문": (FILING_URL + t["rcept_no"]).to_numpy()}),
                 hide_index=True, column_config={"원문": st.column_config.LinkColumn(display_text="보고서 보기")})


def notes(unit: str) -> str:
    return ("보고서에 적힌 금액이며, 고쳐서 다시 낸 보고서가 있으면 고친 값입니다."
            + ("" if unit == "연간" else " 4분기는 사업보고서의 한 해 금액에서 3분기까지의 누적을 뺀 값입니다."))
