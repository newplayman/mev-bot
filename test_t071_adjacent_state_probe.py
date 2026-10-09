#!/usr/bin/env python3
"""test_t071_adjacent_state_probe.py: comprehensive tests for t071 adjacent state probe.

Rules compliance:
- FOREGROUND ONLY.
- NO file deletions: NO unlink, NO rmtree, NO remove, NO TemporaryDirectory cleanup.
- Uses tempfile.mkdtemp under external TMPDIR and retains all fixtures.
- Tests required scenarios:
  1. adjacent parent wrong hash
  2. missing IDs
  3. duplicate / missing IDs
  4. partial error
  5. bool / nonfinite / future health file
  6. pause 0 dispatch (immediate exit 42)
  7. wall budget exceeded
  8. budget no reset
  9. provenance fake fields (e.g. stateOverride)
  10. tokens not match / token order violation
  11. offline Fraction spot-fee margin calculation & degeneracy
  12. full successful 3-anchor adjacent probe simulation
"""
from fractions import Fraction
import json
import math
import os
import sys
import tempfile
import time
import unittest

from ops.tri3.t071_adjacent_state_probe import (
    AdjacentStateRpcClient,
    GuardViolationError,
    UnhealthyFailClosedError,
    WallBudgetExceededError,
    SubcallBudgetExceededError,
    check_pause_file,
    check_health_file,
    decode_v3_slot0,
    decode_v3_liquidity,
    decode_v3_fee,
    decode_v3_tick_spacing,
    decode_v3_address,
    calculate_spot_fee_margins,
    run_adjacent_state_probe,
    KNOWN_PAIR_POOLS,
    V3_SELECTORS,
    CALL_FIELDS_ORDER,
)

# Shared fixture dir retained across tests
FIXTURE_DIR = tempfile.mkdtemp(prefix="t071_test_fixtures_")


def create_health_file(
    status: str = "ALIGNED_HEALTHY",
    healthy: bool = True,
    fail_closed: bool = False,
    p4_pause_detected: bool = False,
    head_gap_blocks: int = 0,
    oldest_unreached_wait_s: float = 0.0,
    feed_age_s: float = 0.05,
    node_age_s: float = 0.05,
    log_configured: bool = True,
    log_healthy: bool = True,
    ts: Optional[float] = None,
    prefix: str = "health_",
    omit_p4: bool = False,
    omit_log: bool = False,
    omit_raw: bool = False,
) -> str:
    path = os.path.join(FIXTURE_DIR, f"{prefix}{time.time_ns()}.json")
    content: dict = {
        "timestamp_wall": time.time() if ts is None else ts,
        "status": status,
        "healthy": healthy,
        "fail_closed": fail_closed,
    }
    if not omit_p4:
        content["p4_pause_detected"] = p4_pause_detected
    if not omit_log:
        content["optional_node_log"] = {
            "configured": log_configured,
            "healthy": log_healthy,
            "reason": "log_ok" if log_healthy else "log_fail",
        }
    if not omit_raw:
        content["raw_metrics"] = {
            "head_gap_blocks": head_gap_blocks,
            "oldest_unreached_wait_s": oldest_unreached_wait_s,
            "feed_age_s": feed_age_s,
            "node_age_s": node_age_s,
        }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(content, f)
    return path


def encode_v3_slot0(sqrt_price: int, tick: int) -> str:
    # 7 words
    w0 = f"{sqrt_price:064x}"
    tick_256 = tick if tick >= 0 else (1 << 256) + tick
    w1 = f"{tick_256:064x}"
    w2 = f"{0:064x}"
    w3 = f"{1:064x}"
    w4 = f"{1:064x}"
    w5 = f"{0:064x}"
    w6 = f"{1:064x}"
    return "0x" + w0 + w1 + w2 + w3 + w4 + w5 + w6


def encode_address(addr: str) -> str:
    clean = addr.lower().replace("0x", "")
    return "0x" + "0" * 24 + clean


