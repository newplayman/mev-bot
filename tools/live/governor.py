"""Trading gate module (governor) for shadow and live order intents.

Pre-live risk infrastructure: all orders must pass through Governor.evaluate().
Live trading is disabled by default in all configurations and environments.

Lifecycle (R19-GOV):
    1. evaluate(order, order_id) -- a PURE pre-trade check. Does not mutate
       daily_gas_wei_used, daily_loss_usd, consecutive_failures, or
       cumulative_loss_from_baseline_usd. The only state it may change is the
       UTC day-boundary rollover (zeroing the *daily* counters when the clock
       has ticked into a new UTC day) -- a fact of the passage of time, not
       of the order under evaluation.
    2. On an allowed (or "would_allow_if_live") decision, the caller reserves
       that order's estimated gas against the daily gas cap by calling
       reserve(order_id, gas_wei_estimate) BEFORE going on to (attempt to)
       execute it. This is what makes the daily-gas-cap check correct for
       several orders in flight concurrently -- without a reservation, N
       orders submitted back-to-back before any of their outcomes are known
       would each see the SAME (not-yet-updated) daily_gas_wei_used and could
       collectively blow through the cap.
    3. Once the order's real-world outcome is known, the caller calls
       record_outcome(order_id, result, realized_pnl_usd, gas_spent_wei) --
       result is one of "success" / "revert" / "not_included". This is the
       ONLY place daily_gas_wei_used, daily_loss_usd,
       cumulative_loss_from_baseline_usd, and consecutive_failures actually
       change. It also releases that order_id's reservation (if any).

Every state-mutating call (the day-rollover branch of evaluate(), reserve(),
record_outcome()) persists GovernorState atomically to config.state_file (a
temp-file-then-os.replace write, fsync'd) so a process restart does not reset
a day's accumulated gas/loss or a live consecutive-failure/stop-loss trip.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Protocol, runtime_checkable

# ---------------------------------------------------------------------------
# Canonical RH-chain (chain ID 4663) token addresses, all-lowercase.
#
# Duplicated here (rather than imported from tools.radar_full_scanner, which
# already carries the canonical WETH_ADDR/USDG_ADDR/USDC_ADDR constants)
# deliberately: tools/live/governor.py is the pre-trade risk gate a future
# micro-live run depends on, and it must not carry an import-time dependency
# on the scanner's solc/web3/pycryptodome toolchain (solc in particular is
# unavailable in some sandboxes -- see this repo's known solc-only test
# failures). Both are registered in tools/protocol_constants_allowlist.toml
# ("weth"/"usdg"/"usdc" entries) so tools/check_no_synthetic.py's hex-literal
# gate already accepts them regardless of which file they appear in.
WETH_ADDR = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
USDG_ADDR = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
USDC_ADDR = "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326"

# tools/shadow/sizing.py's NetProfitResult.size_asset (copied onto
# ShadowOrder.flashloan_asset by tools/shadow/pipeline.py) is one of these
# well-known labels, not a raw address -- Governor accepts either an address
# or one of these labels and resolves it to an address through this table so
# a single evaluate() call site works for both a real live order (which may
# carry a raw address) and today's shadow ShadowOrder (which carries a
# label).
ASSET_LABEL_TO_ADDRESS: Dict[str, str] = {
    "WETH": WETH_ADDR,
    "USDG": USDG_ADDR,
    "USDC": USDC_ADDR,
}

VALID_OUTCOME_RESULTS = ("success", "revert", "not_included")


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


def default_governor_state_dir() -> Path:
    """Default on-disk directory for the governor's kill-switch, audit log,
    and persisted-state files.

    Overridable via the ATS_GOVERNOR_STATE_DIR env var. Deliberately NOT
    under /tmp (R19-GOV / audit finding M3): a live or micro-live
    deployment's kill-switch file and persisted risk counters must survive a
    routine /tmp cleanup or reboot, so the *class default* now lives under
    the user's XDG-style state directory. This is only a fallback for a
    GovernorConfig built without explicit paths -- tools/shadow/runner.py and
    tools/shadow/replay.py still REQUIRE the operator to pass
    --governor-kill-switch-file / --governor-audit-log / --governor-state-file
    explicitly whenever the Governor is enabled (see
    add_governor_cli_arguments/build_governor_from_cli_args below); this
    default only protects ad-hoc/test/script use of GovernorConfig() directly.
    """
    env_dir = os.environ.get("ATS_GOVERNOR_STATE_DIR")
    if env_dir:
        return Path(env_dir)
    return Path.home() / ".local" / "state" / "ats" / "governor"


def _atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    """Write `payload` to `path` as JSON, atomically (temp file + os.replace,
    fsync'd both on the temp file and the containing directory) so a crash or
    concurrent read never observes a partially-written state file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, separators=(",", ":"), sort_keys=True, default=str)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    finally:
        # os.replace() already removed the temp file on success; this only
        # cleans up if json.dump/fsync raised before the replace happened.
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
    try:
        dir_fd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        # Directory fsync is best-effort (not supported on every platform);
        # the file itself is already durably written and atomically renamed.
        pass


