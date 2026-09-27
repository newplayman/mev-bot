"""Unit tests for tools.live.governor, signer, and submitter.

Assumes repo-root-relative imports (from tools.live.governor import ...) with a fallback
to direct local imports if run standalone from within /tmp.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import pytest

try:
    from tools.live.governor import (
        ASSET_LABEL_TO_ADDRESS,
        USDC_ADDR,
        USDG_ADDR,
        WETH_ADDR,
        Governor,
        GovernorConfig,
        GovernorDecision,
        GovernorState,
        get_current_utc_date,
        read_live_trading_env_flag,
    )
    from tools.live.signer import Signer
    from tools.live.submitter import Submitter
except ImportError:
    from governor import (
        ASSET_LABEL_TO_ADDRESS,
        USDC_ADDR,
        USDG_ADDR,
        WETH_ADDR,
        Governor,
        GovernorConfig,
        GovernorDecision,
        GovernorState,
        get_current_utc_date,
        read_live_trading_env_flag,
    )
    from signer import Signer
    from submitter import Submitter


@dataclass
class FakeShadowOrder:
    """Local test double fulfilling ShadowOrderLike protocol without importing tools.shadow."""

    flashloan_amount_wei: int = 1_000_000_000_000_000_000  # 1 ETH
    flashloan_asset: str = "WETH"
    gas_estimate_units: int = 200_000
    gas_price_wei: int = 30_000_000_000  # 30 gwei
    gas_cost_usd: float = 12.0
    est_net_profit_usd: float = 50.0
    run_id: str = "test-run-001"
    target_block: int = 19_000_000


def make_generous_config(tmp_path: Path, live_env: bool = True, live_config: bool = True) -> GovernorConfig:
    """Return a GovernorConfig with generous limits for testing specific gates."""
    return GovernorConfig(
        live_trading_env_flag=live_env,
        live_trading_config_flag=live_config,
        max_borrow_wei_per_trade_by_asset={
            WETH_ADDR: 100_000_000_000_000_000_000,  # 100 ETH
            USDG_ADDR: 100_000 * 10**6,
            USDC_ADDR: 100_000 * 10**6,
        },
        max_gas_wei_per_trade=50_000_000_000_000_000,          # 0.05 ETH
        max_gas_wei_per_day=1_000_000_000_000_000_000,        # 1 ETH
        max_loss_usd_per_day=5_000.0,
        max_consecutive_failures=5,
        total_stop_loss_usd=10_000.0,
        stop_loss_baseline_usd=50_000.0,
        kill_switch_file=tmp_path / "kill_switch.active",
        audit_log_path=tmp_path / "governor_audit.jsonl",
        state_file=tmp_path / "governor_state.json",
        day_boundary_tz="UTC",
    )


def test_read_live_trading_env_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify read_live_trading_env_flag parses case-insensitively without stripping."""
    monkeypatch.delenv("LIVE_TRADING", raising=False)
    assert read_live_trading_env_flag() is False

    for truthy in ("true", "True", "TRUE", "1", "yes", "YES", "Yes"):
        monkeypatch.setenv("LIVE_TRADING", truthy)
        assert read_live_trading_env_flag() is True

    for falsy in ("TRUE ", " true", "0", "no", "NO", "", "false", "anything_else"):
        monkeypatch.setenv("LIVE_TRADING", falsy)
        assert read_live_trading_env_flag() is False


def test_live_trading_env_false_rejects(tmp_path: Path) -> None:
    """env flag False, config flag True -> rejected with would_allow_if_live True."""
    cfg = make_generous_config(tmp_path, live_env=False, live_config=True)
    gov = Governor(cfg)
    order = FakeShadowOrder()

    decision = gov.evaluate(order, "ord_env_false")
    assert decision.allowed is False
    assert decision.checks["live_trading_env"] is False
    assert decision.checks["live_trading_config"] is True
    assert decision.would_allow_if_live is True
    assert "live_trading_env" in decision.reasons


def test_live_trading_config_false_rejects(tmp_path: Path) -> None:
    """env flag True, config flag False -> rejected with would_allow_if_live True."""
    cfg = make_generous_config(tmp_path, live_env=True, live_config=False)
    gov = Governor(cfg)
    order = FakeShadowOrder()

    decision = gov.evaluate(order, "ord_cfg_false")
    assert decision.allowed is False
    assert decision.checks["live_trading_env"] is True
    assert decision.checks["live_trading_config"] is False
    assert decision.would_allow_if_live is True
    assert "live_trading_config" in decision.reasons


