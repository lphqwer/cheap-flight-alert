"""掃描排程（Ticket 10，2026-12-07 管理者核准）：決定每個航段本輪掃哪段日期，並把結果合併進既有價格表。

- 近期＝今天起 ``NEAR_SCAN_MONTHS`` 個月：morning、evening 每輪都掃。
- 遠期＝近期之後到 ``HORIZON_MONTHS`` 個月：每個航段每 ``FAR_SCAN_CYCLE_DAYS`` 天只在 morning 掃一次；
  哪一天由航段鍵的 CRC32 決定（跨執行穩定，不用內建 ``hash()``），航段分散在週期內不同天。
  輪到遠期時近期＋遠期一起掃＝整年一次 ``scan`` 呼叫。
每個航段的狀態（由 ``leg_calendars_latest`` 的一列推得，``state``）與本輪怎麼掃（``scan_end``）：

| 狀態 | 條件 | 當天第一個寫入的 morning | morning 重試輪（今天已寫入過）、evening |
|---|---|---|---|
| 未建立 | 沒有列；或 ``airports`` 為 NULL（Ticket 10 之前）／與目前機場清單不一致 | 整年（不沿用舊價格） | 整年（不沿用舊價格） |
| 待補查 | ``far_scanned_at`` 為 NULL | 整年 | 近期 |
| 無航班 | 價格表空、``source`` google、``far_scanned_at`` 有值；到期日＝``far_scanned_at`` 的台灣日期＋7 | 到期前跳過；到期後整年 | 到期前跳過；到期後近期 |
| 逾期 | ``far_scanned_at`` 距今嚴格超過 7 天 | 整年 | 近期 |
| 新鮮 | 其餘 | 輪到遠期（CRC32）那天整年，否則近期 | 近期 |

本輪寫入後的 ``far_scanned_at``（``apply_scan``）：Google 整年掃描且沒載入 ≤ ``MAX_UNLOADED_RATIO`` → 本輪時間；
Google 整年掃描沒載入 > 10% → NULL（待補查，下一個 morning 一定補查，不論舊基線多新）；
合併後是空表且本次有日期沒載入 → NULL（不能當成無航班）；其餘（近期掃描、Kiwi 備援輪）→ 沿用舊值。
因此遠期最多 7 天（輪到那天的 morning 失敗時 8 天）就有一次大致完整的整年掃描，除非 Google 持續嚴重限流；
同一航段一天最多一次整年掃描（未建立除外；寫表前就整輪失敗的重試輪因為沒寫入，會再掃一次）。
Kiwi 備援輪不看 Google 的計畫，所有航段掃 3 個月，``source`` kiwi 的空表不算無航班。

- 近期＝今天起 ``NEAR_SCAN_MONTHS`` 個月；遠期＝近期之後到 ``HORIZON_MONTHS`` 個月；整年＝近期＋遠期一次 ``scan`` 呼叫。
- 合併：掃描範圍 [今天, end] 內以新結果取代，範圍外保留舊價格，已過去的日期清掉；
  本次有日期沒載入時，範圍內沒拿到價格的舊日期保留（分不出售罄與沒載入），等下一次完整載入再清。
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
    far_scanned_at: datetime | None = None  # 最近一次 Google 大致完整掃完整年的時間；NULL＝待補查（下一個 morning 掃整年）


def far_scan_due(leg: Leg, today: date) -> bool:
    key = f"{leg.direction}|{leg.departure}|{leg.arrival}|{leg.stops}"
    return zlib.crc32(key.encode()) % FAR_SCAN_CYCLE_DAYS == today.toordinal() % FAR_SCAN_CYCLE_DAYS


def _taiwan_date(t: datetime) -> date:
    return t.astimezone(TAIPEI).date()


def far_scan_complete(failed_dates: int, requested_dates: int) -> bool:
    """整年掃描「大致完整」：沒載入的日期不超過要求的 ``MAX_UNLOADED_RATIO``，算完成本週期。"""
    return failed_dates <= requested_dates * MAX_UNLOADED_RATIO


def state(stored: StoredCalendar | None, airports: str, today: date) -> str:
    """狀態表的「狀態」欄。``airports``＝本輪要掃的 "出發>抵達"。"""
    if stored is None or stored.airports != airports:
        return "未建立"
    if stored.far_scanned_at is None:
        return "待補查"
    if not stored.prices and stored.source == "google":
        return "無航班"
    return "逾期" if (today - _taiwan_date(stored.far_scanned_at)).days > FAR_SCAN_CYCLE_DAYS else "新鮮"


def scan_end(leg: Leg, stored: StoredCalendar | None, airports: str, slot: str, today: date) -> tuple[date | None, str]:
    """回傳 (本輪掃描的最後一天，None＝跳過, 原因)；掃描一律從今天開始。見模組說明的狀態表。"""
    full, near = add_months(today, HORIZON_MONTHS), add_months(today, NEAR_SCAN_MONTHS)
    s = state(stored, airports, today)
    if s == "未建立":
        return full, "整年（新航段）" if stored is None else "整年（Ticket 10 之前的價格表或機場清單已變更）"
    first_morning = slot == "morning" and _taiwan_date(stored.scanned_at) < today  # 重試輪看到今天已寫入過就只掃近期
    if s == "無航班":
        retry = _taiwan_date(stored.far_scanned_at) + timedelta(days=NO_FLIGHT_RETRY_DAYS)
        if today < retry:
            return None, f"跳過（無航班，{retry} morning 重試）"
        return (full, "整年（無航班重試）") if first_morning else (near, "近期（無航班已到期，下一個 morning 重掃整年）")
    if first_morning:
        if s == "待補查":
            return full, "整年（待補查）"
        if far_scan_due(leg, today):
            return full, "整年（輪到遠期）"
        if s == "逾期":
            return full, "整年（遠期超過 7 天未完整更新）"
    return near, "近期"


def apply_scan(old: StoredCalendar | None, new: dict[date, int], end: date, failed: int, source: str, airports: str,
               now: datetime, today: date) -> StoredCalendar:
    """本輪掃描 [today, end] 的結果（``failed``＝沒載入的日期數）寫入後的價格表。``old`` 為未建立時傳 None。"""
    prices = merge_calendar(old.prices if old else {}, new, end, today, failed > 0)
    if source == "google" and end == add_months(today, HORIZON_MONTHS):
        far = now if far_scan_complete(failed, (end - today).days + 1) else None
    else:
        far = old.far_scanned_at if old else None
    if not prices and failed:  # 有日期沒載入的空表不能當成無航班
        far = None
    return StoredCalendar(prices, source, now, airports, far)


def merge_calendar(old: dict[date, int], new: dict[date, int], end: date, today: date,
                   incomplete: bool = False) -> dict[date, int]:
    """``new`` 為 [today, end] 的掃描結果；``incomplete``＝本次有日期沒載入。"""
    kept = {d: p for d, p in old.items() if d > end or (incomplete and d >= today)}
    return dict(sorted({**kept, **new}.items()))
