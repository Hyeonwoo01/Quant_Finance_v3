# 한국 주식 순위 예측 (Quant_Finance_v3)

[![tests](https://github.com/Hyeonwoo01/Quant_Finance_v3/actions/workflows/tests.yml/badge.svg)](https://github.com/Hyeonwoo01/Quant_Finance_v3/actions/workflows/tests.yml)
[![live-forecast](https://github.com/Hyeonwoo01/Quant_Finance_v3/actions/workflows/live-forecast.yml/badge.svg?branch=main)](https://github.com/Hyeonwoo01/Quant_Finance_v3/actions/workflows/live-forecast.yml)
[![krx-daily](https://github.com/Hyeonwoo01/Quant_Finance_v3/actions/workflows/krx-daily.yml/badge.svg?branch=main)](https://github.com/Hyeonwoo01/Quant_Finance_v3/actions/workflows/krx-daily.yml)
[![opendart-daily](https://github.com/Hyeonwoo01/Quant_Finance_v3/actions/workflows/opendart-daily.yml/badge.svg?branch=main)](https://github.com/Hyeonwoo01/Quant_Finance_v3/actions/workflows/opendart-daily.yml)
[![macro-daily](https://github.com/Hyeonwoo01/Quant_Finance_v3/actions/workflows/macro-daily.yml/badge.svg?branch=main)](https://github.com/Hyeonwoo01/Quant_Finance_v3/actions/workflows/macro-daily.yml)

거래가 적은 종목을 뺀 코스피·코스닥 2,000여 종목을 놓고, **한 달 뒤 어느 종목이 다른 종목보다 더 오를지 순위를 예측하는 개인 머신러닝 프로젝트**입니다.
시세와 재무제표, 공시를 매일 모으고, 그때 알 수 있던 값만으로 모델을 학습하고 검증합니다. 매달 첫 거래일에는 장이 열리기 전에 예측을 적어 두고,
21거래일 뒤에 실제 결과와 맞춰 봅니다.

**사이트: [quantfinance-hyeonwooan.streamlit.app](https://quantfinance-hyeonwooan.streamlit.app)**

모델 성적과 회사별 실적은 바로 볼 수 있고, 이번 달 예측과 AI에게 묻기는 비밀번호로 엽니다. 한동안 방문이 없으면 앱이 잠드는데, 화면의 버튼을 누르면
다시 열립니다.

**사용한 도구:** Python, pandas, NumPy, scikit-learn, Parquet(PyArrow), pytest, GitHub Actions, Streamlit, MCP, Claude·GPT API

## 확인한 것과 확인하지 못한 것

| 질문 | 판정 | 결과 |
|---|---|---|
| 순위를 맞히는가 | **확인** | 모델을 고를 때 쓰지 않은 23개월(2024-11 ~ 2026-09)에서<br>Rank IC 0.0857 (t 3.29, 미리 정한 기준 1.65 초과)<br>소형주와 저변동성 효과를 빼도 0.0425 (t 3.23) |
| 재무·공시가 새 정보를 주는가 | **시험 통과** | 시세 모델의 점수와 규모·변동성을 뺀<br>Rank IC 0.0338 (t 5.65, 2018-01 ~ 2024-09)<br>미리 정한 네 기준 통과, 이미 본 기간이라 실전에서 다시 확인 |
| 오를지 내릴지도 맞히는가 | **아님** | 5거래일 뒤 방향 적중률 53.7%, 늘 오른다고 답하면 53.9% |
| 거래 비용을 빼고도 버는가 | **미확인** | 같은 23개월에 점수 상위 10% 종목이 비용을 빼고도<br>평균보다 연 9.8% 높았지만, p 0.163으로 기준 0.05에 못 미침 |
| 실전에서도 맞는가 | **기록 중** | 2026년 12월 판단부터 기록, 첫 채점은 2027년 1월 6일 |

Rank IC는 예측한 순위와 실제 순위의 상관입니다. 0이면 제비뽑기와 같고, 0.0857은 두 종목 가운데 더 오를 쪽을 100번에 53번쯤, 0.0425는 51번쯤
맞히는 크기입니다. t는 Newey-West 방식으로 구했습니다. 과거 자료로 계산한 모의 결과이고 실제로 거래하지는 않았습니다. 한국거래소 통계정보를 사용한 결과이며 투자 권유가 아닙니다.

## 사이트 화면

<p>
  <img src="docs/images/yearly.png" width="49%" alt="모델 성적 화면의 연도별 순위 상관 막대그래프. 소형주와 저변동성 효과를 뺀 값이고 2016년부터 2026년 9월까지 모든 막대가 0보다 큼">
  <img src="docs/images/forecast.png" width="49%" alt="이번 달 예측 화면. 종목마다 두 모델이 매긴 순위가 적힌 표와 종목 찾기 칸. 종목 이름과 코드는 가림">
  <img src="docs/images/company.png" width="49%" alt="회사별 실적과 공시 화면. 삼성전자의 분기별 매출과 영업이익 막대그래프">
  <img src="docs/images/chat.png" width="49%" alt="AI에게 묻기 화면. 삼성전자의 최근 분기 영업이익을 묻자 2026년 3분기 연결 기준 107.44조원이라고 답하고, 숫자를 근거와 맞춰 봤다는 확인 도장과 최근 12개 분기의 영업이익 막대그래프를 보여 주는 모습">
</p>

왼쪽 위부터 모델 성적, 이번 달 예측, 회사별 실적과 공시, AI에게 묻기 화면입니다(AI에게 묻기는 2026-12-24, 나머지는 2026-12-23). 모델 성적의 막대는 해마다의
Rank IC에서 소형주와 저변동성 효과를 뺀 값인데, 0보다 크면 제비뽑기보다 나은 것입니다. 이번 달 예측과 AI에게 묻기는 사이트의 실제 화면이고, 이번 달 예측에서는 종목 이름과 코드만 가렸습니다.

**이번 달 예측**은 매달 첫 거래일 장이 열리기 전에 종목마다 매긴 순위입니다. 한 달 뒤 주가가 얼마일지가 아니라, 다른 종목보다 더 오를 것으로 본 순서입니다.
한국거래소 시세로 계산한 결과이고 비용을 뺀 수익도 아직 확인되지 않아 비밀번호로만 열리게 했습니다.

**AI에게 묻기**는 모아 둔 공시와 재무제표, 산업·거시 지표에서 답을 찾는 챗봇입니다. AI(Claude 또는 GPT)가 필요한 자료를 골라 읽고 답하면, 답에 쓴 숫자를
프로그램이 원래 자료와 다시 맞춰 본 뒤 확인, 주의, 보류 가운데 하나로 표시합니다. 주가는 이용 조건 때문에 AI에 보내지 않고 화면에만 띄웁니다.
구조는 [8절](#8-ai-어시스턴트-dart--mcp--agent)에 있습니다.

## 모델과 자동 실행

| 모델 | 입력 | 방식 | 실전 기록 |
|---|---|---|---|
| H1 | 최근 수익률, 변동성, 거래대금, 시가총액 같은<br>시세 피처 13개 | Ridge와 Gradient Boosting의<br>순위 평균 | 2026년 12월부터 |
| H2 | H1과 같음 | 얕은 신경망(MLP, 은닉층 32·16,<br>시드 3개 평균) | 2026년 12월부터 |
| H3 | 실적 변화, 보고서가 나온 날의 주가 반응,<br>주식 수 변화 같은 재무·공시 신호 5개 | Ridge | 2027년 1월부터 |

피처는 판단일마다 종목끼리의 순위로 바꿔 넣고, 매달 그때까지 정답이 나온 자료로 다시 학습합니다. 새 모델을 만들어도 앞의 모델을 바꾸지 않고, 같은 달에
나란히 기록해 견줍니다.

수집부터 학습, 예측, 채점까지 GitHub Actions 예약 실행으로 돕니다. 필요한 종가나 최근 재무제표가 있는 종목이 90%에 못 미치면 예측을 적지 않고 실행을 실패로
표시하고, 장이 열린 뒤에는 코드가 기록을 거부합니다. 코드를 올릴 때마다 시험 450여 개를 Python 3.12와 3.13에서 돌립니다.

## 검증 방법

1. **그때 알 수 있던 값만 씁니다.** 값마다 쓸 수 있게 된 시각을 함께 저장하고, 판단 시각보다 늦은 값은 읽지 않습니다. 공시는 접수된 다음 거래일부터,
   종가는 제공 시각을 따져 이틀 전 것까지만 씁니다. 나중에 상장폐지된 종목도 빼지 않았습니다(표본 3,077종목 가운데 553종목).
2. **시간 순서로 나눕니다.** 앞 기간으로 학습하고 그다음 기간으로 검증하면서 앞으로 나아갑니다(walk-forward). 정답이 검증 기간에 걸치는 학습 자료는 빼고
   5거래일 이상 더 띄웁니다(purge, embargo).
3. **마지막 23개월은 한 번만 열었습니다.** 그 전의 실험에서는 이 구간의 시세를 읽지 않게 했습니다. 모델과 합격 기준을 [문서](docs/VAULT_PREREGISTRATION.md)로 확정하고
   ([PR 57](https://github.com/Hyeonwoo01/Quant_Finance_v3/pull/57)), 평가 코드를 합친 뒤([PR 58](https://github.com/Hyeonwoo01/Quant_Finance_v3/pull/58)) 한 번 돌려
   결과를 적었습니다([PR 59](https://github.com/Hyeonwoo01/Quant_Finance_v3/pull/59)). 수익이 기준에 못 미쳤고, 고쳐서 다시 평가하지 않았습니다.
4. **시험한 횟수를 모두 셉니다.** 여러 번 해 보면 우연히 좋은 결과도 나옵니다. 그래서 한 달 뒤 순위를 맞히려고 시험한 모델 37개를 모두 기록했습니다. 앞의 34개에
   횟수를 반영해 보정해 보니(Deflated Sharpe Ratio) 수익이 뚜렷한 모델은 없었습니다.
5. **예측을 미리 적어 둡니다.** 장이 열리기 전에 적은 예측만 실전 성적에 넣습니다. 기록은 비공개 저장소에 있어 밖에서 볼 수 없습니다. 그래서 기록의
   지문(SHA-256)을 따로 공개해, 나중에 기록을 꺼냈을 때 그 뒤로 고치지 않았는지 맞춰 볼 수 있게 했습니다([방법](docs/MASTER_GUIDE.md#7-10-forecast-audit-trail)).

## 만들면서 내린 판단

**수익이 어디서 나왔는지 나눠 봤습니다.** H1은 모델을 고를 때 쓴 2016~2024년에 비용을 빼고도 평균보다 연 12.4% 높았습니다. 그런데 나눠 보니 연 14.8%는 소형주와
덜 출렁이는 종목이 많이 뽑혀서 생긴 몫이었고, 종목을 골라서 번 몫은 1.8%로 거래 비용 4.3%보다 작았습니다. 그래서 이 기간의 수익은 모델의 실력으로 적지 않았습니다.
마지막 23개월에는 반대로 종목을 골라서 번 몫이 더 컸지만, 23번뿐이고 해마다 차이가 커서 결론을 내지 않았습니다. 실전 성적에는 크기와 변동성이 비슷한 종목과
견준 수익도 함께 남기기로 했습니다.

**재무제표를 쓰는 모델은 방법을 바꿔 다시 만들었습니다.** 처음에는 순자산이나 이익을 시가총액으로 나눈 비율처럼 수준을 보는 피처를 시세에 더했는데,
Gradient Boosting의 Rank IC가 0.109에서 0.094로 떨어졌습니다. 재무 자료가 없던 기간의 빈칸 때문일 수 있다고 보고 자료가 있는 2016년 뒤로만 학습해 봤지만
나아지지 않았습니다. 그래서 다음에는 1년 전보다 이익이 얼마나 늘었는지, 보고서가 나온 날 주가가 어떻게 움직였는지, 주식 수가 얼마나 늘었는지처럼 변화를 보는
신호로 모델을 따로 만들었고, 미리 정한 네 기준을 통과했습니다. 여기에 증자와 자사주 공시를 더하니 Rank IC가 0.0338에서 0.0359로 더 올랐지만, 달마다 짝지어 견준
차이의 t가 1.49로 미리 정한 1.65에 못 미쳐서 더 단순한 앞의 모델을 쓰기로 했습니다.

**미래 정보가 섞이는 피처를 뺐습니다.** 과거 재무제표는 나중에 정정되면 정정한 날에야 자료에 나타납니다. 사업보고서의 17.5%가 처음 접수된 날보다 10일 넘게
늦었습니다. 이런 자료에서 "값이 비어 있음"이나 "보고서가 나온 지 며칠 지났는지"를 피처로 쓰면, 앞으로 정정할 회사라는 정보가 미리 들어갑니다. 그래서 두 가지를 쓰지
않았고, 판단 시각까지 공개된 자료만 남겨 신호 53,560개를 다시 계산해 모두 같은지 확인했습니다.

**맞지 않는 종가 412건의 원인을 찾았습니다.** 거래소의 호가단위 규칙을 코드로 옮겨 906만 행의 종가와 맞춰 보니 412건이 어긋났습니다. 모두 2025년 3월 10일 이후였고
호가단위의 절반에 놓인 값이었습니다. 그달 4일에 들어온 중간가호가로 체결된 가격이라 규칙은 그대로 두었습니다.

**공급원이 끝나기 전에 바꿀 자료를 대조했습니다.** 학습에 쓰는 한국거래소 API가 2027년 1월 29일에 종료됩니다. 대신 쓸 금융위원회 시세를 겹치는 757일에서 맞춰 보니
같은 종목 207만 쌍의 값이 모두 같았습니다. 종료 뒤에는 이 자료로 이어지게 해 두었습니다.

숫자의 근거와 기준에 못 미친 실험은 [가이드 8-5](docs/MASTER_GUIDE.md#8-5-실행-시나리오)에, 공급원을 대조한 결과는 [DATA_SOURCES.md](DATA_SOURCES.md)에 적어 두었습니다.

## 직접 한 일과 AI가 한 일

혼자 진행한 프로젝트입니다. 무엇을 예측하고 어떤 자료를 쓸지 정하고, 합격 기준을 확정하고, 결과를 해석하는 일은 직접 했습니다. 코드는 Claude Code로
작성했습니다. 세부 기준은 AI가 낸 안을 검토한 뒤 결과를 보기 전에 확정했습니다.

> **English summary.** A personal machine learning project that ranks about 2,000 Korean stocks by how well each is expected to do against the others over the next month.
> Prices, financial statements and filings are collected daily and stored point-in-time, and models only see what was knowable at each decision.
> Validation uses purged walk-forward splits and a sealed 23-month hold-out that was opened once, after the models and pass criteria were fixed in writing; all 37 trials are counted.
> Ranking skill held up on the hold-out (rank IC 0.0857, t 3.29; 0.0425 after removing size and low-volatility effects). Direction was not predictable, and profit after costs missed the
> pre-set criterion (p 0.163). Since December 2026, forecasts are recorded each month before the market opens and scored 21 sessions later.
> A small assistant answers questions from the same data through a read-only **MCP server** and function calling (Claude or GPT), and a verifier checks every number against its source row.
> Code was written with Claude Code; the author chose the problem and data, fixed the criteria and interpreted the results. Live app (in Korean): <https://quantfinance-hyeonwooan.streamlit.app>.
> Simulated results based on Korea Exchange statistics. Not investment advice.

| 문서 | 내용 |
|---|---|
| [docs/MASTER_GUIDE.md](docs/MASTER_GUIDE.md) | 마스터 개발 가이드 v2.2. 설계 기준과 실험 기록이 있고, 이 README의 `가이드 x-y`는 이 문서의 절 번호 |
| [docs/VAULT_PREREGISTRATION.md](docs/VAULT_PREREGISTRATION.md) | 마지막 23개월을 열기 전에 확정한 모델과 합격 기준 |
| [DATA_SOURCES.md](DATA_SOURCES.md) | 공급원별 약관 원문 검토, 목적별 권한 판단, 수집 범위와 시간 규칙 |
| 이전 버전 | [Quant_Finance_Project_KOR](https://github.com/Hyeonwoo01/Quant_Finance_Project_KOR) (한국 전용 v2), [Quant_Finance_Project](https://github.com/Hyeonwoo01/Quant_Finance_Project) (미국·글로벌 v1) |

## 목차

1. [프로젝트의 범위](#1-프로젝트의-범위)
2. [현재 상태](#2-현재-상태)
3. [아키텍처](#3-아키텍처)
4. [디렉터리 구조](#4-디렉터리-구조)
5. [데이터 공급원과 권한](#5-데이터-공급원과-권한)
6. [매일 자동 수집](#6-매일-자동-수집)
7. [저장 구조](#7-저장-구조)
   - [자료 관계도 (ERD)](#자료-관계도-erd)
8. [AI 어시스턴트 (DART + MCP + Agent)](#8-ai-어시스턴트-dart--mcp--agent)
9. [시작하기](#9-시작하기)
10. [개발 규칙](#10-개발-규칙)
11. [다음 단계](#11-다음-단계)

---

## 1. 프로젝트의 범위

처음에 그린 전체 흐름은 다음과 같습니다(가이드 1장).

> 기업의 사업구조 → 글로벌 산업 환경 → 거시경제 → 주가·위험 예측 → 기업가치 평가 → 포트폴리오 위험 관리 → AI 근거 설명

지금까지 자료 수집, 주가 순위 예측과 검증, AI의 근거 설명을 만들었습니다. 사업부문과 산업·거시 지표는 모으고 있지만 아직 모델에 쓰지 않습니다. 글로벌 자료를 더하면 한국 주식
예측이 나아지는지는 앞으로 확인할 질문입니다. 기업가치 평가와 위험 관리는 시작하지 않았습니다.

## 2. 현재 상태

2026-12-28 기준입니다. ✅ 완료 · 🔶 진행 중 · ⬜ 아직

| 영역 | 상태 | 내용 |
|---|---|---|
| 시점 기준(PIT) 저장 | ✅ | 값마다 쓸 수 있게 된 시각을 저장하고, 정정된 값은 덮어쓰지 않고 새 버전으로 남긴다. 용도별 이용 권한을 확인한 자료만 쓴다 |
| 매일 수집 | ✅ | 시세, 공시, 재무제표, 사업부문, 산업·거시 지표 ([6절](#6-매일-자동-수집)) |
| 시세 모델 H1·H2 | ✅ | 마지막 23개월을 한 번 평가했다(2026-11-24). 순위를 맞히는 힘은 남았고 수익은 기준에 못 미쳤다 |
| 재무·공시 모델 H3 | ✅ | 두 단계 시험을 마치고 신호 다섯 개짜리 모델로 정했다(2026-12-23) |
| 실전 예측과 채점 | 🔶 | 2026-12-01 판단부터 H1·H2를 기록 중(첫 기록 2,038종목). H3는 2027년 1월 판단부터 기록한다. 첫 채점은 2027-01-06 |
| 화면 | ✅ | [Streamlit 사이트](https://quantfinance-hyeonwooan.streamlit.app) |
| AI 어시스턴트 | 🔶 | 사이트에서 쓴다. 평가 세트는 아직 실제 모델로 돌리지 않았다 |
| 산업·거시·사업부문 자료를 모델에 쓰기 | ⬜ | 모으기만 한다 |
| 기업가치 평가, 위험 관리 | ⬜ | |

### 모으고 있는 자료

2026-12-28에 센 규모입니다. 시세만 비공개 저장소에 두고, 나머지는 공개 [`data` 브랜치](https://github.com/Hyeonwoo01/Quant_Finance_v3/tree/data)에 있습니다.

| 자료 | 기간 | 규모 |
|---|---|---|
| 한국 주식 일별 시세 (상장폐지 종목 포함) | 2010년부터 | 900만 행 넘음 |
| 정기보고서 목록 | 2015년부터 | 보고서 149,376건 |
| 재무제표 주요 금액 (코스피·코스닥 등) | 2015 사업연도부터 | 보고서 101,439건, 회사 3,415곳 |
| 증자·자사주·잠정 실적 공시 | 2015-01 ~ 2026-10 | 79,342건 |
| 모든 공시 목록 | 2026-11부터 | 22,542건 |
| 재무제표 전체 계정 (코스피) | 2026-11에 나온 보고서부터 | 213,313개 값, 회사 811곳 |
| 사업부문·지역별 매출과 이익 (코스피) | 2026-11에 나온 보고서부터 | 3,973개 값, 회사 806곳 |
| 회사 식별자 | 2026-11부터 | 회사 4,033곳 |
| 관세청 수출입, 한국은행 ECOS, 미국 EIA | 자료마다 다름 | 5,326개 값 |

## 3. 아키텍처

가이드 2-1의 데이터 흐름 중 지금 구현된 부분입니다.

```text
 공급원 (OpenDART · 한국거래소·금융위원회 시세 · 관세청 · 한국은행 ECOS · 미국 EIA)
   │
   │  ① 계약 확인 — 등록되지 않았거나 그 목적이 승인되지 않은 데이터는 막는다 (Fail Closed)
   ▼
 core/source_registry.py ──► core/data_contracts.py
   │
   │  ② 수집 — 속도·호출 예산 제한, 재시도, 인증키 가림, 페이지 완결성·스키마 확인
   ▼
 collectors/*  (base_client.py 위에 공급원별 클라이언트)
   │
   │  ③ 저장 — 원본은 해시로, 값은 PIT 버전으로. 저장소가 공개면 재배포 허용 데이터만
   ▼
 storage/raw_store.py      변경 불가 원본 (gzip, SHA-256 주소)
 storage/pit_store.py      PIT 버전 파일 (추가 전용, 정정은 새 revision)
 storage/manifests.py      실행별 수집 기록
 storage/visibility.py     공개/비공개 저장소 가드
   │
   │  ④ 조회 — available_at <= 의사결정 시각인 버전만
   ▼
 core/pit_schema.py (query_as_of) · core/calendar_align.py · core/security_master.py
   │
   ▼
 feature_store/price_panel.py       수정주가 계수와 가용 시각을 붙인 학습용 시세
 feature_store/price_features.py    시세 피처 13개 (H1·H2)
 feature_store/change_features.py   재무·공시 신호 5개 (H3)
   │
   ▼
 evaluation/targets.py · walkforward.py    정답(다음 21거래일 수익률)과 기간 분할
 engines/prediction_engine.py              Ridge · Gradient Boosting · MLP
 evaluation/run_experiment.py · vault_eval.py · change_model.py    실험, 마지막 23개월 평가, H3 시험
   │
   ▼
 orchestration/live_forecast.py · live_change.py    매달 실전 예측 기록과 정산
 orchestration/live_fingerprint.py                  기록의 지문을 공개

 orchestration/*_daily.py  ①~③을 묶어 GitHub Actions에서 매일 실행
```

### 시간 규칙 (가이드 4장)

| 데이터 | 가용 시각 (`available_at_utc`) |
|---|---|
| DART 공시·재무제표·사업부문 | 접수일 다음 KRX 세션 08:30 KST와, 실제로 받은 뒤 첫 08:30 컷오프 중 늦은 쪽 |
| 관세청·ECOS·EIA | 실제로 받은 뒤 첫 08:30 KST 컷오프 (공급원이 발표 시각·초판 값을 주지 않음) |
| 한국 주식 일별 시세 | 공급자가 다음 영업일 13시에 주므로 T+2 세션 08:30 KST (과거 채우기에도 같은 규칙) |
| 종목 식별자 매핑 | 실제로 받은 뒤 첫 08:30 컷오프. 그 전 시점은 "알 수 없음" |

## 4. 디렉터리 구조

가이드 16장의 권장 구조를 따릅니다.

```text
Quant_Finance_v3/
├── README.md
├── DATA_SOURCES.md                  # 공급원 약관 검토와 권한 판단
├── docs/MASTER_GUIDE.md             # 설계 기준과 실험 기록
├── docs/VAULT_PREREGISTRATION.md    # 마지막 23개월을 열기 전에 확정한 모델과 합격 기준
├── pyproject.toml · requirements*.txt · .env.example
│
├── core/                            # 규칙과 모델 (외부 호출 없음)
│   ├── data_contracts.py            # 계약·목적별 권한 게이트 (3-1~3-5)
│   ├── source_registry.py           # 등록된 공급원 계약 목록 (3-1, 17)
│   ├── coverage.py                  # 엔진별 데이터 커버리지 상태 (3-6)
│   ├── availability.py              # 백테스트용 가용 시각 (4-1, 4-4)
│   ├── pit_schema.py                # PIT 레코드·as-of 조회 (4-1, 4-2)
│   ├── calendar_align.py            # 거래소 캘린더·가용 시각·as-of 정렬 (4-3~4-7)
│   ├── security_master.py           # 종목 식별자 시점별 매핑 (4-8)
│   └── repro.py                     # 코드 버전 기록
│
├── collectors/                      # 공급원별 호출과 응답 → PIT 레코드 변환
│   ├── base_client.py               # 속도·예산 제한, 재시도, 인증키 가림 (6-3)
│   ├── opendart.py                  # 공시 목록·재무제표 (4-3)
│   ├── opendart_xbrl.py             # XBRL 해석 (원본 zip은 저장 안 함)
│   ├── opendart_segments.py         # 영업부문·지역 숫자 추출 (5-3)
│   ├── opendart_corpcode.py         # 고유번호 ↔ 종목코드 (4-8)
│   ├── opendart_history.py          # 2015년부터의 정기보고서 목록과 주요 금액 (4-3)
│   ├── opendart_events.py           # 2015년부터의 증자·자사주·잠정 실적 공시
│   ├── macro_sources.py             # 관세청·ECOS·EIA (5-2)
│   ├── ecos_history.py              # 한국은행 금리의 과거 값
│   ├── fsc_krx.py                   # 금융위원회 주식시세 — 비공개, KRX 종료 뒤 학습용 공급원 (8-1)
│   └── krx_openapi.py               # 한국거래소 KRX Open API 일별매매 — 비공개, 학습 허용, 2027-01-29 종료 (8-1)
│
├── storage/                         # 파일 저장 (6-1, 6-2)
│   ├── raw_store.py · pit_store.py · manifests.py
│   └── visibility.py                # 공개 저장소에는 재배포 허용 데이터만
│
├── feature_store/
│   ├── segment_exposure.py          # 사업부문 → 산업·지역 노출도 (5-3)
│   ├── price_panel.py               # 학습용 시세 패널: 수정주가 계수·백테스트용 가용 시각 (8-1, 4-4)
│   ├── price_features.py            # 시점 기준 시세 피처 price_v1: H1·H2의 입력 (5-4, 7-2)
│   ├── change_features.py           # 실적 변화·보고서 반응·주식 수 변화 신호: H3의 입력 (8-5)
│   ├── fundamental_features.py      # 과거 재무 읽기와 재무 피처 fund_v1 (실험에만 쓰고 실전 모델에는 쓰지 않음, 5-4)
│   └── corp_links.py                # 상장폐지 회사의 고유번호와 옛 종목코드 연결 (8-5)
│
├── evaluation/                      # 모델 평가 (7장·8장)
│   ├── targets.py                   # 예측 타깃 사전 정의 v1: 시가 진입·시가 청산, 체결 가능성 (7-3)
│   ├── walkforward.py · metrics.py  # Purged Walk-forward와 Vault 차단, Rank IC·Brier 등 (7-5, 7-8)
│   ├── run_experiment.py            # 기준선과 시세 모델 실험 실행
│   ├── experiment_registry.py       # 실험 기록과 시행 수 (7-9)
│   ├── statistical_tests.py         # Newey-West t, 블록 부트스트랩, Deflated Sharpe Ratio (7-8, 7-12)
│   ├── select_candidates.py         # 미리 적은 규칙으로 H1·H2 고르기 (8-5)
│   ├── vault_eval.py                # 마지막 23개월(Vault) 평가, 한 번만 (8-5)
│   ├── factor_neutral.py            # 소형주·저변동성 효과를 뺀 예측력, 비슷한 종목 대비 수익 (7-8)
│   ├── change_model.py              # H3 시험: 합격 기준 네 가지와 모델 비교 (8-5)
│   ├── coverage_report.py           # 생존 종목과 상장폐지 종목의 재무 결측 비교 (8-5)
│   ├── kr_market_rules.py           # 호가단위·가격제한폭 (8-2)
│   ├── costs.py · portfolio_eval.py # 비용 모델 시나리오, Long-only 상위 분위 평가 (8-3~8-5)
│   ├── forecast_audit.py            # 예측 기록·정산·회고, 소급 금지 (7-10)
│   └── live_judgement.py            # H3 실전 기록의 판정 (8-5)
│
├── engines/
│   └── prediction_engine.py         # 학습과 예측: 기준선·Ridge·HistGradientBoosting·MLP·앙상블 (7-6)
│
├── orchestration/                   # 매일 실행 진입점 (6-4)
│   ├── opendart_daily.py · macro_daily.py · krx_daily.py
│   ├── dart_history.py · dart_events.py   # 과거 재무와 사건 공시 채우기 (한 번)
│   ├── compare_prices.py            # 두 시세 공급원의 값 대조
│   ├── dart_refresh.py              # 전 종목 정기보고서의 목록과 주요 금액을 어제 접수분까지 이어 받기 (4-3)
│   ├── live_forecast.py             # 매달 첫 거래일의 실전 예측 기록(H1·H2)과 정산 (7-10)
│   ├── live_change.py               # 재무·공시 신호를 쓰는 H3의 실전 예측 기록 (7-10)
│   └── live_fingerprint.py          # 예측 기록의 지문(SHA-256)을 공개 data 브랜치에 남기기 (7-10)
│
├── assistant/                       # 근거 기반 AI 어시스턴트 (14장)
│   ├── tools.py                     # 읽기 전용 PIT 조회 (LLM 입력 허용 데이터만, as_of 필터)
│   ├── mcp_server.py                # 위 도구를 MCP 서버로 (stdio)
│   ├── agent.py                     # MCP 클라이언트 + Function Calling 루프 (공급자 무관)
│   ├── llm_backends.py              # Claude·GPT 어댑터 (도구 형식·요청·응답 변환)
│   ├── verify.py                    # 주장별 근거 검증 VERIFIED / WARNING / ABSTAINED (14-2)
│   └── eval/                        # 평가 세트와 실행기 (14-4)
│
├── app/                             # 화면 (Streamlit, 9절)
│   ├── streamlit_app.py             # 시작 파일: 메뉴
│   ├── views/                       # 모델 성적 · 이번 달 예측 · 회사별 실적과 공시 · AI에게 묻기
│   ├── public_data.py               # data 브랜치의 공시·재무를 내려받아 분기 실적으로 정리
│   ├── company_results.py           # 분기·연간 실적 그래프와 표 (회사별 실적과 AI에게 묻기가 함께 씀)
│   ├── live_forecasts.py            # 비공개 저장소에서 가장 최근 예측 기록 읽기
│   ├── private_prices.py            # 비공개 저장소에서 물어본 종목의 종가 읽기 (AI에는 보내지 않음)
│   ├── shared.py · formatting.py    # 캐시·비밀번호, 금액과 증감 표현
│   └── model_results.json           # 화면에 보이는 성적 (가이드의 기록과 같은지 테스트로 확인)
├── .streamlit/config.toml           # 화면 글꼴과 색
│
├── config/
│   ├── segment_taxonomy.json        # 부문 레이블 → 산업 규칙
│   └── macro_series.json            # 받을 품목·통계·시리즈 목록
│
├── tests/
│   ├── unit/                        # 모듈별 규칙
│   ├── integration/                 # 가짜 OpenDART로 여러 날 실행
│   ├── property/                    # 고정 시드 무작위 사례로 PIT 불변조건
│   └── fake_opendart.py · conftest.py · fixtures/
│
└── .github/workflows/               # tests · opendart-daily · macro-daily · krx-daily · live-forecast · research · assistant-eval
```

## 5. 데이터 공급원과 권한

수집기를 만들기 전에 약관을 원문으로 확인하고 계약으로 등록합니다. 판단 근거는 [DATA_SOURCES.md](DATA_SOURCES.md)에 있습니다.

| 공급원 | 계약 ID | 저장 | ML 학습 | 공개 표시 | 원본 재배포 | 저장 위치 |
|---|---|---|---|---|---|---|
| OpenDART 공시 목록·재무제표·고유번호 | `opendart_list_v1` · `opendart_fnltt_v1` · `opendart_corpcode_v1` | ✅ | ✅ | ✅ | ✅ | 공개 |
| OpenDART XBRL (숫자만 추출) | `opendart_xbrl_v1` | ✅ | ✅ | ✅ | ❌ | 공개 (원본 zip 없음) |
| 관세청 품목별 수출입 | `kcs_itemtrade_v1` | ✅ | ✅ | ✅ | ✅ | 공개 |
| 한국은행 ECOS (한국은행 작성 통계만) | `bok_ecos_v1` | ✅ | ✅ | ✅ | ✅ | 공개 |
| 미국 EIA (EIA 작성 시리즈만) | `eia_v1` | ✅ | ✅ | ✅ | ✅ | 공개 |
| 금융위원회 주식시세 (원천: 한국거래소) | `fsc_krx_stock_price_v1` | ✅ | ✅ (2026-12-17 사용자 판단) | ❌ | ❌ | **비공개만** |
| 한국거래소 KRX Open API 일별매매정보 | `krx_openapi_stock_v1` | ✅ | ✅ (비상업 연구) | ❌ | ❌ | **비공개만**, 이용기간 안에서만 새로 받음 (이미 받은 자료는 종료 뒤에도 씀) |

FRED/ALFRED는 서면 허가 없이 저장·학습에 쓰지 않습니다 (가이드 3-2). 계약이 바뀌면 기존 계약을 고치지 않고 새 ID로 등록합니다.

## 6. 매일 자동 수집

| 워크플로 | 시각 (KST) | 하는 일 | 저장 | 수동 실행 모드 |
|---|---|---|---|---|
| [`opendart-daily`](.github/workflows/opendart-daily.yml) | 매일 19:37·00:47·06:17 | 코스피·코스닥 정기보고서의 목록과 주요 금액(어제 접수분까지) → 종목 식별자 매핑 → 최근 7일 공시 → 코스피 재무제표 → 사업부문 XBRL | 공개 `data` 브랜치 | `collect` · `check` · `probe-recent` · `probe-xbrl` · `history`(과거 채우기) |
| [`macro-daily`](.github/workflows/macro-daily.yml) | 매일 01:47·07:47 | 관세청·ECOS·EIA 지표 | 공개 `data` 브랜치 | `collect` · `check` · `probe` |
| [`krx-daily`](.github/workflows/krx-daily.yml) | 평일 14:23·16:53·20:23 (+ 저녁·이른 아침 공개 관측) | 한국 주식 일별 시세 (전 종목, 공급원: 금융위원회·KRX Open API) | **비공개 저장소** | `collect` · `backfill` · `redo` · `check` · `probe` · `compare` · `migrate` · `derive` · `pubcheck` · `rulecheck` (공급원 `all`·`fsc`·`krx`) |
| [`live-forecast`](.github/workflows/live-forecast.yml) | 매일 일곱 번 확인, 토 12:17 정산 | 매달 첫 거래일 장이 열리기 전에 종목 순위 예측을 기록하고, 21거래일 뒤 결과와 맞춰 본다. 시세를 쓰는 H1·H2와 재무·공시를 쓰는 H3를 따로 기록하고, 기록의 지문을 공개한다 | 비공개 저장소 `forecast_audit/`, 지문은 공개 `data` 브랜치 | `forecast` · `settle` · `dryrun` |
| [`research`](.github/workflows/research.yml) | 수동 | 기준선·Model A의 Purged Walk-forward 실험 (Vault 구간은 읽지 않음)과 고정된 모델의 진단·평가, 재무·공시 신호를 쓰는 새 모델의 시험 | 비공개 저장소 `experiments/` | `experiment` · `coverage` · `select` · `vault` · `links` · `neutral` · `change-check` · `change` |
| [`assistant-eval`](.github/workflows/assistant-eval.yml) | 수동 | AI 어시스턴트 평가 세트를 실제 모델로 실행 | 실행 요약·아티팩트 | — |
| [`tests`](.github/workflows/tests.yml) | push·PR | `pytest` (Python 3.12·3.13) | — | — |

- `check`·`probe`는 저장하지 않고 인증키·연결·응답 구조만 확인합니다.
- 한 공급원이 실패해도 다른 공급원은 계속합니다. 실패하면 받은 만큼과 수집 기록은 남기고 워크플로를 실패로 표시합니다.
- `data` 브랜치에 쓰는 두 워크플로는 같은 concurrency 그룹이라 동시에 돌지 않습니다.
- GitHub 예약 실행은 몇 시간씩 늦거나 건너뛰기도 해서, 같은 일을 하루에 여러 번 확인하고 이미 한 일은 건너뜁니다.
- Actions 로그는 공개입니다. 인증키는 Secrets로만 넘기고, 비공개 데이터의 값은 로그에 출력하지 않습니다.

## 7. 저장 구조

[`data` 브랜치](https://github.com/Hyeonwoo01/Quant_Finance_v3/tree/data)와 비공개 저장소는 같은 배치를 씁니다.

```text
raw/<source_id>/objects/<sha[:2]>/<sha>.gz       원본 응답 (같은 내용은 한 번만, 인증키 가림)
raw/<source_id>/index/<YYYY-MM-DD>.jsonl         받을 때마다 한 줄 (주소·파라미터·상태·해시)
pit_versions/<series_id>/<partition>.jsonl       PIT 레코드 (추가 전용, 원본이 정정본보다 앞)
pit_versions/<series_id>/<partition>.parquet     일별 시세와 한꺼번에 채운 과거 재무·공시 (zstd 압축, 레코드 필드·정정 규칙은 같음)
pit_versions/<series_id>/daily-<YYYY-MM>.jsonl   과거 재무·정기보고서 목록에 그 뒤 매일 더해진 레코드 (받은 달마다 한 파일)
manifests/<source_id>/<YYYY-MM-DD>/<run_id>.json 실행별 수집 기록 (건수·경고·오류·권한 상태)
state/                                           대기열 (재무제표·XBRL 처리 상태)
forecast_fingerprints.jsonl                      실전 예측의 지문 (공개 data 브랜치에만)
forecast_audit/ · experiments/                   실전 예측과 정산, 실험 기록 (비공개 저장소에만)
PRIVATE_STORE                                    비공개 저장소 표식 (비공개 저장소에만)
```

주요 시리즈 (`series_id`): `dart_filings` · `dart_fs` · `dart_segments` · `dart_corp_master` · `kcs_itemtrade` · `bok_ecos` · `eia` · `krx_daily_price`·`fsc_krx_base`·`krx_openapi_daily`·`krx_openapi_base`(비공개)

저장된 데이터를 읽는 예:

```python
from datetime import datetime, timezone
from core.data_contracts import Purpose
from core.source_registry import default_registry
from storage.pit_store import PITFileStore

store = PITFileStore("data", default_registry()).load(["bok_ecos"])
df = store.query_as_of(datetime(2026, 11, 12, tzinfo=timezone.utc), Purpose.ML_TRAINING)   # 그 시점에 알 수 있었던 값만
```

### 자료 관계도 (ERD)

데이터베이스 없이 파일로 저장하므로 외래 키를 강제하는 장치는 없습니다. 선은 코드가 자료를 이을 때 맞춰 보는 열쇠이고, 상자에는 주요 필드만 적었습니다. 공개 자료의 선은 저장된 레코드 전부(2026-12-23, 약 57만 6천 건)에서 열쇠가 이어지는지 세어 확인했습니다.

**회사에서 예측까지**

```mermaid
erDiagram
    COMPANY["회사"] {
        string corp_code PK "DART 고유번호"
        string stock_code UK "종목코드"
        string corp_name "회사 이름"
    }
    FILING["공시"] {
        string rcept_no PK "접수번호"
        string corp_code FK
        date rcept_dt "접수일"
        string report_nm "보고서 이름"
    }
    REPORT_VALUE["재무제표, 사업부문 값"] {
        string rcept_no PK, FK
        string metric_id PK "계정이나 부문"
        date period_end "기준일"
        number value
    }
    PRICE["일별 시세"] {
        string code PK, FK "종목코드"
        date date PK "거래일"
        number close "시가, 거래량 등도 있음"
        number base "거래소 기준가"
    }
    FORECAST["예측"] {
        string forecast_id PK
        string ticker FK "종목코드"
        datetime decision_time_utc FK "판단일 08:30"
        string model_id "H1, H2, H3"
        number rank_pct "그날 순위 백분위"
    }
    EVALUATION["정산"] {
        string forecast_id PK, FK
        number realized_return "실제 수익률"
        number peer_return "비슷한 종목 평균"
    }
    COMPANY |o--o{ FILING : "corp_code"
    COMPANY |o--o{ PRICE : "종목코드"
    FILING |o--o{ REPORT_VALUE : "rcept_no"
    PRICE |o--o{ FORECAST : "종목코드, 날짜"
    FORECAST ||--o| EVALUATION : "forecast_id"
```

| 상자 | 저장 위치 | 공개 |
|---|---|---|
| 회사 | `dart_corp_master` | 공개 |
| 공시 | `dart_filings` (매일 들어오는 모든 공시) · `dart_periodic_index` (정기보고서) · `dart_events` (증자·자사주·잠정 실적) | 공개 |
| 재무제표, 사업부문 값 | `dart_fs` · `dart_fin_hist` · `dart_segments` | 공개 |
| 일별 시세 | `krx_openapi_daily` · `krx_daily_price`와 각각의 기준가 | 비공개 |
| 예측, 정산 | `forecast_audit/forecasts` · `forecast_audit/evaluations` | 비공개 (지문만 공개) |

- 회사 목록에는 종목코드가 있는 회사만 담습니다. 그래서 비상장사나 종목코드가 지워진 상장폐지 회사의 공시, 우선주의 시세는 이어지는 회사가 없을 수 있습니다.
- 과거 재무제표 99,714건 가운데 27건은 접수번호가 공시 목록에 없습니다.
- 예측은 고치지 않습니다. 21거래일 뒤 결과가 나오면 정산을 따로 하나 더합니다.
- 실험 기록(`experiments/`)과 산업·거시 지표는 회사나 종목을 가리키는 열쇠가 없어 그림에서 뺐습니다.

**값에서 원본과 이용 조건까지**

공시, 재무, 시세, 산업·거시 지표는 모두 PIT 레코드라는 한 가지 틀로 저장하고 `series_id`로 구분합니다. 회사와 종목은 `entity_id`에, 접수번호는 시리즈에 따라 `source_document_id`, `metric_id`, `attributes` 가운데 하나에 들어 있습니다.

```mermaid
erDiagram
    CONTRACT["데이터 계약"] {
        string contract_id PK
        enum approval_status "승인 상태"
        bool permissions "용도별 권한 8가지"
    }
    RUN["수집 실행"] {
        string source_id PK "공급원"
        string run_id PK
        string contract_id FK
        string status "ok, partial, failed"
    }
    RECEIPT["수신 기록"] {
        string sha256 FK
        string request_id FK "run_id"
        datetime received_at_utc "받은 시각"
    }
    RAW["원본 응답"] {
        string source_id PK "공급원"
        string sha256 PK "내용의 해시"
    }
    PIT["PIT 레코드"] {
        string series_id PK "자료 종류"
        string revision_id PK "값의 버전"
        string entity_id "회사, 종목, 나라"
        datetime available_at_utc "쓸 수 있는 시각"
        string raw_payload_hash FK
        string license_contract_id FK
        string supersedes_revision_id FK "고친 앞 버전"
    }
    CONTRACT ||--o{ RUN : "contract_id"
    CONTRACT ||--o{ PIT : "contract_id"
    RUN |o--o{ RECEIPT : "run_id"
    RECEIPT }|--|| RAW : "sha256"
    PIT }o--o| RAW : "sha256"
    PIT |o--o| PIT : "정정"
```

- 값이 정정되면 고치지 않고, 앞 버전을 가리키는 새 레코드를 더합니다.
- XBRL과 회사 목록은 원본을 보관하지 않고 해시만 남깁니다. XBRL에는 회사의 저작물일 수 있는 주석이 있고, 회사 목록은 용량이 크기 때문입니다.
- 산업·거시 지표의 수신 기록에는 `run_id`가 없습니다. 대신 수집 실행의 요청 목록(`requests`)에 원본 해시가 있습니다.
- 데이터 계약은 `core/source_registry.py`에, 수집 실행은 `manifests/`에, 수신 기록과 원본 응답은 `raw/`에 있습니다.

## 8. AI 어시스턴트 (DART + MCP + Agent)

수집한 PIT 데이터를 **MCP 서버**로 감싸고, 모델이 **Function Calling**으로 그 도구를 골라 부르는 작은 Agent입니다.
모델은 **Claude**(Anthropic)와 **GPT**(OpenAI) 중에서 고릅니다. 도구·기준 시각 강제·근거 검증은 공급자와 무관하게 같아서, 같은 평가 세트로 두 모델을 비교할 수 있습니다.
가이드 14장(Evidence-Grounded AI Assistant)을 따릅니다. 목표는 "환각 0"이 아니라 **근거를 달고, 근거와 다른 숫자는 잡아내는 것**입니다.

```text
질문 + 기준 시각(as_of, 사람이 정함)
  │
  ▼
assistant/agent.py ── Claude 또는 GPT (Function Calling) ─────────────┐
  │  assistant/llm_backends.py: 공급자별 도구 형식·요청·응답 변환        │
  │  MCP 클라이언트 (stdio)                                              │ 도구 선택·호출 반복
  ▼                                                                      │
assistant/mcp_server.py  ◄───────────────────────────────────────────────┘
  │  data_permissions · find_company · search_dart_filings · get_financials · list_macro_series · get_macro_series
  ▼
assistant/tools.py → PIT 저장소 (data 브랜치)    query_as_of(as_of, Purpose.LLM_INPUT)
  │
  ▼
submit_answer (답 + 주장별 evidence_id) → assistant/verify.py → VERIFIED / WARNING / ABSTAINED + 출처
```

| 지키는 것 | 방법 |
|---|---|
| 이용 조건 | 계약이 **LLM 입력**을 허용한 데이터만 도구가 돌려준다. 한국 주식 시세(재배포 금지)와 XBRL 부문 숫자는 어떤 도구로도 모델에 가지 않는다. 화면에서 주가를 물으면 모델은 종목과 기간만 고르고, 값은 화면에만 그린다([`app/private_prices.py`](app/private_prices.py)). 바깥 클라이언트에 여는 MCP 서버에는 이 도구가 없다 |
| 미래 정보 차단 | 기준 시각은 사람이 정하고 Agent가 모든 도구 호출에 강제로 넣는다. 모델이 다른 시각을 넣으면 덮어쓰고 기록한다. 도구는 그 시각에 이용 가능했던 버전만 본다 |
| 근거 연결 | 도구가 돌려주는 모든 값에 `evidence_id`(PIT revision)·출처 URL·가용 시각·계약 ID가 붙는다. 답의 숫자마다 근거를 달아 제출한다 |
| 금액의 기간 | 같은 "당기" 칸이라도 분기보고서의 손익계산서는 석 달, 사업보고서는 사업연도 전체, 현금흐름표는 누적 금액이다. 도구가 행마다 실제 기간을 적어 한 해 금액을 최근 분기라고 답하지 않게 한다. 사업보고서에 없는 마지막 석 달 금액은 앞 분기까지의 누적을 빼서 계산하고, 계산한 값이라고 밝힌다 |
| 숫자 검증 | 값(억원·조원 등 표시 단위 환산)·단위·기간·분기/누적/사업연도·연결/별도·지표 이름까지 근거 행과 대조한다. 근거 없는 숫자도 찾아낸다 |
| 권한 최소화 | 도구는 읽기 전용(MCP `readOnlyHint`)이고 정해진 파라미터만 받는다. 코드 실행·웹·쓰기 도구는 없다 |
| 프롬프트 인젝션 | 공시 제목 같은 외부 텍스트는 데이터로만 다루라고 지시하고(`untrusted_text` 표시), 그 텍스트를 따라 만든 숫자는 검증에서 걸린다 |
| 감사 기록 | 단계마다 도구 이름·입력·오류·기준 시각 덮어쓰기·토큰을 남긴다 |

실행:

```bash
pip install -r requirements.txt -r requirements-assistant.txt
git clone -b data --depth 1 https://github.com/Hyeonwoo01/Quant_Finance_v3.git data     # 공개 PIT 데이터

# Agent — Claude (ANTHROPIC_API_KEY 필요, 기본 모델 claude-opus-5-5)
python -m assistant.agent --data-dir data --as-of 2026-11-12T08:30:00+09:00 "에스엘의 최근 연결 영업이익은?"

# Agent — GPT (OPENAI_API_KEY 필요, 기본 모델 gpt-5.5 · --model 또는 OPENAI_MODEL로 변경)
python -m assistant.agent --provider openai --data-dir data --as-of 2026-11-12T08:30:00+09:00 "에스엘의 최근 연결 영업이익은?"

# MCP 서버만 (Claude Desktop·Claude Code 같은 MCP 클라이언트에서 쓰기)
QF_DATA_DIR=data python -m assistant.mcp_server
```

Claude Code에 붙이려면 저장소 루트에서: `claude mcp add --transport stdio --env QF_DATA_DIR=$PWD/data quant-pit-data -- python -m assistant.mcp_server`

화면에서 묻기: 9절의 "AI에게 묻기" 화면이 이 어시스턴트를 그대로 씁니다. 필요한 파일만 `data` 브랜치에서 내려받아 읽습니다. 답 아래의 분기별 실적
그래프는 모델이 아니라 프로그램이 그립니다. 답의 근거로 쓴 회사와 계정을 보고 정합니다([`app/views/chat.py`](app/views/chat.py)).

평가 (가이드 14-4): [`assistant/eval/golden.jsonl`](assistant/eval/golden.jsonl)의 질문 7개를 실제 모델로 돌려 답·보류 판단, 도구 선택, 근거 연결, 주장 VERIFIED 비율, 근거 없는 숫자 수를 잽니다.
보류해야 맞는 질문(시세처럼 이용 조건상 막힌 데이터, 수집 시작 전 시점, 미래)도 들어 있습니다.
질문마다 기준 시각이 고정돼 있어 데이터가 계속 쌓여도 결과가 재현됩니다. GitHub Actions [`assistant-eval`](.github/workflows/assistant-eval.yml)을 수동으로 실행하고, 공급자(anthropic·openai)를 고를 수 있습니다(API 비용 발생). 아직 실제 모델로 돌리지 않아 결과는 없습니다.

## 9. 시작하기

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r app/requirements.txt -r requirements-dev.txt     # 수집·어시스턴트·화면·테스트에 필요한 패키지 모두
pytest -q
```

### 화면

```bash
streamlit run app/streamlit_app.py
```

| 화면 | 보이는 것 | 여는 조건 |
|---|---|---|
| 모델 성적 | 질문별 판정, 연도별 순위 예측력, 새 모델의 합격 기준, 수익의 출처 | 누구나 |
| 회사별 실적과 공시 | 분기·연간 실적(2015년부터, 분기는 2016년부터), 증자·자사주·잠정 실적 공시와 원문 링크 | 누구나 |
| 이번 달 예측 | H1·H2가 매긴 종목 순위 | 비밀번호 |
| AI에게 묻기 | 공시·재무·산업·거시 지표에 대한 답과 근거 (8절), 물어본 회사의 분기별 실적 그래프, 종목의 종가와 그래프(한 번에 1년까지) | 비밀번호 |

<img src="docs/images/results.png" width="60%" alt="모델 성적 화면. 순위를 맞히는 힘은 확인, 오를지 내릴지 맞히는 것은 아님, 비용을 뺀 수익은 미확인">

모델 성적 화면의 첫 부분입니다. 숫자는 가이드에 적힌 값과 같은지 시험으로 확인합니다.

공시와 재무는 `data` 브랜치에서 바로 내려받으므로 서버나 데이터베이스가 따로 필요 없습니다. 종목별 순위와 주가는 비공개 저장소에서 읽고, 비밀번호로 연 화면에만 보입니다.

사이트는 [Streamlit Community Cloud](https://share.streamlit.io)에 올렸고, `main`이 바뀌면 따라 바뀝니다. 새로 올릴 때는 저장소 `Hyeonwoo01/Quant_Finance_v3`, 브랜치 `main`, 파일 `app/streamlit_app.py`, Python 3.13을 고릅니다.
비밀번호로 여는 화면은 앱 설정의 Secrets에 아래 값을 넣어야 열립니다. 쓰지 않을 화면의 값은 빼도 됩니다. 로컬에서는 `.streamlit/secrets.toml`에 적습니다(커밋되지 않음).

| 이름 | 값 |
|---|---|
| `APP_PASSWORD` | 두 화면을 여는 비밀번호. 주소를 아는 누구나 넣어 볼 수 있으므로 길게 정한다 |
| `FORECAST_TOKEN` | 이번 달 예측과 주가 그래프용. 비공개 저장소 하나만 고르고 Contents 읽기 전용으로 만든 GitHub fine-grained 토큰 |
| `ANTHROPIC_API_KEY` 또는 `OPENAI_API_KEY` | AI에게 묻기용. 질문마다 API 비용이 들므로 이 앱 전용 키를 만들고 공급자 콘솔에서 사용 한도를 정한다. 둘 다 있으면 Claude를 쓴다 |

### 수집

로컬에서 수집을 돌려 보려면 `.env.example`을 `.env`로 복사해 키를 넣고(커밋하지 않음) 환경변수로 불러옵니다.

```bash
python -m orchestration.opendart_daily --check                 # 저장 없이 키·연결 확인
python -m orchestration.macro_daily --probe                    # 저장 없이 응답 구조 확인
python -m orchestration.opendart_daily --data-dir data         # 실제 수집 (data/ 아래에 저장)
```

GitHub Actions 설정 (Settings → Secrets and variables → Actions):

| 이름 | 종류 | 쓰는 곳 |
|---|---|---|
| `DART_API_KEY` | Secret | opendart-daily, live-forecast(H3가 쓸 정기보고서가 모자랄 때 이어 받기) |
| `DATA_GO_KR_KEY` | Secret | macro-daily(관세청), krx-daily — 공공데이터포털 인증키. API마다 활용신청 필요 |
| `ECOS_API_KEY` · `EIA_API_KEY` | Secret | macro-daily |
| `ANTHROPIC_API_KEY` · `OPENAI_API_KEY` | Secret | assistant-eval (수동 실행, 고른 공급자의 키만 필요, API 비용 발생) |
| `PRIVATE_DATA_TOKEN` | Secret | krx-daily, live-forecast, research — 비공개 저장소 Contents 읽기·쓰기 토큰 |
| `KRX_API_KEY` | Secret | krx-daily (KRX Open API) — 한국거래소 Open API 인증키. 유가증권·코스닥 일별매매정보 활용신청 필요 |
| `KRX_KEY_VALID_UNTIL` | Variable | krx-daily — KRX 인증키 이용기간 마지막 날 (YYYY-MM-DD). 없거나 지나면 KRX 데이터를 새로 받지 않는다 (약관 제11조 ③). 서비스 종료일 2027-01-29로 두면 된다 |
| `PRIVATE_DATA_REPO` | Variable (선택) | 위와 같은 워크플로 — 비공개 저장소 이름. 없으면 `<소유자>/Quant_Finance_v3_private` |

## 10. 개발 규칙

가이드 0-3의 원칙 가운데 코드에서 강제하는 것들입니다.

- **권한 먼저:** 새 공급원은 약관 검토 → 계약 등록 → 수집기 순서. 권한이 확인되지 않으면 막는다 (`ContractRegistry.require`).
- **PIT:** `available_at_utc`는 관측일을 복사해 만들지 않는다. 지금 값으로 과거를 채우지 않는다. 정정은 새 revision.
- **재배포 금지 데이터는 공개 저장소에 쓰지 않는다:** `storage/visibility.py`가 쓰기 전에 막는다.
- **비밀 값:** 인증키는 환경변수로만 받고 로그·오류·저장 기록에 남기지 않는다 (`collectors/base_client.py`).
- **실패는 드러낸다:** 마지막 값을 최신처럼 쓰지 않는다. 페이지가 모자라거나 파일이 잘렸으면 저장하지 않고 오류로 남긴다.
- **테스트:** 새 규칙에는 테스트를 붙인다. 네트워크 없이 가짜 전송으로 돌린다.

## 11. 다음 단계

1. **실전 예측 채점:** 12월 판단을 2027-01-06에 처음 채점하고, 그 뒤로는 토요일마다 정답이 나온 판단을 채점합니다. H3는 세 모델이 모두 채점된 판단이 24번 쌓이면 미리 정한
   기준으로 한 번 판정합니다(가이드 8-5). 한 달에 한 번이라 2년이 넘게 걸립니다.
2. **시세 공급원 전환 확인:** 한국거래소 API가 끝나는 2027-01-29 뒤에 금융위원회 시세로 자료가 이어지는지 봅니다.
3. **새로 쌓이는 기간에서만 해 볼 시험:** 순위 학습(LambdaMART)처럼 새로 시험할 방법은 이미 여러 번 본 기간이 아니라 앞으로 쌓이는 기간에서 봅니다.
4. **아직 쓰지 않은 자료:** 사업부문, 수출입, 거시 지표를 더하면 예측이 나아지는지 같은 표본에서 견줍니다(가이드 7-2의 Model B·C).
5. **AI 어시스턴트 평가:** 만들어 둔 질문 7개를 실제 모델로 돌려 결과를 남깁니다.

알고 있는 한계는 다음과 같습니다.

- 수익률에 현금배당이 빠져 있습니다. 분할과 무상증자는 거래소 기준가로 맞췄습니다.
- 과거 재무 자료는 12월 결산 회사를 기준으로 모았습니다. 결산월이 다른 회사는 분기가 어긋나거나 사업보고서가 빠져 있습니다. 외화로 보고하는 회사의 금액도 통화를
  원화로 적어 둔 상태인데, 모델은 금액을 그대로 쓰지 않고 총자산으로 나눈 비율을 씁니다.
- 08:30 판단에 이틀 전 종가까지만 씁니다. 전날 종가가 08:30 전에 나오는지 관측하고 있습니다.