def test_live_trading_both_true_and_limits_ok_allows(tmp_path: Path) -> None:
    """Both flags True and limits satisfied -> order allowed."""
    cfg = make_generous_config(tmp_path, live_env=True, live_config=True)
    gov = Governor(cfg)
    order = FakeShadowOrder()

    decision = gov.evaluate(order, "ord_both_true")
    assert decision.allowed is True
    assert decision.would_allow_if_live is True
    assert decision.stop is False
    assert decision.stop_reason is None
    assert len(decision.reasons) == 0


def test_kill_switch_file_present_hard_rejects_and_stops(tmp_path: Path) -> None:
    """Kill switch file present on disk triggers stop=True and rejects order."""
    cfg = make_generous_config(tmp_path, live_env=True, live_config=True)
    cfg.kill_switch_file.touch()

    gov = Governor(cfg)
    order = FakeShadowOrder()

    decision = gov.evaluate(order, "ord_kill_switch")
    assert decision.allowed is False
    assert decision.stop is True
    assert decision.checks["kill_switch"] is False
    assert decision.stop_reason is not None
    assert "KILL_SWITCH_FILE_PRESENT" in decision.stop_reason


# --------------------------------------------------------------------------
# R19-GOV: per-asset max_borrow (audit finding M3 #2)
# --------------------------------------------------------------------------

def test_max_borrow_per_trade_boundary(tmp_path: Path) -> None:
    """Order at cap passes; order at cap + 1 wei fails, for its own asset."""
    borrow_cap = 5_000_000_000_000_000_000  # 5 ETH
    cfg = make_generous_config(tmp_path, live_env=True, live_config=True)
    cfg.max_borrow_wei_per_trade_by_asset[WETH_ADDR] = borrow_cap
    gov = Governor(cfg)

    order_at_cap = FakeShadowOrder(flashloan_amount_wei=borrow_cap, flashloan_asset="WETH")
    dec_at_cap = gov.evaluate(order_at_cap, "ord_borrow_cap")
    assert dec_at_cap.checks["max_borrow_per_trade"] is True
    assert dec_at_cap.allowed is True

    order_over_cap = FakeShadowOrder(flashloan_amount_wei=borrow_cap + 1, flashloan_asset="WETH")
    dec_over_cap = gov.evaluate(order_over_cap, "ord_borrow_over")
    assert dec_over_cap.checks["max_borrow_per_trade"] is False
    assert dec_over_cap.allowed is False
    assert "max_borrow_per_trade" in dec_over_cap.reasons


def test_max_borrow_per_trade_is_per_asset_not_shared(tmp_path: Path) -> None:
    """A 6-decimal USDG/USDC cap and an 18-decimal WETH cap are independent:
    a wei amount that would breach the USDG cap must not breach the WETH cap
    (and vice versa) just because they share one scalar -- this is exactly
    the bug audit finding M3 #2 flagged."""
    cfg = make_generous_config(tmp_path, live_env=True, live_config=True)
    # A realistic USDG cap (6 decimals): 5,000 USDG = 5_000 * 10**6 wei.
    cfg.max_borrow_wei_per_trade_by_asset[USDG_ADDR] = 5_000 * 10**6
    # A realistic WETH cap (18 decimals): 5 WETH.
    cfg.max_borrow_wei_per_trade_by_asset[WETH_ADDR] = 5 * 10**18
    gov = Governor(cfg)

    # 5 WETH wei-amount would be catastrophically over any sane USDG cap,
    # but must be evaluated against the (much larger) WETH cap and pass.
    weth_order = FakeShadowOrder(flashloan_amount_wei=5 * 10**18, flashloan_asset="WETH")
    dec_weth = gov.evaluate(weth_order, "ord_weth_5")
    assert dec_weth.checks["max_borrow_per_trade"] is True

    # The same wei-amount would be a laughably tiny USDG order (0.000000005
    # USDG), correctly passing its own (tiny by comparison) cap too.
    usdg_small_order = FakeShadowOrder(flashloan_amount_wei=1_000 * 10**6, flashloan_asset="USDG")
    dec_usdg = gov.evaluate(usdg_small_order, "ord_usdg_1000")
    assert dec_usdg.checks["max_borrow_per_trade"] is True

    # But an equivalent-magnitude wei amount (5 * 10**18) submitted AS USDG
    # (a caller bug feeding the wrong units) must fail closed against the
    # USDG cap -- proving the caps do not silently share one number.
    usdg_huge_order = FakeShadowOrder(flashloan_amount_wei=5 * 10**18, flashloan_asset="USDG")
    dec_usdg_huge = gov.evaluate(usdg_huge_order, "ord_usdg_huge")
    assert dec_usdg_huge.checks["max_borrow_per_trade"] is False


