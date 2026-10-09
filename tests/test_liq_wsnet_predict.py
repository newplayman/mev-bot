"""Comprehensive unit and anti-falsification regression tests for wsNET liquidation predictor.
STRICT TEST REQUIREMENTS:
1. Detect and reject future state leakage (causality inversion).
2. Detect and reject fake block hashes (e.g. 0x{B:064x} or 0x1111...).
3. Detect missing B-600 input state and strictly report INSUFFICIENT_HISTORICAL_SNAPSHOT / UNKNOWN.
4. Verify absolute absence of fabricated linear drift slopes (-0.000005) or frozen-price assumptions.
5. Verify exact pure-integer Morpho Taylor compounding interest (wTaylorCompounded), zero float exp.
6. Verify oracle reverts yield NO_PREDICTION and empty top[] in T8 schema.
7. Verify full compatibility with timer.py's T8 top[] schema and eligible_events parser.
8. Verify shared RPC rate limiter enforces strict single-token capacity (max_burst = 1.0, NO BURSTS).
9. Verify all unit fixtures are strictly labeled SYNTHETIC_UNIT_ONLY.
10. Verify previous falsified 11/11 metrics are explicitly flagged as REJECTED_PREVIOUS_METRICS.
"""

import os
from dataclasses import replace
import pytest

from bot.liq_wsnet.fixtures import (
    FIXTURE_SYNTHETIC_REVERT,
    FIXTURE_SYNTHETIC_STEP,
    REJECTED_PREVIOUS_METRICS,
    REQUIRED_SAMPLING_FIELDS,
    SYNTHETIC_UNIT_FIXTURES,
    attempt_historical_replay,
    inspect_historical_research_log,
    validate_block_hash,
    validate_sampling_log_schema,
)
from bot.liq_wsnet.predict import (
    WAD,
    MarketSnapshot,
    OracleObservationSnapshot,
    OraclePriceTrajectory,
    FuturePricePoint,
    PositionSnapshot,
    accrue_morpho,
    debt,
    format_t8_predictions_row,
    max_borrow,
    muldiv_up,
    predict_position,
    w_mul_down,
    w_taylor_compounded,
)
from bot.liq_wsnet.rpc_limiter import (
    MultiProcessTokenBucketLimiter,
    OfflineRpcClient,
    RateLimiterConfig,
)


