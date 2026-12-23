"""금융위원회 주식시세정보 수집기와 비공개 저장. 응답 형식은 공개 명세(기술문서)를 본떴고 값은 꾸민 숫자다."""
import json
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlparse

import pytest

from collectors.base_client import CallBudget, IncompletePagination, TokenBucket
from collectors.fsc_krx import (SERIES_PRICE, FscClient, FscError, available_at, parse_page, price_records,
                                provider_available_at)
from core.data_contracts import PermissionDenied, Purpose
from core.pit_schema import PITStore
from core.source_registry import FSC_KRX_STOCK_PRICE, default_registry
from orchestration.krx_daily import KrxRun, check, last_published, probe, published_sessions, sessions_between
from storage.pit_store import PITFileStore, by_period_day
from storage.visibility import PRIVATE_MARKER

UTC = timezone.utc
KEY = "fsc+KEY/abc="
SAMSUNG, HYNIX, ECOPRO = "KR7005930003", "KR7000660001", "KR7086520004"
NOW = datetime(2026, 11, 10, 5, 23, tzinfo=UTC)          # 11/10(화) 14:23 KST — 11/9(월) 자료가 나온 뒤


def row(isin, code, name, close, day="20261109", market="KOSPI", **kw):
    r = {"basDt": day, "srtnCd": code, "isinCd": isin, "itmsNm": name, "mrktCtg": market, "clpr": str(close),
         "vs": "100", "fltRt": ".5", "mkp": str(close - 100), "hipr": str(close + 200), "lopr": str(close - 300),
         "trqu": "1234567", "trPrc": "98765432100", "lstgStCnt": "5919637922", "mrktTotAmt": str(close * 5919637922)}
    r.update(kw)
    return r


def kosdaq_row(day="20261109"):
    """코스닥 종목 하나. 하루치에는 코스피와 코스닥이 다 있어야 저장된다."""
    return row(ECOPRO, "086520", "에코프로", 90000, day=day, market="KOSDAQ")


def body(rows, total=None, page_no=1, code="00"):
    return json.dumps({"response": {"header": {"resultCode": code, "resultMsg": "NORMAL SERVICE."},
                                    "body": {"numOfRows": len(rows), "pageNo": page_no,
                                             "totalCount": len(rows) if total is None else total,
                                             "items": {"item": rows}}}}, ensure_ascii=False).encode()


class Fake:
    """기준일별 행을 돌려주는 가짜 게이트웨이. 인증·활용신청 문제는 실제처럼 HTTP 상태로 알린다."""

    def __init__(self):
        self.days = {"20261109": [row(SAMSUNG, "005930", "삼성전자", 71000), row(HYNIX, "000660", "SK하이닉스", 210000),
                                  kosdaq_row()],
                     "20261106": [row(SAMSUNG, "005930", "삼성전자", 70000, day="20261106"), kosdaq_row("20261106")]}
        self.status, self.calls = 200, []

    def __call__(self, url, params, timeout):
        self.calls.append((urlparse(url).path, dict(params)))
        if self.status != 200:
            return self.status, {}, b"Forbidden"
        rows = self.days.get(params["basDt"], [])
        size, page = int(params["numOfRows"]), int(params["pageNo"])
        return 200, {}, body(rows[(page - 1) * size: page * size], total=len(rows), page_no=page)


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def client(fake, clock, max_calls=50):
    return FscClient(KEY, budget=CallBudget(max_calls), rate=TokenBucket(1e9), transport=fake, sleep=lambda s: None,
                     now=clock, max_retries=0)


@pytest.fixture
def private_dir(tmp_path):
    (tmp_path / PRIVATE_MARKER).write_text("private\n")
    return tmp_path


# ---------- 계약과 시간 규칙 ----------

def test_contract_is_internal_only():
    reg = default_registry()
    cid = FSC_KRX_STOCK_PRICE.contract_id
    assert reg.is_allowed(cid, Purpose.STORAGE)
    for p in (Purpose.ML_TRAINING, Purpose.DERIVED_USE):  # KRX Open API 종료로 학습 허용 (2026-12-17 사용자 판단)
        assert reg.is_allowed(cid, p)
    for p in (Purpose.RAW_REDISTRIBUTION, Purpose.PUBLIC_DISPLAY, Purpose.LLM_INPUT):
        assert not reg.is_allowed(cid, p)                  # 공개·재배포·외부 모델 입력은 계속 막는다


