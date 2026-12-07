"""即時確認：對每個候選查確切日期的實際價格，只保留仍查得到、且仍達到候選門檻者。

輸入
- ``candidates``：``select_candidates`` 的輸出（依便宜程度排序）。
- ``quote``：``RoundTrip -> Quote | None``，查該行程確切日期的最低價（來回票與兩張單程取低者）；查不到回傳 ``None``。
  拋出例外＝Google 查詢失敗（被擋、解析失敗、連線錯誤）。
- ``clock``：回傳含時區的現在時間，作為確認時間。
- ``second_opinion``：選填 ``RoundTrip -> KiwiQuote | None``，只對 Google 確認保留的行程查 Kiwi 第二意見；
  ``None``（查無結果或查詢失敗）時該行程照常以 Google 結果保留，``kiwi_`` 欄位留空。
- ``fallback``：選填 ``RoundTrip -> KiwiQuote | None``（2026-12-07 核准）：``quote`` 拋出例外時由 Kiwi 接手即時確認，
  用同一套門檻判斷；拋出例外或回傳 ``None`` 時該候選確認不到。省略時 Google 失敗的候選直接確認不到。

輸出
- ``confirm_candidates`` → ``ConfirmedOffer`` 列表（順序同輸入）。確認價的便宜 %（相對同一個一般價格）
  < 候選的 ``min_threshold_pct`` 時剔除（價格已不符）。各訂閱者自己的門檻與上限由 ``subscription_matcher`` 再比對。
  由 Kiwi 確認的行程：價格、航空公司、轉機取自 Kiwi，``google_url`` 為 ``None``（＝確認來源為 Kiwi），
  ``kiwi_`` 欄位同 Kiwi 報價，不另查第二意見。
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


def _cheap_enough(price: int, c: Candidate) -> bool:
    return discount_pct(price, c.typical_price) >= c.min_threshold_pct


def confirm_candidates(
    candidates: Iterable[Candidate], quote: Callable[[RoundTrip], "Quote | None"], clock: Callable[[], datetime],
    second_opinion: Callable[[RoundTrip], "KiwiQuote | None"] = lambda _: None,
    fallback: Callable[[RoundTrip], "KiwiQuote | None"] | None = None,
) -> list[ConfirmedOffer]:
    offers = []
    for c in candidates:
        try:
            q = quote(c.trip)
        except Exception:  # noqa: BLE001 Google 查詢失敗：由 Kiwi 接手，接手不了＝確認不到
            try:
                k = fallback(c.trip) if fallback else None
            except Exception:  # noqa: BLE001 Kiwi 也失敗＝確認不到
                continue
            if k is not None and _cheap_enough(k.price, c):
                offers.append(ConfirmedOffer(c.trip, k.price, c.typical_price, k.airlines, k.stops, "round_trip", None, clock(),
                                             kiwi_price=k.price, kiwi_url=k.url, kiwi_self_transfer=k.self_transfer))
            continue
        if q is None or not _cheap_enough(q.price, c):
            continue
        confirmed_at = clock()
        k = second_opinion(c.trip)
        offers.append(ConfirmedOffer(c.trip, q.price, c.typical_price, q.airlines, q.stops, q.ticket_type, q.google_url,
                                     confirmed_at, self_transfer=q.self_transfer, google_return_url=q.google_return_url,
                                     kiwi_price=k and k.price, kiwi_url=k and k.url, kiwi_self_transfer=k and k.self_transfer))
    return offers
