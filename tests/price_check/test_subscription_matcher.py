from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest

from execution.price_check.services.itinerary_composer import RoundTrip, TripType
from execution.price_check.services.subscription_matcher import ConfirmedOffer, Notification, match_offers

UTC = timezone.utc
NOW = datetime(2026, 12, 4, 1, 30, tzinfo=UTC)  # 台灣 12/4 09:30
TT = TripType("TPE,TSA", "東京", "KHH", "nonstop")


def offer(price=7000, typical=10000, tt=TT, depart=date(2027, 1, 10), days=3):
    trip = RoundTrip(tt, depart, depart + timedelta(days=days - 1), price)
    return ConfirmedOffer(trip=trip, price=price, typical_price=typical, airlines=("CI",), stops=0, ticket_type="round_trip",
                          google_url="https://g/1", confirmed_at=NOW)


@pytest.fixture
def sub(make_sub):
    return make_sub(origins=("TPE,TSA", "KHH"), countries=("日本",), cities=(), anytime=False,
                    date_ranges=((date(2027, 1, 1), date(2027, 1, 31)),), min_days=3, max_days=5, threshold_pct=20, price_cap=8000)


def test_offer_matching_everything_is_included(sub, destinations):
    o = offer()
    assert match_offers(sub, [o], destinations, [], NOW) == [o]


@pytest.mark.parametrize("bad", [
    offer(price=7900, typical=9800),  # 便宜 19.4% < 門檻 20%，未超過上限
    offer(price=8500, typical=20000),  # 超過上限 8000
    offer(depart=date(2027, 1, 30)),  # 回程 2/1 超出日期區間
    offer(days=6),  # 天數不符
    offer(tt=TripType("TPE,TSA", "東京", "KHH", "one_stop")),  # 轉機類別不符
    offer(tt=TripType("TPE,TSA", "首爾", "KHH", "nonstop")),  # 目的地不符
    offer(tt=TripType("TPE,TSA", "東京", "RMQ", "nonstop")),  # 回程地不在出發地內
    offer(tt=TripType("RMQ", "東京", "KHH", "nonstop")),  # 出發地不符
], ids=["threshold", "cap", "dates", "days", "stops", "destination", "return-origin", "origin"])
def test_any_failed_condition_excludes(sub, destinations, bad):
    assert match_offers(sub, [bad], destinations, [], NOW) == []


def test_no_cap_and_inactive_subscription(sub, destinations):
    o = offer(price=9000, typical=20000)
    assert match_offers(replace(sub, price_cap=None), [o], destinations, [], NOW) == [o]
    assert match_offers(replace(sub, status="unsubscribed"), [offer()], destinations, [], NOW) == []


def test_already_sent_needs_5_percent_lower_than_last_sent_price(sub, destinations):
    key = offer().trip.key
    history = [Notification(1, key, 9000, NOW - timedelta(days=3)), Notification(1, key, 7000, NOW - timedelta(days=2)),
               Notification(2, offer(price=6000).trip.key, 99999, NOW - timedelta(days=1))]
    assert match_offers(sub, [offer(price=6700)], destinations, history, NOW) == []  # 只低 4.3%
    assert len(match_offers(sub, [offer(price=6650)], destinations, history, NOW)) == 1  # 剛好低 5%
    assert len(match_offers(sub, [offer(price=6000)], destinations, history, NOW)) == 1  # 別人的紀錄不影響


def test_two_digests_today_stops_further_digests(sub, destinations):
    other = "TPE,TSA|大阪|KHH|2027-01-02|2027-01-04|nonstop"
    morning = datetime(2026, 12, 3, 17, 0, tzinfo=UTC)  # 台灣 12/4 01:00
    late_yesterday = datetime(2026, 12, 3, 15, 30, tzinfo=UTC)  # 台灣 12/3 23:30
    one_digest_two_rows = [Notification(1, other, 1, morning), Notification(1, other + "x", 1, morning),
                           Notification(1, other + "y", 1, late_yesterday)]
    assert len(match_offers(sub, [offer()], destinations, one_digest_two_rows, NOW)) == 1
    two_digests = one_digest_two_rows + [Notification(1, other + "z", 1, NOW - timedelta(minutes=5))]
    assert match_offers(sub, [offer()], destinations, two_digests, NOW) == []