@runtime_checkable
class ShadowOrderLike(Protocol):
    """Structural protocol defining required fields of an order intent."""

    flashloan_amount_wei: int
    flashloan_asset: str
    gas_estimate_units: int
    gas_price_wei: int
    gas_cost_usd: float


@dataclass
class GovernorConfig:
    """Configuration for Governor risk gates and limits.

    All limits default fail-closed (0 / 0.0 / empty): a Governor constructed
    with no explicit limits allows nothing, per audit finding M3.
    """

    live_trading_env_flag: bool = False
    live_trading_config_flag: bool = False
    # Per-asset max borrow, keyed by LOWERCASE token address (see
    # ASSET_LABEL_TO_ADDRESS above for the label->address resolution
    # evaluate() applies before this lookup). Deliberately NOT a single
    # scalar (audit finding M3 #2): USDG/USDC are 6-decimal tokens and WETH
    # is an 18-decimal token, so one wei cap applied to both either
    # (accidentally) allows a USDG/USDC borrow a trillion times larger than
    # intended, or (accidentally) blocks every real WETH trade -- neither is
    # a case where getting the units wrong should ever accidentally OPEN the
    # gate. An asset with no entry here is rejected (fail-closed), never
    # silently unlimited.
    max_borrow_wei_per_trade_by_asset: Dict[str, int] = field(default_factory=dict)
    max_gas_wei_per_trade: int = 0
    max_gas_wei_per_day: int = 0
    max_loss_usd_per_day: float = 0.0
    max_consecutive_failures: int = 0
    total_stop_loss_usd: float = 0.0
    stop_loss_baseline_usd: float = 0.0
    kill_switch_file: Path = field(default_factory=lambda: default_governor_state_dir() / "TRADING_KILL_SWITCH")
    audit_log_path: Path = field(default_factory=lambda: default_governor_state_dir() / "governor_audit.jsonl")
    state_file: Path = field(default_factory=lambda: default_governor_state_dir() / "governor_state.json")
    day_boundary_tz: str = "UTC"


