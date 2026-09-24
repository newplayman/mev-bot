#!/usr/bin/env python3
"""
tools/stock_arb_resummarize.py: Standalone offline re-summarization tool for Stock Token Arbitrage Radar.
Zero RPC, Zero Network.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.stock_arb_hourly import resummarize_radar_report


DEFAULT_INTEGRITY_PATH = str(ROOT / "reports" / "audit8" / "CAPTURE_INTEGRITY.json")


def main():
    parser = argparse.ArgumentParser(description="Offline Resummarize Stock Token Arbitrage Radar")
    parser.add_argument("--report", type=str, required=True, help="Input report path (required)")
    parser.add_argument("--out", type=str, required=True, help="Output report path (required, distinct from input)")
    parser.add_argument(
        "--integrity",
        type=str,
        default=DEFAULT_INTEGRITY_PATH,
        help=f"Optional path to CAPTURE_INTEGRITY.json (default: {DEFAULT_INTEGRITY_PATH}, when missing runs as NOT_EVALUATED)",
    )
    parser.add_argument("--anchors", type=str, default=None, help="Optional path to block_time_anchors.json")
    args = parser.parse_args()

    integrity_p = Path(args.integrity) if args.integrity else None
    anchors_p = Path(args.anchors) if args.anchors else None
    resummarize_radar_report(
        Path(args.report),
        Path(args.out),
        integrity_path=integrity_p,
        anchors_path=anchors_p,
    )


if __name__ == "__main__":
    main()
