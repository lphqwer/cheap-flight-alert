import json
from pathlib import Path

import pytest

from execution.price_check.services.route_planner import Destination, Subscription

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def destinations():
    return [Destination(**d) for d in json.loads((FIXTURES / "destinations.json").read_text(encoding="utf-8"))]


@pytest.fixture
def make_sub():
    def make(**kw):
        base = dict(id=1, email="a@example.com", status="active", origins=("TPE,TSA",), cities=("東京",), anytime=True,
                    min_days=3, max_days=3, stops="nonstop", threshold_pct=20)
        return Subscription(**{**base, **kw})
    return make