def test_availability_follows_provider_delay_even_for_backfill():
    """금요일(11/6) 종가는 월요일 13:00 KST에 온다 → 화요일 08:30 KST부터 쓸 수 있다. 몇 년 뒤에 받아도 같은 규칙."""
    fri = date(2026, 11, 6)
    assert provider_available_at(fri) == datetime(2026, 11, 9, 4, 0, tzinfo=UTC)
    assert available_at(fri, datetime(2026, 11, 9, 5, 0, tzinfo=UTC)) == datetime(2026, 11, 9, 23, 30, tzinfo=UTC)
    late = datetime(2026, 11, 20, 5, 0, tzinfo=UTC)        # 늦게 받으면 받은 뒤 첫 컷오프
    assert available_at(fri, late) > datetime(2026, 11, 20, 5, 0, tzinfo=UTC)
    # 지금 기준으로 공급자가 이미 준 마지막 기준일
    assert last_published(NOW) == date(2026, 11, 9)
    assert last_published(datetime(2026, 11, 10, 3, 0, tzinfo=UTC)) == date(2026, 11, 6)      # 13시 전
    assert last_published(datetime(2026, 11, 8, 6, 0, tzinfo=UTC)) == date(2026, 11, 5)       # 일요일
    assert published_sessions(NOW, 2) == [date(2026, 11, 6), date(2026, 11, 9)]
    assert sessions_between(date(2026, 11, 6), date(2026, 11, 10)) == [date(2026, 11, 6), date(2026, 11, 9), date(2026, 11, 10)]


# ---------- 응답 해석 ----------

def test_parse_page_and_gateway_errors():
    rows, total, page = parse_page(body([row(SAMSUNG, "005930", "삼성전자", 71000)], total=2500, page_no=3))
    assert (len(rows), total, page) == (1, 2500, 3)
    assert parse_page(json.dumps({"response": {"header": {"resultCode": "00"}, "body": {"totalCount": 0, "items": ""}}}).encode()) == ([], 0, 1)
    with pytest.raises(FscError):
        parse_page(body([], code="99"))
    with pytest.raises(FscError):
        parse_page(b"<html>error</html>")
    fake, clock = Fake(), Clock(NOW)
    fake.status = 403
    with pytest.raises(FscError) as e:
        client(fake, clock).prices(date(2026, 11, 9))
    assert e.value.not_applied and e.value.auth and "활용신청" in str(e.value)
    fake.status = 401
    with pytest.raises(FscError) as e:
        client(fake, clock).prices(date(2026, 11, 9))
    assert e.value.auth and not e.value.not_applied and KEY not in str(e.value)


def test_pagination_is_complete_or_fails():
    fake, clock = Fake(), Clock(NOW)
    fake.days["20261109"] = [row(f"KR7{i:06d}000", f"{i:06d}", f"종목{i}", 1000 + i) for i in range(1, 8)]
    pages = client(fake, clock).prices(date(2026, 11, 9), page_rows=3)
    assert [len(p.rows) for p in pages] == [3, 3, 1] and fake.calls[0][1]["serviceKey"] == KEY
    real = fake.__call__

    def short(url, params, timeout):                      # 둘째 페이지가 비어 온다
        return (200, {}, body([], total=7, page_no=2)) if params["pageNo"] == "2" else real(url, params, timeout)
    with pytest.raises(IncompletePagination):
        FscClient(KEY, budget=CallBudget(9), rate=TokenBucket(1e9), transport=short, sleep=lambda s: None).prices(
            date(2026, 11, 9), page_rows=3)


