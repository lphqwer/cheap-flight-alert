import json
from datetime import date
from pathlib import Path

import pytest
from fli.models import FlightResult
from fli.search import SearchDates, SearchFlights
from fli.search.dates import DatePrice, _DateOutcome
from fli.search.exceptions import SearchClientError

from execution.price_check.integrations.google_flights_client import CountingSearchDates, GoogleFlightsClient, Quote

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


DATES = [DatePrice.model_validate(d) for d in _load("fli_search_dates_oneway.json")]  # TPE→NRT 2026-12-25 起 14 天
OUT = [FlightResult.model_validate(f) for f in _load("fli_search_flights_oneway_out.json")]  # 2027-01-13 最低 6913 GK
BACK = [FlightResult.model_validate(f) for f in _load("fli_search_flights_oneway_back.json")]  # 2027-01-17 最低 4197 GK
ROUND = [tuple(FlightResult.model_validate(f) for f in c) for c in _load("fli_search_flights_roundtrip.json")]  # 最低 11109


class FakeDates(SearchDates):
    def __init__(self, results):
        super().__init__()
        self.results, self.calls = list(results), []

    def search(self, filters, currency=None, language=None, country=None):
        seg = filters.flight_segments[0]
        self.calls.append(([a.name for a, _ in seg.departure_airport], [a.name for a, _ in seg.arrival_airport],
                           filters.stops.name, filters.from_date, filters.to_date, currency))
        return self.results.pop(0)


class FakeFlights(SearchFlights):
    def __init__(self, round_trip, out, back):
        super().__init__()
        self.answers, self.calls = {"ROUND_TRIP": round_trip, "OUT": out, "BACK": back}, []

    def search(self, filters, top_n=5, currency=None, language=None, country=None):
        segs = filters.flight_segments
        kind = filters.trip_type.name if len(segs) == 2 else ("OUT" if segs[0].departure_airport[0][0].name == "TPE" else "BACK")
        self.calls.append((kind, [s.travel_date for s in segs], filters.stops.name, filters.sort_by.name))
        return self.answers[kind]


def make(dates=(), flights=None):
    sleeps, log = [], []
    client = GoogleFlightsClient(dates=FakeDates(dates), flights=flights or FakeFlights(None, None, None),
                                 sleep=sleeps.append, pause_s=4, log=log.append)
    return client, sleeps, log


def test_scan_splits_a_year_into_chunks_fli_accepts_and_merges_daily_prices():
    start = date(2026, 12, 7)
    end = date(2027, 12, 7)  # 366 天，fli 每次最多 93 天
    client, sleeps, log = make([DATES, None, None, None])
    prices = client.scan("TPE,TSA", "NRT,HND", "nonstop", start, end)

    calls = client._dates.calls
    assert [(c[3], c[4]) for c in calls] == [
        ("2026-12-07", "2027-03-09"), ("2027-03-10", "2027-06-10"), ("2027-06-11", "2027-09-11"), ("2027-09-12", "2027-12-07")]
    assert all(c[:3] == (["TPE", "TSA"], ["NRT", "HND"], "NON_STOP") and c[5] == "TWD" for c in calls)
    assert prices[date(2026, 12, 25)] == 4138 and prices[date(2026, 12, 26)] == 3260 and len(prices) == len(DATES)
    assert all(isinstance(p, int) for p in prices.values())
    assert sleeps == [4, 4, 4]  # 查詢之間有間隔，第一次不等
    assert len(client.queries) == 4 and "search_dates TPE,TSA→NRT,HND" in client.queries[0] and log == client.queries


def test_scan_one_stop_uses_one_stop_or_fewer():
    client, _, _ = make([None])
    assert client.scan("KHH", "PUS", "one_stop", date(2027, 1, 1), date(2027, 1, 31)) == {}
    assert client._dates.calls[0][2] == "ONE_STOP_OR_FEWER"


class PageOutcomes(CountingSearchDates):
    """跑 fli 真正的 ``search``／``_collect``，只把每個日期的頁面請求換成注入的結果（不連網路）。

    "price"＝有價、"empty"＝頁面正常但沒有航班、"fail"＝頁面沒載入（被擋、逾時）。
    """

    def __init__(self, outcomes):
        super().__init__()
        self.outcomes = outcomes

    def _price_one_date(self, filters, day, **_):
        kind = self.outcomes[(day.date() - date(2027, 1, 1)).days]
        if kind == "price":
            return _DateOutcome(price=DatePrice(date=(day,), price=5000.0), rows_before_filters=1)
        return _DateOutcome(rows_before_filters=0) if kind == "empty" else _DateOutcome(failure="ConnectionError: 429")


def _scan_days(outcomes):
    client = GoogleFlightsClient(dates=PageOutcomes(outcomes), sleep=lambda _: None, log=lambda _: None)
    prices = client.scan("TPE,TSA", "NRT,HND", "nonstop", date(2027, 1, 1), date(2027, 1, len(outcomes)))
    return len(prices), client.last_scan_failed_dates


def test_fli_empty_answer_vs_blocked_pages():
    # fli 0.11.1 實際行為（Ticket 10 無航班判斷的依據）
    assert _scan_days(["empty"] * 10) == (0, 0)  # 全部正常、沒有航班：回空、不拋錯 → 可判定無航班
    assert _scan_days(["empty"] * 7 + ["fail"] * 3) == (0, 3)  # 少數沒載入：同樣回空、不拋錯 → 只能靠失敗日期數區分
    assert _scan_days(["price"] * 2 + ["fail"] * 8) == (2, 8)  # 部分日期有價：回傳部分結果
    for blocked in (["fail"] * 10, ["empty"] * 5 + ["fail"] * 5):  # 全部失敗，或 0 天有價且失敗 ≥ 載入：拋錯
        with pytest.raises(SearchClientError):
            _scan_days(blocked)


