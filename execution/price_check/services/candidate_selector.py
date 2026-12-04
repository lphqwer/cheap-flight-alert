"""候選：從組合行程中挑出值得即時確認的便宜行程。

輸入
- ``trips``：``compose_round_trips`` 的輸出。
- ``typical``：``typical_prices`` 的輸出。
- ``subscriptions``、``destinations``、``today``（台灣時間的今天）。
- ``limit``：每輪上限，預設 100。

輸出
- ``select_candidates`` → ``Candidate`` 列表，依便宜 % 由高到低（同 % 時價格低者在前），最多 ``limit`` 個。
  入選條件：該行程有一般價格，且便宜 % ≥「關注此行程的 active 訂閱者」中最低的門檻。
  「關注」＝出發地／回程地／城市／轉機類別／天數／日期區間都符合（``subscription_matcher.wants_trip``），
  不含門檻與價格上限。
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date

from execution.price_check.services.itinerary_composer import RoundTrip, date_windows
from execution.price_check.services.route_planner import Destination, Subscription, expand_cities
from execution.price_check.services.subscription_matcher import wants_trip
from execution.price_check.services.typical_price_calculator import TypicalKey, discount_pct, typical_key

MAX_CANDIDATES = 100


@dataclass(frozen=True)
class Candidate:
    trip: RoundTrip
    typical_price: int

    @property
    def discount_pct(self) -> float:
        return discount_pct(self.trip.price, self.typical_price)


def select_candidates(
    trips: Iterable[RoundTrip],
    typical: Mapping[TypicalKey, int],
    subscriptions: Iterable[Subscription],
    destinations: Iterable[Destination],
    today: date,
    limit: int = MAX_CANDIDATES,
) -> list[Candidate]:
    destinations = list(destinations)
    watchers = [(s, expand_cities(s, destinations), date_windows(s, today)) for s in subscriptions if s.status == "active"]
    picked = []
    for trip in trips:
        typ = typical.get(typical_key(trip))
        if typ is None:
            continue
        thresholds = [s.threshold_pct for s, cities, windows in watchers if wants_trip(s, cities, windows, trip)]
        if thresholds and discount_pct(trip.price, typ) >= min(thresholds):
            picked.append(Candidate(trip, typ))
    picked.sort(key=lambda c: (-c.discount_pct, c.trip.price, c.trip.key))
    return picked[:limit]