def test_price_records_values_revisions_and_bad_rows():
    store = PITStore(default_registry())
    day, t = date(2026, 11, 9), NOW
    rows = [row(SAMSUNG, "005930", "삼성전자", 71000), row(HYNIX, "000660", "SK하이닉스", 210000),
            row(SAMSUNG, "005930", "삼성전자", 71000),                       # 같은 종목 두 번
            row("KR7000000001", "000001", "이상한행", 1, clpr="N/A"),         # 숫자가 아님
            row("KR7000000002", "000002", "다른날", 1, day="20261106")]       # 기준일이 다름
    recs, counts = price_records(rows, day, contract_id="fsc_krx_stock_price_v1", raw_sha="h", ingested_at_utc=t,
                                 latest=store.latest)
    assert (len(recs), counts["bad_rows"], counts["duplicates"]) == (2, 2, 1)
    s = recs[0]
    assert s.entity_id == SAMSUNG and json.loads(s.value) == {
        "open": 70900, "high": 71200, "low": 70700, "close": 71000, "volume": 1234567, "value": 98765432100,
        "shares": 5919637922, "mktcap": 71000 * 5919637922}
    assert json.loads(s.attributes) == {"srtnCd": "005930", "name": "삼성전자", "market": "KOSPI"}
    assert s.event_time_utc == datetime(2026, 11, 9, 6, 30, tzinfo=UTC)           # 15:30 KST 종가
    assert s.provider_available_at_utc == datetime(2026, 11, 10, 4, 0, tzinfo=UTC)
    assert s.available_at_utc == datetime(2026, 11, 10, 23, 30, tzinfo=UTC)       # 11/11 08:30 KST
    for r in recs:
        store.append(r)
    again, c2 = price_records(rows[:2], day, contract_id="fsc_krx_stock_price_v1", raw_sha="h2",
                              ingested_at_utc=t + timedelta(days=1), latest=store.latest)
    assert again == [] and c2["unchanged"] == 2
    fixed, c3 = price_records([row(SAMSUNG, "005930", "삼성전자", 71500)], day, contract_id="fsc_krx_stock_price_v1",
                              raw_sha="h3", ingested_at_utc=t + timedelta(days=2), latest=store.latest)
    assert c3["revised"] == 1 and fixed[0].supersedes_revision_id == s.revision_id


# ---------- 전체 실행 ----------

def test_run_stores_only_in_private_store_and_is_idempotent(private_dir):
    fake, clock = Fake(), Clock(NOW)
    days = [date(2026, 11, 5), date(2026, 11, 6), date(2026, 11, 9)]
    m = KrxRun(client(fake, clock), private_dir, now=clock, version="test").run(days)
    assert m.counts["added"] == 5 and m.counts["days"] == 2 and m.counts["not_yet"] == 1
    assert m.status == "partial" and "2026-11-05: 아직 자료 없음" in m.errors[0]   # 11/9 자료까지 나온 때라 밀린 날이다
    files = sorted(p.name for p in (private_dir / "pit_versions" / SERIES_PRICE).iterdir())
    assert files == ["2026-11-06.parquet", "2026-11-09.parquet"]               # 일별 시세는 Parquet
    for p in private_dir.rglob("*"):                                           # 인증키는 어디에도 남지 않는다
        if p.is_file():
            data = p.read_bytes()
            assert KEY.encode() not in data and b"fsc%2BKEY" not in data
    clock.t = NOW + timedelta(days=1)
    m2 = KrxRun(client(fake, clock), private_dir, now=clock, version="test").run(days)
    assert m2.counts.get("added", 0) == 0 and m2.counts["unchanged"] == 5
    # 과거 채우기는 이미 받은 날을 다시 부르지 않는다
    n = len(fake.calls)
    m3 = KrxRun(client(fake, clock), private_dir, now=clock, version="test").run(days, skip_existing=True)
    assert m3.counts["skipped_existing"] == 2 and len(fake.calls) == n + 1
    # as-of: 11/10 14:23 KST에 받았으므로 둘 다 11/11 08:30 KST 전에는 보이지 않는다 (받은 뒤 첫 컷오프)
    store = PITFileStore(private_dir, default_registry(), partitions={SERIES_PRICE: by_period_day},
                         parquet_series={SERIES_PRICE}).load([SERIES_PRICE])
    assert store.query_as_of(datetime(2026, 11, 10, 23, 29, tzinfo=UTC), Purpose.STORAGE).empty
    assert len(store.query_as_of(datetime(2026, 11, 10, 23, 30, tzinfo=UTC), Purpose.STORAGE)) == 5
    assert len(store.query_as_of(datetime(2026, 11, 12, tzinfo=UTC), Purpose.ML_TRAINING)) == 5   # 학습 목적으로도 나온다 (2026-12-17 허용)


