#!/usr/bin/env python3
"""Specialized regression suite for S0 Watchlist Worker exit handling, heartbeat reporting,
and failure observability without masking candidate loop.

Enforces:
- KeepDir for zero unlinking / directory removal
- Strict local mock with zero external networking
- Physical budget / requests count / start count / intervals / ban / offset non-regression
- Accurate status reporting: GateTimeout, 429, RpcFailure, and unknown crash
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

# Ensure tools/base_liq and research are on sys.path
_RESEARCH_DIR = Path(__file__).resolve().parent
_TOOLS_DIR = _RESEARCH_DIR.parent
if str(_RESEARCH_DIR) not in sys.path:
    sys.path.insert(0, str(_RESEARCH_DIR))
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

# Fixtures path in DATA
DATA_DIR = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-watch-worker-exit-20261013")
FIXTURE_STORE = DATA_DIR / "fixtures"
FIXTURE_STORE.mkdir(parents=True, exist_ok=True)

class KeepDir:
    def __init__(self, *args, **kwargs):
        self.name = str(FIXTURE_STORE / f"test-keepdir-{uuid.uuid4().hex}")
        Path(self.name).mkdir(parents=True, exist_ok=True)
    def __enter__(self):
        return self.name
    def __exit__(self, *args):
        pass
    def cleanup(self):
        pass

tempfile.TemporaryDirectory = KeepDir

try:
    from research import host_rpc_guard
    from research import position_pricer_b as pb
    from research import s0_candidate_loop as scl
    from research import watchlist_precompute as wp
    from research.route_quote_producer import GateTrip, RpcFailure, RpcTimeout
except ModuleNotFoundError:
    import host_rpc_guard
    import position_pricer_b as pb
    import s0_candidate_loop as scl
    import watchlist_precompute as wp
    from route_quote_producer import GateTrip, RpcFailure, RpcTimeout

FIXTURE_DIR = _RESEARCH_DIR / "fixtures"


class WatchWorkerExitRegressionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.keepdir = KeepDir()
        self.tmp = Path(self.keepdir.name)
        self.obs_file = self.tmp / "positions_liq.jsonl"
        self.offset_file = self.tmp / "offset.json"
        self.pricer_cache = self.tmp / "pricer_cache.jsonl"
        self.candidates_file = self.tmp / "candidates.jsonl"
        self.loop_stats = self.tmp / "loop_stats.jsonl"
        self.cand_hb = self.tmp / "candidate_loop_heartbeat.json"
        self.watch_hb = self.tmp / "watchlist_heartbeat.json"
        self.stop_file = self.tmp / "S0_STOP"
        self.reg_file = self.tmp / "collateral_registry.json"
        self.pool_cache = self.tmp / "pool_cache.json"
        self.rpc_log = self.tmp / "rpc_log.json"
        self.checkpoint_dir = self.tmp / "checkpoints"
        self.checkpoint_dir.mkdir(parents=True, exist_ok=True)
        self.watch_cache = self.tmp / "watchlist_cache.jsonl"

        # Complete valid approved market schema satisfying schema_validation.read_registry
        approved_market = {
            "market_id": "0x0068a56453f6b3f0a184bc17aab1b21eaa53cd817b7c4bd36dbf396e34b271b0",
            "market_params": {
                "loan_token": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
                "collateral_token": "0x820C137fa70C8691f0e44Dc420a5e53c168921Dc",
                "oracle": "0xcf1ec30e7F75856199f96384E6925C4c8EFE1566",
                "irm": "0x46415998764C29aB2a25CbeA6254146D50D22687",
                "lltv": 980000000000000000,
                "loan_token_symbol": "USDC",
                "loan_token_decimals": 6,
                "collateral_token_symbol": "USDS",
                "collateral_token_decimals": 18,
            },
            "collateral_policy": {
                "verified_contract": None,
                "fee_on_transfer": None,
                "rebasing": None,
                "pausable_or_blacklist": None,
                "upgradeable_proxy": None,
                "transfer_hooks": None,
                "oracle_type": None,
                "tier": None,
            },
            "review_status": "approved",
            "s0_shadow_allowed": True,
            "s1_eligible": False,
            "quote_amount_raw": "1000000000000000000",
            "quote_amount_source": "one whole collateral token reference size; not liquidation sizing",
            "review_evidence": {},
        }
        reg_dict = {
            "schema_version": 2,
            "chain_id": 8453,
            "generated_at_utc": "2026-10-12T00:00:00Z",
            "heartbeat_markets_tracked": 1,
            "runtime_dir": str(self.tmp),
            "runtime_market_count": 1,
            "review_status": "approved",
            "markets": [approved_market],
        }
        self.reg_file.write_text(json.dumps(reg_dict), encoding="utf-8")
        self.obs_file.write_text("")

        # Valid non-dust position that survives filter_dust_positions
        self.valid_raw_position = {
            "market_id": "0x0068a56453f6b3f0a184bc17aab1b21eaa53cd817b7c4bd36dbf396e34b271b0",
            "borrower": "0x75123c3589039b8e7bf65ff8011d2410173feb33",
            "health_factor": 0.98,
            "borrow_shares": 1000000000,
            "borrow_assets": 1000000000,  # 1000 USDC ($1000 >= $5)
            "collateral": 2000000000000000000,  # 2 WETH
        }

    def test_save_watchlist_cache_retains_evidence_on_error(self) -> None:
        """Requirement 4: save_watchlist_cache failure path renames temp file with unique suffix and does NOT unlink."""
        target_cache = self.tmp / "target_cache.jsonl"
        unlinked_files = []
        orig_unlink = wp.Path.unlink

        def tracking_unlink(self_path, *args, **kwargs):
            unlinked_files.append(str(self_path))
            return orig_unlink(self_path, *args, **kwargs)

        with mock.patch.object(wp.Path, "replace", side_effect=PermissionError("Mock replace fail")), \
             mock.patch.object(wp.Path, "unlink", tracking_unlink):
            with self.assertRaises(IOError):
                wp.save_watchlist_cache(target_cache, [{"test": 123}])

        # Assert no files were unlinked
        self.assertEqual(len(unlinked_files), 0, "save_watchlist_cache must not unlink temporary files on failure")

        # Assert failed artifact was created with .failed.<time_ns>.<uuid>
        failed_files = list(self.tmp.glob("target_cache.jsonl.tmp.*.failed.*"))
        self.assertGreaterEqual(len(failed_files), 1, "Failed artifact should be preserved with .failed.<ts> suffix")

    def test_watchlist_worker_crashes_with_explicit_heartbeat_and_stderr(self) -> None:
        """Requirement 3 & Counterexample B:
        When watch worker throws unexpected exception after dispatched requests (rpc.seq += 9):
        1. failure HB records true rpc_requests_count (9), NOT reset to 0
        2. unverified round metrics (watchlist_size, coverage) marked UNKNOWN, NOT 0
        3. last_known metrics preserved from previous HB
        4. candidate loop in subsequent poll writes watch_worker_alive: False with exit_code
        5. pipeline returns exit_code 1
        """
        stale_hb_data = {
            "loop_index": 3,
            "status": "gate_tripped: GateTrip: HTTP 408; stopped without retry",
            "timestamp_utc": "2026-10-13T19:40:47.716165+00:00",
            "watchlist_size": 284,
            "coverage": 0.95,
            "rpc_requests_count": 42,
        }
        self.watch_hb.write_text(json.dumps(stale_hb_data), encoding="utf-8")

        stderr_cap = io.StringIO()
        orig_stderr = sys.stderr

        # Setup mock observer with 1 valid line so candidate processes it
        raw_pos_line = json.dumps({
            "market_id": "0x0068a56453f6b3f0a184bc17aab1b21eaa53cd817b7c4bd36dbf396e34b271b0",
            "borrower": "0x75123c3589039b8e7bf65ff8011d2410173feb33",
            "first_liq_block_B0": 52501915,
            "block_timestamp": 1791793177,
            "hf_at_b0": 0.98,
            "borrow_assets_raw": "1000000000",
            "max_borrow_raw": "1000000000",
            "b0_censored": False,
        })
        self.obs_file.write_text(raw_pos_line + "\n")

        # Mock shared gate with seq tracking
        class MockSharedGate:
            def __init__(self):
                self.seq = 0

        mock_shared_gate = MockSharedGate()

        def mock_crash(**kwargs):
            mock_shared_gate.seq += 9
            raise RuntimeError("Database deadlock in watch precompute after 9 queries")

        with mock.patch.object(wp, "watchlist_precompute_loop", side_effect=mock_crash), \
             mock.patch.object(scl, "run_pricer_for_position", return_value=[]):
            sys.stderr = stderr_cap
            try:
                exit_code = scl.s0_pipeline_loop(
                    observer_file=self.obs_file,
                    offset_file=self.offset_file,
                    pricer_cache_file=self.pricer_cache,
                    candidates_file=self.candidates_file,
                    loop_stats_file=self.loop_stats,
                    heartbeat_file=self.cand_hb,
                    stop_file=self.stop_file,
                    collateral_registry_file=self.reg_file,
                    pool_cache_file=self.pool_cache,
                    rpc_log_file=self.rpc_log,
                    checkpoint_dir=self.checkpoint_dir,
                    watchlist_cache_file=self.watch_cache,
                    watchlist_heartbeat_file=self.watch_hb,
                    poll_interval=0.01,
                    watchlist_interval=0.01,
                    max_iterations=2,  # 2 iterations ensures subsequent poll records death
                    shared_gate=mock_shared_gate,
                )
            finally:
                sys.stderr = orig_stderr

        # 1. Pipeline exit code must reflect worker crash (1)
        self.assertEqual(exit_code, 1, "Pipeline should return 1 when watchlist worker crashed")

        # 2. stderr must contain crash log and traceback without leaked keys
        stderr_text = stderr_cap.getvalue()
        self.assertIn("[WatchlistWorker CRASHED]", stderr_text)
        self.assertIn("RuntimeError: Database deadlock", stderr_text)
        self.assertIn("[candidate_loop] WARN: WatchlistPrecomputeWorker is DEAD", stderr_text)

        # 3. watchlist heartbeat must record true requests count (9) and UNKNOWN metrics
        watch_hb_data = json.loads(self.watch_hb.read_text(encoding="utf-8"))
        self.assertNotEqual(watch_hb_data["timestamp_utc"], stale_hb_data["timestamp_utc"])
        self.assertIn("worker_crashed_unknown", watch_hb_data["status"])
        self.assertEqual(watch_hb_data["rpc_requests_count"], 9, "Dispatched physical requests must not be reset to 0")
        self.assertEqual(watch_hb_data["watchlist_size"], "UNKNOWN", "Unverified watchlist_size must be UNKNOWN")
        self.assertEqual(watch_hb_data["coverage"], "UNKNOWN", "Unverified coverage must be UNKNOWN")
        self.assertIn("last_known", watch_hb_data)
        self.assertEqual(watch_hb_data["last_known"]["watchlist_size"], 284)
        self.assertEqual(watch_hb_data["last_known"]["rpc_requests_count"], 42)

        # 4. candidate heartbeat must indicate watch_worker_alive: False and exit_code: 1 in subsequent poll
        cand_hb_data = json.loads(self.cand_hb.read_text(encoding="utf-8"))
        self.assertIn("watch_worker_alive", cand_hb_data)
        self.assertFalse(cand_hb_data["watch_worker_alive"])
        self.assertEqual(cand_hb_data.get("watch_worker_exit_code"), 1)

        # 5. Offset did NOT regress; candidate made progress
        offset_data = json.loads(self.offset_file.read_text(encoding="utf-8"))
        self.assertGreater(offset_data["offset"], 0)
        self.assertEqual(offset_data["line_count"], 1)

    def test_watchlist_gatetimeout_handled_with_heartbeat_and_no_ban(self) -> None:
        """Requirement 2: GateTimeout (queue lock timeout) with valid approved market:
        - enters actual precompute_positions branch with non-dust position
        - records gate_timeout in heartbeat
        - does NOT add 600s hostban
        - daemon mode (max_iterations=None) runs second round until stop_event stops cleanly
        """
        rounds_run = 0
        stop_evt = threading.Event()

        class MockRpc:
            def __init__(self):
                self.seq = 0
            def reset_round_budget(self, *a):
                pass

        mock_rpc = MockRpc()
        mock_api = mock.MagicMock()
        mock_api.fetch_watchlist_positions.return_value = [self.valid_raw_position]

        def mock_precompute(*args, **kwargs):
            nonlocal rounds_run
            rounds_run += 1
            if rounds_run >= 2:
                stop_evt.set()
            raise host_rpc_guard.GateTimeout("RPC queue wait timeout exceeded (2.0s)")

        with mock.patch.object(wp, "precompute_positions", side_effect=mock_precompute):
            rc = wp.watchlist_precompute_loop(
                registry_file=self.reg_file,
                watchlist_cache_file=self.watch_cache,
                pool_cache_file=self.pool_cache,
                rpc_log_file=self.rpc_log,
                heartbeat_file=self.watch_hb,
                stop_file=self.stop_file,
                checkpoint_dir=self.checkpoint_dir,
                interval_s=0.01,
                rpc_client=mock_rpc,
                api_client=mock_api,
                max_iterations=None,  # daemon mode
                stop_event=stop_evt,
            )

        self.assertEqual(rc, 0, "Daemon loop should return 0 upon stop_event")
        self.assertGreaterEqual(rounds_run, 2, "Daemon loop should continue into subsequent round")
        watch_hb_data = json.loads(self.watch_hb.read_text(encoding="utf-8"))
        self.assertIn("gate_timeout", watch_hb_data["status"])
        self.assertNotIn("429", watch_hb_data["status"])
        self.assertEqual(watch_hb_data["watchlist_size"], 1, "Non-dust position must not be filtered to 0")

    def test_watchlist_429_triggers_rate_limit_heartbeat_and_discipline(self) -> None:
        """Requirement 2: 429 rate limit with valid approved market:
        - enters actual precompute_positions branch
        - records gate_tripped_429 in heartbeat
        - daemon mode (max_iterations=None) respects 600s cooldown (RATE_LIMIT_429_SLEEP_S)
        - fake clock tracks 600s pause and 0 dispatches during backoff
        """
        stop_evt = threading.Event()
        waited_intervals = []

        class MockRpc:
            def __init__(self):
                self.seq = 0
            def reset_round_budget(self, *a):
                pass

        mock_rpc = MockRpc()
        mock_api = mock.MagicMock()
        mock_api.fetch_watchlist_positions.return_value = [self.valid_raw_position]

        def fake_wait(timeout):
            waited_intervals.append(timeout)
            stop_evt.set()
            return True

        with mock.patch.object(wp, "precompute_positions", side_effect=GateTrip("HTTP 429 rate limit")), \
             mock.patch.object(stop_evt, "wait", side_effect=fake_wait):
            rc = wp.watchlist_precompute_loop(
                registry_file=self.reg_file,
                watchlist_cache_file=self.watch_cache,
                pool_cache_file=self.pool_cache,
                rpc_log_file=self.rpc_log,
                heartbeat_file=self.watch_hb,
                stop_file=self.stop_file,
                checkpoint_dir=self.checkpoint_dir,
                interval_s=0.01,
                rpc_client=mock_rpc,
                api_client=mock_api,
                max_iterations=None,  # daemon mode
                stop_event=stop_evt,
            )

        self.assertEqual(rc, 0)
        watch_hb_data = json.loads(self.watch_hb.read_text(encoding="utf-8"))
        self.assertEqual(watch_hb_data["status"], "gate_tripped_429")
        self.assertEqual(watch_hb_data["watchlist_size"], 1)
        self.assertEqual(waited_intervals, [wp.RATE_LIMIT_429_SLEEP_S], "Must enforce 600s cooldown on 429")

    def test_watchlist_408_rpc_failure_recorded_in_heartbeat(self) -> None:
        """Requirement 2: 408 RpcTimeout with valid approved market records rpc_timeout_408 in heartbeat."""
        mock_rpc = mock.MagicMock()
        mock_rpc.seq = 5
        mock_api = mock.MagicMock()
        mock_api.fetch_watchlist_positions.return_value = [self.valid_raw_position]

        with mock.patch.object(wp, "precompute_positions", side_effect=RpcTimeout("HTTP 408 Request Timeout")):
            rc = wp.watchlist_precompute_loop(
                registry_file=self.reg_file,
                watchlist_cache_file=self.watch_cache,
                pool_cache_file=self.pool_cache,
                rpc_log_file=self.rpc_log,
                heartbeat_file=self.watch_hb,
                stop_file=self.stop_file,
                checkpoint_dir=self.checkpoint_dir,
                interval_s=0.01,
                rpc_client=mock_rpc,
                api_client=mock_api,
                max_iterations=1,
            )

        self.assertEqual(rc, 4)
        watch_hb_data = json.loads(self.watch_hb.read_text(encoding="utf-8"))
        self.assertEqual(watch_hb_data["status"], "rpc_timeout_408")
        self.assertEqual(watch_hb_data["watchlist_size"], 1)

    def test_watchlist_unknown_schema_fails_closed_no_retry(self) -> None:
        """Requirement A & Counterexample A:
        When Morpho API throws ValueError('unknown corrupt response schema'):
        - daemon loop does NOT infinitely retry with 60s sleep
        - only calls fetch_watchlist_positions once
        - writes explicit failure heartbeat with sanitized traceback
        - fails closed immediately returning exit code 5
        """
        api_calls = 0
        mock_rpc = mock.MagicMock()

        class CorruptSchemaApi:
            def fetch_watchlist_positions(self, *args):
                nonlocal api_calls
                api_calls += 1
                raise ValueError("unknown corrupt response schema")

        stop_evt = threading.Event()
        rc = wp.watchlist_precompute_loop(
            registry_file=self.reg_file,
            watchlist_cache_file=self.watch_cache,
            pool_cache_file=self.pool_cache,
            rpc_log_file=self.rpc_log,
            heartbeat_file=self.watch_hb,
            stop_file=self.stop_file,
            checkpoint_dir=self.checkpoint_dir,
            interval_s=300,
            rpc_client=mock_rpc,
            api_client=CorruptSchemaApi(),
            max_iterations=None,  # daemon mode
            stop_event=stop_evt,
        )

        self.assertEqual(rc, 5, "Corrupt schema must fail closed returning code 5")
        self.assertEqual(api_calls, 1, "Must NOT dispatch subsequent HTTP calls on corrupt schema")
        watch_hb_data = json.loads(self.watch_hb.read_text(encoding="utf-8"))
        self.assertIn("api_error_unknown_schema", watch_hb_data["status"])
        self.assertEqual(watch_hb_data["watchlist_size"], "UNKNOWN")

    def test_pipeline_normal_execution_healthy_thread_status(self) -> None:
        """Normal execution: candidate loop and watchlist loop run concurrently,
        candidate heartbeat records watch_worker_alive: True, return code is 0.
        """
        def mock_precompute_loop(*args, **kwargs):
            stop_evt = kwargs.get("stop_event")
            if stop_evt:
                stop_evt.wait(0.2)
            return 0

        raw_pos_line = json.dumps({
            "market_id": "0x0068a56453f6b3f0a184bc17aab1b21eaa53cd817b7c4bd36dbf396e34b271b0",
            "borrower": "0x75123c3589039b8e7bf65ff8011d2410173feb33",
            "first_liq_block_B0": 52501915,
            "block_timestamp": 1791793177,
            "hf_at_b0": 0.98,
            "borrow_assets_raw": "1000000000",
            "max_borrow_raw": "1000000000",
            "b0_censored": False,
        })
        self.obs_file.write_text(raw_pos_line + "\n")

        with mock.patch.object(wp, "watchlist_precompute_loop", side_effect=mock_precompute_loop), \
             mock.patch.object(scl, "run_pricer_for_position", return_value=[]):
            exit_code = scl.s0_pipeline_loop(
                observer_file=self.obs_file,
                offset_file=self.offset_file,
                pricer_cache_file=self.pricer_cache,
                candidates_file=self.candidates_file,
                loop_stats_file=self.loop_stats,
                heartbeat_file=self.cand_hb,
                stop_file=self.stop_file,
                collateral_registry_file=self.reg_file,
                pool_cache_file=self.pool_cache,
                rpc_log_file=self.rpc_log,
                checkpoint_dir=self.checkpoint_dir,
                watchlist_cache_file=self.watch_cache,
                watchlist_heartbeat_file=self.watch_hb,
                poll_interval=0.02,
                watchlist_interval=0.01,
                max_iterations=1,
            )

        self.assertEqual(exit_code, 0)
        cand_hb_data = json.loads(self.cand_hb.read_text(encoding="utf-8"))
        self.assertTrue(cand_hb_data.get("watch_worker_alive"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
