import subprocess
import sys
from collections import Counter
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from execution.price_check.services.itinerary_composer import add_months
from execution.price_check.services.route_planner import Leg
from execution.price_check.services.scan_planner import StoredCalendar, apply_scan, far_scan_due, merge_calendar, scan_end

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
    assert scan_end(LEG, kiwi_only, AIRPORTS, "morning", TODAY) == (FULL, "整年（待補查）")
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
    assert scan_end(LEG, empty, AIRPORTS, "evening", day7)[0] == date(2027, 3, 14)  # 到期後 evening 掃近期，整年等 morning
    assert scan_end(LEG, empty, AIRPORTS, "morning", day7) == (date(2027, 12, 14), "整年（無航班重試）")


def test_kiwi_written_empty_calendars_are_never_treated_as_no_flights():
    assert scan_end(LEG, _stored({}, "kiwi"), AIRPORTS, "evening", TODAY) == (NEAR, "近期")


# --- 狀態機（Review r3）：狀態 × 時段 × 本輪掃描結果，之後 Google 正常 12 天 ---

DUE = _due_day(LEG) + timedelta(days=14)  # LEG 輪到遠期的一天


def _at(day, slot):
    """台灣 09:17（morning、Kiwi 備援輪）、09:47（morning 重試）、19:17（evening）。"""
    hour, minute = {"morning": (1, 17), "kiwi": (1, 17), "retry": (1, 47), "evening": (11, 17)}[slot]
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=timezone.utc)


def _drop_every(n):
    def scan(start, end):
        days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
        lost = set(days[::n])
        return {d: 5000 for d in days if d not in lost}, len(lost)
    return scan


RESULTS = {  # 本輪掃描結果：(價格, 沒載入的日期數)
    "完整": lambda start, end: ({start + timedelta(days=i): 5000 for i in range((end - start).days + 1)}, 0),
    "≤10%未載入": _drop_every(20),
    ">10%未載入": _drop_every(4),
    "乾淨回空": lambda start, end: ({}, 0),
}


def _states(today):
    prev_evening = _at(today - timedelta(days=1), "evening")

    def far(n):
        return _at(today - timedelta(days=n), "morning")
    some = {today + timedelta(days=200): 6000}
    return {
        "未建立": None,
        "舊版（airports NULL）": StoredCalendar(some, "google", prev_evening, None, None),
        "機場已變更": StoredCalendar(some, "google", prev_evening, "TPE,TSA>OLD", far(3)),
        "待補查": StoredCalendar(some, "google", prev_evening, AIRPORTS, None),
        "新鮮": StoredCalendar(some, "google", prev_evening, AIRPORTS, far(3)),
        "新鮮（上週輪值）": StoredCalendar(some, "google", prev_evening, AIRPORTS, far(7)),
        "逾期（只剩過期價格）": StoredCalendar({today - timedelta(days=30): 5000}, "google", far(400), AIRPORTS, far(400)),
        "無航班（未到期）": StoredCalendar({}, "google", prev_evening, AIRPORTS, far(3)),
        "無航班（今天到期）": StoredCalendar({}, "google", prev_evening, AIRPORTS, far(7)),
        "Kiwi 寫入的空表": StoredCalendar({}, "kiwi", prev_evening, AIRPORTS, far(3)),
    }


def _round(stored, slot, result, today):
    """跑一輪（同 run_price_check：機場不一致的舊表不沿用），回傳 (寫入後, 是否整年掃描)。"""
    now = _at(today, slot)
    valid = stored if stored and stored.airports == AIRPORTS else None
    if slot == "kiwi":  # Kiwi 備援輪：不看 Google 計畫，3 個月
        end = add_months(today, 3)
        return apply_scan(valid, RESULTS[result](today, end)[0], end, 0, "kiwi", AIRPORTS, now, today), False
    end, _ = scan_end(LEG, stored, AIRPORTS, "morning" if slot == "retry" else slot, today)
    if end is None:
        return stored, False
    prices, failed = RESULTS[result](today, end)
    return apply_scan(valid, prices, end, failed, "google", AIRPORTS, now, today), end == add_months(today, 12)


@pytest.mark.parametrize("result", list(RESULTS))
@pytest.mark.parametrize("slot", ["morning", "retry", "evening", "kiwi"])
@pytest.mark.parametrize("name", list(_states(TODAY)))
@pytest.mark.parametrize("today", [DUE, DUE + timedelta(days=3)], ids=["輪到遠期", "非輪值日"])
def test_state_machine_keeps_the_far_range_fresh_and_scans_a_year_at_most_once_a_day(today, name, slot, result):
    stored = _states(today)[name]
    if slot == "retry" and stored is not None:
        stored = replace(stored, scanned_at=_at(today, "morning"))  # 第 1 次嘗試已寫入價格表
    far0 = stored.far_scanned_at if stored and stored.airports == AIRPORTS else None
    full_days, complete_days = Counter(), []

    def run(stored, slot, result, day):
        new, full = _round(stored, slot, result, day)
        if full:
            full_days[day] += 1
            if new.far_scanned_at == _at(day, slot):
                complete_days.append(day)
        return new

    stored = run(stored, slot, result, today)
    unfinished = bool(full_days) and not complete_days  # 本輪掃了整年但明顯被限流（>10% 或空表有日期沒載入）
    rest ={"morning": ["retry", "evening"], "kiwi": ["retry", "evening"], "retry": ["evening"], "evening": []}[slot]
    for day, s in [(today, s) for s in rest] + [(today + timedelta(days=n), s) for n in range(1, 13)
                                               for s in ("morning", "retry", "evening")]:
        stored = run(stored, s, "完整", day)

    assert max(full_days.values()) == 1, full_days  # 同一航段一天最多一次整年
    # 遠期距上次完整整年掃描不超過 8 天；本輪整年沒完成時，下一個 morning 一定補查（B-6，不論舊基線多新）
    deadline = today + timedelta(days=1)
    if far0 and not unfinished:
        deadline = max(_taiwan(far0) + timedelta(days=8), deadline)
    assert complete_days and complete_days[0] <= deadline, (complete_days, deadline)
    assert all((b - a).days <= 8 for a, b in zip(complete_days, complete_days[1:])), complete_days


def _taiwan(t):
    return (t + timedelta(hours=8)).date()


def test_merge_replaces_the_scanned_range_keeps_the_rest_and_drops_past_dates():
    old = {date(2026, 12, 6): 1, date(2026, 12, 8): 2, date(2026, 12, 9): 3, date(2027, 3, 7): 4, date(2027, 3, 8): 5}
    new = {date(2026, 12, 8): 20, date(2026, 12, 10): 30}
    assert merge_calendar(old, new, NEAR, TODAY) == {date(2026, 12, 8): 20, date(2026, 12, 10): 30, date(2027, 3, 8): 5}
    assert list(merge_calendar(old, {}, NEAR, TODAY)) == [date(2027, 3, 8)]
    # B-2：本次有日期沒載入時，範圍內沒拿到價格的舊日期保留（過去的日期仍清掉）
    assert merge_calendar(old, new, NEAR, TODAY, incomplete=True) == {
        date(2026, 12, 8): 20, date(2026, 12, 9): 3, date(2026, 12, 10): 30, date(2027, 3, 7): 4, date(2027, 3, 8): 5}
