#!/usr/bin/env python3
"""
tools/live/engine.py -- In-process live executor integrated with the shadow detection pipeline.
r20/engine-v0: Single-process execution, in-memory mailbox, local balance cache, local nonce management.
"""
from __future__ import annotations

import argparse
import asyncio
import copy
import dataclasses
import json
import logging
import math
import os
from pathlib import Path
import queue
import re
import signal
import sys
import threading
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tools.live.fast_read as fast_read
from tools.live import live_submit_adapter as adapter
from tools.live import live_submitter as ls
from tools.live.build_pins import BuildPins, load_build_pins
from tools.live.executor_signer import ExecutorSigner, KeyFileError
from tools.live.governor import Governor, add_governor_cli_arguments, build_governor_from_cli_args
from tools.live.limits import DEFAULT_LIMITS_PATH, LimitsError, load_live_limits, read_stage_cap
from tools.live.live_plan import (
    USDG_ADDR,
    WETH_ADDR,
    build_live_plan,
    load_algebra_pools,
)
from tools.live.live_runner import (
    CHAIN_ID,
    FAST_PATH_MODES,
    MAX_CLOCK_AHEAD_S,
    MAX_CLOCK_BEHIND_S,
    MIN_BLOCK_MARGIN,
    MIN_DEADLINE_MARGIN_S,
    OK_PROFIT,
    OWNER_SELECTOR,
    PAUSED_SELECTOR,
    RPC_ERROR,
    SIM_CLASSES,
    STAGES,
    ConfigError,
    GovOrder,
    SimOutcome,
    StartupCheckFailed,
    check_first_run_marker,
    classify_sim_error,
    kill_file_present,
    load_pool_whitelist,
    settle_order_receipt,
    token_usd_table,
    write_first_run_marker,
)
from tools.live.live_submitter import (
    LiveSubmitter,
    Reader,
    SendRefused,
    SubmitResult,
    SubmitterConfig,
    SubmitterHalted,
    _hex_int,
    _keccak_hex,
)
from tools.live.receipt_ledger import (
    LedgerCorrupt,
    LedgerError,
    ReceiptLedger,
)
from tools.live.tax_gate import check_base_token_tax
from tools.shadow.pipeline import SignalPipeline
from tools.shadow.runner import (
    SessionHooks,
    build_parser as build_shadow_parser,
    run_session,
    validate_prescreen_args,
)
from tools.shadow.shadow_order import ShadowOrder

logger = logging.getLogger("tools.live.engine")

DEFAULT_ENGINE_MAX_ORDER_AGE_MS = 400.0
DEFAULT_ENGINE_GAS_LIMIT = 910000
DEFAULT_CONDITIONAL_TTL_S = 2
DEFAULT_MAX_RPC_CALLS = 10000


# ---------------------------------------------------------------------------
# Mailbox & Caches
# ---------------------------------------------------------------------------
class OneSlotMailbox:
    """1-slot mailbox on the event loop. New order overwrites old order.
    The overwritten order is counted as superseded.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._slot: Optional[Tuple[ShadowOrder, Dict[str, Any]]] = None
        self.superseded_count: int = 0

    def put(self, order: ShadowOrder, timing: Dict[str, Any]) -> None:
        with self._lock:
            if self._slot is not None:
                self.superseded_count += 1
            self._slot = (order, timing)
            self._cond.notify()

    def get(self, timeout: Optional[float] = None) -> Optional[Tuple[ShadowOrder, Dict[str, Any]]]:
        with self._lock:
            if self._slot is None:
                if timeout is not None:
                    self._cond.wait(timeout)
                else:
                    self._cond.wait()
            item = self._slot
            self._slot = None
            return item


class BalanceCache:
    """EOA balance cache: refreshed on each receipt and background-polled every 10s.
    If age > 30s, balance is considered stale/unknown.
    """

    def __init__(
        self,
        reader: Reader,
        address: str,
        refresh_interval_s: float = 10.0,
        stale_ttl_s: float = 30.0,
        clock: Any = None,
    ) -> None:
        self.reader = reader
        self.address = address
        self.refresh_interval_s = refresh_interval_s
        self.stale_ttl_s = stale_ttl_s
        self.clock = clock or ls.RealClock()
        self._lock = threading.Lock()
        self._balance: Optional[int] = None
        self._last_refresh_mono: float = -1.0
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def get_balance(self) -> Optional[int]:
        with self._lock:
            if self.is_stale_locked():
                return None
            return self._balance

    def is_stale(self) -> bool:
        with self._lock:
            return self.is_stale_locked()

    def is_stale_locked(self) -> bool:
        if self._last_refresh_mono < 0:
            return True
        return (self.clock.monotonic() - self._last_refresh_mono) > self.stale_ttl_s

    def refresh(self) -> Optional[int]:
        try:
            res = self.reader.call("eth_getBalance", [self.address, "latest"])
            bal = _hex_int(res)
            with self._lock:
                self._balance = bal
                self._last_refresh_mono = self.clock.monotonic()
            return bal
        except Exception as exc:
            logger.warning("BalanceCache refresh failed: %s", exc)
            return None

    def start(self) -> None:
        self.refresh()
        self._thread = threading.Thread(target=self._run, daemon=True, name="BalanceCache")
        self._thread.start()

    def _run(self) -> None:
        while not self._stop_event.wait(self.refresh_interval_s):
            self.refresh()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)


class NonceManager:
    """Locally maintained nonce. Checked against latest at startup and after each receipt."""

    def __init__(self, reader: Reader, address: str) -> None:
        self.reader = reader
        self.address = address
        self._lock = threading.Lock()
        self._nonce: int = 0
        self.halted: bool = False
        self.halt_reason: Optional[str] = None
        self.events: List[Dict[str, Any]] = []

    def bootstrap(self) -> int:
        pending = _hex_int(self.reader.call("eth_getTransactionCount", [self.address, "pending"]))
        latest = _hex_int(self.reader.call("eth_getTransactionCount", [self.address, "latest"]))
        if pending != latest:
            raise StartupCheckFailed(f"nonce mismatch at startup: pending={pending} latest={latest}")
        with self._lock:
            self._nonce = pending
        return pending

    def current_nonce(self) -> int:
        with self._lock:
            if self.halted:
                raise SubmitterHalted(f"NonceManager halted: {self.halt_reason}")
            return self._nonce

    def increment(self) -> int:
        with self._lock:
            self._nonce += 1
            return self._nonce

    def check_on_receipt(self, chain_latest: int) -> bool:
        with self._lock:
            if chain_latest != self._nonce:
                self.halted = True
                self.halt_reason = f"nonce mismatch: local={self._nonce} chain_latest={chain_latest}"
                self.events.append({
                    "event": "nonce_mismatch_halt",
                    "local_nonce": self._nonce,
                    "chain_latest_nonce": chain_latest,
                })
                return False
            return True


class GasPriceCache:
    """Gas price cache: polled every 2s via fast_read / reader."""

    def __init__(self, reader: Reader, refresh_interval_s: float = 2.0, clock: Any = None) -> None:
        self.reader = reader
        self.refresh_interval_s = refresh_interval_s
        self.clock = clock or ls.RealClock()
        self._lock = threading.Lock()
        self._gas_price_wei: int = 100_000_000  # 0.1 gwei default fallback
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def get(self) -> int:
        with self._lock:
            return self._gas_price_wei

    def refresh(self) -> Optional[int]:
        try:
            res = self.reader.call("eth_gasPrice", [])
            gp = _hex_int(res)
            with self._lock:
                self._gas_price_wei = gp
            return gp
        except Exception as exc:
            logger.warning("GasPriceCache refresh failed: %s", exc)
            return None

    def start(self) -> None:
        self.refresh()
        self._thread = threading.Thread(target=self._run, daemon=True, name="GasPriceCache")
        self._thread.start()

    def _run(self) -> None:
        while not self._stop_event.wait(self.refresh_interval_s):
            self.refresh()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)


class AsyncOrderWriter:
    """Async background writer for engine_orders.jsonl (no fsync on hot path)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._queue: queue.Queue = queue.Queue()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._thread = threading.Thread(target=self._run, daemon=True, name="AsyncOrderWriter")
        self._thread.start()

    def write(self, record: Dict[str, Any]) -> None:
        self._queue.put(record)

    def _run(self) -> None:
        with open(self.path, "a", encoding="utf-8") as f:
            while not self._stop_event.is_set() or not self._queue.empty():
                try:
                    record = self._queue.get(timeout=0.1)
                    f.write(json.dumps(record, sort_keys=True, default=str) + "\n")
                    f.flush()
                    self._queue.task_done()
                except queue.Empty:
                    continue

    def close(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)


