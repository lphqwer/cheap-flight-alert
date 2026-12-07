from datetime import date, datetime, timedelta, timezone

from execution.price_check.integrations.google_flights_client import Quote
from execution.price_check.services.candidate_selector import Candidate
from execution.price_check.services.itinerary_composer import RoundTrip, TripType
from execution.price_check.services.live_price_confirmer import confirm_candidates

TT = TripType("TPE,TSA", "東京", "KHH", "nonstop")
AT = datetime(2026, 12, 7, 1, 20, tzinfo=timezone.utc)


def cand(day, price=7000, typical=10000, threshold=20):
    d = date(2027, 1, day)
    return Candidate(RoundTrip(TT, d, d + timedelta(days=4), price), typical, threshold)


def test_keeps_only_candidates_still_found_and_still_cheap_enough():
    quotes = {
        1: Quote(7500, ("IT",), 0, "two_one_way", "https://g/out", "https://g/back"),  # 便宜 25% ≥ 20%：保留
        2: None,  # 查不到：剔除
        3: Quote(8100, ("BR",), 0, "round_trip", "https://g/rt"),  # 只便宜 19%：價格已不符，剔除
        4: Quote(8000, ("BR",), 0, "round_trip", "https://g/rt4"),  # 剛好 20%：保留
    }
    asked = []

    def quote(trip):
        asked.append(trip)
        return quotes[trip.depart.day]

    offers = confirm_candidates([cand(1), cand(2), cand(3), cand(4)], quote, lambda: AT)
    assert len(asked) == 4
    assert [(o.trip.depart.day, o.price, o.typical_price, o.ticket_type, o.airlines) for o in offers] == [
        (1, 7500, 10000, "two_one_way", ("IT",)), (4, 8000, 10000, "round_trip", ("BR",))]
    first = offers[0]
    assert (first.google_url, first.google_return_url, first.confirmed_at, first.stops) == ("https://g/out", "https://g/back", AT, 0)
    assert first.trip == cand(1).trip  # 行程類型與日期沿用候選


def test_kiwi_second_opinion_is_attached_only_to_kept_offers():
    from execution.price_check.integrations.kiwi_mcp_client import KiwiQuote

    quotes = {1: Quote(7500, ("IT",), 0, "round_trip", "https://g/1"), 2: None, 3: Quote(7600, ("IT",), 0, "round_trip", "https://g/3")}
    kiwi = {1: KiwiQuote(7300, "https://kiwi.com/u/a", True), 3: None}  # 3：Kiwi 查無結果或失敗
    asked = []

    def second(trip):
        asked.append(trip.depart.day)
        return kiwi[trip.depart.day]

    offers = confirm_candidates([cand(1), cand(2), cand(3)], lambda t: quotes[t.depart.day], lambda: AT, second)
    assert asked == [1, 3]  # 確認不到的行程不查 Kiwi
    assert [(o.price, o.kiwi_price, o.kiwi_url, o.kiwi_self_transfer) for o in offers] == [
        (7500, 7300, "https://kiwi.com/u/a", True), (7600, None, None, None)]  # 沒有 Kiwi 結果照常以 Google 保留


def test_google_quote_error_falls_back_to_kiwi_confirmation_with_the_same_threshold():
    # 2026-12-07 核准：Google 報價拋錯時由 Kiwi 接手即時確認
    from execution.price_check.integrations.kiwi_mcp_client import KiwiQuote

    def quote(trip):
        if trip.depart.day == 5:
            return Quote(7500, ("BR",), 0, "round_trip", "https://g/5")  # Google 正常：不走 Kiwi 接手
        raise RuntimeError("blocked")

    kiwi = {1: KiwiQuote(7400, "https://kiwi.com/u/1", True, ("TR", "MM"), 1),
            2: KiwiQuote(8100, "https://kiwi.com/u/2", False, ("TR",), 0),  # 只便宜 19%：不符門檻
            3: None}  # Kiwi 查無

    def fallback(trip):
        if trip.depart.day == 4:
            raise ConnectionError("kiwi down")  # Kiwi 也失敗
        return kiwi[trip.depart.day]

    asked = []
    offers = confirm_candidates([cand(d) for d in (1, 2, 3, 4, 5)], quote, lambda: AT,
                                lambda t: asked.append(t.depart.day), fallback)
    assert [(o.trip.depart.day, o.price, o.airlines, o.stops, o.ticket_type, o.google_url, o.kiwi_price, o.kiwi_url,
             o.kiwi_self_transfer, o.self_transfer, o.confirmed_at) for o in offers] == [
        (1, 7400, ("TR", "MM"), 1, "round_trip", None, 7400, "https://kiwi.com/u/1", True, False, AT),
        (5, 7500, ("BR",), 0, "round_trip", "https://g/5", None, None, None, False, AT)]
    assert asked == [5]  # Kiwi 確認的行程不再查第二意見


def test_google_quote_error_without_fallback_drops_the_candidate():
    def quote(_):
        raise RuntimeError("blocked")

    assert confirm_candidates([cand(1)], quote, lambda: AT) == []


def test_self_transfer_flag_reaches_the_offer_and_the_digest(make_sub):
    from execution.price_check.services.digest_composer import compose_digest

    q = Quote(7500, ("IT",), 0, "two_one_way", "https://g/out", "https://g/back", self_transfer=True)
    offers = confirm_candidates([cand(1)], lambda _: q, lambda: AT)
    assert offers[0].self_transfer is True
    assert "自行轉機" in compose_digest(make_sub(), offers, "https://s", "t").text