@dataclass
class GovernorState:
    """Running state tracked across evaluations, persisted to disk so a
    process restart does not reset a day's accumulated gas/loss or a live
    consecutive-failure/total-stop-loss trip."""

    daily_gas_wei_used: int = 0
    daily_loss_usd: float = 0.0
    consecutive_failures: int = 0
    cumulative_loss_from_baseline_usd: float = 0.0
    current_day: date = field(default_factory=get_current_utc_date)
    # R19-GOV: gas reserved by orders that were let through evaluate() but
    # whose real outcome (record_outcome) has not landed yet -- see the
    # module docstring's step 2. NOT reset on a day rollover: these
    # represent genuinely in-flight orders, independent of which day their
    # eventual outcome lands in.
    daily_gas_wei_reserved: int = 0
    pending_orders: Dict[str, int] = field(default_factory=dict)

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

    def to_dict(self) -> Dict[str, Any]:
        return {
            "daily_gas_wei_used": self.daily_gas_wei_used,
            "daily_loss_usd": self.daily_loss_usd,
            "consecutive_failures": self.consecutive_failures,
            "cumulative_loss_from_baseline_usd": self.cumulative_loss_from_baseline_usd,
            "current_day": self.current_day.isoformat(),
            "daily_gas_wei_reserved": self.daily_gas_wei_reserved,
            "pending_orders": dict(self.pending_orders),
        }

    @classmethod
    def from_dict(cls, payload: Dict[str, Any]) -> "GovernorState":
        return cls(
            daily_gas_wei_used=int(payload.get("daily_gas_wei_used", 0)),
            daily_loss_usd=float(payload.get("daily_loss_usd", 0.0)),
            consecutive_failures=int(payload.get("consecutive_failures", 0)),
            cumulative_loss_from_baseline_usd=float(payload.get("cumulative_loss_from_baseline_usd", 0.0)),
            current_day=date.fromisoformat(payload["current_day"]) if payload.get("current_day") else get_current_utc_date(),
            daily_gas_wei_reserved=int(payload.get("daily_gas_wei_reserved", 0)),
            pending_orders={str(k): int(v) for k, v in dict(payload.get("pending_orders", {})).items()},
        )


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


def _resolve_asset_address(asset_identifier: str) -> Optional[str]:
    """Resolves an order's asset identifier (a raw lowercase address, OR one
    of the well-known labels in ASSET_LABEL_TO_ADDRESS) to a lowercase
    address. Returns None for anything else -- callers MUST treat that as
    fail-closed (no per-asset cap can be found for an unknown asset)."""
    if not asset_identifier:
        return None
    upper = asset_identifier.upper()
    if upper in ASSET_LABEL_TO_ADDRESS:
        return ASSET_LABEL_TO_ADDRESS[upper]
    lowered = asset_identifier.lower()
    if lowered.startswith("0x") and len(lowered) == 42:
        return lowered
    return None


