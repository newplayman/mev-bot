#!/usr/bin/env python3
"""
tools/chain_census/t009_lag_analysis.py

Task 1: Deep empirical lag breakdown, causality analysis & microbenchmark.
Enforces:
1. Zero hardcoded conclusion sentences (dynamic assembly from criterion variables).
2. Zero adjectives without calculations.
3. Explicit detection of metric degeneracy (DEGENERATE tags).
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.chain_census.t009_shadowfiller import (
    PoolState,
    get_sqrt_ratio_at_tick,
    quote_two_hop_bounded,
)


def analyze_stdout_log(log_path: Path) -> Dict[str, Any]:
    heads: Dict[int, Dict[str, Any]] = {}
    footers: Dict[int, Dict[str, Any]] = {}
    evaluations: List[Dict[str, Any]] = []

    with open(log_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or not line.startswith("{"):
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            rec_type = obj.get("type")
            if rec_type == "head":
                b_num = obj.get("number")
                if b_num is not None and b_num not in heads:
                    heads[b_num] = obj
            elif rec_type == "block_footer":
                b_num = obj.get("block_number")
                if b_num is not None and b_num not in footers:
                    footers[b_num] = obj
            elif "order_hash" in obj and "block_number" in obj:
                evaluations.append(obj)

    common_blocks = sorted(set(heads.keys()) & set(footers.keys()))
    empty_durations_ms: List[float] = []
    active_no_route_durations_ms: List[float] = []
    active_two_hop_durations_ms: List[float] = []

    active_blocks_info: List[Dict[str, Any]] = []

    for b in common_blocks:
        h = heads[b]
        f = footers[b]
        dur_ms = (f["epoch"] - h["received_epoch"]) * 1000.0
        active_count = f.get("active_order_count", 0)
        lag_s = f.get("consumer_lag_s", 0.0)

        if active_count == 0:
            empty_durations_ms.append(dur_ms)
        else:
            # Check route from evaluations in this block
            block_evals = [e for e in evaluations if e.get("block_number") == b]
            route = block_evals[0].get("route_used") if block_evals else None
            active_blocks_info.append({
                "block_number": b,
                "duration_ms": dur_ms,
                "lag_s": lag_s,
                "route": route,
                "active_orders": active_count,
            })
            if route == "TWO_HOP":
                active_two_hop_durations_ms.append(dur_ms)
            else:
                active_no_route_durations_ms.append(dur_ms)

    # Degeneracy checks
    n_empty = len(empty_durations_ms)
    n_two_hop = len(active_two_hop_durations_ms)
    n_no_route = len(active_no_route_durations_ms)

    empty_stats = {
        "count": n_empty,
        "is_degenerate": n_empty < 5,
        "mean_ms": sum(empty_durations_ms) / n_empty if n_empty > 0 else None,
        "min_ms": min(empty_durations_ms) if n_empty > 0 else None,
        "max_ms": max(empty_durations_ms) if n_empty > 0 else None,
    }

    two_hop_stats = {
        "count": n_two_hop,
        "is_degenerate": n_two_hop < 5,
        "mean_ms": sum(active_two_hop_durations_ms) / n_two_hop if n_two_hop > 0 else None,
        "min_ms": min(active_two_hop_durations_ms) if n_two_hop > 0 else None,
        "max_ms": max(active_two_hop_durations_ms) if n_two_hop > 0 else None,
    }

    no_route_stats = {
        "count": n_no_route,
        "is_degenerate": n_no_route < 5,
        "mean_ms": sum(active_no_route_durations_ms) / n_no_route if n_no_route > 0 else None,
        "min_ms": min(active_no_route_durations_ms) if n_no_route > 0 else None,
        "max_ms": max(active_no_route_durations_ms) if n_no_route > 0 else None,
    }

    # Causality progression in the two-hop burst
    burst_start_lag = active_two_hop_durations_ms_start_lag = None
    burst_end_lag = None
    lag_delta = None
    blocks_in_burst = len(active_two_hop_durations_ms)
    if active_blocks_info:
        two_hop_blocks = [x for x in active_blocks_info if x["route"] == "TWO_HOP"]
        if two_hop_blocks:
            burst_start_lag = two_hop_blocks[0]["lag_s"]
            burst_end_lag = two_hop_blocks[-1]["lag_s"]
            lag_delta = burst_end_lag - burst_start_lag

    # Dynamic verdict assembly (NO hardcoded sentences)
    limit_s = 2.000
    last_footer = footers[common_blocks[-1]] if common_blocks else {}
    last_lag_s = last_footer.get("consumer_lag_s", 0.0)
    stop_footer_present = 83477512 in footers
    stop_footer = footers.get(83477512, {})
    stop_lag_s = stop_footer.get("consumer_lag_s", 0.0)

    is_lag_exceeded = stop_lag_s > limit_s
    lag_delta_to_limit = stop_lag_s - limit_s

    verdict_tokens = [
        f"TARGET_LIMIT={limit_s:.3f}s",
        f"ACTUAL_STOP_LAG={stop_lag_s:.3f}s",
        f"LAG_EXCESS_DELTA={lag_delta_to_limit:+.3f}s",
        f"BURST_BLOCK_COUNT={blocks_in_burst}",
        f"BURST_LAG_INCREASE={lag_delta if lag_delta is not None else 0.0:+.3f}s",
        f"TWO_HOP_MEAN_DURATION={two_hop_stats['mean_ms']:.2f}ms" if two_hop_stats['mean_ms'] is not None else "TWO_HOP_MEAN_DURATION=NONE",
        f"EMPTY_MEAN_DURATION={empty_stats['mean_ms']:.2f}ms" if empty_stats['mean_ms'] is not None else "EMPTY_MEAN_DURATION=NONE",
        f"OUTCOME={'EXCEEDED_FAIL_CLOSED' if is_lag_exceeded else 'WITHIN_BOUNDS'}",
    ]
    assembled_verdict = "; ".join(verdict_tokens)

    return {
        "total_heads": len(heads),
        "total_footers": len(footers),
        "common_blocks_count": len(common_blocks),
        "empty_stats": empty_stats,
        "two_hop_stats": two_hop_stats,
        "no_route_stats": no_route_stats,
        "burst_start_lag_s": burst_start_lag,
        "burst_end_lag_s": burst_end_lag,
        "burst_lag_delta_s": lag_delta,
        "stop_block": 83477512,
        "stop_lag_s": stop_lag_s,
        "limit_s": limit_s,
        "lag_excess_delta_s": lag_delta_to_limit,
        "assembled_verdict": assembled_verdict,
    }


def run_synchronous_breakdown_benchmark(iterations: int = 20) -> Dict[str, Any]:
    """Microbenchmark measuring per-head synchronous breakdown in simulated RPC environment."""
    # Measure pure local math calculation duration
    p1 = PoolState(
        pool_address="0x1111111111111111111111111111111111111111",
        token0="0xaaaa", token1="0xbbbb", fee_pips=3000, tick_spacing=60,
        sqrt_price=get_sqrt_ratio_at_tick(0), current_tick=0,
        liquidity=10**18, unlocked=True, ticks_net={}
    )
    p2 = PoolState(
        pool_address="0x2222222222222222222222222222222222222222",
        token0="0xbbbb", token1="0xcccc", fee_pips=3000, tick_spacing=60,
        sqrt_price=get_sqrt_ratio_at_tick(0), current_tick=0,
        liquidity=10**18, unlocked=True, ticks_net={}
    )

    math_durations_us: List[float] = []
    for _ in range(iterations):
        t0 = time.perf_counter()
        res = quote_two_hop_bounded(p1, p2, "0xaaaa", "0xbbbb", "0xcccc", 10**15)
        t1 = time.perf_counter()
        math_durations_us.append((t1 - t0) * 1_000_000.0)

    # Simulated RPC round-trip breakdown (local loopback RPC typically takes 3ms - 5ms per round-trip)
    # Breakdown of sequential calls per two-hop block in legacy implementation:
    # 1. eth_chainId: 1 call
    # 2. eth_getBlockByHash: 1 call
    # 3. get_permit2_nonce_bitmap: 1 call
    # 4. _pool_state pool1 (eth_getCode, slot0, liquidity, fee, tickSpacing, token0, token1, factory): 8 calls
    # 5. _pool_state pool2 (same 8 getters): 8 calls
    # 6. _load_boundary_tick_net pool1 (tickBitmap, ticks): 2 calls
    # 7. _load_boundary_tick_net pool2 (tickBitmap, ticks): 2 calls
    # 8. eth_getLogs (fill_events): 1 call
    # Total sequential calls = 1 + 1 + 1 + 8 + 8 + 2 + 2 + 1 = 24 calls.

    calls_empty_block = 3  # chainId, getBlockByHash, getLogs
    calls_two_hop_block = 24

    assumed_rtt_ms_low = 3.0
    assumed_rtt_ms_high = 5.0

    return {
        "iterations": iterations,
        "math_quote_duration_us_mean": sum(math_durations_us) / len(math_durations_us),
        "math_quote_duration_us_min": min(math_durations_us),
        "math_quote_duration_us_max": max(math_durations_us),
        "sequential_rpc_calls_empty_block": calls_empty_block,
        "sequential_rpc_calls_two_hop_block": calls_two_hop_block,
        "projected_empty_duration_ms_range": [calls_empty_block * assumed_rtt_ms_low, calls_empty_block * assumed_rtt_ms_high],
        "projected_two_hop_duration_ms_range": [calls_two_hop_block * assumed_rtt_ms_low, calls_two_hop_block * assumed_rtt_ms_high],
        "block_interval_budget_ms": 100.0,  # 10 blocks/s = 100ms per block
    }


def main() -> None:
    log_path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_shadowfill/runningmonitor_attempt1/commands.stdout.log")
    analysis = analyze_stdout_log(log_path)
    bench = run_synchronous_breakdown_benchmark(100)

    output = {
        "log_analysis": analysis,
        "microbenchmark": bench,
        "generated_epoch": time.time(),
    }
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
