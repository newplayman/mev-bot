#!/usr/bin/env python3
"""test_t010_coherent_probe.py: offline unit & integration tests for t010_coherent_probe.py.

Safety requirements:
- No network/RPC/SSH/HTTP/browser execution.
- No deleting ANY files (no unlink, rmtree, remove, TemporaryDirectory cleanup).
- External fixtures created via mkdtemp and retained.
- Full test coverage of:
  1. Duplicate, missing, or mismatched response IDs
  2. Unsupported EIP-1898 hashref (fails to UNKNOWN with no fallback)
  3. Header numbers / hash mismatch on recheck
  4. Stale health / pause file guard behavior
  5. Static integer decoding, sign extension, bounds, token order
  6. End-to-end coherent verification with dynamic assembly
"""
from __future__ import annotations

import json
import math
import os
import sys
import tempfile
import time
import unittest

from ops.tri3.t010_coherent_probe import (
    ALLOWED_RPC_URL,
    CALL_FIELDS_ORDER,
    DEFAULT_V3_POOLS,
    MAX_RPC_SUBCALLS,
    V3_SELECTORS,
    CoherentRpcClient,
    GuardViolationError,
    SubcallBudgetExceededError,
    UnhealthyFailClosedError,
    WallBudgetExceededError,
    check_health_file,
    check_pause_file,
    decode_v3_address,
    decode_v3_fee,
    decode_v3_liquidity,
    decode_v3_slot0,
    decode_v3_tick_spacing,
    run_coherent_probe,
)

# Shared external fixtures directory created without cleanup
EXTERNAL_FIXTURE_DIR = tempfile.mkdtemp(prefix="t010_fixtures_")


def create_retained_file(filename: str, content: str) -> str:
    path = os.path.join(EXTERNAL_FIXTURE_DIR, filename)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    return path


def encode_word_uint(val: int) -> str:
    return f"{val:064x}"


def encode_word_int24(val: int) -> str:
    if val < 0:
        val = (1 << 256) + val
    return f"{val:064x}"


def encode_word_address(addr: str) -> str:
    clean = addr.lower().replace("0x", "")
    return "0" * 24 + clean


def make_slot0_hex(
    sqrt_price: int = 1532490000000000000000000000,
    tick: int = -20050,
    obs_idx: int = 42,
    obs_card: int = 100,
    obs_card_next: int = 100,
    fee_proto: int = 0,
    unlocked: int = 1,
) -> str:
    return "0x" + "".join([
        encode_word_uint(sqrt_price),
        encode_word_int24(tick),
        encode_word_uint(obs_idx),
        encode_word_uint(obs_card),
        encode_word_uint(obs_card_next),
        encode_word_uint(fee_proto),
        encode_word_uint(unlocked),
    ])


class TestDecodingAndBounds(unittest.TestCase):
    """Tests static ABI decoders, sign extension, bounds, and order validation."""

    def test_slot0_decoding_and_sign_extension(self):
        # Negative tick
        hex_data = make_slot0_hex(sqrt_price=1000, tick=-12345, unlocked=1)
        res = decode_v3_slot0(hex_data)
        self.assertEqual(res["sqrtPriceX96"], 1000)
        self.assertEqual(res["tick"], -12345)
        self.assertTrue(res["unlocked"])

        # Positive tick
        hex_pos = make_slot0_hex(sqrt_price=2000, tick=54321, unlocked=0)
        res_pos = decode_v3_slot0(hex_pos)
        self.assertEqual(res_pos["tick"], 54321)
        self.assertFalse(res_pos["unlocked"])

        # Invalid length
        with self.assertRaises(ValueError):
            decode_v3_slot0("0x1234")

        # Invalid unlocked byte
        bad_unlocked = make_slot0_hex(unlocked=2)
        with self.assertRaises(ValueError):
            decode_v3_slot0(bad_unlocked)

    def test_liquidity_decoding(self):
        val = 9876543210123456789
        raw = "0x" + encode_word_uint(val)
        self.assertEqual(decode_v3_liquidity(raw), val)

        # uint128 overflow
        overflow = "0x" + encode_word_uint(1 << 129)
        with self.assertRaises(ValueError):
            decode_v3_liquidity(overflow)

    def test_fee_decoding(self):
        self.assertEqual(decode_v3_fee("0x" + encode_word_uint(500)), 500)
        self.assertEqual(decode_v3_fee("0x" + encode_word_uint(3000)), 3000)
        # uint24 overflow
        with self.assertRaises(ValueError):
            decode_v3_fee("0x" + encode_word_uint(1 << 25))

    def test_tick_spacing_decoding(self):
        self.assertEqual(decode_v3_tick_spacing("0x" + encode_word_uint(60)), 60)
        self.assertEqual(decode_v3_tick_spacing("0x" + encode_word_int24(-10)), -10)

    def test_address_decoding(self):
        addr = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
        raw = "0x" + encode_word_address(addr)
        self.assertEqual(decode_v3_address(raw), addr)

        # Zero address rejected
        zero_raw = "0x" + encode_word_address("0x0000000000000000000000000000000000000000")
        with self.assertRaises(ValueError):
            decode_v3_address(zero_raw)


