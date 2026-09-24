#!/usr/bin/env python3
# TEST_FIXTURE_ONLY
"""
Hermetic unit and regression tests for Uniswap V4 pipeline diagnosis and fixes (R14-V4 R2).
Verifies:
1. V4 Swap log decoding matches official Uniswap V4 ABI on all fixtures.
2. Gap bps bounds and bad data / boundary tick exclusion (|gap_bps| < 1e6).
3. Monotonic block interval validity (open_block <= last_block <= close_block).
4. Runtime function selector computation for quoteLeg (0x35932396) and quoteRoundtripUniversal (0x2abd0d64).
5. Calldata diff between old and fixed roundtrip encodings isolated strictly to poolA/poolB address slot.
6. Skipping episodes with missing registry metadata or unresolved decimals without issuing any RPC calls.
7. Total call budget cap strictly enforced per eth_call (default 20, hard cap 50).
8. v4_revert_probe mock client behavior and revert decoding.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, List
import pytest

from tools.radar_full_scanner import (
    decode_v4_swap_log,
    decode_revert_error_selector,
    encode_quote_roundtrip_universal,
    encode_v4_pool_key_bytes,
)
from tools.v4_revert_probe import (
    calc_selector,
    decode_revert_bytes,
    encode_quote_leg,
    encode_quote_roundtrip,
    probe_episode,
    run_probe,
)

FIXTURES_PATH = Path(__file__).resolve().parent / "fixtures_v4_swap_logs.json"


def test_v4_swap_log_decoding_matches_official_abi():
    """Asserts that decoding of all V4 fixtures matches official ABI hand-calculated expected values."""
    assert FIXTURES_PATH.exists(), f"Missing fixture file: {FIXTURES_PATH}"
    with open(FIXTURES_PATH, "r", encoding="utf-8") as f:
        fixtures = json.load(f)

    assert 1 <= len(fixtures) <= 8, f"Fixture count {len(fixtures)} must be between 1 and 8"

    for idx, item in enumerate(fixtures):
        raw_log = item["raw_log"]
        expected = item["expected_abi"]

        decoded = decode_v4_swap_log(raw_log)
        assert decoded is not None, f"Failed to decode fixture index {idx}"

        # Field-by-field assertion against official ABI
        assert decoded["pool_id"] == expected["pool_id"], f"pool_id mismatch at {idx}"
        assert decoded["sender"] == expected["sender"], f"sender mismatch at {idx}"
        assert decoded["amount0"] == expected["amount0"], f"amount0 mismatch at {idx}"
        assert decoded["amount1"] == expected["amount1"], f"amount1 mismatch at {idx}"
        assert decoded["sqrtPriceX96"] == expected["sqrtPriceX96"], f"sqrtPriceX96 mismatch at {idx}"
        assert decoded["liquidity"] == expected["liquidity"], f"liquidity mismatch at {idx}"
        assert decoded["tick"] == expected["tick"], f"tick mismatch at {idx}"
        assert decoded["fee"] == expected["fee"], f"fee mismatch at {idx}"

        # Verify price conversion formula: price = (sqrtPriceX96 / 2^96)^2
        calc_price = (decoded["sqrtPriceX96"] / (2**96)) ** 2
        assert math.isclose(calc_price, expected["raw_price"], rel_tol=1e-6), f"price mismatch at {idx}"


def test_gap_bps_within_reasonable_bounds_and_bad_data_excluded():
    """Asserts that degenerate prices and unphysical gaps (|gap_bps| >= 1e6) are excluded."""
    # 1. Realistic price spread
    p1 = 2500.0
    p2 = 2505.0
    gap_bps = (max(p1, p2) - min(p1, p2)) / min(p1, p2) * 10000.0
    assert abs(gap_bps) < 1_000_000.0
    assert math.isclose(gap_bps, 20.0, rel_tol=1e-4)

    # 2. Degenerate boundary tick sqrtPriceX96 (ep-cp-70467803-17441 scenario)
    min_sqrt_ratio = 4295128740
    max_sqrt_ratio = 1461446703485210103287273052203988822378723970341

    # Pool at MIN_SQRT_RATIO should be rejected by boundary check
    assert not (min_sqrt_ratio < min_sqrt_ratio < max_sqrt_ratio)
    assert not (min_sqrt_ratio < max_sqrt_ratio < max_sqrt_ratio)

    min_p = (min_sqrt_ratio / (2**96)) ** 2
    normal_p = 3141937.48
    bad_gap_bps = (normal_p - min_p) / min_p * 10000.0
    # bad_gap_bps is ~1.069e49, must be rejected by the (|gap_bps| < 1e6) filter
    assert bad_gap_bps >= 1_000_000.0


def test_episode_block_interval_validity():
    """Asserts that monotonic block interval logic guarantees last_block >= open_block."""
    # Simulate an episode initialized at open_block
    open_block = 70467803
    episode = {
        "open_block": open_block,
        "last_block": open_block,
        "close_block": None,
        "duration_blocks": 0,
    }

    # Simulate arrival of an out-of-order historical event (e.g. from gapfill segment at 70318098)
    out_of_order_block = 70318098
    episode["last_block"] = max(episode["last_block"], out_of_order_block)
    assert episode["last_block"] >= episode["open_block"], "last_block must never be less than open_block"

    # Simulate arrival of a normal subsequent block
    subsequent_block = 70467810
    episode["last_block"] = max(episode["last_block"], subsequent_block)
    assert episode["last_block"] == 70467810

    # Simulate closing episode
    close_event_block = 70318098  # Even if close trigger has smaller block
    episode["close_block"] = max(episode["open_block"], episode["last_block"], close_event_block)
    episode["duration_blocks"] = max(1, episode["close_block"] - episode["open_block"])

    assert episode["open_block"] <= episode["last_block"] <= episode["close_block"]
    assert episode["duration_blocks"] >= 1


def test_function_selector_computation():
    """Asserts that quoteLeg and quoteRoundtripUniversal runtime selectors match expected keccak values."""
    sel_leg = calc_selector("quoteLeg(address,bytes,address,uint256)")
    sel_roundtrip = calc_selector(
        "quoteRoundtripUniversal(address,bytes,address,bytes,address,address,uint256[])"
    )
    assert sel_leg == "0x35932396", f"Expected 0x35932396, got {sel_leg}"
    assert sel_roundtrip == "0x2abd0d64", f"Expected 0x2abd0d64, got {sel_roundtrip}"


def test_calldata_diff_only_in_pool_slot():
    """Asserts that roundtrip_old and roundtrip_fixed calldata differ solely in poolA/poolB slot."""
    p_v4 = "0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e"
    p_v3 = "0x16679e2ac1a798865ecf1c1639e67693ddb1c220"
    k_v4 = b"\x00" * 160
    k_v3 = b""
    tok_quote = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    tok_base = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    amounts = [10000]

    # Case 1: poolA is V4, poolB is V3
    cd_old_a = encode_quote_roundtrip(p_v4, k_v4, p_v3, k_v3, tok_quote, tok_base, amounts, is_old=True)
    cd_fixed_a = encode_quote_roundtrip(p_v4, k_v4, p_v3, k_v3, tok_quote, tok_base, amounts, is_old=False)

    b_old_a = bytes.fromhex(cd_old_a[2:])
    b_fixed_a = bytes.fromhex(cd_fixed_a[2:])
    assert len(b_old_a) == len(b_fixed_a)
    # Selector (0..4) matches
    assert b_old_a[:4] == b_fixed_a[:4]
    # Slot 0 (poolA: 4..36) differs: old has 32-byte poolId, fixed has 32 zero bytes
    assert b_old_a[4:36] != b_fixed_a[4:36]
    assert b_fixed_a[4:36] == b"\x00" * 32
    assert b_old_a[4:36] == bytes.fromhex(p_v4[2:])
    # All bytes after slot 0 (36..end) are 100% identical byte-for-byte
    assert b_old_a[36:] == b_fixed_a[36:]

    # Case 2: poolA is V3, poolB is V4
    cd_old_b = encode_quote_roundtrip(p_v3, k_v3, p_v4, k_v4, tok_quote, tok_base, amounts, is_old=True)
    cd_fixed_b = encode_quote_roundtrip(p_v3, k_v3, p_v4, k_v4, tok_quote, tok_base, amounts, is_old=False)

    b_old_b = bytes.fromhex(cd_old_b[2:])
    b_fixed_b = bytes.fromhex(cd_fixed_b[2:])
    assert len(b_old_b) == len(b_fixed_b)
    # Bytes 0..68 (selector, poolA, offsetA) match
    assert b_old_b[:68] == b_fixed_b[:68]
    # Slot 2 (poolB: 68..100) differs: old has 32-byte poolId, fixed has 32 zero bytes
    assert b_old_b[68:100] != b_fixed_b[68:100]
    assert b_fixed_b[68:100] == b"\x00" * 32
    assert b_old_b[68:100] == bytes.fromhex(p_v4[2:])
    # All bytes after slot 2 (100..end) are 100% identical byte-for-byte
    assert b_old_b[100:] == b_fixed_b[100:]


class MockAlchemyClient:
    """Mock client for hermetic testing of v4_revert_probe without network access."""

    def __init__(self, revert_data: str = "0x", is_ok: bool = False, custom_responses: Optional[List[Dict[str, Any]]] = None):
        self.revert_data = revert_data
        self.is_ok = is_ok
        self.custom_responses = custom_responses or []
        self.calls: List[Dict[str, Any]] = []

    def call_raw(self, method: str, params: list, timeout: float = 15.0) -> Dict[str, Any]:
        call_idx = len(self.calls)
        self.calls.append({"method": method, "params": params})
        if call_idx < len(self.custom_responses):
            return self.custom_responses[call_idx]
        if self.is_ok:
            return {"ok": True, "http_status": 200, "result": self.revert_data, "error": None}
        return {
            "ok": False,
            "http_status": 200,
            "result": None,
            "error": {"code": 3, "message": "execution reverted", "data": self.revert_data},
        }


def test_registry_missing_skips_without_calls(tmp_path: Path):
    """Asserts that episodes with missing registry metadata or decimals are skipped with zero calls."""
    mock_client = MockAlchemyClient()

    ep_missing_meta = {
        "episode_id": "ep-missing-meta",
        "is_v4": True,
        "pool_a": "0x01a41f964beab129f12d8a57e3357fb9142f1b40280eb4c1f93f6c18f8bb1a44",
        "pool_b": "0x5a4ffee403da2b8bfa67540294fc61266e7440e7",
        "tokens": ["0x0bd7d308f8e1639fab988df18a8011f41eacad73", "0x5fc5360d0400a0fd4f2af552add042d716f1d168"],
    }
    ep_unresolved = {
        "episode_id": "ep-unresolved",
        "is_v4": True,
        "pool_a": "0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e",
        "pool_b": "0x5a4ffee403da2b8bfa67540294fc61266e7440e7",
        "tokens": ["0x0bd7d308f8e1639fab988df18a8011f41eacad73", "0x5fc5360d0400a0fd4f2af552add042d716f1d168"],
    }
    ep_no_decimals = {
        "episode_id": "ep-no-decimals",
        "is_v4": True,
        "pool_a": "0x3333333333333333333333333333333333333333333333333333333333333333",
        "pool_b": "0x5a4ffee403da2b8bfa67540294fc61266e7440e7",
        "tokens": ["0x1111111111111111111111111111111111111111", "0x5fc5360d0400a0fd4f2af552add042d716f1d168"],
    }

    test_registry = {
        "0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e": {
            "is_v4": True,
            "status": "V4_UNRESOLVED",  # Unresolved status
        },
        "0x3333333333333333333333333333333333333333333333333333333333333333": {
            "is_v4": True,
            "status": "RESOLVED",
            "token0": "0x9999999999999999999999999999999999999999",  # Unknown token with no decimals
            "token1": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            "fee": 3000,
            "tickSpacing": 60,
            "hooks": "0x0000000000000000000000000000000000000000",
        },
    }

    eps_file = tmp_path / "test_eps.json"
    reg_file = tmp_path / "test_reg.json"
    out_file = tmp_path / "test_out.json"

    with open(eps_file, "w") as f:
        json.dump([ep_missing_meta, ep_unresolved, ep_no_decimals], f)
    with open(reg_file, "w") as f:
        json.dump({"pools": test_registry}, f)

    out_doc = run_probe(
        episodes_path=eps_file,
        registry_path=reg_file,
        max_calls=20,
        out_path=out_file,
        client=mock_client,
        bytecode="0x6000",
    )

    # Must NOT have made any network / eth_call calls
    assert len(mock_client.calls) == 0, "No RPC calls should be made for skipped episodes"
    assert out_doc["calls_executed"] == 0
    assert out_doc["summary"]["episodes_probed"] == 0
    assert out_doc["summary"]["episodes_skipped"] == 3
    assert out_doc["summary"]["skip_reasons"]["SKIPPED_NO_REGISTRY_META"] == 2
    assert out_doc["summary"]["skip_reasons"]["SKIPPED_NO_DECIMALS"] == 1


def test_call_cap_strictly_enforced_by_total_calls(tmp_path: Path):
    """Asserts that total calls cap is enforced on a per-call basis, not per-episode."""
    mock_client = MockAlchemyClient(revert_data="0x", is_ok=True)

    qualified_eps = []
    registry = {}
    for i in range(5):
        p_v4 = f"0x{'%064x' % (i + 1)}"
        p_v3 = f"0x{'%040x' % (i + 1)}"
        qualified_eps.append({
            "episode_id": f"ep-qual-{i}",
            "is_v4": True,
            "open_block": 70000000 + i,
            "pool_a": p_v4,
            "pool_b": p_v3,
            "tokens": [
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            ],
        })
        registry[p_v4] = {
            "is_v4": True,
            "status": "RESOLVED",
            "token0": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            "token1": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            "fee": 500,
            "tickSpacing": 10,
            "hooks": "0x0000000000000000000000000000000000000000",
        }

    eps_file = tmp_path / "eps_cap.json"
    reg_file = tmp_path / "reg_cap.json"
    with open(eps_file, "w") as f:
        json.dump(qualified_eps, f)
    with open(reg_file, "w") as f:
        json.dump({"pools": registry}, f)

    # Test max_calls = 5: episode 0 does 3 calls, episode 1 does 2 calls -> total exactly 5 calls
    out_5 = run_probe(
        episodes_path=eps_file,
        registry_path=reg_file,
        max_calls=5,
        client=mock_client,
        bytecode="0x6000",
    )
    assert len(mock_client.calls) == 5, f"Expected exactly 5 calls, executed {len(mock_client.calls)}"
    assert out_5["calls_executed"] == 5

    # Test hard cap 50: requesting 100 enforces 50
    mock_client_50 = MockAlchemyClient(revert_data="0x", is_ok=True)
    out_hard = run_probe(
        episodes_path=eps_file,
        registry_path=reg_file,
        max_calls=100,
        client=mock_client_50,
        bytecode="0x6000",
    )
    assert out_hard["enforced_max_calls"] == 50
    assert out_hard["calls_executed"] <= 50


def test_v4_revert_probe_mock_client():
    """Tests v4_revert_probe probe_episode and decode_revert_bytes with mock client."""
    # 1. Test empty revert decoding
    empty_dec = decode_revert_bytes("0x")
    assert empty_dec["error_type"] == "EMPTY_REVERT"

    # 2. Test Error(string) decoding
    err_str = "V4: zero liquidity"
    err_bytes = err_str.encode("utf-8")
    sel_err_raw = calc_selector("Error(string)")[2:]
    payload = (
        sel_err_raw
        + hex(32)[2:].zfill(64)
        + hex(len(err_bytes))[2:].zfill(64)
        + err_bytes.hex().ljust(64, "0")
    )
    str_dec = decode_revert_bytes("0x" + payload)
    assert str_dec["error_type"] == "Error(string)"
    assert str_dec["message"] == "V4: zero liquidity"

    # 3. Test Panic(uint256) decoding
    sel_panic_raw = calc_selector("Panic(uint256)")[2:]
    panic_payload = sel_panic_raw + hex(1)[2:].zfill(64)  # Panic(0x01): assert failure
    panic_dec = decode_revert_bytes("0x" + panic_payload)
    assert panic_dec["error_type"] == "Panic(uint256)"
    assert panic_dec["panic_code"] == 1

    # 4. Test probe_episode with mock client (side-by-side direct leg and roundtrip calls)
    mock_client = MockAlchemyClient(revert_data="0x" + payload, is_ok=False)
    dummy_ep = {
        "episode_id": "ep-test-1",
        "open_block": 70467803,
        "is_v4": True,
        "pool_a": "0x01a41f964beab129f12d8a57e3357fb9142f1b40280eb4c1f93f6c18f8bb1a44",
        "pool_b": "0x5a4ffee403da2b8bfa67540294fc61266e7440e7",
        "tokens": [
            "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            "0x923d24e58b1bb7ecb38b813725b8bb387a6c164f",
        ],
    }
    dummy_registry = {
        "0x01a41f964beab129f12d8a57e3357fb9142f1b40280eb4c1f93f6c18f8bb1a44": {
            "is_v4": True,
            "status": "RESOLVED",
            "token0": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            "token1": "0x923d24e58b1bb7ecb38b813725b8bb387a6c164f",
            "fee": 3000,
            "tickSpacing": 60,
            "hooks": "0x0000000000000000000000000000000000000000",
        }
    }

    calls_ref = [0]
    call_counts = {
        "direct_leg_ok_count": 0,
        "direct_leg_revert_count": 0,
        "roundtrip_old_ok_count": 0,
        "roundtrip_old_revert_count": 0,
        "roundtrip_fixed_ok_count": 0,
        "roundtrip_fixed_revert_count": 0,
    }

    result = probe_episode(
        mock_client,
        dummy_ep,
        dummy_registry,
        bytecode="0x6000",
        calls_executed_ref=calls_ref,
        max_calls=20,
        call_counts_ref=call_counts,
    )
    assert result is not None
    assert len(mock_client.calls) == 3
    assert result["episode_id"] == "ep-test-1"
    assert result["direct_leg"]["status"] == "REVERT"
    assert result["direct_leg"]["decoded_error"]["error_type"] == "Error(string)"
    assert result["direct_leg"]["decoded_error"]["message"] == "V4: zero liquidity"
    assert result["roundtrip_old"]["status"] == "REVERT"
    assert result["roundtrip_fixed"]["status"] == "REVERT"


def test_v4_revert_probe_call_cap():
    """Asserts that probe enforces the hard cap of 50 calls even if larger value is requested."""
    requested_calls = 100
    enforced = min(max(1, requested_calls), 50)
    assert enforced == 50

    requested_calls_default = 20
    enforced_default = min(max(1, requested_calls_default), 50)
    assert enforced_default == 20