def test_max_borrow_resolves_raw_address_as_well_as_label(tmp_path: Path) -> None:
    """A live order carrying a raw lowercase token address (not one of the
    ASSET_LABEL_TO_ADDRESS labels) resolves against the same per-asset cap
    table."""
    cfg = make_generous_config(tmp_path, live_env=True, live_config=True)
    cap = 3 * 10**18
    cfg.max_borrow_wei_per_trade_by_asset[WETH_ADDR] = cap
    gov = Governor(cfg)

    order = FakeShadowOrder(flashloan_amount_wei=cap, flashloan_asset=WETH_ADDR)
    decision = gov.evaluate(order, "ord_raw_addr")
    assert decision.checks["max_borrow_per_trade"] is True

    over_order = FakeShadowOrder(flashloan_amount_wei=cap + 1, flashloan_asset=WETH_ADDR)
    over_decision = gov.evaluate(over_order, "ord_raw_addr_over")
    assert over_decision.checks["max_borrow_per_trade"] is False


def test_max_borrow_fails_closed_for_unknown_asset(tmp_path: Path) -> None:
    """An asset that resolves to neither a known label nor a 40-hex address
    fails closed, even with a tiny flashloan_amount_wei and generous caps
    configured for every KNOWN asset."""
    cfg = make_generous_config(tmp_path, live_env=True, live_config=True)
    gov = Governor(cfg)

    order = FakeShadowOrder(flashloan_amount_wei=1, flashloan_asset="NOT_A_REAL_TOKEN")
    decision = gov.evaluate(order, "ord_unknown_asset")
    assert decision.checks["max_borrow_per_trade"] is False
    assert "UNKNOWN_ASSET" in decision.reasons["max_borrow_per_trade"]
    assert decision.allowed is False


def test_max_borrow_fails_closed_for_asset_with_no_configured_cap(tmp_path: Path) -> None:
    """A known, resolvable asset that this config simply never configured a
    cap for (e.g. USDC never set) fails closed rather than defaulting to
    unlimited."""
    cfg = make_generous_config(tmp_path, live_env=True, live_config=True)
    del cfg.max_borrow_wei_per_trade_by_asset[USDC_ADDR]
    gov = Governor(cfg)

    order = FakeShadowOrder(flashloan_amount_wei=1, flashloan_asset="USDC")
    decision = gov.evaluate(order, "ord_no_cap_usdc")
    assert decision.checks["max_borrow_per_trade"] is False
    assert "NO_CAP_CONFIGURED" in decision.reasons["max_borrow_per_trade"]


def test_max_gas_per_trade_boundary(tmp_path: Path) -> None:
    """gas_estimate_units * gas_price_wei exactly at cap passes; +1 wei fails."""
    gas_units = 100_000
    gas_price = 20_000_000_000  # 20 gwei -> 2_000_000_000_000_000 wei (0.002 ETH)
    exact_gas_wei = gas_units * gas_price

    cfg = make_generous_config(tmp_path, live_env=True, live_config=True)
    cfg.max_gas_wei_per_trade = exact_gas_wei
    gov = Governor(cfg)

    order_at_cap = FakeShadowOrder(gas_estimate_units=gas_units, gas_price_wei=gas_price)
    dec_at_cap = gov.evaluate(order_at_cap, "ord_gas_cap")
    assert dec_at_cap.checks["max_gas_per_trade"] is True
    assert dec_at_cap.allowed is True

    order_over_cap = FakeShadowOrder(gas_estimate_units=gas_units, gas_price_wei=gas_price + 1)
    dec_over_cap = gov.evaluate(order_over_cap, "ord_gas_over")
    assert dec_over_cap.checks["max_gas_per_trade"] is False
    assert dec_over_cap.allowed is False
    assert "max_gas_per_trade" in dec_over_cap.reasons


# --------------------------------------------------------------------------
# R19-GOV: lifecycle -- evaluate() is pure; reserve()/record_outcome() are
# the only mutators (audit finding M3 #1)
# --------------------------------------------------------------------------

