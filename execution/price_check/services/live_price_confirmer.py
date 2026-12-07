"""即時確認：對每個候選查確切日期的實際價格，只保留仍查得到、且仍達到候選門檻者。

輸入
- ``candidates``：``select_candidates`` 的輸出（依便宜程度排序）。
- ``quote``：``RoundTrip -> Quote | None``，查該行程確切日期的最低價（來回票與兩張單程取低者）；查不到回傳 ``None``。
- ``clock``：回傳含時區的現在時間，作為確認時間。
- ``second_opinion``：選填 ``RoundTrip -> KiwiQuote | None``，只對保留下來的行程查 Kiwi 第二意見；
  ``None``（查無結果或查詢失敗）時該行程照常以 Google 結果保留，``kiwi_`` 欄位留空。

輸出
- ``confirm_candidates`` → ``ConfirmedOffer`` 列表（順序同輸入）。確認價的便宜 %（相對同一個一般價格）
  < 候選的 ``min_threshold_pct`` 時剔除（價格已不符）。各訂閱者自己的門檻與上限由 ``subscription_matcher`` 再比對。
"""

from collections.abc import Callable, Iterable
from datetime import datetime
from typing import TYPE_CHECKING
from execution.price_check.services.candidate_selector import Candidate
from execution.price_check.services.itinerary_composer import RoundTrip
from execution.price_check.services.subscription_matcher import ConfirmedOffer
from execution.price_check.services.typical_price_calculator import discount_pct

if TYPE_CHECKING:  # 只取型別，判斷邏輯不載入 fli
    from execution.price_check.integrations.google_flights_client import Quote
    from execution.price_check.integrations.kiwi_mcp_client import KiwiQuote


def confirm_candidates(
    candidates: Iterable[Candidate], quote: Callable[[RoundTrip], "Quote | None"], clock: Callable[[], datetime],
    second_opinion: Callable[[RoundTrip], "KiwiQuote | None"] = lambda _: None,
) -> list[ConfirmedOffer]:
    offers = []
    for c in candidates:
        q = quote(c.trip)
        if q is None or discount_pct(q.price, c.typical_price) < c.min_threshold_pct:
            continue
        confirmed_at = clock()
        k = second_opinion(c.trip)
        offers.append(ConfirmedOffer(c.trip, q.price, c.typical_price, q.airlines, q.stops, q.ticket_type, q.google_url,
                                     confirmed_at, self_transfer=q.self_transfer, google_return_url=q.google_return_url,
                                     kiwi_price=k and k.price, kiwi_url=k and k.url, kiwi_self_transfer=k and k.self_transfer))
    return offers