class Governor:
    """Risk gate evaluating order intents against pre-live risk limits."""

    def __init__(self, config: GovernorConfig, state: Optional[GovernorState] = None) -> None:
        self.config = config
        if state is not None:
            self.state = state
        else:
            self.state = self._load_state() or GovernorState()

    # -- persistence ---------------------------------------------------

    def _load_state(self) -> Optional[GovernorState]:
        """Load persisted state from config.state_file, if present.
        Returns None (fresh state) if the file does not exist. A corrupt/
        unreadable state file raises rather than silently starting fresh --
        silently forgetting a live day's accumulated gas/loss/consecutive-
        failures on a restart is exactly the fail-open bug R19-GOV exists to
        close."""
        state_path = Path(self.config.state_file)
        if not state_path.exists():
            return None
        with open(state_path, "r", encoding="utf-8") as f:
            payload = json.load(f)
        return GovernorState.from_dict(payload)

    def _persist_state(self) -> None:
        _atomic_write_json(Path(self.config.state_file), self.state.to_dict())

    def _maybe_rollover_day(self) -> bool:
        """Resets the *daily* counters (not daily_gas_wei_reserved/
        pending_orders, and never consecutive_failures/
        cumulative_loss_from_baseline_usd) when the UTC date has advanced
        since state.current_day. Returns True if a rollover happened."""
        utc_today = get_current_utc_date()
        if self.state.current_day == utc_today:
            return False
        self.state.daily_gas_wei_used = 0
        self.state.daily_loss_usd = 0.0
        self.state.current_day = utc_today
        return True

    # -- lifecycle -------------------------------------------------------

    def evaluate(self, order: ShadowOrderLike, order_id: str) -> GovernorDecision:
        """Evaluate an order intent against all gates without execution side
        effects. See the module docstring's lifecycle for the full picture:
        this is step 1, a PURE check -- it does not mutate
        daily_gas_wei_used, daily_loss_usd, consecutive_failures, or
        cumulative_loss_from_baseline_usd. It only resets the daily counters
        (and persists that reset) if a new UTC day is detected."""
        if self._maybe_rollover_day():
            self._persist_state()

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

        # 4. Max borrow per trade -- PER ASSET (R19-GOV #2), fail-closed for
        # an asset this config has no cap for (including one that fails to
        # resolve to a known address/label at all).
        asset_identifier = getattr(order, "flashloan_asset", "") or ""
        asset_address = _resolve_asset_address(asset_identifier)
        asset_cap = (
            self.config.max_borrow_wei_per_trade_by_asset.get(asset_address)
            if asset_address is not None
            else None
        )
        if asset_address is None:
            checks["max_borrow_per_trade"] = False
            reasons["max_borrow_per_trade"] = (
                f"UNKNOWN_ASSET: flashloan_asset {asset_identifier!r} does not resolve to a known "
                f"token address or label ({sorted(ASSET_LABEL_TO_ADDRESS)}) -- fail-closed"
            )
        elif asset_cap is None:
            checks["max_borrow_per_trade"] = False
            reasons["max_borrow_per_trade"] = (
                f"NO_CAP_CONFIGURED: no max_borrow_wei_per_trade_by_asset entry for asset "
                f"{asset_identifier!r} (resolved address {asset_address}) -- fail-closed"
            )
        else:
            checks["max_borrow_per_trade"] = order.flashloan_amount_wei <= asset_cap
            if not checks["max_borrow_per_trade"]:
                reasons["max_borrow_per_trade"] = (
                    f"flashloan_amount_wei ({order.flashloan_amount_wei}) for asset {asset_identifier!r} "
                    f"exceeds cap ({asset_cap})"
                )

        # 5. Max gas per trade
        checks["max_gas_per_trade"] = gas_wei_estimate <= self.config.max_gas_wei_per_trade
        if not checks["max_gas_per_trade"]:
            reasons["max_gas_per_trade"] = (
                f"gas_wei_estimate ({gas_wei_estimate}) exceeds "
                f"cap ({self.config.max_gas_wei_per_trade})"
            )

        # 6. Max gas per day (recorded usage + still-outstanding reservations
        # for orders whose outcome is not known yet + this order's estimate
        # -- see the module docstring's step 2 for why reservations matter).
        projected_daily_gas = self.state.daily_gas_wei_used + self.state.daily_gas_wei_reserved + gas_wei_estimate
        checks["max_gas_per_day"] = projected_daily_gas <= self.config.max_gas_wei_per_day
        if not checks["max_gas_per_day"]:
            reasons["max_gas_per_day"] = (
                f"projected daily gas wei ({projected_daily_gas}, of which "
                f"{self.state.daily_gas_wei_reserved} reserved by orders still awaiting outcome) exceeds "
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
            "flashloan_asset": asset_identifier,
            "flashloan_asset_resolved_address": asset_address,
            "gas_estimate_units": getattr(order, "gas_estimate_units", 0),
            "gas_price_wei": getattr(order, "gas_price_wei", 0),
            "gas_cost_usd": getattr(order, "gas_cost_usd", 0.0),
            "est_net_profit_usd": getattr(order, "est_net_profit_usd", 0.0),
            "run_id": getattr(order, "run_id", ""),
            "target_block": getattr(order, "target_block", 0),
            "daily_gas_wei_used": self.state.daily_gas_wei_used,
            "daily_gas_wei_reserved": self.state.daily_gas_wei_reserved,
            "daily_loss_usd": self.state.daily_loss_usd,
            "consecutive_failures": self.state.consecutive_failures,
            "cumulative_loss_from_baseline_usd": self.state.cumulative_loss_from_baseline_usd,
        }
        self._append_audit_log(audit_record)

        return decision

    def reserve(self, order_id: str, gas_wei_estimate: int) -> None:
        """Step 2 of the lifecycle: reserve `gas_wei_estimate` against the
        daily gas cap for an order that evaluate() allowed (or would have
        allowed live), before its real outcome is known. Idempotent-ish per
        order_id: reserving the same order_id twice overwrites the earlier
        reservation amount rather than double-counting it."""
        if self._maybe_rollover_day():
            pass  # daily counters reset; reservation itself is day-independent
        previous = self.state.pending_orders.get(order_id, 0)
        self.state.daily_gas_wei_reserved += gas_wei_estimate - previous
        self.state.pending_orders[order_id] = gas_wei_estimate
        self._persist_state()

    def record_outcome(
        self,
        order_id: str,
        result: str,
        realized_pnl_usd: float,
        gas_spent_wei: int,
    ) -> None:
        """Step 3 of the lifecycle: record a completed order's real outcome.

        `result` must be one of "success", "revert", or "not_included".
        "success" resets consecutive_failures to 0; "revert" and
        "not_included" both count as a failure toward
        max_consecutive_failures. Releases order_id's reservation (from
        reserve()), if any, regardless of outcome. Persists state
        atomically afterward.
        """
        if result not in VALID_OUTCOME_RESULTS:
            raise ValueError(f"result must be one of {VALID_OUTCOME_RESULTS}, got {result!r}")
        self._maybe_rollover_day()
        reserved = self.state.pending_orders.pop(order_id, None)
        if reserved is not None:
            self.state.daily_gas_wei_reserved = max(0, self.state.daily_gas_wei_reserved - reserved)
        success = result == "success"
        self.state.record_outcome(gas_spent_wei, realized_pnl_usd, success)
        self._persist_state()

    def _append_audit_log(self, record: Dict[str, Any]) -> None:
        """Atomic append with flush and fsync discipline."""
        audit_path = Path(self.config.audit_log_path)
        audit_path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, separators=(",", ":"), default=str) + "\n"
        with open(audit_path, "a", encoding="utf-8") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())


