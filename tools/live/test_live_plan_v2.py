"""Tests for ArbExecutorV2 guarded execution in tools/live/live_plan.py."""
from __future__ import annotations

from typing import Any, Dict

import pytest

from tools.live.arbplan import EXECUTE_ARB_GUARDED_SELECTOR, EXECUTE_ARB_SELECTOR, LegSpec
from tools.live.arbplan_decode import decode_execute_arb_guarded_calldata
from tools.live.governor import USDG_ADDR, WETH_ADDR
from tools.live.live_plan import PLAN_V2_GUARD_UNAVAILABLE, LivePlanConfig, build_live_plan
from tools.live.test_live_plan import POOL_A, POOL_B, cfg, make_order, plan_for, v3_leg, v2_leg


def test_live_plan_v2_success():
    order = make_order(
        guard_observed=[
            {"pool": POOL_A, "kind": "v3", "value": 10**18, "block": 77000000, "log_index": 1},
            {"pool": POOL_B, "kind": "v3", "value": 2 * 10**18, "block": 77000000, "log_index": 2},
        ]
    )
    c = cfg(executor_version="v2")
    res = plan_for(order, c=c)
    assert res.ok is True
    assert res.reject_code == ""
    assert res.calldata.startswith(EXECUTE_ARB_GUARDED_SELECTOR)
    decoded = decode_execute_arb_guarded_calldata(res.calldata)
    assert len(decoded["guards"]) == 2
    assert decoded["guards"][0]["target"].lower() == POOL_A.lower()
    assert decoded["guards"][1]["target"].lower() == POOL_B.lower()



def test_live_plan_v2_missing_guard_observed_rejected():
    order = make_order()
    assert "guard_observed" not in order
    c = cfg(executor_version="v2")
    res = plan_for(order, c=c)
    assert res.ok is False
    assert res.reject_code == PLAN_V2_GUARD_UNAVAILABLE


def test_live_plan_v2_empty_guard_observed_rejected():
    order = make_order(guard_observed=[])
    c = cfg(executor_version="v2")
    res = plan_for(order, c=c)
    assert res.ok is False
    assert res.reject_code == PLAN_V2_GUARD_UNAVAILABLE


def test_live_plan_v2_partial_guard_observed_rejected():
    # Only POOL_A, POOL_B missing
    order = make_order(
        guard_observed=[
            {"pool": POOL_A, "kind": "v3", "value": 10**18, "block": 77000000, "log_index": 1},
        ]
    )
    c = cfg(executor_version="v2")
    res = plan_for(order, c=c)
    assert res.ok is False
    assert res.reject_code == PLAN_V2_GUARD_UNAVAILABLE


def test_live_plan_v1_ignores_guard_observed():
    order = make_order(
        guard_observed=[
            {"pool": POOL_A, "kind": "v3", "value": 10**18, "block": 77000000, "log_index": 1},
            {"pool": POOL_B, "kind": "v3", "value": 2 * 10**18, "block": 77000000, "log_index": 2},
        ]
    )
    c = cfg(executor_version="v1")
    res = plan_for(order, c=c)
    assert res.ok is True
    assert res.calldata.startswith(EXECUTE_ARB_SELECTOR)