def test_daily_gas_cap_accumulates_and_blocks(tmp_path: Path) -> None:
    """evaluate() is side-effect-free on state; record_outcome accumulates and blocks when cap exceeded."""
    day_gas_cap = 10_000_000_000_000_000  # 0.01 ETH
    cfg = make_generous_config(tmp_path, live_env=True, live_config=True)
    cfg.max_gas_wei_per_day = day_gas_cap
    gov = Governor(cfg)

    order = FakeShadowOrder(gas_estimate_units=100_000, gas_price_wei=30_000_000_000)  # 0.003 ETH

    # Verify evaluate() does not mutate state counters
    assert gov.state.daily_gas_wei_used == 0
    assert gov.state.daily_loss_usd == 0.0
    assert gov.state.consecutive_failures == 0

    dec1 = gov.evaluate(order, "eval_no_mutate")
    assert dec1.checks["max_gas_per_day"] is True
    assert gov.state.daily_gas_wei_used == 0
    assert gov.state.daily_loss_usd == 0.0
    assert gov.state.consecutive_failures == 0

    # Accumulate via record_outcome
    gov.record_outcome(order_id="eval_no_mutate", result="success",
                        realized_pnl_usd=10.0, gas_spent_wei=8_000_000_000_000_000)
    assert gov.state.daily_gas_wei_used == 8_000_000_000_000_000

    # 8_000_000_000_000_000 + 3_000_000_000_000_000 = 11_000_000_000_000_000 > 10_000_000_000_000_000
    dec2 = gov.evaluate(order, "eval_gas_overflow")
    assert dec2.checks["max_gas_per_day"] is False
    assert dec2.allowed is False
    assert dec2.stop is False


def test_reserve_counts_toward_daily_gas_cap_before_outcome_known(tmp_path: Path) -> None:
    """R19-GOV lifecycle step 2: reserve() (called on an allowed order,
    before its outcome is known) counts toward max_gas_per_day for
    subsequent evaluate() calls, preventing several concurrently in-flight
    orders from collectively blowing through the daily cap before any single
    one of them reports back."""
    day_gas_cap = 10_000_000_000_000_000  # 0.01 ETH
    cfg = make_generous_config(tmp_path, live_env=True, live_config=True)
    cfg.max_gas_wei_per_day = day_gas_cap
    gov = Governor(cfg)

    order = FakeShadowOrder(gas_estimate_units=100_000, gas_price_wei=30_000_000_000)  # 0.003 ETH wei estimate
    gas_wei_estimate = order.gas_estimate_units * order.gas_price_wei

    dec1 = gov.evaluate(order, "ord_1")
    assert dec1.allowed is True
    gov.reserve("ord_1", gas_wei_estimate)
    assert gov.state.daily_gas_wei_reserved == gas_wei_estimate
    # Reservation alone does not touch daily_gas_wei_used.
    assert gov.state.daily_gas_wei_used == 0

    dec2 = gov.evaluate(order, "ord_2")
    assert dec2.allowed is True
    gov.reserve("ord_2", gas_wei_estimate)

    dec3 = gov.evaluate(order, "ord_3")
    assert dec3.allowed is True
    gov.reserve("ord_3", gas_wei_estimate)

    # 4th order's projected gas (3 reserved + this order's estimate) exceeds
    # the cap even though NONE of the first three have reported an outcome
    # yet (daily_gas_wei_used is still 0) -- this is exactly the gap the
    # reservation mechanism exists to close.
    dec4 = gov.evaluate(order, "ord_4")
    assert dec4.checks["max_gas_per_day"] is False
    assert dec4.allowed is False

    # Recording ord_1's outcome releases its reservation and replaces it with
    # the REAL gas spent -- here, a "not_included" style outcome that spent
    # far less than its original estimate, freeing up real headroom (a
    # reservation that resolved at its full estimated cost would correctly
    # free no headroom at all: the total tracked commitment is conserved,
    # never inflated, but also never magicked away just because an order
    # finished).
    gov.record_outcome(order_id="ord_1", result="not_included", realized_pnl_usd=-1.0, gas_spent_wei=1)
    assert gov.state.daily_gas_wei_reserved == 2 * gas_wei_estimate
    assert gov.state.daily_gas_wei_used == 1

    # Now there is room again.
    dec5 = gov.evaluate(order, "ord_5")
    assert dec5.checks["max_gas_per_day"] is True


