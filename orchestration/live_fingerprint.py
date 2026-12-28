"""실전 예측의 지문(SHA-256)을 공개 data 브랜치에 남긴다 (가이드 7-10).

    python -m orchestration.live_fingerprint --data-dir private_data             # 아직 올리지 않은 판단의 지문을 올림
    python -m orchestration.live_fingerprint --data-dir private_data --dry-run   # 무엇을 올릴지 보기만 함
    python -m orchestration.live_fingerprint --data-dir private_data --verify    # 올린 지문과 지금 기록을 맞춰 봄

예측 기록은 시세에서 나온 값이라 비공개 저장소에만 있다. 그래서 장이 열리기 전에 적었고 그 뒤로 고치지 않았다는 것을 밖에서
확인할 수 없다. 판단일과 모델마다 기록 전체의 지문만 공개하면, 종목과 점수를 알리지 않고도 나중에 기록을 보여 줄 때 같은
지문이 나오는지 누구나 계산해 볼 수 있다. 이 코드를 믿지 않아도 되게 표준 명령으로도 같은 값이 나온다:

    grep -h '"forecast_id": "2027-01-04:H1_ens_price_v1:' forecast_audit/forecasts/*.jsonl | LC_ALL=C sort | sha256sum

- 저장소를 내려받지 않고 GitHub API로 커밋한다. 커밋 시각을 실행 서버가 아니라 GitHub가 찍는다.
- 지문은 덧붙이기만 한다. 올린 지문과 지금 기록이 다르거나 기록이 사라졌으면 실패로 끝낸다.
- 비공개 저장소에 기록을 저장한 뒤에 올린다. 순서가 바뀌면 저장에 실패해 다시 만든 기록이 이미 올린 지문과 달라진다.
- 장이 열린 뒤에 올린 지문은 before_open이 false다. 미리 적었다는 증거는 되지 못하고, 올린 뒤로 고치지 않았다는 증거만 된다.
"""
import argparse
import base64
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from collectors.base_client import USER_AGENT
from evaluation.forecast_audit import KST

REPO, BRANCH, PATH = "Hyeonwoo01/Quant_Finance_v3", "data", "forecast_fingerprints.jsonl"
TRIES = 5


def fingerprints(data_dir) -> dict:
    """(판단일, 모델) → 건수, 지문, 기록한 시각. 저장된 줄을 고치지 않고 그대로 쓴다."""
    lines, recorded = defaultdict(list), {}
    for p in sorted((Path(data_dir) / "forecast_audit" / "forecasts").glob("*.jsonl")):
        for line in p.read_bytes().splitlines():
            if line.strip():
                rec = json.loads(line)
                d, model, _ = rec["forecast_id"].split(":")
                lines[d, model].append(line)
                recorded[d, model] = max(recorded.get((d, model), ""), rec["created_at_utc"])
    return {k: {"records": len(v), "sha256": hashlib.sha256(b"".join(x + b"\n" for x in sorted(v))).hexdigest(),
                "recorded_at_utc": recorded[k]} for k, v in lines.items()}


def changed(data_dir, published: list) -> list:
    """올린 지문과 지금 기록이 다른 판단 (기록이 사라진 것도)."""
    now = fingerprints(data_dir)
    return [(r["decision"], r["model_id"]) for r in published
            if now.get((r["decision"], r["model_id"]), {}).get("sha256") != r["sha256"]]


def new_rows(data_dir, published: list, now_utc: datetime, run_url: str) -> list:
    """아직 올리지 않은 판단의 지문. 종목, 점수, 시세는 넣지 않는다."""
    bad = changed(data_dir, published)
    if bad:
        raise ValueError(f"이미 올린 지문과 기록이 다름: {bad} — 예측 기록은 고치지 않는다 (7-10)")
    have = {(r["decision"], r["model_id"]) for r in published}
    out = []
    for (d, model), f in sorted(fingerprints(data_dir).items()):
        if (d, model) not in have:
            opens = datetime.fromisoformat(f"{d}T09:00").replace(tzinfo=KST).astimezone(timezone.utc)
            out.append({"decision": d, "model_id": model, **f, "published_at_utc": now_utc.isoformat(timespec="seconds"),
                        "market_open_utc": opens.isoformat(), "before_open": now_utc < opens, "run": run_url})
    return out


def _send(method: str, url: str, headers: dict, body: Optional[bytes] = None) -> tuple:
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