def test_scheduled_collect_does_not_call_days_already_stored(private_dir, monkeypatch, capsys):
    """예약 수집(--start·--redo 없음)은 이미 받은 날을 부르지 않는다. 공급자가 느린 날 이미 받은 날을 다시 부르다
    실패해 수집 실패로 표시되던 일을 막는다. 아직 안 받은 날만 부른다."""
    from orchestration import krx_daily
    fake, clock = Fake(), Clock(NOW)
    KrxRun(client(fake, clock), private_dir, now=clock, version="test").run([date(2026, 11, 6)])
    fake.calls.clear()
    monkeypatch.setenv("DATA_GO_KR_KEY", KEY)
    monkeypatch.setattr(krx_daily, "FscClient", lambda key, budget: client(fake, clock))
    monkeypatch.setattr(krx_daily, "published_sessions", lambda now, n: [date(2026, 11, 6), date(2026, 11, 9)])
    assert krx_daily.main(["--source", "fsc", "--data-dir", str(private_dir)]) == 0
    assert [c[1]["basDt"] for c in fake.calls] == ["20261109"]
    out = capsys.readouterr().out
    assert "'skipped_existing': 1" in out and "'added': 3" in out


def test_day_still_empty_after_next_day_is_due_fails_the_run(private_dir, monkeypatch, capsys):
    """방금 나올 차례인 날이 비면 경고로 넘기고, 그 다음 날이 나올 때까지도 비어 있으면 실패로 끝낸다.
    금융위원회 자료가 끊겨도 수집이 계속 초록으로 보이던 문제."""
    from orchestration import krx_daily
    fake, clock = Fake(), Clock(NOW)
    fake.days["20261110"] = []
    del fake.days["20261109"]
    monkeypatch.setenv("DATA_GO_KR_KEY", KEY)
    monkeypatch.setattr(krx_daily, "FscClient", lambda key, budget: client(fake, clock))
    monkeypatch.setattr(krx_daily, "KrxRun", lambda src, d: KrxRun(src, d, now=clock, version="test"))
    monkeypatch.setattr(krx_daily, "published_sessions", lambda now, n: published_sessions(clock(), 2))
    args = ["--source", "fsc", "--data-dir", str(private_dir)]
    assert krx_daily.main(args) == 0                                          # 11/10 14:23: 11/9 자료가 조금 늦음
    assert "경고: 2026-11-09: 아직 자료 없음" in capsys.readouterr().out
    clock.t = NOW + timedelta(days=1)                                         # 11/11 14:23: 11/10도 나올 때가 됨
    assert krx_daily.main(args) == 1
    out = capsys.readouterr().out
    assert "오류: 2026-11-09: 아직 자료 없음" in out and "경고: 2026-11-10: 아직 자료 없음" in out
    fake.days["20261110"] = [row(SAMSUNG, "005930", "삼성전자", 71000, day="20261110"), kosdaq_row("20261110")]
    assert krx_daily.main(args) == 1 and "'added': 2" in capsys.readouterr().out     # 다른 날을 받아도 밀린 날은 실패
    fake.days["20261109"] = [row(SAMSUNG, "005930", "삼성전자", 71000), kosdaq_row()]
    assert krx_daily.main(args) == 0


def test_public_store_gets_nothing_not_even_a_call(tmp_path):
    """표식이 없는 저장소(공개 data 브랜치)를 가리키면 한 번도 호출하지 않고, 파일도 수집 기록도 남기지 않는다."""
    fake, clock = Fake(), Clock(NOW)
    m = KrxRun(client(fake, clock), tmp_path, now=clock, version="test").run([date(2026, 11, 9)])
    assert m.status == "failed" and PRIVATE_MARKER in m.errors[0]
    assert fake.calls == [] and list(tmp_path.iterdir()) == []
    # 표식 확인을 건너뛰더라도 저장소가 직접 막는다
    run = KrxRun(client(fake, clock), tmp_path, now=clock, version="test")
    with pytest.raises(PermissionDenied, match="공개 저장소"):
        run.collect_day(date(2026, 11, 9), m)
    assert not (tmp_path / "raw").exists() and not (tmp_path / "pit_versions").exists()


