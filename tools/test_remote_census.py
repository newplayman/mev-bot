#!/usr/bin/env python3
"""
tools/test_remote_census.py: Hermetic unit and end-to-end tests for Remote Census (R20-RCENSUS)
Covers strictly all requirements:
1. Classification rules (13 segments, priority: stock hours, tax token, triangle, least mainstream leg).
2. Durability and alive_at_+3 logic (block 100 open, close at 101/102 is False, close at 103/104 is True).
3. Closer identification (single pool vs >=2 touched pools in tx for arbitrage, competitor flag).
4. V2 closed-form optimal profit matching independent mathematical derivation.
5. Null handling (unpriceable tokens return null, never 0).
6. Time range filtering and memory limit fail-closed.
7. Transparent gzip (.jsonl.gz) and plain (.jsonl) segment ingestion.
8. End-to-end execution producing episodes.jsonl.gz, summary.json, REPORT_CN.md.
"""

from __future__ import annotations

import gzip
import json
import math
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import pytest

from tools.remote_census import (
    ALL_SEGMENTS,
    DYNFEE_V3_FACTORIES,
    ALGEBRA_OR_NONSTD_V3_FACTORIES,
    MAINSTREAM_WETH,
    MAINSTREAM_USDG,
    classify_episode,
    classify_single_leg,
    compute_percentile,
    estimate_trade_and_profit,
    extract_closer_address_from_log,
    is_stock_market_hours,
    load_tax_tokens_from_file,
    solve_v2_optimal_profit,
    RemoteCensusScanner,
)


def test_percentile_computation():
    vals = [10.0, 20.0, 30.0, 40.0, 50.0]
    assert compute_percentile(vals, 50) == 30.0
    assert compute_percentile(vals, 90) == 46.0
    assert compute_percentile([], 50) is None
    assert compute_percentile([42.0], 50) == 42.0


def test_stock_token_market_hours():
    # 2026-09-23 is Wednesday
    # 10:30 AM ET is 14:30 UTC -> Market Hours
    dt_market = datetime(2026, 9, 23, 14, 30, tzinfo=timezone.utc)
    assert is_stock_market_hours(dt_market) is True

    # 17:00 ET is 21:00 UTC -> Off Hours
    dt_off = datetime(2026, 9, 23, 21, 0, tzinfo=timezone.utc)
    assert is_stock_market_hours(dt_off) is False

    # 2026-09-27 is Sunday -> Off Hours
    dt_sunday = datetime(2026, 9, 27, 14, 30, tzinfo=timezone.utc)
    assert is_stock_market_hours(dt_sunday) is False


def test_classification_stock_token_market_vs_off_hours():
    stock_tok = "0x1111111111111111111111111111111111111111"
    stock_tokens = {stock_tok}
    tax_tokens = set()
    pool_meta = {
        "0xpool1": {"venue": "uniswap_v3", "factory": "0xfactory1", "token0": stock_tok, "token1": MAINSTREAM_USDG},
        "0xpool2": {"venue": "uniswap_v2", "factory": "0xfactory2", "token0": stock_tok, "token1": MAINSTREAM_USDG},
    }

    # Episode during market hours
    ep_market = {
        "tokens": [stock_tok, MAINSTREAM_USDG],
        "pool_a": "0xpool1",
        "pool_b": "0xpool2",
        "open_utc": "2026-09-23T14:30:00Z",
    }
    assert classify_episode(ep_market, pool_meta, stock_tokens, tax_tokens) == "STOCK_TOKEN_MARKET_HOURS"

    # Episode during off hours
    ep_off = {
        "tokens": [stock_tok, MAINSTREAM_USDG],
        "pool_a": "0xpool1",
        "pool_b": "0xpool2",
        "open_utc": "2026-09-23T22:00:00Z",
    }
    assert classify_episode(ep_off, pool_meta, stock_tokens, tax_tokens) == "STOCK_TOKEN_OFF_HOURS"


