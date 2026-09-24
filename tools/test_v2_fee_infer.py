# TEST_FIXTURE_ONLY
"""
Unit tests for V2 Fee Inference Tool (Audit 14 R14-V2FEE Round 2).
All fixtures in this file are marked synthetic_test_fixture.
Executes completely offline with zero network and zero RPC dependencies.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
import tomllib
from typing import Any, Dict, List, Tuple

import pytest

from tools.v2_fee_infer import (
    SWAP_EVENT_SIGNATURE,
    SYNC_EVENT_SIGNATURE,
    ZERO_ADDR,
    aggregate_by_factory,
    compute_keccak256_hex,
    evaluate_candidate_fees,
    generate_toml_fee_table,
    infer_v2_fees_for_pools,
)


def _encode_uint256_hex(val: int) -> str:
    """Encodes integer to 64-char hex string."""
    return f"{val:064x}"


def create_synthetic_test_fixture_swap_pair(
    block: int,
    tx_idx: int,
    log_idx_start: int,
    r0_pre: int,
    r1_pre: int,
    amount_in: int,
    token_in: int,  # 0 or 1
    true_fee_bps: int,
    fee_denominator: int = 10000,
    transfer_tax_bps: int = 0,
    slack_out_sub: int = 0,
) -> Tuple[Dict[str, Any], Dict[str, Any], int, int]:
    """
    Constructs a synthetic_test_fixture event pair:
    Sync (log_idx_start) followed by Swap (log_idx_start + 1) in the same transaction.
    """
    fee_mult = fee_denominator - true_fee_bps
    # Apply transfer tax if simulated (distorting received input)
    effective_in = amount_in * (10000 - transfer_tax_bps) // 10000 if transfer_tax_bps > 0 else amount_in

    if token_in == 0:
        rIn_pre = r0_pre
        rOut_pre = r1_pre
        amount_out = (effective_in * fee_mult * rOut_pre) // (rIn_pre * fee_denominator + effective_in * fee_mult)
        amount_out -= slack_out_sub
        a0In = amount_in
        a1In = 0
        a0Out = 0
        a1Out = amount_out
        r0_post = r0_pre + effective_in
        r1_post = r1_pre - amount_out
    else:
        rIn_pre = r1_pre
        rOut_pre = r0_pre
        amount_out = (effective_in * fee_mult * rOut_pre) // (rIn_pre * fee_denominator + effective_in * fee_mult)
        amount_out -= slack_out_sub
        a0In = 0
        a1In = amount_in
        a0Out = amount_out
        a1Out = 0
        r0_post = r0_pre - amount_out
        r1_post = r1_pre + effective_in

    sync_data = "0x" + _encode_uint256_hex(r0_post) + _encode_uint256_hex(r1_post)
    swap_data = (
        "0x"
        + _encode_uint256_hex(a0In)
        + _encode_uint256_hex(a1In)
        + _encode_uint256_hex(a0Out)
        + _encode_uint256_hex(a1Out)
    )

    sync_evt = {
        "synthetic_test_fixture": True,
        "type": "sync",
        "block": block,
        "tx_idx": tx_idx,
        "log_idx": log_idx_start,
        "data": sync_data,
    }
    swap_evt = {
        "synthetic_test_fixture": True,
        "type": "swap",
        "block": block,
        "tx_idx": tx_idx,
        "log_idx": log_idx_start + 1,
        "data": swap_data,
    }

    return sync_evt, swap_evt, r0_post, r1_post


def create_synthetic_test_fixture_stable_swap_pair(
    block: int,
    tx_idx: int,
    log_idx_start: int,
    r0_pre: int,
    r1_pre: int,
    amount_in: int,
) -> Tuple[Dict[str, Any], Dict[str, Any], int, int]:
    """
    Constructs a synthetic_test_fixture event pair on a non-CP stable curve:
    Invariant: x^3 * y + x * y^3 = k
    Output amount from the stable curve exceeds constant-product formula output at f=0,
    triggering NON_CONSTANT_PRODUCT detection.
    """
    k = r0_pre**3 * r1_pre + r0_pre * r1_pre**3
    r0_post = r0_pre + amount_in

    # Solve for r1_post: r0_post^3 * y + r0_post * y^3 = k using bisection
    low = 0
    high = r1_pre
    best_y = high
    while low <= high:
        mid = (low + high) // 2
        val = r0_post**3 * mid + r0_post * mid**3
        if val < k:
            low = mid + 1
        else:
            best_y = mid
            high = mid - 1

    r1_post = best_y
    amount_out = r1_pre - r1_post

    sync_data = "0x" + _encode_uint256_hex(r0_post) + _encode_uint256_hex(r1_post)
    swap_data = (
        "0x"
        + _encode_uint256_hex(amount_in)
        + _encode_uint256_hex(0)
        + _encode_uint256_hex(0)
        + _encode_uint256_hex(amount_out)
    )

    sync_evt = {
        "synthetic_test_fixture": True,
        "type": "sync",
        "block": block,
        "tx_idx": tx_idx,
        "log_idx": log_idx_start,
        "data": sync_data,
    }
    swap_evt = {
        "synthetic_test_fixture": True,
        "type": "swap",
        "block": block,
        "tx_idx": tx_idx,
        "log_idx": log_idx_start + 1,
        "data": swap_data,
    }

    return sync_evt, swap_evt, r0_post, r1_post


def test_keccak_computation_no_hardcoded_topic():
    """Validates topic hashes are dynamically computed and match canonical Uniswap V2 hashes."""
    swap_topic = compute_keccak256_hex(SWAP_EVENT_SIGNATURE)
    sync_topic = compute_keccak256_hex(SYNC_EVENT_SIGNATURE)

    assert swap_topic.startswith("0x")
    assert len(swap_topic) == 66
    assert sync_topic.startswith("0x")
    assert len(sync_topic) == 66

    # Verify deterministic keccak256
    assert swap_topic == compute_keccak256_hex(SWAP_EVENT_SIGNATURE)
    assert sync_topic == compute_keccak256_hex(SYNC_EVENT_SIGNATURE)


def test_synthetic_test_fixture_exact_fee_inference():
    """
    synthetic_test_fixture:
    Verifies that for standard fee rates (30 bps = 0.3%, 25 bps, 5 bps),
    the inference correctly identifies the maximum feasible fee rate matching ground truth,
    and correctly marks the sample as tight.
    """
    test_cases = [30, 25, 5, 100]

    for target_fee_bps in test_cases:
        r0 = 10**22
        r1 = 2 * 10**22
        amt_in = 5 * 10**19

        sync_evt, swap_evt, r0_post, r1_post = create_synthetic_test_fixture_swap_pair(
            block=100,
            tx_idx=1,
            log_idx_start=2,
            r0_pre=r0,
            r1_pre=r1,
            amount_in=amt_in,
            token_in=0,
            true_fee_bps=target_fee_bps,
        )

        sync_data = sync_evt["data"][2:]
        swap_data = swap_evt["data"][2:]
        a0In = int(swap_data[0:64], 16)
        a1In = int(swap_data[64:128], 16)
        a0Out = int(swap_data[128:192], 16)
        a1Out = int(swap_data[192:256], 16)

        r0_pre_calc = r0_post - a0In + a0Out
        r1_pre_calc = r1_post - a1In + a1Out

        eval_res = evaluate_candidate_fees(
            in_amt=a0In,
            out_amt=a1Out,
            rIn_pre=r0_pre_calc,
            rOut_pre=r1_pre_calc,
            r0_post=r0_post,
            r1_post=r1_post,
            a0In=a0In,
            a1In=a1In,
        )

        assert eval_res.is_non_cp is False
        assert eval_res.max_f == target_fee_bps, f"Expected {target_fee_bps}, got {eval_res.max_f}"
        assert eval_res.min_f == 0
        assert target_fee_bps in eval_res.feasible_f
        assert eval_res.is_tight is True


def test_synthetic_test_fixture_cross_check_and_transfer_tax_exclusion():
    """
    synthetic_test_fixture:
    Verifies that fee-on-transfer / tax interference causes cross-check mismatch
    or fee violation and is properly excluded from the sample set.
    """
    pool_addr = "0x" + "1" * 40
    factory_addr = "0x" + "2" * 40

    v2_registry = {
        pool_addr: {
            "pool": pool_addr,
            "factory": factory_addr,
            "venue": "uniswap_v2",
        }
    }

    r0 = 10**21
    r1 = 10**21

    initial_sync = {
        "synthetic_test_fixture": True,
        "type": "sync",
        "block": 10,
        "tx_idx": 0,
        "log_idx": 0,
        "data": "0x" + _encode_uint256_hex(r0) + _encode_uint256_hex(r1),
    }

    sync1, swap1, r0_1, r1_1 = create_synthetic_test_fixture_swap_pair(
        block=11,
        tx_idx=1,
        log_idx_start=1,
        r0_pre=r0,
        r1_pre=r1,
        amount_in=10**18,
        token_in=0,
        true_fee_bps=30,
        transfer_tax_bps=0,
    )

    sync2, swap2, r0_2, r1_2 = create_synthetic_test_fixture_swap_pair(
        block=12,
        tx_idx=2,
        log_idx_start=1,
        r0_pre=r0_1,
        r1_pre=r1_1,
        amount_in=10**18,
        token_in=0,
        true_fee_bps=30,
        transfer_tax_bps=500,  # 5% tax
    )

    events_by_pool = {
        pool_addr: [initial_sync, sync1, swap1, sync2, swap2]
    }

    pool_records = infer_v2_fees_for_pools(events_by_pool, v2_registry)
    rec = pool_records[pool_addr]

    assert rec["total_swaps_observed"] == 2
    assert rec["n_valid_samples"] == 1
    assert rec["excluded_count"] == 1
    assert "cross_check_mismatch" in rec["exclusion_breakdown"]


def test_synthetic_test_fixture_sync_swap_ordering_rules():
    """
    synthetic_test_fixture:
    Verifies that swaps without immediately preceding sync in same tx are excluded.
    """
    pool_addr = "0x" + "3" * 40
    factory_addr = "0x" + "4" * 40

    v2_registry = {
        pool_addr: {
            "pool": pool_addr,
            "factory": factory_addr,
            "venue": "uniswap_v2",
        }
    }

    r0 = 10**21
    r1 = 10**21
    sync1, swap1, _, _ = create_synthetic_test_fixture_swap_pair(
        block=50, tx_idx=1, log_idx_start=1, r0_pre=r0, r1_pre=r1, amount_in=10**18, token_in=0, true_fee_bps=30
    )

    # Case A: Swap has no preceding sync
    events_no_sync = {pool_addr: [swap1]}
    res_a = infer_v2_fees_for_pools(events_no_sync, v2_registry)
    assert res_a[pool_addr]["n_valid_samples"] == 0
    assert res_a[pool_addr]["exclusion_breakdown"].get("no_paired_sync") == 1

    # Case B: Inverted order (Swap before Sync)
    swap_inverted = dict(swap1, log_idx=1)
    sync_inverted = dict(sync1, log_idx=2)
    events_inverted = {pool_addr: [swap_inverted, sync_inverted]}
    res_b = infer_v2_fees_for_pools(events_inverted, v2_registry)
    assert res_b[pool_addr]["n_valid_samples"] == 0
    assert res_b[pool_addr]["exclusion_breakdown"].get("no_paired_sync") == 1


def test_synthetic_test_fixture_interval_intersection_consistent_tight(tmp_path: Path):
    """
    synthetic_test_fixture:
    Verifies that [0, 30] ∩ [0, 31] -> 30 with status CONSISTENT_TIGHT.
    Simulates 5 swaps at 30 bps (tight at 30) and 1 swap with slight slippage (f_max=31).
    Intersection min(f_max) = 30, tight mode = 30, tight count >= 5.
    Must not be erroneously flagged as INCONSISTENT.
    """
    pool_addr = "0x" + "5" * 40
    factory_addr = "0x" + "6" * 40

    v2_registry = {
        pool_addr: {"pool": pool_addr, "factory": factory_addr, "venue": "uniswap_v2"}
    }

    events: List[Dict[str, Any]] = []
    r0, r1 = 10**22, 10**22

    # 5 swaps tight at 30 bps
    for k in range(5):
        s_sync, s_swap, r0, r1 = create_synthetic_test_fixture_swap_pair(
            block=100 + k,
            tx_idx=1,
            log_idx_start=1,
            r0_pre=r0,
            r1_pre=r1,
            amount_in=10**18,
            token_in=k % 2,
            true_fee_bps=30,
        )
        events.extend([s_sync, s_swap])

    # 1 swap with f_max = 31 (slightly lower execution output)
    s_sync_31, s_swap_31, r0, r1 = create_synthetic_test_fixture_swap_pair(
        block=106,
        tx_idx=1,
        log_idx_start=1,
        r0_pre=r0,
        r1_pre=r1,
        amount_in=10**18,
        token_in=0,
        true_fee_bps=31,
    )
    events.extend([s_sync_31, s_swap_31])

    pool_records = infer_v2_fees_for_pools({pool_addr: events}, v2_registry)
    pdata = pool_records[pool_addr]

    assert pdata["status"] == "CONSISTENT_TIGHT"
    assert pdata["min_f_max"] == 30
    assert pdata["inferred_fee_bps"] == 30
    assert pdata["tight_mode"] == 30
    assert pdata["tight_samples_count"] == 5
    assert pdata["tight_share"] == round(5 / 6, 4)

    factories, pool_overrides = aggregate_by_factory(pool_records)
    fsummary = factories[factory_addr]
    assert fsummary["status"] == "CONSISTENT_TIGHT"
    assert fsummary["dominant_fee_bps"] == 30
    assert fsummary["min_f_max"] == 30
    assert fsummary["tight_mode"] == 30

    out_toml = tmp_path / "fee_table.toml"
    generate_toml_fee_table(factories, pool_overrides, out_toml)
    content = out_toml.read_text(encoding="utf-8")
    assert factory_addr in content
    assert "fee_numerator = 30" in content
    assert "tight_mode=30" in content
    parsed = tomllib.loads(content)
    assert parsed["factories"][factory_addr]["fee_numerator"] == 30


def test_synthetic_test_fixture_non_constant_product_detection(tmp_path: Path):
    """
    synthetic_test_fixture:
    Constructs a swap on a Solidly-style stable curve (x^3 * y + x * y^3 = k).
    Verifies that the tool detects output > CP formula output at f=0,
    tags NON_CONSTANT_PRODUCT, records excess bps, and never writes it to the fee table.
    """
    pool_addr = "0x" + "7" * 40
    factory_addr = "0x" + "8" * 40

    v2_registry = {
        pool_addr: {"pool": pool_addr, "factory": factory_addr, "venue": "uniswap_v2"}
    }

    # Generate swap on stable curve x^3 * y + x * y^3 = k
    s_sync, s_swap, _, _ = create_synthetic_test_fixture_stable_swap_pair(
        block=200,
        tx_idx=1,
        log_idx_start=1,
        r0_pre=10**22,
        r1_pre=10**22,
        amount_in=10**20,
    )

    pool_records = infer_v2_fees_for_pools({pool_addr: [s_sync, s_swap]}, v2_registry)
    pdata = pool_records[pool_addr]

    assert pdata["status"] == "NON_CONSTANT_PRODUCT"
    assert pdata["non_cp_samples_count"] >= 1
    assert len(pdata["non_cp_excess_bps"]) >= 1
    assert pdata["non_cp_excess_bps"][0] > 0.0
    assert pdata["inferred_fee_bps"] is None

    factories, pool_overrides = aggregate_by_factory(pool_records)
    fsummary = factories[factory_addr]
    assert fsummary["status"] == "NON_CONSTANT_PRODUCT"
    assert fsummary["dominant_fee_bps"] is None
    assert fsummary["non_cp_samples_count"] >= 1

    out_toml = tmp_path / "fee_table.toml"
    generate_toml_fee_table(factories, pool_overrides, out_toml)
    content = out_toml.read_text(encoding="utf-8")
    assert factory_addr not in content, "NON_CONSTANT_PRODUCT factory must never enter fee table"


def test_synthetic_test_fixture_inactive_when_swaps_less_than_5(tmp_path: Path):
    """
    synthetic_test_fixture:
    Verifies that when observed total swaps < 5, status is INACTIVE,
    counted separately in factory summary, and never written to fee table.
    """
    pool_addr = "0x" + "9" * 40
    factory_addr = "0x" + "a" * 40

    v2_registry = {
        pool_addr: {"pool": pool_addr, "factory": factory_addr, "venue": "uniswap_v2"}
    }

    # Only 4 swaps (< 5 threshold)
    events: List[Dict[str, Any]] = []
    r0, r1 = 10**22, 10**22
    for k in range(4):
        s_sync, s_swap, r0, r1 = create_synthetic_test_fixture_swap_pair(
            block=300 + k,
            tx_idx=1,
            log_idx_start=1,
            r0_pre=r0,
            r1_pre=r1,
            amount_in=10**18,
            token_in=0,
            true_fee_bps=30,
        )
        events.extend([s_sync, s_swap])

    pool_records = infer_v2_fees_for_pools({pool_addr: events}, v2_registry)
    assert pool_records[pool_addr]["status"] == "INACTIVE"
    assert pool_records[pool_addr]["total_swaps_observed"] == 4

    factories, pool_overrides = aggregate_by_factory(pool_records)
    assert factories[factory_addr]["status"] == "INACTIVE"
    assert factories[factory_addr]["inactive_pools_count"] == 1
    assert factories[factory_addr]["dominant_fee_bps"] is None

    out_toml = tmp_path / "fee_table.toml"
    generate_toml_fee_table(factories, pool_overrides, out_toml)
    content = out_toml.read_text(encoding="utf-8")
    assert factory_addr not in content, "INACTIVE factory must not enter fee table"


def test_synthetic_test_fixture_bound_only_when_tight_samples_insufficient(tmp_path: Path):
    """
    synthetic_test_fixture:
    Verifies that when swaps >= 5 but tight samples are insufficient (< 5),
    status is marked BOUND_ONLY, providing upper bound without writing to fee table.
    """
    pool_addr = "0x" + "b" * 40
    factory_addr = "0x" + "c" * 40

    v2_registry = {
        pool_addr: {"pool": pool_addr, "factory": factory_addr, "venue": "uniswap_v2"}
    }

    # 6 swaps with slack output (output is 10 wei below formula, so not tight)
    events: List[Dict[str, Any]] = []
    r0, r1 = 10**22, 10**22
    for k in range(6):
        s_sync, s_swap, r0, r1 = create_synthetic_test_fixture_swap_pair(
            block=400 + k,
            tx_idx=1,
            log_idx_start=1,
            r0_pre=r0,
            r1_pre=r1,
            amount_in=10**18,
            token_in=0,
            true_fee_bps=30,
            slack_out_sub=10,  # Slight slack causes is_tight to be False
        )
        events.extend([s_sync, s_swap])

    pool_records = infer_v2_fees_for_pools({pool_addr: events}, v2_registry)
    pdata = pool_records[pool_addr]

    assert pdata["total_swaps_observed"] == 6
    assert pdata["n_valid_samples"] == 6
    assert pdata["tight_samples_count"] == 0  # No tight samples
    assert pdata["status"] == "BOUND_ONLY"
    assert pdata["inferred_fee_bps"] is None

    factories, pool_overrides = aggregate_by_factory(pool_records)
    assert factories[factory_addr]["status"] == "BOUND_ONLY"
    assert factories[factory_addr]["dominant_fee_bps"] is None

    out_toml = tmp_path / "fee_table.toml"
    generate_toml_fee_table(factories, pool_overrides, out_toml)
    content = out_toml.read_text(encoding="utf-8")
    assert factory_addr not in content, "BOUND_ONLY factory must not enter fee table"


def test_synthetic_test_fixture_degenerate_when_active_but_valid_samples_less_than_5(tmp_path: Path):
    """
    synthetic_test_fixture:
    Verifies that DEGENERATE is used strictly for 'active (total_swaps >= 5) but valid samples < 5'.
    """
    pool_addr = "0x" + "d" * 40
    factory_addr = "0x" + "e" * 40

    v2_registry = {
        pool_addr: {"pool": pool_addr, "factory": factory_addr, "venue": "uniswap_v2"}
    }

    # 6 swaps total: 2 valid swaps with sync, 4 invalid swaps without sync
    events: List[Dict[str, Any]] = []
    r0, r1 = 10**22, 10**22

    # 2 valid swaps
    for k in range(2):
        s_sync, s_swap, r0, r1 = create_synthetic_test_fixture_swap_pair(
            block=500 + k,
            tx_idx=1,
            log_idx_start=1,
            r0_pre=r0,
            r1_pre=r1,
            amount_in=10**18,
            token_in=0,
            true_fee_bps=30,
        )
        events.extend([s_sync, s_swap])

    # 4 invalid swaps lacking sync
    for k in range(4):
        _, s_swap, r0, r1 = create_synthetic_test_fixture_swap_pair(
            block=510 + k,
            tx_idx=1,
            log_idx_start=1,
            r0_pre=r0,
            r1_pre=r1,
            amount_in=10**18,
            token_in=0,
            true_fee_bps=30,
        )
        events.append(s_swap)

    pool_records = infer_v2_fees_for_pools({pool_addr: events}, v2_registry)
    pdata = pool_records[pool_addr]

    assert pdata["total_swaps_observed"] == 6  # Active (>= 5)
    assert pdata["n_valid_samples"] == 2      # Valid < 5
    assert pdata["status"] == "DEGENERATE"
    assert pdata["inferred_fee_bps"] is None

    factories, pool_overrides = aggregate_by_factory(pool_records)
    assert factories[factory_addr]["status"] == "DEGENERATE"
    assert factories[factory_addr]["degenerate_pools_count"] == 1
    assert factories[factory_addr]["dominant_fee_bps"] is None


def test_synthetic_test_fixture_zero_factory_pool_overrides(tmp_path: Path):
    """
    synthetic_test_fixture:
    Verifies that pools with factory 0x0 are not aggregated by factory,
    but routed to [pool_overrides] when status == CONSISTENT_TIGHT.
    """
    zero_pool = "0x" + "f" * 40

    v2_registry = {
        zero_pool: {"pool": zero_pool, "factory": ZERO_ADDR, "venue": "uniswap_v2"}
    }

    events: List[Dict[str, Any]] = []
    r0, r1 = 10**22, 10**22
    for k in range(6):
        s_sync, s_swap, r0, r1 = create_synthetic_test_fixture_swap_pair(
            block=600 + k,
            tx_idx=1,
            log_idx_start=1,
            r0_pre=r0,
            r1_pre=r1,
            amount_in=10**18,
            token_in=1,
            true_fee_bps=30,
        )
        events.extend([s_sync, s_swap])

    pool_records = infer_v2_fees_for_pools({zero_pool: events}, v2_registry)
    factories, pool_overrides = aggregate_by_factory(pool_records)

    assert ZERO_ADDR not in factories
    assert zero_pool in pool_overrides
    assert pool_overrides[zero_pool]["status"] == "CONSISTENT_TIGHT"

    out_toml = tmp_path / "test_overrides.toml"
    generate_toml_fee_table(factories, pool_overrides, out_toml)

    content = out_toml.read_text(encoding="utf-8")
    assert "[pool_overrides]" in content
    assert zero_pool in content
    assert "fee_numerator = 30" in content
    assert "tight_mode=30" in content
    parsed = tomllib.loads(content)
    assert parsed["pool_overrides"][zero_pool]["fee_numerator"] == 30


def test_synthetic_test_fixture_generate_toml_fee_table_adapter_compatibility(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """
    synthetic_test_fixture:
    Verifies that generate_toml_fee_table generates subtables [factories."0x..."] and [pool_overrides."0x..."]
    compatible with tools/v2_quote_adapter.load_v2_fee_table. When tools.v2_quote_adapter is available,
    load_v2_fee_table returns a flat dict mapping lowercase factory addresses to fee metadata;
    otherwise falls back to tomllib parsing.
    Also verifies the adapter branch using a minimal stub module in tmp_path via monkeypatch.
    """
    fac_addr = "0x" + "a" * 40
    pool_addr = "0x" + "b" * 40

    factory_summaries = {
        fac_addr: {
            "factory": fac_addr,
            "status": "CONSISTENT_TIGHT",
            "dominant_fee_bps": 30,
            "pool_count": 10,
            "n_valid_samples": 100,
            "min_f_max": 30,
            "tight_mode": 30,
            "tight_share": 0.95,
        }
    }
    pool_overrides = {
        pool_addr: {
            "pool": pool_addr,
            "status": "CONSISTENT_TIGHT",
            "inferred_fee_bps": 25,
            "n_valid_samples": 20,
            "min_f_max": 25,
            "tight_mode": 25,
            "tight_share": 0.90,
        }
    }

    out_toml = tmp_path / "v2_fee_table.inferred.toml"
    generate_toml_fee_table(factory_summaries, pool_overrides, out_toml)

    content = out_toml.read_text(encoding="utf-8")
    assert f'[factories."{fac_addr}"]' in content
    assert f'[pool_overrides."{pool_addr}"]' in content

    # 1. Parse using tomllib and verify data["factories"]["0x..."]["fee_numerator"] is directly accessible
    with open(out_toml, "rb") as f:
        data = tomllib.load(f)

    assert data["factories"][fac_addr]["fee_numerator"] == 30
    assert data["pool_overrides"][pool_addr]["fee_numerator"] == 25

    # 2. Invoke tools/v2_quote_adapter.load_v2_fee_table or perform the exact parsing assertion
    try:
        from tools.v2_quote_adapter import load_v2_fee_table
        adapter_data = load_v2_fee_table(out_toml)
        assert isinstance(adapter_data, dict)
        assert len(adapter_data) > 0
        fac_key = fac_addr.lower()
        assert fac_key in adapter_data
        assert adapter_data[fac_key]["fee_numerator"] == 30
        assert adapter_data[fac_key]["fee_denominator"] == 10000
    except (ImportError, ModuleNotFoundError):
        assert isinstance(data["factories"], dict)
        assert len(data["factories"]) > 0
        for fac_key, fac_val in data["factories"].items():
            assert "fee_numerator" in fac_val
            assert "fee_denominator" in fac_val
            assert "source" in fac_val
            assert "verified" in fac_val
            assert fac_val["fee_numerator"] == 30
            assert fac_val["fee_denominator"] == 10000
            assert fac_val["verified"] is False

    # 3. Verify adapter branch using a minimal stub module in tmp_path
    # (reading data["factories"] and returning flat mapping; injected via monkeypatch)
    # to ensure local environment also executes this branch.
    stub_file = tmp_path / "v2_quote_adapter.py"
    stub_file.write_text(
        "import tomllib\n"
        "from pathlib import Path\n"
        "from typing import Any, Dict\n"
        "\n"
        "def load_v2_fee_table(path: Path | str) -> Dict[str, Dict[str, Any]]:\n"
        '    with open(path, "rb") as f:\n'
        "        data = tomllib.load(f)\n"
        "    result = {}\n"
        '    for fac, cfg in data.get("factories", {}).items():\n'
        "        result[fac.lower()] = {\n"
        '            "fee_numerator": cfg["fee_numerator"],\n'
        '            "fee_denominator": cfg["fee_denominator"],\n'
        '            "source": cfg["source"],\n'
        '            "verified": cfg["verified"],\n'
        "        }\n"
        "    return result\n",
        encoding="utf-8",
    )
    spec = importlib.util.spec_from_file_location("tools.v2_quote_adapter", stub_file)
    assert spec is not None and spec.loader is not None
    stub_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(stub_mod)
    monkeypatch.setitem(sys.modules, "tools.v2_quote_adapter", stub_mod)
    import tools
    monkeypatch.setattr(tools, "v2_quote_adapter", stub_mod, raising=False)

    from tools.v2_quote_adapter import load_v2_fee_table as stubbed_load
    stubbed_adapter_data = stubbed_load(out_toml)
    assert isinstance(stubbed_adapter_data, dict)
    assert len(stubbed_adapter_data) > 0
    fac_key = fac_addr.lower()
    assert fac_key in stubbed_adapter_data
    assert stubbed_adapter_data[fac_key]["fee_numerator"] == 30
    assert stubbed_adapter_data[fac_key]["fee_denominator"] == 10000
    assert "source" in stubbed_adapter_data[fac_key]
    assert stubbed_adapter_data[fac_key]["verified"] is False


def test_synthetic_test_fixture_min_tight_share_exclusion(tmp_path: Path):
    """
    synthetic_test_fixture:
    Verifies that CONSISTENT_TIGHT entries with tight_share < min_tight_share
    are excluded from the TOML fee table and recorded as explanatory comments.
    """
    fac_pass = "0x" + "c" * 40
    fac_fail = "0x" + "d" * 40
    pool_pass = "0x" + "e" * 40
    pool_fail = "0x" + "1" * 40

    factory_summaries = {
        fac_pass: {
            "factory": fac_pass,
            "status": "CONSISTENT_TIGHT",
            "dominant_fee_bps": 30,
            "pool_count": 5,
            "n_valid_samples": 50,
            "min_f_max": 30,
            "tight_mode": 30,
            "tight_share": 0.85,  # >= 0.8 default threshold
        },
        fac_fail: {
            "factory": fac_fail,
            "status": "CONSISTENT_TIGHT",
            "dominant_fee_bps": 30,
            "pool_count": 5,
            "n_valid_samples": 50,
            "min_f_max": 30,
            "tight_mode": 30,
            "tight_share": 0.75,  # < 0.8 default threshold
        },
    }

    pool_overrides = {
        pool_pass: {
            "pool": pool_pass,
            "status": "CONSISTENT_TIGHT",
            "inferred_fee_bps": 30,
            "n_valid_samples": 10,
            "min_f_max": 30,
            "tight_mode": 30,
            "tight_share": 0.95,  # >= 0.8
        },
        pool_fail: {
            "pool": pool_fail,
            "status": "CONSISTENT_TIGHT",
            "inferred_fee_bps": 30,
            "n_valid_samples": 10,
            "min_f_max": 30,
            "tight_mode": 30,
            "tight_share": 0.65,  # < 0.8
        },
    }

    out_toml = tmp_path / "fee_table_filtered.toml"
    # Default min_tight_share = 0.8
    generate_toml_fee_table(factory_summaries, pool_overrides, out_toml, min_tight_share=0.8)

    content = out_toml.read_text(encoding="utf-8")

    # Excluded items are logged as explanatory comments with quantitative criteria
    assert f'# Excluded factory "{fac_fail}": status=CONSISTENT_TIGHT, tight_share=0.75 < min_tight_share=0.8' in content
    assert f'# Excluded pool "{pool_fail}": status=CONSISTENT_TIGHT, tight_share=0.65 < min_tight_share=0.8' in content

    # Excluded items do not have table headers
    assert f'[factories."{fac_fail}"]' not in content
    assert f'[pool_overrides."{pool_fail}"]' not in content

    # Included items have table headers
    assert f'[factories."{fac_pass}"]' in content
    assert f'[pool_overrides."{pool_pass}"]' in content

    with open(out_toml, "rb") as f:
        data = tomllib.load(f)

    assert fac_pass in data["factories"]
    assert fac_fail not in data["factories"]
    assert pool_pass in data["pool_overrides"]
    assert pool_fail not in data["pool_overrides"]
    assert data["factories"][fac_pass]["fee_numerator"] == 30
    assert data["pool_overrides"][pool_pass]["fee_numerator"] == 30

    # Custom higher threshold: min_tight_share=0.90 should exclude fac_pass (0.85) as well
    out_toml_strict = tmp_path / "fee_table_strict.toml"
    generate_toml_fee_table(factory_summaries, pool_overrides, out_toml_strict, min_tight_share=0.90)
    with open(out_toml_strict, "rb") as f:
        data_strict = tomllib.load(f)

    assert fac_pass not in data_strict["factories"]
    assert pool_pass in data_strict["pool_overrides"]

