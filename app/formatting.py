"""화면에 쓰는 표현: 금액, 1년 전과의 비교, 순위 상관을 쉬운 말로 환산, AI가 쓴 글."""
import math
import re


CURRENCIES = {"KRW": "원", "USD": "달러", "CNY": "위안", "HKD": "홍콩달러"}


def money(x: float, currency: str = "KRW") -> str:
    """금액 → '133조 8,734억 원', '61억 8,217만 달러'. 원화는 1억 원, 외화는 1만까지 적는다."""
    name, size = CURRENCIES[currency], round(abs(x) / 1e4)              # 만 단위
    if currency == "KRW" and size >= 10_000:
        size = round(size, -4)
    parts = [f"{n:,}{unit}" for n, unit in ((size // 10**8, "조"), (size // 10**4 % 10**4, "억"), (size % 10**4, "만")) if n]
    return f"{'-' if x < 0 and parts else ''}{' '.join(parts) or '0'} {name}"


def change(now: float, before: float) -> str:
    """1년 전과의 비교: '+12%', 손익의 부호가 바뀌면 '흑자 전환'·'적자 전환', 둘 다 손실이면 '적자 지속'. 모르면 빈칸."""
    if any(v is None or math.isnan(v) for v in (now, before)) or before == 0:
        return ""
    if before > 0:
        return "적자 전환" if now < 0 else f"{now / before - 1:+,.0%}"
    return "흑자 전환" if now > 0 else "적자 지속"


def pairs_right(ic: float) -> float:
    """순위 상관(Spearman) → 두 종목 중 더 오를 쪽을 고를 때 맞힐 확률.
    점수와 수익률이 이변량 정규분포를 따른다고 보고 환산한다: r = 2·sin(π·IC/6), 확률 = 1/2 + arcsin(r)/π."""
    return 0.5 + math.asin(2 * math.sin(math.pi * ic / 6)) / math.pi


def korean_date(d) -> str:
    return f"{d.year}년 {d.month}월 {d.day}일"


def plain_markdown(text: str) -> str:
    """AI가 쓴 글에서 수식($)·취소선(~)·링크([])로 읽히는 글자를 그대로 보이게 한다. 목록과 굵은 글씨는 남긴다."""
    return re.sub(r"([$~\[\]])", r"\\\1", text or "")
