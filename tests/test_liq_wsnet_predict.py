"""Comprehensive test suite for bot.liq_wsnet (Predictor, Offline Fixtures, RPC Limiter, Error Evaluation).
Strictly offline: 0 external network requests, 0 keys read, 0 state mutations.
"""

import json
import math
import os
import sys
import unittest

# Ensure repo root is on sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from bot.liq_wsnet.evaluate import evaluate_fixture, run_evaluation_suite
from bot.liq_wsnet.fixtures import (
    FIXTURE_SAMPLE_DRIFT_2,
    FIXTURE_SAMPLE_REVERT_3,
    FIXTURE_SAMPLE_STEP_1,
    LiquidationEventFixture,
    MarketSnapshot,
    OracleObservationSnapshot,
    PositionSnapshot,
    load_fixtures_from_research_data,
    validate_sampling_log_schema,
)
from bot.liq_wsnet.predict import (
    WAD,
    PositionPrediction,
    accrue,
    debt,
    max_borrow,
    predict_frozen_baseline,
    predict_position,
)
from bot.liq_wsnet.rpc_limiter import (
    ExponentialBackoff,
    OfflineFixtureRpcProvider,
    RateLimiterConfig,
    RpcMetricsTracker,
    SharedRpcManager,
    TokenBucketLimiter,
    generate_pending_rpc_commands_manifest,
)


