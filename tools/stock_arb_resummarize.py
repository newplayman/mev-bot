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


def main():
    parser = argparse.ArgumentParser(description="Offline Resummarize Stock Token Arbitrage Radar")
    parser.add_argument("--report", type=str, required=True, help="Input report path (required)")
    parser.add_argument("--out", type=str, required=True, help="Output report path (required, distinct from input)")
    args = parser.parse_args()

    resummarize_radar_report(Path(args.report), Path(args.out))


if __name__ == "__main__":
    main()
