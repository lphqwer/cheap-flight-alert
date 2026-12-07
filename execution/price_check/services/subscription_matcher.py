"""比對：決定每位訂閱者本輪要收到哪些已即時確認的行程。

輸入
- ``sub``：一位訂閱者（``route_planner.Subscription``）。
- ``offers``：即時確認後仍有效的 ``ConfirmedOffer``（由 ``live_price_confirmer`` 產生）。
- ``destinations``：目的地清單（展開國家用）。
- ``notifications``：寄信紀錄 ``Notification``（可含所有訂閱者；只看 ``subscriber_id == sub.id``）。
  同一封彙整信的每一筆紀錄必須使用相同的 ``sent_at``，「當天封數」以不同 ``sent_at`` 計算。
- ``now``：含時區的現在時間；「當天」以台灣時間（UTC+8）切日。

輸出
- ``match_offers`` → 該訂閱者符合的 ``ConfirmedOffer`` 列表（順序同輸入；排序由 ``digest_composer`` 負責）。
  全部條件成立才列入：active；便宜 % ≥ 門檻；有上限時價格 ≤ 上限；去回日期在同一日期區間內；
  天數、轉機類別（含即時確認的實際轉機次數：直飛 0 次、最多 1 次轉機 ≤ 1 次）、目的地城市、出發地與回程地符合；同一行程鍵已寄過時，新價格須 ≤ 上次寄出價格 × 95%。
  當天（台灣時間）已寄 2 封彙整信時回傳空列表。
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from typing import Literal

from execution.price_check.services.itinerary_composer import RoundTrip, date_windows, wants_trip
from execution.price_check.services.route_planner import Destination, Subscription, expand_cities
from execution.price_check.services.typical_price_calculator import discount_pct

TAIPEI = timezone(timedelta(hours=8))  # 台灣無日光節約時間
DAILY_DIGEST_LIMIT = 2
REPEAT_MIN_DROP_PCT = 5
MAX_ACTUAL_STOPS = {"nonstop": 0, "one_stop": 1}


@dataclass(frozen=True)
class ConfirmedOffer:
    trip: RoundTrip  # 行程類型與去回日期；trip.price 是價格表組合價，不寄出
    price: int  # 即時確認的最低價（新台幣）
    typical_price: float  # 中位數，可為 .5
    airlines: tuple[str, ...]  # IATA 代碼，例如 ("IT",)
    stops: int  # 實際轉機次數（去回取較多者）；0＝直飛
    ticket_type: Literal["round_trip", "two_one_way"]
    google_url: str | None  # 來回票的行程連結；兩張單程時為去程；None＝Google 報價失敗、由 Kiwi 確認（2026-12-07 核准）
    confirmed_at: datetime  # 含時區
    kiwi_price: int | None = None  # 第二意見；Kiwi 查無結果或查詢失敗時三個 kiwi_ 欄位皆為 None
    kiwi_url: str | None = None
    self_transfer: bool = False  # Google 的票為自行轉機
    kiwi_self_transfer: bool | None = None  # Kiwi 的票為自行轉機（confirmed_offers.kiwi_self_transfer）
    google_return_url: str | None = None  # 兩張單程時的回程連結

    @property
    def discount_pct(self) -> Fraction:
        return discount_pct(self.price, self.typical_price)


@dataclass(frozen=True)
class Notification:
    subscriber_id: int
    itinerary_key: str
    price: int  # 寄出時的價格
    sent_at: datetime  # 含時區；同一封信共用同一值


def match_offers(
    sub: Subscription,
    offers: Iterable[ConfirmedOffer],
    destinations: Iterable[Destination],
    notifications: Iterable[Notification],
    now: datetime,
) -> list[ConfirmedOffer]:
    today = now.astimezone(TAIPEI).date()
    mine = sorted((n for n in notifications if n.subscriber_id == sub.id), key=lambda n: n.sent_at)
    if len({n.sent_at for n in mine if n.sent_at.astimezone(TAIPEI).date() == today}) >= DAILY_DIGEST_LIMIT:
        return []
    last_price = {n.itinerary_key: n.price for n in mine}  # 依時間排序，保留最後一次
    cities, windows = expand_cities(sub, destinations), date_windows(sub, today)
    return [
        o for o in offers
        if wants_trip(sub, cities, windows, o.trip)
        and o.stops <= MAX_ACTUAL_STOPS[sub.stops]
        and o.discount_pct >= sub.threshold_pct
        and (sub.price_cap is None or o.price <= sub.price_cap)
        and (o.trip.key not in last_price or o.price * 100 <= last_price[o.trip.key] * (100 - REPEAT_MIN_DROP_PCT))
    ]
