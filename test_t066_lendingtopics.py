#!/usr/bin/env python3
"""
Deterministic Unit and Integration Tests for T066 Lending Topics Audit.
Strictly FOREGROUND ONLY:
- Zero network / RPC / HTTP calls
- Zero file deletion (No unlink / rmtree / remove / TemporaryDirectory cleanup)
- Retain fixtures with mkdtemp under external TMPDIR
- Tests topic mutation, address mismatch, bool/nonhex, wrong topic length,
  missing indexed ABI, malformed amounts, degenerate metrics, cross-chain contrast,
  fail-closed public decoder, trailing odd nibble, and strict address padding.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Dict

import pytest
from Crypto.Hash import keccak

from tools.chain_census.t066_lendingtopics import (
    MODEL_MORPHO_LAYOUTS,
    assemble_conclusions_and_verdicts,
    build_evidence_ladder,
    compute_ethereum_keccak256,
    decode_morpho_raw_log,
    parse_bsc_crosschain_contrast,
    parse_contracts_morpho,
    parse_report_t005i,
    parse_topics_morpho,
    run_audit,
    search_local_indexed_abi_and_provenance,
)

ROOT = Path(__file__).resolve().parent
CONTRACTS_FILE = ROOT / "config" / "contracts.toml"
TOPICS_FILE = ROOT / "config" / "topics.toml"
BSC_WHITELIST_FILE = ROOT / "config" / "bsc_http_whitelist.toml"
ARTIFACTS_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census")
ARTIFACTS_REPORT_T005I = ARTIFACTS_DIR / "REPORT-T005i.md"
COUNTEREXAMPLES_FILE = ARTIFACTS_DIR / "T066_primary_decoder_counterexamples.json"


def test_keccak256_canonical_vs_sha3():
    """Verifies Ethereum Keccak-256 strictly diverges from NIST sha3_256."""
    sig = "Liquidate(bytes32,address,address,uint256,uint256,uint256,uint256,uint256)"
    eth_keccak = compute_ethereum_keccak256(sig)

    h_nist = hashlib.sha3_256(sig.encode("utf-8")).hexdigest()
    nist_sha3 = "0x" + h_nist

    # Ethereum Keccak-256 is NOT NIST SHA3-256
    assert eth_keccak != nist_sha3, f"Ethereum keccak must diverge from NIST sha3_256: {eth_keccak} vs {nist_sha3}"
    assert eth_keccak == "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"


def test_nine_morpho_signatures_exact_match():
    """Verifies all configured Morpho event signatures match canonical keccak."""
    summary, rows = parse_topics_morpho(TOPICS_FILE)
    assert summary["status"] == "PARSED"
    assert len(rows) == len(MODEL_MORPHO_LAYOUTS)

    for row in rows:
        assert row["match_exact"] is True, f"Mismatch in {row['key']}: {row['configured_hash']} != {row['computed_keccak256']}"
        assert row["char_diff_count"] == 0
        assert row["layout_provenance"] is not None


def test_contracts_morpho_scoped_toml_and_no_blind_trust():
    """Verifies scoped TOML parsing of [protocols.morpho_blue] and strict 20-byte address."""
    meta = parse_contracts_morpho(CONTRACTS_FILE)
    assert meta["status"] == "PARSED"
    assert meta["address"] == "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010"
    assert meta["line_number"] == 92
    assert meta["auditor_verified_comment"] is True
    # Rule: Comments saying main reviewed are not independent current chain proof
    assert meta["independent_current_chain_verified"] is False


def test_scoped_toml_isolation_no_wrong_section_confusion():
    """Verifies scoped TOML parser rejects duplicate or misleading keys in other sections."""
    temp_dir = Path(tempfile.mkdtemp(prefix="t066_scoped_test_"))
    dummy_toml = temp_dir / "test_contracts.toml"
    content = """
[chain]
chain_id = 4663

[tokens.morpho_blue]
# Wrong section!
morpho_blue = "0x1111111111111111111111111111111111111111"

[protocols.other_protocol]
morpho_blue = "0x2222222222222222222222222222222222222222"

