import os
import json
import csv
import hashlib
from pathlib import Path
import pytest
import sys
from tools.onchain_research.gen_g024_replay import fee_fields, hexint, replay_chain

BASE_DIR = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024")
DOCS_DIR = Path("docs/onchain-research/gen")

def test_manifest_and_evidence_shas():
    manifest_f = BASE_DIR / "manifest.json"
    assert manifest_f.exists(), "manifest.json missing"
    manifest = json.loads(manifest_f.read_text())
    
    for cname in ["arbitrum", "unichain", "ink"]:
        cinfo = manifest[cname]
        raw_dir = BASE_DIR / cname / "raw"
        res_dir = BASE_DIR / cname / "result"
        
        # Verify probe evidence
        probe_f = raw_dir / "probe_evidence.json"
        assert probe_f.exists()
        assert hashlib.sha256(probe_f.read_bytes()).hexdigest() == cinfo["probe_evidence"]
        
        # Verify swap logs
        logs_f = raw_dir / "all_swap_logs.json"
        assert logs_f.exists()
        assert hashlib.sha256(logs_f.read_bytes()).hexdigest() == cinfo["all_swap_logs"]
        
        # Verify receipts
        rc_f = raw_dir / "receipts.json"
        assert rc_f.exists()
        assert hashlib.sha256(rc_f.read_bytes()).hexdigest() == cinfo["receipts"]
        
        # Verify final census
        fc_f = res_dir / "final_census.json"
        assert fc_f.exists()
        assert hashlib.sha256(fc_f.read_bytes()).hexdigest() == cinfo["final_census_json"]
        
        # Verify CSV
        csv_f = res_dir / f"{cname}_cyclic_txs.csv"
        assert csv_f.exists()
        assert hashlib.sha256(csv_f.read_bytes()).hexdigest() == cinfo["cyclic_txs_csv"]

def test_frozen_window_consistency():
    # Exactly 1 hour: 3600 seconds
    for cname in ["arbitrum", "unichain", "ink"]:
        fc = json.loads((BASE_DIR / cname / "result" / "final_census.json").read_text())
        assert fc["window_utc"] == "2026-10-10 19:47:26Z -> 2026-10-10 20:47:26Z"

def test_sample_recalculation_arbitrum():
    # Replay 2 cyclic transactions from Arbitrum raw receipts
    rc_dict = json.loads((BASE_DIR / "arbitrum" / "raw" / "receipts.json").read_text())
    prices = json.loads((BASE_DIR / "pricing_evidence.json").read_text())["response"]
    eth_usd = prices["coingecko:ethereum"]["price"]
    
    # Tx 1: 0x466fade4b26fb66cece544b0338466537ef5a48284eb00e881f06b0041901584
    tx1_hash = "0x466fade4b26fb66cece544b0338466537ef5a48284eb00e881f06b0041901584"
    rc1 = rc_dict[tx1_hash]
    assert rc1["status"] in ("0x1", 1)
    gas_used1 = int(rc1["gasUsed"], 16)
    eff_gp1 = int(rc1["effectiveGasPrice"], 16)
    gas_wei1 = gas_used1 * eff_gp1
    gas_usd1 = (gas_wei1 / 1e18) * eth_usd
    assert gas_usd1 > 0
    
    # Tx 2: 0x7dac26a0a26cbd00441651c3db3394c84cb558f03be290c43952062dbe40568a
    tx2_hash = "0x7dac26a0a26cbd00441651c3db3394c84cb558f03be290c43952062dbe40568a"
    rc2 = rc_dict[tx2_hash]
    assert rc2["status"] in ("0x1", 1)
    gas_used2 = int(rc2["gasUsed"], 16)
    eff_gp2 = int(rc2["effectiveGasPrice"], 16)
    gas_wei2 = gas_used2 * eff_gp2
    gas_usd2 = (gas_wei2 / 1e18) * eth_usd
    assert gas_usd2 > 0