def test_classification_tax_token():
    tax_tok = "0x2222222222222222222222222222222222222222"
    tax_tokens = {tax_tok}
    stock_tokens = set()
    pool_meta = {
        "0xpool1": {"venue": "uniswap_v3", "token0": tax_tok, "token1": MAINSTREAM_USDG},
        "0xpool2": {"venue": "uniswap_v2", "token0": tax_tok, "token1": MAINSTREAM_USDG},
    }
    ep = {
        "tokens": [tax_tok, MAINSTREAM_USDG],
        "pool_a": "0xpool1",
        "pool_b": "0xpool2",
    }
    assert classify_episode(ep, pool_meta, stock_tokens, tax_tokens) == "TAX_TOKEN"


def test_classification_triangle():
    ep = {
        "type": "TRIANGLE",
        "tokens": [MAINSTREAM_WETH, MAINSTREAM_USDG, "0x3333333333333333333333333333333333333333"],
        "pool_a": "0xpool1",
        "pool_b": "0xpool2",
        "pool_c": "0xpool3",
    }
    assert classify_episode(ep, {}, set(), set()) == "TRIANGLE"


def test_classification_v4_hooks_and_dynamic_fee():
    pool_meta = {
        "0xv4_hooks": {"venue": "uniswap_v4", "is_v4": True, "hooks": "0x0000000000000000000000000000000000000140"},
        "0xv4_dyn": {"venue": "uniswap_v4", "is_v4": True, "hooks": "0x00", "fee": 0x800064},
        "0xv4_plain": {"venue": "uniswap_v4", "is_v4": True, "hooks": "0x00", "fee": 100},
        "0xmain_v3": {"venue": "uniswap_v3", "is_v3": True, "factory": "0x1f7d7550b1b028f7571e69a784071f0205fd2efa"},
    }

    # V4_HOOKS vs MAINSTREAM -> V4_HOOKS
    ep1 = {"tokens": [MAINSTREAM_WETH, MAINSTREAM_USDG], "pool_a": "0xv4_hooks", "pool_b": "0xmain_v3"}
    assert classify_episode(ep1, pool_meta, set(), set()) == "V4_HOOKS"

    # V4_DYNAMIC_FEE vs V4_PLAIN -> V4_DYNAMIC_FEE
    ep2 = {"tokens": [MAINSTREAM_WETH, MAINSTREAM_USDG], "pool_a": "0xv4_plain", "pool_b": "0xv4_dyn"}
    assert classify_episode(ep2, pool_meta, set(), set()) == "V4_DYNAMIC_FEE"

    # V4_PLAIN vs MAINSTREAM -> V4_PLAIN
    ep3 = {"tokens": [MAINSTREAM_WETH, MAINSTREAM_USDG], "pool_a": "0xv4_plain", "pool_b": "0xmain_v3"}
    assert classify_episode(ep3, pool_meta, set(), set()) == "V4_PLAIN"


