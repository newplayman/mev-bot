#!/usr/bin/env python3
"""
oracle_dump.py - Tool 2 for rh-hotpath P1-B.

Replays a captured log corpus through the real a6ba740 SignalPipeline and dumps,
per log, the pool-state update and every pre-quote signal decision.
"""
from __future__ import annotations

import argparse
import copy
import gzip
import io
import json
import logging
import math
import queue
import random
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tools.shadow.pipeline as pipeline_mod  # noqa: E402
from tools.shadow.amm_state import PoolState  # noqa: E402
from tools.shadow.pipeline import (  # noqa: E402
    PipelineConfig,
    SignalPipeline,
    SUBMIT_LATENCY_MS_OHIO_DEFAULT,
    load_default_gas_estimate,
    pool_state_snapshot,
)
from tools.shadow.pool_watchlist import (  # noqa: E402
    V4_POOL_MANAGER_ADDRESS,
    build_runtime_watchlist,
)
from tools.shadow.local_state import canonical_pool_key  # noqa: E402
from tools.shadow.hook_policy import EMPTY, load_hook_policy  # noqa: E402
from tools.shadow.v4_hook_models import V4HookModelRegistry, parse_v4_hook_models  # noqa: E402
from tools.v2_quote_adapter import load_v2_fee_table  # noqa: E402
import tools.rh_tax_probe_cache as tax_cache_mod  # noqa: E402
import tools.shadow.local_quote as local_quote_mod  # noqa: E402
import tools.shadow.local_state as local_state_mod  # noqa: E402

logger = logging.getLogger(__name__)


class OracleNoNetwork(Exception):
    """Raised when an RPC request is attempted against the offline stub client."""
    pass


WALL_CLOCK_FIELDS = frozenset({
    "detected_at_utc",
    "quote_completed_at_utc",
    "planned_submit_at_utc",
    "quote_started_at_utc",
    "signal_log_arrival_logs_utc",
    "signal_log_arrival_feed_utc",
    "market_refs_refreshed_at_utc",
    "local_quote_latency_ms",
    "local_estimate_cpu_ms",
    "rate_limit_wait_ms",
    "quote_queue_wait_ms",
})


class OracleRpcMethodForbidden(Exception):
    """Raised when an unauthorized RPC method is attempted against node-backed RPC URL."""
    pass


