#!/usr/bin/env python3
"""test_gen_g019_cex_dex.py: Production unit tests for repaired G019 CEX-DEX research engine.

Tests:
1. Production pool/token/fee validation fixture against extended_watchlist.json.
2. Token inversion & decimal mismatch handling (NVDA token1/base_is_token0=False; SPY token0/base_is_token0=True).
3. Trade size normalization preventing purported trillions USD hallucination.
4. Numeraire basis UNKNOWN (USDG vs USDT/USD diagnostic-only quote unit).
5. Time alignment boundary testing using actual function with zero future close leaks.
6. Dynamic G015 economic evaluation (data-insufficient LOW_COST_STANDBY, dynamic data, UNKNOWN friction).
7. Offline rerun default reusing parent-verified CEX files without network refetch.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("g019", ROOT / "tools/gen_g019_cex_dex.py")
g019 = importlib.util.module_from_spec(SPEC)
sys.modules["g019"] = g019
SPEC.loader.exec_module(g019)


class G019Repair1Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.watchlist_path = Path(
            "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/extended_watchlist.json"
        )
        cls.raw_cex_dir = Path(
            "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g019/raw_cex"
        )

    def test_production_pool_token_fee_audit(self):
        """Audit all 4 production pools against extended_watchlist.json metadata."""
        if not self.watchlist_path.exists():
            self.skipTest(f"Watchlist not found: {self.watchlist_path}")

        audit = g019.audit_pools_against_watchlist(self.watchlist_path)
        self.assertNotIn("error", audit)

        # Primary WETH/USDG (pool 0x52e6)
        p_weth = audit.get("0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca")
        self.assertIsNotNone(p_weth)
        self.assertEqual(p_weth["audit_verdict"], "VERIFIED_MATCH")
        self.assertEqual(p_weth["fee_raw"], 100)
        self.assertEqual(p_weth["fee_bps"], 1.0)
        self.assertEqual(p_weth["token0"], "0x0bd7d308f8e1639fab988df18a8011f41eacad73")  # WETH
        self.assertEqual(p_weth["token1"], "0x5fc5360d0400a0fd4f2af552add042d716f1d168")  # USDG

        # Secondary WETH/USDG (pool 0x7a35)
        p_weth_sec = audit.get("0x7a35168956f129c032ec035cc47383a605a71df0")
        self.assertIsNotNone(p_weth_sec)
        self.assertEqual(p_weth_sec["audit_verdict"], "VERIFIED_MATCH")
        self.assertEqual(p_weth_sec["fee_raw"], 60)
        self.assertEqual(p_weth_sec["fee_bps"], 0.6)
        self.assertEqual(p_weth_sec["token0"], "0x0bd7d308f8e1639fab988df18a8011f41eacad73")  # WETH
        self.assertEqual(p_weth_sec["token1"], "0x5fc5360d0400a0fd4f2af552add042d716f1d168")  # USDG

        # NVDA/USDG (pool 0xd4eb) - token0 is USDG, token1 is NVDA, fee 500 (5 bps)
        p_nvda = audit.get("0xd4eb21209c4d6093f80b5b84f5c45cc093ea14a3")
        self.assertIsNotNone(p_nvda)
        self.assertEqual(p_nvda["audit_verdict"], "VERIFIED_MATCH")
        self.assertEqual(p_nvda["fee_raw"], 500)
        self.assertEqual(p_nvda["fee_bps"], 5.0)
        self.assertEqual(p_nvda["token0"], "0x5fc5360d0400a0fd4f2af552add042d716f1d168")  # USDG
        self.assertEqual(p_nvda["token1"], "0xd0601ce157db5bdc3162bbac2a2c8af5320d9eec")  # NVDA

        # SPY/USDG (pool 0x3845) - token0 is SPY, token1 is USDG, fee 100 (1 bps)
        p_spy = audit.get("0x38453c115607463ac284820ce959831042f3df4e")
        self.assertIsNotNone(p_spy)
        self.assertEqual(p_spy["audit_verdict"], "VERIFIED_MATCH")
        self.assertEqual(p_spy["fee_raw"], 100)
        self.assertEqual(p_spy["fee_bps"], 1.0)
        self.assertEqual(p_spy["token0"], "0x117cc2133c37b721f49de2a7a74833232b3b4c0c")  # SPY
        self.assertEqual(p_spy["token1"], "0x5fc5360d0400a0fd4f2af552add042d716f1d168")  # USDG

    def test_nvda_token_inversion_and_trade_size_normalization(self):
        """Test NVDA inverted token layout (token0=USDG 6d, token1=NVDA 18d, base_is_token0=False).
        
        Ensures trade size is in actual USDG ($230), not 23 trillion USD!
        """
        # Swap 1 NVDA (1e18) into pool (a1 = +1e18), get 229.5 USDG out (a0 = -229.5e6)
        a0_int = -int(229.5 * 10**6)
        a1_int = 10**18
        a0_hex = f"{((1<<256) + a0_int):064x}"
        a1_hex = f"{a1_int:064x}"
        dummy_hex = "00" * 32
        data_hex = "0x" + a0_hex + a1_hex + dummy_hex + dummy_hex + dummy_hex

        decoded = g019.decode_v3_swap_data(
            data_hex,
            token0_dec=6,   # USDG
            token1_dec=18,  # NVDA
            base_is_token0=False,
        )
        self.assertIsNotNone(decoded)
        self.assertEqual(decoded["direction"], "SELL_BASE")
        self.assertAlmostEqual(decoded["base_amount"], 1.0, places=6)
        self.assertAlmostEqual(decoded["quote_amount"], 229.5, places=4)
        self.assertAlmostEqual(decoded["p_exec"], 229.5, places=4)

        # Assert no $23 trillion hallucination
        self.assertLess(decoded["quote_amount"], 10000.0)

    def test_spy_trade_normalization(self):
        """Test SPY direct layout (token0=SPY 18d, token1=USDG 6d, base_is_token0=True)."""
        # Swap 0.5 SPY (0.5e18) into pool (a0 = +0.5e18), get 390 USDG out (a1 = -390e6)
        a0_int = int(0.5 * 10**18)
        a1_int = -int(390 * 10**6)
        a0_hex = f"{a0_int:064x}"
        a1_hex = f"{((1<<256) + a1_int):064x}"
        dummy_hex = "00" * 32
        data_hex = "0x" + a0_hex + a1_hex + dummy_hex + dummy_hex + dummy_hex

        decoded = g019.decode_v3_swap_data(
            data_hex,
            token0_dec=18,  # SPY
            token1_dec=6,   # USDG
            base_is_token0=True,
        )
        self.assertIsNotNone(decoded)
        self.assertEqual(decoded["direction"], "SELL_BASE")
        self.assertAlmostEqual(decoded["base_amount"], 0.5, places=6)
        self.assertAlmostEqual(decoded["quote_amount"], 390.0, places=4)
        self.assertAlmostEqual(decoded["p_exec"], 780.0, places=4)

    def test_actual_time_alignment_boundary_no_future_leak(self):
        """Test actual align_time_to_candle_open function across boundary timestamps."""
        bars_map = {
            1791580080000: {"open_ms": 1791580080000, "open": 2484.0, "close": 2488.0, "close_ms": 1791580140000},
            1791580140000: {"open_ms": 1791580140000, "open": 2488.0, "close": 2492.0, "close_ms": 1791580200000},
        }

        # Boundary 1: Exact minute start 21:08:00.000
        c1 = g019.align_time_to_candle_open(1791580080000, bars_map)
        self.assertIsNotNone(c1)
        self.assertEqual(c1["open_ms"], 1791580080000)
        self.assertEqual(c1["open"], 2484.0)

        # Boundary 2: Middle of minute 21:08:35.500
        c2 = g019.align_time_to_candle_open(1791580115500, bars_map)
        self.assertIsNotNone(c2)
        self.assertEqual(c2["open_ms"], 1791580080000)
        self.assertEqual(c2["open"], 2484.0)

        # Boundary 3: Last millisecond of minute 21:08:59.999
        c3 = g019.align_time_to_candle_open(1791580139999, bars_map)
        self.assertIsNotNone(c3)
        self.assertEqual(c3["open_ms"], 1791580080000)
        self.assertEqual(c3["open"], 2484.0)

        # Boundary 4: Next minute boundary 21:09:00.000
        c4 = g019.align_time_to_candle_open(1791580140000, bars_map)
        self.assertIsNotNone(c4)
        self.assertEqual(c4["open_ms"], 1791580140000)
        self.assertEqual(c4["open"], 2488.0)

    def test_g015_dynamic_policy_and_data_insufficient_standby(self):
        """Test that G015 evaluation derives dynamically from data and marks data-insufficient LOW_COST_STANDBY."""
        mock_analysis = {
            "pools_summary": {
                "WETH/USDG": {
                    "total_qualified_swaps": 1766,
                    "execution_deviation_bps_vs_binance": {"p50": -8.68},
                },
                "WETH/USDG_secondary": {
                    "total_qualified_swaps": 69,
                    "execution_deviation_bps_vs_binance": {"p50": -8.92},
                },
                "NVDA/USDG": {
                    "total_qualified_swaps": 82,
                },
                "SPY/USDG": {
                    "total_qualified_swaps": 28,
                },
            }
        }
        g015_eval = g019.evaluate_g015_tiers(mock_analysis, capital_usd=250.0)
        evals = g015_eval["evaluations"]

        # All pairs must be LOW_COST_STANDBY, none arbitrarily ABANDON
        self.assertEqual(evals["WETH/USDG"]["decision"], "低成本待命")
        self.assertEqual(evals["WETH/USDG"]["observed_swaps_count"], 1766)
        self.assertEqual(evals["WETH/USDG"]["deviation_p50_bps"], -8.68)

        self.assertEqual(evals["NVDA/USDG"]["decision"], "低成本待命")
        self.assertEqual(evals["NVDA/USDG"]["tier"], "LOW_COST_STANDBY")
        self.assertIn("DATA-INSUFFICIENT", evals["NVDA/USDG"]["reason"])

        self.assertEqual(evals["SPY/USDG"]["decision"], "低成本待命")
        self.assertEqual(evals["SPY/USDG"]["tier"], "LOW_COST_STANDBY")

        self.assertEqual(evals["MEME_LONGTAIL"]["decision"], "低成本待命")
        self.assertEqual(evals["MEME_LONGTAIL"]["tier"], "LOW_COST_STANDBY")

        # Missing metrics must be explicitly UNKNOWN
        self.assertIn("UNKNOWN", evals["WETH/USDG"]["gas_cost"])
        self.assertIn("UNKNOWN", evals["WETH/USDG"]["bridge_withdrawal_cost"])
        self.assertIn("UNKNOWN", evals["WETH/USDG"]["daily_net_extrapolation"])

    def test_offline_rerun_default_no_network_refetch(self):
        """Test that collect_cex_historical_data reuses offline files without network calls."""
        if not self.raw_cex_dir.exists():
            self.skipTest(f"Raw CEX dir not found: {self.raw_cex_dir}")

        res = g019.collect_cex_historical_data(self.raw_cex_dir, refetch=False)
        self.assertIn("Binance_ETHUSDT", res)
        self.assertIn("Binance_ETHUSDC", res)
        self.assertIn("Coinbase_ETH-USD", res)
        self.assertIn("OKX_ETH-USDT", res)

        for k, v in res.items():
            self.assertTrue(v["meta"]["reused_offline"])
            self.assertEqual(v["meta"]["http_status"], 200)
            self.assertGreater(len(v["bars"]), 0)


if __name__ == "__main__":
    unittest.main()
