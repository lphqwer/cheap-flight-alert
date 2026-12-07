"""Google Flights（fli ``flights==0.11.1``）介接；fli 的型別與欄位只出現在這一層。

- ``scan``：單程每日最低價（fli ``search_dates``），回傳 ``{date: 新台幣 int}``；沒有航班的日期不在結果中。
  fli 單次最多 93 個日期，整年拆成多段查詢。fli 每個日期各抓一次頁面：全部失敗、斷路器跳閘且 0 天有價、
  或 0 天有價且失敗日期 ≥ 載入日期時拋例外；少數日期失敗時照樣回傳（可能是空的）並只記 warning。
  ``last_scan_failed_dates``＝最近一次 ``scan`` 載入失敗的日期數，供呼叫端區分「正常但沒有航班」與「部分被擋」。
- ``quote``：確切日期的即時確認（fli ``search_flights``，依價格排序）：來回票（去回機場群相同時）與兩張單程，取最低者。
  來回票只展開最便宜的 ``ROUND_TRIP_TOP_N`` 個去程（fli 每展開一個多一次查詢），更便宜的組合若藏在後面的去程會漏掉。
  兩張單程只取時間可銜接的組合（回程起飛晚於去程抵達）。查不到可用組合時回傳 ``None``。
  開口行程（A 出 B 回）fli 0.11.1 的 multi-city 會拋 ``SearchUnsupportedError``，只能比兩張單程。
- 機場群為逗號分隔的 IATA 代碼字串（``"TPE,TSA"``），轉機類別為 ``"nonstop"``／``"one_stop"``。
- 每次 fli 查詢之間間隔 ``pause_s`` 秒；每次查詢記一行到 ``queries`` 並交給 ``log``（實際查詢清單）。
- fli 被擋或連線失敗時的例外原樣拋出，由呼叫端決定（掃描失敗時 ``run_price_check`` 改由 Kiwi 掃描）。
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from fli.core import build_date_search_segments, build_flight_segments
from fli.models import Airport, DateSearchFilters, FlightResult, FlightSearchFilters, MaxStops, PassengerInfo, SortBy
from fli.search import SearchDates, SearchFlights
from fli.search.dates import MAX_DATES_PER_SEARCH

CURRENCY = "TWD"
LOCALE = {"currency": CURRENCY, "language": "zh-TW", "country": "TW"}
MAX_STOPS = {"nonstop": MaxStops.NON_STOP, "one_stop": MaxStops.ONE_STOP_OR_FEWER}
ROUND_TRIP_TOP_N = 2  # 依價格排序後展開前 2 個去程；實測每次確認約 5 秒


@dataclass(frozen=True)
class Quote:
    price: int  # 新台幣
    airlines: tuple[str, ...]  # IATA 代碼，依出現順序
    stops: int  # 去回取較多者
    ticket_type: Literal["round_trip", "two_one_way"]
    google_url: str  # 來回票的行程連結；兩張單程時為去程
    google_return_url: str | None = None  # 兩張單程時的回程連結
    self_transfer: bool = False  # Google 標示獲選的任一張票為自行轉機


def _airports(codes: str) -> list[Airport]:
    return [getattr(Airport, c) for c in codes.split(",")]


def _airlines(results: tuple[FlightResult, ...]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(leg.airline.name.lstrip("_") for r in results for leg in r.legs))


class CountingSearchDates(SearchDates):
    """記下最近一次 ``search`` 載入失敗的日期數（fli 0.11.1 只記 warning，回傳值看不出來）。

    覆寫私有的 ``_collect``（fli 以 ``self._collect`` 呼叫）；``flights`` 版本固定，升級時需重新確認。
    """
    failed_dates = 0

    def _collect(self, outcomes, total, *, skipped=0):
        self.failed_dates = sum(1 for o in outcomes if o.attempted and o.failure)
        return SearchDates._collect(outcomes, total, skipped=skipped)


class GoogleFlightsClient:
    def __init__(self, dates: SearchDates | None = None, flights: SearchFlights | None = None,
                 sleep: Callable[[float], None] = time.sleep, pause_s: float = 3.0,
                 log: Callable[[str], None] = print) -> None:
        self._dates = dates or CountingSearchDates()
        self._flights = flights or SearchFlights()
        self._sleep, self._pause_s, self._log = sleep, pause_s, log
        self._called = False
        self.queries: list[str] = []
        self.last_scan_failed_dates = 0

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
        self.last_scan_failed_dates = 0
        chunk_start = start
        while chunk_start <= end:
            chunk_end = min(chunk_start + timedelta(days=MAX_DATES_PER_SEARCH - 1), end)
            segments, trip_type = build_date_search_segments(_airports(departure), _airports(arrival), chunk_start.isoformat())
            filters = DateSearchFilters(trip_type=trip_type, passenger_info=PassengerInfo(adults=1), flight_segments=segments,
                                        stops=MAX_STOPS[stops], from_date=chunk_start.isoformat(), to_date=chunk_end.isoformat())
            found = self._call(f"search_dates {departure}→{arrival} {stops} {chunk_start}~{chunk_end}",
                               lambda: self._dates.search(filters, currency=CURRENCY), lambda r: f"{len(r)} 天有價格")
            self.last_scan_failed_dates += getattr(self._dates, "failed_dates", 0)
            prices.update({d.date[0].date(): round(d.price) for d in found})
            chunk_start = chunk_end + timedelta(days=1)
        return prices

    def _search(self, kind: str, origin: str, dest: str, stops: str, depart: date, back: date | None = None) -> list:
        segments, trip_type = build_flight_segments(_airports(origin), _airports(dest), depart.isoformat(),
                                                    back.isoformat() if back else None)
        filters = FlightSearchFilters(trip_type=trip_type, passenger_info=PassengerInfo(adults=1),
                                      flight_segments=segments, stops=MAX_STOPS[stops], sort_by=SortBy.CHEAPEST)
        dates = f"{depart}~{back}" if back else f"{depart}"
        return self._call(f"search_flights {kind} {origin}→{dest} {stops} {dates}",
                          lambda: self._flights.search(filters, top_n=ROUND_TRIP_TOP_N, currency=CURRENCY),
                          lambda r: f"{len(r)} 筆")

    def _url(self, results: tuple[FlightResult, ...]) -> str:
        return self._flights.build_flight_booking_url(results if len(results) > 1 else results[0], **LOCALE)

    def quote(self, origin: str, dest: str, return_to: str, depart: date, back: date, stops: str) -> Quote | None:
        options: list[Quote] = []
        if origin == return_to:  # 開口行程（A 出 B 回）fli 不支援 multi-city，只能比兩張單程
            combos = [c for c in self._search("來回", origin, dest, stops, depart, back) if c[-1].price is not None]
            if combos:
                best = min(combos, key=lambda c: c[-1].price)  # 來回組合的總價在回程那一筆
                options.append(Quote(round(best[-1].price), _airlines(best), max(f.stops for f in best), "round_trip",
                                     self._url(best), self_transfer=any(f.self_transfer for f in best)))
        out = [f for f in self._search("單程去", origin, dest, stops, depart) if f.price is not None]
        ret = [f for f in self._search("單程回", dest, return_to, stops, back) if f.price is not None]
        # 回程須在去程抵達後起飛（同城市、當地時間可直接比較；1 天行程時才會衝突）
        pairs = [(o, r) for o in out for r in ret if r.legs[0].departure_datetime > o.legs[-1].arrival_datetime]
        if pairs:
            o, r = min(pairs, key=lambda p: round(p[0].price) + round(p[1].price))
            options.append(Quote(round(o.price) + round(r.price), _airlines((o, r)), max(o.stops, r.stops), "two_one_way",
                                 self._url((o,)), self._url((r,)), bool(o.self_transfer or r.self_transfer)))
        # 同價時偏好來回票：一張票，延誤改票較有保障
        return min(options, key=lambda q: (q.price, q.ticket_type != "round_trip")) if options else None