class TestLiquidationPredictor(unittest.TestCase):
    """Tests for core mathematical models and timing prediction logic."""

    def test_discrete_oracle_step_prediction(self):
        """Test exact 0-second error prediction on discrete TWAP window transition (D=1800)."""
        fix = FIXTURE_SAMPLE_STEP_1
        pred = predict_position(
            market=fix.market_snapshot,
            position=fix.position_snapshot,
            oracle=fix.oracle_snapshot,
            eval_block_number=fix.eval_block_number,
            eval_block_hash=fix.eval_block_hash,
            eval_timestamp=fix.eval_timestamp,
        )

        self.assertEqual(pred.trigger_kind, "oracle_step_S0")
        self.assertEqual(pred.S0, 1791523200)
        self.assertEqual(pred.T_star, 1791523200)
        self.assertEqual(pred.time_to_liq_seconds, 64) # 1791523200 - 1791523136
        self.assertEqual(pred.uncertainty["uncertainty_seconds"], 0)
        self.assertFalse(pred.is_liquidatable_now)
        self.assertFalse(pred.oracle_state["oracle_revert"])
        self.assertGreater(pred.liquidatable_amount["max_seizable_usd"], 0)

        # Confirm 0s prediction error against actual historical block timestamp
        error_s = pred.T_star - fix.block_timestamp
        self.assertEqual(error_s, 0)

    def test_continuous_twap_drift_prediction(self):
        """Test continuous drift prediction and verify it captures non-step flip within small uncertainty."""
        fix = FIXTURE_SAMPLE_DRIFT_2
        pred = predict_position(
            market=fix.market_snapshot,
            position=fix.position_snapshot,
            oracle=fix.oracle_snapshot,
            eval_block_number=fix.eval_block_number,
            eval_block_hash=fix.eval_block_hash,
            eval_timestamp=fix.eval_timestamp,
        )

        self.assertIn(pred.trigger_kind, ("interest_or_drift", "liquidatable_now"))
        self.assertIsNotNone(pred.T_star)
        self.assertLessEqual(pred.uncertainty["uncertainty_seconds"], 5)

        # Baseline comparison: frozen-price interest-only model
        frozen_t, status = predict_frozen_baseline(
            market=fix.market_snapshot,
            position=fix.position_snapshot,
            price_frozen=fix.oracle_snapshot.price_now,
            eval_timestamp=fix.eval_timestamp,
        )
        self.assertEqual(status, "ok")
        # Frozen model predicts way in the future (orders of magnitude difference)
        self.assertGreater(frozen_t, pred.T_star)

    def test_oracle_revert_handling(self):
        """Test proper detection and safety reporting when oracle price() reverts."""
        fix = FIXTURE_SAMPLE_REVERT_3
        pred = predict_position(
            market=fix.market_snapshot,
            position=fix.position_snapshot,
            oracle=fix.oracle_snapshot,
            eval_block_number=fix.eval_block_number,
            eval_block_hash=fix.eval_block_hash,
            eval_timestamp=fix.eval_timestamp,
        )

        self.assertEqual(pred.trigger_kind, "oracle_revert")
        self.assertTrue(pred.oracle_state["oracle_revert"])
        self.assertIn("0xefac79d8", pred.oracle_state["oracle_revert_reason"])
        self.assertIsNone(pred.T_star)
        self.assertFalse(pred.is_liquidatable_now)
        self.assertIn("ORACLE_REVERT_ACTIVE", pred.uncertainty["risk_factors"])

    def test_already_liquidatable_position(self):
        """Test position that is already unhealthy at evaluation timestamp."""
        mkt = FIXTURE_SAMPLE_STEP_1.market_snapshot
        pos = PositionSnapshot(
            user="0x9999999999999999999999999999999999999999",
            supply_shares=0,
            borrow_shares=5000000000000000, # Large debt
            collateral=1000000000000000000,  # Small collateral
        )
        oracle = FIXTURE_SAMPLE_STEP_1.oracle_snapshot

        pred = predict_position(
            market=mkt,
            position=pos,
            oracle=oracle,
            eval_block_number=100,
            eval_block_hash="0xabc",
            eval_timestamp=1791523136,
        )

        self.assertEqual(pred.trigger_kind, "liquidatable_now")
        self.assertTrue(pred.is_liquidatable_now)
        self.assertEqual(pred.T_star, 1791523136)
        self.assertEqual(pred.time_to_liq_seconds, 0)
        self.assertGreater(pred.position_metrics["health_ratio_now"], 1.0)

    def test_safe_position_in_horizon(self):
        """Test heavily overcollateralized position remaining safe within forecast horizon."""
        mkt = FIXTURE_SAMPLE_STEP_1.market_snapshot
        pos = PositionSnapshot(
            user="0x8888888888888888888888888888888888888888",
            supply_shares=0,
            borrow_shares=1000000000000,
            collateral=100000000000000000000, # 100 wsNET
        )
        oracle = FIXTURE_SAMPLE_STEP_1.oracle_snapshot

        pred = predict_position(
            market=mkt,
            position=pos,
            oracle=oracle,
            eval_block_number=100,
            eval_block_hash="0xabc",
            eval_timestamp=1791523136,
            horizon_seconds=3600,
        )

        self.assertEqual(pred.trigger_kind, "safe_in_horizon")
        self.assertIsNone(pred.T_star)
        self.assertFalse(pred.is_liquidatable_now)

    def test_json_interface_serialization_contract(self):
        """Verify strict JSON interface contract and required fields."""
        fix = FIXTURE_SAMPLE_STEP_1
        pred = predict_position(
            market=fix.market_snapshot,
            position=fix.position_snapshot,
            oracle=fix.oracle_snapshot,
            eval_block_number=fix.eval_block_number,
            eval_block_hash=fix.eval_block_hash,
            eval_timestamp=fix.eval_timestamp,
        )

        d = pred.to_dict()
        required_keys = [
            "market", "borrower", "input_block_number", "input_block_hash",
            "predict_timestamp", "predict_wall_time", "S0", "last_obs",
            "T_star", "time_to_liq_seconds", "trigger_kind", "is_liquidatable_now",
            "position_metrics", "liquidatable_amount", "oracle_state", "uncertainty"
        ]
        for k in required_keys:
            self.assertIn(k, d, f"Missing required JSON key: {k}")

        json_str = pred.to_json()
        parsed = json.loads(json_str)
        self.assertEqual(parsed["borrower"], fix.borrower)