def test_record_outcome_rejects_invalid_result(tmp_path: Path) -> None:
    cfg = make_generous_config(tmp_path, live_env=True, live_config=True)
    gov = Governor(cfg)
    with pytest.raises(ValueError):
        gov.record_outcome(order_id="x", result="bogus", realized_pnl_usd=0.0, gas_spent_wei=0)


def test_daily_loss_cap_counts_failed_gas_and_blocks(tmp_path: Path) -> None:
    """record_outcome with negative pnl accumulates daily_loss_usd and blocks when cap reached."""
    cfg = make_generous_config(tmp_path, live_env=True, live_config=True)
    cfg.max_loss_usd_per_day = 100.0
    gov = Governor(cfg)

    # First failed outcome
    gov.record_outcome(order_id="o1", result="revert", realized_pnl_usd=-40.0, gas_spent_wei=100_000)
    assert gov.state.daily_loss_usd == 40.0
    dec1 = gov.evaluate(FakeShadowOrder(), "eval_loss_1")
    assert dec1.checks["max_loss_per_day"] is True

    # Second failed outcome
    gov.record_outcome(order_id="o2", result="not_included", realized_pnl_usd=-65.0, gas_spent_wei=100_000)
    assert gov.state.daily_loss_usd == 105.0

    # Next evaluation is blocked by max_loss_per_day
    dec2 = gov.evaluate(FakeShadowOrder(), "eval_loss_2")
    assert dec2.checks["max_loss_per_day"] is False
    assert dec2.allowed is False
    assert dec2.stop is False


def test_daily_counters_reset_on_new_utc_day(tmp_path: Path) -> None:
    """evaluate() resets daily counters on new UTC day while preserving running totals."""
    cfg = make_generous_config(tmp_path, live_env=True, live_config=True)
    # Use UTC "yesterday" (not local date.today()) so this test is deterministic
    # regardless of the machine's local timezone: Governor's own day-boundary
    # reset compares against get_current_utc_date(), and on a host running
    # ahead of UTC (e.g. CST, UTC+8) local date.today() can already equal the
    # real UTC date, making a local "yesterday" collide with UTC "today" and
    # silently skip the reset this test exists to check.
    utc_today = get_current_utc_date()
    yesterday = utc_today - timedelta(days=1)
    state = GovernorState(
        daily_gas_wei_used=500_000_000,
        daily_loss_usd=250.0,
        consecutive_failures=3,
        cumulative_loss_from_baseline_usd=1_200.0,
        current_day=yesterday,
        daily_gas_wei_reserved=42,
        pending_orders={"still_open_order": 42},
    )
    gov = Governor(cfg, state=state)

    gov.evaluate(FakeShadowOrder(), "eval_day_rollover")

    assert gov.state.daily_gas_wei_used == 0
    assert gov.state.daily_loss_usd == 0.0
    assert gov.state.consecutive_failures == 3
    assert gov.state.cumulative_loss_from_baseline_usd == 1_200.0
    assert gov.state.current_day == utc_today
    # Reservations for still-outstanding orders are NOT wiped by a day
    # rollover -- they represent real in-flight orders, independent of which
    # day their eventual outcome lands in.
    assert gov.state.daily_gas_wei_reserved == 42
    assert gov.state.pending_orders == {"still_open_order": 42}


def test_consecutive_failures_trip_stop(tmp_path: Path) -> None:
    """Reaching max_consecutive_failures trips stop=True until cleared by a success."""
    cfg = make_generous_config(tmp_path, live_env=True, live_config=True)
    cfg.max_consecutive_failures = 3
    gov = Governor(cfg)

    for i in range(3):
        gov.record_outcome(order_id=f"fail_{i}", result="revert", realized_pnl_usd=-5.0, gas_spent_wei=10_000)

    dec_tripped = gov.evaluate(FakeShadowOrder(), "eval_failures_tripped")
    assert dec_tripped.checks["max_consecutive_failures"] is False
    assert dec_tripped.stop is True
    assert dec_tripped.allowed is False
    assert dec_tripped.stop_reason is not None
    assert "consecutive" in dec_tripped.stop_reason.lower()

    # Success resets consecutive failure counter
    gov.record_outcome(order_id="ok_1", result="success", realized_pnl_usd=20.0, gas_spent_wei=10_000)
    assert gov.state.consecutive_failures == 0

    dec_cleared = gov.evaluate(FakeShadowOrder(), "eval_failures_cleared")
    assert dec_cleared.checks["max_consecutive_failures"] is True
    assert dec_cleared.stop is False
    assert dec_cleared.allowed is True


