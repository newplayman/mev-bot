"""
Unit tests for tools/chain_census/t006e_cost.py.
Covers:
1. Fractional rates and exact unit conversions (wei <-> ETH).
2. Missing cost handling (unknown other cost marked UNKNOWN and NOT free).
3. Zero denominators and degenerate conditions (winrate=0, attempts=0, duration=0 -> DEGENERATE).
4. Negative and positive input flips (assumed gross profit > vs < break-even, dynamically assembling verdict).
5. P4 evidence parser and SHA256 integrity verification.
"""

from decimal import Decimal
from pathlib import Path
import pytest

from tools.chain_census.t006e_cost import (
    BlockRateSource,
    P4EvidenceSource,
    compute_conditional_ev_row,
    generate_cost_analysis,
    WEI_PER_ETH,
)


def test_unit_and_fractional_precision():
    """Verify exact Decimal arithmetic and wei/ETH conversion without float rounding."""
    total_fee_wei = 37087094120000
    orders = 26
    mean_wei = Decimal(total_fee_wei) / Decimal(orders)
    mean_eth = mean_wei / WEI_PER_ETH

    # Exact decimal representations
    assert str(mean_wei).startswith("1426426696923.0769")
    assert str(mean_eth).startswith("0.000001426426696923")

    # Round trip wei conversion
    reconstructed_wei = mean_eth * WEI_PER_ETH
    assert reconstructed_wei == mean_wei


def test_missing_cost_marked_unknown_not_free():
    """Verify skip cost and other missing costs are explicitly UNKNOWN and NOT free."""
    row = compute_conditional_ev_row(
        attempts_per_h=Decimal("3600"),
        winrate=Decimal("0.01"),
        skip_fee_eth=Decimal("0.000001426426696923"),
        successful_fee_eth=Decimal("0.000001426426696923"),
    )
    assert row["unknown_other_cost_status"] == "UNKNOWN_NOT_FREE"
    assert "胜者真实ETH利润未知" in row["verdict"]


def test_zero_denominator_and_degenerate_conditions():
    """Verify zero denominators or invalid parameters trigger DEGENERATE and isolate from verdicts."""
    # 1. Zero attempts per hour
    row_zero_att = compute_conditional_ev_row(
        attempts_per_h=Decimal("0"),
        winrate=Decimal("0.01"),
        skip_fee_eth=Decimal("0.000001"),
        successful_fee_eth=Decimal("0.000001"),
    )
    assert row_zero_att["is_degenerate"] is True
    assert row_zero_att["status"] == "DEGENERATE"
    assert "attempts_per_h <= 0" in row_zero_att["degenerate_reason"]

    # 2. Zero winrate
    row_zero_wr = compute_conditional_ev_row(
        attempts_per_h=Decimal("3600"),
        winrate=Decimal("0"),
        skip_fee_eth=Decimal("0.000001"),
        successful_fee_eth=Decimal("0.000001"),
    )
    assert row_zero_wr["is_degenerate"] is True
    assert row_zero_wr["status"] == "DEGENERATE"
    assert "winrate <= 0" in row_zero_wr["degenerate_reason"]

    # 3. Sum of rates > 1
    row_overflow = compute_conditional_ev_row(
        attempts_per_h=Decimal("3600"),
        winrate=Decimal("0.8"),
        skip_fee_eth=Decimal("0.000001"),
        successful_fee_eth=Decimal("0.000001"),
        revert_rate=Decimal("0.3"),
    )
    assert row_overflow["is_degenerate"] is True
    assert "winrate + revert_rate > 1" in row_overflow["degenerate_reason"]

    # 4. Degenerate block rate source
    block_src = BlockRateSource(override_blocks=100, override_duration_s=Decimal("0"))
    assert block_src.is_degenerate is True
    assert "duration_seconds <= 0" in block_src.degenerate_reason


