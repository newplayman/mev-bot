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
        with tempfile.TemporaryDirectory() as td:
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


if __name__ == "__main__":
    unittest.main()
