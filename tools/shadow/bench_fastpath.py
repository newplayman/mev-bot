#!/usr/bin/env python3
"""
tools/shadow/bench_fastpath.py -- Microbenchmark comparing Python vs Rust (rh_fastpath)
latencies (p50 and p90 in microseconds) across tickmath, swapmath, seq_feed decode,
and quote_leg_v3_v4 across 1, 5, and 20 tick crossings.
"""
from __future__ import annotations

import base64
import time
from typing import Callable, List, Tuple

from tools.shadow.amm_math import swapmath, tickmath
from tools.shadow.local_quote import LocalTickWindow, quote_leg_v3_v4
from tools.shadow.seq_feed import decode_l2_msg_tx_hashes
from tools.shadow.fastpath import set_fastpath_backend


def measure(fn: Callable[[], None], n_runs: int = 2000, warmup: int = 200) -> Tuple[float, float]:
    for _ in range(warmup):
        fn()
    durations = []
    for _ in range(n_runs):
        t0 = time.perf_counter_ns()
        fn()
        t1 = time.perf_counter_ns()
        durations.append((t1 - t0) / 1000.0)  # microseconds
    durations.sort()
    p50 = durations[int(len(durations) * 0.50)]
    p90 = durations[int(len(durations) * 0.90)]
    return p50, p90


def build_quote_window(num_crossings: int, tick_spacing: int = 10, start_tick: int = 0) -> Tuple[LocalTickWindow, int]:
    ticks = {}
    curr = start_tick
    for i in range(1, num_crossings + 1):
        t = curr + i * tick_spacing
        ticks[t] = 10**18  # Net liquidity delta
    min_obs = start_tick - 5000
    max_obs = start_tick + (num_crossings + 10) * tick_spacing
    window = LocalTickWindow(
        min_observed_tick=min_obs,
        max_observed_tick=max_obs,
        ticks=ticks,
        initialized=True,
    )
    return window, start_tick


def main():
    print(f"{'Target':<35} | {'Python p50 (us)':<15} | {'Python p90 (us)':<15} | {'Rust p50 (us)':<15} | {'Rust p90 (us)':<15} | {'Speedup':<10}")
    print("-" * 115)

    # 1. Tickmath
    t = 12345
    p = tickmath.get_sqrt_ratio_at_tick(t)

    set_fastpath_backend("python")
    py_t_p50, py_t_p90 = measure(lambda: tickmath.get_sqrt_ratio_at_tick(t))
    set_fastpath_backend("rust")
    ru_t_p50, ru_t_p90 = measure(lambda: tickmath.get_sqrt_ratio_at_tick(t))
    print(f"{'tickmath.get_sqrt_ratio_at_tick':<35} | {py_t_p50:<15.3f} | {py_t_p90:<15.3f} | {ru_t_p50:<15.3f} | {ru_t_p90:<15.3f} | {py_t_p50/max(ru_t_p50, 0.001):<10.2f}x")

    set_fastpath_backend("python")
    py_tinv_p50, py_tinv_p90 = measure(lambda: tickmath.get_tick_at_sqrt_ratio(p))
    set_fastpath_backend("rust")
    ru_tinv_p50, ru_tinv_p90 = measure(lambda: tickmath.get_tick_at_sqrt_ratio(p))
    print(f"{'tickmath.get_tick_at_sqrt_ratio':<35} | {py_tinv_p50:<15.3f} | {py_tinv_p90:<15.3f} | {ru_tinv_p50:<15.3f} | {ru_tinv_p90:<15.3f} | {py_tinv_p50/max(ru_tinv_p50, 0.001):<10.2f}x")

    # 2. Swapmath
    p_cur = tickmath.get_sqrt_ratio_at_tick(0)
    p_tgt = tickmath.get_sqrt_ratio_at_tick(100)
    liq = 10_000_000_000_000_000_000
    amt = 1_000_000_000

    set_fastpath_backend("python")
    py_sm_p50, py_sm_p90 = measure(lambda: swapmath.compute_swap_step(p_cur, p_tgt, liq, amt, 500, False))
    set_fastpath_backend("rust")
    ru_sm_p50, ru_sm_p90 = measure(lambda: swapmath.compute_swap_step(p_cur, p_tgt, liq, amt, 500, False))
    print(f"{'swapmath.compute_swap_step':<35} | {py_sm_p50:<15.3f} | {py_sm_p90:<15.3f} | {ru_sm_p50:<15.3f} | {ru_sm_p90:<15.3f} | {py_sm_p50/max(ru_sm_p50, 0.001):<10.2f}x")

    # 3. Decode l2 msg
    tx_data = bytes([4]) + b"\x01" * 32
    batch = bytes([3]) + len(tx_data).to_bytes(8, "big") + tx_data
    b64_msg = base64.b64encode(batch).decode("ascii")

    set_fastpath_backend("python")
    py_dec_p50, py_dec_p90 = measure(lambda: decode_l2_msg_tx_hashes(b64_msg))
    set_fastpath_backend("rust")
    ru_dec_p50, ru_dec_p90 = measure(lambda: decode_l2_msg_tx_hashes(b64_msg))
    print(f"{'seq_feed.decode_l2_msg_tx_hashes':<35} | {py_dec_p50:<15.3f} | {py_dec_p90:<15.3f} | {ru_dec_p50:<15.3f} | {ru_dec_p90:<15.3f} | {py_dec_p50/max(ru_dec_p50, 0.001):<10.2f}x")

    # 4. quote_leg_v3_v4 at 1, 5, 20 ticks crossed
    for n_cross in [1, 5, 20]:
        win, s_tick = build_quote_window(n_cross)
        s_price = tickmath.get_sqrt_ratio_at_tick(s_tick)
        # Large amount to cross all ticks
        big_amt = 10**24

        set_fastpath_backend("python")
        py_q_p50, py_q_p90 = measure(lambda: quote_leg_v3_v4(s_price, s_tick, 10**18, 500, 10, win, False, big_amt, False))
        set_fastpath_backend("rust")
        ru_q_p50, ru_q_p90 = measure(lambda: quote_leg_v3_v4(s_price, s_tick, 10**18, 500, 10, win, False, big_amt, False))
        name = f"quote_leg_v3_v4 ({n_cross} ticks crossed)"
        print(f"{name:<35} | {py_q_p50:<15.3f} | {py_q_p90:<15.3f} | {ru_q_p50:<15.3f} | {ru_q_p90:<15.3f} | {py_q_p50/max(ru_q_p50, 0.001):<10.2f}x")


if __name__ == "__main__":
    main()