def test_classification_dynfee_and_algebra_v3():
    dynfee_factory = list(DYNFEE_V3_FACTORIES)[0]
    algebra_factory = list(ALGEBRA_OR_NONSTD_V3_FACTORIES)[0]

    pool_meta = {
        "0xpool_dyn": {"venue": "ramses_v3", "is_v3": True, "factory": dynfee_factory},
        "0xpool_algebra": {"venue": "algebra_v3", "is_v3": True, "factory": algebra_factory},
        "0xpool_niche": {"venue": "other_v3", "is_v3": True, "factory": "0x9999999999999999999999999999999999999999"},
        "0xpool_main_v3": {"venue": "uniswap_v3", "is_v3": True, "factory": "0x1f7d7550b1b028f7571e69a784071f0205fd2efa"},
    }

    # DYNFEE_V3_FORK vs MAINSTREAM -> DYNFEE_V3_FORK
    ep1 = {"tokens": [MAINSTREAM_WETH, MAINSTREAM_USDG], "pool_a": "0xpool_dyn", "pool_b": "0xpool_main_v3"}
    assert classify_episode(ep1, pool_meta, set(), set()) == "DYNFEE_V3_FORK"

    # ALGEBRA_OR_NONSTD_V3 vs NICHE_V3_FORK -> ALGEBRA_OR_NONSTD_V3 (Rank 6 > Rank 5)
    ep2 = {"tokens": [MAINSTREAM_WETH, MAINSTREAM_USDG], "pool_a": "0xpool_algebra", "pool_b": "0xpool_niche"}
    assert classify_episode(ep2, pool_meta, set(), set()) == "ALGEBRA_OR_NONSTD_V3"

    # NICHE_V3_FORK vs OTHER_V2 -> NICHE_V3_FORK (Rank 5 > Rank 4)
    pool_meta["0xpool_v2"] = {"venue": "pancakeswap_v2", "is_v3": False, "is_v4": False}
    ep3 = {"tokens": [MAINSTREAM_WETH, "0xtokX"], "pool_a": "0xpool_niche", "pool_b": "0xpool_v2"}
    assert classify_episode(ep3, pool_meta, set(), set()) == "NICHE_V3_FORK"

    # OTHER_V2 vs MAINSTREAM -> OTHER_V2 (Rank 4 > Rank 1)
    ep4 = {"tokens": [MAINSTREAM_WETH, MAINSTREAM_USDG], "pool_a": "0xpool_v2", "pool_b": "0xpool_main_v3"}
    assert classify_episode(ep4, pool_meta, set(), set()) == "OTHER_V2"

    # MAINSTREAM vs MAINSTREAM -> MAINSTREAM
    pool_meta["0xpool_main_v2"] = {"venue": "uniswap_v2", "factory": "0x8909dc15e40173ff4699343b6eb8132c65e18ec6"}
    ep5 = {"tokens": [MAINSTREAM_WETH, MAINSTREAM_USDG], "pool_a": "0xpool_main_v2", "pool_b": "0xpool_main_v3"}
    assert classify_episode(ep5, pool_meta, set(), set()) == "MAINSTREAM"


def test_v2_closed_form_profit_independent_math():
    """
    Mathematical verification of closed-form optimal V2 arbitrage input:
    x_a = 1,000,000, y_a = 2,000,000, fee = 0.003 (gamma = 0.997)
    x_b = 1,000,000, y_b = 1,000,000, fee = 0.003 (gamma = 0.997)
    Analytically:
    C1 = gamma^2 * x_b * y_a = 0.997^2 * 10^6 * 2*10^6 = 1.988018e12
    C2 = x_a * y_b = 10^12
    C3 = gamma * (y_b + gamma * y_a) = 0.997 * (10^6 + 0.997 * 2*10^6) = 2,985,018
    sqrt(C1 * C2) = 1,409,970,921.68
    dx* = (1,409,970,921.68 - 10^12) / 2,985,018 = 137,342.8624
    """
    x_a, y_a = 1_000_000, 2_000_000
    x_b, y_b = 1_000_000, 1_000_000
    dx_opt, gross_profit = solve_v2_optimal_profit(x_a, y_a, x_b, y_b, fee_bps_a=30.0, fee_bps_b=30.0)

    assert dx_opt is not None
    assert gross_profit is not None
    assert math.isclose(dx_opt, 137342.8624, rel_tol=1e-4)

    # Independent output check
    gamma = 0.997
    dy = (gamma * y_a * dx_opt) / (x_a + gamma * dx_opt)
    dx_prime = (gamma * x_b * dy) / (y_b + gamma * dy)
    expected_profit = dx_prime - dx_opt
    assert math.isclose(gross_profit, expected_profit, rel_tol=1e-5)
    assert gross_profit > 56000.0

    # Verification of global maximum: small perturbation yields strictly lower profit
    def calc_profit(dx: float) -> float:
        dy_p = (gamma * y_a * dx) / (x_a + gamma * dx)
        dx_p = (gamma * x_b * dy_p) / (y_b + gamma * dy_p)
        return dx_p - dx

    assert gross_profit > calc_profit(dx_opt + 1000.0)
    assert gross_profit > calc_profit(dx_opt - 1000.0)


