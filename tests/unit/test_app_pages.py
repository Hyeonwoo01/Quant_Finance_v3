"""화면 네 개를 실제로 돌려 본다 (Streamlit AppTest). 자료는 시험용 파일로, 모델은 대본대로 답하는 가짜 Claude로 바꾼다."""
import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace as NS

import httpx2
import pandas as pd
import pytest
import streamlit as st
from anthropic import AuthenticationError
from streamlit.testing.v1 import AppTest

from app import live_forecasts, public_data, shared
from app.private_prices import PriceFiles
from assistant import agent
from assistant.llm_backends import CLAUDE_MODEL, ClaudeBackend
from assistant.tools import PitTools
from core.source_registry import default_registry
from storage.pit_store import PITFileStore
from tests.fixtures import pit_fixture, price_files
from tests.fixtures.app_files import DARA, GANA, FakeClient, build, statement
from tests.unit.test_assistant import ScriptedLLM, abstain, claim, results_of, tool_use

APP = Path(__file__).resolve().parents[2] / "app"
PASSWORD = "시험용 비밀번호"


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    """모든 화면이 작은 시험 자료를 쓰게 하고 캐시를 비운다."""
    client = FakeClient(build(tmp_path / "public"))
    monkeypatch.setattr(public_data, "BaseClient", lambda *a, **k: client)
    monkeypatch.setattr(public_data, "FIRST", "2026-10")
    monkeypatch.setattr(public_data, "FIN_YEARS", (2025, 2026))
    monkeypatch.setattr(shared, "time", NS(sleep=lambda s: None))        # time.sleep 자체를 바꾸면 AppTest의 대기도 멈추지 않고 돈다
    st.cache_resource.clear()
    st.cache_data.clear()


def open_page(name: str, **secrets) -> AppTest:
    at = AppTest.from_file(str(APP / "views" / f"{name}.py"), default_timeout=30)
    for k, v in secrets.items():
        at.secrets[k] = v
    return at


def words(at: AppTest) -> str:
    """화면에 보이는 글 전부."""
    assert not at.exception, at.exception
    kinds = ("title", "header", "markdown", "caption", "info", "warning", "error", "html")
    return "\n".join(str(e.value if k != "html" else e.body) for k in kinds for e in getattr(at, k))


def unlock(at: AppTest, password: str) -> AppTest:
    at.text_input[0].set_value(password)
    return at.button[0].click().run()


# ---------- 모델 성적 ----------

def test_results_page_shows_verdicts_trials_and_that_profit_is_simulated():
    at = open_page("results").run()
    text = words(at)
    for must in ("두 종목 가운데 더 오를 쪽을 고르면 100번에 53번꼴", "샀다고 치고 계산하면", "16%라", "모델 37개를 시험", "미리 정한 기준(t 1.65)에 못 미쳐", "모의 결과"):
        assert must in text, must
    for model, period in (("H2", "2016년"), ("new", "2018년")):
        at = at.segmented_control[0].set_value(model).run()
        words(at)
        table = at.expander[0].dataframe[0].value
        assert table["기간"].iloc[0] == period and set(table["구분"]) == {"모델을 고를 때 쓴 기간", "처음 보는 기간"}


def test_whole_app_opens_on_the_results_page():
    at = AppTest.from_file(str(APP / "streamlit_app.py"), default_timeout=30).run()
    text = words(at)
    assert "한국 주식 순위 예측 성적표" in text and "한국거래소 통계정보" in text


@pytest.mark.parametrize("page", ["results", "forecast", "company", "chat"])
def test_every_page_says_once_that_it_is_not_advice(page):
    at = AppTest.from_file(str(APP / "streamlit_app.py"), default_timeout=30).run()
    at = at.switch_page(f"views/{page}.py").run()
    assert words(at).count("투자 권유가 아닙니다") == 1
    assert len(at.divider) == (page != "chat")             # 대화 화면은 답이 바닥에 와야 해서 바닥 글 대신 위에 적는다