class PublicFile:
    """공개 저장소의 지문 파일. 읽기는 토큰이 없어도 된다."""

    def __init__(self, repo: str = REPO, token: str = "", send=_send):
        self.url, self.send = f"https://api.github.com/repos/{repo}/contents/{PATH}", send
        self.headers = {"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json",
                        **({"Authorization": f"Bearer {token}"} if token else {})}

    def _ask(self, method: str, url: str, body: Optional[bytes] = None) -> tuple:
        status, answer = self.send(method, url, self.headers, body)
        if status >= 500:
            raise OSError(f"HTTP {status}")                # GitHub 쪽의 일시 오류. 네트워크 오류처럼 다시 해 본다
        return status, answer

    def read(self) -> tuple:
        """(내용, 지금 버전). 파일이 아직 없으면 ("", None)."""
        status, body = self._ask("GET", f"{self.url}?ref={BRANCH}")
        if status == 404:
            return "", None
        if status != 200:
            raise RuntimeError(f"지문 파일을 읽지 못함: HTTP {status}")
        r = json.loads(body)
        return base64.b64decode(r["content"]).decode("utf-8"), r["sha"]

    def write(self, text: str, version: Optional[str], message: str) -> bool:
        """읽은 뒤로 파일이나 브랜치가 바뀌었으면 쓰지 않고 False (다시 읽고 해야 한다)."""
        body = {"message": message, "branch": BRANCH, "content": base64.b64encode(text.encode("utf-8")).decode("ascii"),
                **({"sha": version} if version else {})}
        status, _ = self._ask("PUT", self.url, json.dumps(body).encode("utf-8"))
        if status in (409, 422):
            return False
        if status not in (200, 201):
            raise RuntimeError(f"지문 파일을 쓰지 못함: HTTP {status}")
        return True


def retry(step, sleep=time.sleep):
    """step이 None을 주거나(다른 커밋과 겹침) 네트워크 오류가 나면 다시 한다."""
    error = "다른 커밋과 계속 겹침"
    for i in range(TRIES):
        if i:
            sleep(2 ** i)
        try:
            result = step()
        except OSError as e:
            error = f"{type(e).__name__}: {e}"
            continue
        if result is not None:
            return result
    raise RuntimeError(f"지문 파일을 {TRIES}번 시도했지만 읽거나 쓰지 못함 — {error}")


def rows_of(text: str) -> list:
    return [json.loads(x) for x in text.splitlines() if x.strip()]


def _when(row: dict) -> str:
    return "장이 열리기 전" if row["before_open"] else "장이 열린 뒤"


def publish(data_dir, file: PublicFile, run_url: str = "", *, dry_run: bool = False, clock=lambda: datetime.now(timezone.utc),
            sleep=time.sleep, log=print) -> list:
    """아직 올리지 않은 판단의 지문을 파일 끝에 덧붙인다. 이미 다 올렸으면 아무것도 쓰지 않는다."""
    def step():
        text, version = file.read()                        # 끊긴 쓰기가 실제로는 됐다면 다시 읽을 때 드러난다
        rows = new_rows(data_dir, rows_of(text), clock(), run_url)
        if not rows or dry_run:
            return rows
        new = text + "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
        done = file.write(new, version, f"실전 예측 지문 {', '.join(sorted({r['decision'] for r in rows}))}")
        return rows if done else None
    rows = retry(step, sleep)
    for r in rows:
        log(f"{'올릴 지문 (점검, 올리지 않음)' if dry_run else '예측 지문 공개'}: {r['decision']} {r['model_id']} {r['records']:,}건 "
            f"{r['sha256']} ({_when(r)})")
    if not rows:
        log("새로 올릴 예측 지문 없음")
    return rows


def verify(data_dir, file: PublicFile, *, sleep=time.sleep, log=print) -> bool:
    published = rows_of(retry(file.read, sleep)[0])
    bad = set(changed(data_dir, published))
    for r in published:
        same = (r["decision"], r["model_id"]) not in bad
        log(f"{r['decision']} {r['model_id']}: {'같음' if same else '다름'} {r['records']:,}건, 공개 {r['published_at_utc']} ({_when(r)})")
    log(f"올린 지문 {len(published)}개 가운데 {len(published) - len(bad)}개가 지금 기록과 같음")
    return not bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data-dir", default="private_data")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="무엇을 올릴지 보기만 함")
    mode.add_argument("--verify", action="store_true", help="올린 지문과 지금 기록을 맞춰 보기만 함")
    args = ap.parse_args(argv)
    repo, run = os.environ.get("GITHUB_REPOSITORY", REPO), os.environ.get("GITHUB_RUN_ID")
    file = PublicFile(repo, os.environ.get("GH_TOKEN", ""))
    if args.verify:
        return 0 if verify(args.data_dir, file) else 1
    publish(args.data_dir, file, f"https://github.com/{repo}/actions/runs/{run}" if run else "", dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