class OracleStubClient:
    """Stub RPC client that never touches the network unless --rpc-url is explicitly provided."""

    ALLOWED_NODE_METHODS = frozenset({
        "eth_call",
        "eth_getStorageAt",
        "eth_blockNumber",
        "eth_getBlockByNumber",
    })

    def __init__(self, rpc_url: Optional[str] = None):
        self.rpc_url = rpc_url
        self.call_count = 0
        self.successful_calls = 0
        self.calls: List[Tuple[str, list]] = []
        self.calls_by_method: Dict[str, int] = {m: 0 for m in self.ALLOWED_NODE_METHODS}
        self.errors_by_method: Dict[str, int] = {m: 0 for m in self.ALLOWED_NODE_METHODS}
        self.current_log_block: Optional[int] = None

    def call(self, method: str, params: list, *args: Any, **kwargs: Any) -> dict:
        return self.call_raw(method, params, *args, **kwargs)

    def call_raw(self, method: str, params: list, *args: Any, **kwargs: Any) -> dict:
        self.call_count += 1
        self.calls.append((method, params))
        if not self.rpc_url:
            raise OracleNoNetwork(f"StubRpcClient: network access forbidden (attempted {method})")

        if method not in self.ALLOWED_NODE_METHODS:
            self.errors_by_method[method] = self.errors_by_method.get(method, 0) + 1
            raise OracleRpcMethodForbidden(f"Method {method} not allowed; only {self.ALLOWED_NODE_METHODS} allowed")

        self.calls_by_method[method] = self.calls_by_method.get(method, 0) + 1

        pinned_params = list(params)
        if self.current_log_block is not None:
            blk_hex = hex(self.current_log_block)
            if method == "eth_call":
                if len(pinned_params) == 0:
                    pinned_params = [{}, blk_hex]
                elif len(pinned_params) == 1:
                    pinned_params.append(blk_hex)
                elif pinned_params[1] in ("latest", "pending", None):
                    pinned_params[1] = blk_hex
                elif isinstance(pinned_params[1], int):
                    pinned_params[1] = hex(pinned_params[1])
            elif method == "eth_getStorageAt":
                if len(pinned_params) == 2:
                    pinned_params.append(blk_hex)
                elif len(pinned_params) >= 3:
                    if pinned_params[2] in ("latest", "pending", None):
                        pinned_params[2] = blk_hex
                    elif isinstance(pinned_params[2], int):
                        pinned_params[2] = hex(pinned_params[2])
            elif method == "eth_getBlockByNumber":
                if len(pinned_params) == 0:
                    pinned_params = [blk_hex, False]
                elif pinned_params[0] in ("latest", "pending", None):
                    pinned_params[0] = blk_hex
                elif isinstance(pinned_params[0], int):
                    pinned_params[0] = hex(pinned_params[0])
                if len(pinned_params) == 1:
                    pinned_params.append(False)

        body = json.dumps({
            "jsonrpc": "2.0",
            "id": self.call_count,
            "method": method,
            "params": pinned_params,
        }).encode("utf-8")
        req = urllib.request.Request(
            self.rpc_url,
            data=body,
            headers={"Content-Type": "application/json", "User-Agent": "rh-hotpath-oracle/1.0"},
        )
        try:
            with urllib.request.urlopen(req, timeout=10.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if "error" in data:
                    self.errors_by_method[method] = self.errors_by_method.get(method, 0) + 1
                    return {"ok": False, "error": data["error"]}
                self.successful_calls += 1
                return {"ok": True, "result": data.get("result")}
        except Exception as exc:
            self.errors_by_method[method] = self.errors_by_method.get(method, 0) + 1
            return {"ok": False, "error": str(exc)}


class DummyWriter:
    """No-op writer preventing any file output from reaching disk."""

    def __init__(self) -> None:
        self.base_path = Path("/dev/null")

    def write(self, record: Any) -> None:
        pass

    def close(self) -> None:
        pass


class DeterministicClock:
    """Pins wall clock and monotonic time to synthetic log time for byte-level determinism."""

    def __init__(self) -> None:
        self.current_synth_time = 1700000000.0
        self.current_synth_ns = 1700000000_000_000_000
        self._orig_time = time.time
        self._orig_monotonic = time.monotonic
        self._orig_monotonic_ns = time.monotonic_ns
        self._orig_time_ns = getattr(time, "time_ns", None)
        self._orig_perf_counter = time.perf_counter
        self._orig_perf_counter_ns = time.perf_counter_ns

    def set_block_and_index(self, block: int, log_index: int) -> None:
        # Synthetic formula: block_number*1e9 + logIndex*1e3
        self.current_synth_ns = int(block * 1_000_000_000 + log_index * 1_000)
        self.current_synth_time = 1700000000.0 + float(block) + float(log_index) * 0.001

    def _mock_time(self) -> float:
        return self.current_synth_time

    def _mock_monotonic(self) -> float:
        return float(self.current_synth_ns) / 1e9

    def _mock_monotonic_ns(self) -> int:
        return self.current_synth_ns

    def _mock_time_ns(self) -> int:
        return int(self.current_synth_time * 1e9)

    def _mock_perf_counter(self) -> float:
        return float(self.current_synth_ns) / 1e9

    def _mock_perf_counter_ns(self) -> int:
        return self.current_synth_ns

    def __enter__(self) -> "DeterministicClock":
        import tools.shadow.amm_state as amm_state_mod
        import tools.shadow.local_quote as local_quote_mod
        import tools.shadow.local_state as local_state_mod
        time.time = self._mock_time
        time.monotonic = self._mock_monotonic
        time.monotonic_ns = self._mock_monotonic_ns
        if hasattr(time, "time_ns"):
            time.time_ns = self._mock_time_ns
        time.perf_counter = self._mock_perf_counter
        time.perf_counter_ns = self._mock_perf_counter_ns

        amm_state_mod.time.time = self._mock_time
        pipeline_mod.time.time = self._mock_time
        pipeline_mod.time.monotonic = self._mock_monotonic
        pipeline_mod.time.monotonic_ns = self._mock_monotonic_ns
        if hasattr(pipeline_mod.time, "time_ns"):
            pipeline_mod.time.time_ns = self._mock_time_ns
        pipeline_mod.time.perf_counter = self._mock_perf_counter
        pipeline_mod.time.perf_counter_ns = self._mock_perf_counter_ns

        local_quote_mod.time.perf_counter = self._mock_perf_counter
        local_quote_mod.time.perf_counter_ns = self._mock_perf_counter_ns
        local_quote_mod.time.time = self._mock_time
        local_quote_mod.time.monotonic = self._mock_monotonic
        local_quote_mod.time.monotonic_ns = self._mock_monotonic_ns

        local_state_mod.time.perf_counter = self._mock_perf_counter
        local_state_mod.time.perf_counter_ns = self._mock_perf_counter_ns
        local_state_mod.time.time = self._mock_time
        local_state_mod.time.monotonic = self._mock_monotonic
        local_state_mod.time.monotonic_ns = self._mock_monotonic_ns
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        import tools.shadow.amm_state as amm_state_mod
        import tools.shadow.local_quote as local_quote_mod
        import tools.shadow.local_state as local_state_mod
        time.time = self._orig_time
        time.monotonic = self._orig_monotonic
        time.monotonic_ns = self._orig_monotonic_ns
        if self._orig_time_ns is not None:
            time.time_ns = self._orig_time_ns
        time.perf_counter = self._orig_perf_counter
        time.perf_counter_ns = self._orig_perf_counter_ns

        amm_state_mod.time.time = self._orig_time
        pipeline_mod.time.time = self._orig_time
        pipeline_mod.time.monotonic = self._orig_monotonic
        pipeline_mod.time.monotonic_ns = self._orig_monotonic_ns
        if self._orig_time_ns is not None:
            pipeline_mod.time.time_ns = self._orig_time_ns
        pipeline_mod.time.perf_counter = self._orig_perf_counter
        pipeline_mod.time.perf_counter_ns = self._orig_perf_counter_ns

        local_quote_mod.time.perf_counter = self._orig_perf_counter
        local_quote_mod.time.perf_counter_ns = self._orig_perf_counter_ns
        local_quote_mod.time.time = self._orig_time
        local_quote_mod.time.monotonic = self._orig_monotonic
        local_quote_mod.time.monotonic_ns = self._orig_monotonic_ns

        local_state_mod.time.perf_counter = self._orig_perf_counter
        local_state_mod.time.perf_counter_ns = self._orig_perf_counter_ns
        local_state_mod.time.time = self._orig_time
        local_state_mod.time.monotonic = self._orig_monotonic
        local_state_mod.time.monotonic_ns = self._orig_monotonic_ns


def serialize_val(val: Any) -> Any:
    """Recursively formats values: big ints as decimal strings, floats as float.hex()."""
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, float):
        if math.isnan(val):
            return "NaN"
        if math.isinf(val):
            return "Infinity" if val > 0 else "-Infinity"
        return val.hex()
    if isinstance(val, int):
        if abs(val) >= (1 << 53) - 1:
            return str(val)
        return val
    if isinstance(val, (list, tuple)):
        return [serialize_val(x) for x in val]
    if isinstance(val, dict):
        return {str(k): serialize_val(v) for k, v in val.items()}
    return val