def test_not_applied_stops_run_and_check_probe_print_no_prices(private_dir):
    fake, clock = Fake(), Clock(NOW)
    fake.status = 403
    m = KrxRun(client(fake, clock), private_dir, now=clock, version="test").run([date(2026, 11, 6), date(2026, 11, 9)])
    assert m.status == "failed" and len(fake.calls) == 1 and "활용신청" in m.errors[0]
    fake.status = 200
    text = check(client(fake, clock), date(2026, 11, 9)) + "\n" + "\n".join(probe(client(fake, clock), date(2026, 11, 9)))
    assert "3건" in text and "KOSPI" in text and "clpr" in text
    for secret in ("71000", "210000", "90000", "98765432100", "5919637922", KEY):          # 시세 값·인증키는 로그에 없다
        assert secret not in text


def test_redo_rewrites_named_days_only_in_private_store(private_dir, tmp_path_factory):
    """잘못된 규칙으로 저장된 날을 지우고 다시 받는다. 다른 날은 건드리지 않고, 이유를 수집 기록에 남긴다."""
    fake, clock = Fake(), Clock(NOW)
    run = KrxRun(client(fake, clock), private_dir, now=clock, version="test")
    run.run([date(2026, 11, 6), date(2026, 11, 9)])
    f06 = private_dir / "pit_versions" / SERIES_PRICE / "2026-11-06.parquet"
    f09 = private_dir / "pit_versions" / SERIES_PRICE / "2026-11-09.parquet"
    before09 = f09.read_bytes()
    clock.t = NOW + timedelta(days=1)
    m = KrxRun(client(fake, clock), private_dir, now=clock, version="test").redo([date(2026, 11, 6)], "캘린더 수정")
    assert m.counts["added"] == 2 and m.target["removed_days"] == ["2026-11-06"] and "캘린더 수정" in m.warnings[0]
    assert f09.read_bytes() == before09                                       # 다른 날은 그대로
    from storage.pit_store import read_parquet
    recs = read_parquet(f06)
    assert len(recs) == 2 and recs[0].ingested_at_utc.isoformat().startswith("2026-11-11")
    saved = json.loads(next((private_dir / "manifests").rglob(f"{m.run_id}.json")).read_text())
    assert saved["target"]["redo_reason"] == "캘린더 수정"
    public = tmp_path_factory.mktemp("public")                               # 공개 저장소에는 아무것도 쓰지 않는다
    m2 = KrxRun(client(fake, clock), public, now=clock, version="test").redo([date(2026, 11, 6)], "x")
    assert m2.status == "failed" and list(public.iterdir()) == []


# ---------- 덜 나온 날 ----------

def listing(day, kospi, kosdaq, konex=0):
    """시장마다 이만큼씩 종목이 있는 하루치 응답."""
    markets = ["KOSPI"] * kospi + ["KOSDAQ"] * kosdaq + ["KONEX"] * konex
    return [row(f"KR7{i:06d}000", f"{i:06d}", f"종목{i}", 71000, day=day, market=mk) for i, mk in enumerate(markets, 1)]


def krx_run(fake, clock, data_dir):
    return KrxRun(client(fake, clock), data_dir, now=clock, version="test")


def cli(monkeypatch, fake, clock, data_dir):
    """가짜 게이트웨이와 시계로 main()을 돌리는 함수. 예약 수집은 최근 두 기준일을 본다."""
    from orchestration import krx_daily
    monkeypatch.setenv("DATA_GO_KR_KEY", KEY)
    monkeypatch.setattr(krx_daily, "FscClient", lambda key, budget: client(fake, clock))
    monkeypatch.setattr(krx_daily, "KrxRun", lambda src, d: KrxRun(src, d, now=clock, version="test"))
    monkeypatch.setattr(krx_daily, "published_sessions", lambda now, n: published_sessions(clock(), 2))
    return lambda *args: krx_daily.main(["--source", "fsc", "--data-dir", str(data_dir), *args])


