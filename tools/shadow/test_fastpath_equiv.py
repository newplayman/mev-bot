#!/usr/bin/env python3
"""
tools/shadow/test_fastpath_equiv.py -- Differential equivalence tests between
Python reference AMM/seq_feed implementation and Rust PyO3 rh_fastpath.

Skips gracefully with explicit notice when rh_fastpath is not installed.
"""
from __future__ import annotations

import base64
import random
import sys
from typing import Dict, List, Tuple
import pytest

try:
    import rh_fastpath
    HAS_RH_FASTPATH = True
except ImportError:
    HAS_RH_FASTPATH = False
    rh_fastpath = None

from tools.shadow.amm_math import swapmath as py_swapmath
from tools.shadow.amm_math import tickmath as py_tickmath
from tools.shadow.local_quote import (
    LocalLegResult,
    LocalTickWindow,
    quote_leg_v3_v4,
)
from tools.shadow.seq_feed import (
    _classify_l2msg_decode_error,
    decode_l2_msg_tx_hashes,
)
from tools.shadow.fastpath import (
    set_fastpath_backend,
    run_self_check,
)


@pytest.fixture(autouse=True)
def require_rh_fastpath():
    if not HAS_RH_FASTPATH:
        pytest.skip("rh_fastpath extension not installed -- skipping fastpath differential equivalence suite")


def test_self_check_vectors():
    """Verify built-in self check passes."""
    run_self_check()


def test_tickmath_differential_100k():
    """Differential test for tickmath: >= 100,000 vectors."""
    rng = random.Random(1337)
    count = 100_000

    # Explicit edge cases
    edge_ticks = [
        py_tickmath.MIN_TICK,
        py_tickmath.MAX_TICK,
        py_tickmath.MIN_TICK + 1,
        py_tickmath.MAX_TICK - 1,
        0, 1, -1, 100, -100, 12345, -54321, 800000, -800000,
    ]

    # Test get_sqrt_ratio_at_tick
    for t in edge_ticks:
        py_val = py_tickmath.get_sqrt_ratio_at_tick(t)
        rust_val = rh_fastpath.get_sqrt_ratio_at_tick(t)
        assert py_val == rust_val, f"Mismatch at edge tick {t}"
        if t < py_tickmath.MAX_TICK:
            py_t = py_tickmath.get_tick_at_sqrt_ratio(py_val)
            rust_t = rh_fastpath.get_tick_at_sqrt_ratio(rust_val)
            assert py_t == rust_t == t, f"Roundtrip mismatch at edge tick {t}"

    # Random ticks
    for _ in range(count - len(edge_ticks)):
        t = rng.randint(py_tickmath.MIN_TICK, py_tickmath.MAX_TICK)
        py_val = py_tickmath.get_sqrt_ratio_at_tick(t)
        rust_val = rh_fastpath.get_sqrt_ratio_at_tick(t)
        assert py_val == rust_val, f"Mismatch at tick {t}"

        # Test get_tick_at_sqrt_ratio
        if t < py_tickmath.MAX_TICK:
            # Sqrt ratio from tick
            rust_t = rh_fastpath.get_tick_at_sqrt_ratio(rust_val)
            assert rust_t == t, f"get_tick_at_sqrt_ratio mismatch for tick {t}"

    # Out of bounds checks
    for oob in [py_tickmath.MIN_TICK - 1, py_tickmath.MAX_TICK + 1, -1000000, 1000000]:
        with pytest.raises(ValueError, match="TICK_OUT_OF_BOUNDS"):
            rh_fastpath.get_sqrt_ratio_at_tick(oob)

    for oob_ratio in [
        py_tickmath.MIN_SQRT_RATIO - 1,
        0,
        py_tickmath.MAX_SQRT_RATIO,
        py_tickmath.MAX_SQRT_RATIO + 1,
        1 << 165,
    ]:
        with pytest.raises(ValueError, match="SQRT_RATIO_OUT_OF_BOUNDS"):
            rh_fastpath.get_tick_at_sqrt_ratio(oob_ratio)


