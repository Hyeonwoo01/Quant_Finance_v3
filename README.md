# Quant_Finance_v3

[![tests](https://github.com/Hyeonwoo01/Quant_Finance_v3/actions/workflows/tests.yml/badge.svg)](https://github.com/Hyeonwoo01/Quant_Finance_v3/actions/workflows/tests.yml)
[![opendart-daily](https://github.com/Hyeonwoo01/Quant_Finance_v3/actions/workflows/opendart-daily.yml/badge.svg?branch=main)](https://github.com/Hyeonwoo01/Quant_Finance_v3/actions/workflows/opendart-daily.yml)
[![macro-daily](https://github.com/Hyeonwoo01/Quant_Finance_v3/actions/workflows/macro-daily.yml/badge.svg?branch=main)](https://github.com/Hyeonwoo01/Quant_Finance_v3/actions/workflows/macro-daily.yml)
[![krx-daily](https://github.com/Hyeonwoo01/Quant_Finance_v3/actions/workflows/krx-daily.yml/badge.svg?branch=main)](https://github.com/Hyeonwoo01/Quant_Finance_v3/actions/workflows/krx-daily.yml)

시세와 공시로 한국 주식을 분석하고 예측하는 개인 프로젝트입니다. 미래 정보가 조금만 섞여도 예측이 잘 맞는 것처럼 보이기 때문에,
모든 데이터를 그때 실제로 알 수 있었던 값으로만 저장하고 검증합니다. 모아 둔 공시에서 답을 찾고 숫자가 맞는지 확인하는 AI Agent도 들어 있습니다.

**사이트: [quantfinance-hyeonwooan.streamlit.app](https://quantfinance-hyeonwooan.streamlit.app)**

모델 성적과 회사별 실적은 바로 볼 수 있고, 이번 달 예측과 AI에게 묻기는 비밀번호로 엽니다. 한동안 방문이 없으면 앱이 잠드는데, 화면의 버튼을 누르면
다시 열립니다.

<p>
  <img src="docs/images/results.png" width="49%" alt="모델 성적 화면. 순위를 맞히는 힘은 확인, 오를지 내릴지 맞히는 것은 아님, 비용을 뺀 수익은 미확인">
  <img src="docs/images/forecast.png" width="49%" alt="이번 달 예측 화면. 종목마다 두 모델이 매긴 순위가 적힌 표와 종목 찾기 칸. 종목 이름과 코드는 가림">
  <img src="docs/images/company.png" width="49%" alt="회사별 실적과 공시 화면. 삼성전자의 분기별 매출과 영업이익 막대그래프">
  <img src="docs/images/chat.png" width="49%" alt="AI에게 묻기 화면. 삼성전자의 최근 분기 영업이익을 묻자 2026년 3분기 연결 기준 107.44조원이라고 답하고, 숫자를 근거와 맞춰 봤다는 확인 도장과 최근 12개 분기의 영업이익 막대그래프를 보여 주는 모습">
</p>

왼쪽 위부터 모델 성적, 이번 달 예측, 회사별 실적과 공시, AI에게 묻기 화면입니다 (AI에게 묻기는 2026-12-24, 나머지는 2026-12-23). 이번 달 예측과 AI에게 묻기는 사이트의 실제 화면이고,
이번 달 예측에서는 종목 이름과 코드만 가렸습니다. 직접 실행하는 방법은 [화면](#화면)에 있습니다.

**이번 달 예측**은 매달 첫 거래일 장이 열리기 전에 두 모델이 종목마다 매긴 순위입니다. 한 달 뒤 주가가 얼마일지가 아니라, 다른 종목보다 더 오를 것으로
본 순서입니다. 2026년 12월 1일 첫 예측에서 2,038개 종목을 기록했습니다. 장이 열린 뒤에는 기록을 고칠 수 없고, 21거래일이 지나면 실제 순위와 맞춰
채점합니다. 종목별 순위는 한국거래소 시세로 계산한 결과이고 비용을 뺀 수익도 아직 확인되지 않아 비밀번호로만 열리게 했습니다.

**AI에게 묻기**는 모아 둔 공시와 재무제표, 산업·거시 지표에서 답을 찾는 챗봇입니다. "삼성전자의 최근 분기 영업이익은?"처럼 물으면
AI(Claude 또는 GPT)가 필요한 자료를 골라 읽고 답합니다. 답에 쓴 숫자는 프로그램이 원래 자료와 다시 맞춰 본 뒤 확인, 주의, 보류 가운데
하나로 표시합니다. 자료로 답할 수 없는 질문은 보류하게 했습니다. 매출, 영업이익, 순이익을 물으면 프로그램이 답 아래에 최근 3년의 분기별 그래프를
그립니다. 주가는 이용 조건 때문에 AI에 보내지 않습니다. 주가를 물으면 AI는 종목과 기간만 고르고, 프로그램이 종가와 그래프를 화면에 바로 띄웁니다.
구조는 [8절](#8-ai-어시스턴트-dart--mcp--agent)에 있습니다.

> **English summary.** Live app (in Korean): <https://quantfinance-hyeonwooan.streamlit.app>. A research platform that adds US/global industry and macro data to Korean equity analysis and
> tests, strictly point-in-time, whether that information actually improves forecasts, risk and valuation.
> The current code covers the data foundation and return prediction models. The data foundation includes
> purpose-based data licensing gates, an append-only point-in-time store
> with revisions, exchange-calendar time alignment, a point-in-time security master, and daily GitHub Actions jobs
> that collect OpenDART filings/financials/segments and public industry & macro series. Data whose licence forbids
> redistribution (Korean exchange prices) is written only to a separate private repository, enforced in code.
> On top sits a small evidence-grounded agent: the point-in-time store is exposed as a read-only **MCP server**, and a
> function-calling loop (Claude or GPT, behind a small provider adapter) answers questions with an `evidence_id` on every number, which a verifier checks
> against the source rows (value, unit, period, consolidation, metric) and marks VERIFIED / WARNING / ABSTAINED.

| 문서 | 내용 |
|---|---|
| [docs/MASTER_GUIDE.md](docs/MASTER_GUIDE.md) | 마스터 개발 가이드 v2.2 — 설계 기준. 이 README의 `가이드 x-y`는 이 문서의 절 번호 |
| [DATA_SOURCES.md](DATA_SOURCES.md) | 공급원별 약관 원문 검토, 목적별 권한 판단, 수집 범위와 시간 규칙 |
| 이전 버전 | [Quant_Finance_Project_KOR](https://github.com/Hyeonwoo01/Quant_Finance_Project_KOR) (한국 전용 v2), [Quant_Finance_Project](https://github.com/Hyeonwoo01/Quant_Finance_Project) (미국·글로벌 v1) |

## 목차

1. [개요](#1-개요)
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

## 1. 개요

분석 흐름 (가이드 1장):

```text
기업의 사업구조 → 글로벌 산업 환경 → 거시경제 → 주가·위험 예측 → 기업가치 평가 → 포트폴리오 위험 관리 → AI 근거 설명
```

핵심 질문은 "글로벌 데이터를 더하면 한국 주식 판단이 실제로 나아지는가"입니다.
그래서 모든 데이터를 **그 시점에 실제로 알 수 있었던 값**으로만 저장·조회합니다.
나중에 받은 값으로 과거를 채우지 않고, 정정은 덮어쓰지 않고 새 버전으로 남깁니다.

## 2. 현재 상태

가이드 18장 로드맵 기준입니다. ✅ 완료 · 🔶 일부 · ⏳ 준비됨(실행 전) · ⬜ 아직

### Sprint 1. PIT 데이터 인프라 및 시간 정렬

| 항목 | 상태 | 구현 |
|---|---|---|
| Data Contract 및 사용 권한 게이트 | ✅ | `core/data_contracts.py`, `core/source_registry.py` |
| 엔진별 데이터 커버리지 상태 | ✅ | `core/coverage.py` |
| Raw / PIT 스키마 | ✅ | `storage/raw_store.py`, `core/pit_schema.py`, `storage/pit_store.py` |
| 사업부문 비중의 PIT 레코드와 as-of 조회 | ✅ | `collectors/opendart_segments.py`, `feature_store/segment_exposure.py` |
| XKRX·NYSE 캘린더, 조기폐장·휴장, DART 컷오프 | ✅ | `core/calendar_align.py` |
| `available_at <= decision_time` 불변조건 | ✅ | `tests/property/test_pit_invariants.py` |
| 한국 연휴 중 미국 누적수익률 | ✅ | `core/calendar_align.py` |
| 종목 식별자 시점별 매핑 (4-8) | ✅ | `core/security_master.py` — 수집 시작(2026-11-11) 이후만 |
| 거시지표 수정 이력 | 🔶 | 값 변경은 새 버전. 공식 발표 시각은 아직 없음(받은 시각 기준) |
| 비수정주가 (저장) | ✅ | `collectors/fsc_krx.py` — 금융위원회 시세, 2023-11-10 기준일부터 비공개 저장소에 수집 중 (약 208만 건). KRX Open API 종료(2027-01-29) 뒤 기준일의 학습용 공급원 (2026-12-17 사용자 판단으로 학습 허용) |
| 비수정주가 (학습용) | ✅ | `collectors/krx_openapi.py` — 한국거래소 KRX Open API, 2010-01-04부터 비공개 저장소에 (비상업 학습 허용). 2027-01-29 서비스 종료 — 새로 받지 않고, 이미 받은 자료는 계속 쓴다 |
| 수정주가 (분할·무상증자 등) | ✅ | `feature_store/price_panel.py` — 거래소 기준가로 만든 날마다의 조정 계수 (가격 수익률) |
| 백테스트용 가용 시각 | ✅ | `core/availability.py` — 정정되지 않는 시장 확정값의 원본만 공급자 규칙 시각 |
| 현금배당·권리일정 PIT (총수익률) | ⬜ | 배당 공급원 검토 필요 |

AI 어시스턴트(가이드 14장, Sprint 5 항목)는 데이터 기초 위에서 먼저 작게 만들었다: 읽기 전용 MCP 서버, Function Calling Agent, 주장별 근거 검증, 평가 세트 ([8절](#8-ai-어시스턴트-dart--mcp--agent)).

**Gate:** 재현 가능한 PIT Feature Snapshot 생성 — 가격 과거 구간과 기업행위가 갖춰진 뒤 판단합니다.

### 실제로 모이고 있는 데이터 (2026-11-10 기준)

| 데이터 | 규모 | 저장 위치 |
|---|---|---|
| 유가·코스닥 공시 목록 | 매일 최근 7일 재확인 | 공개 `data` 브랜치 |
| 유가증권시장 정기보고서 재무제표 (별도·연결) | 보고서가 나오는 대로 | 공개 `data` 브랜치 |
| 사업부문·지역별 매출·이익 (XBRL) | 재무제표를 받은 보고서 | 공개 `data` 브랜치 |
| 종목 식별자 매핑 | 4,013개 회사 | 공개 `data` 브랜치 |
| 관세청 품목별 수출입 (반도체·선박·자동차·축전지) | 월별, 최근 14개월 | 공개 `data` 브랜치 |
| 한국은행 ECOS (기준금리·국고채 3년·수출물가 7종) | 월별·일별 | 공개 `data` 브랜치 |
| 미국 EIA (원유 재고·천연가스 저장량) | 주별 | 공개 `data` 브랜치 |
| 한국 주식 일별 시세 (코스피·코스닥·코넥스 전 종목, 하루 약 2,900개) | 2023-11-10 기준일부터 (최근 3년) | **비공개 저장소** |

## 3. 아키텍처

가이드 2-1의 데이터 흐름 중 지금 구현된 부분입니다.

```text
 공급원 (OpenDART · 관세청 · 한국은행 ECOS · 미국 EIA · 금융위원회 주식시세)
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
 feature_store/segment_exposure.py   사업부문 → 산업 노출도
 feature_store/price_panel.py        학습용 시세 패널 (수정주가 계수, 백테스트용 가용 시각)
   │
   ▼
 evaluation/targets.py · forecast_audit.py   예측 타깃·예측 기록 정산 (Sprint 2)
   │
   ▼
 engines/prediction_engine.py · evaluation/run_experiment.py   워크포워드·기준선·Model A (Sprint 2)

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

가이드 16장의 권장 구조를 따릅니다. 아직 없는 디렉터리는 해당 Sprint에서 만듭니다.

```text
Quant_Finance_v3/
├── README.md
├── DATA_SOURCES.md                  # 공급원 약관 검토와 권한 판단
├── docs/MASTER_GUIDE.md             # 설계 기준 문서
├── pyproject.toml · requirements*.txt · .env.example
│
├── core/                            # 규칙과 모델 (외부 호출 없음)
│   ├── data_contracts.py            # 계약·목적별 권한 게이트 (3-1~3-5)
│   ├── source_registry.py           # 등록된 공급원 계약 목록 (3-1, 17)
│   ├── coverage.py                  # 엔진별 데이터 커버리지 상태 (3-6)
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
│   ├── macro_sources.py             # 관세청·ECOS·EIA (5-2)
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
│   ├── price_features.py            # 시점 기준 시세 피처 price_v1 (5-4, 7-2)
│   └── fundamental_features.py      # 시점 기준 재무 피처 fund_v1: TTM·B/M·E/P 등 (5-4, 7-2)
│
├── evaluation/                      # 모델 평가 (7장·8장)
│   ├── targets.py                   # 예측 타깃 사전 정의 v1: 시가 진입·시가 청산, 체결 가능성 (7-3)
│   ├── kr_market_rules.py           # 호가단위·가격제한폭 (8-2)
│   ├── forecast_audit.py            # 예측 기록·정산·회고, 소급 금지 (7-10)
│   ├── live_judgement.py            # H3 실전 기록의 판정 (8-5)
│   ├── walkforward.py · metrics.py  # Purged Walk-forward·Vault 차단, Rank IC·Brier 등 (7-5, 7-8)
│   ├── experiment_registry.py       # 실험 기록 (7-9)
│   ├── costs.py · portfolio_eval.py # 비용 모델 시나리오, Long-only 상위 분위 평가 (8-3~8-5)
│   └── run_experiment.py            # 기준선·Model A 실험 실행
│
├── engines/
│   └── prediction_engine.py         # 타깃별 OOS 예측: 기준선·Ridge·HistGradientBoosting (7-6)
│
├── orchestration/                   # 매일 실행 진입점 (6-4)
│   ├── opendart_daily.py · macro_daily.py · krx_daily.py
│   ├── dart_refresh.py              # 전 종목 정기보고서의 목록과 주요 금액을 어제 접수분까지 이어 받기 (4-3)
│   ├── live_forecast.py             # 매달 첫 거래일의 실전 예측 기록(H1·H2)과 정산 (7-10)
│   └── live_change.py               # 재무·공시 신호를 쓰는 H3의 실전 예측 기록 (7-10)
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
| [`macro-daily`](.github/workflows/macro-daily.yml) | 매일 07:47 | 관세청·ECOS·EIA 지표 | 공개 `data` 브랜치 | `collect` · `check` · `probe` |
| [`krx-daily`](.github/workflows/krx-daily.yml) | 평일 14:23·16:53·20:23 (+ 저녁·이른 아침 공개 관측) | 한국 주식 일별 시세 (전 종목, 공급원: 금융위원회·KRX Open API) | **비공개 저장소** | `collect` · `backfill` · `redo` · `check` · `probe` · `compare` · `migrate` · `derive` · `pubcheck` · `rulecheck` (공급원 `all`·`fsc`·`krx`) |
| [`live-forecast`](.github/workflows/live-forecast.yml) | 매일 일곱 번 확인, 토 12:17 정산 | 매달 첫 거래일 장이 열리기 전에 종목 순위 예측을 기록하고, 21거래일 뒤 결과와 맞춰 본다. 시세를 쓰는 H1·H2와 재무·공시를 쓰는 H3를 따로 기록한다 | 비공개 저장소 `forecast_audit/` | `forecast` · `settle` · `dryrun` |
| [`research`](.github/workflows/research.yml) | 수동 | 기준선·Model A의 Purged Walk-forward 실험 (Vault 구간은 읽지 않음)과 고정된 모델의 진단·평가, 재무·공시 신호를 쓰는 새 모델의 시험 | 비공개 저장소 `experiments/` | `experiment` · `coverage` · `select` · `vault` · `links` · `neutral` · `change-check` · `change` |
| [`assistant-eval`](.github/workflows/assistant-eval.yml) | 수동 | AI 어시스턴트 평가 세트를 실제 모델로 실행 | 실행 요약·아티팩트 | — |
| [`tests`](.github/workflows/tests.yml) | push·PR | `pytest` (Python 3.12·3.13) | — | — |

- `check`·`probe`는 저장하지 않고 인증키·연결·응답 구조만 확인합니다.
- 한 공급원이 실패해도 다른 공급원은 계속합니다. 실패하면 받은 만큼과 수집 기록은 남기고 워크플로를 실패로 표시합니다.
- `data` 브랜치에 쓰는 두 워크플로는 같은 concurrency 그룹이라 동시에 돌지 않습니다.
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
| 예측, 정산 | `forecast_audit/forecasts` · `forecast_audit/evaluations` | 비공개 |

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
질문마다 기준 시각이 고정돼 있어 데이터가 계속 쌓여도 결과가 재현됩니다. GitHub Actions [`assistant-eval`](.github/workflows/assistant-eval.yml)을 수동으로 실행하고, 공급자(anthropic·openai)를 고를 수 있습니다(API 비용 발생).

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

<img src="docs/images/yearly.png" width="60%" alt="모델 성적 화면의 연도별 순위 상관 막대그래프. 2016년부터 2026년 9월까지 모든 막대가 0보다 큼">

모델 성적 화면의 연도별 예측력입니다. 0이면 제비뽑기와 같고, 클수록 순위를 잘 맞힌 것입니다.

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
| `PRIVATE_DATA_TOKEN` | Secret | krx-daily — 비공개 저장소 Contents 읽기·쓰기 토큰 |
| `KRX_API_KEY` | Secret | krx-daily (KRX Open API) — 한국거래소 Open API 인증키. 유가증권·코스닥 일별매매정보 활용신청 필요 |
| `KRX_KEY_VALID_UNTIL` | Variable | krx-daily — KRX 인증키 이용기간 마지막 날 (YYYY-MM-DD). 없거나 지나면 KRX 데이터를 새로 받지 않는다 (약관 제11조 ③). 서비스 종료일 2027-01-29로 두면 된다 |
| `PRIVATE_DATA_REPO` | Variable (선택) | krx-daily — 비공개 저장소 이름. 없으면 `<소유자>/Quant_Finance_v3_private` |

## 10. 개발 규칙

가이드 0-3의 원칙 가운데 코드에서 강제하는 것들입니다.

- **권한 먼저:** 새 공급원은 약관 검토 → 계약 등록 → 수집기 순서. 권한이 확인되지 않으면 막는다 (`ContractRegistry.require`).
- **PIT:** `available_at_utc`는 관측일을 복사해 만들지 않는다. 지금 값으로 과거를 채우지 않는다. 정정은 새 revision.
- **재배포 금지 데이터는 공개 저장소에 쓰지 않는다:** `storage/visibility.py`가 쓰기 전에 막는다.
- **비밀 값:** 인증키는 환경변수로만 받고 로그·오류·저장 기록에 남기지 않는다 (`collectors/base_client.py`).
- **실패는 드러낸다:** 마지막 값을 최신처럼 쓰지 않는다. 페이지가 모자라거나 파일이 잘렸으면 저장하지 않고 오류로 남긴다.
- **테스트:** 새 규칙에는 테스트를 붙인다. 네트워크 없이 가짜 전송으로 돌린다.

## 11. 다음 단계

1. **KRX Open API 학습용 주가:** 2010-01-04부터 채웠다. 일별 시세는 Parquet로 저장한다 (JSON Lines보다 16.6배 작음, 16년치 약 0.8GB).
   **수정주가:** 거래소 기준가(종가 − 전일대비)로 날마다 조정 계수를 만든다 (가이드 8-1 구현 노트). 과거분은 `krx-daily` `derive`로 원본에서 다시 만든다.
   **KRX 공개 시각:** 지금은 보수적 규칙(다음 세션 13:00)이라 08:30 판단이 이틀 전 종가까지만 본다. `pubcheck` 관측이 쌓이면 근거와 함께 앞당긴다.
   **예약 실행 지연:** GitHub 예약 실행이 5~8시간 늦게 돈다. 실전 08:30 판단에 쓰기 전에 정시 실행 수단을 정한다.
2. **Sprint 2 (진행 중, 가이드 7장):**
   - 2-1 ✅: 백테스트용 가용 시각, 수정주가 계수, 학습용 시세 패널([`feature_store/price_panel.py`](feature_store/price_panel.py))
   - 2-2 ✅: 예측 타깃 v1([`evaluation/targets.py`](evaluation/targets.py), 08:30 신호 → 당일 KRX 시가 진입 → h세션 뒤 시가 청산), 체결 가능성(거래정지·상·하한가, [`evaluation/kr_market_rules.py`](evaluation/kr_market_rules.py) — 계산 방식은 `rulecheck`로 실제 시세 검증), 예측 기록·정산·회고([`evaluation/forecast_audit.py`](evaluation/forecast_audit.py))
   - 2-3 ✅: 시점 기준 시세 피처([`feature_store/price_features.py`](feature_store/price_features.py)), Purged Walk-forward와 Vault 차단([`evaluation/walkforward.py`](evaluation/walkforward.py)), 기준선과 Model A(가격·거래량, [`engines/prediction_engine.py`](engines/prediction_engine.py)), 지표와 실험 기록. 실행: 워크플로 `research`
   - **첫 실험 (`RET_5D`, 2016~2024-10, 비용 전):** Model A(GBM)의 판단일별 Rank IC 평균 0.087(Newey-West t 26), 9년 모두 양수. 단순 기준선(반전 0.020, Ridge 0.049)보다 높다. 방향 적중률은 항상 상승을 찍는 기준보다 낫지 않다. 해석의 한계는 가이드 7-5 구현 노트.
   - 2-4 (이번): 비용 모델 `costs_v1`([`evaluation/costs.py`](evaluation/costs.py), 날짜별 매도 세금·수수료·호가단위 슬리피지·거래대금 용량, 시나리오 3개), Long-only 상위 10% 평가([`evaluation/portfolio_eval.py`](evaluation/portfolio_eval.py)), 거래대금·시장·국면별 IC 분해
   - **비용 반영 결과:** 매주 교체는 비용 후 기준보다 낮다(회전율 72%). 월 1회 교체 + 교체 완충은 base·conservative 시나리오에서 기준보다 높다(GBM +8.2%·+4.0%, Ridge +13.3%·+9.9%, 연율). 시행 19개에 대한 보정 검정([`evaluation/statistical_tests.py`](evaluation/statistical_tests.py)) 결과를 보고 Vault 후보를 사전 등록한다.
   - 2-5 (이번): 과거 재무 채우기 2015~([`collectors/opendart_history.py`](collectors/opendart_history.py), 마지막 재무 변경일 기준 가용 시각), PIT 재무 피처 `fund_v1`([`feature_store/fundamental_features.py`](feature_store/fundamental_features.py))
   - 다음: 재무 피처를 더한 Model A 실험, 국내 거시 피처, Vault 사전 등록과 1회 평가
   - 남은 Sprint 1 항목: 현금배당·권리일정 공급원(총수익률용), 첫 PIT Feature Snapshot
3. **사업부문 분류 규칙 v0.2:** 3분기 보고서(11/10~16)가 쌓인 뒤 미분류 레이블 반영.
4. **Model B/C:** 미국 시장·거시 데이터 공급원 확보 뒤 Model A와 같은 표본에서 비교 (가이드 7-2).
