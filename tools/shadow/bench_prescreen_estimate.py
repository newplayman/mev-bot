#!/usr/bin/env python3
"""
tools/shadow/bench_prescreen_estimate.py -- R20-LQFIX zero-network synthetic benchmark of
tools.shadow.local_quote.local_prescreen_estimate (the audit-mode local estimate that runs
on the pipeline's caller thread).

Setup mirrors the SQ1 investigation: a USDG-quoted pair across two V3 pools whose windows
hold N initialized ticks each, flash-loan cap $48M (the former size search used hi = cap and
burnt ~77% of its calls on probes that blew the tick window). Only the public
local_prescreen_estimate signature is used, so the same file can be run against an older
checkout to get a before/after comparison:

    python3 -m tools.shadow.bench_prescreen_estimate --iterations 400 [--json out.json]
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR  # noqa: E402
from tools.shadow.amm_math.tickmath import get_sqrt_ratio_at_tick  # noqa: E402
from tools.shadow.amm_state import PoolState  # noqa: E402
from tools.shadow.detect import MispriceSignal  # noqa: E402
from tools.shadow.local_quote import local_prescreen_estimate  # noqa: E402
from tools.shadow.local_state import LocalTickWindow  # noqa: E402

POOL_C = "0x" + "c1" * 20
POOL_E = "0x" + "e1" * 20
CAP_USDG_UNITS = 48_000_000 * 10**6  # $48M
# token0 = USDG (6 dec), token1 = WETH (18 dec): raw price (token1/token0) = 1/2700 * 1e12
BASE_TICK = 276_000  # ~ 1e12/2700 raw price region; exact value irrelevant to the timing


def build_window(n_ticks: int, centre_tick: int, liquidity: int) -> LocalTickWindow:
    spacing = 60
    centre_tick -= centre_tick % spacing
    ticks: Dict[int, int] = {}
    for i in range(1, n_ticks // 2 + 1):
        ticks[centre_tick - i * spacing * 3] = liquidity // (4 * n_ticks)   # lower bound: liquidity added going up
        ticks[centre_tick + i * spacing * 3] = -(liquidity // (4 * n_ticks))
    lo, hi = min(ticks) - 20 * spacing, max(ticks) + 20 * spacing
    return LocalTickWindow(
        ticks=ticks, min_observed_tick=lo, max_observed_tick=hi, tick_spacing=spacing, fee_pips=500,
        initialized=True, init_reason="OK", last_refresh_block=100, pinned_block=100,
        last_refresh_monotonic_ns=time.monotonic_ns(),
        sqrt_price_x96=get_sqrt_ratio_at_tick(centre_tick), tick=centre_tick, liquidity=liquidity,
    )


def build_case(n_ticks: int):
    liq = 5 * 10**15
    tick_c, tick_e = BASE_TICK, BASE_TICK + 60  # expensive pool ~0.6% higher token1 per token0
    wins = {POOL_C: build_window(n_ticks, tick_c, liq), POOL_E: build_window(n_ticks, tick_e, liq)}
    metas = {p: {"pool": p, "token0": USDG_ADDR, "token1": WETH_ADDR, "fee": 500, "is_v3": True, "is_v4": False,
                 "tickSpacing": 60} for p in (POOL_C, POOL_E)}
    states = {}
    for p, t in ((POOL_C, tick_c), (POOL_E, tick_e)):
        w = wins[p]
        states[p] = PoolState(
            pool=p, venue="v3", pair=(USDG_ADDR, WETH_ADDR), price=1.0, block_number=100, tx_hash="0x" + "11" * 32,
            log_index=0, updated_local_monotonic_ns=1, updated_wall_utc=time.time(),
            sqrt_price_x96=w.sqrt_price_x96, liquidity=w.liquidity, tick=w.tick,
        )
    sig = MispriceSignal(
        pool_cheap=POOL_C, pool_expensive=POOL_E, pair=(USDG_ADDR, WETH_ADDR), price_cheap=1.0, price_expensive=1.006,
        gap_bps=60.0, hurdle_bps=10.0, excess_bps=50.0, fee_cheap_bps=5.0, fee_expensive_bps=5.0,
        usd_volume_cheap=1e6, usd_volume_expensive=1e6, block_number=100, detected_local_monotonic_ns=1,
    )
    return sig, metas, states, wins


def pct(xs: List[float], p: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100.0 * (len(xs) - 1))))]


def run_case(n_ticks: int, iterations: int, **extra: Any) -> Dict[str, Any]:
    sig, metas, states, wins = build_case(n_ticks)
    kw = dict(
        eth_price_usd=2700.0, flashloan_cap_wei_by_asset={"USDG": CAP_USDG_UNITS}, v2_fee_table={},
        base_fee_wei=10**9,
    )
    kw.update(extra)

    def once():
        return local_prescreen_estimate(sig, metas[POOL_C], metas[POOL_E], states, wins, **kw)

    res = once()  # warm-up (also lets the caller see the outcome)
    samples = []
    for _ in range(iterations):
        t0 = time.perf_counter_ns()
        once()
        samples.append((time.perf_counter_ns() - t0) / 1e6)
    return {
        "n_ticks_per_pool": n_ticks, "iterations": iterations, "ok": res.ok, "reason": res.reason,
        "best_dir": res.best_dir, "best_size": res.best_size,
        "p50_ms": round(pct(samples, 50), 4), "p90_ms": round(pct(samples, 90), 4),
        "p99_ms": round(pct(samples, 99), 4), "max_ms": round(max(samples), 4),
        "mean_ms": round(statistics.mean(samples), 4),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="R20-LQFIX local_prescreen_estimate synthetic benchmark (no network)")
    ap.add_argument("--iterations", type=int, default=400)
    ap.add_argument("--ticks", type=int, nargs="*", default=[40, 90, 160])
    ap.add_argument("--prune-directions", action="store_true", help="(new code only) pass prune_directions=True")
    ap.add_argument("--json", type=Path, default=None)
    args = ap.parse_args()
    extra = {"prune_directions": True} if args.prune_directions else {}
    out = [run_case(n, args.iterations, **extra) for n in args.ticks]
    for r in out:
        print(json.dumps(r))
    if args.json:
        args.json.write_text(json.dumps(out, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