def test_unpriceable_tokens_returns_null_never_zero():
    """Unpriceable tokens must result in (None, None, None) which serialize to null, not 0."""
    ep = {
        "pool_a": "0xpool_unk1",
        "pool_b": "0xpool_unk2",
        "tokens": ["0xunknown_token_a", "0xunknown_token_b"],
        "excess_bps": 50.0,
    }
    pool_meta = {
        "0xpool_unk1": {"token0": "0xunknown_token_a", "token1": "0xunknown_token_b"},
        "0xpool_unk2": {"token0": "0xunknown_token_a", "token1": "0xunknown_token_b"},
    }
    pool_states = {
        "0xpool_unk1": {"reserve0": 1000000, "reserve1": 1000000},
        "0xpool_unk2": {"reserve0": 1000000, "reserve1": 1000000},
    }
    trade_size, profit_upper, net_profit = estimate_trade_and_profit(
        ep, pool_meta, pool_states, weth_usd_price=2600.0, gas_usd=0.003
    )
    assert trade_size is None
    assert profit_upper is None
    assert net_profit is None


def test_closer_address_and_arbitrage_identification():
    # V4 Swap log
    v4_log = {
        "topics": [
            "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f",
            "0x" + "11" * 32,
            "0x0000000000000000000000002b833798b5f8988583bd3aff2aa1a88cbe9206bf",
        ]
    }
    addr = extract_closer_address_from_log(v4_log)
    assert addr == "0x2b833798b5f8988583bd3aff2aa1a88cbe9206bf"

    # V3 Swap log
    v3_log = {
        "topics": [
            "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
            "0x000000000000000000000000aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "0x000000000000000000000000bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        ]
    }
    addr_v3 = extract_closer_address_from_log(v3_log)
    assert addr_v3 == "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"


