from execution.price_check.services.route_planner import Leg, expand_cities, plan_legs


def test_only_active_subscriptions_produce_legs(make_sub, destinations):
    subs = [make_sub(cities=("東京",)), *(make_sub(status=s, cities=("大阪",)) for s in ("pending", "disabled", "unsubscribed"))]
    assert plan_legs(subs, destinations) == [Leg("TPE,TSA", "東京", "nonstop", "outbound"), Leg("東京", "TPE,TSA", "nonstop", "return")]


def test_country_expands_to_enabled_cities_only(make_sub, destinations):
    sub = make_sub(countries=("日本",), cities=("首爾",))
    assert expand_cities(sub, destinations) == {"東京", "大阪", "首爾"}  # 札幌 停用


def test_multiple_origins_cover_a_out_b_back_and_stops_are_separate(make_sub, destinations):
    subs = [make_sub(origins=("TPE,TSA", "KHH")), make_sub(id=2, stops="one_stop")]
    legs = set(plan_legs(subs, destinations))
    assert legs == {
        Leg("TPE,TSA", "東京", "nonstop", "outbound"), Leg("KHH", "東京", "nonstop", "outbound"),
        Leg("東京", "TPE,TSA", "nonstop", "return"), Leg("東京", "KHH", "nonstop", "return"),
        Leg("TPE,TSA", "東京", "one_stop", "outbound"), Leg("東京", "TPE,TSA", "one_stop", "return"),
    }
