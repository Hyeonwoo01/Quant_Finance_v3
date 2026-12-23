"""모델 성적 화면. 숫자는 model_results.json에서 읽는다 (docs/MASTER_GUIDE.md 8-5에 적힌 값, 시험이 서로 대조한다)."""
import json
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from app.formatting import pairs_right

PERIODS = {"dev": "모델을 고를 때 쓴 기간", "after": "처음 보는 기간"}
MODELS = {
    "H1": ("시세 모델 H1", "최근 수익률, 변동성, 거래대금, 시가총액 같은 시세 지표로 두 모델을 학습해 순위를 평균합니다. "
                       "하나는 선형 모델(Ridge), 하나는 나무 모델(Gradient Boosting)입니다."),
    "H2": ("시세 모델 H2", "H1과 같은 시세 지표로 신경망(MLP)을 학습합니다."),
    "new": ("재무·공시 모델", "실적 변화, 보고서가 나온 뒤의 주가 반응, 주식 수 변화로 학습한 선형 모델입니다. "
                        "막대는 H1·H2가 이미 아는 것까지 뺀 값입니다."),
}
PROFIT = ("초과수익", "규모·변동성 몫", "종목 선택", "거래 비용")
AFTER_LABELS = {"2024": "2024년 11~12월", "2025": "2025년", "2026": "2026년 1~9월"}
TRIAL_NAMES = {"chg_avg": "다섯 신호를 같은 비중으로 평균", "chg_ridge": "다섯 신호로 학습한 선형 모델",
               "chg_ridge_ev": "증자·사채·자사주 공시까지 더해 학습한 선형 모델"}


@st.cache_data
def load_results() -> dict:
    return json.loads((Path(__file__).parents[1] / "model_results.json").read_text(encoding="utf-8"))


def finding(question: str, verdict: str, passed: bool, answer: str) -> str:
    return (f'<article class="finding"><div><h3>{question}</h3><p>{answer}</p></div>'
            f'<span class="stamp {"stamp-pass" if passed else "stamp-open"}">{verdict}</span></article>')


def findings(r: dict) -> str:
    after, new = r["price_models"]["H1"]["after"], r["new_model"]["trials"][r["new_model"]["chosen"]]
    vault, direction = r["vault"], r["direction"]
    return '<div class="findings">' + "".join([
        finding("순위를 맞히는 힘이 있나요?", "확인", True,
                f"있습니다. 모델을 고를 때 쓰지 않은 {after['days']}개월에도 남아 있었습니다. 두 종목 가운데 더 오를 쪽을 고르면 "
                f"100번에 {pairs_right(after['ic']) * 100:.0f}번꼴로 맞힙니다. 작은 회사나 덜 출렁이는 주식이 더 오르던 효과처럼 "
                f"이미 알려진 몫을 빼면 {pairs_right(after['net']) * 100:.0f}번꼴로 줄지만, 우연으로 보기는 어렵습니다."),
        finding("오를지 내릴지도 맞히나요?", "아님", False,
                f"아닙니다. 5거래일 뒤 방향을 본 실험에서 {direction['hit']}%를 맞혀, 늘 오른다고 답하는 것"
                f"({direction['always_up']}%)보다 못했습니다. 이 모델은 종목끼리의 순서만 봅니다."),
        finding("거래 비용을 빼고도 돈을 버나요?", "미확인", False,
                f"아직 모릅니다. 같은 {vault['months']}개월에 점수 상위 10% 종목을 샀다고 치고 계산하면, 비용을 빼고도 전체 평균보다 "
                f"연 {vault['excess']}%포인트 높습니다. 하지만 실력이 없어도 이만큼 나올 확률이 {vault['p']:.0%}라, "
                "미리 정한 기준(5%)에 못 미쳤습니다."),
        finding("재무와 공시를 더하면 나아지나요?", "합격" if new["passed"] else "미달", new["passed"],
                "순위를 맞히는 힘은 나아집니다. 시세 모델이 이미 아는 것을 빼고도 새 정보가 남아 미리 정한 네 기준을 모두 "
                f"통과했습니다. 다만 H1과 섞어 계산한 수익은 연 {new['mix_gain']['base']}%포인트 느는 데 그쳤습니다."),
    ]) + "</div>"