def stored_days(data_dir):
    return sorted(p.stem for p in (data_dir / "pit_versions" / SERIES_PRICE).iterdir())


@pytest.mark.parametrize("kospi, kosdaq, absent", [(30, 0, "KOSDAQ"), (0, 60, "KOSPI")])
def test_day_without_one_market_is_not_stored(private_dir, kospi, kosdaq, absent):
    """금융위 응답은 페이지가 시장 단위가 아니라서 한 시장이 통째로 빠져도 총계와 맞는다. 저장하면 다음 실행이 그날을 이미
    받은 날로 건너뛰어 나머지 시장이 영영 빠진다. 견줄 날이 없는 첫날에도 막는다."""
    fake, clock, day = Fake(), Clock(NOW), date(2026, 11, 9)
    fake.days["20261109"] = listing("20261109", kospi, kosdaq)
    m = krx_run(fake, clock, private_dir).run([day], skip_existing=True)
    assert m.status == "ok" and m.counts == {"not_yet": 1} and f"{day}: {absent} 종목이 없어 저장하지 않음" in m.warnings[0]
    assert not (private_dir / "pit_versions").exists() and not (private_dir / "raw").exists()
    fake.days["20261109"] = listing("20261109", 30, 60)
    m2 = krx_run(fake, clock, private_dir).run([day], skip_existing=True)
    assert m2.counts["added"] == 90 and "skipped_existing" not in m2.counts


def test_day_with_far_fewer_stocks_is_not_stored(private_dir):
    """두 시장이 다 있어도 종목 수가 그 앞 저장일의 90%에 못 미치면 저장하지 않는다. 딱 90%부터는 받는다."""
    fake, clock, days = Fake(), Clock(NOW), [date(2026, 11, 6), date(2026, 11, 9)]
    fake.days = {"20261106": listing("20261106", 30, 60, 10), "20261109": listing("20261109", 30, 49, 10)}
    m = krx_run(fake, clock, private_dir).run(days, skip_existing=True)
    assert m.counts["added"] == 100 and m.counts["not_yet"] == 1 and stored_days(private_dir) == ["2026-11-06"]
    assert "2026-11-09: 종목 89개로" in m.warnings[0] and "2026-11-06(100개)" in m.warnings[0]
    fake.days["20261109"] = listing("20261109", 30, 60)                       # 코넥스만 빠짐
    m2 = krx_run(fake, clock, private_dir).run(days, skip_existing=True)
    assert m2.counts["added"] == 90 and stored_days(private_dir) == ["2026-11-06", "2026-11-09"]


def test_incomplete_day_warns_first_then_fails_the_run(private_dir, monkeypatch, capsys):
    """덜 나온 날은 빈 날과 같다. 처음에는 경고로 넘기고, 그 다음 기준일이 나올 때까지도 그대로면 실패로 끝낸다.
    로그에는 건수만 남긴다."""
    fake, clock = Fake(), Clock(NOW)
    main = cli(monkeypatch, fake, clock, private_dir)
    fake.days = {"20261106": listing("20261106", 30, 60), "20261109": listing("20261109", 30, 10),
                 "20261110": listing("20261110", 30, 60)}
    assert main() == 0                                                        # 11/10 14:23: 11/9 자료가 덜 나옴
    first = capsys.readouterr().out
    assert "경고: 2026-11-09: 종목 40개로" in first
    clock.t = NOW + timedelta(days=1)                                         # 11/11 14:23: 11/10도 나올 때가 됨
    assert main() == 1
    second = capsys.readouterr().out
    assert "오류: 2026-11-09: 종목 40개로" in second and "'added': 90" in second     # 11/10은 받는다
    for secret in ("71000", "98765432100", "5919637922", KEY):
        assert secret not in first + second
    fake.days["20261109"] = listing("20261109", 30, 60)
    assert main() == 0 and stored_days(private_dir) == ["2026-11-06", "2026-11-09", "2026-11-10"]