class TestHealthAndPauseGuards(unittest.TestCase):
    def test_health_valid(self):
        h_file = create_health_file(ts=time.time())
        ok, reason = check_health_file(h_file)
        self.assertTrue(ok)
        self.assertEqual(reason, "health_ok")

    def test_health_bool_timestamp(self):
        path = os.path.join(FIXTURE_DIR, f"health_bool_{time.time_ns()}.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps({
                "timestamp_wall": True,
                "status": "ALIGNED_HEALTHY",
                "healthy": True,
                "fail_closed": False,
                "p4_pause_detected": False,
                "optional_node_log": {"configured": True, "healthy": True},
                "raw_metrics": {"head_gap_blocks": 0, "oldest_unreached_wait_s": 0.0, "feed_age_s": 0.1, "node_age_s": 0.1},
            }))
        ok, reason = check_health_file(path)
        self.assertFalse(ok)
        self.assertIn("typed_numeric", reason)

    def test_health_numeric_string_timestamp_rejected(self):
        path = os.path.join(FIXTURE_DIR, f"health_str_{time.time_ns()}.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps({
                "timestamp_wall": "1791421692.14",
                "status": "ALIGNED_HEALTHY",
                "healthy": True,
                "fail_closed": False,
                "p4_pause_detected": False,
                "optional_node_log": {"configured": True, "healthy": True},
                "raw_metrics": {"head_gap_blocks": 0, "oldest_unreached_wait_s": 0.0, "feed_age_s": 0.1, "node_age_s": 0.1},
            }))
        ok, reason = check_health_file(path)
        self.assertFalse(ok)
        self.assertIn("typed_numeric", reason)

    def test_health_nonfinite_timestamp(self):
        path = os.path.join(FIXTURE_DIR, f"health_nan_{time.time_ns()}.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps({
                "timestamp_wall": float("nan"),
                "status": "ALIGNED_HEALTHY",
                "healthy": True,
                "fail_closed": False,
                "p4_pause_detected": False,
                "optional_node_log": {"configured": True, "healthy": True},
                "raw_metrics": {"head_gap_blocks": 0, "oldest_unreached_wait_s": 0.0, "feed_age_s": 0.1, "node_age_s": 0.1},
            }))
        ok, reason = check_health_file(path)
        self.assertFalse(ok)
        self.assertIn("non_finite", reason)

    def test_health_future_timestamp(self):
        h_file = create_health_file(ts=time.time() + 10.0)
        ok, reason = check_health_file(h_file)
        self.assertFalse(ok)
        self.assertIn("future", reason)

    def test_health_stale_timestamp(self):
        h_file = create_health_file(ts=time.time() - 2.5)
        ok, reason = check_health_file(h_file)
        self.assertFalse(ok)
        self.assertIn("stale", reason)

    def test_health_fail_closed_true(self):
        h_file = create_health_file(fail_closed=True, ts=time.time())
        ok, reason = check_health_file(h_file)
        self.assertFalse(ok)
        self.assertIn("fail_closed", reason)

    def test_health_status_not_aligned_healthy(self):
        h_file = create_health_file(status="DEGRADED", ts=time.time())
        ok, reason = check_health_file(h_file)
        self.assertFalse(ok)
        self.assertIn("not_aligned_healthy", reason)

    def test_health_missing_or_bad_p4_pause(self):
        # Missing P4 pause
        h_file1 = create_health_file(omit_p4=True)
        ok1, reason1 = check_health_file(h_file1)
        self.assertFalse(ok1)
        self.assertIn("p4_pause", reason1)

        # P4 pause is True
        h_file2 = create_health_file(p4_pause_detected=True)
        ok2, reason2 = check_health_file(h_file2)
        self.assertFalse(ok2)
        self.assertIn("p4_pause", reason2)

    def test_health_missing_or_bad_node_log(self):
        # Missing optional_node_log
        h_file1 = create_health_file(omit_log=True)
        ok1, reason1 = check_health_file(h_file1)
        self.assertFalse(ok1)
        self.assertIn("optional_node_log", reason1)

        # Log not configured
        h_file2 = create_health_file(log_configured=False)
        ok2, reason2 = check_health_file(h_file2)
        self.assertFalse(ok2)
        self.assertIn("not_configured", reason2)

        # Log not healthy
        h_file3 = create_health_file(log_healthy=False)
        ok3, reason3 = check_health_file(h_file3)
        self.assertFalse(ok3)
        self.assertIn("not_healthy", reason3)

    def test_health_missing_or_bad_raw_metrics(self):
        # Missing raw_metrics
        h_file1 = create_health_file(omit_raw=True)
        ok1, reason1 = check_health_file(h_file1)
        self.assertFalse(ok1)
        self.assertIn("raw_metrics", reason1)

        # Head gap positive
        h_file2 = create_health_file(head_gap_blocks=1)
        ok2, reason2 = check_health_file(h_file2)
        self.assertFalse(ok2)
        self.assertIn("head_gap_positive", reason2)

        # Feed age out of bounds (> 3.0s)
        h_file3 = create_health_file(feed_age_s=3.5)
        ok3, reason3 = check_health_file(h_file3)
        self.assertFalse(ok3)
        self.assertIn("feed_age_out_of_bounds", reason3)

        # Node age out of bounds (> 3.0s)
        h_file4 = create_health_file(node_age_s=4.0)
        ok4, reason4 = check_health_file(h_file4)
        self.assertFalse(ok4)
        self.assertIn("node_age_out_of_bounds", reason4)

        # Oldest unreached wait out of bounds (> 1.0s)
        h_file5 = create_health_file(oldest_unreached_wait_s=1.5)
        ok5, reason5 = check_health_file(h_file5)
        self.assertFalse(ok5)
        self.assertIn("oldest_wait_out_of_bounds", reason5)

    def test_health_max_age_bounds(self):
        h_file = create_health_file(ts=time.time())
        ok1, reason1 = check_health_file(h_file, max_age_s=1.5)
        self.assertFalse(ok1)
        self.assertIn("max_age_s_must_be_positive_finite_le_1.0", reason1)

        ok2, reason2 = check_health_file(h_file, max_age_s=-0.5)
        self.assertFalse(ok2)

    def test_pause_file_immediate_exit(self):
        pause_file = os.path.join(FIXTURE_DIR, f"pause_{time.time_ns()}.flag")
        with open(pause_file, "w", encoding="utf-8") as f:
            f.write("PAUSE")

        with self.assertRaises(SystemExit) as cm:
            check_pause_file(pause_file)
        self.assertEqual(cm.exception.code, 42)


