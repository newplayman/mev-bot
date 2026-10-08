#!/usr/bin/env python3
"""Unit and fixture tests for t007_fillsim_tracegas.py.

Strict adherence to unattended constraints:
- No network/RPC/SSH/HTTP/browser
- No deleting ANY files (retains fixtures under external TMPDIR via mkdtemp)
- Object identity preservation verified
- Fail-closed output error propagation verified
- Strict non-bool hex gas validation verified
- Collision ambiguous UNKNOWN verified (no last-wins)
- Frozen SHA-256 verification and mismatch rejection verified
"""

import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

# Ensure module can be imported
sys.path.insert(0, str(Path(__file__).parent))

from ops.tri3.t007_fillsim_tracegas import (
    DEFAULT_FROZEN_PATH,
    EXPECTED_FROZEN_SHA256,
    SCHEMA_FILLSIM_TRACEGAS_JOINED,
    SCHEMA_FILLSIM_TRACEGAS_SUMMARY,
    SCHEMA_TRACEGAS_EVENT,
    SCHEMA_TRACEGAS_RUN_END,
    TracegasRecorder,
    compute_file_sha256,
    install_tracegas_hook,
    join_fillsim_and_tracegas,
    load_frozen_fillsim,
    uninstall_tracegas_hook,
    validate_hex_gas,
)


class MockRpc:
    """Mock RPC class emulating shadow_candidate_fillsim.Rpc."""

    def __init__(self, canned_response: Any = None, canned_exc: Exception | None = None):
        self.canned_response = canned_response
        self.canned_exc = canned_exc
        self.calls: list[tuple[str, list[Any]]] = []

    def call(self, method: str, params: list[Any]) -> Any:
        self.calls.append((method, params))
        if self.canned_exc is not None:
            raise self.canned_exc
        return self.canned_response


