import unittest
import sys
from pathlib import Path
from unittest.mock import patch

from eth_abi import encode

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools import t004_r017_delay as delay


class Endpoint:
    alias = "mock_public"
    chain = "base"
    archive = False
    archive_probe_block = 17
    capabilities = {"eth_chainId"}


class Pool:
    def __init__(self):
        self.endpoints = [Endpoint()]


class R017DelayTests(unittest.TestCase):
    def setUp(self):
        self.pool = Pool()
        self.params = (
            "0x0000000000000000000000000000000000000001",
            "0x0000000000000000000000000000000000000002",
            "0x0000000000000000000000000000000000000003",
            "0x0000000000000000000000000000000000000004",
            625000000000000000,
        )
        self.event = {"market_id": "0x" + "11" * 32,
                      "borrower": "0x0000000000000000000000000000000000000005"}

    def fake_query(self, inconsistent=False):
        endpoint = self.pool.endpoints[0]
        saw_rate_permit = []

        def query(pool, alias, label, method, params, block, rows, retries=0):
            if label.startswith("irm_rate"):
                saw_rate_permit.append((endpoint.archive, endpoint.archive_probe_block,
                                        set(endpoint.capabilities)))
                result = "0x" + (0).to_bytes(32, "big").hex()
            elif label.startswith("position"):
                result = "0x" + encode(["uint256", "uint128", "uint128"], [0, 1, 10**18]).hex()
            elif label.startswith("header"):
                number = block + (1 if inconsistent else 0)
                result = {"number": hex(number), "timestamp": hex(1000)}
            elif label.startswith("market"):
                last_update = 1001 if inconsistent else 999
                result = "0x" + encode(["uint128"] * 6, [100, 100, 100, 100, last_update, 0]).hex()
            elif label.startswith("oracle"):
                result = "0x" + (10**36).to_bytes(32, "big").hex()
            else:
                raise AssertionError(label)
            row = {"label": label, "method": method, "block": block,
                   "status": "success", "result": result, "provider": alias}
            rows.append(row)
            return row
        return query, saw_rate_permit

    def test_elapsed_rate_call_uses_and_restores_exact_block_permit(self):
        query, observed = self.fake_query()
        rows = []
        with patch.object(delay, "query_tag", side_effect=query):
            result = delay.snapshot(self.pool, "mock_public", self.event, 100, self.params, rows)
        self.assertEqual(result["status"], "success")
        self.assertEqual(observed, [(True, 100, {"eth_chainId", "eth_call"})])
        endpoint = self.pool.endpoints[0]
        self.assertFalse(endpoint.archive)
        self.assertEqual(endpoint.archive_probe_block, 17)
        self.assertEqual(endpoint.capabilities, {"eth_chainId"})

    def test_historical_snapshot_inconsistency_cannot_be_healthy(self):
        query, observed = self.fake_query(inconsistent=True)
        rows = []
        with patch.object(delay, "query_tag", side_effect=query):
            result = delay.snapshot(self.pool, "mock_public", self.event, 100, self.params, rows)
        self.assertEqual(result["status"], "inconsistent_historical_snapshot")
        self.assertNotIn("healthy", result)
        self.assertEqual(observed, [])


if __name__ == "__main__":
    unittest.main()
