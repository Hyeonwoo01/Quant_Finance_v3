"""실적 변화·보고서 반응·주식 수 변화 신호 (H3 후보. 계획과 판정 기준은 가이드 8-5 '재무·공시를 쓰는 새 모델의 시험 계획').

신호 (방향은 결과를 보기 전에 정했다. 1 = 클수록, -1 = 작을수록 더 오를 것):
  oi_change      (이번 분기 영업이익 − 1년 전 같은 분기) ÷ 그 보고서의 총자산
  ni_change      순이익으로 같은 계산
  oi_accel       이번 분기 oi_change − 지난 분기 oi_change
  report_return  정기보고서 최초 접수일의 전 세션 종가부터 다음 세션 종가까지, 같은 시장 평균을 뺀 로그 수익률
  share_growth   252세션 동안 상장주식수의 로그 변화 (분할·무상증자·주식배당은 뺀다)
2단계에서 더하는 신호 (EVENT_SIGNALS):
  dilution       최근 183일 안에 유상증자·전환사채·신주인수권부사채 발행을 결정했으면 1, 아니면 0
  payout         최근 183일 안에 자기주식 취득·소각을 결정했으면 1, 아니면 0

시점: 판단일마다 그때 볼 수 있던 보고서만 남기고 처음부터 계산한다. 시세와 주식 수는 H1·H2가 쓰는 마지막 시세 행까지만 쓴다.
재무 경과일과 결측 여부는 신호로 쓰지 않는다. 지금 받은 과거 재무는 나중에 정정된 보고서가 정정일에야 나타나서,
두 가지에는 앞으로 정정될 회사라는 미래 정보가 섞인다. 결측은 중간 순위(0)가 된다.
"""
import json
from itertools import groupby
from pathlib import Path

import numpy as np
import pandas as pd

from collectors.opendart_events import SERIES_EVENTS
from collectors.opendart_history import SERIES_REPORT_INDEX, period_end_of, rows_from_records
from core.availability import backtest_available_at
from core.source_registry import default_registry
from engines.prediction_engine import cross_sectional_rank
from feature_store.fundamental_features import SCALE_JUMP
from storage.pit_store import PITFileStore, read_parquet

SIGNALS = {"oi_change": 1, "ni_change": 1, "oi_accel": 1, "report_return": 1, "share_growth": -1}
BUNDLES = {"earnings": ("oi_change", "ni_change"), "accel": ("oi_accel",), "reaction": ("report_return",),
           "shares": ("share_growth",)}
CHANGE_VERSION = "chg_v1"
EVENT_SIGNALS = {"dilution": -1, "payout": 1}
EVENT_KINDS = {"rights_issue": "dilution", "convertible": "dilution", "warrant_bond": "dilution",
               "buyback": "payout", "buyback_trust": "payout", "cancellation": "payout"}
EVENT_VERSION = "ev_v1"
EVENT_WINDOW = pd.Timedelta(days=183)
CORRECTIONS = {"기재정정", "첨부정정"}      # 이미 낸 공시를 고친 것이라 새 결정으로 세지 않는다
FRESH = pd.Timedelta(days=100)         # 최초 접수일이 이보다 오래된 보고서는 새 소식으로 보지 않는다
LOOKBACK = pd.Timedelta(days=730)
WINDOW = 252                           # 주식 수 변화를 재는 세션 수
LISTING_WAIT = 130                     # 권리락·배당락 뒤 새 주식이 상장되기를 기다리는 세션 수
SPLIT_OFF = np.log(0.8)                # 하루에 20% 넘게 줄면 인적분할 등으로 보고 소각으로 세지 않는다


# ---------- 보고서 ----------

def load_first_filings(public_dir, links: dict = None) -> pd.DataFrame:
    """12월 결산 정기보고서마다 최초 접수일 (같은 보고서의 접수 가운데 가장 이른 날): corp_code, end, code, first_dt."""
    pit = PITFileStore(public_dir, default_registry(), parquet_series=(SERIES_REPORT_INDEX,))
    rows = rows_from_records(pit.iter_records([SERIES_REPORT_INDEX]))
    t = pd.DataFrame([(r.corp_code, pd.Timestamp(r.period_end), r.stock_code or (links or {}).get(r.corp_code, ""),
                       pd.Timestamp(r.rcept_dt)) for r in rows if r.key], columns=["corp_code", "end", "code", "first_dt"])
    return t.groupby(["corp_code", "end"], as_index=False).agg(code=("code", "max"), first_dt=("first_dt", "min"))


