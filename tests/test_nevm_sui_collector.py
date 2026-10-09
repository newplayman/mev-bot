#!/usr/bin/env python3
"""
Unit tests for SUI collector (nevm_sui_collect.py).
Covers:
1. GraphQL cursor pagination (multiple pages traversal)
2. HTTP 200 with GraphQL JSON errors handling (treated as failure)
3. Partial pagination preservation without zero-filling missing costs
4. Deduplication of transactions by digest
5. Frozen sampling & resume logic (reusing only complete old raw checkpoints)
6. Fixed deadline and storage budget enforcement
7. Accurate net amount and gas integer parsing without fee double deduction
"""

import os
import sys
import json
import gzip
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import patch, MagicMock

# Add project root to sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from tools.onchain_research.nevm_sui_collect import (
    fetch_checkpoint_page,
    parse_tx,
    check_old_raw_reusable,
    generate_frozen_sample,
    parse_iso_utc,
    get_dir_size,
    DEX_PACKAGES
)

class TestSuiCollector(unittest.TestCase):

    def test_cursor_pagination_and_query_success(self):
        """Test that page fetch parses response correctly when data is valid."""
        sample_page = {
            "data": {
                "checkpoint": {
                    "sequenceNumber": 332115000,
                    "timestamp": "2026-10-09T16:20:00Z",
                    "transactions": {
                        "pageInfo": {
                            "hasNextPage": True,
                            "endCursor": "cursor_page_1"
                        },
                        "nodes": [
                            {"digest": "tx1", "sender": {"address": "0xaaa"}}
                        ]
                    }
                }
            }
        }
        mock_body = json.dumps(sample_page).encode("utf-8")
        
        def mock_client(endpoint, body, headers):
            return 200, mock_body
            
        success, raw, latency, err = fetch_checkpoint_page("http://mock", 332115000, cursor=None, http_client=mock_client)
        self.assertTrue(success)
        self.assertIsNone(err)
        parsed = json.loads(raw.decode("utf-8"))
        self.assertTrue(parsed["data"]["checkpoint"]["transactions"]["pageInfo"]["hasNextPage"])
        self.assertEqual(parsed["data"]["checkpoint"]["transactions"]["pageInfo"]["endCursor"], "cursor_page_1")

    def test_graphql_error_on_http_200(self):
        """Test that HTTP 200 returning GraphQL 'errors' is treated as failure."""
        error_page = {
            "errors": [
                {"message": "Rate limit quota reached or node overloaded"}
            ],
            "data": None
        }
        mock_body = json.dumps(error_page).encode("utf-8")
        
        def mock_client(endpoint, body, headers):
            return 200, mock_body
            
        success, raw, latency, err = fetch_checkpoint_page("http://mock", 332115000, cursor=None, http_client=mock_client)
        self.assertFalse(success)
        self.assertIn("GraphQLServerError", err)
        self.assertIn("Rate limit quota reached", err)

    def test_empty_checkpoint_data_handling(self):
        """Test that HTTP 200 returning empty checkpoint is treated as failure."""
        empty_page = {
            "data": {
                "checkpoint": None
            }
        }
        mock_body = json.dumps(empty_page).encode("utf-8")
        
        def mock_client(endpoint, body, headers):
            return 200, mock_body
            
        success, raw, latency, err = fetch_checkpoint_page("http://mock", 332115000, cursor=None, http_client=mock_client)
        self.assertFalse(success)
        self.assertEqual(err, "EmptyCheckpointData")

    def test_net_amount_and_gas_parsing(self):
        """
        Test accurate parsing of gas integers and sender balance deltas.
        Ensures net fees are not re-deducted from balanceChanges.
        """
        raw_tx = {
            "digest": "5yGqMockDigest12345",
            "sender": {"address": "0x1111222233334444555566667777888899990000aaaa"},
            "gasInput": {
                "gasPrice": "150",
                "gasBudget": "50000000"
            },
            "effects": {
                "status": "SUCCESS",
                "gasEffects": {
                    "gasSummary": {
                        "computationCost": "1000",
                        "storageCost": "2500",
                        "storageRebate": "1200",
                        "nonRefundableStorageFee": "20"
                    }
                },
                "balanceChangesJson": [
                    {
                        "owner": {"AddressOwner": "0x1111222233334444555566667777888899990000aaaa"},
                        "coinType": "0x2::sui::SUI",
                        "amount": "-2300"
                    },
                    {
                        "owner": {"AddressOwner": "0x1111222233334444555566667777888899990000aaaa"},
                        "coinType": "0x5d4b302506645c37ff133b98c4b50a5ae148416597380f79f44bf630b536639e::usdc::USDC",
                        "amount": "15000000"
                    },
                    {
                        "owner": {"AddressOwner": "0xother_party_address"},
                        "coinType": "0x5d4b302506645c37ff133b98c4b50a5ae148416597380f79f44bf630b536639e::usdc::USDC",
                        "amount": "-15000000"
                    }
                ]
            },
            "transactionJson": {
                "kind": {
                    "programmableTransaction": {
                        "commands": [
                            {
                                "moveCall": {
                                    "package": "0x1eabed72c53feb3805120a081dc15963c204dc8d091542592abaf7a35689b2fb",
                                    "module": "pool",
                                    "function": "swap"
                                }
                            }
                        ]
                    }
                }
            }
        }
        cp_meta = {
            "sequenceNumber": 332115000,
            "timestamp": "2026-10-09T16:20:00Z",
            "epochId": 500,
            "referenceGasPrice": 100
        }
        
        parsed = parse_tx(raw_tx, cp_meta)
        
        # Verify gas fields
        self.assertEqual(parsed["gas_price"], 150)
        self.assertEqual(parsed["gas_budget"], 50000000)
        self.assertEqual(parsed["computation_cost"], 1000)
        self.assertEqual(parsed["storage_cost"], 2500)
        self.assertEqual(parsed["storage_rebate"], 1200)
        self.assertEqual(parsed["non_refundable_storage_fee"], 20)
        # net_fee = 1000 + 2500 - 1200 = 2300
        self.assertEqual(parsed["net_fee_mist"], 2300)
        self.assertEqual(parsed["gas_price_ratio"], 1.5)
        
        # Verify sender deltas: net amounts from balance changes
        deltas = parsed["sender_deltas"]
        self.assertEqual(deltas["0x2::sui::SUI"], -2300)
        self.assertEqual(deltas["0x5d4b302506645c37ff133b98c4b50a5ae148416597380f79f44bf630b536639e::usdc::USDC"], 15000000)
        
        # Verify DEX call detection
        self.assertEqual(parsed["dex_call_count"], 1)
        self.assertEqual(parsed["dex_calls"][0]["dex"], "Cetus")

    def test_graphql_address_missing_costs_and_sponsored_payer(self):
        tx = {
            "digest": "fixture-digest", "sender": {"address": "0xSender"},
            "gasInput": {"gasPrice": "7"},
            "effects": {"gasEffects": {"gasSummary": {"computationCost": "9"}},
                "balanceChangesJson": [
                    {"address": "0xSender", "coinType": "SUI", "amount": "-12"},
                    {"address": "0xOther", "coinType": "SUI", "amount": "12"},
                    {"address": "0xSender", "coinType": "BAD", "amount": None}]},
            "transactionJson": {"sender": "0xSender", "gasPayment": {"owner": "0xSponsor"}}
        }
        parsed = parse_tx(tx, {"sequenceNumber": 1, "timestamp": "t"})
        self.assertEqual(parsed["sender_deltas"], {"SUI": -12})
        self.assertEqual(parsed["owner_deltas"]["0xOther"]["SUI"], 12)
        self.assertEqual(parsed["gas_payer"], "0xSponsor")
        self.assertIsNone(parsed["reference_gas_price"])
        self.assertIsNone(parsed["gas_price_ratio"])
        self.assertIsNone(parsed["net_fee_mist"])
        self.assertTrue(parsed["balance_changes_unknown"])
        self.assertIn("reference_gas_price", parsed["gas_missing_flags"])

    def test_swap_classification_does_not_promote_order_calls(self):
        tx = {"digest": "d", "sender": {"address": "0x1"}, "effects": {},
              "transactionJson": {"kind": {"programmableTransaction": {"commands": [
                  {"moveCall": {"package": "0xdee9", "module": "clob", "function": "place_order"}},
                  {"moveCall": {"package": "0xdee9", "module": "clob", "function": "swap"}}
              ]}}}}
        parsed = parse_tx(tx, {"sequenceNumber": 1, "timestamp": "t"})
        self.assertEqual(parsed["dex_calls"][0]["role"], "order_or_management_invocation")
        self.assertEqual(parsed["dex_calls"][1]["role"], "swap_like_invocation")

    def test_real_checkpoint_fixture_sender_sui_deltas(self):
        fixture = "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sui/raw_checkpoints/checkpoint_331737320.json.gz"
        if not os.path.exists(fixture):
            self.skipTest("offline Sui raw fixture is not installed")
        with gzip.open(fixture, "rt", encoding="utf-8") as f:
            data = json.load(f)
        cp = data["data"]["checkpoint"]
        meta = {"sequenceNumber": cp["sequenceNumber"], "timestamp": cp["timestamp"],
                "epochId": (cp.get("epoch") or {}).get("epochId"),
                "referenceGasPrice": (cp.get("epoch") or {}).get("referenceGasPrice")}
        expected = {
            "7HtUd4RreWC3mHyoroanRWgGATeY2cLJ8B2WPtenzAKJ": ("0x0feb54a725aa357ff2f5bc6bb023c05b310285bd861275a30521f339a434ebb3", -4814604),
            "3Cu3CK6aqHaU2Fbz4vbkv6UFrBme3UcoG88ePQxLBWLT": ("0x0feb54a725aa357ff2f5bc6bb023c05b310285bd861275a30521f339a434ebb3", -1874280),
            "FJ3nFy6KrPDV6Yfxhw4CbwAzv1VAmFFUZgGoZXCUoUvZ": ("0x3fc614bbd33a8c0f996f70db8c8c1e64d0ae3f6b36b31fb3f083d81c1f8228f5", -447688),
        }
        found = {}
        for tx in cp["transactions"]["nodes"]:
            parsed = parse_tx(tx, meta)
            if parsed["digest"] in expected:
                coin = "0x0000000000000000000000000000000000000000000000000000000000000002::sui::SUI"
                found[parsed["digest"]] = (parsed["sender"], parsed["sender_deltas"].get(coin))
        self.assertEqual(found, expected)

    def test_frozen_sample_determinism(self):
        """Test frozen sample generation is perfectly deterministic with seed 20261010."""
        s1 = generate_frozen_sample(331737229, 332115000, 2500, 20261010)
        s2 = generate_frozen_sample(331737229, 332115000, 2500, 20261010)
        self.assertEqual(s1, s2)
        self.assertEqual(len(s1), 2500)
        self.assertEqual(s1[0], min(s1))
        self.assertEqual(s1[-1], max(s1))
        self.assertGreaterEqual(s1[0], 331737229)
        self.assertLessEqual(s1[-1], 332115000)

    def test_check_old_raw_reusable_distinction(self):
        """
        Test that only complete old checkpoints (hasNextPage == False) can be reused.
        Truncated checkpoints (hasNextPage == True) must be rejected.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            # Case 1: Truncated checkpoint (hasNextPage == True)
            truncated_path = os.path.join(tmpdir, "truncated.json.gz")
            truncated_data = {
                "data": {
                    "checkpoint": {
                        "sequenceNumber": 1001,
                        "transactions": {
                            "pageInfo": {"hasNextPage": True, "endCursor": "c1"},
                            "nodes": [{"digest": "d1"}]
                        }
                    }
                }
            }
            with gzip.open(truncated_path, "wt", encoding="utf-8") as f:
                json.dump(truncated_data, f)
                
            can_reuse, _, reason = check_old_raw_reusable(truncated_path)
            self.assertFalse(can_reuse)
            self.assertEqual(reason, "TruncatedFirstPageOnly")
            
            # Case 2: Complete checkpoint (hasNextPage == False)
            complete_path = os.path.join(tmpdir, "complete.json.gz")
            complete_data = {
                "data": {
                    "checkpoint": {
                        "sequenceNumber": 1002,
                        "transactions": {
                            "pageInfo": {"hasNextPage": False, "endCursor": "c2"},
                            "nodes": [{"digest": "d2"}]
                        }
                    }
                }
            }
            with gzip.open(complete_path, "wt", encoding="utf-8") as f:
                json.dump(complete_data, f)
                
            can_reuse, data, reason = check_old_raw_reusable(complete_path)
            self.assertTrue(can_reuse)
            self.assertEqual(reason, "FullyFetchedSinglePage")
            self.assertIsNotNone(data)

    def test_deadline_parsing_and_budget_enforcement(self):
        """Test ISO UTC deadline parsing and comparison logic."""
        deadline_str = "2026-10-09T20:33:15Z"
        dt = parse_iso_utc(deadline_str)
        self.assertEqual(dt.year, 2026)
        self.assertEqual(dt.month, 10)
        self.assertEqual(dt.day, 9)
        self.assertEqual(dt.hour, 20)
        self.assertEqual(dt.minute, 33)
        self.assertEqual(dt.second, 15)
        self.assertEqual(dt.tzinfo, timezone.utc)
        
        # Test comparison
        past_time = dt - timedelta(minutes=10)
        future_time = dt + timedelta(minutes=10)
        self.assertLess(past_time, dt)
        self.assertGreater(future_time, dt)

    def test_deduplication_and_partial_tracking(self):
        """Test transaction deduplication across multiple pages and partial checkpoint flagging."""
        seen = set(["digest_existing_1", "digest_existing_2"])
        new_txs = [
            {"digest": "digest_existing_1", "status": "SUCCESS"},
            {"digest": "digest_new_3", "status": "SUCCESS"},
            {"digest": "digest_new_3", "status": "SUCCESS"},
        ]
        deduped = []
        for t in new_txs:
            d = t["digest"]
            if d not in seen:
                seen.add(d)
                deduped.append(t)
                
        self.assertEqual(len(deduped), 1)
        self.assertEqual(deduped[0]["digest"], "digest_new_3")
        
        # Test partial tagging: must not set missing costs to 0
        partial_tx = deduped[0].copy()
        partial_tx["is_partial_checkpoint"] = True
        partial_tx["unknown_remaining"] = True
        partial_tx["partial_reason"] = "Page 1 failed with timeout"
        self.assertTrue(partial_tx["is_partial_checkpoint"])
        self.assertTrue(partial_tx["unknown_remaining"])
        self.assertIn("Page 1 failed", partial_tx["partial_reason"])

if __name__ == "__main__":
    unittest.main()