class TestClientBudgetAndGuards(unittest.TestCase):
    def test_pause_0_dispatch(self):
        pause_file = os.path.join(FIXTURE_DIR, f"pause_{time.time_ns()}.flag")
        with open(pause_file, "w", encoding="utf-8") as f:
            f.write("PAUSE")
        h_file = create_health_file(ts=time.time())

        client = AdjacentStateRpcClient(
            pause_file=pause_file,
            health_file=h_file,
            transport_fn=lambda url, b, t: b"{}",
        )
        with self.assertRaises(SystemExit) as cm:
            client.call("eth_blockNumber", [])
        self.assertEqual(cm.exception.code, 42)

    def test_budget_no_reset_subcalls(self):
        pause_file = os.path.join(FIXTURE_DIR, f"nopause_{time.time_ns()}.flag")
        h_file = create_health_file(ts=time.time())

        client = AdjacentStateRpcClient(
            pause_file=pause_file,
            health_file=h_file,
            transport_fn=lambda url, b, t: json.dumps({"jsonrpc": "2.0", "id": json.loads(b)["id"], "result": "0x1"}).encode(),
        )
        # Advance subcalls up to budget 64
        client.subcalls_count = 64
        with self.assertRaises(SubcallBudgetExceededError):
            client.call("eth_blockNumber", [])

    def test_wall_budget_exceeded(self):
        pause_file = os.path.join(FIXTURE_DIR, f"nopause_{time.time_ns()}.flag")
        h_file = create_health_file(ts=time.time())

        client = AdjacentStateRpcClient(
            pause_file=pause_file,
            health_file=h_file,
            wall_budget_s=0.01,
            transport_fn=lambda url, b, t: json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0x1"}).encode(),
        )
        time.sleep(0.02)
        with self.assertRaises(WallBudgetExceededError):
            client.call("eth_blockNumber", [])

    def test_provenance_fake_fields_rejected(self):
        pause_file = os.path.join(FIXTURE_DIR, f"nopause_{time.time_ns()}.flag")
        h_file = create_health_file(ts=time.time())

        client = AdjacentStateRpcClient(
            pause_file=pause_file,
            health_file=h_file,
            transport_fn=lambda url, b, t: b"[]",
        )
        # Try stateOverride
        fake_req = [{
            "id": 1,
            "to": KNOWN_PAIR_POOLS[0],
            "data": V3_SELECTORS["slot0"],
            "block_ref": {"blockHash": "0x" + "a" * 64, "requireCanonical": True},
            "stateOverride": {"0x...": {}},
        }]
        with self.assertRaises(GuardViolationError) as cm:
            client.batch_eth_call(fake_req)
        self.assertIn("State overrides explicitly prohibited", str(cm.exception))


