"""실전 예측의 지문: 표준 명령과 같은 값인지, 무엇을 예측했는지 드러나지 않는지, 고친 기록을 알아채는지. 가짜 GitHub."""
import base64
import hashlib
import json
import random
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from evaluation.forecast_audit import ForecastLedger, ForecastRecord
from orchestration import live_fingerprint as P
from storage.visibility import PRIVATE_MARKER

UTC = timezone.utc
H1, H2, H3 = "H1_ens_price_v1", "H2_mlp_price_v1", "H3_chg_ridge_v1"
NIGHT = datetime(2020, 11, 30, 16, tzinfo=UTC)                        # 12-01 01:00 KST
OPEN = datetime(2020, 12, 1, 0, tzinfo=UTC)                           # 12-01 09:00 KST
CODES = ("005930", "000660", "035720", "0001A0")


class GitHub:
    """contents API 흉내. 버전(sha)이 지금 파일과 다르면 409, 있는 파일을 버전 없이 쓰면 422."""

    def __init__(self):
        self.text, self.calls, self.meanwhile, self.broken = None, [], [], 0

    @property
    def sha(self):
        return self.text and hashlib.sha1(self.text.encode()).hexdigest()

    def send(self, method, url, headers, body=None):
        self.calls.append((method, url, headers))
        if self.broken:
            self.broken -= 1
            raise TimeoutError("응답 없음")
        if method == "GET":
            if self.text is None:
                return 404, b"{}"
            return 200, json.dumps({"content": base64.encodebytes(self.text.encode()).decode(), "sha": self.sha}).encode()
        if self.meanwhile:                                            # 읽은 뒤에 다른 실행이 먼저 썼다
            self.text = (self.text or "") + self.meanwhile.pop(0)
        b = json.loads(body)
        assert b["branch"] == "data" and b["message"].startswith("실전 예측 지문 ")
        if self.text is not None and "sha" not in b:
            return 422, b"{}"
        if b.get("sha") != self.sha:
            return 409, b"{}"
        self.text = base64.b64decode(b["content"]).decode()
        return 200, b"{}"

    def rows(self):
        return P.rows_of(self.text or "")


@pytest.fixture
def store(tmp_path):
    (tmp_path / PRIVATE_MARKER).write_text("private\n")
    record(tmp_path, H1, H2)
    return tmp_path


def record(root, *models, day="2020-12-01"):
    cut = datetime.fromisoformat(f"{day}T08:30+09:00").astimezone(UTC)
    recs = [ForecastRecord(forecast_id=f"{day}:{m}:{c}", created_at_utc=cut - timedelta(hours=7), decision_time_utc=cut,
                           data_cutoff_utc=cut, ticker=c, model_id=m, target_definition_id="RET_21D", holding_period_sessions=21,
                           score=0.0123 + i / 7, rank_pct=(i + 1) / len(CODES)) for m in models for i, c in enumerate(CODES)]
    random.Random(1).shuffle(recs)
    ForecastLedger(root).record_many(recs)


def go(store, hub, now=NIGHT, **kw):
    return P.publish(store, P.PublicFile("o/r", "tok", hub.send), "https://run", clock=lambda: now, sleep=lambda s: None,
                     log=lambda s: None, **kw)


def test_fingerprint_is_what_standard_tools_give(store):
    """이 저장소의 코드를 믿지 않아도 확인할 수 있어야 한다. 설명글에 적은 명령을 그대로 돌린다."""
    command = next(x.strip() for x in P.__doc__.splitlines() if x.strip().startswith("grep"))
    for m in (H1, H2):
        out = subprocess.run(["bash", "-c", command.replace("2027-01-04", "2020-12-01").replace(H1, m)], cwd=store,
                             capture_output=True, text=True, check=True).stdout
        assert out.split()[0] == P.fingerprints(store)["2020-12-01", m]["sha256"]
    assert len({f["sha256"] for f in P.fingerprints(store).values()}) == 2


def test_published_rows_do_not_tell_what_was_predicted(store):
    hub = GitHub()
    go(store, hub)
    for r in hub.rows():
        assert set(r) == {"decision", "model_id", "records", "sha256", "recorded_at_utc", "published_at_utc", "market_open_utc",
                          "before_open", "run"}
        assert (r["decision"], r["records"], r["before_open"], r["run"]) == ("2020-12-01", 4, True, "https://run")
        assert (r["recorded_at_utc"], r["market_open_utc"]) == ("2020-11-30T16:30:00+00:00", "2020-12-01T00:00:00+00:00")
    assert [r["model_id"] for r in hub.rows()] == [H1, H2] and not any(c in hub.text for c in (*CODES, "0.0123"))
    assert all("Bearer tok" == h["Authorization"] for _, _, h in hub.calls)


def test_each_decision_is_published_once_and_never_rewritten(store):
    hub = GitHub()
    assert len(go(store, hub)) == 2
    first, writes = hub.text, sum(m == "PUT" for m, *_ in hub.calls)
    assert go(store, hub) == [] and sum(m == "PUT" for m, *_ in hub.calls) == writes
    record(store, H3)                                                 # H3는 같은 판단을 나중에 따로 기록한다
    record(store, H1, day="2021-01-04")
    assert [(r["decision"], r["model_id"]) for r in go(store, hub)] == [("2020-12-01", H3), ("2021-01-04", H1)]
    assert hub.text.startswith(first) and len(hub.rows()) == 4


