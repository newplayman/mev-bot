#!/usr/bin/env python3
"""Offline unit tests for S0 candidate loop (s0_candidate_loop.py).

All tests are offline:
- Uses real fixtures from research/fixtures/ (positions_liq.head5.jsonl, g3b_state_52501915.json, etc.)
- Mocks RPC network using pb.ReplayRpc
- Asserts:
  1. Incremental offset continuation across restarts
  2. Missing schema fields triggers alert and halts
  3. S0_STOP file halts the loop cleanly
  4. Candidate output format passes s0_candidate_issues from s0_continuous
  5. SerializedRpc GateTrip / 4xx / 429 stops the loop with non-zero exit code
"""
from __future__ import annotations

import copy
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

try:
    from research import position_pricer_b as pb
    from research import s0_candidate_loop as scl
    from research import schema_validation as sv
    from research.route_quote_producer import GateTrip
except ModuleNotFoundError:
    import position_pricer_b as pb
    import s0_candidate_loop as scl
    import schema_validation as sv
    from route_quote_producer import GateTrip


FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"
USDS_MARKET = "0x0068a56453f6b3f0a184bc17aab1b21eaa53cd817b7c4bd36dbf396e34b271b0"
USDS_BORROWER = "0x75123c3589039b8e7bf65ff8011d2410173feb33"