def serialize_estimate(res: Any, order: Optional[Any] = None) -> Dict[str, Any]:
    """Extracts and serializes estimate/order fields according to P1-B2 spec."""
    est: Dict[str, Any] = {}
    if res is not None:
        if getattr(res, "best_size", None) is not None:
            est["amount_in"] = str(res.best_size)
        if getattr(res, "best_dir", None) is not None:
            est["direction"] = res.best_dir
        if getattr(res, "best_gross", None) is not None:
            est["expected_gross_profit"] = str(res.best_gross)
        if getattr(res, "best_gross_usd", None) is not None:
            est["expected_gross_profit_usd"] = (
                float(res.best_gross_usd).hex()
                if isinstance(res.best_gross_usd, (int, float))
                else str(res.best_gross_usd)
            )
        if getattr(res, "best_net_usd", None) is not None:
            est["expected_net_profit_usd"] = (
                float(res.best_net_usd).hex()
                if isinstance(res.best_net_usd, (int, float))
                else str(res.best_net_usd)
            )
        if getattr(res, "reason", None) is not None:
            est["reason"] = res.reason
        if getattr(res, "ok", None) is not None:
            est["ok"] = res.ok
        if getattr(res, "partial_grid_reason", None) is not None:
            est["partial_grid_reason"] = res.partial_grid_reason
        if getattr(res, "tax_status", None) is not None:
            est["tax_status"] = res.tax_status
        if getattr(res, "tax_cost_usd", None) is not None:
            est["tax_cost_usd"] = (
                float(res.tax_cost_usd).hex()
                if isinstance(res.tax_cost_usd, (int, float))
                else str(res.tax_cost_usd)
            )
    if order is not None:
        if "amount_in" not in est and getattr(order, "flashloan_amount_wei", None) is not None:
            est["amount_in"] = str(order.flashloan_amount_wei)
        if "direction" not in est and getattr(order, "direction", None) is not None:
            est["direction"] = order.direction
        if "expected_net_profit_usd" not in est and getattr(order, "est_net_profit_usd", None) is not None:
            est["expected_net_profit_usd"] = float(order.est_net_profit_usd).hex()
        if "expected_gross_profit_usd" not in est and getattr(order, "gross_profit_usd", None) is not None:
            est["expected_gross_profit_usd"] = float(order.gross_profit_usd).hex()
        if getattr(order, "excess_bps", None) is not None:
            est["effective_excess"] = (
                float(order.excess_bps).hex()
                if isinstance(order.excess_bps, (int, float))
                else str(order.excess_bps)
            )
        if getattr(order, "guard_observed", None) is not None:
            est["residual_guard_observed"] = serialize_val(order.guard_observed)
        if getattr(order, "guard_status", None) is not None:
            est["residual_guard_status"] = order.guard_status
    return est


def serialize_pool_state(state: Optional[PoolState]) -> Optional[Dict[str, Any]]:
    """Serializes all PoolState fields, big ints as decimal strings, floats as float.hex()."""
    if state is None:
        return None
    res: Dict[str, Any] = {}
    for k, v in state.__dict__.items():
        if k.startswith("_"):
            continue
        if v is None:
            res[k] = None
        elif isinstance(v, bool):
            res[k] = v
        elif isinstance(v, float):
            res[k] = v.hex()
        elif isinstance(v, int):
            # big ints as decimal strings: reserves, sqrt_price_x96, liquidity, or >= 2^53-1
            if k in ("reserve0", "reserve1", "sqrt_price_x96", "liquidity") or abs(v) >= (1 << 53) - 1:
                res[k] = str(v)
            else:
                res[k] = v
        elif isinstance(v, (list, tuple)):
            res[k] = list(v)
        else:
            res[k] = v
    return res


def serialize_signal(sig_dict: Dict[str, Any]) -> Dict[str, Any]:
    """Serializes signal fields for JSON dump, floats as float.hex()."""
    res: Dict[str, Any] = {}
    for k, v in sig_dict.items():
        if k == "signal":
            continue
        if k in ("order", "estimate") and isinstance(v, dict):
            res[k] = serialize_val(v)
        elif v is None:
            res[k] = None
        elif isinstance(v, bool):
            res[k] = v
        elif isinstance(v, float):
            res[k] = v.hex()
        elif isinstance(v, int):
            if abs(v) >= (1 << 53) - 1:
                res[k] = str(v)
            else:
                res[k] = v
        elif isinstance(v, (list, tuple)):
            res[k] = list(v)
        else:
            res[k] = v
    return res


def resolve_log_pool(log: Dict[str, Any]) -> str:
    """Returns the pool address or pool_id associated with this log."""
    addr = (log.get("address") or "").lower()
    topics = log.get("topics") or []
    if topics and len(topics) > 1 and addr == V4_POOL_MANAGER_ADDRESS.lower():
        return topics[1].lower()
    return addr