def test_total_stop_loss_trips_stop(tmp_path: Path) -> None:
    """cumulative_loss_from_baseline >= total_stop_loss trips stop and does not reset on day boundary."""
    cfg = make_generous_config(tmp_path, live_env=True, live_config=True)
    cfg.total_stop_loss_usd = 1_000.0
    gov = Governor(cfg)

    gov.record_outcome(order_id="big_loss", result="revert", realized_pnl_usd=-1_000.0, gas_spent_wei=50_000)
    assert gov.state.cumulative_loss_from_baseline_usd == 1_000.0

    dec1 = gov.evaluate(FakeShadowOrder(), "eval_stop_loss")
    assert dec1.checks["total_stop_loss"] is False
    assert dec1.stop is True
    assert dec1.allowed is False
    assert dec1.stop_reason is not None
    assert "total stop loss" in dec1.stop_reason.lower()

    # Rollover day: daily counters reset but cumulative loss from baseline does not
    gov.state.current_day = get_current_utc_date() - timedelta(days=1)
    dec2 = gov.evaluate(FakeShadowOrder(), "eval_stop_loss_next_day")
    assert dec2.checks["total_stop_loss"] is False
    assert dec2.stop is True
    assert gov.state.cumulative_loss_from_baseline_usd == 1_000.0


def test_would_allow_if_live_ignores_only_live_trading_flags(tmp_path: Path) -> None:
    """would_allow_if_live is True when only live flags are False; False if a risk limit is breached."""
    cfg = make_generous_config(tmp_path, live_env=False, live_config=False)
    cfg.max_borrow_wei_per_trade_by_asset[WETH_ADDR] = 1_000_000_000_000_000_000  # 1 ETH
    gov = Governor(cfg)

    order_ok = FakeShadowOrder(flashloan_amount_wei=500_000_000_000_000_000)
    dec1 = gov.evaluate(order_ok, "eval_would_allow_true")
    assert dec1.allowed is False
    assert dec1.checks["live_trading_env"] is False
    assert dec1.checks["live_trading_config"] is False
    assert dec1.would_allow_if_live is True

    order_bad = FakeShadowOrder(flashloan_amount_wei=2_000_000_000_000_000_000)
    dec2 = gov.evaluate(order_bad, "eval_would_allow_false")
    assert dec2.allowed is False
    assert dec2.checks["max_borrow_per_trade"] is False
    assert dec2.would_allow_if_live is False


def test_audit_log_appends_one_json_line_per_evaluate(tmp_path: Path) -> None:
    """Each evaluate() call atomically appends one valid JSON record to audit log."""
    log_file = tmp_path / "audit.jsonl"
    cfg = make_generous_config(tmp_path, live_env=True, live_config=True)
    cfg.audit_log_path = log_file
    gov = Governor(cfg)

    order = FakeShadowOrder()
    gov.evaluate(order, "audit_ord_1")
    gov.evaluate(order, "audit_ord_2")
    gov.evaluate(order, "audit_ord_3")

    lines = log_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 3

    for idx, line in enumerate(lines, start=1):
        record = json.loads(line)
        assert record["order_id"] == f"audit_ord_{idx}"
        assert "allowed" in record
        assert "checks" in record
        assert "flashloan_amount_wei" in record
        assert "gas_cost_usd" in record
        assert record["flashloan_amount_wei"] == order.flashloan_amount_wei


def test_checks_dict_always_has_all_keys_even_on_early_failure(tmp_path: Path) -> None:
    """All 9 gate keys are present in checks dictionary regardless of early failures."""
    cfg = make_generous_config(tmp_path, live_env=False, live_config=False)
    cfg.kill_switch_file.touch()
    gov = Governor(cfg)

    decision = gov.evaluate(FakeShadowOrder(), "ord_all_keys")

    expected_keys = {
        "live_trading_env",
        "live_trading_config",
        "kill_switch",
        "max_borrow_per_trade",
        "max_gas_per_trade",
        "max_gas_per_day",
        "max_loss_per_day",
        "max_consecutive_failures",
        "total_stop_loss",
    }
    assert set(decision.checks.keys()) == expected_keys


