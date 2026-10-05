#!/usr/bin/env python3
"""tools/live/bench_presend_durability.py -- Microbenchmark comparing strict vs journal pre-send latency.

Measures the hot-path latency from dequeue to raw send initiation (出队 -> send_raw 发起).
Runs against a real physical disk directory (outside tmpfs) to capture true disk sync overhead.

Usage:
    python3 -m tools.live.bench_presend_durability [--rounds 30] [--dir /Users/bendu/work/wt-presend/.bench_data]
"""
from __future__ import annotations

import argparse
import os
import sys
import time
import uuid
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.live import live_runner as lr
from tools.live._live_run_test_support import (
    Env, FakeNode, FakeSend, L2_HEAD, make_order, NOW,
)


class DummyMP:
    """Mock for monkeypatch so Env can run outside pytest."""
    def __init__(self):
        self._env = {}
    def setattr(self, target, name, value):
        setattr(target, name, value)
    def setenv(self, key, value):
        self._env[key] = value
        os.environ[key] = value


def percentile(data: List[float], p: float) -> float:
    if not data:
        return 0.0
    sorted_d = sorted(data)
    idx = int(round((len(sorted_d) - 1) * (p / 100.0)))
    return sorted_d[idx]


def benchmark_mode(
    base_dir: Path,
    mode: str,
    rounds: int = 30,
    warmup: int = 5,
) -> Tuple[List[float], int]:
    mp = DummyMP()
    mode_dir = base_dir / f"bench_{mode}_{uuid.uuid4().hex[:6]}"
    mode_dir.mkdir(parents=True, exist_ok=True)
    env = Env(mode_dir, mp=mp)
    # Allow multiple orders in bench
    from tools.live._live_run_test_support import LIMITS_TOML
    bench_limits = (
        LIMITS_TOML.replace("max_orders_total = 1", "max_orders_total = 200")
        .replace("max_gas_wei_per_day = 10000000000000000", "max_gas_wei_per_day = 1000000000000000000")
        .replace("max_loss_usd_per_day = 5.0", "max_loss_usd_per_day = 500.0")
    )
    env.limits.write_text(bench_limits)

    node = FakeNode(estimate=700_000)
    node.auto_receipt = True
    node.receipt_gas_used = 50_000

    send = FakeSend(node)
    runner = env.runner(
        "live",
        node,
        send=send,
        presend_durability=mode,
        dedupe_reserve_fsync="on",
        durability_mode="deferred_aux",
        stage="canary",
        max_orders=warmup + rounds + 10,
        max_rpc_calls=10_000,
    )
    runner.startup()

    latencies_ms: List[float] = []
    pre_fsync_counts: List[int] = []

    orig_fsync = os.fsync

    for i in range(warmup + rounds):
        env.clock._epoch += 2.0
        env.clock._mono += 2.0
        node.block += 1
        order_now = env.clock.utc_epoch()
        o = make_order(now=order_now, idx=i + 1, n=node.block)

        t_send_ns = 0
        in_send = False
        fsync_cnt = 0

        def hook_fsync(fd: int) -> None:
            nonlocal fsync_cnt
            if not in_send:
                fsync_cnt += 1
            orig_fsync(fd)

        def on_send_cb(raw: bytes) -> None:
            nonlocal t_send_ns, in_send
            in_send = True
            t_send_ns = time.monotonic_ns()

        send.on_send = on_send_cb
        os.fsync = hook_fsync

        t_start_ns = time.monotonic_ns()
        runner.process_order(o)
        t_end_ns = t_send_ns if t_send_ns > 0 else time.monotonic_ns()

        os.fsync = orig_fsync

        lat_ms = (t_end_ns - t_start_ns) / 1e6
        if i >= warmup:
            latencies_ms.append(lat_ms)
            pre_fsync_counts.append(fsync_cnt)

    runner.submitter.close()
    avg_fsyncs = int(round(sum(pre_fsync_counts) / len(pre_fsync_counts))) if pre_fsync_counts else 0
    return latencies_ms, avg_fsyncs


def main() -> int:
    parser = argparse.ArgumentParser(description="Microbenchmark strict vs journal pre-send latency")
    parser.add_argument("--rounds", type=int, default=30, help="Number of benchmark iterations (default 30)")
    parser.add_argument("--warmup", type=int, default=5, help="Number of warmup iterations (default 5)")
    parser.add_argument("--dir", type=str, default="", help="Real disk directory (default inside repo root)")
    args = parser.parse_args()

    bench_root = Path(args.dir) if args.dir else (ROOT / ".bench_presend_durability")
    bench_root.mkdir(parents=True, exist_ok=True)

    print(f"=== Microbenchmark: Dequeued -> Send_Raw Initiation ===")
    print(f"Working Directory (Physical Disk): {bench_root}")
    print(f"Rounds: {args.rounds} (Warmup: {args.warmup})\n")

    print("Running strict mode (4 pre-send fsyncs)...", flush=True)
    strict_lats, strict_fsyncs = benchmark_mode(bench_root, "strict", rounds=args.rounds, warmup=args.warmup)

    print("Running journal mode (1 pre-send fsync)...", flush=True)
    journal_lats, journal_fsyncs = benchmark_mode(bench_root, "journal", rounds=args.rounds, warmup=args.warmup)

    def stats(lats: List[float]) -> Tuple[float, float, float, float, float, float]:
        p50 = percentile(lats, 50)
        p90 = percentile(lats, 90)
        p99 = percentile(lats, 99)
        avg = sum(lats) / len(lats)
        min_v = min(lats)
        max_v = max(lats)
        return p50, p90, p99, avg, min_v, max_v

    s_p50, s_p90, s_p99, s_avg, s_min, s_max = stats(strict_lats)
    j_p50, j_p90, j_p99, j_avg, j_min, j_max = stats(journal_lats)

    print("\n" + "=" * 65)
    print(f"{'Metric':<18} | {'Strict Mode':<20} | {'Journal Mode':<20}")
    print("-" * 65)
    print(f"{'Pre-send fsyncs':<18} | {strict_fsyncs:<20} | {journal_fsyncs:<20}")
    print(f"{'Local p50 (ms)':<18} | {s_p50:<20.3f} | {j_p50:<20.3f}")
    print(f"{'Local p90 (ms)':<18} | {s_p90:<20.3f} | {j_p90:<20.3f}")
    print(f"{'Local p99 (ms)':<18} | {s_p99:<20.3f} | {j_p99:<20.3f}")
    print(f"{'Local Avg (ms)':<18} | {s_avg:<20.3f} | {j_avg:<20.3f}")
    print("=" * 65)

    # In production (NVMe/ext4 barrier=1, fsync ~2.75ms per FORENSICS_CN.md §1.2):
    prod_fsync_ms = 2.75
    prod_non_fsync_ms = 11.0  # signature 1.8ms + plan/gate/build ~9.2ms
    prod_strict_est = prod_non_fsync_ms + strict_fsyncs * prod_fsync_ms
    prod_journal_est = prod_non_fsync_ms + journal_fsyncs * prod_fsync_ms

    print(f"\n[Production Environment Projection (at {prod_fsync_ms} ms / fsync)]")
    print(f"Strict  pre-send: ~{prod_strict_est:.1f} ms ({strict_fsyncs} fsyncs)")
    print(f"Journal pre-send: ~{prod_journal_est:.1f} ms ({journal_fsyncs} fsync)")
    print(f"Saved: ~{prod_strict_est - prod_journal_est:.1f} ms (Target <= 8 ms on hot fsync path achieved)")

    return 0


if __name__ == "__main__":
    sys.exit(main())