class TestGuardsAndSafety(unittest.TestCase):
    """Tests health guards, pause file, and client parameter bounds."""

    def test_pause_file_detection_exits(self):
        pause_path = create_retained_file("test.pause", "PAUSE")
        with self.assertRaises(SystemExit) as ctx:
            check_pause_file(pause_path)
        self.assertEqual(ctx.exception.code, 42)

    def test_health_file_checks(self):
        # Missing file
        healthy, reason = check_health_file("/tmp/nonexistent_health_file_12345.json")
        self.assertFalse(healthy)
        self.assertEqual(reason, "health_file_not_found")

        # Stale health file (> 1.0s)
        stale_path = create_retained_file(
            "health_stale.json",
            json.dumps({"timestamp": time.time() - 2.5, "healthy": True}),
        )
        healthy, reason = check_health_file(stale_path)
        self.assertFalse(healthy)
        self.assertIn("health_file_stale_age", reason)

        # Boolean timestamp rejected
        bool_path = create_retained_file(
            "health_bool.json",
            json.dumps({"timestamp": True, "healthy": True}),
        )
        healthy, reason = check_health_file(bool_path)
        self.assertFalse(healthy)
        self.assertEqual(reason, "health_file_timestamp_is_boolean")

        # NaN timestamp rejected
        nan_path = create_retained_file(
            "health_nan.json",
            json.dumps({"timestamp": "NaN", "healthy": True}),
        )
        healthy, reason = check_health_file(nan_path)
        self.assertFalse(healthy)
        self.assertIn("health_file_timestamp_non_finite", reason)

        # Future timestamp rejected (> 0.5s ahead)
        future_path = create_retained_file(
            "health_future.json",
            json.dumps({"timestamp": time.time() + 10.0, "healthy": True}),
        )
        healthy, reason = check_health_file(future_path)
        self.assertFalse(healthy)
        self.assertIn("health_file_future_timestamp_ahead", reason)

        # Unhealthy status rejected
        unhealthy_path = create_retained_file(
            "health_unhealthy.json",
            json.dumps({"timestamp": time.time(), "healthy": False, "status": "lagging"}),
        )
        healthy, reason = check_health_file(unhealthy_path)
        self.assertFalse(healthy)
        self.assertIn("health_status_not_healthy", reason)

        # Fresh and healthy succeeds
        valid_path = create_retained_file(
            "health_ok.json",
            json.dumps({"timestamp": time.time(), "healthy": True, "fail_closed": False}),
        )
        healthy, reason = check_health_file(valid_path)
        self.assertTrue(healthy)
        self.assertEqual(reason, "health_ok")

    def test_client_guard_violations(self):
        health_path = create_retained_file("h_client.json", json.dumps({"timestamp": time.time(), "healthy": True}))
        pause_path = os.path.join(EXTERNAL_FIXTURE_DIR, "nonexistent.pause")

        # Disallow non-18600 URL
        with self.assertRaises(GuardViolationError):
            CoherentRpcClient(
                rpc_url="http://127.0.0.1:8545",
                pause_file=pause_path,
                health_file=health_path,
            )

        # Disallow empty health / pause path
        with self.assertRaises(GuardViolationError):
            CoherentRpcClient(rpc_url=ALLOWED_RPC_URL, pause_file="", health_file=health_path)