def calc_latency_stats(samples: List[float]) -> Dict[str, Any]:
    if not samples:
        return {"n": 0, "p50": 0.0, "p90": 0.0, "p99": 0.0, "max": 0.0}
    s = sorted(samples)
    n = len(s)
    return {
        "n": n,
        "p50": round(s[int(n * 0.50)], 3),
        "p90": round(s[min(n - 1, int(n * 0.90))], 3),
        "p99": round(s[min(n - 1, int(n * 0.99))], 3),
        "max": round(s[-1], 3),
    }


# ---------------------------------------------------------------------------
# Engine Executor Core
# ---------------------------------------------------------------------------
class Engine:
    def __init__(
        self,
        args: argparse.Namespace,
        *,
        read_transport: Any = None,
        send_transport: Any = None,
        clock: Any = None,
        fast_transport: Any = None,
    ) -> None:
        self.args = args
        self.mode = args.mode
        self.stage = args.stage
        self.clock = clock or ls.RealClock()
        self.started_mono = self.clock.monotonic()

        self.mailbox = OneSlotMailbox()
        self.stop_requested = threading.Event()
        self.in_flight_active = threading.Event()
        self.current_in_flight: Optional[Dict[str, Any]] = None

        self.max_order_age_ms = getattr(args, "engine_max_order_age_ms", DEFAULT_ENGINE_MAX_ORDER_AGE_MS)
        self.engine_gas_limit = getattr(args, "engine_gas_limit", DEFAULT_ENGINE_GAS_LIMIT)
        self.conditional_ttl_s = getattr(args, "conditional_ttl_s", DEFAULT_CONDITIONAL_TTL_S) or DEFAULT_CONDITIONAL_TTL_S
        if not (1 <= self.conditional_ttl_s <= 10):
            raise ConfigError(f"--conditional-ttl-s must be between 1 and 10, got {self.conditional_ttl_s}")

        self.out_dir = Path(args.out).parent
        self.state_dir = Path(args.state_dir) if args.state_dir else (self.out_dir / "state")
        self.state_root = self.state_dir
        self.kill_file = getattr(args, "kill_file", ls.DEFAULT_KILL_FILE)

        self.orders_writer = AsyncOrderWriter(self.out_dir / "engine_orders.jsonl")

        # Counters & Metrics
        self.orders_seen = 0
        self.orders_processed = 0
        self.dropped_stale = 0
        self.skipped_in_flight = 0
        self.skipped_kill_file = 0
        self.skipped_balance_stale = 0
        self.skipped_dead_at_latest = 0
        self.skipped_gate_head_unavailable = 0
        self.would_send = 0
        self.sent = 0
        self.conditional_rejected = 0
        self.conditional_rejection_reasons: Dict[str, int] = {}
        self.rej_plan: Dict[str, int] = {}
        self.rej_governor: Dict[str, int] = {}
        self.settled: Dict[str, int] = {}
        self.unresolved: List[Dict[str, Any]] = []

        # Latency samples (ms)
        self.lat_order_built_to_send_ms: List[float] = []
        self.lat_log_arrival_to_send_ms: List[float] = []
        self.lat_dequeue_to_plan_ms: List[float] = []
        self.lat_plan_to_gov_ms: List[float] = []
        self.lat_gov_to_gate_ms: List[float] = []
        self.lat_gate_to_sign_ms: List[float] = []
        self.lat_sign_to_send_ms: List[float] = []
        self.lat_fsync_gov_ms: List[float] = []
        self.lat_fsync_ledger_ms: List[float] = []

        self._max_head_seen: int = 0
        self.pipeline: Optional[SignalPipeline] = None
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self._executor_thread: Optional[threading.Thread] = None

        # Build limits and Governor
        try:
            self.limits = load_live_limits(
                args.limits_file,
                state_dir=self.state_dir / "governor",
                allow_unapproved=(self.mode != "live"),
                live_trading_env_flag=bool(os.environ.get("LIVE_TRADING") == "1"),
                live_trading_config_flag=getattr(args, "governor_live_trading_config_flag", False),
                stage=getattr(args, "stage", None),
                eth_usd=getattr(args, "eth_usd", None) or getattr(args, "eth_price_usd", None),
            )
        except (LimitsError, ValueError) as exc:
            raise ConfigError(f"limits: {exc}") from None
        if self.mode == "live" and not self.limits.approved:
            raise ConfigError(f"limits file {args.limits_file} is not APPROVED")

        gov_cfg = dataclasses.replace(
            self.limits.governor,
            kill_switch_file=Path(os.path.expanduser(self.kill_file)),
            kill_switch_fail_closed=True,
        )
        if self.mode != "live" and args.executor_address is None and args.key_file is None:
            gov_cfg = dataclasses.replace(gov_cfg, min_eoa_balance_wei=0)
        self.gov_cfg = gov_cfg

        if self.mode == "live":
            if not os.environ.get("LIVE_TRADING") or not os.environ.get("RH_LIVE_ARMED"):
                raise ConfigError("live mode requires environment variables LIVE_TRADING=1 and RH_LIVE_ARMED=1")
            if not getattr(args, "governor_live_trading_config_flag", False):
                raise ConfigError("live mode requires --governor-live-trading-config-flag")
            if not getattr(args, "i_understand_this_sends_real_transactions", False):
                raise ConfigError("live mode requires --i-understand-this-sends-real-transactions")
            if args.max_orders is None or args.max_orders <= 0:
                raise ConfigError("--max-orders must be > 0 in live mode")
            if gov_cfg.max_orders_total is not None and args.max_orders > gov_cfg.max_orders_total:
                raise ConfigError(f"--max-orders {args.max_orders} exceeds stage max_orders_total {gov_cfg.max_orders_total}")

        # Setup transports
        self.fast_limiter: Optional[fast_read.RateLimitedTransport] = None
        read_rpc_url = getattr(args, "read_rpc_url", ls.READ_RPC_URL)
        if args.fast_read_secrets_file is not None or getattr(args, "fast_read_endpoint_env", None) is not None:
            url = fast_read.load_fast_url(args.fast_read_secrets_file, getattr(args, "fast_read_endpoint_env", None), os.environ)
            secret, host, _ = fast_read.validate_fast_endpoint(url, getattr(args, "fast_read_host", None))
            inner = fast_transport if fast_transport is not None else fast_read.FastHttpTransport(url, getattr(args, "fast_read_host", None))
            self.fast_limiter = fast_read.RateLimitedTransport(
                inner, getattr(args, "fast_read_max_rps", fast_read.DEFAULT_MAX_RPS), self.clock, burst=fast_read.FAST_PATH_BURST
            )
            base_reader_transport = self.fast_limiter
        elif read_transport is not None:
            base_reader_transport = read_transport
        else:
            base_reader_transport = ls.HttpTransport(read_rpc_url, ls.LIVE_ALLOWED_READ_HOSTS)

        self.reader = Reader(base_reader_transport)

        # Plan config & tax cache
        self.tax_cache_path = Path(args.tax_cache) if getattr(args, "tax_cache", None) else Path(args.tax_cache_file)
        self._tax_cache: Optional[Dict[str, Any]] = None
        self._tax_sig: Optional[Tuple[int, int]] = None
        self.tax_cache = self._load_tax_cache()

        self.plan_cfg = dataclasses.replace(
            self.limits.plan,
            algebra_pools=load_algebra_pools(),
            gas_limit_est=self.engine_gas_limit,
        )

        # Signer & Address setup
        self.pool_whitelist = load_pool_whitelist(args.pool_whitelist) if getattr(args, "pool_whitelist", None) else None
        self.signer: Optional[ExecutorSigner] = None
        self._setup_signer(args)

        # Governor instance
        gov_init_cfg = dataclasses.replace(self.gov_cfg, reservation_ttl_seconds=0.0) if self.mode == "live" else self.gov_cfg
        self.governor = Governor(gov_init_cfg)
        gov_stopped_reasons = []
        if self.governor.state.consecutive_failures >= self.governor.config.max_consecutive_failures:
            gov_stopped_reasons.append(f"consecutive_failures {self.governor.state.consecutive_failures} >= {self.governor.config.max_consecutive_failures}")
        if self.governor.state.cumulative_loss_from_baseline_usd >= self.governor.config.total_stop_loss_usd:
            gov_stopped_reasons.append(f"total_stop_loss {self.governor.state.cumulative_loss_from_baseline_usd} >= {self.governor.config.total_stop_loss_usd}")
        if self.governor.state.daily_loss_usd >= self.governor.config.max_loss_usd_per_day:
            gov_stopped_reasons.append(f"daily_loss {self.governor.state.daily_loss_usd} >= {self.governor.config.max_loss_usd_per_day}")
        if self.governor.config.max_orders_total is not None and self.governor.state.orders_total >= self.governor.config.max_orders_total:
            gov_stopped_reasons.append(f"orders_total {self.governor.state.orders_total} >= {self.governor.config.max_orders_total}")
        if gov_stopped_reasons:
            raise ConfigError(f"Governor already stopped at startup: {'; '.join(gov_stopped_reasons)}")

        # Ledger & Submitter
        self.ledger: Optional[ReceiptLedger] = None
        self.submitter: Optional[LiveSubmitter] = None
        self._setup_submitter_and_ledger(args, send_transport)

        # Caches
        self.balance_cache = BalanceCache(self.reader, self.eoa_address, clock=self.clock)
        self.nonce_mgr = NonceManager(self.reader, self.eoa_address)
        self.gas_price_cache = GasPriceCache(self.reader, clock=self.clock)

    def plan_cfg_quote_tokens(self) -> List[str]:
        return [WETH_ADDR.lower(), USDG_ADDR.lower()]

    def _tax_cache_tokens(self) -> set:
        from datetime import datetime, timezone
        from tools.live.tax_gate import zero_tax_tokens

        cache = self._load_tax_cache(force=True)
        return zero_tax_tokens(
            cache,
            now_utc=datetime.fromtimestamp(self.clock.utc_epoch(), tz=timezone.utc),
            ttl_seconds=self.plan_cfg.tax_ttl_seconds,
            tolerance_bps=self.plan_cfg.tax_tolerance_bps,
        )

    def _setup_signer(self, args: argparse.Namespace) -> None:
        executor = args.executor_address or self._placeholder_address()
        tokens = set(self.plan_cfg_quote_tokens()) | self._tax_cache_tokens()
        pools = self.pool_whitelist or []
        if args.key_file is not None:
            self.signer = ExecutorSigner.from_key_file(
                str(args.key_file),
                executor_address=executor,
                allowed_tokens=sorted(tokens),
                allowed_pools=pools,
                max_amount_in_by_token=dict(self.limits.plan.max_amount_in_by_asset),
                clock=lambda: self.clock.utc_epoch(),
            )
            self.eoa_address = self.signer.address
        elif getattr(args, "owner_address", None) is not None:
            self.eoa_address = args.owner_address
            if self.mode == "refuse":
                self.signer = ExecutorSigner.from_address(
                    self.eoa_address,
                    executor_address=executor,
                    allowed_tokens=sorted(tokens),
                    allowed_pools=pools,
                    max_amount_in_by_token=dict(self.limits.plan.max_amount_in_by_asset),
                    clock=lambda: self.clock.utc_epoch(),
                )
        else:
            self.eoa_address = "0x" + "11" * 20
            if self.mode == "refuse":
                self.signer = ExecutorSigner.from_address(
                    self.eoa_address,
                    executor_address=executor,
                    allowed_tokens=sorted(tokens),
                    allowed_pools=pools,
                    max_amount_in_by_token=dict(self.limits.plan.max_amount_in_by_asset),
                    clock=lambda: self.clock.utc_epoch(),
                )

    def _setup_submitter_and_ledger(self, args: argparse.Namespace, send_transport: Any) -> None:
        if self.mode == "live":
            executor = args.executor_address
            assert executor is not None and self.signer is not None
            sub_cfg = SubmitterConfig(
                mode="live",
                state_file=str(self.state_dir / "submitter_state.json"),
                out_dir=str(self.out_dir),
                kill_file=str(self.kill_file),
                i_understand_this_sends_real_transactions=True,
                sequencer_url=getattr(args, "sequencer_url", ls.SEQUENCER_URL),
                read_rpc_url=getattr(args, "read_rpc_url", ls.READ_RPC_URL),
            )
            self.submitter = LiveSubmitter(
                sub_cfg,
                self.signer,
                governor=self.governor,
                send_transport=send_transport,
                read_transport=self.reader.transport,
                clock=self.clock if isinstance(self.clock, ls.RealClock) else None,
                nonce_source="local",
                head_source=self.current_head,
            )
            self.ledger = ReceiptLedger(
                self.state_dir / "ledger",
                self.governor,
                executor_address=executor,
                clock=self.clock.utc_epoch,
            )
        elif self.mode == "refuse" and self.signer is not None:
            sub_cfg = SubmitterConfig(
                mode="refuse",
                state_file=str(self.state_dir / "submitter_state.json"),
                out_dir=str(self.out_dir),
                kill_file=str(self.kill_file),
                read_rpc_url=getattr(args, "read_rpc_url", ls.READ_RPC_URL),
            )
            self.submitter = LiveSubmitter(
                sub_cfg,
                self.signer,
                governor=self.governor,
                send_transport=send_transport,
                read_transport=self.reader.transport,
                clock=self.clock,
                nonce_source="local",
                head_source=self.current_head,
            )

    def close(self) -> None:
        self.stop_requested.set()
        if self.submitter is not None:
            self.submitter.close()
        self.orders_writer.close()
        if self.fast_limiter is not None:
            self.fast_limiter.close()

    @staticmethod
    def _placeholder_address() -> str:
        import eth_utils

        from tools.exec_verify_candidates import TARGET_OVERRIDE_ADDR

        return eth_utils.to_checksum_address(TARGET_OVERRIDE_ADDR)

    def _load_tax_cache(self, force: bool = False) -> Dict[str, Any]:
        import tools.rh_tax_probe_cache as tc

        p = self.tax_cache_path
        try:
            st = os.stat(p)
            sig: Optional[Tuple[int, int]] = (st.st_mtime_ns, st.st_size)
        except OSError:
            sig = None
        if force or self._tax_cache is None or sig != self._tax_sig:
            self._tax_cache = tc.load_cache(p)
            self._tax_sig = sig
        return self._tax_cache

    def current_head(self) -> int:
        h = 0
        if self.pipeline is not None:
            feed_h = self.pipeline.current_feed_head()
            if feed_h is not None:
                h = feed_h
        if h == 0 and self.reader is not None:
            try:
                raw = self.reader.call("eth_blockNumber", [])
                h = _hex_int(raw)
            except Exception:
                pass
        self._max_head_seen = max(self._max_head_seen, h)
        return self._max_head_seen

    def startup_checks(self) -> None:
        """Run all startup self-checks before entering shadow session."""
        if kill_file_present(self.kill_file):
            raise StartupCheckFailed(f"kill file {self.kill_file} present")

        # Chain ID check
        try:
            cid = _hex_int(self.reader.call("eth_chainId", []))
            if cid != CHAIN_ID:
                raise StartupCheckFailed(f"eth_chainId={cid}, expected {CHAIN_ID}")
        except Exception as exc:
            raise StartupCheckFailed(f"chain_id read failed: {exc}") from None

        # Clock skew check
        try:
            block = self.reader.call("eth_getBlockByNumber", ["latest", False])
            block_ts = _hex_int(block.get("timestamp"))
            skew = self.clock.utc_epoch() - block_ts
            if not (-MAX_CLOCK_BEHIND_S <= skew <= MAX_CLOCK_AHEAD_S):
                raise StartupCheckFailed(f"clock skew {skew:+.2f}s outside limits")
        except Exception as exc:
            raise StartupCheckFailed(f"clock skew read failed: {exc}") from None

        # On-chain executor checks (if executor address is specified)
        if self.args.executor_address:
            try:
                pins = load_build_pins(getattr(self.args, "build_dir", None))
                code = self.reader.call("eth_getCode", [self.args.executor_address, "latest"])
                code_bytes = bytes.fromhex(code[2:] if code.startswith("0x") else code)
                import hashlib

                code_sha = hashlib.sha256(code_bytes).hexdigest()
                if code_sha != pins.runtime_sha256:
                    raise StartupCheckFailed(f"executor code hash mismatch: got {code_sha}, expected {pins.runtime_sha256}")

                # Owner check
                owner_raw = self.reader.call("eth_call", [{"to": self.args.executor_address, "data": OWNER_SELECTOR}, "latest"])
                owner_addr = "0x" + owner_raw[-40:].lower()
                if owner_addr != self.eoa_address.lower():
                    raise StartupCheckFailed(f"owner mismatch: on-chain={owner_addr}, expected={self.eoa_address.lower()}")

                # Paused check
                paused_raw = self.reader.call("eth_call", [{"to": self.args.executor_address, "data": PAUSED_SELECTOR}, "latest"])
                if _hex_int(paused_raw) != 0:
                    raise StartupCheckFailed("executor contract is paused")
            except Exception as exc:
                if isinstance(exc, StartupCheckFailed):
                    raise
                raise StartupCheckFailed(f"executor checks failed: {exc}") from None

        # State dir & first-run checks
        if self.mode == "live":
            if getattr(self.args, "first_run", False):
                check_first_run_marker(getattr(self.args, "first_run_marker_dir", None), self.eoa_address, self.args.executor_address)
            else:
                if not self.state_dir.is_dir():
                    raise ConfigError(f"state dir {self.state_dir} does not exist (pass --first-run for first run)")

            # Check submitter state & ledger state
            assert self.submitter is not None
            if self.submitter.halted is not None:
                raise StartupCheckFailed(f"submitter halted: {self.submitter.halted}")
            if self.submitter.in_flight is not None:
                raise StartupCheckFailed(f"submitter has unresolved in_flight: {self.submitter.in_flight}")
            assert self.ledger is not None
            unres = self.ledger.in_flight()
            if unres:
                raise StartupCheckFailed(f"ledger has {len(unres)} unresolved in-flight orders")

        # Balance check
        bal = self.balance_cache.refresh()
        if bal is None:
            raise StartupCheckFailed("initial balance read failed")
        floor = self.gov_cfg.min_eoa_balance_wei
        if floor > 0 and bal < floor:
            raise StartupCheckFailed(f"EOA balance {bal} below Governor floor {floor}")

        # Nonce bootstrap
        self.nonce_mgr.bootstrap()

    # -----------------------------------------------------------------------
    # Lifecycle Hooks
    # -----------------------------------------------------------------------
    def on_started(self, pipeline: SignalPipeline, loop: asyncio.AbstractEventLoop) -> None:
        self.pipeline = pipeline
        self.loop = loop

        # Start caches and writer
        self.balance_cache.start()
        self.gas_price_cache.start()
        self.orders_writer.start()

        # Start executor thread
        self._executor_thread = threading.Thread(target=self._executor_loop, daemon=True, name="EngineExecutor")
        self._executor_thread.start()

    def on_order_callback(self, order: ShadowOrder, timing: Dict[str, Any]) -> None:
        """Invoked on the asyncio event loop thread: MUST NOT do I/O or block."""
        self.orders_seen += 1
        self.mailbox.put(order, timing)

    def on_shutdown_begin(self) -> None:
        """Called when shutdown begins (SIGTERM or timeout): stop accepting and wait for in-flight."""
        self.stop_requested.set()
        # Wait up to 30s if there is an in-flight order being awaited
        deadline = self.clock.monotonic() + 30.0
        while self.in_flight_active.is_set() and self.clock.monotonic() < deadline:
            time.sleep(0.05)

        # Stop worker threads
        self.balance_cache.stop()
        self.gas_price_cache.stop()
        if self._executor_thread and self._executor_thread.is_alive():
            self._executor_thread.join(timeout=1.0)
        self.orders_writer.close()

        # Write engine_summary.json
        self.write_summary()

    # -----------------------------------------------------------------------
    # Hot-Path Executor Worker
    # -----------------------------------------------------------------------
    def _executor_loop(self) -> None:
        while not self.stop_requested.is_set():
            item = self.mailbox.get(timeout=0.05)
            if item is None:
                continue
            order, timing = item
            t_dequeued = time.monotonic_ns()
            timing["t_dequeued"] = t_dequeued
            try:
                self._process_order(order, timing)
            except Exception as exc:
                logger.exception("Engine unhandled error processing order: %s", exc)

    def _process_order(self, order: ShadowOrder, timing: Dict[str, Any]) -> None:
        self.orders_processed += 1
        t_dequeued = timing.setdefault("t_dequeued", time.monotonic_ns())
        t_detect = timing.get("t_detect") or t_dequeued
        age_ms = (t_dequeued - t_detect) / 1e6
        if age_ms > self.max_order_age_ms:
            self.dropped_stale += 1
            self.orders_writer.write({
                "order_id": order.order_id if hasattr(order, "order_id") else "",
                "status": "dropped_stale",
                "age_ms": age_ms,
                "timing": timing,
            })
            return

        if self.in_flight_active.is_set() or (self.submitter is not None and self.submitter.in_flight is not None):
            self.skipped_in_flight += 1
            self.orders_writer.write({
                "order_id": getattr(order, "order_id", ""),
                "status": "skipped_in_flight",
                "timing": timing,
            })
            return

        if kill_file_present(self.kill_file):
            self.skipped_kill_file += 1
            self.orders_writer.write({
                "order_id": getattr(order, "order_id", ""),
                "status": "skipped_kill_file",
                "timing": timing,
            })
            return

        if self.nonce_mgr.halted:
            self.orders_writer.write({
                "order_id": getattr(order, "order_id", ""),
                "status": "halted_nonce_mismatch",
                "timing": timing,
            })
            return

        # 2. Build live plan
        l2_head = self.current_head()
        if l2_head <= 0:
            return
        gas_price = self.gas_price_cache.get()
        eth_usd = float(order.eth_price_usd_used or 0.0)
        quote_usd = eth_usd if order.pair_token0.lower() == WETH_ADDR.lower() or order.pair_token1.lower() == WETH_ADDR.lower() else 1.0

        plan_cfg = dataclasses.replace(self.plan_cfg, tax_cache=self._load_tax_cache())
        plan_res = build_live_plan(
            order,
            l2_head_block=l2_head,
            now_unix=int(self.clock.utc_epoch()),
            gas_price_wei=gas_price,
            eth_usd=eth_usd,
            quote_token_usd=quote_usd,
            cfg=plan_cfg,
            gas_limit_est=self.engine_gas_limit,
            tax_now_unix=self.clock.utc_epoch(),
        )
        t_plan_done = time.monotonic_ns()
        timing["t_plan_done"] = t_plan_done
        if not plan_res.ok:
            self.rej_plan[plan_res.reject_code] = self.rej_plan.get(plan_res.reject_code, 0) + 1
            self.orders_writer.write({
                "status": "rejected_plan",
                "reject_code": plan_res.reject_code,
                "timing": timing,
            })
            return

        plan = plan_res.plan
        assert plan is not None

        # 3. Pool whitelist
        if self.pool_whitelist is not None:
            if getattr(order, "pool_cheap", "") not in self.pool_whitelist or getattr(order, "pool_expensive", "") not in self.pool_whitelist:
                return

        # 4. Governor evaluate
        if self.balance_cache.is_stale():
            self.skipped_balance_stale += 1
            self.orders_writer.write({
                "status": "skipped_balance_stale",
                "timing": timing,
            })
            return
        bal = self.balance_cache.get_balance()
        if bal is not None and self.gov_cfg.min_eoa_balance_wei > 0 and bal < self.gov_cfg.min_eoa_balance_wei:
            self.rej_governor["eoa_balance_below_floor"] = self.rej_governor.get("eoa_balance_below_floor", 0) + 1
            return

        order_id = f"{order.run_id}:{order.target_block}:{order.detected_at_utc:.6f}"
        worst_wei = self.engine_gas_limit * gas_price
        worst_usd = worst_wei / 1e18 * float(eth_usd)
        gov_order = GovOrder(
            flashloan_amount_wei=int(plan.amount_in),
            flashloan_asset=plan.token_quote.lower(),
            gas_estimate_units=self.engine_gas_limit,
            gas_price_wei=gas_price,
            gas_cost_usd=worst_usd,
            est_net_profit_usd=float(getattr(order, "est_net_profit_usd", 0.0) or 0.0),
            run_id=str(getattr(order, "run_id", "") or ""),
            target_block=int(plan.max_block_number),
        )
        decision = self.governor.evaluate(gov_order, order_id, eoa_balance_wei=bal)
        t_gov_done = time.monotonic_ns()
        timing["t_gov_done"] = t_gov_done

        if decision.stop:
            self.stop_requested.set()

        gov_ok = decision.allowed if self.mode == "live" else decision.would_allow_if_live
        if not gov_ok:
            for reason in decision.reasons:
                self.rej_governor[reason] = self.rej_governor.get(reason, 0) + 1
            self.orders_writer.write({
                "order_id": order_id,
                "status": "rejected_governor",
                "reasons": decision.reasons,
                "timing": timing,
            })
            return

        # 5. Final Gate (eth_call pinned to max head seen)
        pinned_head = max(l2_head, self._max_head_seen)
        sim_res = self._gate_simulate(plan_res.calldata, pinned_head)
        t_gate_done = time.monotonic_ns()
        timing["t_gate_done"] = t_gate_done

        if sim_res.head_unavailable:
            self.skipped_gate_head_unavailable += 1
            self.orders_writer.write({
                "order_id": order_id,
                "status": "skipped_gate_head_unavailable",
                "timing": timing,
            })
            return

        if sim_res.cls != OK_PROFIT:
            self.skipped_dead_at_latest += 1
            self.orders_writer.write({
                "order_id": order_id,
                "status": "skipped_dead_at_latest",
                "cls": sim_res.cls,
                "reason": sim_res.reason,
                "timing": timing,
            })
            return

        # 6. Sign
        nonce = self.nonce_mgr.current_nonce()
        max_fee = gas_price
        signed = None
        if self.signer is not None:
            signed = self.signer.sign_execute_arb(
                plan_res.calldata,
                nonce=nonce,
                gas_limit=self.engine_gas_limit,
                max_fee_per_gas=max_fee,
                max_priority_fee_per_gas=max_fee,
                current_block=pinned_head,
                now=self.clock.utc_epoch(),
                min_profit_floor=plan_res.min_profit_raw,
            )
        t_signed = time.monotonic_ns()
        timing["t_signed"] = t_signed

        # Refuse mode: STOP HERE, record would_send
        if self.mode == "refuse":
            self.would_send += 1
            self._record_timings(timing)
            self.orders_writer.write({
                "order_id": order_id,
                "status": "would_send",
                "signed_tx_hash": signed.tx_hash if signed else None,
                "nonce": nonce,
                "timing": timing,
            })
            return

        # 7. Live Submit
        if self.mode == "live":
            assert self.submitter is not None and self.ledger is not None and signed is not None
            worst_wei = self.engine_gas_limit * max_fee
            worst_usd = worst_wei / 1e18 * eth_usd

            # Ledger register (retains fsync)
            t_fsync_led0 = time.monotonic_ns()
            self.ledger.register_order(order_id, gas_wei_estimate=worst_wei, worst_loss_usd=worst_usd, target_block=gov_order.target_block)
            timing["t_fsync_ledger_ms"] = (time.monotonic_ns() - t_fsync_led0) / 1e6

            t_send_start = time.monotonic_ns()
            timing["t_send_start"] = t_send_start
            options = {"timestampMax": int(self.clock.utc_epoch()) + int(self.conditional_ttl_s)}

            out = self.submitter.submit(
                plan_res.calldata,
                order_id=order_id,
                nonce=nonce,
                gas_limit=self.engine_gas_limit,
                max_fee_per_gas=max_fee,
                max_priority_fee_per_gas=max_fee,
                order=gov_order,
                options=options,
                current_block=pinned_head,
                min_profit_floor=plan_res.min_profit_raw,
                eoa_balance_wei=bal,
            )
            t_send_ack = time.monotonic_ns()
            timing["t_send_ack"] = t_send_ack
            self._record_timings(timing)

            if out.sent:
                self.sent += 1
                self.nonce_mgr.increment()
                self.in_flight_active.set()
                self.current_in_flight = {"order_id": order_id, "tx_hash": signed.tx_hash, "eth_usd": eth_usd}
                self.orders_writer.write({
                    "order_id": order_id,
                    "status": "sent",
                    "tx_hash": signed.tx_hash,
                    "nonce": nonce,
                    "timing": timing,
                })
                # Launch receipt tracker in thread
                t = threading.Thread(target=self._track_receipt, args=(order_id, signed.tx_hash, eth_usd), daemon=True)
                t.start()
            elif out.note == "conditional_rejected":
                self.conditional_rejected += 1
                reason_code = str(out.note or "conditional_rejected")
                self.conditional_rejection_reasons[reason_code] = self.conditional_rejection_reasons.get(reason_code, 0) + 1
                self.orders_writer.write({
                    "order_id": order_id,
                    "status": "conditional_rejected",
                    "error": out.note,
                    "timing": timing,
                })
            else:
                self.governor.release_reservation(order_id)
                self.ledger.sync_with_governor()
                self.orders_writer.write({
                    "order_id": order_id,
                    "status": out.kind,
                    "error": out.error,
                    "timing": timing,
                })

    def _gate_simulate(self, calldata: str, block_num: int) -> SimOutcome:
        sim_to = self.args.executor_address or self._placeholder_address()
        sim_from = self.eoa_address
        tx = {"from": sim_from, "to": sim_to, "data": calldata, "gas": "0x300000"}

        def do_call(b_tag: str) -> SimOutcome:
            t0 = self.clock.monotonic()
            try:
                self.reader.call("eth_call", [tx, b_tag])
                return SimOutcome(OK_PROFIT, "eth_call ok", call_ms=(self.clock.monotonic() - t0) * 1000.0, block=b_tag)
            except Exception as ex:
                cls, reason = classify_sim_error(ex)
                is_unavail = "header not found" in str(ex).lower() or "unknown block" in str(ex).lower()
                return SimOutcome(cls, reason, call_ms=(self.clock.monotonic() - t0) * 1000.0, block=b_tag, head_unavailable=is_unavail)

        res = do_call(hex(block_num))
        if res.head_unavailable and block_num > 1:
            # Retry once on previous block
            res2 = do_call(hex(block_num - 1))
            return res2
        return res

    def _track_receipt(self, order_id: str, tx_hash: str, eth_usd: float) -> None:
        try:
            deadline = self.clock.monotonic() + 30.0
            found = False
            while self.clock.monotonic() < deadline and not self.stop_requested.is_set():
                try:
                    raw = self.reader.call("eth_getTransactionReceipt", [tx_hash])
                except Exception:
                    raw = None
                if isinstance(raw, dict):
                    assert self.ledger is not None
                    sr = settle_order_receipt(self.ledger, raw, eth_usd)
                    res_key = sr.result or sr.outcome
                    self.settled[res_key] = self.settled.get(res_key, 0) + 1
                    found = True

                    # Refresh balance immediately
                    self.balance_cache.refresh()

                    # Check nonce
                    try:
                        chain_latest = _hex_int(self.reader.call("eth_getTransactionCount", [self.eoa_address, "latest"]))
                        if not self.nonce_mgr.check_on_receipt(chain_latest):
                            logger.error("NONCE MISMATCH AFTER RECEIPT: halting engine executor!")
                    except Exception as exc:
                        logger.error("Failed to read latest nonce after receipt: %s", exc)
                    break
                time.sleep(0.1)

            if not found:
                self.unresolved.append({"order_id": order_id, "tx_hash": tx_hash, "state": "submitted"})
        finally:
            self.in_flight_active.clear()
            self.current_in_flight = None

    def _record_timings(self, timing: Dict[str, Any]) -> None:
        t_order_built = timing.get("t_order_built")
        t_log_arrival = timing.get("t_log_arrival_ns")
        t_dequeued = timing.get("t_dequeued")
        t_plan_done = timing.get("t_plan_done")
        t_gov_done = timing.get("t_gov_done")
        t_gate_done = timing.get("t_gate_done")
        t_signed = timing.get("t_signed")
        t_send_start = timing.get("t_send_start") or t_signed
        t_send_ack = timing.get("t_send_ack") or t_send_start

        if t_order_built and t_send_start:
            self.lat_order_built_to_send_ms.append((t_send_start - t_order_built) / 1e6)
        if t_log_arrival and t_send_start:
            self.lat_log_arrival_to_send_ms.append((t_send_start - t_log_arrival) / 1e6)
        if t_dequeued and t_plan_done:
            self.lat_dequeue_to_plan_ms.append((t_plan_done - t_dequeued) / 1e6)
        if t_plan_done and t_gov_done:
            self.lat_plan_to_gov_ms.append((t_gov_done - t_plan_done) / 1e6)
        if t_gov_done and t_gate_done:
            self.lat_gov_to_gate_ms.append((t_gate_done - t_gov_done) / 1e6)
        if t_gate_done and t_signed:
            self.lat_gate_to_sign_ms.append((t_signed - t_gate_done) / 1e6)
        if t_signed and t_send_ack:
            self.lat_sign_to_send_ms.append((t_send_ack - t_signed) / 1e6)
        if timing.get("t_fsync_ledger_ms") is not None:
            self.lat_fsync_ledger_ms.append(timing["t_fsync_ledger_ms"])

    def summary(self) -> Dict[str, Any]:
        return {
            "mode": self.mode,
            "stage": self.stage,
            "orders_seen": self.orders_seen,
            "orders_processed": self.orders_processed,
            "superseded": self.mailbox.superseded_count,
            "dropped_stale": self.dropped_stale,
            "skipped_in_flight": self.skipped_in_flight,
            "skipped_kill_file": self.skipped_kill_file,
            "skipped_balance_stale": self.skipped_balance_stale,
            "skipped_dead_at_latest": self.skipped_dead_at_latest,
            "skipped_gate_head_unavailable": self.skipped_gate_head_unavailable,
            "would_send": self.would_send,
            "sent": self.sent,
            "conditional_rejected": self.conditional_rejected,
            "conditional_rejection_reasons": self.conditional_rejection_reasons,
            "settled": dict(self.settled),
            "unresolved": list(self.unresolved),
            "rejections": {
                "plan": dict(self.rej_plan),
                "governor": dict(self.rej_governor),
            },
            "latencies": {
                "order_built_to_send_ms": calc_latency_stats(self.lat_order_built_to_send_ms),
                "log_arrival_to_send_ms": calc_latency_stats(self.lat_log_arrival_to_send_ms),
                "dequeue_to_plan_ms": calc_latency_stats(self.lat_dequeue_to_plan_ms),
                "plan_to_gov_ms": calc_latency_stats(self.lat_plan_to_gov_ms),
                "gov_to_gate_ms": calc_latency_stats(self.lat_gov_to_gate_ms),
                "gate_to_sign_ms": calc_latency_stats(self.lat_gate_to_sign_ms),
                "sign_to_send_ms": calc_latency_stats(self.lat_sign_to_send_ms),
                "fsync_ledger_ms": calc_latency_stats(self.lat_fsync_ledger_ms),
            },
            "nonce_manager": {
                "current_nonce": self.nonce_mgr._nonce,
                "halted": self.nonce_mgr.halted,
                "halt_reason": self.nonce_mgr.halt_reason,
                "events": list(self.nonce_mgr.events),
            },
        }

    def write_summary(self) -> None:
        path = self.out_dir / "engine_summary.json"
        try:
            path.write_text(json.dumps(self.summary(), indent=2, sort_keys=True, default=str), encoding="utf-8")
        except Exception as exc:
            logger.error("Failed to write engine_summary.json: %s", exc)