# ---------- 회사별 실적과 공시 ----------

def test_company_page_shows_latest_quarter_and_filings():
    at = open_page("company")
    at.query_params["code"] = "000010"
    text = words(at.run())
    assert "**매출** 2026년 3분기 125억 원, 1년 전보다 +4%" in text and "**순이익** 2026년 3분기 9억 원" in text
    assert "2026년 6월에 모은 것이라 최근 분기가 빠진 회사가 많습니다" in text and len(at.get("vega_lite_chart")) == 2
    table, filings = (d.value for d in at.dataframe)
    assert table["기간"].tolist()[:2] == ["2026년 3분기", "2026년 2분기"] and table["기준"].iloc[0] == "연결"
    assert filings["종류"].tolist() == ["유상증자", "자사주 매입"]                       # 최근 공시와 2015년부터의 공시를 합친다
    assert filings["원문"].iloc[0].startswith("https://dart.fss.or.kr/")

    at = at.segmented_control[0].set_value("연간").run()
    assert "**매출** 2025년 460억 원" in words(at)
    at = at.segmented_control[2].set_value("최근 공시 전체").run()
    assert len(at.dataframe[-1].value) == 1

    at = at.selectbox[0].set_value("000020").run()                                 # 재무가 없는 회사
    assert "보여 줄 수 있는 정기보고서가 없습니다" in words(at) and at.query_params["code"] == "000020"


def test_company_page_says_which_report_is_missing():
    """매일 모으지 않는 코스닥 회사는 최근 분기가 없다. 그래프가 예전 분기에서 끝나는 까닭을 적는다."""
    public_data.BaseClient().files.pop(f"dart_fs/{GANA}.jsonl")
    at = open_page("company")
    at.query_params["code"] = "000010"
    text = words(at.run())
    assert "분기 보고서는 아직 모으지 못했습니다" in text and "**매출** 2026년 2분기 115억 원" in text


def test_company_page_keeps_foreign_currency_and_other_fiscal_years_apart(monkeypatch):
    monkeypatch.setitem(public_data.FOREIGN_CURRENCY, GANA, "USD")
    monkeypatch.setitem(public_data.CURRENCY_SINCE, GANA, "2026Q1")
    at = open_page("company")
    at.query_params["code"] = "000010"
    text = words(at.run())
    assert "125억 달러" in text and "원, 1년 전" not in text and "2026년 1분기에 통화를 바꿔" in text
    assert at.dataframe[0].value["기간"].tolist() == ["2026년 3분기", "2026년 2분기", "2026년 1분기"]

    monkeypatch.setattr(public_data, "OTHER_FISCAL_YEAR", frozenset({GANA}))
    at = open_page("company")
    at.query_params["code"] = "000010"
    assert "12월에 결산하지 않거나" in words(at.run())


# ---------- 이번 달 예측 ----------

def forecast(monkeypatch):
    ranks = pd.DataFrame({"H1": [1, 2], "H2": [2, 1]}, index=pd.Index(["000010", "000025"], name="ticker"))
    monkeypatch.setattr(live_forecasts, "load", lambda token: {
        "decision": date(2026, 12, 1), "recorded_at": pd.Timestamp("2026-11-30 21:41", tz="Asia/Seoul"), "ranks": ranks})


def test_forecast_ranks_need_the_password(monkeypatch):
    forecast(monkeypatch)
    at = open_page("forecast").run()
    assert "APP_PASSWORD, FORECAST_TOKEN" in words(at) and not at.dataframe             # 아직 연결하지 않은 화면
    secrets = {"APP_PASSWORD": PASSWORD, "FORECAST_TOKEN": "t"}
    at = open_page("forecast", **secrets).run()
    assert "2026년 12월 1일 판단" in words(at) and not at.dataframe
    at = unlock(at, "틀린 비밀번호")
    assert "비밀번호가 맞지 않습니다" in words(at) and not at.dataframe
    at = unlock(at, PASSWORD)
    words(at)
    assert at.dataframe[0].value["종목"].tolist() == ["가나전자", "다라정밀 우선주"]
    at = at.text_input[0].set_value("다라 정밀").run()
    assert at.dataframe[0].value["종목코드"].tolist() == ["000025"]
    at = at.text_input[0].set_value("없는 회사").run()
    assert "이번 달 예측에 없는 종목" in words(at) and not at.dataframe