def test_sample_recalculation_ink():
    # Replay 2 cyclic transactions from Ink raw receipts
    rc_dict = json.loads((BASE_DIR / "ink" / "raw" / "receipts.json").read_text())
    prices = json.loads((BASE_DIR / "pricing_evidence.json").read_text())["response"]
    eth_usd = prices["coingecko:ethereum"]["price"]
    
    tx1_hash = "0xe44ef21e579ad6248314399187d078a78810906b5f5b1f52233d5282563dd222"
    rc1 = rc_dict[tx1_hash]
    assert rc1["status"] in ("0x1", 1)
    gas_used1 = int(rc1["gasUsed"], 16)
    eff_gp1 = int(rc1["effectiveGasPrice"], 16)
    l1_fee1 = int(rc1.get("l1Fee", "0x0"), 16)
    tot_fee1 = gas_used1 * eff_gp1 + l1_fee1
    gas_usd1 = (tot_fee1 / 1e18) * eth_usd
    assert gas_usd1 > 0
    
    tx2_hash = "0x211c547b95ae6935a64b23990307baf8df5990da5900dbc3d86d3d47623f8755"
    rc2 = rc_dict[tx2_hash]
    assert rc2["status"] in ("0x1", 1)
    gas_used2 = int(rc2["gasUsed"], 16)
    eff_gp2 = int(rc2["effectiveGasPrice"], 16)
    l1_fee2 = int(rc2.get("l1Fee", "0x0"), 16)
    tot_fee2 = gas_used2 * eff_gp2 + l1_fee2
    gas_usd2 = (tot_fee2 / 1e18) * eth_usd
    assert gas_usd2 > 0

def test_unichain_honest_zero_evidence():
    # Unichain had 27 candidates, 0 cyclic arbs found
    fc = json.loads((BASE_DIR / "unichain" / "result" / "final_census.json").read_text())
    assert fc["total_candidates"] == 27
    assert fc["cyclic_count"] == 0
    # Must prove scanning coverage
    assert fc["non_cyclic_breakdown"]["neg_token"] == 14
    assert fc["non_cyclic_breakdown"]["venue_unbalanced"] == 5
    assert fc["non_cyclic_breakdown"]["no_pos"] == 7
    assert fc["non_cyclic_breakdown"]["v4_unexplained"] == 1

def test_report_line_counts():
    for fpath, max_lines in [
        (DOCS_DIR / "G024_ARBITRUM_CN.md", 30),
        (DOCS_DIR / "G024_UNICHAIN_CN.md", 30),
        (DOCS_DIR / "G024_INK_CN.md", 30),
        (DOCS_DIR / "G024_SUMMARY_CN.md", 40),
    ]:
        assert fpath.exists(), f"{fpath} missing"
        lines = fpath.read_text().splitlines()
        assert len(lines) <= max_lines, f"{fpath} has {len(lines)} lines, max allowed is {max_lines}"


def test_exact_receipt_fee_replay_and_missing_l1_fee():
    arb = json.loads((BASE_DIR / "arbitrum/raw/receipts.json").read_text())[
        "0x466fade4b26fb66cece544b0338466537ef5a48284eb00e881f06b0041901584"
    ]
    ink = json.loads((BASE_DIR / "ink/raw/receipts.json").read_text())[
        "0xe44ef21e579ad6248314399187d078a78810906b5f5b1f52233d5282563dd222"
    ]
    a, i = fee_fields(arb), fee_fields(ink)
    assert (a["gas_used"], a["effective_gas_price_wei"]) == (184086, 24742368)
    assert a["execution_fee_wei"] == 4554723555648
    assert a["gas_used_for_l1_aux"] == 210
    assert a["l1_fee_wei"] is None and a["total_fee_wei"] is None
    assert (i["gas_used"], i["effective_gas_price_wei"], i["l1_fee_wei"]) == (354191, 670638, 860526431)
    assert i["execution_fee_wei"] == 237533943858
    assert i["total_fee_wei"] == 238394470289


