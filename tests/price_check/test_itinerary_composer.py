from datetime import date, timedelta

from execution.price_check.services.itinerary_composer import (
    RoundTrip, TripType, add_months, compose_round_trips, date_windows, fits_dates, trips_for_subscription,
)
from execution.price_check.services.route_planner import Leg

TODAY = date(2026, 12, 4)


def flat(start, n, price):
    return {start + timedelta(days=i): price for i in range(n)}


def test_composes_each_day_count_with_summed_price(make_sub, destinations):
    sub = make_sub(min_days=3, max_days=4)
    cals = {Leg("TPE,TSA", "東京", "nonstop", "outbound"): {date(2027, 1, 10): 3000},
            Leg("東京", "TPE,TSA", "nonstop", "return"): {date(2027, 1, 11): 1, date(2027, 1, 12): 2500, date(2027, 1, 13): 2000}}
    trips = compose_round_trips([sub], destinations, cals, TODAY)
    tt = TripType("TPE,TSA", "東京", "TPE,TSA", "nonstop")
    assert trips == [RoundTrip(tt, date(2027, 1, 10), date(2027, 1, 12), 5500),
                     RoundTrip(tt, date(2027, 1, 10), date(2027, 1, 13), 5000)]
    assert [t.days for t in trips] == [3, 4]
    assert trips[0].key == "TPE,TSA|東京|TPE,TSA|2027-01-10|2027-01-12|nonstop"


def test_multiple_origins_compose_a_out_b_back(make_sub, destinations):
    sub = make_sub(origins=("TPE,TSA", "KHH"))
    d = date(2027, 1, 10)
    cals = {Leg("TPE,TSA", "東京", "nonstop", "outbound"): {d: 3000}, Leg("東京", "KHH", "nonstop", "return"): {d + timedelta(days=2): 2000}}
    trips = compose_round_trips([sub], destinations, cals, TODAY)
    assert [(t.trip_type, t.price) for t in trips] == [(TripType("TPE,TSA", "東京", "KHH", "nonstop"), 5000)]


def test_anytime_means_next_12_months(make_sub, destinations):
    assert date_windows(make_sub(anytime=True), TODAY) == [(TODAY, date(2027, 12, 4))]
    assert add_months(date(2027, 2, 28), 12) == date(2028, 2, 28)
    assert add_months(date(2028, 2, 29), 12) == date(2029, 2, 28)
    sub = make_sub(anytime=True)
    cals = {Leg("TPE,TSA", "東京", "nonstop", "outbound"): flat(TODAY - timedelta(days=5), 400, 1000),
            Leg("東京", "TPE,TSA", "nonstop", "return"): flat(TODAY - timedelta(days=5), 400, 1000)}
    trips = compose_round_trips([sub], destinations, cals, TODAY)
    assert min(t.depart for t in trips) == TODAY
    assert max(t.return_date for t in trips) == date(2027, 12, 4)


def test_depart_and_return_must_fall_in_the_same_window(make_sub):
    sub = make_sub(anytime=False, date_ranges=((date(2027, 1, 1), date(2027, 1, 10)), (date(2027, 2, 1), date(2027, 2, 10))))
    windows = date_windows(sub, TODAY)
    assert fits_dates(windows, date(2027, 1, 8), date(2027, 1, 10))
    assert fits_dates(windows, date(2027, 2, 1), date(2027, 2, 3))
    assert not fits_dates(windows, date(2027, 1, 9), date(2027, 2, 2))  # 跨兩段
    assert not fits_dates(windows, date(2027, 1, 9), date(2027, 1, 11))  # 回程超出


def test_trips_for_subscription_keeps_only_same_window_trips_A1(make_sub, destinations):
    sub = make_sub(anytime=False, date_ranges=((date(2027, 1, 1), date(2027, 1, 2)), (date(2027, 1, 3), date(2027, 1, 4))))
    cals = {Leg("TPE,TSA", "東京", "nonstop", "outbound"): {date(2027, 1, 1): 3000}, Leg("東京", "TPE,TSA", "nonstop", "return"): {date(2027, 1, 3): 2000}}
    trips = compose_round_trips([sub], destinations, cals, TODAY)
    assert len(trips) == 1  # 一般價格樣本仍含跨區間組合
    assert trips_for_subscription(sub, trips, destinations, TODAY) == []


def test_trips_for_subscription_filters_by_subscriber_conditions(make_sub, destinations):
    sub = make_sub(anytime=False, date_ranges=((date(2027, 1, 1), date(2027, 1, 31)),), min_days=3, max_days=4)
    other = make_sub(id=2, cities=("大阪",), min_days=3, max_days=5)
    d = date(2027, 1, 10)
    cals = {Leg(a, b, "nonstop", direction): {d + timedelta(days=i): 1000 for i in range(30)}
            for c in ("東京", "大阪") for a, b, direction in (("TPE,TSA", c, "outbound"), (c, "TPE,TSA", "return"))}
    trips = compose_round_trips([sub, other], destinations, cals, TODAY)
    mine = trips_for_subscription(sub, trips, destinations, TODAY)
    assert mine and all(t.trip_type.city == "東京" and 3 <= t.days <= 4 and t.return_date <= date(2027, 1, 31) for t in mine)
    assert len(mine) < len(trips)
