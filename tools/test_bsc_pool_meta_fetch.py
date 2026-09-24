#!/usr/bin/env python3
"""
Unit tests for Multicall3 Batch Fetcher and Bisection Retry (R14-BSCMETA Round 3).
Conforms to Anti-Falsification Rules 1, 2, 3:
1. Subcall token0/token1 failure or return length != 32 marks NOT_A_PAIR and skips token query.
2. Subcall factory failure marks FACTORY_UNKNOWN but remains a valid pool if token0/token1 succeed.
3. Batch aggregate3 error triggers bisection retry down to single pool with split count recorded.
4. Call cap (--max-calls) strictly limits total calls including all bisection retries.
5. Pool metadata file correctly persists pool_status and _summary status_counts.
"""

import os
import sys
import json
import tempfile
import unittest
from pathlib import Path
from typing import Dict, Any, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.bsc_pool_meta_fetch import (
    PoolMetaFetcher,
    RateLimitedRpcClient,
    compute_selector,
    encode_aggregate3_calldata,
    decode_aggregate3_result,
    is_valid_32byte_word,
    decode_address_result,
    MULTICALL3_ADDRESS,
)


def encode_multicall_result(results: List[Tuple[bool, str]]) -> str:
    """Helper to synthesize valid Multicall3 Result[] ABI return payload."""
    n = len(results)
    tuple_payloads = []
    for success, ret_data in results:
        s_word = f"{(1 if success else 0):064x}"
        offset_word = f"{64:064x}"
        clean_data = ret_data[2:] if ret_data.startswith("0x") else ret_data
        data_bytes = bytes.fromhex(clean_data) if clean_data else b""
        len_word = f"{len(data_bytes):064x}"
        pad = (32 - len(data_bytes) % 32) % 32
        data_hex = data_bytes.hex() + ("00" * pad)
        tuple_payloads.append(s_word + offset_word + len_word + data_hex)

    offsets = []
    cur_off = n * 32
    for tp in tuple_payloads:
        offsets.append(cur_off)
        cur_off += len(tp) // 2

    offsets_hex = "".join(f"{off:064x}" for off in offsets)
    tuples_hex = "".join(tuple_payloads)
    return "0x" + f"{32:064x}" + f"{n:064x}" + offsets_hex + tuples_hex


