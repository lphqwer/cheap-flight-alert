"""冒煙測試：量測一個航段掃描與一次即時確認的耗時，估算每月 GitHub Actions 分鐘數。

每月分鐘 ≈ 31 天 × [ 2 輪 × (固定開銷 + 每輪航段數 × (每航段耗時 + 間隔) + 候選數 × 每次確認耗時)
                    + 2 次重試輪 × 固定開銷 ]
         + 每月完整重試次數 × (一整輪 − 固定開銷)
（以 31 天的月份檢查上限；GitHub 以每個 job 無條件進位到分鐘計費；固定開銷含 checkout、uv sync。
 每次確認耗時＝fli 來回＋兩張單程＋Kiwi 第二意見。重試輪在主排程成功時只花固定開銷；
 主排程失敗時重試會跑完整一輪，以 --failed-retries 預留（預設每月 4 次，約每週 1 次），並計入成立判定。）
備援：evening 只掃未來 3 個月（每航段耗時 × 92/365）。

執行：uv run python -m scripts.smoke.actions_usage [--legs 40] [--candidates 100]
"""

import argparse
import asyncio
import math
import sys
import time
from datetime import date, timedelta

from fli.core import build_date_search_segments, build_flight_segments
from fli.models import Airport, DateSearchFilters, FlightSearchFilters, MaxStops, PassengerInfo
from fli.search import SearchDates, SearchFlights

from scripts.smoke.kiwi_mcp import has_itineraries
from scripts.smoke.kiwi_mcp import search as kiwi_search

FREE_MINUTES = 2000
DAYS_PER_MONTH = 31  # 以最長的月份檢查免費額度


def monthly_minutes(legs: int, leg_s: float, confirm_s: float, candidates: int, sleep_s: float,
                    overhead_min: float, evening_ratio: float = 1.0, failed_retries: int = 0) -> float:
    def round_min(ratio: float) -> float:
        return math.ceil(overhead_min + (legs * (leg_s * ratio + sleep_s) + candidates * confirm_s) / 60)
    base = DAYS_PER_MONTH * (round_min(1.0) + round_min(evening_ratio) + 2 * math.ceil(overhead_min))
    # 完整重試以全年掃描計（最壞情況）；基準已計入該次重試的固定開銷
    return base + failed_retries * (round_min(1.0) - math.ceil(overhead_min))


