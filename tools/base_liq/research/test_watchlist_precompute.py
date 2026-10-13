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
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

try:
    from research import multicall_batch as mb
    from research import position_pricer_a as pa
    from research import position_pricer_b as pb
    from research import watchlist_precompute as wp
    from research.route_quote_producer import (
        AERO_FACTORY,
        AERO_ROUTER,
        SLIP_FACTORY,
        SLIP_QUOTER,
        UNI_FACTORY,
        UNI_QUOTER,
        USDC,
        WETH,
        GateTrip,
        uint_word,
    )
except ModuleNotFoundError:
    import multicall_batch as mb
    import position_pricer_a as pa
    import position_pricer_b as pb
    import watchlist_precompute as wp
    from route_quote_producer import (
        AERO_FACTORY,
        AERO_ROUTER,
        SLIP_FACTORY,
        SLIP_QUOTER,
        UNI_FACTORY,
        UNI_QUOTER,
        USDC,
        WETH,
        GateTrip,
        uint_word,
    )

import eth_abi

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"
USDS_MARKET = "0x0068a56453f6b3f0a184bc17aab1b21eaa53cd817b7c4bd36dbf396e34b271b0"
USDS_BORROWER = "0x75123c3589039b8e7bf65ff8011d2410173feb33"


class MockMulticallRpc:
    def __init__(self, state_fixture: dict[str, Any], fail_quoter_in_multicall: bool = False):
        self.seq = 0
        self.max_active = 1
        self.active = 0
        self.log: list[dict[str, Any]] = []
        self.fail_quoter_in_multicall = fail_quoter_in_multicall
        self.calls: list[tuple[str, list[Any]]] = []
        self.markets: dict[str, dict[str, Any]] = {}
        self.positions: dict[tuple[str, str], str] = {}
        for pos in state_fixture["positions"]:
            mid = pos["market_id"].lower()
            self.markets[mid] = pos["market"]
            self.positions[(mid, pos["borrower"].lower())] = pos["position_raw"]

    def request(self, method: str, params: list[Any]) -> Any:
        self.seq += 1
        self.calls.append((method, params))
        if method == "eth_blockNumber":
            return hex(52501915)
        elif method == "eth_getBlockByNumber":
            return {"timestamp": hex(1791793177)}
        elif method == "eth_chainId":
            return hex(8453)
        elif method == "eth_getCode":
            return "0x6080604052348015"
        elif method == "eth_call":
            call_obj = params[0]
            to = call_obj.get("to", "").lower()
            data_hex = call_obj.get("data", "")
            data_bytes = bytes.fromhex(data_hex.removeprefix("0x"))

            if to == mb.MULTICALL3_ADDRESS.lower():
                decoded_calls = eth_abi.decode(["(address,bool,bytes)[]"], data_bytes[4:])[0]
                results = []
                for target, allow_failure, sub_calldata in decoded_calls:
                    target_l = target.lower()
                    sel = sub_calldata[:4].hex()

                    if target_l == pa.MORPHO.lower():
                        if sel == "5c60e39a":  # market(mid)
                            mid = "0x" + sub_calldata[4:36].hex()
                            m = self.markets.get(mid, list(self.markets.values())[0])
                            results.append((True, bytes.fromhex(m["market_raw"].removeprefix("0x"))))
                        elif sel == "2c3c9157":  # idToMarketParams(mid)
                            mid = "0x" + sub_calldata[4:36].hex()
                            m = self.markets.get(mid, list(self.markets.values())[0])
                            p_raw = m.get("params_raw")
                            if p_raw:
                                results.append((True, bytes.fromhex(p_raw.removeprefix("0x"))))
                            else:
                                p = m["params"]
                                enc_p = (
                                    bytes.fromhex(p["loan_token"][2:].rjust(64, "0"))
                                    + bytes.fromhex(p["collateral_token"][2:].rjust(64, "0"))
                                    + bytes.fromhex(p["oracle"][2:].rjust(64, "0"))
                                    + bytes.fromhex(p["irm"][2:].rjust(64, "0"))
                                    + int(p["lltv"]).to_bytes(32, "big")
                                )
                                results.append((True, enc_p))
                        elif sel == "93c52062":  # position(mid, borrower)
                            mid = "0x" + sub_calldata[4:36].hex()
                            borrower = "0x" + sub_calldata[36:56].hex()
                            pos_raw = self.positions.get((mid, borrower), list(self.positions.values())[0])
                            results.append((True, bytes.fromhex(pos_raw.removeprefix("0x"))))
                        else:
                            results.append((False, b""))
                    elif sel == "a035b1fe":  # price()
                        m = list(self.markets.values())[0]
                        results.append((True, bytes.fromhex(m["price_raw"].removeprefix("0x"))))
                    elif sel == "8c00bf6b":  # borrowRateView
                        m = list(self.markets.values())[0]
                        rate = m.get("rate_raw") or "0x00"
                        results.append((True, bytes.fromhex(rate.removeprefix("0x"))))
                    elif target_l in (UNI_QUOTER.lower(), SLIP_QUOTER.lower(), AERO_ROUTER.lower()):
                        if self.fail_quoter_in_multicall:
                            results.append((False, b""))
                        else:
                            results.append((True, uint_word(1000000000)))
                    else:
                        results.append((True, b""))
                encoded_ret = eth_abi.encode(["(bool,bytes)[]"], [results])
                return "0x" + encoded_ret.hex()

            # Direct calls
            if data_hex.startswith("0x0dfe1681"):  # token0()
                return "0x000000000000000000000000" + USDC[2:].lower()
            elif data_hex.startswith("0xc45a0155"):  # factory()
                return "0x000000000000000000000000" + SLIP_FACTORY[2:].lower()
            elif to in (UNI_FACTORY.lower(), SLIP_FACTORY.lower(), AERO_FACTORY.lower()):
                return "0x0000000000000000000000003b42964f167702bd2ce18e7703fe3bd328aff93c"
            elif to in (UNI_QUOTER.lower(), SLIP_QUOTER.lower()):
                return "0x" + (uint_word(1000000000) + uint_word(999)).hex()
            elif to == AERO_ROUTER.lower():
                return "0x" + eth_abi.encode(["uint256[]"], [[100, 1000000000]]).hex()
            elif "symbol" in data_hex or data_hex.startswith("0x95d89b41"):
                return "0x" + eth_abi.encode(["string"], ["TEST"]).hex()
            elif "decimals" in data_hex or data_hex.startswith("0x313ce567"):
                return "0x" + uint_word(18).hex()
            return "0x00"