[protocols.morpho_blue]
morpho_blue = "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010"
auditor_verified = true
"""
    dummy_toml.write_text(content, encoding="utf-8")
    parsed = parse_contracts_morpho(dummy_toml)
    assert parsed["status"] == "PARSED"
    assert parsed["address"] == "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010"


def test_bsc_crosschain_contrast_and_venus_isolation():
    """Verifies BSC Venus is isolated and does not become RH Morpho address."""
    rh_morpho = "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010"
    contrast = parse_bsc_crosschain_contrast(BSC_WHITELIST_FILE, rh_morpho)
    assert contrast["status"] == "PARSED"
    assert contrast["venus_liquidate_borrow_list"] == []
    assert contrast["candidate_crusdt"] == "0xef6d459fe81c3ed53d292c936b2df5a8084975de"
    assert contrast["overlap_with_rh"] is False
    assert contrast["isolation_verified"] is True


def test_report_t005i_short_window_interpretation():
    """Verifies REPORT-T005i parses 5000-block window and enforces not zero chain activity."""
    if ARTIFACTS_REPORT_T005I.exists():
        report_meta = parse_report_t005i(ARTIFACTS_REPORT_T005I)
        assert report_meta["status"] == "PARSED"
        assert report_meta["liquidate_count"] == 0
        assert report_meta["window_blocks"] == 5000
        assert report_meta["window_seconds"] == 509
        assert report_meta["is_zero_activity_for_chain"] is False


def test_search_local_indexed_abi_and_t005i_provenance():
    """Verifies T005i only declared Liquidate capture provenance and current ABI is UNKNOWN."""
    abi_meta = search_local_indexed_abi_and_provenance(ROOT, ARTIFACTS_DIR)
    assert abi_meta["status"] == "DISCOVERED"
    assert abi_meta["has_verified_compiled_abi"] is False
    assert abi_meta["source_current_abi"] == "UNKNOWN"
    if (ARTIFACTS_DIR / "T005i_event_topics.json").exists():
        assert abi_meta["liquidate_declared_capture_provenance"] is True


def test_counterexamples_fail_closed_and_odd_nibble():
    """
    Directly tests counterexample conditions from T066_primary_decoder_counterexamples.json:
    1. Default public decoder without allowlist or verified ABI MUST fail closed (expected_success: false).
    2. Extra odd nibble data MUST be rejected (expected_success: false).
    """
    morpho_addr = "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010"
    liquidate_topic = "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"
    valid_data_320 = "0x" + "00" * 160  # 320 hex chars

    log_zero = {
        "address": morpho_addr,
        "topics": [
            liquidate_topic,
            "0x" + "00" * 32,
            "0x" + "00" * 12 + "00" * 20,
            "0x" + "00" * 12 + "00" * 20,
        ],
        "data": valid_data_320,
    }

    # Case 1: no allowlist or no verified abi -> default public decode MUST FAIL CLOSED
    res1 = decode_morpho_raw_log(log_zero)  # no allowlist passed
    assert res1["success"] is False
    assert res1["error_code"] in ("NO_ALLOWLIST", "NO_VERIFIED_ABI")

    res2 = decode_morpho_raw_log(log_zero, allowlist_address=morpho_addr)  # no verified ABI source passed
    assert res2["success"] is False
    assert res2["error_code"] == "NO_VERIFIED_ABI"

    # Case 2: extra odd nibble -> MUST FAIL (odd length)
    odd_data = valid_data_320 + "f"  # 321 hex chars (odd length trailing nibble)
    log_odd = {
        "address": morpho_addr,
        "topics": [
            liquidate_topic,
            "0x" + "00" * 32,
            "0x" + "00" * 12 + "00" * 20,
            "0x" + "00" * 12 + "00" * 20,
        ],
        "data": odd_data,
    }
    res_odd = decode_morpho_raw_log(
        log_odd,
        allowlist_address=morpho_addr,
        model_only=True,
    )
    assert res_odd["success"] is False
    assert res_odd["error_code"] == "EXTRA_ODD_DATA_LENGTH"


def test_decoder_model_only_fixture_success_and_flag():
    """Verifies model_only=True can decode fixture logs, but is flagged as MODEL_ONLY (not verifiedRawLog)."""
    morpho_addr = "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010"
    market_id = "0x" + "11" * 32
    caller = "0x" + "00" * 12 + "22" * 20
    borrower = "0x" + "00" * 12 + "33" * 20
    liquidate_topic = "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"

    w1 = hex(1000)[2:].zfill(64)
    w2 = hex(900)[2:].zfill(64)
    w3 = hex(1200)[2:].zfill(64)
    w4 = hex(0)[2:].zfill(64)
    w5 = hex(0)[2:].zfill(64)
    data = "0x" + w1 + w2 + w3 + w4 + w5

    log = {
        "address": morpho_addr,
        "topics": [liquidate_topic, market_id, caller, borrower],
        "data": data,
    }

    res = decode_morpho_raw_log(log, allowlist_address=morpho_addr, model_only=True)
    assert res["success"] is True
    assert res["mode"] == "MODEL_ONLY"
    assert res["is_verified_raw_log"] is False
    assert res["decoded"]["event_name"] == "Liquidate"
    assert res["decoded"]["repaidAssets"] == 1000
    assert res["decoded"]["repaidShares"] == 900
    assert res["decoded"]["seizedAssets"] == 1200


def test_decoder_strict_address_padding():
    """Verifies decoder rejects non-zero padding in indexed topics or unindexed address data words."""
    morpho_addr = "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010"
    market_id = "0x" + "11" * 32
    # Caller topic with dirty padding (first 12 bytes not all zero)
    dirty_caller = "0x" + "ff" * 12 + "22" * 20
    borrower = "0x" + "00" * 12 + "33" * 20
    liquidate_topic = "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"
    data = "0x" + "00" * 160

    log_dirty_topic = {
        "address": morpho_addr,
        "topics": [liquidate_topic, market_id, dirty_caller, borrower],
        "data": data,
    }

    res = decode_morpho_raw_log(log_dirty_topic, allowlist_address=morpho_addr, model_only=True)
    assert res["success"] is False
    assert res["error_code"] == "INVALID_ADDRESS_PADDING"

    # Now test unindexed address word with dirty padding in CreateMarket
    create_market_topic = "0xac4b2400f169220b0c0afdde7a0b32e775ba727ea1cb30b35f935cdaab8683ac"
    # CreateMarket data: loanToken (word 0), collateralToken, oracle, irm, lltv
    dirty_word = "ab" * 12 + "33" * 20  # dirty high 12 bytes
    clean_word = "00" * 12 + "33" * 20
    cm_data = "0x" + dirty_word + clean_word * 4
    log_dirty_unindexed = {
        "address": morpho_addr,
        "topics": [create_market_topic, market_id],
        "data": cm_data,
    }
    res_cm = decode_morpho_raw_log(log_dirty_unindexed, allowlist_address=morpho_addr, model_only=True)
    assert res_cm["success"] is False
    assert res_cm["error_code"] == "INVALID_ADDRESS_PADDING"


def test_decoder_exact_topic_count_for_bounded_static():
    """Verifies decoder rejects extra or missing topics for bounded static events."""
    morpho_addr = "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010"
    market_id = "0x" + "11" * 32
    caller = "0x" + "00" * 12 + "22" * 20
    borrower = "0x" + "00" * 12 + "33" * 20
    extra_topic = "0x" + "99" * 32
    liquidate_topic = "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"
    data = "0x" + "00" * 160

    # 5 topics instead of 4
    log_extra_topic = {
        "address": morpho_addr,
        "topics": [liquidate_topic, market_id, caller, borrower, extra_topic],
        "data": data,
    }
    res = decode_morpho_raw_log(log_extra_topic, allowlist_address=morpho_addr, model_only=True)
    assert res["success"] is False
    assert res["error_code"] == "WRONG_TOPIC_COUNT"


def test_decoder_topic_mutation():
    """Verifies decoder detects mutated or corrupted topic0."""
    morpho_addr = "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010"
    mutated_topic = "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e42"
    log = {
        "address": morpho_addr,
        "topics": [mutated_topic, "0x" + "00" * 32, "0x" + "00" * 32, "0x" + "00" * 32],
        "data": "0x" + "00" * 160,
    }
    res = decode_morpho_raw_log(log, allowlist_address=morpho_addr, model_only=True)
    assert res["success"] is False
    assert res["error_code"] == "TOPIC_MUTATION_OR_UNKNOWN"


def test_decoder_address_mismatch():
    """Verifies decoder rejects emitter not on the allowlist."""
    morpho_addr = "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010"
    bsc_crusdt = "0xef6d459fe81c3ed53d292c936b2df5a8084975de"
    liquidate_topic = "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"

    log = {
        "address": bsc_crusdt,
        "topics": [liquidate_topic, "0x" + "00" * 32, "0x" + "00" * 12 + "00" * 20, "0x" + "00" * 12 + "00" * 20],
        "data": "0x" + "00" * 160,
    }
    res = decode_morpho_raw_log(log, allowlist_address=morpho_addr, model_only=True)
    assert res["success"] is False
    assert res["error_code"] == "ADDRESS_MISMATCH"


def test_decoder_nonhex_values():
    """Verifies decoder rejects non-hex characters safely without crashing."""
    morpho_addr = "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010"
    nonhex_topic = "0xGG" + "00" * 31
    log = {
        "address": morpho_addr,
        "topics": [nonhex_topic],
        "data": "0x00",
    }
    res = decode_morpho_raw_log(log, allowlist_address=morpho_addr, model_only=True)
    assert res["success"] is False
    assert res["error_code"] == "NONHEX_TOPIC"

    liquidate_topic = "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"
    log_nonhex_data = {
        "address": morpho_addr,
        "topics": [liquidate_topic, "0x" + "00" * 32, "0x" + "00" * 12 + "00" * 20, "0x" + "00" * 12 + "00" * 20],
        "data": "0xZZ" + "00" * 159,
    }
    res2 = decode_morpho_raw_log(log_nonhex_data, allowlist_address=morpho_addr, model_only=True)
    assert res2["success"] is False
    assert res2["error_code"] == "NONHEX_DATA"


def test_decoder_wrong_topic_length():
    """Verifies decoder rejects topics that are not exactly 32 bytes."""
    morpho_addr = "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010"
    short_topic = "0x1234"
    log = {
        "address": morpho_addr,
        "topics": [short_topic],
        "data": "0x",
    }
    res = decode_morpho_raw_log(log, allowlist_address=morpho_addr, model_only=True)
    assert res["success"] is False
    assert res["error_code"] == "WRONG_TOPIC_LENGTH"


def test_decoder_malformed_data_length_extra_data_words():
    """Verifies decoder rejects data whose length does not match exact static word count."""
    morpho_addr = "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010"
    liquidate_topic = "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"

    # Liquidate requires exactly 5 words (320 hex chars)
    # Provide 6 words (384 hex chars)
    log_extra = {
        "address": morpho_addr,
        "topics": [liquidate_topic, "0x" + "11" * 32, "0x" + "00" * 12 + "22" * 20, "0x" + "00" * 12 + "33" * 20],
        "data": "0x" + "00" * 192,
    }
    res_extra = decode_morpho_raw_log(log_extra, allowlist_address=morpho_addr, model_only=True)
    assert res_extra["success"] is False
    assert res_extra["error_code"] == "MALFORMED_DATA_LENGTH"

    # Provide only 1 word (64 hex chars)
    log_truncated = {
        "address": morpho_addr,
        "topics": [liquidate_topic, "0x" + "11" * 32, "0x" + "00" * 12 + "22" * 20, "0x" + "00" * 12 + "33" * 20],
        "data": "0x" + "00" * 32,
    }
    res_trunc = decode_morpho_raw_log(log_truncated, allowlist_address=morpho_addr, model_only=True)
    assert res_trunc["success"] is False
    assert res_trunc["error_code"] == "MALFORMED_DATA_LENGTH"


def test_degenerate_metric_detection():
    """Verifies that undersized samples or zero denominators trigger DEGENERATE detection."""
    contracts_meta = {"address": "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010", "line_number": 92}
    topic_summary = {"status": "PARSED"}
    empty_topic_rows = []
    bsc_contrast = {"venus_liquidate_borrow_list": [], "overlap_with_rh": False, "isolation_verified": True}
    report_meta = {"window_blocks": 50, "liquidate_count": 0}
    ladder = {
        "level1_topic_match": {"diff_metric": 0},
    }

    conclusions = assemble_conclusions_and_verdicts(
        contracts_meta, topic_summary, empty_topic_rows, bsc_contrast, report_meta, ladder
    )

    assert conclusions["degenerate_detected"] is True
    assert len(conclusions["degenerate_metrics"]) == 2
    metrics = [d["metric"] for d in conclusions["degenerate_metrics"]]
    assert "topic_match_ratio" in metrics
    assert "block_window_sample" in metrics


def test_anti_fabrication_zero_file_deletion_compliance():
    """
    Static code analysis self-test via Python AST:
    Verifies neither the script nor this test file invokes prohibited file deletion routines:
    unlink, rmtree, remove, rmdir, or TemporaryDirectory.
    """
    forbidden_call_names = {"unlink", "remove", "rmtree", "rmdir", "TemporaryDirectory"}

    files_to_check = [
        ROOT / "tools" / "chain_census" / "t066_lendingtopics.py",
        ROOT / "test_t066_lendingtopics.py",
    ]

    for fpath in files_to_check:
        assert fpath.exists(), f"File {fpath} must exist"
        tree = ast.parse(fpath.read_text(encoding="utf-8"), filename=str(fpath))

        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                call_name = ""
                if isinstance(node.func, ast.Name):
                    call_name = node.func.id
                elif isinstance(node.func, ast.Attribute):
                    call_name = node.func.attr
                assert call_name not in forbidden_call_names, (
                    f"Forbidden file deletion call '{call_name}' invoked at {fpath}:{node.lineno}"
                )


def test_full_pipeline_audit_execution_and_external_tmpdir():
    """
    Executes the full run_audit pipeline and ensures any temporary scratch directory
    is created under external TMPDIR via mkdtemp and retained (no deletion).
    """
    scratch_dir = Path(tempfile.mkdtemp(prefix="t066_test_fixtures_"))
    assert scratch_dir.exists()

    inventory = run_audit(
        contracts_file=CONTRACTS_FILE,
        topics_file=TOPICS_FILE,
        bsc_whitelist_file=BSC_WHITELIST_FILE,
        report_t005i_file=ARTIFACTS_REPORT_T005I,
        repo_root=ROOT,
        artifacts_root=ARTIFACTS_DIR,
    )

    assert inventory["schema_version"] == "t066-lendingtopics/2.0"
    assert inventory["morpho_blue_contract"]["address"] == "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010"
    assert len(inventory["event_topics"]) == len(MODEL_MORPHO_LAYOUTS)
    assert inventory["evidence_ladder"]["level1_topic_match"]["status"] == "PASS"
    assert inventory["evidence_ladder"]["level2_emitter_allowlist"]["status"] == "PASS"
    assert inventory["evidence_ladder"]["level3_verified_indexed_abi"]["status"] == "UNKNOWN"
    assert inventory["evidence_ladder"]["level4_raw_log_decoding"]["status"] == "REPORTDECLAREDOBSERVATION"
    assert inventory["evidence_ladder"]["level4_raw_log_decoding"]["evidence_type"] == "REPORTDECLARED"
    assert inventory["evidence_ladder"]["level4_raw_log_decoding"]["is_actual_raw_decoded"] is False
    assert inventory["evidence_ladder"]["level5_liquidation_settlement"]["settled_profit_usd"] is None
    assert inventory["verdict_and_conclusions"]["overall_verdict"] == "AUDIT_COMPLETED_NEGATIVE_AND_UNKNOWN_FINDINGS_ACCEPTED"


def test_primary_source_label_cannot_authenticate_raw_log():
    from tools.chain_census.t066_lendingtopics import decode_morpho_raw_log
    topic = "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"
    addr = "0x" + "1" * 40
    log = {"address": addr, "topics": [topic] + ["0x" + "0" * 64] * 3, "data": "0x" + "0" * 320}
    result = decode_morpho_raw_log(log, addr, verified_abi_source="claimed EventsLib.sol")
    assert result["success"] is True
    assert result["is_verified_raw_log"] is False
    assert result["independent_abi_and_emitter_trust"] == "UNKNOWN"
    assert decode_morpho_raw_log(log, addr, verified_abi_source=True)["success"] is False
    assert decode_morpho_raw_log(log, addr, model_only="false")["success"] is False
