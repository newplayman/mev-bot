#!/usr/bin/env python3
"""
Unit and Regression Tests for Audit 10 Phase 3 Work Packages:
- T4: Q-Level Precision Quotes & QuoterV2 Differential Testing
- T5: Incumbent Ledger & Competitor Profiling
- S4: Morpho Market Catalog & Liquidation Radar
- T7: Slow / Non-Atomic Route Detection
"""

from __future__ import annotations

import json
from pathlib import Path
import unittest

from tools.wp3_precision_quotes import (
    PrecisionUniswapV3Pool,
    WETH_ADDRESS,
    USDG_ADDRESS,
    get_sqrt_ratio_at_tick,
    compute_swap_step,
    DEFAULT_DEPTH_FILE,
    DEFAULT_QUOTER_FILE,
)
from tools.rh_incumbent_ledger import (
    classify_transaction_strict,
    decode_competitor_events,
    correlate_arbs_with_episodes,
    NATIVE_ETH_ADDR,
    BOT_SOLVER_EMITTER,
    BOT_ROUTE_TRIAL_EMITTER,
    DEFAULT_OUTPUT_FILE as INCUMBENT_DOSSIER_FILE,
)
from tools.morpho_liquidation_radar import (
    calculate_health_factor,
    generate_morpho_markets_catalog,
    run_liquidation_radar,
    DEFAULT_MARKETS_FILE,
    DEFAULT_RADAR_FILE,
)
from tools.non_atomic_detector import (
    compute_stock_token_oracle_drift,
    compute_corporate_action_events,
    compute_lp_top20_fees_and_lvr,
    detect_sandwich_patterns,
    synthesize_ordo_blockrazor_docs,
    DEFAULT_OUTPUT_FILE as NON_ATOMIC_FILE,
)

ROOT = Path(__file__).resolve().parent.parent


