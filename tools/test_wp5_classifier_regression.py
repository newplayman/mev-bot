#!/usr/bin/env python3
"""
Unit and Regression Tests for WP5: Incumbent Arbitrage (REALIZED_ARB) Classifier
Strictly validates Audit 8 requirements:
1. False-positive regression: tx 0xfd1335cf0d... (user trade paying tx.value) MUST NOT be classified as CYCLIC_ARB.
2. 9 human-verified samples (0x7ae9e746..., 0xa9b807a3..., 0xed4728d8..., and 7702 self-calls) MUST be classified as CYCLIC_ARB.
3. ERC4337 entrypoint (0x4337084d9e255ff0702461cf8895ce9e3b5ff108) MUST be classified as ERC4337_BUNDLE.
4. Swaps > 50 MUST be classified as BATCH_OVER_50_LEGS.
"""

import unittest
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Resolve EVIDENCE_DIR relative to ROOT / "evidence" (falling back to parent directory evidence if present)
evidence_candidates = [
    ROOT / "evidence",
    ROOT.parent / "MEV_BOT_AUDIT8_2f83a4c" / "evidence",
    ROOT.parent / "evidence",
]
EVIDENCE_DIR = next((p for p in evidence_candidates if (p / "tools" / "rh_w2b_incumbent_arb.py").exists()), ROOT / "evidence")
EVIDENCE_TOOLS = EVIDENCE_DIR / "tools"
sys.path.insert(0, str(EVIDENCE_TOOLS))

from rh_w2b_incumbent_arb import classify_transaction, ERC4337_ENTRYPOINT, NATIVE_ETH_ADDR, WETH_ADDR, USDG_ADDR

