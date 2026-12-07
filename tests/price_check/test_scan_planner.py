import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from execution.price_check.services.itinerary_composer import add_months
from execution.price_check.services.route_planner import Leg
from execution.price_check.services.scan_planner import StoredCalendar, far_scan_due, merge_calendar, scan_end

TODAY = date(2026, 12, 7)
NEAR, FULL = date(2027, 3, 7), date(2027, 12, 7)
LEG = Leg("TPE,TSA", "TYO", "nonstop", "outbound")
AIRPORTS = "TPE,TSA>NRT,HND"
LEGS = [Leg(o, c, s, "outbound") for o in ("TPE,TSA", "KHH", "RMQ") for c in ("TYO", "OSA", "SEL", "PAR", "PEK")
        for s in ("nonstop", "one_stop")]
T0 = datetime(2026, 12, 7, 1, 17, tzinfo=timezone.utc)


def _due_day(leg):
    return next(TODAY + timedelta(days=n) for n in range(7) if far_scan_due(leg, TODAY + timedelta(days=n)))


def _stored(prices, source="google", scanned=T0, airports=AIRPORTS, far=T0):
    return StoredCalendar(prices, source, scanned, airports, far)


def test_each_leg_gets_exactly_one_far_day_in_any_seven_consecutive_days_and_legs_spread_out():
    for leg in LEGS:
        for start in range(10):
            days = [n for n in range(start, start + 7) if far_scan_due(leg, TODAY + timedelta(days=n))]
            assert len(days) == 1
    assert len({_due_day(leg) for leg in LEGS}) == 7  # 30 個航段分散到一週 7 天


def test_far_day_is_stable_across_processes():
    # 內建 hash() 每個行程的結果不同（PYTHONHASHSEED）；CRC32 不會
    code = ("from datetime import date; from execution.price_check.services.route_planner import Leg;"
            "from execution.price_check.services.scan_planner import far_scan_due;"
            "print([far_scan_due(Leg('TPE,TSA','TYO','nonstop','outbound'), date(2026,12,7+n)) for n in range(7)])")
    runs = {subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                           cwd=Path(__file__).parents[2]).stdout for _ in range(2)}
    assert len(runs) == 1
    assert runs.pop().strip() == str([far_scan_due(LEG, TODAY + timedelta(days=n)) for n in range(7)])


def test_new_leg_is_scanned_for_the_whole_year_in_either_slot():
    assert scan_end(LEG, None, AIRPORTS, "morning", TODAY) == (FULL, "整年（新航段）")
    assert scan_end(LEG, None, AIRPORTS, "evening", TODAY) == (FULL, "整年（新航段）")


def test_tables_without_a_ticket_10_baseline_are_rescanned_for_the_whole_year():
    # B-1：Ticket 10 之前寫入（airports、far_scanned_at 都是 NULL），含空表與只有 3 個月的表
    for prices in ({}, {TODAY + timedelta(days=i): 5000 for i in range(91)}):
        legacy = _stored(prices, airports=None, far=None)
        assert scan_end(LEG, legacy, AIRPORTS, "evening", TODAY) == (FULL, "整年（Ticket 10 之前的價格表或機場清單已變更）")
    # B-3：後台改了機場清單
    assert scan_end(LEG, _stored({}), "TPE,TSA>NRT", "evening", TODAY)[0] == FULL
    # 只被 Kiwi 寫過、或整年掃描明顯被限流：遠期基線尚未建立 → 只在 morning 補查（evening 只掃近期）
    kiwi_only = _stored({TODAY: 1}, "kiwi", scanned=T0 - timedelta(days=1), far=None)
    assert scan_end(LEG, kiwi_only, AIRPORTS, "morning", TODAY) == (FULL, "整年（遠期基線尚未建立）")
    assert scan_end(LEG, kiwi_only, AIRPORTS, "evening", TODAY) == (NEAR, "近期")


def _cycle(far_day, today, slot="morning"):
    """far_day 完整掃過整年、昨天寫入過的航段在 today 的排程。"""
    stored = _stored({today + timedelta(days=200): 6000}, scanned=datetime.combine(today - timedelta(days=1), T0.timetz()),
                     far=datetime.combine(far_day, T0.timetz()))
    return scan_end(LEG, stored, AIRPORTS, slot, today)