def test_backfill_accepts_years_with_fewer_stocks(private_dir, monkeypatch, capsys):
    """과거 채우기는 가장 최근 저장일이 아니라 그날보다 앞선 저장일과 견준다. 종목이 적던 해도 그대로 받고, 그중 덜 나온
    날만 막는다."""
    fake, clock = Fake(), Clock(NOW)
    main = cli(monkeypatch, fake, clock, private_dir)
    fake.days = {"20261106": listing("20261106", 30, 70), "20200102": listing("20200102", 25, 55),
                 "20200103": listing("20200103", 25, 55), "20200106": listing("20200106", 25, 20),
                 "20200107": listing("20200107", 25, 56)}
    krx_run(fake, clock, private_dir).run([date(2026, 11, 6)])
    assert main("--start", "2020-01-02", "--end", "2020-01-07") == 1
    assert "오류: 2020-01-06: 종목 45개로 그 앞 저장일 2020-01-03(80개)" in capsys.readouterr().out
    assert stored_days(private_dir) == ["2020-01-02", "2020-01-03", "2020-01-07", "2026-11-06"]
    fake.days["20200106"] = listing("20200106", 25, 55)
    fake.calls.clear()
    assert main("--start", "2020-01-02", "--end", "2020-01-07") == 0
    assert [c[1]["basDt"] for c in fake.calls] == ["20200106"]


def test_redo_compares_with_the_day_before(private_dir):
    """다시 받기도 같은 규칙이다. 지운 날 자신이나 뒤의 날과 견주지 않고, 다시 받은 자료가 덜 나왔으면 저장하지 않고 실패로 남긴다."""
    fake, clock, d1, d2 = Fake(), Clock(NOW), date(2024, 3, 4), date(2024, 3, 5)
    fake.days = {"20240304": listing("20240304", 25, 55), "20240305": listing("20240305", 25, 55),
                 "20261106": listing("20261106", 30, 70)}
    krx_run(fake, clock, private_dir).run([d1, d2, date(2026, 11, 6)])
    clock.t = NOW + timedelta(days=1)
    m = krx_run(fake, clock, private_dir).redo([d1, d2], "캘린더 수정")
    assert m.status == "ok" and m.counts["added"] == 160
    fake.days["20240305"] = listing("20240305", 25, 20)
    clock.t = NOW + timedelta(days=2)
    m2 = krx_run(fake, clock, private_dir).redo([d2], "캘린더 수정")
    assert m2.status == "failed" and m2.counts["overdue"] == 1 and "2024-03-04(80개)" in m2.errors[0]
    assert stored_days(private_dir) == ["2024-03-04", "2026-11-06"]


def test_unreadable_rows_count_as_missing(private_dir):
    """행은 다 왔어도 코스닥 값을 하나도 읽지 못하면 코스피만 저장된다. 받은 행이 아니라 저장될 종목을 센다."""
    fake, clock = Fake(), Clock(NOW)
    fake.days["20261109"] = [dict(r, clpr="N/A") if r["mrktCtg"] == "KOSDAQ" else r for r in listing("20261109", 30, 60)]
    m = krx_run(fake, clock, private_dir).run([date(2026, 11, 9)])
    assert m.counts == {"not_yet": 1} and "KOSDAQ 종목이 없어" in m.warnings[0] and "해석 못 한 행 60개" in m.warnings[0]


def test_revisions_of_the_day_before_are_not_extra_stocks(private_dir):
    """정정본이 쌓인 날은 레코드가 종목보다 많다. 레코드 수와 견주면 멀쩡한 다음 날을 막는다."""
    fake, clock = Fake(), Clock(NOW)
    fake.days = {"20261106": listing("20261106", 30, 60), "20261109": listing("20261109", 30, 60)}
    krx_run(fake, clock, private_dir).run([date(2026, 11, 6)])
    fake.days["20261106"] = [dict(r, clpr="72000") for r in fake.days["20261106"]]
    clock.t = NOW + timedelta(hours=2)
    assert krx_run(fake, clock, private_dir).run([date(2026, 11, 6)]).counts["revised"] == 90
    assert krx_run(fake, clock, private_dir).run([date(2026, 11, 9)]).counts["added"] == 90