# ---------------------------------------------------------------------------
# CLI wiring shared by tools/shadow/runner.py and tools/shadow/replay.py.
#
# Centralized here (rather than duplicated per-entrypoint, as it was before
# R19-GOV) so the two never drift on which governor options are required or
# how they map onto GovernorConfig.

def add_governor_cli_arguments(p: Any) -> None:
    """Registers all --governor-* flags on an argparse.ArgumentParser. The
    Governor stays fully opt-in: omitting --governor-audit-log disables it
    entirely (see build_governor_from_cli_args)."""
    p.add_argument("--governor-audit-log", type=Path, default=None,
                    help="Path to governor audit log JSONL file (enables Governor if specified).")
    p.add_argument("--governor-state-file", type=Path, default=None,
                    help="Path to governor persisted-state JSON file (required if governor enabled) "
                         "-- state (daily gas/loss, consecutive failures, cumulative loss) survives "
                         "process restarts via this file.")
    p.add_argument("--governor-kill-switch-file", type=Path, default=None,
                    help="Path to kill switch file (required if governor enabled).")
    p.add_argument("--governor-max-borrow-wei-per-trade-weth", type=int, default=None,
                    help=f"Max borrow in wei per trade for WETH ({WETH_ADDR}, 18 decimals; "
                         "required if governor enabled).")
    p.add_argument("--governor-max-borrow-wei-per-trade-usdg", type=int, default=None,
                    help=f"Max borrow in wei per trade for USDG ({USDG_ADDR}, 6 decimals; "
                         "required if governor enabled).")
    p.add_argument("--governor-max-borrow-wei-per-trade-usdc", type=int, default=None,
                    help=f"Max borrow in wei per trade for USDC ({USDC_ADDR}, 6 decimals; "
                         "required if governor enabled).")
    p.add_argument("--governor-max-gas-wei-per-trade", type=int, default=None,
                    help="Max gas in wei per trade (required if governor enabled).")
    p.add_argument("--governor-max-gas-wei-per-day", type=int, default=None,
                    help="Max gas in wei per day (required if governor enabled).")
    p.add_argument("--governor-max-loss-usd-per-day", type=float, default=None,
                    help="Max loss in USD per day (required if governor enabled).")
    p.add_argument("--governor-max-consecutive-failures", type=int, default=None,
                    help="Max consecutive failures before stopping (required if governor enabled).")
    p.add_argument("--governor-total-stop-loss-usd", type=float, default=None,
                    help="Total stop loss in USD (required if governor enabled).")
    p.add_argument("--governor-stop-loss-baseline-usd", type=float, default=None,
                    help="Stop loss baseline in USD (required if governor enabled).")
    p.add_argument("--governor-live-trading-config-flag", action="store_true", default=False,
                    help="Config-side half of LIVE_TRADING gate (default False).")


