"""주가 공급원 대조: 같은 기준일·같은 종목의 값이 공급원끼리 일치하는지 (저장 없음, 비공개 저장소를 읽기만 한다).

    python -m orchestration.compare_prices --data-dir private_data [--a fsc --b krx] [--last 20]

공급원을 고를 때 "어느 쪽이 더 정확한가"를 말로 정하지 않고 겹치는 날의 값으로 잰다. 한국거래소가 원천이므로 공급원끼리
값이 다르면 어느 쪽이 KRX 정규장 기준이 아닌지(예: 넥스트레이드 거래 포함 여부) 따로 확인해야 한다.
기준가(= 종가 − 전일대비)도 함께 대조한다. 수정주가 계수와 수익률의 재료라, 다르면 공급원이 바뀌는 날 수익률이 틀어진다.
공개 로그에 남으므로 시세 값은 출력하지 않는다. 일치율·건수·필드 이름만 출력한다.
"""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from collectors.fsc_krx import SERIES_BASE, SERIES_PRICE
from collectors.krx_openapi import SERIES_KRX_BASE, SERIES_KRX_PRICE
from core.source_registry import default_registry
from feature_store.price_panel import short_code
from storage.pit_store import PITFileStore

SERIES = {"fsc": SERIES_PRICE, "krx": SERIES_KRX_PRICE}
BASE_SERIES = {"fsc": SERIES_BASE, "krx": SERIES_KRX_BASE}
PRICE_FIELDS = ("open", "high", "low", "close", "volume", "value", "shares", "mktcap")
BASE_FIELDS = ("base", "chg")
FIELDS = PRICE_FIELDS + BASE_FIELDS


def _store(data_dir: Path) -> PITFileStore:
    return PITFileStore(data_dir, default_registry(), parquet_series={*SERIES.values(), *BASE_SERIES.values()})


def load_day(data_dir: Path, series: str, day: str) -> tuple[dict, int]:
    """그날 파일의 종목별 최신 값 {단축코드: {field: value}} (같은 관측값의 여러 버전 중 마지막에 받은 것)과
    단축코드가 없어 뺀 종목 수. ISIN에서 코드를 만들어 내지 않는다 (우선주는 달라서 다른 종목과 짝지어질 수 있다)."""
    out, when, no_code = {}, {}, set()
    for r in _store(data_dir).iter_records(parts=[(series, day)]):
        code = short_code(r.entity_id, json.loads(r.attributes or "{}"))
        if not code:
            no_code.add(r.entity_id)
            continue
        if code not in when or r.ingested_at_utc >= when[code]:
            out[code], when[code] = json.loads(r.value), r.ingested_at_utc
    return out, len(no_code)


def _days(data_dir: Path, series: str) -> set:
    d = data_dir / "pit_versions" / series
    return {p.stem for p in d.glob("*.jsonl")} | {p.stem for p in d.glob("*.parquet")}


def compare(data_dir, a: str = "fsc", b: str = "krx", last: int = 20) -> dict:
    data_dir = Path(data_dir)
    days_a, days_b = _days(data_dir, SERIES[a]), _days(data_dir, SERIES[b])
    days = sorted(days_a & days_b)[-last:] if last else sorted(days_a & days_b)
    base_days = _days(data_dir, BASE_SERIES[a]) & _days(data_dir, BASE_SERIES[b])
    match, total, only_a, only_b, both, no_code = Counter(), Counter(), 0, 0, 0, 0
    worst, base_pairs, base_one_side = Counter(), 0, 0

    def tally(x: dict, y: dict, fields: tuple) -> None:
        for f in fields:
            if x.get(f) is None or y.get(f) is None:
                continue
            total[f] += 1
            if x[f] == y[f]:
                match[f] += 1
            else:
                worst[f] += 1

    for d in days:
        (va, na), (vb, nb) = load_day(data_dir, SERIES[a], d), load_day(data_dir, SERIES[b], d)
        no_code += na + nb
        only_a += len(va.keys() - vb.keys())
        only_b += len(vb.keys() - va.keys())
        ba, bb = ((load_day(data_dir, BASE_SERIES[s], d)[0] for s in (a, b)) if d in base_days else ({}, {}))
        for code in va.keys() & vb.keys():
            both += 1
            tally(va[code], vb[code], PRICE_FIELDS)
            if code in ba and code in bb:
                base_pairs += 1
                tally(ba[code], bb[code], BASE_FIELDS)
            elif code in ba or code in bb:
                base_one_side += 1
    rates = {f: (match[f] / total[f]) if total[f] else None for f in FIELDS}
    return {"a": a, "b": b, "days": len(days), "first": days[0] if days else None, "last": days[-1] if days else None,
            "pairs": both, f"only_{a}": only_a, f"only_{b}": only_b, "no_code": no_code, "match_rate": rates,
            "mismatches": dict(worst), "base_days": len(base_days.intersection(days)), "base_pairs": base_pairs,
            "base_one_side": base_one_side}


def summary(res: dict) -> str:
    if not res["days"]:
        return f"{res['a']}·{res['b']} 둘 다 있는 기준일이 없음"
    lines = [f"공급원 대조 {res['a']} vs {res['b']}: 기준일 {res['days']}일 ({res['first']} ~ {res['last']}), "
             f"같은 종목 {res['pairs']:,}쌍, {res['a']}에만 {res[f'only_' + res['a']]:,} · {res['b']}에만 {res[f'only_' + res['b']]:,}"]
    if res["no_code"]:
        lines.append(f"  단축코드가 없어 대조에서 뺌 {res['no_code']:,}건")
    lines.append(f"  기준가: {res['base_days']}일 {res['base_pairs']:,}쌍, 한쪽에만 {res['base_one_side']:,}")
    for f in FIELDS:
        r = res["match_rate"][f]
        lines.append(f"  {f:7s} 일치율 {'—' if r is None else f'{r:.4%}'} (불일치 {res['mismatches'].get(f, 0):,}건)")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data-dir", default="private_data")
    ap.add_argument("--a", choices=sorted(SERIES), default="fsc")
    ap.add_argument("--b", choices=sorted(SERIES), default="krx")
    ap.add_argument("--last", type=int, default=20, help="겹치는 기준일 중 최근 며칠 (0이면 전부)")
    args = ap.parse_args(argv)
    print(summary(compare(args.data_dir, args.a, args.b, args.last)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
