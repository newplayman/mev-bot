"""G024BD source admission, pair validation, budgets and regression accounting."""
import hashlib
import json
from pathlib import Path

from tools.onchain_research import cycle_closure as m
from tools.onchain_research import gen_g024ba_real_fixture as ba
from tools.onchain_research import gen_g024bd_priority_replay as replay


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def test_small_reader_budget_gates_actual_reads(tmp_path):
    reader = replay.SourceReader(1)
    one = tmp_path / "one.json"
    one.write_text('{"ok":true}')
    assert reader.json(one) == {"ok": True}
    two = tmp_path / "two.json"
    two.write_text("{}")
    assert reader.read(two) is None
    assert len(reader.raw) == 1
    assert reader.not_scanned[-1]["reason"] == "max_input_files_reached"


def test_original_copy_hash_and_deep_body_gates():
    original = {"result": {"nested": [1, {"value": "original"}]}}
    digest = _sha(json.dumps(original).encode())
    row = {"raw_rel_path": "raw/original.json"}
    assert replay.admit_original(digest, digest, row, original, original) == (
        True, "body_equal_request_intent_unknown")
    mutated = {"result": {"nested": [1, {"value": "changed"}]}}
    assert replay.admit_original(digest, digest, row, original, mutated) == (
        False, "copy_differs_from_original_body")
    assert replay.admit_original(digest, _sha(b"copy"), row, original, original)[0] is False
    assert replay.admit_original(digest, digest, {}, original, original) == (
        False, "original_locator_missing")


def test_rpc_error_and_restart_collision_cannot_be_admitted():
    base = {"row": {"attempt_id": 7, "chain": "linea", "method": "eth_getBlockByNumber",
                     "status_code": 200, "raw_sha256": "x"},
            "body": {"id": 3, "error": {"code": -32000}, "result": {}}, "sha_match": True}
    pre = {"attempt_id": 7, "chain": "linea", "method": "eth_getBlockByNumber",
           "utc_before_dispatch": "2026-10-10T00:00:00Z"}
    post = {**base["row"], "raw_rel_path": "linea/raw/error.json"}
    assert not replay._row_admissible(base, [pre, post])
    clean = {**base, "body": {"id": 3, "result": {"transactions": []}}}
    assert replay._row_admissible(clean, [pre, post])
    assert not replay._row_admissible(clean, [pre, post, {**pre, "utc_before_dispatch": "restart"}])


def test_namespace_and_block_index_conflicts_are_distinct():
    a = replay.pair_namespace("arbitrum", "0x1", "0xb", "0x2", "0x0")
    b = replay.pair_namespace("linea", "0x1", "0xb", "0x2", "0x0")
    c = replay.pair_namespace("arbitrum", "0x1", "0xc", "0x2", "0x0")
    d = replay.pair_namespace("arbitrum", "0x1", "0xb", "0x2", "0x1")
    assert len({a, b, c, d}) == 4
    tx = {"hash": "0x1", "blockHash": "0xb", "blockNumber": "0x2",
          "transactionIndex": "0x0", "from": "0xa", "to": "0xc"}
    assert replay._canonical_tx(tx, {**tx, "transactionHash": "0x1"}) == (True, "all_identity_fields_match")
    assert replay._canonical_tx(tx, {**tx, "blockHash": "0xd"}) == (False, "blockHash_mismatch")


def test_linea_original_fullblock_to_receipt_values_are_deeply_bound():
    replay.run()
    reader = replay.SourceReader(replay.MAX_INPUTS)
    result = reader.json(replay.OUT / "replay_pairs.json")
    pairs = [p for p in result["pairs"] if p.get("chain") == "linea" and
             p.get("identity_status") == "all_identity_fields_match" and
             "/result/transactions/" in p.get("tx_pointer", "")]
    assert pairs, "no independently SHA-bound Linea full-block/receipt pair was replayed"
    pair = pairs[0]
    tx_path, receipt_path = Path(pair["tx_locator"]), Path(pair["receipt_locator"])
    tx_body, receipt_body = reader.json(tx_path), reader.json(receipt_path)
    assert _sha(reader.read(tx_path)) == pair["tx_sha256"] == pair["tx_expected_sha256"]
    assert _sha(reader.read(receipt_path)) == pair["receipt_sha256"] == pair["receipt_expected_sha256"]
    tx = replay.pointer(tx_body, pair["tx_pointer"])
    receipt = replay.pointer(receipt_body, pair["receipt_pointer"])
    assert tx == replay.pointer(tx_body, pair["tx_pointer"])
    assert replay._canonical_tx(tx, receipt) == (True, "all_identity_fields_match")
    assert pair["request_id"] == pair["request_intent"] == "UNKNOWN"
    assert pair["provenance_status"] == "SHA_MATCH_BODY_OBSERVED_INTENT_UNKNOWN"


def test_actual_reads_equal_manifest_and_stdout_is_hashed():
    replay.run()
    reader = replay.SourceReader(replay.MAX_INPUTS)
    manifest = reader.json(replay.OUT / "inputoutputSHAmanifest.json")
    stdout = reader.read(replay.OUT / "stdout.txt")
    assert manifest["read_count"] == len(manifest["input_sha256"])
    assert manifest["outputs"]["stdout.txt"] == _sha(stdout)
    admission = reader.json(replay.OUT / "admission_matrix.json")
    assert admission["read_count"] == len(admission["actual_reads"])
    assert set(admission["actual_reads"]) == set(manifest["input_sha256"])
    for name, expected in manifest["outputs"].items():
        assert _sha(reader.read(replay.OUT / name)) == expected


def test_two_existing_bb_positive_samples_remain_regression_only():
    reader = replay.SourceReader(250)
    regression = {}
    for index in ba.INDEXES:
        rows = reader.json(index)
        if not isinstance(rows, list):
            continue
        for row in rows:
            sid = row.get("sample_id")
            if sid not in {"sample-03", "sample-07"}:
                continue
            bindings = {}
            for kind, method in (("tx", "eth_getTransactionByHash"),
                                 ("receipt", "eth_getTransactionReceipt")):
                prov = row["provenance"][kind]
                body_path = Path(prov["original_rpc_body_path"])
                ledger_path = Path(prov["ledger_path"])
                body = reader.json(body_path)
                ledger_raw = reader.read(ledger_path)
                assert _sha(reader.raw[reader.key(body_path)]) == prov["body_sha256"]
                assert _sha(ledger_raw) == prov["ledger_sha256"]
                original = ba.pointer(body, prov["json_pointer"])
                assert original == row[kind]
                bindings[kind] = original
            tx, receipt = bindings["tx"], bindings["receipt"]
            analysis = m.analyze(tx, receipt, chain=row["namespace"]["chain"])
            flows = ba.independent_flows(tx, receipt)
            assert analysis["observed_token_cycle"] and analysis["swap_event_count"] >= 2
            assert ba._m_matches_independent(analysis, flows) and ba._positive(analysis, flows)
            assert analysis["full_closure"] is None and analysis["net_profit"] == "UNKNOWN"
            regression[sid] = True
    assert set(regression) == {"sample-03", "sample-07"}
    coverage = reader.json(replay.OUT / "coverage_and_gaps.json")
    positive = reader.json(replay.OUT / "replay_pairs.json")["positive_examples"]
    for c in replay.CHAINS:
        assert coverage["priority_chains"][c]["observable_positive"] == sum(
            p["chain"] == c for p in positive)
    assert coverage["BB_regression"].startswith("Regression-only")
