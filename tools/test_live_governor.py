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
        max_borrow_wei_per_trade=100_000_000_000_000_000_000,  # 100 ETH
        max_gas_wei_per_trade=50_000_000_000_000_000,          # 0.05 ETH
        max_gas_wei_per_day=1_000_000_000_000_000_000,        # 1 ETH
        max_loss_usd_per_day=5_000.0,
        max_consecutive_failures=5,
        total_stop_loss_usd=10_000.0,
        stop_loss_baseline_usd=50_000.0,
        kill_switch_file=tmp_path / "kill_switch.active",
        audit_log_path=tmp_path / "governor_audit.jsonl",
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


def test_max_borrow_per_trade_boundary(tmp_path: Path) -> None:
    """Order at cap passes; order at cap + 1 wei fails."""
    borrow_cap = 5_000_000_000_000_000_000  # 5 ETH
    cfg = make_generous_config(tmp_path, live_env=True, live_config=True)
    cfg.max_borrow_wei_per_trade = borrow_cap
    gov = Governor(cfg)

    order_at_cap = FakeShadowOrder(flashloan_amount_wei=borrow_cap)
    dec_at_cap = gov.evaluate(order_at_cap, "ord_borrow_cap")
    assert dec_at_cap.checks["max_borrow_per_trade"] is True
    assert dec_at_cap.allowed is True

    order_over_cap = FakeShadowOrder(flashloan_amount_wei=borrow_cap + 1)
    dec_over_cap = gov.evaluate(order_over_cap, "ord_borrow_over")
    assert dec_over_cap.checks["max_borrow_per_trade"] is False
    assert dec_over_cap.allowed is False
    assert "max_borrow_per_trade" in dec_over_cap.reasons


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
    gov.record_outcome(gas_wei_used=8_000_000_000_000_000, realized_pnl_usd=10.0, success=True)
    assert gov.state.daily_gas_wei_used == 8_000_000_000_000_000

    # 8_000_000_000_000_000 + 3_000_000_000_000_000 = 11_000_000_000_000_000 > 10_000_000_000_000_000
    dec2 = gov.evaluate(order, "eval_gas_overflow")
    assert dec2.checks["max_gas_per_day"] is False
    assert dec2.allowed is False
    assert dec2.stop is False


def test_daily_loss_cap_counts_failed_gas_and_blocks(tmp_path: Path) -> None:
    """record_outcome with negative pnl accumulates daily_loss_usd and blocks when cap reached."""
    cfg = make_generous_config(tmp_path, live_env=True, live_config=True)
    cfg.max_loss_usd_per_day = 100.0
    gov = Governor(cfg)

    # First failed outcome
    gov.record_outcome(gas_wei_used=100_000, realized_pnl_usd=-40.0, success=False)
    assert gov.state.daily_loss_usd == 40.0
    dec1 = gov.evaluate(FakeShadowOrder(), "eval_loss_1")
    assert dec1.checks["max_loss_per_day"] is True

    # Second failed outcome
    gov.record_outcome(gas_wei_used=100_000, realized_pnl_usd=-65.0, success=False)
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
    )
    gov = Governor(cfg, state=state)

    gov.evaluate(FakeShadowOrder(), "eval_day_rollover")

    assert gov.state.daily_gas_wei_used == 0
    assert gov.state.daily_loss_usd == 0.0
    assert gov.state.consecutive_failures == 3
    assert gov.state.cumulative_loss_from_baseline_usd == 1_200.0
    assert gov.state.current_day == utc_today


def test_consecutive_failures_trip_stop(tmp_path: Path) -> None:
    """Reaching max_consecutive_failures trips stop=True until cleared by a success."""
    cfg = make_generous_config(tmp_path, live_env=True, live_config=True)
    cfg.max_consecutive_failures = 3
    gov = Governor(cfg)

    for i in range(3):
        gov.record_outcome(gas_wei_used=10_000, realized_pnl_usd=-5.0, success=False)

    dec_tripped = gov.evaluate(FakeShadowOrder(), "eval_failures_tripped")
    assert dec_tripped.checks["max_consecutive_failures"] is False
    assert dec_tripped.stop is True
    assert dec_tripped.allowed is False
    assert dec_tripped.stop_reason is not None
    assert "consecutive" in dec_tripped.stop_reason.lower()

    # Success resets consecutive failure counter
    gov.record_outcome(gas_wei_used=10_000, realized_pnl_usd=20.0, success=True)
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

    gov.record_outcome(gas_wei_used=50_000, realized_pnl_usd=-1_000.0, success=False)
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
    cfg.max_borrow_wei_per_trade = 1_000_000_000_000_000_000  # 1 ETH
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
