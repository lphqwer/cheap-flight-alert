"""掃描排程（Ticket 10，2026-12-07 管理者核准）：決定每個航段本輪掃哪段日期，並把結果合併進既有價格表。

- 近期＝今天起 ``NEAR_SCAN_MONTHS`` 個月：morning、evening 每輪都掃。
- 遠期＝近期之後到 ``HORIZON_MONTHS`` 個月：每個航段每 ``FAR_SCAN_CYCLE_DAYS`` 天只在 morning 掃一次；
  哪一天由航段鍵的 CRC32 決定（跨執行穩定，不用內建 ``hash()``），航段分散在週期內不同天。
  輪到遠期時近期＋遠期一起掃＝整年一次 ``scan`` 呼叫。
- 掃整年（不分時段）：從未掃過（``leg_calendars_latest`` 沒有該航段）、價格表是空的（無航班到期重試），
  或最近一次寫入是 Kiwi 且沒有遠期價格（例如新航段第一次就遇到 Kiwi 備援）。
- 無航班：價格表是空的、最近一次寫入是 Google（``run_price_check`` 只在 Google 掃描沒有日期載入失敗時才寫入空表），
  寫入當天起 ``NO_FLIGHT_RETRY_DAYS`` 天內（台灣日期）不掃，之後重掃整年。遠期仍有價格的航段（季節航線）不算無航班。
- 合併：掃描範圍 [今天, end] 內以新結果取代（這次沒價格的日期移除），範圍外保留舊價格，已過去的日期清掉。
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


@dataclass(frozen=True)
class StoredCalendar:
    """``leg_calendars_latest`` 的一列。"""
    prices: dict[date, int]
    source: str  # 最近一次寫入此表的掃描來源（google／kiwi）
    scanned_at: datetime


def far_scan_due(leg: Leg, today: date) -> bool:
    key = f"{leg.direction}|{leg.departure}|{leg.arrival}|{leg.stops}"
    return zlib.crc32(key.encode()) % FAR_SCAN_CYCLE_DAYS == today.toordinal() % FAR_SCAN_CYCLE_DAYS


def scan_end(leg: Leg, stored: StoredCalendar | None, slot: str, today: date) -> tuple[date | None, str]:
    """回傳 (本輪掃描的最後一天，None＝跳過, 原因)；掃描一律從今天開始。"""
    full, near = add_months(today, HORIZON_MONTHS), add_months(today, NEAR_SCAN_MONTHS)
    if stored is None:
        return full, "整年（新航段）"
    if not stored.prices:
        if stored.source == "google":
            retry = stored.scanned_at.astimezone(TAIPEI).date() + timedelta(days=NO_FLIGHT_RETRY_DAYS)
            if today < retry:
                return None, f"跳過（無航班，{retry} 重試）"
        return full, "整年（無航班重試）"
    if stored.source == "kiwi" and max(stored.prices) <= near:
        return full, "整年（只有 Kiwi 近期價格）"
    if slot == "morning" and far_scan_due(leg, today):
        return full, "整年（輪到遠期）"
    return near, "近期"


def merge_calendar(old: dict[date, int], new: dict[date, int], end: date) -> dict[date, int]:
    """``new`` 為 [今天, end] 的掃描結果；範圍之前（已過去）與範圍內的舊價格都丟掉。"""
    return dict(sorted({**{d: p for d, p in old.items() if d > end}, **new}.items()))
