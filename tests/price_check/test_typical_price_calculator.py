from datetime import date

from execution.price_check.services.itinerary_composer import RoundTrip, TripType
from execution.price_check.services.typical_price_calculator import discount_pct, typical_key, typical_prices

TT = TripType("TPE,TSA", "東京", "TPE,TSA", "nonstop")


def trips_in(month, prices, tt=TT, days=3):
    return [RoundTrip(tt, date(2027, month, i + 1), date(2027, month, i + days), p) for i, p in enumerate(prices)]


def test_median_per_trip_type_days_and_depart_month():
    jan = trips_in(1, [100, 200, 300, 400, 500, 600, 700])  # 中位數 400
    feb = trips_in(2, [10, 20, 30, 40, 50, 60, 70, 80])  # 偶數個：45
    other_stops = trips_in(1, [9] * 7, tt=TripType("TPE,TSA", "東京", "TPE,TSA", "one_stop"))
    other_days = trips_in(1, [8] * 7, days=4)
    result = typical_prices(jan + feb + other_stops + other_days)
    assert result[typical_key(jan[0])] == 400
    assert result[typical_key(feb[0])] == 45
    assert result[typical_key(other_stops[0])] == 9
    assert result[typical_key(other_days[0])] == 8
    assert typical_key(jan[0]) == (TT, 3, "2027-01")


def test_month_with_fewer_than_7_priced_dates_has_no_typical_price():
    assert typical_prices(trips_in(1, [100] * 6)) == {}


def test_discount_pct():
    assert discount_pct(8000, 10000) == 20
    assert discount_pct(12000, 10000) == -20


def test_median_keeps_precision_A4():
    jan = trips_in(1, [800, 999, 1000, 1001, 1002, 1003, 1004, 1005])
    assert typical_prices(jan)[typical_key(jan[0])] == 1001.5


def test_discount_is_exact_at_threshold_A5_B1():
    assert discount_pct(710, 1000) == 29