def max_legs(leg_s: float, confirm_s: float, candidates: int, sleep_s: float, overhead_min: float,
             evening_ratio: float = 1.0, failed_retries: int = 0) -> int:
    legs = 0
    while monthly_minutes(legs + 1, leg_s, confirm_s, candidates, sleep_s, overhead_min, evening_ratio,
                          failed_retries) <= FREE_MINUTES:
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
    p.add_argument("--failed-retries", type=int, default=4, help="每月預留幾次主排程失敗後的完整重試")
    a = p.parse_args()
    # 負數會把用量扣小、0 天會除以零，必須在任何查詢前拒絕
    invalid = [f"--{k.replace('_', '-')}" for k, v in vars(a).items() if v < (1 if k == "sample_days" else 0)]
    if invalid:
        p.error(f"{'、'.join(invalid)} 不可為負數（--sample-days 至少 1）")
    start = date.today() + timedelta(days=7)
    passengers = PassengerInfo(adults=1)
    try:
        segs, tt = build_date_search_segments(Airport.TPE, Airport.NRT, start.isoformat())
        t0 = time.monotonic()
        dates = SearchDates().search(DateSearchFilters(
            trip_type=tt, passenger_info=passengers, flight_segments=segs, stops=MaxStops.NON_STOP,
            from_date=start.isoformat(), to_date=(start + timedelta(days=a.sample_days - 1)).isoformat()),
            currency="TWD")
        leg_s = (time.monotonic() - t0) * 365 / a.sample_days

        out, back = start + timedelta(days=14), start + timedelta(days=19)
        t0 = time.monotonic()
        rt, tt = build_flight_segments(Airport.TPE, Airport.NRT, out.isoformat(), back.isoformat())
        found = {"search_dates": bool(dates)}
        found["search_flights 來回"] = bool(SearchFlights().search(FlightSearchFilters(
            trip_type=tt, passenger_info=passengers, flight_segments=rt, stops=MaxStops.NON_STOP), top_n=2, currency="TWD"))
        for o, d, day in ((Airport.TPE, Airport.NRT, out), (Airport.NRT, Airport.TPE, back)):
            ow, tt = build_flight_segments(o, d, day.isoformat())
            found[f"search_flights 單程 {o.name}->{d.name}"] = bool(SearchFlights().search(FlightSearchFilters(
                trip_type=tt, passenger_info=passengers, flight_segments=ow, stops=MaxStops.NON_STOP), currency="TWD"))
        texts, structured, is_error = asyncio.run(kiwi_search({
            "flyFrom": "TPE", "flyTo": "NRT", "departureDate": out.strftime("%d/%m/%Y"),
            "returnDate": back.strftime("%d/%m/%Y"), "currency": "TWD", "adults": 1, "cabinClass": "M"}))
        found["Kiwi search-flight"] = has_itineraries(texts, structured, is_error)
        confirm_s = time.monotonic() - t0
    except Exception as e:  # noqa: BLE001
        print(f"結論：不成立：量測時查詢失敗 {type(e).__name__}: {e}")
        return 1
    empty = [name for name, ok in found.items() if not ok]
    if empty:  # 查無結果的耗時不能代表真實查價成本
        print(f"結論：不成立：量測無效，以下查詢沒有取得結果：{'、'.join(empty)}")
        return 1

    args = (leg_s, confirm_s, a.candidates, a.sleep, a.overhead_min)
    fb_kw = {"evening_ratio": 92 / 365, "failed_retries": a.failed_retries}
    print(f"每航段（365 天）掃描耗時 ≈ {leg_s:.1f}s（實測 {a.sample_days} 天外推）；每次即時確認（fli 來回＋兩張單程＋Kiwi）≈ {confirm_s:.1f}s")
    print(f"假設：每月 {DAYS_PER_MONTH} 天、每輪候選 {a.candidates} 個、航段間隔 {a.sleep}s、每 job 固定開銷 {a.overhead_min} 分鐘；"
          f"每月預留 {a.failed_retries} 次完整重試（計入下表與結論）")
    one_round = math.ceil(a.overhead_min + (a.legs * (leg_s + a.sleep) + a.candidates * confirm_s) / 60)
    print(f"每輪 {a.legs} 個航段的一整輪約 {one_round:.0f} 分鐘：完整重試超過預留次數時，每多一次當月再多約這麼多分鐘")
    print("每輪航段數 | 每月分鐘（全年） | 每月分鐘（evening 只掃 3 個月）")
    for legs in sorted({10, 20, 40, 80, 160, a.legs}):
        full_year = monthly_minutes(legs, *args, failed_retries=a.failed_retries)
        print(f"{legs:>10} | {full_year:>14.0f} | {monthly_minutes(legs, *args, **fb_kw):>14.0f}")
    full, fallback = max_legs(*args, failed_retries=a.failed_retries), max_legs(*args, **fb_kw)
    print(f"免費 {FREE_MINUTES} 分鐘內可容納：全年掃描每輪 ≤ {full} 個航段；evening 3 個月備援 ≤ {fallback} 個航段")
    used = monthly_minutes(a.legs, *args, failed_retries=a.failed_retries)
    if used <= FREE_MINUTES:
        print(f"結論：成立：每輪 {a.legs} 個航段約 {used:.0f} 分鐘／月 ≤ {FREE_MINUTES}")
        return 0
    fb = monthly_minutes(a.legs, *args, **fb_kw)
    verdict = "改用已核准備援（evening 只掃 3 個月）後成立" if fb <= FREE_MINUTES else "即使套用 evening 3 個月備援仍超過，需回報 Coordinator"
    print(f"結論：不成立：每輪 {a.legs} 個航段約 {used:.0f} 分鐘／月 > {FREE_MINUTES}；{verdict}（約 {fb:.0f} 分鐘）")
    return 1


if __name__ == "__main__":
    sys.exit(main())