def test_forecast_page_opens_as_soon_as_the_token_is_fixed(monkeypatch):
    monkeypatch.setattr(live_forecasts, "load", lambda token: None)
    at = open_page("forecast", APP_PASSWORD=PASSWORD, FORECAST_TOKEN="t").run()
    assert "만료되지 않았는지" in words(at) and not at.text_input
    forecast(monkeypatch)
    assert "2026년 12월 1일 판단" in words(at.run())


def test_placeholder_text_left_in_secrets_counts_as_missing(monkeypatch):
    """안내문의 예시 글자를 그대로 둔 토큰과 키는 한글이라 요청에 실을 수 없다. 오류 화면 대신 무엇을 넣어야 하는지 알려 준다."""
    asked = []
    monkeypatch.setattr(live_forecasts, "load", asked.append)
    for page, name, value in (("forecast", "FORECAST_TOKEN", "GitHub 토큰"), ("chat", "ANTHROPIC_API_KEY", "키")):
        at = open_page(page, APP_PASSWORD=PASSWORD, **{name: value}).run()
        assert f"실제 값을 넣으면 열립니다: {name}" in words(at) and not at.text_input
    at = open_page("company", APP_PASSWORD=PASSWORD, FORECAST_TOKEN="GitHub 토큰")
    at.query_params["code"], at.session_state["unlocked"] = "000010", True
    assert "12월 예측" not in words(at.run()) and asked == []


def test_password_and_token_survive_small_typing_slips(monkeypatch):
    """따옴표 없이 적은 숫자 비밀번호와, 붙여 넣다가 앞뒤에 빈칸이 들어간 토큰."""
    forecast(monkeypatch)
    recorded, asked = live_forecasts.load, []
    monkeypatch.setattr(live_forecasts, "load", lambda token: asked.append(token) or recorded(token))
    at = unlock(open_page("forecast", APP_PASSWORD=20261223, FORECAST_TOKEN=" t\n").run(), "20261223")
    assert not at.exception and len(at.dataframe) == 1 and asked == ["t"]


def test_company_page_shows_the_rank_only_after_unlocking(monkeypatch):
    forecast(monkeypatch)
    for unlocked in (False, True):
        at = open_page("company", APP_PASSWORD=PASSWORD, FORECAST_TOKEN="t")
        at.query_params["code"] = "000010"
        at.session_state["unlocked"] = unlocked
        assert ("**12월 예측** 2개 종목 가운데 H1 1위, H2 2위" in words(at.run())) == unlocked


# ---------- AI에게 묻기 ----------

@pytest.fixture
def model(tmp_path, monkeypatch):
    """대본(turns)을 정하면 화면이 그 가짜 모델과 고정 자료로 답하게 한다."""
    data = tmp_path / "pit"
    data.mkdir()
    pit_fixture.build(data)
    monkeypatch.setattr(shared, "assistant_tools", lambda: PitTools(data))
    llm = ScriptedLLM([])

    async def close():
        llm.closed = True
    llm.close = close
    monkeypatch.setattr(agent, "make_backend",
                        lambda provider, *, model, system, client, api_key: ClaudeBackend(llm, CLAUDE_MODEL, system=system))
    return llm


