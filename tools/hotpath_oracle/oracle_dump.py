#!/usr/bin/env python3
"""
oracle_dump.py - Tool 2 for rh-hotpath P1-B.

Replays a captured log corpus through the real a6ba740 SignalPipeline and dumps,
per log, the pool-state update and every pre-quote signal decision.
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures
import copy
from dataclasses import dataclass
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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.hotpath_oracle.capture_corpus import (  # noqa: E402
    CORPUS_TOPICS,
    extract_rpc_host,
    fetch_logs,
    load_addresses,
    log_sort_key,
    rpc_request,
)

import tools.shadow.pipeline as pipeline_mod  # noqa: E402
from tools.shadow.amm_state import PoolState  # noqa: E402
from tools.shadow.pipeline import (  # noqa: E402
    PipelineConfig,
    SignalPipeline,
    SUBMIT_LATENCY_MS_OHIO_DEFAULT,
    load_default_gas_estimate,
    pool_state_snapshot,
)
from tools.radar_full_scanner import normalize_token_addr  # noqa: E402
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


class TapeMiss(BaseException):
    """Raised when an RPC request is not found in the recorded RPC tape."""
    pass


class TapeRecorder:
    """Records RPC requests and responses to a .jsonl.gz or .jsonl file."""

    def __init__(self, tape_path: Path):
        self.tape_path = Path(tape_path)
        self.tape_path.parent.mkdir(parents=True, exist_ok=True)
        self.seq = 0
        is_gz = str(self.tape_path).endswith(".gz")
        if is_gz:
            self._f_bin = open(self.tape_path, "wb")
            self._gz = gzip.GzipFile(filename="", mode="wb", fileobj=self._f_bin, mtime=0.0)
            self._out = io.TextIOWrapper(self._gz, encoding="utf-8")
        else:
            self._f_bin = None
            self._gz = None
            self._out = open(self.tape_path, "w", encoding="utf-8")

    def record(
        self,
        method: str,
        params: list,
        response: Optional[dict] = None,
        result: Any = None,
        error: Any = None,
    ) -> None:
        rec = {
            "seq": self.seq,
            "method": method,
            "params": params,
            "response": response or ({"error": error} if error is not None else {"result": result}),
            "result": result,
            "error": error,
        }
        self.seq += 1
        self._out.write(json.dumps(rec, sort_keys=True, separators=(",", ":")) + "\n")
        self._out.flush()

    def close(self) -> None:
        if self._out is not None:
            try:
                self._out.close()
            except Exception:
                pass
            self._out = None
        if self._gz is not None:
            try:
                self._gz.close()
            except Exception:
                pass
            self._gz = None
        if self._f_bin is not None:
            try:
                self._f_bin.close()
            except Exception:
                pass
            self._f_bin = None


class TapeReplayer:
    """Replays RPC responses from a recorded .jsonl.gz or .jsonl tape file."""

    def __init__(self, tape_path: Path):
        self.tape_path = Path(tape_path)
        if not self.tape_path.exists():
            raise FileNotFoundError(f"Tape file not found: {self.tape_path}")
        self.entries_by_key: Dict[Tuple[str, str], collections.deque] = collections.defaultdict(collections.deque)
        self.total_entries = 0
        self._load()

    def _load(self) -> None:
        is_gz = str(self.tape_path).endswith(".gz")
        op = gzip.open(self.tape_path, "rt", encoding="utf-8") if is_gz else open(self.tape_path, "r", encoding="utf-8")
        with op as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if "_tape_meta" in rec:
                    continue
                method = rec.get("method")
                params = rec.get("params", [])
                canonical = json.dumps(params, sort_keys=True, separators=(",", ":"))
                key = (method, canonical)
                self.entries_by_key[key].append(rec)
                self.total_entries += 1

    def get_response(self, method: str, params: list) -> Dict[str, Any]:
        canonical = json.dumps(params, sort_keys=True, separators=(",", ":"))
        key = (method, canonical)
        q = self.entries_by_key.get(key)
        if not q or len(q) == 0:
            raise TapeMiss(f"TAPE_MISS: {method} with params {canonical}")
        return q.popleft()


ALLOWED_NODE_METHODS = frozenset({
    "eth_call",
    "eth_getStorageAt",
    "eth_blockNumber",
    "eth_getBlockByNumber",
    "eth_gasPrice",
})


def pin_rpc_params(method: str, params: list, current_block: Optional[int]) -> list:
    """Pins RPC request block parameters to current_block."""
    if method == "eth_gasPrice":
        return []
    pinned_params = list(params)
    if current_block is not None:
        blk_hex = hex(current_block)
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
    return pinned_params


@dataclass
class PoolBootstrapResult:
    key: str
    win: Any
    calls: int
    pinned: int
    err: Optional[str]
    mc: Any
    tape_entries: List[Dict[str, Any]]
    calls_by_method: Dict[str, int]
    errors_by_method: Dict[str, int]


class BootstrapWorkerClient:
    """Per-pool worker client for concurrent bootstrap.
    Executes RPC calls via HTTP or reads from tape_reader without modifying global meters or tape.
    Records local tape entries and call meters for deterministic commit."""

    def __init__(self, rpc_url: Optional[str], pinned_block: int, tape_reader: Optional[TapeReplayer] = None):
        self.rpc_url = rpc_url
        self.pinned_block = pinned_block
        self.tape_reader = tape_reader
        self.tape_entries: List[Dict[str, Any]] = []
        self.calls_by_method: Dict[str, int] = collections.defaultdict(int)
        self.errors_by_method: Dict[str, int] = collections.defaultdict(int)
        self.call_count = 0
        self.successful_calls = 0

    def pin_params(self, method: str, params: list) -> list:
        return pin_rpc_params(method, params, self.pinned_block)

    def call_raw(self, method: str, params: list, *args: Any, **kwargs: Any) -> dict:
        self.call_count += 1
        pinned_params = self.pin_params(method, params)

        if not self.rpc_url and self.tape_reader is None:
            raise OracleNoNetwork(f"StubRpcClient: network access forbidden (attempted {method})")

        if method not in ALLOWED_NODE_METHODS:
            self.errors_by_method[method] += 1
            raise OracleRpcMethodForbidden(f"Method {method} not allowed; only {ALLOWED_NODE_METHODS} allowed")

        self.calls_by_method[method] += 1

        if self.tape_reader is not None:
            entry = self.tape_reader.get_response(method, pinned_params)
            err = entry.get("error")
            if err is None and "response" in entry and isinstance(entry["response"], dict):
                err = entry["response"].get("error")
            if err is not None:
                self.errors_by_method[method] += 1
                return {"ok": False, "error": err}
            res = entry.get("result")
            if res is None and "response" in entry and isinstance(entry["response"], dict) and "result" in entry["response"]:
                res = entry["response"].get("result")
            self.successful_calls += 1
            return {"ok": True, "result": res}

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
                    self.errors_by_method[method] += 1
                    err_val = data["error"]
                    self.tape_entries.append({
                        "method": method,
                        "params": pinned_params,
                        "response": {"error": err_val},
                        "result": None,
                        "error": err_val,
                    })
                    return {"ok": False, "error": err_val}
                self.successful_calls += 1
                res_val = data.get("result")
                self.tape_entries.append({
                    "method": method,
                    "params": pinned_params,
                    "response": {"result": res_val},
                    "result": res_val,
                    "error": None,
                })
                return {"ok": True, "result": res_val}
        except Exception as exc:
            self.errors_by_method[method] += 1
            err_msg = str(exc)
            self.tape_entries.append({
                "method": method,
                "params": pinned_params,
                "response": {"error": err_msg},
                "result": None,
                "error": err_msg,
            })
            return {"ok": False, "error": err_msg}

    def call(self, method: str, params: list, *args: Any, **kwargs: Any) -> dict:
        return self.call_raw(method, params, *args, **kwargs)


class _BootstrapWorkerProxy:
    def __init__(self, client: BootstrapWorkerClient) -> None:
        self._inner = client
        self.calls = 0

    def call_raw(self, method: str, params: Any) -> Any:
        self.calls += 1
        return self._inner.call_raw(method, params)

    def call(self, method: str, params: Any) -> Any:
        return self.call_raw(method, params)


def _execute_single_pool_bootstrap(
    key: str,
    meta: Dict[str, Any],
    pinned: int,
    rpc_url: Optional[str],
    tape_reader: Optional[TapeReplayer],
    config: PipelineConfig,
    is_v3_onchain_fee: bool,
    slipstream_factory: Optional[str],
) -> PoolBootstrapResult:
    worker_client = BootstrapWorkerClient(rpc_url=rpc_url, pinned_block=pinned, tape_reader=tape_reader)
    proxy = _BootstrapWorkerProxy(worker_client)
    win = None
    err: Optional[str] = None
    scratch = None
    try:
        scratch = local_state_mod.LocalStateStore(
            half_width_words=config.local_state_half_width_words,
            bootstrap_mode=config.local_bootstrap_mode,
            multicall_max_subcalls=config.local_bootstrap_multicall_max_subcalls,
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
            if config.v3_onchain_fee_venues:
                read_fee = True if is_v3_onchain_fee else None
                fee_required = is_v3_onchain_fee
            else:
                read_fee = None
                fee_required = False
            win = scratch.init_v3_window(
                proxy, key, None, fee_pips, block_ref=block_ref, current_block=pinned,
                read_fee=read_fee, fee_required=fee_required,
                slipstream_factory=slipstream_factory,
            )
    except TapeMiss:
        raise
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

    return PoolBootstrapResult(
        key=key,
        win=win,
        calls=proxy.calls,
        pinned=pinned,
        err=err,
        mc=mc,
        tape_entries=worker_client.tape_entries,
        calls_by_method=dict(worker_client.calls_by_method),
        errors_by_method=dict(worker_client.errors_by_method),
    )


class OracleStubClient:
    """Stub RPC client that never touches the network unless --rpc-url is explicitly provided,

    or replays recorded responses when tape_reader is provided.
    """

    ALLOWED_NODE_METHODS = ALLOWED_NODE_METHODS

    def __init__(
        self,
        rpc_url: Optional[str] = None,
        tape_writer: Optional[TapeRecorder] = None,
        tape_reader: Optional[TapeReplayer] = None,
    ):
        self.rpc_url = rpc_url
        self.tape_writer = tape_writer
        self.tape_reader = tape_reader
        self.call_count = 0
        self.successful_calls = 0
        self.calls: List[Tuple[str, list]] = []
        self.calls_by_method: Dict[str, int] = {m: 0 for m in self.ALLOWED_NODE_METHODS}
        self.errors_by_method: Dict[str, int] = {m: 0 for m in self.ALLOWED_NODE_METHODS}
        self.current_log_block: Optional[int] = None
        self.lag_overrun_count = 0

    def reset_for_bootstrap_round(self) -> None:
        """Resets call meters before re-running eager bootstrap on new head."""
        self.call_count = 0
        self.successful_calls = 0
        self.calls.clear()
        self.calls_by_method = {m: 0 for m in self.ALLOWED_NODE_METHODS}
        self.errors_by_method = {m: 0 for m in self.ALLOWED_NODE_METHODS}

    def pin_params(self, method: str, params: list) -> list:
        return pin_rpc_params(method, params, self.current_log_block)

    def call(self, method: str, params: list, *args: Any, **kwargs: Any) -> dict:
        return self.call_raw(method, params, *args, **kwargs)

    def call_raw(self, method: str, params: list, *args: Any, **kwargs: Any) -> dict:
        self.call_count += 1
        self.calls.append((method, params))

        if not self.rpc_url and self.tape_reader is None:
            raise OracleNoNetwork(f"StubRpcClient: network access forbidden (attempted {method})")

        if method not in self.ALLOWED_NODE_METHODS:
            self.errors_by_method[method] = self.errors_by_method.get(method, 0) + 1
            raise OracleRpcMethodForbidden(f"Method {method} not allowed; only {self.ALLOWED_NODE_METHODS} allowed")

        self.calls_by_method[method] = self.calls_by_method.get(method, 0) + 1
        pinned_params = self.pin_params(method, params)

        # Replay mode
        if self.tape_reader is not None:
            entry = self.tape_reader.get_response(method, pinned_params)
            err = entry.get("error")
            if err is None and "response" in entry and isinstance(entry["response"], dict):
                err = entry["response"].get("error")
            if err is not None:
                self.errors_by_method[method] = self.errors_by_method.get(method, 0) + 1
                return {"ok": False, "error": err}
            res = entry.get("result")
            if res is None and "response" in entry and isinstance(entry["response"], dict) and "result" in entry["response"]:
                res = entry["response"].get("result")
            self.successful_calls += 1
            return {"ok": True, "result": res}

        # Live network mode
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
                    if self.tape_writer is not None:
                        self.tape_writer.record(method, pinned_params, response={"error": data["error"]}, error=data["error"])
                    return {"ok": False, "error": data["error"]}
                self.successful_calls += 1
                res = data.get("result")
                if self.tape_writer is not None:
                    self.tape_writer.record(method, pinned_params, response={"result": res}, result=res)
                return {"ok": True, "result": res}
        except Exception as exc:
            self.errors_by_method[method] = self.errors_by_method.get(method, 0) + 1
            err_msg = str(exc)
            if self.tape_writer is not None:
                self.tape_writer.record(method, pinned_params, response={"error": err_msg}, error=err_msg)
            return {"ok": False, "error": err_msg}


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
        self.current_synth_ns = 0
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

    orig_client_blk = getattr(pipeline.client, "current_log_block", None)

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

        if hasattr(pipeline.client, "current_log_block"):
            pipeline.client.current_log_block = pinned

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
        except TapeMiss:
            raise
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

    if hasattr(pipeline.client, "current_log_block") and orig_client_blk is not None:
        pipeline.client.current_log_block = orig_client_blk


def _peek_corpus_meta(corpus_path: Path) -> Optional[Dict[str, Any]]:
    """Reads _corpus_meta from the first line of the corpus if present."""
    if not corpus_path.exists():
        return None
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
                    return None
                if "_corpus_meta" in obj:
                    return obj["_corpus_meta"]
                return None
    except Exception:
        pass
    return None


def _peek_corpus_first_block(corpus_path: Path) -> Optional[int]:
    """Inspects the first valid log block number in the corpus file, checking _corpus_meta first."""
    meta = _peek_corpus_meta(corpus_path)
    if meta is not None:
        bpb = meta.get("bootstrap_pinned_block")
        if bpb is not None:
            return int(bpb)
        fb = meta.get("from_block")
        if fb is not None:
            return int(fb)
    is_gz = str(corpus_path).endswith(".gz")
    op = gzip.open(corpus_path, "rt", encoding="utf-8") if is_gz else open(corpus_path, "r", encoding="utf-8")
    try:
        with op as f:
            for line in f:
                line = line.strip()
                if not line or "_corpus_meta" in line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                blk_raw = obj.get("blockNumber")
                if blk_raw is not None:
                    return int(blk_raw, 16) if isinstance(blk_raw, str) and blk_raw.startswith("0x") else int(blk_raw)
    except Exception:
        pass
    return None


def run_eager_bootstrap(
    pipeline: SignalPipeline,
    client: OracleStubClient,
    clock: DeterministicClock,
    first_block: int,
    concurrency: int = 16,
) -> None:
    """Executes eager bootstrap pinned to first_block with bounded concurrency across pools,
    applying results and recording tape entries in deterministic sorted pool key order."""
    clock.set_block_and_index(first_block, 0)
    pipeline._start_monotonic = clock._mock_monotonic()
    pipeline._eager_bootstrap_start_time = time.time()
    client.current_log_block = first_block
    pipeline.feed_head = first_block
    pipeline.log_clock = first_block

    if not (pipeline._local2_mode and pipeline._eager_bootstrap_pools):
        return

    workers_count = max(1, concurrency)

    while (pipeline._eager_todo or pipeline._eager_retry) and pipeline.stats.eager_bootstrap_completed_at is None:
        batch_metas: List[Dict[str, Any]] = []
        if pipeline._eager_todo:
            batch_metas.extend(pipeline._eager_todo)
            pipeline._eager_todo.clear()
        if pipeline._eager_retry:
            batch_metas.extend(pipeline._eager_retry)
            pipeline._eager_retry.clear()

        unique_pools: Dict[str, Dict[str, Any]] = {}
        for meta in batch_metas:
            pk = canonical_pool_key(meta.get("pool", ""))
            if pk and pk not in unique_pools:
                unique_pools[pk] = meta

        sorted_keys = sorted(unique_pools.keys())
        if not sorted_keys:
            break

        results: List[PoolBootstrapResult] = []

        if client.rpc_url and workers_count > 1 and client.tape_reader is None:
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers_count) as executor:
                future_map = {
                    executor.submit(
                        _execute_single_pool_bootstrap,
                        pk,
                        unique_pools[pk],
                        first_block,
                        client.rpc_url,
                        client.tape_reader,
                        pipeline.config,
                        pipeline._is_v3_onchain_fee_pool(unique_pools[pk]),
                        unique_pools[pk].get("factory", "").lower() if pipeline._is_slipstream_pool(unique_pools[pk]) else None,
                    ): pk
                    for pk in sorted_keys
                }
                for fut in concurrent.futures.as_completed(future_map):
                    res = fut.result()
                    results.append(res)
        else:
            for pk in sorted_keys:
                res = _execute_single_pool_bootstrap(
                    pk,
                    unique_pools[pk],
                    first_block,
                    client.rpc_url,
                    client.tape_reader,
                    pipeline.config,
                    pipeline._is_v3_onchain_fee_pool(unique_pools[pk]),
                    unique_pools[pk].get("factory", "").lower() if pipeline._is_slipstream_pool(unique_pools[pk]) else None,
                )
                results.append(res)

        # DETERMINISTIC ORDER COMMIT: Sort results by pool key
        results.sort(key=lambda r: r.key.lower())

        for r in results:
            # 1. Record tape in deterministic order
            if client.tape_writer is not None:
                for entry in r.tape_entries:
                    client.tape_writer.record(
                        entry["method"],
                        entry["params"],
                        response=entry["response"],
                        result=entry["result"],
                        error=entry["error"],
                    )

            # 2. Accumulate client meters
            for m, count in r.calls_by_method.items():
                client.calls_by_method[m] = client.calls_by_method.get(m, 0) + count
            for m, count in r.errors_by_method.items():
                client.errors_by_method[m] = client.errors_by_method.get(m, 0) + count
            tot_calls = sum(r.calls_by_method.values())
            tot_errs = sum(r.errors_by_method.values())
            client.call_count += tot_calls
            client.successful_calls += (tot_calls - tot_errs)

            # 3. Apply to pipeline in deterministic order
            pipeline._bootstrap_results.put((r.key, r.win, r.calls, r.pinned, r.err, r.mc))

        # Pump results into pipeline
        pipeline.pump_bootstrap_results()

        if not pipeline._eager_todo and not pipeline._eager_retry:
            break

    if pipeline.stats.eager_bootstrap_completed_at is None:
        pipeline.stats.eager_bootstrap_completed_at = time.time()



def process_single_log(
    raw_obj: Dict[str, Any],
    log_i: int,
    pipeline: SignalPipeline,
    client: OracleStubClient,
    clock: DeterministicClock,
    interceptor: SignalInterceptor,
    open_out: io.TextIOBase,
) -> None:
    """Feeds a single log through the exact oracle pipeline and records the outcome."""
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


def finalize_oracle_run(
    pipeline: SignalPipeline,
    client: OracleStubClient,
) -> Tuple[Dict[str, Any], bool]:
    """Runs identical end-of-run finalization for follow and replay modes,
    and returns deterministic summary with wall-clock-derived flags stripped for follow_meta."""
    pipeline.flush_pending()
    pipeline.shutdown_quote_workers()
    pipeline.finalize_all_remaining(reason="oracle run completed")

    raw_summary = pipeline.stats_summary()
    stats_dict = raw_summary.get("stats", {})
    eth_price_never_set = bool(stats_dict.pop("eth_price_never_set", False))

    summary_dict = {
        "_oracle_summary": raw_summary,
        "rpc_calls_by_method": dict(client.calls_by_method),
        "rpc_errors_by_method": dict(client.errors_by_method),
    }
    return summary_dict, eth_price_never_set


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Replay corpus or follow chain head through SignalPipeline and dump oracle records.")
    p.add_argument("--follow", action="store_true", default=False, help="Follow chain head mode in real-time.")
    p.add_argument("--corpus", type=Path, default=None, help="Input corpus file (.jsonl.gz or .jsonl).")
    p.add_argument("--out", type=Path, required=True, help="Output oracle dump path (.jsonl.gz).")
    p.add_argument("--corpus-out", type=Path, default=None, help="Output corpus path (.jsonl.gz) for follow mode.")
    p.add_argument("--tape-out", type=Path, default=None, help="Output RPC tape path (.jsonl.gz).")
    p.add_argument("--tape-in", type=Path, default=None, help="Input RPC tape path (.jsonl.gz or .jsonl) for replay.")
    p.add_argument("--addresses-file", type=Path, default=None, help="Path to JSON file containing addresses (required for --follow).")
    p.add_argument("--minutes", type=float, default=None, help="Duration in minutes to follow chain head.")
    p.add_argument("--from-block", type=int, default=None, help="Start block number (inclusive).")
    p.add_argument("--poll-interval-ms", type=int, default=100, help="Polling interval in milliseconds (default 100).")
    p.add_argument("--chunk-blocks", type=int, default=200, help="Number of blocks per eth_getLogs chunk request (default 200).")
    p.add_argument("--max-blocks", type=int, default=None, help="Optional maximum number of blocks to process in follow mode.")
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
    p.add_argument(
        "--market-refs-refresh-interval-seconds",
        type=float,
        default=60.0,
        help="Interval in seconds to refresh market refs (ETH price from pool state). Default 60.0.",
    )
    p.add_argument("--late-log-invalidation", choices=["on", "off"], default="on")
    p.add_argument("--max-quote-lag-blocks", type=int, default=2)
    p.add_argument("--local-bootstrap-mode", choices=["legacy", "batch"], default="batch")
    p.add_argument(
        "--bootstrap-concurrency",
        type=int,
        default=16,
        help="Bounded worker pool concurrency for pinned eager bootstrap RPC reads (default 16).",
    )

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
    # Validation
    if args.follow:
        if not args.rpc_url:
            raise ValueError("--rpc-url is required in --follow mode")
        if args.minutes is None or args.minutes <= 0:
            raise ValueError("--minutes > 0 is required in --follow mode")
        if not args.addresses_file:
            raise ValueError("--addresses-file is required in --follow mode")
        if not args.corpus_out:
            raise ValueError("--corpus-out is required in --follow mode")
        if not str(args.corpus_out).endswith(".jsonl.gz"):
            raise ValueError(f"--corpus-out must end with .jsonl.gz: {args.corpus_out}")
    else:
        if not args.corpus:
            raise ValueError("--corpus is required in batch mode (unless --follow is specified)")

    if args.tape_out and not str(args.tape_out).endswith(".jsonl.gz"):
        raise ValueError(f"--tape-out must end with .jsonl.gz: {args.tape_out}")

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
    if eth_price_usd is None and getattr(args, "corpus", None):
        corpus_meta = _peek_corpus_meta(args.corpus)
        if corpus_meta and corpus_meta.get("eth_price_usd") is not None:
            eth_price_usd = float(corpus_meta["eth_price_usd"])

    pricing_ref_pools = watchlist_report.get("after_prune", {}).get("pricing_ref_pools", 0)
    if pricing_ref_pools == 0 and eth_price_usd is None:
        raise ValueError(
            "no WETH/USDG or WETH/USDC pricing-reference pool in watchlist, and --eth-price-usd was not given"
        )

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
        market_refs_refresh_interval_seconds=args.market_refs_refresh_interval_seconds,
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
        tape_writer = TapeRecorder(args.tape_out) if args.tape_out else None
        tape_reader = TapeReplayer(args.tape_in) if args.tape_in else None
        client = OracleStubClient(rpc_url=args.rpc_url, tape_writer=tape_writer, tape_reader=tape_reader)
        writer = DummyWriter()

        is_rpc_mode = bool(args.rpc_url or args.tape_in)

        def _make_pipeline_and_interceptor() -> Tuple[SignalPipeline, SignalInterceptor]:
            pipe = SignalPipeline(watchlist=watchlist, client=client, writer=writer, config=config)
            pipe._stop_bootstrap_workers()
            # Clean up any sentinel values sent during shutdown
            if pipe._bootstrap_queue is not None:
                while not pipe._bootstrap_queue.empty():
                    try:
                        if hasattr(pipe._bootstrap_queue, "get_nowait"):
                            pipe._bootstrap_queue.get_nowait()
                        else:
                            pipe._bootstrap_queue.get()
                    except queue.Empty:
                        break

            pipe._jitter_rng = random.Random(42)
            if hasattr(pipe, "_prescreen_rng"):
                pipe._prescreen_rng = random.Random(42)
            pipe._last_market_refs_refresh_monotonic = None

            iceptor = SignalInterceptor(pipe, is_rpc_mode=is_rpc_mode)
            orig_req_win = pipe._request_window_async
            orig_get_ts = pipe._get_block_timestamp
            in_sync_req = False

            if is_rpc_mode:
                pipe._orig_request_window_async = orig_req_win
                pipe._orig_get_block_timestamp = orig_get_ts

                def _sync_request_window_async(pool_meta: Dict[str, Any], current_block: Optional[int], force: bool = False) -> str:
                    nonlocal in_sync_req
                    res = orig_req_win(pool_meta, current_block, force=force)
                    if res == "queued" and not in_sync_req:
                        in_sync_req = True
                        try:
                            _drain_and_execute_bootstrap_sync(pipe, current_block or client.current_log_block)
                        finally:
                            in_sync_req = False
                    return res

                def _rpc_get_block_timestamp(block_number: Optional[int], received_monotonic_ns: Optional[int] = None) -> Optional[int]:
                    ts = orig_get_ts(block_number, received_monotonic_ns)
                    if ts is not None:
                        return ts
                    if block_number is not None and (client.rpc_url or client.tape_reader):
                        res = client.call("eth_getBlockByNumber", [hex(block_number), False])
                        if res.get("ok") and isinstance(res.get("result"), dict):
                            b_obj = res["result"]
                            ts_raw = b_obj.get("timestamp")
                            if ts_raw is not None:
                                val = int(ts_raw, 16) if isinstance(ts_raw, str) and ts_raw.startswith("0x") else int(ts_raw)
                                pipe._onchain_block_timestamps[block_number] = val
                                return val
                    return None

                pipe._request_window_async = _sync_request_window_async
                pipe._get_block_timestamp = _rpc_get_block_timestamp

            return pipe, iceptor

        pipeline, interceptor = _make_pipeline_and_interceptor()

        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)

        is_gz_out = str(out_path).endswith(".gz")
        f_bin = None
        gz_out = None
        if is_gz_out:
            f_bin = open(out_path, "wb")
            gz_out = gzip.GzipFile(filename="", mode="wb", fileobj=f_bin, mtime=0.0)
            open_out = io.TextIOWrapper(gz_out, encoding="utf-8")
        else:
            open_out = open(out_path, "w", encoding="utf-8")

        f_corpus_bin = None
        gz_corpus = None
        open_corpus = None

        try:
            if args.follow:
                out_corpus_path = Path(args.corpus_out)
                out_corpus_path.parent.mkdir(parents=True, exist_ok=True)
                f_corpus_bin = open(out_corpus_path, "wb")
                gz_corpus = gzip.GzipFile(filename="", mode="wb", fileobj=f_corpus_bin, mtime=0.0)
                open_corpus = io.TextIOWrapper(gz_corpus, encoding="utf-8")

                addresses, addrs_sha256 = load_addresses(args.addresses_file)

                lag_overrun_count = 0
                lag_overrun_events: List[Dict[str, Any]] = []

                # Bootstrap-then-follow loop
                bootstrap_rounds = 0
                bootstrap_history: List[Dict[str, Any]] = []
                final_pinned_block = 0
                head_samples: List[Dict[str, Any]] = []
                t_bootstrap_start = clock._orig_monotonic()
                req_id = 1000

                while True:
                    bootstrap_rounds += 1
                    res_head = rpc_request(args.rpc_url, "eth_blockNumber", [], req_id=req_id)
                    req_id += 1
                    head_before = int(res_head, 16) if isinstance(res_head, str) else int(res_head)
                    head_samples.append({
                        "time_mono": clock._orig_monotonic(),
                        "head": head_before,
                        "phase": f"bootstrap_round_{bootstrap_rounds}_before",
                    })

                    pinned_block = args.from_block if (args.from_block is not None and bootstrap_rounds == 1) else max(0, head_before - 2)

                    if bootstrap_rounds > 1:
                        client.reset_for_bootstrap_round()
                        if tape_writer is not None:
                            tape_writer.close()
                            tape_writer = TapeRecorder(args.tape_out)
                            client.tape_writer = tape_writer
                        pipeline, interceptor = _make_pipeline_and_interceptor()

                    if is_rpc_mode:
                        in_sync_request = True
                        try:
                            run_eager_bootstrap(
                                pipeline,
                                client,
                                clock,
                                pinned_block,
                                concurrency=getattr(args, "bootstrap_concurrency", 16),
                            )
                        finally:
                            in_sync_request = False

                    res_head_after = rpc_request(args.rpc_url, "eth_blockNumber", [], req_id=req_id)
                    req_id += 1
                    head_after = int(res_head_after, 16) if isinstance(res_head_after, str) else int(res_head_after)
                    head_samples.append({
                        "time_mono": clock._orig_monotonic(),
                        "head": head_after,
                        "phase": f"bootstrap_round_{bootstrap_rounds}_after",
                    })

                    lag = head_after - pinned_block
                    if lag > 64:
                        lag_overrun_count += 1
                        lag_overrun_events.append({
                            "phase": f"bootstrap_round_{bootstrap_rounds}",
                            "pinned_block": pinned_block,
                            "cur_head": head_after,
                            "lag": lag,
                        })
                    bootstrap_history.append({
                        "round": bootstrap_rounds,
                        "pinned_block": pinned_block,
                        "head_before": head_before,
                        "head_after": head_after,
                        "lag": lag,
                    })
                    final_pinned_block = pinned_block

                    if lag > 64 and bootstrap_rounds < 3:
                        logger.info(
                            f"Bootstrap round {bootstrap_rounds} finished with lag {lag} > 64 ({pinned_block} vs {head_after}), re-running bootstrap pinned to new head-2"
                        )
                        continue
                    else:
                        break

                t_bootstrap_end = clock._orig_monotonic()
                bootstrap_duration_s = t_bootstrap_end - t_bootstrap_start

                # Start processing logs from final_pinned_block + 1
                start_block = final_pinned_block + 1
                last_processed_block = final_pinned_block

                rpc_host = extract_rpc_host(args.rpc_url)
                created_utc = datetime.now(timezone.utc).isoformat()
                corpus_header = {
                    "_corpus_meta": {
                        "rpc_host": rpc_host,
                        "from_block": start_block,
                        "bootstrap_pinned_block": final_pinned_block,
                        "addresses_count": len(addresses),
                        "addresses_sha256": addrs_sha256,
                        "created_utc": created_utc,
                        "eth_price_usd": pipeline.config.eth_price_usd,
                    }
                }
                open_corpus.write(json.dumps(corpus_header, separators=(",", ":")) + "\n")
                open_corpus.flush()

                log_i = 0
                start_mono = clock._orig_monotonic()
                duration_s = float(args.minutes) * 60.0
                poll_interval_s = float(args.poll_interval_ms) / 1000.0
                chunk_size = max(1, int(args.chunk_blocks))
                max_blocks = getattr(args, "max_blocks", None)
                polls_count = 0
                polls_with_new_blocks = 0
                blocks_processed = 0

                while True:
                    now_mono = clock._orig_monotonic()
                    if now_mono - start_mono >= duration_s:
                        break

                    t_poll_start = clock._orig_monotonic()
                    res_head = rpc_request(args.rpc_url, "eth_blockNumber", [], req_id=req_id)
                    req_id += 1
                    cur_head = int(res_head, 16) if isinstance(res_head, str) else int(res_head)
                    target = cur_head - 2
                    polls_count += 1
                    head_samples.append({
                        "time_mono": t_poll_start,
                        "head": cur_head,
                        "phase": "poll",
                    })

                    if target > last_processed_block:
                        polls_with_new_blocks += 1
                        from_blk = last_processed_block + 1
                        to_blk = target
                        lag = cur_head - from_blk
                        if lag > 64:
                            lag_overrun_count += 1
                            lag_overrun_events.append({"head": cur_head, "from_block": from_blk, "lag": lag})
                            logger.warning(f"lag_overrun: {lag} blocks behind head ({from_blk} vs {cur_head})")

                        cur_start = from_blk
                        while cur_start <= to_blk:
                            cur_end = min(cur_start + chunk_size - 1, to_blk)
                            chunk_logs = fetch_logs(args.rpc_url, cur_start, cur_end, addresses, req_id=req_id)
                            req_id += 1
                            chunk_logs.sort(key=log_sort_key)
                            for log in chunk_logs:
                                open_corpus.write(json.dumps(log, separators=(",", ":")) + "\n")
                                process_single_log(log, log_i, pipeline, client, clock, interceptor, open_out)
                                log_i += 1
                            blocks_processed += (cur_end - cur_start + 1)
                            last_processed_block = cur_end
                            cur_start = cur_end + 1

                        open_corpus.flush()

                    if max_blocks is not None and (last_processed_block - start_block + 1) >= max_blocks:
                        break

                    elapsed = clock._orig_monotonic() - t_poll_start
                    sleep_time = max(0.0, poll_interval_s - elapsed)
                    rem_duration = duration_s - (clock._orig_monotonic() - start_mono)
                    if rem_duration <= 0:
                        break
                    actual_sleep = min(sleep_time, rem_duration)
                    if actual_sleep > 0:
                        time.sleep(actual_sleep)

                summary_dict, eth_never_set = finalize_oracle_run(pipeline, client)
                open_out.write(json.dumps(summary_dict, sort_keys=True, separators=(",", ":"), default=str) + "\n")

                # Separate follow-only runtime metadata
                follow_meta = {
                    "lag_overrun_count": lag_overrun_count,
                    "lag_overrun_events": lag_overrun_events,
                    "bootstrap_rounds": bootstrap_rounds,
                    "bootstrap_history": bootstrap_history,
                    "final_pinned_block": final_pinned_block,
                    "start_block": start_block,
                    "last_processed_block": last_processed_block,
                    "wall_timings": {
                        "start_utc": created_utc,
                        "end_utc": datetime.now(timezone.utc).isoformat(),
                        "bootstrap_duration_s": round(bootstrap_duration_s, 4),
                        "total_duration_s": round(clock._orig_monotonic() - start_mono, 4),
                    },
                    "poll_stats": {
                        "polls_count": polls_count,
                        "polls_with_new_blocks": polls_with_new_blocks,
                        "blocks_processed": blocks_processed,
                        "logs_processed": log_i,
                    },
                    "head_samples": head_samples,
                    "eth_price_usd": pipeline.config.eth_price_usd,
                    "eth_price_never_set": eth_never_set,
                    "last_market_refs": dict(pipeline.last_market_refs),
                }
                meta_out_path = Path(f"{args.out}.follow_meta.json")
                meta_out_path.parent.mkdir(parents=True, exist_ok=True)
                meta_out_path.write_text(json.dumps(follow_meta, indent=2, default=str), encoding="utf-8")
                if str(args.out).endswith(".gz"):
                    alias_meta = Path(str(args.out)[:-3] + ".follow_meta.json")
                    if alias_meta != meta_out_path:
                        alias_meta.write_text(json.dumps(follow_meta, indent=2, default=str), encoding="utf-8")
            else:
                # Batch replay mode
                is_gz_in = str(args.corpus).endswith(".gz")
                open_in = gzip.open(args.corpus, "rt", encoding="utf-8") if is_gz_in else open(args.corpus, "r", encoding="utf-8")

                if is_rpc_mode:
                    first_block = _peek_corpus_first_block(args.corpus)
                    if first_block and first_block > 0:
                        in_sync_request = True
                        try:
                            run_eager_bootstrap(
                                pipeline,
                                client,
                                clock,
                                first_block,
                                concurrency=getattr(args, "bootstrap_concurrency", 16),
                            )
                        finally:
                            in_sync_request = False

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

                        process_single_log(raw_obj, log_i, pipeline, client, clock, interceptor, open_out)
                        log_i += 1

                summary_dict, _ = finalize_oracle_run(pipeline, client)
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
            if open_corpus is not None:
                try:
                    open_corpus.close()
                except Exception:
                    pass
            if gz_corpus is not None:
                try:
                    gz_corpus.close()
                except Exception:
                    pass
            if f_corpus_bin is not None:
                try:
                    f_corpus_bin.close()
                except Exception:
                    pass
            if tape_writer is not None:
                try:
                    tape_writer.close()
                except Exception:
                    pass
            if getattr(pipeline, "_orig_request_window_async", None) is not None:
                pipeline._request_window_async = pipeline._orig_request_window_async
            if getattr(pipeline, "_orig_get_block_timestamp", None) is not None:
                pipeline._get_block_timestamp = pipeline._orig_get_block_timestamp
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