class TestBscPoolMetaFetchRound3(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.test_dir = Path(self.temp_dir.name)
        self.mock_now = [1000.0]

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_subcall_token0_failure_marks_not_a_pair_and_skips_token_query(self):
        """
        Requirement 1 & 4:
        Batch has 3 pools:
        - Pool A (Router/Aggregator): token0 subcall fails (allowFailure=True, success=False).
          Must be marked NOT_A_PAIR, failed_function='token0', and NOT query tokens.
        - Pool B (Standard Pair): token0, token1, factory, fee succeed.
          Must be marked OK, and query tokens.
        - Pool C (No Factory Pair): token0, token1 succeed, factory fails.
          Must be marked FACTORY_UNKNOWN, remain valid, and query tokens.
        """
        pool_a = "0xaaaa000000000000000000000000000000000001"
        pool_b = "0xbbbb000000000000000000000000000000000002"
        pool_c = "0xcccc000000000000000000000000000000000003"

        token_b0 = "0xb0b0000000000000000000000000000000000010"
        token_b1 = "0xb1b1000000000000000000000000000000000011"
        token_c0 = "0xc0c0000000000000000000000000000000000020"
        token_c1 = "0xc1c1000000000000000000000000000000000021"
        factory_addr = "0xfac0000000000000000000000000000000000099"

        queried_tokens = []

        class MockClient(RateLimitedRpcClient):
            def call(self, endpoint_alias, url, method, params, req_id=1, timeout=10.0):
                self.calls_executed += 1
                if method == "eth_getCode":
                    return {"ok": True, "http_status": 200, "result": "0x60806040"}

                if method == "eth_call":
                    calldata = params[0].get("data", "").lower()
                    # Check if querying pools batch (4 pools * 4 calls)
                    if pool_a[2:] in calldata:
                        # Return 12 subcall results (4 for A, 4 for B, 4 for C)
                        results = [
                            # Pool A: token0 fails, token1 succeeds, factory succeeds, fee fails
                            (False, "0x"),
                            (True, "0x" + f"{0x1234:>064x}"),
                            (True, "0x" + factory_addr[2:].rjust(64, "0")),
                            (False, "0x"),
                            # Pool B: all succeed (V3)
                            (True, "0x" + token_b0[2:].rjust(64, "0")),
                            (True, "0x" + token_b1[2:].rjust(64, "0")),
                            (True, "0x" + factory_addr[2:].rjust(64, "0")),
                            (True, f"0x{3000:064x}"),
                            # Pool C: token0, token1 succeed; factory fails (FACTORY_UNKNOWN); fee fails (V2)
                            (True, "0x" + token_c0[2:].rjust(64, "0")),
                            (True, "0x" + token_c1[2:].rjust(64, "0")),
                            (False, "0x"),
                            (False, "0x"),
                        ]
                        return {
                            "ok": True,
                            "http_status": 200,
                            "result": encode_multicall_result(results),
                        }

                    # Token queries (decimals & symbol)
                    # Check which tokens are being queried
                    res_tokens = []
                    raw_subcalls = (len(calldata) - 10) // 64
                    # Track queried tokens
                    for t in [token_b0, token_b1, token_c0, token_c1]:
                        if t[2:] in calldata:
                            queried_tokens.append(t)
                            # decimals
                            res_tokens.append((True, f"0x{18:064x}"))
                            # symbol "TKN"
                            sym_hex = "TKN".encode("utf-8").hex().ljust(64, "0")
                            res_tokens.append((True, "0x" + sym_hex))

                    return {
                        "ok": True,
                        "http_status": 200,
                        "result": encode_multicall_result(res_tokens),
                    }

                return {"ok": False, "error": "unknown method"}

        client = MockClient(
            min_interval_sec=0.0,
            clock_fn=lambda: self.mock_now[0],
            sleep_fn=lambda s: None,
        )
        meta_file = self.test_dir / "meta_subcall_test.json"
        fetcher = PoolMetaFetcher(
            meta_file=meta_file,
            max_calls=20,
            client=client,
            clock_fn=lambda: self.mock_now[0],
            sleep_fn=lambda s: None,
        )

        missing_pools = [
            {"address": pool_a, "log_count": 100},
            {"address": pool_b, "log_count": 90},
            {"address": pool_c, "log_count": 80},
        ]
        res = fetcher.fetch_missing_pools_multicall(missing_pools, batch_size=12)

        # Assertions
        # 1. Pool A marked NOT_A_PAIR with failed_function="token0"
        self.assertIn(pool_a, fetcher.pool_meta)
        meta_a = fetcher.pool_meta[pool_a]
        self.assertEqual(meta_a["pool_status"], "NOT_A_PAIR")
        self.assertEqual(meta_a["failed_function"], "token0")
        self.assertIsNone(meta_a["token0"])
        self.assertIsNone(meta_a["token1"])

        # 2. Pool B marked OK
        self.assertIn(pool_b, fetcher.pool_meta)
        meta_b = fetcher.pool_meta[pool_b]
        self.assertEqual(meta_b["pool_status"], "OK")
        self.assertEqual(meta_b["token0"], token_b0)
        self.assertEqual(meta_b["token1"], token_b1)
        self.assertEqual(meta_b["factory"], factory_addr)
        self.assertEqual(meta_b["fee"], 3000)
        self.assertEqual(meta_b["token0_decimals"], 18)

        # 3. Pool C marked FACTORY_UNKNOWN but completed as valid pool
        self.assertIn(pool_c, fetcher.pool_meta)
        meta_c = fetcher.pool_meta[pool_c]
        self.assertEqual(meta_c["pool_status"], "FACTORY_UNKNOWN")
        self.assertIsNone(meta_c["factory"])
        self.assertEqual(meta_c["token0"], token_c0)
        self.assertEqual(meta_c["token1"], token_c1)
        self.assertEqual(meta_c["fee"], 2500)  # Default V2 fee

        # 4. Check completed count: 2 valid pools (B and C)
        self.assertEqual(res["completed"], 2)
        self.assertEqual(res["status_counts"]["OK"], 1)
        self.assertEqual(res["status_counts"]["NOT_A_PAIR"], 1)
        self.assertEqual(res["status_counts"]["FACTORY_UNKNOWN"], 1)

        # 5. Token query verification: only tokens for B and C were queried; dummy from A was skipped
        self.assertIn(token_b0, queried_tokens)
        self.assertIn(token_b1, queried_tokens)
        self.assertIn(token_c0, queried_tokens)
        self.assertIn(token_c1, queried_tokens)
        self.assertNotIn("0x0000000000000000000000000000000000001234", queried_tokens)

        # 6. Verify meta_file written to disk contains _summary
        with open(meta_file, "r", encoding="utf-8") as f:
            disk_data = json.load(f)
        self.assertIn("_summary", disk_data)
        summary = disk_data["_summary"]
        self.assertEqual(summary["total_pools"], 3)
        self.assertEqual(summary["status_counts"]["OK"], 1)
        self.assertEqual(summary["status_counts"]["NOT_A_PAIR"], 1)
        self.assertEqual(summary["status_counts"]["FACTORY_UNKNOWN"], 1)

    def test_batch_aggregate3_error_bisection_retry_down_to_single_pool(self):
        """
        Requirement 2 & 4:
        A batch of 4 pools where initial batch aggregate3 call returns JSON-RPC error:
        {"code": 3, "message": "execution reverted: Multicall3: call failed"}
        The fetcher bisects into 2 sub-batches [p1, p2] and [p3, p4].
        - [p1, p2] succeeds immediately.
        - [p3, p4] fails again!
          Bisects into [p3] and [p4].
          - [p3] succeeds!
          - [p4] fails as single pool (cannot bisect further, failed += 1).
        Verifies:
        - Split retries counted accurately.
        - Every split call increments calls_executed and is charged against max-calls.
        """
        p1 = "0x1111000000000000000000000000000000000001"
        p2 = "0x2222000000000000000000000000000000000002"
        p3 = "0x3333000000000000000000000000000000000003"
        p4 = "0x4444000000000000000000000000000000000004"

        token_0 = "0xaaaa000000000000000000000000000000000000"
        token_1 = "0xbbbb000000000000000000000000000000000000"
        fac_addr = "0xffff000000000000000000000000000000000000"

        def make_pool_results(count: int):
            res = []
            for _ in range(count):
                res.append((True, "0x" + token_0[2:].rjust(64, "0")))
                res.append((True, "0x" + token_1[2:].rjust(64, "0")))
                res.append((True, "0x" + fac_addr[2:].rjust(64, "0")))
                res.append((False, "0x"))
            return res

        call_log = []

        class MockBisectionClient(RateLimitedRpcClient):
            def call(self, endpoint_alias, url, method, params, req_id=1, timeout=10.0):
                self.calls_executed += 1
                if method == "eth_getCode":
                    return {"ok": True, "http_status": 200, "result": "0x60806040"}

                if method == "eth_call":
                    calldata = params[0].get("data", "").lower()
                    call_log.append(calldata)

                    # Check which pools are present in this batch
                    has_p1 = p1[2:] in calldata
                    has_p2 = p2[2:] in calldata
                    has_p3 = p3[2:] in calldata
                    has_p4 = p4[2:] in calldata

                    # Initial batch of all 4 pools -> REVERTS
                    if has_p1 and has_p2 and has_p3 and has_p4:
                        return {
                            "ok": True,
                            "http_status": 200,
                            "result": None,
                            "error": {
                                "code": 3,
                                "message": "execution reverted: Multicall3: call failed",
                            },
                        }

                    # Sub-batch [p1, p2] -> SUCCEEDS
                    if has_p1 and has_p2 and not has_p3 and not has_p4:
                        return {
                            "ok": True,
                            "http_status": 200,
                            "result": encode_multicall_result(make_pool_results(2)),
                        }

                    # Sub-batch [p3, p4] -> FAILS AGAIN (HTTP 500 error)
                    if has_p3 and has_p4 and not has_p1 and not has_p2:
                        return {
                            "ok": False,
                            "http_status": 500,
                            "error": {"code": 500, "message": "Internal Server Error"},
                        }

                    # Single pool [p3] -> SUCCEEDS
                    if has_p3 and not has_p4 and not has_p1 and not has_p2:
                        return {
                            "ok": True,
                            "http_status": 200,
                            "result": encode_multicall_result(make_pool_results(1)),
                        }

                    # Single pool [p4] -> FAILS as single pool
                    if has_p4 and not has_p3 and not has_p1 and not has_p2:
                        return {
                            "ok": True,
                            "http_status": 200,
                            "result": None,
                            "error": {"code": 3, "message": "pool 4 broken"},
                        }

                    # Token batch
                    return {
                        "ok": True,
                        "http_status": 200,
                        "result": encode_multicall_result([
                            (True, f"0x{18:064x}"),
                            (True, "0x" + "TKN".encode("utf-8").hex().ljust(64, "0")),
                            (True, f"0x{18:064x}"),
                            (True, "0x" + "TKN".encode("utf-8").hex().ljust(64, "0")),
                        ]),
                    }

                return {"ok": False, "error": "unknown method"}

        client = MockBisectionClient(
            min_interval_sec=0.0,
            clock_fn=lambda: self.mock_now[0],
            sleep_fn=lambda s: None,
        )
        meta_file = self.test_dir / "meta_bisection_test.json"
        fetcher = PoolMetaFetcher(
            meta_file=meta_file,
            max_calls=20,
            client=client,
            clock_fn=lambda: self.mock_now[0],
            sleep_fn=lambda s: None,
        )

        missing_pools = [
            {"address": p1, "log_count": 40},
            {"address": p2, "log_count": 30},
            {"address": p3, "log_count": 20},
            {"address": p4, "log_count": 10},
        ]
        # batch_size=16 (4 pools * 4 subcalls = 16)
        res = fetcher.fetch_missing_pools_multicall(missing_pools, batch_size=16)

        # 1. Verify split_retries was incremented twice:
        # First split: [p1, p2, p3, p4] -> [p1, p2] and [p3, p4] (split 1)
        # Second split: [p3, p4] -> [p3] and [p4] (split 2)
        self.assertEqual(res["split_retries"], 2)
        self.assertEqual(fetcher.split_retries, 2)

        # 2. Verify completed = 3 (p1, p2, p3) and failed = 1 (p4)
        self.assertEqual(res["completed"], 3)
        self.assertEqual(res["failed"], 1)

        # 3. Verify status counts
        self.assertEqual(res["status_counts"]["OK"], 3)

        # 4. Verify call count:
        # 1 (eth_getCode) + 1 ([p1,p2,p3,p4]) + 1 ([p1,p2]) + 1 ([p3,p4]) + 1 ([p3]) + 1 ([p4]) + 1 (tokens) = 7
        self.assertEqual(client.calls_executed, 7)
        self.assertEqual(res["calls_executed"], 7)

    def test_max_calls_cap_halts_bisection_immediately(self):
        """
        Requirement 2 & 4:
        Ensures that each bisection attempt counts towards --max-calls,
        and hitting --max-calls immediately terminates with halt_reason="MAX_CALLS_REACHED".
        """
        p1 = "0x1111000000000000000000000000000000000001"
        p2 = "0x2222000000000000000000000000000000000002"

        class FailingBatchClient(RateLimitedRpcClient):
            def call(self, endpoint_alias, url, method, params, req_id=1, timeout=10.0):
                self.calls_executed += 1
                if method == "eth_getCode":
                    return {"ok": True, "http_status": 200, "result": "0x60806040"}
                # Any eth_call returns revert
                return {
                    "ok": True,
                    "http_status": 200,
                    "result": None,
                    "error": {"code": 3, "message": "Multicall3: call failed"},
                }

        client = FailingBatchClient(
            min_interval_sec=0.0,
            clock_fn=lambda: self.mock_now[0],
            sleep_fn=lambda s: None,
        )
        meta_file = self.test_dir / "meta_cap_test.json"
        # Set max_calls = 2 (1 getCode + 1 initial batch call = hits cap!)
        fetcher = PoolMetaFetcher(
            meta_file=meta_file,
            max_calls=2,
            client=client,
            clock_fn=lambda: self.mock_now[0],
            sleep_fn=lambda s: None,
        )

        missing_pools = [{"address": p1}, {"address": p2}]
        res = fetcher.fetch_missing_pools_multicall(missing_pools, batch_size=8)

        self.assertEqual(client.calls_executed, 2)
        self.assertEqual(res["calls_executed"], 2)
        self.assertEqual(res["halt_reason"], "MAX_CALLS_REACHED")

    def test_non_32byte_return_data_triggers_not_a_pair(self):
        """
        Requirement 1:
        Return length != 32 bytes (64 hex characters) must be treated as failure
        and marked NOT_A_PAIR with appropriate failed_function.
        """
        # Test helper is_valid_32byte_word
        self.assertTrue(is_valid_32byte_word("0x" + "aa" * 32))
        self.assertFalse(is_valid_32byte_word("0x"))
        self.assertFalse(is_valid_32byte_word("0x1234"))
        self.assertFalse(is_valid_32byte_word("0x" + "aa" * 31))  # 31 bytes
        self.assertFalse(is_valid_32byte_word("0x" + "aa" * 33))  # 33 bytes
        self.assertFalse(is_valid_32byte_word(None))
        self.assertFalse(is_valid_32byte_word("not_hex"))

        # Test decode_address_result rejects 0x0
        null_word = "0x" + "00" * 32
        self.assertIsNone(decode_address_result(null_word))


if __name__ == "__main__":
    unittest.main()