def rate_turns(answer: str, value: float) -> list:
    """기준금리를 찾아 답하는 대본."""
    def submit(m):
        eid = json.loads(results_of(m)["r"]["content"])["rows"][-1]["evidence_id"]
        return [tool_use("s", "submit_answer", status="ANSWERED", answer=answer, abstain_reason=None, counter_evidence=None,
                         claims=[claim(f"기준금리 {value}%", eid, value, "%", metric="기준금리")])]
    return [lambda m: [tool_use("r", "get_macro_series", series="bok_ecos:722Y001/0101000|value")], submit]


def chat_page() -> AppTest:
    return unlock(open_page("chat", APP_PASSWORD=PASSWORD, ANTHROPIC_API_KEY="k").run(), PASSWORD)


def test_chat_needs_a_key_and_the_password(model):
    at = open_page("chat", APP_PASSWORD=PASSWORD).run()
    assert "열립니다: ANTHROPIC_API_KEY" in words(at) and not at.chat_input and not at.text_input
    at = open_page("chat", ANTHROPIC_API_KEY="k").run()
    assert "APP_PASSWORD" in words(at) and not at.chat_input                        # 비밀번호를 정하지 않으면 열리지 않는다
    at = unlock(open_page("chat", APP_PASSWORD=PASSWORD, ANTHROPIC_API_KEY="k").run(), "틀림")
    assert "비밀번호가 맞지 않습니다" in words(at) and not at.chat_input and model.calls == []


def test_chat_answers_with_checked_evidence_and_follows_up(model):
    at = chat_page()
    assert len(at.button) == 3 and len(at.chat_input) == 1                          # 예시 질문
    model.turns = rate_turns("기준금리는 2.75%입니다. $값$", 2.75)
    at = at.chat_input[0].set_value("기준금리는?").run()
    text = words(at)
    assert r"기준금리는 2.75%입니다. \$값\$" in text and "stamp-pass" in text and "모두 맞습니다" in text
    assert at.expander[0].label == "근거 1개" and "**맞음** 기준금리 2.75%" in text and "2번 불러 입력 200토큰, 출력 40토큰" in text

    model.turns = rate_turns("기준금리는 3.5%입니다.", 3.5)                              # 근거와 다른 숫자
    at = at.chat_input[0].set_value("그럼 지난달은?").run()
    text = words(at)
    assert "stamp-open" in text and "값 불일치" in text
    sent = model.calls[2]["messages"][0]["content"]
    assert "앞선 질문: 기준금리는?" in sent and sent.endswith("질문: 그럼 지난달은?")
    assert model.closed
    at = next(b for b in at.button if b.label == "대화 지우기").click().run()
    assert "2.75%입니다" not in words(at)


def test_chat_explains_what_went_wrong(model):
    def refuse(m):
        request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
        raise AuthenticationError("invalid x-api-key", response=httpx2.Response(401, request=request), body=None)
    model.turns = [refuse]
    at = chat_page().chat_input[0].set_value("기준금리는?").run()
    assert "API 키가 맞지 않습니다" in words(at) and "ANTHROPIC_API_KEY" in words(at)
    assert "stAppScrollToBottomContainer" in words(at)                               # 위로 올려 읽다가 물어도 새 답이 있는 아래로 내려간다
    model.turns = [lambda m: [NS(type="text", text="3%입니다.")]] * 2                  # 근거를 내지 않고 끝낸 답은 보여 주지 않는다
    at = chat_page().chat_input[0].set_value("기준금리는?").run()
    assert "답을 만들지 못했습니다" in words(at) and "3%입니다" not in words(at)


# ---------- 답 아래의 분기별 실적 ----------

@pytest.fixture
def filings(model, tmp_path, monkeypatch):
    """AI와 화면이 같은 회사(가나전자)의 자료를 보게 한다."""
    monkeypatch.setattr(shared, "assistant_tools", lambda: PitTools(tmp_path / "public"))
    return model


def look(query, *corps):
    return lambda m: [tool_use(c, "get_financials", corp_code=c, account_query=query) for c in corps or (GANA,)]