# --------------------------------------------------------------------------
# R19-GOV: persistence across restart (audit finding M3 #1)
# --------------------------------------------------------------------------

def test_state_persists_across_restart(tmp_path: Path) -> None:
    """A fresh Governor built with the same config.state_file picks up
    exactly where the previous process instance left off -- daily gas/loss,
    consecutive failures, cumulative loss, and pending reservations all
    survive a simulated restart (a new Governor(config) with no explicit
    `state=`)."""
    cfg = make_generous_config(tmp_path, live_env=True, live_config=True)
    gov1 = Governor(cfg)

    gov1.record_outcome(order_id="o1", result="revert", realized_pnl_usd=-30.0, gas_spent_wei=1_000_000)
    gov1.record_outcome(order_id="o2", result="revert", realized_pnl_usd=-30.0, gas_spent_wei=1_000_000)
    order = FakeShadowOrder()
    gov1.evaluate(order, "o3")
    gov1.reserve("o3", order.gas_estimate_units * order.gas_price_wei)

    assert cfg.state_file.exists()

    # Simulate a process restart: build a brand-new Governor from the SAME
    # config (same state_file), with no explicit `state=` passed.
    gov2 = Governor(cfg)

    assert gov2.state.daily_loss_usd == 60.0
    assert gov2.state.consecutive_failures == 2
    assert gov2.state.cumulative_loss_from_baseline_usd == 60.0
    assert gov2.state.daily_gas_wei_reserved == order.gas_estimate_units * order.gas_price_wei
    assert gov2.state.pending_orders == {"o3": order.gas_estimate_units * order.gas_price_wei}

    # And the restarted Governor's own further evaluations are already
    # gated by the persisted consecutive-failure count.
    cfg2 = make_generous_config(tmp_path, live_env=True, live_config=True)
    cfg2.state_file = cfg.state_file
    cfg2.max_consecutive_failures = 2
    gov3 = Governor(cfg2)
    dec = gov3.evaluate(order, "o4")
    assert dec.checks["max_consecutive_failures"] is False
    assert dec.stop is True


def test_state_file_written_atomically_no_partial_file(tmp_path: Path) -> None:
    """_persist_state never leaves a stray .tmp file behind and the written
    file is always valid, complete JSON."""
    cfg = make_generous_config(tmp_path, live_env=True, live_config=True)
    gov = Governor(cfg)
    gov.record_outcome(order_id="o1", result="success", realized_pnl_usd=5.0, gas_spent_wei=100)

    state_dir_contents = list(cfg.state_file.parent.iterdir())
    tmp_leftovers = [p for p in state_dir_contents if p.name.startswith(f".{cfg.state_file.name}.")]
    assert tmp_leftovers == []

    payload = json.loads(cfg.state_file.read_text(encoding="utf-8"))
    assert payload["daily_gas_wei_used"] == 100


def test_explicit_state_param_bypasses_persisted_file(tmp_path: Path) -> None:
    """Passing state= explicitly to Governor() takes precedence over
    whatever (if anything) is on disk at config.state_file -- e.g. for
    tests, or a caller managing state some other way."""
    cfg = make_generous_config(tmp_path, live_env=True, live_config=True)
    gov1 = Governor(cfg)
    gov1.record_outcome(order_id="o1", result="revert", realized_pnl_usd=-999.0, gas_spent_wei=1)
    assert cfg.state_file.exists()

    fresh_state = GovernorState()
    gov2 = Governor(cfg, state=fresh_state)
    assert gov2.state.daily_loss_usd == 0.0
    assert gov2.state is fresh_state


# --------------------------------------------------------------------------
# R19-GOV: kill switch is honored end-to-end via evaluate()
# --------------------------------------------------------------------------

def test_kill_switch_created_after_construction_still_blocks(tmp_path: Path) -> None:
    """The kill switch file is checked fresh on every evaluate() call (not
    cached at construction time) -- creating it mid-session immediately
    blocks the next evaluation."""
    cfg = make_generous_config(tmp_path, live_env=True, live_config=True)
    gov = Governor(cfg)

    dec_before = gov.evaluate(FakeShadowOrder(), "before_kill")
    assert dec_before.allowed is True

    cfg.kill_switch_file.touch()

    dec_after = gov.evaluate(FakeShadowOrder(), "after_kill")
    assert dec_after.allowed is False
    assert dec_after.stop is True
    assert dec_after.checks["kill_switch"] is False


