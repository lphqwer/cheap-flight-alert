import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from execution.price_check.services.route_planner import Leg
from execution.price_check.services.scan_planner import StoredCalendar, far_scan_due, merge_calendar, scan_end

TODAY = date(2026, 12, 7)
NEAR, FULL = date(2027, 3, 7), date(2027, 12, 7)
LEG = Leg("TPE,TSA", "TYO", "nonstop", "outbound")
LEGS = [Leg(o, c, s, "outbound") for o in ("TPE,TSA", "KHH", "RMQ") for c in ("TYO", "OSA", "SEL", "PAR", "PEK")
        for s in ("nonstop", "one_stop")]


def _due_day(leg):
    return next(TODAY + timedelta(days=n) for n in range(7) if far_scan_due(leg, TODAY + timedelta(days=n)))


def _stored(prices, source="google", scanned=datetime(2026, 12, 7, 1, 17, tzinfo=timezone.utc)):
    return StoredCalendar(prices, source, scanned)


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
    assert scan_end(LEG, None, "morning", TODAY) == (FULL, "整年（新航段）")
    assert scan_end(LEG, None, "evening", TODAY) == (FULL, "整年（新航段）")


def test_known_leg_scans_near_range_and_the_far_range_only_on_its_morning():
    due = _due_day(LEG)
    stored = _stored({due: 5000, due + timedelta(days=200): 6000})
    assert scan_end(LEG, stored, "morning", due)[0] == date(due.year + 1, due.month, due.day)
    assert scan_end(LEG, stored, "evening", due)[1] == "近期"
    other = due + timedelta(days=1)
    assert scan_end(LEG, stored, "morning", other)[1] == "近期"


def test_empty_google_calendar_is_skipped_for_seven_taiwan_days_then_rescanned_for_the_whole_year():
    # 2026-12-06T23:00Z＝台灣 12-07 07:00
    empty = _stored({}, scanned=datetime(2026, 12, 6, 23, 0, tzinfo=timezone.utc))
    for n in range(7):
        assert scan_end(LEG, empty, "morning", TODAY + timedelta(days=n)) == (None, "跳過（無航班，2026-12-14 重試）")
    day7 = TODAY + timedelta(days=7)
    assert scan_end(LEG, empty, "evening", day7) == (date(2027, 12, 14), "整年（無航班重試）")


def test_kiwi_written_calendars_are_never_treated_as_no_flights():
    assert scan_end(LEG, _stored({}, "kiwi"), "evening", TODAY) == (FULL, "整年（無航班重試）")
    near_only = _stored({TODAY + timedelta(days=10): 5000}, "kiwi")
    assert scan_end(LEG, near_only, "evening", TODAY) == (FULL, "整年（只有 Kiwi 近期價格）")
    with_far = _stored({TODAY + timedelta(days=10): 5000, TODAY + timedelta(days=200): 5000}, "kiwi")
    assert scan_end(LEG, with_far, "evening", TODAY) == (NEAR, "近期")


def test_merge_replaces_the_scanned_range_keeps_the_rest_and_drops_past_dates():
    old = {date(2026, 12, 6): 1, date(2026, 12, 8): 2, date(2026, 12, 9): 3, date(2027, 3, 7): 4, date(2027, 3, 8): 5}
    new = {date(2026, 12, 8): 20, date(2026, 12, 10): 30}
    assert merge_calendar(old, new, NEAR) == {date(2026, 12, 8): 20, date(2026, 12, 10): 30, date(2027, 3, 8): 5}
    assert list(merge_calendar(old, {}, NEAR)) == [date(2027, 3, 8)]
