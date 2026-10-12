#!/usr/bin/env python3
"""Offline unit tests for Watchlist Precompute (watchlist_precompute.py).

All tests are offline:
- Uses real fixtures from research/fixtures/
- Mocks RPC network and Morpho GraphQL API responses
- Tests:
  1. Registry extraction of approved markets
  2. Morpho Blue API client pagination, User-Agent, and HF filtering
  3. API 4xx/GraphQL errors halt without retry
  4. Sizing & quoting positions at head block using ReplayRpc
  5. Heartbeat contents (size, HF distribution, RPC count, duration)
  6. S0_STOP cleanly terminates loop
  7. 429 GateTrip handling
"""
from __future__ import annotations

import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

try:
    from research import position_pricer_b as pb
    from research import watchlist_precompute as wp
    from research.route_quote_producer import GateTrip
except ModuleNotFoundError:
    import position_pricer_b as pb
    import watchlist_precompute as wp
    from route_quote_producer import GateTrip

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"
USDS_MARKET = "0x0068a56453f6b3f0a184bc17aab1b21eaa53cd817b7c4bd36dbf396e34b271b0"
USDS_BORROWER = "0x75123c3589039b8e7bf65ff8011d2410173feb33"


class WatchlistPrecomputeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.replay_log = json.loads((FIXTURE_DIR / "g3b_quote_rpc_log.json").read_text(encoding="utf-8"))["log"]
        self.state_fixture = FIXTURE_DIR / "g3b_state_52501915.json"

    def test_load_approved_market_ids(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            reg_file = Path(td) / "registry.json"
            data = {
                "markets": [
                    {"market_id": USDS_MARKET, "review_status": "approved"},
                    {"market_id": "0x1111111111111111111111111111111111111111111111111111111111111111", "review_status": "pending"},
                    {"market_id": "0x2222222222222222222222222222222222222222222222222222222222222222", "review_status": "rejected"},
                ]
            }
            reg_file.write_text(json.dumps(data), encoding="utf-8")
            approved = wp.load_approved_market_ids(reg_file)
            self.assertEqual(approved, [USDS_MARKET.lower()])

    def test_api_client_fetch_and_filtering(self) -> None:
        client = wp.MorphoApiClient(min_interval_s=0.0)

        # Mock API response
        api_data = {
            "data": {
                "marketPositions": {
                    "pageInfo": {"countTotal": 2, "count": 2},
                    "items": [
                        {
                            "healthFactor": 0.95,
                            "user": {"address": USDS_BORROWER},
                            "market": {"marketId": USDS_MARKET},
                            "state": {
                                "borrowShares": "100000",
                                "borrowAssets": "100",
                                "collateral": "500000",
                            },
                        },
                        {
                            "healthFactor": 1.15,  # Exceeds 1.05 -> should be filtered
                            "user": {"address": "0x9999999999999999999999999999999999999999"},
                            "market": {"marketId": USDS_MARKET},
                            "state": {"borrowShares": "50000", "borrowAssets": "50", "collateral": "200000"},
                        },
                    ],
                }
            }
        }

        mock_resp = io.BytesIO(json.dumps(api_data).encode("utf-8"))

        with mock.patch("urllib.request.urlopen", return_value=mock_resp) as mock_urlopen:
            positions = client.fetch_watchlist_positions([USDS_MARKET])
            self.assertEqual(len(positions), 1)
            self.assertEqual(positions[0]["market_id"], USDS_MARKET.lower())
            self.assertEqual(positions[0]["borrower"], USDS_BORROWER.lower())
            self.assertAlmostEqual(positions[0]["health_factor"], 0.95)

            # Check User-Agent header passed
            req = mock_urlopen.call_args[0][0]
            self.assertEqual(req.headers.get("User-agent"), wp.DEFAULT_USER_AGENT)

    def test_api_client_4xx_halts_immediately(self) -> None:
        client = wp.MorphoApiClient(min_interval_s=0.0)
        http_error = urllib.error.HTTPError(
            url=wp.MORPHO_GRAPHQL_URL,
            code=429,
            msg="Too Many Requests",
            hdrs={},
            fp=io.BytesIO(b"Rate limited"),
        )
        with mock.patch("urllib.request.urlopen", side_effect=http_error):
            with self.assertRaises(wp.MorphoApiError) as ctx:
                client.query("{ markets { pageInfo { countTotal } } }")
            self.assertIn("429", str(ctx.exception))

    def test_precompute_positions_pricing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            pool_cache = tmp / "pool_cache.json"
            rpc_log = tmp / "rpc_log.json"
            cp_dir = tmp / "checkpoints"
            reg_file = tmp / "collateral_registry.json"

            reg_rows = [
                json.loads(line)
                for line in (FIXTURE_DIR / "collateral_registry.head5.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            for r in reg_rows:
                r["review_status"] = "approved"
                r["s0_shadow_allowed"] = True
            reg_file.write_text(json.dumps({"markets": reg_rows}), encoding="utf-8")

            # Copy pool cache fixture
            pool_cache.write_text((FIXTURE_DIR / "g3b_pool_cache.json").read_text(encoding="utf-8"))

            # Provide checkpoint fixture
            cp_dir.mkdir(parents=True, exist_ok=True)
            (cp_dir / "checkpoint_52501915.json").write_text(self.state_fixture.read_text(encoding="utf-8"))

            positions = [
                {
                    "market_id": USDS_MARKET,
                    "borrower": USDS_BORROWER,
                    "health_factor": 0.0,
                    "borrow_shares": 661151188,
                    "borrow_assets": 2259,
                    "collateral": 113856068744,
                }
            ]

            full_replay_log = list(self.replay_log) + [
                {"method": "eth_blockNumber", "params": [], "result": hex(52501915)},
                {"method": "eth_getBlockByNumber", "params": [hex(52501915), False], "result": {"timestamp": hex(1791793177)}},
            ]

            rpc = pb.ReplayRpc(full_replay_log)
            quotes = wp.precompute_positions(
                watchlist_positions=positions,
                rpc_client=rpc,
                registry_file=reg_file,
                pool_cache_file=pool_cache,
                rpc_log_file=rpc_log,
                checkpoint_dir=cp_dir,
            )

            self.assertGreater(len(quotes), 0)
            q = quotes[0]
            self.assertEqual(q["market_id"], USDS_MARKET)
            self.assertEqual(q["borrower"], USDS_BORROWER)
            self.assertIn("quote_block", q)
            self.assertIn("oracle_price_used", q)
            self.assertIn("repaid_assets_raw", q)
            self.assertIn("seized_assets_raw", q)
            self.assertIn("quote_out_1x_raw", q)
            self.assertIn("quote_out_2x_raw", q)

    def test_heartbeat_and_s0_stop(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            stop_file = tmp / "S0_STOP"
            heartbeat_file = tmp / "watchlist_heartbeat.json"

            # 1. Test heartbeat write
            dist = {"hf_lt_1_0": 1, "hf_1_0_to_1_02": 2, "hf_1_02_to_1_05": 3}
            wp.write_watchlist_heartbeat(
                heartbeat_file=heartbeat_file,
                loop_index=1,
                status="ok",
                watchlist_size=6,
                hf_distribution=dist,
                rpc_requests_count=12,
                duration_ms=350.2,
            )
            self.assertTrue(heartbeat_file.is_file())
            data = json.loads(heartbeat_file.read_text(encoding="utf-8"))
            self.assertEqual(data["watchlist_size"], 6)
            self.assertEqual(data["hf_distribution"], dist)
            self.assertEqual(data["rpc_requests_count"], 12)
            self.assertEqual(data["status"], "ok")

            # 2. Test S0_STOP exit
            stop_file.touch()
            exit_code = wp.watchlist_precompute_loop(
                registry_file=tmp / "reg.json",
                watchlist_cache_file=tmp / "cache.jsonl",
                pool_cache_file=tmp / "pool.json",
                rpc_log_file=tmp / "rpc.json",
                heartbeat_file=heartbeat_file,
                stop_file=stop_file,
                checkpoint_dir=tmp / "cp",
                max_iterations=5,
            )
            self.assertEqual(exit_code, 0)
            hb = json.loads(heartbeat_file.read_text(encoding="utf-8"))
            self.assertEqual(hb["status"], "stopped_by_s0_stop")

    def test_gate_trip_429_recorded_in_heartbeat(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            reg_file = tmp / "registry.json"
            reg_file.write_text(json.dumps({"markets": [{"market_id": USDS_MARKET, "review_status": "approved"}]}))
            heartbeat_file = tmp / "watchlist_heartbeat.json"

            class MockApiClient:
                def fetch_watchlist_positions(self, market_ids):
                    return [{"market_id": USDS_MARKET, "borrower": USDS_BORROWER, "health_factor": 0.8}]

            class GateTripRpc:
                def __init__(self):
                    self.seq = 0
                def request(self, method, params):
                    raise GateTrip("HTTP 429 rate limit exceeded")

            exit_code = wp.watchlist_precompute_loop(
                registry_file=reg_file,
                watchlist_cache_file=tmp / "cache.jsonl",
                pool_cache_file=tmp / "pool.json",
                rpc_log_file=tmp / "rpc.json",
                heartbeat_file=heartbeat_file,
                stop_file=tmp / "S0_STOP",
                checkpoint_dir=tmp / "cp",
                rpc_client=GateTripRpc(),
                api_client=MockApiClient(),
                max_iterations=1,
            )
            self.assertEqual(exit_code, 3)
            hb = json.loads(heartbeat_file.read_text(encoding="utf-8"))
            self.assertEqual(hb["status"], "gate_tripped_429")

    def test_round_budget_reset_and_shared_gate(self) -> None:
        """Simulate 5 rounds of 100 requests without budget exhaustion; 151st in a round trips BudgetExhausted."""
        class MockGate:
            def __init__(self):
                self.seq = 0
                self.max_active = 1
                self.active = 0
                self.calls = []

            def request(self, method, params):
                self.seq += 1
                self.calls.append((method, params))
                return "0x123"

        gate = MockGate()
        budgeted_rpc = wp.RoundBudgetedRpc(gate, max_requests=150)

        # 5 rounds, 100 requests each
        for round_idx in range(1, 6):
            budgeted_rpc.reset_round_budget()
            self.assertEqual(budgeted_rpc.round_requests, 0)
            for _ in range(100):
                res = budgeted_rpc.request("eth_call", [round_idx])
                self.assertEqual(res, "0x123")
            self.assertEqual(budgeted_rpc.round_requests, 100)
            # Gate seq is cumulative across rounds on the shared instance
            self.assertEqual(gate.seq, round_idx * 100)

        # Total 500 requests across 5 rounds without error
        self.assertEqual(gate.seq, 500)

        # In a single round, push to 150 (allowed), then 151st must raise BudgetExhausted
        budgeted_rpc.reset_round_budget()
        for i in range(150):
            budgeted_rpc.request("eth_call", [i])
        self.assertEqual(budgeted_rpc.round_requests, 150)

        # 151st request trips BudgetExhausted
        with self.assertRaises(pb.BudgetExhausted) as ctx:
            budgeted_rpc.request("eth_call", ["151st"])
        self.assertIn("150 reached for this round", str(ctx.exception))
        # Total gate calls stopped at 650
        self.assertEqual(gate.seq, 650)

    def test_dust_filtering_and_skipped_dust_heartbeat(self) -> None:
        """Test dust filtering: collateral == 0 or estimated borrow USD < $5 skipped and counted in heartbeat."""
        markets_info = {
            "0xusdc": {
                "market_id": "0xusdc",
                "loan_token_symbol": "USDC",
                "loan_token_decimals": 6,
                "loan_token_usd": 1.0,
            },
            "0xweth": {
                "market_id": "0xweth",
                "loan_token_symbol": "WETH",
                "loan_token_decimals": 18,
                "loan_token_usd": 2500.0,
            },
        }

        raw_positions = [
            # 1. Collateral == 0 (bad debt dust) -> skip
            {
                "market_id": "0xusdc",
                "borrower": "0xuser1",
                "health_factor": 0.8,
                "borrow_assets": 100_000_000,  # $100
                "collateral": 0,
            },
            # 2. Collateral > 0 but borrowAssets = $4 (< $5) -> skip
            {
                "market_id": "0xusdc",
                "borrower": "0xuser2",
                "health_factor": 0.9,
                "borrow_assets": 4_000_000,  # 4 USDC = $4
                "collateral": 50_000_000,
            },
            # 3. Collateral > 0 and borrowAssets = $6 (>= $5) -> keep
            {
                "market_id": "0xusdc",
                "borrower": "0xuser3",
                "health_factor": 0.95,
                "borrow_assets": 6_000_000,  # 6 USDC = $6
                "collateral": 50_000_000,
            },
            # 4. Collateral > 0 but borrowAssets = 0.001 WETH ($2.5 < $5) -> skip
            {
                "market_id": "0xweth",
                "borrower": "0xuser4",
                "health_factor": 0.85,
                "borrow_assets": 1_000_000_000_000_000,  # 0.001 WETH @ 2500 = $2.5
                "collateral": 100_000_000_000_000_000,
            },
            # 5. Collateral > 0 and borrowAssets = 0.01 WETH ($25 >= $5) -> keep
            {
                "market_id": "0xweth",
                "borrower": "0xuser5",
                "health_factor": 0.92,
                "borrow_assets": 10_000_000_000_000_000,  # 0.01 WETH @ 2500 = $25
                "collateral": 100_000_000_000_000_000,
            },
        ]

        valid, skipped = wp.filter_dust_positions(raw_positions, markets_info=markets_info)
        self.assertEqual(len(valid), 2)
        self.assertEqual(skipped, 3)
        self.assertEqual(valid[0]["borrower"], "0xuser3")
        self.assertEqual(valid[1]["borrower"], "0xuser5")

        # Test heartbeat writing with skipped_dust
        with tempfile.TemporaryDirectory() as td:
            hb_file = Path(td) / "heartbeat.json"
            wp.write_watchlist_heartbeat(
                heartbeat_file=hb_file,
                loop_index=1,
                status="ok",
                watchlist_size=len(valid),
                hf_distribution={},
                rpc_requests_count=10,
                duration_ms=120.0,
                skipped_dust=skipped,
            )
            hb_data = json.loads(hb_file.read_text(encoding="utf-8"))
            self.assertEqual(hb_data["watchlist_size"], 2)
            self.assertEqual(hb_data["skipped_dust"], 3)
            self.assertEqual(hb_data["status"], "ok")

    def test_shared_gate_429_cooldown(self) -> None:
        """Test SharedRpcGate records 429 and enforces 10 min cooldown."""
        with mock.patch("urllib.request.urlopen") as mock_open:
            gate = wp.SharedRpcGate()
            self.assertFalse(gate.is_rate_limited())

            # Trip 429
            gate.trip_429(duration_s=600.0)
            self.assertTrue(gate.is_rate_limited())

            # Immediate request blocked without network call
            with self.assertRaises(GateTrip) as ctx:
                gate.request("eth_call", [])
            self.assertIn("HTTP 429 rate limit active", str(ctx.exception))
            mock_open.assert_not_called()


if __name__ == "__main__":
    unittest.main()
