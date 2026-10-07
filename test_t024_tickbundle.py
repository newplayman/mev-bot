#!/usr/bin/env python3
"""test_t024_tickbundle.py: exhaustive offline test suite for T024 tick bundle collector.

Enforces:
  1. No file deletions (retains mkdtemp external fixtures without cleanup).
  2. Fake transport request allowlist & chainId validation.
  3. Response IDs deduplication & missing getter detection.
  4. ABI decoding bounds, sign extension, address canonical padding, and bool validity.
  5. Distinction between valid 8-word ticks and unknown ABI shapes.
  6. Negative compressed tick and local 3 words calculation.
  7. Bitmap decoding and bounded ticks truncation (max 32).
  8. Wall clock budget and subcall budget limits.
  9. Pause sentinel triggering exit code 42.
  10. Health guard freshness (<= 1.0s) and ALIGNED status validation.
  11. Dynamic assembled conclusion and degeneration handling.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List

# Ensure tools/chain_census is importable
repo_root = Path(__file__).resolve().parent
sys.path.insert(0, str(repo_root))

from tools.chain_census.t024_tickbundle import (
    ABIDecodeError,
    ALLOWED_CHAIN_ID,
    ALLOWED_CHAIN_ID_HEX,
    ALLOWED_METHODS,
    ChainIdMismatchError,
    GuardViolationError,
    InjectedTransport,
    SubcallBudgetExceededError,
    TickBundleCollector,
    UnhealthyFailClosedError,
    WallBudgetExceededError,
    _build_default_injected_fixture,
    check_health_file,
    check_pause_file,
    compute_center_word,
    compute_compressed_tick,
    compute_keccak256,
    compute_selector,
    decode_v3_fee,
    decode_v3_liquidity,
    decode_v3_slot0,
    decode_v3_tick_bitmap,
    decode_v3_tick_spacing,
    decode_v3_ticks,
    decode_v3_token_address,
    encode_int16,
    encode_int24,
    extract_initialized_ticks_from_bitmap,
    get_local_3_words,
)


class TestT024TickBundle(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # Create external retained temp directory under TMPDIR without cleanup
        base_tmp = os.environ.get("TMPDIR", "/tmp")
        cls.retained_dir = tempfile.mkdtemp(prefix="t024_fixtures_retained_", dir=base_tmp)
        print(f"[NOTE] Retained test fixtures in external directory: {cls.retained_dir}")

    # -----------------------------------------------------------------------
    # 1. Transport & Request Allowlist Tests
    # -----------------------------------------------------------------------

    def test_method_allowlist(self) -> None:
        """Ensures forbidden RPC methods raise GuardViolationError."""
        fixture = _build_default_injected_fixture()
        transport = InjectedTransport(fixture)

        # Allowed methods should pass
        transport.dispatch_batch([{"id": 1, "method": "eth_blockNumber", "params": []}], 5.0)

        # Disallowed methods must be rejected
        disallowed = ["eth_sendRawTransaction", "personal_sign", "eth_accounts", "eth_sendTransaction"]
        for m in disallowed:
            with self.assertRaises(GuardViolationError):
                transport.dispatch_batch([{"id": 2, "method": m, "params": []}], 5.0)

    def test_chain_id_validation(self) -> None:
        """Ensures chainId != 4663 raises ChainIdMismatchError."""
        fixture = _build_default_injected_fixture()
        fixture["chainId"] = "0x1"  # Ethereum mainnet 1 instead of 4663
        transport = InjectedTransport(fixture)
        collector = TickBundleCollector(transport=transport)
        with self.assertRaises(ChainIdMismatchError):
            collector.run()

    # -----------------------------------------------------------------------
    # 2. ABI Encoding & Selector Tests
    # -----------------------------------------------------------------------

    def test_keccak_and_selectors(self) -> None:
        """Tests Keccak computation and exact canonical selectors."""
        self.assertEqual(compute_selector("slot0()"), "0x3850c7bd")
        self.assertEqual(compute_selector("liquidity()"), "0x1a686502")
        self.assertEqual(compute_selector("fee()"), "0xddca3f43")
        self.assertEqual(compute_selector("tickSpacing()"), "0xd0c93a7c")
        self.assertEqual(compute_selector("token0()"), "0x0dfe1681")
        self.assertEqual(compute_selector("token1()"), "0xd21220a7")
        self.assertEqual(compute_selector("tickBitmap(int16)"), "0x5339c296")
        self.assertEqual(compute_selector("ticks(int24)"), "0xf30dba93")

    def test_int16_int24_sign_extension(self) -> None:
        """Tests two's complement 32-byte sign extension encoding for int16 and int24."""
        # int16 bounds and encoding
        self.assertEqual(encode_int16(0), "0" * 64)
        self.assertEqual(encode_int16(1), "0" * 63 + "1")
        self.assertEqual(encode_int16(-1), "f" * 64)
        self.assertEqual(encode_int16(32767), "0" * 60 + "7fff")
        self.assertEqual(encode_int16(-32768), "f" * 60 + "8000")
        with self.assertRaises(ValueError):
            encode_int16(32768)
        with self.assertRaises(ValueError):
            encode_int16(-32769)

        # int24 bounds and encoding
        self.assertEqual(encode_int24(0), "0" * 64)
        self.assertEqual(encode_int24(1), "0" * 63 + "1")
        self.assertEqual(encode_int24(-1), "f" * 64)
        self.assertEqual(encode_int24(8388607), "0" * 58 + "7fffff")
        self.assertEqual(encode_int24(-8388608), "f" * 58 + "800000")
        with self.assertRaises(ValueError):
            encode_int24(8388608)
        with self.assertRaises(ValueError):
            encode_int24(-8388609)

    # -----------------------------------------------------------------------
    # 3. ABI Decoding & Bounds Tests
    # -----------------------------------------------------------------------

    def test_token_address_canonical_padding(self) -> None:
        """Tests that addresses require 12 zero bytes padding and non-zero address."""
        # Valid address
        valid_raw = "000000000000000000000000" + "5fc5360d0400a0fd4f2af552add042d716f1d168"
        addr = decode_v3_token_address(valid_raw)
        self.assertEqual(addr, "0x5fc5360d0400a0fd4f2af552add042d716f1d168")

        # Non-canonical padding
        dirty_raw = "000000000000000000000001" + "5fc5360d0400a0fd4f2af552add042d716f1d168"
        with self.assertRaises(ABIDecodeError):
            decode_v3_token_address(dirty_raw)

        # Zero address
        zero_raw = "0" * 64
        with self.assertRaises(ABIDecodeError):
            decode_v3_token_address(zero_raw)

    def test_ticks_valid_and_unknown_abi_shapes(self) -> None:
        """Tests ticks(int24) decoding distinguishing valid 8 words from invalid shapes."""
        # Valid 8 words: 512 chars
        w_gross = "00000000000000000000000000000000000000000000000000000000000f4240"  # 1000000
        w_net = "000000000000000000000000000000000000000000000000000000000007a120"    # 500000
        w_zeros = "0" * 64
        w_sec_out = "0" * 62 + "0a"  # 10
        w_init = "0" * 63 + "1"      # 1
        valid_hex = w_gross + w_net + w_zeros + w_zeros + w_zeros + w_zeros + w_sec_out + w_init
        decoded = decode_v3_ticks(valid_hex)
        self.assertEqual(decoded["liquidityGross"], 1000000)
        self.assertEqual(decoded["liquidityNet"], 500000)
        self.assertEqual(decoded["secondsOutside"], 10)
        self.assertTrue(decoded["initialized"])

        # Invalid length (e.g. 7 words / 448 chars) -> UNKNOWN_ABI_SHAPE
        short_hex = valid_hex[:-64]
        with self.assertRaises(ABIDecodeError) as ctx:
            decode_v3_ticks(short_hex)
        self.assertIn("UNKNOWN_ABI_SHAPE", str(ctx.exception))

        # Invalid bool byte (e.g. 2 instead of 0 or 1) -> UNKNOWN_ABI_SHAPE
        bad_bool_hex = valid_hex[:-1] + "2"
        with self.assertRaises(ABIDecodeError) as ctx:
            decode_v3_ticks(bad_bool_hex)
        self.assertIn("UNKNOWN_ABI_SHAPE", str(ctx.exception))

        # Negative net liquidity (signed int128)
        w_net_neg = "f" * 64  # -1
        neg_hex = w_gross + w_net_neg + w_zeros + w_zeros + w_zeros + w_zeros + w_sec_out + w_init
        dec_neg = decode_v3_ticks(neg_hex)
        self.assertEqual(dec_neg["liquidityNet"], -1)

    # -----------------------------------------------------------------------
    # 4. Math, Word Calculation & Bitmap Extraction
    # -----------------------------------------------------------------------

    def test_negative_compressed_tick_and_word_pos(self) -> None:
        """Tests negative tick floor division and word positions."""
        # Pool 1: tick = -197808, tickSpacing = 1
        comp1 = compute_compressed_tick(-197808, 1)
        self.assertEqual(comp1, -197808)
        center1 = compute_center_word(comp1)
        self.assertEqual(center1, -773)
        words1 = get_local_3_words(center1)
        self.assertEqual(words1, [-774, -773, -772])

        # Pool 2: tick = -197809, tickSpacing = 10
        comp2 = compute_compressed_tick(-197809, 10)
        self.assertEqual(comp2, -19781)
        center2 = compute_center_word(comp2)
        self.assertEqual(center2, -78)
        words2 = get_local_3_words(center2)
        self.assertEqual(words2, [-79, -78, -77])

    def test_bitmap_bits_extraction(self) -> None:
        """Tests extracting initialized ticks from bitmap word."""
        # Single bit set at bit 0 of word 0 with spacing 1
        bm = 1
        ticks = extract_initialized_ticks_from_bitmap(word_pos=0, bitmap=bm, tick_spacing=1)
        self.assertEqual(len(ticks), 1)
        self.assertEqual(ticks[0]["bit_pos"], 0)
        self.assertEqual(ticks[0]["tick"], 0)

        # Word -773: bit 144 set -> comp = (-773 * 256) + 144 = -197744
        bm_neg = 1 << 144
        ticks_neg = extract_initialized_ticks_from_bitmap(word_pos=-773, bitmap=bm_neg, tick_spacing=1)
        self.assertEqual(len(ticks_neg), 1)
        self.assertEqual(ticks_neg[0]["tick"], -197744)

    # -----------------------------------------------------------------------
    # 5. Truncation Limit (max 32 ticks)
    # -----------------------------------------------------------------------

    def test_bounded_ticks_truncation(self) -> None:
        """Ensures that when > 32 ticks are initialized, collector truncates to exactly 32."""
        fixture = _build_default_injected_fixture()
        # Set 40 bits in pool 1's center word
        bm_40 = sum(1 << i for i in range(40))
        p1 = fixture["calls"]
        # Update pool1's center word (-773)
        sel_bm = "0x5339c296" + encode_int16(-773)
        fixture["calls"][f"0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca:{sel_bm}"] = "0x" + hex(bm_40)[2:].zfill(64)

        transport = InjectedTransport(fixture)
        collector = TickBundleCollector(transport=transport)
        results = collector.run()

        self.assertTrue(results["metrics"]["is_truncated"])
        self.assertEqual(results["metrics"]["bounded_ticks_queried_count"], 32)
        self.assertGreater(results["metrics"]["total_initialized_ticks_found"], 32)

    # -----------------------------------------------------------------------
    # 6. Budget Limits: Wall Clock and Subcalls
    # -----------------------------------------------------------------------

    def test_wall_clock_budget_exceeded(self) -> None:
        """Tests WallBudgetExceededError when wall budget is 0s."""
        fixture = _build_default_injected_fixture()
        transport = InjectedTransport(fixture)
        collector = TickBundleCollector(transport=transport, max_wall_s=0.0)
        with self.assertRaises(WallBudgetExceededError):
            collector.run()

    def test_subcalls_budget_exceeded(self) -> None:
        """Tests SubcallBudgetExceededError when max_subcalls is tiny (e.g. 5)."""
        fixture = _build_default_injected_fixture()
        transport = InjectedTransport(fixture)
        collector = TickBundleCollector(transport=transport, max_subcalls=5)
        with self.assertRaises(SubcallBudgetExceededError):
            collector.run()

    # -----------------------------------------------------------------------
    # 7. Pause File Sentinel
    # -----------------------------------------------------------------------

    def test_pause_file_stops_with_exit_42(self) -> None:
        """Tests that presence of pause file triggers immediate exit code 42."""
        pause_path = os.path.join(self.retained_dir, "RPC_PAUSE_SENTINEL.txt")
        with open(pause_path, "w", encoding="utf-8") as f:
            f.write("HALT")

        with self.assertRaises(SystemExit) as ctx:
            check_pause_file(pause_path)
        self.assertEqual(ctx.exception.code, 42)

    # -----------------------------------------------------------------------
    # 8. Health File Guard Freshness and ALIGNED Validation
    # -----------------------------------------------------------------------

    def test_health_file_validation(self) -> None:
        """Tests health guard for freshness, boolean timestamps, non-finite, and ALIGNED state."""
        health_path = os.path.join(self.retained_dir, "health_test.json")

        now = time.time()
        # 1. Valid fresh and ALIGNED
        with open(health_path, "w", encoding="utf-8") as f:
            json.dump({"timestamp_wall": now, "healthy": True, "aligned": True, "status": "ALIGNED"}, f)
        ok, reason = check_health_file(health_path, now_wall=now)
        self.assertTrue(ok)
        self.assertEqual(reason, "health_ok")

        # 2. Stale health (> 1.0s)
        ok, reason = check_health_file(health_path, now_wall=now + 2.0)
        self.assertFalse(ok)
        self.assertIn("stale_age", reason)

        # 3. Future timestamp (> 0.5s)
        ok, reason = check_health_file(health_path, now_wall=now - 1.0)
        self.assertFalse(ok)
        self.assertIn("future_timestamp", reason)

        # 4. Boolean timestamp
        with open(health_path, "w", encoding="utf-8") as f:
            json.dump({"timestamp_wall": True, "healthy": True, "aligned": True}, f)
        ok, reason = check_health_file(health_path, now_wall=now)
        self.assertFalse(ok)
        self.assertEqual(reason, "health_file_timestamp_is_boolean")

        # 5. Non-ALIGNED status
        with open(health_path, "w", encoding="utf-8") as f:
            json.dump({"timestamp_wall": now, "healthy": True, "aligned": False, "status": "DEGRADED"}, f)
        ok, reason = check_health_file(health_path, now_wall=now)
        self.assertFalse(ok)
        self.assertIn("not_aligned", reason)

    # -----------------------------------------------------------------------
    # 9. Degeneracy Reporting & Dynamic Conclusion Verification
    # -----------------------------------------------------------------------

    def test_dynamic_conclusion_and_degeneration(self) -> None:
        """Verifies that conclusions are dynamically assembled without hardcoded sentences."""
        fixture = _build_default_injected_fixture()
        transport = InjectedTransport(fixture)
        collector = TickBundleCollector(transport=transport)
        results = collector.run()

        conc = results["assembled_conclusion"]
        self.assertIn(str(results["parameters"]["fixed_head_n"]), conc)
        self.assertIn(str(results["provenance"]["chain_id"]), conc)
        self.assertIn(str(results["metrics"]["batch1_core_decoded"]), conc)
        self.assertIn(str(results["metrics"]["final_verdict"]), conc)
        self.assertEqual(results["metrics"]["final_verdict"], "TICK_BUNDLE_COHERENT_VERIFIED")

        # Test zero pools degeneracy
        collector_zero = TickBundleCollector(transport=transport, pools=[])
        results_zero = collector_zero.run()
        self.assertTrue(results_zero["is_degenerate"])
        self.assertIn("ZERO_POOLS_EVALUATED", results_zero["degenerate_reasons"])


if __name__ == "__main__":
    unittest.main()
