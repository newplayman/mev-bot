#!/usr/bin/env python3
"""
tools/test_shadow_verify_local_quote.py -- R16-LOCALQUOTE coordinator-review
follow-up (2026-09-26): zero-network regression test for
tools/shadow/verify_local_quote.py's resolve_leg_order(), which fixes the
"pool_a is always leg1" bug that made every direction=2 record in this
task's original wei-exact verification run compare the wrong pool's output
against the recorded leg1 (see ExecSimArbV4.sol::executeArbMixed: leg1
executes on `(direction==1) ? legA : legB`).
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.verify_local_quote import resolve_leg_order

META_A = {"pool": "0xaaaa", "is_v3": True}
META_B = {"pool": "0xbbbb", "is_v4": True}


def test_direction_1_leg1_is_pool_a():
    order = resolve_leg_order(1, "0xaaaa", META_A, "0xbbbb", META_B)
    assert order == ("0xaaaa", META_A, "0xbbbb", META_B)


def test_direction_2_leg1_is_pool_b():
    order = resolve_leg_order(2, "0xaaaa", META_A, "0xbbbb", META_B)
    assert order == ("0xbbbb", META_B, "0xaaaa", META_A)


def test_unrecognized_direction_returns_none_not_a_guess():
    assert resolve_leg_order(0, "0xaaaa", META_A, "0xbbbb", META_B) is None
    assert resolve_leg_order(None, "0xaaaa", META_A, "0xbbbb", META_B) is None
    assert resolve_leg_order(3, "0xaaaa", META_A, "0xbbbb", META_B) is None