# ---------------------------------------------------------------------------
# CLI Parser & Entrypoint
# ---------------------------------------------------------------------------
def build_engine_parser() -> argparse.ArgumentParser:
    p = build_shadow_parser()

    # Add live/engine arguments
    p.add_argument("--mode", choices=["refuse", "live"], default="refuse", help="Execution mode (refuse | live)")
    p.add_argument("--stage", choices=STAGES, default=None, help="Stage limits (canary | window)")
    p.add_argument("--max-orders", type=int, default=None, help="Hard limit on orders sent (required in live mode)")
    p.add_argument("--state-dir", type=Path, default=None, help="Directory for state persistence")
    p.add_argument("--tax-cache", type=Path, default=None, help="Tax probe cache path")
    p.add_argument("--limits-file", type=Path, default=DEFAULT_LIMITS_PATH, help="Path to limits file")
    p.add_argument("--executor-address", default=None, help="Deployed ArbExecutorV1 contract address")
    p.add_argument("--key-file", type=Path, default=None, help="Private key file")
    p.add_argument("--pool-whitelist", type=Path, default=None, help="Pool whitelist file")
    p.add_argument("--kill-file", default=ls.DEFAULT_KILL_FILE, help="Kill file path")
    p.add_argument("--fast-read-secrets-file", type=Path, default=None, help="Fast read secrets dotenv file")
    p.add_argument("--fast-read-max-rps", type=float, default=fast_read.DEFAULT_MAX_RPS, help="Max RPS for fast reader")
    p.add_argument("--max-rpc-calls", type=int, default=DEFAULT_MAX_RPC_CALLS, help="Max RPC call budget")
    p.add_argument("--conditional-ttl-s", type=int, default=DEFAULT_CONDITIONAL_TTL_S, help="Conditional timestampMax TTL in seconds (1-10)")
    p.add_argument("--engine-max-order-age-ms", type=float, default=DEFAULT_ENGINE_MAX_ORDER_AGE_MS, help="Max order age before discard in ms")
    p.add_argument("--engine-gas-limit", type=int, default=DEFAULT_ENGINE_GAS_LIMIT, help="Fixed gas limit for live execution")
    p.add_argument(ls.CLI_FLAG, action="store_true", dest="i_understand_this_sends_real_transactions", help="Required confirmation flag for live sending")

    return p


def main() -> None:
    p = build_engine_parser()
    args = p.parse_args()
    validate_prescreen_args(p, args)

    engine = Engine(args)
    engine.startup_checks()

    hooks = SessionHooks(
        on_order=engine.on_order_callback,
        on_started=engine.on_started,
        on_shutdown_begin=engine.on_shutdown_begin,
        extra_summary=engine.summary,
    )

    code = run_session(args, hooks)
    if code != 0:
        sys.exit(code)


if __name__ == "__main__":
    main()
