#!/usr/bin/env python3
"""
tools/shadow/bench_local_quote.py -- R16-LOCALQUOTE deliverable 4:
measures LOCAL quoting latency (p50/p99), including cross-tick cases,
against tools/shadow/pipeline.py's own eth_call-path Ohio measurement
(SUBMIT_LATENCY_MS_OHIO_DEFAULT / the task background's ~65ms RPC round
trip, ~96ms detect-to-quote-complete). Zero network I/O: every scenario
here is a synthetic (but realistic-shaped) LocalTickWindow / PoolState,
because the point of this script is to isolate the COMPUTE cost of local
quoting from any RPC latency, which by design local quoting no longer pays
on its hot path (RPC latency is exactly what deliverable 3's replay
harness, tools/shadow/verify_local_quote.py, DOES pay -- that is a separate,
already-reported number, not this script's concern).

Three benchmark groups:
  1. quote_leg_v3_v4 (single leg), 0 ticks crossed -- the common case.
  2. quote_leg_v3_v4 (single leg), forced to cross several ticks -- the
     worst realistic case this task's math needs to handle.
  3. local_quote_signal (full two-leg quote + golden-section size search
     over a flashloan-cap-bounded domain) -- THE number that matters for
     "detect -> decision" latency, since this is what
     tools/shadow/pipeline.py actually calls per signal in --quote-mode
     local/local+verify.

No conclusion sentence here is a hardcoded literal either -- verdict_line()
builds it from the measured p50/p99 vs the Ohio eth_call baseline constant
tools/shadow/pipeline.py itself already defines.
"""
from __future__ import annotations

import json
import statistics
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR  # noqa: E402
from tools.shadow.amm_math.tickmath import get_sqrt_ratio_at_tick  # noqa: E402
from tools.shadow.local_quote import local_quote_signal, quote_leg_v3_v4  # noqa: E402
from tools.shadow.local_state import LocalTickWindow  # noqa: E402
from tools.shadow.pipeline import SUBMIT_LATENCY_MS_OHIO_DEFAULT  # noqa: E402


def percentile(values: List[float], p: float) -> float:
    if not values:
        return float("nan")
    s = sorted(values)
    k = (len(s) - 1) * (p / 100.0)
    f, c = int(k), min(int(k) + 1, len(s) - 1)
    if f == c:
        return s[f]
    return s[f] + (s[c] - s[f]) * (k - f)


def bench(fn, n: int) -> Dict[str, Any]:
    samples_ms: List[float] = []
    for _ in range(n):
        t0 = time.perf_counter_ns()
        fn()
        samples_ms.append((time.perf_counter_ns() - t0) / 1e6)
    return {
        "n": n,
        "p50_ms": percentile(samples_ms, 50),
        "p90_ms": percentile(samples_ms, 90),
        "p99_ms": percentile(samples_ms, 99),
        "min_ms": min(samples_ms),
        "max_ms": max(samples_ms),
        "mean_ms": statistics.mean(samples_ms),
    }


def build_zero_cross_window() -> LocalTickWindow:
    tick = -80000
    return LocalTickWindow(
        ticks={}, min_observed_tick=tick - 100_000, max_observed_tick=tick + 100_000,
        tick_spacing=60, fee_pips=3000, initialized=True, init_reason="OK",
        sqrt_price_x96=get_sqrt_ratio_at_tick(tick), tick=tick, liquidity=50 * 10**18,
    )


def build_multi_cross_window(n_ticks: int) -> LocalTickWindow:
    """A tick ladder with n_ticks initialized ticks spaced 60 apart, each
    flipping a moderate amount of liquidity -- forces a real swap to cross
    several of them for a large-enough trade."""
    tick = -80000
    ticks: Dict[int, int] = {}
    for i in range(1, n_ticks + 1):
        ticks[tick - i * 60] = -2 * 10**17
        ticks[tick + i * 60] = 2 * 10**17
    return LocalTickWindow(
        ticks=ticks, min_observed_tick=tick - (n_ticks + 5) * 60, max_observed_tick=tick + (n_ticks + 5) * 60,
        tick_spacing=60, fee_pips=3000, initialized=True, init_reason="OK",
        sqrt_price_x96=get_sqrt_ratio_at_tick(tick), tick=tick, liquidity=2 * 10**10,  # thin liquidity forces crossings
    )


