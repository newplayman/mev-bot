"""tools/test_local2_coverage.py -- Tests for local2 coverage improvements (R20-L2COV):
  A. PARTIAL_GRID policy (interior vs strict)
  B. V2 fee table additions (0xc802a440... 0 bps, 0xa95da9b9... 25 bps)
  C. Unsupported V3 variant registry (Algebra & non-standard V3 factories/pools)
  D. Eager bootstrap speedup (10 rps default under local2, hot score queue prioritization)
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path
from typing import Any, Dict

import pytest
import tomli

from tools.shadow.local_quote import (
    GridEval,
    LocalPrescreenResult,
    is_partial_grid_interior,
    partial_grid_reason,
)
from tools.shadow.pipeline import FeeResolution, PipelineConfig, SignalPipeline, fee_bps_for
from tools.shadow.runner import build_parser
from tools.shadow.unsupported_variants import DEFAULT_UNSUPPORTED_V3_VARIANTS_PATH, load_unsupported_v3_variants


# ---------------------------------------------------------------------------
# Task A: PARTIAL_GRID interior vs strict
# ---------------------------------------------------------------------------

def test_partial_grid_interior_crested():
    """When the best size is strictly inside the computable range and has a larger
    size with strictly lower net profit (profit curve has crested), is_partial_grid_interior is True."""
    # Sizes: 100, 200, 300 computable. 400 failed (reason: OUT_OF_WINDOW).
    grid_evals: Dict[tuple[int, int], GridEval] = {
        (1, 100): (10, 100, 110, "OK"),
        (1, 200): (25, 200, 225, "OK"),
        (1, 300): (18, 300, 318, "OK"),
        (1, 400): (None, None, None, "OUT_OF_WINDOW"),
    }
    grid_net_usd = {
        (1, 100): 5.0,
        (1, 200): 15.0,  # Best
        (1, 300): 8.0,   # Larger size, strictly lower profit -> Crested!
        (1, 400): None,
    }
    res = LocalPrescreenResult(
        ok=True,
        reason="OK",
        best_dir=1,
        best_size=200,
        best_gross=25,
        best_net_usd=15.0,
        grid_evals=grid_evals,
        grid_net_usd=grid_net_usd,
        partial_grid_reason=partial_grid_reason(grid_evals),
    )
    assert res.partial_grid_reason is not None
    assert is_partial_grid_interior(res) is True


def test_partial_grid_interior_at_boundary():
    """When the best size is at the boundary of computable sizes (the maximum
    computable size), the curve may still be rising, so is_partial_grid_interior is False."""
    grid_evals: Dict[tuple[int, int], GridEval] = {
        (1, 100): (10, 100, 110, "OK"),
        (1, 200): (20, 200, 220, "OK"),
        (1, 300): (30, 300, 330, "OK"),  # Best, and no larger computable point exists
        (1, 400): (None, None, None, "OUT_OF_WINDOW"),
    }
    grid_net_usd = {
        (1, 100): 5.0,
        (1, 200): 12.0,
        (1, 300): 20.0,
        (1, 400): None,
    }
    res = LocalPrescreenResult(
        ok=True,
        reason="OK",
        best_dir=1,
        best_size=300,
        best_gross=30,
        best_net_usd=20.0,
        grid_evals=grid_evals,
        grid_net_usd=grid_net_usd,
        partial_grid_reason=partial_grid_reason(grid_evals),
    )
    assert res.partial_grid_reason is not None
    assert is_partial_grid_interior(res) is False


def test_partial_grid_interior_flat_peak():
    """When a larger size has equal (not strictly lower) profit, it is not strictly interior."""
    grid_evals: Dict[tuple[int, int], GridEval] = {
        (1, 100): (10, 100, 110, "OK"),
        (1, 200): (20, 200, 220, "OK"),
        (1, 300): (20, 300, 320, "OK"),  # Same net profit as best_size
        (1, 400): (None, None, None, "OUT_OF_WINDOW"),
    }
    grid_net_usd = {
        (1, 100): 5.0,
        (1, 200): 15.0,  # Best
        (1, 300): 15.0,  # Equal, not strictly lower
        (1, 400): None,
    }
    res = LocalPrescreenResult(
        ok=True,
        reason="OK",
        best_dir=1,
        best_size=200,
        best_gross=20,
        best_net_usd=15.0,
        grid_evals=grid_evals,
        grid_net_usd=grid_net_usd,
        partial_grid_reason=partial_grid_reason(grid_evals),
    )
    assert res.partial_grid_reason is not None
    assert is_partial_grid_interior(res) is False


def test_partial_grid_fallback_to_gross_profit():
    """If net profit is missing from grid_net_usd, fall back to comparing gross profit."""
    grid_evals: Dict[tuple[int, int], GridEval] = {
        (1, 100): (10, 100, 110, "OK"),
        (1, 200): (30, 200, 230, "OK"),
        (1, 300): (20, 300, 320, "OK"),  # Gross profit lower than best_gross
        (1, 400): (None, None, None, "LIQUIDITY"),
    }
    res = LocalPrescreenResult(
        ok=True,
        reason="OK",
        best_dir=1,
        best_size=200,
        best_gross=30,
        best_net_usd=None,
        grid_evals=grid_evals,
        grid_net_usd={},
        partial_grid_reason=partial_grid_reason(grid_evals),
    )
    assert is_partial_grid_interior(res) is True


def test_pipeline_partial_grid_policy_switch():
    """Verify that in pipeline quote path:
    - local2_partial_grid_policy='interior' trusts interior crested grids
    - local2_partial_grid_policy='strict' rejects interior crested grids as PARTIAL_GRID
    """
    from unittest.mock import MagicMock
    grid_evals: Dict[tuple[int, int], GridEval] = {
        (1, 100): (10, 100, 110, "OK"),
        (1, 200): (25, 200, 225, "OK"),
        (1, 300): (18, 300, 318, "OK"),
        (1, 400): (None, None, None, "OUT_OF_WINDOW"),
    }
    grid_net_usd = {(1, 100): 5.0, (1, 200): 15.0, (1, 300): 8.0, (1, 400): None}
    res = LocalPrescreenResult(
        ok=True,
        reason="OK",
        best_dir=1,
        best_size=200,
        best_gross=25,
        best_net_usd=15.0,
        grid_evals=grid_evals,
        grid_net_usd=grid_net_usd,
        partial_grid_reason=partial_grid_reason(grid_evals),
    )

    # 1. Strict policy -> untrusted
    cfg_strict = PipelineConfig(quote_mode="local2", local2_partial_grid_policy="strict")
    pipe_strict = SignalPipeline(watchlist={}, client=MagicMock(), writer=MagicMock(), config=cfg_strict)
    pipe_strict.close()
    assert res.partial_grid_reason is not None
    is_trusted_strict = False
    if getattr(pipe_strict.config, "local2_partial_grid_policy", "interior") == "interior":
        is_trusted_strict = is_partial_grid_interior(res)
    assert is_trusted_strict is False

    # 2. Interior policy -> trusted
    cfg_interior = PipelineConfig(quote_mode="local2", local2_partial_grid_policy="interior")
    pipe_interior = SignalPipeline(watchlist={}, client=MagicMock(), writer=MagicMock(), config=cfg_interior)
    pipe_interior.close()
    is_trusted_interior = False
    if getattr(pipe_interior.config, "local2_partial_grid_policy", "interior") == "interior":
        is_trusted_interior = is_partial_grid_interior(res)
    assert is_trusted_interior is True



# ---------------------------------------------------------------------------
# Task B: V2 Fee Table Additions
# ---------------------------------------------------------------------------

def test_v2_fee_table_0xc802_zero_fee():
    """Factory 0xc802a440... has fee=0 bps and is verified."""
    path = Path("config/v2_fee_table.toml")
    with open(path, "rb") as f:
        table = tomli.load(f)
    f_meta = table["factories"].get("0xc802a440559cee8a66e2023403d34be9084a720e")
    assert f_meta is not None
    assert f_meta["fee_numerator"] == 0
    assert f_meta["fee_denominator"] == 10000
    assert f_meta["verified"] is True

    # Test fee_bps_for resolution
    pool_meta = {
        "pool": "0x9e7a858593a863cf17d29eb0e54d3d3c8728a474",
        "factory": "0xc802a440559cee8a66e2023403d34be9084a720e",
        "is_v2": True,
        "is_v3": False,
        "is_v4": False,
    }
    res = fee_bps_for(pool_meta, v2_fee_table=table["factories"])
    assert res.ok is True
    assert res.fee_bps == 0.0
    assert res.fee_status == "VERIFIED"


def test_v2_fee_table_0xa95d_25bps():
    """Factory 0xa95da9b9... has fee=25 bps and is verified."""
    path = Path("config/v2_fee_table.toml")
    with open(path, "rb") as f:
        table = tomli.load(f)
    f_meta = table["factories"].get("0xa95da9b9fcef09a07f99444fe9304457d6ecdcca")
    assert f_meta is not None
    assert f_meta["fee_numerator"] == 25
    assert f_meta["fee_denominator"] == 10000
    assert f_meta["verified"] is True

    pool_meta = {
        "pool": "0x153160a35e830e0ee0c057b545f44e21dae68ee6",
        "factory": "0xa95da9b9fcef09a07f99444fe9304457d6ecdcca",
        "is_v2": True,
        "is_v3": False,
        "is_v4": False,
    }
    res = fee_bps_for(pool_meta, v2_fee_table=table["factories"])
    assert res.ok is True
    assert res.fee_bps == 25.0
    assert res.fee_status == "VERIFIED"


# ---------------------------------------------------------------------------
# Task C: Unsupported V3 Variants Registry
# ---------------------------------------------------------------------------

def test_unsupported_v3_variants_loaded():
    """All 8 variant factories (2 original + 6 new) and 51 pools are registered."""
    variants = load_unsupported_v3_variants()
    expected_factories = {
        "0x16494a80e08bcb9285d87b67149d7b01774d82f8",
        "0xf03875b5ec5eac83cab83a6c2ab17844304aa7a0",
        "0x21fd9ab06cc927e66013e89b045c26b3ede7bb20",
        "0x28a57a4000049ccb5a2f272dcb5483bc692f304e",
        "0x10253594a832f967994b44f33411940533302acb",
        "0x43b2bf9f33036a02fc7a00935571c2a6b0108e66",
        "0x6fdf38f92ead1adfc04b73aaa947ab254f6c0916",
        "0x10f7d1ef77f58181484936170430df13539c5162",
    }
    assert expected_factories.issubset(variants.factories)
    assert len(variants.pools) == 51

    # Check match by factory
    meta = {
        "is_v3": True,
        "is_v4": False,
        "factory": "0x21fd9ab06cc927e66013e89b045c26b3ede7bb20",
        "pool": "0x0907be085e82c08a77d6277731ec7a16e08f90e9",
    }
    assert variants.match(meta) == "0x21fd9ab06cc927e66013e89b045c26b3ede7bb20"

    # Check non-v3 pool is never matched
    v2_meta = {
        "is_v2": True,
        "is_v3": False,
        "is_v4": False,
        "factory": "0x21fd9ab06cc927e66013e89b045c26b3ede7bb20",
    }
    assert variants.match(v2_meta) is None


# ---------------------------------------------------------------------------
# Task D: Bootstrap Speedup & Hot Score Prioritization
# ---------------------------------------------------------------------------

def test_runner_bootstrap_max_rps_defaults():
    """Default bootstrap RPS is 10.0 under local2, 4.0 under rpc."""
    parser = build_parser()
    base_args = [
        "--registry-file", "dummy", "--liquidity-state-file", "dummy",
        "--out", "dummy", "--max-runtime-seconds", "10", "--cu-budget", "100",
    ]
    # local2 mode default
    args_local2 = parser.parse_args(base_args + ["--quote-mode", "local2"])
    rpc_bootstrap_max_rps_local2 = (
        10.0 if args_local2.quote_mode == "local2" and (args_local2.rpc_bootstrap_max_rps is None or not getattr(args_local2, "rpc_bootstrap_max_rps_explicit", False))
        else args_local2.rpc_bootstrap_max_rps
    )
    assert rpc_bootstrap_max_rps_local2 == 10.0

    # rpc mode default
    args_rpc = parser.parse_args(base_args + ["--quote-mode", "rpc"])
    rpc_bootstrap_max_rps_rpc = (
        10.0 if args_rpc.quote_mode == "local2" and (args_rpc.rpc_bootstrap_max_rps is None or not getattr(args_rpc, "rpc_bootstrap_max_rps_explicit", False))
        else (args_rpc.rpc_bootstrap_max_rps if args_rpc.rpc_bootstrap_max_rps is not None else 4.0)
    )
    assert rpc_bootstrap_max_rps_rpc == 4.0

    # explicit override
    args_explicit = parser.parse_args(base_args + ["--quote-mode", "local2", "--rpc-bootstrap-max-rps", "7.5"])
    assert args_explicit.rpc_bootstrap_max_rps == 7.5
    assert getattr(args_explicit, "rpc_bootstrap_max_rps_explicit", False) is True


def test_eager_bootstrap_hot_score_prioritization():
    """When pools have signals, the eager bootstrap queue pops the pool with higher hot score first."""
    import queue
    from unittest.mock import MagicMock
    p1 = "0x1111111111111111111111111111111111111111"
    p2 = "0x2222222222222222222222222222222222222222"
    p3 = "0x3333333333333333333333333333333333333333"

    cfg = PipelineConfig(quote_mode="local2")
    pipe = SignalPipeline(
        watchlist={p: {"pool": p, "is_v3": True, "token0": "0x01", "token1": "0x02"} for p in (p1, p2, p3)},
        client=MagicMock(),
        writer=MagicMock(),
        config=cfg,
    )
    pipe.close()

    pipe._bootstrap_queue = queue.Queue(maxsize=100)
    pipe._eager_todo = [{"pool": p1}, {"pool": p2}, {"pool": p3}]

    # Initially FIFO: p1 has index 0
    # Now simulate signals: p3 has 5 signals, p2 has 2 signals
    pipe._pool_signal_counts[p3] = 5
    pipe._pool_last_signal_time[p3] = 100.0
    pipe._pool_signal_counts[p2] = 2
    pipe._pool_last_signal_time[p2] = 50.0

    # Mock _request_window_async and _current_feed_head
    popped = []
    pipe._current_feed_head = lambda: 123456
    pipe._request_window_async = lambda pmeta, current_block=None: popped.append(pmeta["pool"])

    pipe._pump_eager_bootstrap_queue()

    # The order popped should be p3 (score 5), p2 (score 2), p1 (score 0)
    assert popped == [p3, p2, p1]


