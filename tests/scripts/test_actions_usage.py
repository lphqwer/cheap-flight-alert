import sys
from types import SimpleNamespace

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


def test_failed_retries_count_toward_quota():
    # Reviewer 案例：evening 備援基準 1953，兩次完整重試各多 (41 − 1) 分鐘 → 2033，超過額度
    base = monthly_minutes(40, 42.5, 5.4, 100, 3, 1, evening_ratio=92 / 365)
    assert base == 1953
    assert monthly_minutes(40, 42.5, 5.4, 100, 3, 1, evening_ratio=92 / 365, failed_retries=2) == 2033 > FREE_MINUTES


def test_verdict_includes_retry_reserve(monkeypatch, capsys):
    # 固定量測值：每航段 42.5s、每次確認 5.4s、間隔 3s，與 Reviewer 重算條件相同
    ticks = iter([0, 42.5 * 31 / 365, 100, 105.4])
    monkeypatch.setattr(au, "time", SimpleNamespace(monotonic=lambda: next(ticks)))  # 只換掉本模組的計時
    monkeypatch.setattr(SearchDates, "search", lambda *a, **k: [1])
    monkeypatch.setattr(SearchFlights, "search", lambda *a, **k: [1])

    async def fake_kiwi(args):
        return [], {"itineraries": [{"price": 1}]}, False

    monkeypatch.setattr(au, "kiwi_search", fake_kiwi)
    monkeypatch.setattr(sys, "argv", ["actions_usage", "--sleep", "3", "--failed-retries", "2"])
    assert au.main() == 1
    assert "即使套用 evening 3 個月備援仍超過" in capsys.readouterr().out.strip().splitlines()[-1]


@pytest.mark.parametrize("kiwi_result", [
    ([], {"itineraries": []}, False),
    (['{"itineraries": []}'], {"itineraries": []}, False),
    (['{"itineraries": []}'], None, False),
    (["not json"], None, False),
    (['{"itineraries": [{"price": 1}]}'], None, True),
])
def test_kiwi_without_itineraries_makes_measurement_invalid(monkeypatch, capsys, kiwi_result):
    monkeypatch.setattr(SearchDates, "search", lambda *a, **k: [1])
    monkeypatch.setattr(SearchFlights, "search", lambda *a, **k: [1])

    async def fake_kiwi(args):
        return kiwi_result

    monkeypatch.setattr(au, "kiwi_search", fake_kiwi)
    monkeypatch.setattr(sys, "argv", ["actions_usage"])
    assert au.main() == 1
    assert "Kiwi search-flight" in capsys.readouterr().out.strip().splitlines()[-1]


@pytest.mark.parametrize("argv", [["--failed-retries", "-1"], ["--failed-retries", "-20"], ["--sleep", "-100"],
                                  ["--legs", "-5"], ["--sample-days", "0"]])
def test_invalid_numbers_rejected_before_any_query(monkeypatch, argv):
    def no_query(*a, **k):
        raise AssertionError("不應發出任何查詢")

    monkeypatch.setattr(SearchDates, "search", no_query)
    monkeypatch.setattr(SearchFlights, "search", no_query)
    monkeypatch.setattr(au, "kiwi_search", no_query)
    monkeypatch.setattr(sys, "argv", ["actions_usage", *argv])
    with pytest.raises(SystemExit) as info:
        au.main()
    assert info.value.code != 0
