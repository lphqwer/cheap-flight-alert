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
    cands = select_candidates(trips, typical_prices(trips), [sub], destinations)
    assert [(c.trip.depart, c.trip.price, c.typical_price, c.discount_pct) for c in cands] == [(dip, 7000, 10000, 30)]


def test_month_with_fewer_than_7_priced_dates_yields_no_candidates(make_sub, destinations):
    sub = make_sub()
    legs = plan_legs([sub], destinations)
    calendars = {leg: {date(2027, 1, d): (1000 if d == 1 else 5000) for d in range(1, 9)} for leg in legs}
    trips = compose_round_trips([sub], destinations, calendars, TODAY)  # 1 月只有 6 個去程日期可組成 3 天
    assert len(trips) == 6
    assert select_candidates(trips, typical_prices(trips), [sub], destinations) == []


def test_threshold_is_lowest_among_watchers_only(make_sub, destinations):
    subs = [make_sub(id=1, threshold_pct=30), make_sub(id=2, threshold_pct=20),
            make_sub(id=3, threshold_pct=10, cities=("大阪",)),  # 沒關注東京
            make_sub(id=4, threshold_pct=10, status="pending")]
    trips = [trip(1, 7500), trip(2, 8000), trip(3, 8500)]  # 便宜 25%、20%、15%
    typical = {typical_key(trips[0]): 10000}
    cands = select_candidates(trips, typical, subs, destinations)
    assert [(c.trip.price, c.min_threshold_pct) for c in cands] == [(7500, 20), (8000, 20)]  # 即時確認沿用此門檻


def test_trip_outside_every_watchers_day_range_is_not_a_candidate(make_sub, destinations):
    subs = [make_sub(min_days=4, max_days=5)]  # 天數屬於行程類型
    trips = [trip(1, 1000)]
    assert select_candidates(trips, {typical_key(trips[0]): 10000}, subs, destinations) == []


def test_sorted_by_discount_and_capped_at_15(make_sub, destinations):
    # 2026-12-07 核准：每輪最多 15 個候選
    tts = [TripType("TPE,TSA", f"城市{i}", "TPE,TSA", "nonstop") for i in range(150)]
    trips = [trip(1, 5000 + i * 10, tt) for i, tt in enumerate(tts)]
    typical = {typical_key(t): 10000 for t in trips}
    sub = make_sub(cities=tuple(tt.city for tt in tts), threshold_pct=10)
    dests = [Destination("X", tt.city, "XXX") for tt in tts]
    cands = select_candidates(trips, typical, [sub], dests)
    assert [c.trip.price for c in cands] == [5000 + i * 10 for i in range(15)]


def test_at_most_5_per_city_and_the_rest_goes_to_other_cities(make_sub):
    # 2026-12-07 核准：同一目的地城市最多 5 個（出發地、回程地、日期不同都算同一城市），名額讓給其他城市
    tyo = [TripType(o, "TYO", r, "nonstop") for o, r in [("TPE,TSA", "TPE,TSA"), ("KHH", "KHH"), ("TPE,TSA", "KHH")]]
    tokyo = [trip(d, 5000 + d, tyo[d % 3]) for d in range(1, 13)]  # 12 個，便宜 % 全部最高
    bkk = [trip(d, 6000 + d, TripType("TPE,TSA", "BKK", "TPE,TSA", "nonstop")) for d in range(1, 5)]  # 4 個
    par = [trip(d, 7000 + d, TripType("TPE,TSA", "PAR", "TPE,TSA", "nonstop")) for d in range(1, 4)]  # 3 個
    trips = tokyo + bkk + par
    typical = {typical_key(t): 10000 for t in trips}
    sub = make_sub(origins=("TPE,TSA", "KHH"), cities=("TYO", "BKK", "PAR"), threshold_pct=10)
    dests = [Destination("X", c, "XXX") for c in ("TYO", "BKK", "PAR")]
    cands = select_candidates(trips, typical, [sub], dests)
    assert [c.trip.price for c in cands] == [5001, 5002, 5003, 5004, 5005, 6001, 6002, 6003, 6004, 7001, 7002, 7003]


def test_city_cap_still_fills_up_to_15_from_other_cities(make_sub):
    cities = [f"C{i}" for i in range(4)]
    trips = [trip(d, 5000 + i * 100 + d, TripType("TPE,TSA", c, "TPE,TSA", "nonstop")) for i, c in enumerate(cities) for d in range(1, 9)]
    typical = {typical_key(t): 10000 for t in trips}
    sub = make_sub(cities=tuple(cities), threshold_pct=10)
    cands = select_candidates(trips, typical, [sub], [Destination("X", c, "XXX") for c in cities])
    assert len(cands) == 15 and [sum(c.trip.trip_type.city == x for c in cands) for x in cities] == [5, 5, 5, 0]


def test_exactly_meeting_threshold_is_selected_B1(make_sub, destinations):
    trips = [trip(1, 7100)] + [trip(d, 10000) for d in range(2, 8)]
    cands = select_candidates(trips, typical_prices(trips), [make_sub(threshold_pct=29)], destinations)
    assert [c.trip.price for c in cands] == [7100]


def test_unrounded_median_decides_threshold_B2(make_sub, destinations):
    trips = [trip(d, p) for d, p in enumerate([8000, 9999, 9999, 9999, 10000, 10000, 10000, 10000], 1)]
    assert select_candidates(trips, typical_prices(trips), [make_sub(threshold_pct=20)], destinations) == []


def test_narrow_window_still_gets_typical_from_whole_month_A1(make_sub, destinations):
    # 辨別測試：若組合只產生訂閱區間內的行程，1 月只有 3 個日期，無一般價格也無候選
    sub = make_sub(anytime=False, date_ranges=((date(2027, 1, 10), date(2027, 1, 14)),))
    legs = plan_legs([sub], destinations)
    calendars = {leg: {date(2027, 1, d): 5000 for d in range(1, 32)} for leg in legs}
    calendars[legs[0]][date(2027, 1, 11)] = 2000
    trips = compose_round_trips([sub], destinations, calendars, TODAY)
    cands = select_candidates(trips, typical_prices(trips), [sub], destinations)
    assert [(c.trip.depart, c.trip.return_date) for c in cands] == [(date(2027, 1, 11), date(2027, 1, 13))]



def test_threshold_is_lowest_of_trip_type_watchers_regardless_of_dates_A2(make_sub, destinations):
    # Spec 第 5 步：關注此「行程類型」者的最低門檻；日期區間留到第 7 步比對
    subs = [make_sub(id=1, threshold_pct=10, anytime=False, date_ranges=((date(2027, 3, 1), date(2027, 3, 31)),)),
            make_sub(id=2, threshold_pct=20, anytime=False, date_ranges=((date(2027, 1, 1), date(2027, 1, 31)),))]
    trips = [trip(1, 8500)]  # 1 月、便宜 15%
    cands = select_candidates(trips, {typical_key(trips[0]): 10000}, subs, destinations)
    assert [c.trip.price for c in cands] == [8500]