def build_governor_from_cli_args(p: Any, args: Any) -> Optional["Governor"]:
    """Builds a Governor from parsed CLI args (see add_governor_cli_arguments),
    or returns None if the Governor was not opted into (--governor-audit-log
    omitted). Calls p.error(...) (which exits) if the Governor was opted into
    but any other required --governor-* option is missing -- callers must
    pass explicit paths/limits; there is no implicit-default path here (audit
    finding M3 #3)."""
    if args.governor_audit_log is None:
        print("[*] Governor disabled (no --governor-audit-log given); no risk-layer statistics will be produced this run.")
        return None

    required_gov_args = [
        ("--governor-state-file", args.governor_state_file),
        ("--governor-kill-switch-file", args.governor_kill_switch_file),
        ("--governor-max-borrow-wei-per-trade-weth", args.governor_max_borrow_wei_per_trade_weth),
        ("--governor-max-borrow-wei-per-trade-usdg", args.governor_max_borrow_wei_per_trade_usdg),
        ("--governor-max-borrow-wei-per-trade-usdc", args.governor_max_borrow_wei_per_trade_usdc),
        ("--governor-max-gas-wei-per-trade", args.governor_max_gas_wei_per_trade),
        ("--governor-max-gas-wei-per-day", args.governor_max_gas_wei_per_day),
        ("--governor-max-loss-usd-per-day", args.governor_max_loss_usd_per_day),
        ("--governor-max-consecutive-failures", args.governor_max_consecutive_failures),
        ("--governor-total-stop-loss-usd", args.governor_total_stop_loss_usd),
        ("--governor-stop-loss-baseline-usd", args.governor_stop_loss_baseline_usd),
    ]
    missing = [flag for flag, val in required_gov_args if val is None]
    if missing:
        p.error(f"--governor-audit-log was provided, but the following required governor options are missing: {', '.join(missing)}")

    live_env = read_live_trading_env_flag()
    governor_config = GovernorConfig(
        live_trading_env_flag=live_env,
        live_trading_config_flag=args.governor_live_trading_config_flag,
        max_borrow_wei_per_trade_by_asset={
            WETH_ADDR: args.governor_max_borrow_wei_per_trade_weth,
            USDG_ADDR: args.governor_max_borrow_wei_per_trade_usdg,
            USDC_ADDR: args.governor_max_borrow_wei_per_trade_usdc,
        },
        max_gas_wei_per_trade=args.governor_max_gas_wei_per_trade,
        max_gas_wei_per_day=args.governor_max_gas_wei_per_day,
        max_loss_usd_per_day=args.governor_max_loss_usd_per_day,
        max_consecutive_failures=args.governor_max_consecutive_failures,
        total_stop_loss_usd=args.governor_total_stop_loss_usd,
        stop_loss_baseline_usd=args.governor_stop_loss_baseline_usd,
        kill_switch_file=args.governor_kill_switch_file,
        audit_log_path=args.governor_audit_log,
        state_file=args.governor_state_file,
    )
    governor = Governor(governor_config)
    print(f"[*] Governor enabled: LIVE_TRADING env={live_env} config={args.governor_live_trading_config_flag} "
          f"-> effective={live_env and args.governor_live_trading_config_flag} (both must be True to ever allow a real trade)")
    return governor
