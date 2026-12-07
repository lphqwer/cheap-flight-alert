"""掃描排程（Ticket 10，2026-12-07 管理者核准）：決定每個航段本輪掃哪段日期，並把結果合併進既有價格表。

- 近期＝今天起 ``NEAR_SCAN_MONTHS`` 個月：morning、evening 每輪都掃。
- 遠期＝近期之後到 ``HORIZON_MONTHS`` 個月：每個航段每 ``FAR_SCAN_CYCLE_DAYS`` 天只在 morning 掃一次；
  哪一天由航段鍵的 CRC32 決定（跨執行穩定，不用內建 ``hash()``），航段分散在週期內不同天。
  輪到遠期時近期＋遠期一起掃＝整年一次 ``scan`` 呼叫。
- 不分時段掃整年：價格表不存在、``airports`` 與目前機場清單不一致（後台改了機場，或 Ticket 10 之前寫入的 NULL）
  → 不沿用舊價格。
- 只在 morning 掃整年，且同一航段一天最多一次（今天已有 morning 寫入過＝重試輪，只掃近期）：
  輪到遠期；遠期基線尚未建立（``far_scanned_at`` 為 NULL：只被 Kiwi 寫過、整年掃描明顯被限流）；
  遠期嚴格超過 ``FAR_SCAN_CYCLE_DAYS`` 天沒完整更新（輪到那天失敗、很久沒人訂閱）→ 補查；無航班到期重試。
- 整年掃描沒載入的日期不超過 ``MAX_UNLOADED_RATIO`` 算完成本週期（更新 ``far_scanned_at``），超過則等下一個 morning 補查。
- 無航班：價格表是空的、最近一次寫入是 Google 且已有遠期基線（``run_price_check`` 只在沒有日期載入失敗時才以既有基線
  寫入空表），寫入當天起 ``NO_FLIGHT_RETRY_DAYS`` 天內（台灣日期）不掃，之後的 morning 重掃整年。
  遠期仍有價格的航段（季節航線）不算無航班。
- 合併：掃描範圍 [今天, end] 內以新結果取代，範圍外保留舊價格，已過去的日期清掉；
  本次有日期沒載入時，範圍內沒拿到價格的舊日期保留（分不出售罄與沒載入），等下一次完整掃描再清。
"""

import zlib
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from execution.price_check.services.itinerary_composer import HORIZON_MONTHS, add_months
from execution.price_check.services.route_planner import Leg
from execution.price_check.services.subscription_matcher import TAIPEI

NEAR_SCAN_MONTHS = 3
FAR_SCAN_CYCLE_DAYS = 7
NO_FLIGHT_RETRY_DAYS = 7
MAX_UNLOADED_RATIO = 0.1  # 整年掃描沒載入的日期不超過 10% 時算完成本週期（2026-12-07 Coordinator 決定）


@dataclass(frozen=True)
class StoredCalendar:
    """``leg_calendars_latest`` 的一列。"""
    prices: dict[date, int]
    source: str  # 最近一次寫入此表的掃描來源（google／kiwi）
    scanned_at: datetime
    airports: str | None = None  # 寫入時掃描的 "出發機場群>抵達機場群"；NULL＝Ticket 10 之前寫入
    far_scanned_at: datetime | None = None  # 最近一次 Google 完整掃完整年的時間；NULL＝遠期基線尚未建立


def far_scan_due(leg: Leg, today: date) -> bool:
    key = f"{leg.direction}|{leg.departure}|{leg.arrival}|{leg.stops}"
    return zlib.crc32(key.encode()) % FAR_SCAN_CYCLE_DAYS == today.toordinal() % FAR_SCAN_CYCLE_DAYS


def _taiwan_date(t: datetime) -> date:
    return t.astimezone(TAIPEI).date()


def far_scan_complete(failed_dates: int, requested_dates: int) -> bool:
    """整年掃描「大致完整」：沒載入的日期不超過要求的 ``MAX_UNLOADED_RATIO``，算完成本週期。"""
    return failed_dates <= requested_dates * MAX_UNLOADED_RATIO


def scan_end(leg: Leg, stored: StoredCalendar | None, airports: str, slot: str, today: date) -> tuple[date | None, str]:
    """回傳 (本輪掃描的最後一天，None＝跳過, 原因)；掃描一律從今天開始。``airports``＝本輪要掃的 "出發>抵達"。

    evening 只有新航段、機場不一致會掃整年；其餘整年掃描（輪到遠期、補查、無航班重試）只在當天第一個寫入的 morning，
    同一航段一天最多一次（重試輪看到今天已寫入過就只掃近期）。
    """
    full, near = add_months(today, HORIZON_MONTHS), add_months(today, NEAR_SCAN_MONTHS)
    if stored is None:
        return full, "整年（新航段）"
    if stored.airports != airports:
        return full, "整年（Ticket 10 之前的價格表或機場清單已變更）"
    morning_full_ok = slot == "morning" and _taiwan_date(stored.scanned_at) < today
    if stored.far_scanned_at and not stored.prices and stored.source == "google":
        retry = _taiwan_date(stored.scanned_at) + timedelta(days=NO_FLIGHT_RETRY_DAYS)
        if today >= retry and morning_full_ok:
            return full, "整年（無航班重試）"
        return None, f"跳過（無航班，{f'{retry} morning' if today < retry else '下一個 morning'} 重試）"
    if morning_full_ok:
        if stored.far_scanned_at is None:
            return full, "整年（遠期基線尚未建立）"
        if far_scan_due(leg, today):
            return full, "整年（輪到遠期）"
        if (today - _taiwan_date(stored.far_scanned_at)).days > FAR_SCAN_CYCLE_DAYS:
            return full, "整年（遠期超過 7 天未完整更新）"
    return near, "近期"


def merge_calendar(old: dict[date, int], new: dict[date, int], end: date, today: date,
                   incomplete: bool = False) -> dict[date, int]:
    """``new`` 為 [today, end] 的掃描結果；``incomplete``＝本次有日期沒載入。"""
    kept = {d: p for d, p in old.items() if d > end or (incomplete and d >= today)}
    return dict(sorted({**kept, **new}.items()))
