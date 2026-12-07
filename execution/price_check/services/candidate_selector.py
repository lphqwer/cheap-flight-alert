"""候選：從組合行程中挑出值得即時確認的便宜行程。

輸入
- ``trips``：``compose_round_trips`` 的輸出。
- ``typical``：``typical_prices`` 的輸出。
- ``subscriptions``、``destinations``。

輸出
- ``select_candidates`` → ``Candidate`` 列表，依便宜 % 由高到低（同 % 時價格低者在前），最多 100 個。
  入選條件：該行程有一般價格，且便宜 % ≥「關注此行程類型的 active 訂閱者」中最低的門檻（Spec 查價第 5 步）。
  「關注此行程類型」＝出發地／回程地／城市／轉機類別／天數符合（``itinerary_composer.watches_trip_type``），
  不看日期區間、門檻與價格上限；日期區間留到第 7 步 ``subscription_matcher`` 比對。
  ``min_threshold_pct`` 記下該最低門檻，供 ``live_price_confirmer`` 判斷確認價是否仍符合。
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from fractions import Fraction

from execution.price_check.services.itinerary_composer import RoundTrip, watches_trip_type
from execution.price_check.services.route_planner import Destination, Subscription, expand_cities
from execution.price_check.services.typical_price_calculator import TypicalKey, discount_pct, typical_key

MAX_CANDIDATES = 100


@dataclass(frozen=True)
class Candidate:
    trip: RoundTrip
    typical_price: float
    min_threshold_pct: int  # 關注此行程類型者的最低門檻；即時確認後仍須達到

    @property
    def discount_pct(self) -> Fraction:
        return discount_pct(self.trip.price, self.typical_price)


def select_candidates(
    trips: Iterable[RoundTrip],
    typical: Mapping[TypicalKey, float],
    subscriptions: Iterable[Subscription],
    destinations: Iterable[Destination],
) -> list[Candidate]:
    destinations = list(destinations)
    watchers = [(s, expand_cities(s, destinations)) for s in subscriptions if s.status == "active"]
    picked = []
    for trip in trips:
        typ = typical.get(typical_key(trip))
        if typ is None:
            continue
        thresholds = [s.threshold_pct for s, cities in watchers if watches_trip_type(s, cities, trip)]
        if thresholds and discount_pct(trip.price, typ) >= min(thresholds):
            picked.append(Candidate(trip, typ, min(thresholds)))
    picked.sort(key=lambda c: (-c.discount_pct, c.trip.price, c.trip.key))
    return picked[:MAX_CANDIDATES]
