import importlib.util
import json
import pathlib
import sys
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).with_name("analyze_delta.py")
spec = importlib.util.spec_from_file_location("analyze_delta", SCRIPT)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)


def h(value):
    return "0x" + format(value, "064x")


class DeltaAnalyzerTests(unittest.TestCase):
    def test_comparable_changes_and_one_sided_fields_are_explicit(self):
        account = "0x0000000000000000000000000000000000000001"
        trace = {
            "pre": {account: {"balance": "0x1", "nonce": "0x0", "storage": {h(1): "0x2", h(2): "0x4"}}},
            "post": {account: {"balance": "0x3", "storage": {h(1): "0x5", h(3): "0x8"}}},
        }
        result = module.trace_deltas(trace)
        self.assertEqual(result["state_delta_status"], "TRACER_REPORTED_COMPARABLE_CHANGES")
        row = result["accounts"][0]
        self.assertEqual(row["label"], "UNCLASSIFIED")
        self.assertTrue(any(x["field"] == "balance" and x["changed"] for x in row["field_deltas"]))
        self.assertTrue(any(x["field"] == "nonce" and x["comparable"] is False and x["missing_side_means_zero"] is False for x in row["field_deltas"]))
        self.assertTrue(any(x["slot"] == h(2) and x["comparable"] is False for x in row["storage_deltas"]))
        self.assertTrue(any(x["slot"] == h(3) and x["comparable"] is False for x in row["storage_deltas"]))
        self.assertFalse(result["absence_proves_no_change"])
        self.assertEqual(result["tracer_coverage"], "NOT_ESTABLISHED")

    def test_empty_trace_never_claims_no_state_change(self):
        result = module.trace_deltas({"pre": {}, "post": {}})
        self.assertEqual(result["state_delta_status"], "NO_COMPARABLE_DELTA_REPORTED; ABSENCE_IS_NOT_NO_CHANGE")
        self.assertFalse(result["absence_proves_no_change"])
        self.assertEqual(result["comparable_changed_field_count"], 0)

    def test_arbos_header_field_decoding_is_source_unbound_until_manifest_match(self):
        mix = bytearray(32)
        mix[0:8] = (0xC09).to_bytes(8, "big")
        mix[8:16] = (0x18EF650).to_bytes(8, "big")
        mix[16:24] = (61).to_bytes(8, "big")
        header = {"extraData": "0x" + "ab" * 32, "mixHash": "0x" + mix.hex(),
                  "difficulty": "0x1", "baseFeePerGas": "0x1326d50"}
        unbound = module.decode_arbos_header_version(header, "nitro/v3.12.1+hash")
        self.assertEqual(unbound["value"], 61)
        self.assertEqual(unbound["status"], "DECODED_HEADER_FIELD_SOURCE_NOT_BOUND")
        lock = {"nitro_tag": "v3.12.1", "arbos_header_layout_sources": ["pinned-source.go:1-2"]}
        bound = module.decode_arbos_header_version(header, "nitro/v3.12.1+hash", lock, "sha256")
        self.assertEqual(bound["value"], 61)
        self.assertEqual(bound["status"], "DECODED_HEADER_FIELD_SOURCE_BOUND")
        self.assertEqual(bound["source_lock_sha256"], "sha256")

    def test_candidate_requires_hash_receipt_trace_and_canonicality_binding(self):
        tx_hash, block_hash, parent_hash = h(100), h(200), h(199)
        trace = {"pre": {}, "post": {}}
        sample = {
            "kind": "block_candidate", "chain_id": 4663, "block_hash": block_hash,
            "parent_hash": parent_hash, "block_number": 20, "client_version": "nitro/v3.12.1",
            "tx0": {"hash": tx_hash, "eligible_start_block_tx0": True},
            "receipt": {"binding": "MATCHED", "status": "RECEIPT_FOUND", "result": {
                "transactionHash": tx_hash, "blockHash": block_hash, "blockNumber": "0x14",
                "transactionIndex": "0x0"}},
            "trace": {"tx_hash": tx_hash, "result": trace, "sha256": module.sha_json(trace)},
            "reorg_status": "CANONICAL_ANCESTRY_HASH_STABLE",
        }
        rows = [sample]
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "probe.jsonl"
            path.write_text(json.dumps(sample) + "\n")
            out = module.analyze_records(path)
        candidate = out[0]
        self.assertTrue(candidate["binding"]["usable_for_tx_bound_observation"])
        self.assertEqual(candidate["delta"]["state_delta_status"], "NO_COMPARABLE_DELTA_REPORTED; ABSENCE_IS_NOT_NO_CHANGE")
        sample["receipt"]["binding"] = "MISMATCH"
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "probe.jsonl"
            path.write_text(json.dumps(sample) + "\n")
            candidate = module.analyze_records(path)[0]
        self.assertFalse(candidate["binding"]["usable_for_tx_bound_observation"])
        self.assertIn("receipt_bound_to_tx_and_block", candidate["binding"]["missing_checks"])

    def test_unrelated_header_or_wrong_layout_is_not_decoded(self):
        header = {"extraData": "0x1234", "mixHash": h(1), "difficulty": "0x1", "baseFeePerGas": "0x1"}
        result = module.decode_arbos_header_version(header, "unknown")
        self.assertIsNone(result["value"])
        self.assertEqual(result["status"], "HEADER_FIELDS_MISSING_OR_UNSUPPORTED")

    def test_readonly_version_response_emits_unbound_header_candidate(self):
        mix = bytearray(32)
        mix[16:24] = (61).to_bytes(8, "big")
        evidence = {"kind": "bounded_readonly_version", "responses": [
            {"method": "eth_chainId", "rpc": {"result": "0x1237"}},
            {"method": "web3_clientVersion", "rpc": {"result": "nitro/v3.12.1+test"}},
            {"method": "eth_getBlockByNumber", "rpc": {"result": {
                "number": "0x1", "hash": h(1), "stateRoot": h(2), "extraData": "0x" + "ab" * 32,
                "mixHash": "0x" + mix.hex(), "difficulty": "0x1", "baseFeePerGas": "0x1"}}},
        ]}
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "version.json"
            path.write_text(json.dumps(evidence))
            rows = module.analyze_records(path)
        version = next(row for row in rows if row["kind"] == "header_version_observation")
        self.assertEqual(version["chain_id"], 4663)
        self.assertEqual(version["arbos_format_version"]["value"], 61)
        self.assertEqual(version["arbos_format_version"]["status"], "DECODED_HEADER_FIELD_SOURCE_NOT_BOUND")
        self.assertEqual(version["trace_state_delta"], "NOT_SAMPLED")

    def test_arb_sys_version_call_binds_source_and_same_block_hash(self):
        block_hash = h(0xabc)
        evidence = {"kind": "anchored_arbos_version_readonly", "canonical_hash_same": True,
                    "anchor_hash": block_hash, "responses": [
            {"method": "eth_getBlockByNumber", "params": ["latest", False], "rpc": {"result": {
                "number": "0x2", "hash": block_hash, "stateRoot": h(0xdef)}}},
            {"method": "eth_call", "params": [{"to": "0x0000000000000000000000000000000000000064", "data": "0x051038f2"},
                {"blockHash": block_hash, "requireCanonical": True}], "started_mono_ns": 100, "done_mono_ns": 140,
             "rpc": {"result": "0x74"}},
            {"method": "eth_getBlockByNumber", "params": ["0x2", False], "rpc": {"result": {
                "number": "0x2", "hash": block_hash, "stateRoot": h(0xdef)}}},
        ]}
        runtime = {"responses": [
            {"method": "eth_chainId", "rpc": {"result": "0x1237"}},
            {"method": "web3_clientVersion", "rpc": {"result": "nitro/v3.12.1+hash"}},
        ]}
        lock = {"target_client_version": "nitro/v3.12.1+hash", "nitro_commit": "commit",
                "go_ethereum_submodule_commit": "submodule", "files": [{"path": "geth/core/types/arb_types.go", "sha256": "src"}]}
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            evidence_path = root / "version.json"
            evidence_path.write_text(json.dumps(evidence))
            runtime_path = root / "runtime.json"
            runtime_path.write_text(json.dumps(runtime))
            runtime_meta, runtime_sha = module.load_runtime_evidence(runtime_path)
            rows = module.analyze_records(evidence_path, source_lock=lock,
                source_lock_sha256="lock-sha", runtime_evidence=runtime_meta,
                runtime_evidence_sha256=runtime_sha)
        version = next(row for row in rows if row["kind"] == "anchored_arbos_version_observation")
        self.assertTrue(version["anchor"]["bound_observation"])
        self.assertEqual(version["arbos_version"]["precompile_result"], 116)
        self.assertEqual(version["arbos_version"]["internal_version"], 61)


if __name__ == "__main__":
    unittest.main(verbosity=2)
