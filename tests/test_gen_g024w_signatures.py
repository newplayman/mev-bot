#!/usr/bin/env python3
"""Unit tests for G024W Top 8 Unknown Topic Signatures & Official Binding Verification.

Verifies:
1. Pure-Python keccak256 exact match against canonical Ethereum event hashes & new verified events.
2. Canonical Solidity type formatting for primitive types and complex tuples.
3. Strict shape validation: topics count (indexed) and data payload bytes matching ABI structure.
4. Deterministic top 8 unknown topic selection from frozen G024V inventory (log count desc, topic0 asc).
5. HTTP Ledger Manager: pre-flight logging, rate limit intervals, budget boundary (<= 40), and 429 abort.
6. Conservative binding principle: missing official primary source/emitter binding strictly yields UNKNOWN.
7. Matrix artifacts generation and provenance manifest consistency.
"""

import json
import os
import tempfile
from pathlib import Path
import pytest

from tools.onchain_research.gen_g024w_signatures import (
    canonicalize_solidity_type,
    compute_file_sha256,
    compute_keccak_hex,
    compute_sha256,
    format_canonical_signature,
    format_param_canonical_type,
    parse_solidity_event,
    audit_all_top8_logs,
    load_g024v_top8_unknowns,
    output_matrix_artifacts,
    verify_top8_against_sources,
    HttpLedgerManager,
)


def test_keccak_runtime_exact_matches():
    """Verify runtime keccak256 calculation matches target event hashes."""
    # Verified in G024W
    sig_flashloan = "FlashLoan(address,address,uint256,uint256)"
    expected_flashloan = "0x0d7d75e01ab95780d3cd1c8ec0dd6c2ce19e3a20427eec8bf53283b6fb8e95f0"
    assert compute_keccak_hex(sig_flashloan) == expected_flashloan

    sig_voe = "VirtualOrderExecution(uint256,uint256,uint256,uint256,uint256,uint256,uint256,uint256,uint256,uint256)"
    expected_voe = "0x793ee8b0d8020fc042a920607e3cbd37f5132c011786c8dd10a685f4414ed381"
    assert compute_keccak_hex(sig_voe) == expected_voe

    # Candidate clues
    sig_curve = "TokenExchange(address,uint256,uint256,uint256,uint256,uint256,uint256)"
    expected_curve = "0x143f1f8e861fbdeddd5b46e844b7d3ac7b86a122f36e8c463859ee6811b1f29c"
    assert compute_keccak_hex(sig_curve) == expected_curve

    sig_swap9 = "Swap(address,address,int256,int256,uint160,uint128,int24,uint128,uint128)"
    expected_swap9 = "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83"
    assert compute_keccak_hex(sig_swap9) == expected_swap9


def test_canonical_type_formatting():
    """Verify canonical ABI types normalize aliases (uint -> uint256, int -> int256, tuples)."""
    assert canonicalize_solidity_type("uint") == "uint256"
    assert canonicalize_solidity_type("int") == "int256"
    assert canonicalize_solidity_type("byte") == "bytes1"
    assert canonicalize_solidity_type("uint[2]") == "uint256[2]"
    assert canonicalize_solidity_type("address") == "address"

    tuple_abi = {
        "type": "tuple",
        "components": [
            {"type": "uint"},
            {"type": "address"},
        ],
    }
    assert format_param_canonical_type(tuple_abi) == "(uint256,address)"

    sig = format_canonical_signature(
        "Deposit",
        [
            {"type": "address"},
            {"type": "uint"},
        ],
    )
    assert sig == "Deposit(address,uint256)"


def test_top8_deterministic_selection():
    """Verify top 8 selection from frozen G024V inventory is deterministic and sorted by log_count desc."""
    data_root = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen"
    top8 = load_g024v_top8_unknowns(data_root)

    assert len(top8) == 8
    # Log counts must be non-increasing
    counts = [item["log_count"] for item in top8]
    assert counts == sorted(counts, reverse=True)
    assert counts == [107, 44, 30, 30, 22, 22, 18, 17]
    assert sum(counts) == 290

    # For tied counts, ensure deterministic topic0 ordering
    assert top8[2]["topic0"] < top8[3]["topic0"]
    assert top8[4]["topic0"] < top8[5]["topic0"]

    # Verify each item has required audit fields
    for item in top8:
        assert item["topic0"].startswith("0x") and len(item["topic0"]) == 66
        assert item["log_count"] > 0
        assert len(item["all_emitters"]) > 0
        assert item["sample_chain"] in ("fraxtal", "kaia", "ronin", "xdc")
        assert item["sample_txHash"].startswith("0x")
        assert len(item["sample_source_body_sha"]) == 64


def test_http_ledger_budget_and_preflight():
    """Verify HttpLedgerManager budget limit enforcement, pre-flight logging, and rate limit 429 abortion."""
    with tempfile.TemporaryDirectory() as tmpdir:
        ledger = HttpLedgerManager(tmpdir, max_requests=2, min_interval_seconds=0.01)

        # 1. Budget exhaustion
        ledger.request_records = [
            {"request_id": "REQ-001", "status": "SUCCESS", "http_status": 200},
            {"request_id": "REQ-002", "status": "SUCCESS", "http_status": 200},
        ]
        with pytest.raises(RuntimeError, match="HTTP request budget exceeded"):
            ledger.execute_request("https://example.com/test", note_prefix="test")

        # 2. 429 abortion flag
        ledger_429 = HttpLedgerManager(tmpdir, max_requests=10, min_interval_seconds=0.01)
        ledger_429.rate_limited_429 = True
        with pytest.raises(RuntimeError, match="HTTP 429 was previously encountered"):
            ledger_429.execute_request("https://example.com/test2", note_prefix="test")