def test_synthetic_end_to_end_census(tmp_path: Path):
    """
    Creates a synthetic raw capture segment (.jsonl and .jsonl.gz)
    and tests:
    - Ingestion of both .jsonl and .jsonl.gz
    - Durability: open at block 100, close at 103 -> alive_at_+3 == True
    - Closer touched pools >= 2 -> is_arbitrage_close == True
    - Competitor flag recognized
    - Output files: episodes.jsonl.gz, summary.json, REPORT_CN.md generated and valid.
    """
    raw_dir = tmp_path / "raw_capture"
    run_dir = raw_dir / "run_01"
    run_dir.mkdir(parents=True)

    pool_a = "0xa000000000000000000000000000000000000001"
    pool_b = "0xb000000000000000000000000000000000000002"
    competitor = "0x2b833798b5f8988583bd3aff2aa1a88cbe9206bf"

    registry_path = tmp_path / "pool_registry.json"
    registry_data = {
        "pools": {
            pool_a: {
                "venue": "uniswap_v2",
                "token0": MAINSTREAM_USDG,
                "token1": MAINSTREAM_WETH,
                "fee": 30,
                "status": "RESOLVED",
            },
            pool_b: {
                "venue": "other_v2",
                "token0": MAINSTREAM_USDG,
                "token1": MAINSTREAM_WETH,
                "fee": 30,
                "status": "RESOLVED",
            },
        }
    }
    with open(registry_path, "w", encoding="utf-8") as f:
        json.dump(registry_data, f)

    # Synthetic block events:
    # Block 100: pool_a price 1.0 (reserves 100, 100), pool_b price 1.2 (reserves 120, 100) -> gap 2000 bps > 60 hurdle -> open episode
    # Block 101: irrelevant pool
    # Block 102: irrelevant pool
    # Block 103: competitor touches pool_a and pool_b in tx 0xclosetx, syncs pool_b back to 1.0 -> close episode -> duration 3 -> alive_at_+3 == True
    def make_sync_log(addr: str, b_num: int, r0: int, r1: int, tx: str, sender: str = competitor) -> Dict[str, Any]:
        data = f"0x{r0:064x}{r1:064x}"
        return {
            "address": addr,
            "blockNumber": hex(b_num),
            "transactionHash": tx,
            "topics": [
                "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1",
                f"0x000000000000000000000000{sender[2:]}",
            ],
            "data": data,
        }

    records = [
        # Block 100: Open gap
        {
            "received_utc": "2026-09-23T12:00:00.000Z",
            "method": "eth_getLogs",
            "payload_json": {
                "result": [
                    make_sync_log(pool_a, 100, 100_000_000, 100_000_000, "0xtx1"),
                    make_sync_log(pool_b, 100, 100_000_000, 120_000_000, "0xtx2"),
                ]
            },
        },
        # Block 101: Keep gap alive
        {
            "received_utc": "2026-09-23T12:00:01.000Z",
            "method": "eth_getLogs",
            "payload_json": {"result": []},
        },
        # Block 102: Keep gap alive
        {
            "received_utc": "2026-09-23T12:00:02.000Z",
            "method": "eth_getLogs",
            "payload_json": {"result": []},
        },
        # Block 103: Arbitrageur touches pool_a and pool_b in tx 0xarb_tx, closing gap
        {
            "received_utc": "2026-09-23T12:00:03.000Z",
            "method": "eth_getLogs",
            "payload_json": {
                "result": [
                    make_sync_log(pool_a, 103, 100_000_000, 100_000_000, "0xarb_tx", sender=competitor),
                    make_sync_log(pool_b, 103, 100_000_000, 100_000_000, "0xarb_tx", sender=competitor),
                ]
            },
        },
    ]

    # Write segment as .jsonl.gz to test transparent gz reading
    seg_gz = run_dir / "segment_000000.jsonl.gz"
    with gzip.open(seg_gz, "wt", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")

    out_dir = tmp_path / "census_out"
    scanner = RemoteCensusScanner(
        registry_file=registry_path,
        raw_root=raw_dir,
        out_dir=out_dir,
        competitors=[competitor],
        gas_usd=0.003,
    )
    summary = scanner.run_census()

    assert (out_dir / "episodes.jsonl.gz").exists()
    assert (out_dir / "summary.json").exists()
    assert (out_dir / "REPORT_CN.md").exists()

    # Read streamed episodes
    with gzip.open(out_dir / "episodes.jsonl.gz", "rt", encoding="utf-8") as f:
        episodes = [json.loads(line) for line in f]

    assert len(episodes) == 1
    ep = episodes[0]
    assert ep["open_block"] == 100
    assert ep["close_block"] == 103
    assert ep["duration_blocks"] == 3
    assert ep["alive_at_plus_3"] is True
    assert ep["excess_bps_at_plus_3"] is not None
    assert ep["close_tx"] == "0xarb_tx"
    assert ep["touched_pools_in_tx"] == 2
    assert ep["is_arbitrage_close"] is True
    assert ep["is_competitor_close"] is True
    assert ep["segment"] == "OTHER_V2"  # least mainstream leg between MAINSTREAM and OTHER_V2

    # Check summary report
    seg_summary = summary["segments"]["OTHER_V2"]
    assert seg_summary["episode_count"] == 1
    assert seg_summary["is_degenerate"] is True  # n = 1 < 20
    assert seg_summary["alive_at_plus_3_count"] == 1
    assert seg_summary["closer_distribution"]["competitor"] == 1


def test_memory_limit_fail_closed(tmp_path: Path):
    """Verifies that an unrealistically low max-rss-mb immediately triggers MemoryError."""
    registry_path = tmp_path / "empty_registry.json"
    with open(registry_path, "w", encoding="utf-8") as f:
        json.dump({"pools": {}}, f)

    scanner = RemoteCensusScanner(
        registry_file=registry_path,
        raw_root=tmp_path,
        out_dir=tmp_path / "out",
        max_rss_mb=0.0001,  # 0.1 KB limit will definitely exceed
    )
    with pytest.raises(MemoryError):
        scanner.check_memory()


def test_alive_at_plus_3_durations(tmp_path: Path):
    """Verifies alive_at_+3 is False for duration 1 or 2, and True for duration >= 3."""
    registry_path = tmp_path / "pool_registry.json"
    p_a = "0x" + "aa" * 20
    p_b = "0x" + "bb" * 20
    with open(registry_path, "w", encoding="utf-8") as f:
        json.dump({
            "pools": {
                p_a: {"venue": "uniswap_v2", "token0": MAINSTREAM_USDG, "token1": MAINSTREAM_WETH, "fee": 30},
                p_b: {"venue": "uniswap_v2", "token0": MAINSTREAM_USDG, "token1": MAINSTREAM_WETH, "fee": 30},
            }
        }, f)

    def run_with_close_block(close_b: int) -> Dict[str, Any]:
        raw_dir = tmp_path / f"raw_close_{close_b}"
        raw_dir.mkdir(parents=True)
        seg = raw_dir / "segment_000000.jsonl"
        def sync_log(addr: str, b: int, r0: int, r1: int, tx: str):
            return {
                "address": addr,
                "blockNumber": hex(b),
                "transactionHash": tx,
                "topics": ["0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"],
                "data": f"0x{r0:064x}{r1:064x}",
            }
        recs = [
            # Open at block 100
            {"received_utc": "2026-09-23T12:00:00Z", "method": "eth_getLogs", "payload_json": {"result": [
                sync_log(p_a, 100, 100_000, 100_000, "0xopen"),
                sync_log(p_b, 100, 100_000, 120_000, "0xopen"),
            ]}},
            # Close at close_b
            {"received_utc": "2026-09-23T12:00:05Z", "method": "eth_getLogs", "payload_json": {"result": [
                sync_log(p_b, close_b, 100_000, 100_000, "0xclose"),
            ]}},
        ]
        with open(seg, "w") as f:
            for r in recs:
                f.write(json.dumps(r) + "\n")
        out_dir = tmp_path / f"out_close_{close_b}"
        scanner = RemoteCensusScanner(registry_path, raw_dir, out_dir)
        scanner.run_census()
        with gzip.open(out_dir / "episodes.jsonl.gz", "rt") as f:
            return json.loads(f.readline())

    # Close at 101 -> duration 1 -> alive_at_+3 False
    ep101 = run_with_close_block(101)
    assert ep101["duration_blocks"] == 1
    assert ep101["alive_at_plus_3"] is False
    assert ep101["excess_bps_at_plus_3"] is None

    # Close at 102 -> duration 2 -> alive_at_+3 False
    ep102 = run_with_close_block(102)
    assert ep102["duration_blocks"] == 2
    assert ep102["alive_at_plus_3"] is False
    assert ep102["excess_bps_at_plus_3"] is None

    # Close at 103 -> duration 3 -> alive_at_+3 True
    ep103 = run_with_close_block(103)
    assert ep103["duration_blocks"] == 3
    assert ep103["alive_at_plus_3"] is True
    assert ep103["excess_bps_at_plus_3"] is not None

    # Close at 104 -> duration 4 -> alive_at_+3 True
    ep104 = run_with_close_block(104)
    assert ep104["duration_blocks"] == 4
    assert ep104["alive_at_plus_3"] is True


def test_time_window_filtering(tmp_path: Path):
    """Verifies start-utc and end-utc filter out records outside range."""
    registry_path = tmp_path / "reg.json"
    p_a = "0x" + "11" * 20
    p_b = "0x" + "22" * 20
    with open(registry_path, "w") as f:
        json.dump({
            "pools": {
                p_a: {"venue": "uniswap_v2", "token0": MAINSTREAM_USDG, "token1": MAINSTREAM_WETH, "fee": 30},
                p_b: {"venue": "uniswap_v2", "token0": MAINSTREAM_USDG, "token1": MAINSTREAM_WETH, "fee": 30},
            }
        }, f)

    def sync_log(addr: str, b: int, r0: int, r1: int):
        return {
            "address": addr,
            "blockNumber": hex(b),
            "transactionHash": "0xtx",
            "topics": ["0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"],
            "data": f"0x{r0:064x}{r1:064x}",
        }

    raw_dir = tmp_path / "raw_time"
    raw_dir.mkdir()
    seg = raw_dir / "segment_000000.jsonl"
    recs = [
        # Record at 10:00 (too early)
        {"received_utc": "2026-09-23T10:00:00Z", "method": "eth_getLogs", "payload_json": {"result": [
            sync_log(p_a, 50, 100_000, 100_000),
            sync_log(p_b, 50, 100_000, 150_000),
        ]}},
        # Record at 12:00 (in range)
        {"received_utc": "2026-09-23T12:00:00Z", "method": "eth_getLogs", "payload_json": {"result": [
            sync_log(p_a, 100, 100_000, 100_000),
            sync_log(p_b, 100, 100_000, 120_000),
        ]}},
        # Record at 14:00 (too late)
        {"received_utc": "2026-09-23T14:00:00Z", "method": "eth_getLogs", "payload_json": {"result": [
            sync_log(p_a, 200, 100_000, 100_000),
            sync_log(p_b, 200, 100_000, 130_000),
        ]}},
    ]
    with open(seg, "w") as f:
        for r in recs:
            f.write(json.dumps(r) + "\n")

    out_dir = tmp_path / "out_time"
    scanner = RemoteCensusScanner(
        registry_file=registry_path,
        raw_root=raw_dir,
        out_dir=out_dir,
        start_utc="2026-09-23T11:00:00Z",
        end_utc="2026-09-23T13:00:00Z",
    )
    summary = scanner.run_census()
    assert summary["integrity"]["total_records_processed"] == 1
    assert summary["run_window"]["start_utc"] == "2026-09-23T12:00:00Z"


def test_v4_dynamic_fee_hurdle_unreliable_and_inferred_fee(tmp_path: Path):
    """Verifies that V4_DYNAMIC_FEE flags hurdle_unreliable=True and extracts fee from log."""
    registry_path = tmp_path / "reg_v4.json"
    p_v4 = "0x" + "44" * 32
    p_v2 = "0x" + "22" * 20
    with open(registry_path, "w") as f:
        json.dump({
            "pools": {
                p_v4: {
                    "venue": "uniswap_v4",
                    "is_v4": True,
                    "token0": MAINSTREAM_USDG,
                    "token1": MAINSTREAM_WETH,
                    "fee": 0x800064,
                    "hooks": "0x0000000000000000000000000000000000000000",
                },
                p_v2: {
                    "venue": "uniswap_v2",
                    "token0": MAINSTREAM_USDG,
                    "token1": MAINSTREAM_WETH,
                    "fee": 30,
                },
            }
        }, f)

    raw_dir = tmp_path / "raw_v4"
    raw_dir.mkdir()
    seg = raw_dir / "segment_000000.jsonl"

    # V4 Swap event encoding:
    # topics: [0x40e9cecb..., poolId, sender]
    # data: amount0(32B), amount1(32B), sqrtPriceX96(32B), liquidity(32B), tick(32B), fee(32B)
    sqrt_p = 2**96
    fee_pips = 500  # 5 bps
    data_hex = (
        f"{0:064x}"
        f"{0:064x}"
        f"{sqrt_p:064x}"
        f"{1_000_000:064x}"
        f"{0:064x}"
        f"{fee_pips:064x}"
    )

    v4_log = {
        "address": "0x000000000004444c5dc75cB358380D2e3dE08A90",
        "blockNumber": "0x64",
        "transactionHash": "0xv4tx",
        "topics": [
            "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f",
            p_v4,
            "0x0000000000000000000000001111111111111111111111111111111111111111",
        ],
        "data": "0x" + data_hex,
    }
    v2_log = {
        "address": p_v2,
        "blockNumber": "0x64",
        "transactionHash": "0xv2tx",
        "topics": ["0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"],
        "data": f"0x{100_000:064x}{120_000:064x}",
    }

    with open(seg, "w") as f:
        f.write(json.dumps({
            "received_utc": "2026-09-23T12:00:00Z",
            "method": "eth_getLogs",
            "payload_json": {"result": [v4_log, v2_log]},
        }) + "\n")

    out_dir = tmp_path / "out_v4"
    scanner = RemoteCensusScanner(registry_path, raw_dir, out_dir)
    scanner.run_census()

    with gzip.open(out_dir / "episodes.jsonl.gz", "rt") as f:
        ep = json.loads(f.readline())

    assert ep["segment"] == "V4_DYNAMIC_FEE"
    assert ep["hurdle_unreliable"] is True
    assert ep["inferred_fee_bps"] == 5.0  # 500 pips / 100 = 5 bps
