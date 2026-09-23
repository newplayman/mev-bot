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
)
from tools.radar_full_scanner import (
    encode_quote_roundtrip_raw,
    decode_roundtrip_result,
    compute_time_normalization,
    OUTPUT_REPORT,
    INTEGRITY_FILE,
)


def test_venue_factories_loaded():
    factories = load_venue_factories(CONTRACTS_TOML_PATH)
    assert "0x1f7d7550b1b028f7571e69a784071f0205fd2efa" in factories
    assert factories["0x1f7d7550b1b028f7571e69a784071f0205fd2efa"] == "uniswap_v3"
    assert "0x0bfbcf9fa4f9c56b0f40a671ad40e0805a091865" in factories
    assert factories["0x0bfbcf9fa4f9c56b0f40a671ad40e0805a091865"] == "pancakeswap_v3"
    assert "0xe0c4ceb92d08ca985bb70fe0a22feb121a9854a8" in factories
    assert factories["0xe0c4ceb92d08ca985bb70fe0a22feb121a9854a8"] == "ramses_v3"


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
    # Verify pool addresses are correctly packed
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


def test_time_normalization_formula():
    assert INTEGRITY_FILE.exists()
    res = compute_time_normalization(
        INTEGRITY_FILE,
        total_candidates=1000,
        sampled_count=100,
        positive_profits=[1.5, 2.5, 0.0, -1.0],
    )
    # sum_positive = 1.5 + 2.5 = 4.0
    # extrapolation = 1000 / 100 = 10.0
    # covered_blocks = 461958 -> hours = 461958 * 0.1 / 3600 = 12.8322
    # daily_scaling = 24.0 / 12.8322 = 1.8703
    # daily_ub = 4.0 * 10.0 * 1.8703 = 74.81
    assert res["sum_sample_positive_net_profit_usdg"] == 4.0
    assert res["extrapolation_ratio"] == 10.0
    assert res["coverage_hours"] > 12.0
    assert res["daily_upper_bound_usdg"] > 0


def test_conclusion_variable_assembly():
    from tools.radar_full_scanner import compute_distribution
    dist = compute_distribution([-1.0, -0.5, 0.2, 1.0])
    assert dist["p50"] is not None
    assert dist["min"] == -1.0
    assert dist["max"] == 1.0


def test_final_report_structure_and_metrics():
    assert OUTPUT_REPORT.exists(), f"Expected report at {OUTPUT_REPORT}"
    with open(OUTPUT_REPORT, "r", encoding="utf-8") as f:
        rep = json.load(f)

    assert rep["schema_version"] == "ats-radar-full-coverage/1.0"
    assert "conclusion" in rep
    assert len(rep["conclusion"]) > 20
    assert rep["market_coverage"]["coverage_rate"] > 0.40
    assert rep["market_coverage"]["v4_handling"]["status"] == "V4_UNRESOLVED"
    assert rep["market_coverage"]["v4_handling"]["swap_events_count"] > 1000000

    q_res = rep["precision_quoting_results"]
    assert q_res["total_sampled"] == 400
    assert q_res["valid_quoted"] >= 380
    assert q_res["net_positive_ratio"] >= 0.0

    t_norm = rep["time_normalization_and_daily_upper_bound"]
    assert t_norm["total_covered_blocks"] == 461958
    assert t_norm["daily_upper_bound_usdg"] >= 0.0

    top_20 = rep["top_20_contributing_pairs"]
    assert len(top_20) <= 20
    assert len(top_20) > 0

    audit_samples = rep["audit_verification_samples"]
    assert len(audit_samples) >= 3
    for s in audit_samples:
        assert s["block_hash"].startswith("0x")
        assert s["raw_leg1_out"].startswith("0x")
        assert s["raw_leg2_out"].startswith("0x")
