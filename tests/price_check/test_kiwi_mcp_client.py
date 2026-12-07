import json
from datetime import date
from pathlib import Path

import pytest

from execution.price_check.integrations.kiwi_mcp_client import KiwiError, KiwiMcpClient, KiwiQuote

FIXTURES = Path(__file__).parent / "fixtures"


def _body(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))["structured_content"]


ROUND = _body("kiwi_search_flight_roundtrip.json")  # TPE→NRT 12/25~12/30 直飛，最低 8292 TR
RANGE = _body("kiwi_search_flight_oneway_range.json")  # TPE,TSA→NRT,HND 單程 2027-01-11~17 直飛，15 筆
SELF = _body("kiwi_search_flight_self_transfer.json")  # KHH→PRG 3/10~3/20 一次轉機，最低 52818
SELF_STRICT = _body("kiwi_search_flight_self_transfer_disallowed.json")  # 同上 allow_self_transfer=false：0 筆


class FakeCall:
    def __init__(self, *bodies):
        self.bodies, self.args = list(bodies), []

    def __call__(self, args):
        self.args.append(args)
        return self.bodies.pop(0)


def _client(call, sleeps=None):
    return KiwiMcpClient(call=call, sleep=(sleeps.append if sleeps is not None else lambda _: None), log=lambda _: None)


def test_quote_returns_cheapest_round_trip_price_and_link():
    call = FakeCall(ROUND)
    q = _client(call).quote("TPE", "NRT", "TPE", date(2026, 12, 25), date(2026, 12, 30), "nonstop")
    assert q == KiwiQuote(8292, "https://kiwi.com/u/vdcktntg4g", False, ("TR",), 0)
    assert call.args == [{"flyFrom": "TPE", "flyTo": "NRT", "departureDate": "25/12/2026", "returnDate": "30/12/2026",
                          "max_sector_stopovers": 0, "currency": "TWD", "locale": "en", "adults": 1, "cabinClass": "M"}]


def test_quote_marks_self_transfer_when_cheapest_disappears_without_self_transfer():
    call = FakeCall(SELF, SELF_STRICT)
    sleeps = []
    q = _client(call, sleeps).quote("KHH", "PRG", "KHH", date(2027, 3, 10), date(2027, 3, 20), "one_stop")
    assert q == KiwiQuote(52818, "https://kiwi.com/u/r65mc4g38u", True, ("TW", "KE", "VJ"), 1)
    assert call.args[1]["allow_self_transfer"] is False and call.args[1]["max_sector_stopovers"] == 1
    assert sleeps == [1.0]  # 兩次呼叫之間有間隔


def test_quote_with_stops_is_not_self_transfer_when_still_offered_on_one_ticket():
    q = _client(FakeCall(SELF, SELF)).quote("KHH", "PRG", "KHH", date(2027, 3, 10), date(2027, 3, 20), "one_stop")
    assert q.self_transfer is False


def test_quote_none_when_no_itineraries_or_open_jaw():
    assert _client(FakeCall(SELF_STRICT)).quote("KHH", "PRG", "KHH", date(2027, 3, 10), date(2027, 3, 20), "one_stop") is None
    call = FakeCall()
    assert _client(call).quote("TPE,TSA", "NRT,HND", "KHH", date(2027, 1, 10), date(2027, 1, 14), "nonstop") is None
    assert call.args == []  # 開口行程不查


def test_quote_reports_airlines_and_stops_for_kiwi_confirmation():
    nonstop = _client(FakeCall(ROUND)).quote("TPE", "NRT", "TPE", date(2026, 12, 25), date(2026, 12, 30), "nonstop")
    assert (nonstop.airlines, nonstop.stops) == (("TR",), 0)
    one = _client(FakeCall(SELF, SELF_STRICT)).quote("KHH", "PRG", "KHH", date(2027, 3, 10), date(2027, 3, 20), "one_stop")
    assert (one.airlines, one.stops) == (("TW", "KE", "VJ"), 1)


def test_quote_ignores_itineraries_on_other_dates():
    # Review r1 B-2：回應的去回日期與查詢不符時不可附上其訂票連結（fixture 為 12/25~12/30）
    for depart, back in [(date(2027, 1, 10), date(2027, 1, 12)), (date(2026, 12, 25), date(2026, 12, 31))]:
        assert _client(FakeCall(ROUND)).quote("TPE", "NRT", "TPE", depart, back, "nonstop") is None


def test_call_exception_is_retried_then_raised():
    # 2026-12-07 正式輪：備援掃描第 1000 多次呼叫連線中斷，整輪失敗
    class Flaky(FakeCall):
        def __call__(self, args):
            body = super().__call__(args)
            if isinstance(body, Exception):
                raise body
            return body

    sleeps = []
    q = _client(Flaky(OSError("reset"), ROUND), sleeps).quote("TPE", "NRT", "TPE", date(2026, 12, 25), date(2026, 12, 30), "nonstop")
    assert q.price == 8292 and sleeps == [5]
    with pytest.raises(OSError):
        _client(Flaky(*[OSError("down")] * 3)).quote("TPE", "NRT", "TPE", date(2026, 12, 25), date(2026, 12, 30), "nonstop")


def test_error_response_raises():
    with pytest.raises(KiwiError):
        _client(FakeCall({**ROUND, "error": "rate limited"})).quote("TPE", "NRT", "TPE", date(2026, 12, 25), date(2026, 12, 30), "nonstop")


def test_scan_takes_daily_minimum_in_seven_day_windows():
    empty = {**RANGE, "itineraries": []}
    call = FakeCall(RANGE, empty)
    prices = _client(call).scan("TPE,TSA", "NRT,HND", "nonstop", date(2027, 1, 11), date(2027, 1, 20))
    assert [(a["departureDate"], a["departureDateTo"]) for a in call.args] == [("11/01/2027", "17/01/2027"), ("18/01/2027", "20/01/2027")]
    assert call.args[0]["flyFrom"] == "TPE,TSA" and call.args[0]["max_sector_stopovers"] == 0 and "returnDate" not in call.args[0]
    expected = {}
    for i in RANGE["itineraries"]:
        d = date.fromisoformat(i["outbound"]["departureTime"][:10])
        expected[d] = min(expected.get(d, 10**9), round(i["price"]))
    assert prices == expected and min(prices.values()) == 6235
    assert set(prices) == {date(2027, 1, d) for d in range(12, 18)}  # 01-11 不在前 15 名：缺價，不補
