"""行程組合：把去程與回程的單程價格表組成來回行程（ADR 0003）。

輸入
- ``subscriptions``、``destinations``：同 ``route_planner``；決定要組哪些行程類型與天數。
- ``calendars``：``{Leg: {date: 最低單程價(新台幣 int)}}``，即每個航段的價格表（日期為 ``datetime.date``）。
- ``today``：台灣時間的今天。

輸出
- ``compose_round_trips`` → ``RoundTrip`` 列表。每位 active 訂閱者的
  (出發機場群 × 城市 × 回程機場群 × 轉機類別) 為一個行程類型，依其天數範圍組合；
  多個出發地時自然包含 A 出 B 回。價格＝去程價＋回程價。
- ``date_windows`` → 訂閱者的日期區間；隨時都行＝[今天, 12 個月後的同一天]。
- ``fits_dates`` → 去程與回程是否落在「同一個」區間內（含頭尾）。
- ``trips_for_subscription`` → 組合結果中屬於某位訂閱者的來回行程：行程類型、天數相符，
  且去回落在其同一個日期區間內（不看門檻與上限）。
- ``watches_trip_type`` → 訂閱者是否關注此行程類型（出發地、目的地、回程地、轉機類別、天數；不看日期）；
  ``wants_trip`` → 再加上 ``fits_dates``。

天數定義：含去回當天，``days = (回程日 - 去程日) + 1``，例如 1/10 去 1/14 回＝5 天。

組合範圍刻意用「未來 12 個月」而非訂閱者的日期區間：一般價格要用整個出發月份的組合價格計算，
只組訂閱者區間內的日期會讓月份不足 7 個日期而無法判斷。每位訂閱者適用的子集以
``trips_for_subscription`` 取得；``subscription_matcher`` 以同一個 ``wants_trip`` 篩選。
"""

import calendar
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta

from execution.price_check.services.route_planner import Destination, Leg, Stops, Subscription, expand_cities

HORIZON_MONTHS = 12


@dataclass(frozen=True, order=True)
class TripType:
    origin: str  # 去程出發機場群
    city: str
    return_origin: str  # 回程抵達機場群
    stops: Stops


@dataclass(frozen=True)
class RoundTrip:
    trip_type: TripType
    depart: date
    return_date: date
    price: int  # 新台幣，去程＋回程單程價格

    @property
    def days(self) -> int:
        return (self.return_date - self.depart).days + 1

    @property
    def key(self) -> str:
        """行程鍵：出發機場群|目的地城市|回程機場群|去程日期|回程日期|轉機類別。"""
        t = self.trip_type
        return f"{t.origin}|{t.city}|{t.return_origin}|{self.depart.isoformat()}|{self.return_date.isoformat()}|{t.stops}"


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def date_windows(sub: Subscription, today: date) -> list[tuple[date, date]]:
    return [(today, add_months(today, HORIZON_MONTHS))] if sub.anytime else list(sub.date_ranges)


def fits_dates(windows: Iterable[tuple[date, date]], depart: date, return_date: date) -> bool:
    return any(start <= depart and return_date <= end for start, end in windows)


def watches_trip_type(sub: Subscription, cities: set[str], trip: RoundTrip) -> bool:
    t = trip.trip_type
    return (sub.status == "active" and t.stops == sub.stops and t.city in cities
            and t.origin in sub.origins and t.return_origin in sub.origins and sub.min_days <= trip.days <= sub.max_days)


def wants_trip(sub: Subscription, cities: set[str], windows: list[tuple[date, date]], trip: RoundTrip) -> bool:
    return watches_trip_type(sub, cities, trip) and fits_dates(windows, trip.depart, trip.return_date)


def trips_for_subscription(
    sub: Subscription, trips: Iterable[RoundTrip], destinations: Iterable[Destination], today: date,
) -> list[RoundTrip]:
    cities, windows = expand_cities(sub, destinations), date_windows(sub, today)
    return [t for t in trips if wants_trip(sub, cities, windows, t)]


def compose_round_trips(
    subscriptions: Iterable[Subscription],
    destinations: Iterable[Destination],
    calendars: Mapping[Leg, Mapping[date, int]],
    today: date,
) -> list[RoundTrip]:
    destinations = list(destinations)
    needed: dict[TripType, set[int]] = {}
    for sub in subscriptions:
        if sub.status != "active":
            continue
        for city in expand_cities(sub, destinations):
            for origin in sub.origins:
                for back in sub.origins:
                    needed.setdefault(TripType(origin, city, back, sub.stops), set()).update(
                        range(sub.min_days, sub.max_days + 1))

    horizon = [(today, add_months(today, HORIZON_MONTHS))]
    trips = []
    for tt, day_counts in sorted(needed.items()):
        out = calendars.get(Leg(tt.origin, tt.city, tt.stops, "outbound"), {})
        ret = calendars.get(Leg(tt.city, tt.return_origin, tt.stops, "return"), {})
        for depart, out_price in sorted(out.items()):
            for days in sorted(day_counts):
                back = depart + timedelta(days=days - 1)
                if back in ret and fits_dates(horizon, depart, back):
                    trips.append(RoundTrip(tt, depart, back, out_price + ret[back]))
    return trips
