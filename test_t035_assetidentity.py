#!/usr/bin/env python3
"""test_t035_assetidentity.py: exhaustive offline test suite for T035 asset identity collector.

Enforces:
  1. No file deletions (retains mkdtemp external fixtures without cleanup).
  2. Transport request allowlist & chainId validation.
  3. Pinned EIP-1898 queries with identical hash and immutable refs.
  4. Header changed / mixed hash rejection.
  5. JSON-RPC response ID deduplication, bool ID reject, wrong/missing ID, envelope, and result+error reject.
  6. Health guards: missing guard, stale (>1.0s), unhealthy, unaligned, future (>0.5s), zero dispatch on pause.
  7. EIP-1967 slot validation: canonical 20-byte address padding, non-zero upper 12 bytes rejected,
     zero impl marked NO_EIP1967_IMPL_NOT_NONPROXY_PROOF without querying zero address.
  8. Source byte comparison: exact match, byte delta, mismatches count, mock not onchain (empty code).
  9. Dynamic verdict assembly (no hardcoded canned sentences; negative findings accepted).
  10. Degeneracy detection for small sample or zero denominator.
"""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional

# Ensure repository root is on sys.path
REPO_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO_ROOT))

from tools.chain_census.t035_assetidentity import (
    ALLOWED_CHAIN_ID,
    ALLOWED_CHAIN_ID_HEX,
    ALLOWED_METHODS,
    ALLOWED_RPC_URL,
    CASH_TOKEN_USDG,
    CASH_TOKEN_WETH,
    EIP1967_IMPLEMENTATION_SLOT,
    AssetIdentityCollector,
    BaseTransport,
    BudgetExceededError,
    ChainIdMismatchError,
    GuardViolationError,
    HeaderChangedError,
    HttpRpcTransport,
    InjectedTransport,
    JsonRpcProtocolError,
    SubcallBudgetExceededError,
    WallBudgetExceededError,
    build_default_injected_fixture,
    check_health_file,
    check_pause_file,
    derive_eip1967_implementation_slot,
    parse_and_validate_eip1967_slot,
)


