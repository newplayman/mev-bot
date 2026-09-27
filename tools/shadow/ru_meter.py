#!/usr/bin/env python3
"""
tools/shadow/ru_meter.py -- R18-C3: per-method RU (Chainstack "Request
Unit") accounting + an hourly token-bucket budget, used by
tools/shadow/pipeline.py and tools/shadow/ws_feed.py to (a) make the
shadow runner's actual Chainstack spend VISIBLE (a line appended to
ru_meter.jsonl every --ru-meter-flush-interval-seconds, default 60s) and
(b) enforce --ru-budget-per-hour (default 80,000) by degrading optional,
RU-heavy features once the budget is exhausted, in a fixed priority order
that never touches the `logs` subscription itself (see
SignalPipeline._maybe_apply_ru_degradation in pipeline.py).

R19-RU: the weights below are loaded from config/chainstack_ru_weights.toml
(see DEFAULT_RU_WEIGHTS_TOML_PATH), which documents the OPERATOR's own RU
accounting convention (handoff doc v11: "1 RU per WS push, 1 RU per standard
RPC request") -- NOT a Chainstack-published rate card. Chainstack does not
publish a simple flat per-method RU table the way some other providers do
(their cost model varies by plan/tier and by response size for some
methods); this is this project's best-effort operating assumption, and
--ru-budget-per-hour is calibrated against THIS unit (see the toml file's
own module docstring for the R19-RU field evidence on why the PREVIOUS
placeholder weights -- eth_call=20 etc, calibrated against
tools/alchemy_audit_client.py's CU_WEIGHTS, a DIFFERENT provider's own
published compute-unit table -- made the degradation ladder fire almost
immediately on every session regardless of real Chainstack spend). Used for
internal RU-budget bookkeeping and degradation decisions only; never
presented anywhere as an exact Chainstack invoice figure. Pass
--ru-weights-file (tools/shadow/runner.py) to load a DIFFERENT weights file
without editing the checked-in default.
"""
from __future__ import annotations

import json
import os
import sys
import time
import tomllib
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# R19-RU: the checked-in default weights file -- see its own module
# docstring for the operator's accounting convention and the field evidence
# for why it replaces the old in-code placeholder dict.
DEFAULT_RU_WEIGHTS_TOML_PATH = ROOT / "config" / "chainstack_ru_weights.toml"

# Fallback used ONLY if DEFAULT_RU_WEIGHTS_TOML_PATH is missing/unreadable
# (e.g. a stripped-down checkout) -- mirrors that file's own [weights]/
# default_weight values exactly, so behavior is identical whenever the file
# is present (the normal case in any real checkout of this repo).
_FALLBACK_WEIGHTS: Dict[str, int] = {
    "ws_log_push": 1,
    "ws_new_head_push": 1,
    "eth_subscribe": 1,
    "eth_call": 1,
    "eth_getLogs": 1,
    "eth_getTransactionByHash": 1,
    "eth_blockNumber": 1,
    "eth_gasPrice": 1,
}
_FALLBACK_DEFAULT_WEIGHT = 1


def load_ru_weights(path: Optional[Path] = None) -> Tuple[Dict[str, int], int]:
    """
    Loads a chainstack_ru_weights.toml file (see
    config/chainstack_ru_weights.toml for the schema: a [weights] table of
    method -> int RU cost, plus [meta].default_weight for any method not
    listed). Returns (weights, default_weight).

    `path=None` loads DEFAULT_RU_WEIGHTS_TOML_PATH (the checked-in default);
    if that file does not exist, returns _FALLBACK_WEIGHTS/
    _FALLBACK_DEFAULT_WEIGHT instead of raising, so importing this module
    never breaks a stripped-down checkout. An EXPLICIT path
    (--ru-weights-file) that does not exist DOES raise -- a caller who
    explicitly asked for a specific weights file should be told loudly if it
    could not be used, never silently ignored.
    """
    p = path or DEFAULT_RU_WEIGHTS_TOML_PATH
    if not Path(p).exists():
        if path is None:
            return dict(_FALLBACK_WEIGHTS), _FALLBACK_DEFAULT_WEIGHT
        raise FileNotFoundError(f"--ru-weights-file not found: {p}")
    with open(p, "rb") as f:
        data = tomllib.load(f)
    weights = {str(k): int(v) for k, v in (data.get("weights") or {}).items()}
    default_weight = int((data.get("meta") or {}).get("default_weight", _FALLBACK_DEFAULT_WEIGHT))
    return weights, default_weight


# Module-level defaults -- every existing call site (ru_weight_for(method),
# RuMeter() constructed without explicit weights=/default_weight=) keeps
# working unchanged, now sourced from config/chainstack_ru_weights.toml
# instead of an in-code placeholder dict.
CHAINSTACK_RU_WEIGHTS, DEFAULT_RU_WEIGHT = load_ru_weights(None)


def ru_weight_for(
    method: str, weights: Optional[Dict[str, int]] = None, default_weight: Optional[int] = None,
) -> int:
    """Returns the RU weight for `method`. With no `weights`/`default_weight`
    override, uses the module-level defaults (CHAINSTACK_RU_WEIGHTS /
    DEFAULT_RU_WEIGHT, loaded from config/chainstack_ru_weights.toml) --
    unchanged call signature for every pre-existing caller."""
    w = weights if weights is not None else CHAINSTACK_RU_WEIGHTS
    d = default_weight if default_weight is not None else DEFAULT_RU_WEIGHT
    return w.get(method, d)