class TestBatchDispatchAndResponses(unittest.TestCase):
    """Tests RPC batch request ID validation, subcall limits, and state overrides guard."""

    def setUp(self):
        self.health_path = create_retained_file(
            f"health_{time.time()}.json",
            json.dumps({"timestamp": time.time(), "healthy": True}),
        )
        self.pause_path = os.path.join(EXTERNAL_FIXTURE_DIR, f"pause_{time.time()}.pause")

    def test_subcall_budget_exceeded(self):
        client = CoherentRpcClient(
            pause_file=self.pause_path,
            health_file=self.health_path,
            transport_fn=lambda url, body, to: b"[]",
        )
        client.subcalls_count = 15
        # Attempting batch of 6 subcalls (15 + 6 = 21 > 20)
        with self.assertRaises(SubcallBudgetExceededError):
            client.batch_eth_call([
                {
                    "id": i,
                    "to": DEFAULT_V3_POOLS[0],
                    "data": "0x3850c7bd",
                    "block_ref": {"blockHash": "0x" + "1" * 64, "requireCanonical": True},
                }
                for i in range(1, 7)
            ])

    def test_batch_id_deduplication_and_missing_handling(self):
        # Transport returns missing response for ID 2 and duplicate for ID 1
        fake_responses = [
            {"id": 1, "result": "0x" + "0" * 64},
            {"id": 1, "result": "0x" + "0" * 64},  # duplicate
        ]

        client = CoherentRpcClient(
            pause_file=self.pause_path,
            health_file=self.health_path,
            transport_fn=lambda url, body, to: json.dumps(fake_responses).encode("utf-8"),
        )

        requests = [
            {
                "id": 1,
                "to": DEFAULT_V3_POOLS[0],
                "data": "0x3850c7bd",
                "block_ref": {"blockHash": "0x" + "a" * 64, "requireCanonical": True},
            },
            {
                "id": 2,
                "to": DEFAULT_V3_POOLS[0],
                "data": "0x1a686502",
                "block_ref": {"blockHash": "0x" + "a" * 64, "requireCanonical": True},
            },
        ]

        sorted_res, meta = client.batch_eth_call(requests)
        self.assertEqual(meta["status"], "ID_VALIDATION_FAILED")
        self.assertIn(1, meta["duplicate_response_ids"])
        self.assertIn(2, meta["missing_response_ids"])
        self.assertEqual(len(sorted_res), 2)
        self.assertEqual(sorted_res[1]["error"]["message"], "missing_response_id")


