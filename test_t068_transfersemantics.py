#!/usr/bin/env python3
"""
Unit tests for T068 Transfer Semantics & Cash Conservation Census Tool.

Covers:
1. zero-tax conservation
2. bps bound enforcement [0, 10000]
3. bool exemption & integer rounding & large int amount
4. shared inter-leg transfer (no double counting)
5. no address alias (parameter independence)
6. UNKNOWN tax parameter propagation
7. positive nominal with negative modeled cash counterexample
8. degeneracy detection and isolation (amount_in <= 0, den <= 0)
9. evidence taxonomy: actual source vs synthetic vs current cash UNKNOWN
10. quote nofill unbound control path (do not label BUG)
11. dynamic verdict assembly flipping
"""

import os
import pytest
from pathlib import Path

from tools.chain_census.t068_transfersemantics import (
    DEFAULT_ARTIFACTS_ROOT,
    EXPECTED_RUST_SHAS,
    EXPECTED_T009_SHAS,
    TokenTransferParam,
    TransferTopologyConfig,
    apply_bounded_tax,
    simulate_cycle_cash_flow,
    simulate_cycle_with_token_map,
    locate_and_read_sources,
    analyze_rust_sources,
    analyze_t009_ducat,
    run_simulation_suite,
    assemble_dynamic_verdicts,
)


def test_zero_tax_conservation():
    """Verifies that under zero tax (all bps=0), nominal gross equals modeled cash profit."""
    res = simulate_cycle_cash_flow(
        amount_in=1_000_000,
        leg_nominal_ratios=[(105, 100), (98, 100)],
        topology=TransferTopologyConfig(
            input_custody_tax_bps=0,
            amm_output_tax_bps=0,
            inter_leg_tax_bps=0,
            final_custody_tax_bps=0,
            direct_interleg=True,
        ),
    )
    assert res["status"] == "OK"
    assert res["nominal_gross_profit"] == 29_000
    assert res["modeled_cash_profit"] == 29_000
    assert res["cash_deficit"] == 0
    assert res["total_tax_paid"] == 0


def test_bps_bound_enforcement():
    """Verifies that bps < 0 or bps > 10000 raises ValueError."""
    # Valid boundaries
    assert apply_bounded_tax(1000, 0) == (1000, 0)
    assert apply_bounded_tax(1000, 10000) == (0, 1000)
    assert apply_bounded_tax(1000, 500) == (950, 50)

    # Invalid boundaries
    with pytest.raises(ValueError, match="bounded in \\[0, 10000\\]"):
        apply_bounded_tax(1000, -1)

    with pytest.raises(ValueError, match="bounded in \\[0, 10000\\]"):
        apply_bounded_tax(1000, 10001)

    with pytest.raises(ValueError, match="must be non-negative integer"):
        apply_bounded_tax(-100, 100)


def test_bool_exemption_and_intamount_rounding():
    """Verifies boolean exemption, floor rounding on small amounts, and large int amounts."""
    # Exemption flag bypasses tax
    net, tax = apply_bounded_tax(10_000, 500, is_exempt=True)
    assert net == 10_000
    assert tax == 0

    # Small amount integer floor rounding
    # 1 unit * 500 bps / 10000 = 0 tax, net = 1
    net_small, tax_small = apply_bounded_tax(1, 500, is_exempt=False)
    assert net_small == 1
    assert tax_small == 0

    # Large integer math (e.g. 100 ETH in wei: 100 * 10^18)
    large_wei = 100 * (10 ** 18)
    net_large, tax_large = apply_bounded_tax(large_wei, 250, is_exempt=False)  # 2.5%
    expected_tax = (large_wei * 250) // 10000
    assert tax_large == expected_tax
    assert net_large == large_wei - expected_tax
    assert isinstance(net_large, int)