def test_quote_round_trip_cheaper_than_two_one_ways():
    flights = FakeFlights(ROUND, OUT, BACK)
    client, sleeps, _ = make(flights=flights)
    q = client.quote("TPE,TSA", "NRT,HND", "TPE,TSA", date(2027, 1, 13), date(2027, 1, 17), "nonstop")

    assert [c[0] for c in flights.calls] == ["ROUND_TRIP", "OUT", "BACK"]
    assert flights.calls[0][1] == ["2027-01-13", "2027-01-17"] and flights.calls[0][2] == "NON_STOP"
    assert {c[3] for c in flights.calls} == {"CHEAPEST"}  # fli 依此排序後才展開前 N 個去程
    assert sleeps == [4, 4]
    assert q.price == 11109 and q.ticket_type == "round_trip" and q.airlines == ("GK",) and q.stops == 0
    assert q.google_url.startswith("https://www.google.com/travel/flights/booking?tfs=") and "curr=TWD" in q.google_url
    assert q.google_return_url is None


def test_quote_falls_back_to_two_one_ways_with_a_link_per_ticket():
    client, _, _ = make(flights=FakeFlights(None, OUT, BACK))
    q = client.quote("TPE,TSA", "NRT,HND", "TPE,TSA", date(2027, 1, 13), date(2027, 1, 17), "nonstop")
    assert (q.price, q.ticket_type, q.airlines) == (6913 + 4197, "two_one_way", ("GK",))
    assert q.google_url != q.google_return_url and q.google_return_url.startswith("https://www.google.com/travel/flights/booking?tfs=")


def test_quote_open_jaw_skips_round_trip_query():
    flights = FakeFlights(ROUND, OUT, BACK)
    client, _, _ = make(flights=flights)
    q = client.quote("TPE,TSA", "NRT,HND", "KHH", date(2027, 1, 13), date(2027, 1, 17), "nonstop")
    assert [c[0] for c in flights.calls] == ["OUT", "BACK"]
    assert q.ticket_type == "two_one_way"


def _at(f, day, hour=None):
    """把航班平移到指定日期（hour 指定時改為該時起飛），保留飛行時間。"""
    start = f.legs[0].departure_datetime
    target = start.replace(year=day.year, month=day.month, day=day.day, hour=start.hour if hour is None else hour)
    shift = target - start
    legs = [leg.model_copy(update={"departure_datetime": leg.departure_datetime + shift,
                                   "arrival_datetime": leg.arrival_datetime + shift}) for leg in f.legs]
    return f.model_copy(update={"legs": legs})


def test_one_day_trip_only_pairs_a_return_departing_after_outbound_arrives():
    day = date(2027, 1, 13)
    out = [_at(f, day) for f in OUT]  # 最早抵達 16:55 之後
    back = [_at(f, day) for f in BACK]  # 全部在 13:00 前起飛，接不上
    client, _, _ = make(flights=FakeFlights(None, out, back))
    assert client.quote("TPE,TSA", "NRT,HND", "TPE,TSA", day, day, "nonstop") is None

    late = _at(BACK[0], day, hour=23).model_copy(update={"price": 9000.0})
    client, _, _ = make(flights=FakeFlights(None, out, back + [late]))
    q = client.quote("TPE,TSA", "NRT,HND", "TPE,TSA", day, day, "nonstop")
    assert q.price == 6913 + 9000 and q.ticket_type == "two_one_way"


@pytest.mark.parametrize("which", ["out", "back", "round"])
def test_self_transfer_flag_is_kept(which):
    def st(f):
        return f.model_copy(update={"self_transfer": True})
    out = [st(f) for f in OUT] if which == "out" else OUT
    back = [st(f) for f in BACK] if which == "back" else BACK
    rnd = [tuple(st(f) for f in c) for c in ROUND] if which == "round" else None
    client, _, _ = make(flights=FakeFlights(rnd, out, back))
    q = client.quote("TPE,TSA", "NRT,HND", "TPE,TSA", date(2027, 1, 13), date(2027, 1, 17), "nonstop")
    assert q.self_transfer is True and q.ticket_type == ("round_trip" if which == "round" else "two_one_way")


@pytest.mark.parametrize("out,back", [(None, BACK), (OUT, None)])
def test_quote_none_when_any_direction_has_no_flight_and_no_round_trip(out, back):
    client, _, _ = make(flights=FakeFlights(None, out, back))
    assert client.quote("TPE,TSA", "NRT,HND", "TPE,TSA", date(2027, 1, 13), date(2027, 1, 17), "nonstop") is None


def test_quote_reports_most_stops_and_all_airlines():
    one_stop = OUT[0].model_copy(update={"stops": 1, "legs": [OUT[0].legs[0], OUT[1].legs[0]]})
    client, _, _ = make(flights=FakeFlights(None, [one_stop], BACK))
    q = client.quote("TPE,TSA", "NRT,HND", "TPE,TSA", date(2027, 1, 13), date(2027, 1, 17), "one_stop")
    assert q == Quote(6913 + 4197, ("GK", "MM"), 1, "two_one_way", q.google_url, q.google_return_url)