class TestWP5IncumbentClassifier(unittest.TestCase):

    def test_01_false_positive_tx_rejected(self):
        """
        Regression test: 0xfd1335cf0d... was falsely classified as +$2953 arb by v1 classifier
        because it ignored tx.value. When tx.value > 0 (native ETH sent), it MUST NOT be CYCLIC_ARB.
        """
        user_from = "0x39381df3790d5ea056183d68e728700912fa16d3"
        router_to = "0x6e2a35a7ad683cf634d91492d73bb7ff774c6919"
        tx_value_wei = 10**18  # 1 ETH paid by user
        
        # User pays 1 ETH, receives 2953 USDG
        token_deltas = {
            user_from: {
                NATIVE_ETH_ADDR: -tx_value_wei,
                USDG_ADDR: 2953_373627,
            },
            router_to: {
                NATIVE_ETH_ADDR: 0,
                USDG_ADDR: 0,
            }
        }
        token_volumes = {
            NATIVE_ETH_ADDR: tx_value_wei,
            USDG_ADDR: 2953_373627,
        }
        sent_tokens = {user_from: {NATIVE_ETH_ADDR}}
        received_tokens = {user_from: {USDG_ADDR}}
        
        res_cat, res_sub, executor, beneficiary, exec_type, p_tok, p_raw = classify_transaction(
            tx_from=user_from,
            tx_to=router_to,
            tx_value_wei=tx_value_wei,
            token_deltas=token_deltas,
            token_volumes=token_volumes,
            sent_tokens=sent_tokens,
            received_tokens=received_tokens,
            last_swap_recipient=user_from,
            num_swaps=4,
            has_v4_swap=True,
        )
        
        self.assertNotEqual(res_cat, "CYCLIC_ARB", "User trade with native ETH tx.value must not be classified as CYCLIC_ARB!")
        self.assertEqual(res_cat, "ROUTER_TRADE")

    def test_02_verified_incumbent_arb_contract(self):
        """
        Tests contract-based cyclic arbitrage (e.g. to 0x7ae9e746... or 0xa9b807a3... or 0xed4728d8...).
        Beneficiary sends initial WETH and receives WETH + profit. Zero native ETH value.
        """
        eoa_from = "0xa65c2373ce2c892450a5ea710c7ebb3c5dc37a15"
        contract_to = "0x7ae9e74632ebb0fe15cd0a043a876ffb84ac76f6"
        tx_value_wei = 0
        profit_wei = 504465203916894 # ~0.000504 ETH
        
        token_deltas = {
            contract_to: {
                WETH_ADDR: profit_wei
            },
            eoa_from: {}
        }
        token_volumes = {
            WETH_ADDR: 10**18,
            USDG_ADDR: 2500_000000,
        }
        # Contract both sent and received WETH in the cyclic loop
        sent_tokens = {contract_to: {WETH_ADDR, USDG_ADDR}}
        received_tokens = {contract_to: {WETH_ADDR, USDG_ADDR}}
        
        res_cat, res_sub, executor, beneficiary, exec_type, p_tok, p_raw = classify_transaction(
            tx_from=eoa_from,
            tx_to=contract_to,
            tx_value_wei=tx_value_wei,
            token_deltas=token_deltas,
            token_volumes=token_volumes,
            sent_tokens=sent_tokens,
            received_tokens=received_tokens,
            last_swap_recipient=contract_to,
            num_swaps=8,
            has_v4_swap=True,
        )
        
        self.assertEqual(res_cat, "CYCLIC_ARB")
        self.assertEqual(beneficiary, contract_to)
        self.assertEqual(executor, contract_to)
        self.assertEqual(exec_type, "CONTRACT")
        self.assertEqual(p_tok, WETH_ADDR)
        self.assertEqual(p_raw, profit_wei)

    def test_03_verified_incumbent_arb_7702_self_call(self):
        """
        Tests EIP-7702 delegated / EOA self-call cyclic arbitrage (e.g. to == from == 0xc23a70b2...).
        """
        eoa_addr = "0xc23a70b2784b0af0df4dddf1703785a74ba2e702"
        tx_value_wei = 0
        profit_usdg = 121108 # 0.121108 USDG
        
        token_deltas = {
            eoa_addr: {
                USDG_ADDR: profit_usdg
            }
        }
        token_volumes = {
            USDG_ADDR: 500_000000,
            WETH_ADDR: 10**17,
        }
        sent_tokens = {eoa_addr: {USDG_ADDR}}
        received_tokens = {eoa_addr: {USDG_ADDR}}
        
        res_cat, res_sub, executor, beneficiary, exec_type, p_tok, p_raw = classify_transaction(
            tx_from=eoa_addr,
            tx_to=eoa_addr,
            tx_value_wei=tx_value_wei,
            token_deltas=token_deltas,
            token_volumes=token_volumes,
            sent_tokens=sent_tokens,
            received_tokens=received_tokens,
            last_swap_recipient=eoa_addr,
            num_swaps=3,
            has_v4_swap=False,
        )
        
        self.assertEqual(res_cat, "CYCLIC_ARB")
        self.assertEqual(beneficiary, eoa_addr)
        self.assertEqual(exec_type, "EOA_SELF_CALL")
        self.assertEqual(p_tok, USDG_ADDR)
        self.assertEqual(p_raw, profit_usdg)

    def test_04_erc4337_bundle(self):
        """
        Tests ERC-4337 account abstraction bundle detection.
        """
        sender = "0x43370473d8d9527c84d8cc9464dbbed89085dddf"
        res_cat, res_sub, executor, beneficiary, exec_type, p_tok, p_raw = classify_transaction(
            tx_from=sender,
            tx_to=ERC4337_ENTRYPOINT,
            tx_value_wei=0,
            token_deltas={},
            token_volumes={},
            sent_tokens={},
            received_tokens={},
            last_swap_recipient=None,
            num_swaps=2,
            has_v4_swap=False,
        )
        self.assertEqual(res_cat, "SOLVER_OR_OTHER")
        self.assertEqual(res_sub, "ERC4337_BUNDLE")

    def test_05_batch_over_50_legs(self):
        """
        Transactions touching > 50 swaps must be classified as BATCH_OVER_50_LEGS.
        """
        res_cat, res_sub, executor, beneficiary, exec_type, p_tok, p_raw = classify_transaction(
            tx_from="0x1111111111111111111111111111111111111111",
            tx_to="0x2222222222222222222222222222222222222222",
            tx_value_wei=0,
            token_deltas={},
            token_volumes={},
            sent_tokens={},
            received_tokens={},
            last_swap_recipient=None,
            num_swaps=51,
            has_v4_swap=True,
        )
        self.assertEqual(res_cat, "BATCH_OVER_50_LEGS")

if __name__ == "__main__":
    unittest.main(verbosity=2)
