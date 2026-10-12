from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from refresh_prices import (
    CHAINLINK_ROUND_DATA_SELECTOR,
    RefreshPriceError,
    decode_latest_round_data,
    load_feed_addresses_from_evidence,
    refresh_prices,
)


def encode_round_data(answer: int, updated_at: int, round_id: int = 1, started_at: int = 1, answered_in_round: int = 1) -> str:
    """Helper to encode a 5-tuple (roundId, answer, startedAt, updatedAt, answeredInRound)."""
    b = (
        round_id.to_bytes(32, "big")
        + answer.to_bytes(32, "big", signed=True)
        + started_at.to_bytes(32, "big")
        + updated_at.to_bytes(32, "big")
        + answered_in_round.to_bytes(32, "big")
    )
    return "0x" + b.hex()


class TestRefreshPrices(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self.tmp.name)
        self.evidence_path = self.tmp_dir / "evidence.json"
        self.config_path = self.tmp_dir / "config.json"
        self.out_path = self.tmp_dir / "out.json"

        # Mock evidence
        evidence_data = {
            "chainlink_feeds": {
                "ETH / USD": {
                    "feed_address": "0x71041dddad3595F9CEd3DcCFBe3D1F4b0a16Bb70",
                    "decimals": 8,
                },
                "EURC / USD": {
                    "feed_address": "0xDAe398520e2B67cd3f27aeF9Cf14D93D927f8250",
                    "decimals": 8,
                },
                "cbBTC / USD": {
                    "feed_address": "0x07DA0E54543a844a80ABE69c8A12F22B3aA59f9D",
                    "decimals": 8,
                },
            }
        }
        self.evidence_path.write_text(json.dumps(evidence_data))

        # Mock sample live config
        sample_config = {
            "s1_mode": True,
            "live": False,
            "eth_usd": 2500.0,
            "loan_token_usd_by_address": {
                "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913": 1.0,
                "0x4200000000000000000000000000000000000006": 2500.0,
                "0x60a3E35Cc302bFA44Cb288Bc5a4F316Fdb1adb42": 1.10,
                "0xcbB7C0000aB88B473b1f5aFd9ef808440eed33Bf": 80000.0,
            },
        }
        self.config_path.write_text(json.dumps(sample_config))

    def tearDown(self):
        self.tmp.cleanup()

    def test_decode_round_data_success(self):
        now_ts = 1000000.0
        # 2600.5 USD with 8 decimals = 260050000000
        raw = encode_round_data(260050000000, int(now_ts - 300))
        price, updated_at = decode_latest_round_data(raw, decimals=8, now_ts=now_ts)
        self.assertAlmostEqual(price, 2600.5)
        self.assertEqual(updated_at, int(now_ts - 300))

    def test_decode_round_data_stale(self):
        now_ts = 1000000.0
        # 3601 seconds old
        raw = encode_round_data(260050000000, int(now_ts - 3601))
        with self.assertRaises(RefreshPriceError) as ctx:
            decode_latest_round_data(raw, decimals=8, now_ts=now_ts)
        self.assertIn("stale", str(ctx.exception))

    def test_decode_round_data_future_timestamp(self):
        now_ts = 1000000.0
        # 200 seconds in future
        raw = encode_round_data(260050000000, int(now_ts + 200))
        with self.assertRaises(RefreshPriceError) as ctx:
            decode_latest_round_data(raw, decimals=8, now_ts=now_ts)
        self.assertIn("future", str(ctx.exception))

    def test_refresh_prices_success(self):
        now_ts = 1700000000.0

        def mock_caller(addr: str) -> str:
            addr_lower = addr.lower()
            if addr_lower == "0x71041dddad3595f9ced3dccfbe3d1f4b0a16bb70":
                # ETH 2650.0
                return encode_round_data(265000000000, int(now_ts - 100))
            elif addr_lower == "0xdae398520e2b67cd3f27aef9cf14d93d927f8250":
                # EURC 1.12
                return encode_round_data(112000000, int(now_ts - 200))
            elif addr_lower == "0x07da0e54543a844a80abe69c8a12f22b3aa59f9d":
                # cbBTC 85000.0
                return encode_round_data(8500000000000, int(now_ts - 300))
            raise ValueError(f"Unexpected address: {addr}")

        res = refresh_prices(
            config_path=self.config_path,
            evidence_path=self.evidence_path,
            out_path=self.out_path,
            now_ts=now_ts,
            caller_fn=mock_caller,
        )

        self.assertEqual(res["status"], "SUCCESS")
        self.assertTrue(self.out_path.exists())

        # Original file should NOT be touched
        orig = json.loads(self.config_path.read_text())
        self.assertEqual(orig["eth_usd"], 2500.0)

        # Output file has updated prices
        out_cfg = json.loads(self.out_path.read_text())
        self.assertEqual(out_cfg["eth_usd"], 2650.0)
        self.assertEqual(out_cfg["loan_token_usd_by_address"]["0x4200000000000000000000000000000000000006"], 2650.0)
        self.assertEqual(out_cfg["loan_token_usd_by_address"]["0x60a3E35Cc302bFA44Cb288Bc5a4F316Fdb1adb42"], 1.12)
        self.assertEqual(out_cfg["loan_token_usd_by_address"]["0xcbB7C0000aB88B473b1f5aFd9ef808440eed33Bf"], 85000.0)
        # USDC should remain 1.0
        self.assertEqual(out_cfg["loan_token_usd_by_address"]["0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"], 1.0)

    def test_refresh_prices_refuses_overwrite(self):
        with self.assertRaises(RefreshPriceError) as ctx:
            refresh_prices(
                config_path=self.config_path,
                evidence_path=self.evidence_path,
                out_path=self.config_path,
            )
        self.assertIn("must not overwrite", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
