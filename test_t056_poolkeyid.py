#!/usr/bin/env python3
"""
Unit test suite for T056 Uniswap V4 PoolId Reconstruction.
Testing:
- ABI padding
- Sign extension for int24
- Boundary conditions (uint24, int24)
- Nonzero hook encoding
- Dynamic fee flag (0x800000)
- False float rejection
- Bool rejection
- Missing fields
- Merge conflicts preservation as UNKNOWN
- SHA3-256 vs Keccak-256 method differentiation
- Degeneracy handling
"""

import unittest
import hashlib
import os
import json
import tempfile
from tools.chain_census.t056_poolkeyid import (
    get_keccak256_backend,
    validate_ethereum_address,
    validate_uint24,
    validate_int24,
    encode_pool_key_abi,
    compute_v4_pool_id,
    evaluate_dataset_partition,
    merge_and_evaluate_union,
    assemble_verdict_sentences,
    check_source_attestation,
    KECCAK_EMPTY_STRING_HASH,
    NIST_SHA3_256_EMPTY_HASH,
)


class TestT056PoolId(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fn, cls.backend_name, cls.is_valid = get_keccak256_backend()
        assert cls.is_valid, f"Keccak256 backend invalid: {cls.backend_name}"
        cls.keccak_fn = staticmethod(fn)

    def test_keccak_test_vector(self):
        """Ethereum Keccak256 known empty string vector test."""
        digest = self.keccak_fn(b"").hex().lower()
        self.assertEqual(digest, KECCAK_EMPTY_STRING_HASH)

    def test_sha3_wrong_method(self):
        """Verifies hashlib.sha3_256 produces NIST hash, differing from Ethereum Keccak."""
        nist_hash = hashlib.sha3_256(b"").hexdigest().lower()
        eth_hash = self.keccak_fn(b"").hex().lower()
        self.assertEqual(nist_hash, NIST_SHA3_256_EMPTY_HASH)
        self.assertNotEqual(nist_hash, eth_hash)
        self.assertNotEqual(nist_hash, KECCAK_EMPTY_STRING_HASH)

    def test_abi_padding_and_length(self):
        """Verifies 160-byte length and 32-byte slot left-padding for address and uint24."""
        t0 = "0x0000000000000000000000000000000000000001"
        t1 = "0x0000000000000000000000000000000000000002"
        fee = 500
        ts = 10
        hooks = "0x0000000000000000000000000000000000000000"

        encoded, meta = encode_pool_key_abi(t0, t1, fee, ts, hooks)
        self.assertEqual(len(encoded), 160)

        # Slot 0: currency0 (12 zeros + 19 zeros + 0x01)
        self.assertEqual(encoded[0:12], b"\x00" * 12)
        self.assertEqual(encoded[12:32], bytes.fromhex(t0[2:]))

        # Slot 1: currency1 (12 zeros + 19 zeros + 0x02)
        self.assertEqual(encoded[32:44], b"\x00" * 12)
        self.assertEqual(encoded[44:64], bytes.fromhex(t1[2:]))

        # Slot 2: fee (29 zeros + 3 bytes fee)
        self.assertEqual(encoded[64:93], b"\x00" * 29)
        self.assertEqual(encoded[93:96], (500).to_bytes(3, "big"))

        # Slot 3: tickSpacing (31 zeros + 1 byte)
        self.assertEqual(encoded[96:127], b"\x00" * 31)
        self.assertEqual(encoded[127:128], b"\x0a")

        # Slot 4: hooks (32 zeros)
        self.assertEqual(encoded[128:160], b"\x00" * 32)

    def test_sign_extension_tick_spacing(self):
        """Verifies int24 negative tickSpacing sign-extends to 32 bytes of two's complement."""
        t0 = "0x0000000000000000000000000000000000000001"
        t1 = "0x0000000000000000000000000000000000000002"
        hooks = "0x0000000000000000000000000000000000000000"

        # Negative tickSpacing: -1 -> all 0xff
        encoded_neg1, _ = encode_pool_key_abi(t0, t1, 3000, -1, hooks)
        slot_ts_neg1 = encoded_neg1[96:128]
        self.assertEqual(slot_ts_neg1, b"\xff" * 32)

        # Negative tickSpacing: -60
        encoded_neg60, _ = encode_pool_key_abi(t0, t1, 3000, -60, hooks)
        slot_ts_neg60 = encoded_neg60[96:128]
        expected_neg60 = (-60).to_bytes(32, "big", signed=True)
        self.assertEqual(slot_ts_neg60, expected_neg60)
        self.assertEqual(slot_ts_neg60[0:31], b"\xff" * 31)

        # Min int24: -8388608
        encoded_min, _ = encode_pool_key_abi(t0, t1, 3000, -8388608, hooks)
        slot_ts_min = encoded_min[96:128]
        self.assertEqual(slot_ts_min, (-8388608).to_bytes(32, "big", signed=True))

    def test_boundary_conditions(self):
        """Verifies boundary limits for fee (uint24) and tickSpacing (int24)."""
        t0 = "0x0000000000000000000000000000000000000001"
        t1 = "0x0000000000000000000000000000000000000002"
        hooks = "0x0000000000000000000000000000000000000000"

        # Fee: min 0, max 16777215
        encode_pool_key_abi(t0, t1, 0, 10, hooks)
        encode_pool_key_abi(t0, t1, 16777215, 10, hooks)
        with self.assertRaises(ValueError):
            encode_pool_key_abi(t0, t1, -1, 10, hooks)
        with self.assertRaises(ValueError):
            encode_pool_key_abi(t0, t1, 16777216, 10, hooks)

        # TickSpacing: min -8388608, max 8388607
        encode_pool_key_abi(t0, t1, 100, -8388608, hooks)
        encode_pool_key_abi(t0, t1, 100, 8388607, hooks)
        with self.assertRaises(ValueError):
            encode_pool_key_abi(t0, t1, 100, -8388609, hooks)
        with self.assertRaises(ValueError):
            encode_pool_key_abi(t0, t1, 100, 8388608, hooks)

    def test_nonzero_hook(self):
        """Verifies nonzero hooks address encoding."""
        t0 = "0x0000000000000000000000000000000000000001"
        t1 = "0x0000000000000000000000000000000000000002"
        hook_addr = "0x1234567890123456789012345678901234567890"

        encoded, meta = encode_pool_key_abi(t0, t1, 3000, 60, hook_addr)
        self.assertTrue(meta["has_hooks"])
        slot_hooks = encoded[128:160]
        self.assertEqual(slot_hooks[0:12], b"\x00" * 12)
        self.assertEqual(slot_hooks[12:32], bytes.fromhex(hook_addr[2:]))

    def test_dynamic_fee_flag(self):
        """Verifies dynamic fee detection when highest bit (0x800000) is set."""
        t0 = "0x0000000000000000000000000000000000000001"
        t1 = "0x0000000000000000000000000000000000000002"
        hooks = "0x0000000000000000000000000000000000000000"

        dynamic_fee = 0x800000  # 8388608
        _, meta_dyn = encode_pool_key_abi(t0, t1, dynamic_fee, 60, hooks)
        self.assertTrue(meta_dyn["is_dynamic_fee"])

        static_fee = 3000
        _, meta_static = encode_pool_key_abi(t0, t1, static_fee, 60, hooks)
        self.assertFalse(meta_static["is_dynamic_fee"])

    def test_false_float_rejection(self):
        """Rejects float values for fee and tick spacing to prevent false precision."""
        t0 = "0x0000000000000000000000000000000000000001"
        t1 = "0x0000000000000000000000000000000000000002"
        hooks = "0x0000000000000000000000000000000000000000"

        with self.assertRaises(ValueError):
            encode_pool_key_abi(t0, t1, 3000.0, 60, hooks)
        with self.assertRaises(ValueError):
            encode_pool_key_abi(t0, t1, 3000, 60.0, hooks)

    def test_bool_rejection(self):
        """Strictly rejects bool instances for all fields."""
        t0 = "0x0000000000000000000000000000000000000001"
        t1 = "0x0000000000000000000000000000000000000002"
        hooks = "0x0000000000000000000000000000000000000000"

        with self.assertRaises(ValueError):
            validate_uint24(True, "fee")
        with self.assertRaises(ValueError):
            validate_int24(False, "tickSpacing")
        with self.assertRaises(ValueError):
            validate_ethereum_address(True, "currency0")

    def test_token_ordering(self):
        """Rejects inverted or equal token ordering (currency0 >= currency1)."""
        t_low = "0x0000000000000000000000000000000000000001"
        t_high = "0x0000000000000000000000000000000000000002"
        hooks = "0x0000000000000000000000000000000000000000"

        # Equal
        with self.assertRaises(ValueError):
            encode_pool_key_abi(t_low, t_low, 3000, 60, hooks)

        # Inverted
        with self.assertRaises(ValueError):
            encode_pool_key_abi(t_high, t_low, 3000, 60, hooks)

    def test_missing_fields_partition(self):
        """Partitions record missing required fields into 'missing' partition."""
        record = {
            "is_v4": True,
            "pool": "0x1234",
            "token0": "0x0000000000000000000000000000000000000001",
            # missing token1, fee, tick_spacing
        }
        res = evaluate_dataset_partition({"p1": record}, self.keccak_fn, "test_missing")
        self.assertEqual(res["n_missing"], 1)
        self.assertEqual(res["n_match"], 0)

    def test_invalid_fields_partition(self):
        """Partitions record with invalid hex address into 'invalid' partition."""
        record = {
            "is_v4": True,
            "pool": "0x1234",
            "token0": "0xinvalidaddress",
            "token1": "0x0000000000000000000000000000000000000002",
            "fee": 3000,
            "tick_spacing": 60,
        }
        res = evaluate_dataset_partition({"p1": record}, self.keccak_fn, "test_invalid")
        self.assertEqual(res["n_invalid"], 1)
        self.assertEqual(res["n_match"], 0)

    def test_merge_conflicts_kept_unknown(self):
        """Conflicting field values between formal and focus are preserved as UNKNOWN_CONFLICT."""
        p_id = "0x000f9b9d0abc961a3883c1ba9476e78dacf6da67de1629fe511ce132a8fcbc50"
        formal_pools = {
            p_id: {
                "is_v4": True,
                "token0": "0x0000000000000000000000000000000000000001",
                "token1": "0x0000000000000000000000000000000000000002",
                "fee": 3000,
                "tick_spacing": 60,
                "hooks": "0x0000000000000000000000000000000000000000",
            }
        }
        focus_pools = {
            p_id: {
                "is_v4": True,
                "token0": "0x0000000000000000000000000000000000000001",
                "token1": "0x0000000000000000000000000000000000000002",
                "fee": 500,  # Conflict with 3000
                "tick_spacing": 60,
                "hooks": "0x0000000000000000000000000000000000000000",
            }
        }

        res = merge_and_evaluate_union(formal_pools, focus_pools, self.keccak_fn)
        self.assertEqual(res["conflicts_count"], 1)
        self.assertEqual(res["common_keys_count"], 1)
        # Because fee became 'UNKNOWN_CONFLICT', it cannot be computed and is partitioned to invalid
        self.assertEqual(res["n_invalid"], 1)

    def test_degeneracy_self_check(self):
        """Verifies degeneracy is detected and reported when evaluated records count is 0."""
        res = evaluate_dataset_partition({}, self.keccak_fn, "empty")
        self.assertTrue(res["is_degenerate"])
        self.assertEqual(res["match_rate"], 0.0)


if __name__ == "__main__":
    unittest.main()