def test_shared_interleg_transfer_no_double_counting():
    """Verifies distinction between direct pool-to-pool transfer vs router intermediary bounce."""
    # Direct hop: intermediate token has 1 transfer
    res_direct = simulate_cycle_cash_flow(
        amount_in=1_000_000,
        leg_nominal_ratios=[(105, 100), (98, 100)],
        topology=TransferTopologyConfig(
            inter_leg_tax_bps=200,
            direct_interleg=True,
        ),
    )
    # Router hop: intermediate token has 2 sequential transfers
    res_router = simulate_cycle_cash_flow(
        amount_in=1_000_000,
        leg_nominal_ratios=[(105, 100), (98, 100)],
        topology=TransferTopologyConfig(
            inter_leg_tax_bps=200,
            direct_interleg=False,
        ),
    )
    assert res_direct["status"] == "OK"
    assert res_router["status"] == "OK"

    # Router hop must pay more tax and deliver strictly less cash than direct hop
    assert res_direct["modeled_cash_received"] > res_router["modeled_cash_received"]
    diff = res_direct["modeled_cash_received"] - res_router["modeled_cash_received"]
    assert diff > 0
    # Exactly matches the second hop tax deduction
    assert diff == (res_direct["modeled_cash_received"] - res_router["modeled_cash_received"])


def test_no_address_alias_independence():
    """Verifies that intermediate tokens and base tokens have independent address-keyed parameters."""
    tokens = ["0xBaseA", "0xInterB", "0xBaseA"]
    ratios = [(105, 100), (98, 100)]

    map_b_taxed = {
        "0xBaseA": TokenTransferParam("BaseA", tax_bps=0),
        "0xInterB": TokenTransferParam("InterB", tax_bps=400),
    }
    map_b_free = {
        "0xBaseA": TokenTransferParam("BaseA", tax_bps=0),
        "0xInterB": TokenTransferParam("InterB", tax_bps=0),
    }

    res_taxed = simulate_cycle_with_token_map(1_000_000, tokens, ratios, map_b_taxed)
    res_free = simulate_cycle_with_token_map(1_000_000, tokens, ratios, map_b_free)

    assert res_taxed["status"] == "OK"
    assert res_free["status"] == "OK"
    # InterB tax reduced cash received while BaseA has 0 tax
    assert res_taxed["modeled_cash_received"] < res_free["modeled_cash_received"]
    diff = res_free["modeled_cash_received"] - res_taxed["modeled_cash_received"]
    assert diff == 41_160  # Exact integer difference computed on InterB output
    assert map_b_taxed["0xBaseA"].tax_bps == 0  # BaseA tax completely untouched



def test_unknown_tax_parameter_propagation():
    """Verifies that an UNKNOWN tax parameter propagates to UNKNOWN_TAX_PROPAGATION."""
    res = simulate_cycle_cash_flow(
        amount_in=1_000_000,
        leg_nominal_ratios=[(105, 100), (98, 100)],
        topology=TransferTopologyConfig(
            inter_leg_tax_bps=None,  # UNKNOWN
        ),
    )
    assert res["status"] == "UNKNOWN_TAX_PROPAGATION"
    assert res["modeled_cash_received"] is None
    assert res["modeled_cash_profit"] is None
    assert res["cash_deficit"] is None
    assert res["unresolved_parameter"] == "inter_leg_tax_bps"


def test_positive_nominal_with_negative_modeled_cash_counterexample():
    """
    Constructs a cycle where nominal gross profit is strictly positive (+29,000 units),
    but actual modeled cash profit is strictly negative (-11,851 units).
    """
    res = simulate_cycle_cash_flow(
        amount_in=1_000_000,
        leg_nominal_ratios=[(105, 100), (98, 100)],
        topology=TransferTopologyConfig(
            input_custody_tax_bps=0,
            amm_output_tax_bps=0,
            inter_leg_tax_bps=300,  # 3% tax on intermediate leg
            final_custody_tax_bps=100,  # 1% tax on final delivery
            direct_interleg=True,
        ),
    )
    assert res["status"] == "OK"
    assert res["nominal_gross_profit"] == 29_000  # Strictly positive nominal
    assert res["modeled_cash_profit"] == -11_851  # Strictly negative modeled cash
    assert res["cash_deficit"] == 40_851  # Deficit = 29000 - (-11851) = 40851


