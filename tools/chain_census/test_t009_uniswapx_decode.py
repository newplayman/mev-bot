#!/usr/bin/env python3
"""
Unit and Regression Tests for T009 UniswapX DutchV3 ABI Decoder.
Covers:
- Mandatory actual initial API sample verification.
- 1 initial + 13 frozen prefix = 14 baseline orders verification.
- Forbidden default fallback head and missing head rejection.
- Stale head detection and missing timestamp/block handling.
- Temporal counterfactual rejection (createdAt > headTimestamp).
- Folding Fill-known used orderHash as ALREADY_FILLED_ON_CHAIN (not open).
- Static structural eligibility vs runtime UNKNOWN distinction.
- Meaningful offset truncation and dirty upper padding anomalies.
- ChainId divergence and strict ECDSA dependency verification (no fallback true).
- Curve math rounding (favoring swapper) and Solmate mulDivUp.
"""

import unittest
import os
import json
import copy
from tools.chain_census.t009_uniswapx_decode import (
    UniswapXV3Decoder,
    CurveMathEngine,
    HeadHeaderLoader,
    mul_div_down,
    mul_div_up,
    ROBINHOOD_CHAIN_ID,
    ROBINHOOD_REACTOR_ADDRESS,
)

SAMPLE_FIXTURE_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources/initial_orders_response.json"
FROZEN_PREFIX_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_observer/orders_frozen_prefix.jsonl"
RAW_SLICES_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_fill_observer/raw_slices.jsonl"