class WatchlistPrecomputeTest(unittest.TestCase):
    def setUp(self) -> None:
        self._temp_guard_dir = tempfile.TemporaryDirectory()
        self._orig_guard_dir = os.environ.get("C2_RPC_GUARD_DIR")
        self._orig_native_rate = os.environ.get("C112_NATIVE_RATE_STATE_PATH")
        os.environ["C2_RPC_GUARD_DIR"] = self._temp_guard_dir.name
        os.environ["C112_NATIVE_RATE_STATE_PATH"] = str(Path(self._temp_guard_dir.name) / "c112_host_rate_limiter.json")
        self.replay_log = json.loads((FIXTURE_DIR / "g3b_quote_rpc_log.json").read_text(encoding="utf-8"))["log"]
        self.state_fixture = FIXTURE_DIR / "g3b_state_52501915.json"

    def tearDown(self) -> None:
        if self._orig_guard_dir is not None:
            os.environ["C2_RPC_GUARD_DIR"] = self._orig_guard_dir
        else:
            os.environ.pop("C2_RPC_GUARD_DIR", None)
        if self._orig_native_rate is not None:
            os.environ["C112_NATIVE_RATE_STATE_PATH"] = self._orig_native_rate
        else:
            os.environ.pop("C112_NATIVE_RATE_STATE_PATH", None)
        self._temp_guard_dir.cleanup()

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



    def test_multicall_300_positions_budget_and_coverage(self) -> None:
        """G3d Requirement 5: 300 positions in one round <= 300 RPCs and all priced."""
        state_fix = json.loads(self.state_fixture.read_text(encoding="utf-8"))
        usds_sample = state_fix["positions"][4]

        positions_300 = []
        for i in range(300):
            borrower = f"0x{'%040x' % (i + 1)}"
            positions_300.append({
                "market_id": usds_sample["market_id"],
                "borrower": borrower,
                "health_factor": 0.95,
                "borrow_shares": usds_sample["borrow_shares"],
                "borrow_assets": 100_000_000,
                "collateral": usds_sample["collateral_raw"],
            })

        rpc = MockMulticallRpc(state_fix)
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            pool_cache = tmp / "pool_cache.json"
            pool_cache.write_text((FIXTURE_DIR / "g3b_pool_cache.json").read_text(encoding="utf-8"))
            rpc_log = tmp / "rpc_log.json"
            cp_dir = tmp / "cp"
            reg_file = tmp / "registry.json"
            hb_file = tmp / "heartbeat.json"

            reg_rows = [
                {
                    "market_id": usds_sample["market_id"],
                    "review_status": "approved",
                    "s0_shadow_allowed": True,
                    "market_params": {
                        **usds_sample["market"]["params"],
                        "collateral_token_symbol": "USDS",
                        "collateral_token_decimals": 18,
                        "loan_token_symbol": "USDC",
                        "loan_token_decimals": 6,
                    },
                }
            ]
            reg_file.write_text(json.dumps({"markets": reg_rows}), encoding="utf-8")

            class MockApiClient:
                def fetch_watchlist_positions(self, market_ids):
                    return positions_300

            exit_code = wp.watchlist_precompute_loop(
                registry_file=reg_file,
                watchlist_cache_file=tmp / "cache.jsonl",
                pool_cache_file=pool_cache,
                rpc_log_file=rpc_log,
                heartbeat_file=hb_file,
                stop_file=tmp / "STOP",
                checkpoint_dir=cp_dir,
                rpc_client=rpc,
                api_client=MockApiClient(),
                max_iterations=1,
            )

            self.assertEqual(exit_code, 0)
            self.assertTrue(hb_file.is_file())
            hb = json.loads(hb_file.read_text(encoding="utf-8"))
            self.assertEqual(hb["status"], "ok")
            self.assertEqual(hb["watchlist_size"], 300)
            self.assertEqual(hb["coverage"], 1.0)
            self.assertEqual(hb["fallback_count"], 0)
            self.assertGreater(hb["batch_calls"], 0)
            self.assertGreater(hb["groups"], 0)
            self.assertLessEqual(hb["rpc_requests_count"], 300)
            self.assertLessEqual(rpc.seq, 300)
            self.assertGreaterEqual(hb["round_seconds"], 0.0)

            # Check cache rows
            cache_lines = [json.loads(l) for l in (tmp / "cache.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
            self.assertEqual(len(cache_lines), 300)

    def test_output_row_parity_with_item_by_item(self) -> None:
        """G3d Requirement 5: Multicall output row matches item-by-item path field-by-field."""
        state_fix = json.loads(self.state_fixture.read_text(encoding="utf-8"))
        usds_sample = state_fix["positions"][4]

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cache_item = tmp / "item.jsonl"
            cache_batch = tmp / "batch.jsonl"
            pool_cache1 = tmp / "pool1.json"
            pool_cache2 = tmp / "pool2.json"
            pool_cache1.write_text((FIXTURE_DIR / "g3b_pool_cache.json").read_text(encoding="utf-8"))
            pool_cache2.write_text((FIXTURE_DIR / "g3b_pool_cache.json").read_text(encoding="utf-8"))

            test_state = {
                "state_block": 52501915,
                "state_tag": hex(52501915),
                "state_timestamp": 1791793177,
                "head_block": 52501915,
                "chain_id": 8453,
                "positions": [dict(usds_sample)],
            }
            symbols = {
                usds_sample["market_id"].lower(): {
                    "collateral_token_symbol": "USDS",
                    "collateral_token_decimals": 18,
                    "loan_token_symbol": "USDC",
                    "loan_token_decimals": 6,
                }
            }

            # Item-by-item path
            rpc_item = MockMulticallRpc(state_fix)
            prod_item = pb.QuoteProducer(rpc_item, runtime_dir=tmp, registry_out=tmp / "u1", quotes_out=tmp / "u2", pool_cache_path=pool_cache1)
            prod_item.current_block_number = 52501915
            prod_item.current_block_tag = hex(52501915)
            pb.quote_positions(prod_item, rpc_item, test_state, symbols, None, cache_item, pool_cache1, tmp / "log1.json")
            item_rows = [json.loads(l) for l in cache_item.read_text(encoding="utf-8").splitlines() if l.strip()]

            # Multicall batch path
            rpc_batch = MockMulticallRpc(state_fix)
            prod_batch = pb.QuoteProducer(rpc_batch, runtime_dir=tmp, registry_out=tmp / "u3", quotes_out=tmp / "u4", pool_cache_path=pool_cache2)
            prod_batch.current_block_number = 52501915
            prod_batch.current_block_tag = hex(52501915)
            mb.batch_quote_positions(prod_batch, rpc_batch, test_state, symbols, None, cache_batch, pool_cache2, tmp / "log2.json")
            batch_rows = [json.loads(l) for l in cache_batch.read_text(encoding="utf-8").splitlines() if l.strip()]

            self.assertEqual(len(item_rows), 1)
            self.assertEqual(len(batch_rows), 1)
            r_item, r_batch = item_rows[0], batch_rows[0]

            for k in sorted(set(r_item.keys()) | set(r_batch.keys())):
                if k == "quoted_at_utc":
                    continue
                self.assertEqual(r_batch.get(k), r_item.get(k), f"Field mismatch on key: '{k}'")

    def test_quoter_failure_fallback_and_counter(self) -> None:
        """G3d Requirement 5: quoter failure in multicall triggers fallback and increments count."""
        state_fix = json.loads(self.state_fixture.read_text(encoding="utf-8"))
        usds_sample = state_fix["positions"][4]

        rpc_fail = MockMulticallRpc(state_fix, fail_quoter_in_multicall=True)
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            pool_cache = tmp / "pool_cache.json"
            pool_cache.write_text((FIXTURE_DIR / "g3b_pool_cache.json").read_text(encoding="utf-8"))
            rpc_log = tmp / "rpc_log.json"
            cp_dir = tmp / "cp"
            reg_file = tmp / "registry.json"
            hb_file = tmp / "heartbeat.json"

            reg_rows = [
                {
                    "market_id": usds_sample["market_id"],
                    "review_status": "approved",
                    "s0_shadow_allowed": True,
                    "market_params": {
                        **usds_sample["market"]["params"],
                        "collateral_token_symbol": "USDS",
                        "collateral_token_decimals": 18,
                        "loan_token_symbol": "USDC",
                        "loan_token_decimals": 6,
                    },
                }
            ]
            reg_file.write_text(json.dumps({"markets": reg_rows}), encoding="utf-8")

            class MockApiClient:
                def fetch_watchlist_positions(self, market_ids):
                    return [{
                        "market_id": usds_sample["market_id"],
                        "borrower": "0x1111111111111111111111111111111111111111",
                        "health_factor": 0.95,
                        "borrow_shares": usds_sample["borrow_shares"],
                        "borrow_assets": 100_000_000,
                        "collateral": usds_sample["collateral_raw"],
                    }]

            exit_code = wp.watchlist_precompute_loop(
                registry_file=reg_file,
                watchlist_cache_file=tmp / "cache.jsonl",
                pool_cache_file=pool_cache,
                rpc_log_file=rpc_log,
                heartbeat_file=hb_file,
                stop_file=tmp / "STOP",
                checkpoint_dir=cp_dir,
                rpc_client=rpc_fail,
                api_client=MockApiClient(),
                max_iterations=1,
            )

            self.assertEqual(exit_code, 0)
            hb = json.loads(hb_file.read_text(encoding="utf-8"))
            self.assertEqual(hb["fallback_count"], 1)
            self.assertEqual(hb["coverage"], 1.0)
            self.assertEqual(hb["status"], "ok")


if __name__ == "__main__":
    unittest.main()


class C2RealGateLogCompatTests(unittest.TestCase):
    """c2 2026-10-12: pipeline crashed with AttributeError 'SharedRpcGate' object has no attribute 'log'."""

    def test_write_rpc_log_accepts_real_shared_and_round_gates(self):
        import tempfile
        from pathlib import Path as _P
        from research import position_pricer_b as _pb
        from research import watchlist_precompute as _wp
        gate = _wp.SharedRpcGate()
        wrapped = _wp.RoundBudgetedRpc(gate, max_requests=10)
        with tempfile.TemporaryDirectory() as d:
            for obj in (gate, wrapped, object()):
                out = _P(d) / "rpc_log.json"
                _pb._write_rpc_log(obj, out)
                self.assertTrue(out.is_file())
        self.assertEqual(gate.log, [])


class C2HardBudgetTests(unittest.TestCase):
    """c2 2026-10-12: round 574 > 450 — failures were not counted; gate had no hourly cap."""

    def test_failed_attempts_count_toward_round_cap(self):
        from research import watchlist_precompute as _wp, position_pricer_b as _pb
        class Boom:
            seq = 0
            def request(self, m, p): raise RuntimeError("upstream error")
        r = _wp.RoundBudgetedRpc(Boom(), max_requests=3)
        for _ in range(3):
            with self.assertRaises(RuntimeError):
                r.request("eth_call", [])
        with self.assertRaises(_pb.BudgetExhausted):
            r.request("eth_call", [])

    def test_gate_hourly_cap_blocks_without_network(self):
        import time
        from unittest import mock
        from research import watchlist_precompute as _wp
        d = Path(os.environ.get("C2_RPC_GUARD_DIR", "/tmp")) / f"cap_test_{time.time_ns()}"
        d.mkdir(parents=True, exist_ok=True)
        with mock.patch.dict(os.environ, {"C112_GATE_HOURLY_CAP": "2", "C2_RPC_GUARD_DIR": str(d)}):
            g = _wp.SharedRpcGate()
            with mock.patch.object(_wp.SerializedRpc, "request", return_value="0x1") as sent:
                g.request("eth_blockNumber", []); g.request("eth_blockNumber", [])
                with self.assertRaises(_wp.GateTrip):
                    g.request("eth_blockNumber", [])
                self.assertEqual(sent.call_count, 2)