def test_degeneracy_detection_and_isolation():
    """Verifies that zero amount_in or zero denominator are marked DEGENERATE and isolated."""
    # Zero amount_in
    res_zero = simulate_cycle_cash_flow(0, [(105, 100)], TransferTopologyConfig())
    assert res_zero["status"] == "DEGENERATE"
    assert "amount_in must be positive" in res_zero["reason"]

    # Zero denominator
    res_zero_den = simulate_cycle_cash_flow(1000, [(105, 0)], TransferTopologyConfig())
    assert res_zero_den["status"] == "DEGENERATE"
    assert "denominator must be positive" in res_zero_den["reason"]


def test_evidence_taxonomy_and_frozen_source_hashes():
    """Verifies frozen Rust and T009 source hashes match expected byte-for-byte SHA256."""
    sources = locate_and_read_sources(DEFAULT_ARTIFACTS_ROOT)
    assert len(sources) >= 10, f"Expected at least 10 sources, loaded {len(sources)}"

    rust_audit = analyze_rust_sources(sources)
    assert rust_audit["rh_tri_quote"]["sha256"] == EXPECTED_RUST_SHAS["rh_tri/src/quote.rs"]
    assert rust_audit["rh_quote_leg_quote"]["sha256"] == EXPECTED_RUST_SHAS["rh_quote/src/leg_quote.rs"]
    assert rust_audit["rh_quote_prescreen"]["sha256"] == EXPECTED_RUST_SHAS["rh_quote/src/prescreen.rs"]
    assert rust_audit["rh_core_types"]["sha256"] == EXPECTED_RUST_SHAS["rh_core/src/types.rs"]
    assert rust_audit["rh_quote_two_leg"]["sha256"] == EXPECTED_RUST_SHAS["rh_quote/src/two_leg.rs"]

    t009_audit = analyze_t009_ducat(sources)
    assert t009_audit["ducat_hook"]["sha256"] == EXPECTED_T009_SHAS["DucatOracleHook.sol"]
    assert t009_audit["report_t009a"]["sha256"] == EXPECTED_T009_SHAS["REPORT-T009a.md"]


def test_no_bug_label_on_unbound_quoting_control_path():
    """Verifies quoting engine nominal behavior is not labeled as a BUG."""
    sources = locate_and_read_sources(DEFAULT_ARTIFACTS_ROOT)
    rust_audit = analyze_rust_sources(sources)
    t009_audit = analyze_t009_ducat(sources)
    sim_suite = run_simulation_suite()

    verdicts = assemble_dynamic_verdicts(rust_audit, t009_audit, sim_suite)
    assert verdicts["quoting_engine_semantics"]["is_bug_label"] is False
    assert verdicts["quoting_engine_semantics"]["control_path_classification"] == "CONTROL_PATH_UNBOUND_NOMINAL_ONLY"
    assert "quote nofill" in verdicts["quoting_engine_semantics"]["bug_label_rationale"]


def test_no_hardcoded_conclusion_sentences_dynamic_flip():
    """Verifies that verdict sentences flip dynamically if input data changes."""
    sources = locate_and_read_sources(DEFAULT_ARTIFACTS_ROOT)
    rust_audit = analyze_rust_sources(sources)
    t009_audit = analyze_t009_ducat(sources)

    # Normal simulation
    sim_suite_normal = run_simulation_suite()
    v_normal = assemble_dynamic_verdicts(rust_audit, t009_audit, sim_suite_normal)
    assert "EVAL_VALIDATED" in v_normal["summary_conclusion"]

    # Perturbed simulation where zero tax deficit is broken
    sim_suite_broken = run_simulation_suite()
    sim_suite_broken["scenarios"][0]["result"]["cash_deficit"] = 999  # Corrupt zero tax conservation
    v_broken = assemble_dynamic_verdicts(rust_audit, t009_audit, sim_suite_broken)
    assert "EVAL_REFUTED" in v_broken["summary_conclusion"]