class SignalInterceptor:
    """Intercepts and records pre-quote signals and decisions from SignalPipeline."""

    def __init__(self, pipeline: SignalPipeline, is_rpc_mode: bool = False):
        self.pipeline = pipeline
        self.is_rpc_mode = is_rpc_mode
        self.current_signals: List[Dict[str, Any]] = []
        self._active_sig: Optional[Dict[str, Any]] = None
        self._last_prescreen_result: Optional[Any] = None

        self.orig_try_signal = pipeline._try_signal
        self.orig_execute_local2 = pipeline._execute_local2_estimate_and_order
        self.orig_count_persistence_drop = pipeline._count_pair_persistence_drop
        self.orig_count_stale_drop = pipeline._count_stale_drop
        self.orig_finalize_quote_result = pipeline._finalize_quote_result
        self.orig_judge_pair = pipeline_mod.judge_pair
        self.orig_local_prescreen_estimate = local_quote_mod.local_prescreen_estimate

        # Attach monkeypatches
        pipeline._try_signal = self._intercepted_try_signal
        pipeline._execute_local2_estimate_and_order = self._intercepted_execute_local2
        pipeline._count_pair_persistence_drop = self._intercepted_count_persistence_drop
        pipeline._count_stale_drop = self._intercepted_count_stale_drop
        pipeline._finalize_quote_result = self._intercepted_finalize_quote_result
        pipeline_mod.judge_pair = self._intercepted_judge_pair
        local_quote_mod.local_prescreen_estimate = self._intercepted_local_prescreen_estimate

    def uninstall(self) -> None:
        self.pipeline._try_signal = self.orig_try_signal
        self.pipeline._execute_local2_estimate_and_order = self.orig_execute_local2
        self.pipeline._count_pair_persistence_drop = self.orig_count_persistence_drop
        self.pipeline._count_stale_drop = self.orig_count_stale_drop
        self.pipeline._finalize_quote_result = self.orig_finalize_quote_result
        pipeline_mod.judge_pair = self.orig_judge_pair
        local_quote_mod.local_prescreen_estimate = self.orig_local_prescreen_estimate

    def _intercepted_local_prescreen_estimate(self, *args: Any, **kwargs: Any) -> Any:
        res = self.orig_local_prescreen_estimate(*args, **kwargs)
        self._last_prescreen_result = res
        return res

    def _intercepted_judge_pair(self, **kwargs: Any) -> Any:
        sig = self.orig_judge_pair(**kwargs)
        if sig is not None:
            entry = {
                "signal": sig,
                "pool_cheap": sig.pool_cheap,
                "pool_expensive": sig.pool_expensive,
                "pair": [sig.pair[0], sig.pair[1]],
                "gap_bps": float(sig.gap_bps).hex(),
                "hurdle_bps": float(sig.hurdle_bps).hex(),
                "excess_bps": float(sig.excess_bps).hex(),
                "price_cheap": float(sig.price_cheap).hex(),
                "price_expensive": float(sig.price_expensive).hex(),
                "fee_cheap_bps": float(sig.fee_cheap_bps).hex(),
                "fee_expensive_bps": float(sig.fee_expensive_bps).hex(),
                "usd_volume_cheap": float(sig.usd_volume_cheap).hex(),
                "usd_volume_expensive": float(sig.usd_volume_expensive).hex(),
                "block_number": sig.block_number,
                "gate_outcome": None,
            }
            self.current_signals.append(entry)
            self._active_sig = entry
        return sig

    def _intercepted_finalize_quote_result(self, signal: Any, *args: Any, **kwargs: Any) -> Any:
        if self.is_rpc_mode and self.pipeline._local2_mode:
            order = self.orig_finalize_quote_result(signal, *args, **kwargs)
            for s in reversed(self.current_signals):
                if s["pool_cheap"] == signal.pool_cheap and s["pool_expensive"] == signal.pool_expensive:
                    s["gate_outcome"] = "order"
                    break
            return order
        else:
            for s in reversed(self.current_signals):
                if s["pool_cheap"] == signal.pool_cheap and s["pool_expensive"] == signal.pool_expensive:
                    s["gate_outcome"] = "to_quote"
                    break
            return None

    def _intercepted_count_persistence_drop(self, signal: Any, meta_cheap: Any, meta_expensive: Any, reason: str) -> None:
        for s in reversed(self.current_signals):
            if s["pool_cheap"] == signal.pool_cheap and s["pool_expensive"] == signal.pool_expensive:
                s["gate_outcome"] = reason
                break
        return self.orig_count_persistence_drop(signal, meta_cheap, meta_expensive, reason)

    def _intercepted_count_stale_drop(self, signal: Any, *args: Any, **kwargs: Any) -> None:
        for s in reversed(self.current_signals):
            if s["pool_cheap"] == signal.pool_cheap and s["pool_expensive"] == signal.pool_expensive:
                s["gate_outcome"] = "stale_lag"
                break
        return self.orig_count_stale_drop(signal, *args, **kwargs)

    def _intercepted_execute_local2(self, signal: Any, *args: Any, **kwargs: Any) -> Any:
        no_est_before = dict(self.pipeline.stats.local2_no_estimate_by_reason)
        untrusted_before = dict(self.pipeline.stats.local2_untrusted_by_reason)
        below_net_before = self.pipeline.stats.local2_below_min_net_profit

        self._last_prescreen_result = None
        order = self.orig_execute_local2(signal, *args, **kwargs)
        res = self._last_prescreen_result

        sig_entry = None
        for s in reversed(self.current_signals):
            if s["pool_cheap"] == signal.pool_cheap and s["pool_expensive"] == signal.pool_expensive:
                sig_entry = s
                break

        if sig_entry is not None:
            if self.is_rpc_mode and (res is not None or order is not None):
                sig_entry["estimate"] = serialize_estimate(res, order)

            if order is not None:
                sig_entry["gate_outcome"] = "order"
                if self.is_rpc_mode:
                    order_line = order.to_json_line()
                    order_obj = json.loads(order_line)
                    for f in WALL_CLOCK_FIELDS:
                        order_obj.pop(f, None)
                    sig_entry["order"] = order_obj
            elif sig_entry["gate_outcome"] is None:
                for reason, count in self.pipeline.stats.local2_no_estimate_by_reason.items():
                    if count > no_est_before.get(reason, 0):
                        if "NOT_INITIALIZED" in reason or "NO_LOCAL_TICK_WINDOW" in reason:
                            sig_entry["gate_outcome"] = "window_missing"
                        else:
                            sig_entry["gate_outcome"] = reason
                        break
                if sig_entry["gate_outcome"] is None:
                    for reason, count in self.pipeline.stats.local2_untrusted_by_reason.items():
                        if count > untrusted_before.get(reason, 0):
                            sig_entry["gate_outcome"] = reason
                            break
                if sig_entry["gate_outcome"] is None:
                    if self.pipeline.stats.local2_below_min_net_profit > below_net_before:
                        sig_entry["gate_outcome"] = "below_min_net_profit"
                if sig_entry["gate_outcome"] is None and res is not None and not getattr(res, "ok", True):
                    sig_entry["gate_outcome"] = getattr(res, "reason", "no_estimate")
                if sig_entry["gate_outcome"] is None and self.is_rpc_mode:
                    sig_entry["gate_outcome"] = "no_estimate"

        return order

    def _intercepted_try_signal(self, state_a: Any, state_b: Any, log: Any, received_monotonic_ns: Optional[int] = None) -> Any:
        hooked_before = self.pipeline.stats.signals_skipped_hooked
        unpriced_before = self.pipeline.stats.signals_skipped_unpriced
        degraded_before = self.pipeline.stats.signals_skipped_excess_threshold_degraded

        order = self.orig_try_signal(state_a, state_b, log, received_monotonic_ns)

        if self._active_sig and self._active_sig["gate_outcome"] is None:
            if self.pipeline.stats.signals_skipped_hooked > hooked_before:
                self._active_sig["gate_outcome"] = "signals_skipped_hooked"
            elif self.pipeline.stats.signals_skipped_unpriced > unpriced_before:
                self._active_sig["gate_outcome"] = "signals_skipped_unpriced"
            elif self.pipeline.stats.signals_skipped_excess_threshold_degraded > degraded_before:
                self._active_sig["gate_outcome"] = "excess_threshold_degraded"

        self._active_sig = None
        return order