def prepare_reports(fin: pd.DataFrame, first: pd.DataFrame) -> pd.DataFrame:
    """load_fin_hist의 보고서마다 기말(end)과 최초 접수일을 붙인다."""
    end = [pd.Timestamp(period_end_of(y, c)) for y, c in zip(fin["bsns_year"], fin["reprt_code"])]
    return fin.assign(end=end).merge(first[["corp_code", "end", "first_dt"]], on=["corp_code", "end"], how="left")


def earnings_at(reports: pd.DataFrame, day: pd.Timestamp, cutoff: pd.Timestamp) -> pd.DataFrame:
    """판단 시각에 보이는 보고서만으로 계산한 실적 신호. 회사마다 가장 최근 분기 하나만 보고, 만들 수 없으면 비운다."""
    seen = reports[(reports["bt_available_at"] <= cutoff) & (reports["end"] > day - LOOKBACK)]
    seen = seen.sort_values(["corp_code", "end", "bt_available_at"]).drop_duplicates(["corp_code", "end"], keep="last")
    seen = seen.set_index(["corp_code", "end"])
    corp, end = seen.index.get_level_values(0), seen.index.get_level_values(1)
    quarter_before = pd.MultiIndex.from_arrays([corp, end - pd.offsets.QuarterEnd(1)], names=seen.index.names)
    q3, annual = seen.reindex(quarter_before), (seen["reprt_code"] == "11011").to_numpy()
    assets = seen["assets_amt"].astype(float).where(seen["assets_amt"] > 0)
    scale = assets.to_numpy() / q3["assets_amt"].astype(float).where(q3["assets_amt"] > 0).to_numpy()
    same_basis = (seen["fs_div"].to_numpy() == q3["fs_div"].to_numpy()) & (scale < SCALE_JUMP) & (scale > 1 / SCALE_JUMP)
    out = pd.DataFrame(index=seen.index)
    for name, k in (("oi_change", "op_income"), ("ni_change", "net_income")):
        change = (seen[f"{k}_amt"] - seen[f"{k}_prev"]).to_numpy(dtype=float)
        nine_months = (q3[f"{k}_cum"] - q3[f"{k}_prev_cum"]).to_numpy(dtype=float)      # 4분기 = 한 해 − 3분기 누적
        change = np.where(annual, np.where(same_basis, change - nine_months, np.nan), change)
        out[name] = change / assets.to_numpy()
    out["oi_accel"] = out["oi_change"].to_numpy() - out["oi_change"].reindex(quarter_before).to_numpy()
    out["code"], out["fresh"] = seen["stock_code"], (seen["first_dt"] >= day - FRESH)
    last = out.groupby(level=0).tail(1)
    last = last[last["fresh"]].sort_index(level="end").drop_duplicates("code", keep="last")
    return last[["code", "oi_change", "ni_change", "oi_accel"]].reset_index(drop=True)


# ---------- 시세 ----------

def report_returns(panel: pd.DataFrame, first: pd.DataFrame) -> pd.DataFrame:
    """보고서마다 최초 접수일 전 세션 종가 → 다음 세션 종가의 시장 대비 로그 수익률과, 그 값을 쓸 수 있는 시각(return_at)."""
    r = np.log(panel["close"] / panel["base"]).replace([np.inf, -np.inf], np.nan).fillna(0.0)
    market = r.where(panel["volume"] > 0).groupby([panel["date"], panel["market"]], observed=True).transform("mean")
    rows = panel[["code", "date", "bt_available_at"]].assign(cum=(r - market.fillna(0.0)).groupby(panel["code"]).cumsum())
    sessions = pd.DatetimeIndex(sorted(panel["date"].unique()))
    padded = sessions.append(pd.DatetimeIndex([pd.NaT]))      # 세션이 없으면 빈 날짜: 보고서를 지우면 앞 분기 반응으로 되돌아간다
    ev = first[first["code"].str.len() == 6]
    ev = ev.assign(day0=padded[sessions.searchsorted(ev["first_dt"], side="left") - 1],      # 접수일 앞의 마지막 세션
                   day1=padded[sessions.searchsorted(ev["first_dt"], side="right")])         # 접수일 뒤의 첫 세션
    rows = rows[rows["date"].isin(ev["day0"]) | rows["date"].isin(ev["day1"])]
    ev = ev.merge(rows[["code", "date", "cum"]].rename(columns={"date": "day0", "cum": "cum0"}), on=["code", "day0"], how="left")
    ev = ev.merge(rows.rename(columns={"date": "day1", "cum": "cum1", "bt_available_at": "return_at"}), on=["code", "day1"], how="left")
    return ev.assign(report_return=ev["cum1"] - ev["cum0"])[["code", "end", "first_dt", "report_return", "return_at"]]