class TestBatchIdAndResponseValidation(unittest.TestCase):
    def test_batch_duplicate_missing_ids(self):
        pause_file = os.path.join(FIXTURE_DIR, f"nopause_{time.time_ns()}.flag")
        h_file = create_health_file(ts=time.time())

        # Response has duplicate id 1, and is missing id 2
        mock_resp = [
            {"jsonrpc": "2.0", "id": 1, "result": "0x111"},
            {"jsonrpc": "2.0", "id": 1, "result": "0x222"},
        ]

        client = AdjacentStateRpcClient(
            pause_file=pause_file,
            health_file=h_file,
            transport_fn=lambda url, b, t: json.dumps(mock_resp).encode(),
        )

        reqs = [
            {"id": 1, "to": KNOWN_PAIR_POOLS[0], "data": V3_SELECTORS["slot0"], "block_ref": {"blockHash": "0x" + "a" * 64, "requireCanonical": True}},
            {"id": 2, "to": KNOWN_PAIR_POOLS[0], "data": V3_SELECTORS["fee"], "block_ref": {"blockHash": "0x" + "a" * 64, "requireCanonical": True}},
        ]
        results, meta = client.batch_eth_call(reqs)
        self.assertEqual(meta["status"], "ID_VALIDATION_FAILED")
        self.assertIn(1, meta["duplicate_response_ids"])
        self.assertIn(2, meta["missing_response_ids"])

    def test_batch_partial_error(self):
        pause_file = os.path.join(FIXTURE_DIR, f"nopause_{time.time_ns()}.flag")
        h_file = create_health_file(ts=time.time())

        mock_resp = [
            {"jsonrpc": "2.0", "id": 1, "result": encode_v3_slot0(1000, 10)},
            {"jsonrpc": "2.0", "id": 2, "error": {"code": -32000, "message": "execution reverted"}},
        ]

        client = AdjacentStateRpcClient(
            pause_file=pause_file,
            health_file=h_file,
            transport_fn=lambda url, b, t: json.dumps(mock_resp).encode(),
        )

        reqs = [
            {"id": 1, "to": KNOWN_PAIR_POOLS[0], "data": V3_SELECTORS["slot0"], "block_ref": {"blockHash": "0x" + "a" * 64, "requireCanonical": True}},
            {"id": 2, "to": KNOWN_PAIR_POOLS[0], "data": V3_SELECTORS["fee"], "block_ref": {"blockHash": "0x" + "a" * 64, "requireCanonical": True}},
        ]
        results, meta = client.batch_eth_call(reqs)
        self.assertEqual(meta["status"], "OK")
        self.assertIn("error", results[1])


class TestOfflineFractionDiagnostic(unittest.TestCase):
    def test_fraction_spot_fee_calculation(self):
        # Pool 0: sqrtPrice = 2000, fee = 500 (0.05%)
        # Pool 1: sqrtPrice = 1990, fee = 3000 (0.3%)
        s0 = 2000
        s1 = 1990
        f0 = 500
        f1 = 3000

        diag = calculate_spot_fee_margins(s0, s1, f0, f1)
        self.assertEqual(diag["status"], "OK")
        # Check Fraction arithmetic exactness
        expected_ratio_0_1 = (Fraction(2000 * 2000, 1990 * 1990)) * Fraction(1000000 - 500, 1000000) * Fraction(1000000 - 3000, 1000000)
        expected_margin_0_1 = (expected_ratio_0_1 - 1) * 10000
        self.assertEqual(diag["ratio_0_to_1"], str(expected_ratio_0_1))
        self.assertEqual(diag["margin_bps_0_to_1"], str(expected_margin_0_1))

    def test_fraction_degeneracy_zero_price(self):
        diag = calculate_spot_fee_margins(0, 1000, 500, 3000)
        self.assertEqual(diag["status"], "DEGENERATE")
        self.assertIn("zero_or_negative_sqrtPriceX96", diag["reason"])

    def test_fraction_degeneracy_fee_bounds(self):
        diag = calculate_spot_fee_margins(1000, 1000, 1000000, 500)
        self.assertEqual(diag["status"], "DEGENERATE")
        self.assertIn("fee_out_of_bounds", diag["reason"])