def test_morpho_exact_integer_taylor_interest():
    """Verify Morpho Blue integer Taylor series (wTaylorCompounded):
    - Pure integer operations, zero float exp.
    - Zero elapsed time -> zero interest.
    - Matches 1st, 2nd, and 3rd order terms in WAD.
    """
    rate_wad = 3850000000 # ~12.14% APR in WAD
    assert w_taylor_compounded(rate_wad, 0) == 0
    assert w_taylor_compounded(0, 3600) == 0

    elapsed = 1800
    expected_x = rate_wad * elapsed
    expected_x2 = (expected_x * expected_x) // WAD
    expected_x3 = (expected_x2 * expected_x) // WAD
    expected_interest = expected_x + (expected_x2 // 2) + (expected_x3 // 6)

    actual_interest = w_taylor_compounded(rate_wad, elapsed)
    assert actual_interest == expected_interest
    assert isinstance(actual_interest, int)

    # Monotonicity test: longer elapsed strictly increases interest
    assert w_taylor_compounded(rate_wad, 3600) > actual_interest


def test_morpho_accrue_pure_integer():
    """Verify accrue_morpho updates market borrow assets using pure integer MathLib math."""
    mkt = MarketSnapshot(
        market_id="0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589",
        total_supply_assets=1000000000,
        total_supply_shares=1000000000,
        total_borrow_assets=500000000,
        total_borrow_shares=450000000,
        last_update=1000,
        fee=0,
        lltv=625000000000000000,
        borrow_rate_per_sec=3850000000,
    )

    accrued = accrue_morpho(mkt, mkt.borrow_rate_per_sec, 1000 + 1800)
    assert accrued.last_update == 2800
    assert accrued.total_borrow_assets > mkt.total_borrow_assets
    assert isinstance(accrued.total_borrow_assets, int)
    assert accrued.total_borrow_shares == mkt.total_borrow_shares


def test_no_random_or_fabricated_drift():
    """Verify an unobserved price beyond the last quote is unknown."""
    t0 = 1000
    S0 = 2800
    p_now = 800000000000000000000000000
    p_s0 = 750000000000000000000000000

    traj = OraclePriceTrajectory(t0=t0, S0=S0, price_now=p_now, price_S0=p_s0)

    # Beyond S0 there is no sampled point, so it cannot be frozen or extrapolated.
    p_at_s0 = traj.price_at(S0)
    p_at_s0_plus_100 = traj.price_at(S0 + 100)
    p_at_s0_plus_1000 = traj.price_at(S0 + 1000)

    assert p_at_s0 == p_s0
    assert p_at_s0_plus_100 is None
    assert p_at_s0_plus_1000 is None


def test_fake_block_hash_rejection():
    """Verify validate_block_hash strictly catches and rejects forged or dummy block hashes."""
    block_num = 83906333
    
    # 1. Trivial block number hex padding (0x000...{B})
    trivial_hash = f"0x{block_num:064x}"
    is_ok, reason = validate_block_hash(block_num, trivial_hash)
    assert not is_ok
    assert reason == "FORGED_HASH_PADDED_BLOCK_NUMBER"

    # 2. Repeated dummy chars (0x1111...)
    dummy_hash = "0x" + "1" * 64
    is_ok, reason = validate_block_hash(block_num, dummy_hash)
    assert not is_ok
    assert reason == "FORGED_HASH_DUMMY_REPEATED_CHARS"

    # 3. Invalid length
    short_hash = "0x123456"
    is_ok, reason = validate_block_hash(block_num, short_hash)
    assert not is_ok
    assert reason == "INVALID_FORMAT_OR_LENGTH"

    # 4. Well-formed hash syntax (not chain membership verification)
    well_formed_hash = "0x280e7552aa5dc3a88cb821cfdfc63e271cf0ca416554dfb9c02ff4b901e19eb4"
    is_ok, reason = validate_block_hash(block_num, well_formed_hash)
    assert is_ok
    assert reason == "FORMAT_VALID_NOT_CHAIN_VERIFIED"


def test_future_leak_detection():
    """Verify validate_sampling_log_schema detects causality violation when predict_timestamp >= actual_timestamp."""
    entry = {
        "sample_id": "TEST_LEAK",
        "market": "0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589",
        "borrower": "0x4085da9f593034720d12bec6f37fe6b2c21860b7",
        "input_block_number": 83906333,
        "input_block_hash": "0x280e7552aa5dc3a88cb821cfdfc63e271cf0ca416554dfb9c02ff4b901e19eb4",
        "predict_wall_time": "2026-10-09T08:00:00Z",
        "predict_timestamp": 1791523200,   # Exactly equal to actual event timestamp -> causality leak!
        "S0": 1791523200,
        "last_obs": 1791521400,
        "predicted_T_star": 1791523200,
        "trigger_kind": "oracle_step_S0",
        "uncertainty_seconds": 0,
        "seizable_usd": 100.0,
        "oracle_revert_flag": False,
        "actual_event_observed": True,
        "actual_block_number": 83906333,
        "actual_tx_hash": "0x782646499fb194fc6b80ec8d90d11c08d479153aec297478b170765facd4f996",
        "actual_tx_index": 1,
        "actual_timestamp": 1791523200,   # Same as predict_timestamp
        "actual_liquidator": "0x1977174e924a350e932462e0d37e6f8812f88fa4",
        "actual_repaid_usd": 3013.89,
        "actual_seized_usd": 3396.00,
        "prediction_error_seconds": 0,
        "status_label": "SYNTHETIC_UNIT_TEST",
    }

    is_valid, issues = validate_sampling_log_schema(entry)
    assert not is_valid
    assert any("causality_violation" in issue for issue in issues)


def test_hash_syntax_cannot_authorize_verified_chain_label():
    entry = {field: None for field in REQUIRED_SAMPLING_FIELDS}
    entry.update({
        "status_label": "VERIFIED_CHAIN_EVENT",
        "input_block_number": 83906333,
        "input_block_hash": "0x280e7552aa5dc3a88cb821cfdfc63e271cf0ca416554dfb9c02ff4b901e19eb4",
    })
    valid, issues = validate_sampling_log_schema(entry)
    assert not valid
    assert any("invalid_status_label" in issue for issue in issues)


def test_missing_b600_inputs_yields_insufficient_snapshot():
    """Verify attempt_historical_replay strictly rejects backtest when full B-600 snapshot slots are missing."""
    event_incomplete = {
        "B": 83906333,
        "block_hash": "0x280e7552aa5dc3a88cb821cfdfc63e271cf0ca416554dfb9c02ff4b901e19eb4",
        "ts_B": 1791523200,
        "borrower": "0x4085da9f593034720d12bec6f37fe6b2c21860b7",
        "pos_Bm1": {"ss": 0, "bs": 3013891260581158, "col": 6376393310550201856},
        "m600": {
            "ts_X": 1791523136,
            "block_number": 83905733,
            "block_hash": "0x34567890abcdef1234567890abcdef1234567890abcdef1234567890abcdef12",
            "ref_source": "synthetic-unit-fixture-only",
            # Missing full market_state and position_state slots!
        }
    }

    can_replay, reason, _ = attempt_historical_replay(event_incomplete)
    assert not can_replay
    assert "INSUFFICIENT_HISTORICAL_SNAPSHOT" in reason


def test_empty_m600_is_rejected_as_incomplete():
    event = {"B": 83906333, "block_hash": "0x280e7552aa5dc3a88cb821cfdfc63e271cf0ca416554dfb9c02ff4b901e19eb4", "ts_B": 1791523200, "m600": {}}
    accepted, reason, payload = attempt_historical_replay(event)
    assert not accepted
    assert payload is None
    assert "INSUFFICIENT_HISTORICAL_SNAPSHOT" in reason


def test_structural_replay_admission_does_not_claim_chain_verification():
    event = {
        "B": 1500,
        "block_hash": "0x280e7552aa5dc3a88cb821cfdfc63e271cf0ca416554dfb9c02ff4b901e19eb4",
        "ts_B": 5000,
        "m600": {
            "ts_X": 4400,
            "block_number": 900,
            "block_hash": "0x34567890abcdef1234567890abcdef1234567890abcdef1234567890abcdef12",
            "ref_source": "synthetic unit test only",
            "market_state": {
                "market_id": "0xaa", "total_supply_assets": 10, "total_supply_shares": 10,
                "total_borrow_assets": 5, "total_borrow_shares": 5, "last_update": 4300,
                "fee": 0, "lltv": 1, "borrow_rate_per_sec": 0,
            },
            "position_state": {"user": "0xbb", "supply_shares": 0, "borrow_shares": 1, "collateral": 2},
        },
    }
    accepted, reason, payload = attempt_historical_replay(event)
    assert accepted
    assert reason == "STRUCTURE_VALID_ONLY_NOT_CHAIN_VERIFIED"
    assert payload == {"replay_status": "NOT_RUN"}
    event["m600"]["block_number"] = 899
    accepted, reason, _ = attempt_historical_replay(event)
    assert not accepted
    assert "B-600 block/time/reference mismatch" in reason


def _future_point(ts, price, block=83905733, block_hash="0x34567890abcdef1234567890abcdef1234567890abcdef1234567890abcdef12", input_ts=1000):
    return FuturePricePoint(
        timestamp=ts,
        price=price,
        input_block_number=block,
        input_block_hash=block_hash,
        input_timestamp=input_ts,
        method="eth_call_block_time_override",
        request_parameters={"block_number": block, "block_hash": block_hash, "time": ts},
        provenance="fixed input block time-override request fixture",
    )


def test_unbound_future_point_forces_no_prediction():
    oracle = replace(
        FIXTURE_SYNTHETIC_STEP.oracle_snapshot,
        price_at_S0_minus_1=None,
        price_at_S0=None,
        future_points=[_future_point(1791524000, 700000000000000000000000000, block=1)],
    )
    pred = predict_position(FIXTURE_SYNTHETIC_STEP.market_snapshot, FIXTURE_SYNTHETIC_STEP.position_snapshot, oracle, 83905733, "0x34567890abcdef1234567890abcdef1234567890abcdef1234567890abcdef12", 1791523136)
    assert pred.T_star is None
    assert pred.trigger_kind == "NO_PREDICTION"


def test_non_monotonic_curve_scans_each_segment_for_first_flip():
    block_hash = "0x34567890abcdef1234567890abcdef1234567890abcdef1234567890abcdef12"
    market = MarketSnapshot("m", 2_000_000_000_000, 2_000_000_000_000, 100_000_000_000, 100_000_000_000, 1000, 0, 625_000_000_000_000_000, 0)
    position = PositionSnapshot("u", 0, 100_000_000_000, 2 * 10**18)
    oracle = OracleObservationSnapshot(
        oracle_address="o", last_obs_timestamp=1000, price_now=120 * 10**27,
        price_at_S0_minus_1=120 * 10**27, price_at_S0=120 * 10**27,
        future_points=[_future_point(1200, 70 * 10**27), _future_point(1500, 120 * 10**27)],
        input_block_number=83905733, input_block_hash=block_hash, input_timestamp=1000,
    )
    pred = predict_position(market, position, oracle, 83905733, block_hash, 1000, horizon_seconds=500)
    assert pred.T_star is not None and pred.T_star < 1200
    assert pred.trigger_kind == "interest_tick"


def test_missing_future_curve_never_reports_safe_horizon():
    oracle = replace(
        FIXTURE_SYNTHETIC_STEP.oracle_snapshot,
        price_at_S0_minus_1=FIXTURE_SYNTHETIC_STEP.oracle_snapshot.price_now,
        price_at_S0=FIXTURE_SYNTHETIC_STEP.oracle_snapshot.price_now,
        future_points=[],
    )
    pred = predict_position(
        FIXTURE_SYNTHETIC_STEP.market_snapshot,
        FIXTURE_SYNTHETIC_STEP.position_snapshot,
        oracle,
        FIXTURE_SYNTHETIC_STEP.eval_block_number,
        FIXTURE_SYNTHETIC_STEP.eval_block_hash,
        FIXTURE_SYNTHETIC_STEP.eval_timestamp,
    )
    assert pred.T_star is None
    assert pred.trigger_kind == "NO_PREDICTION"


def test_oracle_revert_yields_no_prediction():
    """Verify oracle revert yields T_star=None, trigger_kind='oracle_revert', and empty top[] in T8 schema."""
    pred = predict_position(
        market=FIXTURE_SYNTHETIC_REVERT.market_snapshot,
        position=FIXTURE_SYNTHETIC_REVERT.position_snapshot,
        oracle=FIXTURE_SYNTHETIC_REVERT.oracle_snapshot,
        eval_block_number=FIXTURE_SYNTHETIC_REVERT.eval_block_number,
        eval_block_hash=FIXTURE_SYNTHETIC_REVERT.eval_block_hash,
        eval_timestamp=FIXTURE_SYNTHETIC_REVERT.eval_timestamp,
    )

    assert pred.T_star is None
    assert pred.trigger_kind == "oracle_revert"
    assert pred.oracle_state["oracle_revert"] is True

    # Test T8 schema conversion when oracle reverted
    t8_row = format_t8_predictions_row(
        market_id=FIXTURE_SYNTHETIC_REVERT.market_id,
        predictions=[pred],
        eval_timestamp=FIXTURE_SYNTHETIC_REVERT.eval_timestamp,
        eval_block_number=FIXTURE_SYNTHETIC_REVERT.eval_block_number,
        rate_apr=12.14,
        S0=pred.S0,
        last_obs=pred.last_obs,
        oracle_revert_now=True,
    )

    assert t8_row["oracle_revert_now"] is True
    assert t8_row["top"] == [], "Prohibited: oracle revert must not output predicted positions in top[]"


def test_timer_t8_schema_compatibility():
    """Verify output format complies with timer.py's T8 top[] reader and eligible_events parser."""
    pred = predict_position(
        market=FIXTURE_SYNTHETIC_STEP.market_snapshot,
        position=FIXTURE_SYNTHETIC_STEP.position_snapshot,
        oracle=FIXTURE_SYNTHETIC_STEP.oracle_snapshot,
        eval_block_number=FIXTURE_SYNTHETIC_STEP.eval_block_number,
        eval_block_hash=FIXTURE_SYNTHETIC_STEP.eval_block_hash,
        eval_timestamp=FIXTURE_SYNTHETIC_STEP.eval_timestamp,
    )

    t8_row = format_t8_predictions_row(
        market_id=FIXTURE_SYNTHETIC_STEP.market_id,
        predictions=[pred],
        eval_timestamp=FIXTURE_SYNTHETIC_STEP.eval_timestamp,
        eval_block_number=FIXTURE_SYNTHETIC_STEP.eval_block_number,
        rate_apr=12.14,
        S0=pred.S0,
        last_obs=pred.last_obs,
        oracle_revert_now=False,
    )

    # Mimic eligible_events() from timer.py
    events = []
    market = str(t8_row.get("market", "unknown"))
    s0 = t8_row.get("S0")
    for position in t8_row.get("top", []):
        t_star = position.get("T", position.get("T*", position.get("t_star")))
        if t_star is not None:
            events.append({
                "event_id": f"{market}:{position.get('u')}:{int(t_star)}",
                "market": market,
                "borrower": position.get("u"),
                "t_star": int(t_star),
                "s0": s0,
                "trigger_kind": position.get("kind"),
                "debt_usd": position.get("debt_usd"),
            })

    assert len(events) == 1
    ev = events[0]
    assert ev["borrower"] == FIXTURE_SYNTHETIC_STEP.borrower.lower()
    assert ev["t_star"] == 1791523200
    assert ev["trigger_kind"] == "oracle_step_S0"
    assert ev["debt_usd"] > 0
    assert "recommended_repay_assets" not in pred.liquidatable_amount


def test_shared_rpc_limiter_strict_single_token():
    """Verify MultiProcessTokenBucketLimiter defaults to strict single-token (max_burst = 1.0)."""
    tmp_dir = os.path.join(os.environ.get("TMPDIR", "/tmp"), "l1-predict-limiter-test")
    os.makedirs(tmp_dir, exist_ok=True)
    limiter = MultiProcessTokenBucketLimiter(
        target_rps=10.0,
        max_burst=1.0,
        state_dir=tmp_dir,
    )

    assert limiter.max_burst == 1.0

    # First acquire consumes the single token without waiting
    wait1 = limiter.acquire(tokens=1.0)
    assert wait1 == 0.0

    # Immediate non-blocking acquire must be rejected (no bursts allowed)
    wait2 = limiter.acquire(tokens=1.0, block=False)
    assert wait2 == -1.0


def test_synthetic_fixtures_explicitly_labeled():
    """Verify all built-in test fixtures are strictly labeled SYNTHETIC_UNIT_ONLY."""
    for fix in SYNTHETIC_UNIT_FIXTURES:
        assert fix.data_tier == "SYNTHETIC_UNIT_ONLY"
        assert fix.is_synthetic() is True


def test_previous_metrics_explicitly_rejected():
    """Verify REJECTED_PREVIOUS_METRICS marker is active and documents falsification reasons."""
    assert REJECTED_PREVIOUS_METRICS["status"] == "REJECTED_PREVIOUS_METRICS"
    assert "causality-violating" in REJECTED_PREVIOUS_METRICS["reason"]
    assert len(REJECTED_PREVIOUS_METRICS["invalidated_claims"]) >= 2