def report_return_at(returns: pd.DataFrame, day: pd.Timestamp, cutoff: pd.Timestamp) -> pd.DataFrame:
    """판단일 전에 접수된 가장 최근 분기 보고서의 반응. 다음 세션 종가를 아직 볼 수 없으면 비운다."""
    seen = returns[(returns["first_dt"] < day) & (returns["first_dt"] >= day - FRESH)]
    last = seen.sort_values("end").drop_duplicates("code", keep="last")
    return pd.DataFrame({"code": last["code"], "report_return": last["report_return"].where(last["return_at"] <= cutoff)})


def share_changes(panel: pd.DataFrame, log: list = None) -> np.ndarray:
    """행마다 그날 주식 수의 로그 변화 가운데 분할·무상증자·주식배당이 아닌 몫 (패널은 종목·날짜 순).

    조정 계수(기준가 ÷ 전일 종가)는 권리락·배당락 날에 바뀌지만 새 주식은 몇 주에서 몇 달 뒤에 상장된다. 계수를 바로
    더하면 그동안 주식 수가 줄어든 것처럼 보이므로, 그날 바뀐 주식 수로 설명되는 계수만 그날 붙인다. 거래가 멈춘 동안의
    변화와 계수는 거래가 다시 시작된 날에 함께 센다 (멈춘 동안 주식 수가 먼저 바뀌고 기준가는 재개일에 바뀌기도 한다).
    log를 주면 (행 번호, 로그 크기, 무엇, 세션 수)를 더한다. 계수는 same_day·halted·later(같은 날, 멈춘 동안, 나중에 바뀐
    주식 수에 붙음. 세션 수 = 주식 수가 바뀐 행 − 계수 행)와 dropped(짝이 없어 버림), 주식 수는 left(계수로 설명되지 않고
    남은 변화)와 split_off(소각으로 세지 않은 큰 감소)다."""
    code, n = panel["code"].to_numpy(), len(panel)
    first = np.r_[True, code[1:] != code[:-1]]
    shares = np.log(panel["shares"].where(panel["shares"] > 0).groupby(panel["code"]).ffill()).to_numpy()
    jump = np.nan_to_num(np.where(first, 0.0, np.r_[0.0, np.diff(shares)]))
    factor = np.nan_to_num(np.where(first, 0.0, np.log(panel["factor"].where(panel["factor"] > 0)).to_numpy()))
    factor[np.abs(factor) < 1e-9] = 0.0
    counted = np.minimum.accumulate(np.where(panel["volume"] > 0, np.arange(n), n)[::-1])[::-1]      # 이 행이나 그 뒤의 첫 거래 행
    resumes = code[np.minimum(counted, n - 1)] == code
    out, waiting, log = np.zeros(n), [], [] if log is None else log

    def explains(v, change):                                               # 기준가의 호가 반올림만큼 여유를 둔다
        return v * change < 0 and abs(v) <= 1.25 * abs(change) + 0.005
    for i, rows in groupby(np.flatnonzero(((jump != 0) | (factor != 0)) & (counted < n) & resumes), key=counted.__getitem__):
        rows = list(rows)
        changes = [[k, jump[k]] for k in rows if jump[k]]
        waiting += [(k, i, factor[k]) for k in rows if factor[k]]
        still = []
        for k, since, v in waiting:
            if code[k] != code[i] or i - since > LISTING_WAIT:
                log.append((k, v, "dropped", 0))
                continue
            fits = [c for c in changes if explains(v, c[1])]
            if fits:
                c = min(fits, key=lambda c: abs(v + c[1]))
                c[1] += v
                log.append((k, v, "later" if since < i else "same_day" if c[0] == k else "halted", c[0] - k))
            else:
                still.append((k, since, v))
        waiting = still
        for k, left in changes:
            if left < SPLIT_OFF:
                log.append((k, left, "split_off", 0))
            elif abs(left) > 1e-9:
                log.append((k, left, "left", 0))
                out[i] += left
    log += [(k, v, "dropped", 0) for k, _, v in waiting]
    return out