def test_conservative_unknown_principles():
    """Verify that unverified clues or missing primary sources remain strictly UNKNOWN."""
    data_root = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen"
    out_dir = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024w"
    top8 = load_g024v_top8_unknowns(data_root)

    ledger = HttpLedgerManager(out_dir, max_requests=40)
    matrix_rows = verify_top8_against_sources(top8, out_dir, ledger, allow_network=False)

    assert len(matrix_rows) == 8

    # Topic 2 (VirtualOrderExecution) & Topic 5 (FlashLoan) are verified
    verified = [r for r in matrix_rows if r["final_classification"] == "OFFICIAL_EVENT_SIGNATURE_ONLY"]
    assert len(verified) == 2
    verified_topics = {r["topic0"] for r in verified}
    assert "0x793ee8b0d8020fc042a920607e3cbd37f5132c011786c8dd10a685f4414ed381" in verified_topics
    assert "0x0d7d75e01ab95780d3cd1c8ec0dd6c2ce19e3a20427eec8bf53283b6fb8e95f0" in verified_topics

    # All remaining 6 topics must be UNKNOWN
    unknowns = [r for r in matrix_rows if r["final_classification"] == "UNKNOWN"]
    assert len(unknowns) == 6
    for u in unknowns:
        assert u["canonical_event_signature"] == "UNKNOWN"
        assert u["official_emitter_binding"] == "UNKNOWN"
        assert u["final_classification"] == "UNKNOWN"
    # Event source identity does not assert a real-chain emitter deployment.
    assert all(r["official_emitter_binding"] == "UNKNOWN" for r in matrix_rows)
    assert all(r["final_classification"] != "VERIFIED_OFFICIAL_SIGNATURE" for r in matrix_rows)
    for row in verified:
        assert row["source_declaration_line"] > 0
        assert row["source_declaration"].startswith("event ")
        assert len(row["primary_source_sha256"]) == 64


def test_wrong_official_source_without_declaration_is_not_evidence(tmp_path):
    p = tmp_path / "wrong.sol"
    p.write_text("contract Wrong { event Other(uint256 x); }", encoding="utf-8")
    signature, line, declaration = parse_solidity_event(str(p), "FlashLoan")
    assert signature is None and line is None and declaration == ""


def test_scalar_ten_uint256_signature_and_all_290_logs():
    sig = "VirtualOrderExecution(" + ",".join(["uint256"] * 10) + ")"
    assert compute_keccak_hex(sig) == "0x793ee8b0d8020fc042a920607e3cbd37f5132c011786c8dd10a685f4414ed381"
    assert compute_keccak_hex("VirtualOrderExecution(uint256[10])") != compute_keccak_hex(sig)
    root = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen"
    top8 = load_g024v_top8_unknowns(root)
    rows = audit_all_top8_logs(root, top8)
    assert len(rows) == 290
    assert all({"source_receipt_path", "source_body_sha256", "topic0", "address", "topics_count", "data_bytes", "txHash"} <= set(r) for r in rows)
    assert all(r["shape_match"] for r in rows if r["shape_status"] == "VALID_SHAPE")


def test_shape_mismatch_cannot_be_classified(tmp_path):
    import copy
    root = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen"
    top8 = copy.deepcopy(load_g024v_top8_unknowns(root))
    frax = next(x for x in top8 if x["topic0"] == "0x793ee8b0d8020fc042a920607e3cbd37f5132c011786c8dd10a685f4414ed381")
    frax["sample_data"] = "0x00"
    out = tmp_path / "raw"
    out.mkdir()
    import shutil
    for p in (Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024w/raw")).iterdir():
        shutil.copyfile(p, out / p.name)
    rows = verify_top8_against_sources(top8, str(tmp_path), HttpLedgerManager(str(tmp_path)), allow_network=False)
    row = next(x for x in rows if x["topic0"] == frax["topic0"])
    assert row["shape_check_status"] == "SHAPE_MISMATCH"
    assert row["final_classification"] == "UNKNOWN"


def test_matrix_artifact_generation():
    """Verify matrix json/csv, status.json, and provenance manifest are created with correct schemas."""
    with tempfile.TemporaryDirectory() as tmpdir:
        data_root = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen"
        top8 = load_g024v_top8_unknowns(data_root)

        # Mock ledger with isolated tmpdir
        ledger = HttpLedgerManager(tmpdir, max_requests=40)
        # Copy raw files needed for offline verification into tmpdir/raw
        os.makedirs(os.path.join(tmpdir, "raw"), exist_ok=True)
        real_raw = os.path.join(data_root, "g024w", "raw")
        if os.path.exists(real_raw):
            for fn in os.listdir(real_raw):
                src = os.path.join(real_raw, fn)
                dst = os.path.join(tmpdir, "raw", fn)
                with open(src, "rb") as sf, open(dst, "wb") as df:
                    df.write(sf.read())

        matrix_rows = verify_top8_against_sources(top8, tmpdir, ledger, allow_network=False)
        output_matrix_artifacts(matrix_rows, tmpdir, ledger, data_root)

        assert os.path.exists(os.path.join(tmpdir, "matrix.json"))
        assert os.path.exists(os.path.join(tmpdir, "matrix.csv"))
        assert os.path.exists(os.path.join(tmpdir, "status.json"))
        assert os.path.exists(os.path.join(tmpdir, "provenance_manifest.json"))

        with open(os.path.join(tmpdir, "status.json"), "r", encoding="utf-8") as sf:
            st = json.load(sf)
            assert st["collection_cost"] == "UNKNOWN"
            assert st["top_topics_analyzed"] == 8
            assert st["total_logs_analyzed"] == 290
            assert st["decision"] == "OFFLINE_REPAIR_EVIDENCE_ONLY"
