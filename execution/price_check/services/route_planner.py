"""航段規劃：由 active 訂閱展開本輪需要掃描的單程航段。

輸入
- ``subscriptions``：``Subscription`` 列表，可含任何狀態；只有 ``status == "active"`` 會被展開。
- ``destinations``：``Destination`` 列表（後台目的地清單，含啟用狀態）。

輸出
- ``plan_legs`` → 排序、去重後的 ``Leg`` 列表。去程（``direction="outbound"``）為「出發機場群→城市」，
  回程（``"return"``）為「城市→出發機場群」；``Leg.origin``／``Leg.city`` 依方向取出，
  依轉機類別分開。訂閱者勾兩個以上出發地時，A 出 B 回所需的去程與回程航段都會在其中。
- ``expand_cities`` → 訂閱者實際關注的城市：勾國家＝該國全部啟用城市，加上個別勾選且啟用的城市。

字串約定（全部查價模組共用）
- 出發機場群：``origins`` 的機場代碼字串，例如 ``"TPE,TSA"``、``"RMQ"``、``"KHH"``。
- 城市：``Destination.city``，必須唯一（``run_price_check`` 放 ``destinations.city_code``），用於行程鍵的「目的地城市」；
  信件顯示名稱另由 ``digest_composer`` 的 ``city_names`` 對應。
- 轉機類別：``"nonstop"``（直飛）或 ``"one_stop"``（最多 1 次轉機，含直飛）。
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Literal

Stops = Literal["nonstop", "one_stop"]


@dataclass(frozen=True)
class Destination:
    country: str
    city: str
    airports: str  # 例如 "NRT,HND"，給掃描端查詢用
    enabled: bool = True


@dataclass(frozen=True)
class Subscription:
    id: int
    email: str
    status: str  # pending／active／disabled／unsubscribed
    origins: tuple[str, ...]  # 出發機場群
    countries: tuple[str, ...] = ()
    cities: tuple[str, ...] = ()
    date_ranges: tuple[tuple[date, date], ...] = ()  # 含頭尾；anytime 時忽略
    anytime: bool = False  # 隨時都行＝未來 12 個月
    min_days: int = 1
    max_days: int = 30
    stops: Stops = "nonstop"
    threshold_pct: int = 20
    price_cap: int | None = None  # 新台幣；None＝不限


@dataclass(frozen=True, order=True)
class Leg:
    departure: str
    arrival: str
    stops: Stops
    direction: Literal["outbound", "return"]  # 城市代碼可能和出發機場群相同（如 KHH），方向不能從字串反推

    @property
    def origin(self) -> str:
        return self.departure if self.direction == "outbound" else self.arrival

    @property
    def city(self) -> str:
        return self.arrival if self.direction == "outbound" else self.departure


def expand_cities(sub: Subscription, destinations: Iterable[Destination]) -> set[str]:
    return {d.city for d in destinations if d.enabled and (d.country in sub.countries or d.city in sub.cities)}


def plan_legs(subscriptions: Iterable[Subscription], destinations: Iterable[Destination]) -> list[Leg]:
    destinations = list(destinations)
    legs = set()
    for sub in subscriptions:
        if sub.status != "active":
            continue
        for city in expand_cities(sub, destinations):
            for origin in sub.origins:
                legs.add(Leg(origin, city, sub.stops, "outbound"))
                legs.add(Leg(city, origin, sub.stops, "return"))
    return sorted(legs)