def share_growth(panel: pd.DataFrame, log: list = None) -> pd.DataFrame:
    """행마다 252세션 동안의 주식 수 변화 (code, feature_date, share_growth)."""
    total = pd.Series(share_changes(panel, log), index=panel.index).groupby(panel["code"]).cumsum()
    return pd.DataFrame({"code": panel["code"], "feature_date": panel["date"],
                         "share_growth": total - total.groupby(panel["code"]).shift(WINDOW)})


# ---------- 희석·환원 공시 (2단계) ----------

def load_filings(public_dir, links: dict = None) -> pd.DataFrame:
    """회사 자신의 희석·환원 결정 공시: code, event, signal, first_dt(접수일), bt_available_at. 정정 공시는 뺀다."""
    rows = []
    for p in sorted((Path(public_dir) / "pit_versions" / SERIES_EVENTS).glob("*.parquet")):
        for r in read_parquet(p):
            v = json.loads(r.value)
            if v["event"] in EVENT_KINDS and not CORRECTIONS & set(v["tags"]):
                rows.append((v["stock_code"] or (links or {}).get(r.entity_id, ""), v["event"], EVENT_KINDS[v["event"]],
                             pd.Timestamp(v["rcept_dt"]), pd.Timestamp(backtest_available_at(r))))
    return pd.DataFrame(rows, columns=["code", "event", "signal", "first_dt", "bt_available_at"])


def recent_filers(filings: pd.DataFrame, day: pd.Timestamp, cutoff: pd.Timestamp) -> dict:
    """신호마다 판단일 전 183일 안에 새 결정을 공시한 종목."""
    seen = filings[(filings["bt_available_at"] <= cutoff) & (filings["first_dt"] >= day - EVENT_WINDOW)]
    return {s: set(seen.loc[seen["signal"] == s, "code"]) for s in EVENT_SIGNALS}


# ---------- 합치기 ----------

def signals_at(df: pd.DataFrame, panel: pd.DataFrame, fin: pd.DataFrame, first: pd.DataFrame, filings: pd.DataFrame = None,
               log: list = None) -> pd.DataFrame:
    """판단 표(date, code, decision_time_utc, feature_date)의 행마다 신호 다섯 개. filings를 주면 공시 신호 두 개를 더한다.
    행 순서와 색인은 df와 같다."""
    panel = panel.sort_values(["code", "date"], ignore_index=True)
    keys = df[["date", "code", "decision_time_utc", "feature_date"]]
    out = keys.merge(share_growth(panel, log), on=["code", "feature_date"], how="left", validate="m:1").set_index(df.index)
    reports, returns = prepare_reports(fin, first), report_returns(panel, first)
    parts = []
    for day, g in out.groupby("date"):
        cutoff = g["decision_time_utc"].iloc[0]
        s = g[["code"]].merge(earnings_at(reports, day, cutoff), on="code", how="left", validate="m:1")
        s = s.merge(report_return_at(returns, day, cutoff), on="code", how="left", validate="m:1").set_index(g.index)
        if filings is not None:
            s = s.assign(**{name: s["code"].isin(codes).astype(float) for name, codes in recent_filers(filings, day, cutoff).items()})
        parts.append(s)
    return out.join(pd.concat(parts).drop(columns="code"))[[*SIGNALS, *(EVENT_SIGNALS if filings is not None else ())]]


def signed_ranks(df: pd.DataFrame, signals: dict = None) -> pd.DataFrame:
    """신호마다 판단일 안 순위([-0.5, 0.5], 결측 0)에 방향을 곱한 값. 클수록 더 오를 것으로 본다."""
    signals = signals or SIGNALS
    return cross_sectional_rank(df, list(signals)) * pd.Series(signals)


def bundle_scores(df: pd.DataFrame) -> pd.DataFrame:
    r = signed_ranks(df)
    return pd.DataFrame({b: r[list(cols)].mean(axis=1) for b, cols in BUNDLES.items()})


def average_score(df: pd.DataFrame) -> pd.Series:
    """고정 평균 모델(chg_avg): 네 묶음을 같은 비중으로 평균한다. 학습하지 않는다."""
    return bundle_scores(df).mean(axis=1)