def test_known_leg_scans_near_range_and_the_far_range_only_on_its_morning():
    # A-3：穩定狀態（上週同一天輪到遠期）回傳「輪到遠期」，不是逾期補查
    due = _due_day(LEG) + timedelta(days=7)
    assert _cycle(due - timedelta(days=7), due) == (date(due.year + 1, due.month, due.day), "整年（輪到遠期）")
    assert _cycle(due - timedelta(days=7), due, "evening") == (add_months(due, 3), "近期")
    assert _cycle(due - timedelta(days=6), due + timedelta(days=1))[1] == "近期"


def test_far_range_not_refreshed_for_more_than_seven_days_is_caught_up_only_in_the_morning():
    # B-2 補查、A-2、A-3（嚴格超過 7 天）、B-5（只在 morning）
    built = _due_day(LEG) + timedelta(days=1)  # 輪值日的隔天建立；之後的輪值日是 built+6、built+13
    assert _cycle(built, built + timedelta(days=7)) == (add_months(built + timedelta(days=7), 3), "近期")  # 剛好 7 天不算逾期
    late = built + timedelta(days=8)
    assert _cycle(built, late) == (add_months(late, 12), "整年（遠期超過 7 天未完整更新）")
    assert _cycle(built, late, "evening")[1] == "近期"
    year_ago = datetime(2025, 11, 1, tzinfo=timezone.utc)
    expired = _stored({date(2026, 1, 1): 5000}, scanned=year_ago, far=year_ago)
    assert scan_end(LEG, expired, AIRPORTS, "morning", TODAY)[0] == FULL
    assert scan_end(LEG, expired, AIRPORTS, "evening", TODAY)[0] == NEAR
    seasonal = _stored({}, scanned=year_ago, far=year_ago)  # 過期後變空表的季節航線：不會被當成無航班跳過 7 天
    assert scan_end(LEG, seasonal, AIRPORTS, "morning", TODAY) == (FULL, "整年（無航班重試）")


def test_morning_retry_round_never_repeats_a_full_year_scan_on_the_same_day():
    # B-5：同一台灣日期已由 morning 寫入過（第 1 次嘗試）→ 重試輪只掃近期
    stored = _stored({TODAY + timedelta(days=200): 6000}, scanned=T0, far=None)
    assert scan_end(LEG, stored, AIRPORTS, "morning", TODAY) == (NEAR, "近期")


def test_empty_google_calendar_is_skipped_for_seven_taiwan_days_then_rescanned_for_the_whole_year():
    # 2026-12-06T23:00Z＝台灣 12-07 07:00
    t = datetime(2026, 12, 6, 23, 0, tzinfo=timezone.utc)
    empty = _stored({}, scanned=t, far=t)
    for n in range(7):
        assert scan_end(LEG, empty, AIRPORTS, "morning", TODAY + timedelta(days=n)) == (None, "跳過（無航班，2026-12-14 morning 重試）")
    day7 = TODAY + timedelta(days=7)
    assert scan_end(LEG, empty, AIRPORTS, "evening", day7)[0] is None  # 重試整年只在 morning
    assert scan_end(LEG, empty, AIRPORTS, "morning", day7) == (date(2027, 12, 14), "整年（無航班重試）")


def test_kiwi_written_empty_calendars_are_never_treated_as_no_flights():
    assert scan_end(LEG, _stored({}, "kiwi"), AIRPORTS, "evening", TODAY) == (NEAR, "近期")


def test_merge_replaces_the_scanned_range_keeps_the_rest_and_drops_past_dates():
    old = {date(2026, 12, 6): 1, date(2026, 12, 8): 2, date(2026, 12, 9): 3, date(2027, 3, 7): 4, date(2027, 3, 8): 5}
    new = {date(2026, 12, 8): 20, date(2026, 12, 10): 30}
    assert merge_calendar(old, new, NEAR, TODAY) == {date(2026, 12, 8): 20, date(2026, 12, 10): 30, date(2027, 3, 8): 5}
    assert list(merge_calendar(old, {}, NEAR, TODAY)) == [date(2027, 3, 8)]
    # B-2：本次有日期沒載入時，範圍內沒拿到價格的舊日期保留（過去的日期仍清掉）
    assert merge_calendar(old, new, NEAR, TODAY, incomplete=True) == {
        date(2026, 12, 8): 20, date(2026, 12, 9): 3, date(2026, 12, 10): 30, date(2027, 3, 7): 4, date(2027, 3, 8): 5}