def test_dry_run_shows_the_rows_without_writing(store):
    hub = GitHub()
    rows = go(store, hub, dry_run=True)
    assert hub.text is None and all(m == "GET" for m, *_ in hub.calls)
    assert rows == go(store, hub) == hub.rows()


def test_fingerprint_published_after_the_open_says_so(store):
    for now, before in ((OPEN - timedelta(seconds=1), True), (OPEN, False)):
        hub = GitHub()
        assert {r["before_open"] for r in go(store, hub, now)} == {before}


@pytest.mark.parametrize("edit", [lambda s: s.replace('"score": 0.0123', '"score": 0.0124'), lambda s: s.split("\n", 1)[1],
                                  lambda s: "\n".join(x for x in s.splitlines() if H2 not in x) + "\n"])
def test_edited_or_deleted_records_are_noticed(store, edit):
    hub = GitHub()
    go(store, hub)
    file, before = P.PublicFile("o/r", "", hub.send), hub.text
    assert P.verify(store, file, log=lambda s: None)
    p = store / "forecast_audit" / "forecasts" / "2020-11.jsonl"
    assert edit(p.read_text()) != p.read_text()
    p.write_text(edit(p.read_text()))
    record(store, H3)
    with pytest.raises(ValueError, match="기록이 다름"):
        go(store, hub)
    assert not P.verify(store, file, log=lambda s: None) and hub.text == before


def row(store, day, model):
    """다른 실행이 먼저 올린 지문 한 줄."""
    return json.dumps({"decision": day, "model_id": model, **P.fingerprints(store)[day, model]}) + "\n"


def test_other_commits_and_lost_connections_are_retried(store):
    hub = GitHub()
    hub.meanwhile, hub.broken = [row(store, "2020-12-01", H1)], 1     # 처음에는 연결이 끊기고, 다음에는 다른 실행이 파일을 먼저 만들었다
    assert [r["model_id"] for r in go(store, hub)] == [H2]
    record(store, H3)
    record(store, H1, day="2021-01-04")
    hub.meanwhile = [row(store, "2021-01-04", H1)]                    # 있던 파일에 다른 실행이 먼저 덧붙였다
    assert [r["model_id"] for r in go(store, hub)] == [H3]
    assert [(r["decision"], r["model_id"]) for r in hub.rows()] == [("2020-12-01", H1), ("2020-12-01", H2), ("2021-01-04", H1),
                                                                     ("2020-12-01", H3)]
    record(store, H2, day="2021-01-04")
    hub.broken = P.TRIES
    with pytest.raises(RuntimeError, match="TimeoutError"):
        go(store, hub)


@pytest.mark.parametrize("status, tries", [(401, 1), (403, 1), (502, P.TRIES)])
def test_refused_requests_fail_loudly(store, status, tries):
    """권한 오류는 바로, GitHub의 일시 오류는 몇 번 더 해 본 뒤 실패한다."""
    for ok in ([], [(404, b"{}")]):                                   # 읽기가 거절됨, 읽기는 됐는데 쓰기가 거절됨
        calls = []

        def send(method, *a):
            calls.append(method)
            return ok[0] if ok and method == "GET" else (status, b"{}")
        with pytest.raises(RuntimeError, match=f"HTTP {status}"):
            P.publish(store, P.PublicFile("o/r", "tok", send), sleep=lambda s: None, log=lambda s: None)
        assert calls == (["GET", "PUT"] if ok else ["GET"]) * tries


def test_command_line(store, monkeypatch):
    hub = GitHub()
    monkeypatch.setattr(P.PublicFile.__init__, "__defaults__", (P.REPO, "", hub.send))
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setenv("GITHUB_RUN_ID", "7")
    monkeypatch.setenv("GH_TOKEN", "tok")
    assert P.main(["--data-dir", str(store), "--dry-run"]) == 0 and hub.text is None
    assert P.main(["--data-dir", str(store)]) == 0 and [r["run"] for r in hub.rows()] == ["https://github.com/o/r/actions/runs/7"] * 2
    assert P.main(["--data-dir", str(store), "--verify"]) == 0
    (store / "forecast_audit" / "forecasts" / "2020-11.jsonl").unlink()
    assert P.main(["--data-dir", str(store), "--verify"]) == 1
    assert {(u.split("?")[0], h["Authorization"]) for _, u, h in hub.calls} == {
        ("https://api.github.com/repos/o/r/contents/forecast_fingerprints.jsonl", "Bearer tok")}


def test_workflow_publishes_only_after_the_records_are_saved():
    """먼저 올렸는데 저장에 실패하면, 다음 실행이 새로 만든 기록이 이미 올린 지문과 달라진다."""
    text = (Path(__file__).parents[2] / ".github" / "workflows" / "live-forecast.yml").read_text(encoding="utf-8")
    steps = re.split(r"\n      - ", text)
    publishing = [i for i, x in enumerate(steps) if x.rstrip().endswith("live_fingerprint --data-dir private_data")]
    assert len(publishing) == 2                                       # H1·H2 작업과 H3 작업
    for i in publishing:
        assert "name: 기록 저장 (비공개 저장소)" in steps[i - 1] and not re.search(r"always\(|failure\(|cancelled\(", steps[i])
