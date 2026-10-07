#!/usr/bin/env python3
"""test_t008_nearstate_probe.py: comprehensive tests for t008_nearstate_probe.py.

Tests cover:
1. Health guards:
   - health timestamp NaN -> 0 calls dispatched
   - health stale (> 1.0s) -> 0 calls dispatched
   - health timestamp boolean -> 0 calls dispatched
   - health fail_closed or healthy=false -> 0 calls dispatched
   - P4 pause file exists -> SystemExit(42), 0 calls dispatched
2. RPC guards:
   - URL reject (non-127.0.0.1:18600)
   - Method reject (non-whitelisted methods)
   - State override reject (extra parameters or state override keys)
   - Selector reject (non-0x3850c7bd selector)
   - Max state calls budget enforcement (<= 12)
   - 90s finite wall clock budget exhaustion
3. Exact 7-word slot0 parser:
   - Valid standard decoding with uint160, negative tick (int24), uint16, uint8, bool
   - Truncated / malformed / null hex handling
   - Invalid bool byte (> 1) handling
4. State classification and provenance:
   - Differentiates historical available vs coverage gap / pruned vs node unhealthy vs unknown
   - Distinguishes coverage gap from state falsification
   - Head advancement recorded without claiming retention guarantee 128
   - Dynamic conclusion assembly and DEGENERATE isolation
5. External fixture preservation:
   - Retains all mkdtemp fixtures under external TMPDIR without deletion.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from typing import Any, Dict, List, Optional

from ops.tri3.t008_nearstate_probe import (
    ALLOWED_RPC_URL,
    SLOT0_SELECTOR,
    GuardViolationError,
    NearstateRpcClient,
    UnhealthyFailClosedError,
    WallBudgetExceededError,
    check_health_file,
    check_pause_file,
    decode_v3_slot0,
    run_nearstate_probe,
)

EXTERNAL_TMPDIR = os.environ.get("TMPDIR", "/tmp")


def create_retained_tempdir() -> str:
    """Creates a temporary directory that is retained permanently without cleanup."""
    return tempfile.mkdtemp(prefix="t008_test_fixture_", dir=EXTERNAL_TMPDIR)


def encode_v3_slot0_hex(
    sqrt_price: int,
    tick: int,
    obs_idx: int,
    obs_card: int,
    obs_card_next: int,
    fee_proto: int,
    unlocked: bool,
) -> str:
    """Helper to encode exact 7-word slot0 output for testing."""
    w0 = f"{sqrt_price:064x}"
    # Sign-extend tick for 256 bits
    tw = tick if tick >= 0 else (1 << 256) + tick
    w1 = f"{tw:064x}"
    w2 = f"{obs_idx:064x}"
    w3 = f"{obs_card:064x}"
    w4 = f"{obs_card_next:064x}"
    w5 = f"{fee_proto:064x}"
    w6 = f"{1 if unlocked else 0:064x}"
    return "0x" + w0 + w1 + w2 + w3 + w4 + w5 + w6


class PrimaryRegressionTests(unittest.TestCase):
    def test_cannot_weaken_bounds(self):
        for kwargs in ({"max_health_age_s": 2}, {"wall_budget_s": float("nan")}, {"wall_budget_s": 91}, {"pause_file": None}):
            args = {"health_file": "fixture.json", "pause_file": "fixture.pause"}
            args.update(kwargs)
            with self.assertRaises(GuardViolationError):
                NearstateRpcClient(**args)

    def test_missing_header_never_available(self):
        class Client:
            rpc_url = ALLOWED_RPC_URL
            max_health_age_s = 1
            def call(self, method, params):
                result = None if method == "eth_getBlockByNumber" else ("0x64" if method == "eth_blockNumber" else encode_v3_slot0_hex(1 << 96, 0, 0, 1, 1, 0, True))
                return result, None, {}
        result = run_nearstate_probe(Client(), offsets=(0, 1))
        self.assertEqual(result["metrics"]["available_state_calls"], 0)
        self.assertEqual(result["metrics"]["unknown_error_calls"], 4)

class FakeRpcBackend:
    """Mock RPC backend for tracking requests and returning simulated responses."""

    def __init__(self, current_head: int = 82000000):
        self.current_head = current_head
        self.dispatched_calls: List[Dict[str, Any]] = []
        self.slot0_response_map: Dict[str, Any] = {}
        self.block_header_map: Dict[str, Any] = {}
        self.simulate_pruned_below_offset: Optional[int] = None
        self.advance_head_on_call_count: int = 0
        self.advance_head_amount: int = 1

    def transport_fn(self, url: str, body: bytes, timeout_s: float) -> bytes:
        req = json.loads(body.decode("utf-8"))
        self.dispatched_calls.append(req)
        method = req["method"]
        params = req.get("params", [])
        req_id = req.get("id", 1)

        if self.advance_head_on_call_count > 0 and len(self.dispatched_calls) >= self.advance_head_on_call_count:
            self.current_head += self.advance_head_amount
            self.advance_head_on_call_count = 0

        if method == "eth_blockNumber":
            return json.dumps({"jsonrpc": "2.0", "id": req_id, "result": hex(self.current_head)}).encode("utf-8")

        if method == "eth_getBlockByNumber":
            block_hex = params[0]
            block_num = int(block_hex, 16)
            if block_hex in self.block_header_map:
                res = self.block_header_map[block_hex]
            else:
                res = {
                    "number": block_hex,
                    "hash": f"0x{block_num:064x}",
                    "timestamp": hex(1700000000 + block_num),
                }
            return json.dumps({"jsonrpc": "2.0", "id": req_id, "result": res}).encode("utf-8")

        if method == "eth_call":
            tx = params[0]
            block_hex = params[1]
            block_num = int(block_hex, 16)
            pool = tx.get("to")

            # Check simulated pruned condition
            offset = self.current_head - block_num
            if self.simulate_pruned_below_offset is not None and offset >= self.simulate_pruned_below_offset:
                return json.dumps({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {
                        "code": -32000,
                        "message": "historical state unavailable: state has been pruned",
                    },
                }).encode("utf-8")

            key = (pool, block_hex)
            if key in self.slot0_response_map:
                res = self.slot0_response_map[key]
            else:
                # Default valid slot0
                res = encode_v3_slot0_hex(
                    sqrt_price=1500000000000000000000000,
                    tick=-120,
                    obs_idx=1,
                    obs_card=10,
                    obs_card_next=10,
                    fee_proto=0,
                    unlocked=True,
                )
            return json.dumps({"jsonrpc": "2.0", "id": req_id, "result": res}).encode("utf-8")

        return json.dumps({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": "Method not found"}}).encode("utf-8")


class TestT008NearstateProbe(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = create_retained_tempdir()
        self.health_file = os.path.join(self.tmp_dir, "health.json")
        self.pause_file = os.path.join(self.tmp_dir, "P4_WINDOW_PAUSE")

    def write_health(self, healthy: bool = True, ts_offset: float = 0.0, **extra: Any) -> None:
        data = {
            "timestamp_wall": time.time() + ts_offset,
            "healthy": healthy,
            "fail_closed": not healthy,
            "status": "ALIGNED_HEALTHY" if healthy else "UNHEALTHY",
        }
        data.update(extra)
        with open(self.health_file, "w", encoding="utf-8") as f:
            json.dump(data, f)

    def test_health_guard_nan_triggers_zero_calls(self):
        """Health timestamp with NaN must fail-closed and dispatch 0 upstream calls."""
        with open(self.health_file, "w", encoding="utf-8") as f:
            f.write('{"timestamp_wall": "NaN", "healthy": true, "status": "ALIGNED_HEALTHY"}')

        backend = FakeRpcBackend()
        client = NearstateRpcClient(
            rpc_url=ALLOWED_RPC_URL,
            pause_file=self.pause_file,
            health_file=self.health_file,
            transport_fn=backend.transport_fn,
        )

        with self.assertRaises(UnhealthyFailClosedError):
            client.call("eth_blockNumber", [])

        self.assertEqual(len(backend.dispatched_calls), 0)

    def test_health_guard_stale_triggers_zero_calls(self):
        """Health timestamp older than 1.0s must fail-closed and dispatch 0 upstream calls."""
        # Stale by 1.5 seconds
        self.write_health(healthy=True, ts_offset=-1.5)

        backend = FakeRpcBackend()
        client = NearstateRpcClient(
            rpc_url=ALLOWED_RPC_URL,
            pause_file=self.pause_file,
            health_file=self.health_file,
            transport_fn=backend.transport_fn,
        )

        with self.assertRaises(UnhealthyFailClosedError):
            client.call("eth_blockNumber", [])

        self.assertEqual(len(backend.dispatched_calls), 0)

    def test_health_guard_bool_timestamp_triggers_zero_calls(self):
        """Boolean timestamp must fail-closed and dispatch 0 upstream calls."""
        with open(self.health_file, "w", encoding="utf-8") as f:
            f.write('{"timestamp_wall": true, "healthy": true, "status": "ALIGNED_HEALTHY"}')

        backend = FakeRpcBackend()
        client = NearstateRpcClient(
            rpc_url=ALLOWED_RPC_URL,
            pause_file=self.pause_file,
            health_file=self.health_file,
            transport_fn=backend.transport_fn,
        )

        with self.assertRaises(UnhealthyFailClosedError):
            client.call("eth_blockNumber", [])

        self.assertEqual(len(backend.dispatched_calls), 0)

    def test_pause_file_exists_raises_system_exit_42_and_zero_calls(self):
        """P4 pause file existence must immediately exit with code 42 and dispatch 0 calls."""
        self.write_health(healthy=True)
        # Create pause file
        with open(self.pause_file, "w") as f:
            f.write("PAUSE")

        backend = FakeRpcBackend()
        client = NearstateRpcClient(
            rpc_url=ALLOWED_RPC_URL,
            pause_file=self.pause_file,
            health_file=self.health_file,
            transport_fn=backend.transport_fn,
        )

        with self.assertRaises(SystemExit) as cm:
            client.call("eth_blockNumber", [])

        self.assertEqual(cm.exception.code, 42)
        self.assertEqual(len(backend.dispatched_calls), 0)

    def test_url_reject(self):
        """Any URL other than http://127.0.0.1:18600 must be rejected."""
        self.write_health(healthy=True)
        with self.assertRaises(GuardViolationError):
            NearstateRpcClient(
                rpc_url="http://127.0.0.1:8545",
                pause_file=self.pause_file,
                health_file=self.health_file,
            )

    def test_method_reject(self):
        """Non-allowlisted RPC methods must be rejected."""
        self.write_health(healthy=True)
        backend = FakeRpcBackend()
        client = NearstateRpcClient(
            rpc_url=ALLOWED_RPC_URL,
            pause_file=self.pause_file,
            health_file=self.health_file,
            transport_fn=backend.transport_fn,
        )

        disallowed_methods = ["eth_sendRawTransaction", "eth_getBalance", "debug_traceTransaction"]
        for m in disallowed_methods:
            with self.assertRaises(GuardViolationError):
                client.call(m, [])
        self.assertEqual(len(backend.dispatched_calls), 0)

    def test_state_override_reject(self):
        """eth_call with state override or third parameter must be rejected."""
        self.write_health(healthy=True)
        backend = FakeRpcBackend()
        client = NearstateRpcClient(
            rpc_url=ALLOWED_RPC_URL,
            pause_file=self.pause_file,
            health_file=self.health_file,
            transport_fn=backend.transport_fn,
        )

        # 3 params (stateOverride dict as 3rd param)
        with self.assertRaises(GuardViolationError):
            client.call("eth_call", [{"to": "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca", "data": SLOT0_SELECTOR}, "0x10", {}])

        # stateOverride inside tx dict
        with self.assertRaises(GuardViolationError):
            client.call("eth_call", [{"to": "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca", "data": SLOT0_SELECTOR, "stateOverride": {}}, "0x10"])

        self.assertEqual(len(backend.dispatched_calls), 0)

    def test_selector_reject(self):
        """eth_call data not matching slot0 selector 0x3850c7bd must be rejected."""
        self.write_health(healthy=True)
        backend = FakeRpcBackend()
        client = NearstateRpcClient(
            rpc_url=ALLOWED_RPC_URL,
            pause_file=self.pause_file,
            health_file=self.health_file,
            transport_fn=backend.transport_fn,
        )

        with self.assertRaises(GuardViolationError):
            client.call("eth_call", [{"to": "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca", "data": "0x70a08231"}, "0x10"])

        self.assertEqual(len(backend.dispatched_calls), 0)

    def test_exact_7word_slot0_decoder_valid_and_negative_tick(self):
        """Exact 7-word slot0 parser handles uint160, signed int24 negative tick, uint16, uint8, bool."""
        sqrt_p = 1928374650000000000000000
        tick = -887200  # negative tick in valid range
        obs_idx = 12
        obs_c = 100
        obs_cn = 150
        fee_p = 3
        unlocked = True

        raw_hex = encode_v3_slot0_hex(sqrt_p, tick, obs_idx, obs_c, obs_cn, fee_p, unlocked)
        decoded = decode_v3_slot0(raw_hex)

        self.assertEqual(decoded["sqrtPriceX96"], sqrt_p)
        self.assertEqual(decoded["tick"], tick)
        self.assertEqual(decoded["observationIndex"], obs_idx)
        self.assertEqual(decoded["observationCardinality"], obs_c)
        self.assertEqual(decoded["observationCardinalityNext"], obs_cn)
        self.assertEqual(decoded["feeProtocol"], fee_p)
        self.assertEqual(decoded["unlocked"], True)

    def test_exact_7word_slot0_decoder_malformed_rejection(self):
        """Truncated, invalid length, or invalid bool bytes must raise ValueError."""
        # Short length
        with self.assertRaises(ValueError):
            decode_v3_slot0("0x" + "00" * 32)

        # Invalid bool byte (e.g. 0x02)
        invalid_bool_hex = encode_v3_slot0_hex(100, 0, 0, 0, 0, 0, True)
        invalid_bool_hex = invalid_bool_hex[:-1] + "2"
        with self.assertRaises(ValueError):
            decode_v3_slot0(invalid_bool_hex)

    def test_full_probe_all_historical_available(self):
        """Full probe across 6 offsets and 2 pools when node holds historical state."""
        self.write_health(healthy=True)
        backend = FakeRpcBackend(current_head=82000000)
        client = NearstateRpcClient(
            rpc_url=ALLOWED_RPC_URL,
            pause_file=self.pause_file,
            health_file=self.health_file,
            transport_fn=backend.transport_fn,
        )

        report = run_nearstate_probe(
            rpc_client=client,
            offsets=(0, 1, 8, 32, 64, 127),
            fixed_head=82000000,
        )

        metrics = report["metrics"]
        self.assertEqual(metrics["total_state_calls"], 12)
        self.assertEqual(metrics["available_state_calls"], 12)
        self.assertEqual(metrics["unavailable_pruned_calls"], 0)
        self.assertEqual(metrics["unhealthy_state_calls"], 0)
        self.assertEqual(report["is_degenerate"], False)
        self.assertFalse(report["probe_parameters"]["retention_guarantee_128_claimed"])
        self.assertIn("判定：在本次狭窄池与时间范围内", report["assembled_conclusion"])

    def test_full_probe_pruned_gap_distinguished_not_falsified(self):
        """Simulate state pruning at offset >= 32. Must classify as COVERAGE_GAP_PRUNED, not falsification."""
        self.write_health(healthy=True)
        backend = FakeRpcBackend(current_head=82000000)
        # Pruned for offsets >= 32 (N-32, N-64, N-127)
        backend.simulate_pruned_below_offset = 32

        client = NearstateRpcClient(
            rpc_url=ALLOWED_RPC_URL,
            pause_file=self.pause_file,
            health_file=self.health_file,
            transport_fn=backend.transport_fn,
        )

        report = run_nearstate_probe(
            rpc_client=client,
            offsets=(0, 1, 8, 32, 64, 127),
            fixed_head=82000000,
        )

        metrics = report["metrics"]
        # Offsets 0, 1, 8 have 2 pools each -> 6 available
        # Offsets 32, 64, 127 have 2 pools each -> 6 pruned
        self.assertEqual(metrics["total_state_calls"], 12)
        self.assertEqual(metrics["available_state_calls"], 6)
        self.assertEqual(metrics["unavailable_pruned_calls"], 6)
        self.assertIn("历史状态存在部分可读断层", report["assembled_conclusion"])

    def test_head_advancement_recorded(self):
        """Node head advancing during probe is recorded without claiming retention guarantee."""
        self.write_health(healthy=True)
        backend = FakeRpcBackend(current_head=82000000)
        # Advance head after 5 calls
        backend.advance_head_on_call_count = 5
        backend.advance_head_amount = 3

        client = NearstateRpcClient(
            rpc_url=ALLOWED_RPC_URL,
            pause_file=self.pause_file,
            health_file=self.health_file,
            transport_fn=backend.transport_fn,
        )

        report = run_nearstate_probe(
            rpc_client=client,
            offsets=(0, 1, 8, 32, 64, 127),
            fixed_head=82000000,
        )

        params = report["probe_parameters"]
        self.assertTrue(params["head_advancement_observed"])
        self.assertEqual(params["head_delta"], 3)
        self.assertFalse(params["retention_guarantee_128_claimed"])

    def test_wall_budget_exhaustion(self):
        """Wall clock budget exhaustion raises WallBudgetExceededError."""
        self.write_health(healthy=True)
        backend = FakeRpcBackend()
        client = NearstateRpcClient(
            rpc_url=ALLOWED_RPC_URL,
            pause_file=self.pause_file,
            health_file=self.health_file,
            wall_budget_s=0.001,  # extremely tiny budget
            transport_fn=backend.transport_fn,
        )
        time.sleep(0.01)
        with self.assertRaises(WallBudgetExceededError):
            client.call("eth_blockNumber", [])

    def test_max_state_calls_cap(self):
        """State calls exceeding 12 must be blocked."""
        self.write_health(healthy=True)
        backend = FakeRpcBackend()
        client = NearstateRpcClient(
            rpc_url=ALLOWED_RPC_URL,
            pause_file=self.pause_file,
            health_file=self.health_file,
            transport_fn=backend.transport_fn,
        )

        # 12 valid calls
        for _ in range(12):
            client.call("eth_call", [{"to": "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca", "data": SLOT0_SELECTOR}, "0x10"])

        # 13th call must raise GuardViolationError
        with self.assertRaises(GuardViolationError):
            client.call("eth_call", [{"to": "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca", "data": SLOT0_SELECTOR}, "0x10"])

    def test_null_or_empty_slot0_preserves_unknown(self):
        """Null or empty slot0 result preserves UNKNOWN status, never converted to 0 or available."""
        self.write_health(healthy=True)
        backend = FakeRpcBackend(current_head=82000000)
        backend.slot0_response_map[("0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca", hex(82000000))] = "0x"

        client = NearstateRpcClient(
            rpc_url=ALLOWED_RPC_URL,
            pause_file=self.pause_file,
            health_file=self.health_file,
            transport_fn=backend.transport_fn,
        )

        report = run_nearstate_probe(
            rpc_client=client,
            pools=("0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",),
            offsets=(0,),
            fixed_head=82000000,
        )

        records = report["offset_records"][0]["pool_calls"]["0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca"]
        self.assertEqual(records["availability"], "UNKNOWN_NULL_RESULT")

    def test_bad_slot0_zero_price_marked_out_of_bounds(self):
        """Slot0 with sqrtPriceX96 == 0 is marked DECODE_OUT_OF_BOUNDS and not available."""
        self.write_health(healthy=True)
        backend = FakeRpcBackend(current_head=82000000)
        backend.slot0_response_map[("0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca", hex(82000000))] = encode_v3_slot0_hex(
            sqrt_price=0,
            tick=0,
            obs_idx=0,
            obs_card=1,
            obs_card_next=1,
            fee_proto=0,
            unlocked=True,
        )

        client = NearstateRpcClient(
            rpc_url=ALLOWED_RPC_URL,
            pause_file=self.pause_file,
            health_file=self.health_file,
            transport_fn=backend.transport_fn,
        )

        report = run_nearstate_probe(
            rpc_client=client,
            pools=("0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",),
            offsets=(0, 1),
            fixed_head=82000000,
        )

        records = report["offset_records"][0]["pool_calls"]["0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca"]
        self.assertEqual(records["availability"], "DECODE_OUT_OF_BOUNDS")

    def test_health_fail_closed_flag_triggers_zero_calls(self):
        """Health file with fail_closed=true must fail closed and dispatch zero calls."""
        self.write_health(healthy=False, fail_closed=True)
        backend = FakeRpcBackend()
        client = NearstateRpcClient(
            rpc_url=ALLOWED_RPC_URL,
            pause_file=self.pause_file,
            health_file=self.health_file,
            transport_fn=backend.transport_fn,
        )

        with self.assertRaises(UnhealthyFailClosedError):
            client.call("eth_blockNumber", [])

        self.assertEqual(len(backend.dispatched_calls), 0)

    def test_degenerate_sample_size_isolated(self):
        """Single offset triggers DEGENERATE mark and isolates from general conclusion."""
        self.write_health(healthy=True)
        backend = FakeRpcBackend(current_head=82000000)
        client = NearstateRpcClient(
            rpc_url=ALLOWED_RPC_URL,
            pause_file=self.pause_file,
            health_file=self.health_file,
            transport_fn=backend.transport_fn,
        )

        report = run_nearstate_probe(
            rpc_client=client,
            offsets=(0,),
            fixed_head=82000000,
        )

        self.assertTrue(report["is_degenerate"])
        self.assertIn("DEGENERATE: insufficient_offset_sample_size", report["degenerate_reasons"])
        self.assertIn("退化判据列表（已显式标记并隔离）", report["assembled_conclusion"])

    def test_dynamic_conclusion_flips_on_negative_data(self):
        """Assembled conclusion flips to negative when all calls fail / are pruned without hardcoded prose."""
        self.write_health(healthy=True)
        backend = FakeRpcBackend(current_head=82000000)
        backend.simulate_pruned_below_offset = 0  # all pruned

        client = NearstateRpcClient(
            rpc_url=ALLOWED_RPC_URL,
            pause_file=self.pause_file,
            health_file=self.health_file,
            transport_fn=backend.transport_fn,
        )

        report = run_nearstate_probe(
            rpc_client=client,
            offsets=(0, 1, 8, 32, 64, 127),
            fixed_head=82000000,
        )

        self.assertEqual(report["metrics"]["available_state_calls"], 0)
        self.assertIn("本次无已证可读状态", report["assembled_conclusion"])


if __name__ == "__main__":
    unittest.main()

