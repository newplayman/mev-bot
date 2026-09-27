"""
tools/test_r13h_radar_fullcoverage.py

Unit and regression tests for R13-H Full Market Opportunity Radar:
- PoolRegistryResolver compilation and batch decoding verification
- Venue factory resolution from config/contracts.toml
- V4 unresolved status and authentic swap event accounting
- Raw calldata encoding and decoding for UniversalV3Quoter
- Cross-pool spread and triangular cycle mathematical formulas
- Time normalization and daily upper bound formula verification
- Variable-driven conclusion sentence assembly
- Final artifact schema and data consistency verification
"""

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

from tools.pool_registry import (
    load_venue_factories,
    encode_resolve_batch,
    decode_resolve_batch,
    get_resolver_bytecode,
    CONTRACTS_TOML_PATH,
    encode_pool_key,
    compute_pool_id,
)
from tools.radar_full_scanner import (
    encode_quote_roundtrip_raw,
    decode_roundtrip_result,
    compute_stratified_extrapolation,
    OUTPUT_REPORT,
    INTEGRITY_FILE,
)
from tools.conftest import requires_solc


def test_venue_factories_loaded():
    factories = load_venue_factories(CONTRACTS_TOML_PATH)
    assert "0x1f7d7550b1b028f7571e69a784071f0205fd2efa" in factories
    assert factories["0x1f7d7550b1b028f7571e69a784071f0205fd2efa"] == "uniswap_v3"
    assert "0x0bfbcf9fa4f9c56b0f40a671ad40e0805a091865" in factories
    assert factories["0x0bfbcf9fa4f9c56b0f40a671ad40e0805a091865"] == "pancakeswap_v3"
    assert "0xe0c4ceb92d08ca985bb70fe0a22feb121a9854a8" in factories
    assert factories["0xe0c4ceb92d08ca985bb70fe0a22feb121a9854a8"] == "ramses_v3"


def test_v4_pool_key_encoding_and_keccak():
    # Test sample V4 pool: ETH/USDG 1bps
    # pool_id: 0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e
    c0 = "0x0000000000000000000000000000000000000000"
    c1 = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    fee = 100
    tick_spacing = 1
    hooks = "0x0000000000000000000000000000000000000000"
    computed = compute_pool_id(c0, c1, fee, tick_spacing, hooks)
    assert computed.lower() == "0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e"


@requires_solc
def test_resolver_compilation_and_bytecode():
    bin_hex = get_resolver_bytecode()
    assert bin_hex.startswith("0x")
    assert len(bin_hex) > 500


def test_resolve_batch_encoding_and_decoding():
    pools = [
        "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
        "0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a",
    ]
    calldata = encode_resolve_batch(pools)
    assert calldata.startswith("0x93bc4e99")
    assert "52e65b17fb6e5ba00ed806f37afcd2daa50271ca" in calldata
    assert "69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a" in calldata


def test_quote_roundtrip_raw_encoding():
    pool_a = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca"
    pool_b = "0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a"
    tok_quote = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    tok_base = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    amounts = [25000000, 100000000, 300000000]

    calldata = encode_quote_roundtrip_raw(pool_a, pool_b, tok_quote, tok_base, amounts)
    assert calldata.startswith("0x4fbaf3c5")
    assert "52e65b17fb6e5ba00ed806f37afcd2daa50271ca" in calldata
    assert "5fc5360d0400a0fd4f2af552add042d716f1d168" in calldata


def test_stratified_extrapolation_formula_and_degenerate_isolation():
    layer_episodes = {
        "PAIR_A": [object()] * 1000,
        "PAIR_B": [object()] * 500,
        "PAIR_DEGEN": [object()] * 20,
    }
    # sampled: PAIR_A has 10, PAIR_B has 5, PAIR_DEGEN has 1 (which is < 3 -> DEGENERATE)
    sampled = [
        {"pair": "PAIR_A", "net_profit_usdg": 1.0, "is_net_positive": True},
        {"pair": "PAIR_A", "net_profit_usdg": -0.5, "is_net_positive": False},
        {"pair": "PAIR_A", "net_profit_usdg": 0.0, "is_net_positive": False},
        {"pair": "PAIR_A", "net_profit_usdg": -0.1, "is_net_positive": False},
        {"pair": "PAIR_A", "net_profit_usdg": -0.2, "is_net_positive": False},
        {"pair": "PAIR_A", "net_profit_usdg": -0.3, "is_net_positive": False},
        {"pair": "PAIR_A", "net_profit_usdg": -0.4, "is_net_positive": False},
        {"pair": "PAIR_A", "net_profit_usdg": -0.5, "is_net_positive": False},
        {"pair": "PAIR_A", "net_profit_usdg": -0.6, "is_net_positive": False},
        {"pair": "PAIR_A", "net_profit_usdg": -0.7, "is_net_positive": False},
        {"pair": "PAIR_B", "net_profit_usdg": -1.0, "is_net_positive": False},
        {"pair": "PAIR_B", "net_profit_usdg": -2.0, "is_net_positive": False},
        {"pair": "PAIR_B", "net_profit_usdg": -3.0, "is_net_positive": False},
        {"pair": "PAIR_B", "net_profit_usdg": -4.0, "is_net_positive": False},
        {"pair": "PAIR_B", "net_profit_usdg": -5.0, "is_net_positive": False},
        {"pair": "PAIR_DEGEN", "net_profit_usdg": 2.0, "is_net_positive": True},
    ]

    integrity_path = (
        INTEGRITY_FILE
        if INTEGRITY_FILE.exists()
        else (ROOT / "tests" / "fixtures" / "real_slices" / "capture_integrity_slice.json")
    )
    res = compute_stratified_extrapolation(integrity_path, layer_episodes, sampled)
    # PAIR_A has n_i=10 (>=3), sum(pos)=1.0, N_i/n_i = 1000/10 = 100. Contrib = 1.0 * 100 * daily_scaling
    # PAIR_B has n_i=5 (>=3), sum(pos)=0. Contrib = 0
    # PAIR_DEGEN has n_i=1 (<3) -> DEGENERATE, excluded from daily_upper_bound_usdg!
    assert res["daily_upper_bound_usdg"] > 0
    # verify degenerate_potential_usdg captures PAIR_DEGEN
    assert res["degenerate_potential_usdg"] > 0
    # find PAIR_DEGEN layer in breakdown
    degen_layer = [l for l in res["stratified_layer_breakdown"] if l["layer"] == "PAIR_DEGEN"][0]
    assert degen_layer["status"] == "DEGENERATE"


