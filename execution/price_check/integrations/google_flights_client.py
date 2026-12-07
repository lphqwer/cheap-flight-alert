"""Google Flights（fli ``flights==0.11.1``）介接；fli 的型別與欄位只出現在這一層。

- ``scan``：單程每日最低價（fli ``search_dates``），回傳 ``{date: 新台幣 int}``；沒有航班的日期不在結果中。
  fli 單次最多 93 個日期，整年拆成多段查詢。
- ``quote``：確切日期的即時確認（fli ``search_flights``）：來回票（去回機場群相同時）與兩張單程，取最低者。
  兩邊任一方向查不到單程、也查不到來回票時回傳 ``None``。
- 機場群為逗號分隔的 IATA 代碼字串（``"TPE,TSA"``），轉機類別為 ``"nonstop"``／``"one_stop"``。
- 每次 fli 查詢之間間隔 ``pause_s`` 秒；每次查詢記一行到 ``queries`` 並交給 ``log``（實際查詢清單）。
- fli 被擋或連線失敗時的例外原樣拋出，由呼叫端決定該輪失敗（Kiwi 備援屬 Ticket 07）。
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from fli.core import build_date_search_segments, build_flight_segments
from fli.models import Airport, DateSearchFilters, FlightResult, FlightSearchFilters, MaxStops, PassengerInfo
from fli.search import SearchDates, SearchFlights
from fli.search.dates import MAX_DATES_PER_SEARCH

CURRENCY = "TWD"
LOCALE = {"currency": CURRENCY, "language": "zh-TW", "country": "TW"}
MAX_STOPS = {"nonstop": MaxStops.NON_STOP, "one_stop": MaxStops.ONE_STOP_OR_FEWER}
ROUND_TRIP_TOP_N = 2  # 展開最便宜的 2 個去程；實測每次確認約 5 秒


@dataclass(frozen=True)
class Quote:
    price: int  # 新台幣
    airlines: tuple[str, ...]  # IATA 代碼，依出現順序
    stops: int  # 去回取較多者
    ticket_type: Literal["round_trip", "two_one_way"]
    google_url: str  # 來回票的行程連結；兩張單程時為去程
    google_return_url: str | None = None  # 兩張單程時的回程連結


def _airports(codes: str) -> list[Airport]:
    return [getattr(Airport, c) for c in codes.split(",")]


def _airlines(results: tuple[FlightResult, ...]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(leg.airline.name.lstrip("_") for r in results for leg in r.legs))


class GoogleFlightsClient:
    def __init__(self, dates: SearchDates | None = None, flights: SearchFlights | None = None,
                 sleep: Callable[[float], None] = time.sleep, pause_s: float = 3.0,
                 log: Callable[[str], None] = print) -> None:
        self._dates = dates or SearchDates()
        self._flights = flights or SearchFlights()
        self._sleep, self._pause_s, self._log = sleep, pause_s, log
        self._called = False
        self.queries: list[str] = []

    def _call(self, describe: str, fn: Callable[[], list | None], summary: Callable[[list], str]):
        if self._called:
            self._sleep(self._pause_s)
        self._called = True
        t0 = time.monotonic()
        result = fn() or []
        line = f"{describe}：{summary(result)}（{time.monotonic() - t0:.1f}s）"
        self.queries.append(line)
        self._log(line)
        return result

    def scan(self, departure: str, arrival: str, stops: str, start: date, end: date) -> dict[date, int]:
        prices: dict[date, int] = {}
        chunk_start = start
        while chunk_start <= end:
            chunk_end = min(chunk_start + timedelta(days=MAX_DATES_PER_SEARCH - 1), end)
            segments, trip_type = build_date_search_segments(_airports(departure), _airports(arrival), chunk_start.isoformat())
            filters = DateSearchFilters(trip_type=trip_type, passenger_info=PassengerInfo(adults=1), flight_segments=segments,
                                        stops=MAX_STOPS[stops], from_date=chunk_start.isoformat(), to_date=chunk_end.isoformat())
            found = self._call(f"search_dates {departure}→{arrival} {stops} {chunk_start}~{chunk_end}",
                               lambda: self._dates.search(filters, currency=CURRENCY), lambda r: f"{len(r)} 天有價格")
            prices.update({d.date[0].date(): round(d.price) for d in found})
            chunk_start = chunk_end + timedelta(days=1)
        return prices

    def _search(self, kind: str, origin: str, dest: str, stops: str, depart: date, back: date | None = None) -> list:
        segments, trip_type = build_flight_segments(_airports(origin), _airports(dest), depart.isoformat(),
                                                    back.isoformat() if back else None)
        filters = FlightSearchFilters(trip_type=trip_type, passenger_info=PassengerInfo(adults=1),
                                      flight_segments=segments, stops=MAX_STOPS[stops])
        dates = f"{depart}~{back}" if back else f"{depart}"
        return self._call(f"search_flights {kind} {origin}→{dest} {stops} {dates}",
                          lambda: self._flights.search(filters, top_n=ROUND_TRIP_TOP_N, currency=CURRENCY),
                          lambda r: f"{len(r)} 筆")

    def _url(self, results: tuple[FlightResult, ...]) -> str:
        return self._flights.build_flight_booking_url(results if len(results) > 1 else results[0], **LOCALE)

    def quote(self, origin: str, dest: str, return_to: str, depart: date, back: date, stops: str) -> Quote | None:
        options: list[Quote] = []
        if origin == return_to:  # 開口行程（A 出 B 回）只能買兩張單程
            combos = [c for c in self._search("來回", origin, dest, stops, depart, back) if c[-1].price is not None]
            if combos:
                best = min(combos, key=lambda c: c[-1].price)  # 來回組合的總價在回程那一筆
                options.append(Quote(round(best[-1].price), _airlines(best), max(f.stops for f in best), "round_trip",
                                     self._url(best)))
        out = [f for f in self._search("單程去", origin, dest, stops, depart) if f.price is not None]
        ret = [f for f in self._search("單程回", dest, return_to, stops, back) if f.price is not None]
        if out and ret:
            o, r = min(out, key=lambda f: f.price), min(ret, key=lambda f: f.price)
            options.append(Quote(round(o.price) + round(r.price), _airlines((o, r)), max(o.stops, r.stops), "two_one_way",
                                 self._url((o,)), self._url((r,))))
        # 同價時偏好來回票：一張票，延誤改票較有保障
        return min(options, key=lambda q: (q.price, q.ticket_type != "round_trip")) if options else None
