import sys

import pytest
from fli.search import SearchDates, SearchFlights

import scripts.smoke.actions_usage as au
from scripts.smoke.actions_usage import FREE_MINUTES, max_legs, monthly_minutes


def test_monthly_minutes_uses_31_day_month():
    # 每輪 10 航段 × 60s = 10 分鐘，+1 分鐘開銷 → 11；兩輪 22 + 重試 2 → 24／天 × 31
    assert monthly_minutes(10, leg_s=60, confirm_s=0, candidates=0, sleep_s=0, overhead_min=1) == 744


def test_reviewer_case_over_quota_in_31_day_month():
    # 30 天算是 1980（≤ 2000），31 天的月份會超額，必須判為不成立
    assert monthly_minutes(39, 37, 2.7, 100, 3, 1) > FREE_MINUTES


def test_max_legs_is_largest_count_within_free_minutes():
    legs = max_legs(leg_s=60, confirm_s=0, candidates=0, sleep_s=0, overhead_min=1)
    assert monthly_minutes(legs, 60, 0, 0, 0, 1) <= FREE_MINUTES < monthly_minutes(legs + 1, 60, 0, 0, 0, 1)


def test_empty_results_make_measurement_invalid(monkeypatch, capsys):
    monkeypatch.setattr(SearchDates, "search", lambda *a, **k: [])
    monkeypatch.setattr(SearchFlights, "search", lambda *a, **k: [])

    async def fake_kiwi(args):
        return ["{}"], {"itineraries": []}, False

    monkeypatch.setattr(au, "kiwi_search", fake_kiwi)
    monkeypatch.setattr(sys, "argv", ["actions_usage"])
    assert au.main() == 1
    last = capsys.readouterr().out.strip().splitlines()[-1]
    assert last.startswith("結論：不成立：量測無效") and "search_dates" in last
