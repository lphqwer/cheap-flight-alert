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


def test_self_transfer_flag_reaches_the_offer_and_the_digest(make_sub):
    from execution.price_check.services.digest_composer import compose_digest

    q = Quote(7500, ("IT",), 0, "two_one_way", "https://g/out", "https://g/back", self_transfer=True)
    offers = confirm_candidates([cand(1)], lambda _: q, lambda: AT)
    assert offers[0].self_transfer is True
    assert "自行轉機" in compose_digest(make_sub(), offers, "https://s", "t").text