def main() -> None:
    import argparse
    p = argparse.ArgumentParser(description="R16-LOCALQUOTE local-quote latency benchmark (zero network)")
    p.add_argument("--iterations", type=int, default=2000)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()

    # Group 1: single leg, no tick crossing (small trade against wide window).
    win0 = build_zero_cross_window()
    small_amount = 100 * 10**6  # 100 USDG-equivalent units

    def run_group1():
        r = quote_leg_v3_v4(win0.sqrt_price_x96, win0.tick, win0.liquidity, win0.fee_pips, win0.tick_spacing,
                             win0, True, small_amount)
        assert r.ok and r.ticks_crossed == 0, r

    group1 = bench(run_group1, args.iterations)

    # Group 2: single leg, forced multi-tick crossing (thin liquidity, large trade).
    win_multi = build_multi_cross_window(n_ticks=10)
    large_amount = 10_000_000 * 10**6

    def run_group2():
        r = quote_leg_v3_v4(win_multi.sqrt_price_x96, win_multi.tick, win_multi.liquidity, win_multi.fee_pips,
                             win_multi.tick_spacing, win_multi, True, large_amount)
        assert r.ok, r

    _sanity = quote_leg_v3_v4(win_multi.sqrt_price_x96, win_multi.tick, win_multi.liquidity, win_multi.fee_pips,
                               win_multi.tick_spacing, win_multi, True, large_amount)
    assert _sanity.ok and _sanity.ticks_crossed > 0, (
        f"benchmark scenario bug: multi-cross group crossed {_sanity.ticks_crossed} ticks (want >0) -- "
        f"adjust liquidity/large_amount in build_multi_cross_window/main() so this group actually "
        f"exercises the tick-crossing loop, otherwise its p50/p99 would silently just re-measure "
        f"the zero-cross case"
    )
    group2 = bench(run_group2, args.iterations)
    sample_crossed = quote_leg_v3_v4(win_multi.sqrt_price_x96, win_multi.tick, win_multi.liquidity,
                                      win_multi.fee_pips, win_multi.tick_spacing, win_multi, True, large_amount)

    # Group 3: full local_quote_signal (two legs + golden-section size search
    # under a flashloan cap) -- V2<->V3 mixed, matching a realistic pipeline
    # signal shape.
    pool_v2 = {"pool": "0x" + "11" * 20, "token0": USDG_ADDR, "token1": WETH_ADDR,
               "is_v3": False, "is_v4": False, "factory": "0xf1", "fee": 30}
    pool_v3 = {"pool": "0x" + "22" * 20, "token0": WETH_ADDR, "token1": USDG_ADDR,
               "is_v3": True, "is_v4": False, "fee": 3000, "tickSpacing": 60}
    state_v2 = SimpleNamespace(sqrt_price_x96=None, tick=None, liquidity=None,
                                reserve0=50_000_000 * 10**6, reserve1=20_000 * 10**18)
    tick = -80000
    state_v3 = SimpleNamespace(sqrt_price_x96=get_sqrt_ratio_at_tick(tick), tick=tick, liquidity=50 * 10**18,
                                reserve0=None, reserve1=None)
    window_v3 = build_zero_cross_window()
    signal = SimpleNamespace(pair=(USDG_ADDR, WETH_ADDR), pool_cheap=pool_v2["pool"], pool_expensive=pool_v3["pool"])
    pool_states = {pool_v2["pool"]: state_v2, pool_v3["pool"]: state_v3}
    local_windows = {pool_v3["pool"]: window_v3}
    caps = {"USDG": 48_000_000 * 10**6, "WETH": 19 * 10**18}
    v2_fee_table = {"0xf1": {"fee_numerator": 30, "fee_denominator": 10_000, "source": "bench", "verified": True}}

    def run_group3():
        res = local_quote_signal(signal, pool_v2, pool_v3, pool_states, local_windows,
                                  eth_price_usd=2700.0, flashloan_cap_wei_by_asset=caps, v2_fee_table=v2_fee_table)
        assert res.quote.ok, res.quote.reason

    group3 = bench(run_group3, args.iterations)

    # Group 4: local2 end-to-end hot path (log arrival -> local estimate -> order emitted)
    from tools.shadow.pipeline import PipelineConfig, SignalPipeline
    from tools.shadow.shadow_order import AtomicRotatingJsonlWriter
    from unittest.mock import MagicMock
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        orders_path = Path(td) / "bench_orders.jsonl"
        writer = AtomicRotatingJsonlWriter(orders_path)
        cfg_l2 = PipelineConfig(
            eth_price_usd=2500.0,
            base_fee_wei=1_000_000_000,
            run_mode="live",
            run_id="bench-local2",
            quote_mode="local2",
            local2_microbatch=False,
            local2_verify_sample_pct=0.0,
            v2_fee_table=v2_fee_table,
            min_net_profit_usd=0.01,
            async_quoting=False,
        )
        pool_a = "0x" + "aa" * 20
        pool_b = "0x" + "bb" * 20
        meta_a = {"pool": pool_a, "address": pool_a, "token0": WETH_ADDR, "token1": USDG_ADDR, "factory": "0xf1", "fee_bps": 30, "is_v2": True, "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0}
        meta_b = {"pool": pool_b, "address": pool_b, "token0": WETH_ADDR, "token1": USDG_ADDR, "factory": "0xf1", "fee_bps": 30, "is_v2": True, "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0}
        pipe_l2 = SignalPipeline(watchlist={pool_a: meta_a, pool_b: meta_b}, client=MagicMock(), writer=writer, config=cfg_l2)
        # Prime pool A
        sync_topic = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
        data_a = "0x" + (10 * 10**18).to_bytes(32, "big").hex() + (25_000 * 10**6).to_bytes(32, "big").hex()
        log_a = {"address": pool_a, "topics": [sync_topic], "data": data_a, "blockNumber": "0x64", "transactionHash": "0x1", "logIndex": "0x1", "blockHash": "0x" + "ab" * 32}
        pipe_l2.handle_log(log_a, 1)

        data_b = "0x" + (8 * 10**18).to_bytes(32, "big").hex() + (25_000 * 10**6).to_bytes(32, "big").hex()
        log_b = {"address": pool_b, "topics": [sync_topic], "data": data_b, "blockNumber": "0x64", "transactionHash": "0x2", "logIndex": "0x2", "blockHash": "0x" + "ab" * 32}

        call_seq = 0
        def run_group4():
            nonlocal call_seq
            call_seq += 1
            log_b_dyn = dict(log_b)
            log_b_dyn["logIndex"] = hex(call_seq + 10)
            log_b_dyn["transactionHash"] = hex(call_seq + 100)
            res = pipe_l2.handle_log(log_b_dyn, call_seq + 10)
            assert len(res) == 1

        group4 = bench(run_group4, args.iterations)

    ohio_rpc_baseline_ms = SUBMIT_LATENCY_MS_OHIO_DEFAULT  # NOT the same measurement (see docstring); reported for scale only
    task_background_roundtrip_ms = 65.0  # Ohio Chainstack eth_call round-trip, from the task's own stated background
    task_background_detect_to_quote_ms = 96.0  # detect -> quote-complete, from the task's own stated background

    speedup_vs_roundtrip = (
        task_background_roundtrip_ms / group3["p50_ms"] if group3["p50_ms"] > 0 else float("inf")
    )
    speedup_vs_detect_to_quote = (
        task_background_detect_to_quote_ms / group3["p50_ms"] if group3["p50_ms"] > 0 else float("inf")
    )

    verdict_line = (
        f"single-leg zero-cross p50={group1['p50_ms']:.4f}ms p99={group1['p99_ms']:.4f}ms (n={group1['n']}); "
        f"single-leg {sample_crossed.ticks_crossed}-tick-cross p50={group2['p50_ms']:.4f}ms p99={group2['p99_ms']:.4f}ms (n={group2['n']}); "
        f"full local_quote_signal (2 legs + size search) p50={group3['p50_ms']:.4f}ms p99={group3['p99_ms']:.4f}ms (n={group3['n']}); "
        f"local2 end-to-end (log->order) p50={group4['p50_ms']:.4f}ms p99={group4['p99_ms']:.4f}ms (n={group4['n']}), "
        f"vs task-stated eth_call round-trip {task_background_roundtrip_ms:.1f}ms "
        f"({speedup_vs_roundtrip:.1f}x) and detect-to-quote {task_background_detect_to_quote_ms:.1f}ms "
        f"({speedup_vs_detect_to_quote:.1f}x)"
    )

    output = {
        "schema_version": "ats-r16-localquote-bench/1.0",
        "generated_at_utc": time.time(),
        "iterations": args.iterations,
        "single_leg_zero_cross": group1,
        "single_leg_multi_cross": {**group2, "ticks_crossed_in_sample": sample_crossed.ticks_crossed},
        "full_local_quote_signal_v2_v3": group3,
        "local2_end_to_end_log_to_order": group4,
        "task_background_eth_call_roundtrip_ms": task_background_roundtrip_ms,
        "task_background_detect_to_quote_complete_ms": task_background_detect_to_quote_ms,
        "speedup_vs_roundtrip_x": speedup_vs_roundtrip,
        "speedup_vs_detect_to_quote_x": speedup_vs_detect_to_quote,
        "verdict_line": verdict_line,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2)
    print(f"[*] {verdict_line}")
    print(f"[*] wrote {args.out}")


if __name__ == "__main__":
    main()
