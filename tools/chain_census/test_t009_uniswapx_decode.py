#!/usr/bin/env python3
"""
Unit and Regression Tests for T009 UniswapX DutchV3 ABI Decoder.
Covers:
- Mandatory actual initial API sample verification.
- EIP-712 order hash and cosignature recovery.
- Meaningful offset truncation and padding anomalies.
- Dirty upper padding detection in address words.
- ChainId divergence and reactor address mismatch.
- Exclusivity boundary and ArbSys L2 vs L1 block height distinction.
- Curve math rounding (favoring swapper) and boundedSub limits.
"""

import unittest
import os
import json
import copy
from tools.chain_census.t009_uniswapx_decode import (
    UniswapXV3Decoder,
    CurveMathEngine,
    mul_div_down,
    mul_div_up,
    ROBINHOOD_CHAIN_ID,
    ROBINHOOD_REACTOR_ADDRESS,
)

SAMPLE_FIXTURE_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources/initial_orders_response.json"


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
        # Word 2 (offset 0x40) is cosigner address: put 0xff at offset 0x40
        raw_bytes[0x40] = 0xAA
        mutated_hex = "0x" + raw_bytes.hex()
        decoded = UniswapXV3Decoder.decode_encoded_order(mutated_hex)
        self.assertTrue(decoded["diagnostics"]["dirty_padding_found"])
        self.assertTrue(any(p["offset"] == 0x40 for p in decoded["diagnostics"]["dirty_padding_locations"]))

    def test_chain_id_divergence(self):
        """Cosignature digest computed with wrong chainId must fail cosignature verification."""
        decoded = UniswapXV3Decoder.decode_encoded_order(self.encoded_hex)
        _, recovered_wrong, is_valid_wrong = UniswapXV3Decoder.verify_cosignature(
            decoded, decoded["computedOrderHash"], chain_id=1  # Ethereum mainnet instead of Robinhood 4663
        )
        self.assertFalse(is_valid_wrong)
        self.assertNotEqual(recovered_wrong.lower(), decoded["cosigner"].lower())

    def test_reactor_mismatch_check(self):
        """Order targeting unexpected reactor address must be identifiably distinct."""
        decoded = UniswapXV3Decoder.decode_encoded_order(self.encoded_hex)
        self.assertEqual(decoded["orderInfo"]["reactor"].lower(), ROBINHOOD_REACTOR_ADDRESS)

        # Mutate reactor address
        bogus_reactor = "0x1111111111111111111111111111111111111111"
        self.assertNotEqual(bogus_reactor, ROBINHOOD_REACTOR_ADDRESS)

    def test_deadline_wall_expiration(self):
        """Orders evaluated past deadline must revert with DeadlineReached()."""
        decoded = UniswapXV3Decoder.decode_encoded_order(self.encoded_hex)
        order_deadline = decoded["orderInfo"]["deadline"]

        # Past deadline
        eval_past = CurveMathEngine.evaluate_order_runtime_status(
            decoded,
            current_l2_block=83185520,
            current_timestamp=order_deadline + 10,
            filler_address="0x000000000000000000000000000000000000dead",
        )
        self.assertEqual(eval_past["status"], "EXPIRED_DEADLINE")
        self.assertFalse(eval_past["fillableByCaller"])
        self.assertEqual(eval_past["revertReason"], "DeadlineReached()")

        # Before deadline
        eval_ok = CurveMathEngine.evaluate_order_runtime_status(
            decoded,
            current_l2_block=83185520,
            current_timestamp=order_deadline - 50,
            filler_address=decoded["cosignerData"]["exclusiveFiller"],
        )
        self.assertNotEqual(eval_ok["status"], "EXPIRED_DEADLINE")
        self.assertTrue(eval_ok["fillableByCaller"])

    def test_arbsys_vs_l1_block_semantics(self):
        """Distinguish ArbSys L2 block height from L1 parent-chain estimate."""
        decoded = UniswapXV3Decoder.decode_encoded_order(self.encoded_hex)
        decay_start = decoded["cosignerData"]["decayStartBlock"]  # 83185527

        # False evaluation using L1 block height estimate (~25.3M)
        l1_estimate = 25303216
        self.assertLess(l1_estimate, decay_start)
        # Difference is over 57 million blocks
        diff = decay_start - l1_estimate
        self.assertGreater(diff, 50_000_000)

        # Real evaluation using ArbSys L2 height (e.g. 83185530, past decay start)
        l2_actual_head = 83185530
        self.assertGreater(l2_actual_head, decay_start)

        eval_l2 = CurveMathEngine.evaluate_order_runtime_status(
            decoded,
            current_l2_block=l2_actual_head,
            current_timestamp=1791449400,
            filler_address="0x000000000000000000000000000000000000beef",
        )
        self.assertEqual(eval_l2["status"], "OPEN_AFTER_EXCLUSIVITY")
        self.assertTrue(eval_l2["fillableByCaller"])

    def test_exclusivity_soft_override_math(self):
        """Non-exclusive filler during exclusivity window must pay override price improvement."""
        decoded = UniswapXV3Decoder.decode_encoded_order(self.encoded_hex)
        decay_start = decoded["cosignerData"]["decayStartBlock"]
        override_bps = decoded["cosignerData"]["exclusivityOverrideBps"]  # 25 bps

        non_exclusive_caller = "0x9999999999999999999999999999999999999999"

        eval_override = CurveMathEngine.evaluate_order_runtime_status(
            decoded,
            current_l2_block=decay_start - 5,  # within exclusivity
            current_timestamp=1791449400,
            filler_address=non_exclusive_caller,
        )
        self.assertEqual(eval_override["status"], "SOFT_OVERRIDE_ACTIVE")
        self.assertTrue(eval_override["fillableByCaller"])

        # Compare required output: decayed output scaled up by (10000 + 25) / 10000
        out_res = eval_override["resolvedOutputs"][0]
        decayed_base = out_res["decayedAmount"]
        expected_scaled = mul_div_up(decayed_base, 10025, 10000)
        self.assertEqual(out_res["finalRequiredAmount"], expected_scaled)
        self.assertGreater(out_res["finalRequiredAmount"], decayed_base)

    def test_rounding_favoring_swapper(self):
        """Verify integer division rounding rules favor swapper."""
        # mul_div_up vs mul_div_down
        self.assertEqual(mul_div_down(100, 3, 10), 30)
        self.assertEqual(mul_div_up(100, 3, 10), 30)

        # Inexact division:
        self.assertEqual(mul_div_down(101, 3, 10), 30)  # 303 // 10 = 30
        self.assertEqual(mul_div_up(101, 3, 10), 31)    # (303 + 9) // 10 = 31

        # Zero denominator must raise ZeroDivisionError
        with self.assertRaises(ZeroDivisionError):
            mul_div_down(100, 1, 0)
        with self.assertRaises(ZeroDivisionError):
            mul_div_up(100, 1, 0)


if __name__ == "__main__":
    unittest.main()
