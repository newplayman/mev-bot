from __future__ import annotations

import importlib.util
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "t004_r017_rewards_competition.py"
SPEC = importlib.util.spec_from_file_location("t004_r017_rewards_competition", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_nearest_prior_never_uses_future_point_and_keeps_age():
    points = [{"x": 0, "y": 1.0}, {"x": 1000, "y": 2.0}, {"x": 2000, "y": 3.0}]
    price, age = MODULE.nearest_prior(points, 1999)
    assert str(price) == "2.0"
    assert age == 999


def test_bucket_boundaries_are_explicit_and_unknown_stays_unknown():
    from decimal import Decimal
    assert MODULE.bucket(None) == "unknown"
    assert MODULE.bucket(Decimal("99.99")) == "<$100"
    assert MODULE.bucket(Decimal("100")) == "$100–<$1k"
    assert MODULE.bucket(Decimal("1000")) == "$1k–<$10k"
    assert MODULE.bucket(Decimal("10000")) == "≥$10k"