class S0CandidateLoopTests(unittest.TestCase):
    def setUp(self) -> None:
        self.replay_log = json.loads((FIXTURE_DIR / "g3b_quote_rpc_log.json").read_text(encoding="utf-8"))["log"]
        self.state_fixture = FIXTURE_DIR / "g3b_state_52501915.json"
        self.positions_lines = (FIXTURE_DIR / "positions_liq.head5.jsonl").read_text(encoding="utf-8").splitlines()
        self.reg_rows = [
            json.loads(line)
            for line in (FIXTURE_DIR / "collateral_registry.head5.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        for r in self.reg_rows:
            r["s0_shadow_allowed"] = True

    def test_incremental_offset_continuation(self) -> None:
        # c2 2026-10-12: the recorded quote log matched the old (buggy) wrong-market quoting; this test is about
        # offset continuation only, so quoting is stubbed out.
        from unittest import mock
        with mock.patch.object(pb, "quote_positions", return_value={"counts": {}, "stop_reason": None}), \
             tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            obs_file = tmp / "positions_liq.jsonl"
            offset_file = tmp / "offset.json"
            pricer_cache = tmp / "pricer_cache.jsonl"
            candidates_file = tmp / "candidates.jsonl"
            loop_stats = tmp / "loop_stats.jsonl"
            heartbeat = tmp / "heartbeat.json"
            stop_file = tmp / "S0_STOP"
            reg_file = tmp / "collateral_registry.json"
            reg_dict = {
                "schema_version": 2, "chain_id": 8453, "generated_at_utc": "2026-10-12T00:00:00Z",
                "heartbeat_markets_tracked": 5, "runtime_dir": str(tmp), "runtime_market_count": 5,
                "review_status": "pending", "markets": self.reg_rows,
            }
            reg_file.write_text(json.dumps(reg_dict), encoding="utf-8")
            pool_cache = tmp / "pool_cache.json"
            rpc_log = tmp / "rpc_log.json"
            checkpoint_dir = tmp / "checkpoints"
            checkpoint_dir.mkdir(parents=True, exist_ok=True)
            # Copy checkpoint state fixture
            (checkpoint_dir / "checkpoint_52501915.json").write_text(self.state_fixture.read_text(encoding="utf-8"))

            # Write first 2 positions
            obs_file.write_text("\n".join(self.positions_lines[:2]) + "\n")

            rpc = pb.ReplayRpc(self.replay_log)
            # First run: 1 iteration
            code1 = scl.candidate_loop(
                observer_file=obs_file,
                offset_file=offset_file,
                pricer_cache_file=pricer_cache,
                candidates_file=candidates_file,
                loop_stats_file=loop_stats,
                heartbeat_file=heartbeat,
                stop_file=stop_file,
                collateral_registry_file=reg_file,
                pool_cache_file=pool_cache,
                rpc_log_file=rpc_log,
                checkpoint_dir=checkpoint_dir,
                poll_interval=0.01,
                rpc_client=rpc,
                max_iterations=1,
            )
            self.assertEqual(code1, 0)
            offset1 = scl.load_offset(offset_file)
            self.assertGreater(offset1, 0)

            # Append 2 more positions
            with obs_file.open("a", encoding="utf-8") as f:
                f.write("\n".join(self.positions_lines[2:4]) + "\n")

            # Second run: continue from saved offset
            code2 = scl.candidate_loop(
                observer_file=obs_file,
                offset_file=offset_file,
                pricer_cache_file=pricer_cache,
                candidates_file=candidates_file,
                loop_stats_file=loop_stats,
                heartbeat_file=heartbeat,
                stop_file=stop_file,
                collateral_registry_file=reg_file,
                pool_cache_file=pool_cache,
                rpc_log_file=rpc_log,
                checkpoint_dir=checkpoint_dir,
                poll_interval=0.01,
                rpc_client=rpc,
                max_iterations=1,
            )
            self.assertEqual(code2, 0)
            offset2 = scl.load_offset(offset_file)
            self.assertGreater(offset2, offset1)

    def test_missing_schema_field_halts_with_alert(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            obs_file = tmp / "positions_liq.jsonl"
            # Missing borrower field
            obs_file.write_text(json.dumps({"market_id": USDS_MARKET}) + "\n")

            code = scl.candidate_loop(
                observer_file=obs_file,
                offset_file=tmp / "offset.json",
                pricer_cache_file=tmp / "pricer_cache.jsonl",
                candidates_file=tmp / "candidates.jsonl",
                loop_stats_file=tmp / "loop_stats.jsonl",
                heartbeat_file=tmp / "heartbeat.json",
                stop_file=tmp / "S0_STOP",
                collateral_registry_file=tmp / "reg.json",
                pool_cache_file=tmp / "pool_cache.json",
                rpc_log_file=tmp / "rpc_log.json",
                checkpoint_dir=tmp / "cp",
                poll_interval=0.01,
                max_iterations=1,
            )
            self.assertEqual(code, 2)
            alert_file = Path(str(obs_file) + ".schema_alerts.jsonl")
            self.assertTrue(alert_file.is_file())
            alert_data = json.loads(alert_file.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(alert_data["kind"], "schema_validation_error")
            self.assertTrue(any("borrower" in i for i in alert_data["issues"]))

    def test_stop_file_halts_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            stop_file = tmp / "S0_STOP"
            stop_file.touch()

            heartbeat = tmp / "heartbeat.json"
            code = scl.candidate_loop(
                observer_file=tmp / "positions_liq.jsonl",
                offset_file=tmp / "offset.json",
                pricer_cache_file=tmp / "pricer_cache.jsonl",
                candidates_file=tmp / "candidates.jsonl",
                loop_stats_file=tmp / "loop_stats.jsonl",
                heartbeat_file=heartbeat,
                stop_file=stop_file,
                collateral_registry_file=tmp / "reg.json",
                pool_cache_file=tmp / "pool_cache.json",
                rpc_log_file=tmp / "rpc_log.json",
                checkpoint_dir=tmp / "cp",
                poll_interval=0.01,
                max_iterations=5,
            )
            self.assertEqual(code, 0)
            hb = json.loads(heartbeat.read_text(encoding="utf-8"))
            self.assertEqual(hb["status"], "stopped_by_s0_stop")

    def test_candidates_pass_s0_candidate_issues(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            obs_file = tmp / "positions_liq.jsonl"
            # Un-censor row 4 (USDS position) so opportunity_generator builds template
            row = json.loads(self.positions_lines[4])
            row["b0_censored"] = False
            obs_file.write_text(json.dumps(row) + "\n")

            candidates_file = tmp / "candidates.jsonl"
            reg_file = tmp / "reg.json"
            reg_dict = {
                "schema_version": 2, "chain_id": 8453, "generated_at_utc": "2026-10-12T00:00:00Z",
                "heartbeat_markets_tracked": 5, "runtime_dir": str(tmp), "runtime_market_count": 5,
                "review_status": "pending", "markets": self.reg_rows,
            }
            reg_file.write_text(json.dumps(reg_dict), encoding="utf-8")

            # Route quote fixture to ensure route is present
            quotes_route = []
            for l in (FIXTURE_DIR / "route_quotes.head5.jsonl").read_text(encoding="utf-8").splitlines():
                if l.strip():
                    item = json.loads(l)
                    if item.get("market_id") == USDS_MARKET:
                        quotes_route.append(item)
            checkpoint_dir = tmp / "cp"
            checkpoint_dir.mkdir(parents=True, exist_ok=True)
            (checkpoint_dir / "checkpoint_52501915.json").write_text(self.state_fixture.read_text(encoding="utf-8"))

            rpc = pb.ReplayRpc(self.replay_log)
            # Patch run_pricer_for_position to inject route quote for USDS market
            with mock.patch("research.s0_candidate_loop.run_pricer_for_position", return_value=quotes_route):
                code = scl.candidate_loop(
                    observer_file=obs_file,
                    offset_file=tmp / "offset.json",
                    pricer_cache_file=tmp / "pricer_cache.jsonl",
                    candidates_file=candidates_file,
                    loop_stats_file=tmp / "loop_stats.jsonl",
                    heartbeat_file=tmp / "heartbeat.json",
                    stop_file=tmp / "S0_STOP",
                    collateral_registry_file=reg_file,
                    pool_cache_file=tmp / "pool_cache.json",
                    rpc_log_file=tmp / "rpc_log.json",
                    checkpoint_dir=checkpoint_dir,
                    poll_interval=0.01,
                    max_iterations=1,
                    rpc_client=rpc,
                )
                self.assertEqual(code, 0)

            self.assertTrue(candidates_file.is_file())
            candidates = [json.loads(l) for l in candidates_file.read_text(encoding="utf-8").splitlines() if l.strip()]
            self.assertGreater(len(candidates), 0)
            for cand in candidates:
                issues = sv.s0_candidate_issues(cand)
                self.assertEqual(issues, [])

    def test_gate_trip_stops_loop_with_alert(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            obs_file = tmp / "positions_liq.jsonl"
            obs_file.write_text(self.positions_lines[4] + "\n")

            checkpoint_dir = tmp / "cp"
            checkpoint_dir.mkdir(parents=True, exist_ok=True)
            (checkpoint_dir / "checkpoint_52501915.json").write_text(self.state_fixture.read_text(encoding="utf-8"))

            class TripRpc:
                def __init__(self):
                    self.seq = 0
                    self.log = []

                def request(self, method, params):
                    raise GateTrip("HTTP 429 rate limit exceeded")

            code = scl.candidate_loop(
                observer_file=obs_file,
                offset_file=tmp / "offset.json",
                pricer_cache_file=tmp / "pricer_cache.jsonl",
                candidates_file=tmp / "candidates.jsonl",
                loop_stats_file=tmp / "loop_stats.jsonl",
                heartbeat_file=tmp / "heartbeat.json",
                stop_file=tmp / "S0_STOP",
                collateral_registry_file=tmp / "reg.json",
                pool_cache_file=tmp / "pool_cache.json",
                rpc_log_file=tmp / "rpc_log.json",
                checkpoint_dir=checkpoint_dir,
                poll_interval=0.01,
                max_iterations=1,
                rpc_client=TripRpc(),
            )
            self.assertEqual(code, 3)
            alert_file = tmp / "s0_candidate_loop.alerts.jsonl"
            self.assertTrue(alert_file.is_file())
            alerts = alert_file.read_text(encoding="utf-8")
            self.assertIn("GateTrip", alerts)

    def test_watchlist_cache_hit_zero_rpc_calls(self) -> None:
        """Cache hit path: zero RPC calls asserted by ThrowingRpc, instant candidate emission."""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            obs_file = tmp / "positions_liq.jsonl"
            row = json.loads(self.positions_lines[4])
            row["b0_censored"] = False
            obs_file.write_text(json.dumps(row) + "\n")

            candidates_file = tmp / "candidates.jsonl"
            loop_stats_file = tmp / "loop_stats.jsonl"
            reg_file = tmp / "reg.json"
            reg_dict = {
                "schema_version": 2, "chain_id": 8453, "generated_at_utc": "2026-10-12T00:00:00Z",
                "heartbeat_markets_tracked": 5, "runtime_dir": str(tmp), "runtime_market_count": 5,
                "review_status": "pending", "markets": self.reg_rows,
            }
            reg_file.write_text(json.dumps(reg_dict), encoding="utf-8")

            # Write precomputed watchlist cache entry
            watchlist_cache_file = tmp / "watchlist_cache.jsonl"
            cached_quote = {
                "market_id": USDS_MARKET,
                "borrower": USDS_BORROWER,
                "quote_block": 52501915,
                "head_block": 52501915,
                "quoted_at_utc": "2026-10-12T08:19:37.000000+00:00",
                "quote_status": "quoted",
                "sizing_mode": "full_repay",
                "oracle_price_used": str(10**36),
                "seized_assets_raw": "1000",
                "collateral_raw": "5000",
                "repaid_assets_raw": "900",
                "repaid_shares_raw": "900",
                "quote_out_1x_raw": "1010",
                "quote_out_2x_raw": "2000",
                "loan_token_usd": 1.0,
                "loan_token_decimals": 6,
                "route": ["0x123"],
                "best_venue": "slipstream",
                "best_pools": ["0xabc"],
                "candidate_quotes": [],
                "slipstream_verified": True,
                "amount_in_raw": "1000",
                "amount_in_scope": "G3b sized",
                "amount_out_raw": "1010",
                "market_params": {
                    "loan_token": "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913",
                    "collateral_token": "0x820c137fa70c8691f0e44dc420a5e53c168921dc",
                    "oracle": "0xcf1ec30e7f75856199f96384e6925c4c8efe1566",
                    "irm": "0x46415998764c29ab2a25cbea6254146d50d22687",
                    "lltv": 980000000000000000,
                    "loan_token_symbol": "USDC",
                    "loan_token_decimals": 6,
                    "collateral_token_symbol": "USDS",
                    "collateral_token_decimals": 18,
                },
                "repay_usd": 0.0009,
                "route_depth_usd": 0.002,
                "est_profit_usd": 0.0001,
                "est_profit_usd_signed": 0.0001,
            }
            watchlist_cache_file.write_text(json.dumps(cached_quote) + "\n")

            class ThrowingRpc:
                def __init__(self):
                    self.seq = 0
                def request(self, method, params):
                    raise AssertionError(f"RPC should NOT be called on cache hit! Called: {method}")

            code = scl.candidate_loop(
                observer_file=obs_file,
                offset_file=tmp / "offset.json",
                pricer_cache_file=tmp / "pricer_cache.jsonl",
                candidates_file=candidates_file,
                loop_stats_file=loop_stats_file,
                heartbeat_file=tmp / "heartbeat.json",
                stop_file=tmp / "S0_STOP",
                collateral_registry_file=reg_file,
                pool_cache_file=tmp / "pool_cache.json",
                rpc_log_file=tmp / "rpc_log.json",
                checkpoint_dir=tmp / "cp",
                poll_interval=0.01,
                max_iterations=1,
                rpc_client=ThrowingRpc(),
                watchlist_cache_file=watchlist_cache_file,
            )
            self.assertEqual(code, 0)
            self.assertTrue(candidates_file.is_file())
            candidates = [json.loads(l) for l in candidates_file.read_text(encoding="utf-8").splitlines() if l.strip()]
            self.assertEqual(len(candidates), 1)
            cand = candidates[0]
            self.assertTrue(cand["cache_hit"])
            self.assertIn("latency_ms_from_observer", cand)

            stats = [json.loads(l) for l in loop_stats_file.read_text(encoding="utf-8").splitlines() if l.strip()]
            self.assertEqual(stats[0]["cache_hits"], 1)
            self.assertEqual(stats[0]["cache_misses"], 0)

    def test_watchlist_cache_miss_fallback(self) -> None:
        """Cache miss path: fallback to standard RPC pricer."""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            obs_file = tmp / "positions_liq.jsonl"
            row = json.loads(self.positions_lines[4])
            row["b0_censored"] = False
            obs_file.write_text(json.dumps(row) + "\n")

            candidates_file = tmp / "candidates.jsonl"
            loop_stats_file = tmp / "loop_stats.jsonl"
            reg_file = tmp / "reg.json"
            reg_dict = {
                "schema_version": 2, "chain_id": 8453, "generated_at_utc": "2026-10-12T00:00:00Z",
                "heartbeat_markets_tracked": 5, "runtime_dir": str(tmp), "runtime_market_count": 5,
                "review_status": "pending", "markets": self.reg_rows,
            }
            reg_file.write_text(json.dumps(reg_dict), encoding="utf-8")

            # Route quote mock to simulate fallback pricing
            quotes_route = []
            for l in (FIXTURE_DIR / "route_quotes.head5.jsonl").read_text(encoding="utf-8").splitlines():
                if l.strip():
                    item = json.loads(l)
                    if item.get("market_id") == USDS_MARKET:
                        quotes_route.append(item)

            # Non-matching cache
            watchlist_cache_file = tmp / "watchlist_cache.jsonl"
            watchlist_cache_file.write_text(json.dumps({"market_id": "0x123", "borrower": "0x456"}) + "\n")

            with mock.patch("research.s0_candidate_loop.run_pricer_for_position", return_value=quotes_route) as mock_pricer:
                code = scl.candidate_loop(
                    observer_file=obs_file,
                    offset_file=tmp / "offset.json",
                    pricer_cache_file=tmp / "pricer_cache.jsonl",
                    candidates_file=candidates_file,
                    loop_stats_file=loop_stats_file,
                    heartbeat_file=tmp / "heartbeat.json",
                    stop_file=tmp / "S0_STOP",
                    collateral_registry_file=reg_file,
                    pool_cache_file=tmp / "pool_cache.json",
                    rpc_log_file=tmp / "rpc_log.json",
                    checkpoint_dir=tmp / "cp",
                    poll_interval=0.01,
                    max_iterations=1,
                    watchlist_cache_file=watchlist_cache_file,
                )
                self.assertEqual(code, 0)
                mock_pricer.assert_called_once()

            stats = [json.loads(l) for l in loop_stats_file.read_text(encoding="utf-8").splitlines() if l.strip()]
            self.assertEqual(stats[0]["cache_hits"], 0)
            self.assertEqual(stats[0]["cache_misses"], 1)

    def test_reprice_direction_correct_on_cache_hit(self) -> None:
        """Reprice direction: when oracle price increases, seized collateral scales down inversely."""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            obs_file = tmp / "positions_liq.jsonl"
            row = json.loads(self.positions_lines[4])
            row["b0_censored"] = False
            # New oracle price is doubled
            new_price = 2 * 10**36
            row["oracle_price"] = new_price
            obs_file.write_text(json.dumps(row) + "\n")

            candidates_file = tmp / "candidates.jsonl"
            reg_file = tmp / "reg.json"
            reg_dict = {
                "schema_version": 2, "chain_id": 8453, "generated_at_utc": "2026-10-12T00:00:00Z",
                "heartbeat_markets_tracked": 5, "runtime_dir": str(tmp), "runtime_market_count": 5,
                "review_status": "pending", "markets": self.reg_rows,
            }
            reg_file.write_text(json.dumps(reg_dict), encoding="utf-8")

            watchlist_cache_file = tmp / "watchlist_cache.jsonl"
            cached_quote = {
                "market_id": USDS_MARKET,
                "borrower": USDS_BORROWER,
                "quote_block": 52501915,
                "head_block": 52501915,
                "quoted_at_utc": "2026-10-12T08:19:37.000000+00:00",
                "quote_status": "quoted",
                "sizing_mode": "full_repay",
                "oracle_price_used": str(10**36),
                "seized_assets_raw": "1000",
                "collateral_raw": "5000",
                "repaid_assets_raw": "800",
                "repaid_shares_raw": "800",
                "quote_out_1x_raw": "2000",
                "quote_out_2x_raw": "4000",
                "loan_token_usd": 1.0,
                "loan_token_decimals": 6,
                "route": ["0x123"],
                "best_venue": "slipstream",
                "best_pools": ["0xabc"],
                "candidate_quotes": [],
                "slipstream_verified": True,
                "amount_in_raw": "1000",
                "amount_in_scope": "G3b sized",
                "amount_out_raw": "2000",
                "market_params": {
                    "loan_token": "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913",
                    "collateral_token": "0x820c137fa70c8691f0e44dc420a5e53c168921dc",
                    "oracle": "0xcf1ec30e7f75856199f96384e6925c4c8efe1566",
                    "irm": "0x46415998764c29ab2a25cbea6254146d50d22687",
                    "lltv": 980000000000000000,
                    "loan_token_symbol": "USDC",
                    "loan_token_decimals": 6,
                    "collateral_token_symbol": "USDS",
                    "collateral_token_decimals": 18,
                },
                "repay_usd": 0.0008,
                "route_depth_usd": 0.004,
                "est_profit_usd": 0.0012,
                "est_profit_usd_signed": 0.0012,
            }
            watchlist_cache_file.write_text(json.dumps(cached_quote) + "\n")

            class ThrowingRpc:
                def __init__(self):
                    self.seq = 0
                def request(self, method, params):
                    raise AssertionError(f"RPC should NOT be called! {method}")

            code = scl.candidate_loop(
                observer_file=obs_file,
                offset_file=tmp / "offset.json",
                pricer_cache_file=tmp / "pricer_cache.jsonl",
                candidates_file=candidates_file,
                loop_stats_file=tmp / "loop_stats.jsonl",
                heartbeat_file=tmp / "heartbeat.json",
                stop_file=tmp / "S0_STOP",
                collateral_registry_file=reg_file,
                pool_cache_file=tmp / "pool_cache.json",
                rpc_log_file=tmp / "rpc_log.json",
                checkpoint_dir=tmp / "cp",
                poll_interval=0.01,
                max_iterations=1,
                rpc_client=ThrowingRpc(),
                watchlist_cache_file=watchlist_cache_file,
            )
            self.assertEqual(code, 0)
            candidates = [json.loads(l) for l in candidates_file.read_text(encoding="utf-8").splitlines() if l.strip()]
            self.assertEqual(len(candidates), 1)
            # Old seized 1000 scaled inversely by 2x price -> 500
            self.assertEqual(candidates[0]["amount_in_raw"], "500")

    def test_cache_expired_blocks_misses(self) -> None:
        """Cache expiration: when block age > max_quote_age_blocks, cache misses and falls back."""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            obs_file = tmp / "positions_liq.jsonl"
            row = json.loads(self.positions_lines[4])
            row["b0_censored"] = False
            # Current block is 52501915
            row["first_liq_block_B0"] = 52501915
            obs_file.write_text(json.dumps(row) + "\n")

            reg_file = tmp / "reg.json"
            reg_dict = {
                "schema_version": 2, "chain_id": 8453, "generated_at_utc": "2026-10-12T00:00:00Z",
                "heartbeat_markets_tracked": 5, "runtime_dir": str(tmp), "runtime_market_count": 5,
                "review_status": "pending", "markets": self.reg_rows,
            }
            reg_file.write_text(json.dumps(reg_dict), encoding="utf-8")

            # Quote block is 52501900 (age = 15 blocks > max 5)
            watchlist_cache_file = tmp / "watchlist_cache.jsonl"
            cached_quote = {
                "market_id": USDS_MARKET,
                "borrower": USDS_BORROWER,
                "quote_block": 52501900,
                "quote_status": "quoted",
                "oracle_price_used": str(10**36),
                "seized_assets_raw": "1000",
                "collateral_raw": "5000",
            }
            watchlist_cache_file.write_text(json.dumps(cached_quote) + "\n")

            # Assert fallback is triggered by using ThrowingRpc which must be reached
            class ReachedFallbackRpc:
                def __init__(self):
                    self.reached = False
                    self.seq = 0
                def request(self, method, params):
                    self.reached = True
                    raise GateTrip("Reached fallback pricer as expected")

            fallback_rpc = ReachedFallbackRpc()
            code = scl.candidate_loop(
                observer_file=obs_file,
                offset_file=tmp / "offset.json",
                pricer_cache_file=tmp / "pricer_cache.jsonl",
                candidates_file=tmp / "candidates.jsonl",
                loop_stats_file=tmp / "loop_stats.jsonl",
                heartbeat_file=tmp / "heartbeat.json",
                stop_file=tmp / "S0_STOP",
                collateral_registry_file=reg_file,
                pool_cache_file=tmp / "pool_cache.json",
                rpc_log_file=tmp / "rpc_log.json",
                checkpoint_dir=tmp / "cp",
                poll_interval=0.01,
                max_quote_age_blocks=5,
                max_iterations=1,
                rpc_client=fallback_rpc,
                watchlist_cache_file=watchlist_cache_file,
            )
            # Reached fallback and caught GateTrip -> code 3
            self.assertEqual(code, 3)
            self.assertTrue(fallback_rpc.reached)

    def test_pipeline_shared_gate_same_instance_and_no_concurrency(self) -> None:
        """Assert both candidate loop and watchlist precompute share the EXACT same gate instance and never run concurrently."""
        import threading
        import time

        class ConcurrencyTrackingGate:
            def __init__(self):
                self.lock = threading.Lock()
                self.active = 0
                self.max_active = 0
                self.seq = 0
                self.threads_seen = set()

            def request(self, method: str, params: list) -> str:
                with self.lock:
                    self.active += 1
                    if self.active > self.max_active:
                        self.max_active = self.active
                    if self.active > 1:
                        self.active -= 1
                        raise GateTrip("connection gate concurrency exceeded one")
                    time.sleep(0.005)  # Tiny pause to verify serialization
                    self.seq += 1
                    self.threads_seen.add(threading.current_thread().name)
                    self.active -= 1
                    if method == "eth_blockNumber":
                        return hex(52501915)
                    if method == "eth_getBlockByNumber":
                        return {"timestamp": hex(1791793177)}
                    return "0x0000000000000000000000000000000000000000000000000000000000000001"

        shared_gate = ConcurrencyTrackingGate()

        # Wrap in RoundBudgetedRpc for watchlist path
        watchlist_rpc = scl.wp.RoundBudgetedRpc(shared_gate, max_requests=150)
        candidate_rpc = shared_gate

        # Assert: both paths reference the EXACT same underlying gate instance
        self.assertIs(candidate_rpc, shared_gate)
        self.assertIs(watchlist_rpc.gate, shared_gate)

        # Concurrently fire requests from 2 threads simulating candidate loop fallback + watchlist precompute
        errors = []
        def worker(client, n):
            try:
                for _ in range(n):
                    client.request("eth_call", [1])
            except Exception as e:
                errors.append(e)

        t1 = threading.Thread(target=worker, args=(candidate_rpc, 20), name="CandidateWorker")
        t2 = threading.Thread(target=worker, args=(watchlist_rpc, 20), name="WatchlistWorker")
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        self.assertEqual(len(errors), 0)
        # Assert concurrency NEVER exceeded 1
        self.assertEqual(shared_gate.max_active, 1)
        # Assert calls from both threads were serialized through the shared gate
        self.assertEqual(shared_gate.seq, 40)
        self.assertIn("CandidateWorker", shared_gate.threads_seen)
        self.assertIn("WatchlistWorker", shared_gate.threads_seen)

    def test_pipeline_loop_execution_and_stop_file(self) -> None:
        """Test s0_pipeline_loop runs candidate loop and watchlist precompute in a single process and halts on S0_STOP."""
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            obs_file = tmp / "positions_liq.jsonl"
            obs_file.write_text("\n".join(self.positions_lines[:2]) + "\n")
            reg_file = tmp / "registry.json"
            reg_dict = {
                "schema_version": 2,
                "chain_id": 8453,
                "generated_at_utc": "2026-10-12T00:00:00Z",
                "heartbeat_markets_tracked": 5,
                "runtime_dir": str(tmp),
                "runtime_market_count": 5,
                "review_status": "pending",
                "markets": self.reg_rows,
            }
            reg_file.write_text(json.dumps(reg_dict))
            stop_file = tmp / "S0_STOP"

            class MockApiClient:
                def fetch_watchlist_positions(self, market_ids):
                    return []

            class MockRpc:
                def __init__(self):
                    self.seq = 0
                    self.lock = threading.Lock()
                    self.max_active = 1
                    self.active = 0
                def request(self, method, params):
                    return "0x1"

            shared_gate = MockRpc()
            # Stop file will trigger clean termination of pipeline
            stop_file.touch()

            code = scl.s0_pipeline_loop(
                observer_file=obs_file,
                offset_file=tmp / "offset.json",
                pricer_cache_file=tmp / "pricer_cache.jsonl",
                candidates_file=tmp / "candidates.jsonl",
                loop_stats_file=tmp / "loop_stats.jsonl",
                heartbeat_file=tmp / "heartbeat.json",
                stop_file=stop_file,
                collateral_registry_file=reg_file,
                pool_cache_file=tmp / "pool_cache.json",
                rpc_log_file=tmp / "rpc_log.json",
                checkpoint_dir=tmp / "cp",
                watchlist_cache_file=tmp / "watchlist_cache.jsonl",
                watchlist_heartbeat_file=tmp / "watchlist_heartbeat.json",
                poll_interval=0.01,
                watchlist_interval=0.01,
                shared_gate=shared_gate,
                api_client=MockApiClient(),
                max_iterations=1,
            )
            self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()


class C2PricerShadowingRegressionTests(unittest.TestCase):
    """c2 2026-10-12: registry loop clobbered `mid` → fallback quoted the last registry market; block-only checkpoint."""

    def test_fallback_quotes_position_market_and_checkpoints_per_position(self):
        import json as _json, tempfile
        from pathlib import Path as _P
        from unittest import mock
        from research import s0_candidate_loop as loop
        a = "0x" + "aa" * 32; b = "0x" + "bb" * 32
        def mp(i):
            return {"loan_token": "0x" + "11" * 20, "collateral_token": "0x" + f"{i:02x}" * 20,
                    "oracle": "0x" + "33" * 20, "irm": "0x" + "44" * 20, "lltv": 860000000000000000}
        seen, states = [], []
        with tempfile.TemporaryDirectory() as d:
            d = _P(d); reg = d / "reg.json"
            reg.write_text(_json.dumps({"markets": [{"market_id": a, "market_params": mp(1)},
                                                    {"market_id": b, "market_params": mp(2)}]}))
            def fake_collect(rpc, watch, hints, block):
                states.append(watch[0]["borrower"]); return {"state_block": block, "state_tag": hex(block), "positions": []}
            def fake_quote(producer, rpc, state, symbols, only_markets, *rest):
                seen.append(set(only_markets)); return {"counts": {}, "stop_reason": None}
            with mock.patch.object(loop.pb, "collect_state", side_effect=fake_collect), \
                 mock.patch.object(loop.pb, "quote_positions", side_effect=fake_quote):
                for borrower in ("0x" + "01" * 20, "0x" + "02" * 20):
                    pos = {"market_id": a, "borrower": borrower, "first_liq_block_B0": 100, "hf_at_b0": 0.99}
                    loop.run_pricer_for_position(pos, d / "c.jsonl", d / "pool.json", d / "rpc.json", reg, d / "ck", rpc_client=object())
        self.assertEqual(seen, [{a}, {a}])                      # position's own market, not the last registry row
        self.assertEqual(states, ["0x" + "01" * 20, "0x" + "02" * 20])  # state collected for each position