class RuMeter:
    """
    Per-method call counters, with a periodic (default 60s) JSONL flush to
    `out_path` (ru_meter.jsonl in the run's own output directory) --
    zero-cost / zero-I/O when out_path is None (the default, used by every
    unit test that does not care about this file).
    """

    def __init__(
        self,
        out_path: Optional[Path] = None,
        flush_interval_seconds: float = 60.0,
        weights: Optional[Dict[str, int]] = None,
        default_weight: Optional[int] = None,
    ) -> None:
        self.out_path = Path(out_path) if out_path is not None else None
        self.flush_interval_seconds = flush_interval_seconds
        # R19-RU: per-instance weights override (e.g. --ru-weights-file) --
        # None (the default) means "use the module-level defaults", which
        # every pre-existing caller of RuMeter() relies on unchanged.
        self.weights = weights
        self.default_weight = default_weight
        self.window_counts: Dict[str, int] = {}
        self.cumulative_counts: Dict[str, int] = {}
        self.flushes_written = 0
        self._fh = None
        if self.out_path is not None:
            self.out_path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = open(self.out_path, "a", encoding="utf-8")
        self._last_flush_monotonic = time.monotonic()

    def _weight_for(self, method: str) -> int:
        return ru_weight_for(method, weights=self.weights, default_weight=self.default_weight)

    def record(self, method: str, n: int = 1) -> float:
        """Counts n calls to `method`; returns the estimated RU cost of
        just this call (n * this meter's weight for method), for callers
        (e.g. an RU token bucket) that want to consume it immediately."""
        self.window_counts[method] = self.window_counts.get(method, 0) + n
        self.cumulative_counts[method] = self.cumulative_counts.get(method, 0) + n
        return n * self._weight_for(method)

    def _ru_total(self, counts: Dict[str, int]) -> int:
        return sum(n * self._weight_for(m) for m, n in counts.items())

    def maybe_flush(self, now_monotonic: Optional[float] = None) -> bool:
        now = time.monotonic() if now_monotonic is None else now_monotonic
        if now - self._last_flush_monotonic < self.flush_interval_seconds:
            return False
        self.flush(now_monotonic=now)
        return True

    def flush(self, now_monotonic: Optional[float] = None) -> Dict[str, Any]:
        record = {
            "schema_version": "r18-ru-meter/1.0",
            "ts_utc": time.time(),
            "window_seconds": self.flush_interval_seconds,
            "window_counts": dict(self.window_counts),
            "window_ru_estimate": self._ru_total(self.window_counts),
            "cumulative_counts": dict(self.cumulative_counts),
            "cumulative_ru_estimate": self._ru_total(self.cumulative_counts),
        }
        if self._fh is not None:
            self._fh.write(json.dumps(record, sort_keys=True) + "\n")
            self._fh.flush()
            os.fsync(self._fh.fileno())
            self.flushes_written += 1
        self.window_counts = {}
        self._last_flush_monotonic = time.monotonic() if now_monotonic is None else now_monotonic
        return record

    def write_event(self, event_type: str, **fields: Any) -> None:
        """Q1 review addition: an immediate (not waiting for the next
        periodic flush), out-of-band line for a discrete state-change event
        -- currently used for RU-budget degradation level changes (ts,
        level, tokens, direction, step), so a daily report can compute what
        fraction of session time ran degraded without having to interpolate
        between 60s-apart flush lines. A no-op when out_path was None (the
        default for unit tests)."""
        if self._fh is None:
            return
        record = {"schema_version": "r18-ru-meter-event/1.0", "event": event_type, "ts_utc": time.time(), **fields}
        self._fh.write(json.dumps(record, sort_keys=True, default=str) + "\n")
        self._fh.flush()
        os.fsync(self._fh.fileno())

    def close(self) -> None:
        if self._fh is not None:
            if self.window_counts:  # avoid writing a meaningless all-zero final line
                self.flush()
            self._fh.close()
            self._fh = None


class RuBudget:
    """
    A simple hourly token bucket: starts FULL (so a short-lived run, or a
    unit test, never spuriously appears "exhausted"), refills continuously
    at budget_per_hour / 3600 tokens/second, capped at budget_per_hour.
    """

    def __init__(self, budget_per_hour: int) -> None:
        self.budget_per_hour = float(budget_per_hour)
        self.rate_per_second = self.budget_per_hour / 3600.0
        self.tokens = self.budget_per_hour
        self._last_refill_monotonic = time.monotonic()

    def _refill(self, now_monotonic: Optional[float] = None) -> None:
        now = time.monotonic() if now_monotonic is None else now_monotonic
        elapsed = max(0.0, now - self._last_refill_monotonic)
        self.tokens = min(self.budget_per_hour, self.tokens + elapsed * self.rate_per_second)
        self._last_refill_monotonic = now

    def consume(self, ru: float, now_monotonic: Optional[float] = None) -> None:
        """Spends `ru` tokens (may drive the bucket negative -- deliberately
        NOT clamped at 0: a budget that is already exhausted should keep
        recording how far over it is, rather than hiding the overshoot).
        `now_monotonic` is exposed only for deterministic testing of the
        refill math; production callers omit it (uses time.monotonic())."""
        self._refill(now_monotonic)
        self.tokens -= ru

    def exhausted(self) -> bool:
        self._refill()
        return self.tokens <= 0.0
