"""Trading gate module (governor) for shadow and live order intents.

Pre-live risk infrastructure: all orders must pass through Governor.evaluate().
Live trading is disabled by default in all configurations and environments.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Protocol, runtime_checkable


def read_live_trading_env_flag() -> bool:
    """Read LIVE_TRADING from os.environ, defaulting to 'false' if unset.

    Parses '1', 'true', 'yes' case-insensitively without stripping whitespace.
    Returns False for any other value.
    """
    val = os.environ.get("LIVE_TRADING", "false").lower()
    return val in ("1", "true", "yes")


def get_current_utc_date() -> date:
    """Return the current UTC date. Isolated for test determinism."""
    return datetime.now(timezone.utc).date()


@runtime_checkable
class ShadowOrderLike(Protocol):
    """Structural protocol defining required fields of an order intent."""

    flashloan_amount_wei: int
    gas_estimate_units: int
    gas_price_wei: int
    gas_cost_usd: float


@dataclass
class GovernorConfig:
    """Configuration for Governor risk gates and limits."""

    live_trading_env_flag: bool = False
    live_trading_config_flag: bool = False
    max_borrow_wei_per_trade: int = 0
    max_gas_wei_per_trade: int = 0
    max_gas_wei_per_day: int = 0
    max_loss_usd_per_day: float = 0.0
    max_consecutive_failures: int = 0
    total_stop_loss_usd: float = 0.0
    stop_loss_baseline_usd: float = 0.0
    kill_switch_file: Path = field(default_factory=lambda: Path("/tmp/TRADING_KILL_SWITCH"))
    audit_log_path: Path = field(default_factory=lambda: Path("/tmp/governor_audit.jsonl"))
    day_boundary_tz: str = "UTC"


@dataclass
class GovernorState:
    """In-memory running state tracked across evaluations within a process."""

    daily_gas_wei_used: int = 0
    daily_loss_usd: float = 0.0
    consecutive_failures: int = 0
    cumulative_loss_from_baseline_usd: float = 0.0
    current_day: date = field(default_factory=get_current_utc_date)

    def record_outcome(self, gas_wei_used: int, realized_pnl_usd: float, success: bool) -> None:
        """Record trade execution outcome and update running state."""
        self.daily_gas_wei_used += gas_wei_used
        loss = max(0.0, -realized_pnl_usd)
        self.daily_loss_usd += loss
        self.cumulative_loss_from_baseline_usd -= realized_pnl_usd
        if success:
            self.consecutive_failures = 0
        else:
            self.consecutive_failures += 1


@dataclass
class GovernorDecision:
    """Result of order evaluation across all risk gates."""

    allowed: bool
    stop: bool
    stop_reason: Optional[str]
    checks: Dict[str, bool]
    reasons: Dict[str, str]
    would_allow_if_live: bool
    order_id: str
    evaluated_at_utc: float


class Governor:
    """Risk gate evaluating order intents against pre-live risk limits."""

    def __init__(self, config: GovernorConfig, state: Optional[GovernorState] = None) -> None:
        self.config = config
        self.state = state if state is not None else GovernorState()

    def evaluate(self, order: ShadowOrderLike, order_id: str) -> GovernorDecision:
        """Evaluate an order intent against all gates without execution side effects.

        Does not mutate daily_gas_wei_used, daily_loss_usd, consecutive_failures,
        or cumulative_loss_from_baseline_usd. Only resets daily counters if a new
        UTC day is detected.
        """
        # Day-boundary reset
        utc_today = get_current_utc_date()
        if self.state.current_day != utc_today:
            self.state.daily_gas_wei_used = 0
            self.state.daily_loss_usd = 0.0
            self.state.current_day = utc_today

        gas_wei_estimate = order.gas_estimate_units * order.gas_price_wei
        evaluated_at = time.time()

        checks: Dict[str, bool] = {}
        reasons: Dict[str, str] = {}

        # 1. Kill switch
        kill_file = Path(self.config.kill_switch_file)
        kill_switch_active = kill_file.exists()
        checks["kill_switch"] = not kill_switch_active
        if kill_switch_active:
            reasons["kill_switch"] = f"KILL_SWITCH_FILE_PRESENT: {kill_file}"

        # 2. Live trading environment flag
        checks["live_trading_env"] = self.config.live_trading_env_flag is True
        if not checks["live_trading_env"]:
            reasons["live_trading_env"] = "LIVE_TRADING env flag is False"

        # 3. Live trading config flag
        checks["live_trading_config"] = self.config.live_trading_config_flag is True
        if not checks["live_trading_config"]:
            reasons["live_trading_config"] = "LIVE_TRADING config flag is False"

        # 4. Max borrow per trade
        checks["max_borrow_per_trade"] = order.flashloan_amount_wei <= self.config.max_borrow_wei_per_trade
        if not checks["max_borrow_per_trade"]:
            reasons["max_borrow_per_trade"] = (
                f"flashloan_amount_wei ({order.flashloan_amount_wei}) exceeds "
                f"cap ({self.config.max_borrow_wei_per_trade})"
            )

        # 5. Max gas per trade
        checks["max_gas_per_trade"] = gas_wei_estimate <= self.config.max_gas_wei_per_trade
        if not checks["max_gas_per_trade"]:
            reasons["max_gas_per_trade"] = (
                f"gas_wei_estimate ({gas_wei_estimate}) exceeds "
                f"cap ({self.config.max_gas_wei_per_trade})"
            )

        # 6. Max gas per day (state + this order's estimate)
        projected_daily_gas = self.state.daily_gas_wei_used + gas_wei_estimate
        checks["max_gas_per_day"] = projected_daily_gas <= self.config.max_gas_wei_per_day
        if not checks["max_gas_per_day"]:
            reasons["max_gas_per_day"] = (
                f"projected daily gas wei ({projected_daily_gas}) exceeds "
                f"cap ({self.config.max_gas_wei_per_day})"
            )

        # 7. Max loss per day (based on current accumulated loss before this order)
        checks["max_loss_per_day"] = self.state.daily_loss_usd < self.config.max_loss_usd_per_day
        if not checks["max_loss_per_day"]:
            reasons["max_loss_per_day"] = (
                f"current daily loss usd ({self.state.daily_loss_usd}) meets or exceeds "
                f"cap ({self.config.max_loss_usd_per_day})"
            )

        # 8. Max consecutive failures
        checks["max_consecutive_failures"] = self.state.consecutive_failures < self.config.max_consecutive_failures
        if not checks["max_consecutive_failures"]:
            reasons["max_consecutive_failures"] = (
                f"consecutive failures ({self.state.consecutive_failures}) meets or exceeds "
                f"cap ({self.config.max_consecutive_failures})"
            )

        # 9. Total stop loss
        checks["total_stop_loss"] = self.state.cumulative_loss_from_baseline_usd < self.config.total_stop_loss_usd
        if not checks["total_stop_loss"]:
            reasons["total_stop_loss"] = (
                f"cumulative loss from baseline usd ({self.state.cumulative_loss_from_baseline_usd}) meets or exceeds "
                f"total stop loss ({self.config.total_stop_loss_usd})"
            )

        # Determine stop triggers
        stop_reasons = []
        if not checks["kill_switch"]:
            stop_reasons.append(reasons["kill_switch"])
        if not checks["total_stop_loss"]:
            stop_reasons.append(reasons["total_stop_loss"])
        if not checks["max_consecutive_failures"]:
            stop_reasons.append(reasons["max_consecutive_failures"])

        stop = len(stop_reasons) > 0
        stop_reason = "; ".join(stop_reasons) if stop else None

        # Determine would_allow_if_live and allowed
        risk_checks = {k: v for k, v in checks.items() if k not in ("live_trading_env", "live_trading_config")}
        would_allow_if_live = all(risk_checks.values())
        allowed = all(checks.values())

        decision = GovernorDecision(
            allowed=allowed,
            stop=stop,
            stop_reason=stop_reason,
            checks=checks,
            reasons=reasons,
            would_allow_if_live=would_allow_if_live,
            order_id=order_id,
            evaluated_at_utc=evaluated_at,
        )

        # Append atomic audit log line
        audit_record: Dict[str, Any] = {
            "order_id": order_id,
            "evaluated_at_utc": evaluated_at,
            "allowed": allowed,
            "stop": stop,
            "stop_reason": stop_reason,
            "checks": checks,
            "reasons": reasons,
            "would_allow_if_live": would_allow_if_live,
            "flashloan_amount_wei": getattr(order, "flashloan_amount_wei", 0),
            "gas_estimate_units": getattr(order, "gas_estimate_units", 0),
            "gas_price_wei": getattr(order, "gas_price_wei", 0),
            "gas_cost_usd": getattr(order, "gas_cost_usd", 0.0),
            "est_net_profit_usd": getattr(order, "est_net_profit_usd", 0.0),
            "run_id": getattr(order, "run_id", ""),
            "target_block": getattr(order, "target_block", 0),
        }
        self._append_audit_log(audit_record)

        return decision

    def record_outcome(self, gas_wei_used: int, realized_pnl_usd: float, success: bool) -> None:
        """Delegate trade outcome recording to mutable state."""
        self.state.record_outcome(gas_wei_used, realized_pnl_usd, success)

    def _append_audit_log(self, record: Dict[str, Any]) -> None:
        """Atomic append with flush and fsync discipline."""
        audit_path = Path(self.config.audit_log_path)
        audit_path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, separators=(",", ":"), default=str) + "\n"
        with open(audit_path, "a", encoding="utf-8") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())
