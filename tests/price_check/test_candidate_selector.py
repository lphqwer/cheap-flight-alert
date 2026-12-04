from datetime import date, timedelta

from execution.price_check.services.candidate_selector import select_candidates
from execution.price_check.services.itinerary_composer import RoundTrip, TripType, compose_round_trips
from execution.price_check.services.route_planner import Destination, plan_legs
from execution.price_check.services.typical_price_calculator import typical_key, typical_prices

TODAY = date(2026, 12, 4)
TT = TripType("TPE,TSA", "東京", "TPE,TSA", "nonstop")


def trip(day, price, tt=TT):
    d = date(2027, 1, day)
    return RoundTrip(tt, d, d + timedelta(days=2), price)


def test_never_seen_route_yields_typical_and_candidates_from_one_calendar(make_sub, destinations):
    sub = make_sub(countries=("韓國",), cities=(), min_days=3, max_days=3)
    legs = plan_legs([sub], destinations)
    calendars = {leg: {TODAY + timedelta(days=i): 5000 for i in range(366)} for leg in legs}
    dip = date(2027, 3, 10)
    calendars[legs[0]][dip] = 2000  # 首爾或釜山的某個去程
    trips = compose_round_trips([sub], destinations, calendars, TODAY)
    cands = select_candidates(trips, typical_prices(trips), [sub], destinations, TODAY)
    assert [(c.trip.depart, c.trip.price, c.typical_price, c.discount_pct) for c in cands] == [(dip, 7000, 10000, 30)]


def test_month_with_fewer_than_7_priced_dates_yields_no_candidates(make_sub, destinations):
    sub = make_sub()
    legs = plan_legs([sub], destinations)
    calendars = {leg: {date(2027, 1, d): (1000 if d == 1 else 5000) for d in range(1, 9)} for leg in legs}
    trips = compose_round_trips([sub], destinations, calendars, TODAY)  # 1 月只有 6 個去程日期可組成 3 天
    assert len(trips) == 6
    assert select_candidates(trips, typical_prices(trips), [sub], destinations, TODAY) == []


def test_threshold_is_lowest_among_watchers_only(make_sub, destinations):
    subs = [make_sub(id=1, threshold_pct=30), make_sub(id=2, threshold_pct=20),
            make_sub(id=3, threshold_pct=10, cities=("大阪",)),  # 沒關注東京
            make_sub(id=4, threshold_pct=10, status="pending")]
    trips = [trip(1, 7500), trip(2, 8000), trip(3, 8500)]  # 便宜 25%、20%、15%
    typical = {typical_key(trips[0]): 10000}
    cands = select_candidates(trips, typical, subs, destinations, TODAY)
    assert [c.trip.price for c in cands] == [7500, 8000]


def test_trip_outside_every_watchers_dates_or_days_is_not_a_candidate(make_sub, destinations):
    subs = [make_sub(anytime=False, date_ranges=((date(2027, 2, 1), date(2027, 2, 28)),)), make_sub(id=2, min_days=4, max_days=5)]
    trips = [trip(1, 1000)]
    assert select_candidates(trips, {typical_key(trips[0]): 10000}, subs, destinations, TODAY) == []


def test_sorted_by_discount_and_capped_at_100(make_sub, destinations):
    tts = [TripType("TPE,TSA", f"城市{i}", "TPE,TSA", "nonstop") for i in range(150)]
    trips = [trip(1, 5000 + i * 10, tt) for i, tt in enumerate(tts)]
    typical = {typical_key(t): 10000 for t in trips}
    sub = make_sub(cities=tuple(tt.city for tt in tts), threshold_pct=10)
    dests = [Destination("X", tt.city, "XXX") for tt in tts]
    cands = select_candidates(trips, typical, [sub], dests, TODAY)
    assert len(cands) == 100
    assert [c.trip.price for c in cands] == [5000 + i * 10 for i in range(100)]