def cite(m):
    """찾은 회사마다 이번 분기 금액 하나를 근거로 대고 답한다."""
    rows = [next(r for r in found if r["basis"] == "당기") for x in results_of(m).values() if (found := json.loads(x["content"])["rows"])]
    return [tool_use("s", "submit_answer", status="ANSWERED", answer="아래 그래프에서 지난 분기도 볼 수 있습니다.", abstain_reason=None,
                     counter_evidence=None, claims=[claim("이번 분기 금액", r["evidence_id"], r["value"], "원") for r in rows])]


def test_chat_draws_the_cited_account_by_quarter(filings):
    filings.turns = [look("영업이익"), cite]
    at = chat_page().chat_input[0].set_value("가나전자 영업이익은?").run()
    text = words(at)
    assert "**가나전자** 000010, 연결 기준 분기별 실적" in text and "**영업이익** 2026년 3분기 13억 원, 1년 전보다 +8%" in text
    kinds = [e.type for e in at.chat_message[-1]]                                        # 그래프가 화면 밖으로 밀리지 않게 아래에는 표만 둔다
    assert kinds.count("vega_lite_chart") == 1 and kinds[kinds.index("vega_lite_chart") + 1:] == ["expander", "dataframe", "caption"]
    assert at.dataframe[0].value["영업이익"].tolist()[0] == "13억 원" and len(at.dataframe[0].value) == 7
    assert "화면 안내:" in filings.calls[0]["system"] and "<script>" not in text            # 맨 아래로 내리는 것은 물을 때 한 번뿐이다

    at = at.segmented_control[0].set_value("revenue").run()                              # 항목을 바꿔도 AI를 다시 부르지 않는다
    assert "**매출** 2026년 3분기 125억 원, 1년 전보다 +4%" in words(at) and len(filings.calls) == 2


def test_chat_draws_companies_the_model_cannot_read(filings, tmp_path):
    """코스닥 회사는 AI가 읽을 재무제표가 없지만 화면에는 과거 실적이 있다."""
    file = f"dart_fs/{GANA}.jsonl"
    (tmp_path / "public/pit_versions" / file).unlink()
    public_data.BaseClient().files.pop(file)
    filings.turns = [look("매출액", GANA, DARA), abstain]
    at = chat_page().chat_input[0].set_value("가나전자와 다라정밀 매출 추이는?").run()
    text = words(at)
    assert "**매출** 2026년 2분기 115억 원, 1년 전보다 +5%" in text and "분기 보고서는 아직 모으지 못했습니다" in text
    assert "다라정밀의 분기별 실적을 알 수 없어" in text and len(at.get("vega_lite_chart")) == 1
    filings.turns = [look(None), abstain]                                                # 계정을 정하지 않고 찾았으면 영업이익부터 보인다
    at = at.chat_input[0].set_value("가나전자 실적은?").run()
    assert "**영업이익** 2026년 2분기" in words(at) and len(at.get("vega_lite_chart")) == 2


@pytest.mark.parametrize("turns, drawn", [
    ([look("영업이익"), abstain], "**영업이익** 2026년 3분기"),                                # 답은 보류했지만 찾아본 실적은 보여 준다
    ([look("영업이익", DARA, GANA), cite], "다라정밀의 분기별 실적을 알 수 없어"),                  # 한 회사만 읽었어도 두 회사를 모두 그린다
    ([look(None), abstain], None),                                                       # 무엇을 찾았는지 알 수 없다
    ([look("자산총계"), cite], None)])                                                       # 분기별로 그리지 않는 계정
def test_chat_draws_only_results_that_were_asked_for(filings, turns, drawn):
    filings.turns = turns
    at = chat_page().chat_input[0].set_value("가나전자는?").run()
    assert (drawn in words(at)) if drawn else not at.segmented_control


