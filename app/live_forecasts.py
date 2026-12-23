"""종목별 실전 예측: 비공개 저장소의 예측 기록(orchestration/live_forecast.py)에서 가장 최근 판단을 읽는다.

기록에는 시세 값이 없고 점수와 순위만 있다. 읽기 전용 토큰은 Streamlit Secrets의 FORECAST_TOKEN으로만 받는다.
"""
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

from app.public_data import download
from collectors.base_client import BaseClient, RequestFailed

FORECAST_URL = "https://api.github.com/repos/Hyeonwoo01/Quant_Finance_v3_private/contents/forecast_audit/forecasts"
MODEL_IDS = {"H1_ens_price_v1": "H1", "H2_mlp_price_v1": "H2"}
KST = ZoneInfo("Asia/Seoul")


def load(token: str, now: datetime = None, client: BaseClient = None) -> dict:
    """{"decision": 판단일, "recorded_at": 기록한 시각(KST), "ranks": 종목코드마다 모델별 순위 (1 = 가장 더 오를 것으로 봄)}.
    기록이 없거나 토큰으로 읽을 수 없으면 None. 파일은 기록한 달(UTC)로 나뉘어 있어 최근 석 달을 본다."""
    client = client or BaseClient(FORECAST_URL, max_retries=2, backoff_cap=4.0, timeout=20.0, headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github.raw+json"})
    months = pd.period_range(end=f"{now or datetime.now(KST):%Y-%m}", periods=3, freq="M")
    names = [f"{m}.jsonl" for m in months]
    try:
        files = download(names, optional=frozenset(names), client=client)      # 저장소를 고르지 않은 토큰은 404를 받는다
    except RequestFailed as e:
        if e.status in (401, 403):                                             # 틀렸거나 만료됐거나 읽기 권한이 없는 토큰
            return None
        raise
    rows = [json.loads(line) for body in files.values() for line in body.decode("utf-8").splitlines() if line]
    df = pd.DataFrame([r for r in rows if r["model_id"] in MODEL_IDS])
    if df.empty:
        return None
    df = df[df["decision_time_utc"] == df["decision_time_utc"].max()]
    ranks = df.assign(model=df["model_id"].map(MODEL_IDS)).pivot(index="ticker", columns="model", values="rank_pct")
    return {"decision": pd.Timestamp(df["decision_time_utc"].iloc[0]).tz_convert(KST).date(),
            "recorded_at": pd.Timestamp(df["created_at_utc"].iloc[0]).tz_convert(KST),
            "ranks": ranks.rank(ascending=False, method="min").astype(int).sort_values("H1")}


def stock_name(code: str, names: dict) -> str:
    """종목 이름. 우선주는 DART 회사 목록에 없어 보통주 이름으로 적는다 (005935 → 삼성전자 우선주)."""
    common = names.get(code[:5] + "0")
    return names.get(code) or (f"{common} 우선주" if common else code)