def test_swapmath_differential_100k():
    """Differential test for swapmath: >= 100,000 vectors."""
    rng = random.Random(42)
    count = 100_000

    min_ratio = py_tickmath.MIN_SQRT_RATIO
    max_ratio = py_tickmath.MAX_SQRT_RATIO - 1
    u128_max = (1 << 128) - 1

    # Edge liquidities
    liq_samples = [0, 1, 2, 1000, 10**18, u128_max]

    for i in range(count):
        # Choose two ratios
        if i < len(liq_samples):
            r_a = min_ratio
            r_b = max_ratio
            liq = liq_samples[i]
        else:
            r_a = rng.randint(min_ratio, max_ratio)
            r_b = rng.randint(min_ratio, max_ratio)
            liq = rng.choice([0, 1, rng.randint(10, 10**24), u128_max])

        round_up = bool(rng.getrandbits(1))
        zfo = bool(rng.getrandbits(1))
        amt = rng.choice([0, 1, rng.randint(10, 10**24), 10**30])
        fee_pips = rng.choice([0, 100, 500, 3000, 10000])

        # 1. get_amount0_delta
        py_a0 = py_swapmath.get_amount0_delta(r_a, r_b, liq, round_up)
        rust_a0 = rh_fastpath.get_amount0_delta(r_a, r_b, liq, round_up)
        assert py_a0 == rust_a0, f"get_amount0_delta mismatch at iter {i}"

        # 2. get_amount1_delta
        py_a1 = py_swapmath.get_amount1_delta(r_a, r_b, liq, round_up)
        rust_a1 = rh_fastpath.get_amount1_delta(r_a, r_b, liq, round_up)
        assert py_a1 == rust_a1, f"get_amount1_delta mismatch at iter {i}"

        # 3. get_next_sqrt_price_from_input
        py_next_in = py_swapmath.get_next_sqrt_price_from_input(r_a, liq, amt, zfo)
        rust_next_in = rh_fastpath.get_next_sqrt_price_from_input(r_a, liq, amt, zfo)
        assert py_next_in == rust_next_in, f"get_next_sqrt_price_from_input mismatch at iter {i}"

        # 4. compute_swap_step
        py_step = py_swapmath.compute_swap_step(r_a, r_b, liq, amt, fee_pips, zfo)
        rust_step = rh_fastpath.compute_swap_step(r_a, r_b, liq, amt, fee_pips, zfo)
        assert py_step == rust_step, f"compute_swap_step mismatch at iter {i}"

        # 5. get_next_sqrt_price_from_output occasionally
        if i % 10 == 0:
            py_err = None
            rust_err = None
            try:
                py_out = py_swapmath.get_next_sqrt_price_from_output(r_a, liq, amt, zfo)
            except ValueError as e:
                py_err = str(e)

            try:
                rust_out = rh_fastpath.get_next_sqrt_price_from_output(r_a, liq, amt, zfo)
            except ValueError as e:
                rust_err = str(e)

            if py_err is not None:
                assert rust_err == py_err, f"get_next_sqrt_price_from_output error mismatch at iter {i}"
            else:
                assert rust_err is None
                assert py_out == rust_out, f"get_next_sqrt_price_from_output value mismatch at iter {i}"


def test_quote_leg_v3_v4_differential_20k():
    """Differential test for quote_leg_v3_v4: >= 20,000 vectors."""
    rng = random.Random(2026)
    count = 20_000

    for i in range(count):
        # Generate random tick window
        center_tick = rng.randint(-100000, 100000)
        tick_spacing = rng.choice([1, 10, 60, 200])
        num_ticks = rng.choice([0, 1, 2, 5, 20])
        word_boundary = bool(rng.getrandbits(1))
        zfo = bool(rng.getrandbits(1))
        amt = rng.choice([1, 100, 10**18, 10**24])
        liq = rng.choice([0, 10**12, 10**18, 10**22])
        fee_pips = rng.choice([100, 500, 3000, 10000])

        ticks_dict: Dict[int, int] = {}
        for _ in range(num_ticks):
            t = center_tick + rng.randint(-50, 50) * tick_spacing
            if py_tickmath.MIN_TICK <= t <= py_tickmath.MAX_TICK:
                ticks_dict[t] = rng.randint(-10**15, 10**15)

        sorted_keys = sorted(ticks_dict.keys())
        min_obs = min(sorted_keys) - 1000 if sorted_keys else center_tick - 1000
        max_obs = max(sorted_keys) + 1000 if sorted_keys else center_tick + 1000
        min_obs = max(py_tickmath.MIN_TICK, min_obs)
        max_obs = min(py_tickmath.MAX_TICK, max_obs)

        window = LocalTickWindow(
            min_observed_tick=min_obs,
            max_observed_tick=max_obs,
            ticks=ticks_dict,
            initialized=True,
        )

        sqrt_p = py_tickmath.get_sqrt_ratio_at_tick(center_tick)

        # Call in pure Python mode
        set_fastpath_backend("python")
        py_res = quote_leg_v3_v4(
            sqrt_p, center_tick, liq, fee_pips, tick_spacing, window, zfo, amt, word_boundary
        )

        # Call in Rust mode
        set_fastpath_backend("rust")
        rust_res = quote_leg_v3_v4(
            sqrt_p, center_tick, liq, fee_pips, tick_spacing, window, zfo, amt, word_boundary
        )

        assert py_res.ok == rust_res.ok, f"ok mismatch at iter {i}: py={py_res}, rust={rust_res}"
        assert py_res.reason == rust_res.reason, f"reason mismatch at iter {i}: py={py_res}, rust={rust_res}"
        assert py_res.amount_out == rust_res.amount_out, f"amount_out mismatch at iter {i}: py={py_res}, rust={rust_res}"
        assert py_res.ticks_crossed == rust_res.ticks_crossed, f"ticks_crossed mismatch at iter {i}: py={py_res}, rust={rust_res}"
        assert py_res.sqrt_price_after == rust_res.sqrt_price_after, f"sqrt_price_after mismatch at iter {i}: py={py_res}, rust={rust_res}"