def yearly_rows(r: dict, model: str) -> pd.DataFrame:
    """차트의 막대마다 한 행. 2024년은 두 기간으로 나뉜다 (1~9월은 모델을 고를 때 쓴 기간, 11월부터 처음 보는 기간)."""
    if model == "new":
        t = r["new_model"]["trials"][r["new_model"]["chosen"]]
        dev, after = t["yearly"], {"2024년 11월~2026년 9월": t["after"]}
    else:
        dev, after = (r["price_models"][model][p]["yearly"] for p in PERIODS)
        after = {AFTER_LABELS[y]: v for y, v in after.items()}
    dev = {"2024년 1~9월" if y == "2024" else f"{y}년": v for y, v in dev.items()}
    return pd.DataFrame([(k, v, PERIODS[p]) for p, d in (("dev", dev), ("after", after)) for k, v in d.items()],
                        columns=["기간", "순위 상관", "구분"])


def yearly_chart(rows: pd.DataFrame) -> alt.Chart:
    axis = alt.Axis(labelAngle=0, ticks=False, domain=False, labelPadding=8, labelExpr="split(datum.label, ' ')")   # 두 줄로
    return alt.Chart(rows).mark_bar(cornerRadiusEnd=4, size=22).encode(
        x=alt.X("기간:N", sort=rows["기간"].tolist(), title=None, axis=axis),
        y=alt.Y("순위 상관:Q", title=None, axis=alt.Axis(format=".2f", tickCount=4, domain=False, minExtent=36)),
        color=alt.Color("구분:N", sort=[PERIODS["after"], PERIODS["dev"]], title=None, legend=alt.Legend(orient="top")),
        tooltip=["기간", alt.Tooltip("순위 상관:Q", format="+.4f"), "구분"],
    ).properties(height=260)


def averages(r: dict, model: str) -> str:
    """차트에 그린 값의 기간 평균과 t."""
    if model == "new":
        t = r["new_model"]["trials"][r["new_model"]["chosen"]]
        dev, after = (t["net"], t["net_t"]), (t["after"], t["after_t"])
    else:
        dev, after = ((d["net"], d["net_t"]) for d in (r["price_models"][model][p] for p in PERIODS))
    return f"평균은 처음 보는 기간 {after[0]:+.4f} (t {after[1]:.2f}), 모델을 고를 때 쓴 기간 {dev[0]:+.4f} (t {dev[1]:.2f})입니다."


def criteria_table(t: dict) -> str:
    """새 모델의 합격 기준 네 가지와 결과 (Markdown 표). 판정은 적어 둔 숫자로 다시 계산한다."""
    gain = t["mix_gain"]
    rows = [("뚜렷한가 (2018년~2024년 9월)", "평균 0.01 이상, t 2.5 이상", f"{t['net']:+.4f} (t {t['net_t']:.2f})",
             t["net"] >= 0.01 and t["net_t"] >= 2.5),
            ("한 시기에만 통하지 않았나", "세 시기 모두 0보다 큼", ", ".join(f"{x:+.4f}" for x in t["eras"]), min(t["eras"]) > 0),
            ("수익을 해치지 않나", "H1과 섞어도 연수익률이 1%p 넘게 낮아지지 않음",
             f"{gain['base']:+.1f}%p, 비용을 비싸게 잡으면 {gain['conservative']:+.1f}%p", min(gain.values()) >= -1),
            ("다른 시기에도 남나 (2024년 11월~2026년 9월)", "평균 0.01 이상", f"{t['after']:+.4f} (t {t['after_t']:.2f})",
             t["after"] >= 0.01)]
    return "\n".join(["| 질문 | 합격 기준 | 결과 |", "|---|---|---|",
                      *(f"| {a} | {b} | {c}<br>**{'통과' if ok else '미달'}** |" for a, b, c, ok in rows)])


def profit_table(r: dict) -> pd.DataFrame:
    rows = [(name, label, v["excess"], v["style"], v["pick"], -v["cost"], f"{v['edge_low']:+.1f} ~ {v['edge_high']:+.1f}")
            for name, d in r["price_models"].items() for label, v in (("2016.1~2024.9", d["dev"]), ("2024.11~2026.9", d["after"]))]
    return pd.DataFrame(rows, columns=["모델", "기간", *PROFIT, "선택 − 비용의 95% 구간"])