class TestT035AssetIdentity(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # Create external retained temp directory under TMPDIR without cleanup
        base_tmp = os.environ.get("TMPDIR", "/tmp")
        cls.retained_dir = tempfile.mkdtemp(prefix="t035_fixtures_retained_", dir=base_tmp)
        print(f"[NOTE] Retained test fixtures in external directory: {cls.retained_dir}")

    # -----------------------------------------------------------------------
    # 1. Transport, Allowlist & ChainId
    # -----------------------------------------------------------------------

    def test_method_allowlist(self) -> None:
        """Ensures forbidden RPC methods raise GuardViolationError."""
        fixture = build_default_injected_fixture()
        transport = InjectedTransport(fixture)

        # Allowed method passes
        transport.dispatch_batch([{"id": 1, "method": "eth_chainId", "params": []}], 5.0)

        # Disallowed methods must be rejected
        disallowed = [
            "eth_call",
            "eth_sendRawTransaction",
            "personal_sign",
            "eth_accounts",
            "eth_sendTransaction",
            "eth_estimateGas",
        ]
        for m in disallowed:
            with self.assertRaises(GuardViolationError):
                transport.dispatch_batch([{"id": 2, "method": m, "params": []}], 5.0)

    def test_chain_id_mandatory(self) -> None:
        """Ensures chainId != 4663 raises ChainIdMismatchError."""
        fixture = build_default_injected_fixture()
        fixture["chainId"] = "0x1"  # Mainnet instead of 4663
        transport = InjectedTransport(fixture)
        collector = AssetIdentityCollector(transport=transport)
        with self.assertRaises(ChainIdMismatchError):
            collector.collect()

    def test_eip1967_slot_derivation_and_constant(self) -> None:
        """Validates EIP1967 slot constant and keccak derivation."""
        slot = derive_eip1967_implementation_slot()
        self.assertEqual(slot, EIP1967_IMPLEMENTATION_SLOT)
        self.assertEqual(slot, "0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc")

    # -----------------------------------------------------------------------
    # 2. Same-Hash Immutable References & Header Changed Rejection
    # -----------------------------------------------------------------------

    def test_samehash_immutable_refs(self) -> None:
        """Verifies that all pinned queries use the exact same canonical blockHash with requireCanonical: True."""
        fixture = build_default_injected_fixture()
        transport = InjectedTransport(fixture)
        collector = AssetIdentityCollector(transport=transport)
        evidence = collector.collect()

        expected_hash = fixture["latestHeader"]["hash"].lower()
        self.assertEqual(evidence["block_hash"], expected_hash)

        # Inspect all batches dispatched to ensure they pin to the expected hash
        for batch in transport.dispatched_batches:
            for req in batch:
                method = req.get("method")
                params = req.get("params", [])
                if method in ("eth_getCode", "eth_getStorageAt"):
                    self.assertGreaterEqual(len(params), 2)
                    block_param = params[-1]
                    self.assertIsInstance(block_param, dict)
                    self.assertEqual(block_param.get("blockHash"), expected_hash)
                    self.assertIs(block_param.get("requireCanonical"), True)

    def test_headerchanged_reject(self) -> None:
        """Ensures that a changed header hash on re-read triggers HEADER_CHANGED_REJECT."""
        fixture = build_default_injected_fixture()
        # Make re-read return a different hash
        block_num_hex = fixture["latestHeader"]["number"]
        fixture["headersByNumber"][block_num_hex] = {
            "number": block_num_hex,
            "hash": "0x9999999999999999999999999999999999999999999999999999999999999999",
            "timestamp": "0x67041a85",
        }
        transport = InjectedTransport(fixture)
        collector = AssetIdentityCollector(transport=transport)
        with self.assertRaises(HeaderChangedError) as ctx:
            collector.collect()
        self.assertIn("HEADER_CHANGED_REJECT", str(ctx.exception))

    # -----------------------------------------------------------------------
    # 3. JSON-RPC Protocol & Response ID Validations
    # -----------------------------------------------------------------------

    def test_response_ids_duplicate_reject(self) -> None:
        """Ensures duplicate response IDs in a batch are rejected."""
        class DuplicateIdTransport(BaseTransport):
            def dispatch_batch(self, requests: List[Dict[str, Any]], timeout_s: float) -> List[Dict[str, Any]]:
                return [
                    {"jsonrpc": "2.0", "id": 1, "result": "0x1237"},
                    {"jsonrpc": "2.0", "id": 1, "result": "0x1237"},  # Duplicate
                ]

        collector = AssetIdentityCollector(transport=DuplicateIdTransport())
        with self.assertRaises(JsonRpcProtocolError) as ctx:
            collector.collect()
        self.assertIn("Duplicate response ID", str(ctx.exception))

    def test_response_ids_bool_reject(self) -> None:
        """Ensures boolean response IDs are strictly rejected."""
        class BoolIdTransport(BaseTransport):
            def dispatch_batch(self, requests: List[Dict[str, Any]], timeout_s: float) -> List[Dict[str, Any]]:
                return [{"jsonrpc": "2.0", "id": True, "result": "0x1237"}]

        collector = AssetIdentityCollector(transport=BoolIdTransport())
        with self.assertRaises(JsonRpcProtocolError) as ctx:
            collector.collect()
        self.assertIn("boolean", str(ctx.exception).lower())

    def test_response_ids_wrong_or_missing_reject(self) -> None:
        """Ensures mismatched or missing response IDs are rejected."""
        class MissingIdTransport(BaseTransport):
            def dispatch_batch(self, requests: List[Dict[str, Any]], timeout_s: float) -> List[Dict[str, Any]]:
                return [{"jsonrpc": "2.0", "id": 99999, "result": "0x1237"}]  # Mismatched ID

        collector = AssetIdentityCollector(transport=MissingIdTransport())
        with self.assertRaises(JsonRpcProtocolError) as ctx:
            collector.collect()
        self.assertIn("Unexpected or non-integer response ID", str(ctx.exception))

    def test_envelope_invalid_reject(self) -> None:
        """Ensures invalid JSON-RPC version envelope is rejected."""
        class InvalidEnvelopeTransport(BaseTransport):
            def dispatch_batch(self, requests: List[Dict[str, Any]], timeout_s: float) -> List[Dict[str, Any]]:
                return [{"jsonrpc": "1.0", "id": requests[0]["id"], "result": "0x1237"}]

        collector = AssetIdentityCollector(transport=InvalidEnvelopeTransport())
        with self.assertRaises(JsonRpcProtocolError) as ctx:
            collector.collect()
        self.assertIn("Invalid jsonrpc version", str(ctx.exception))

    def test_result_and_error_both_reject(self) -> None:
        """Ensures response having both result and error is rejected."""
        class ResultAndErrorTransport(BaseTransport):
            def dispatch_batch(self, requests: List[Dict[str, Any]], timeout_s: float) -> List[Dict[str, Any]]:
                return [{
                    "jsonrpc": "2.0",
                    "id": requests[0]["id"],
                    "result": "0x1237",
                    "error": {"code": -32000, "message": "error"},
                }]

        collector = AssetIdentityCollector(transport=ResultAndErrorTransport())
        with self.assertRaises(JsonRpcProtocolError) as ctx:
            collector.collect()
        self.assertIn("both 'result' and 'error'", str(ctx.exception))

    # -----------------------------------------------------------------------
    # 4. Safety Guards: Health, Pause, Stale, Unhealthy, Unaligned
    # -----------------------------------------------------------------------

    def test_missing_guard_reject(self) -> None:
        """Ensures HttpRpcTransport without health or pause file raises GuardViolationError."""
        with self.assertRaises(GuardViolationError):
            HttpRpcTransport(health_path=None, pause_path="/tmp/fake_pause")
        with self.assertRaises(GuardViolationError):
            HttpRpcTransport(health_path="/tmp/fake_health", pause_path=None)

    def test_stale_health_reject(self) -> None:
        """Ensures stale health timestamp (> 1.0s) or future timestamp (>0.5s) is rejected."""
        now = time.time()
        health_file = os.path.join(self.retained_dir, "health_stale.json")
        with open(health_file, "w") as f:
            json.dump({
                "healthy": True,
                "fail_closed": False,
                "status": "ALIGNED",
                "timestamp_wall": now - 1.5,  # 1.5s old > 1.0s
            }, f)

        ok, reason = check_health_file(health_file, now_wall=now)
        self.assertFalse(ok)
        self.assertIn("stale_age", reason)

        # Future timestamp test
        health_future = os.path.join(self.retained_dir, "health_future.json")
        with open(health_future, "w") as f:
            json.dump({
                "healthy": True,
                "fail_closed": False,
                "status": "ALIGNED",
                "timestamp_wall": now + 0.8,  # > 0.5s ahead
            }, f)
        ok, reason = check_health_file(health_future, now_wall=now)
        self.assertFalse(ok)
        self.assertIn("future_timestamp_ahead", reason)

    def test_unhealthy_or_unaligned_reject(self) -> None:
        """Ensures healthy=False, fail_closed=True, or non-ALIGNED status is rejected."""
        now = time.time()
        health_bad = os.path.join(self.retained_dir, "health_bad.json")

        # 1. fail_closed True
        with open(health_bad, "w") as f:
            json.dump({
                "healthy": True,
                "fail_closed": True,
                "status": "ALIGNED",
                "timestamp_wall": now,
            }, f)
        ok, reason = check_health_file(health_bad, now_wall=now)
        self.assertFalse(ok)
        self.assertIn("fail_closed", reason)

        # 2. healthy False
        with open(health_bad, "w") as f:
            json.dump({
                "healthy": False,
                "fail_closed": False,
                "status": "ALIGNED",
                "timestamp_wall": now,
            }, f)
        ok, reason = check_health_file(health_bad, now_wall=now)
        self.assertFalse(ok)
        self.assertIn("health_status_not_healthy", reason)

        # 3. status UNALIGNED
        with open(health_bad, "w") as f:
            json.dump({
                "healthy": True,
                "fail_closed": False,
                "status": "UNALIGNED",
                "timestamp_wall": now,
            }, f)
        ok, reason = check_health_file(health_bad, now_wall=now)
        self.assertFalse(ok)
        self.assertIn("not_aligned_status", reason)

    def test_zero_dispatch_on_pause(self) -> None:
        """Ensures that when pause file is active, zero dispatches occur."""
        pause_file = os.path.join(self.retained_dir, "active_pause.json")
        with open(pause_file, "w") as f:
            json.dump({"paused": True, "reason": "emergency_test_pause"}, f)

        health_file = os.path.join(self.retained_dir, "health_ok.json")
        with open(health_file, "w") as f:
            json.dump({
                "healthy": True,
                "fail_closed": False,
                "status": "ALIGNED",
                "timestamp_wall": time.time(),
            }, f)

        transport = HttpRpcTransport(
            rpc_url=ALLOWED_RPC_URL,
            health_path=health_file,
            pause_path=pause_file,
        )

        with self.assertRaises(GuardViolationError) as ctx:
            transport.dispatch_batch([{"id": 1, "method": "eth_chainId", "params": []}], 5.0)

        self.assertIn("RPC_PAUSED", str(ctx.exception))
        self.assertEqual(transport.subcalls_count, 0)

    # -----------------------------------------------------------------------
    # 5. EIP-1967 Slot Formatting & Padding Tests
    # -----------------------------------------------------------------------

    def test_slot_padding_wrong(self) -> None:
        """Tests that dirty upper 12 bytes in EIP-1967 slot triggers SLOT_PADDING_WRONG."""
        # Upper 12 bytes contains 01
        dirty_slot = "0x" + ("0" * 22) + "01" + "c6b81b429797e0f555440b70cd99e032d7ae947e"
        status, impl_addr, err = parse_and_validate_eip1967_slot(dirty_slot)
        self.assertEqual(status, "SLOT_PADDING_WRONG")
        self.assertIsNone(impl_addr)
        self.assertIn("dirty_upper_12_bytes", err or "")

    def test_zero_impl_no_query(self) -> None:
        """Tests that all-zero slot marks NO_EIP1967_IMPL_NOT_NONPROXY_PROOF and doesn't query 0x0."""
        zero_slot = "0x" + "0" * 64
        status, impl_addr, err = parse_and_validate_eip1967_slot(zero_slot)
        self.assertEqual(status, "NO_EIP1967_IMPL_NOT_NONPROXY_PROOF")
        self.assertIsNone(impl_addr)
        self.assertIsNone(err)

        # Ensure collector does not dispatch eth_getCode to address 0x0
        fixture = build_default_injected_fixture()
        # Set WETH slot to all zeros
        fixture["storageMap"][(CASH_TOKEN_WETH.lower(), EIP1967_IMPLEMENTATION_SLOT.lower())] = zero_slot
        transport = InjectedTransport(fixture)
        collector = AssetIdentityCollector(transport=transport)
        evidence = collector.collect()

        weth_info = evidence["tokens_data"][CASH_TOKEN_WETH]
        self.assertEqual(weth_info["eip1967_status"], "NO_EIP1967_IMPL_NOT_NONPROXY_PROOF")
        self.assertIsNone(weth_info["eip1967_impl_address"])

        # Check all dispatched requests for address 0x00...
        for batch in transport.dispatched_batches:
            for req in batch:
                if req.get("method") == "eth_getCode":
                    addr = req.get("params", [""])[0].lower()
                    self.assertNotEqual(addr, "0x" + "0" * 40)

    # -----------------------------------------------------------------------
    # 6. Source Bytes Comparison & Mismatches
    # -----------------------------------------------------------------------

    def test_source_bytes_mismatch(self) -> None:
        """Tests that bytecode mismatch is detected and reported with numeric delta, without raising exception."""
        fixture = build_default_injected_fixture()
        # Mutate WETH runtime code in fixture
        orig_code = fixture["codeMap"][CASH_TOKEN_WETH.lower()]
        mutated_code = orig_code + "ffff"  # Add 2 extra bytes
        fixture["codeMap"][CASH_TOKEN_WETH.lower()] = mutated_code

        transport = InjectedTransport(fixture)
        collector = AssetIdentityCollector(transport=transport)
        evidence = collector.collect()

        comp = evidence["comparisons"][CASH_TOKEN_WETH]
        self.assertEqual(comp["status"], "COMPARED")
        self.assertFalse(comp["exact_match"])
        self.assertEqual(comp["delta_len"], 2)  # Exactly 2 bytes longer
        self.assertGreater(comp["byte_mismatches_count"], 0)

    def test_mock_not_onchain(self) -> None:
        """Tests that empty code (0x) is marked as EMPTY_CODE / 0 bytes length."""
        fixture = build_default_injected_fixture()
        fixture["codeMap"][CASH_TOKEN_USDG.lower()] = "0x"
        transport = InjectedTransport(fixture)
        collector = AssetIdentityCollector(transport=transport)
        evidence = collector.collect()

        usdg_info = evidence["tokens_data"][CASH_TOKEN_USDG]
        self.assertEqual(usdg_info["runtime_code_bytes_len"], 0)
        self.assertEqual(usdg_info["runtime_code_sha256"], "EMPTY_CODE")

    # -----------------------------------------------------------------------
    # 7. Budgets & Degeneracy & Dynamic Verdicts
    # -----------------------------------------------------------------------

    def test_wall_and_subcall_budgets(self) -> None:
        """Tests budget enforcement in HttpRpcTransport."""
        health_file = os.path.join(self.retained_dir, "health_budget.json")
        pause_file = os.path.join(self.retained_dir, "pause_budget.json")
        with open(health_file, "w") as f:
            json.dump({
                "healthy": True,
                "fail_closed": False,
                "status": "ALIGNED",
                "timestamp_wall": time.time(),
            }, f)
        with open(pause_file, "w") as f:
            json.dump({"paused": False}, f)

        # 1. Subcall limit 2
        transport = HttpRpcTransport(
            health_path=health_file,
            pause_path=pause_file,
            max_subcalls=2,
        )
        transport.subcalls_count = 2
        with self.assertRaises(SubcallBudgetExceededError):
            transport.dispatch_batch([{"id": 1, "method": "eth_chainId", "params": []}], 5.0)

        # 2. Wall clock exceeded
        transport_wall = HttpRpcTransport(
            health_path=health_file,
            pause_path=pause_file,
            max_wall_s=0.1,
        )
        transport_wall.start_wall_time = time.time() - 0.2
        with self.assertRaises(WallBudgetExceededError):
            transport_wall.dispatch_batch([{"id": 1, "method": "eth_chainId", "params": []}], 5.0)

    def test_dynamic_verdict_assembly(self) -> None:
        """Verifies that verdict summary is dynamically assembled and flips based on variables."""
        fixture = build_default_injected_fixture()
        transport = InjectedTransport(fixture)
        collector = AssetIdentityCollector(transport=transport)
        evidence = collector.collect()

        verdict = evidence["assembled_verdict"]
        self.assertIn("链ID=4663", verdict["dynamic_summary"])
        self.assertIn("代币0x0bd7代理状态=EIP1967_IMPL_FOUND", verdict["dynamic_summary"])
        self.assertTrue(verdict["negative_verdict_acceptable"])

    def test_degeneracy_detection(self) -> None:
        """Verifies degeneracy detection when sample size < 2."""
        collector = AssetIdentityCollector(transport=InjectedTransport(build_default_injected_fixture()))
        # Empty tokens data
        degen = collector._evaluate_degeneracy({}, {})
        self.assertTrue(degen["is_degenerate"])
        self.assertIn("token_sample_count=0<2", degen["reasons"])


if __name__ == "__main__":
    unittest.main()
