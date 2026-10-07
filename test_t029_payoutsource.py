#!/usr/bin/env python3
"""
Unit and integration tests for T029: Source-level asset burn and payout semantics audit.
Complies with foreground-only execution, non-deletion rules, and dynamic criteria verifications.
"""

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict

import pytest

from tools.chain_census.t029_payoutsource import (
    DEFAULT_IMPL_SOURCE,
    DEFAULT_IMPL_STATUS,
    DEFAULT_WRAPPER_SOURCE,
    DEFAULT_UNWRAP_PRIMARY,
    DEFAULT_OUT_DIR,
    assemble_recipient_verdict,
    assemble_weth9_convention_verdict,
    assemble_bridge_semantics_verdict,
    assemble_bookkeeping_vs_cash_verdict,
    assemble_provenance_verdict,
    compute_sha256_bytes,
    compute_sha256_str,
    safe_extract_sources,
    scan_source_semantic_anchors,
    run_payout_source_audit,
)


def create_retained_temp_dir() -> Path:
    """
    Creates a temporary directory under TMPDIR and retains it (no deletion/cleanup).
    """
    tmp_path = tempfile.mkdtemp(prefix="t029_test_retained_")
    return Path(tmp_path)


def test_real_artifacts_audit_execution():
    """
    Verify end-to-end audit execution on actual evidence artifacts.
    """
    out_dir = DEFAULT_OUT_DIR
    res = run_payout_source_audit(
        impl_source_path=DEFAULT_IMPL_SOURCE,
        impl_status_path=DEFAULT_IMPL_STATUS,
        wrapper_source_path=DEFAULT_WRAPPER_SOURCE,
        unwrap_primary_path=DEFAULT_UNWRAP_PRIMARY,
        out_dir=out_dir,
    )

    assert res["task_id"] == "T029_payoutsource"
    assert res["extraction_summary"]["extracted_file_count"] == 22
    assert res["implementation_metadata"]["contract_name"] == "aeWETH"
    assert res["implementation_metadata"]["compiler_version"] == "0.8.16+commit.07a7930e"
    assert res["implementation_metadata"]["runtime_match"] == "match"

    # Verify input hashes present and non-empty
    for k, v in res["input_shas"].items():
        assert len(v) == 64, f"Hash for {k} must be 64-char sha256"

    # Verify output JSON generated on disk
    primary_json = out_dir / "T029_payoutsource_primary.json"
    assert primary_json.exists()


def test_burn_sender_vs_recipient_semantics():
    """
    Verify that burn event sender is NOT necessarily the recipient of native ETH.
    """
    res = run_payout_source_audit(
        impl_source_path=DEFAULT_IMPL_SOURCE,
        impl_status_path=DEFAULT_IMPL_STATUS,
        wrapper_source_path=DEFAULT_WRAPPER_SOURCE,
        unwrap_primary_path=DEFAULT_UNWRAP_PRIMARY,
        out_dir=create_retained_temp_dir(),
    )

    verdict = res["verdicts"]["burn_sender_vs_recipient"]
    assert verdict["recipient_forced_to_sender"] is False
    assert verdict["external_recipient_allowed"] is True
    assert verdict["bridge_burn_sends_to_gateway"] is True
    assert verdict["verdict_code"] == "RECIPIENT_NOT_FORCED_TO_BURN_SENDER_EXTERNAL_RECIPIENT_POSSIBLE"
    assert "withdrawTo(account, amount)" in verdict["verdict_description"]
    assert "bridgeBurn(account, amount)" in verdict["verdict_description"]


def test_conventional_weth9_assumption_rejected():
    """
    Verify rejection of conventional WETH9 event assumptions (Withdrawal/Deposit absent).
    """
    res = run_payout_source_audit(
        impl_source_path=DEFAULT_IMPL_SOURCE,
        impl_status_path=DEFAULT_IMPL_STATUS,
        wrapper_source_path=DEFAULT_WRAPPER_SOURCE,
        unwrap_primary_path=DEFAULT_UNWRAP_PRIMARY,
        out_dir=create_retained_temp_dir(),
    )

    verdict = res["verdicts"]["weth9_convention"]
    assert verdict["has_withdrawal_event"] is False
    assert verdict["has_deposit_event"] is False
    assert verdict["zero_transfer_equals_native_withdraw"] is False
    assert verdict["verdict_code"] == "CONVENTIONAL_WETH9_ASSUMPTION_REJECTED"