def _drain_and_execute_bootstrap_sync(pipeline: SignalPipeline, current_block: Optional[int]) -> None:
    """Inline worker: executes queued bootstrap jobs synchronously and deterministically."""
    if pipeline._bootstrap_queue is None or pipeline.local_state_store is None:
        return

    _BootstrapClient = pipeline_mod._BootstrapClient
    _BootstrapCapReached = pipeline_mod._BootstrapCapReached
    _BootstrapPinExpired = pipeline_mod._BootstrapPinExpired
    utc_hour_key = pipeline_mod.utc_hour_key
    LocalStateStore = local_state_mod.LocalStateStore

    while True:
        if hasattr(pipeline._bootstrap_queue, "empty") and pipeline._bootstrap_queue.empty():
            break
        try:
            if hasattr(pipeline._bootstrap_queue, "get_nowait"):
                item = pipeline._bootstrap_queue.get_nowait()
            else:
                item = pipeline._bootstrap_queue.get()
        except queue.Empty:
            break
        if item is None:
            continue
        key, meta, pinned_hint = item
        head_now = pipeline._current_feed_head()
        pinned = head_now if (isinstance(head_now, int) and head_now > 0) else pinned_hint
        if not (isinstance(pinned, int) and pinned > 0) and current_block:
            pinned = current_block

        proxy = _BootstrapClient(pipeline.client, pipeline, pinned=pinned)
        win = None
        err: Optional[str] = None
        scratch = None
        try:
            cap = pipeline.config.local_bootstrap_request_cap
            with pipeline._bootstrap_lock:
                if pipeline._local2_mode:
                    cur_hr = utc_hour_key()
                    if pipeline._bootstrap_hour_key != cur_hr:
                        pipeline._bootstrap_hour_key = cur_hr
                        pipeline._bootstrap_issued_current_hour = 0
                    capped = cap is not None and pipeline._bootstrap_issued_current_hour >= cap
                else:
                    capped = cap is not None and pipeline._bootstrap_issued >= cap
            if capped:
                err = "REQUEST_CAP_REACHED"
            else:
                scratch = LocalStateStore(
                    half_width_words=pipeline.config.local_state_half_width_words,
                    bootstrap_mode=pipeline.config.local_bootstrap_mode,
                    multicall_max_subcalls=pipeline.config.local_bootstrap_multicall_max_subcalls,
                    read_v3_fee=True,
                )
                block_ref = hex(pinned)
                fee_pips = int(meta.get("fee", 0))
                if meta.get("is_v4"):
                    win = scratch.init_v4_window(
                        proxy, key, V4_POOL_MANAGER_ADDRESS, int(meta["tickSpacing"]), fee_pips,
                        block_ref=block_ref, current_block=pinned,
                    )
                else:
                    if pipeline.config.v3_onchain_fee_venues:
                        is_onchain_venue = pipeline._is_v3_onchain_fee_pool(meta)
                        read_fee = True if is_onchain_venue else None
                        fee_required = is_onchain_venue
                    else:
                        read_fee = None
                        fee_required = False
                    slip_fac = meta.get("factory", "").lower() if pipeline._is_slipstream_pool(meta) else None
                    win = scratch.init_v3_window(
                        proxy, key, None, fee_pips, block_ref=block_ref, current_block=pinned,
                        read_fee=read_fee, fee_required=fee_required,
                        slipstream_factory=slip_fac,
                    )
        except _BootstrapCapReached:
            err = "REQUEST_CAP_REACHED"
            win = None
        except _BootstrapPinExpired:
            err = "PIN_EXPIRED"
            win = None
        except Exception as e:
            err = f"{type(e).__name__}:{e}"
            win = None

        mc = None
        if scratch is not None:
            mc = (
                scratch.multicall_subcalls,
                scratch.multicall_subcall_failures,
                scratch.multicall_rpc_failures,
            )
        pipeline._bootstrap_results.put((key, win, proxy.calls, pinned, err, mc))
        pipeline.pump_bootstrap_results()


