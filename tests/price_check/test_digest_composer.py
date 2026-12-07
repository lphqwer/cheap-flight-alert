from datetime import date, datetime, timezone

import pytest

from execution.price_check.services.digest_composer import compose_digest
from execution.price_check.services.itinerary_composer import RoundTrip, TripType
from execution.price_check.services.subscription_matcher import ConfirmedOffer

CONFIRMED = datetime(2026, 12, 4, 1, 25, tzinfo=timezone.utc)  # 台灣 09:25
BASE = "https://cfa.example.workers.dev/"


def offer(price, typical, city="東京", **kw):
    trip = RoundTrip(TripType("TPE,TSA", city, "KHH", "nonstop"), date(2027, 1, 10), date(2027, 1, 14), price)
    base = dict(trip=trip, price=price, typical_price=typical, airlines=("CI",), stops=0, ticket_type="round_trip",
                google_url=f"https://www.google.com/travel/flights?q={city}", confirmed_at=CONFIRMED)
    return ConfirmedOffer(**{**base, **kw})


@pytest.fixture
def full_offer():
    return offer(7500, 12000, city="大阪", airlines=("IT", "BR"), stops=1, ticket_type="two_one_way",
                 kiwi_price=7300, kiwi_url="https://www.kiwi.com/deep?x=1", self_transfer=True)


def test_digest_lists_every_required_item(make_sub, full_offer):
    d = compose_digest(make_sub(email="friend@example.com"), [full_offer], BASE, "tok+/=")
    for expected in ["2027-01-10", "2027-01-14", "5 天", "IT、BR", "轉機 1 次", "NT$7,500", "NT$12,000", "便宜 37%",
                     full_offer.google_url, "2026-12-04 09:25（台灣時間）", "NT$7,300", "https://www.kiwi.com/deep?x=1",
                     "兩張單程", "自行轉機", "托運行李", "價格與座位以訂票頁為準", "台北", "大阪", "高雄"]:
        assert expected in d.text, expected
    assert d.to == "friend@example.com"
    assert d.manage_url == "https://cfa.example.workers.dev/manage?token=tok%2B%2F%3D"
    assert d.unsubscribe_url == d.manage_url + "&action=unsubscribe"
    assert f"管理訂閱：{d.manage_url}" in d.text and f"取消訂閱：{d.unsubscribe_url}" in d.text
    assert d.headers == {"List-Unsubscribe": f"<{d.unsubscribe_url}>"}
    assert "大阪" in d.subject and "NT$7,500" in d.subject


def test_sorted_by_discount_and_plain_offer_has_no_optional_notes(make_sub):
    small, big = offer(9000, 10000, city="東京"), offer(5000, 10000, city="首爾")
    d = compose_digest(make_sub(), [small, big], BASE, "t")
    assert d.text.index("首爾") < d.text.index("東京")
    assert "直飛" in d.text and "來回票" in d.text
    for absent in ["Kiwi", "兩張單程", "自行轉機", "托運行李"]:  # CI 非廉航、沒有 Kiwi 結果
        assert absent not in d.text, absent
    assert "價格與座位以訂票頁為準" in d.text


WARNING_TAIL = "這是兩張不同的票拼成的行程，前段延誤導致趕不上後段時，航空公司不負責。"


@pytest.mark.parametrize("google_st, kiwi_st, label", [
    (True, False, "Google Flights 的票"), (True, None, "Google Flights 的票"),
    (False, True, "Kiwi 的票"), (True, True, "Google Flights 與 Kiwi 的票"),
])
def test_self_transfer_warning_names_its_source_and_appears_once(make_sub, google_st, kiwi_st, label):
    # Review r1 B-4／A-3：警告標明適用的票源，只出現一次
    o = offer(7000, 10000, kiwi_price=6900, kiwi_url="https://kiwi.com/u/a", self_transfer=google_st, kiwi_self_transfer=kiwi_st)
    text = compose_digest(make_sub(), [o], BASE, "t").text
    assert text.count("⚠ 自行轉機") == 1
    assert f"   ⚠ 自行轉機（{label}）：{WARNING_TAIL}" in text


def test_kiwi_confirmed_offer_is_labelled_and_has_no_google_link(make_sub):
    # 2026-12-07 核准：Google 報價失敗由 Kiwi 確認的行程，信中標明，不得看起來像 Google Flights 價格
    o = offer(7400, 10000, airlines=("TR",), google_url=None, kiwi_price=7400, kiwi_url="https://kiwi.com/u/k",
              kiwi_self_transfer=True)
    text = compose_digest(make_sub(), [o], BASE, "t").text
    assert "確認來源：Kiwi（Google Flights 本輪無法查詢，價格為 Kiwi 報價）" in text
    assert "Kiwi 訂票：https://kiwi.com/u/k" in text and text.count("https://kiwi.com/u/k") == 1  # 不重複附第二意見
    assert "Google Flights：" not in text and "Kiwi：NT$" not in text
    assert "NT$7,400" in text and "⚠ 自行轉機（Kiwi 的票）" in text


def test_lcc_note_only_for_low_cost_carriers(make_sub):
    assert "托運行李" in compose_digest(make_sub(), [offer(5000, 10000, airlines=("MM",))], BASE, "t").text


def test_empty_offers_rejected(make_sub):
    with pytest.raises(ValueError):
        compose_digest(make_sub(), [], BASE, "t")


def test_two_one_way_tickets_list_a_google_link_for_each(make_sub):
    o = offer(7000, 10000, ticket_type="two_one_way", google_url="https://g/out", google_return_url="https://g/back")
    text = compose_digest(make_sub(), [o], BASE, "t").text
    assert "Google Flights（去程）：https://g/out" in text and "Google Flights（回程）：https://g/back" in text
