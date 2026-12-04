"""冒煙測試：量測一個航段掃描與一次即時確認的耗時，估算每月 GitHub Actions 分鐘數。

每月分鐘 ≈ 30 天 × [ 2 輪 × (固定開銷 + 每輪航段數 × (每航段耗時 + 間隔) + 候選數 × 每次確認耗時)
                    + 2 次重試輪 × 固定開銷 ]
（GitHub 以每個 job 無條件進位到分鐘計費；固定開銷含 checkout、uv sync。）
備援：evening 只掃未來 3 個月（每航段耗時 × 92/365）。

執行：uv run python -m scripts.smoke.actions_usage [--legs 40] [--candidates 100]
"""

import argparse
import math
import sys
import time
from datetime import date, timedelta

from fli.core import build_date_search_segments, build_flight_segments
from fli.models import Airport, DateSearchFilters, FlightSearchFilters, MaxStops, PassengerInfo
from fli.search import SearchDates, SearchFlights

FREE_MINUTES = 2000


def monthly_minutes(legs: int, leg_s: float, confirm_s: float, candidates: int, sleep_s: float,
                    overhead_min: float, evening_ratio: float = 1.0) -> float:
    def round_min(ratio: float) -> float:
        return math.ceil(overhead_min + (legs * (leg_s * ratio + sleep_s) + candidates * confirm_s) / 60)
    return 30 * (round_min(1.0) + round_min(evening_ratio) + 2 * math.ceil(overhead_min))


def max_legs(leg_s: float, confirm_s: float, candidates: int, sleep_s: float, overhead_min: float,
             evening_ratio: float = 1.0) -> int:
    legs = 0
    while monthly_minutes(legs + 1, leg_s, confirm_s, candidates, sleep_s, overhead_min, evening_ratio) <= FREE_MINUTES:
        legs += 1
        if legs > 10000:
            break
    return legs


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--legs", type=int, default=40, help="預估每輪航段數（去程＋回程，直飛與轉機分開算）")
    p.add_argument("--candidates", type=int, default=100, help="每輪即時確認的候選數（上限 100）")
    p.add_argument("--sample-days", type=int, default=31, help="實測掃描的天數，再外推到 365 天")
    p.add_argument("--sleep", type=float, default=3.0, help="航段之間的間隔秒數")
    p.add_argument("--overhead-min", type=float, default=1.0, help="每個 job 的固定開銷（分鐘）")
    a = p.parse_args()
    start = date.today() + timedelta(days=7)
    passengers = PassengerInfo(adults=1)
    try:
        segs, tt = build_date_search_segments(Airport.TPE, Airport.NRT, start.isoformat())
        t0 = time.monotonic()
        SearchDates().search(DateSearchFilters(
            trip_type=tt, passenger_info=passengers, flight_segments=segs, stops=MaxStops.NON_STOP,
            from_date=start.isoformat(), to_date=(start + timedelta(days=a.sample_days - 1)).isoformat()),
            currency="TWD")
        leg_s = (time.monotonic() - t0) * 365 / a.sample_days

        out, back = start + timedelta(days=14), start + timedelta(days=19)
        t0 = time.monotonic()
        rt, tt = build_flight_segments(Airport.TPE, Airport.NRT, out.isoformat(), back.isoformat())
        SearchFlights().search(FlightSearchFilters(trip_type=tt, passenger_info=passengers, flight_segments=rt,
                                                   stops=MaxStops.NON_STOP), top_n=2, currency="TWD")
        for o, d, day in ((Airport.TPE, Airport.NRT, out), (Airport.NRT, Airport.TPE, back)):
            ow, tt = build_flight_segments(o, d, day.isoformat())
            SearchFlights().search(FlightSearchFilters(trip_type=tt, passenger_info=passengers, flight_segments=ow,
                                                       stops=MaxStops.NON_STOP), currency="TWD")
        confirm_s = time.monotonic() - t0
    except Exception as e:  # noqa: BLE001
        print(f"結論：不成立：量測時 fli 查詢失敗 {type(e).__name__}: {e}")
        return 1

    args = (leg_s, confirm_s, a.candidates, a.sleep, a.overhead_min)
    print(f"每航段（365 天）掃描耗時 ≈ {leg_s:.1f}s（實測 {a.sample_days} 天外推）；每次即時確認（來回＋兩張單程）≈ {confirm_s:.1f}s")
    print(f"假設：每輪候選 {a.candidates} 個、航段間隔 {a.sleep}s、每 job 固定開銷 {a.overhead_min} 分鐘")
    print("每輪航段數 | 每月分鐘（全年） | 每月分鐘（evening 只掃 3 個月）")
    for legs in sorted({10, 20, 40, 80, 160, a.legs}):
        print(f"{legs:>10} | {monthly_minutes(legs, *args):>14.0f} | {monthly_minutes(legs, *args, evening_ratio=92 / 365):>14.0f}")
    full, fallback = max_legs(*args), max_legs(*args, evening_ratio=92 / 365)
    print(f"免費 {FREE_MINUTES} 分鐘內可容納：全年掃描每輪 ≤ {full} 個航段；evening 3 個月備援 ≤ {fallback} 個航段")
    used = monthly_minutes(a.legs, *args)
    if used <= FREE_MINUTES:
        print(f"結論：成立：每輪 {a.legs} 個航段約 {used:.0f} 分鐘／月 ≤ {FREE_MINUTES}")
        return 0
    fb = monthly_minutes(a.legs, *args, evening_ratio=92 / 365)
    verdict = "改用已核准備援（evening 只掃 3 個月）後成立" if fb <= FREE_MINUTES else "即使套用 evening 3 個月備援仍超過，需回報 Coordinator"
    print(f"結論：不成立：每輪 {a.legs} 個航段約 {used:.0f} 分鐘／月 > {FREE_MINUTES}；{verdict}（約 {fb:.0f} 分鐘）")
    return 1


if __name__ == "__main__":
    sys.exit(main())
