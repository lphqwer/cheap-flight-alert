from scripts.smoke.actions_usage import FREE_MINUTES, max_legs, monthly_minutes


def test_monthly_minutes_formula():
    # 每輪 10 航段 × (60s + 0) = 10 分鐘，+1 分鐘開銷 → 11；兩輪 22 + 重試 2 → 24／天 × 30
    assert monthly_minutes(10, leg_s=60, confirm_s=0, candidates=0, sleep_s=0, overhead_min=1) == 720


def test_max_legs_is_largest_count_within_free_minutes():
    legs = max_legs(leg_s=60, confirm_s=0, candidates=0, sleep_s=0, overhead_min=1)
    assert monthly_minutes(legs, 60, 0, 0, 0, 1) <= FREE_MINUTES < monthly_minutes(legs + 1, 60, 0, 0, 0, 1)
