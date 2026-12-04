"""一般價格：同一行程類型、同一天數、同一出發月份的組合價格中位數。

輸入
- ``trips``：``itinerary_composer.compose_round_trips`` 的輸出（每個行程類型、天數、去程日期最多一筆）。

輸出
- ``typical_prices`` → ``{TypicalKey: 中位數(新台幣，不取整；偶數筆時可為 .5)}``；
  ``TypicalKey = (TripType, 天數, "YYYY-MM" 出發月份)``。少於 7 個日期有價格的月份不產生一般價格，
  因此該月份也不會有候選。
- ``typical_key(trip)`` → 該行程對應的鍵；``discount_pct(price, typical)`` → 便宜百分比（``Fraction``，精確值，可為負；門檻比較不受浮點誤差影響）。

只用本輪價格表組合即可產生一般價格，從未查過的航段不需等待歷史累積。
"""

from collections import defaultdict
from collections.abc import Iterable
from fractions import Fraction
from statistics import median

from execution.price_check.services.itinerary_composer import RoundTrip, TripType

MIN_PRICED_DATES = 7

TypicalKey = tuple[TripType, int, str]


def typical_key(trip: RoundTrip) -> TypicalKey:
    return trip.trip_type, trip.days, trip.depart.strftime("%Y-%m")


def typical_prices(trips: Iterable[RoundTrip]) -> dict[TypicalKey, float]:
    groups: dict[TypicalKey, list[int]] = defaultdict(list)
    for trip in trips:
        groups[typical_key(trip)].append(trip.price)
    return {k: median(v) for k, v in groups.items() if len(v) >= MIN_PRICED_DATES}


def discount_pct(price: int, typical: float) -> Fraction:
    return (Fraction(typical) - price) * 100 / Fraction(typical)