def test_default_state_dir_is_not_tmp(monkeypatch: pytest.MonkeyPatch) -> None:
    """R19-GOV / audit finding M3 #3: GovernorConfig's class defaults for
    kill_switch_file/audit_log_path/state_file must not point under /tmp."""
    monkeypatch.delenv("ATS_GOVERNOR_STATE_DIR", raising=False)
    cfg = GovernorConfig()
    assert "/tmp" not in str(cfg.kill_switch_file)
    assert "/tmp" not in str(cfg.audit_log_path)
    assert "/tmp" not in str(cfg.state_file)


def test_default_state_dir_honors_env_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("ATS_GOVERNOR_STATE_DIR", str(tmp_path / "custom_gov_state"))
    cfg = GovernorConfig()
    assert str(cfg.state_file).startswith(str(tmp_path / "custom_gov_state"))


def test_caps_default_to_fail_closed_zero() -> None:
    """A GovernorConfig built with no explicit limits allows nothing (audit
    finding M3: caps default 0, kept)."""
    cfg = GovernorConfig()
    assert cfg.max_gas_wei_per_trade == 0
    assert cfg.max_gas_wei_per_day == 0
    assert cfg.max_loss_usd_per_day == 0.0
    assert cfg.max_consecutive_failures == 0
    assert cfg.total_stop_loss_usd == 0.0
    assert cfg.max_borrow_wei_per_trade_by_asset == {}


def test_signer_and_submitter_are_abstract_and_uninstantiable() -> None:
    """Signer and Submitter interfaces cannot be instantiated directly; fake subclasses can."""
    with pytest.raises(TypeError):
        Signer()  # type: ignore[abstract]

    with pytest.raises(TypeError):
        Submitter()  # type: ignore[abstract]

    class FakeSigner(Signer):
        def sign_transaction(self, tx: dict) -> bytes:
            return b"fake_signed_tx_bytes"

        def address(self) -> str:
            return "0x000000000000000000000000000000000000dEaD"

    class FakeSubmitter(Submitter):
        def submit(self, signed_tx: bytes) -> str:
            return "0x" + "a" * 64

        def get_transaction_status(self, tx_hash: str) -> str:
            return "unknown"

    signer = FakeSigner()
    assert signer.address() == "0x000000000000000000000000000000000000dEaD"
    assert signer.sign_transaction({}) == b"fake_signed_tx_bytes"

    submitter = FakeSubmitter()
    assert submitter.submit(b"fake_signed_tx_bytes") == "0x" + "a" * 64
    assert submitter.get_transaction_status("0xabc") == "unknown"


def test_no_private_key_or_broadcast_tokens_in_live_package() -> None:
    """Static security scan: assert absence of key-handling and broadcast tokens in tools.live."""
    # This test file lives at tools/test_live_governor.py, so Path(__file__).parent
    # is already .../tools/ -- the target files are one level down at .../tools/live/,
    # not .../tools/tools/live/ (the original candidate before this file was placed
    # at its real repo-convention path). Kept as a list, with the standalone-/tmp
    # sandbox layout as a fallback, in case this file is ever run from elsewhere.
    candidate_dirs = [
        Path(__file__).parent / "live",
        Path(__file__).parent,
        Path("/tmp"),
    ]
    target_filenames = ["governor.py", "signer.py", "submitter.py"]
    found_files = []
    for c_dir in candidate_dirs:
        matched = [c_dir / fn for fn in target_filenames if (c_dir / fn).exists()]
        if len(matched) == len(target_filenames):
            found_files = matched
            break

    assert len(found_files) == 3, f"Could not locate all 3 target files in candidates: {candidate_dirs}"

    forbidden_tokens = [
        "private_key",
        "PRIVATE_KEY",
        "privateKey",
        "Account.from_key",
        "Account.from_mnemonic",
        "eth_account",
        "eth_sendRawTransaction",
        "eth_sendTransaction",
        "eth_sign",
        "eth_signTransaction",
        "personal_sign",
    ]

    # Matching rule:
    # Abstract method definitions 'def sign_transaction' and 'def submit' are expected
    # interface declarations, but key material identifiers, mnemonic loaders, and broadcast
    # RPC method strings are forbidden anywhere in the module source.
    for file_path in found_files:
        content = file_path.read_text(encoding="utf-8")
        for token in forbidden_tokens:
            assert token not in content, f"Forbidden token {token!r} found in {file_path}"
