"""冒煙測試：fli 能否產生可直接開啟的 Google Flights 連結。

做法：以 search_flights 查一組來回，取最便宜結果，
1. 用 fli 的 build_flight_booking_url 產生行程專屬連結（booking?tfs=…）；
2. 同時以已核准備援「航線＋日期組出 Google Flights 搜尋網址」（fli.core.google_flights_url）產生搜尋網址；
兩者都以 HTTP GET 檢查回應，並印出網址供人工以瀏覽器開啟確認。

執行：uv run python -m scripts.smoke.google_link
"""

import sys
from datetime import date, timedelta

from fli.core import build_flight_segments, google_flights_url
from fli.models import Airport, FlightSearchFilters, MaxStops, PassengerInfo
from fli.search import SearchFlights
from fli.search.client import get_client


def http_status(url: str) -> str:
    try:
        return str(get_client().get(url).status_code)
    except Exception as e:  # noqa: BLE001
        return f"{type(e).__name__}: {e}"


def main() -> int:
    out = date.today() + timedelta(days=21)
    back = out + timedelta(days=5)
    # 已核准備援：不依賴查詢結果，先產生並檢查，主方案失敗時也印出供人工開啟
    search_url = google_flights_url("TPE", "NRT", out.isoformat(), back.isoformat(),
                                    currency="TWD", language="zh-TW", country="TW")
    search_status = http_status(search_url)
    print(f"備援搜尋網址（HTTP {search_status}）：{search_url}")
    fallback = f"採用已核准備援時，搜尋網址 HTTP {search_status}，請以瀏覽器人工開啟確認"
    try:
        segments, trip_type = build_flight_segments(Airport.TPE, Airport.NRT, out.isoformat(), back.isoformat())
        filters = FlightSearchFilters(trip_type=trip_type, passenger_info=PassengerInfo(adults=1),
                                      flight_segments=segments, stops=MaxStops.NON_STOP)
        search = SearchFlights()
        combos = search.search(filters, top_n=2, currency="TWD") or []
    except Exception as e:  # noqa: BLE001
        print(f"結論：不成立：search_flights 失敗，無法產生 fli 行程連結 {type(e).__name__}: {e}；{fallback}")
        return 1
    if not combos:
        print(f"結論：不成立：search_flights 查無來回行程，無法產生 fli 行程連結；{fallback}")
        return 1

    best = min(combos, key=lambda c: sum(f.price or 0 for f in c) if isinstance(c, tuple) else c.price or 0)
    booking_url = search.build_flight_booking_url(best, currency="TWD", language="zh-TW", country="TW")
    booking_status = http_status(booking_url)
    print(f"fli 行程連結（HTTP {booking_status}）：{booking_url}")
    print("請以瀏覽器開啟上面兩個網址，人工確認是否直接顯示該行程／該航線日期。")
    if "/booking?tfs=" in booking_url and booking_status == "200":
        print("結論：成立：fli 產生行程專屬 Google Flights 連結且 HTTP 200（仍需人工開啟確認畫面）")
        return 0
    if search_status == "200":
        print("結論：不成立：fli 行程連結不可用；採用已核准備援（航線＋日期組出的搜尋網址 HTTP 200）")
        return 1
    print("結論：不成立：兩種連結皆無法開啟")
    return 1


if __name__ == "__main__":
    sys.exit(main())