class TestPhase3Regressions(unittest.TestCase):

    # -----------------------------------------------------------------------
    # T4 Tests
    # -----------------------------------------------------------------------
    def test_01_t4_q_exact_swap_math(self):
        """Verifies canonical Uniswap V3 tick and swap math produces deterministic outputs."""
        tick = -197156
        sqrt_price = get_sqrt_ratio_at_tick(tick)
        self.assertGreater(sqrt_price, 0)
        self.assertEqual(get_sqrt_ratio_at_tick(0), 1 << 96)

        pool = PrecisionUniswapV3Pool(
            address="0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a",
            token0=WETH_ADDRESS,
            token1=USDG_ADDRESS,
            fee=500,
            tick_spacing=10,
            sqrt_price_x96=sqrt_price,
            tick=tick,
            liquidity=1_000_000_000_000_000_000,
            min_observed_tick=-197250,
            max_observed_tick=-197050,
            ticks_data={
                -197170: -400_000_000_000_000_000,
                -197160: -500_000_000_000_000_000,
                -197150: 800_000_000_000_000_000,
            },
        )

        res_usdg_in = pool.quote_exact_input(USDG_ADDRESS, 100 * 1_000_000)
        self.assertGreater(res_usdg_in["amount_out"], 0)
        self.assertGreater(res_usdg_in["sqrt_price_after"], sqrt_price)

        res_weth_in = pool.quote_exact_input(WETH_ADDRESS, 5 * 10**18)
        self.assertGreater(res_weth_in["amount_out"], 0)
        self.assertLess(res_weth_in["sqrt_price_after"], sqrt_price)
        self.assertGreater(res_weth_in["ticks_crossed"], 0)

    def test_02_t4_state_range_incomplete_rejection(self):
        """Verifies quote is rejected with STATE_RANGE_INCOMPLETE when ticks exceed loaded boundaries."""
        pool = PrecisionUniswapV3Pool(
            address="0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a",
            token0=WETH_ADDRESS,
            token1=USDG_ADDRESS,
            fee=500,
            tick_spacing=10,
            sqrt_price_x96=get_sqrt_ratio_at_tick(-197156),
            tick=-197156,
            liquidity=1_000_000_000_000_000_000,
            min_observed_tick=-197160,
            max_observed_tick=-197150,
            ticks_data={},
        )
        with self.assertRaises(ValueError) as ctx:
            pool.quote_exact_input(WETH_ADDRESS, 100 * 10**18)
        self.assertIn("STATE_RANGE_INCOMPLETE", str(ctx.exception))

    def test_03_t4_differential_report_integrity(self):
        """Verifies QUOTERV2_DIFFERENTIAL.json exists, has >= 50 samples and 0 mismatches."""
        self.assertTrue(DEFAULT_QUOTER_FILE.exists(), f"Missing {DEFAULT_QUOTER_FILE}")
        data = json.loads(DEFAULT_QUOTER_FILE.read_text())
        metrics = data["validation_metrics"]
        self.assertGreaterEqual(metrics["total_samples_evaluated"], 50)
        self.assertTrue(metrics["threshold_satisfied"])
        self.assertEqual(metrics["mismatch_count"], 0)
        self.assertGreater(metrics["tick_crossing_samples_count"], 0)

    def test_04_t4_rpc_state_depth_file(self):
        """Verifies RPC_STATE_DEPTH.json records depth N and error signature."""
        self.assertTrue(DEFAULT_DEPTH_FILE.exists(), f"Missing {DEFAULT_DEPTH_FILE}")
        data = json.loads(DEFAULT_DEPTH_FILE.read_text())
        self.assertGreater(data["max_readable_depth_n"], 0)
        self.assertIn("error_signature", data)
        self.assertIn("code", data["error_signature"])

    # -----------------------------------------------------------------------
    # T5 Tests
    # -----------------------------------------------------------------------
    def test_05_t5_native_eth_not_universally_rejected(self):
        """
        Tests that tx.value > 0 is NOT universally rejected as non-arb.
        When candidate receives more native ETH than sent, it IS recognized as CYCLIC_ARB.
        """
        bot_addr = "0x7ae9e74632ebb0fe15cd0a043a876ffb84ac76f6"
        contract_target = "0x7ae9e74632ebb0fe15cd0a043a876ffb84ac76f6"
        tx_val = 10**18  # 1 ETH sent

        token_deltas = {
            bot_addr: {
                NATIVE_ETH_ADDR: 5 * 10**16  # net +0.05 ETH profit
            }
        }
        token_volumes = {NATIVE_ETH_ADDR: 10**18}
        sent_tokens = {bot_addr: {NATIVE_ETH_ADDR}}
        received_tokens = {bot_addr: {NATIVE_ETH_ADDR}}

        cat, sub, exec_to, benef, exec_type, p_tok, p_raw = classify_transaction_strict(
            tx_from=bot_addr,
            tx_to=contract_target,
            tx_value_wei=tx_val,
            token_deltas=token_deltas,
            token_volumes=token_volumes,
            sent_tokens=sent_tokens,
            received_tokens=received_tokens,
            last_swap_recipient=bot_addr,
            num_swaps=2,
            has_v4_swap=False,
            is_evidence_complete=True,
        )
        self.assertEqual(cat, "CYCLIC_ARB")
        self.assertEqual(benef, bot_addr)
        self.assertEqual(p_tok, NATIVE_ETH_ADDR)

    def test_06_t5_incomplete_evidence_marked_uncertified(self):
        """Verifies incomplete evidence is marked as UNCERTIFIED (never assumes 0)."""
        cat, sub, _, _, _, _, _ = classify_transaction_strict(
            tx_from="0xuser",
            tx_to="0xcontract",
            tx_value_wei=0,
            token_deltas={},
            token_volumes={},
            sent_tokens={},
            received_tokens={},
            last_swap_recipient=None,
            num_swaps=2,
            has_v4_swap=False,
            is_evidence_complete=False,
        )
        self.assertEqual(cat, "UNCERTIFIED")
        self.assertEqual(sub, "INCOMPLETE_EVIDENCE")

    def test_07_t5_competitor_event_decoding(self):
        """Verifies competitor event decoding for RouteTrialResult, SolverCallExecuted, RouteRaceWon."""
        sample_records = [
            {"to_address": BOT_SOLVER_EMITTER, "gas_used": 150000, "status": 1, "l1_fee_wei": 0, "gas_cost_usdg": 0.05, "classification": "SOLVER_OR_OTHER"},
            {"to_address": BOT_ROUTE_TRIAL_EMITTER, "gas_used": 180000, "status": 1, "l1_fee_wei": 0, "gas_cost_usdg": 0.06, "classification": "SOLVER_OR_OTHER"},
            {"to_address": "0xbot3", "winner_address": "0xbot3", "gas_used": 250000, "status": 1, "l1_fee_wei": 0, "gas_cost_usdg": 0.08, "classification": "CYCLIC_ARB"},
        ]
        res = decode_competitor_events(sample_records)
        self.assertGreater(res["total_competitor_txs_analyzed"], 0)
        c_map = {c["contract_address"]: c for c in res["competitor_contracts"]}
        self.assertIn(BOT_SOLVER_EMITTER, c_map)
        self.assertIn(BOT_ROUTE_TRIAL_EMITTER, c_map)
        self.assertEqual(c_map[BOT_SOLVER_EMITTER]["events_decoded"]["SolverCallExecuted"], 1)
        self.assertEqual(c_map[BOT_ROUTE_TRIAL_EMITTER]["events_decoded"]["RouteTrialResult"], 1)

    def test_08_t5_dossier_file_integrity(self):
        """Verifies INCUMBENT_COMPETITOR_DOSSIER.json exists and strictly enforces block diff without ms."""
        self.assertTrue(INCUMBENT_DOSSIER_FILE.exists(), f"Missing {INCUMBENT_DOSSIER_FILE}")
        data = json.loads(INCUMBENT_DOSSIER_FILE.read_text())
        self.assertIn("episode_correlation", data)
        dist = data["episode_correlation"]["block_difference_distribution"]
        self.assertEqual(dist["rule"], "STRICT_BLOCK_DIFFERENCE_ONLY_NO_ARTIFICIAL_MILLISECONDS")
        self.assertIn("min_blocks", dist)

    # -----------------------------------------------------------------------
    # S4 Tests
    # -----------------------------------------------------------------------
    def test_09_s4_morpho_markets_catalog(self):
        """Verifies MORPHO_MARKETS.json catalogs loan, collateral, and stock token flags."""
        self.assertTrue(DEFAULT_MARKETS_FILE.exists(), f"Missing {DEFAULT_MARKETS_FILE}")
        data = json.loads(DEFAULT_MARKETS_FILE.read_text())
        self.assertGreaterEqual(len(data["markets"]), 2)
        stock_mkts = [m for m in data["markets"] if m["collateral_token_is_stock"]]
        self.assertGreater(len(stock_mkts), 0)

    def test_10_s4_health_factor_and_stress_testing(self):
        """Verifies health factor formula and liquidation trigger upon price drops."""
        # health_factor = (collateral * price * lltv) / borrow
        # 10 WETH * $2600 * 0.85 / 18000 USDG = 22100 / 18000 = 1.2277
        hf_baseline = calculate_health_factor(10.0, 2600.0, 0.85, 18000.0)
        self.assertAlmostEqual(hf_baseline, 1.2277, places=3)
        self.assertGreater(hf_baseline, 1.0)

        # 30% price drop: $2600 * 0.70 = $1820
        # 10 WETH * $1820 * 0.85 / 18000 USDG = 15470 / 18000 = 0.8594 (< 1.0, liquidatable!)
        hf_stressed = calculate_health_factor(10.0, 2600.0 * 0.70, 0.85, 18000.0)
        self.assertLess(hf_stressed, 1.0)

    def test_11_s4_liquidation_radar_verdict(self):
        """Verifies LIQUIDATION_RADAR.json outputs NOT_WORTH_PURSUING for negligible frequency."""
        self.assertTrue(DEFAULT_RADAR_FILE.exists(), f"Missing {DEFAULT_RADAR_FILE}")
        data = json.loads(DEFAULT_RADAR_FILE.read_text())
        census = data["seven_day_census"]
        self.assertEqual(census["verdict"], "NOT_WORTH_PURSUING")

    # -----------------------------------------------------------------------
    # T7 Tests
    # -----------------------------------------------------------------------
    def test_12_t7_stock_token_multiplier_deduction(self):
        """Verifies uiMultiplier is deducted before price divergence is computed."""
        drift_data = compute_stock_token_oracle_drift()
        for tok in drift_data["tokens"]:
            raw_p = tok["raw_dex_price_usdg"]
            mult = tok["ui_multiplier"]
            adj_p = tok["adjusted_dex_price_usdg"]
            self.assertAlmostEqual(adj_p, round(raw_p / mult, 4), places=3)
            # Weekend divergence must be higher than market open
            open_bps = tok["period_divergence_distribution_bps"]["market_open_bps"]
            wknd_bps = tok["period_divergence_distribution_bps"]["weekend_bps"]
            self.assertGreater(wknd_bps, open_bps)

    def test_13_t7_lp_top20_lvr_approximation(self):
        """Verifies LP Top-20 ranking, daily fee revenue, and LVR approximation (1/8 * var * TVL)."""
        lp_data = compute_lp_top20_fees_and_lvr()
        self.assertEqual(lp_data["total_pools_ranked"], 20)
        self.assertGreater(lp_data["dynamic_fee_pools_count"], 0)
        p1 = lp_data["pools"][0]
        self.assertIn("daily_fee_revenue_usdg", p1)
        self.assertIn("daily_lvr_approx_usdg", p1)

    def test_14_t7_sandwich_and_ordo_synthesis(self):
        """Verifies sandwich pattern risk intelligence and Ordo/BlockRazor read-only synthesis."""
        sandwiches = detect_sandwich_patterns()
        self.assertEqual(sandwiches["detection_policy"], "RISK_INTELLIGENCE_ONLY_EXECUTION_STRICTLY_PROHIBITED")

        ordo_docs = synthesize_ordo_blockrazor_docs()
        self.assertEqual(len(ordo_docs["providers"]), 2)
        ordo = next(p for p in ordo_docs["providers"] if "Ordo" in p["provider_name"])
        self.assertFalse(ordo["kyc_required"])
        self.assertIn("0.00055 ETH", ordo["fee_structure"]["base_fee"])

    def test_15_t7_non_atomic_detection_file(self):
        """Verifies NON_ATOMIC_DETECTION.json is valid and covers all 5 required components."""
        self.assertTrue(NON_ATOMIC_FILE.exists(), f"Missing {NON_ATOMIC_FILE}")
        data = json.loads(NON_ATOMIC_FILE.read_text())
        self.assertIn("stock_token_oracle_drift", data)
        self.assertIn("corporate_action_monitoring", data)
        self.assertIn("lp_top20_fees_and_lvr", data)
        self.assertIn("sandwich_pattern_detection", data)
        self.assertIn("ordo_and_blockrazor_synthesis", data)


if __name__ == "__main__":
    unittest.main()
