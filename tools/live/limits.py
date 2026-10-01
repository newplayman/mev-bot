#!/usr/bin/env python3
"""
tools/live/limits.py -- R20-LIVE (A8): load micro-live limits from a config file.

Every limit lives in a TOML file (see config/live_limits.placeholder.toml); the repository only carries
UNAPPROVED PLACEHOLDER values. `load_live_limits` refuses a file whose `[meta].approved_by_user` is not
literally `true` unless the caller explicitly passes `allow_unapproved=True` (tests, offline drills and
plan_health do; a live runner must not). It never reads a key, never signs, never sends.
"""
from __future__ import annotations

import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.live.governor import ASSET_LABEL_TO_ADDRESS, GovernorConfig  # noqa: E402
from tools.live.live_plan import LivePlanConfig  # noqa: E402

DEFAULT_LIMITS_PATH = ROOT / "config" / "live_limits.placeholder.toml"


class LimitsError(ValueError):
    """The limits file is missing, malformed, incomplete, or not approved."""


class LimitsNotApproved(LimitsError):
    """[meta].approved_by_user is not true and allow_unapproved was not passed."""


@dataclass(frozen=True)
class LiveLimits:
    governor: GovernorConfig
    plan: LivePlanConfig
    approved: bool
    source: Path


_GOVERNOR_REQUIRED = (
    "max_borrow_wei_per_trade", "max_gas_wei_per_trade", "max_gas_wei_per_day", "max_loss_usd_per_day",
    "max_consecutive_failures", "total_stop_loss_usd", "stop_loss_baseline_usd", "min_eoa_balance_wei",
)


def load_live_limits(
    path: Path = DEFAULT_LIMITS_PATH,
    *,
    state_dir: Path,
    allow_unapproved: bool = False,
    live_trading_env_flag: bool = False,
    live_trading_config_flag: bool = False,
) -> LiveLimits:
    """Builds (GovernorConfig, LivePlanConfig) from `path`. Every governor limit is REQUIRED (a missing
    key is an error, never a silent default). The two LIVE_TRADING flags default False and are the
    caller's to set; nothing in the file can turn live trading on."""
    path = Path(path)
    try:
        with open(path, "rb") as f:
            raw: Dict[str, Any] = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise LimitsError(f"cannot read limits file {path}: {exc}") from exc

    approved = (raw.get("meta") or {}).get("approved_by_user") is True
    if not approved and not allow_unapproved:
        raise LimitsNotApproved(
            f"{path} is an UNAPPROVED placeholder ([meta].approved_by_user is not true); refusing to load "
            f"it for a live run. Pass allow_unapproved=True only for tests/drills/analysis."
        )

    gov = raw.get("governor") or {}
    missing = [k for k in _GOVERNOR_REQUIRED if k not in gov]
    if missing:
        raise LimitsError(f"{path} [governor] is missing required key(s): {missing}")

    caps_by_label = gov["max_borrow_wei_per_trade"]
    caps_by_addr: Dict[str, int] = {}
    for label, value in caps_by_label.items():
        addr = ASSET_LABEL_TO_ADDRESS.get(str(label).upper())
        if addr is None:
            raise LimitsError(f"{path}: unknown asset label {label!r} in max_borrow_wei_per_trade")
        caps_by_addr[addr] = int(value)

    state_dir = Path(state_dir)
    governor_cfg = GovernorConfig(
        live_trading_env_flag=bool(live_trading_env_flag),
        live_trading_config_flag=bool(live_trading_config_flag),
        max_borrow_wei_per_trade_by_asset=caps_by_addr,
        max_gas_wei_per_trade=int(gov["max_gas_wei_per_trade"]),
        max_gas_wei_per_day=int(gov["max_gas_wei_per_day"]),
        max_loss_usd_per_day=float(gov["max_loss_usd_per_day"]),
        max_consecutive_failures=int(gov["max_consecutive_failures"]),
        total_stop_loss_usd=float(gov["total_stop_loss_usd"]),
        stop_loss_baseline_usd=float(gov["stop_loss_baseline_usd"]),
        kill_switch_file=state_dir / "TRADING_KILL_SWITCH",
        audit_log_path=state_dir / "governor_audit.jsonl",
        state_file=state_dir / "governor_state.json",
        day_boundary_tz=str(gov.get("day_boundary_tz", "UTC")),
        min_eoa_balance_wei=int(gov["min_eoa_balance_wei"]),
        reservation_ttl_seconds=float(gov.get("reservation_ttl_seconds", 120.0)),
        inflight_worst_loss_usd_default=float(gov.get("inflight_worst_loss_usd_default", 0.0)),
    )

    plan = raw.get("plan") or {}
    plan_cfg = LivePlanConfig(
        max_amount_in_by_asset=dict(caps_by_addr),
        gas_limit_est=int(plan.get("gas_limit_est", 1_000_000)),
        gas_buffer=float(plan.get("gas_buffer", 1.5)),
        target_net_usd=float(plan.get("target_net_usd", 0.03)),
        slack_blocks=int(plan.get("slack_blocks", 3)),
        slack_seconds=int(plan.get("slack_seconds", 2)),
        allow_hooked_v4=bool(plan.get("allow_hooked_v4", False)),
        allow_algebra=bool(plan.get("allow_algebra", False)),
    )
    return LiveLimits(governor=governor_cfg, plan=plan_cfg, approved=approved, source=path)
