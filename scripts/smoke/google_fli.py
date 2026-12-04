"""冒煙測試：fli 能否查 Google Flights（search_dates 單程價格表 + search_flights 即時查詢）。

執行：uv run python -m scripts.smoke.google_fli [--save-fixtures tests/price_check/fixtures]
結論印在最後一行；成立 exit 0，不成立 exit 1。
"""

import argparse
import json
import sys
import time
from datetime import date, timedelta
from pathlib import Path

from fli.core import build_date_search_segments, build_flight_segments
from fli.models import Airport, DateSearchFilters, FlightSearchFilters, MaxStops, PassengerInfo
from fli.search import SearchDates, SearchFlights


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--origin", default="TPE")
    parser.add_argument("--destination", default="NRT")
    parser.add_argument("--save-fixtures", type=Path, help="把精簡後的真實回應存成 JSON fixtures")
    args = parser.parse_args()
    origin, dest = getattr(Airport, args.origin), getattr(Airport, args.destination)
    start = date.today() + timedelta(days=21)
    end = start + timedelta(days=13)
    passengers = PassengerInfo(adults=1)

    try:
        t0 = time.monotonic()
        segments, trip_type = build_date_search_segments(origin, dest, start.isoformat())
        date_filters = DateSearchFilters(
            trip_type=trip_type, passenger_info=passengers, flight_segments=segments,
            stops=MaxStops.NON_STOP, from_date=start.isoformat(), to_date=end.isoformat(),
        )
        dates = SearchDates().search(date_filters, currency="TWD") or []
        print(f"search_dates {args.origin}->{args.destination} 直飛 {start}~{end}：{len(dates)} 天有價格，耗時 {time.monotonic() - t0:.1f}s")
        for d in sorted(dates, key=lambda d: d.price)[:3]:
            print(f"  {d.date[0].date()} {d.price:.0f} {d.currency}")

        t0 = time.monotonic()
        segments, trip_type = build_flight_segments(origin, dest, start.isoformat())
        flight_filters = FlightSearchFilters(
            trip_type=trip_type, passenger_info=passengers, flight_segments=segments, stops=MaxStops.NON_STOP,
        )
        flights = SearchFlights().search(flight_filters, currency="TWD") or []
        print(f"search_flights 單程 {start}：{len(flights)} 筆，耗時 {time.monotonic() - t0:.1f}s")
        for f in sorted(flights, key=lambda f: f.price or 1e12)[:3]:
            legs = " / ".join(f"{leg.airline.name.lstrip('_')}{leg.flight_number} {leg.departure_datetime:%m-%d %H:%M}" for leg in f.legs)
            print(f"  {f.price} {f.currency} {legs}")
    except Exception as e:  # noqa: BLE001 — 冒煙測試要把任何失敗（含被擋）轉成明確結論
        print(f"結論：不成立：fli 查詢失敗 {type(e).__name__}: {e}")
        return 1

    if args.save_fixtures:
        args.save_fixtures.mkdir(parents=True, exist_ok=True)
        (args.save_fixtures / "fli_search_dates_oneway.json").write_text(
            json.dumps([d.model_dump(mode="json") for d in dates], ensure_ascii=False, indent=1))
        (args.save_fixtures / "fli_search_flights_oneway.json").write_text(
            json.dumps([f.model_dump(mode="json") for f in flights[:5]], ensure_ascii=False, indent=1))
        print(f"fixtures 已存到 {args.save_fixtures}")

    if not dates or not flights:
        print("結論：不成立：fli 沒有被擋，但查無價格（請換航線或日期再確認）")
        return 1
    print("結論：成立：fli search_dates 與 search_flights 皆取得價格")
    return 0


if __name__ == "__main__":
    sys.exit(main())