def _peek_corpus_first_block(corpus_path: Path) -> Optional[int]:
    """Inspects the first valid log block number in the corpus file."""
    is_gz = str(corpus_path).endswith(".gz")
    op = gzip.open(corpus_path, "rt", encoding="utf-8") if is_gz else open(corpus_path, "r", encoding="utf-8")
    try:
        with op as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if "_corpus_meta" in obj:
                    continue
                blk_raw = obj.get("blockNumber")
                if blk_raw is not None:
                    return int(blk_raw, 16) if isinstance(blk_raw, str) and blk_raw.startswith("0x") else int(blk_raw)
    except Exception:
        pass
    return None


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Replay corpus through SignalPipeline and dump oracle records.")
    p.add_argument("--corpus", type=Path, required=True, help="Input corpus file (.jsonl.gz or .jsonl).")
    p.add_argument("--out", type=Path, required=True, help="Output oracle dump path (.jsonl.gz).")
    p.add_argument("--registry-file", type=Path, required=True, help="Path to pool registry JSON file.")
    p.add_argument("--liquidity-state-file", type=Path, required=True, help="Path to liquidity state JSON file.")
    p.add_argument("--watchlist-mode", choices=["arb-pairs", "all"], default="arb-pairs")
    p.add_argument("--exclude-hooked-v4", action="store_true", default=False)
    p.add_argument("--skip-hooked-signals", action="store_true", default=False)
    p.add_argument("--require-tax-cache", action="store_true", default=False)
    p.add_argument("--tax-cache-file", type=Path, default=None)
    p.add_argument("--quote-mode", default="local2", help="Quote mode (default local2).")
    p.add_argument("--pair-persistence-file", type=Path, default=None)
    p.add_argument("--max-pair-close-le1-frac", type=float, default=0.10)
    p.add_argument("--pair-persist-unknown", choices=["allow", "drop"], default="allow")
    p.add_argument(
        "--v3-onchain-fee-venues",
        type=str,
        default="ramses_v3,other_v3_factory_0x1ac9db4a",
    )
    p.add_argument("--min-effective-excess-bps", type=float, default=3.0)
    p.add_argument("--effective-fee-hurdle", choices=["on", "off"], default="on")
    p.add_argument("--min-net-profit-usd", type=float, default=0.03)
    p.add_argument("--late-log-invalidation", choices=["on", "off"], default="on")
    p.add_argument("--max-quote-lag-blocks", type=int, default=2)
    p.add_argument("--local-bootstrap-mode", choices=["legacy", "batch"], default="batch")

    # Optional / stubbed args
    p.add_argument("--rpc-url", type=str, default=None, help="Optional RPC endpoint (node-backed mode, default OFF).")
    p.add_argument("--eth-price-usd", type=float, default=None)
    p.add_argument("--base-fee-gwei", type=float, default=0.1)
    p.add_argument("--min-pool-usd-volume", type=float, default=1000.0)
    p.add_argument("--local-half-width-words", type=int, default=16)
    p.add_argument("--local2-microbatch", choices=["on", "off"], default="on")
    p.add_argument("--v4-hook-allowlist", type=Path, default=None)
    p.add_argument("--v4-hook-models", type=str, default="")
    p.add_argument("--max-runtime-seconds", type=float, default=0.0)
    p.add_argument("--cu-budget", type=int, default=1000000)
    p.add_argument("--disk-budget-mb", type=float, default=1024.0)
    p.add_argument("--secrets-file", type=Path, default=None)
    return p


