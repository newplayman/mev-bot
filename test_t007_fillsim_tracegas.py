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
- Zero-trust independent raw gas decode & fabricated label rejection verified
- Request gas limits exact match <= 2e6 verified
- 20-byte address, 32-byte hash, even-sized hex calldata verified
- Canonical sidecar requirement verified
- Bool block offset rejection verified
- Reverted simulation real gas with separate status/costreason verified
- Production CLI forbidding --allow-custom-path verified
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
    decode_raw_hex_gas,
    install_tracegas_hook,
    is_valid_32byte_hash,
    is_valid_even_hex,
    is_valid_hex_address,
    join_fillsim_and_tracegas,
    load_frozen_fillsim,
    parse_request_gas_limit,
    uninstall_tracegas_hook,
    validate_block_offset,
    validate_hex_gas,
)

# Standard valid test fixtures
STD_ADDR_FROM = "0x" + "11" * 20
STD_ADDR_TO = "0x" + "22" * 20
STD_BLOCK_HASH = "0x" + "aa" * 32
STD_CALLDATA = "0xdeadbeef"  # 8 hex chars (even)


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
        self.assertTrue(DEFAULT_FROZEN_PATH.is_file(), f"Frozen path missing: {DEFAULT_FROZEN_PATH}")
        actual_hash = compute_file_sha256(DEFAULT_FROZEN_PATH)
        self.assertEqual(
            actual_hash,
            EXPECTED_FROZEN_SHA256,
            f"Frozen SHA mismatch: expected {EXPECTED_FROZEN_SHA256}, got {actual_hash}",
        )

        mod = load_frozen_fillsim(DEFAULT_FROZEN_PATH)
        self.assertTrue(hasattr(mod, "Rpc"))
        self.assertTrue(hasattr(mod, "main"))

        # Create mutated file with different hash; loading must reject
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
            {"from": STD_ADDR_FROM, "to": STD_ADDR_TO, "data": STD_CALLDATA, "gas": "0x100000", "value": "0x0"},
            {"blockHash": STD_BLOCK_HASH, "requireCanonical": True},
            {"tracer": "callTracer"},
        ]

        returned_result = mock.call("debug_traceCall", call_params)

        self.assertIs(
            returned_result,
            original_dict_object,
            "Returned object must be the EXACT SAME object instance (res is orig_res)",
        )
        recorder.emit_run_end()

    def test_gashex_invalid_missing_bool(self):
        """Verify strict non-bool hex gas validation and raw string preservation."""
        val, raw, status = validate_hex_gas(True)
        self.assertIsNone(val)
        self.assertEqual(status, "INVALID_TYPE_BOOL")
        self.assertEqual(raw, "True")

        val, raw, status = validate_hex_gas(False)
        self.assertIsNone(val)
        self.assertEqual(status, "INVALID_TYPE_BOOL")
        self.assertEqual(raw, "False")

        val, raw, status = validate_hex_gas(None)
        self.assertIsNone(val)
        self.assertEqual(status, "MISSING_GAS")
        self.assertIsNone(raw)

        val, raw, status = validate_hex_gas("not_a_hex")
        self.assertIsNone(val)
        self.assertEqual(status, "INVALID_HEX_PREFIX")

        val, raw, status = validate_hex_gas("0xZZTOP")
        self.assertIsNone(val)
        self.assertEqual(status, "INVALID_HEX_STRING")

        val, raw, status = validate_hex_gas("0x")
        self.assertIsNone(val)
        self.assertEqual(status, "EMPTY_HEX_BODY")

        val, raw, status = validate_hex_gas("0x186a0")
        self.assertEqual(val, 100000)
        self.assertEqual(raw, "0x186a0")
        self.assertEqual(status, "VALID")

        val, raw, status = validate_hex_gas("0X5208")
        self.assertEqual(val, 21000)
        self.assertEqual(raw, "0X5208")
        self.assertEqual(status, "VALID")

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
            {"from": STD_ADDR_FROM, "to": STD_ADDR_TO, "data": STD_CALLDATA, "gas": "0x5000", "value": "0x0"},
            {"blockHash": STD_BLOCK_HASH, "requireCanonical": True},
        ]
        res = mock.call("debug_traceCall", params)
        self.assertIs(res, error_response)

        mock_exc = MockRpc(canned_exc=ConnectionResetError("Socket reset by peer"))
        with self.assertRaises(ConnectionResetError):
            mock_exc.call("debug_traceCall", params)

        stats = recorder.emit_run_end()
        self.assertEqual(stats["rpc_error_calls"], 1)
        self.assertEqual(stats["transport_error_calls"], 1)

        lines = [
            json.loads(line)
            for line in sidecar_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0]["rpc_ok"], False)
        self.assertEqual(lines[0]["rpc_error_kind"], "JSON_RPC_ERROR")
        self.assertEqual(lines[1]["rpc_ok"], False)
        self.assertEqual(lines[1]["rpc_error_kind"], "UNCAUGHT_EXCEPTION")

    def test_output_failure_propagates_failclosed(self):
        """Verify sidecar file write failure propagates fail-closed without coverage loss."""
        sidecar_path = self.test_dir / "tracegas_failclosed.jsonl"
        recorder = TracegasRecorder(sidecar_path, allow_custom_path=True)
        recorder._file.close()

        mock = MockRpc(canned_response={"ok": True, "result": {"gasUsed": "0x100"}})
        install_tracegas_hook(MockRpc, recorder)

        params = [
            {"from": STD_ADDR_FROM, "to": STD_ADDR_TO, "data": STD_CALLDATA, "gas": "0x40000"},
            {"blockHash": STD_BLOCK_HASH, "requireCanonical": True},
        ]

        with self.assertRaises((ValueError, OSError)):
            mock.call("debug_traceCall", params)

    def test_duplicate_conflict_ambiguous_unknown(self):
        """Verify repeated calldata collisions result in strict ambiguous UNKNOWN (no last-wins)."""
        cd_sha = hashlib.sha256(STD_CALLDATA.encode("utf-8")).hexdigest()

        fillsim_rows = [
            {
                "schema": "shadow_fillsim_result_v1",
                "candidate_seq": 101,
                "quote_block": 1000,
                "target_block": 1001,
                "target_block_hash": STD_BLOCK_HASH,
                "from": STD_ADDR_FROM,
                "to": STD_ADDR_TO,
                "calldata": STD_CALLDATA,
                "gas": "0x100000",
                "outcome": "ArbExecuted",
            },
            {
                "schema": "shadow_fillsim_result_v1",
                "candidate_seq": 102,
                "quote_block": 1000,
                "target_block": 1001,
                "target_block_hash": STD_BLOCK_HASH,
                "from": STD_ADDR_FROM,
                "to": STD_ADDR_TO,
                "calldata": STD_CALLDATA,
                "gas": "0x100000",
                "outcome": "ArbSkipped",
            },
        ]

        tracegas_rows = [
            {
                "schema": SCHEMA_TRACEGAS_EVENT,
                "call_data_sha256": cd_sha,
                "block_hash": STD_BLOCK_HASH,
                "from": STD_ADDR_FROM,
                "to": STD_ADDR_TO,
                "require_canonical": True,
                "gas_limit_int": 1048576,
                "root_gas_used_int": 50000,
                "root_gas_used_raw": "0xc350",
                "gas_status": "VALID",
                "rpc_ok": True,
            }
        ]

        joined, _ = join_fillsim_and_tracegas(fillsim_rows, tracegas_rows)
        for row in joined:
            self.assertEqual(row["join_status"], "UNKNOWN_AMBIGUOUS_COLLISION")
            self.assertEqual(row["simulated_gas_used"], "UNKNOWN")

    def test_missing_tracegas_explicit_unknown(self):
        """Verify missing tracegas records store explicit UNKNOWN (never zero substitution)."""
        fillsim_rows = [
            {
                "schema": "shadow_fillsim_result_v1",
                "candidate_seq": 201,
                "quote_block": 5000,
                "target_block": 5001,
                "target_block_hash": STD_BLOCK_HASH,
                "from": STD_ADDR_FROM,
                "to": STD_ADDR_TO,
                "calldata": STD_CALLDATA,
                "gas": "0x10000",
                "outcome": "ArbExecuted",
            }
        ]
        tracegas_rows: list[dict[str, Any]] = []

        joined, _ = join_fillsim_and_tracegas(fillsim_rows, tracegas_rows)
        self.assertEqual(len(joined), 1)
        self.assertEqual(joined[0]["join_status"], "UNKNOWN_MISSING_TRACEGAS")
        self.assertEqual(joined[0]["simulated_gas_used"], "UNKNOWN")

    def test_gas_identity_mismatch_and_cap_exceeded(self):
        """Verify request gas identity mismatch and strict raw gascap >= used."""
        cd_sha = hashlib.sha256(STD_CALLDATA.encode("utf-8")).hexdigest()

        # Case 1: Gas limit mismatch
        fillsim_rows = [
            {
                "schema": "shadow_fillsim_result_v1",
                "candidate_seq": 301,
                "quote_block": 100,
                "target_block": 101,
                "target_block_hash": STD_BLOCK_HASH,
                "from": STD_ADDR_FROM,
                "to": STD_ADDR_TO,
                "calldata": STD_CALLDATA,
                "gas": "0x20000",  # 131072
            }
        ]
        tracegas_rows = [
            {
                "schema": SCHEMA_TRACEGAS_EVENT,
                "call_data_sha256": cd_sha,
                "block_hash": STD_BLOCK_HASH,
                "from": STD_ADDR_FROM,
                "to": STD_ADDR_TO,
                "require_canonical": True,
                "gas_limit_int": 65536,  # mismatch!
                "root_gas_used_int": 50000,
                "root_gas_used_raw": "0xc350",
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
                "block_hash": STD_BLOCK_HASH,
                "from": STD_ADDR_FROM,
                "to": STD_ADDR_TO,
                "require_canonical": True,
                "gas_limit_int": 131072,
                "root_gas_used_int": 2_500_000,  # Exceeds cap
                "root_gas_used_raw": hex(2_500_000),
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

        # 6 samples for offset 1 (valid n >= 5), and 1 sample for offset 2 (degenerate n < 5)
        for i in range(6):
            cd = f"0x1111{i:04x}"
            cd_sha = hashlib.sha256(cd.encode("utf-8")).hexdigest()
            bhash = f"0x{'b' * 60}{i:04x}"
            fillsim_rows.append({
                "schema": "shadow_fillsim_result_v1",
                "candidate_seq": 1000 + i,
                "quote_block": 100,
                "target_block": 101,  # Offset +1
                "target_block_hash": bhash,
                "from": STD_ADDR_FROM,
                "to": STD_ADDR_TO,
                "calldata": cd,
                "gas": "0x50000",
            })
            tracegas_rows.append({
                "schema": SCHEMA_TRACEGAS_EVENT,
                "call_data_sha256": cd_sha,
                "block_hash": bhash,
                "from": STD_ADDR_FROM,
                "to": STD_ADDR_TO,
                "require_canonical": True,
                "gas_limit_int": 327680,
                "root_gas_used_int": 20000 + i * 1000,
                "root_gas_used_raw": hex(20000 + i * 1000),
                "gas_status": "VALID",
                "rpc_ok": True,
            })

        # Single sample for offset 2
        cd_off2 = "0x22220000"
        cd_sha2 = hashlib.sha256(cd_off2.encode("utf-8")).hexdigest()
        bhash2 = f"0x{'c' * 64}"
        fillsim_rows.append({
            "schema": "shadow_fillsim_result_v1",
            "candidate_seq": 2000,
            "quote_block": 100,
            "target_block": 102,  # Offset +2
            "target_block_hash": bhash2,
            "from": STD_ADDR_FROM,
            "to": STD_ADDR_TO,
            "calldata": cd_off2,
            "gas": "0x50000",
        })
        tracegas_rows.append({
            "schema": SCHEMA_TRACEGAS_EVENT,
            "call_data_sha256": cd_sha2,
            "block_hash": bhash2,
            "from": STD_ADDR_FROM,
            "to": STD_ADDR_TO,
            "require_canonical": True,
            "gas_limit_int": 327680,
            "root_gas_used_int": 25000,
            "root_gas_used_raw": hex(25000),
            "gas_status": "VALID",
            "rpc_ok": True,
        })

        joined, summary = join_fillsim_and_tracegas(fillsim_rows, tracegas_rows)
        off1 = summary["offsets"]["offset_1"]
        off2 = summary["offsets"]["offset_2"]

        self.assertFalse(off1["is_degenerate"])
        self.assertEqual(off1["total_candidates"], 6)
        self.assertEqual(off1["valid_gas_count"], 6)
        self.assertEqual(off1["gas_used_min"], 20000)
        self.assertEqual(off1["gas_used_max"], 25000)
        self.assertEqual(off1["l1_gas_fee"], "UNKNOWN")

        self.assertTrue(off2["is_degenerate"])
        self.assertIn("分档样本量过小", off2["degeneracy_reason"])
        self.assertIn("DEGENERATE", off2["verdict"])

        adjudication = summary["adjudication_excluding_degenerates"]
        self.assertIn("Offset+2", adjudication)
        self.assertIn("已排除出总判", adjudication)

    def test_verdict_sentences_dynamically_assembled(self):
        """Verify verdicts are dynamically composed from criteria and flip with data."""
        fillsim_rows = []
        for i in range(10):
            fillsim_rows.append({
                "schema": "shadow_fillsim_result_v1",
                "candidate_seq": 400 + i,
                "quote_block": 100,
                "target_block": 101,
                "target_block_hash": f"0x{'a' * 60}{i:04x}",
                "from": STD_ADDR_FROM,
                "to": STD_ADDR_TO,
                "calldata": f"0xcd{i:02x}",
                "gas": "0x10000",
            })
        _, summary_low = join_fillsim_and_tracegas(fillsim_rows, [])
        off1_low = summary_low["offsets"]["offset_1"]
        self.assertTrue(off1_low["is_degenerate"])
        self.assertIn("DEGENERATE", off1_low["verdict"])

        tracegas_rows = []
        for i in range(10):
            cd_sha = hashlib.sha256(f"0xcd{i:02x}".encode("utf-8")).hexdigest()
            tracegas_rows.append({
                "schema": SCHEMA_TRACEGAS_EVENT,
                "call_data_sha256": cd_sha,
                "block_hash": f"0x{'a' * 60}{i:04x}",
                "from": STD_ADDR_FROM,
                "to": STD_ADDR_TO,
                "require_canonical": True,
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
        with self.assertRaises(ValueError) as ctx:
            TracegasRecorder(illegal_path, allow_custom_path=False)
        self.assertIn("/home/ubuntu/hotpath/t007_census_", str(ctx.exception))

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
        block_response = {"ok": True, "result": {"number": "0x10", "hash": STD_BLOCK_HASH}}
        mock = MockRpc(canned_response=block_response)
        install_tracegas_hook(MockRpc, recorder)

        res = mock.call("eth_getBlockByNumber", ["0x10", False])
        self.assertIs(res, block_response)

        run_end = recorder.emit_run_end()
        self.assertEqual(run_end["total_calls"], 0)

    def test_offline_join_cli_invocation(self):
        """Verify CLI 'join' command produces valid JSONL and summary JSON."""
        fillsim_file = self.test_dir / "cli_fillsim.jsonl"
        tracegas_file = self.test_dir / "cli_tracegas.jsonl"
        output_file = self.test_dir / "cli_joined.jsonl"
        summary_file = self.test_dir / "cli_summary.json"

        cd_sha = hashlib.sha256(STD_CALLDATA.encode("utf-8")).hexdigest()

        fillsim_file.write_text(
            json.dumps({
                "schema": "shadow_fillsim_result_v1",
                "candidate_seq": 999,
                "quote_block": 100,
                "target_block": 101,
                "target_block_hash": STD_BLOCK_HASH,
                "from": STD_ADDR_FROM,
                "to": STD_ADDR_TO,
                "calldata": STD_CALLDATA,
                "gas": "0x30000",
            }) + "\n",
            encoding="utf-8",
        )

        tracegas_file.write_text(
            json.dumps({
                "schema": SCHEMA_TRACEGAS_EVENT,
                "call_data_sha256": cd_sha,
                "block_hash": STD_BLOCK_HASH,
                "from": STD_ADDR_FROM,
                "to": STD_ADDR_TO,
                "require_canonical": True,
                "gas_limit_int": 196608,
                "root_gas_used_int": 42000,
                "root_gas_used_raw": "0xa410",
                "gas_status": "VALID",
                "rpc_ok": True,
            }) + "\n",
            encoding="utf-8",
        )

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

    # --- New tests specifically addressing zero-trust validation additions ---

    def test_fabricated_derived_gas_label_mismatch(self):
        """Verify independent raw gas decode detects and rejects fabricated declared int labels."""
        cd_sha = hashlib.sha256(STD_CALLDATA.encode("utf-8")).hexdigest()

        fillsim_rows = [
            {
                "schema": "shadow_fillsim_result_v1",
                "candidate_seq": 501,
                "quote_block": 100,
                "target_block": 101,
                "target_block_hash": STD_BLOCK_HASH,
                "from": STD_ADDR_FROM,
                "to": STD_ADDR_TO,
                "calldata": STD_CALLDATA,
                "gas": "0x50000",
            }
        ]
        # Fabricated label: declares root_gas_used_int=21000, but raw is 0xa410 (42000)
        tracegas_rows = [
            {
                "schema": SCHEMA_TRACEGAS_EVENT,
                "call_data_sha256": cd_sha,
                "block_hash": STD_BLOCK_HASH,
                "from": STD_ADDR_FROM,
                "to": STD_ADDR_TO,
                "require_canonical": True,
                "gas_limit_int": 327680,
                "root_gas_used_int": 21000,  # Fabricated!
                "root_gas_used_raw": "0xa410",  # Actual derived is 42000
                "gas_status": "VALID",
                "rpc_ok": True,
            }
        ]

        joined, _ = join_fillsim_and_tracegas(fillsim_rows, tracegas_rows)
        self.assertEqual(len(joined), 1)
        self.assertEqual(joined[0]["join_status"], "UNKNOWN_DERIVED_GAS_MISMATCH")
        self.assertEqual(joined[0]["simulated_gas_used"], "UNKNOWN")

    def test_missing_and_mismatched_request_limits(self):
        """Verify missing limits on either side or limit mismatch never matches."""
        cd_sha = hashlib.sha256(STD_CALLDATA.encode("utf-8")).hexdigest()

        # 1. Missing gas limit in fillsim
        f_no_limit = [{
            "schema": "shadow_fillsim_result_v1",
            "candidate_seq": 601,
            "quote_block": 100,
            "target_block": 101,
            "target_block_hash": STD_BLOCK_HASH,
            "from": STD_ADDR_FROM,
            "to": STD_ADDR_TO,
            "calldata": STD_CALLDATA,
            # gas omitted
        }]
        t_row = [{
            "schema": SCHEMA_TRACEGAS_EVENT,
            "call_data_sha256": cd_sha,
            "block_hash": STD_BLOCK_HASH,
            "from": STD_ADDR_FROM,
            "to": STD_ADDR_TO,
            "require_canonical": True,
            "gas_limit_int": 100000,
            "root_gas_used_raw": "0x5208",
            "root_gas_used_int": 21000,
            "gas_status": "VALID",
            "rpc_ok": True,
        }]
        joined1, _ = join_fillsim_and_tracegas(f_no_limit, t_row)
        self.assertIn("UNKNOWN_INVALID_REQUEST_GAS", joined1[0]["join_status"])
        self.assertEqual(joined1[0]["simulated_gas_used"], "UNKNOWN")

        # 2. Missing gas limit in sidecar
        f_row = [{
            "schema": "shadow_fillsim_result_v1",
            "candidate_seq": 602,
            "quote_block": 100,
            "target_block": 101,
            "target_block_hash": STD_BLOCK_HASH,
            "from": STD_ADDR_FROM,
            "to": STD_ADDR_TO,
            "calldata": STD_CALLDATA,
            "gas": "0x186a0",
        }]
        t_no_limit = [{
            "schema": SCHEMA_TRACEGAS_EVENT,
            "call_data_sha256": cd_sha,
            "block_hash": STD_BLOCK_HASH,
            "from": STD_ADDR_FROM,
            "to": STD_ADDR_TO,
            "require_canonical": True,
            # gas_limit_int omitted
            "root_gas_used_raw": "0x5208",
            "root_gas_used_int": 21000,
            "gas_status": "VALID",
            "rpc_ok": True,
        }]
        joined2, _ = join_fillsim_and_tracegas(f_row, t_no_limit)
        self.assertIn("UNKNOWN_MISSING_SIDECAR_GAS_LIMIT", joined2[0]["join_status"])
        self.assertEqual(joined2[0]["simulated_gas_used"], "UNKNOWN")

    def test_raw_hex_bool_and_bool_offset_rejected(self):
        """Verify bool disguised as int/string in raw gas or block offset is rejected."""
        cd_sha = hashlib.sha256(STD_CALLDATA.encode("utf-8")).hexdigest()

        # Case A: Bool block offset
        f_bool_offset = [{
            "schema": "shadow_fillsim_result_v1",
            "candidate_seq": 701,
            "quote_block": True,  # Bool integer!
            "target_block": 101,
            "target_block_hash": STD_BLOCK_HASH,
            "from": STD_ADDR_FROM,
            "to": STD_ADDR_TO,
            "calldata": STD_CALLDATA,
            "gas": "0x10000",
        }]
        t_row = [{
            "schema": SCHEMA_TRACEGAS_EVENT,
            "call_data_sha256": cd_sha,
            "block_hash": STD_BLOCK_HASH,
            "from": STD_ADDR_FROM,
            "to": STD_ADDR_TO,
            "require_canonical": True,
            "gas_limit_int": 65536,
            "root_gas_used_raw": "0x5208",
            "root_gas_used_int": 21000,
            "gas_status": "VALID",
            "rpc_ok": True,
        }]
        joinedA, _ = join_fillsim_and_tracegas(f_bool_offset, t_row)
        self.assertEqual(joinedA[0]["join_status"], "UNKNOWN_INVALID_BLOCK_OFFSET_BOOL_BLOCK_REJECTED")
        self.assertIsNone(joinedA[0]["offset"])

        # Case B: Bool root_gas_used_raw
        f_row = [{
            "schema": "shadow_fillsim_result_v1",
            "candidate_seq": 702,
            "quote_block": 100,
            "target_block": 101,
            "target_block_hash": STD_BLOCK_HASH,
            "from": STD_ADDR_FROM,
            "to": STD_ADDR_TO,
            "calldata": STD_CALLDATA,
            "gas": "0x10000",
        }]
        t_bool_raw = [{
            "schema": SCHEMA_TRACEGAS_EVENT,
            "call_data_sha256": cd_sha,
            "block_hash": STD_BLOCK_HASH,
            "from": STD_ADDR_FROM,
            "to": STD_ADDR_TO,
            "require_canonical": True,
            "gas_limit_int": 65536,
            "root_gas_used_raw": True,  # Bool raw!
            "root_gas_used_int": 1,
            "gas_status": "VALID",
            "rpc_ok": True,
        }]
        joinedB, _ = join_fillsim_and_tracegas(f_row, t_bool_raw)
        self.assertEqual(joinedB[0]["join_status"], "UNKNOWN_RAW_GAS_INVALID_INVALID_TYPE_BOOL")

    def test_non_canonical_rejected(self):
        """Verify sidecar with require_canonical False or missing is rejected."""
        cd_sha = hashlib.sha256(STD_CALLDATA.encode("utf-8")).hexdigest()

        f_row = [{
            "schema": "shadow_fillsim_result_v1",
            "candidate_seq": 801,
            "quote_block": 100,
            "target_block": 101,
            "target_block_hash": STD_BLOCK_HASH,
            "from": STD_ADDR_FROM,
            "to": STD_ADDR_TO,
            "calldata": STD_CALLDATA,
            "gas": "0x10000",
        }]
        t_non_canonical = [{
            "schema": SCHEMA_TRACEGAS_EVENT,
            "call_data_sha256": cd_sha,
            "block_hash": STD_BLOCK_HASH,
            "from": STD_ADDR_FROM,
            "to": STD_ADDR_TO,
            "require_canonical": False,  # Not True!
            "gas_limit_int": 65536,
            "root_gas_used_raw": "0x5208",
            "root_gas_used_int": 21000,
            "gas_status": "VALID",
            "rpc_ok": True,
        }]
        joined, _ = join_fillsim_and_tracegas(f_row, t_non_canonical)
        self.assertEqual(joined[0]["join_status"], "UNKNOWN_NON_CANONICAL")
        self.assertEqual(joined[0]["simulated_gas_used"], "UNKNOWN")

    def test_invalid_address_and_blockhash_formats(self):
        """Verify addresses must be 20-byte hex, blockhashes 32-byte hex, and calldata even-sized hex."""
        # 1. Invalid address (too short)
        f_bad_addr = [{
            "schema": "shadow_fillsim_result_v1",
            "candidate_seq": 901,
            "quote_block": 100,
            "target_block": 101,
            "target_block_hash": STD_BLOCK_HASH,
            "from": "0x123",  # Not 20-byte hex
            "to": STD_ADDR_TO,
            "calldata": STD_CALLDATA,
            "gas": "0x10000",
        }]
        joined1, _ = join_fillsim_and_tracegas(f_bad_addr, [])
        self.assertEqual(joined1[0]["join_status"], "UNKNOWN_INVALID_ADDRESS")

        # 2. Invalid blockhash (not 32 bytes)
        f_bad_hash = [{
            "schema": "shadow_fillsim_result_v1",
            "candidate_seq": 902,
            "quote_block": 100,
            "target_block": 101,
            "target_block_hash": "0xbeef",  # Not 32-byte hash
            "from": STD_ADDR_FROM,
            "to": STD_ADDR_TO,
            "calldata": STD_CALLDATA,
            "gas": "0x10000",
        }]
        joined2, _ = join_fillsim_and_tracegas(f_bad_hash, [])
        self.assertEqual(joined2[0]["join_status"], "UNKNOWN_INVALID_BLOCK_HASH")

        # 3. Odd-sized calldata
        f_odd_cd = [{
            "schema": "shadow_fillsim_result_v1",
            "candidate_seq": 903,
            "quote_block": 100,
            "target_block": 101,
            "target_block_hash": STD_BLOCK_HASH,
            "from": STD_ADDR_FROM,
            "to": STD_ADDR_TO,
            "calldata": "0x123",  # Odd length
            "gas": "0x10000",
        }]
        joined3, _ = join_fillsim_and_tracegas(f_odd_cd, [])
        self.assertEqual(joined3[0]["join_status"], "UNKNOWN_INVALID_CALLDATA_HEX")

    def test_reverted_simulation_still_real_gas_with_separate_reporting(self):
        """Verify EVM reverted simulation is still accounted as real gas with separate status/costreason."""
        cd_sha = hashlib.sha256(STD_CALLDATA.encode("utf-8")).hexdigest()

        fillsim_rows = [
            # Sample 1: Normal success execution
            {
                "schema": "shadow_fillsim_result_v1",
                "candidate_seq": 1001,
                "quote_block": 100,
                "target_block": 101,
                "target_block_hash": STD_BLOCK_HASH,
                "from": STD_ADDR_FROM,
                "to": STD_ADDR_TO,
                "calldata": STD_CALLDATA,
                "gas": "0x50000",
                "outcome": "ArbExecuted",
            },
            # Sample 2: Reverted simulation
            {
                "schema": "shadow_fillsim_result_v1",
                "candidate_seq": 1002,
                "quote_block": 100,
                "target_block": 101,
                "target_block_hash": f"0x{'9' * 64}",
                "from": STD_ADDR_FROM,
                "to": STD_ADDR_TO,
                "calldata": STD_CALLDATA,
                "gas": "0x50000",
                "outcome": "ArbReverted",
            },
        ]

        tracegas_rows = [
            {
                "schema": SCHEMA_TRACEGAS_EVENT,
                "call_data_sha256": cd_sha,
                "block_hash": STD_BLOCK_HASH,
                "from": STD_ADDR_FROM,
                "to": STD_ADDR_TO,
                "require_canonical": True,
                "gas_limit_int": 327680,
                "root_gas_used_raw": "0x5208",  # 21000
                "root_gas_used_int": 21000,
                "gas_status": "VALID",
                "rpc_ok": True,
            },
            {
                "schema": SCHEMA_TRACEGAS_EVENT,
                "call_data_sha256": cd_sha,
                "block_hash": f"0x{'9' * 64}",
                "from": STD_ADDR_FROM,
                "to": STD_ADDR_TO,
                "require_canonical": True,
                "gas_limit_int": 327680,
                "root_gas_used_raw": "0x7530",  # 30000
                "root_gas_used_int": 30000,
                "gas_status": "VALID",
                "top_level_error": "execution reverted",
                "top_level_revert_reason": "0x08c379a0",
                "rpc_ok": True,
            },
        ]

        joined, summary = join_fillsim_and_tracegas(fillsim_rows, tracegas_rows)
        self.assertEqual(len(joined), 2)

        # Both matched
        self.assertEqual(joined[0]["join_status"], "MATCHED")
        self.assertEqual(joined[0]["execution_status"], "SUCCESS")
        self.assertEqual(joined[0]["simulated_gas_used"], 21000)

        # Reverted simulation still accounts real gas!
        self.assertEqual(joined[1]["join_status"], "MATCHED")
        self.assertEqual(joined[1]["execution_status"], "REVERTED")
        self.assertEqual(joined[1]["simulated_gas_used"], 30000)
        self.assertIn("reverted_simulation_consumed_real_gas", joined[1]["cost_reason"])

        # Offset stats separate reporting
        off1 = summary["offsets"]["offset_1"]
        self.assertEqual(off1["success_execution_count"], 1)
        self.assertEqual(off1["reverted_execution_count"], 1)
        self.assertEqual(off1["success_gas_avg"], 21000.0)
        self.assertEqual(off1["reverted_gas_avg"], 30000.0)

    def test_production_cli_forbids_allow_custom_path(self):
        """Verify CLI in actual runtime production forbids --allow-custom-path."""
        orig_argv = sys.argv
        if "ALLOW_CUSTOM_TRACEGAS_PATH" in os.environ:
            del os.environ["ALLOW_CUSTOM_TRACEGAS_PATH"]

        sys.argv = [
            "t007_fillsim_tracegas.py",
            "--tracegas-out",
            "/tmp/custom_path.jsonl",
            "--allow-custom-path",
        ]
        try:
            from ops.tri3.t007_fillsim_tracegas import main
            code = main()
            self.assertEqual(code, 2, "Production CLI must reject --allow-custom-path with exit code 2")
        finally:
            sys.argv = orig_argv

    def test_gas_cap_strict_type_and_bound(self):
        """Verify gas_cap must be positive typed non-bool integer <= 2,000,000."""
        with self.assertRaises(ValueError):
            join_fillsim_and_tracegas([], [], gas_cap=True)  # Bool
        with self.assertRaises(ValueError):
            join_fillsim_and_tracegas([], [], gas_cap=0)  # Zero
        with self.assertRaises(ValueError):
            join_fillsim_and_tracegas([], [], gas_cap=2_500_000)  # Exceeds max


if __name__ == "__main__":
    unittest.main()


def test_primary_rpc_ok_string_is_not_boolean_true():
    from ops.tri3.t007_fillsim_tracegas import join_fillsim_and_tracegas, SCHEMA_TRACEGAS_EVENT
    import hashlib
    cd='0x12345678'; h='0x'+'a'*64; fr='0x'+'b'*40; to='0x'+'c'*40
    f={'schema':'shadow_fillsim_result_v1','calldata':cd,'target_block_hash':h,'from':fr,'to':to,'gas':'0x186a0','quote_block':1,'target_block':2,'outcome':'ArbExecuted'}
    t={'schema':SCHEMA_TRACEGAS_EVENT,'call_data_sha256':hashlib.sha256(cd.encode()).hexdigest(),'block_hash':h,'from':fr,'to':to,'gas_limit_int':100000,'root_gas_used_raw':'0x64','root_gas_used_int':100,'gas_status':'VALID','require_canonical':True,'rpc_ok':'false'}
    joined,_=join_fillsim_and_tracegas([f],[t])
    assert joined[0]['join_status']=='UNKNOWN_RPC_ERROR'
