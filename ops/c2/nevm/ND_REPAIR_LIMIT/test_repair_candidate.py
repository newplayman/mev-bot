#!/usr/bin/env python3
"""
Test suite for ND-F Fresh Quote Repair Candidate.
Covers offline requirements:
1. Old quote latency (80s) rejection (stale).
2. Fresh positive case within 2000ms.
3. Missing or future timestamps handling (clock skew -> UNKNOWN/STALE).
4. Fee denominator and net bps precision (no fake profit, UNKNOWN on zero notional).
5. Request caps and rate limiting (<= 40 rpc/min, <= 600 hl_weight/min).
6. Immediate abort on 429/403/4xx.
7. Alternating single-direction scheduling (buy_base / sell_base).
8. Slot0 warm cache TTL and UNKNOWN behavior.
9. Prohibition of pairing old EVM with new Core (mutual freshness enforcement).
"""

import math
import sys
import unittest
from datetime import datetime, timezone, timedelta

from ops.c2.nevm.ND_REPAIR_LIMIT.repair_candidate import (
    BudgetExceededError,
    FatalHTTPError,
    PollDirectionScheduler,
    RateLimiter,
    WarmSlot0Cache,
    compute_net_bps,
    evaluate_quote_freshness,
    handle_http_status,
)

class TestNDFRepairCandidate(unittest.TestCase):

    def test_01_old_quote_80s_rejected(self):
        """Old quote delayed 80s (like block 48435936) must be classified STALE and rejected from MEASURED_VALID_FRESH."""
        base_time = datetime(2026, 10, 13, 13, 36, 18, 347000, tzinfo=timezone.utc)
        core_resp_ms = base_time.timestamp() * 1000.0
        blk_utc = (base_time - timedelta(seconds=1.347)).isoformat()
        
        # Published 80.732s later
        pub_time = base_time + timedelta(seconds=80.732692)
        pub_utc = pub_time.isoformat()
        cap_utc = (base_time + timedelta(seconds=80.730307)).isoformat()

        res = evaluate_quote_freshness(
            core_response_time_ms=core_resp_ms,
            block_timestamp_utc=blk_utc,
            capture_utc=cap_utc,
            publish_utc=pub_utc,
            threshold_ms=2000.0
        )
        self.assertEqual(res["core_freshness"], "STALE")
        self.assertEqual(res["evm_freshness"], "STALE")
        self.assertFalse(res["mutual_freshness"])
        self.assertEqual(res["classification"], "STALE")
        self.assertGreater(res["publish_age_ms"], 80000.0)

    def test_02_fresh_positive_sample(self):
        """Fresh sample within 2000ms threshold should be classified MEASURED_VALID_FRESH."""
        base_time = datetime(2026, 10, 13, 14, 0, 0, tzinfo=timezone.utc)
        core_resp_ms = base_time.timestamp() * 1000.0
        blk_utc = (base_time - timedelta(milliseconds=200)).isoformat()
        cap_utc = (base_time + timedelta(milliseconds=450)).isoformat()
        pub_utc = (base_time + timedelta(milliseconds=500)).isoformat()

        res = evaluate_quote_freshness(
            core_response_time_ms=core_resp_ms,
            block_timestamp_utc=blk_utc,
            capture_utc=cap_utc,
            publish_utc=pub_utc,
            threshold_ms=2000.0
        )
        self.assertEqual(res["core_freshness"], "FRESH")
        self.assertEqual(res["evm_freshness"], "FRESH")
        self.assertTrue(res["mutual_freshness"])
        self.assertEqual(res["classification"], "MEASURED_VALID_FRESH")
        self.assertAlmostEqual(res["publish_age_ms"], 500.0, places=1)
        self.assertAlmostEqual(res["block_to_publish_delay_ms"], 700.0, places=1)

    def test_03_missing_or_future_timestamps(self):
        """Missing or future timestamps (< -100ms clock skew) must yield UNKNOWN and never MEASURED_VALID_FRESH."""
        base_time = datetime(2026, 10, 13, 14, 0, 0, tzinfo=timezone.utc)
        core_resp_ms = base_time.timestamp() * 1000.0

        # Case 3a: Missing EVM block timestamp
        res_missing_blk = evaluate_quote_freshness(
            core_response_time_ms=core_resp_ms,
            block_timestamp_utc=None,
            capture_utc=(base_time + timedelta(milliseconds=300)).isoformat(),
            publish_utc=(base_time + timedelta(milliseconds=400)).isoformat()
        )
        self.assertEqual(res_missing_blk["evm_freshness"], "UNKNOWN")
        self.assertFalse(res_missing_blk["mutual_freshness"])
        self.assertEqual(res_missing_blk["classification"], "UNKNOWN")

        # Case 3b: Missing Core response_time_ms
        res_missing_core = evaluate_quote_freshness(
            core_response_time_ms=None,
            block_timestamp_utc=(base_time - timedelta(milliseconds=100)).isoformat(),
            capture_utc=(base_time + timedelta(milliseconds=300)).isoformat(),
            publish_utc=(base_time + timedelta(milliseconds=400)).isoformat()
        )
        self.assertEqual(res_missing_core["core_freshness"], "UNKNOWN")
        self.assertEqual(res_missing_core["classification"], "UNKNOWN")

        # Case 3c: Future timestamp (> 100ms in the future)
        future_core_ms = (base_time + timedelta(seconds=10)).timestamp() * 1000.0
        res_future = evaluate_quote_freshness(
            core_response_time_ms=future_core_ms,
            block_timestamp_utc=base_time.isoformat(),
            capture_utc=base_time.isoformat(),
            publish_utc=base_time.isoformat()
        )
        self.assertEqual(res_future["core_freshness"], "UNKNOWN_FUTURE")
        self.assertFalse(res_future["mutual_freshness"])
        self.assertEqual(res_future["classification"], "UNKNOWN")

    def test_04_prohibit_asymmetric_pairing(self):
        """Old EVM paired with fresh Core (or vice-versa) must be rejected from MEASURED_VALID_FRESH."""
        base_time = datetime(2026, 10, 13, 14, 0, 0, tzinfo=timezone.utc)
        core_resp_ms = base_time.timestamp() * 1000.0
        pub_utc = (base_time + timedelta(milliseconds=300)).isoformat() # Core is fresh (<300ms)
        old_blk_utc = (base_time - timedelta(seconds=15)).isoformat() # EVM block is 15s old

        res = evaluate_quote_freshness(
            core_response_time_ms=core_resp_ms,
            block_timestamp_utc=old_blk_utc,
            capture_utc=(base_time + timedelta(milliseconds=200)).isoformat(),
            publish_utc=pub_utc
        )
        self.assertEqual(res["core_freshness"], "FRESH")
        self.assertEqual(res["evm_freshness"], "STALE")
        self.assertFalse(res["mutual_freshness"])
        self.assertEqual(res["classification"], "STALE")

    def test_05_fee_denominator_and_unknowns(self):
        """Verifies net bps formula, denominator guard, and UNKNOWN propagation."""
        # Normal calculation: gross=10 bps, core_fee=7 bps, gas_cost=0.01 on notional=200
        # gas_bps = (0.01 / 200) * 10000 = 0.5 bps
        # net_bps = 10 - 7 - 0.5 = 2.5 bps
        net = compute_net_bps(gross_edge_bps=10.0, core_fee_bps=7.0, gas_cost_quote_units=0.01, notional_quote_units=200.0)
        self.assertAlmostEqual(net, 2.5, places=4)

        # Zero or negative notional must return UNKNOWN (no division by zero)
        self.assertEqual(compute_net_bps(10.0, 7.0, 0.01, 0.0), "UNKNOWN")
        self.assertEqual(compute_net_bps(10.0, 7.0, 0.01, -10.0), "UNKNOWN")

        # Any UNKNOWN component returns UNKNOWN
        self.assertEqual(compute_net_bps("UNKNOWN", 7.0, 0.01, 200.0), "UNKNOWN")
        self.assertEqual(compute_net_bps(10.0, "UNKNOWN", 0.01, 200.0), "UNKNOWN")
        self.assertEqual(compute_net_bps(10.0, 7.0, "UNKNOWN", 200.0), "UNKNOWN")
        self.assertEqual(compute_net_bps(10.0, 7.0, 0.01, "UNKNOWN"), "UNKNOWN")

    def test_06_request_caps_and_rate_limits(self):
        """Strict rate limits: rpc_per_min <= 40, hl_weight_per_min <= 600."""
        limiter = RateLimiter(rpc_per_min=40, hl_weight_per_min=600)
        t = 1000.0

        # Test RPC cap: exactly 40 allowed in 1 minute
        for _ in range(40):
            self.assertTrue(limiter.check_and_record("rpc", cost=1, now=t))
        # 41st call in same window must fail
        self.assertFalse(limiter.check_and_record("rpc", cost=1, now=t))

        # Advance window by 61s -> should succeed
        self.assertTrue(limiter.check_and_record("rpc", cost=1, now=t + 61.0))

        # Test HL weight cap: 300 calls of weight 2 = 600 weight
        for _ in range(300):
            self.assertTrue(limiter.check_and_record("hl", cost=2, now=t))
        self.assertFalse(limiter.check_and_record("hl", cost=2, now=t))

    def test_07_immediate_abort_on_429_and_4xx(self):
        """Immediate FatalHTTPError raised on 429, 403, or any 4xx status. No retry burn."""
        with self.assertRaises(FatalHTTPError):
            handle_http_status(429, "https://rpc.hyperliquid.xyz/evm")
        with self.assertRaises(FatalHTTPError):
            handle_http_status(403, "https://api.hyperliquid.xyz/info")
        with self.assertRaises(FatalHTTPError):
            handle_http_status(400, "https://rpc.hyperliquid.xyz/evm")

        # 200 does not raise
        handle_http_status(200, "https://rpc.hyperliquid.xyz/evm")

    def test_08_alternating_direction_scheduler(self):
        """Single direction per poll, cleanly alternating."""
        sched = PollDirectionScheduler(("buy_base", "sell_base"))
        self.assertEqual(sched.next_direction(), "buy_base")
        self.assertEqual(sched.next_direction(), "sell_base")
        self.assertEqual(sched.next_direction(), "buy_base")
        self.assertEqual(sched.next_direction(), "sell_base")

    def test_09_slot0_warm_cache_ttl(self):
        """Slot0 warm cache retains value within TTL, returns UNKNOWN_EXPIRED when stale."""
        cache = WarmSlot0Cache(ttl_seconds=5.0)
        pool = "0x1234567890123456789012345678901234567890"

        # Cold lookup
        self.assertEqual(cache.get(pool, now=100.0), "UNKNOWN")

        # Put entry
        cache.put(pool, {"tick": 120, "sqrtPriceX96": "12345"}, now=100.0)
        val = cache.get(pool, now=103.0)
        self.assertIsInstance(val, dict)
        self.assertEqual(val["tick"], 120)

        # Expired lookup (after TTL 5s)
        self.assertEqual(cache.get(pool, now=106.0), "UNKNOWN_EXPIRED")

if __name__ == "__main__":
    unittest.main()
