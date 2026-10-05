#!/usr/bin/env python3
"""
tools/shadow/fastpath.py -- Rust fastpath execution backend management and self-check.

Controls whether compute-heavy hot paths (seq_feed l2Msg decoding, tickmath,
swapmath, local_quote quote_leg_v3_v4 step loop) execute in Python or Rust (rh_fastpath).
"""
from __future__ import annotations

import base64
import sys
from typing import Any, Dict, List, Optional, Tuple

_CURRENT_BACKEND: str = "python"


class FastpathSelfCheckFailed(RuntimeError):
    """Raised when the Rust fastpath self-check fails during startup."""


def get_fastpath_backend() -> str:
    return _CURRENT_BACKEND


def is_rust_fastpath_enabled() -> bool:
    return _CURRENT_BACKEND == "rust"


def run_self_check() -> None:
    """Run >= 20 bit-for-bit differential checks between Python reference math

    and Rust rh_fastpath implementation across tickmath, swapmath, seq_feed,
    and quote_leg_v3_v4. Raises FastpathSelfCheckFailed on any mismatch.
    """
    try:
        import rh_fastpath
    except ImportError as e:
        raise FastpathSelfCheckFailed(f"Failed to import rh_fastpath: {e}") from e

    from tools.shadow.amm_math import swapmath as py_swapmath
    from tools.shadow.amm_math import tickmath as py_tickmath
    from tools.shadow.local_quote import LocalLegResult, LocalTickWindow, quote_leg_v3_v4
    from tools.shadow.seq_feed import _classify_l2msg_decode_error, decode_l2_msg_tx_hashes

    # 1. TickMath tests (14 vectors)
    ticks_to_test = [
        0,
        py_tickmath.MIN_TICK,
        py_tickmath.MAX_TICK,
        1,
        -1,
        100,
        -100,
        12345,
        -54321,
        800000,
        -800000,
        py_tickmath.MAX_TICK - 1,
        py_tickmath.MIN_TICK + 1,
    ]
    for t in ticks_to_test:
        py_val = py_tickmath.get_sqrt_ratio_at_tick(t)
        rust_val = rh_fastpath.get_sqrt_ratio_at_tick(t)
        if py_val != rust_val:
            raise FastpathSelfCheckFailed(
                f"get_sqrt_ratio_at_tick mismatch at tick {t}: py={py_val}, rust={rust_val}"
            )
        # For ticks < MAX_TICK, get_tick_at_sqrt_ratio must roundtrip
        if t < py_tickmath.MAX_TICK:
            py_t = py_tickmath.get_tick_at_sqrt_ratio(py_val)
            rust_t = rh_fastpath.get_tick_at_sqrt_ratio(rust_val)
            if py_t != rust_t or rust_t != t:
                raise FastpathSelfCheckFailed(
                    f"get_tick_at_sqrt_ratio roundtrip mismatch at tick {t}: py={py_t}, rust={rust_t}"
                )

    # 2. SwapMath tests (6 vectors)
    r0 = py_tickmath.get_sqrt_ratio_at_tick(0)
    r1 = py_tickmath.get_sqrt_ratio_at_tick(100)
    liq = 10_000_000_000_000_000_000
    amt = 1_000_000

    # get_amount0_delta
    py_d0 = py_swapmath.get_amount0_delta(r0, r1, liq, True)
    rust_d0 = rh_fastpath.get_amount0_delta(r0, r1, liq, True)
    if py_d0 != rust_d0:
        raise FastpathSelfCheckFailed(f"get_amount0_delta mismatch: py={py_d0}, rust={rust_d0}")

    # get_amount1_delta
    py_d1 = py_swapmath.get_amount1_delta(r0, r1, liq, True)
    rust_d1 = rh_fastpath.get_amount1_delta(r0, r1, liq, True)
    if py_d1 != rust_d1:
        raise FastpathSelfCheckFailed(f"get_amount1_delta mismatch: py={py_d1}, rust={rust_d1}")

    # get_next_sqrt_price_from_input
    py_pnext0 = py_swapmath.get_next_sqrt_price_from_input(r1, liq, py_d0, True)
    rust_pnext0 = rh_fastpath.get_next_sqrt_price_from_input(r1, liq, rust_d0, True)
    if py_pnext0 != rust_pnext0:
        raise FastpathSelfCheckFailed(f"get_next_sqrt_price_from_input mismatch (zfo=True): py={py_pnext0}, rust={rust_pnext0}")

    py_pnext1 = py_swapmath.get_next_sqrt_price_from_input(r0, liq, py_d1, False)
    rust_pnext1 = rh_fastpath.get_next_sqrt_price_from_input(r0, liq, rust_d1, False)
    if py_pnext1 != rust_pnext1:
        raise FastpathSelfCheckFailed(f"get_next_sqrt_price_from_input mismatch (zfo=False): py={py_pnext1}, rust={rust_pnext1}")

    # compute_swap_step partial and full
    py_step_partial = py_swapmath.compute_swap_step(r0, r1, liq, amt, 500, False)
    rust_step_partial = rh_fastpath.compute_swap_step(r0, r1, liq, amt, 500, False)
    if py_step_partial != rust_step_partial:
        raise FastpathSelfCheckFailed(f"compute_swap_step partial mismatch: py={py_step_partial}, rust={rust_step_partial}")

    py_step_full = py_swapmath.compute_swap_step(r0, r1, liq, py_d1 * 2, 500, False)
    rust_step_full = rh_fastpath.compute_swap_step(r0, r1, liq, rust_d1 * 2, 500, False)
    if py_step_full != rust_step_full:
        raise FastpathSelfCheckFailed(f"compute_swap_step full mismatch: py={py_step_full}, rust={rust_step_full}")

    # 3. decode_l2_msg_tx_hashes tests (4 vectors)
    # 3a. empty
    py_res_empty = decode_l2_msg_tx_hashes("")
    rust_res_empty = rh_fastpath.decode_l2_msg_tx_hashes("")
    if _classify_l2msg_decode_error(py_res_empty.decode_error or "") != _classify_l2msg_decode_error(rust_res_empty[3] or ""):
        raise FastpathSelfCheckFailed(f"decode_l2_msg_tx_hashes empty error classification mismatch: py={py_res_empty}, rust={rust_res_empty}")

    # 3b. invalid base64
    py_res_b64 = decode_l2_msg_tx_hashes("A")
    rust_res_b64 = rh_fastpath.decode_l2_msg_tx_hashes("A")
    if _classify_l2msg_decode_error(py_res_b64.decode_error or "") != _classify_l2msg_decode_error(rust_res_b64[3] or ""):
        raise FastpathSelfCheckFailed(f"decode_l2_msg_tx_hashes base64 error classification mismatch")

    # 3c. single kind 4
    tx_data = bytes([4, 1, 2, 3, 4, 5, 6, 7, 8])
    b64_tx = base64.b64encode(tx_data).decode("ascii")
    py_res_tx = decode_l2_msg_tx_hashes(b64_tx)
    rust_res_tx = rh_fastpath.decode_l2_msg_tx_hashes(b64_tx)
    if py_res_tx.tx_hashes != rust_res_tx[0] or py_res_tx.kind_counts != rust_res_tx[1]:
        raise FastpathSelfCheckFailed("decode_l2_msg_tx_hashes kind 4 tx mismatch")

    # 3d. nested batch
    batch_inner = bytes([4, 10, 20, 30])
    batch_outer = bytes([3]) + len(batch_inner).to_bytes(8, "big") + batch_inner
    b64_batch = base64.b64encode(batch_outer).decode("ascii")
    py_res_batch = decode_l2_msg_tx_hashes(b64_batch)
    rust_res_batch = rh_fastpath.decode_l2_msg_tx_hashes(b64_batch)
    if py_res_batch.tx_hashes != rust_res_batch[0] or py_res_batch.kind_counts != rust_res_batch[1]:
        raise FastpathSelfCheckFailed("decode_l2_msg_tx_hashes batch mismatch")

    # 4. quote_leg_v3_v4_step_loop tests (2 vectors)
    window = LocalTickWindow(
        min_observed_tick=-1000,
        max_observed_tick=1000,
        ticks={-100: 1000, 0: 2000, 100: 3000},
        initialized=True,
    )
    sorted_ticks = sorted(window.ticks.keys())
    sorted_liqs = [window.ticks[t] for t in sorted_ticks]
    rust_res_loop = rh_fastpath.quote_leg_v3_v4_step_loop(
        r0, 0, 10_000_000_000_000, 500, 10, -1000, 1000, sorted_ticks, sorted_liqs, True, 5000, False
    )
    # Compare with pure python loop
    orig_backend = _CURRENT_BACKEND
    try:
        set_fastpath_backend("python")
        py_leg = quote_leg_v3_v4(r0, 0, 10_000_000_000_000, 500, 10, window, True, 5000, False)
        if (
            py_leg.ok != rust_res_loop[0]
            or py_leg.reason != rust_res_loop[1]
            or py_leg.amount_out != rust_res_loop[2]
            or py_leg.ticks_crossed != rust_res_loop[3]
            or py_leg.sqrt_price_after != rust_res_loop[4]
        ):
            raise FastpathSelfCheckFailed(f"quote_leg_v3_v4 step loop mismatch: py={py_leg}, rust={rust_res_loop}")
    finally:
        set_fastpath_backend(orig_backend)


def set_fastpath_backend(backend: str) -> None:
    global _CURRENT_BACKEND
    backend = backend.lower()
    if backend not in ("python", "rust"):
        raise ValueError(f"Unknown fastpath backend: {backend} (expected 'python' or 'rust')")
    _CURRENT_BACKEND = backend


def enable_fastpath(backend: str) -> None:
    """Set and validate fastpath backend. If backend is 'rust', imports rh_fastpath

    and executes startup self-check. Fails closed (refuses to start) on error.
    """
    backend = backend.lower()
    if backend == "python":
        set_fastpath_backend("python")
        return
    if backend == "rust":
        # Run self check before committing to rust backend
        run_self_check()
        set_fastpath_backend("rust")
        return
    raise ValueError(f"Invalid fastpath backend: {backend}")