def test_missing_fee_inputs_stay_unknown():
    assert fee_fields({"gasUsed": "0x10"})["execution_fee_wei"] is None
    assert fee_fields({"gasUsed": "0x10", "effectiveGasPrice": "0x2"})["total_fee_wei"] is None
    assert hexint(None) is None


def test_two_reported_samples_per_chain_match_replayed_receipts():
    expected = {
        "arbitrum": [
            ("0x466fade4b26fb66cece544b0338466537ef5a48284eb00e881f06b0041901584", 513612431, 32, 184086, 24742368, None),
            ("0x7dac26a0a26cbd00441651c3db3394c84cb558f03be290c43952062dbe40568a", 513615517, 2, 257695, 26742453, None),
        ],
        "unichain": [
            ("0x80287c8aa8b1288180e8506c19f38f85414c9c3ce892b23a1db6abf9c9b53736", 60916787, 5, 370531, 2250000, 3656524681),
            ("0x098159c3aef2aff01bdb0aeb95a9bb8b643cdd05b8ca6fea686f097745f1104f", 60914077, 5, 885088, 1500000, 5104325290),
        ],
        "ink": [
            ("0xe44ef21e579ad6248314399187d078a78810906b5f5b1f52233d5282563dd222", 58166307, 1, 354191, 670638, 860526431),
            ("0x211c547b95ae6935a64b23990307baf8df5990da5900dbc3d86d3d47623f8755", 58163667, 10, 345463, 2525084, 766884252),
        ],
    }
    for chain, rows in expected.items():
        cases = {x["tx_hash"]: x for x in json.loads((BASE_DIR / "luna-medium-result" / chain / "cases.json").read_text())}
        for tx, block, index, gas, price, l1_fee in rows:
            row = cases[tx]
            assert (row["block_number"], row["transaction_index"], row["gas_used"], row["effective_gas_price_wei"], row["l1_fee_wei"]) == (block, index, gas, price, l1_fee)
            assert row["classification"] == "UNKNOWN_ROUTE_AND_POOL_IDENTITY"


def test_replay_outputs_keep_route_unknown_and_conserve_candidates():
    out = BASE_DIR / "luna-medium-result"
    manifest = json.loads((out / "replay_manifest.json").read_text())
    for chain, expected in (("arbitrum", 300), ("unichain", 27), ("ink", 300)):
        summary = next(x for x in manifest["chains"] if x["chain"] == chain)
        cases = json.loads((out / chain / "cases.json").read_text())
        assert summary["selected_count"] == expected
        assert summary["candidate_set_matches_preserved_manifest"] is True
        assert summary["receipt_joined_count"] + summary["missing_receipt_count"] == expected
        assert all(x["classification"] == "UNKNOWN_ROUTE_AND_POOL_IDENTITY" for x in cases)
        assert summary["confirmed_closed_routes"] == 0
    assert manifest["rpc_calls_this_run"] == 0
    assert manifest["historical_rpc_attempt_count"] == "UNKNOWN"


def test_pipeline_reexecutes_real_raw_into_external_artifacts():
    out = BASE_DIR / "luna-medium-pipeline-test"
    summary = replay_chain(BASE_DIR, out, "unichain")
    assert summary["candidate_set_matches_preserved_manifest"] is True
    assert summary["selected_count"] == summary["receipt_joined_count"] == 27
    rows = json.loads((out / "unichain/cases.json").read_text())
    sample = next(x for x in rows if x["tx_hash"] == "0x80287c8aa8b1288180e8506c19f38f85414c9c3ce892b23a1db6abf9c9b53736")
    assert sample["execution_fee_wei"] == 833694750000
    assert sample["l1_fee_wei"] == 3656524681
    assert (out / "unichain/cases.csv").exists()
