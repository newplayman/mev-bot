#!/usr/bin/env python3
"""
bot/slow_arb/runner.py -- Command-line Entry Point for L2 Slow Arb Shadow Poller.

Usage:
  # Fully offline hermetic mode (default)
  python3 -m bot.slow_arb.runner --offline --max-loops 5

  # Online read-only mode (when explicitly authorized, default 0.3 rps cap <= 2.0 rps)
  python3 -m bot.slow_arb.runner --no-offline --rpc-url https://rpc.mainnet.chain.robinhood.com --max-rps 0.3 --duration-seconds 172800

Hard Constraints:
- Default: Offline mode (FakeRpcTransport), completely hermetic with zero network traffic.
- Online mode: Read-only HTTP eth_call only, strictly rate-limited <= 2.0 rps (default 0.3 rps).
- Forbidden node blocklist (18.191.158.48).
- Shared strict rate limiter between transport and poller for accurate heartbeat metrics.
- Hard deadline support via --duration-seconds.
- Disk usage and log volume safety guards (preserves logs, never deletes).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bot.slow_arb.quoter import PrecisionQuoter, SELECTOR_QUOTE_RT
from bot.slow_arb.rate_limiter import RpcRateLimiter
from bot.slow_arb.shadow_poller import (
    BaseTransport,
    FakeRpcTransport,
    RealHttpJsonRpcTransport,
    SlowArbShadowPoller,
)

DEFAULT_WHITELIST = Path(__file__).resolve().parent / "whitelist.json"
DEFAULT_OUTPUT_DIR = Path("/Volumes/My Passport/Local-Migrations/codex-t2/tmp/slow_arb_runs")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="L2 Slow Arb Shadow Poller (Read-Only)")

    # BooleanOptionalAction allows both --offline and --no-offline cleanly
    parser.add_argument(
        "--offline",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Run offline using FakeRpcTransport (default: True; use --no-offline for RPC)",
    )
    parser.add_argument(
        "--rpc-url",
        type=str,
        default=None,
        help="Official Robinhood RPC endpoint for read-only polling (must keep total budget <= 2.0 rps)",
    )
    parser.add_argument(
        "--max-rps",
        type=float,
        default=0.3,
        help="Maximum requests per second allowed (default: 0.3 rps, hard cap: 2.0 rps)",
    )
    parser.add_argument(
        "--max-loops",
        type=int,
        default=5,
        help="Maximum polling iterations before graceful termination (0 for continuous/duration-based)",
    )
    parser.add_argument(
        "--duration-seconds",
        type=int,
        default=None,
        help="Hard deadline in seconds (e.g. 172800 for 48h). Exits gracefully when reached.",
    )
    parser.add_argument(
        "--max-log-bytes",
        type=int,
        default=10 * 1024 * 1024,
        help="Maximum observation log size in bytes before tripping disk guard (default: 10MB)",
    )
    parser.add_argument(
        "--min-disk-avail-mb",
        type=int,
        default=500,
        help="Minimum available disk space in MB required on output volume (default: 500MB)",
    )
    parser.add_argument(
        "--whitelist-path",
        type=Path,
        default=DEFAULT_WHITELIST,
        help="Path to whitelist.json containing REAL opportunity pool pairs",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directory to store heartbeat.json and observation logs (must be on external disk)",
    )
    return parser.parse_args()


def calculate_file_hash(path: Path) -> str:
    if not path.exists():
        return "UNKNOWN"
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def main() -> None:
    args = parse_args()

    if args.max_rps > 2.0:
        print(f"[!] ERROR: Requested max-rps {args.max_rps} exceeds hard safety constraint (2.0 rps).", file=sys.stderr)
        sys.exit(2)

    args.output_dir.mkdir(parents=True, exist_ok=True)

    # Determine execution mode
    is_offline = args.offline or (args.rpc_url is None)

    print("=" * 75)
    print("  RH L2 SLOW ARBITRAGE SHADOW POLLER (READ-ONLY SHADOW MODE)")
    print("=" * 75)
    print(f"[*] PID:                 {os.getpid()}")
    print(f"[*] Canonical Selector:  {SELECTOR_QUOTE_RT} (Dynamically computed Keccak)")
    print(f"[*] Whitelist:           {args.whitelist_path}")
    print(f"[*] Whitelist SHA256:    {calculate_file_hash(args.whitelist_path)}")
    print(f"[*] Output Directory:    {args.output_dir}")
    print(f"[*] Rate Limit Cap:      {args.max_rps} rps (Zero-burst leaky bucket, Budget <= 2.0 rps)")
    print(f"[*] Mode:                {'OFFLINE (Fake Transport)' if is_offline else 'READ-ONLY HTTP RPC'}")
    if args.duration_seconds:
        print(f"[*] Duration Hard Cap:   {args.duration_seconds}s ({args.duration_seconds / 3600:.1f}h)")
    print("=" * 75)

    # Create single shared rate limiter instance
    shared_limiter = RpcRateLimiter(max_rps=args.max_rps)

    transport: BaseTransport
    if not is_offline and args.rpc_url:
        transport = RealHttpJsonRpcTransport(rpc_url=args.rpc_url, rate_limiter=shared_limiter)
    else:
        transport = FakeRpcTransport()

    poller = SlowArbShadowPoller(
        whitelist_path=args.whitelist_path,
        output_dir=args.output_dir,
        transport=transport,
        rate_limiter=shared_limiter,
        max_rps=args.max_rps,
        max_log_bytes=args.max_log_bytes,
        min_disk_avail_mb=args.min_disk_avail_mb,
        duration_seconds=args.duration_seconds,
    )

    loop = 0
    start_time = time.time()
    try:
        while True:
            if poller.is_duration_expired():
                print(f"[*] Hard duration limit reached ({args.duration_seconds}s). Exiting gracefully.")
                break

            loop += 1
            res = poller.poll_once()
            print(
                f"[{transport.get_transport_tag()}] Loop {res['loop']}: "
                f"Block {res['block']}, Positive: {res['positive_count']}, "
                f"Active Tracks: {res['active_runs']}, Skipped (Unverified): {res['skipped_unquotable_count']}"
            )
            if res.get("disk_guard_tripped"):
                print("[!] Disk guard tripped: reached max log size or low disk space. Halting.")
                break

            if args.max_loops > 0 and loop >= args.max_loops:
                print(f"[*] Reached max loops ({args.max_loops}). Gracefully shutting down.")
                break
    except KeyboardInterrupt:
        print("\n[*] Interrupted by user. Shutting down gracefully.")

    print(f"[*] Heartbeat persisted at: {poller.heartbeat_path}")
    print(f"[*] Observations logged at: {poller.observations_log}")
    print("=" * 75)


if __name__ == "__main__":
    main()
