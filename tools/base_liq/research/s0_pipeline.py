#!/usr/bin/env python3
"""P5/G3c S0 Unified Pipeline: candidate loop + watchlist precompute in a single process.

Shares the exact same on-chain RPC gate instance between candidate loop fallback
and periodic watchlist precomputing.
"""
from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

try:
    from research.s0_candidate_loop import main_pipeline
except ModuleNotFoundError:
    from s0_candidate_loop import main_pipeline

if __name__ == "__main__":
    raise SystemExit(main_pipeline())