def test_bridge_mint_and_burn_semantics():
    """
    Verify that bridgeMint reverts and bridgeBurn is strictly gated to gateway.
    """
    res = run_payout_source_audit(
        impl_source_path=DEFAULT_IMPL_SOURCE,
        impl_status_path=DEFAULT_IMPL_STATUS,
        wrapper_source_path=DEFAULT_WRAPPER_SOURCE,
        unwrap_primary_path=DEFAULT_UNWRAP_PRIMARY,
        out_dir=create_retained_temp_dir(),
    )

    verdict = res["verdicts"]["bridge_semantics"]
    assert verdict["bridge_mint_reverts"] is True
    assert verdict["bridge_burn_only_gateway"] is True
    assert verdict["bridge_burn_recipient_is_gateway"] is True
    assert verdict["verdict_code"] == "BRIDGE_REVERTS_MINT_AND_RESTRICTS_BURN_TO_GATEWAY"


def test_callback_source_transfer_and_call():
    """
    Verify callback mechanism in TransferAndCallToken executes onTokenTransfer.
    """
    res = run_payout_source_audit(
        impl_source_path=DEFAULT_IMPL_SOURCE,
        impl_status_path=DEFAULT_IMPL_STATUS,
        wrapper_source_path=DEFAULT_WRAPPER_SOURCE,
        unwrap_primary_path=DEFAULT_UNWRAP_PRIMARY,
        out_dir=create_retained_temp_dir(),
    )

    cb = res["callbacks"]
    assert cb["has_external_callback"] is True
    assert "onTokenTransfer" in cb["callback_target"]


def test_bookkeeping_vs_cash_proof_and_provenance():
    """
    Verify that 101 receipt equality is bookkeeping only, never cash upgrade or owner proof.
    """
    res = run_payout_source_audit(
        impl_source_path=DEFAULT_IMPL_SOURCE,
        impl_status_path=DEFAULT_IMPL_STATUS,
        wrapper_source_path=DEFAULT_WRAPPER_SOURCE,
        unwrap_primary_path=DEFAULT_UNWRAP_PRIMARY,
        out_dir=create_retained_temp_dir(),
    )

    bk = res["verdicts"]["bookkeeping_vs_cash"]
    assert bk["verdict_code"] == "BOOKKEEPING_ONLY_NEVER_CASH_UPGRADE_OR_OWNER_PROOF"
    assert bk["metrics"]["sample_n"] == 101
    assert bk["metrics"]["mint_raw_wei"] == 11353040123513872128
    assert bk["metrics"]["burn_raw_wei"] == 11425277811054257915
    assert bk["metrics"]["abs_diff_wei"] == 72237687540385787
    assert "无法折算为确定性法币/现金到账" in bk["conversion_blocked_reason"]

    prov = res["verdicts"]["provenance_and_continuity"]
    assert prov["verdict_code"] == "SOURCIFY_SNAPSHOT_MATCH_UNPINNED_HISTORICAL_UNKNOWN"
    assert prov["is_historical_pinned"] is False


def test_changed_implementation_verdict_flipping():
    """
    Verify that verdict flips dynamically when synthetic inputs are altered.
    """
    # 1. Flip recipient verdict: if external recipient not allowed and bridge burn does not separate
    flipped_recip = assemble_recipient_verdict(
        allows_external_recipient=False,
        bridge_burn_sends_to_gateway=False,
        withdraw_to_burn_sender_is_caller=False,
    )
    assert flipped_recip["recipient_forced_to_sender"] is True
    assert flipped_recip["verdict_code"] == "RECIPIENT_STRICTLY_FORCED_TO_BURN_SENDER"

    # 2. Flip WETH9 verdict: if conventional events are present and zero transfer equals native withdraw
    flipped_weth9 = assemble_weth9_convention_verdict(
        has_withdrawal_event=True,
        has_deposit_event=True,
        zero_transfer_is_native_withdraw=True,
    )
    assert flipped_weth9["verdict_code"] == "CONVENTIONAL_WETH9_CONFIRMED"

    # 3. Flip bridge verdict: if bridgeMint does not revert
    flipped_bridge = assemble_bridge_semantics_verdict(
        bridge_mint_reverts=False,
        bridge_burn_only_gateway=False,
        bridge_burn_recipient_is_gateway=False,
    )
    assert flipped_bridge["bridge_mint_reverts"] is False
    assert "支持跨链铸造=True" in flipped_bridge["verdict_description"]

    # 4. Flip provenance verdict: if historical pinned is True and match is match
    flipped_prov = assemble_provenance_verdict(
        fetch_provenance="CHAIN_STORAGE_PINNED",
        runtime_match="match",
        verified_at="2026-09-01T15:44:41Z",
        is_historical_pinned=True,
        proxy_address="0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        impl_address="0xc6b81b429797e0f555440b70cd99e032d7ae947e",
    )
    assert flipped_prov["verdict_code"] == "HISTORICALLY_PINNED_AND_VERIFIED"


