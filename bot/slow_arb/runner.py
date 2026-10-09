#!/usr/bin/env python3
"""
bot/slow_arb/runner.py -- Command-line Entry Point for L2 Slow Arb Shadow Poller.

Usage:
  python3 bot/slow_arb/runner.py --offline --max-loops 10
  python3 bot/slow_arb/runner.py --rpc-url https://rpc.mainnet.chain.robinhood.com --max-rps 1.0

Hard Constraints:
- Default: Offline mode (FakeRpcTransport), completely hermetic with zero network traffic.
- Online mode: Read-only HTTP eth_call only, strictly rate-limited <= 2.0 rps.
- No transaction sending, no signing, no private keys.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bot.slow_arb.quoter import PrecisionQuoter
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
    parser.add_argument(
        "--offline",
        action="store_true",
        default=True,
        help="Run completely offline using FakeRpcTransport (hermetic test mode, default)",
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
        default=1.0,
        help="Maximum requests per second allowed (hard cap: 2.0 rps)",
    )
    parser.add_argument(
        "--max-loops",
        type=int,
        default=5,
        help="Maximum polling iterations before graceful termination (0 for continuous)",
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

    print("=" * 70)
    print("  RH L2 SLOW ARBITRAGE SHADOW POLLER (READ-ONLY)")
    print("=" * 70)
    print(f"[*] PID:                 {os.getpid()}")
    print(f"[*] Whitelist:           {args.whitelist_path}")
    print(f"[*] Whitelist SHA256:    {calculate_file_hash(args.whitelist_path)}")
    print(f"[*] Output Directory:    {args.output_dir}")
    print(f"[*] Rate Limit Cap:      {args.max_rps} rps (Budget <= 2.0 rps)")
    print(f"[*] Mode:                {'OFFLINE (Fake Transport)' if (args.offline or not args.rpc_url) else 'READ-ONLY RPC'}")
    print("=" * 70)

    transport: BaseTransport
    if args.rpc_url and not args.offline:
        limiter = RpcRateLimiter(max_rps=args.max_rps)
        transport = RealHttpJsonRpcTransport(rpc_url=args.rpc_url, rate_limiter=limiter)
    else:
        transport = FakeRpcTransport()

    poller = SlowArbShadowPoller(
        whitelist_path=args.whitelist_path,
        output_dir=args.output_dir,
        transport=transport,
        max_rps=args.max_rps,
    )

    loop = 0
    try:
        while True:
            loop += 1
            res = poller.poll_once()
            print(
                f"[{transport.get_transport_tag()}] Loop {res['loop']}: "
                f"Block {res['block']}, Positive Opportunities: {res['positive_count']}, "
                f"Active Tracks: {res['active_runs']}"
            )
            if args.max_loops > 0 and loop >= args.max_loops:
                print(f"[*] Reached max loops ({args.max_loops}). Gracefully shutting down.")
                break
    except KeyboardInterrupt:
        print("\n[*] Interrupted by user. Shutting down gracefully.")

    print(f"[*] Heartbeat persisted at: {poller.heartbeat_path}")
    print(f"[*] Observations logged at: {poller.observations_log}")
    print("=" * 70)


if __name__ == "__main__":
    main()