class TestT007TracegasWrapper(unittest.TestCase):
    """Test suite covering all mandated properties of wrapper and joiner."""

    def setUp(self):
        # Create non-cleaned external tmpdir (no deleting any files)
        self.test_dir = Path(tempfile.mkdtemp(prefix="t007c_test_fixture_"))
        uninstall_tracegas_hook(MockRpc)

    def tearDown(self):
        uninstall_tracegas_hook(MockRpc)

    def test_frozen_sourcehash_exact_and_mismatch(self):
        """Verify dynamic loader verifies exact SHA-256 and rejects mismatch."""
        # 1. Verify actual frozen file matches expected hash
        self.assertTrue(DEFAULT_FROZEN_PATH.is_file(), f"Frozen path missing: {DEFAULT_FROZEN_PATH}")
        actual_hash = compute_file_sha256(DEFAULT_FROZEN_PATH)
        self.assertEqual(
            actual_hash,
            EXPECTED_FROZEN_SHA256,
            f"Frozen SHA mismatch: expected {EXPECTED_FROZEN_SHA256}, got {actual_hash}",
        )

        # 2. Loading correct frozen simulator should succeed
        mod = load_frozen_fillsim(DEFAULT_FROZEN_PATH)
        self.assertTrue(hasattr(mod, "Rpc"))
        self.assertTrue(hasattr(mod, "main"))

        # 3. Create a mutated file with different hash; loading must reject
        mutated_file = self.test_dir / "mutated_fillsim.py"
        mutated_file.write_text("# mutated simulator content\nprint('hello')\n", encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            load_frozen_fillsim(mutated_file)
        self.assertIn("Frozen source hash mismatch", str(ctx.exception))

    def test_actualreturnedobjectidentity_preservation(self):
        """Verify Rpc.call wrapper strictly preserves the returned object identity."""
        sidecar_path = self.test_dir / "tracegas_identity.jsonl"
        recorder = TracegasRecorder(sidecar_path, allow_custom_path=True)

        original_dict_object = {
            "ok": True,
            "result": {
                "type": "CALL",
                "gasUsed": "0x5208",
                "output": "0x",
            },
            "rtt_ms": 12.34,
        }

        mock = MockRpc(canned_response=original_dict_object)
        install_tracegas_hook(MockRpc, recorder)

        call_params = [
            {"from": "0xaaa", "to": "0xbbb", "data": "0x1234", "gas": "0x100000", "value": "0x0"},
            {"blockHash": "0xcccc", "requireCanonical": True},
            {"tracer": "callTracer"},
        ]

        # Call via wrapped mock
        returned_result = mock.call("debug_traceCall", call_params)

        # Strict object identity check
        self.assertIs(
            returned_result,
            original_dict_object,
            "Returned object must be the EXACT SAME object instance (res is orig_res)",
        )
        recorder.emit_run_end()

    def test_gashex_invalid_missing_bool(self):
        """Verify strict non-bool hex gas validation and raw string preservation."""
        # 1. Boolean input disguised as int/anything -> MUST reject
        val, raw, status = validate_hex_gas(True)
        self.assertIsNone(val)
        self.assertEqual(status, "INVALID_TYPE_BOOL")
        self.assertEqual(raw, "True")

        val, raw, status = validate_hex_gas(False)
        self.assertIsNone(val)
        self.assertEqual(status, "INVALID_TYPE_BOOL")
        self.assertEqual(raw, "False")

        # 2. None or missing -> MISSING_GAS
        val, raw, status = validate_hex_gas(None)
        self.assertIsNone(val)
        self.assertEqual(status, "MISSING_GAS")
        self.assertIsNone(raw)

        # 3. Invalid hex string format -> INVALID_HEX_STRING or INVALID_HEX_PREFIX
        val, raw, status = validate_hex_gas("not_a_hex")
        self.assertIsNone(val)
        self.assertEqual(status, "INVALID_HEX_PREFIX")

        val, raw, status = validate_hex_gas("0xZZTOP")
        self.assertIsNone(val)
        self.assertEqual(status, "INVALID_HEX_STRING")

        val, raw, status = validate_hex_gas("0x")
        self.assertIsNone(val)
        self.assertEqual(status, "EMPTY_HEX_BODY")

        # 4. Valid hex string -> VALID
        val, raw, status = validate_hex_gas("0x186a0")
        self.assertEqual(val, 100000)
        self.assertEqual(raw, "0x186a0")
        self.assertEqual(status, "VALID")

        val, raw, status = validate_hex_gas("0X5208")
        self.assertEqual(val, 21000)
        self.assertEqual(raw, "0X5208")
        self.assertEqual(status, "VALID")

        # 5. Negative hex or int -> NEGATIVE_GAS
        val, raw, status = validate_hex_gas(-10)
        self.assertIsNone(val)
        self.assertEqual(status, "NEGATIVE_GAS")

    def test_rpc_error_preservation_and_recording(self):
        """Verify RPC errors and exceptions are faithfully recorded without hiding."""
        sidecar_path = self.test_dir / "tracegas_errors.jsonl"
        recorder = TracegasRecorder(sidecar_path, allow_custom_path=True)

        error_response = {
            "ok": False,
            "error_kind": "JSON_RPC_ERROR",
            "error": {"code": -32000, "message": "gas required exceeds allowance"},
            "rtt_ms": 5.5,
        }

        mock = MockRpc(canned_response=error_response)
        install_tracegas_hook(MockRpc, recorder)

        params = [
            {"from": "0x11", "to": "0x22", "data": "0xaa", "gas": "0x5000", "value": "0x0"},
            {"blockHash": "0x33", "requireCanonical": True},
        ]
        res = mock.call("debug_traceCall", params)
        self.assertIs(res, error_response)

        # Test uncaught transport exception
        mock_exc = MockRpc(canned_exc=ConnectionResetError("Socket reset by peer"))
        with self.assertRaises(ConnectionResetError):
            mock_exc.call("debug_traceCall", params)

        stats = recorder.emit_run_end()
        self.assertEqual(stats["rpc_error_calls"], 1)
        self.assertEqual(stats["transport_error_calls"], 1)

        # Inspect sidecar lines
        lines = [
            json.loads(line)
            for line in sidecar_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        # Should have 2 events and 1 run_end
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0]["rpc_ok"], False)
        self.assertEqual(lines[0]["rpc_error_kind"], "JSON_RPC_ERROR")
        self.assertEqual(lines[1]["rpc_ok"], False)
        self.assertEqual(lines[1]["rpc_error_kind"], "UNCAUGHT_EXCEPTION")

    def test_output_failure_propagates_failclosed(self):
        """Verify sidecar file write failure propagates fail-closed without coverage loss."""
        sidecar_path = self.test_dir / "tracegas_failclosed.jsonl"
        recorder = TracegasRecorder(sidecar_path, allow_custom_path=True)
        # Force close file to trigger write failure
        recorder._file.close()

        mock = MockRpc(canned_response={"ok": True, "result": {"gasUsed": "0x100"}})
        install_tracegas_hook(MockRpc, recorder)

        params = [
            {"from": "0x1", "to": "0x2", "data": "0x3", "gas": "0x4"},
            {"blockHash": "0x5", "requireCanonical": True},
        ]

        with self.assertRaises((ValueError, OSError)):
            mock.call("debug_traceCall", params)

    def test_duplicate_conflict_ambiguous_unknown(self):
        """Verify repeated calldata collisions result in strict ambiguous UNKNOWN (no last-wins)."""
        calldata = "0xaabbccddee"
        cd_sha = hashlib.sha256(calldata.encode("utf-8")).hexdigest()
        block_hash = "0x9999999999999999999999999999999999999999999999999999999999999999"

        # Two candidate rows with identical collision key
        fillsim_rows = [
            {
                "schema": "shadow_fillsim_result_v1",
                "candidate_seq": 101,
                "quote_block": 1000,
                "target_block": 1001,
                "target_block_hash": block_hash,
                "from": "0x1111111111111111111111111111111111111111",
                "to": "0x2222222222222222222222222222222222222222",
                "calldata": calldata,
                "gas": "0x100000",
                "outcome": "ArbExecuted",
            },
            {
                "schema": "shadow_fillsim_result_v1",
                "candidate_seq": 102,
                "quote_block": 1000,
                "target_block": 1001,
                "target_block_hash": block_hash,
                "from": "0x1111111111111111111111111111111111111111",
                "to": "0x2222222222222222222222222222222222222222",
                "calldata": calldata,
                "gas": "0x100000",
                "outcome": "ArbSkipped",
            },
        ]

        tracegas_rows = [
            {
                "schema": SCHEMA_TRACEGAS_EVENT,
                "call_data_sha256": cd_sha,
                "block_hash": block_hash,
                "from": "0x1111111111111111111111111111111111111111",
                "to": "0x2222222222222222222222222222222222222222",
                "gas_limit_int": 1048576,
                "root_gas_used_int": 50000,
                "root_gas_used_raw": "0xc350",
                "gas_status": "VALID",
                "rpc_ok": True,
            }
        ]

        joined, summary = join_fillsim_and_tracegas(fillsim_rows, tracegas_rows)
        for row in joined:
            self.assertEqual(row["join_status"], "UNKNOWN_AMBIGUOUS_COLLISION")
            self.assertEqual(
                row["simulated_gas_used"],
                "UNKNOWN",
                "Gas must be stored as UNKNOWN rather than substituting zero or picking last-wins",
            )

    def test_missing_tracegas_explicit_unknown(self):
        """Verify missing tracegas records store explicit UNKNOWN (never zero substitution)."""
        fillsim_rows = [
            {
                "schema": "shadow_fillsim_result_v1",
                "candidate_seq": 201,
                "quote_block": 5000,
                "target_block": 5001,
                "target_block_hash": "0xaaaa",
                "from": "0xbbbb",
                "to": "0xcccc",
                "calldata": "0xdeadbeef",
                "gas": "0x10000",
                "outcome": "ArbExecuted",
            }
        ]
        tracegas_rows: list[dict[str, Any]] = []  # Empty sidecar

        joined, summary = join_fillsim_and_tracegas(fillsim_rows, tracegas_rows)
        self.assertEqual(len(joined), 1)
        self.assertEqual(joined[0]["join_status"], "UNKNOWN_MISSING_TRACEGAS")
        self.assertEqual(joined[0]["simulated_gas_used"], "UNKNOWN")
        self.assertNotEqual(joined[0]["simulated_gas_used"], 0, "Never substitute zero for missing gas!")

    def test_gas_identity_mismatch_and_cap_exceeded(self):
        """Verify request gas identity mismatch and strict raw gascap >= used."""
        calldata = "0x98765432"
        cd_sha = hashlib.sha256(calldata.encode("utf-8")).hexdigest()
        block_hash = "0x8888"

        # Case 1: Gas limit mismatch
        fillsim_rows = [
            {
                "schema": "shadow_fillsim_result_v1",
                "candidate_seq": 301,
                "quote_block": 100,
                "target_block": 101,
                "target_block_hash": block_hash,
                "from": "0x1",
                "to": "0x2",
                "calldata": calldata,
                "gas": "0x20000",  # 131072
            }
        ]
        tracegas_rows = [
            {
                "schema": SCHEMA_TRACEGAS_EVENT,
                "call_data_sha256": cd_sha,
                "block_hash": block_hash,
                "from": "0x1",
                "to": "0x2",
                "gas_limit_int": 65536,  # 0x10000 mismatch!
                "root_gas_used_int": 50000,
                "gas_status": "VALID",
                "rpc_ok": True,
            }
        ]
        joined, _ = join_fillsim_and_tracegas(fillsim_rows, tracegas_rows)
        self.assertEqual(joined[0]["join_status"], "UNKNOWN_GAS_IDENTITY_MISMATCH")
        self.assertEqual(joined[0]["simulated_gas_used"], "UNKNOWN")

        # Case 2: Gas used exceeds gas cap
        tracegas_rows_cap = [
            {
                "schema": SCHEMA_TRACEGAS_EVENT,
                "call_data_sha256": cd_sha,
                "block_hash": block_hash,
                "from": "0x1",
                "to": "0x2",
                "gas_limit_int": 131072,
                "root_gas_used_int": 2_500_000,  # Exceeds default cap 2_000_000
                "gas_status": "VALID",
                "rpc_ok": True,
            }
        ]
        joined_cap, _ = join_fillsim_and_tracegas(fillsim_rows, tracegas_rows_cap, gas_cap=2_000_000)
        self.assertEqual(joined_cap[0]["join_status"], "GAS_EXCEEDS_CAP")
        self.assertEqual(joined_cap[0]["simulated_gas_used"], "UNKNOWN")

    def test_independent_per_offset_measurement_and_degeneracy(self):
        """Verify offset 1 and offset 2 are computed independently and degeneracy is reported."""
        fillsim_rows = []
        tracegas_rows = []

        # Create 6 samples for offset 1 (valid n >= 5), and 1 sample for offset 2 (degenerate n < 5)
        for i in range(6):
            cd = f"0x1111{i:04x}"
            cd_sha = hashlib.sha256(cd.encode("utf-8")).hexdigest()
            bhash = f"0xb{i:03x}"
            fillsim_rows.append({
                "schema": "shadow_fillsim_result_v1",
                "candidate_seq": 1000 + i,
                "quote_block": 100,
                "target_block": 101,  # Offset +1
                "target_block_hash": bhash,
                "from": "0xfrom",
                "to": "0xto",
                "calldata": cd,
                "gas": "0x50000",
            })
            tracegas_rows.append({
                "schema": SCHEMA_TRACEGAS_EVENT,
                "call_data_sha256": cd_sha,
                "block_hash": bhash,
                "from": "0xfrom",
                "to": "0xto",
                "gas_limit_int": 327680,
                "root_gas_used_int": 20000 + i * 1000,
                "root_gas_used_raw": hex(20000 + i * 1000),
                "gas_status": "VALID",
                "rpc_ok": True,
            })

        # Single sample for offset 2
        cd_off2 = "0x22220000"
        cd_sha2 = hashlib.sha256(cd_off2.encode("utf-8")).hexdigest()
        bhash2 = "0xb999"
        fillsim_rows.append({
            "schema": "shadow_fillsim_result_v1",
            "candidate_seq": 2000,
            "quote_block": 100,
            "target_block": 102,  # Offset +2
            "target_block_hash": bhash2,
            "from": "0xfrom",
            "to": "0xto",
            "calldata": cd_off2,
            "gas": "0x50000",
        })
        tracegas_rows.append({
            "schema": SCHEMA_TRACEGAS_EVENT,
            "call_data_sha256": cd_sha2,
            "block_hash": bhash2,
            "from": "0xfrom",
            "to": "0xto",
            "gas_limit_int": 327680,
            "root_gas_used_int": 25000,
            "root_gas_used_raw": hex(25000),
            "gas_status": "VALID",
            "rpc_ok": True,
        })

        joined, summary = join_fillsim_and_tracegas(fillsim_rows, tracegas_rows)
        off1 = summary["offsets"]["offset_1"]
        off2 = summary["offsets"]["offset_2"]

        # Offset 1 is valid (n=6 >= 5)
        self.assertFalse(off1["is_degenerate"])
        self.assertEqual(off1["total_candidates"], 6)
        self.assertEqual(off1["valid_gas_count"], 6)
        self.assertEqual(off1["gas_used_min"], 20000)
        self.assertEqual(off1["gas_used_max"], 25000)
        self.assertEqual(off1["l1_gas_fee"], "UNKNOWN")

        # Offset 2 is degenerate (n=1 < 5)
        self.assertTrue(off2["is_degenerate"])
        self.assertIn("分档样本量过小", off2["degeneracy_reason"])
        self.assertIn("DEGENERATE", off2["verdict"])

        # Overall verdict excludes degenerate partition
        adjudication = summary["adjudication_excluding_degenerates"]
        self.assertIn("Offset+2", adjudication)
        self.assertIn("已排除出总判", adjudication)

    def test_verdict_sentences_dynamically_assembled(self):
        """Verify verdicts are dynamically composed from criteria and flip with data."""
        # 1. Low coverage dataset -> flips to negative verdict
        fillsim_rows = []
        for i in range(10):
            fillsim_rows.append({
                "schema": "shadow_fillsim_result_v1",
                "candidate_seq": 400 + i,
                "quote_block": 100,
                "target_block": 101,
                "target_block_hash": f"0xh{i}",
                "from": "0xf",
                "to": "0xt",
                "calldata": f"0xcd{i}",
                "gas": "0x10000",
            })
        # Empty tracegas -> 0% coverage
        _, summary_low = join_fillsim_and_tracegas(fillsim_rows, [])
        off1_low = summary_low["offsets"]["offset_1"]
        self.assertTrue(off1_low["is_degenerate"])
        self.assertIn("DEGENERATE", off1_low["verdict"])

        # 2. Add enough tracegas records to satisfy >95% coverage
        tracegas_rows = []
        for i in range(10):
            cd_sha = hashlib.sha256(f"0xcd{i}".encode("utf-8")).hexdigest()
            tracegas_rows.append({
                "schema": SCHEMA_TRACEGAS_EVENT,
                "call_data_sha256": cd_sha,
                "block_hash": f"0xh{i}",
                "from": "0xf",
                "to": "0xt",
                "gas_limit_int": 65536,
                "root_gas_used_int": 21000,
                "root_gas_used_raw": "0x5208",
                "gas_status": "VALID",
                "rpc_ok": True,
            })
        _, summary_high = join_fillsim_and_tracegas(fillsim_rows, tracegas_rows)
        off1_high = summary_high["offsets"]["offset_1"]
        self.assertFalse(off1_high["is_degenerate"])
        self.assertIn("达到完整测量标准", off1_high["verdict"])

    def test_runtime_path_prefix_enforcement(self):
        """Verify strict enforcement of /home/ubuntu/hotpath/t007_census_ path prefix in runtime."""
        illegal_path = Path("/tmp/evil_path/tracegas.jsonl")
        # Without allow_custom_path or env var, should raise ValueError
        with self.assertRaises(ValueError) as ctx:
            TracegasRecorder(illegal_path, allow_custom_path=False)
        self.assertIn("/home/ubuntu/hotpath/t007_census_", str(ctx.exception))

        # With env var override, allowed
        os.environ["ALLOW_CUSTOM_TRACEGAS_PATH"] = "1"
        try:
            rec = TracegasRecorder(self.test_dir / "env_allowed.jsonl", allow_custom_path=False)
            rec.emit_run_end()
        finally:
            del os.environ["ALLOW_CUSTOM_TRACEGAS_PATH"]

    def test_passthrough_non_tracecall_methods(self):
        """Verify non-debug_traceCall RPC methods are passed through untouched without recording."""
        sidecar_path = self.test_dir / "passthrough.jsonl"
        recorder = TracegasRecorder(sidecar_path, allow_custom_path=True)
        block_response = {"ok": True, "result": {"number": "0x10", "hash": "0xabc"}}
        mock = MockRpc(canned_response=block_response)
        install_tracegas_hook(MockRpc, recorder)

        res = mock.call("eth_getBlockByNumber", ["0x10", False])
        self.assertIs(res, block_response)

        run_end = recorder.emit_run_end()
        self.assertEqual(run_end["total_calls"], 0, "Non-trace calls must not increment tracegas counts")

    def test_offline_join_cli_invocation(self):
        """Verify CLI 'join' command produces valid JSONL and summary JSON."""
        fillsim_file = self.test_dir / "cli_fillsim.jsonl"
        tracegas_file = self.test_dir / "cli_tracegas.jsonl"
        output_file = self.test_dir / "cli_joined.jsonl"
        summary_file = self.test_dir / "cli_summary.json"

        calldata = "0xdead1234"
        cd_sha = hashlib.sha256(calldata.encode("utf-8")).hexdigest()

        fillsim_file.write_text(
            json.dumps({
                "schema": "shadow_fillsim_result_v1",
                "candidate_seq": 999,
                "quote_block": 100,
                "target_block": 101,
                "target_block_hash": "0x7777",
                "from": "0x1111",
                "to": "0x2222",
                "calldata": calldata,
                "gas": "0x30000",
            }) + "\n",
            encoding="utf-8",
        )

        tracegas_file.write_text(
            json.dumps({
                "schema": SCHEMA_TRACEGAS_EVENT,
                "call_data_sha256": cd_sha,
                "block_hash": "0x7777",
                "from": "0x1111",
                "to": "0x2222",
                "gas_limit_int": 196608,
                "root_gas_used_int": 42000,
                "root_gas_used_raw": "0xa410",
                "gas_status": "VALID",
                "rpc_ok": True,
            }) + "\n",
            encoding="utf-8",
        )

        # Call main with CLI args
        orig_argv = sys.argv
        sys.argv = [
            "t007_fillsim_tracegas.py",
            "join",
            "--fillsim",
            str(fillsim_file),
            "--tracegas",
            str(tracegas_file),
            "--output",
            str(output_file),
            "--summary",
            str(summary_file),
        ]
        try:
            from ops.tri3.t007_fillsim_tracegas import main
            ret = main()
            self.assertEqual(ret, 0)
        finally:
            sys.argv = orig_argv

        self.assertTrue(output_file.is_file())
        self.assertTrue(summary_file.is_file())
        summary_data = json.loads(summary_file.read_text(encoding="utf-8"))
        self.assertEqual(summary_data["schema"], SCHEMA_FILLSIM_TRACEGAS_SUMMARY)
        self.assertEqual(summary_data["offsets"]["offset_1"]["matched_count"], 1)
        self.assertEqual(summary_data["offsets"]["offset_1"]["gas_used_avg"], 42000.0)

    def test_retains_fixtures_without_deletion(self):
        """Verify fixture directory is retained and not deleted."""
        self.assertTrue(self.test_dir.is_dir())
        self.assertTrue(os.path.exists(self.test_dir))


if __name__ == "__main__":
    unittest.main()