def show() -> None:
    r = load_results()
    new = r["new_model"]
    st.title("한국 주식 순위 예측 성적표")
    st.write("매달 첫 거래일 아침, 거래가 적은 종목을 뺀 코스피·코스닥 종목마다 점수를 매깁니다. 21거래일 뒤 실제 수익률 순위와 "
             "점수 순위를 맞춰 보고 성적을 냅니다. 합격 기준은 결과를 보기 전에 정해 적어 두었습니다.")
    st.html(findings(r))

    st.header("해마다 고르게 맞혔나")
    model = st.segmented_control("모델", list(MODELS), default="H1", required=True, format_func=lambda m: MODELS[m][0],
                                 label_visibility="collapsed")
    st.write(f"{MODELS[model][1]} {averages(r, model)}")
    rows = yearly_rows(r, model)
    above = int((rows["순위 상관"] > 0).sum())
    st.altair_chart(yearly_chart(rows), alt=f"{MODELS[model][0]}의 연도별 순위 상관. 막대 {len(rows)}개 중 {above}개가 0보다 큽니다.")
    st.caption("막대는 점수 순위와 실제 수익률 순위의 상관(Rank IC)에서 회사 규모와 변동성으로 설명되는 몫을 뺀 값입니다. 0이면 제비뽑기와 "
               "같고 1이면 순위를 모두 맞힌 것입니다. 0.04는 두 종목 중 더 오를 쪽을 100번에 51번꼴로 맞히는 크기입니다(정규분포로 환산).")
    with st.expander("표로 보기"):
        st.dataframe(rows, hide_index=True, column_config={"순위 상관": st.column_config.NumberColumn(format="%+.4f")})

    st.header("재무·공시 모델의 합격 기준")
    st.write("결과를 보기 전에 네 기준을 적었고, 모두 통과해야 합격입니다.")
    st.markdown(criteria_table(new["trials"][new["chosen"]]), unsafe_allow_html=True)
    with st.expander("시험한 모델 모두 보기"):
        st.dataframe(pd.DataFrame([(TRIAL_NAMES[n], t["net"], t["after"], "합격" if t["passed"] else "미달",
                                    "예" if n == new["chosen"] else "") for n, t in new["trials"].items()],
                                  columns=["모델", "2018년~2024년 9월", "2024년 11월~2026년 9월", "판정", "골랐나"]),
                     hide_index=True, column_config={c: st.column_config.NumberColumn(format="%+.4f") for c in
                                                     ("2018년~2024년 9월", "2024년 11월~2026년 9월")})
        added = new["trials"]["chg_ridge_ev"]
        st.write(f"증자·사채·자사주 공시를 더한 모델도 합격했습니다. 하지만 더하기 전보다 나아진 정도가 {added['gain']:+.4f}(t {added['gain_t']:.2f})로 "
                 f"미리 정한 기준(t {new['needed_gain_t']})에 못 미쳐, 더 단순한 모델을 골랐습니다.")

    st.header("수익은 어디서 왔나")
    st.write("2016~2024년의 초과수익은 작은 회사와 덜 출렁이는 주식이 많이 오른 덕이었고, 종목을 잘 골라 번 돈은 거래 비용보다 적었습니다. "
             "그 뒤 기간에는 H1의 종목 선택이 비용보다 많이 벌었지만, 95% 구간에 0이 들어 있어 확인됐다고 말할 수 없습니다.")
    st.dataframe(profit_table(r), hide_index=True, column_config={c: st.column_config.NumberColumn(format="%+.1f%%") for c in PROFIT})
    st.caption("실제로 사고판 기록이 아니라 과거 시세로 계산한 모의 결과입니다. 판단일 시가에 사고 21거래일 뒤 시가에 판 것으로 치며, 시가가 "
               "상한가이거나 거래가 없던 종목은 사지 못한 것으로 봅니다. 초과수익은 전체 종목 평균보다 높았던 연수익률이고, 규모·변동성 몫, "
               f"종목 선택, 거래 비용을 더한 값입니다. 달마다의 평균을 12배 해서, 복리로 계산한 위의 연 {r['vault']['excess']}%포인트와 "
               "조금 다릅니다.")

    st.header("읽을 때 주의할 점")
    st.markdown(f"- 같은 목표로 지금까지 모델 {new['total_trials']}개를 시험했습니다. 많이 시험할수록 우연히 좋아 보이는 모델이 나오기 쉽습니다. "
                "시험한 횟수를 감안하면 시세 모델이 2024년 9월까지 낸 수익은 우연과 구별되지 않습니다.\n"
                "- 그래서 H1과 H2는 고를 때 쓰지 않은 2024년 11월 이후로 한 번만 다시 평가했습니다. 맨 위의 판정은 그 결과입니다.\n"
                "- 재무·공시 모델은 2024년 11월 이후를 처음 봤지만, 그 기간은 H1과 H2를 평가할 때 이미 쓴 자료입니다.\n"
                "- 완전히 새로운 검증은 실전 기록입니다. 2026년 12월부터 매달 장이 열리기 전에 예측을 남기고 있고, "
                "첫 채점은 2027년 1월 6일입니다.")


show()