def run_oracle_dump(args: argparse.Namespace) -> Path:
    # Tax cache validation
    tax_cache_file = args.tax_cache_file if args.tax_cache_file is not None else tax_cache_mod.DEFAULT_CACHE_FILE
    tax_probe_cache = tax_cache_mod.load_cache(tax_cache_file)
    tax_cache_info = tax_cache_mod.inspect_cache(tax_cache_file, cache=tax_probe_cache)
    tax_cache_missing_or_empty = bool(tax_cache_info["missing_or_empty"])
    if tax_cache_missing_or_empty and args.require_tax_cache:
        raise SystemExit(f"FATAL: --require-tax-cache is set but cache is missing/empty: {tax_cache_info['resolved_path']}")

    # Build watchlist
    v4_hook_models_raw = getattr(args, "v4_hook_models", "") or ""
    enabled_hook_models = parse_v4_hook_models(v4_hook_models_raw) if v4_hook_models_raw else None
    hook_model_registry = V4HookModelRegistry(enabled_hook_models) if enabled_hook_models else None
    hook_policy = load_hook_policy(args.v4_hook_allowlist) if getattr(args, "v4_hook_allowlist", None) is not None else EMPTY

    watchlist, watchlist_report = build_runtime_watchlist(
        args.registry_file, args.liquidity_state_file, args.min_pool_usd_volume,
        watchlist_mode=args.watchlist_mode,
        exclude_hooked_v4=args.exclude_hooked_v4,
        policy=hook_policy,
        hook_models=enabled_hook_models,
    )

    eth_price_usd = args.eth_price_usd
    if eth_price_usd is None:
        pricing_ref_pools = watchlist_report.get("after_prune", {}).get("pricing_ref_pools", 0)
        if pricing_ref_pools == 0:
            eth_price_usd = 2500.0

    v2_fee_table = load_v2_fee_table()
    median_gas_used, gas_source = load_default_gas_estimate()

    v3_venues_raw = getattr(args, "v3_onchain_fee_venues", "") or ""
    v3_venues = frozenset(v.strip().lower() for v in str(v3_venues_raw).split(",") if v.strip())

    base_fee_wei = int(args.base_fee_gwei * 1e9) if args.base_fee_gwei is not None else 100_000_000

    config = PipelineConfig(
        min_pool_usd_volume=args.min_pool_usd_volume,
        min_net_profit_usd=args.min_net_profit_usd,
        skip_hooked_signals=args.skip_hooked_signals,
        eth_price_exclude_hooked=False,
        observability_s8=True,
        hook_policy=hook_policy,
        v4_hook_models=enabled_hook_models,
        hook_model_registry=hook_model_registry,
        submit_latency_ms=SUBMIT_LATENCY_MS_OHIO_DEFAULT,
        eth_price_usd=eth_price_usd,
        base_fee_wei=base_fee_wei,
        cu_budget=None,
        run_mode="replay",
        run_id="oracle_replay",
        fetch_closing_tx_sender=False,
        quote_mode=args.quote_mode,
        local_state_refresh_interval_seconds=0,
        local_state_half_width_words=args.local_half_width_words,
        v2_fee_table=v2_fee_table,
        tax_probe_cache=tax_probe_cache,
        local2_microbatch=(args.local2_microbatch == "on"),
        local2_partial_grid_policy="interior",
        v3_onchain_fee_venues=v3_venues,
        effective_fee_hurdle=args.effective_fee_hurdle,
        min_effective_excess_bps=args.min_effective_excess_bps,
        async_quoting=False,
        async_side_http=False,
        market_refs_refresh_interval_seconds=0,
        stats_snapshot_interval_seconds=0,
        tax_cache_missing_or_empty=tax_cache_missing_or_empty,
        late_log_invalidation=args.late_log_invalidation,
        pair_persistence_file=args.pair_persistence_file,
        min_pair_persist_p50_blocks=0,
        max_pair_close_le1_frac=args.max_pair_close_le1_frac,
        pair_persist_unknown=args.pair_persist_unknown,
        max_quote_lag_blocks=args.max_quote_lag_blocks,
        local_bootstrap_mode=args.local_bootstrap_mode,
    )

    with DeterministicClock() as clock:
        client = OracleStubClient(rpc_url=args.rpc_url)
        writer = DummyWriter()

        pipeline = SignalPipeline(watchlist=watchlist, client=client, writer=writer, config=config)
        pipeline._stop_bootstrap_workers()
        # Clean up any sentinel values sent during shutdown
        if pipeline._bootstrap_queue is not None:
            while not pipeline._bootstrap_queue.empty():
                try:
                    if hasattr(pipeline._bootstrap_queue, "get_nowait"):
                        pipeline._bootstrap_queue.get_nowait()
                    else:
                        pipeline._bootstrap_queue.get()
                except queue.Empty:
                    break

        pipeline._jitter_rng = random.Random(42)
        if hasattr(pipeline, "_prescreen_rng"):
            pipeline._prescreen_rng = random.Random(42)

        is_rpc_mode = bool(args.rpc_url)
        interceptor = SignalInterceptor(pipeline, is_rpc_mode=is_rpc_mode)

        orig_request_window_async = pipeline._request_window_async
        orig_get_block_timestamp = pipeline._get_block_timestamp
        in_sync_request = False

        if is_rpc_mode:
            def _sync_request_window_async(pool_meta: Dict[str, Any], current_block: Optional[int], force: bool = False) -> str:
                nonlocal in_sync_request
                res = orig_request_window_async(pool_meta, current_block, force=force)
                if res == "queued" and not in_sync_request:
                    in_sync_request = True
                    try:
                        _drain_and_execute_bootstrap_sync(pipeline, current_block or client.current_log_block)
                    finally:
                        in_sync_request = False
                return res

            def _rpc_get_block_timestamp(block_number: Optional[int], received_monotonic_ns: Optional[int] = None) -> Optional[int]:
                ts = orig_get_block_timestamp(block_number, received_monotonic_ns)
                if ts is not None:
                    return ts
                if block_number is not None and client.rpc_url:
                    res = client.call("eth_getBlockByNumber", [hex(block_number), False])
                    if res.get("ok") and isinstance(res.get("result"), dict):
                        b_obj = res["result"]
                        ts_raw = b_obj.get("timestamp")
                        if ts_raw is not None:
                            val = int(ts_raw, 16) if isinstance(ts_raw, str) and ts_raw.startswith("0x") else int(ts_raw)
                            pipeline._onchain_block_timestamps[block_number] = val
                            return val
                return None

            pipeline._request_window_async = _sync_request_window_async
            pipeline._get_block_timestamp = _rpc_get_block_timestamp

            # Eager bootstrap pinned to first block
            first_block = _peek_corpus_first_block(args.corpus)
            if first_block and first_block > 0:
                clock.set_block_and_index(first_block, 0)
                client.current_log_block = first_block
                pipeline.feed_head = first_block
                pipeline.log_clock = first_block
                if pipeline._local2_mode and pipeline._eager_bootstrap_pools:
                    in_sync_request = True
                    try:
                        pipeline._pump_eager_bootstrap_queue()
                        _drain_and_execute_bootstrap_sync(pipeline, first_block)
                        while (pipeline._eager_todo or pipeline._eager_retry) and pipeline.stats.eager_bootstrap_completed_at is None:
                            pipeline._pump_eager_bootstrap_queue()
                            _drain_and_execute_bootstrap_sync(pipeline, first_block)
                            if not pipeline._eager_todo and not pipeline._eager_retry:
                                break
                    finally:
                        in_sync_request = False
                    pipeline.pump_bootstrap_results()
                    if pipeline.stats.eager_bootstrap_completed_at is None:
                        pipeline.stats.eager_bootstrap_completed_at = time.time()

        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)

        is_gz_in = str(args.corpus).endswith(".gz")
        is_gz_out = str(out_path).endswith(".gz")

        open_in = gzip.open(args.corpus, "rt", encoding="utf-8") if is_gz_in else open(args.corpus, "r", encoding="utf-8")
        f_bin = None
        gz_out = None
        if is_gz_out:
            f_bin = open(out_path, "wb")
            gz_out = gzip.GzipFile(filename="", mode="wb", fileobj=f_bin, mtime=0.0)
            open_out = io.TextIOWrapper(gz_out, encoding="utf-8")
        else:
            open_out = open(out_path, "w", encoding="utf-8")

        try:
            log_i = 0
            with open_in as f_in:
                for line in f_in:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        raw_obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue

                    if "_corpus_meta" in raw_obj:
                        continue

                    log = raw_obj
                    blk_raw = log.get("blockNumber", 0)
                    blk = int(blk_raw, 16) if isinstance(blk_raw, str) and blk_raw.startswith("0x") else int(blk_raw or 0)
                    idx_raw = log.get("logIndex", 0)
                    idx = int(idx_raw, 16) if isinstance(idx_raw, str) and idx_raw.startswith("0x") else int(idx_raw or 0)

                    # Update synthetic clock & ns
                    clock.set_block_and_index(blk, idx)
                    synth_ns = int(blk * 1_000_000_000 + idx * 1_000)

                    client.current_log_block = blk
                    pipeline.feed_head = blk
                    pipeline.log_clock = blk
                    interceptor.current_signals.clear()

                    pool_key = resolve_log_pool(log)
                    stale_before = pipeline.store.skipped_stale_out_of_order
                    state_before = pipeline.store.states.get(pool_key)

                    # Execute pipeline handle_log
                    orders = pipeline.handle_log(log, synth_ns)

                    state_after = pipeline.store.states.get(pool_key)
                    applied = False
                    skip_reason = None

                    # FeeAdjustment event?
                    dec_fee = pipeline_mod.LocalStateStore.decode_v3_fee_adjustment_log(log) if pipeline.local_state_store else None
                    if dec_fee is not None and pipeline.config.v3_onchain_fee_venues:
                        applied = True
                    elif pipeline._try_apply_liquidity_event(log, replay=True):
                        applied = True
                    elif state_after is not None and state_after is not state_before:
                        applied = True
                    else:
                        applied = False
                        if pipeline.store.skipped_stale_out_of_order > stale_before:
                            skip_reason = "stale_out_of_order"
                        elif (log.get("address") or "").lower() in pipeline.watchlist:
                            skip_reason = "undecodable"
                        else:
                            skip_reason = "unknown_pool"

                    # If microbatch was active and pending items were flushed
                    for s in interceptor.current_signals:
                        if s["gate_outcome"] is None:
                            s["gate_outcome"] = "window_missing"

                    serialized_signals = [serialize_signal(s) for s in interceptor.current_signals]
                    pool_state_dict = serialize_pool_state(state_after)

                    out_rec = {
                        "i": log_i,
                        "block": blk,
                        "log_index": idx,
                        "address": (log.get("address") or "").lower(),
                        "applied": applied,
                        "pool_state_after": pool_state_dict,
                        "signals": serialized_signals,
                    }
                    if skip_reason is not None:
                        out_rec["skip_reason"] = skip_reason

                    open_out.write(json.dumps(out_rec, sort_keys=True, separators=(",", ":")) + "\n")
                    log_i += 1

                # Summary line
                pipeline.flush_pending()
                summary_dict = {
                    "_oracle_summary": pipeline.stats_summary(),
                    "rpc_calls_by_method": client.calls_by_method,
                    "rpc_errors_by_method": client.errors_by_method,
                }
                open_out.write(json.dumps(summary_dict, sort_keys=True, separators=(",", ":"), default=str) + "\n")
        finally:
            if open_out is not None:
                try:
                    open_out.close()
                except Exception:
                    pass
            if gz_out is not None:
                try:
                    gz_out.close()
                except Exception:
                    pass
            if f_bin is not None:
                try:
                    f_bin.close()
                except Exception:
                    pass
            if is_rpc_mode:
                pipeline._request_window_async = orig_request_window_async
                pipeline._get_block_timestamp = orig_get_block_timestamp
            interceptor.uninstall()
            pipeline.shutdown_quote_workers()
            if pipeline._bootstrap_queue is not None:
                for _ in pipeline._bootstrap_workers:
                    try:
                        pipeline._bootstrap_queue.put(None)
                    except Exception:
                        pass
            pipeline.close()

    return out_path


def main(argv: List[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        out_path = run_oracle_dump(args)
        print(f"Oracle dump completed: {out_path}")
        return 0
    except Exception as e:
        print(f"[!] ERROR: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