def test_chat_and_chart_agree_on_the_last_quarter_of_the_year(filings, tmp_path):
    """사업보고서에는 한 해 금액만 있다. AI가 한 해 금액을 4분기라고 답하거나 그래프와 다른 4분기를 말하지 않게 한다."""
    file = f"dart_fs/{GANA}.jsonl"
    PITFileStore(tmp_path / "public", default_registry()).append(statement(GANA, "20261117000001", date(2026, 12, 31), [
        ("CFS", "IS", "ifrs-full_Revenue", "매출액", 480, None), ("CFS", "BS", "ifrs-full_Assets", "자산총계", 1000, None)]))
    public_data.BaseClient().files[file] = (tmp_path / "public/pit_versions" / file).read_bytes()
    filings.turns = [look("매출"), cite]
    at = chat_page().chat_input[0].set_value("가나전자 매출은?").run()
    text, turn = words(at), at.session_state["chat"][0]
    assert turn["submission"]["claims"][0]["value"] == 135 * 10**8 and turn["status"] == "VERIFIED"
    assert "**매출** 2026년 4분기 135억 원, 1년 전보다 +4%" in text                             # 480 - 345
    assert "사업보고서의 사업연도 금액에서 2026-09-30까지의 누적을 뺀 값" in text


def test_chat_still_shows_answers_from_before_a_deployment(filings):
    """새 코드를 배포해도 열려 있던 대화는 남는다. 그 안의 답에는 새로 더한 칸이 없다."""
    filings.turns = [look("영업이익"), cite]
    at = chat_page().chat_input[0].set_value("가나전자 영업이익은?").run()
    for new in ("corp_code", "account_id", "derivation"):
        del at.session_state["chat"][0]["verification"]["claims"][0][new]
    assert "**영업이익** 2026년 3분기 13억 원" in words(at.run()) and not at.exception


def test_chat_goes_on_when_the_quarters_cannot_be_downloaded(filings):
    public_data.BaseClient().files.pop("dart_fin_hist/2025-01.parquet")
    filings.turns = [look("영업이익"), cite]
    at = chat_page().chat_input[0].set_value("가나전자 영업이익은?").run()
    text = words(at)
    assert "분기별 실적을 내려받지 못했습니다" in text and "stamp" in text and len(at.chat_input) == 1


def test_chat_draws_years_for_companies_with_other_fiscal_years(filings, monkeypatch):
    monkeypatch.setattr(public_data, "OTHER_FISCAL_YEAR", frozenset({GANA}))
    monkeypatch.setitem(public_data.FOREIGN_CURRENCY, GANA, "USD")
    filings.turns = [look("매출"), cite]
    at = chat_page().chat_input[0].set_value("가나전자 매출은?").run()
    text = words(at)
    assert "연결 기준 연간 실적" in text and "사업연도별로 보여 줍니다" in text
    assert "**매출** 2025년 460억 달러. 다른 기간의 값은 모아 둔 자료에 없습니다." in text and not at.get("vega_lite_chart")


# ---------- 화면에만 띄우는 주가 ----------

@pytest.fixture
def prices(tmp_path, monkeypatch):
    repo = price_files.FakeRepo(price_files.build(tmp_path / "prices"))
    monkeypatch.setattr(shared, "PriceFiles", lambda token: PriceFiles(token, client=repo))
    return repo


def price_turns(code="000010", start="2026-12-15") -> list:
    """주가를 화면에 띄우고 값 없이 답하는 대본."""
    return [lambda m: [tool_use("p", "show_stock_price", stock_code=code, start=start)],
            lambda m: [tool_use("s", "submit_answer", status="ANSWERED", answer="가나전자의 주가를 화면에 띄웠습니다.", abstain_reason=None,
                                counter_evidence=None, claims=[])]]