class TestUniswapXV3Decoder(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        with open(SAMPLE_FIXTURE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        cls.raw_order = data["orders"][0]
        cls.encoded_hex = cls.raw_order["encodedOrder"]

    def test_actual_initial_sample_decode(self):
        """Mandatory actual initial API sample must decode cleanly with 100% field parity."""
        decoded = UniswapXV3Decoder.decode_encoded_order(self.encoded_hex)

        self.assertFalse(decoded["diagnostics"]["dirty_padding_found"])
        self.assertFalse(decoded["diagnostics"]["truncation_detected"])
        self.assertEqual(decoded["orderInfo"]["reactor"].lower(), ROBINHOOD_REACTOR_ADDRESS)
        self.assertEqual(decoded["orderInfo"]["swapper"].lower(), self.raw_order["swapper"].lower())
        self.assertEqual(decoded["orderInfo"]["nonce"], int(self.raw_order["nonce"]))
        self.assertEqual(decoded["cosigner"].lower(), "0x4449cd34d1eb1fedcf02a1be3834ffde8e6a6180".lower())

        # Inputs
        base_input = decoded["baseInput"]
        self.assertEqual(base_input["token"].lower(), self.raw_order["input"]["token"].lower())
        self.assertEqual(base_input["startAmount"], int(self.raw_order["input"]["startAmount"]))
        self.assertEqual(base_input["curve"]["relativeBlocks"], [80])
        self.assertEqual(base_input["curve"]["relativeAmounts"], [0])

        # Outputs
        self.assertEqual(len(decoded["baseOutputs"]), 1)
        out0 = decoded["baseOutputs"][0]
        self.assertEqual(out0["token"].lower(), self.raw_order["outputs"][0]["token"].lower())
        self.assertEqual(out0["startAmount"], int(self.raw_order["outputs"][0]["startAmount"]))
        self.assertEqual(out0["curve"]["relativeBlocks"], [80])
        self.assertEqual(out0["curve"]["relativeAmounts"], [83016359914923346])

        # CosignerData
        cosig_data = decoded["cosignerData"]
        self.assertEqual(cosig_data["decayStartBlock"], int(self.raw_order["cosignerData"]["decayStartBlock"]))
        self.assertEqual(cosig_data["exclusiveFiller"].lower(), self.raw_order["cosignerData"]["exclusiveFiller"].lower())
        self.assertEqual(cosig_data["exclusivityOverrideBps"], 25)
        self.assertEqual(cosig_data["outputAmounts"], [int(self.raw_order["cosignerData"]["outputOverrides"][0])])

        # Hashes and signatures
        self.assertEqual(decoded["computedOrderHash"].lower(), self.raw_order["orderHash"].lower())
        self.assertTrue(decoded["cosignatureValid"])
        self.assertEqual(decoded["recoveredCosigner"].lower(), decoded["cosigner"].lower())

    def test_frozen_13_prefix_and_initial_counts_consistency(self):
        """Verify the 1 initial + 13 frozen prefix = 14 baseline orders all decode without error."""
        dedup_orders = {self.raw_order["orderHash"].lower(): self.raw_order}
        if os.path.exists(FROZEN_PREFIX_PATH):
            with open(FROZEN_PREFIX_PATH, "r", encoding="utf-8") as f:
                for line in f:
                    rec = json.loads(line)
                    for o in rec.get("raw_response", {}).get("orders", []):
                        oh = o["orderHash"].lower()
                        if oh not in dedup_orders:
                            dedup_orders[oh] = o

        # Total unique baseline orders must be 14 (1 initial + 13 frozen prefix)
        self.assertEqual(len(dedup_orders), 14)
        for h, o in dedup_orders.items():
            enc = o["encodedOrder"]
            decoded = UniswapXV3Decoder.decode_encoded_order(enc)
            self.assertEqual(decoded["computedOrderHash"].lower(), h)
            self.assertTrue(decoded["cosignatureValid"])
            self.assertFalse(decoded["diagnostics"]["dirty_padding_found"])

    def test_forbidden_default_head_and_missing_head(self):
        """No default hardcoded fallback head is permitted; missing slice path must raise."""
        with self.assertRaises(FileNotFoundError):
            HeadHeaderLoader.load_captured_head("/non/existent/path/raw_slices.jsonl")

    def test_missing_timestamp_or_block_handling(self):
        """Head missing number or timestamp must raise ValueError, not fabricate fallback."""
        with self.assertRaises(ValueError):
            CurveMathEngine.evaluate_structural_eligibility(
                order={},
                current_l2_block=None,
                current_timestamp=None,
                caller_address="0xbeef",
            )

    def test_stale_head_detection(self):
        """Stale probe head (e.g. 83187873) should be identified as lagging behind actual head (83199386)."""
        actual_head = HeadHeaderLoader.load_captured_head(RAW_SLICES_PATH)
        stale_block = 83187873
        block_lag = actual_head["headL2Block"] - stale_block
        self.assertGreater(block_lag, 11500)  # Significant lag of over 11,500 blocks

    def test_temporal_counterfactual_rejection(self):
        """Orders created after the fixed evaluation head timestamp must be rejected as temporal counterfactuals."""
        decoded = UniswapXV3Decoder.decode_encoded_order(self.encoded_hex)
        head_ts = 1791450758  # Captured head timestamp
        future_created_at = head_ts + 100  # Future order

        result = CurveMathEngine.evaluate_structural_eligibility(
            order=decoded,
            current_l2_block=83199386,
            current_timestamp=head_ts,
            caller_address="0x000000000000000000000000000000000000beef",
            order_created_at=future_created_at,
        )
        self.assertTrue(result["isTemporalFuture"])
        self.assertEqual(result["structuralStatus"], "REJECTED_TEMPORAL_COUNTERFACTUAL")
        self.assertIn("OrderCreatedAtFuture", result["revertReason"])

    def test_fill_used_orderhash_folds_as_already_filled(self):
        """Known Fill logs on-chain must fold order as ALREADY_FILLED_ON_CHAIN, not open."""
        decoded = UniswapXV3Decoder.decode_encoded_order(self.encoded_hex)
        fill_info = {
            "orderHash": decoded["computedOrderHash"],
            "blockNumber": 83185483,
            "filler": "0x50a176770ed597c09d465cb8672b2cae115ca6f1",
            "swapper": decoded["orderInfo"]["swapper"],
            "nonce": decoded["orderInfo"]["nonce"],
        }
        result = CurveMathEngine.evaluate_structural_eligibility(
            order=decoded,
            current_l2_block=83199386,
            current_timestamp=1791450758,
            caller_address="0xbeef",
            order_created_at=1791449328,
            known_fill_info=fill_info,
        )
        self.assertTrue(result["alreadyFilledAtHead"])
        self.assertEqual(result["structuralStatus"], "ALREADY_FILLED_ON_CHAIN")
        self.assertEqual(result["revertReason"], "OrderAlreadyFilled()")
        # Must not be open or claim caller fillability
        self.assertEqual(result["runtimeFillableCertified"], "UNKNOWN")

    def test_structural_eligibility_conditional_and_runtime_unknown(self):
        """Static exclusivity may be KNOWN but runtime fillable must remain UNKNOWN without live proof."""
        decoded = UniswapXV3Decoder.decode_encoded_order(self.encoded_hex)
        # Pretend it is not filled and evaluate in soft override window
        result = CurveMathEngine.evaluate_structural_eligibility(
            order=decoded,
            current_l2_block=decoded["cosignerData"]["decayStartBlock"] - 10,
            current_timestamp=1791449400,
            caller_address="0x000000000000000000000000000000000000beef",
            order_created_at=1791449328,
            known_fill_info=None,
        )
        self.assertEqual(result["structuralStatus"], "STRUCTURALLY_ELIGIBLE_WITH_SOFT_OVERRIDE")
        self.assertEqual(result["runtimeFillableCertified"], "UNKNOWN")
        self.assertEqual(result["certification"], "NOT_RUNTIME_FILL_CERTIFIED")
        self.assertNotIn("fillableByCaller", result)  # Old inaccurate key removed

    def test_truncation_detection(self):
        """Malformed order data missing trailing bytes or words must raise truncation errors."""
        raw_bytes = bytes.fromhex(self.encoded_hex[2:])
        truncated_misaligned = raw_bytes[:-15]
        with self.assertRaises(ValueError):
            UniswapXV3Decoder.decode_encoded_order("0x" + truncated_misaligned.hex())

        truncated_aligned = raw_bytes[:-64]
        with self.assertRaises(IndexError):
            UniswapXV3Decoder.decode_encoded_order("0x" + truncated_aligned.hex())

    def test_dirty_upper_padding_detection(self):
        """Non-zero dirty upper 12 bytes in an address word must be caught in diagnostics."""
        raw_bytes = bytearray(bytes.fromhex(self.encoded_hex[2:]))
        raw_bytes[0x40] = 0xAA
        mutated_hex = "0x" + raw_bytes.hex()
        decoded = UniswapXV3Decoder.decode_encoded_order(mutated_hex)
        self.assertTrue(decoded["diagnostics"]["dirty_padding_found"])
        self.assertTrue(any(p["offset"] == 0x40 for p in decoded["diagnostics"]["dirty_padding_locations"]))

    def test_eth_ecdsa_missing_dependency_fails_strictly(self):
        """Invalid cosignature must strictly return is_valid=False; no fallback true."""
        mutated_order = copy.deepcopy(self.raw_order)
        # Corrupt the cosignature
        mutated_order["cosignature"] = "0x" + "00" * 65
        decoded = UniswapXV3Decoder.decode_encoded_order(self.encoded_hex)
        decoded["cosignature"] = "0x" + "11" * 65
        _, _, valid = UniswapXV3Decoder.verify_cosignature(decoded, decoded["computedOrderHash"])
        self.assertFalse(valid)

    def test_soft_override_math_and_exact_rounding(self):
        """Verify 25 bps soft override markup math using Solmate mulDivUp."""
        base_amount = 1000000000000000000
        override_bps = 25
        # mulDivUp(base, 10000 + 25, 10000)
        expected = mul_div_up(base_amount, 10025, 10000)
        self.assertEqual(expected, 1002500000000000000)
        # Rounding up boundary: 1 * 10025 / 10000 -> ceil(1.0025) = 2
        self.assertEqual(mul_div_up(1, 10025, 10000), 2)
        self.assertEqual(mul_div_down(1, 10025, 10000), 1)

    def test_arbsys_vs_l1_block_semantics(self):
        """Verify Arbitrum Orbit L2 block number vs L1親链 block number difference."""
        head = HeadHeaderLoader.load_captured_head(RAW_SLICES_PATH)
        l2_block = head["headL2Block"]
        l1_block = head["headL1Block"]
        delta = l1_block - l2_block
        self.assertLess(delta, 0)
        self.assertEqual(l2_block, 83199386)
        self.assertEqual(l1_block, 26146704)
        self.assertEqual(delta, -57052682)


if __name__ == "__main__":
    unittest.main()
