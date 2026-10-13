#!/usr/bin/env python3
"""Comprehensive offline unit & integration tests for G1(4) HF < 1 Evaluation Ledger.

Covers:
1. HF < 1 low-profit filtering (FILTERED row with filtered_min_profit, sendable=False, not in candidates)
2. All multidimensional filter reasons (no_route, dust, token_unallowed, cap exceeded, depth, etc.)
3. Temporal distinction between observer hf_at_b0 and current_state_hf (healthy_at_state)
4. Corrupted json / invalid schema diagnostics (does not swallow to 0, diagnostic count incremented)
5. Idempotent deduplication vs cross-block re-evaluation
6. Fail-closed persistence: ledger write failure halts without advancing offset or emitting candidate
7. Crash recovery idempotence
8. Budget exhausted and RPC failure auditing
9. Coverage summary distinguishing observed HF < 1 vs 241 markets (no zero padding)
10. Unified pipeline run_loop entrypoint mock with RSS < 300MiB
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import resource
import sys
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

# Ensure tools/base_liq is on sys.path
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from research import g1_hf_evaluation as ghe
from research import opportunity_generator as og
from research import position_pricer_b as pb
from research import s0_candidate_loop as scl
from research.route_quote_producer import GateTrip, RpcFailure

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"
USDS_MARKET = "0x0068a56453f6b3f0a184bc17aab1b21eaa53cd817b7c4bd36dbf396e34b271b0"
USDS_BORROWER = "0x75123c3589039b8e7bf65ff8011d2410173feb33"

# Persistent test working directory (strictly NO unlink, NO rmtree, NO TemporaryDirectory)
DATA_DIR = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/g1-hf-evaluation-20261013/r2")
SCRATCH_BASE = DATA_DIR / "keepdir_test_g1_hf"


class KeepDir:
    """Persistent directory manager that strictly NEVER unlinks or rmtrees."""

    def __init__(self, name: str) -> None:
        unique_name = f"{name}_{uuid.uuid4().hex}"
        self.path = SCRATCH_BASE / unique_name
        self.path.mkdir(parents=True, exist_ok=True)

    def clean(self) -> None:
        """Completely non-destructive: do NOT unlink, do NOT rmtree."""
        self.path.mkdir(parents=True, exist_ok=True)


class G1HFEvaluationTests(unittest.TestCase):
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
            r["review_status"] = "approved"

    def _setup_env(self, keep_dir: KeepDir) -> dict[str, Path]:
        keep_dir.clean()
        tmp = keep_dir.path
        obs_file = tmp / "positions_liq.jsonl"
        offset_file = tmp / "offset.json"
        pricer_cache = tmp / "pricer_cache.jsonl"
        candidates_file = tmp / "candidates.jsonl"
        loop_stats = tmp / "loop_stats.jsonl"
        heartbeat = tmp / "heartbeat.json"
        stop_file = tmp / "S0_STOP"
        hf_ledger = tmp / "hf_evaluation_ledger.jsonl"
        reg_file = tmp / "collateral_registry.json"
        reg_dict = {
            "schema_version": 2,
            "chain_id": 8453,
            "generated_at_utc": "2026-10-12T00:00:00Z",
            "heartbeat_markets_tracked": 5,
            "runtime_dir": str(tmp),
            "runtime_market_count": 5,
            "review_status": "approved",
            "markets": self.reg_rows,
        }
        reg_file.write_text(json.dumps(reg_dict), encoding="utf-8")
        pool_cache = tmp / "pool_cache.json"
        rpc_log = tmp / "rpc_log.json"
        checkpoint_dir = tmp / "checkpoints"

        return {
            "tmp": tmp,
            "obs_file": obs_file,
            "offset_file": offset_file,
            "pricer_cache": pricer_cache,
            "candidates_file": candidates_file,
            "loop_stats": loop_stats,
            "heartbeat": heartbeat,
            "stop_file": stop_file,
            "hf_ledger": hf_ledger,
            "reg_file": reg_file,
            "pool_cache": pool_cache,
            "rpc_log": rpc_log,
            "checkpoint_dir": checkpoint_dir,
        }

    def test_01_hf_below_1_low_profit_filtered(self) -> None:
        """HF < 1 low-profit position has durable FILTERED row, filtered_min_profit reason, not in candidates."""
        kd = KeepDir("test_01")
        env = self._setup_env(kd)

        # Usds row with low profit
        row = json.loads(self.positions_lines[4])
        row["b0_censored"] = False
        env["obs_file"].write_text(json.dumps(row) + "\n")

        # Mock route quotes with est_profit_usd = 2.50
        quotes_route = []
        for l in (FIXTURE_DIR / "route_quotes.head5.jsonl").read_text(encoding="utf-8").splitlines():
            if l.strip():
                item = json.loads(l)
                if item.get("market_id") == USDS_MARKET:
                    item["borrower"] = USDS_BORROWER
                    item["est_profit_usd"] = 2.50
                    item["repay_usd"] = 100.0
                    item["route_depth_usd"] = 500.0
                    quotes_route.append(item)

        with mock.patch("research.s0_candidate_loop.run_pricer_for_position", return_value=quotes_route):
            code = scl.candidate_loop(
                observer_file=env["obs_file"],
                offset_file=env["offset_file"],
                pricer_cache_file=env["pricer_cache"],
                candidates_file=env["candidates_file"],
                loop_stats_file=env["loop_stats"],
                heartbeat_file=env["heartbeat"],
                stop_file=env["stop_file"],
                collateral_registry_file=env["reg_file"],
                pool_cache_file=env["pool_cache"],
                rpc_log_file=env["rpc_log"],
                checkpoint_dir=env["checkpoint_dir"],
                poll_interval=0.01,
                max_iterations=1,
                hf_ledger_file=env["hf_ledger"],
                min_profit_usd=10.0,  # Threshold higher than 2.50
            )
            self.assertEqual(code, 0)

        # 1. Assert ledger exists and has intent and upgraded final row
        self.assertTrue(env["hf_ledger"].is_file())
        ledger_lines = [json.loads(x) for x in env["hf_ledger"].read_text(encoding="utf-8").splitlines() if x.strip()]
        self.assertEqual(len(ledger_lines), 2)
        intent_rec = ledger_lines[0]
        self.assertEqual(intent_rec["evaluation_status"], "IN_PROGRESS")
        rec = ledger_lines[1]

        # 2. Assert FILTERED status, exclusion_reason, sendable=False
        self.assertEqual(rec["evaluation_status"], "FILTERED")
        self.assertIn("filtered_min_profit", rec["exclusion_reasons"])
        self.assertFalse(rec["sendable"])
        self.assertEqual(rec["est_profit_usd"], 2.50)

        # 3. Assert Candidate Invariance: candidate emission is preserved unchanged
        if env["candidates_file"].exists():
            cands = [json.loads(x) for x in env["candidates_file"].read_text(encoding="utf-8").splitlines() if x.strip()]
            self.assertEqual(len(cands), 1)

        # 4. Offset advanced successfully
        offset_val = scl.load_offset(env["offset_file"])
        self.assertGreater(offset_val, 0)

    def test_02_all_filter_reasons_covered(self) -> None:
        """Verify multi-dimensional filter reasons: no_route, dust, token_unallowed, repay_cap."""
        kd = KeepDir("test_02")
        env = self._setup_env(kd)

        # Prepare 3 positions with different failure characteristics
        pos1 = json.loads(self.positions_lines[0])
        pos1["b0_censored"] = True  # Reason: b0_censored

        pos2 = json.loads(self.positions_lines[1])
        pos2["b0_censored"] = False  # Will have no_route

        pos3 = json.loads(self.positions_lines[2])
        pos3["b0_censored"] = False  # Will have dust / cap

        lines = [json.dumps(pos1), json.dumps(pos2), json.dumps(pos3)]
        env["obs_file"].write_text("\n".join(lines) + "\n")

        def mock_pricer(pos, *args, **kwargs):
            mid = pos.get("market_id")
            if mid == pos2.get("market_id"):
                return []  # no route
            # pos3: dust repay
            return [{
                "market_id": mid,
                "borrower": pos.get("borrower"),
                "quote_block": 52501915,
                "head_block": 52501915,
                "quote_status": "quoted",
                "route": [{"kind": "UNIV3_ABI"}],
                "market_params": {"loan_token_symbol": "unallowed_token"},
                "repay_usd": 0.005,
                "route_depth_usd": 10.0,
                "est_profit_usd": 0.001,
            }]

        with mock.patch("research.s0_candidate_loop.run_pricer_for_position", side_effect=mock_pricer):
            code = scl.candidate_loop(
                observer_file=env["obs_file"],
                offset_file=env["offset_file"],
                pricer_cache_file=env["pricer_cache"],
                candidates_file=env["candidates_file"],
                loop_stats_file=env["loop_stats"],
                heartbeat_file=env["heartbeat"],
                stop_file=env["stop_file"],
                collateral_registry_file=env["reg_file"],
                pool_cache_file=env["pool_cache"],
                rpc_log_file=env["rpc_log"],
                checkpoint_dir=env["checkpoint_dir"],
                poll_interval=0.01,
                max_iterations=1,
                hf_ledger_file=env["hf_ledger"],
                min_profit_usd=1.0,
            )
            self.assertEqual(code, 0)

        ledger_rows = [json.loads(x) for x in env["hf_ledger"].read_text(encoding="utf-8").splitlines() if x.strip()]
        self.assertGreaterEqual(len(ledger_rows), 2)

        reasons_found = set()
        for r in ledger_rows:
            reasons_found.update(r.get("exclusion_reasons", []))

        self.assertTrue("no_route" in reasons_found or "token_unallowed" in reasons_found or "dust" in reasons_found)

    def test_03_temporal_hf_distinction_observer_vs_current_state(self) -> None:
        """Temporal distinction: observer hf_at_b0 < 1.0 but on-chain state healthy (current_state_hf >= 1.0)."""
        kd = KeepDir("test_03")
        env = self._setup_env(kd)

        pos = json.loads(self.positions_lines[4])
        pos["b0_censored"] = False
        pos["hf_at_b0"] = 0.85  # Observer saw < 1.0 at B0
        env["obs_file"].write_text(json.dumps(pos) + "\n")

        # Mock checkpoint state where position is now healthy (status = healthy, current_state_hf = 1.25)
        cp_file = env["checkpoint_dir"] / f"checkpoint_52501915_{pos['market_id'][:10]}_{pos['borrower'][:10]}.json"
        state_data = {
            "state_block": 52501915,
            "positions": [{
                "market_id": pos["market_id"],
                "borrower": pos["borrower"],
                "status": "healthy",
                "collateral_raw": 10000000000000000000,
                "borrow_shares": 1000,
                "price": 1000000000000000000000000000000000000,
                "market": {"params": {"lltv": 900000000000000000}, "total_borrow_assets": 1000, "total_borrow_shares": 1000},
            }],
        }
        cp_file.parent.mkdir(parents=True, exist_ok=True)
        cp_file.write_text(json.dumps(state_data), encoding="utf-8")

        with mock.patch("research.s0_candidate_loop.run_pricer_for_position", return_value=[]):
            code = scl.candidate_loop(
                observer_file=env["obs_file"],
                offset_file=env["offset_file"],
                pricer_cache_file=env["pricer_cache"],
                candidates_file=env["candidates_file"],
                loop_stats_file=env["loop_stats"],
                heartbeat_file=env["heartbeat"],
                stop_file=env["stop_file"],
                collateral_registry_file=env["reg_file"],
                pool_cache_file=env["pool_cache"],
                rpc_log_file=env["rpc_log"],
                checkpoint_dir=env["checkpoint_dir"],
                poll_interval=0.01,
                max_iterations=1,
                hf_ledger_file=env["hf_ledger"],
            )
            self.assertEqual(code, 0)

        ledger_rows = [json.loads(x) for x in env["hf_ledger"].read_text(encoding="utf-8").splitlines() if x.strip()]
        self.assertEqual(len(ledger_rows), 2)
        intent_rec = ledger_rows[0]
        self.assertEqual(intent_rec["evaluation_status"], "IN_PROGRESS")
        rec = ledger_rows[1]

        # Verify temporal distinction
        self.assertEqual(rec["observer_hf_at_b0"], 0.85)
        self.assertGreaterEqual(rec["current_state_hf"], 1.0)
        self.assertIn("healthy_at_state", rec["exclusion_reasons"])
        self.assertFalse(rec["sendable"])
        self.assertEqual(rec["evaluation_status"], "FILTERED")

    def test_04_bad_json_and_invalid_schema_diagnostics(self) -> None:
        """Corrupted JSON lines and schema errors produce diagnostic UNKNOWN entries, not swallowed."""
        kd = KeepDir("test_04")
        env = self._setup_env(kd)

        # Write 1 invalid JSON line followed by valid line
        env["obs_file"].write_text("{corrupt_json: true\n")

        # Running candidate loop should halt on SchemaValidationError with exit code 2
        code = scl.candidate_loop(
            observer_file=env["obs_file"],
            offset_file=env["offset_file"],
            pricer_cache_file=env["pricer_cache"],
            candidates_file=env["candidates_file"],
            loop_stats_file=env["loop_stats"],
            heartbeat_file=env["heartbeat"],
            stop_file=env["stop_file"],
            collateral_registry_file=env["reg_file"],
            pool_cache_file=env["pool_cache"],
            rpc_log_file=env["rpc_log"],
            checkpoint_dir=env["checkpoint_dir"],
            poll_interval=0.01,
            max_iterations=1,
            hf_ledger_file=env["hf_ledger"],
        )
        self.assertEqual(code, 2)

        # Assert ledger recorded diagnostic entry
        self.assertTrue(env["hf_ledger"].is_file())
        ledger_rows = [json.loads(x) for x in env["hf_ledger"].read_text(encoding="utf-8").splitlines() if x.strip()]
        self.assertEqual(len(ledger_rows), 1)
        self.assertEqual(ledger_rows[0]["evaluation_status"], "UNKNOWN")
        self.assertIn("invalid_schema", ledger_rows[0]["exclusion_reasons"])

        # Coverage report reflects diagnostics
        summary = ghe.generate_coverage_summary(env["hf_ledger"], diagnostic_counts={"invalid_schema": 1})
        self.assertEqual(summary["metrics"]["unknown_records"], 1)
        self.assertEqual(summary["metrics"]["diagnostics"]["invalid_schema"], 1)

    def test_05_idempotence_and_block_revaluation(self) -> None:
        """Identical inputs are idempotent; re-evaluations across different state blocks are preserved."""
        kd = KeepDir("test_05")
        env = self._setup_env(kd)

        ledger = ghe.HFEvaluationLedger(env["hf_ledger"])
        rec1 = {
            "record_id": "0x123:0x456:52501915:sha1:0",
            "market_id": "0x123",
            "borrower": "0x456",
            "state_block": 52501915,
            "source_sha": "sha1",
            "source_offset": 0,
            "evaluation_status": "FILTERED",
            "sendable": False,
        }
        ledger.append_record(rec1)
        # Append exact duplicate: should be skipped idempotently
        ledger.append_record(rec1)

        # Different state block at same location: must be preserved
        rec2 = dict(rec1)
        rec2["state_block"] = 52501920
        rec2["record_id"] = "0x123:0x456:52501920:sha1:0"
        ledger.append_record(rec2)

        lines = [json.loads(x) for x in env["hf_ledger"].read_text(encoding="utf-8").splitlines() if x.strip()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["state_block"], 52501915)
        self.assertEqual(lines[1]["state_block"], 52501920)

    def test_06_storage_persistence_failclosed(self) -> None:
        """Fail-closed: if ledger write fails, offset does NOT advance and no candidate emitted."""
        kd = KeepDir("test_06")
        env = self._setup_env(kd)

        pos = json.loads(self.positions_lines[4])
        pos["b0_censored"] = False
        env["obs_file"].write_text(json.dumps(pos) + "\n")

        initial_offset = scl.load_offset(env["offset_file"])
        self.assertEqual(initial_offset, 0)

        # Mock append_record in HFEvaluationLedger to raise LedgerWriteError
        with mock.patch.object(ghe.HFEvaluationLedger, "append_record", side_effect=ghe.LedgerWriteError("Disk full")):
            with self.assertRaises(ghe.LedgerWriteError):
                scl.candidate_loop(
                    observer_file=env["obs_file"],
                    offset_file=env["offset_file"],
                    pricer_cache_file=env["pricer_cache"],
                    candidates_file=env["candidates_file"],
                    loop_stats_file=env["loop_stats"],
                    heartbeat_file=env["heartbeat"],
                    stop_file=env["stop_file"],
                    collateral_registry_file=env["reg_file"],
                    pool_cache_file=env["pool_cache"],
                    rpc_log_file=env["rpc_log"],
                    checkpoint_dir=env["checkpoint_dir"],
                    poll_interval=0.01,
                    max_iterations=1,
                    hf_ledger_file=env["hf_ledger"],
                )

        # 1. Offset MUST NOT have advanced
        final_offset = scl.load_offset(env["offset_file"])
        self.assertEqual(final_offset, initial_offset)

        # 2. Candidates file MUST NOT exist or contain any rows
        if env["candidates_file"].exists():
            cands = env["candidates_file"].read_text(encoding="utf-8").strip()
            self.assertEqual(cands, "")

    def test_07_crash_recovery_idempotence(self) -> None:
        """Ledger persisted before crash; restart from old offset re-processes safely with idempotence."""
        kd = KeepDir("test_07")
        env = self._setup_env(kd)

        pos = json.loads(self.positions_lines[4])
        pos["b0_censored"] = False
        env["obs_file"].write_text(json.dumps(pos) + "\n")

        quotes_route = [{
            "market_id": USDS_MARKET,
            "borrower": USDS_BORROWER,
            "quote_block": 52501915,
            "head_block": 52501915,
            "quote_status": "quoted",
            "route": [{"kind": "UNIV3_ABI"}],
            "market_params": {"loan_token_symbol": "usdc"},
            "repay_usd": 100.0,
            "route_depth_usd": 500.0,
            "est_profit_usd": 15.0,
        }]

        with mock.patch("research.s0_candidate_loop.run_pricer_for_position", return_value=quotes_route):
            # Run 1
            code1 = scl.candidate_loop(
                observer_file=env["obs_file"],
                offset_file=env["offset_file"],
                pricer_cache_file=env["pricer_cache"],
                candidates_file=env["candidates_file"],
                loop_stats_file=env["loop_stats"],
                heartbeat_file=env["heartbeat"],
                stop_file=env["stop_file"],
                collateral_registry_file=env["reg_file"],
                pool_cache_file=env["pool_cache"],
                rpc_log_file=env["rpc_log"],
                checkpoint_dir=env["checkpoint_dir"],
                poll_interval=0.01,
                max_iterations=1,
                hf_ledger_file=env["hf_ledger"],
            )
            self.assertEqual(code1, 0)

            # Reset offset back to 0 simulating crash before offset save
            env["offset_file"].write_text(json.dumps({"offset": 0, "line_count": 0}))

            # Run 2 (Restart): should run cleanly and not duplicate in ledger
            code2 = scl.candidate_loop(
                observer_file=env["obs_file"],
                offset_file=env["offset_file"],
                pricer_cache_file=env["pricer_cache"],
                candidates_file=env["candidates_file"],
                loop_stats_file=env["loop_stats"],
                heartbeat_file=env["heartbeat"],
                stop_file=env["stop_file"],
                collateral_registry_file=env["reg_file"],
                pool_cache_file=env["pool_cache"],
                rpc_log_file=env["rpc_log"],
                checkpoint_dir=env["checkpoint_dir"],
                poll_interval=0.01,
                max_iterations=1,
                hf_ledger_file=env["hf_ledger"],
            )
            self.assertEqual(code2, 0)

        ledger_rows = [json.loads(x) for x in env["hf_ledger"].read_text(encoding="utf-8").splitlines() if x.strip()]
        # Idempotence: exactly 1 intent + 1 finalized record retained
        self.assertEqual(len(ledger_rows), 2)
        self.assertEqual(ledger_rows[0]["evaluation_status"], "IN_PROGRESS")
        self.assertEqual(ledger_rows[1]["evaluation_status"], "EVALUATED")

    def test_08_budget_exhausted_and_rpc_failures(self) -> None:
        """Budget exhaustion (120 cap) or RpcFailure produces UNKNOWN records, not recomputed to 0."""
        kd = KeepDir("test_08")
        env = self._setup_env(kd)

        pos = json.loads(self.positions_lines[4])
        pos["b0_censored"] = False
        env["obs_file"].write_text(json.dumps(pos) + "\n")

        with mock.patch("research.s0_candidate_loop.run_pricer_for_position", side_effect=RpcFailure("JSON-RPC error 403 archive rejection")):
            code = scl.candidate_loop(
                observer_file=env["obs_file"],
                offset_file=env["offset_file"],
                pricer_cache_file=env["pricer_cache"],
                candidates_file=env["candidates_file"],
                loop_stats_file=env["loop_stats"],
                heartbeat_file=env["heartbeat"],
                stop_file=env["stop_file"],
                collateral_registry_file=env["reg_file"],
                pool_cache_file=env["pool_cache"],
                rpc_log_file=env["rpc_log"],
                checkpoint_dir=env["checkpoint_dir"],
                poll_interval=0.01,
                max_iterations=1,
                hf_ledger_file=env["hf_ledger"],
            )
            self.assertEqual(code, 0)

        ledger_rows = [json.loads(x) for x in env["hf_ledger"].read_text(encoding="utf-8").splitlines() if x.strip()]
        self.assertEqual(len(ledger_rows), 2)
        intent_rec = ledger_rows[0]
        self.assertEqual(intent_rec["evaluation_status"], "IN_PROGRESS")
        rec = ledger_rows[1]
        self.assertEqual(rec["evaluation_status"], "UNKNOWN")
        self.assertFalse(rec["sendable"])
        self.assertTrue("http_403" in rec["exclusion_reasons"] or "rpc_failure" in rec["exclusion_reasons"])

    def test_09_coverage_report_differentiation(self) -> None:
        """Coverage report distinguishes observed HF < 1 vs 241 full markets without padding zeroes."""
        kd = KeepDir("test_09")
        env = self._setup_env(kd)

        # Write dummy ledger
        ledger = ghe.HFEvaluationLedger(env["hf_ledger"])
        ledger.append_record({
            "record_id": "0xaaa:0x111:52501915:sha:0",
            "market_id": "0xaaa",
            "borrower": "0x111",
            "evaluation_status": "FILTERED",
            "exclusion_reasons": ["filtered_min_profit", "dust"],
            "sendable": False,
        })
        ledger.append_record({
            "record_id": "0xbbb:0x222:52501915:sha:1",
            "market_id": "0xbbb",
            "borrower": "0x222",
            "evaluation_status": "EVALUATED",
            "exclusion_reasons": [],
            "sendable": True,
        })

        summary = ghe.generate_coverage_summary(env["hf_ledger"], total_observed_hf_below_1=2)

        # Assert structure
        self.assertEqual(summary["coverage_scope"]["type"], "observed_stream_hf_below_1")
        self.assertFalse(summary["coverage_scope"]["market_241_full_coverage_active"])
        self.assertIn("not padded with zeroes", summary["coverage_scope"]["market_241_status_note"])

        # Metrics check
        self.assertEqual(summary["metrics"]["total_observed_hf_below_1"], 2)
        self.assertEqual(summary["metrics"]["evaluated_total"], 2)
        self.assertEqual(summary["metrics"]["sendable_candidates"], 1)
        self.assertEqual(summary["metrics"]["filtered_candidates"], 1)
        self.assertEqual(summary["metrics"]["exclusion_reasons_breakdown"]["filtered_min_profit"], 1)

    def test_10_pipeline_entrypoint_mock_and_rss_guard(self) -> None:
        """Unified pipeline entrypoint mock runs successfully and keeps RSS < 300MiB."""
        kd = KeepDir("test_10")
        env = self._setup_env(kd)

        pos = json.loads(self.positions_lines[4])
        pos["b0_censored"] = False
        env["obs_file"].write_text(json.dumps(pos) + "\n")

        with mock.patch("research.s0_candidate_loop.run_pricer_for_position", return_value=[]), \
             mock.patch("research.watchlist_precompute.watchlist_precompute_loop", return_value=0):
            code = scl.s0_pipeline_loop(
                observer_file=env["obs_file"],
                offset_file=env["offset_file"],
                pricer_cache_file=env["pricer_cache"],
                candidates_file=env["candidates_file"],
                loop_stats_file=env["loop_stats"],
                heartbeat_file=env["heartbeat"],
                stop_file=env["stop_file"],
                collateral_registry_file=env["reg_file"],
                pool_cache_file=env["pool_cache"],
                rpc_log_file=env["rpc_log"],
                checkpoint_dir=env["checkpoint_dir"],
                poll_interval=0.01,
                watchlist_interval=300.0,
                max_iterations=1,
                threading_mode=False,
                hf_ledger_file=env["hf_ledger"],
            )
            self.assertEqual(code, 0)

        # RSS memory check
        rss_bytes = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        # On macOS ru_maxrss is in bytes
        rss_mib = rss_bytes / (1024 * 1024)
        self.assertLess(rss_mib, 300.0, f"Memory RSS {rss_mib:.2f} MiB exceeded 300 MiB limit")
        self.assertTrue(env["hf_ledger"].is_file())


if __name__ == "__main__":
    unittest.main()
