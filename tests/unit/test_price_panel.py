"""기준가(수정주가 계수) 시리즈, 원본에서 다시 만들기, 백테스트용 가용 시각, 학습용 시세 패널, 공개 시각 관측.
값은 꾸민 숫자다."""
import json
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest

from collectors.krx_openapi import SERIES_KRX_BASE, SERIES_KRX_PRICE, base_records
from core.availability import backtest_available_at
from core.data_contracts import PermissionDenied
from feature_store.price_panel import corporate_action_days, describe, load_price_panel
from collectors.fsc_krx import SERIES_BASE as SERIES_FSC_BASE
from orchestration.krx_daily import PUBLICATION_LOG, KrxRun, PriceSource, fsc_source, krx_source, last_closed_session
from storage.pit_store import read_parquet
from tests.unit.test_fsc_krx import Fake as FakeFsc
from tests.unit.test_fsc_krx import client as fsc_client
from tests.unit.test_fsc_krx import kosdaq_row as fsc_kosdaq_row
from tests.unit.test_fsc_krx import row as fsc_row
from tests.unit.test_krx_openapi import NOW, Clock, FakeKrx, kclient, krx_row, private_dir  # noqa: F401

UTC = timezone.utc
D1, D2 = date(2026, 11, 9), date(2026, 11, 10)


def split_fake():
    """D1 종가 50,000 → D2 1:5 액면분할 (기준가 10,000), D2 종가 10,500. 다른 종목은 기업행위 없음."""
    f = FakeKrx()
    f.data[("stk_bydd_trd", "20261109")] = [krx_row("005930", "삼성전자", 50000, CMPPREVDD_PRC="500"),
                                            krx_row("000660", "SK하이닉스", 200000, CMPPREVDD_PRC="-1000")]
    f.data[("stk_bydd_trd", "20261110")] = [
        krx_row("005930", "삼성전자", 10500, day="20261110", CMPPREVDD_PRC="500", LIST_SHRS="29598189610"),
        krx_row("000660", "SK하이닉스", 202000, day="20261110", CMPPREVDD_PRC="2000")]
    f.data[("ksq_bydd_trd", "20261109")] = f.data[("ksq_bydd_trd", "20261110")] = []
    return f


KOSPI_ONLY = ("KOSPI",)       # 코스닥 자료가 없는 가짜라, 수집은 코스피만 받도록 설정한다 (KRX_MARKETS=KOSPI와 같음)


def test_base_records_are_close_minus_change():
    rows = [krx_row("005930", "삼성전자", 10500, day="20261110", CMPPREVDD_PRC="500"),
            krx_row("000660", "SK하이닉스", 100, day="20261110", CMPPREVDD_PRC="-"),       # 전일대비 없음
            krx_row("035720", "카카오", 100, day="20261110", CMPPREVDD_PRC="100")]        # 기준가 0
    recs, counts = base_records(rows, D2, contract_id="krx_openapi_stock_v1", raw_sha="x", ingested_at_utc=NOW,
                                latest=lambda k: None)
    assert [json.loads(r.value) for r in recs] == [{"base": 10000, "chg": 500}] and counts["bad_rows"] == 2
    assert recs[0].series_id == SERIES_KRX_BASE and "|base|" in recs[0].revision_id


def test_collect_also_stores_base_series(private_dir):
    clock = Clock(NOW)
    m = KrxRun(krx_source(kclient(split_fake(), clock, markets=KOSPI_ONLY)), private_dir, now=clock, version="t").run([D1, D2])
    assert m.status == "ok" and m.counts["krx_openapi_base_added"] == 4
    recs = read_parquet(private_dir / "pit_versions" / SERIES_KRX_BASE / "2026-11-10.parquet")
    assert {r.entity_id: json.loads(r.value)["base"] for r in recs} == {"KRX:005930": 10000, "KRX:000660": 200000}