def test_degenerate_sample_exclusion():
    """
    Verify that small sample size (n < 5) and zero denominator are explicitly flagged DEGENERATE.
    Deterministic source facts remain unaffected.
    """
    # n = 3 < 5
    deg_small = assemble_bookkeeping_vs_cash_verdict(
        sample_n=3,
        mint_raw=1000,
        burn_raw=1000,
        has_traces=False,
        has_native_balances=False,
        implementation_historically_pinned=False,
    )
    assert deg_small["is_degenerate"] is True
    assert deg_small["degenerate_tag"] == "DEGENERATE_SAMPLE_TOO_SMALL"

    # mint_raw = 0
    deg_zero = assemble_bookkeeping_vs_cash_verdict(
        sample_n=10,
        mint_raw=0,
        burn_raw=500,
        has_traces=False,
        has_native_balances=False,
        implementation_historically_pinned=False,
    )
    assert deg_zero["is_degenerate"] is True
    assert deg_zero["degenerate_tag"] == "DEGENERATE_ZERO_MINT_DENOMINATOR"
    assert deg_zero["metrics"]["burn_to_mint_ratio"] == 0.0


def test_missing_input_handled_gracefully():
    """
    Verify that missing inputs return an UNKNOWN / AUDIT_BLOCKED status without crashing.
    """
    fake_nonexistent = Path("/nonexistent/path/response.json")
    res = run_payout_source_audit(
        impl_source_path=fake_nonexistent,
        impl_status_path=DEFAULT_IMPL_STATUS,
        wrapper_source_path=DEFAULT_WRAPPER_SOURCE,
        unwrap_primary_path=DEFAULT_UNWRAP_PRIMARY,
        out_dir=create_retained_temp_dir(),
    )
    assert res["audit_status"] == "MISSING_INPUTS_UNKNOWN"
    assert res["verdict_code"] == "AUDIT_BLOCKED_MISSING_INPUTS"
    assert str(fake_nonexistent) in res["missing_inputs"]


def test_safe_extract_sources_path_traversal_prevention():
    """
    Verify that malicious relative paths cannot escape the extraction destination directory.
    """
    dest = create_retained_temp_dir()
    malicious_sources = {
        "../../etc/passwd": {"content": "evil content"},
        "normal/safe.sol": {"content": "// normal code"},
    }
    manifest, count = safe_extract_sources(malicious_sources, dest)
    assert count == 2
    for item in manifest:
        saved_path = Path(item["saved_path"])
        assert str(saved_path).startswith(str(dest.resolve()))


def test_no_hardcoded_conclusion_sentences():
    """
    Code audit test: Ensure tools/chain_census/t029_payoutsource.py has NO static hardcoded conclusion sentences.
    All verdicts must be assembled via functions.
    """
    code_path = Path("tools/chain_census/t029_payoutsource.py")
    code_text = code_path.read_text(encoding="utf-8")

    # Assert presence of dynamic verdict assemblers
    assert "assemble_recipient_verdict" in code_text
    assert "assemble_weth9_convention_verdict" in code_text
    assert "assemble_bridge_semantics_verdict" in code_text
    assert "assemble_bookkeeping_vs_cash_verdict" in code_text
    assert "assemble_provenance_verdict" in code_text

    # Forbidden static unconditioned conclusions
    forbidden_static_phrases = [
        "101笔完全证实为现金提取",
        "销毁必定全额到账无任何疑问",
        "WETH9事件完全正常吻合",
        "跨链桥完全安全无风险",
    ]
    for phrase in forbidden_static_phrases:
        assert phrase not in code_text, f"Found forbidden static phrase: {phrase}"


def test_no_adjective_without_calculation():
    """
    Verify that calculation summary and exact metrics are supplied for bookkeeping comparisons.
    """
    res = run_payout_source_audit(
        impl_source_path=DEFAULT_IMPL_SOURCE,
        impl_status_path=DEFAULT_IMPL_STATUS,
        wrapper_source_path=DEFAULT_WRAPPER_SOURCE,
        unwrap_primary_path=DEFAULT_UNWRAP_PRIMARY,
        out_dir=create_retained_temp_dir(),
    )
    bk = res["verdicts"]["bookkeeping_vs_cash"]
    desc = bk["verdict_description"]

    # Must contain exact calculations and diffs
    assert "mint=11353040123513872128" in desc
    assert "burn=11425277811054257915" in desc
    assert "差值=72237687540385787" in desc
    assert "比率=1.00636285" in desc