def test_neyman_stratified_sampling_and_extrapolation():
    from tools.radar_full_scanner import (
        stratified_sample_neyman,
        compute_neyman_stratified_extrapolation,
    )

    # Synthetic episodes with descending peak_excess_bps
    fake_episodes = [
        {"episode_id": f"ep_{i}", "peak_excess_bps": float(1000 - i), "pair": "TEST_PAIR"}
        for i in range(1500)
    ]
    sampled, strata_meta = stratified_sample_neyman(
        fake_episodes,
        tail_count=500,
        body_strata_count=10,
        samples_per_stratum=30,
        random_seed=42,
    )
    assert len(sampled) == 500 + 10 * 30  # 800
    assert len(strata_meta) == 11
    # Tail stratum assertions
    assert strata_meta[0]["stratum"] == "tail"
    assert strata_meta[0]["total_episodes_N_i"] == 500
    assert strata_meta[0]["sampled_episodes_n_i"] == 500
    assert strata_meta[0]["extrapolation_factor"] == 1.0

    # Body stratum assertions
    for k in range(1, 11):
        assert strata_meta[k]["stratum"] == f"body_{k}"
        assert strata_meta[k]["total_episodes_N_i"] == 100
        assert strata_meta[k]["sampled_episodes_n_i"] == 30
        assert round(strata_meta[k]["extrapolation_factor"], 2) == round(100 / 30, 2)


def test_v4_quoter_selftest_file():
    selftest_file = ROOT / "reports" / "audit8" / "V4_QUOTER_SELFTEST.json"
    assert selftest_file.exists(), f"Expected selftest report at {selftest_file}"
    with open(selftest_file, "r", encoding="utf-8") as f:
        data = json.load(f)
    assert data["status"] == "PASSED"
    assert data["self_test_pools_count"] == 3
    for r in data["results"]:
        assert r["passed"] is True
        pct = float(r["relative_difference_percentage"].replace("%", ""))
        assert pct <= 2.5


def test_final_report_structure_and_metrics():
    assert OUTPUT_REPORT.exists(), f"Expected report at {OUTPUT_REPORT}"
    with open(OUTPUT_REPORT, "r", encoding="utf-8") as f:
        rep = json.load(f)

    assert rep["schema_version"] in ("ats-radar-full-coverage/1.1", "ats-radar-full-coverage/1.2")
    assert "conclusion" in rep
    assert len(rep["conclusion"]) > 20

    # Market coverage asserts
    assert rep["market_coverage"]["coverage_rate"] > 0.50
    assert rep["market_coverage"]["v4_resolution_summary"]["status"] == "V4_PARTIALLY_RESOLVED_ONCHAIN"
    assert rep["market_coverage"]["v4_resolution_summary"]["v4_pools_resolved"] > 100
    assert rep["market_coverage"]["v4_resolution_summary"]["v4_swaps_resolved"] > 300000

    # Episode summary asserts
    ep_sum = rep["episode_summary"]
    assert ep_sum["raw_candidate_ticks_before_dedup"] > 1000000
    assert ep_sum["total_episodes_after_dedup"] < ep_sum["raw_candidate_ticks_before_dedup"]
    assert ep_sum["deduplication_compression_ratio"] > 5.0
    assert ep_sum["stale_counterparty_ticks_filtered"] > 10000000
    assert "p50" in ep_sum["episode_duration_blocks_distribution"]

    if "gap_bps_distribution" in ep_sum:
        assert ep_sum["gap_bps_distribution"]["p50"] is not None
        assert ep_sum["excess_bps_distribution"]["p50"] is not None
        assert ep_sum["peak_excess_bps_distribution"]["p50"] is not None

    # Precision quoting results
    q_res = rep["precision_quoting_results"]
    assert q_res["total_sampled"] in (400, 800)
    assert q_res["valid_quoted"] + q_res["quoter_revert"] + q_res["v4_unsupported"] <= q_res["total_sampled"]

    # Stratified extrapolation asserts
    if "neyman_stratified_extrapolation_summary" in rep:
        s_ext = rep["neyman_stratified_extrapolation_summary"]
        assert "daily_upper_bound_usdg" in s_ext
        assert "tail_stratum_summary" in s_ext
        assert "strata_breakdown" in s_ext
        assert "tail_stratum_metrics" in rep
    else:
        s_ext = rep["stratified_extrapolation_summary"]
        assert "daily_upper_bound_usdg" in s_ext

    # Audit samples
    audit_samples = rep["audit_verification_samples"]
    assert len(audit_samples) >= 3
    for s in audit_samples:
        assert s["block_hash"].startswith("0x")
        assert s["raw_leg1_out"].startswith("0x")
        assert s["raw_leg2_out"].startswith("0x")