def fsc_d2_fake():
    """D2를 금융위 응답으로: split_fake의 D2와 같은 값 + 우선주(ISIN 가운데 자리 ≠ 단축코드) + 코스닥·코넥스 종목."""
    f = FakeFsc()
    f.days = {"20261110": [
        fsc_row("KR7005930003", "005930", "삼성전자", 10500, day="20261110", vs="500", lstgStCnt="29598189610"),
        fsc_row("KR7000660001", "000660", "SK하이닉스", 202000, day="20261110", vs="2000"),
        fsc_row("KR7005931001", "005935", "삼성전자우", 9000, day="20261110", vs="-100"),
        fsc_kosdaq_row("20261110"),
        fsc_row("KR7199999990", "199999", "코넥스종목", 3000, day="20261110", market="KONEX", vs="0")]}
    return f


def test_panel_uses_fsc_for_days_without_krx(private_dir):
    """KRX Open API 종료 뒤: KRX 파일이 없는 날은 금융위 자료로 잇는다. 두 공급원을 넘나들어도 조정 계수가 맞고,
    코넥스는 빼고, 종목코드는 단축코드(srtnCd)다. 같은 날 두 공급원이 다 있으면 KRX를 쓴다."""
    clock = Clock(datetime(2026, 11, 15, 9, 0, tzinfo=UTC))
    KrxRun(krx_source(kclient(split_fake(), clock, markets=KOSPI_ONLY)), private_dir, now=clock, version="t").run([D1])
    m = KrxRun(fsc_source(fsc_client(fsc_d2_fake(), clock)), private_dir, now=clock, version="t").run([D2])
    assert m.status == "ok" and m.counts["fsc_krx_base_added"] == 5                     # 수집할 때 기준가도 함께
    panel = load_price_panel(private_dir, D1, D2)
    d2 = panel[panel.date == pd.Timestamp(D2)].set_index("code")
    assert sorted(d2.index) == ["000660", "005930", "005935", "086520"]                 # 코넥스 제외, 우선주 코드
    assert set(d2["market"]) == {"KOSPI", "KOSDAQ"}
    assert d2.loc["005930", "factor"] == pytest.approx(0.2)                             # 10,000 / KRX D1 종가 50,000
    assert d2.loc["005930", "ret_cc"] == pytest.approx(0.05)
    assert d2.loc["000660", "factor"] == 1.0
    # 같은 날 KRX 파일이 생기면 그쪽이 우선한다
    KrxRun(krx_source(kclient(split_fake(), clock, markets=KOSPI_ONLY)), private_dir, now=clock, version="t").run([D2])
    d2k = load_price_panel(private_dir, D2, D2).set_index("code")
    assert sorted(d2k.index) == ["000660", "005930"]


def test_fsc_derive_from_raw_rebuilds_base_for_days_collected_before(private_dir):
    """기준가 시리즈를 만들기 전에 받은 금융위 자료도 저장된 원본으로 기준가를 채운다 (호출 없음)."""
    clock = Clock(NOW)
    fake = fsc_d2_fake()
    src = fsc_source(fsc_client(fake, clock))
    KrxRun(PriceSource(**{**src.__dict__, "extra": ()}), private_dir, now=clock, version="t").run([D2])
    assert not (private_dir / "pit_versions" / SERIES_FSC_BASE).exists()
    n = len(fake.calls)
    m = KrxRun(src, private_dir, now=Clock(NOW + timedelta(days=5)), version="t").derive_from_raw()
    assert m.status == "ok" and m.counts["fsc_krx_base_added"] == 5 and len(fake.calls) == n
    recs = {r.entity_id: json.loads(r.value) for r in read_parquet(private_dir / "pit_versions" / SERIES_FSC_BASE / "2026-11-10.parquet")}
    assert recs["KR7005930003"] == {"base": 10000, "chg": 500} and recs["KR7005931001"]["base"] == 9100
    assert all(r.ingested_at_utc == NOW for r in read_parquet(private_dir / "pit_versions" / SERIES_FSC_BASE / "2026-11-10.parquet"))


