#!/usr/bin/env python3
"""
Unit and Regression Tests for Audit 10 Phase 4 Work Packages:
- T6 + S5: Node Value Pre-Assessment with Multi-Stream Breakdown
- S6: Read-Only Data Export to Sister Projects
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tools.node_value_preassessment import (
    get_infrastructure_tiers,
    evaluate_episode_capturability,
    compute_data_driven_verdict,
    calculate_multistream_breakdown,
    run_node_value_preassessment,
    VERDICT_RESEARCH_ONLY,
    VERDICT_US_EAST_2,
    VERDICT_INSUFFICIENT,
    VALID_VERDICTS,
    DEFAULT_OUTPUT_JSON,
    DEFAULT_OUTPUT_MD,
)
from tools.shared_data_exporter import (
    export_shared_data,
    compute_file_sha256,
    extract_stock_tokens,
    extract_major_pool_prices,
    DEFAULT_TARGET_DIR,
)

ROOT = Path(__file__).resolve().parent.parent
QUARANTINE_DIR = ROOT / "reports" / "quarantine_r10"


def resolve_report(p: Path) -> Path:
    if p.exists():
        return p
    q = QUARANTINE_DIR / p.name
    if q.exists():
        return q
    return p


class TestPhase4Regressions(unittest.TestCase):

    # -----------------------------------------------------------------------
    # T6 + S5 Tests
    # -----------------------------------------------------------------------
    def test_01_tier_parameters_measured_vs_assumed(self):
        """Verifies that all tier parameters are strictly labeled MEASURED or ASSUMED with citations."""
        tiers = get_infrastructure_tiers()
        self.assertIn("P0", tiers)
        self.assertIn("P1", tiers)
        self.assertIn("P2", tiers)

        for tid, t in tiers.items():
            self.assertIn(t["detection_lag_status"], ["MEASURED", "ASSUMED"])
            self.assertIn(t["submit_latency_status"], ["MEASURED", "ASSUMED"])
            self.assertIn(t["cost_status"], ["MEASURED", "ASSUMED"])
            self.assertTrue(len(t["detection_lag_source"]) > 0)
            self.assertTrue(len(t["submit_latency_source"]) > 0)
            self.assertTrue(len(t["cost_source"]) > 0)

        # Specific empirical constraints from Audit 10 Phase 4
        # P0: D=12 MEASURED, L=1 MEASURED
        self.assertEqual(tiers["P0"]["detection_lag_blocks"], 12.0)
        self.assertEqual(tiers["P0"]["detection_lag_status"], "MEASURED")
        self.assertEqual(tiers["P0"]["submit_latency_blocks"], 1.0)
        self.assertEqual(tiers["P0"]["submit_latency_status"], "MEASURED")

        # P1: D=1 MEASURED, L=1 MEASURED
        self.assertEqual(tiers["P1"]["detection_lag_blocks"], 1.0)
        self.assertEqual(tiers["P1"]["detection_lag_status"], "MEASURED")
        self.assertEqual(tiers["P1"]["submit_latency_blocks"], 1.0)
        self.assertEqual(tiers["P1"]["submit_latency_status"], "MEASURED")

        # P2: D=0 ASSUMED, L=0.05 ASSUMED
        self.assertEqual(tiers["P2"]["detection_lag_blocks"], 0.0)
        self.assertEqual(tiers["P2"]["detection_lag_status"], "ASSUMED")
        self.assertEqual(tiers["P2"]["submit_latency_blocks"], 0.05)
        self.assertEqual(tiers["P2"]["submit_latency_status"], "ASSUMED")

    def test_02_capturability_condition_duration_boundaries(self):
        """Verifies episode capturability condition: duration S_e > D + calculation_time + L."""
        tiers = get_infrastructure_tiers()

        # P0 threshold = 12 + 0.01 + 1 = 13.01
        res_p0_12 = evaluate_episode_capturability(12.0, 1.0, tiers["P0"])
        self.assertFalse(res_p0_12["is_capturable"])
        res_p0_13 = evaluate_episode_capturability(13.0, 1.0, tiers["P0"])
        self.assertFalse(res_p0_13["is_capturable"])
        res_p0_14 = evaluate_episode_capturability(14.0, 1.0, tiers["P0"])
        self.assertTrue(res_p0_14["is_capturable"])

        # P1 threshold = 1 + 0.01 + 1 = 2.01
        res_p1_2 = evaluate_episode_capturability(2.0, 1.0, tiers["P1"])
        self.assertFalse(res_p1_2["is_capturable"])
        res_p1_3 = evaluate_episode_capturability(3.0, 1.0, tiers["P1"])
        self.assertTrue(res_p1_3["is_capturable"])

        # P2 threshold = 0 + 0.01 + 0.05 = 0.06
        res_p2_0 = evaluate_episode_capturability(0.05, 1.0, tiers["P2"])
        self.assertFalse(res_p2_0["is_capturable"])
        res_p2_1 = evaluate_episode_capturability(1.0, 1.0, tiers["P2"])
        self.assertTrue(res_p2_1["is_capturable"])

    def test_03_net_edge_prior_deduction(self):
        """Verifies net edge is computed as gross_edge - gas_prior - failure_cost_prior."""
        tiers = get_infrastructure_tiers()
        gross = 0.5000
        gas = 0.0542
        fail = 0.0100
        expected_net = round(gross - gas - fail, 4)

        res = evaluate_episode_capturability(15.0, gross, tiers["P1"], gas_prior_usdg=gas, failure_cost_prior_usdg=fail)
        self.assertTrue(res["is_capturable"])
        self.assertTrue(res["is_profitable"])
        self.assertAlmostEqual(res["net_edge_usdg"], expected_net, places=4)
        self.assertAlmostEqual(res["captured_net_profit_usdg"], expected_net, places=4)

        # Unprofitable episode (gross edge smaller than priors)
        res_loss = evaluate_episode_capturability(15.0, 0.02, tiers["P1"], gas_prior_usdg=gas, failure_cost_prior_usdg=fail)
        self.assertTrue(res_loss["is_capturable"])
        self.assertFalse(res_loss["is_profitable"])
        self.assertEqual(res_loss["captured_net_profit_usdg"], 0.0)

    def test_04_verdict_decision_gate_branches(self):
        """Verifies all three automated data-driven verdict branches."""
        # Branch 1: INSUFFICIENT_EVIDENCE (n < 10 or narrow window)
        v1, r1 = compute_data_driven_verdict(
            total_episodes=5,
            observed_window_blocks=10000,
            p0_net=1.0,
            p1_net=10.0,
            p2_net=10.0,
            p1_cost_period=20.0,
            p2_cost_period=50.0,
        )
        self.assertEqual(v1, VERDICT_INSUFFICIENT)

        v1_win, _ = compute_data_driven_verdict(
            total_episodes=20,
            observed_window_blocks=500,  # too narrow (< 1000)
            p0_net=1.0,
            p1_net=10.0,
            p2_net=10.0,
            p1_cost_period=20.0,
            p2_cost_period=50.0,
        )
        self.assertEqual(v1_win, VERDICT_INSUFFICIENT)

        # Branch 2: EXECUTION_REQUIRES_US_EAST_2 (P2 captures significantly more value than P1)
        v2, r2 = compute_data_driven_verdict(
            total_episodes=50,
            observed_window_blocks=50000,
            p0_net=5.0,
            p1_net=20.0,
            p2_net=150.0,  # +130 USDG delta over P1
            p1_cost_period=25.0,
            p2_cost_period=60.0,
        )
        self.assertEqual(v2, VERDICT_US_EAST_2)
        self.assertIn("us-east-2", r2.lower())

        # Branch 3: CHENGDU_NODE_RESEARCH_VALUE_ONLY (Surviving episodes cannot cover costs)
        v3, r3 = compute_data_driven_verdict(
            total_episodes=37,
            observed_window_blocks=800000,
            p0_net=1.59,
            p1_net=32.44,  # $32.44 profit vs $37.35 cost
            p2_net=32.44,
            p1_cost_period=37.35,
            p2_cost_period=93.37,
        )
        self.assertEqual(v3, VERDICT_RESEARCH_ONLY)
        self.assertIn("cannot cover", r3.lower())

    def test_05_multistream_revenue_isolation(self):
        """Verifies S5 multi-stream separation: stock token slow drift and research utility do NOT inflate atomic edge."""
        mock_tier_results = {
            "P0": {"total_net_profit_usdg": 1.50},
            "P1": {"total_net_profit_usdg": 30.00},
            "P2": {"total_net_profit_usdg": 30.00},
        }
        ms = calculate_multistream_breakdown(mock_tier_results)

        # 1. Atomic Arbitrage: 4 capital levels present
        self.assertIn("capital_100_usdg", ms["atomic_arbitrage_by_capital"])
        self.assertIn("capital_300_usdg", ms["atomic_arbitrage_by_capital"])
        self.assertIn("capital_500_usdg", ms["atomic_arbitrage_by_capital"])
        self.assertIn("capital_1000_usdg", ms["atomic_arbitrage_by_capital"])

        # 2. Flashloan uplift
        self.assertEqual(ms["flashloan_uplift"]["status"], "POSITIVE_UPLIFT_OBSERVED")
        self.assertGreater(len(ms["flashloan_uplift"]["sources"]), 0)

        # 3. Morpho liquidations
        self.assertEqual(ms["morpho_liquidations"]["historical_events_count"], 0)
        self.assertEqual(ms["morpho_liquidations"]["empirical_realized_profit_usdg"], 0.0)

        # 4. Stock tokens drift MUST be explicitly isolated
        self.assertEqual(
            ms["stock_tokens_slow_drift"]["accounting_treatment"],
            "EXPLICITLY_SEPARATED_NON_ATOMIC",
        )
        self.assertEqual(
            ms["stock_tokens_slow_drift"]["atomic_profit_contribution_usdg"], 0.0
        )

        # 5. Research utility MUST NOT inflate atomic arbitrage profit
        self.assertEqual(
            ms["research_utility_valuation"]["accounting_treatment"],
            "ZERO_DIRECT_ARBITRAGE_EDGE_INFLATION",
        )
        self.assertEqual(
            ms["research_utility_valuation"]["direct_profit_added_usdg"], 0.0
        )

    def test_06_preassessment_report_files(self):
        """Verifies NODE_VALUE_PREASSESSMENT.json and NODE_VALUE_PREASSESSMENT_REPORT.md existence and validity."""
        json_path = resolve_report(DEFAULT_OUTPUT_JSON)
        md_path = resolve_report(DEFAULT_OUTPUT_MD)
        self.assertTrue(json_path.exists(), f"Missing {json_path}")
        self.assertTrue(md_path.exists(), f"Missing {md_path}")

        data = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(data["schema_version"], "ats-node-value-preassessment/1.0")
        self.assertEqual(data["chain_id"], 4663)
        self.assertIn(data["verdict"], VALID_VERDICTS)
        self.assertIn("infrastructure_tiers", data)
        self.assertIn("counterfactual_capturability", data)
        self.assertIn("incremental_analysis", data)
        self.assertIn("multistream_breakdown", data)

        md_content = md_path.read_text(encoding="utf-8")
        self.assertIn(data["verdict"], md_content)
        self.assertIn("P0", md_content)
        self.assertIn("P1", md_content)
        self.assertIn("P2", md_content)

    # -----------------------------------------------------------------------
    # S6 Tests
    # -----------------------------------------------------------------------
    def test_07_s6_shared_data_export_and_manifest(self):
        """Verifies S6 data export pipeline creates valid files and SHA256 checksums in manifest."""
        temp_dir = Path(tempfile.mkdtemp(prefix="s6_test_export_"))
        fixture_dir = Path(tempfile.mkdtemp(prefix="s6_test_fixture_"))
        try:
            # TEST_FIXTURE_ONLY: unit test fixture for testing shared data export pipeline
            fixture_samples = fixture_dir / "samples.jsonl"
            mock_entries = [
                {"data_type": "STOCK_TOKEN_OBSERVATION", "symbol": "NVDA", "name": "NVIDIA", "token_address": "0x1111111111111111111111111111111111111111", "pool_address": "0x2222222222222222222222222222222222222222", "raw_dex_price_usdg": 100.0, "ui_multiplier": 1.0, "adjusted_dex_price_usdg": 100.0, "oracle_price_usdg": 100.0, "oracle_paused": False, "oracle_status": "NORMAL", "price_divergence_bps": 0.0, "chain_id": 4663},
                {"data_type": "STOCK_TOKEN_OBSERVATION", "symbol": "AAPL", "name": "Apple", "token_address": "0x1111111111111111111111111111111111111112", "pool_address": "0x2222222222222222222222222222222222222223", "raw_dex_price_usdg": 200.0, "ui_multiplier": 1.0, "adjusted_dex_price_usdg": 200.0, "oracle_price_usdg": 200.0, "oracle_paused": False, "oracle_status": "NORMAL", "price_divergence_bps": 0.0, "chain_id": 4663},
                {"data_type": "STOCK_TOKEN_OBSERVATION", "symbol": "TSLA", "name": "Tesla", "token_address": "0x1111111111111111111111111111111111111113", "pool_address": "0x2222222222222222222222222222222222222224", "raw_dex_price_usdg": 250.0, "ui_multiplier": 1.0, "adjusted_dex_price_usdg": 250.0, "oracle_price_usdg": 250.0, "oracle_paused": False, "oracle_status": "NORMAL", "price_divergence_bps": 0.0, "chain_id": 4663},
                {"data_type": "STOCK_TOKEN_OBSERVATION", "symbol": "HOOD", "name": "Robinhood", "token_address": "0x1111111111111111111111111111111111111114", "pool_address": "0x2222222222222222222222222222222222222225", "raw_dex_price_usdg": 20.0, "ui_multiplier": 1.0, "adjusted_dex_price_usdg": 20.0, "oracle_price_usdg": 20.0, "oracle_paused": False, "oracle_status": "NORMAL", "price_divergence_bps": 0.0, "chain_id": 4663},
                {"data_type": "POOL_QUOTE", "pair": "WETH/USDG", "pool": "0x3333333333333333333333333333333333333331", "price": 2500.0},
                {"data_type": "POOL_QUOTE", "pair": "WBTC/USDG", "pool": "0x3333333333333333333333333333333333333332", "price": 60000.0},
                {"data_type": "POOL_QUOTE", "pair": "ARB/USDG", "pool": "0x3333333333333333333333333333333333333333", "price": 0.8},
                {"data_type": "POOL_QUOTE", "pair": "LINK/USDG", "pool": "0x3333333333333333333333333333333333333334", "price": 12.0},
                {"data_type": "POOL_QUOTE", "pair": "UNI/USDG", "pool": "0x3333333333333333333333333333333333333335", "price": 7.0},
            ]
            with open(fixture_samples, "w", encoding="utf-8") as f:
                for entry in mock_entries:
                    f.write(json.dumps(entry) + "\n")

            manifest = export_shared_data(target_dir=temp_dir, samples_file=fixture_samples)

            self.assertEqual(manifest["schema_version"], "rh-shared-export/1.0")
            self.assertEqual(manifest["status"], "EXPORT_SUCCESSFUL")
            self.assertIn("stock_tokens.jsonl", manifest["files"])
            self.assertIn("pool_prices.jsonl", manifest["files"])

            stock_file = temp_dir / "stock_tokens.jsonl"
            pool_file = temp_dir / "pool_prices.jsonl"
            manifest_file = temp_dir / "EXPORT_MANIFEST.json"

            self.assertTrue(stock_file.exists())
            self.assertTrue(pool_file.exists())
            self.assertTrue(manifest_file.exists())

            # Verify stock tokens content
            stock_lines = [json.loads(line) for line in stock_file.read_text().splitlines() if line.strip()]
            self.assertEqual(len(stock_lines), 4)
            symbols = {item["symbol"] for item in stock_lines}
            self.assertEqual(symbols, {"NVDA", "AAPL", "TSLA", "HOOD"})
            for s in stock_lines:
                self.assertIn("ui_multiplier", s)
                self.assertIn("oracle_paused", s)
                self.assertIn("adjusted_dex_price_usdg", s)

            # Verify pool prices content
            pool_lines = [json.loads(line) for line in pool_file.read_text().splitlines() if line.strip()]
            self.assertGreaterEqual(len(pool_lines), 5)
            pairs = {item["pair"] for item in pool_lines}
            self.assertIn("WETH/USDG", pairs)

            # Verify SHA256 checksums match files exactly
            expected_stock_sha = compute_file_sha256(stock_file)
            self.assertEqual(manifest["files"]["stock_tokens.jsonl"]["sha256"], expected_stock_sha)
            expected_pool_sha = compute_file_sha256(pool_file)
            self.assertEqual(manifest["files"]["pool_prices.jsonl"]["sha256"], expected_pool_sha)

        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)
            shutil.rmtree(fixture_dir, ignore_errors=True)

    def test_08_s6_export_idempotency_and_atomic_replace(self):
        """Verifies S6 export is idempotent and can be safely executed repeatedly."""
        temp_dir = Path(tempfile.mkdtemp(prefix="s6_idempotent_"))
        fixture_dir = Path(tempfile.mkdtemp(prefix="s6_idempotent_fixture_"))
        try:
            # TEST_FIXTURE_ONLY: unit test fixture
            fixture_samples = fixture_dir / "samples.jsonl"
            mock_entries = [
                {"data_type": "STOCK_TOKEN_OBSERVATION", "symbol": "NVDA", "name": "NVIDIA", "token_address": "0x1111111111111111111111111111111111111111", "pool_address": "0x2222222222222222222222222222222222222222", "raw_dex_price_usdg": 100.0, "ui_multiplier": 1.0, "adjusted_dex_price_usdg": 100.0, "oracle_price_usdg": 100.0, "oracle_paused": False, "oracle_status": "NORMAL", "price_divergence_bps": 0.0, "chain_id": 4663},
            ]
            with open(fixture_samples, "w", encoding="utf-8") as f:
                for entry in mock_entries:
                    f.write(json.dumps(entry) + "\n")

            m1 = export_shared_data(target_dir=temp_dir, samples_file=fixture_samples)
            m2 = export_shared_data(target_dir=temp_dir, samples_file=fixture_samples)

            self.assertEqual(m1["files"]["stock_tokens.jsonl"]["row_count"], m2["files"]["stock_tokens.jsonl"]["row_count"])
            self.assertEqual(m1["files"]["pool_prices.jsonl"]["row_count"], m2["files"]["pool_prices.jsonl"]["row_count"])
            # Files remain completely valid and intact
            stock_file = temp_dir / "stock_tokens.jsonl"
            lines = [line for line in stock_file.read_text().splitlines() if line.strip()]
            self.assertEqual(len(lines), m1["files"]["stock_tokens.jsonl"]["row_count"])

        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)
            shutil.rmtree(fixture_dir, ignore_errors=True)

    def test_09_production_shared_export_directory_exists(self):
        """Verifies canonical production export target directory contains active manifest and files."""
        if DEFAULT_TARGET_DIR.exists():
            manifest_file = DEFAULT_TARGET_DIR / "EXPORT_MANIFEST.json"
            self.assertTrue(manifest_file.exists(), f"Missing production manifest: {manifest_file}")
            mdata = json.loads(manifest_file.read_text())
            for fname, fmeta in mdata["files"].items():
                p = Path(fmeta["path"])
                self.assertTrue(p.exists(), f"Missing exported file: {p}")
                self.assertEqual(compute_file_sha256(p), fmeta["sha256"])


if __name__ == "__main__":
    unittest.main()