class TestAdjacentStateProbeWorkflow(unittest.TestCase):
    def setUp(self):
        self.pause_file = os.path.join(FIXTURE_DIR, f"nopause_{time.time_ns()}.flag")
        self.h_file = create_health_file(ts=time.time())

        # Heights N=100, N+1=101, N+2=102, Head=102
        self.hash_100 = "0x" + "10" * 32
        self.hash_101 = "0x" + "20" * 32
        self.hash_102 = "0x" + "30" * 32
        self.parent_100 = "0x" + "09" * 32
        self.parent_101 = self.hash_100  # Adjacency: 101.parent == 100.hash
        self.parent_102 = self.hash_101  # Adjacency: 102.parent == 101.hash

        self.token0 = "0x1111111111111111111111111111111111111111"
        self.token1 = "0x2222222222222222222222222222222222222222"

    def _build_mock_transport(self, break_adjacency: bool = False, wrong_token_order: bool = False, eip1898_error: bool = False):
        def transport(url: str, body: bytes, timeout: float) -> bytes:
            payload = json.loads(body.decode("utf-8"))
            if isinstance(payload, dict):
                method = payload.get("method")
                req_id = payload.get("id")
                params = payload.get("params", [])
                if method == "eth_blockNumber":
                    return json.dumps({"jsonrpc": "2.0", "id": req_id, "result": hex(102)}).encode()
                elif method == "eth_getBlockByNumber":
                    num = int(params[0], 16)
                    if num == 100:
                        h = self.hash_100
                        p = self.parent_100
                    elif num == 101:
                        h = self.hash_101
                        p = "0x" + "99" * 32 if break_adjacency else self.parent_101
                    elif num == 102:
                        h = self.hash_102
                        p = self.parent_102
                    else:
                        h = "0x" + "ff" * 32
                        p = "0x" + "ee" * 32
                    return json.dumps({
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {"number": hex(num), "hash": h, "parentHash": p},
                    }).encode()
                raise ValueError(f"Unknown single method: {method}")

            elif isinstance(payload, list):
                # Batch 36 calls
                responses = []
                for item in payload:
                    c_id = item["id"]
                    pool = item["params"][0]["to"].lower()
                    data = item["params"][0]["data"]

                    if eip1898_error:
                        responses.append({
                            "jsonrpc": "2.0",
                            "id": c_id,
                            "error": {"code": -32602, "message": "unsupported EIP-1898 blockHash"},
                        })
                        continue

                    # Select return based on data
                    if data == V3_SELECTORS["slot0"]:
                        res = encode_v3_slot0(2000, 100)
                    elif data == V3_SELECTORS["liquidity"]:
                        res = "0x" + f"{1000000:064x}"
                    elif data == V3_SELECTORS["fee"]:
                        fee_val = 500 if pool == KNOWN_PAIR_POOLS[0].lower() else 3000
                        res = "0x" + f"{fee_val:064x}"
                    elif data == V3_SELECTORS["tickSpacing"]:
                        res = "0x" + f"{10:064x}"
                    elif data == V3_SELECTORS["token0"]:
                        t0 = self.token1 if wrong_token_order else self.token0
                        res = encode_address(t0)
                    elif data == V3_SELECTORS["token1"]:
                        t1 = self.token0 if wrong_token_order else self.token1
                        res = encode_address(t1)
                    else:
                        res = "0x"

                    responses.append({
                        "jsonrpc": "2.0",
                        "id": c_id,
                        "result": res,
                    })
                return json.dumps(responses).encode()

            raise ValueError("Invalid payload")

        return transport

    def test_full_successful_adjacent_probe(self):
        transport = self._build_mock_transport()
        client = AdjacentStateRpcClient(
            pause_file=self.pause_file,
            health_file=self.h_file,
            transport_fn=transport,
        )

        report = run_adjacent_state_probe(
            rpc_client=client,
            pools=KNOWN_PAIR_POOLS,
            fixed_head=102,
        )

        self.assertEqual(report["metrics"]["final_verdict"], "ADJACENT_STATE_COHERENT_VERIFIED")
        self.assertEqual(report["metrics"]["verified_anchors_count"], 3)
        self.assertEqual(report["metrics"]["valid_decoded_fields_count"], 36)
        self.assertTrue(report["probe_parameters"]["initial_adjacency_verified"])
        self.assertTrue(report["probe_parameters"]["requery_adjacency_verified"])
        self.assertTrue(report["probe_parameters"]["post_batch_fully_matched"])
        self.assertFalse(report["is_degenerate"])
        self.assertIn("判定：在三个连续相邻高度哈希锁定下", report["assembled_conclusion"])

    def test_adjacent_parent_wrong_hash(self):
        transport = self._build_mock_transport(break_adjacency=True)
        client = AdjacentStateRpcClient(
            pause_file=self.pause_file,
            health_file=self.h_file,
            transport_fn=transport,
        )

        report = run_adjacent_state_probe(
            rpc_client=client,
            pools=KNOWN_PAIR_POOLS,
            fixed_head=102,
        )

        self.assertEqual(report["metrics"]["final_verdict"], "UNVERIFIED_ADJACENCY_MISMATCH")
        self.assertFalse(report["probe_parameters"]["initial_adjacency_verified"])
        self.assertIn("父块哈希邻接链条断裂", report["assembled_conclusion"])

    def test_tokens_not_match_or_order_violation(self):
        transport = self._build_mock_transport(wrong_token_order=True)
        client = AdjacentStateRpcClient(
            pause_file=self.pause_file,
            health_file=self.h_file,
            transport_fn=transport,
        )

        report = run_adjacent_state_probe(
            rpc_client=client,
            pools=KNOWN_PAIR_POOLS,
            fixed_head=102,
        )

        self.assertEqual(report["metrics"]["final_verdict"], "INCOHERENT_TOKEN_ORDER_OR_PAIR_MISMATCH")
        self.assertIn("两池代币顺序不满足 token0 < token1", report["assembled_conclusion"])

    def test_eip1898_unsupported_detection(self):
        transport = self._build_mock_transport(eip1898_error=True)
        client = AdjacentStateRpcClient(
            pause_file=self.pause_file,
            health_file=self.h_file,
            transport_fn=transport,
        )

        report = run_adjacent_state_probe(
            rpc_client=client,
            pools=KNOWN_PAIR_POOLS,
            fixed_head=102,
        )

        self.assertEqual(report["metrics"]["final_verdict"], "UNKNOWN_EIP1898_UNSUPPORTED")
        self.assertIn("节点未提供合规 EIP-1898 块哈希调用支持", report["assembled_conclusion"])

    def test_pools_token_cross_pool_mismatch(self):
        token_other = "0x3333333333333333333333333333333333333333"

        def transport(url: str, body: bytes, timeout: float) -> bytes:
            payload = json.loads(body.decode("utf-8"))
            if isinstance(payload, dict):
                method = payload.get("method")
                req_id = payload.get("id")
                params = payload.get("params", [])
                if method == "eth_blockNumber":
                    return json.dumps({"jsonrpc": "2.0", "id": req_id, "result": hex(102)}).encode()
                elif method == "eth_getBlockByNumber":
                    num = int(params[0], 16)
                    h = getattr(self, f"hash_{num}")
                    p = getattr(self, f"parent_{num}")
                    return json.dumps({
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {"number": hex(num), "hash": h, "parentHash": p},
                    }).encode()
            elif isinstance(payload, list):
                responses = []
                for item in payload:
                    c_id = item["id"]
                    pool = item["params"][0]["to"].lower()
                    data = item["params"][0]["data"]
                    if data == V3_SELECTORS["slot0"]:
                        res = encode_v3_slot0(2000, 100)
                    elif data == V3_SELECTORS["liquidity"]:
                        res = "0x" + f"{1000000:064x}"
                    elif data == V3_SELECTORS["fee"]:
                        res = "0x" + f"{500:064x}"
                    elif data == V3_SELECTORS["tickSpacing"]:
                        res = "0x" + f"{10:064x}"
                    elif data == V3_SELECTORS["token0"]:
                        # pool1 returns token_other instead of token0
                        t0 = token_other if pool == KNOWN_PAIR_POOLS[1].lower() else self.token0
                        res = encode_address(t0)
                    elif data == V3_SELECTORS["token1"]:
                        res = encode_address(self.token1)
                    else:
                        res = "0x"
                    responses.append({"jsonrpc": "2.0", "id": c_id, "result": res})
                return json.dumps(responses).encode()
            raise ValueError("Invalid payload")

        client = AdjacentStateRpcClient(
            pause_file=self.pause_file,
            health_file=self.h_file,
            transport_fn=transport,
        )

        report = run_adjacent_state_probe(
            rpc_client=client,
            pools=KNOWN_PAIR_POOLS,
            fixed_head=102,
        )
        self.assertEqual(report["metrics"]["final_verdict"], "INCOHERENT_TOKEN_ORDER_OR_PAIR_MISMATCH")
        self.assertFalse(report["metrics"]["tokens_consistent_across_all"])

    def test_requery_hash_reorg_mismatch(self):
        call_count = 0

        def transport(url: str, body: bytes, timeout: float) -> bytes:
            nonlocal call_count
            payload = json.loads(body.decode("utf-8"))
            if isinstance(payload, dict):
                method = payload.get("method")
                req_id = payload.get("id")
                params = payload.get("params", [])
                if method == "eth_blockNumber":
                    return json.dumps({"jsonrpc": "2.0", "id": req_id, "result": hex(102)}).encode()
                elif method == "eth_getBlockByNumber":
                    call_count += 1
                    num = int(params[0], 16)
                    # When requerying (call_count > 3), simulate reorg on height 102
                    if call_count > 3 and num == 102:
                        h = "0x" + "aa" * 32
                        p = "0x" + "bb" * 32
                    else:
                        h = getattr(self, f"hash_{num}")
                        p = getattr(self, f"parent_{num}")
                    return json.dumps({
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {"number": hex(num), "hash": h, "parentHash": p},
                    }).encode()
            elif isinstance(payload, list):
                responses = []
                for item in payload:
                    c_id = item["id"]
                    pool = item["params"][0]["to"].lower()
                    data = item["params"][0]["data"]
                    if data == V3_SELECTORS["slot0"]:
                        res = encode_v3_slot0(2000, 100)
                    elif data == V3_SELECTORS["liquidity"]:
                        res = "0x" + f"{1000000:064x}"
                    elif data == V3_SELECTORS["fee"]:
                        fee_val = 500 if pool == KNOWN_PAIR_POOLS[0].lower() else 3000
                        res = "0x" + f"{fee_val:064x}"
                    elif data == V3_SELECTORS["tickSpacing"]:
                        res = "0x" + f"{10:064x}"
                    elif data == V3_SELECTORS["token0"]:
                        res = encode_address(self.token0)
                    elif data == V3_SELECTORS["token1"]:
                        res = encode_address(self.token1)
                    else:
                        res = "0x"
                    responses.append({"jsonrpc": "2.0", "id": c_id, "result": res})
                return json.dumps(responses).encode()
            raise ValueError("Invalid payload")

        client = AdjacentStateRpcClient(
            pause_file=self.pause_file,
            health_file=self.h_file,
            transport_fn=transport,
        )

        report = run_adjacent_state_probe(
            rpc_client=client,
            pools=KNOWN_PAIR_POOLS,
            fixed_head=102,
        )
        self.assertEqual(report["metrics"]["final_verdict"], "UNVERIFIED_REORG_OR_HASH_MISMATCH")
        self.assertFalse(report["probe_parameters"]["requery_hash_matched"])


if __name__ == "__main__":
    unittest.main()