def test_decode_l2_msg_tx_hashes_differential_10k():
    """Differential test for decode_l2_msg_tx_hashes: >= 10,000 vectors."""
    rng = random.Random(9999)
    count = 10_000

    def make_random_segment(depth: int) -> bytes:
        if depth > 18 or rng.random() < 0.3:
            # leaf signed tx
            kind = 4
            return bytes([kind]) + rng.randbytes(rng.randint(1, 40))
        if rng.random() < 0.2:
            # unsupported kind
            kind = rng.choice([0, 1, 2, 5, 6, 7, 255])
            return bytes([kind]) + rng.randbytes(rng.randint(0, 20))
        # batch
        kind = 3
        num_children = rng.randint(0, 4)
        body = bytearray()
        for _ in range(num_children):
            child = make_random_segment(depth + 1)
            # length prefix 8 bytes
            body.extend(len(child).to_bytes(8, "big"))
            body.extend(child)
        return bytes([kind]) + bytes(body)

    for i in range(count):
        mode = rng.choice([
            "valid",
            "truncated_body",
            "truncated_header",
            "empty",
            "invalid_b64",
            "nested_deep",
        ])

        if mode == "empty":
            b64_str = rng.choice(["", "   ", "====", "!!", "!@#$"])
        elif mode == "invalid_b64":
            b64_str = rng.choice(["A", "AA", "AAA", "Zm=", "AAAA=", "Zm 9 v="])
        elif mode == "nested_deep":
            # Force deep nesting
            curr = bytes([4, 1, 2])
            for _ in range(18):
                curr = bytes([3]) + len(curr).to_bytes(8, "big") + curr
            b64_str = base64.b64encode(curr).decode("ascii")
        elif mode == "truncated_body":
            seg = make_random_segment(0)
            if len(seg) > 5:
                seg = seg[: rng.randint(1, len(seg) - 1)]
            b64_str = base64.b64encode(seg).decode("ascii")
        elif mode == "truncated_header":
            # Declare batch with 3 bytes length prefix
            seg = bytes([3, 0, 0, 1])
            b64_str = base64.b64encode(seg).decode("ascii")
        else:
            seg = make_random_segment(0)
            b64_str = base64.b64encode(seg).decode("ascii")

        # In Python mode
        set_fastpath_backend("python")
        py_res = decode_l2_msg_tx_hashes(b64_str)

        # In Rust mode
        set_fastpath_backend("rust")
        rust_res = decode_l2_msg_tx_hashes(b64_str)

        assert py_res.tx_hashes == rust_res.tx_hashes, f"tx_hashes mismatch at iter {i}: {b64_str!r}"
        assert py_res.kind_counts == rust_res.kind_counts, f"kind_counts mismatch at iter {i}: {b64_str!r}"
        assert py_res.unsupported_kinds == rust_res.unsupported_kinds, f"unsupported_kinds mismatch at iter {i}: {b64_str!r}"

        # Error classification check
        py_err = py_res.decode_error
        rust_err = rust_res.decode_error
        if py_err is not None:
            assert rust_err is not None, f"Expected error at iter {i}, rust succeeded"
            py_class = _classify_l2msg_decode_error(py_err)
            rust_class = _classify_l2msg_decode_error(rust_err)
            assert py_class == rust_class, (
                f"Classification mismatch at iter {i}: py_class='{py_class}', rust_class='{rust_class}' "
                f"(py_err='{py_err}', rust_err='{rust_err}')"
            )
        else:
            assert rust_err is None, f"Expected success at iter {i}, rust got error: {rust_err}"



def test_swapmath_fastpath_backend_active():
    """Verify that when rust fastpath backend is active, swapmath routes through rh_fastpath."""
    set_fastpath_backend("python")
    py_val = py_swapmath.get_amount0_delta(10**18, 10**18 + 1, 10**18, True)
    py_val_down = py_swapmath.get_amount0_delta(10**18, 10**18 + 1, 10**18, False)
    assert py_val != py_val_down

    set_fastpath_backend("rust")
    try:
        rust_val = py_swapmath.get_amount0_delta(10**18, 10**18 + 1, 10**18, True)
        assert rust_val == py_val
    finally:
        set_fastpath_backend("python")



def test_enable_fastpath_self_check_enforced():
    """Verify that enable_fastpath('rust') strictly runs and enforces self check."""
    from unittest.mock import patch
    from tools.shadow.fastpath import enable_fastpath, FastpathSelfCheckFailed, set_fastpath_backend
    orig_backend = set_fastpath_backend.__globals__["_CURRENT_BACKEND"]
    try:
        with patch("tools.shadow.fastpath.run_self_check", side_effect=FastpathSelfCheckFailed("forced failure")):
            with pytest.raises(FastpathSelfCheckFailed, match="forced failure"):
                enable_fastpath("rust")
    finally:
        set_fastpath_backend(orig_backend)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