def test_chat_draws_prices_that_the_model_never_sees(model, prices):
    at = unlock(open_page("chat", APP_PASSWORD=PASSWORD, ANTHROPIC_API_KEY="k", FORECAST_TOKEN="t").run(), PASSWORD)
    assert len(at.button) == 4 and "AI에 보내지 않습니다" in words(at)
    model.turns = price_turns()
    at = at.chat_input[0].set_value("가나전자 주가는?").run()
    text = words(at)
    assert (at.metric[0].label, at.metric[0].value, at.metric[0].delta) == (
        "2026년 12월 21일 종가", "14,507원", "-164원 (-1.12%)")
    assert "**가나전자** 000010, 2026년 12월 15일부터 +1.7%" in text and "2026년 12월 17일에 액면분할이나 증자" in text
    assert "“한국거래소 통계정보”, 금융위원회 주식시세정보" in text
    assert at.dataframe[0].value["종가"].tolist() == [14507, 14671, 14593, 14492, 14271]
    assert "stamp" not in text and "2번 불러" in text and [e.label for e in at.expander] == ["표로 보기"]       # 맞춰 볼 숫자가 없는 답
    kinds = [e.type for e in at.chat_message[-1]]                                        # 답이 나오면 화면이 맨 아래로 내려간다.
    assert kinds[kinds.index("vega_lite_chart") + 1:] == ["expander", "dataframe"]       # 그래프 밑에 글을 더하면 그래프가 가려진다 (2026-12-23)

    model.turns = price_turns("100010", "2026-12-18")                                    # 앞 답을 함께 보내는 다음 질문
    at = at.chat_input[0].set_value("마바상사는?").run()
    assert [m.value for m in at.metric] == ["14,507원", "3,371원"]
    seen = repr(model.calls)
    assert "앞선 답: 가나전자의 주가를 화면에 띄웠습니다." in seen and "'name': 'show_stock_price'" in seen
    values = {n for day in (*price_files.KRX.values(), *price_files.FSC.values()) for close, chg in day.values() for n in (close, close - chg)}
    values |= {round(v) for m in at.dataframe for v in m.value["종가"]}
    assert not [v for v in values if str(v) in seen or f"{v:,}" in seen] and "1.12" not in seen


def test_chat_still_offers_the_price_question_after_another_answer(model, prices):
    """첫 질문을 하면 예시가 모두 사라져, 주가를 물을 수 있는지 알기 어려웠다 (2026-12-23)."""
    at = unlock(open_page("chat", APP_PASSWORD=PASSWORD, ANTHROPIC_API_KEY="k", FORECAST_TOKEN="t").run(), PASSWORD)
    model.turns = rate_turns("기준금리는 2.75%입니다.", 2.75)
    at = next(b for b in at.button if b.label == "한국은행 기준금리는 지금 몇 퍼센트야?").click().run()
    assert "기준금리는 2.75%입니다." in words(at) and not at.metric
    assert [b.label for b in at.button] == ["삼성전자의 최근 석 달 주가를 보여 줘", "대화 지우기"]
    model.turns = price_turns()
    at = at.button[0].click().run()
    assert at.metric[0].value == "14,507원" and [b.label for b in at.button] == ["삼성전자의 최근 분기 영업이익은?", "대화 지우기"]
    at = at.button[1].click().run()
    assert not at.metric and len(at.button) == 4 and len(model.calls) == 4


def test_chat_explains_prices_it_cannot_read(model, prices):
    prices.status = 401
    model.turns = price_turns()
    at = unlock(open_page("chat", APP_PASSWORD=PASSWORD, ANTHROPIC_API_KEY="k", FORECAST_TOKEN="t").run(), PASSWORD)
    at = at.chat_input[0].set_value("가나전자 주가는?").run()
    assert "FORECAST_TOKEN이 만료되지 않았는지" in words(at) and not at.metric


def test_chat_has_no_price_tool_without_the_token(model, prices):
    model.turns = rate_turns("기준금리는 2.75%입니다.", 2.75)
    at = chat_page().chat_input[0].set_value("기준금리는?").run()
    assert "넣지 않아 답하지 못합니다" in words(at) and prices.asked == []
    assert "show_stock_price" not in {t["name"] for t in model.calls[0]["tools"]}
