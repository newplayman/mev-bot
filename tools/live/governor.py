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
       result is one of "success" / "revert" / "not_included" /
       "expired_unknown" / "skipped_onchain". This is the ONLY place daily_gas_wei_used,
       daily_loss_usd, cumulative_loss_from_baseline_usd, and
       consecutive_failures actually change. It also releases that
       order_id's reservation (if any).
       For "skipped_onchain" (ArbExecutorV2 emitted ArbSkipped): gas spent and loss
       are booked against daily limits; consecutive_failures increments if
       config.skip_counts_as_failure is True (default), or remains unchanged if False.

A reservation that is NEVER resolved by record_outcome() (a shadow closing
watch that times out STILL_OPEN, a live tx whose receipt never arrives) would
otherwise leak forever: daily_gas_wei_reserved would stay inflated by orders
that spent zero real gas, permanently biasing max_gas_per_day against later,
unrelated orders in the same session (Q1 review of PR #64, confirmed by a
20-order reservation-leak repro that rejected orders from #4 onward on
phantom reservations with daily_gas_wei_used == 0 the entire time). Two
independent mechanisms close this:
  - evaluate() expires any reservation older than
    config.reservation_ttl_seconds (default 120s) BEFORE running its own
    checks, via the same "expired_unknown" accounting record_outcome() uses:
    releases the reservation and charges the FULL originally-reserved gas
    estimate (the worst case) to daily_gas_wei_used, with NO pnl change and
    NO change to consecutive_failures (an unknown outcome is neither a
    success nor a failure). This also runs once whenever a Governor loads
    persisted state from disk (a previous process's stale reservations).
  - tools/shadow/pipeline.py calls record_outcome(result="expired_unknown")
    directly the moment a closing watch resolves STILL_OPEN (any
    reason_code) or is finalized at shutdown -- see
    SignalPipeline._record_governor_simulated_outcome -- rather than waiting
    out the TTL.

If config.state_file exists but cannot be parsed as valid persisted state
(corrupted, truncated, from an incompatible future format), the Governor
does NOT crash and does NOT silently start fresh as if nothing had happened:
the bad file is renamed aside (state_file.corrupt-<UTC timestamp>) and this
Governor instance answers every evaluate() call with a hard
reject+stop (reason STATE_CORRUPT) for its entire lifetime -- an operator
must inspect the quarantined file and restart the process (see
tools/live/GOVERNOR_NOTES.md's "Recovering from a corrupt state file"
section) before trading resumes. This is a fail-closed choice: a real
prior day's risk counters may be sitting in that quarantined file, and
silently discarding them (starting a fresh GovernorState()) could re-open a
kill-switch/stop-loss/consecutive-failure trip that was legitimately active.

Every state-mutating call (the day-rollover/reservation-expiry branches of
evaluate(), reserve(), record_outcome()) persists GovernorState atomically to
config.state_file (a temp-file-then-os.replace write, fsync'd) so a process
restart does not reset a day's accumulated gas/loss or a live
consecutive-failure/stop-loss trip.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Protocol, runtime_checkable
from zoneinfo import ZoneInfo
import stat as _stat

try:
    from tools.live.durability import AUX_FILENAMES
except ImportError:
    AUX_FILENAMES = frozenset()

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

VALID_OUTCOME_RESULTS = ("success", "revert", "not_included", "expired_unknown", "skipped_onchain")

# Q1 review of PR #64: a reservation whose real outcome never arrives (a
# shadow closing watch that never resolves, a live tx whose receipt never
# shows up) must not leak forever -- see the module docstring. This is the
# default; configurable via --governor-reservation-ttl-seconds.
DEFAULT_RESERVATION_TTL_SECONDS = 120.0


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


atomic_write_json = _atomic_write_json



@runtime_checkable
class ShadowOrderLike(Protocol):
    """Structural protocol defining required fields of an order intent."""

    flashloan_amount_wei: int
    flashloan_asset: str
    gas_estimate_units: int
    gas_price_wei: int
    gas_cost_usd: float



def kill_file_present(path: Any) -> bool:
    """THE kill-file test shared by the runner, the Governor, the submitter and the admin tools. Fail CLOSED: only a
    clean FileNotFoundError under a reachable parent directory means "no kill". Any other OSError (permissions,
    loop, not-a-directory ...), a dangling symlink (lstat sees it), an empty path or a vanished parent directory
    counts as triggered."""
    if path is None or str(path) == "":
        return True
    p = os.path.abspath(os.path.expanduser(str(path)))
    try:
        os.lstat(p)
    except FileNotFoundError:
        try:
            return not _stat.S_ISDIR(os.stat(os.path.dirname(p)).st_mode)
        except OSError:
            return True
    except OSError:
        return True
    return True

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
    # R20-LIVE (A8): the operator's MEASURED funded equity (USD) at run start. No longer a dead
    # field: when evaluate() is handed `eoa_equity_usd`, the total-stop-loss gate additionally
    # requires `stop_loss_baseline_usd - eoa_equity_usd < total_stop_loss_usd` (a balance-based
    # drawdown that does not depend on the pnl accounting being right). 0.0 disables that half.
    stop_loss_baseline_usd: float = 0.0
    kill_switch_file: Path = field(default_factory=lambda: default_governor_state_dir() / "TRADING_KILL_SWITCH")
    # R20-LIVE-RUN: True => the kill file is tested with `kill_file_present` (fail CLOSED: an unreadable path or a
    # missing parent directory counts as triggered). False keeps the historical `Path.exists()` (the shadow runner).
    kill_switch_fail_closed: bool = False
    audit_log_path: Path = field(default_factory=lambda: default_governor_state_dir() / "governor_audit.jsonl")
    state_file: Path = field(default_factory=lambda: default_governor_state_dir() / "governor_state.json")
    # R20-LIVE (A8): IANA tz name whose calendar-day boundary resets the *daily* counters. "UTC"
    # (the default) keeps the historical behaviour byte-for-byte; any other value is now honoured
    # (it used to be a dead field). An unknown tz name raises at Governor construction (fail-closed).
    day_boundary_tz: str = "UTC"
    # R20-LIVE (A8): EOA gas-balance floor (wei). 0 disables the gate (shadow/replay never pass a
    # balance). When > 0, evaluate() rejects+stops unless the caller passes `eoa_balance_wei` and
    # `eoa_balance_wei - reserved_gas - this_order_gas >= min_eoa_balance_wei` (post-trade floor).
    min_eoa_balance_wei: int = 0
    # R20-LIVE (A8): worst-case USD loss charged for an in-flight reservation that was created
    # WITHOUT an explicit worst_loss_usd (legacy callers such as the shadow pipeline). 0.0 keeps the
    # old shadow behaviour; the live ledger always passes an explicit per-order value.
    inflight_worst_loss_usd_default: float = 0.0
    # R20-LIVE: hard cap on the total number of orders ever reserved by this state file (canary = 1,
    # window = 20). None = unlimited (shadow/replay and every pre-existing caller). Counted at reserve(),
    # never reset by a day rollover; reaching it is a stop (the stage is over).
    max_orders_total: Optional[int] = None
    # Q1 review of PR #64: how long a reservation (from reserve()) may sit
    # unresolved before evaluate() force-expires it via the
    # "expired_unknown" accounting path -- see the module docstring. A
    # reservation this old almost certainly means its order's outcome will
    # never arrive through normal channels (a live tx receipt query gave up,
    # a shadow closing watch already timed out some other way).
    reservation_ttl_seconds: float = DEFAULT_RESERVATION_TTL_SECONDS
    # R20-LIVE: whether an ArbSkipped outcome counts as a failure against max_consecutive_failures.
    # Defaults to True (most conservative: back-to-back skips trip the consecutive-failures breaker).
    # When False, skipped_onchain is recorded as success=None (gas/loss charged against daily caps,
    # but consecutive_failures unchanged).
    skip_counts_as_failure: bool = True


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
    # Q1 review of PR #64: each entry is now
    # {"gas_wei_estimate": int, "created_at_utc": float, "target_block": Optional[int]}
    # (was a bare int) -- created_at_utc backs the TTL expiry described in
    # the module docstring, target_block is optional caller-supplied context
    # for audit/debugging only (never used in any gate calculation).
    pending_orders: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    # Q1 review of PR #64: count of reservations force-expired as
    # "expired_unknown" (via TTL or an explicit STILL_OPEN/shutdown call) --
    # kept separate from consecutive_failures/daily_loss_usd since an
    # expired-unknown outcome is neither a measured success nor a measured
    # failure.
    expired_unknown_count: int = 0
    # R20-LIVE: number of distinct order_ids ever reserved (see GovernorConfig.max_orders_total).
    orders_total: int = 0

    def record_outcome(self, gas_wei_used: int, realized_pnl_usd: float, success: Optional[bool]) -> None:
        """Record trade execution outcome and update running state.

        `success`: True resets consecutive_failures to 0, False increments
        it, and None (the "expired_unknown" case -- see module docstring)
        leaves it completely unchanged: an outcome that was never actually
        observed is neither a measured success nor a measured failure.
        """
        self.daily_gas_wei_used += gas_wei_used
        loss = max(0.0, -realized_pnl_usd)
        self.daily_loss_usd += loss
        self.cumulative_loss_from_baseline_usd -= realized_pnl_usd
        if success is True:
            self.consecutive_failures = 0
        elif success is False:
            self.consecutive_failures += 1

    def to_dict(self) -> Dict[str, Any]:
        return {
            "daily_gas_wei_used": self.daily_gas_wei_used,
            "daily_loss_usd": self.daily_loss_usd,
            "consecutive_failures": self.consecutive_failures,
            "cumulative_loss_from_baseline_usd": self.cumulative_loss_from_baseline_usd,
            "current_day": self.current_day.isoformat(),
            "daily_gas_wei_reserved": self.daily_gas_wei_reserved,
            "pending_orders": {k: dict(v) for k, v in self.pending_orders.items()},
            "expired_unknown_count": self.expired_unknown_count,
            "orders_total": self.orders_total,
        }

    @classmethod
    def from_dict(cls, payload: Dict[str, Any]) -> "GovernorState":
        raw_pending = dict(payload.get("pending_orders", {}))
        pending_orders: Dict[str, Dict[str, Any]] = {}
        for order_id, entry in raw_pending.items():
            if isinstance(entry, dict):
                pending_orders[str(order_id)] = {
                    "gas_wei_estimate": int(entry.get("gas_wei_estimate", 0)),
                    "created_at_utc": float(entry.get("created_at_utc", 0.0)),
                    "target_block": entry.get("target_block"),
                }
                if entry.get("worst_loss_usd") is not None:
                    # R20-LIVE (A8): per-order worst-case USD loss, optional (absent for legacy entries).
                    pending_orders[str(order_id)]["worst_loss_usd"] = float(entry["worst_loss_usd"])
            else:
                # Backward compat with the pre-TTL format (order_id ->
                # bare gas_wei_estimate int, no created_at_utc). Treated as
                # infinitely old (created_at_utc=0.0) so it is force-expired
                # the moment TTL expiry next runs (on this load, or the next
                # evaluate()) rather than silently kept around forever with
                # no age to judge it by.
                pending_orders[str(order_id)] = {
                    "gas_wei_estimate": int(entry), "created_at_utc": 0.0, "target_block": None,
                }
        return cls(
            daily_gas_wei_used=int(payload.get("daily_gas_wei_used", 0)),
            daily_loss_usd=float(payload.get("daily_loss_usd", 0.0)),
            consecutive_failures=int(payload.get("consecutive_failures", 0)),
            cumulative_loss_from_baseline_usd=float(payload.get("cumulative_loss_from_baseline_usd", 0.0)),
            current_day=date.fromisoformat(payload["current_day"]) if payload.get("current_day") else get_current_utc_date(),
            daily_gas_wei_reserved=int(payload.get("daily_gas_wei_reserved", 0)),
            pending_orders=pending_orders,
            expired_unknown_count=int(payload.get("expired_unknown_count", 0)),
            orders_total=int(payload.get("orders_total", 0)),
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


_ALL_CHECK_KEYS = (
    "kill_switch", "live_trading_env", "live_trading_config", "max_borrow_per_trade",
    "max_gas_per_trade", "max_gas_per_day", "max_loss_per_day", "max_consecutive_failures",
    "total_stop_loss",
)


def _locked(fn):
    """R20-LIVE (A8): serialise every state-touching public Governor method on the instance's
    re-entrant lock (evaluate -> _expire_stale_reservations -> _persist_state re-enter it). Without
    this two threads could interleave a read-modify-write of GovernorState and persist a torn
    mix, or both pass the daily cap on the same headroom."""
    import functools

    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return fn(self, *args, **kwargs)

    return wrapper


class Governor:
    """Risk gate evaluating order intents against pre-live risk limits."""

    def __init__(self, config: GovernorConfig, state: Optional[GovernorState] = None, durability: Optional[Any] = None) -> None:
        self.config = config
        self.durability = durability
        # R20-LIVE (A8): thread lock, see _locked.
        self._lock = threading.RLock()
        # R20-LIVE (A8): resolve the day-boundary tz up front; an unknown name raises here (fail-closed)
        # rather than silently falling back to UTC mid-run.
        self._tz: Optional[ZoneInfo] = (
            None if (config.day_boundary_tz or "UTC").upper() == "UTC" else ZoneInfo(config.day_boundary_tz)
        )
        # Q1 review of PR #64: set (and stays set for this instance's whole
        # lifetime) the moment a persisted state file exists but cannot be
        # parsed -- see _quarantine_corrupt_state_file and the module
        # docstring. Bypassed entirely when the caller passes `state=`
        # explicitly (matches the existing bypass-persisted-file behavior).
        self._corrupt_state_reason: Optional[str] = None
        if state is not None:
            self.state = state
        else:
            loaded = self._load_state()
            if loaded is not None:
                self.state = loaded
                # "expiry must also run on Governor load" (Q1 review): a
                # reservation from a previous process instance that already
                # exceeded the TTL while this process was down/restarting
                # must not sit there un-accounted-for indefinitely.
                self._expire_stale_reservations()
            else:
                self.state = GovernorState()
                # R20-LIVE (A8): a fresh state starts on the configured tz's calendar day.
                self.state.current_day = self._today()

    def _today(self) -> date:
        """The current calendar day in config.day_boundary_tz (UTC by default; the UTC path still goes
        through get_current_utc_date() so its test-determinism seam is unchanged)."""
        if self._tz is None:
            return get_current_utc_date()
        return datetime.now(self._tz).date()

    # -- persistence ---------------------------------------------------

    def _load_state(self) -> Optional[GovernorState]:
        """Load persisted state from config.state_file, if present.
        Returns None (fresh state) if the file does not exist. A corrupt/
        unreadable state file does NOT crash and does NOT silently start
        fresh: it is quarantined (renamed aside) and this Governor instance
        is put into a permanent reject-everything state -- see
        _quarantine_corrupt_state_file and the module docstring."""
        state_path = Path(self.config.state_file)
        if not state_path.exists():
            return None
        try:
            with open(state_path, "r", encoding="utf-8") as f:
                payload = json.load(f)
            return GovernorState.from_dict(payload)
        except (json.JSONDecodeError, KeyError, ValueError, TypeError, OSError) as exc:
            self._quarantine_corrupt_state_file(state_path, exc)
            return None

    def _quarantine_corrupt_state_file(self, state_path: Path, exc: Exception) -> None:
        """Renames an unreadable/unparseable state file aside to
        `<state_path>.corrupt-<UTC timestamp>` (never deletes it -- it may
        hold real, recoverable risk-counter history) and records the reason
        so evaluate() rejects everything from here on. See
        tools/live/GOVERNOR_NOTES.md's "Recovering from a corrupt state
        file" for the operator procedure."""
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        quarantine_path = state_path.with_name(f"{state_path.name}.corrupt-{ts}")
        try:
            os.replace(state_path, quarantine_path)
            quarantine_note = str(quarantine_path)
        except OSError as rename_exc:
            # Even the rename failed (e.g. permissions) -- still refuse to
            # proceed as if nothing were wrong; the reason string records
            # both failures for whoever reads the audit log / logs.
            quarantine_note = f"(could not rename aside: {type(rename_exc).__name__}: {rename_exc})"
        self._corrupt_state_reason = (
            f"state file {state_path} was unreadable/corrupt ({type(exc).__name__}: {exc}); "
            f"quarantined to {quarantine_note}. An operator must inspect it and restart this "
            f"process (see tools/live/GOVERNOR_NOTES.md) before trading resumes."
        )

    def _persist_state(self) -> None:
        _atomic_write_json(Path(self.config.state_file), self.state.to_dict())

    def _maybe_rollover_day(self) -> bool:
        """Resets the *daily* counters (not daily_gas_wei_reserved/
        pending_orders, and never consecutive_failures/
        cumulative_loss_from_baseline_usd) when the UTC date has advanced
        since state.current_day. Returns True if a rollover happened."""
        utc_today = self._today()
        if self.state.current_day == utc_today:
            return False
        self.state.daily_gas_wei_used = 0
        self.state.daily_loss_usd = 0.0
        self.state.current_day = utc_today
        return True

    def _inflight_worst_loss_usd(self) -> float:
        """R20-LIVE (A8): sum of the worst-case USD loss of every reservation still awaiting its
        outcome (entries without an explicit worst_loss_usd are charged
        config.inflight_worst_loss_usd_default)."""
        default = float(self.config.inflight_worst_loss_usd_default)
        total = 0.0
        for entry in self.state.pending_orders.values():
            value = entry.get("worst_loss_usd")
            total += float(value) if value is not None else default
        return total

    # -- reservation expiry (Q1 review of PR #64) -------------------------

    def _apply_expired_unknown(self, order_id: str, audit_event: str) -> bool:
        """Releases order_id's reservation (if any) and charges the FULL
        originally-reserved gas estimate to daily_gas_wei_used (the worst
        case -- we genuinely do not know what really happened), with no pnl
        change and no effect on consecutive_failures. Returns False (no-op)
        if order_id had no outstanding reservation. Does NOT persist by
        itself -- callers persist once after (batching a whole TTL sweep
        into one write)."""
        reserved = self.state.pending_orders.pop(order_id, None)
        if reserved is None:
            return False
        gas_wei_estimate = reserved["gas_wei_estimate"]
        self.state.daily_gas_wei_reserved = max(0, self.state.daily_gas_wei_reserved - gas_wei_estimate)
        self.state.record_outcome(gas_wei_estimate, 0.0, None)
        self.state.expired_unknown_count += 1
        self._append_audit_log({
            "event": audit_event,
            "order_id": order_id,
            "gas_wei_estimate_expired": gas_wei_estimate,
            "reservation_created_at_utc": reserved.get("created_at_utc"),
            "reservation_age_seconds": time.time() - reserved.get("created_at_utc", time.time()),
            "target_block": reserved.get("target_block"),
            "expired_at_utc": time.time(),
            "daily_gas_wei_used": self.state.daily_gas_wei_used,
            "daily_gas_wei_reserved": self.state.daily_gas_wei_reserved,
            "expired_unknown_count": self.state.expired_unknown_count,
        })
        return True

    @_locked
    def _expire_stale_reservations(self) -> None:
        """Force-expires (as "expired_unknown") every reservation older than
        config.reservation_ttl_seconds. Persists once at the end if anything
        expired. A ttl of None or <= 0 disables this (never expires)."""
        ttl = self.config.reservation_ttl_seconds
        if not ttl or ttl <= 0:
            return
        now = time.time()
        stale_ids = [
            order_id for order_id, entry in self.state.pending_orders.items()
            if now - entry.get("created_at_utc", now) > ttl
        ]
        if not stale_ids:
            return
        for order_id in stale_ids:
            self._apply_expired_unknown(order_id, audit_event="RESERVATION_TTL_EXPIRED")
        self._persist_state()

    # -- lifecycle -------------------------------------------------------

    def _corrupt_state_decision(self, order_id: str) -> GovernorDecision:
        """The permanent decision returned by evaluate() once
        self._corrupt_state_reason is set -- see the module docstring and
        _quarantine_corrupt_state_file. Every check reports False so a
        caller inspecting `checks`/`reasons` sees a uniform, unambiguous
        picture rather than a partially-populated one."""
        evaluated_at = time.time()
        checks = {key: False for key in _ALL_CHECK_KEYS}
        reasons = {key: f"STATE_CORRUPT: {self._corrupt_state_reason}" for key in _ALL_CHECK_KEYS}
        decision = GovernorDecision(
            allowed=False, stop=True, stop_reason=f"STATE_CORRUPT: {self._corrupt_state_reason}",
            checks=checks, reasons=reasons, would_allow_if_live=False,
            order_id=order_id, evaluated_at_utc=evaluated_at,
        )
        self._append_audit_log({
            "order_id": order_id, "evaluated_at_utc": evaluated_at, "event": "EVALUATE_BLOCKED_STATE_CORRUPT",
            "allowed": False, "stop": True, "stop_reason": decision.stop_reason,
        })
        return decision

    @_locked
    def evaluate(
        self,
        order: ShadowOrderLike,
        order_id: str,
        *,
        eoa_balance_wei: Optional[int] = None,
        eoa_equity_usd: Optional[float] = None,
    ) -> GovernorDecision:
        """Evaluate an order intent against all gates without execution side
        effects. See the module docstring's lifecycle for the full picture:
        this is step 1, a PURE check -- it does not mutate
        daily_gas_wei_used, daily_loss_usd, consecutive_failures, or
        cumulative_loss_from_baseline_usd for THIS order. It DOES first
        force-expire any reservation older than
        config.reservation_ttl_seconds (see _expire_stale_reservations --
        a fact of the passage of time, not of the order under evaluation,
        same rationale as the day-rollover reset below), and resets the
        daily counters (persisting that reset) if a new UTC day is
        detected."""
        if self._corrupt_state_reason is not None:
            return self._corrupt_state_decision(order_id)

        self._expire_stale_reservations()

        if self._maybe_rollover_day():
            self._persist_state()

        gas_wei_estimate = order.gas_estimate_units * order.gas_price_wei
        evaluated_at = time.time()
        # R20-LIVE-RUN: re-evaluating an order_id that ALREADY holds a reservation (the runner/ledger pre-reserves,
        # then LiveSubmitter evaluates once more right before the charge) must not count that order's own
        # reservation against itself: its gas, in-flight worst loss and order-budget slot are discounted.
        own = self.state.pending_orders.get(order_id)
        own_gas = int(own["gas_wei_estimate"]) if own is not None else 0
        own_loss_usd = 0.0
        if own is not None:
            v = own.get("worst_loss_usd")
            own_loss_usd = float(v) if v is not None else float(self.config.inflight_worst_loss_usd_default)

        checks: Dict[str, bool] = {}
        reasons: Dict[str, str] = {}

        # 1. Kill switch
        kill_file = Path(self.config.kill_switch_file)
        kill_switch_active = kill_file_present(kill_file) if self.config.kill_switch_fail_closed else kill_file.exists()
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
        projected_daily_gas = self.state.daily_gas_wei_used + self.state.daily_gas_wei_reserved - own_gas + gas_wei_estimate
        checks["max_gas_per_day"] = projected_daily_gas <= self.config.max_gas_wei_per_day
        if not checks["max_gas_per_day"]:
            reasons["max_gas_per_day"] = (
                f"projected daily gas wei ({projected_daily_gas}, of which "
                f"{self.state.daily_gas_wei_reserved} reserved by orders still awaiting outcome) exceeds "
                f"cap ({self.config.max_gas_wei_per_day})"
            )

        # 7. Max loss per day. R20-LIVE (A8): realised loss + the worst case of every order still in
        # flight + THIS order's own worst case (a reverted tx costs its gas) must stay within the
        # cap, so the day's realised loss can never overshoot the cap by even one order. The old
        # "daily_loss < cap" test is kept as an additional (weaker) condition so every
        # previously-rejected state is still rejected.
        inflight_worst_usd = max(0.0, self._inflight_worst_loss_usd() - own_loss_usd)
        this_order_worst_usd = max(0.0, float(getattr(order, "gas_cost_usd", 0.0) or 0.0))
        projected_loss_usd = self.state.daily_loss_usd + inflight_worst_usd + this_order_worst_usd
        checks["max_loss_per_day"] = (
            self.state.daily_loss_usd < self.config.max_loss_usd_per_day
            and projected_loss_usd <= self.config.max_loss_usd_per_day
        )
        if not checks["max_loss_per_day"]:
            reasons["max_loss_per_day"] = (
                f"projected daily loss usd ({projected_loss_usd} = realised {self.state.daily_loss_usd} "
                f"+ in-flight worst case {inflight_worst_usd} over {len(self.state.pending_orders)} pending order(s) "
                f"+ this order's worst case {this_order_worst_usd}) exceeds cap ({self.config.max_loss_usd_per_day})"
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
        # R20-LIVE (A8): balance-based drawdown against the measured funded baseline (see
        # GovernorConfig.stop_loss_baseline_usd). Only active when BOTH the baseline is configured
        # and the caller supplied the current equity.
        if self.config.stop_loss_baseline_usd > 0.0 and eoa_equity_usd is not None:
            drawdown_usd = self.config.stop_loss_baseline_usd - float(eoa_equity_usd)
            if drawdown_usd >= self.config.total_stop_loss_usd:
                checks["total_stop_loss"] = False
                reasons["total_stop_loss"] = (
                    reasons.get("total_stop_loss", "") + ("; " if "total_stop_loss" in reasons else "")
                    + f"BASELINE_DRAWDOWN: baseline {self.config.stop_loss_baseline_usd} - equity {eoa_equity_usd} = "
                    f"{drawdown_usd} meets or exceeds total stop loss ({self.config.total_stop_loss_usd})"
                )

        # 10. R20-LIVE (A8): EOA gas-balance floor (only when configured; fuse -> stop).
        if self.config.min_eoa_balance_wei > 0:
            if eoa_balance_wei is None:
                checks["eoa_balance_floor"] = False
                reasons["eoa_balance_floor"] = (
                    "EOA_BALANCE_UNKNOWN: min_eoa_balance_wei is configured but the caller passed no eoa_balance_wei "
                    "-- fail-closed"
                )
            else:
                post_trade_balance = int(eoa_balance_wei) - (self.state.daily_gas_wei_reserved - own_gas) - gas_wei_estimate
                checks["eoa_balance_floor"] = post_trade_balance >= self.config.min_eoa_balance_wei
                if not checks["eoa_balance_floor"]:
                    reasons["eoa_balance_floor"] = (
                        f"EOA_BALANCE_BELOW_FLOOR: balance {eoa_balance_wei} - reserved "
                        f"{self.state.daily_gas_wei_reserved} - this order's gas {gas_wei_estimate} = "
                        f"{post_trade_balance} < floor ({self.config.min_eoa_balance_wei})"
                    )

        # 11. R20-LIVE: total-orders cap for the stage (canary/window). Only when configured.
        if self.config.max_orders_total is not None:
            checks["max_orders_total"] = (self.state.orders_total - (1 if own is not None else 0)) < self.config.max_orders_total
            if not checks["max_orders_total"]:
                reasons["max_orders_total"] = (
                    f"ORDER_BUDGET_EXHAUSTED: {self.state.orders_total} order(s) already reserved; "
                    f"max_orders_total={self.config.max_orders_total}"
                )

        # Determine stop triggers
        stop_reasons = []
        if not checks["kill_switch"]:
            stop_reasons.append(reasons["kill_switch"])
        if not checks["total_stop_loss"]:
            stop_reasons.append(reasons["total_stop_loss"])
        if not checks["max_consecutive_failures"]:
            stop_reasons.append(reasons["max_consecutive_failures"])
        if checks.get("eoa_balance_floor") is False:
            stop_reasons.append(reasons["eoa_balance_floor"])
        if checks.get("max_orders_total") is False:
            stop_reasons.append(reasons["max_orders_total"])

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
            "inflight_worst_loss_usd": inflight_worst_usd,
            "eoa_balance_wei": eoa_balance_wei,
            "orders_total": self.state.orders_total,
        }
        self._append_audit_log(audit_record)

        return decision

    @_locked
    def reserve(
        self,
        order_id: str,
        gas_wei_estimate: int,
        target_block: Optional[int] = None,
        worst_loss_usd: Optional[float] = None,
        persist: bool = True,
        force_no_persist: bool = False,
    ) -> None:
        """Step 2 of the lifecycle: reserve `gas_wei_estimate` against the
        daily gas cap for an order that evaluate() allowed (or would have
        allowed live), before its real outcome is known. Idempotent-ish per
        order_id: reserving the same order_id twice overwrites the earlier
        reservation amount rather than double-counting it (and refreshes
        created_at_utc, restarting that reservation's TTL clock).
        `target_block` is optional caller-supplied context (the order's
        target L2 block) recorded for audit/debugging only -- never
        consulted by any gate or by TTL expiry, which is wall-clock based."""
        self._expire_stale_reservations()
        if self._maybe_rollover_day():
            pass  # daily counters reset; reservation itself is day-independent
        previous = self.state.pending_orders.get(order_id)
        if previous is None:
            self.state.orders_total += 1  # R20-LIVE: a re-reserve of the same id is not a new order
            if not force_no_persist:
                persist = True  # Never skip persist if there was no previous pending order (e.g. expired by _expire_stale_reservations)
        previous_gas = previous["gas_wei_estimate"] if previous is not None else 0
        self.state.daily_gas_wei_reserved += gas_wei_estimate - previous_gas
        created_at = (previous["created_at_utc"] if (not persist and previous is not None and "created_at_utc" in previous) else time.time())
        entry: Dict[str, Any] = {
            "gas_wei_estimate": gas_wei_estimate,
            "created_at_utc": created_at,
            "target_block": target_block,
        }
        if worst_loss_usd is not None:
            # R20-LIVE (A8): per-order worst-case USD loss (an in-flight reverted tx costs its gas),
            # summed by evaluate()'s max_loss_per_day gate. Omitted when not supplied so the shadow
            # pipeline's reservations keep their pre-R20 persisted shape.
            entry["worst_loss_usd"] = float(worst_loss_usd)
        self.state.pending_orders[order_id] = entry
        if persist:
            self._persist_state()

    @_locked
    def record_outcome(
        self,
        order_id: str,
        result: str,
        realized_pnl_usd: float,
        gas_spent_wei: int,
    ) -> None:
        """Step 3 of the lifecycle: record a completed order's real outcome.

        `result` must be one of "success", "revert", "not_included", or
        "expired_unknown". "success" resets consecutive_failures to 0;
        "revert" and "not_included" both count as a failure toward
        max_consecutive_failures. "expired_unknown" (Q1 review of PR #64 --
        an outcome that will never actually be known, e.g. a shadow closing
        watch resolved STILL_OPEN, or a live tx whose receipt never arrived)
        is neither: it does NOT touch consecutive_failures at all, ignores
        the caller-supplied `realized_pnl_usd`/`gas_spent_wei` (forced to
        0.0 pnl / the order's own originally-reserved gas estimate --
        Governor's own record is authoritative here, not a guess the caller
        would have to reconstruct), and is counted separately in
        state.expired_unknown_count. Releases order_id's reservation (from
        reserve()), if any, regardless of outcome. Persists state
        atomically afterward.
        """
        if result not in VALID_OUTCOME_RESULTS:
            raise ValueError(f"result must be one of {VALID_OUTCOME_RESULTS}, got {result!r}")
        self._maybe_rollover_day()
        if result == "expired_unknown":
            self._apply_expired_unknown(order_id, audit_event="RECORD_OUTCOME_EXPIRED_UNKNOWN")
            self._persist_state()
            return
        reserved = self.state.pending_orders.pop(order_id, None)
        if reserved is not None:
            self.state.daily_gas_wei_reserved = max(0, self.state.daily_gas_wei_reserved - reserved["gas_wei_estimate"])
        if result == "success":
            success: Optional[bool] = True
        elif result == "skipped_onchain":
            success = False if self.config.skip_counts_as_failure else None
        else:
            success = False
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
            if getattr(self, "durability", None) is not None and audit_path.name in AUX_FILENAMES:
                self.durability.defer_or_fsync(f.fileno(), audit_path)
            else:
                os.fsync(f.fileno())

    @_locked
    def expire_stale_reservations(self) -> None:
        """Public entry for the TTL expiry (the live runner runs it AFTER its startup reconcile, never before)."""
        self._expire_stale_reservations()

    @_locked
    def release_reservation(self, order_id: str) -> bool:
        """R20-LIVE-SIGN (additive): drop a reservation for an order that provably cost nothing (e.g. a
        conditional transaction the sequencer rejected before execution, or a runner pre-reservation whose
        submit was refused before any charge). Not an outcome: no failure/loss is recorded. The order no longer
        counts toward `orders_total` (R20-LIVE-RUN: a released order consumed none of the stage's budget).
        Returns True if a reservation existed."""
        reserved = self.state.pending_orders.pop(order_id, None)
        if reserved is None:
            return False
        self.state.daily_gas_wei_reserved = max(0, self.state.daily_gas_wei_reserved - reserved["gas_wei_estimate"])
        self.state.orders_total = max(0, self.state.orders_total - 1)
        self._persist_state()
        return True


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
    p.add_argument("--governor-reservation-ttl-seconds", type=float, default=DEFAULT_RESERVATION_TTL_SECONDS,
                    help="Q1 review of PR #64: how long (wall-clock seconds) a reserve()'d order may go "
                         "without a record_outcome() before evaluate() force-expires it as "
                         f"'expired_unknown' (default {DEFAULT_RESERVATION_TTL_SECONDS}s). Not in the "
                         "required-if-enabled list -- it has a safe default and does not gate live "
                         "trading the way the other limits do.")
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
        reservation_ttl_seconds=args.governor_reservation_ttl_seconds,
    )
    governor = Governor(governor_config)
    print(f"[*] Governor enabled: LIVE_TRADING env={live_env} config={args.governor_live_trading_config_flag} "
          f"-> effective={live_env and args.governor_live_trading_config_flag} (both must be True to ever allow a real trade)")
    return governor
