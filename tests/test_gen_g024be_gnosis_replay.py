"""Regression and gate validation tests for G024BE Gnosis replay."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest

from tools.onchain_research import cycle_closure as m
from tools.onchain_research import gen_g024ba_real_fixture as ba
from tools.onchain_research import gen_g024be_gnosis_replay as replay


def test_reader_budget_gate_and_not_scanned_isolation(tmp_path):
    reader = replay.SourceReader(max_files=2)
    f1 = tmp_path / "f1.json"
    f2 = tmp_path / "f2.json"
    f3 = tmp_path / "f3.json"
    f1.write_text('{"a": 1}')
    f2.write_text('{"b": 2}')
    f3.write_text('{"c": 3}')

    assert reader.json(f1) == {"a": 1}
    assert reader.json(f2) == {"b": 2}
    assert reader.read(f3) is None
    assert len(reader.raw) == 2
    assert len(reader.not_scanned) == 1
    assert reader.not_scanned[0]["locator"] == str(f3.resolve())
    assert reader.not_scanned[0]["reason"] == "max_input_files_reached"


def test_reader_read_error_recorded_in_not_scanned(tmp_path):
    reader = replay.SourceReader(max_files=5)
    non_existent = tmp_path / "missing.json"
    assert reader.read(non_existent) is None
    assert len(reader.not_scanned) == 1
    assert reader.not_scanned[0]["reason"] == "read_error"
    assert "error" in reader.not_scanned[0]


def test_admit_original_rejects_copy_tampering_and_sha_mismatch():
    body = {"result": {"hash": "0x123", "value": "0x0"}}
    raw = json.dumps(body).encode()
    digest = hashlib.sha256(raw).hexdigest()
    row = {"raw_path": "gnosis/raw/gnosis-000001.body"}

    # Perfect match
    ok, reason = replay.admit_original(digest, digest, row, body, body)
    assert ok is True
    assert reason == "body_equal_request_intent_unknown"

    # SHA mismatch
    bad_sha = "0" * 64
    ok, reason = replay.admit_original(digest, bad_sha, row, body, body)
    assert ok is False
    assert reason == "expected_sha_missing_or_mismatch"

    # Tampered copy
    tampered = copy.deepcopy(body)
    tampered["result"]["value"] = "0x100"
    ok, reason = replay.admit_original(digest, digest, row, body, tampered)
    assert ok is False
    assert reason == "copy_differs_from_original_body"

    # Missing raw_path in ledger row
    ok, reason = replay.admit_original(digest, digest, {}, body, body)
    assert ok is False
    assert reason == "original_locator_missing"


def test_canonical_numeric_parity_and_invalid_rejection():
    tx = {
        "hash": "0xaaa", "blockHash": "0xbbb", "blockNumber": "0x10",
        "transactionIndex": "0x1", "from": "0x1111111111111111111111111111111111111111",
        "to": "0x2222222222222222222222222222222222222222"
    }
    rec = {
        "transactionHash": "0xaaa", "blockHash": "0xbbb", "blockNumber": "0x10",
        "transactionIndex": "0x1", "from": "0x1111111111111111111111111111111111111111",
        "to": "0x2222222222222222222222222222222222222222"
    }
    assert replay.canonical_tx(tx, rec) == (True, "all_identity_fields_match")

    # Double invalid numeric values must NEVER compare equal
    rec_bad_block = copy.deepcopy(rec)
    tx_bad_block = copy.deepcopy(tx)
    tx_bad_block["blockNumber"] = "invalid_hex"
    rec_bad_block["blockNumber"] = "invalid_hex"
    ok, reason = replay.canonical_tx(tx_bad_block, rec_bad_block)
    assert ok is False
    assert reason == "blockNumber_invalid_numeric"

    # Negative numeric values must be rejected
    tx_neg = copy.deepcopy(tx)
    rec_neg = copy.deepcopy(rec)
    tx_neg["transactionIndex"] = -1
    rec_neg["transactionIndex"] = -1
    ok, reason = replay.canonical_tx(tx_neg, rec_neg)
    assert ok is False
    assert reason == "transactionIndex_invalid_numeric"

    # Mismatch blockNumber
    rec_diff_block = copy.deepcopy(rec)
    rec_diff_block["blockNumber"] = "0x11"
    assert replay.canonical_tx(tx, rec_diff_block) == (False, "blockNumber_mismatch")

    # Mismatch from/to
    rec_bad_from = copy.deepcopy(rec)
    rec_bad_from["from"] = "0x3333333333333333333333333333333333333333"
    assert replay.canonical_tx(tx, rec_bad_from) == (False, "from_mismatch")

    # Pointer navigation on fullblock
    block_obj = {"result": {"transactions": [tx, {"hash": "0xccc"}]}}
    assert replay.pointer(block_obj, "/result/transactions/0") == tx
    assert replay.pointer(block_obj, "/result/transactions/1") == {"hash": "0xccc"}


def test_wrong_chain_ledger_rejection(tmp_path):
    """Regression test against parent-review1 wrong-chain counterexample.
    Modifying ledger chain to arbitrum must be rejected: 0 verified, 0 positives.
    """
    raw_ledger = replay.LEDGER_PATH.read_text()
    bad_ledger_text = raw_ledger.replace('"chain": "gnosis"', '"chain": "arbitrum"')
    bad_ledger = tmp_path / "bad_ledger.jsonl"
    bad_ledger.write_text(bad_ledger_text)

    out_dir = tmp_path / "wrong-chain-test-out"
    summary = replay.run(out_dir=out_dir, ledger_path=bad_ledger)

    assert summary["verified_pairs"] == 0
    assert summary["observable_positive"] == 0
    assert summary["excluded_pairs"] == 50

    reader = replay.SourceReader(replay.MAX_FILES)
    coverage = reader.json(out_dir / "coverage_and_gaps.json")
    assert coverage["conservation_of_denominators"]["verified_pairs_count"] == 0
    assert coverage["conservation_of_denominators"]["excluded_pairs_count"] == 50
    assert coverage["rejections"]["independent_raw_original_missing"] == 50


def test_duplicate_and_identity_conflict_revocation(tmp_path):
    """Test conflict isolation and pair revocation upon duplicate tx hash or block index conflict."""
    seen_hash = {}
    seen_index = {}
    id1 = replay.pair_identity("gnosis", "0xabc", "0xblock1", 100, 0)
    conflict = replay.identity_conflict(id1, seen_hash, seen_index)
    assert conflict is None

    # Register id1
    seen_hash["0xabc"] = {"locator": {"stem": "tx_first"}, "tx_hash": "0xabc"}
    seen_index[("0xblock1", 0)] = {"locator": {"stem": "tx_first"}, "tx_hash": "0xabc"}

    # Duplicate hash conflict
    id2 = replay.pair_identity("gnosis", "0xabc", "0xblock2", 101, 1)
    conflict2 = replay.identity_conflict(id2, seen_hash, seen_index)
    assert conflict2["tx_hash"] == "0xabc"

    # Duplicate block/index conflict
    id3 = replay.pair_identity("gnosis", "0xdef", "0xblock1", 100, 0)
    conflict3 = replay.identity_conflict(id3, seen_hash, seen_index)
    assert conflict3["tx_hash"] == "0xabc"


def test_missing_metadata_unknowns(tmp_path):
    """Missing metrics and run-summary must yield UNKNOWN, not fallback to 434/50/observedTrue."""
    dummy_metrics = tmp_path / "empty_metrics.json"
    dummy_metrics.write_text("[]")
    dummy_summary = tmp_path / "empty_summary.json"
    dummy_summary.write_text("[]")

    out_dir = tmp_path / "missing-meta-out"
    summary = replay.run(
        out_dir=out_dir,
        metrics_path=dummy_metrics,
        run_summary_path=dummy_summary
    )

    assert summary["candidate_count"] == "UNKNOWN"
    assert summary["sample_count"] == "UNKNOWN"

    reader = replay.SourceReader(replay.MAX_FILES)
    cov = reader.json(out_dir / "coverage_and_gaps.json")
    same_to = cov["fees"]["same_to_accounting"]
    assert same_to["status"] == "DERIVED_UNVERIFIED"
    assert same_to["verification"] == "DERIVED_UNVERIFIED"


def test_candidate_budget_bounded_and_not_scanned(tmp_path):
    """Candidate cap must limit attempted candidate pairs and leave remaining candidate files unparsed in not_scanned."""
    out_dir = tmp_path / "bounded-candidate-out"
    summary = replay.run(max_candidate_pairs=5, out_dir=out_dir)

    assert summary["sample_count"] == 50
    assert summary["verified_pairs"] == 5
    assert summary["excluded_pairs"] == 0

    reader = replay.SourceReader(replay.MAX_FILES)
    cov = reader.json(out_dir / "coverage_and_gaps.json")
    assert cov["candidate_attempts"] == 5
    assert cov["conservation_of_denominators"]["candidate_attempts"] == 5
    assert cov["conservation_of_denominators"]["denominator_conserved"] is True

    # 45 pairs (90 files) are left unparsed due to candidate budget
    unscanned_candidates = [item for item in cov["not_scanned"] if item["reason"] == "candidate_budget_reached"]
    assert len(unscanned_candidates) == 90


def test_fee_wei_and_coverage_unknowns():
    assert replay.fee_wei(None) is None
    assert replay.fee_wei({}) is None
    assert replay.fee_wei({"gasUsed": "0x5208", "effectiveGasPrice": "0x2"}) == 21000 * 2
    assert replay.fee_wei({"gasUsed": "invalid", "effectiveGasPrice": "0x2"}) is None

    cov = replay.same_to_coverage(1)
    assert cov["status"] == "SAMPLE_ONLY"
    assert cov["full_window_count"] == "UNKNOWN"


def test_real_gnosis_replay_full_regression(tmp_path):
    """Full regression against frozen accepted source; writes to tmp_path to protect original out."""
    out_dir = tmp_path / "test-repair-offline"
    summary = replay.run(out_dir=out_dir)
    reader = replay.SourceReader(replay.MAX_FILES)

    # 1. Check stdout summary
    assert summary["candidate_count"] == 434
    assert summary["sample_count"] == 50
    assert summary["verified_pairs"] == 50
    assert summary["excluded_pairs"] == 0
    assert summary["observable_positive"] == 17
    assert summary["example_count"] == 3
    assert summary["not_scanned"] == 0

    # 2. Check coverage and gaps JSON
    coverage = reader.json(out_dir / "coverage_and_gaps.json")
    assert coverage is not None
    denom = coverage["conservation_of_denominators"]
    assert denom["denominator_conserved"] is True
    assert denom["candidate_universe_count"] == 434
    assert denom["receipt_sample_count"] == 50
    assert denom["verified_pairs_count"] == 50
    assert denom["excluded_pairs_count"] == 0
    assert denom["strict_observable_positive_total"] == 17
    assert denom["positive_example_count"] == 3

    # Economic closure limits and DERIVED_UNVERIFIED same-to fee
    econ = coverage["economic_closure_status"]
    assert econ["observed_token_cycle"] is True
    assert econ["full_closure"] == "NOT_ESTABLISHED"
    assert econ["net_profit"] == "UNKNOWN"
    assert econ["native_transfers"] == "UNKNOWN"

    same_to = coverage["fees"]["same_to_accounting"]
    assert same_to["status"] == "DERIVED_UNVERIFIED"
    assert same_to["verification"] == "DERIVED_UNVERIFIED"

    # 3. Check positive examples
    examples = coverage["examples"]
    assert len(examples) == 3
    for ex in examples:
        rep = ex["replay"]
        assert rep["strict_observable_positive"] is True
        assert rep["swap_event_count"] >= 2
        assert rep["flow_crosscheck"] == "MATCH"
        assert rep["m"]["observed_token_cycle"] is True
        assert rep["m"]["full_closure"] is None
        assert rep["actor"].startswith("0x") and len(rep["actor"]) == 42
        assert rep["asset"].startswith("0x") and len(rep["asset"]) == 42
        assert rep["actor"] != rep["asset"]
        q = rep["qualifying_actor_asset"]
        assert len(q) == 1
        assert q[0]["gross_in"] > 0
        assert q[0]["gross_out"] > 0
        assert q[0]["delta"] > 0

        # Ledger request binding check: request_id must be known, intent unknown
        assert ex["request_id"].startswith("gnosis-")
        assert ex["request_intent"] == "UNKNOWN"

    # 4. Check manifest and admission matrix
    manifest = reader.json(out_dir / "inputoutputSHAmanifest.json")
    admission = reader.json(out_dir / "admission_matrix.json")
    stdout_raw = reader.read(out_dir / "stdout.txt")

    assert manifest["read_count"] == len(manifest["inputs"])
    assert admission["read_count"] == len(admission["actual_reads"])
    assert set(manifest["inputs"].keys()) == set(admission["actual_reads"].keys())
    assert manifest["outputs"]["stdout.txt"] == hashlib.sha256(stdout_raw).hexdigest()

    for out_name, expected_sha in manifest["outputs"].items():
        out_bytes = reader.read(out_dir / out_name)
        assert hashlib.sha256(out_bytes).hexdigest() == expected_sha