def test_negative_positive_input_flips():
    """Verify verdict sentences flip cleanly with profit input data without static pre-coding."""
    attempts = Decimal("3600")
    winrate = Decimal("0.01")  # 1% winrate -> wins=36, skips=3564
    skip_fee = Decimal("0.000001")  # 1e-6 ETH
    succ_fee = Decimal("0.000001")  # 1e-6 ETH

    # Break-even gross is: (0.99 * 1e-6 / 0.01) + 1e-6 = 99 * 1e-6 + 1e-6 = 100 * 1e-6 = 0.0001 ETH
    # Case A: Positive flip (assumed profit = 0.0002 ETH > 0.0001 ETH)
    row_positive = compute_conditional_ev_row(
        attempts_per_h=attempts,
        winrate=winrate,
        skip_fee_eth=skip_fee,
        successful_fee_eth=succ_fee,
        assumed_gross_per_win_eth=Decimal("0.0002"),
    )
    assert row_positive["is_profitable"] is True
    assert Decimal(row_positive["profit_delta_eth"]) > Decimal("0")
    assert Decimal(row_positive["net_ev_eth_per_h"]) > Decimal("0")
    assert row_positive["actual_strategy_ev"] == "UNKNOWN"
    assert row_positive["net_ev_eth_per_h_scope"] == "CONDITIONAL_KNOWN_COST_COMPONENT_ONLY"

    # Case B: Negative flip (assumed profit = 0.00005 ETH < 0.0001 ETH)
    row_negative = compute_conditional_ev_row(
        attempts_per_h=attempts,
        winrate=winrate,
        skip_fee_eth=skip_fee,
        successful_fee_eth=succ_fee,
        assumed_gross_per_win_eth=Decimal("0.00005"),
    )
    assert row_negative["is_profitable"] is False
    assert Decimal(row_negative["profit_delta_eth"]) < Decimal("0")
    assert Decimal(row_negative["net_ev_eth_per_h"]) < Decimal("0")
    assert "不达标（净亏损）" in row_negative["verdict"]


def test_p4_evidence_verification_against_actual_file():
    """Verify parsing and checksum validation of the real sibling P4_ROUND1_SUMMARY_CN.md."""
    p4_path = Path("../mev-bot-artifacts/ops/rusthot/P4_ROUND1_SUMMARY_CN.md")
    if not p4_path.exists():
        pytest.skip("P4 summary sibling file not available in test environment")

    evidence = P4EvidenceSource(p4_path)
    assert evidence.verified is True
    assert evidence.actual_orders == 26
    assert evidence.total_fee_wei == 37087094120000
    assert len(evidence.sha256) == 64
    assert "actual_orders" in evidence.line_citations
    assert "total_fee_wei" in evidence.line_citations

    # Verify mathematical exact mean fee
    expected_mean_wei = Decimal("37087094120000") / Decimal("26")
    assert evidence.mean_fee_wei == expected_mean_wei


def test_full_analysis_structure():
    """Verify end-to-end generate_cost_analysis produces compliant output structure."""
    p4_path = Path("../mev-bot-artifacts/ops/rusthot/P4_ROUND1_SUMMARY_CN.md")
    if not p4_path.exists():
        pytest.skip("P4 summary sibling file not available in test environment")

    p4_evidence = P4EvidenceSource(p4_path)
    block_source = BlockRateSource(override_blocks=14400, override_duration_s=Decimal("3600"))

    analysis = generate_cost_analysis(
        p4_evidence=p4_evidence,
        block_rate=block_source,
        attempts_grid=[60, 600, 3600, 36000],
        winrate_grid=[Decimal("0.001"), Decimal("0.01"), Decimal("0.1")],
        assumed_gross_eth=Decimal("0.001"),
        eth_usd=Decimal("2500"),
    )

    meta = analysis["metadata"]
    assert meta["actual_orders"] == 26
    assert meta["total_fee_wei"] == 37087094120000
    assert meta["rules_compliance"]["rule_1_no_static_sentences"] == "VERIFIED_DYNAMICALLY_ASSEMBLED"
    assert meta["rules_compliance"]["rule_2_no_adjectives_all_numeric"] == "VERIFIED_EXPLICIT_DIFFERENCES_AND_REASONS"
    assert meta["rules_compliance"]["rule_3_degenerate_isolated"] == "VERIFIED_EXPLICIT_DEGENERATE_FLAG_AND_REASON"

    # Verify comparison summary has entries for 0.001, 0.01, 0.1
    comp = analysis["comparison_summary"]
    assert len(comp) == 3
    assert comp[0]["winrate"] == "0.001"
    assert comp[1]["winrate"] == "0.01"
    assert comp[2]["winrate"] == "0.1"

    # P4 fee (mean ~1.426e-6) is greater than userapprox (9.3e-7)
    for c in comp:
        assert Decimal(c["p4_required_gross_eth"]) > Decimal(c["user_approx_required_gross_eth"])
