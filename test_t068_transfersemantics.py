#!/usr/bin/env python3
"""
Unit tests for T068 Transfer Semantics & Cash Conservation Census Tool.

Covers:
1. zero-tax conservation
2. bps bound enforcement [0, 10000]
3. strict types rejection (bool, float rejected with TypeError)
4. bool exemption & integer rounding & large int amount
5. shared inter-leg transfer & two charges on shared edge rejected
6. token ring closure & exact 20-byte hex validation
7. no address alias (parameter independence)
8. missing tax config propagates UNKNOWN (not 0)
9. per-token raw tax ledger (no summing mixed tokens)
10. empty ratios & negative ratios (no UnboundLocalError)
11. UNKNOWN tax parameter propagation
12. positive nominal with negative modeled cash counterexample (model only, not real profit)
13. degeneracy detection and isolation (amount_in <= 0, den <= 0, empty ratios)
14. evidence taxonomy: actual source vs synthetic vs current cash UNKNOWN (including unsupported.rs)
15. quote nofill unbound control path (do not label BUG)
16. dynamic verdict assembly flipping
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
    validate_token_address,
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
    assert res["boundary_tax_ledger"] == {
        "input_custody": 0,
        "inter_leg": 0,
        "final_custody": 0,
    }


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


def test_strict_types_rejection():
    """Verifies that bool and float are strictly rejected for amounts and rates."""
    # bool rejected as amount
    with pytest.raises(TypeError, match="gross_amount must be strict int"):
        apply_bounded_tax(True, 100)

    with pytest.raises(TypeError, match="gross_amount must be strict int"):
        apply_bounded_tax(False, 100)

    # float rejected as amount
    with pytest.raises(TypeError, match="gross_amount must be strict int"):
        apply_bounded_tax(100.5, 100)

    # bool rejected as tax_bps
    with pytest.raises(TypeError, match="tax_bps must be strict int or None"):
        apply_bounded_tax(1000, True)

    # float rejected as tax_bps
    with pytest.raises(TypeError, match="tax_bps must be strict int or None"):
        apply_bounded_tax(1000, 50.5)

    # int / non-bool rejected as is_exempt
    with pytest.raises(TypeError, match="is_exempt must be strict bool"):
        apply_bounded_tax(1000, 100, is_exempt=1)

    # TokenTransferParam strict checks
    with pytest.raises(TypeError, match="tax_bps must be strict int or None"):
        TokenTransferParam("T", tax_bps=True)

    with pytest.raises(TypeError, match="tax_bps must be strict int or None"):
        TokenTransferParam("T", tax_bps=5.5)

    with pytest.raises(TypeError, match="is_exempt must be strict bool"):
        TokenTransferParam("T", tax_bps=100, is_exempt=1)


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
    """
    Verifies distinction between direct pool-to-pool transfer vs router intermediary bounce,
    and rejects conflicting duplicated charges on the same direct edge.
    """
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

    # Router hop delivers strictly less cash than direct hop
    assert res_direct["modeled_cash_received"] == 1_008_420
    assert res_router["modeled_cash_received"] == 988_251
    diff = res_direct["modeled_cash_received"] - res_router["modeled_cash_received"]
    assert diff == 20_169

    # Rejection of duplicated / conflicting tax config on direct single edge
    with pytest.raises(ValueError, match="Conflicting/duplicated transfer tax config"):
        simulate_cycle_cash_flow(
            amount_in=1_000_000,
            leg_nominal_ratios=[(105, 100), (98, 100)],
            topology=TransferTopologyConfig(
                amm_output_tax_bps=100,
                inter_leg_tax_bps=200,
                direct_interleg=True,
            ),
        )


def test_token_ring_closure_and_exact20hex():
    """Verifies that exact 20-byte hex is required and token ring must be closed (start == end)."""
    tok_a = "0x1111111111111111111111111111111111111111"
    tok_b = "0x2222222222222222222222222222222222222222"
    tok_c = "0x3333333333333333333333333333333333333333"

    # Non-20hex address rejected
    with pytest.raises(ValueError, match="exact 20-byte hex"):
        validate_token_address("0xBaseA")

    with pytest.raises(ValueError, match="exact 20-byte hex"):
        validate_token_address("0x123")

    # Unclosed ring rejected (start != end)
    unclosed_tokens = [tok_a, tok_b, tok_c]
    ratios = [(105, 100), (98, 100)]
    tax_map = {
        tok_a: TokenTransferParam(tok_a, tax_bps=0),
        tok_b: TokenTransferParam(tok_b, tax_bps=0),
        tok_c: TokenTransferParam(tok_c, tax_bps=0),
    }
    with pytest.raises(ValueError, match="Token ring closure check failed"):
        simulate_cycle_with_token_map(1_000_000, unclosed_tokens, ratios, tax_map)

    # Closed ring succeeds
    closed_tokens = [tok_a, tok_b, tok_a]
    res = simulate_cycle_with_token_map(1_000_000, closed_tokens, ratios, tax_map)
    assert res["status"] == "OK"


def test_no_address_alias_independence():
    """Verifies that intermediate tokens and base tokens have independent address-keyed parameters."""
    tok_a = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    tok_b = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    tokens = [tok_a, tok_b, tok_a]
    ratios = [(105, 100), (98, 100)]

    map_b_taxed = {
        tok_a: TokenTransferParam(tok_a, tax_bps=0),
        tok_b: TokenTransferParam(tok_b, tax_bps=400),
    }
    map_b_free = {
        tok_a: TokenTransferParam(tok_a, tax_bps=0),
        tok_b: TokenTransferParam(tok_b, tax_bps=0),
    }

    res_taxed = simulate_cycle_with_token_map(1_000_000, tokens, ratios, map_b_taxed)
    res_free = simulate_cycle_with_token_map(1_000_000, tokens, ratios, map_b_free)

    assert res_taxed["status"] == "OK"
    assert res_free["status"] == "OK"
    assert res_taxed["modeled_cash_received"] < res_free["modeled_cash_received"]
    diff = res_free["modeled_cash_received"] - res_taxed["modeled_cash_received"]
    assert diff == 41_160
    assert map_b_taxed[tok_a].tax_bps == 0


def test_missing_tax_config_propagates_unknown():
    """Verifies that missing tax config in token_tax_map propagates to UNKNOWN_TAX_PROPAGATION, never 0."""
    tok_a = "0x1111111111111111111111111111111111111111"
    tok_b = "0x2222222222222222222222222222222222222222"
    tokens = [tok_a, tok_b, tok_a]
    ratios = [(105, 100), (98, 100)]

    # tok_b is missing from tax map
    incomplete_map = {
        tok_a: TokenTransferParam(tok_a, tax_bps=0),
    }
    res = simulate_cycle_with_token_map(1_000_000, tokens, ratios, incomplete_map)
    assert res["status"] == "UNKNOWN_TAX_PROPAGATION"
    assert res["unresolved_token"] == tok_b
    assert "Missing tax config" in res["reason"]


def test_per_token_raw_tax_ledger():
    """Verifies that raw tax ledger preserves per-token integer deductions and does NOT sum mixed tokens."""
    tok_a = "0x1111111111111111111111111111111111111111"
    tok_b = "0x2222222222222222222222222222222222222222"
    tokens = [tok_a, tok_b, tok_a]
    ratios = [(105, 100), (98, 100)]

    tax_map = {
        tok_a: TokenTransferParam(tok_a, tax_bps=100),  # 1% on BaseA
        tok_b: TokenTransferParam(tok_b, tax_bps=200),  # 2% on InterB
    }
    res = simulate_cycle_with_token_map(1_000_000, tokens, ratios, tax_map)
    assert res["status"] == "OK"
    ledger = res["raw_tax_ledger"]

    # tok_a initial transfer: 1,000,000 * 100 // 10000 = 10,000
    # pool 0 in = 990,000
    # leg 0 swap out: 990,000 * 105 // 100 = 1,039,500 of tok_b
    # tok_b intermediate transfer: 1,039,500 * 200 // 10000 = 20,790
    # pool 1 in = 1,039,500 - 20,790 = 1,018,710 of tok_b
    # leg 1 swap out: 1,018,710 * 98 // 100 = 998,335 of tok_a
    # tok_a final transfer: 998,335 * 100 // 10000 = 9,983
    # Total tok_a tax = 10,000 + 9,983 = 19,983
    # Total tok_b tax = 20,790
    assert ledger[tok_a] == 19_983
    assert ledger[tok_b] == 20_790
    # No mixed-token scalar sum is present
    assert "total_tax_paid" not in res


def test_empty_ratios_and_negative_ratios():
    """Verifies that empty ratios and negative ratios return DEGENERATE without UnboundLocalError."""
    # Empty ratios
    res_empty = simulate_cycle_cash_flow(1_000_000, [], TransferTopologyConfig())
    assert res_empty["status"] == "DEGENERATE"
    assert "empty leg_nominal_ratios" in res_empty["reason"]

    # Negative ratio numerator
    res_neg = simulate_cycle_cash_flow(1_000_000, [(-105, 100)], TransferTopologyConfig())
    assert res_neg["status"] == "DEGENERATE"
    assert "numerator must be non-negative" in res_neg["reason"]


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
    Explicitly labeled as model evaluation, not observed real profit.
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
    assert res["nominal_gross_profit"] == 29_000
    assert res["modeled_cash_profit"] == -11_851
    assert res["cash_deficit"] == 40_851


def test_degeneracy_detection_and_isolation():
    """Verifies that zero amount_in, zero denominator, and empty ratios are marked DEGENERATE and isolated."""
    # Zero amount_in
    res_zero = simulate_cycle_cash_flow(0, [(105, 100)], TransferTopologyConfig())
    assert res_zero["status"] == "DEGENERATE"
    assert "amount_in must be positive" in res_zero["reason"]

    # Zero denominator
    res_zero_den = simulate_cycle_cash_flow(1000, [(105, 0)], TransferTopologyConfig())
    assert res_zero_den["status"] == "DEGENERATE"
    assert "denominator must be positive" in res_zero_den["reason"]

    # Empty ratios
    res_empty = simulate_cycle_cash_flow(1000, [], TransferTopologyConfig())
    assert res_empty["status"] == "DEGENERATE"
    assert "empty leg_nominal_ratios" in res_empty["reason"]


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
    assert rust_audit["rh_quote_unsupported"]["sha256"] == EXPECTED_RUST_SHAS["rh_quote/src/unsupported.rs"]
    assert rust_audit["rh_quote_unsupported"]["total_bytes"] == 2334
    assert rust_audit["rh_quote_unsupported"]["total_lines"] == 75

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