class TestSamplingSchemaAndEvaluation(unittest.TestCase):
    """Tests for 6h sampling schema validation and historical backtest evaluation."""

    def test_validate_sampling_log_schema(self):
        res = evaluate_fixture(FIXTURE_SAMPLE_STEP_1)
        self.assertTrue(res["schema_valid"], f"Schema validation errors: {res.get('schema_errors')}")
        self.assertEqual(res["error_seconds"], 0)

    def test_sampling_schema_rejection_of_invalid_entry(self):
        invalid_entry = {
            "sample_id": "test",
            "market": "0x123",
            # missing borrower and other fields
            "status_label": "UNKNOWN_STATUS",
        }
        valid, errors = validate_sampling_log_schema(invalid_entry)
        self.assertFalse(valid)
        self.assertGreater(len(errors), 0)

    def test_evaluation_suite_execution(self):
        summary = run_evaluation_suite([FIXTURE_SAMPLE_STEP_1, FIXTURE_SAMPLE_DRIFT_2, FIXTURE_SAMPLE_REVERT_3])
        self.assertEqual(summary["total_fixtures_evaluated"], 3)
        self.assertEqual(summary["discrete_step_events"]["exact_zero_error_count"], 1)
        self.assertEqual(summary["discrete_step_events"]["exact_zero_accuracy_pct"], 100.0)
        self.assertTrue(summary["sampling_schema_validation"]["all_entries_valid"])


class TestRpcLimiterAndBackoff(unittest.TestCase):
    """Tests for rate limiting, exponential backoff, metrics tracking, and offline fixtures."""

    def test_token_bucket_limiter_rate(self):
        limiter = TokenBucketLimiter(target_rps=10.0, max_burst=2)
        # First 2 requests should be instant (burst)
        w1 = limiter.acquire(1.0, block=False)
        w2 = limiter.acquire(1.0, block=False)
        self.assertEqual(w1, 0.0)
        self.assertEqual(w2, 0.0)

        # 3rd request should require waiting or fail when non-blocking
        w3 = limiter.acquire(1.0, block=False)
        self.assertEqual(w3, -1.0)

    def test_exponential_backoff_jitter_bounds(self):
        backoff = ExponentialBackoff(base_delay=1.0, max_delay=16.0)
        for attempt in range(5):
            delay = backoff.compute_delay(attempt)
            nominal = min(16.0, 1.0 * (2 ** attempt))
            self.assertGreaterEqual(delay, nominal * 0.5)
            self.assertLessEqual(delay, min(16.0, nominal * 1.5))

        self.assertTrue(backoff.is_retryable_error(429))
        self.assertTrue(backoff.is_retryable_error(503))
        self.assertFalse(backoff.is_retryable_error(400))

    def test_offline_fixture_rpc_provider_zero_network(self):
        fixture_provider = OfflineFixtureRpcProvider()
        block_resp = fixture_provider.get_block(83906333)
        self.assertIn("number", block_resp)
        self.assertEqual(fixture_provider.metrics.total_calls, 1)

        summary = fixture_provider.metrics.export_summary()
        self.assertEqual(summary["total_calls"], 1)
        self.assertEqual(summary["calls_by_method"]["eth_getBlockByNumber"], 1)

    def test_pending_rpc_commands_manifest_generator(self):
        ops = [
            {"name": "batch_poll_latest", "method": "eth_getBlockByNumber", "estimated_count": 60, "requires_archive": False},
            {"name": "sample_extSloads", "method": "eth_call", "estimated_count": 120, "requires_archive": True},
        ]
        manifest = generate_pending_rpc_commands_manifest(ops)
        self.assertEqual(manifest["total_estimated_requests"], 180)
        self.assertEqual(manifest["default_mode"], "STRICT_OFFLINE")
        self.assertEqual(len(manifest["pending_operations"]), 2)


if __name__ == "__main__":
    unittest.main()