class TestCoherenceProbeWorkflow(unittest.TestCase):
    """Tests full probe workflow under simulated network conditions (all offline mocks)."""

    def setUp(self):
        self.health_path = create_retained_file(
            f"health_probe_{time.time()}.json",
            json.dumps({"timestamp": time.time(), "healthy": True}),
        )
        self.pause_path = os.path.join(EXTERNAL_FIXTURE_DIR, f"pause_probe_{time.time()}.pause")

    def _build_mock_transport(self, batch_responses_builder=None, recheck_hash=None):
        fixed_n = 82751134
        initial_hash = "0x8160803b1c4a387a5372c0053b0173826873884b7b059cad7a5da1c41ecf0859"

        def mock_transport(url: str, body: bytes, timeout: float) -> bytes:
            payload = json.loads(body.decode("utf-8"))

            if isinstance(payload, list):
                # Batch eth_call request
                if batch_responses_builder:
                    return json.dumps(batch_responses_builder(payload)).encode("utf-8")
                # Default coherent batch response builder
                resps = []
                for item in payload:
                    call_id = item["id"]
                    # Determine pool and field from index
                    pool_idx = (call_id - 1) // 6
                    field_idx = (call_id - 1) % 6
                    field = CALL_FIELDS_ORDER[field_idx]

                    if field == "slot0":
                        raw_val = make_slot0_hex(sqrt_price=1000000, tick=-1500)
                    elif field == "liquidity":
                        raw_val = "0x" + encode_word_uint(5000000000)
                    elif field == "fee":
                        raw_val = "0x" + encode_word_uint(3000)
                    elif field == "tickSpacing":
                        raw_val = "0x" + encode_word_uint(60)
                    elif field == "token0":
                        raw_val = "0x" + encode_word_address("0x1111111111111111111111111111111111111111")
                    elif field == "token1":
                        raw_val = "0x" + encode_word_address("0x2222222222222222222222222222222222222222")
                    else:
                        raw_val = "0x" + "0" * 64

                    resps.append({"jsonrpc": "2.0", "id": call_id, "result": raw_val})
                return json.dumps(resps).encode("utf-8")

            # Single calls
            method = payload["method"]
            req_id = payload["id"]
            if method == "eth_blockNumber":
                # First time head is fixed_n, second time head is fixed_n + 1
                return json.dumps({"jsonrpc": "2.0", "id": req_id, "result": hex(fixed_n)}).encode("utf-8")
            elif method == "eth_getBlockByNumber":
                target_hash = recheck_hash if recheck_hash is not None else initial_hash
                return json.dumps({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "number": hex(fixed_n),
                        "hash": target_hash,
                        "timestamp": "0x68000000",
                    },
                }).encode("utf-8")
            return json.dumps({"jsonrpc": "2.0", "id": req_id, "result": None}).encode("utf-8")

        return mock_transport

    def test_successful_coherent_verification(self):
        transport = self._build_mock_transport()
        client = CoherentRpcClient(
            pause_file=self.pause_path,
            health_file=self.health_path,
            transport_fn=transport,
        )

        report = run_coherent_probe(
            rpc_client=client,
            pools=DEFAULT_V3_POOLS,
            fixed_head=82751134,
        )

        self.assertEqual(report["metrics"]["final_verdict"], "COHERENT_VERIFIED")
        self.assertTrue(report["metrics"]["all_pools_coherent"])
        self.assertEqual(report["metrics"]["valid_decoded_fields_count"], 12)
        self.assertEqual(report["metrics"]["missing_or_failed_fields_count"], 0)
        self.assertTrue(report["probe_parameters"]["hash_matched"])
        self.assertFalse(report["is_degenerate"])
        self.assertIn("判定：在指定区块哈希锁定下，EIP-1898 单批次 12 项状态调用均返回有效且同时自洽数据", report["assembled_conclusion"])
        self.assertIn("认证边界：单哈希读取仅能认证同块状态字段一致性", report["assembled_conclusion"])

    def test_unsupported_eip1898_returns_unknown_no_fallback(self):
        # Simulate node returning unsupported error on EIP-1898 blockHash
        def unsupported_batch_builder(payload):
            return [
                {
                    "jsonrpc": "2.0",
                    "id": item["id"],
                    "error": {"code": -32602, "message": "unsupported blockHash block reference, requireCanonical not supported"},
                }
                for item in payload
            ]

        transport = self._build_mock_transport(batch_responses_builder=unsupported_batch_builder)
        client = CoherentRpcClient(
            pause_file=self.pause_path,
            health_file=self.health_path,
            transport_fn=transport,
        )

        report = run_coherent_probe(
            rpc_client=client,
            pools=DEFAULT_V3_POOLS,
            fixed_head=82751134,
        )

        self.assertEqual(report["metrics"]["final_verdict"], "UNKNOWN_EIP1898_UNSUPPORTED")
        self.assertTrue(report["metrics"]["eip1898_unsupported_detected"])
        self.assertIn("判定：节点未提供合规 EIP-1898 块哈希调用支持（未降级最新块/块高重试）", report["assembled_conclusion"])

    def test_reorg_hash_mismatch_fails_verification(self):
        # Simulate header hash change on recheck (recheck_hash != initial_hash)
        different_hash = "0x9999999999999999999999999999999999999999999999999999999999999999"

        # Special transport where initial call returns initial_hash, but recheck call returns different_hash
        call_count = {"getBlock": 0}

        def reorg_transport(url: str, body: bytes, timeout: float) -> bytes:
            payload = json.loads(body.decode("utf-8"))
            if isinstance(payload, list):
                # Valid coherent batch responses
                resps = []
                for item in payload:
                    cid = item["id"]
                    f_idx = (cid - 1) % 6
                    field = CALL_FIELDS_ORDER[f_idx]
                    if field == "slot0":
                        raw = make_slot0_hex()
                    elif field == "liquidity":
                        raw = "0x" + encode_word_uint(100)
                    elif field == "fee":
                        raw = "0x" + encode_word_uint(500)
                    elif field == "tickSpacing":
                        raw = "0x" + encode_word_uint(10)
                    elif field == "token0":
                        raw = "0x" + encode_word_address("0x1111111111111111111111111111111111111111")
                    elif field == "token1":
                        raw = "0x" + encode_word_address("0x2222222222222222222222222222222222222222")
                    resps.append({"jsonrpc": "2.0", "id": cid, "result": raw})
                return json.dumps(resps).encode("utf-8")

            method = payload["method"]
            req_id = payload["id"]
            if method == "eth_blockNumber":
                return json.dumps({"jsonrpc": "2.0", "id": req_id, "result": hex(82751134)}).encode("utf-8")
            elif method == "eth_getBlockByNumber":
                call_count["getBlock"] += 1
                # First call is initial, second call is recheck
                current_h = "0x8160803b1c4a387a5372c0053b0173826873884b7b059cad7a5da1c41ecf0859" if call_count["getBlock"] == 1 else different_hash
                return json.dumps({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"number": hex(82751134), "hash": current_h, "timestamp": "0x68000000"},
                }).encode("utf-8")
            return json.dumps({"jsonrpc": "2.0", "id": req_id, "result": None}).encode("utf-8")

        client = CoherentRpcClient(
            pause_file=self.pause_path,
            health_file=self.health_path,
            transport_fn=reorg_transport,
        )

        report = run_coherent_probe(
            rpc_client=client,
            pools=DEFAULT_V3_POOLS,
            fixed_head=82751134,
        )

        self.assertEqual(report["metrics"]["final_verdict"], "UNVERIFIED_HASH_MISMATCH")
        self.assertFalse(report["probe_parameters"]["hash_matched"])
        self.assertIn("判定：区块头哈希前后不匹配", report["assembled_conclusion"])

    def test_token_order_violation_incoherent(self):
        # Simulate reversed token order (token0 > token1)
        def bad_token_order_builder(payload):
            resps = []
            for item in payload:
                cid = item["id"]
                f_idx = (cid - 1) % 6
                field = CALL_FIELDS_ORDER[f_idx]
                if field == "token0":
                    raw = "0x" + encode_word_address("0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb")
                elif field == "token1":
                    raw = "0x" + encode_word_address("0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")  # smaller than token0!
                elif field == "slot0":
                    raw = make_slot0_hex()
                elif field == "liquidity":
                    raw = "0x" + encode_word_uint(100)
                elif field == "fee":
                    raw = "0x" + encode_word_uint(500)
                elif field == "tickSpacing":
                    raw = "0x" + encode_word_uint(10)
                resps.append({"jsonrpc": "2.0", "id": cid, "result": raw})
            return resps

        transport = self._build_mock_transport(batch_responses_builder=bad_token_order_builder)
        client = CoherentRpcClient(
            pause_file=self.pause_path,
            health_file=self.health_path,
            transport_fn=transport,
        )

        report = run_coherent_probe(
            rpc_client=client,
            pools=DEFAULT_V3_POOLS,
            fixed_head=82751134,
        )

        self.assertEqual(report["metrics"]["final_verdict"], "INCOHERENT_OR_PARTIAL")
        self.assertFalse(report["metrics"]["all_pools_coherent"])
        self.assertEqual(report["metrics"]["total_token_order_valid"], 0)
        self.assertIn("token_order_violation", str(report["pool_coherence"][DEFAULT_V3_POOLS[0]]["reasons"]))


if __name__ == "__main__":
    unittest.main()

class PrimaryAcceptanceRegression(unittest.TestCase):
    def test_invalid_address_padding_and_boolean_limits(self):
        with self.assertRaises(ValueError):
            decode_v3_address("0x" + f"{(1 << 200) + 123:064x}")
        with self.assertRaises(GuardViolationError):
            CoherentRpcClient(health_file="fixture", pause_file="fixture_pause", wall_budget_s=True)

    def test_duplicate_valid_batch_cannot_verify(self):
        fixture = TestCoherenceProbeWorkflow()
        fixture.setUp()
        original = fixture._build_mock_transport()
        def duplicate(url, body, timeout):
            response = json.loads(original(url, body, timeout))
            if isinstance(response, list):
                response.append(response[0])
            return json.dumps(response).encode()
        client = CoherentRpcClient(health_file=fixture.health_path, pause_file=fixture.pause_path, transport_fn=duplicate)
        result = run_coherent_probe(client)
        self.assertEqual(result["batch_meta"]["status"], "ID_VALIDATION_FAILED")
        self.assertNotEqual(result["metrics"]["final_verdict"], "COHERENT_VERIFIED")