def test_panel_refuses_records_under_another_contract(private_dir):
    """시리즈마다 정해진 계약의 레코드만 읽는다 (다른 계약의 자료가 섞여 들어오면 멈춘다)."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    clock = Clock(NOW)
    KrxRun(fsc_source(fsc_client(fsc_d2_fake(), clock)), private_dir, now=clock, version="t").run([D2])
    f = private_dir / "pit_versions" / "krx_daily_price" / "2026-11-10.parquet"
    t = pq.read_table(f)
    i = t.schema.get_field_index("license_contract_id")
    pq.write_table(t.set_column(i, "license_contract_id", pa.array(["krx_openapi_stock_v1"] * len(t))), f)
    with pytest.raises(PermissionDenied, match="예상하지 못한 계약"):
        load_price_panel(private_dir, D2, D2)


def test_derive_from_raw_rebuilds_base_for_old_days(private_dir):
    clock = Clock(NOW)
    old = krx_source(kclient(split_fake(), clock, markets=KOSPI_ONLY))
    no_extra = PriceSource(**{**old.__dict__, "extra": ()})               # 기준가를 저장하지 않던 시절의 수집
    KrxRun(no_extra, private_dir, now=clock, version="t").run([D1, D2])
    assert not (private_dir / "pit_versions" / SERIES_KRX_BASE).exists()
    later = Clock(NOW + timedelta(days=5))
    m = KrxRun(old, private_dir, now=later, version="t").derive_from_raw()
    assert m.status == "ok" and m.counts["krx_openapi_base_added"] == 4 and m.counts["days"] == 2
    rec = read_parquet(private_dir / "pit_versions" / SERIES_KRX_BASE / "2026-11-10.parquet")[0]
    assert rec.ingested_at_utc == NOW                                     # 원본을 실제로 받은 시각
    m2 = KrxRun(old, private_dir, now=later, version="t").derive_from_raw()
    assert m2.counts.get("krx_openapi_base_added", 0) == 0                # 다시 돌려도 그대로


def test_backtest_available_at_only_for_original_market_data(private_dir):
    clock = Clock(datetime(2026, 11, 15, 9, 0, tzinfo=UTC))              # 과거 채우기처럼 늦게 받음
    KrxRun(krx_source(kclient(split_fake(), clock, markets=KOSPI_ONLY)), private_dir, now=clock, version="t").run([D1])
    rec = read_parquet(private_dir / "pit_versions" / SERIES_KRX_PRICE / "2026-11-09.parquet")[0]
    assert rec.available_at_utc == datetime(2026, 11, 15, 23, 30, tzinfo=UTC)       # 받은 뒤 첫 08:30 (월요일)
    assert backtest_available_at(rec) == datetime(2026, 11, 10, 23, 30, tzinfo=UTC) # 다음 세션 13:00 뒤 첫 08:30
    assert backtest_available_at(replace(rec, supersedes_revision_id="old")) == rec.available_at_utc   # 정정본
    assert backtest_available_at(replace(rec, series_id="dart_fs")) == rec.available_at_utc            # 정정되는 값


def test_panel_adjusts_for_split_and_respects_as_of(private_dir):
    clock = Clock(datetime(2026, 11, 15, 9, 0, tzinfo=UTC))
    KrxRun(krx_source(kclient(split_fake(), clock, markets=KOSPI_ONLY)), private_dir, now=clock, version="t").run([D1, D2])
    panel = load_price_panel(private_dir, D1, D2)      # 이용기간 기록과 무관하게 이미 받은 자료를 쓴다 (2026-12-17 판단)
    s = panel[panel.code == "005930"].set_index("date")
    assert s.loc[pd.Timestamp(D2), "factor"] == pytest.approx(0.2)          # 10,000 / 50,000
    assert s.loc[pd.Timestamp(D2), "ret_cc"] == pytest.approx(0.05)         # 분할을 뺀 실제 상승
    assert pd.isna(s.loc[pd.Timestamp(D1), "factor"])                       # 그 전날 자료 없음
    h = panel[panel.code == "000660"].set_index("date")
    assert h.loc[pd.Timestamp(D2), "factor"] == 1.0
    assert corporate_action_days(panel).to_dict("records") == [{"date": pd.Timestamp(D2), "code": "005930", "factor": 0.2}]
    d = describe(panel)
    assert d["rows"] == 4 and d["action_days"] == 1 and "50000" not in json.dumps(d)
    # as_of: D1 값은 D1 다음 세션 13:00 뒤 첫 08:30(11/10 23:30 UTC)부터, D2 값은 11/11 23:30 UTC부터
    early = load_price_panel(private_dir, D1, D2, as_of_utc=datetime(2026, 11, 11, 0, tzinfo=UTC))
    assert sorted(early["date"].dt.date.unique()) == [D1]
    # 첫날의 계수: 시작일 전 파일의 종가를 쓴다
    later = load_price_panel(private_dir, D2, D2)
    assert later.set_index("code").loc["005930", "factor"] == pytest.approx(0.2) and len(later) == 2


def test_publication_report_does_not_count_failed_calls_as_missing():
    """호출이 실패한 관측(예: 403)은 자료가 없다는 증거가 아니다. 없음으로 세면 '이만큼 지나도 없었다'가 부풀려진다."""
    import json as _json
    from orchestration.krx_daily import publication_report
    obs = (("2026-12-11T23:00:00+00:00", {"KOSPI": 0, "KOSDAQ": 0}, False),                 # 다음 날 08:00 KST, 없음
           ("2026-12-12T06:10:00+00:00", {"KOSPI": "실패(403)", "KOSDAQ": "실패(403)"}, False),  # +23.7시간, 호출 실패
           ("2026-12-12T07:00:00+00:00", {"KOSPI": 936, "KOSDAQ": "실패(403)"}, False))       # 한 시장만 실패
    r = publication_report([_json.dumps({"bas_dd": "2026-12-11", "checked_at_utc": t, "rows": rows, "available": a})
                            for t, rows, a in obs])
    day = r["by_day"]["2026-12-11"]
    assert day["checks"] == 3 and day["failed"] == 2 and r["failed"] == 2
    assert abs(day["last_missing_h"] - 16.5) < 0.01 and day["first_seen_h"] is None


def test_observe_publication_logs_without_storing(private_dir):
    clock = Clock(datetime(2026, 11, 10, 9, 5, tzinfo=UTC))              # 18:05 KST
    assert last_closed_session(clock()) == D2
    assert last_closed_session(datetime(2026, 11, 10, 5, 0, tzinfo=UTC)) == D1   # 14:00 KST: 오늘 장 아직
    rec = KrxRun(krx_source(kclient(split_fake(), clock)), private_dir, now=clock, version="t").observe_publication(D2)
    assert rec["rows"] == {"KOSPI": 2, "KOSDAQ": 0} and rec["available"] is False   # 코스닥이 비어 있으면 아직 아님
    line = json.loads((private_dir / PUBLICATION_LOG).read_text().splitlines()[0])
    assert line["bas_dd"] == "2026-11-10" and line["checked_at_kst"].startswith("2026-11-10T18:05")
    assert not (private_dir / "pit_versions").exists()


def test_publication_report_bounds():
    import json as _json
    from orchestration.krx_daily import publication_report
    lines = [_json.dumps({"bas_dd": "2026-11-16", "checked_at_utc": t, "available": a}) for t, a in (
        ("2026-11-16T09:17:00+00:00", False),     # 18:17 KST = 장 마감 +2.78시간, 없음
        ("2026-11-16T12:47:00+00:00", True),      # 21:47 KST = +6.28시간, 있음
        ("2026-11-16T21:13:00+00:00", True))] + [
        _json.dumps({"bas_dd": "2026-11-17", "checked_at_utc": "2026-11-17T21:13:00+00:00", "available": True})]
    r = publication_report(lines)
    assert r["days"] == 2 and r["days_seen"] == 2 and r["contradictions"] == 0
    assert abs(r["by_day"]["2026-11-16"]["last_missing_h"] - 2.783) < 0.01
    assert abs(r["first_seen_h_min"] - 6.283) < 0.01 and abs(r["first_seen_h_max"] - 14.717) < 0.01
