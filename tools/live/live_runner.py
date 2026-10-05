#!/usr/bin/env python3
"""
tools/live/live_runner.py -- R20-LIVE-RUN (A10 / R2 / R3 / R6): the independent micro-live runner process.

It tails (tail -f style, only lines appended AFTER start) one shadow session's ``shadow_orders.jsonl`` and, per
order, runs

    freshness -> head block + gas price -> build_live_plan (limits file + tax cache) -> Governor.evaluate
    -> [mode branch] -> journal

Modes (``--mode``):
    simulate  eth_call (+ eth_estimateGas) the live plan from the owner, PINNED to the shadow quote block N (the
              public RPC head is awaited first, see --max-head-wait-ms); optionally once more on `latest`
              (--also-latest). Classify OK_PROFIT / REVERT_MIN_PROFIT / REVERT_NO_EDGE / REVERT_MAX_BLOCK /
              REVERT_DEADLINE / REVERT_OTHER / RPC_ERROR into simulate.jsonl                          (R2)
    dry_sign  simulate, then sign the OK_PROFIT plans with ExecutorSigner into a 0700 dir; NEVER sent   (R3)
    refuse    simulate, then run the whole LiveSubmitter flow; it is refused at ``_send_raw``          (R6)
    live      simulate, then really broadcast. Needs the four keys of LiveSubmitter, an APPROVED limits file,
              ``--max-orders N`` (hard cap, the runner exits when it is used up) and a deployed executor.

--live-fast-path (default OFF; refuse / live only; explicitly approved by the user on 10/2, see RUNBOOK 2.2): the real send path drops the
diagnostic eth_call / eth_estimateGas on N. The plan is built from max(N, highest head seen), gas_limit is the fixed ceil(gas_limit_est x multiplier),
and ONE final-gate eth_call pinned to the highest head seen (must be OK_PROFIT) decides send / don't send. Governor, keys and every submitter /
signer guard rail are untouched (see LiveRunner._fast_tail).

Guard rails (all enforced here, on top of the ones inside ExecutorSigner / LiveSubmitter / Governor):
  * every RPC goes through ``live_submitter.Reader`` (read-method allow-list) over an HttpTransport whose host is
    allow-listed (the RH public RPC; there is no way to point it at another host) and through ONE
    ``BudgetedTransport`` (``--max-rpc-calls``, default 50) -- eth_call / eth_estimateGas count against it;
  * simulate mode without ``--executor-address`` injects the pinned runtime bytecode (contracts/build via
    BUILD_INFO.json, never a hard-coded hash) at a placeholder address with a state override, owner = the sender;
  * startup self-check: chain id, executor code hash == pinned runtime hash (skipped, with the reason recorded,
    in state-override mode), owner() == signer, paused() == false, EOA balance >= floor, kill file absent, tax
    cache present, pool whitelist, submitter not halted, no unresolved in-flight order;
  * SIGTERM / SIGINT only set a flag: the runner finishes the current step, writes runner_summary.json and exits;
    an order still in flight stays in the ledger as ``submitted`` (unresolved) and is listed in the summary.

This process never imports anything from tools/shadow except through tax_gate (read-only resolver), the
verifier helpers and -- only when --fast-read-secrets-file is used -- tools.shadow.provider.load_provider_config
(the shadow's own never-print URL loader); tools/shadow never imports this file. It holds no key material itself: the key is read by
``ExecutorSigner.from_key_file`` only.
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import logging
import math
import os
import re
import signal
import sys
import threading
import time
from collections import Counter, deque
from datetime import datetime, timezone
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Mapping, Optional, Tuple
from urllib.parse import urlparse

logger = logging.getLogger("live_runner")

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.live import live_submitter as ls  # noqa: E402
from tools.live import fast_read  # noqa: E402
from tools.live.build_pins import BuildPinError, BuildPins, load_build_pins  # noqa: E402
from tools.live import live_submit_adapter as adapter  # noqa: E402
from tools.live.durability import AUX_FILENAMES, DURABILITY_MODES, MODE_DEFERRED_AUX, MODE_STRICT, DurabilityCoordinator  # noqa: E402
from tools.live.executor_signer import ExecutorSigner, KeyFileError  # noqa: E402
from tools.live.governor import ASSET_LABEL_TO_ADDRESS, USDG_ADDR, WETH_ADDR, Governor, kill_file_present, read_live_trading_env_flag  # noqa: E402
from tools.live.limits import DEFAULT_LIMITS_PATH, LimitsError, load_live_limits, read_stage_cap  # noqa: E402
from tools.live.live_plan import HookGate, build_live_plan, load_algebra_pools  # noqa: E402
from tools.live.live_rpc import (  # noqa: E402
    BudgetedTransport,
    ChainReader,
    OWNER_SELECTOR,
    PAUSED_SELECTOR,
)
from tools.live.late_log_hook import LateLogInvalidation, order_id_for  # noqa: E402
from tools.live.receipt_ledger import LedgerCorrupt, LedgerError, ReceiptLedger  # noqa: E402
from tools.live.tax_gate import zero_tax_tokens  # noqa: E402
from tools.live.verify_arbplan_calldata import ARB_EXEC_GAS_HEX, classify_rpc_error  # noqa: E402

CHAIN_ID = 4663
MODES = ("simulate", "dry_sign", "refuse", "live")
STAGES = ("canary", "window")
# R20-LIVE-SPEED: which order of a poll batch is worked on. fifo = every order, in arrival order (the old behaviour);
# newest = only the newest processable order of what arrived since the last poll, the rest is skipped_superseded
# (an order that has waited behind others is stale anyway: 114 of 169 S5 orders were dropped as freshness_stale).
QUEUE_POLICIES = ("fifo", "newest")
DEFAULT_QUEUE_POLICY = "newest"

# simulation classes
OK_PROFIT = "OK_PROFIT"
REVERT_MIN_PROFIT = "REVERT_MIN_PROFIT"
REVERT_NO_EDGE = "REVERT_NO_EDGE"  # INSUFFICIENT_QUOTE_FOR_REPAY: the round trip did not even earn the principal back
REVERT_MAX_BLOCK = "REVERT_MAX_BLOCK"
REVERT_DEADLINE = "REVERT_DEADLINE"
REVERT_OTHER = "REVERT_OTHER"
RPC_ERROR = "RPC_ERROR"
SIM_CLASSES = (OK_PROFIT, REVERT_MIN_PROFIT, REVERT_NO_EDGE, REVERT_MAX_BLOCK, REVERT_DEADLINE, REVERT_OTHER, RPC_ERROR)

# exit codes
EXIT_OK = 0
EXIT_CONFIG = 2
EXIT_STARTUP = 3
EXIT_FAULT = 4

# R20-LIVE-RUN: 1500 ms from detected_at_utc. A stale order cannot cost principal (the contract's minProfit floor
# reverts it); staleness only raises the odds of wasted gas. Tighten once R6 data is in.
DEFAULT_MAX_ORDER_AGE_MS = 1500
DEFAULT_MAX_RPC_CALLS = 50
GAS_PRICE_TTL_S = 2.0
DEFAULT_GAS_LIMIT_MULTIPLIER = 1.3
DEFAULT_MAX_FEE_MULTIPLIER = 2.0
DEFAULT_ETH_USD_DRIFT_MAX = 0.2
# RPC calls one order may need WITHOUT head-wait polls (checked BEFORE the order is started, so the cap is never
# overrun mid-order): head, gas price, eth_call@N, estimateGas@N. dry_sign/refuse/live also run the pre-send gate
# (head re-check + one eth_call on `latest` + the head once more for the window margin: +3); refuse/live add the submitter's head + nonce reads, live also the
# balance read. `--also-latest` adds one more eth_call (see _calls_needed).
# Head-wait polls (eth_blockNumber) are NOT in this number: each poll is only made while the budget still covers
# everything the rest of the order needs, so the polls consume only the surplus.
CALLS_PER_ORDER = {"simulate": 4, "dry_sign": 7, "refuse": 9, "live": 10}
# R20-LIVE-SPEED --live-fast-path (refuse / live only): head (only while it is still below N), gas price (cached 2 s), the ONE final gate
# eth_call, the submitter's head + nonce reads, live also the balance read. No eth_call / estimateGas on N, no extra head reads.
CALLS_PER_ORDER_FAST = {"refuse": 5, "live": 6}
FAST_PATH_MODES = ("refuse", "live")  # the only modes the fast path may ever act in (simulate / dry_sign are never touched)
# R2 diagnosis (R2_REVERT_DIAG_CN.md): the public RPC head trails the shadow signal block N by 2-6 blocks, so a
# simulation on its `latest` does not contain the swap that created the price gap.
DEFAULT_MAX_HEAD_WAIT_MS = 1500
DEFAULT_RUNNER_MAX_SPEND_WEI = 10**15  # 0.001 ETH session spend cap (the submitter's own default is 10x that)
MIN_BLOCK_MARGIN = 15  # pre-send: maxBlockNumber - head must leave at least this many blocks
MIN_DEADLINE_MARGIN_S = 1.5  # pre-send: deadline - now must leave at least this long
MAX_CLOCK_BEHIND_S = 1.0  # startup: a local clock SLOWER than the chain by more than this refuses to start (deadlines expire early)
MAX_CLOCK_AHEAD_S = 5.0  # ... a local clock FASTER than the chain by more than this (deadlines live longer than planned: the wider tolerance)
DEFAULT_HEAD_POLL_MS = 75.0  # one eth_blockNumber every 50-100 ms while waiting
LIVE_RECEIPT_CALL_ALLOWANCE = 20
STABLE_USD = 1.0
# R20-ENGINE (engine only, default OFF; the two guard-rail changes the user approved on 10/2): the EOA balance cache is refreshed in the
# background every BALANCE_REFRESH_S and right after every settled receipt; older than BALANCE_MAX_AGE_S (or never read) = unknown.
BALANCE_REFRESH_S = 10.0
BALANCE_MAX_AGE_S = 30.0
# The cache reads the PUBLIC (free) read RPC, never the paid fast endpoint, through its own transport, and is capped: at most this many reads (background
# + after receipts) in any rolling hour (--balance-refresh-max-per-hour); over the cap nothing is read, the cache simply ages past 30 s -> fail closed.
BALANCE_REFRESH_MAX_PER_HOUR = 720
BALANCE_CAP_WINDOW_S = 3600.0
ORDER_SOURCES = ("file", "external")
# R20-ENGINE head provider plausibility: a provider head is only trusted while it is at most PROVIDER_MAX_LEAD_BLOCKS (+ PROVIDER_MAX_BLOCKS_PER_S per
# second since the anchor) ahead of the newest RPC-CONFIRMED head, and that anchor is at most PROVIDER_ANCHOR_MAX_AGE_S old (older: one head read
# through the RPC re-anchors it). A feed that is off (an offset bug, garbage) can then not poison the highest-head-seen, which only moves up.
# R20-ENGINE nonce check after a receipt (user-approved change 2): a node that is BEHIND (count below the local nonce) or a read that fails gets this long
# (re-read every NONCE_CHECK_POLL_S) to come right; a count ABOVE the local nonce (somebody else sent a tx) halts at once. Still unequal / failing when the
# window is used up: halt.
NONCE_CHECK_WINDOW_S = 3.0
NONCE_CHECK_POLL_S = 0.3
PROVIDER_MAX_LEAD_BLOCKS = 100
PROVIDER_MAX_BLOCKS_PER_S = 10.0
PROVIDER_ANCHOR_MAX_AGE_S = 30.0


class ConfigError(Exception):
    """Bad CLI / configuration (exit 2). Never carries key material."""


class StartupCheckFailed(Exception):
    """A startup self-check failed (exit 3)."""


# ---------------------------------------------------------------------------
# config
# ---------------------------------------------------------------------------
@dataclass
class RunnerConfig:
    mode: str
    orders_path: Optional[Path]  # None only with order_source == "external"
    out_dir: Path
    tax_cache_path: Path
    limits_file: Path = DEFAULT_LIMITS_PATH
    stage: Optional[str] = None
    eth_usd: Optional[float] = None
    executor_address: Optional[str] = None  # None => simulate/dry_sign/refuse use the state-override placeholder
    owner_address: Optional[str] = None  # simulate against a deployed executor without a key
    key_file: Optional[Path] = None
    pool_whitelist_path: Optional[Path] = None
    max_order_age_ms: float = DEFAULT_MAX_ORDER_AGE_MS
    age_field: str = "detected_at_utc"
    max_rpc_calls: int = DEFAULT_MAX_RPC_CALLS
    max_orders: Optional[int] = None
    max_runtime_s: Optional[float] = None
    kill_file: str = ls.DEFAULT_KILL_FILE
    state_dir: Optional[Path] = None  # Governor + ledger + submitter + runner STATE: ABSOLUTE path, required in live
    first_run: bool = False  # live: the state dir may be created ONLY with this flag (a missing file is never re-created)
    conditional_ttl_s: Optional[int] = None  # live only: send via the conditional method with timestampMax = now + ttl
    read_rpc_url: str = ls.READ_RPC_URL
    sequencer_url: str = ls.SEQUENCER_URL
    poll_interval_s: float = 0.02
    gas_limit_multiplier: float = DEFAULT_GAS_LIMIT_MULTIPLIER
    max_fee_multiplier: float = DEFAULT_MAX_FEE_MULTIPLIER
    gas_limit_est: Optional[int] = None
    max_spend_wei: int = DEFAULT_RUNNER_MAX_SPEND_WEI
    max_clock_behind_s: float = MAX_CLOCK_BEHIND_S
    max_clock_ahead_s: float = MAX_CLOCK_AHEAD_S
    first_run_marker_dir: Optional[Path] = None  # live --first-run: where the "first run done" marker lives (default ~/rh/secrets)
    min_block_margin: int = MIN_BLOCK_MARGIN
    min_deadline_margin_s: float = MIN_DEADLINE_MARGIN_S
    receipt_timeout_s: float = 30.0
    max_head_wait_ms: float = DEFAULT_MAX_HEAD_WAIT_MS  # wait for the public RPC head to reach the quote block N
    head_poll_ms: float = DEFAULT_HEAD_POLL_MS
    also_latest: bool = True  # additionally simulate on `latest` ("is the opportunity still alive now?")
    eth_usd_drift_max: float = DEFAULT_ETH_USD_DRIFT_MAX
    governor_live_trading_config_flag: bool = False
    i_understand_this_sends_real_transactions: bool = False
    build_dir: Optional[Path] = None
    # repr=False: an injected env (tests) may hold the fast-endpoint URL, which carries the API key
    env: Optional[Mapping[str, str]] = field(default=None, repr=False)  # None => os.environ (RH_LIVE_ARMED is read at call time)
    queue_policy: str = DEFAULT_QUEUE_POLICY
    # optional low-latency read endpoint (default OFF): the URL carries the API key and is NEVER part of the config --
    # only WHERE it is read from (a dotenv secrets file, shared format with the shadow, or the NAME of an env var)
    fast_read_secrets_file: Optional[Path] = None
    fast_read_endpoint_env: Optional[str] = None
    fast_read_host: Optional[str] = None  # optional exact-host pin for the loaded URL
    fast_read_max_rps: float = fast_read.DEFAULT_MAX_RPS
    # R20-LIVE-SPEED (explicitly approved by the user on 10/2): refuse / live only, default OFF. See LiveRunner._fast_tail.
    live_fast_path: bool = False
    # R20-ENGINE (the in-process engine, tools/live/engine.py). ALL default OFF; with the defaults the runner is byte-for-byte the old one.
    order_source: str = "file"  # "file": tail orders_path (run()); "external": the caller feeds process_order() and calls finish()
    head_provider: Optional[Callable[[], Optional[int]]] = field(default=None, repr=False)  # the shadow feed head (a block number) or None
    balance_cache: bool = False  # user-approved 10/2 (1): EOA balance from a background-refreshed cache, not one RPC per order
    balance_refresh_max_per_hour: int = BALANCE_REFRESH_MAX_PER_HOUR  # engine: hard cap on the cache's reads per rolling hour
    nonce_local: bool = False  # user-approved 10/2 (2): local nonce; verified against eth_getTransactionCount(latest) after every receipt
    on_before_send_raw: Optional[Callable[[str, Any], None]] = field(default=None, repr=False)  # timing probe, see LiveSubmitter
    executor_version: str = "v1"
    v2_guard_replaces_gate: bool = False
    submitter_head_source: str = "rpc"
    gas_price_cache: str = "sync"
    gas_price_refresh_s: float = 1.0
    gas_price_refresh_max_per_hour: int = 3600
    durability_mode: str = MODE_STRICT
    send_keepalive: str = "off"
    send_idle_reconnect_s: float = 20.0
    send_keepalive_interval_s: float = 15.0
    send_keepalive_max_per_hour: int = 300
    send_uncertain_receipt_check_s: float = 0.0
    v2_guard_band: str = "exact"
    v2_guard_adverse_frac: float = 0.5
    v2_guard_favorable_bps: float = 500.0
    v2_guard_band_max_excess_bps: float = 1000.0
    v2_guard_residual_cap: str = "off"
    v2_guard_residual_gas: str = "double"
    min_effective_excess_bps: float = 0.0
    effective_fee_hurdle: str = "off"
    v4_hook_allowlist: Optional[Path] = None
    latency_trace: str = "off"
    head_anchor_refresh: str = "off"
    head_anchor_refresh_s: float = 5.0
    head_anchor_refresh_max_per_hour: int = 1000
    dedupe_reserve_fsync: str = "off"
    await_head_mode: str = "poll"
    receipt_poll_interval_s: float = 0.5
    async_post_settlement: str = "off"
    allow_modeled_hook_dynfee: str = "off"
    v4_hook_models: str = ""
    v4_hook_model_registry: Optional[Any] = None
    gas_price_stale_ok_s: float = 0.0
    spend_cap_settle_actual: str = "off"
    presend_durability: str = "strict"
    node_read_http: Optional[str] = None
    node_read_ws: Optional[str] = None
    node_read_allow_host: Optional[str] = None
    ru_limit_mode: str = "chainstack"
    node_max_lag_blocks: int = 3


def _is_checksummed(addr: str) -> bool:
    import eth_utils  # noqa: local import (keccak-based checksum)

    return bool(eth_utils.is_checksum_address(addr))


def validate_config(cfg: RunnerConfig) -> None:
    """Static validation; raises ConfigError listing every problem found."""
    problems: List[str] = []
    if cfg.spend_cap_settle_actual not in ("off", "on"):
        problems.append(f"--spend-cap-settle-actual must be 'off' or 'on' (got {cfg.spend_cap_settle_actual!r})")
    if cfg.ru_limit_mode not in ("chainstack", "off"):
        problems.append(f"--ru-limit-mode must be 'chainstack' or 'off' (got {cfg.ru_limit_mode!r})")
    if not isinstance(cfg.node_max_lag_blocks, int) or isinstance(cfg.node_max_lag_blocks, bool) or cfg.node_max_lag_blocks < 0:
        problems.append(f"--node-max-lag-blocks must be a non-negative int (got {cfg.node_max_lag_blocks!r})")
    # NODE PROVIDER (all default off): the private Nitro node as the ONE read channel; sends stay on the official sequencer https host.
    if cfg.node_read_http is not None or cfg.node_read_ws is not None or cfg.node_read_allow_host is not None:
        from tools.live.node_provider import NodeConfigError, assert_not_node_send_target, validate_node_read_endpoints
        try:
            norm_http, norm_ws, norm_host = validate_node_read_endpoints(cfg.node_read_http, cfg.node_read_ws, cfg.node_read_allow_host)
        except NodeConfigError as exc:
            problems.append(f"node read endpoints: {exc}")
        else:
            if cfg.fast_read_secrets_file is not None or cfg.fast_read_endpoint_env is not None:
                problems.append("--node-read-http/--node-read-ws cannot be combined with the fast read endpoint options (ONE read channel)")
            try:
                assert_not_node_send_target(cfg.sequencer_url, allow_host=norm_host, node_http_url=norm_http, node_ws_url=norm_ws)
            except NodeConfigError as exc:
                problems.append(f"sequencer send target: {exc}")
    elif cfg.ru_limit_mode == "off":
        problems.append("--ru-limit-mode off requires the node read endpoints (--node-read-http/--node-read-ws): on Chainstack it would bill without a limit")
    if cfg.send_keepalive not in ("off", "on"):
        problems.append(f"--send-keepalive must be 'off' or 'on' (got {cfg.send_keepalive!r})")

    for name, val in [
        ("--send-idle-reconnect-s", cfg.send_idle_reconnect_s),
        ("--send-keepalive-interval-s", cfg.send_keepalive_interval_s),
        ("--send-uncertain-receipt-check-s", cfg.send_uncertain_receipt_check_s),
    ]:
        if isinstance(val, int) and val.bit_length() > 1024:
            problems.append(f"{name} must be a finite number")
        if not isinstance(val, (int, float)) or math.isnan(val) or math.isinf(val):
            problems.append(f"{name} must be a finite number")
    if not isinstance(cfg.send_keepalive_max_per_hour, int) or isinstance(cfg.send_keepalive_max_per_hour, bool):
        problems.append("--send-keepalive-max-per-hour must be an int")
    if cfg.send_idle_reconnect_s <= 0:
        problems.append("--send-idle-reconnect-s must be > 0")
    if cfg.send_keepalive_interval_s <= 0:
        problems.append("--send-keepalive-interval-s must be > 0")
    if cfg.send_keepalive_max_per_hour <= 0:
        problems.append("--send-keepalive-max-per-hour must be > 0")
    if cfg.send_uncertain_receipt_check_s < 0:
        problems.append("--send-uncertain-receipt-check-s must be >= 0")
    if cfg.send_keepalive == "on" and cfg.send_idle_reconnect_s < cfg.send_keepalive_interval_s:
        problems.append("--send-idle-reconnect-s cannot be less than --send-keepalive-interval-s when send_keepalive is 'on'")
    if cfg.v2_guard_band not in ("exact", "profit_band"):
        problems.append(f"--v2-guard-band must be 'exact' or 'profit_band' (got {cfg.v2_guard_band!r})")
    if cfg.v2_guard_band == "profit_band" and not cfg.v2_guard_replaces_gate:
        problems.append("--v2-guard-band profit_band requires --v2-guard-replaces-gate on")
    if not (isinstance(cfg.v2_guard_adverse_frac, (int, float)) and not isinstance(cfg.v2_guard_adverse_frac, bool) and 0 < cfg.v2_guard_adverse_frac <= 0.5):
        problems.append(f"--v2-guard-adverse-frac must satisfy 0 < f <= 0.5 (got {cfg.v2_guard_adverse_frac!r})")
    if not (isinstance(cfg.v2_guard_favorable_bps, (int, float)) and not isinstance(cfg.v2_guard_favorable_bps, bool) and 0 < cfg.v2_guard_favorable_bps <= 2000.0):
        problems.append(f"--v2-guard-favorable-bps must satisfy 0 < v <= 2000 (got {cfg.v2_guard_favorable_bps!r})")
    if not (isinstance(cfg.v2_guard_band_max_excess_bps, (int, float)) and not isinstance(cfg.v2_guard_band_max_excess_bps, bool) and 0 < cfg.v2_guard_band_max_excess_bps <= 2000.0):
        problems.append(f"--v2-guard-band-max-excess-bps must satisfy 0 < v <= 2000 (got {cfg.v2_guard_band_max_excess_bps!r})")
    if cfg.v2_guard_residual_cap not in ("off", "on"):
        problems.append(f"--v2-guard-residual-cap must be 'off' or 'on' (got {cfg.v2_guard_residual_cap!r})")
    if cfg.v2_guard_residual_cap == "on" and cfg.v2_guard_band != "profit_band":
        problems.append("--v2-guard-residual-cap on requires --v2-guard-band profit_band")
    if cfg.v2_guard_residual_gas not in ("double", "once"):
        problems.append(f"--v2-guard-residual-gas must be 'double' or 'once' (got {cfg.v2_guard_residual_gas!r})")
    if cfg.effective_fee_hurdle not in ("off", "on"):
        problems.append(f"--effective-fee-hurdle must be 'off' or 'on' (got {cfg.effective_fee_hurdle!r})")
    if not (isinstance(cfg.min_effective_excess_bps, (int, float)) and not isinstance(cfg.min_effective_excess_bps, bool) and cfg.min_effective_excess_bps >= 0.0):
        problems.append(f"--min-effective-excess-bps must be >= 0.0 (got {cfg.min_effective_excess_bps!r})")
    if cfg.head_anchor_refresh not in ("off", "background"):
        problems.append(f"--head-anchor-refresh must be 'off' or 'background' (got {cfg.head_anchor_refresh!r})")
    if not (isinstance(cfg.head_anchor_refresh_s, (int, float)) and not isinstance(cfg.head_anchor_refresh_s, bool) and 1.0 <= cfg.head_anchor_refresh_s <= 10.0):
        problems.append("--head-anchor-refresh-s must be between 1.0 and 10.0")
    if cfg.dedupe_reserve_fsync not in ("off", "on"):
        problems.append(f"--dedupe-reserve-fsync must be 'off' or 'on' (got {cfg.dedupe_reserve_fsync!r})")
    if cfg.await_head_mode not in ("poll", "event"):
        problems.append(f"--await-head-mode must be 'poll' or 'event' (got {cfg.await_head_mode!r})")
    if not (isinstance(cfg.receipt_poll_interval_s, (int, float)) and not isinstance(cfg.receipt_poll_interval_s, bool) and 0.1 <= cfg.receipt_poll_interval_s <= 1.0):
        problems.append("--receipt-poll-interval-s must be between 0.1 and 1.0")
    if cfg.async_post_settlement not in ("off", "on"):
        problems.append(f"--async-post-settlement must be 'off' or 'on' (got {cfg.async_post_settlement!r})")
    if cfg.presend_durability not in ("strict", "journal"):
        problems.append(f"--presend-durability must be 'strict' or 'journal' (got {cfg.presend_durability!r})")
    if cfg.v2_guard_replaces_gate:
        if cfg.executor_version != "v2":
            problems.append("--v2-guard-replaces-gate requires --executor-version v2")
        if not cfg.live_fast_path:
            problems.append("--v2-guard-replaces-gate requires live_fast_path")
    if cfg.submitter_head_source not in ("rpc", "provider"):
        problems.append(f"--submitter-head-source must be 'rpc' or 'provider' (got {cfg.submitter_head_source!r})")
    elif cfg.submitter_head_source == "provider" and cfg.head_provider is None:
        problems.append("--submitter-head-source 'provider' requires head_provider")
    if cfg.gas_price_cache not in ("sync", "background"):
        problems.append(f"--gas-price-cache must be 'sync' or 'background' (got {cfg.gas_price_cache!r})")
    if not (isinstance(cfg.gas_price_refresh_s, (int, float)) and not isinstance(cfg.gas_price_refresh_s, bool) and cfg.gas_price_refresh_s > 0):
        problems.append("--gas-price-refresh-s must be positive")
    if type(cfg.gas_price_refresh_max_per_hour) is not int or cfg.gas_price_refresh_max_per_hour < 1:
        problems.append("--gas-price-refresh-max-per-hour must be an int >= 1")
    if isinstance(cfg.gas_price_stale_ok_s, bool) or not isinstance(cfg.gas_price_stale_ok_s, (int, float)) or math.isnan(cfg.gas_price_stale_ok_s) or math.isinf(cfg.gas_price_stale_ok_s):
        problems.append("--gas-price-stale-ok-s must be a finite number")
    elif cfg.gas_price_stale_ok_s != 0 and not (3.0 <= cfg.gas_price_stale_ok_s <= 15.0):
        problems.append("--gas-price-stale-ok-s must be 0 (disabled) or between 3 and 15 seconds")
    elif cfg.gas_price_stale_ok_s > 0 and cfg.max_fee_multiplier < 1.5:
        problems.append("--gas-price-stale-ok-s requires --max-fee-multiplier >= 1.5")
    if cfg.durability_mode not in DURABILITY_MODES:
        problems.append(f"--durability-mode must be one of {DURABILITY_MODES}")
    if cfg.latency_trace not in ("off", "on"):
        problems.append(f"--latency-trace must be 'off' or 'on' (got {cfg.latency_trace!r})")
    if cfg.executor_version not in ("v1", "v2"):
        problems.append("--executor-version must be 'v1' or 'v2'")
    if cfg.order_source not in ORDER_SOURCES:
        problems.append(f"order_source must be one of {ORDER_SOURCES}")
    if cfg.order_source == "file" and cfg.orders_path is None:
        problems.append("order_source \"file\" needs orders_path")
    if type(cfg.balance_cache) is not bool or type(cfg.nonce_local) is not bool:
        problems.append("balance_cache / nonce_local must be bool")
    elif (cfg.balance_cache or cfg.nonce_local) and cfg.mode not in ("refuse", "live"):
        problems.append("balance_cache / nonce_local act only in --mode refuse / live")
    if type(cfg.balance_refresh_max_per_hour) is not int or cfg.balance_refresh_max_per_hour < 1:
        problems.append("--balance-refresh-max-per-hour must be an int >= 1")
    if cfg.head_provider is not None and not callable(cfg.head_provider):
        problems.append("head_provider must be callable")
    if cfg.mode not in MODES:
        problems.append(f"--mode must be one of {MODES}")
    if cfg.stage is not None and cfg.stage not in STAGES:
        problems.append(f"--stage must be one of {STAGES}")
    if type(cfg.max_rpc_calls) is not int or cfg.max_rpc_calls <= 0:
        problems.append("--max-rpc-calls must be a positive integer")
    if not (cfg.max_order_age_ms > 0):
        problems.append("--max-order-age-ms must be > 0")
    if cfg.conditional_ttl_s is not None and (type(cfg.conditional_ttl_s) is not int or not (0 < cfg.conditional_ttl_s <= ls.DEFAULT_MAX_CONDITIONAL_HORIZON_S)):
        problems.append(f"--conditional-ttl-s must be an int in (0, {ls.DEFAULT_MAX_CONDITIONAL_HORIZON_S}]")
    if cfg.max_orders is not None and (type(cfg.max_orders) is not int or cfg.max_orders <= 0):
        problems.append("--max-orders must be a positive integer")
    if not (isinstance(cfg.max_head_wait_ms, (int, float)) and not isinstance(cfg.max_head_wait_ms, bool)
            and 0 <= cfg.max_head_wait_ms <= 60_000):
        problems.append("--max-head-wait-ms must be in [0, 60000]")
    if not (isinstance(cfg.head_poll_ms, (int, float)) and not isinstance(cfg.head_poll_ms, bool)
            and 10 <= cfg.head_poll_ms <= 1000):
        problems.append("--head-poll-ms must be in [10, 1000]")
    if type(cfg.also_latest) is not bool:
        problems.append("--also-latest must be a bool")
    if cfg.queue_policy not in QUEUE_POLICIES:
        problems.append(f"--queue-policy must be one of {QUEUE_POLICIES}")
    if type(cfg.live_fast_path) is not bool:
        problems.append("--live-fast-path must be a bool")
    fast_src = [x for x in (cfg.fast_read_secrets_file, cfg.fast_read_endpoint_env) if x is not None]
    if len(fast_src) > 1:
        problems.append("--fast-read-secrets-file and --fast-read-endpoint-env are alternatives: give only one")
    if cfg.fast_read_host is not None and not fast_src:
        problems.append("--fast-read-host needs --fast-read-secrets-file or --fast-read-endpoint-env")
    if not (isinstance(cfg.fast_read_max_rps, (int, float)) and not isinstance(cfg.fast_read_max_rps, bool)
            and 0 < cfg.fast_read_max_rps <= 100):
        problems.append("--fast-read-max-rps must be in (0, 100]")
    if cfg.fast_read_endpoint_env is not None:
        try:
            fast_read.validate_env_name(cfg.fast_read_endpoint_env)
        except fast_read.FastEndpointError as exc:  # messages never echo the offending value
            problems.append(str(exc))
    if cfg.fast_read_host is not None:
        try:
            fast_read.validate_pin_host(cfg.fast_read_host)
        except fast_read.FastEndpointError as exc:
            problems.append(str(exc))
    if type(cfg.min_block_margin) is not int or cfg.min_block_margin < 0:
        problems.append("--min-block-margin must be an int >= 0")
    if not (isinstance(cfg.min_deadline_margin_s, (int, float)) and not isinstance(cfg.min_deadline_margin_s, bool)
            and 0 <= cfg.min_deadline_margin_s < 3600):
        problems.append("--min-deadline-margin-s must be in [0, 3600)")
    if type(cfg.max_spend_wei) is not int or cfg.max_spend_wei <= 0:
        problems.append("--max-spend-wei must be a positive integer")
    for label, v in (("--max-clock-behind-s", cfg.max_clock_behind_s), ("--max-clock-ahead-s", cfg.max_clock_ahead_s)):
        if not (isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and 0 <= v <= 3600):
            problems.append(f"{label} must be a finite number in [0, 3600]")
    if cfg.first_run_marker_dir is not None and not os.path.isabs(str(cfg.first_run_marker_dir)):
        problems.append("--first-run-marker-dir must be an ABSOLUTE path")
    if type(cfg.first_run) is not bool:
        problems.append("--first-run must be a bool")
    if isinstance(cfg.max_fee_multiplier, bool) or not isinstance(cfg.max_fee_multiplier, (int, float)) or not math.isfinite(cfg.max_fee_multiplier):
        problems.append("--max-fee-multiplier must be a finite number")
    elif not (cfg.gas_limit_multiplier >= 1.0) or not (cfg.max_fee_multiplier >= 1.0):
        problems.append("--gas-limit-multiplier / --max-fee-multiplier must be >= 1.0")
    if cfg.gas_limit_est is not None and cfg.gas_limit_est <= 0:
        problems.append("--gas-limit-est must be > 0")
    for label, addr in (("--executor-address", cfg.executor_address), ("--owner-address", cfg.owner_address)):
        if addr is not None:
            if not (isinstance(addr, str) and len(addr) == 42 and addr.startswith("0x")):
                problems.append(f"{label} must be a 0x + 40 hex address")
            elif label == "--executor-address" and not _is_checksummed(addr):
                problems.append("--executor-address must be an EIP-55 checksummed address (copy it from deploy_record.json)")
    needs_key = cfg.mode in ("dry_sign", "refuse", "live")
    if needs_key and cfg.key_file is None:
        problems.append(f"--key-file is required in --mode {cfg.mode}")
    if needs_key and cfg.pool_whitelist_path is None:
        problems.append(f"--pool-whitelist is required in --mode {cfg.mode} (the signer's pool whitelist)")
    if cfg.mode == "simulate" and cfg.executor_address is not None and cfg.owner_address is None and cfg.key_file is None:
        problems.append("--mode simulate against a deployed --executor-address needs --owner-address (the eth_call sender)")
    if cfg.mode == "live":
        if cfg.executor_address is None:
            problems.append("--mode live requires --executor-address (a deployed executor; no state override in live)")
        if cfg.max_orders is None:
            problems.append("--mode live requires --max-orders N (hard cap; the runner exits when it is used up)")
        if cfg.stage is None:
            problems.append("--mode live requires --stage canary|window")
        if cfg.state_dir is None or not os.path.isabs(str(cfg.state_dir)):
            problems.append("--mode live requires --state-dir with an ABSOLUTE path (Governor, ledger, submitter and runner state live there)")
        kf = str(cfg.kill_file)
        if not os.path.isabs(kf) or not os.path.isdir(os.path.dirname(kf)):
            problems.append("--mode live requires --kill-file as an ABSOLUTE path (no ~) whose parent directory exists")
        if cfg.env is not None:
            problems.append("--mode live reads os.environ itself (no injected env)")
        if cfg.i_understand_this_sends_real_transactions is not True:
            problems.append(f"--mode live requires {ls.CLI_FLAG}")
        if not cfg.governor_live_trading_config_flag:
            problems.append("--mode live requires --governor-live-trading-config-flag")
    if problems:
        raise ConfigError("; ".join(problems))


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def _pct(values: List[float], q: float) -> Optional[float]:
    """Nearest-rank percentile (q in 0..100); None for an empty list."""
    if not values:
        return None
    s = sorted(values)
    k = max(1, math.ceil(q / 100.0 * len(s)))
    return float(s[min(k, len(s)) - 1])


def _dist(values: List[float]) -> Dict[str, Any]:
    return {
        "n": len(values),
        "min": (min(values) if values else None),
        "p50": _pct(values, 50),
        "p90": _pct(values, 90),
        "max": (max(values) if values else None),
    }



def quote_block_of(order: Mapping[str, Any]) -> Optional[int]:
    """N: the L2 block the shadow quoted at (`quote_block_number_used`; `detected_at_block` is the same block when the
    former is absent). None when the order carries neither as a positive int."""
    for key in ("quote_block_number_used", "detected_at_block"):
        v = order.get(key)
        if isinstance(v, int) and not isinstance(v, bool) and v > 0:
            return v
    return None


def plan_base_block(quote_block: Optional[int], rpc_head: int) -> int:
    """The block maxBlockNumber is measured from: max(N, public-RPC head). The public RPC trails the sequencer by
    several blocks, so its head alone yields a maxBlockNumber that can already be in the past when the tx lands."""
    return rpc_head if quote_block is None else max(quote_block, rpc_head)


def load_pool_whitelist(path: Path) -> List[str]:
    """JSON array of strings, or one entry per line (# comments allowed). Entries: 0x+40 hex (V2/V3 pool) or
    0x+64 hex (V4 pool id). Validation (and the fail-closed empty check) happens in ExecutorSigner."""
    text = Path(path).read_text(encoding="utf-8")
    s = text.strip()
    if s.startswith("["):
        data = json.loads(s)
        if not isinstance(data, list) or not all(isinstance(x, str) for x in data):
            raise ConfigError("pool whitelist JSON must be an array of strings")
        return [x.strip() for x in data]
    return [ln.split("#", 1)[0].strip() for ln in s.splitlines() if ln.split("#", 1)[0].strip()]


def latest_eth_usd_from_orders(path: Path, tail_bytes: int = 256 * 1024) -> Optional[float]:
    """The newest `eth_price_usd_used` in the tail of a shadow_orders.jsonl (None if there is none)."""
    try:
        size = path.stat().st_size
        with open(path, "rb") as f:
            f.seek(max(0, size - tail_bytes))
            chunk = f.read()
    except OSError:
        return None
    for line in reversed(chunk.splitlines()):
        try:
            v = json.loads(line).get("eth_price_usd_used")
        except ValueError:
            continue
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            return float(v)
    return None


# ---------------------------------------------------------------------------
# tail -f
# ---------------------------------------------------------------------------
class OrderTailer:
    """Non-blocking tail of a JSONL file. Starts at the CURRENT end of file (only lines appended afterwards are
    returned). A partial last line is buffered until its newline arrives; a replaced file (new inode, e.g.
    rotation) is re-opened from its start; a truncated file restarts from 0. Unparseable lines are counted."""

    def __init__(self, path: Path, *, start_at_end: bool = True) -> None:
        self.path = Path(path)
        self._fh = None
        self._ino: Optional[int] = None
        self._buf = b""
        self.bad_lines = 0
        # the offset is fixed NOW (at construction = process start): whatever is appended afterwards, even before
        # the first poll, is "new". A file that does not exist yet is read from its first byte once it appears.
        try:
            self._first_offset = self.path.stat().st_size if start_at_end else 0
        except OSError:
            self._first_offset = 0
        self._first_open = True

    def _open(self) -> None:
        self._fh = open(self.path, "rb")
        self._ino = os.fstat(self._fh.fileno()).st_ino
        if self._first_open:
            self._fh.seek(self._first_offset)
        self._first_open = False
        self._buf = b""

    def poll(self) -> List[Dict[str, Any]]:
        try:
            st = os.stat(self.path)
        except OSError:
            return []
        if self._fh is None:
            self._open()
        elif st.st_ino != self._ino:
            self._fh.close()
            self._fh = None
            self._open()
        elif st.st_size < self._fh.tell():
            self._fh.seek(0)
            self._buf = b""
        data = self._fh.read()
        if not data:
            return []
        self._buf += data
        *lines, self._buf = self._buf.split(b"\n")
        out: List[Dict[str, Any]] = []
        for ln in lines:
            ln = ln.strip()
            if not ln:
                continue
            try:
                rec = json.loads(ln)
            except ValueError:
                self.bad_lines += 1
                continue
            if isinstance(rec, dict):
                out.append(rec)
            else:
                self.bad_lines += 1
        return out

    def close(self) -> None:
        if self._fh is not None:
            self._fh.close()
            self._fh = None


# ---------------------------------------------------------------------------
# classification
# ---------------------------------------------------------------------------
def classify_sim_error(ex: ls.RpcError) -> Tuple[str, str]:
    """eth_call error -> (class, reason). Only a JSON-RPC error OBJECT can be a contract revert; transport /
    malformed / budget errors are RPC_ERROR (they say nothing about the plan)."""
    if getattr(ex, "kind", "rpc") != "rpc":
        return RPC_ERROR, f"{ex.kind}: {ex}"[:300]
    cls, reason = classify_rpc_error({"message": str(ex), "data": getattr(ex, "data", None), "code": getattr(ex, "code", None)})
    if cls == REVERT_OTHER and "EXPIRED" in reason:
        cls = REVERT_DEADLINE
    return cls, reason[:300]


@dataclass
class GovOrder:
    """What Governor.evaluate needs (its ShadowOrderLike protocol) plus audit context."""

    flashloan_amount_wei: int
    flashloan_asset: str
    gas_estimate_units: int
    gas_price_wei: int
    gas_cost_usd: float
    est_net_profit_usd: float = 0.0
    run_id: str = ""
    target_block: int = 0


@dataclass
class SimOutcome:
    cls: str
    reason: str = ""
    gas_estimate: Optional[int] = None
    gas_estimate_error: Optional[str] = None
    call_ms: float = 0.0
    estimate_ms: float = 0.0
    block: str = "latest"  # the eth_call/estimateGas block tag this outcome was produced at
    head_unavailable: bool = False  # the pinned block was still "header not found" / "unknown block" after the one retry

    def as_dict(self) -> Dict[str, Any]:
        return {
            "class": self.cls, "reason": self.reason, "block": self.block, "gas_estimate": self.gas_estimate,
            "gas_estimate_error": self.gas_estimate_error, "call_ms": round(self.call_ms, 2),
            "estimate_ms": round(self.estimate_ms, 2),
        }


# ---------------------------------------------------------------------------
# metrics
# ---------------------------------------------------------------------------
class Metrics:
    def __init__(self) -> None:
        self.orders_seen = 0
        self.orders_processed = 0
        self.duplicates = 0
        self.dropped_stale = 0
        self.dropped_age_unknown = 0
        self.dropped_late_log = 0
        self.rej_plan: Counter = Counter()
        self.rej_governor: Counter = Counter()
        self.rej_other: Counter = Counter()
        self.sim_classes: Counter = Counter()  # the outcome that drives the decision (at N when known, else latest)
        self.sim_classes_quote_block: Counter = Counter()
        self.sim_classes_latest: Counter = Counter()
        self.head_lag_blocks: List[float] = []  # N - head at the first read, every order that carries N
        self.head_wait_ms: List[float] = []
        self.skipped_head_lag = 0
        self.backlog_rows: List[float] = []  # lines still waiting in the same poll batch when an order starts processing
        self.detect_to_start_ms: List[float] = []  # detected_at -> start of processing (every order with a valid timestamp)
        self.observe_to_start_ms: List[float] = []  # the tailer read the line -> start of processing (the runner's own queueing)
        self.stale_age_ms: List[float] = []  # age of the orders dropped as freshness_stale
        self.skipped_window_margin = 0  # pre-send: too few blocks / seconds left in the signed maxBlock / deadline window
        self.block_margin: List[float] = []  # maxBlock - head at signing time (every order that reached the gate's end)
        self.deadline_margin_s: List[float] = []  # deadline - now at signing time
        self.skipped_dead_at_latest = 0  # pre-send gate: the plan no longer simulates OK on latest
        self.latest_gate_classes: Counter = Counter()
        self.would_send = 0
        self.signed = 0
        self.refused_at_send_raw = 0
        self.sent = 0
        self.settled: Counter = Counter()
        self.gas_estimates: List[float] = []
        self.observe_to_sign_ms: List[float] = []
        self.detect_to_sign_ms: List[float] = []
        self.skipped_rpc_budget = 0
        self.rpc_errors = 0
        self.header_not_found_retries = 0
        self.skipped_fast_rate_limited = 0
        self.skipped_gate_head_unavailable = 0
        self.skipped_superseded = 0  # queue-policy newest: orders overtaken by a newer one of the same poll batch (no RPC at all)
        self.dropped_stale_head_wait = 0  # of dropped_stale: the order aged out WHILE waiting for the head
        self.processed_detect_to_start_ms: List[float] = []  # detected_at -> start, only the orders that were actually processed
        self.superseded_per_pick: List[float] = []  # newest policy: rows skipped as superseded each time an order is picked
        # --live-fast-path (all zero / empty when it is off)
        self.fp_orders = 0  # orders that went through the fast path (counted when processing starts, after the freshness checks)
        self.fp_gate_ok = 0  # ... whose single final gate came back OK_PROFIT
        self.fp_submitted = 0  # ... that reached the submitter
        self.fp_reads_per_order: List[float] = []  # budgeted reads from processing start to the end of submit() (the send), per fast order
        self.fp_observe_to_sign_ms: List[float] = []
        # R20-ENGINE (all zero when the engine options are off)
        self.skipped_balance_stale = 0  # orders that met an unknown (never read / older than BALANCE_MAX_AGE_S) balance cache
        self.head_provider_used = 0  # head questions answered by the provider (no RPC)
        self.head_provider_fallbacks = 0  # ... for which the provider gave None / garbage / a block below the one needed / no fresh anchor -> RPC
        self.head_provider_rejected = 0  # provider heads implausibly far ahead of the newest RPC-confirmed head (ignored, RPC asked)
        self.nonce_checks_ok = 0
        self.nonce_halts = 0
        self.nonce_check_retries = 0  # re-reads inside the retry window (a node behind / a failing read)
        # R20-SPEED-3 (user-approved 10/3)
        self.v2_gate_skipped = 0
        self.v2_guard_check_failed = 0
        self.v2_guard_check_failed_by_reason: Counter = Counter()
        self.v2_shadow_gate_error = 0
        self.v2_shadow_table: Counter = Counter()
        self.submitter_head_from_provider = 0
        self.submitter_head_rpc_fallback = 0
        self.gas_price_cache_hits = 0
        self.gas_price_cache_stale_fallbacks = 0
        self.gas_price_stale_served = 0
        self.gas_price_sync_fallback = 0
        # R20-RANGEGUARD (user-approved 10/3)
        self.v2_guard_band_fallback_exact = 0
        self.v2_guard_band_fallback_large_excess = 0
        self.exact_guard_pass_count = 0
        self.band_guard_pass_count = 0
        self.hook_allowlist_orders = 0
        self.hook_gate_kept = 0
        self.head_anchor_fallback_sync = 0

    @property
    def stale_served(self) -> int:
        return self.gas_price_stale_served

    @property
    def sync_fallback(self) -> int:
        return self.gas_price_sync_fallback


class BalanceCache:
    """R20-ENGINE (user-approved 10/2, change 1): the EOA balance the Governor's floor / baseline-drawdown checks use, cached.

    Refreshed by a background thread every `refresh_interval_s` and synchronously by the runner right after every settled receipt.
    `get_balance()` is None -- "unknown": the Governor fails closed -- when it was never read or the last SUCCESSFUL read is older than
    `stale_ttl_s`. A failed read changes NOTHING (value and timestamp stay): it can never re-arm the freshness. It reads through its
    OWN reader / transport (never the executor's); `_io` serialises the poller thread and the post-receipt refresh on that one transport.
    HARD CAP: at most `max_per_hour` read ATTEMPTS (successful or not) in any rolling hour; over the cap `refresh()` reads nothing (counted
    `refresh_capped`) and the cache ages out -> unknown -> fail closed."""

    def __init__(self, reader: Any, address: str, *, refresh_interval_s: float = BALANCE_REFRESH_S,
                 stale_ttl_s: float = BALANCE_MAX_AGE_S, max_per_hour: int = BALANCE_REFRESH_MAX_PER_HOUR, clock: Any = None) -> None:
        self.reader = reader
        self.address = address
        self.refresh_interval_s = refresh_interval_s
        self.stale_ttl_s = stale_ttl_s
        self.max_per_hour = max_per_hour
        self.clock = clock or ls.RealClock()
        self._attempts: Deque[float] = deque()  # monotonic times of the read attempts of the last BALANCE_CAP_WINDOW_S
        self.refresh_capped = 0
        self._lock = threading.Lock()  # guards _balance / _stamp / the counters
        self._io = threading.Lock()  # one read at a time on the cache's own transport
        self._balance: Optional[int] = None
        self._stamp: Optional[float] = None  # clock.monotonic() of the last SUCCESSFUL read
        self.refresh_ok = 0
        self.refresh_failed = 0
        self.last_error: Optional[str] = None  # exception class name only (messages may embed a URL)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def refresh(self) -> Optional[int]:
        """One read. -> the balance, or None on ANY failure or when the hourly cap is used up (nothing is updated then)."""
        with self._io:
            now = self.clock.monotonic()
            with self._lock:
                while self._attempts and now - self._attempts[0] >= BALANCE_CAP_WINDOW_S:
                    self._attempts.popleft()
                if len(self._attempts) >= self.max_per_hour:
                    self.refresh_capped += 1
                    return None
                self._attempts.append(now)
            try:
                bal = ls._hex_int(self.reader.call("eth_getBalance", [self.address, "latest"]))
            except Exception as exc:  # noqa: BLE001 -- RpcError, rate limited, a broken transport ...: all mean "no fresh value"
                with self._lock:
                    self.refresh_failed += 1
                    self.last_error = type(exc).__name__
                return None
            with self._lock:
                self._balance, self._stamp = bal, self.clock.monotonic()
                self.refresh_ok += 1
            return bal

    def age_s(self) -> Optional[float]:
        with self._lock:
            return None if self._stamp is None else self.clock.monotonic() - self._stamp

    def is_stale(self) -> bool:
        age = self.age_s()
        return age is None or age > self.stale_ttl_s

    def get_balance(self) -> Optional[int]:
        with self._lock:
            if self._stamp is None or self.clock.monotonic() - self._stamp > self.stale_ttl_s:
                return None
            return self._balance

    def start(self) -> None:
        """Background polling (daemon thread). The caller primes the cache first (`refresh()`)."""
        if self._thread is None:
            self._thread = threading.Thread(target=self._poll, name="balance-cache", daemon=True)
            self._thread.start()

    def _poll(self) -> None:
        while not self._stop.wait(self.refresh_interval_s):
            self.refresh()

    def close(self) -> None:
        self._stop.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout=2.0)
        close = getattr(self.reader.transport, "close", None)
        if callable(close):
            close()

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            return {"refresh_ok": self.refresh_ok, "refresh_failed": self.refresh_failed, "last_error": self.last_error,
                    "refresh_capped": self.refresh_capped, "max_per_hour": self.max_per_hour, "attempts_last_hour": len(self._attempts),
                    "age_s": None if self._stamp is None else round(self.clock.monotonic() - self._stamp, 3),
                    "stale_ttl_s": self.stale_ttl_s, "refresh_interval_s": self.refresh_interval_s}


GAS_PRICE_REFRESH_S = 1.0
GAS_PRICE_REFRESH_MAX_PER_HOUR = 3600
GAS_PRICE_CAP_WINDOW_S = 3600.0


class GasPriceCache:
    """R20-SPEED-3 (user-approved 10/3, F3): gasPrice cached from a background thread reading the public RPC.

    Refreshed by a background thread every `refresh_interval_s`.
    `get_gas_price_with_age()` returns (value, age_s).
    Hard cap on attempts per rolling hour: max_per_hour; over the cap, refresh() does not read."""

    def __init__(self, reader: Any, *, refresh_interval_s: float = GAS_PRICE_REFRESH_S,
                 max_per_hour: int = GAS_PRICE_REFRESH_MAX_PER_HOUR, clock: Any = None) -> None:
        self.reader = reader
        self.refresh_interval_s = refresh_interval_s
        self.max_per_hour = max_per_hour
        self.clock = clock or ls.RealClock()
        self._refresh_attempts: Deque[float] = deque()
        self.refresh_capped = 0
        self._lock = threading.Lock()
        self._io = threading.Lock()
        self._gas_price: Optional[int] = None
        self._stamp: Optional[float] = None
        self.refresh_ok = 0
        self.refresh_failed = 0
        self.last_error: Optional[str] = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._refreshing: bool = False

    def refresh(self) -> Optional[int]:
        """One read. Returns positive gasPrice, or None on failure or if capped."""
        with self._io:
            now = self.clock.monotonic()
            with self._lock:
                while self._refresh_attempts and now - self._refresh_attempts[0] >= GAS_PRICE_CAP_WINDOW_S:
                    self._refresh_attempts.popleft()
                if len(self._refresh_attempts) >= self.max_per_hour:
                    self.refresh_capped += 1
                    return None
                t_req = self.clock.monotonic()
                self._refresh_attempts.append(now)
            try:
                gp = ls._hex_int(self.reader.call("eth_gasPrice"))
                if gp <= 0:
                    raise ValueError("non-positive gasPrice")
            except Exception as exc:  # noqa: BLE001
                with self._lock:
                    self.refresh_failed += 1; self.last_error = type(exc).__name__
                return None
            with self._lock:
                self._gas_price, self._stamp = gp, t_req
                self.refresh_ok += 1
            return gp

    def age_s(self) -> Optional[float]:
        with self._lock:
            return None if self._stamp is None else self.clock.monotonic() - self._stamp

    def get_gas_price_with_age(self) -> Tuple[Optional[int], Optional[float]]:
        with self._lock:
            if self._stamp is None:
                return (None, None)
            age = self.clock.monotonic() - self._stamp
            return (self._gas_price, age)

    def trigger_refresh_async(self) -> bool:
        with self._lock:
            if self._refreshing or self._stop.is_set():
                return False
            self._refreshing = True

        def _worker() -> None:
            try:
                self.refresh()
            except Exception:
                pass
            finally:
                with self._lock:
                    self._refreshing = False

        t = threading.Thread(target=_worker, name="gas-price-async-refresh", daemon=True)
        t.start()
        return True

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._poll, name="gas-price-cache", daemon=True)
            self._thread.start()

    def _poll(self) -> None:
        while not self._stop.wait(self.refresh_interval_s):
            self.refresh()

    def close(self) -> None:
        self._stop.set()
        th = self._thread
        if th is not None and th is not threading.current_thread():
            th.join(timeout=2.0)
        close_fn = getattr(self.reader.transport, "close", None)
        if callable(close_fn):
            close_fn()

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            return {"refresh_ok": self.refresh_ok, "refresh_failed": self.refresh_failed, "last_error": self.last_error,
                    "refresh_capped": self.refresh_capped, "max_per_hour": self.max_per_hour, "attempts_last_hour": len(self._refresh_attempts),
                    "age_s": None if self._stamp is None else round(self.clock.monotonic() - self._stamp, 3),
                    "refresh_interval_s": self.refresh_interval_s}


HEAD_ANCHOR_REFRESH_S = 5.0


class HeadAnchorRefresher:
    """R20-LATENCY-GUARDRAILS (1): refreshes RPC head anchor periodically in the background on the PUBLIC read RPC."""

    def __init__(self, reader: Any, on_anchor: Callable[[int, float], None], *,
                 refresh_interval_s: float = HEAD_ANCHOR_REFRESH_S, max_per_hour: int = 1000, clock: Any = None) -> None:
        self.reader = reader
        self.on_anchor = on_anchor
        self.refresh_interval_s = refresh_interval_s
        self.max_per_hour = max_per_hour
        self.clock = clock or ls.RealClock()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.refresh_ok = 0
        self.refresh_failed = 0
        self.last_error: Optional[str] = None
        self.has_error = False
        self._stamps: List[float] = []

    def refresh(self) -> Optional[int]:
        now = self.clock.monotonic()
        with self._lock:
            self._stamps = [s for s in self._stamps if now - s <= 3600.0]
            if len(self._stamps) >= self.max_per_hour:
                self.has_error = True
                self.last_error = "hour_limit_exceeded"
                return None
        try:
            raw = self.reader.call("eth_blockNumber")
            bn = ls._hex_int(raw)
            if bn <= 0:
                raise ValueError("non-positive blockNumber")
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self.refresh_failed += 1
                self.last_error = type(exc).__name__
                self.has_error = True
            return None
        with self._lock:
            self._stamps.append(now)
            self.refresh_ok += 1
            self.has_error = False
        self.on_anchor(bn, now)
        return bn

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._poll, name="head-anchor-refresh", daemon=True)
            self._thread.start()

    def _poll(self) -> None:
        while not self._stop.wait(self.refresh_interval_s):
            self.refresh()

    def is_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def close(self) -> None:
        self._stop.set()
        th = self._thread
        if th is not None and th is not threading.current_thread():
            th.join(timeout=2.0)
        close_fn = getattr(self.reader.transport, "close", None)
        if callable(close_fn):
            close_fn()

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            return {"refresh_ok": self.refresh_ok, "refresh_failed": self.refresh_failed,
                    "last_error": self.last_error, "refresh_interval_s": self.refresh_interval_s}


# ---------------------------------------------------------------------------
# the runner
# ---------------------------------------------------------------------------
class PreChargeSkip(ls.PassThroughSkip):
    """Raised by _PreChargeGuard: the signed window no longer leaves the minimum margin right before the charge."""

    def __init__(self, detail: Dict[str, Any]) -> None:
        super().__init__("window margin too small right before the charge")
        self.detail = detail


class _PreChargeGuard:
    """Transport the SUBMITTER reads through (refuse / live). It forwards to the runner's budgeted transport and, while armed
    (only during submit()), (1) feeds every eth_blockNumber answer into the runner's highest-head-seen, and (2) after the
    nonce read -- the last read before the submitter charges and sends -- re-checks the block margin (maxBlock - highest
    head >= --min-block-margin) and the deadline margin (>= --min-deadline-margin-s): too little left -> PreChargeSkip,
    raised strictly before the charge, so the order is skipped for free. The reads of submit() can take a while (rate
    limit slots, retries); this closes the gap between the runner's own margin check and the charge."""

    def __init__(self, inner: Any, runner: "LiveRunner") -> None:
        self.inner = inner
        self.runner = runner
        self._limits: Optional[Tuple[int, float]] = None

    def arm(self, max_block: int, deadline: float) -> None:
        self._limits = (max_block, deadline)

    def disarm(self) -> None:
        self._limits = None

    @property
    def timeout(self) -> Any:
        return getattr(self.inner, "timeout", None)

    @timeout.setter
    def timeout(self, val: Any) -> None:
        if hasattr(self.inner, "timeout"):
            self.inner.timeout = val

    def post(self, payload: Dict[str, Any], timeout: Optional[float] = None) -> Any:
        if timeout is not None:
            try:
                res = self.inner.post(payload, timeout=timeout)
            except TypeError:
                res = self.inner.post(payload)
        else:
            res = self.inner.post(payload)
        if self._limits is None:
            return res
        method = payload.get("method")
        if method == "eth_blockNumber" and isinstance(res.body, dict) and isinstance(res.body.get("result"), str):
            try:
                self.runner._note_head(int(res.body["result"], 16))
            except ValueError:
                pass
            if self.runner.cfg.nonce_local:
                self._recheck_margins()  # R20-ENGINE: no nonce read follows (local nonce): the head read is the last read before the charge
        elif method == "eth_getTransactionCount":
            r = self.runner
            max_block, deadline = self._limits
            block_margin = max_block - r._max_head
            deadline_margin = deadline - r.clock.utc_epoch()
            if block_margin < r.cfg.min_block_margin or deadline_margin < r.cfg.min_deadline_margin_s:
                raise PreChargeSkip({"block_margin": block_margin, "deadline_margin_s": round(deadline_margin, 3),
                                     "min_block_margin": r.cfg.min_block_margin, "min_deadline_margin_s": r.cfg.min_deadline_margin_s})
        return res

    def _recheck_margins(self) -> None:
        """The block / deadline margin check of the nonce read below, for the local-nonce mode where submit() makes no nonce read:
        it runs after the head read instead (still strictly before the charge; only signing and the Governor re-evaluation follow)."""
        assert self._limits is not None
        r = self.runner
        blocks_left = self._limits[0] - r._max_head
        secs_left = self._limits[1] - r.clock.utc_epoch()
        if blocks_left < r.cfg.min_block_margin or secs_left < r.cfg.min_deadline_margin_s:
            raise PreChargeSkip({"block_margin": blocks_left, "deadline_margin_s": round(secs_left, 3),
                                 "min_block_margin": r.cfg.min_block_margin, "min_deadline_margin_s": r.cfg.min_deadline_margin_s})

    def close(self) -> None:
        pass


def marker_path(marker_dir: Optional[Path], signer_addr: str, executor: str) -> Path:
    d = Path(os.path.expanduser(str(marker_dir))) if marker_dir else Path(os.path.expanduser("~/rh/secrets"))
    return d / f"live_first_run_{signer_addr.lower()}_{executor.lower()}.json"


def check_first_run_marker(marker_dir: Optional[Path], signer_addr: str, executor: str) -> None:
    m = marker_path(marker_dir, signer_addr, executor)
    if os.path.lexists(m):
        try:
            info = json.loads(m.read_text())
            when, where = info.get("created_at_utc"), info.get("state_dir")
        except (OSError, ValueError):
            when = where = "unreadable"
        raise ConfigError(
            f"--first-run refused: {m} exists (a first run for this signer+executor already created state at {when}, "
            f"state dir {where}). Use the existing --state-dir without --first-run; if that state is lost, see the RUNBOOK "
            "'first run failed / state lost' manual procedure -- the marker is never removed automatically"
        )


def write_first_run_marker(marker_dir: Optional[Path], signer_addr: str, executor: str,
                           state_dir: str, limits_sha256: str, utc_epoch: float) -> None:
    m = marker_path(marker_dir, signer_addr, executor)
    ls._ensure_private_dir(str(m.parent))
    rec = {"created_at_utc": utc_epoch, "state_dir": str(state_dir), "limits_sha256": limits_sha256,
           "signer": signer_addr, "executor": executor}
    try:
        ls._write_private_file(str(m), json.dumps(rec, indent=2, sort_keys=True), exclusive=True)
    except FileExistsError:
        raise ConfigError(f"--first-run refused: {m} appeared meanwhile (another first run?)") from None


def token_usd_table(eth_usd: float) -> Dict[str, Tuple[int, float]]:
    return {WETH_ADDR.lower(): (18, float(eth_usd)), USDG_ADDR.lower(): (6, STABLE_USD)}


def settle_order_receipt(
    ledger: ReceiptLedger,
    raw_receipt: Mapping[str, Any],
    eth_usd: float,
) -> SettleResult:
    return ledger.settle_from_receipt(raw_receipt, eth_usd=eth_usd, token_usd=token_usd_table(eth_usd))


class LiveRunner:
    def __init__(
        self,
        cfg: RunnerConfig,
        *,
        read_transport: Any = None,
        send_transport: Any = None,
        clock: Any = None,
        tailer: Optional[OrderTailer] = None,
        fast_transport: Any = None,
        balance_transport: Any = None,
        gas_price_transport: Any = None,
        head_anchor_transport: Any = None,
        pre_send_hook: Optional[Callable[..., None]] = None,
        official_startup_transport: Any = None,
    ) -> None:
        validate_config(cfg)
        self.cfg = cfg
        self._official_startup_transport = official_startup_transport
        self.pre_send_hook = pre_send_hook
        self.head_provider = cfg.head_provider  # R20-ENGINE: None => the RPC head only (the old behaviour)
        if cfg.mode == "live" and clock is not None and type(clock) is not ls.RealClock:
            raise ConfigError("--mode live requires the real clock")
        self.clock = clock or ls.RealClock()
        self._env: Mapping[str, str] = os.environ if cfg.env is None else cfg.env
        self.m = Metrics()
        self.stop_reason: Optional[str] = None
        self.exit_code = EXIT_OK
        self._stop = False
        self._started_mono = self.clock.monotonic()
        self.startup_checks: List[Dict[str, Any]] = []
        self._seen_ids: set = set()
        self._head_wait_expired = False
        self._max_head = 0
        self._anchor_lock = threading.Lock()
        self._head_cond = threading.Condition()
        self._post_settlement_thread: Optional[threading.Thread] = None
        self._post_settlement_error: Optional[Exception] = None
        self._post_settlement_done = threading.Event()
        self._post_settlement_done.set()
        self._rpc_head_seen: Optional[Tuple[int, float]] = None  # R20-ENGINE: (newest RPC-confirmed head, when): the head provider's yardstick
        self._awaiting_receipt = False
        self._redact_secrets: List[str] = []  # fast endpoint URL + its key: scrubbed from every file the runner writes
        self._nonce: Optional[int] = None
        self._gas_price_cache: Optional[Tuple[float, int]] = None
        # --live-fast-path acts ONLY in refuse / live: in simulate / dry_sign the flag is accepted and ignored
        self.fast_path: bool = bool(cfg.live_fast_path) and cfg.mode in FAST_PATH_MODES
        self._fp_reads0: Optional[int] = None
        self._fp_reads_end: Optional[int] = None
        self._tax_cache: Optional[Dict[str, Any]] = None
        self._tax_sig: Optional[Tuple[int, int]] = None
        self.unresolved: List[Dict[str, Any]] = []
        self.presend_journal: Optional[Any] = None

        self.out_dir = Path(ls._ensure_private_dir(str(cfg.out_dir)))
        # STATE (Governor counters, ledger, submitter replay protection, stage) lives in --state-dir, REPORTS in --out-dir:
        # a fresh out-dir per run must never reset a counter. Non-live modes keep everything under out-dir.
        self.state_root: Path = self._prepare_state_root()
        self.pins: BuildPins = self._load_pins()
        self.override_mode = cfg.executor_address is None
        self.signer: Optional[ExecutorSigner] = None
        self.submitter: Optional[adapter.SubmitAdapter] = None
        self.ledger: Optional[ReceiptLedger] = None
        self.late_log_tracker: Optional[Any] = None

        # eth_usd (pins the WETH borrow cap at load time) -> limits -> governor
        self.eth_usd_start = self._resolve_eth_usd()
        live_env = read_live_trading_env_flag() if (cfg.env is None or cfg.mode == "live") else str(self._env.get("LIVE_TRADING", "false")).lower() in ("1", "true", "yes")
        try:
            lim = load_live_limits(
                cfg.limits_file, state_dir=self.state_root / "governor", allow_unapproved=(cfg.mode != "live"),
                live_trading_env_flag=live_env, live_trading_config_flag=bool(cfg.governor_live_trading_config_flag),
                stage=cfg.stage, eth_usd=self.eth_usd_start, stable_usd=STABLE_USD,
            )
        except LimitsError as exc:
            raise ConfigError(f"limits: {exc}") from None
        self.limits = lim
        # ONE kill file for the runner, the submitter and the Governor
        gov_cfg = dataclasses.replace(lim.governor, kill_switch_file=Path(os.path.expanduser(cfg.kill_file)), kill_switch_fail_closed=True)
        if cfg.mode != "live" and cfg.executor_address is None and cfg.key_file is None and cfg.owner_address is None:
            # no EOA known (pure simulate): the balance floor cannot be evaluated; recorded in startup checks
            gov_cfg = dataclasses.replace(gov_cfg, min_eoa_balance_wei=0)
            self._eoa_floor_skipped = True
        else:
            self._eoa_floor_skipped = False
        if cfg.mode == "live" and cfg.max_orders is not None and gov_cfg.max_orders_total is not None \
                and cfg.max_orders > gov_cfg.max_orders_total:
            raise ConfigError(f"--max-orders {cfg.max_orders} exceeds the stage's max_orders_total {gov_cfg.max_orders_total}")
        if cfg.mode == "live" and not (cfg.receipt_timeout_s < gov_cfg.reservation_ttl_seconds):
            raise ConfigError(
                f"--receipt-timeout-s {cfg.receipt_timeout_s} must be < the Governor's reservation TTL "
                f"{gov_cfg.reservation_ttl_seconds} s (a reservation must not expire while its receipt is still awaited)"
            )
        self._gov_cfg = gov_cfg
        if cfg.mode != "simulate":
            sl_b, sl_s = lim.plan.slack_blocks, lim.plan.slack_seconds
            if not (sl_b > cfg.min_block_margin and sl_s > cfg.min_deadline_margin_s):
                raise ConfigError(
                    f"plan slack (blocks={sl_b}, seconds={sl_s}) must exceed the pre-send margins "
                    f"(--min-block-margin {cfg.min_block_margin}, --min-deadline-margin-s {cfg.min_deadline_margin_s}): "
                    "every order would be skipped as skipped_window_margin"
                )
        self.durability = DurabilityCoordinator(cfg.durability_mode)
        self._durability_error = False
        self.durability.on_error = lambda reason, exc=None: setattr(self, "_durability_error", True)
        # live: the Governor is LOADED with the TTL expiry switched off; the runner restores it after its startup
        # reconcile (an unresolved tx must be reconciled BEFORE its reservation is booked as expired-unknown)
        self.governor = Governor(dataclasses.replace(gov_cfg, reservation_ttl_seconds=0.0) if cfg.mode == "live" else gov_cfg)
        self.governor.durability = self.durability
        if cfg.mode == "live" and cfg.first_run:
            if cfg.stage != "canary":
                raise ConfigError("--first-run must start with --stage canary")
        effective_allowed_v4_hooks = {}
        effective_deny_pools = frozenset()
        if cfg.v4_hook_allowlist is not None:
            from tools.shadow.hook_policy import load_hook_policy
            shadow_policy = load_hook_policy(cfg.v4_hook_allowlist)
            signed_hooks = {k.lower(): v for k, v in self.limits.plan.allowed_v4_hooks.items()}
            for hook_addr in shadow_policy.hooks:
                h_lower = hook_addr.lower()
                if h_lower in signed_hooks:
                    effective_allowed_v4_hooks[h_lower] = signed_hooks[h_lower]
                else:
                    logger.warning("[live_runner] V4 hook %s in shadow allowlist is not in signed limits allowed_v4_hooks; ignoring", hook_addr)
                    print(f"[live_runner] WARNING: V4 hook {hook_addr} in shadow allowlist is not in signed limits allowed_v4_hooks; ignoring", file=sys.stderr)
            effective_deny_pools = shadow_policy.deny_pools
        enabled_hook_models = frozenset()
        if cfg.v4_hook_models:
            try:
                from tools.shadow.v4_hook_models import parse_v4_hook_models
                enabled_hook_models = parse_v4_hook_models(cfg.v4_hook_models)
            except ValueError as e:
                logger.warning("[live_runner] invalid --v4-hook-models: %s", e)
        self.plan_cfg = dataclasses.replace(
            lim.plan,
            algebra_pools=load_algebra_pools(),
            executor_version=cfg.executor_version,
            v2_guard_band=cfg.v2_guard_band,
            v2_guard_adverse_frac=cfg.v2_guard_adverse_frac,
            v2_guard_favorable_bps=cfg.v2_guard_favorable_bps,
            v2_guard_band_max_excess_bps=cfg.v2_guard_band_max_excess_bps,
            v2_guard_residual_cap=cfg.v2_guard_residual_cap,
            v2_guard_residual_gas=cfg.v2_guard_residual_gas,
            min_effective_excess_bps=cfg.min_effective_excess_bps,
            effective_fee_hurdle=cfg.effective_fee_hurdle,
            allowed_v4_hooks=effective_allowed_v4_hooks,
            deny_pools=effective_deny_pools,
            allow_modeled_hook_dynfee=(cfg.allow_modeled_hook_dynfee == "on"),
            v4_hook_models=enabled_hook_models,
            v4_hook_model_registry=getattr(cfg, "v4_hook_model_registry", None),
            **({"gas_limit_est": int(cfg.gas_limit_est)} if cfg.gas_limit_est else {}),
        )
        self.gov_floor_wei = gov_cfg.min_eoa_balance_wei

        # transports: ONE budget for everything that reads
        ls.validate_endpoint(cfg.read_rpc_url, ls.LIVE_ALLOWED_READ_HOSTS, "read rpc")
        # R20-LIVE-SPEED: with the optional fast read endpoint (default OFF) EVERY read of the runner and of the submitter
        # (same budgeted transport) goes there instead of the public RPC; there is no fallback to the public RPC.
        self.fast_limiter: Optional[fast_read.RateLimitedTransport] = None
        self.fast_display: Optional[str] = None
        self.fast_host: Optional[str] = None
        channel = "public"
        if cfg.node_read_http is not None:
            channel = "node"
            if read_transport is None:
                read_transport = self._node_read_transport()
        elif cfg.fast_read_secrets_file is not None or cfg.fast_read_endpoint_env is not None:
            read_transport = self._setup_fast_read(fast_transport)
            channel = fast_read.FAST_CHANNEL
        elif read_transport is None:
            read_transport = ls.HttpTransport(cfg.read_rpc_url, ls.LIVE_ALLOWED_READ_HOSTS)
        self.budget = BudgetedTransport(read_transport, cfg.max_rpc_calls, channel=channel)
        self._rpc_lock = threading.RLock()
        reader = ls.Reader(self.budget)
        orig_reader_call = reader.call

        def _rpc_locked_call(*a: Any, **kw: Any) -> Any:
            with self._rpc_lock:
                return orig_reader_call(*a, **kw)

        reader.call = _rpc_locked_call
        self.chain = ChainReader(reader)

        # R20-LIVE-SPEED: independent transport for sync-cache async refresh to avoid
        # concurrent requests.Session usage with hot path (MINOR-3).
        if gas_price_transport is not None:
            sync_gas_reader = ls.Reader(gas_price_transport)
        elif cfg.node_read_http is not None:
            sync_gas_reader = ls.Reader(self._node_read_transport())
        elif read_transport is None or (cfg.fast_read_secrets_file is not None or cfg.fast_read_endpoint_env is not None):
            sync_gas_reader = ls.Reader(ls.HttpTransport(cfg.read_rpc_url, ls.LIVE_ALLOWED_READ_HOSTS))
        elif isinstance(read_transport, ls.HttpTransport):
            sync_gas_reader = ls.Reader(ls.HttpTransport(read_transport.url, ls.LIVE_ALLOWED_READ_HOSTS, timeout=read_transport.timeout))
        elif hasattr(read_transport, "post"):
            class _SyncGasWorkerTransport:
                def __init__(self, target: Any) -> None:
                    self._target = target

                def post(self, payload: Dict[str, Any], timeout: Optional[float] = None) -> Any:
                    m = payload.get("method")
                    params = payload.get("params") or []
                    curr_post = getattr(self._target, "post", None)
                    fn = getattr(curr_post, "__func__", curr_post)
                    call_hook = False
                    if hasattr(fn, "__code__"):
                        c = fn.__code__
                        if "eth_gasPrice" in c.co_consts or "eth_gasPrice" in c.co_names or c.co_name == "<lambda>":
                            call_hook = True
                    if call_hook and curr_post is not None:
                        return curr_post(payload, timeout=timeout) if timeout is not None else curr_post(payload)
                    if hasattr(self._target, "calls"):
                        self._target.calls.append({"method": m, "params": params})
                    if m == "eth_gasPrice" and hasattr(self._target, "gas_price"):
                        return ls.TransportResult(200, {"jsonrpc": "2.0", "id": payload.get("id", 1), "result": hex(self._target.gas_price)}, None)
                    if hasattr(self._target, "_ok"):
                        res = getattr(self._target, "gas_price", 0) if m == "eth_gasPrice" else 0
                        return self._target._ok(payload, hex(res))
                    return ls.TransportResult(200, {"jsonrpc": "2.0", "id": payload.get("id", 1), "result": "0x0"}, None)

            sync_gas_reader = ls.Reader(_SyncGasWorkerTransport(read_transport))
        else:
            sync_gas_reader = ls.Reader(self.budget)
        self._sync_gas_chain = ChainReader(sync_gas_reader)

        # signer / submitter (not in plain simulate mode)
        if cfg.mode in ("dry_sign", "refuse", "live"):
            self._build_signer_and_submitter(send_transport)
        # sender / target used for simulation
        self._setup_sim_target()
        # R20-ENGINE: an external order source has no tailer (the caller feeds process_order(); run() is unavailable)
        self.tailer: Optional[OrderTailer] = None if cfg.order_source == "external" else (tailer or OrderTailer(cfg.orders_path))  # type: ignore[arg-type]
        self._balance_cache: Optional[BalanceCache] = self._make_balance_cache(balance_transport) if cfg.balance_cache else None
        self._bg_gas_price_cache: Optional[GasPriceCache] = self._make_gas_price_cache(gas_price_transport) if cfg.gas_price_cache == "background" else None
        self._bg_anchor_refresher: Optional[HeadAnchorRefresher] = self._make_head_anchor_refresher(head_anchor_transport) if cfg.head_anchor_refresh == "background" else None
        if self._bg_anchor_refresher is not None and self.head_provider is None:
            self._bg_anchor_refresher = None
        if self._bg_anchor_refresher is not None:
            self._bg_anchor_refresher.start()
        self._journal_path = self.out_dir / "runner_orders.jsonl"
        self._sim_path = self.out_dir / "simulate.jsonl"
        self._events_path = self.out_dir / "runner_events.jsonl"
        self._fallback_exact_order_ids: Set[str] = set()
        self._fallback_large_excess_order_ids: Set[str] = set()
        self._gas_price_sync_refreshing: bool = False
        self._gas_price_sync_refresh_lock = threading.Lock()
        self._cur_order_id: Optional[str] = None
        self._last_gas_price_age_s: Optional[float] = None

    # ---- construction helpers ----
    def _node_read_transport(self) -> Any:
        """NODE PROVIDER: a NEW read transport (own session) on the private Nitro node: exactly the allow-listed RFC1918 host, http or https.
        It can never carry a send (HttpTransport.post refuses every send method on a non-sequencer host)."""
        cfg = self.cfg
        return ls.HttpTransport(cfg.node_read_http, frozenset({cfg.node_read_allow_host}), allow_rfc1918=True)

    def _setup_fast_read(self, fast_transport: Any) -> Any:
        """-> the rate-limited fast transport that becomes the ONE read transport. The URL exists only inside this
        function and the transport object (`_secret_url`); `fast_transport` (tests) replaces the HTTP part, the URL is
        validated either way."""
        cfg = self.cfg
        try:
            url = fast_read.load_fast_url(cfg.fast_read_secrets_file, cfg.fast_read_endpoint_env, self._env)
            secret, self.fast_host, self.fast_display = fast_read.validate_fast_endpoint(url, cfg.fast_read_host)
            self._redact_secrets = [x for x in (url, secret, urlparse(secret).path.strip("/")) if len(x) >= 8]
            inner = fast_transport if fast_transport is not None else fast_read.FastHttpTransport(url, cfg.fast_read_host)
        except fast_read.FastEndpointError as exc:  # never carries the URL
            raise ConfigError(f"fast read endpoint: {exc}") from None
        finally:
            url = ""  # noqa: F841 -- the secret is not kept in a local either
        self.fast_limiter = fast_read.RateLimitedTransport(
            inner, cfg.fast_read_max_rps, self.clock, burst=fast_read.FAST_PATH_BURST if self.fast_path else None)
        return self.fast_limiter

    def _make_balance_cache(self, balance_transport: Any) -> BalanceCache:
        """R20-ENGINE: the cache reads through its OWN transport instance -- never the executor's (no shared connection, no shared
        limiter, not counted in the executor's RPC budget) -- and always on the PUBLIC read RPC (`cfg.read_rpc_url`, host allow-listed,
        free), never on the paid fast endpoint. Its reads are capped per rolling hour (cfg.balance_refresh_max_per_hour)."""
        cfg = self.cfg
        if balance_transport is None:
            if cfg.node_read_http is not None:
                balance_transport = self._node_read_transport()
            else:
                balance_transport = ls.HttpTransport(cfg.read_rpc_url, ls.LIVE_ALLOWED_READ_HOSTS)
        assert self.eoa_address is not None  # refuse / live (validate_config) always have the signer
        return BalanceCache(ls.Reader(balance_transport), self.eoa_address, max_per_hour=cfg.balance_refresh_max_per_hour, clock=self.clock)

    def _provider_head(self) -> Optional[int]:
        """R20-ENGINE: the head provider's answer (noted into the highest head seen), or None -- no provider, it raised, or it gave
        something that is not a positive int. Never raises: a broken provider just means "ask the RPC"."""
        if self.head_provider is None:
            return None
        with self._anchor_lock:
            anchor, now = self._rpc_head_seen, self.clock.monotonic()
        refresher_error = (self._bg_anchor_refresher is not None and (not self._bg_anchor_refresher.is_alive() or self._bg_anchor_refresher.has_error))
        if refresher_error:
            if self.cfg.head_anchor_refresh == "background":
                self.m.head_anchor_fallback_sync += 1
            self.m.head_provider_fallbacks += 1
            return None
        if anchor is None or now - anchor[1] > PROVIDER_ANCHOR_MAX_AGE_S:
            if self.cfg.head_anchor_refresh == "background":
                self.m.head_anchor_fallback_sync += 1  # sync fallback for stale anchor
            self.m.head_provider_fallbacks += 1  # no fresh RPC-confirmed head to check the provider against: the RPC answers (and re-anchors)
            return None
        try:
            h = self.head_provider()
        except Exception:  # noqa: BLE001
            h = None
        if isinstance(h, bool) or not isinstance(h, int) or h <= 0:
            self.m.head_provider_fallbacks += 1
            return None
        if h > anchor[0] + PROVIDER_MAX_LEAD_BLOCKS + (now - anchor[1]) * PROVIDER_MAX_BLOCKS_PER_S:
            self.m.head_provider_rejected += 1  # implausibly far ahead of the chain: not noted, not used
            return None
        self._note_head(h, from_provider=True)
        return h

    def _make_head_anchor_refresher(self, head_anchor_transport: Any) -> HeadAnchorRefresher:
        cfg = self.cfg
        if head_anchor_transport is None:
            if cfg.node_read_http is not None:
                head_anchor_transport = self._node_read_transport()
            else:
                head_anchor_transport = ls.HttpTransport(cfg.read_rpc_url, ls.LIVE_ALLOWED_READ_HOSTS)
        return HeadAnchorRefresher(
            ls.Reader(head_anchor_transport),
            on_anchor=self._on_bg_anchor,
            refresh_interval_s=cfg.head_anchor_refresh_s,
            max_per_hour=getattr(cfg, "head_anchor_refresh_max_per_hour", 1000),
            clock=self.clock,
        )

    def _on_bg_anchor(self, bn: int, stamp: float) -> None:
        with self._anchor_lock:
            a = self._rpc_head_seen
            self._rpc_head_seen = (bn if a is None else max(bn, a[0]), stamp)
            if bn > self._max_head:
                self._max_head = bn
        self.notify_head(bn)

    def notify_head(self, h: Optional[int] = None) -> None:
        with self._head_cond:
            self._head_cond.notify_all()

    def _make_gas_price_cache(self, gas_price_transport: Any) -> GasPriceCache:
        """R20-SPEED-3 (F3): gasPrice cache reads through its OWN transport on the PUBLIC read RPC."""
        cfg = self.cfg
        if gas_price_transport is None:
            if cfg.node_read_http is not None:
                gas_price_transport = self._node_read_transport()
            else:
                gas_price_transport = ls.HttpTransport(cfg.read_rpc_url, ls.LIVE_ALLOWED_READ_HOSTS)
        return GasPriceCache(ls.Reader(gas_price_transport), refresh_interval_s=cfg.gas_price_refresh_s,
                             max_per_hour=cfg.gas_price_refresh_max_per_hour, clock=self.clock)

    def _head(self, need: Optional[int] = None) -> int:
        """The head every freshness-critical decision uses: the HIGHEST head ever seen (a load-balanced endpoint may answer
        a lower block than the previous read; the chain never goes backwards, so the max is the true lower bound).
        R20-ENGINE: with a head provider (the shadow's sequencer-feed head) it is asked FIRST and no RPC is made, unless it has no
        answer or its block is below `need` (the block this decision needs the head to have reached): then the RPC decides."""
        ph = self._provider_head()
        if ph is not None:
            if need is None or ph >= need:
                self.m.head_provider_used += 1
                return self._max_head
            self.m.head_provider_fallbacks += 1
        self._note_head(self.chain.block_number())
        return self._max_head

    def _read_block_number_with_retry(self) -> int:
        last: Optional[ls.RpcError] = None
        for attempt in range(ls.READ_RETRIES + 1):
            try:
                return self.chain.block_number()
            except ls.RpcError as ex:
                if getattr(ex, "kind", None) in ("refused", "malformed"):
                    raise
                last = ex
                if attempt < ls.READ_RETRIES:
                    self.clock.sleep(ls.READ_RETRY_SLEEP_S)
        assert last is not None
        raise last

    def _submitter_head(self) -> int:
        """R20-SPEED-3 (F2): Submitter head source method.
        Feed head preferred; anchors expired/implausible fall back to RPC.
        Returns highest head seen.
        Must recheck pre-charge margins if armed and nonce is local."""
        ph = self._provider_head()
        if ph is not None:
            self.m.submitter_head_from_provider += 1
            h = self._max_head
        else:
            self.m.submitter_head_rpc_fallback += 1
            self._note_head(self._read_block_number_with_retry())
            h = self._max_head

        guard = getattr(self, "_pre_charge", None)
        if guard is not None and guard._limits is not None and self.cfg.nonce_local:
            guard._recheck_margins()

        return h

    def _note_head(self, h: int, *, from_provider: bool = False) -> None:
        if h > self._max_head:
            self._max_head = h
        if self.head_provider is not None and not from_provider:  # R20-ENGINE: every RPC-sourced head re-anchors the provider's yardstick
            with self._anchor_lock:
                a = self._rpc_head_seen
                self._rpc_head_seen = (h if a is None else max(h, a[0]), self.clock.monotonic())
        self.notify_head(h)

    def _load_pins(self) -> BuildPins:
        try:
            return load_build_pins(self.cfg.build_dir, version=self.cfg.executor_version)
        except BuildPinError as exc:
            raise ConfigError(f"build pins: {exc}") from None

    def _resolve_eth_usd(self) -> float:
        if self.cfg.eth_usd is not None:
            if not (self.cfg.eth_usd > 0):
                raise ConfigError("--eth-usd must be > 0")
            self.eth_usd_source = "cli"
            return float(self.cfg.eth_usd)
        if self.cfg.orders_path is None:  # R20-ENGINE: an external order source has no orders file to take the price from
            raise ConfigError("no ETH/USD price: pass --eth-usd (there is no shadow orders file to take it from)")
        v = latest_eth_usd_from_orders(self.cfg.orders_path)
        if v is None:
            raise ConfigError(
                "no ETH/USD price: pass --eth-usd, or start the runner when the shadow orders file already holds "
                "an order carrying eth_price_usd_used (the price is taken from the shadow orders, not the chain)"
            )
        self.eth_usd_source = "shadow_orders_tail"
        return v

    def _build_signer_and_submitter(self, send_transport: Any) -> None:
        cfg = self.cfg
        executor = cfg.executor_address or self._placeholder_address()
        try:
            wl = load_pool_whitelist(cfg.pool_whitelist_path)  # type: ignore[arg-type]
        except (OSError, ValueError) as exc:
            raise ConfigError(f"pool whitelist: {exc}") from None
        tokens = set(self.plan_cfg_quote_tokens()) | self._tax_cache_tokens()
        try:
            self.signer = ExecutorSigner.from_key_file(
                str(cfg.key_file),
                executor_address=executor,
                allowed_tokens=sorted(tokens),
                allowed_pools=wl,
                max_amount_in_by_token=dict(self.limits.plan.max_amount_in_by_asset),
                clock=lambda: self.clock.utc_epoch(),
                executor_version=cfg.executor_version,
            )
        except (KeyFileError, ValueError) as exc:
            raise ConfigError(f"signer: {exc}") from None
        if cfg.mode == "live" and cfg.first_run:
            self._check_first_run_marker(executor)  # before the submitter creates any state file
        # the submitter reads through the SAME budgeted transport (dry_sign: no reads at all, see submit())
        self._pre_charge = _PreChargeGuard(self.budget, self)  # the submitter's reads go through it (see _PreChargeGuard)
        read_t = self._pre_charge if cfg.mode in ("refuse", "live") else None
        try:
            self.submitter = self._make_adapter(read_t, send_transport, cfg)
        except adapter.AdapterConfigError as exc:
            raise ConfigError(f"submitter: {exc}") from None
        self.presend_journal: Optional[Any] = None
        if cfg.mode == "live" and cfg.presend_durability == "journal":
            from tools.live.presend_journal import PresendJournal
            self.presend_journal = PresendJournal(self.state_root, clock=self.clock.utc_epoch)
            self.presend_journal.initialize()
        if cfg.mode == "live":
            sub = getattr(self.submitter, "_sub", self.submitter)
            self.ledger = ReceiptLedger(
                self.state_root / "ledger", self.governor,
                executor_address=executor,
                clock=self.clock.utc_epoch,
                executor_version=cfg.executor_version,
                presend_journal=self.presend_journal,
                submitter=sub,
            )
            if cfg.first_run:
                self.governor._persist_state()  # the state files must EXIST after the first run (a missing one is refused later)
                self._write_runner_state("canary")
                self._write_first_run_marker(executor)  # only now: the state was created successfully
        self._trace: Optional[Any] = None
        if cfg.latency_trace == "on" and cfg.order_source != "external":
            from tools.live import latency_trace
            self._trace = latency_trace.install(self)

    def set_late_log_tracker(self, tracker: Any) -> None:
        """send_raw 前检查只在经 Engine 注入 pre_send_hook 时生效"""
        self.late_log_tracker = tracker

    def set_hook_model_registry(self, registry: Any) -> None:
        """Injects V4 hook model registry into the live plan configuration."""
        self.plan_cfg = dataclasses.replace(self.plan_cfg, v4_hook_model_registry=registry)

    # ---- the external "first run done" marker ----
    def _marker_path(self, executor: str) -> Path:
        assert self.signer is not None
        return marker_path(self.cfg.first_run_marker_dir, self.signer.address, executor)

    def _check_first_run_marker(self, executor: str) -> None:
        assert self.signer is not None
        check_first_run_marker(self.cfg.first_run_marker_dir, self.signer.address, executor)

    def _write_first_run_marker(self, executor: str) -> None:
        assert self.signer is not None
        write_first_run_marker(self.cfg.first_run_marker_dir, self.signer.address, executor,
                               str(self.state_root), self.limits.source_sha256, self.clock.utc_epoch())

    # ---- state dir ----
    def _state_files(self) -> Dict[str, Path]:
        r = self.state_root
        return {"runner_state": r / "runner_state.json", "governor_state": r / "governor" / "governor_state.json",
                "submitter_state": r / "submitter_state.json"}

    def _prepare_state_root(self) -> Path:
        cfg = self.cfg
        if cfg.mode != "live":
            return Path(ls._ensure_private_dir(str(cfg.state_dir))) if cfg.state_dir else self.out_dir
        root = Path(str(cfg.state_dir))
        if cfg.first_run:
            if os.path.lexists(root) and any(True for _ in os.scandir(root)):
                raise ConfigError(
                    f"--first-run but the state dir {root} is not empty: this is not a first run. If a previous first run failed "
                    "midway and left a partial directory, see the RUNBOOK 'first run failed / state lost' for the manual cleanup steps"
                )
            return Path(ls._ensure_private_dir(str(root)))
        if not root.is_dir():
            raise ConfigError(f"state dir {root} does not exist: refusing to create fresh state (pass --first-run for the very first run)")
        self.state_root = root  # (used by _state_files)
        missing = [f"{k} ({p})" for k, p in self._state_files().items() if not os.path.lexists(p)]
        if missing:
            raise ConfigError(
                "state file(s) missing: " + "; ".join(missing) + " -- refusing to re-create state (that would reset the "
                "counters / replay protection). Restore them; --first-run is only for the very first run (partial state after a failed "
                "first run: see the RUNBOOK 'first run failed / state lost' manual steps)"
            )
        return Path(ls._ensure_private_dir(str(root)))

    def _read_runner_state(self) -> Optional[Dict[str, Any]]:
        try:
            with open(self._state_files()["runner_state"], "rb") as f:
                d = json.loads(f.read().decode("utf-8"))
        except (OSError, ValueError):
            return None
        return d if isinstance(d, dict) else None

    def _write_runner_state(self, stage: str) -> None:
        prev = self._read_runner_state() or {}
        hist = list(prev.get("history") or [])
        if prev.get("stage") != stage:
            hist.append({"stage": stage, "at_utc": self.clock.utc_epoch()})
        rec = {"schema": "runner-state/1", "stage": stage, "history": hist}
        path = self._state_files()["runner_state"]
        ls._write_private_file(str(path) + ".tmp", json.dumps(rec, indent=2, sort_keys=True), exclusive=False)
        os.replace(str(path) + ".tmp", path)

    def _make_adapter(self, read_t: Any, send_transport: Any, cfg: RunnerConfig) -> "adapter.SubmitAdapter":
        head_src = self._submitter_head if cfg.submitter_head_source == "provider" else None
        return adapter.SubmitAdapter(
            mode=cfg.mode, out_dir=str(self.out_dir / "submitter"),
            state_file=(str(self.state_root / "submitter_state.json") if cfg.mode == "live" else None),
            signer=self.signer, governor=self.governor,
            read_transport=read_t, send_transport=send_transport, clock=self.clock, env=self._env,
            kill_file=cfg.kill_file, max_spend_wei=cfg.max_spend_wei, sequencer_url=cfg.sequencer_url,
            read_rpc_url=cfg.read_rpc_url, receipt_timeout_s=cfg.receipt_timeout_s,
            i_understand_this_sends_real_transactions=cfg.i_understand_this_sends_real_transactions,
            nonce_source=("local" if cfg.nonce_local else "rpc"), on_before_send_raw=cfg.on_before_send_raw,
            head_source=head_src, pre_send_hook=self.pre_send_hook,
            send_keepalive=cfg.send_keepalive, send_idle_reconnect_s=cfg.send_idle_reconnect_s,
            send_keepalive_interval_s=cfg.send_keepalive_interval_s,
            send_keepalive_max_per_hour=cfg.send_keepalive_max_per_hour,
            send_uncertain_receipt_check_s=cfg.send_uncertain_receipt_check_s,
            dedupe_reserve_fsync=cfg.dedupe_reserve_fsync,
            receipt_poll_interval_s=cfg.receipt_poll_interval_s,
            spend_cap_settle_actual=cfg.spend_cap_settle_actual,
            presend_durability=cfg.presend_durability,
        )

    def plan_cfg_quote_tokens(self) -> List[str]:
        return [WETH_ADDR.lower(), USDG_ADDR.lower()]

    def _tax_cache_tokens(self) -> set:
        """Token addresses (first key segment) present in the tax cache: the signer's tokenBase whitelist is a
        SUPERSET net; the per-order tax gate in build_live_plan (fresh + exactly zero) is the real filter."""
        cache = self._load_tax_cache(force=True)
        return zero_tax_tokens(
            cache, now_utc=datetime.fromtimestamp(self.clock.utc_epoch(), tz=timezone.utc),
            ttl_seconds=self.plan_cfg.tax_ttl_seconds, tolerance_bps=self.plan_cfg.tax_tolerance_bps,
        )

    @staticmethod
    def _placeholder_address() -> str:
        import eth_utils  # noqa: local import

        from tools.exec_verify_candidates import TARGET_OVERRIDE_ADDR

        return eth_utils.to_checksum_address(TARGET_OVERRIDE_ADDR)

    def _setup_sim_target(self) -> None:
        from tools.exec0_verify_replay import OWNER_ADDR, owner_slot0_value, slot_hex

        cfg = self.cfg
        if self.signer is not None:
            self.sim_from = self.signer.address
        elif cfg.owner_address is not None:
            self.sim_from = cfg.owner_address
        else:
            self.sim_from = OWNER_ADDR  # placeholder owner for pure-override simulation
        self.sim_to = cfg.executor_address or self._placeholder_address()
        self.sim_override: Optional[Dict[str, Any]] = None
        if self.override_mode:
            self.sim_override = {
                self.sim_to: {
                    "code": "0x" + self.pins.runtime.hex(),
                    "stateDiff": {
                        slot_hex(0): owner_slot0_value(self.sim_from),  # owner (paused = false at offset 20)
                        slot_hex(1): slot_hex(1),  # _locked = _NOT_ENTERED
                    },
                }
            }
        self.eoa_address = self.signer.address if self.signer is not None else cfg.owner_address

    # ---- tax cache ----
    def _load_tax_cache(self, force: bool = False) -> Dict[str, Any]:
        import tools.rh_tax_probe_cache as tc

        p = self.cfg.tax_cache_path
        try:
            st = os.stat(p)
            sig: Optional[Tuple[int, int]] = (st.st_mtime_ns, st.st_size)
        except OSError:
            sig = None
        if force or self._tax_cache is None or sig != self._tax_sig:
            self._tax_cache = tc.load_cache(p)  # never raises; missing/corrupt -> empty (=> PLAN_TAX_UNKNOWN)
            self._tax_sig = sig
        return self._tax_cache

    # ---- events / journal ----
    def _scrub(self, text: str) -> str:
        """Defence in depth for the fast endpoint's key: whatever text reaches a file (an exception message from some
        library layer, say) never carries the URL or its key -- every occurrence becomes REDACTED."""
        for sec in self._redact_secrets:
            if sec in text:
                text = text.replace(sec, fast_read.REDACTED)
        return text

    def _append(self, path: Path, rec: Dict[str, Any]) -> None:
        line = self._scrub(json.dumps(rec, sort_keys=True, default=str)) + "\n"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            os.write(fd, line.encode())
            if hasattr(self, "durability") and Path(path).name in AUX_FILENAMES:
                self.durability.defer_or_fsync(fd, path)
            else:
                os.fsync(fd)
        finally:
            os.close(fd)

    def _event(self, kind: str, **kw: Any) -> None:
        self._append(self._events_path, {"ts": self.clock.utc_epoch(), "kind": kind, **kw})

    def _journal(self, order_id: str, outcome: str, **kw: Any) -> None:
        self._append(self._journal_path, {"ts": self.clock.utc_epoch(), "order_id": order_id, "outcome": outcome, **kw})

    # ---- stop control ----
    def request_stop(self, reason: str) -> None:
        if not self._stop:
            self._stop = True
            self.stop_reason = reason

    def _fault(self, reason: str) -> None:
        self.exit_code = EXIT_FAULT
        if getattr(self.cfg, "async_post_settlement", "off") != "on":
            self.request_stop(reason)
            return
        self._stop = True
        if self.stop_reason is None or self.stop_reason in ("max_orders_reached", "signal", "orders_exhausted", "clean_shutdown"):
            self.stop_reason = reason

    def _apply_durability_error(self) -> None:
        if getattr(self, "_durability_error", False) and self._stop:
            self.exit_code = EXIT_FAULT
        if getattr(self, "_durability_error", False) and not self._stop:
            self._fault("durability_flush_error")

    # ---- startup self-check ----
    def _check(self, name: str, ok: bool, detail: str = "", skipped: bool = False) -> None:
        self.startup_checks.append({"check": name, "ok": bool(ok), "skipped": bool(skipped), "detail": detail})
        if not ok:
            raise StartupCheckFailed(f"{name}: {detail}")

    def startup(self) -> None:
        cfg = self.cfg
        self._check("kill_file_absent", not kill_file_present(cfg.kill_file), f"kill file {cfg.kill_file} (present, unreadable, or its directory is missing)")
        # R20-PRESEND-JOURNAL: Fail-closed on uncompleted intents in strict mode
        sr = getattr(self, "state_root", None)
        pj_check = getattr(self, "presend_journal", None)
        if pj_check is None and sr is not None and (sr / "presend_intent.jsonl").is_file():
            from tools.live.presend_journal import PresendJournal
            pj_check = PresendJournal(sr, clock=self.clock.utc_epoch)
        if pj_check is not None and getattr(self, "cfg", None) is not None:
            unc = pj_check.load_uncompleted_intents()
            if cfg.presend_durability != "journal" and unc:
                self._check(
                    "no_uncompleted_presend_intents",
                    False,
                    f"found {len(unc)} uncompleted presend intent(s) in {pj_check.path}. "
                    f"Refusing startup in {cfg.presend_durability} mode: switch to --presend-durability journal to recover, "
                    "or run 'python -m tools.live.presend_journal --mark-aborted <order_id> --confirm-nonce-unused' "
                    "if nonce was unused on-chain.",
                )
        cache = self._load_tax_cache(force=True)
        self._check("tax_cache_present", bool(cfg.tax_cache_path.is_file() and (cache.get("tax_results") or {})),
                    f"{cfg.tax_cache_path} has {len(cache.get('tax_results') or {})} entries")
        if self.signer is not None:
            self._check("signer_loaded", True, f"signer address {self.signer.address}")
        if cfg.mode == "live":
            refusal = self.submitter.require_keys()  # type: ignore[union-attr]
            self._check("live_keys", refusal is None, refusal or "all four keys turned")
        try:
            cid = self.chain.chain_id()
        except ls.RpcError as exc:
            self._check("chain_id", False, f"read failed: {exc}")
        self._check("chain_id", cid == CHAIN_ID, f"eth_chainId={cid}, expected {CHAIN_ID}")
        if cfg.node_read_http is not None:
            # NODE PROVIDER self-check: the node's chain id is the live chain's and its head is within --node-max-lag-blocks of the OFFICIAL read RPC
            from tools.live.node_provider import OFFICIAL_READ_RPC_URL, NodeStartupCheckFailed, check_node_startup
            official_transport = self._official_startup_transport
            if official_transport is None:
                official_transport = ls.HttpTransport(OFFICIAL_READ_RPC_URL, ls.LIVE_ALLOWED_READ_HOSTS)
            try:
                node_bn, official_bn = check_node_startup(self.chain.reader, ls.Reader(official_transport), max_lag_blocks=cfg.node_max_lag_blocks)
            except NodeStartupCheckFailed as exc:
                self._check("node_startup_sync", False, str(exc))
            except ls.RpcError as exc:
                self._check("node_startup_sync", False, f"node / official read failed: {exc}")
            self._check("node_startup_sync", True, f"node_block={node_bn}, official_block={official_bn}")
        if self.signer is not None:
            # deadline / timestampMax are computed from the LOCAL clock but enforced against the chain's time
            try:
                block_ts = self.chain.latest_block_timestamp()
            except ls.RpcError as exc:
                self._check("clock_skew", False, f"read failed: {exc}")
            skew = self.clock.utc_epoch() - block_ts  # > 0: the local clock is AHEAD of the chain, < 0: BEHIND
            self._check("clock_skew", -cfg.max_clock_behind_s <= skew <= cfg.max_clock_ahead_s,
                        f"local clock - latest block timestamp = {skew:+.2f} s (allowed: at most {cfg.max_clock_behind_s} s behind, "
                        f"{cfg.max_clock_ahead_s} s ahead)")
        if self.ledger is not None:
            if cfg.presend_durability == "journal":
                self._recover_presend_journal()
            self._reconcile_in_flight()  # book any receipt that arrived while we were down, BEFORE the halt check
            if cfg.presend_durability == "journal":
                self._finish_presend_recovery()
            # ... and only THEN let the Governor expire stale reservations (it was loaded with the expiry off)
            self.governor.config = self._gov_cfg
            self.governor.expire_stale_reservations()
        if self.submitter is not None:
            self._check("submitter_not_halted", self.submitter.halted is None,
                        f"submitter halted: {self.submitter.halted} -- inspect {self.submitter.state_path}")
        if cfg.mode == "live":
            self._check_state_and_stage()
        if self.override_mode:
            why = "state-override mode (no --executor-address): runtime bytecode injected via eth_call state override"
            for nm in ("executor_code_hash", "owner_is_signer", "not_paused"):
                self._check(nm, True, "SKIPPED: " + why, skipped=True)
        else:
            try:
                got = self.chain.code_sha256(self.sim_to)
                self._check("executor_code_hash", got == self.pins.runtime_sha256,
                            f"eth_getCode sha256={got}, pinned runtime sha256={self.pins.runtime_sha256} (BUILD_INFO.json)")
                owner = self.chain.view_address(self.sim_to, OWNER_SELECTOR)
                self._check("owner_is_signer", owner.lower() == str(self.sim_from).lower(),
                            f"owner()={owner}, sender={self.sim_from}")
                paused = self.chain.view_bool(self.sim_to, PAUSED_SELECTOR)
                self._check("not_paused", paused is False, f"paused()={paused}")
            except ls.RpcError as exc:
                self._check("executor_onchain_checks", False, f"read failed: {exc}")
        if self.eoa_address is not None:
            try:
                bal = self.chain.balance(self.eoa_address)
            except ls.RpcError as exc:
                self._check("eoa_balance", False, f"read failed: {exc}")
            floor = self.gov_floor_wei
            self._check("eoa_balance_above_floor", bal > floor if floor > 0 else True, f"balance {bal} wei, floor {floor} wei")
            if cfg.mode == "live":
                self._check("max_spend_within_balance", cfg.max_spend_wei <= bal,
                            f"--max-spend-wei {cfg.max_spend_wei} must not exceed the EOA balance {bal} wei")
            self._eoa_balance = bal
        else:
            self._eoa_balance = None
            self._check("eoa_balance_above_floor", True, "SKIPPED: no EOA address known in this simulate run "
                        "(pass --owner-address or --key-file to check it)", skipped=True)
        if self.signer is not None:
            try:
                self._nonce = self.chain.nonce(self.signer.address, "pending")
            except ls.RpcError as exc:
                self._check("nonce", False, f"read failed: {exc}")
            self._check("nonce", True, f"pending nonce {self._nonce}")
        if self._balance_cache is not None:
            # R20-ENGINE: prime the cache through its own transport (no cache value => no trading), then start the background polling
            primed = self._balance_cache.refresh()
            self._check("balance_cache_primed", primed is not None,
                        f"first read through the cache's own transport {'ok: ' + str(primed) + ' wei' if primed is not None else 'FAILED'}")
            self._balance_cache.start()
        if self._bg_gas_price_cache is not None:
            primed_gp = self._bg_gas_price_cache.refresh()
            self._check("gas_price_cache_primed", primed_gp is not None and primed_gp > 0,
                        f"first gasPrice read through cache transport {'ok: ' + str(primed_gp) if primed_gp is not None else 'FAILED'}")
            self._bg_gas_price_cache.start()

    def _check_state_and_stage(self) -> None:
        """live only: the persisted state must be self-consistent, and the stage may only move canary -> window."""
        cfg = self.cfg
        assert self.submitter is not None
        n_sent, total = self.submitter.n_sent, self.governor.state.orders_total
        self._check("submitter_sent_le_governor_orders", n_sent <= total,
                    f"submitter n_sent={n_sent} > governor orders_total={total}: the Governor state lost orders (restored from "
                    "an older backup, or edited) -- the stage budget can no longer be trusted")
        saved = self._read_runner_state()
        self._check("runner_state_present", saved is not None and saved.get("stage") in STAGES,
                    f"{self._state_files()['runner_state']} missing or unreadable")
        prev = str(saved.get("stage"))  # type: ignore[union-attr]
        if prev == "window" and cfg.stage == "canary":
            self._check("stage_transition", False, "the state is already in stage window: no rollback to canary")
        if prev == "canary" and cfg.stage == "window":
            cap = read_stage_cap(cfg.limits_file, "canary") or 1
            done = n_sent >= cap and not self.submitter.in_flight and not (self.ledger.in_flight() if self.ledger else [])
            self._check("stage_transition", done,
                        f"stage window needs the canary budget used up and settled (n_sent={n_sent}, canary max_orders_total={cap}, "
                        f"in-flight={bool(self.submitter.in_flight)})")
            self._write_runner_state("window")
        self._check("stage_transition", True, f"stage {prev} -> {cfg.stage}")

    def _reconcile_in_flight(self) -> None:
        """Previous run left orders in flight. Everything is read-only except the booking of what a receipt proves:
          * ledger entries with a tx hash: look the receipt up once; found -> booked through the ledger;
          * the submitter's own persisted in_flight record (it may exist without a ledger binding, e.g. a crash right
            after the broadcast): bind its tx hash into the ledger, ask for the receipt, and if it is there book it and
            free the submitter's in-flight slot (automatic recovery);
          * a ledger reservation that never reached the charge (no tx hash, not in the submitter's replay marks): free it.
        Whatever remains blocks startup (no_unresolved_in_flight): a human must look (RUNBOOK 'unresolved in-flight')."""
        assert self.ledger is not None and self.submitter is not None
        tok = self._token_usd(self.eth_usd_start)
        inf = self.submitter.in_flight
        if inf:
            oid, txh = str(inf.get("order_id")), str(inf.get("tx_hash"))
            entry = self.ledger.get(oid)
            if entry is not None and entry.get("state") == "reserved":
                try:
                    self.ledger.bind_tx(oid, txh, int(inf.get("nonce")))
                except (LedgerError, LedgerCorrupt, TypeError, ValueError) as exc:
                    self._event("startup_bind_failed", order_id=oid, tx_hash=txh, error=str(exc)[:200])
            try:
                parsed = self.submitter.poll_receipt(0.0)
            except adapter.HaltError:
                parsed = None
            if parsed is not None:
                if entry is not None:
                    self.ledger.settle_from_receipt(parsed["raw"], eth_usd=self.eth_usd_start, token_usd=tok)
                    self._event("startup_recovered_submitter_in_flight", order_id=oid, tx_hash=txh)
                if self.cfg.spend_cap_settle_actual == "on":
                    settle_info = parsed.get("spend_settled")
                    if settle_info:
                        self._journal(
                            oid,
                            "spend_settled",
                            worst=settle_info["worst"],
                            actual=settle_info["actual"],
                            spent_upper_after=settle_info["spent_upper_after"],
                        )
                if self.submitter.release_start_halt():  # receipt booked + slot freed: the only halt this recovery may lift
                    self._event("startup_released_start_halt", order_id=oid)
        for e in self.ledger.in_flight():
            txh = e.get("tx_hash")
            booked = False
            if txh:
                try:
                    raw = self.chain.reader.call("eth_getTransactionReceipt", [txh])
                except ls.RpcError:
                    raw = None
                if isinstance(raw, dict):
                    self.ledger.settle_from_receipt(raw, eth_usd=self.eth_usd_start, token_usd=tok)
                    booked = True
            elif e.get("order_id") not in self.submitter.seen_order_ids and self.submitter.in_flight is None:
                # reserved by the runner, never charged by the submitter: nothing is on chain
                self.governor.release_reservation(e["order_id"])
                self.ledger.sync_with_governor()
                self._event("startup_released_uncharged_reservation", order_id=e["order_id"])
                continue
            self._event("startup_in_flight", order_id=e["order_id"], tx_hash=txh, booked_from_receipt=booked)
            if not booked:
                self.unresolved.append({"order_id": e["order_id"], "tx_hash": txh, "state": e.get("state")})
        left = self.ledger.in_flight()
        self._check("no_unresolved_in_flight", not left and self.submitter.in_flight is None,
                    f"{len(left)} unresolved in-flight order(s) in the ledger; submitter in_flight={self.submitter.in_flight}")

    def _recover_presend_journal(self) -> None:
        """R20-PRESEND-JOURNAL: Reconstruct Governor reservation, Submitter in_flight / spent_upper,
        and Ledger registration for any uncompleted intent before reconciling in-flight transactions."""
        pj = self.presend_journal or (getattr(self.submitter, "presend_journal", None) if self.submitter else None)
        if pj is None:
            return
        sub = getattr(self.submitter, "_sub", self.submitter)
        recovered = pj.recover(self.governor, sub, self.ledger)
        for oid in recovered:
            self._event("presend_journal_recovered", order_id=oid)
        self._presend_recovered_ids = list(recovered)

    def _finish_presend_recovery(self) -> None:
        """After in-flight reconciliation, mark any recovered order whose receipt has settled as completed."""
        pj = self.presend_journal or (getattr(self.submitter, "presend_journal", None) if self.submitter else None)
        if pj is None:
            return
        for oid in getattr(self, "_presend_recovered_ids", []):
            entry = self.ledger.get(oid) if self.ledger else None
            if self.governor is not None and hasattr(self.governor, "_persist_state"):
                self.governor._persist_state()
            if entry and entry.get("state") == "settled":
                pj.record_completed(oid, entry.get("tx_hash"), fsync=True)

    @staticmethod
    def _token_usd(eth_usd: float) -> Dict[str, Tuple[int, float]]:
        return {WETH_ADDR.lower(): (18, float(eth_usd)), USDG_ADDR.lower(): (6, STABLE_USD)}

    def _trigger_sync_gas_price_refresh_async(self) -> bool:
        with self._gas_price_sync_refresh_lock:
            if self._gas_price_sync_refreshing or self.stopped:
                return False
            self._gas_price_sync_refreshing = True

        def _worker() -> None:
            try:
                t_req = self.clock.monotonic()
                gp = self._sync_gas_chain.gas_price()
                if gp is None or gp <= 0:
                    raise ValueError("non-positive gasPrice")
                with self._gas_price_sync_refresh_lock:
                    if self._gas_price_cache is None or t_req > self._gas_price_cache[0]:
                        now = t_req
                        self._gas_price_cache = (now, gp)
            except Exception:
                pass
            finally:
                with self._gas_price_sync_refresh_lock:
                    self._gas_price_sync_refreshing = False

        t = threading.Thread(target=_worker, name="gas-price-sync-async-refresh", daemon=True)
        t.start()
        return True

    def _record_trace_gas_price_age(self, age: float) -> None:
        self._last_gas_price_age_s = float(age)
        trace = getattr(self, "_trace", None)
        if trace is not None:
            try:
                trace.mark_gas_price(age, order_id=self._cur_order_id)
            except Exception:
                pass

    # ---- RPC helpers ----
    def _gas_price(self) -> int:
        stale_ok_s = self.cfg.gas_price_stale_ok_s
        if self.cfg.gas_price_cache == "background" and self._bg_gas_price_cache is not None:
            val, age = self._bg_gas_price_cache.get_gas_price_with_age()
            if val is not None and isinstance(val, int) and val > 0 and age is not None:
                if age < GAS_PRICE_TTL_S:
                    self.m.gas_price_cache_hits += 1
                    self._record_trace_gas_price_age(age)
                    return val
                elif stale_ok_s > 0 and age <= stale_ok_s:
                    self.m.gas_price_stale_served += 1
                    self._bg_gas_price_cache.trigger_refresh_async()
                    self._record_trace_gas_price_age(age)
                    return val
            self.m.gas_price_cache_stale_fallbacks += 1
            if stale_ok_s > 0:
                self.m.gas_price_sync_fallback += 1

        now = self.clock.monotonic()
        if self._gas_price_cache is not None:
            c_age = now - self._gas_price_cache[0]
            if c_age < GAS_PRICE_TTL_S:
                self._record_trace_gas_price_age(c_age)
                return self._gas_price_cache[1]
            elif stale_ok_s > 0 and c_age <= stale_ok_s:
                self.m.gas_price_stale_served += 1
                self._trigger_sync_gas_price_refresh_async()
                self._record_trace_gas_price_age(c_age)
                return self._gas_price_cache[1]

        if stale_ok_s > 0 and (self.cfg.gas_price_cache != "background" or self._bg_gas_price_cache is None):
            self.m.gas_price_sync_fallback += 1
        gp = self.chain.gas_price()
        self._gas_price_cache = (self.clock.monotonic(), gp)
        self._record_trace_gas_price_age(0.0)
        return gp

    def _build_plan(self, order: Mapping[str, Any], quote_block: Optional[int], head: int, gas_price: int, eth_usd: float,
                    quote_usd: float) -> Any:
        """build_live_plan from max(N, head) at the current time (maxBlockNumber and deadline are re-derived)."""
        now = self.clock.utc_epoch()
        plan_cfg = dataclasses.replace(self.plan_cfg, tax_cache=self._load_tax_cache())
        pr = build_live_plan(
            order, l2_head_block=plan_base_block(quote_block, head), now_unix=int(now), gas_price_wei=gas_price, eth_usd=eth_usd,
            quote_token_usd=quote_usd, cfg=plan_cfg, tax_now_unix=now,
        )
        oid = order_id_for(order) if order else ""
        if getattr(pr, "v2_guard_band_fallback_exact", False):
            if oid not in self._fallback_exact_order_ids:
                self._fallback_exact_order_ids.add(oid)
                self.m.v2_guard_band_fallback_exact += 1
        if getattr(pr, "v2_guard_band_fallback_large_excess", False):
            if oid not in self._fallback_large_excess_order_ids:
                self._fallback_large_excess_order_ids.add(oid)
                self.m.v2_guard_band_fallback_large_excess += 1
        return pr

    def _calls_needed(self) -> int:
        if self.fast_path:
            return CALLS_PER_ORDER_FAST[self.cfg.mode] + (4 if (self.cfg.mode == "refuse" and self.cfg.v2_guard_replaces_gate) else 0) + (LIVE_RECEIPT_CALL_ALLOWANCE if self.cfg.mode == "live" else 0)
        n = CALLS_PER_ORDER[self.cfg.mode] + (1 if self.cfg.also_latest else 0)
        return n + (LIVE_RECEIPT_CALL_ALLOWANCE if self.cfg.mode == "live" else 0)

    def _await_head(self, quote_block: Optional[int], head: int, expires_epoch: Optional[float] = None) -> Tuple[int, float, bool]:
        """P0-a: the simulation (and a live send) must see the swap that created the gap, i.e. the public RPC head
        must have reached the quote block N. Polls eth_blockNumber every `head_poll_ms` for at most
        `max_head_wait_ms`; never past what the RPC budget still has to cover for the rest of the order.
        `expires_epoch` (R20-LIVE-SPEED): the wall-clock time after which the order is too old (detected_at +
        --max-order-age-ms); the wait is abandoned the moment it passes (`self._head_wait_expired` is set).
        Returns (head, waited_ms, reached)."""
        self._head_wait_expired = False
        if quote_block is None or head >= quote_block:
            return head, 0.0, True
        if self.head_provider is not None:  # R20-ENGINE: the feed head may have reached N meanwhile: no RPC, no wait
            ph = self._provider_head()
            if ph is not None and self._max_head >= quote_block:
                self.m.head_provider_used += 1
                return self._max_head, 0.0, True
        if self.cfg.await_head_mode == "event" and self.cfg.v2_guard_replaces_gate:
            t0 = self.clock.monotonic()
            limit_s = self.cfg.max_head_wait_ms / 1000.0
            with self._head_cond:
                poll_s = self.cfg.head_poll_ms / 1000.0
            keep = self._calls_needed() - 2
            signaled = False
            while True:
                if not signaled:
                    if self.head_provider is not None:
                        ph = self._provider_head()
                        if ph is not None and int(self._max_head) >= quote_block:
                            self.m.head_provider_used += 1
                            return self._max_head, (self.clock.monotonic() - t0) * 1000.0, True
                    if self._max_head >= quote_block:
                        return self._max_head, (self.clock.monotonic() - t0) * 1000.0, True
                signaled = False
                waited = self.clock.monotonic() - t0
                if (limit_s - waited < 1e-6) or (self.budget.remaining - 1 < keep):
                    break
                if expires_epoch is not None and self.clock.utc_epoch() > expires_epoch:
                    self._head_wait_expired = True
                    break
                step = min(poll_s, limit_s - waited)
                if expires_epoch is not None:
                    rem_exp = expires_epoch - self.clock.utc_epoch()
                    if rem_exp <= 1e-6:
                        self._head_wait_expired = True
                        break
                    step = min(step, rem_exp)
                # (removed: isinstance(self.clock, ls.SimClock) test-only branch)
                with self._head_cond:
                    signaled = self._head_cond.wait(timeout=step)
                if expires_epoch is not None and self.clock.utc_epoch() > expires_epoch:
                    self._head_wait_expired = True
                    break
                if self.head_provider is not None:
                    ph = self._provider_head()
                    if ph is not None and int(self._max_head) >= quote_block:
                        self.m.head_provider_used += 1
                        return self._max_head, (self.clock.monotonic() - t0) * 1000.0, True
                if self._max_head >= quote_block:
                    return self._max_head, (self.clock.monotonic() - t0) * 1000.0, True
                if signaled:
                    continue
                try:
                    head = self._head(need=quote_block)
                except ls.RpcError:
                    self.m.rpc_errors += 1
                    break
                if head >= quote_block:
                    return head, (self.clock.monotonic() - t0) * 1000.0, True
            return self._max_head, (self.clock.monotonic() - t0) * 1000.0, False
        t0 = self.clock.monotonic()
        limit_s = self.cfg.max_head_wait_ms / 1000.0
        poll_s = self.cfg.head_poll_ms / 1000.0
        keep = self._calls_needed() - 2  # the head read and the gas-price read that got us here are already spent
        while True:
            waited = self.clock.monotonic() - t0
            if limit_s - waited < 1e-6 or self.budget.remaining - 1 < keep:  # (epsilon: float clocks never hit the limit exactly)
                break
            if expires_epoch is not None and self.clock.utc_epoch() > expires_epoch:
                self._head_wait_expired = True  # too old to be worth a single further RPC
                break
            self.clock.sleep(min(poll_s, limit_s - waited))
            try:
                head = self._head(need=quote_block)
            except ls.RpcError:
                self.m.rpc_errors += 1
                break
            if head >= quote_block:
                return head, (self.clock.monotonic() - t0) * 1000.0, True
        return head, (self.clock.monotonic() - t0) * 1000.0, False

    # ---- queue policy ----
    def _order_ts(self, order: Mapping[str, Any]) -> Optional[float]:
        """The order's detection timestamp (epoch s, --age-field, falling back to `detected_at` for the default field);
        None when missing / garbled (such an order is dropped as freshness_age_unknown, fail closed)."""
        raw_ts = order.get(self.cfg.age_field)
        if raw_ts is None and self.cfg.age_field == "detected_at_utc":
            raw_ts = order.get("detected_at")
        if isinstance(raw_ts, bool) or not isinstance(raw_ts, (int, float)) or not (raw_ts > 0):
            return None
        return float(raw_ts)

    def _pick_orders(self, recs: List[Dict[str, Any]]) -> List[Tuple[Dict[str, Any], int]]:
        """Orders to process out of ONE poll batch (everything appended since the previous poll), as (order, backlog).
        fifo: all of them in arrival order, `backlog` = rows still waiting behind. newest: the order with the newest
        timestamp (ties: the later line) is the ONLY one worked on; every other timestamped order of the batch is
        skipped_superseded WITHOUT any RPC. Rows without a usable timestamp are not 'processable': they are passed on
        (process_order drops them as freshness_age_unknown, no RPC) and are never counted as superseded."""
        if self.cfg.queue_policy == "fifo":
            return [(rec, len(recs) - pos - 1) for pos, rec in enumerate(recs)]
        stamped = [(self._order_ts(rec), pos) for pos, rec in enumerate(recs)]
        valid = [(ts, pos) for ts, pos in stamped if ts is not None]
        out: List[Tuple[Dict[str, Any], int]] = [(recs[pos], 0) for ts, pos in stamped if ts is None]
        if not valid:
            return out
        _best_ts, best_pos = max(valid)  # newest timestamp; equal timestamps -> the later line
        winner = recs[best_pos]
        winner_id = order_id_for(winner)
        superseded = 0
        for ts, pos in valid:
            if pos == best_pos:
                continue
            loser = recs[pos]
            oid = order_id_for(loser)
            self.m.orders_seen += 1
            self.m.skipped_superseded += 1
            superseded += 1
            self._seen_ids.add(oid)
            self._journal(oid, "skipped_superseded", superseded_by=winner_id)
            if self.late_log_tracker and getattr(self.late_log_tracker, "enabled", False):
                self.late_log_tracker.mark_completed(oid, invalidated=False)
        self.m.superseded_per_pick.append(float(superseded))
        out.append((winner, 0))
        return out

    # ---- one order ----
    def process_order(self, order: Dict[str, Any], observed_mono: Optional[float] = None, backlog: int = 0) -> None:
        """One order, start to finish (the fast-path read counter wraps the whole thing; see _process_order_limited)."""
        if getattr(self, "_durability_error", False):
            self._apply_durability_error()
            if self.late_log_tracker and getattr(self.late_log_tracker, "enabled", False):
                self.late_log_tracker.mark_completed(order_id_for(order), invalidated=False)
            return
        self._fp_reads0 = self._fp_reads_end = None
        trace = getattr(self, "_trace", None)
        oid = order_id_for(order) if trace is not None and self.cfg.order_source != "external" else None
        if trace is not None and oid is not None:
            try:
                trace.mark_dequeued(oid, order)
            except Exception:
                trace.write_errors += 1
        try:
            self._process_order_limited(order, observed_mono, backlog)
        finally:
            if trace is not None and oid is not None:
                try:
                    trace.mark_process_return(oid)
                except Exception:
                    trace.write_errors += 1
            if self._fp_reads0 is not None:
                end = self._fp_reads_end if self._fp_reads_end is not None else self.budget.calls
                self.m.fp_reads_per_order.append(float(end - self._fp_reads0))
            self._fp_reads0 = self._fp_reads_end = None
            if hasattr(self, "durability"):
                self.durability.flush()
            self._apply_durability_error()
            if self.late_log_tracker and self.late_log_tracker.enabled:
                self.late_log_tracker.mark_completed(order_id_for(order), invalidated=False)

    def _process_order_limited(self, order: Dict[str, Any], observed_mono: Optional[float] = None, backlog: int = 0) -> None:
        """One order, start to finish. With the fast read endpoint on, the rate limiter is IMPATIENT for the whole order
        up to the charge (evaluation, signing, the submitter's pre-charge reads): a call that is rate limited / backed off
        skips the whole order (skipped_fast_rate_limited; nothing is charged yet, no fallback to the public RPC). It is
        patient only while a SENT tx's receipt is awaited (see _await_receipt) and at startup."""
        lim = self.fast_limiter
        if lim is None:
            return self._process_order(order, observed_mono, backlog)
        lim.patient = False
        self._awaiting_receipt = False
        try:
            self._process_order(order, observed_mono, backlog)
        except fast_read.FastRateLimited:
            if self._awaiting_receipt:
                raise  # the tx is out: never "skip" the order -- the run() handler stops fail-closed
            self.m.skipped_fast_rate_limited += 1
            self._journal(order_id_for(order), "skipped_fast_rate_limited")
        finally:
            lim.patient = True
            self._awaiting_receipt = False

    def _process_order(self, order: Dict[str, Any], observed_mono: Optional[float] = None, backlog: int = 0) -> None:
        m = self.m
        cfg = self.cfg
        m.orders_seen += 1
        observed = self.clock.monotonic() if observed_mono is None else observed_mono
        oid = order_id_for(order)
        self._cur_order_id = oid
        if oid in self._seen_ids:
            m.duplicates += 1
            return
        self._seen_ids.add(oid)

        # 1. freshness (fail closed on a missing/garbled timestamp)
        raw_ts = self._order_ts(order)
        if raw_ts is None:
            m.dropped_age_unknown += 1
            self._journal(oid, "dropped_age_unknown")
            return
        age_ms = (self.clock.utc_epoch() - float(raw_ts)) * 1000.0
        # queue_backlog: the runner handles orders one at a time (and may wait for the head), so a burst piles up
        m.backlog_rows.append(float(backlog))
        m.detect_to_start_ms.append(age_ms)
        m.observe_to_start_ms.append((self.clock.monotonic() - observed) * 1000.0)
        if age_ms > cfg.max_order_age_ms:
            m.stale_age_ms.append(age_ms)
            m.dropped_stale += 1
            self._journal(oid, "dropped_stale", age_ms=round(age_ms, 1))
            return
        if self.cfg.max_orders is not None:
            # live: the cap is on orders actually SENT (a rejected/reverting order must not eat the budget);
            # rehearsal modes: on orders processed (it doubles as an RPC-use bound).
            used = m.sent if cfg.mode == "live" else m.orders_processed
            if used >= self.cfg.max_orders:
                self.request_stop("max_orders_reached")
                return
        if self.budget.remaining < self._calls_needed():
            m.skipped_rpc_budget += 1
            self._journal(oid, "skipped_rpc_budget", remaining=self.budget.remaining)
            self.request_stop("rpc_budget_exhausted")
            return
        if kill_file_present(cfg.kill_file):
            self._journal(oid, "kill_file")
            self.request_stop("kill_file_present")
            return
        if self.submitter is not None and self.submitter.in_flight is not None:
            self._journal(oid, "in_flight_unresolved")
            self._fault("in_flight_unresolved")
            return
        m.orders_processed += 1
        m.processed_detect_to_start_ms.append(age_ms)
        fp = self.fast_path
        if fp:
            m.fp_orders += 1
            self._fp_reads0 = self.budget.calls

        # 2. chain inputs
        try:
            if fp:
                # --live-fast-path: eth_blockNumber only while the highest head seen is still below N (or nothing was ever seen);
                # the gas price comes from the 2 s cache (_gas_price)
                qb0 = quote_block_of(order)
                head = self._max_head
                if head <= 0 or (qb0 is not None and head < qb0):
                    head = self._head(need=qb0)
            else:
                head = self._head()
            gas_price = self._gas_price()
        except ls.RpcError as exc:
            m.rpc_errors += 1
            m.rej_other["rpc_error_inputs"] += 1
            self._journal(oid, "rpc_error_inputs", error=str(exc)[:200])
            return
        eth_usd = order.get("eth_price_usd_used")
        if not isinstance(eth_usd, (int, float)) or isinstance(eth_usd, bool) or not (eth_usd > 0):
            m.rej_other["eth_price_missing"] += 1
            self._journal(oid, "eth_price_missing")
            return
        drift = abs(float(eth_usd) / self.eth_usd_start - 1.0)
        if drift > cfg.eth_usd_drift_max:
            # the WETH borrow cap was converted at the startup price; do not trade far from it
            m.rej_other["eth_price_drift"] += 1
            self._journal(oid, "eth_price_drift", eth_usd=eth_usd, eth_usd_start=self.eth_usd_start)
            return

        quote_block = quote_block_of(order)
        if quote_block is None and cfg.mode == "live":
            m.rej_other["quote_block_unknown"] += 1  # cannot prove the RPC state contains the signal: fail closed
            self._journal(oid, "quote_block_unknown")
            return
        head_first = head
        head_lag = None if quote_block is None else quote_block - head_first
        if head_lag is not None:
            m.head_lag_blocks.append(float(head_lag))

        # 3. plan. maxBlockNumber is measured from max(N, public-RPC head) -- see plan_base_block
        plan_arb = order.get("arb_plan") or {}
        quote_tok = str(plan_arb.get("tokenQuote", "")).lower()
        quote_usd = float(eth_usd) if quote_tok == WETH_ADDR.lower() else STABLE_USD
        pr = self._build_plan(order, quote_block, head, gas_price, float(eth_usd), quote_usd)
        if not pr.ok:
            m.rej_plan[pr.reject_code] += 1
            self._journal(oid, "rejected_plan", code=pr.reject_code, detail=pr.reject_detail[:200])
            return
        plan = pr.plan
        assert plan is not None

        # 3b. the public RPC head must have reached N before anything is simulated (or sent)
        head, wait_ms, reached = self._await_head(quote_block, head, float(raw_ts) + cfg.max_order_age_ms / 1000.0)
        if quote_block is not None:
            m.head_wait_ms.append(wait_ms)
        if not reached and self._head_wait_expired:
            # R20-LIVE-SPEED: aged out while waiting for the head -> drop at once (same class as freshness_stale)
            age_now = (self.clock.utc_epoch() - float(raw_ts)) * 1000.0
            m.stale_age_ms.append(age_now)
            m.dropped_stale += 1
            m.dropped_stale_head_wait += 1
            self._journal(oid, "dropped_stale", age_ms=round(age_now, 1), stage="head_wait")
            return
        if not reached:
            m.skipped_head_lag += 1
            self._journal(oid, "skipped_head_lag", quote_block=quote_block, head=head, head_first=head_first,
                          head_lag_blocks=head_lag, wait_ms=round(wait_ms, 1), max_head_wait_ms=cfg.max_head_wait_ms)
            return
        # 3c. the wait changed the head and used up time: rebuild from max(N, newest head) so maxBlockNumber and the
        # deadline are fresh when the tx is signed (the plan above only decided whether the order is worth waiting for)
        pr = self._build_plan(order, quote_block, head, gas_price, float(eth_usd), quote_usd)
        if not pr.ok:
            m.rej_plan[pr.reject_code] += 1
            self._journal(oid, "rejected_plan", code=pr.reject_code, detail=pr.reject_detail[:200], stage="after_head_wait")
            return
        plan = pr.plan
        assert plan is not None

        # 4. governor
        max_fee = max(1, math.ceil(gas_price * cfg.max_fee_multiplier))
        gas_est_plan = int(self.plan_cfg.gas_limit_est)
        extra_gas = getattr(pr, "extra_gas", 0) or 0
        if extra_gas > 0:
            m.hook_allowlist_orders += 1
            gas_est_plan += extra_gas
        # --live-fast-path: gas_limit is FIXED = ceil(gas_limit_est x multiplier) (no estimateGas); the Governor, the in-flight worst
        # loss and the signer all see exactly that value (stricter than the normal path, where the Governor sees the plan estimate)
        fixed_gas_limit = self._fast_gas_limit(extra_gas) if fp else None
        gov_units = fixed_gas_limit if fp else gas_est_plan
        worst_wei = gov_units * max_fee
        worst_usd = worst_wei / 1e18 * float(eth_usd)
        gov_order = GovOrder(
            flashloan_amount_wei=int(plan.amount_in), flashloan_asset=plan.token_quote.lower(),
            gas_estimate_units=gov_units, gas_price_wei=max_fee, gas_cost_usd=worst_usd,
            est_net_profit_usd=float(order.get("est_net_profit_usd") or 0.0), run_id=str(order.get("run_id") or ""),
            target_block=int(plan.max_block_number),
        )
        equity = None
        bal, bal_ok = self._balance_for_order(oid)
        if not bal_ok:
            return
        if bal is not None and self.governor.config.stop_loss_baseline_usd > 0:
            equity = bal / 1e18 * float(eth_usd)  # EOA ETH balance in USD: the baseline must be measured the same way
        decision = self.governor.evaluate(gov_order, oid, eoa_balance_wei=bal, eoa_equity_usd=equity)
        gov_ok = decision.allowed if cfg.mode == "live" else decision.would_allow_if_live
        if decision.stop:
            self._event("governor_stop", order_id=oid, reason=decision.stop_reason)
            self.request_stop("governor_stop")
        if not gov_ok:
            failed = sorted(k for k, v in decision.checks.items() if not v and (cfg.mode == "live" or k not in ("live_trading_env", "live_trading_config")))
            for k in failed or ["unknown"]:
                m.rej_governor[k] += 1
            self._journal(oid, "rejected_governor", failed=failed, stop=decision.stop)
            return

        if fp:
            return self._fast_tail(oid, order, pr, gov_order, plan, quote_block, quote_usd, head, head_first, head_lag, wait_ms,
                                   gas_price, float(eth_usd), fixed_gas_limit, max_fee, observed, bal)

        # 5. simulate (every mode)
        # P0-a: eth_call / estimateGas are pinned to N (never `latest`); `latest` is a second, informational call
        sim_q: Optional[SimOutcome] = None
        sim_l: Optional[SimOutcome] = None
        if quote_block is not None:
            sim_q = sim = self._simulate(pr.sim_calldata or pr.calldata, hex(quote_block))
            m.sim_classes_quote_block[sim_q.cls] += 1
            if cfg.also_latest:
                sim_l = self._simulate(pr.sim_calldata or pr.calldata, hex(self._max_head), estimate=False)
                if sim_l.head_unavailable:
                    self._skip_gate_head_unavailable(oid, sim_l, "reference_call")
                    return
                m.sim_classes_latest[sim_l.cls] += 1
        else:  # no quote block on the order (rehearsal modes only): the best available state is `latest`
            sim_l = sim = self._simulate(pr.sim_calldata or pr.calldata, hex(self._max_head))
            if sim.head_unavailable:
                self._skip_gate_head_unavailable(oid, sim, "reference_call")
                return
            m.sim_classes_latest[sim_l.cls] += 1
        m.sim_classes[sim.cls] += 1
        if sim.gas_estimate is not None:
            m.gas_estimates.append(float(sim.gas_estimate))
        self._write_sim_record(oid, order, pr, sim, head, gas_price, eth_usd=float(eth_usd), quote_block=quote_block,
                               head_first=head_first, head_lag=head_lag, wait_ms=wait_ms, sim_q=sim_q, sim_l=sim_l)
        if cfg.mode == "simulate" and sim.cls == OK_PROFIT:
            m.would_send += 1
            self._journal(oid, "sim_ok", gas_estimate=sim.gas_estimate)
            return
        if sim.cls != OK_PROFIT:
            self._journal(oid, "sim_" + sim.cls.lower(), reason=sim.reason[:160])
            return
        # OK_PROFIT beyond this point, mode in dry_sign/refuse/live
        if sim.gas_estimate is None:
            m.rej_other["no_gas_estimate"] += 1
            self._journal(oid, "no_gas_estimate", error=sim.gas_estimate_error)
            return
        if sim.gas_estimate > gas_est_plan:
            # minProfit was priced for gas_limit_est; a bigger real estimate means the floor may not cover gas
            m.rej_other["sim_gas_above_plan_assumption"] += 1
            self._journal(oid, "sim_gas_above_plan_assumption", gas_estimate=sim.gas_estimate, assumed=gas_est_plan)
            return
        gas_limit = max(1, math.ceil(sim.gas_estimate * cfg.gas_limit_multiplier))
        # in-flight worst case = what is actually SIGNED (gas_limit x maxFee), not the plan's gas assumption
        worst_wei = gas_limit * max_fee
        worst_usd = worst_wei / 1e18 * float(eth_usd)
        send_head = head
        if cfg.mode != "simulate":
            # ---- pre-send (every mode that would sign) ----
            # 1. the head right now (a load-balanced RPC may answer older than before); it only moves forward, so a
            #    head still below N is skipped, not waited for (the wait already happened, and the deadline is ticking)
            try:
                h2 = self._head()
            except ls.RpcError as exc:
                m.rpc_errors += 1
                m.rej_other["rpc_error_inputs"] += 1
                self._journal(oid, "rpc_error_inputs", error=str(exc)[:200], stage="before_send")
                return
            if quote_block is not None and h2 < quote_block:
                m.skipped_head_lag += 1
                self._journal(oid, "skipped_head_lag", stage="before_send", quote_block=quote_block, head=h2, wait_ms=0.0,
                              max_head_wait_ms=cfg.max_head_wait_ms)
                return
            send_head = max(head, h2)
            # 2. the plan that is signed: maxBlock = max(N, newest head) + slack, deadline = signing time + slack
            pr = self._build_plan(order, quote_block, send_head, gas_price, float(eth_usd), quote_usd)
            if not pr.ok:
                m.rej_plan[pr.reject_code] += 1
                self._journal(oid, "rejected_plan", code=pr.reject_code, detail=pr.reject_detail[:200], stage="before_send")
                return
            plan = pr.plan
            assert plan is not None
            gov_order.target_block = int(plan.max_block_number)  # the reservation carries the window actually signed
            # 3. gate: the FINAL calldata must still be profitable on `latest` (a dead opportunity would only burn gas)
            gate = self._simulate(pr.sim_calldata or pr.calldata, hex(self._max_head), estimate=False)  # pinned to the highest head seen, not `latest`
            if gate.head_unavailable:
                self._skip_gate_head_unavailable(oid, gate, "latest_gate")
                return
            m.latest_gate_classes[gate.cls] += 1
            if gate.cls != OK_PROFIT:
                m.skipped_dead_at_latest += 1
                self._journal(oid, "skipped_dead_at_latest", cls=gate.cls, reason=gate.reason[:160], head=send_head)
                return
            # 4. window margin at signing time: enough blocks and seconds left for the tx to land (the head is read
            #    once more, as late as possible: the gate call above took time)
            try:
                send_head = max(send_head, self._head())
            except ls.RpcError as exc:
                m.rpc_errors += 1
                m.rej_other["rpc_error_inputs"] += 1
                self._journal(oid, "rpc_error_inputs", error=str(exc)[:200], stage="before_send_margin")
                return
            block_margin = int(plan.max_block_number) - send_head
            deadline_margin = float(plan.deadline) - self.clock.utc_epoch()
            m.block_margin.append(float(block_margin))
            m.deadline_margin_s.append(deadline_margin)
            if block_margin < cfg.min_block_margin or deadline_margin < cfg.min_deadline_margin_s:
                m.skipped_window_margin += 1
                self._journal(oid, "skipped_window_margin", block_margin=block_margin, deadline_margin_s=round(deadline_margin, 3),
                              min_block_margin=cfg.min_block_margin, min_deadline_margin_s=cfg.min_deadline_margin_s, head=send_head)
                return
        m.would_send += 1
        self._submit(oid, order, pr, gov_order, send_head, gas_limit, max_fee, observed, bal, worst_wei, worst_usd, float(eth_usd))

    def _balance_for_order(self, oid: str) -> Tuple[Optional[int], bool]:
        """The EOA balance this order's Governor evaluation (and the submitter's re-evaluation) sees. -> (balance, proceed); proceed
        False: the order was rejected here (live: the balance read failed). Code moved verbatim out of _process_order (R20-ENGINE)
        so the cache branch fits in front of it; with the cache off the behaviour is unchanged."""
        m, cfg = self.m, self.cfg
        bal = getattr(self, "_eoa_balance", None)
        if self._balance_cache is not None:
            # R20-ENGINE (user-approved 10/2, change 1): no RPC. Never read / older than BALANCE_MAX_AGE_S => None: the Governor
            # fails closed on an unknown balance (EOA_BALANCE_UNKNOWN: floor check False -> stop), exactly as for a caller without one.
            bal = self._balance_cache.get_balance()
            if bal is None:
                m.skipped_balance_stale += 1
            self._eoa_balance = bal
            return bal, True
        if cfg.mode == "live" and self.eoa_address is not None:
            try:
                bal = self.chain.balance(self.eoa_address)
                self._eoa_balance = bal
            except ls.RpcError as exc:
                m.rpc_errors += 1
                m.rej_other["rpc_error_balance"] += 1
                self._journal(oid, "rpc_error_balance", error=str(exc)[:200])
                return None, False
        return bal, True

    # ---- --live-fast-path ----
    def _fast_gas_limit(self, extra_gas: int = 0) -> int:
        """The fixed gas limit of the fast path: ceil(gas_limit_est x --gas-limit-multiplier). Nothing is estimated."""
        if extra_gas > 0:
            return max(1, math.ceil((int(self.plan_cfg.gas_limit_est) + int(extra_gas)) * self.cfg.gas_limit_multiplier))
        return max(1, math.ceil(int(self.plan_cfg.gas_limit_est) * self.cfg.gas_limit_multiplier))

    def _eval_v2_guards(self, pr: Any, block_num: int, order: Optional[Mapping[str, Any]] = None) -> Tuple[List[Dict[str, Any]], bool, bool]:
        """Evaluate V2 pool guards against chain state pinned to block_num.
        Directly references contracts/ArbExecutorV2.sol lines 638-714.
        Returns: (guard_eval_list, all_pass_bool, eval_error_bool)"""
        from tools.live.arbplan_decode import decode_execute_arb_guarded_calldata
        try:
            decoded = decode_execute_arb_guarded_calldata(pr.calldata)
            guards = decoded.get("guards", [])
        except Exception:
            return ([], False, True)

        obs_map: Dict[str, Dict[str, Any]] = {}
        if order is not None:
            guard_obs = order.get("guard_observed") or []
            if isinstance(guard_obs, (list, tuple)):
                for item in guard_obs:
                    if isinstance(item, dict):
                        p = item.get("pool")
                        if p:
                            obs_map[str(p).lower()] = item
                        pid = item.get("poolId") or item.get("pool_id")
                        if pid:
                            obs_map[str(pid).lower()] = item

        block_hex = hex(block_num)
        eval_list = []
        eval_error = False

        for g in guards:
            kind = g["kind"]
            target = g["target"]
            lo = g["lo"]
            hi = g["hi"]
            which = g.get("which", 0)
            pool_id = g.get("poolId", "")

            obs_now = None
            g_pass = False
            g_err = False

            try:
                if kind == 1:
                    # contracts/ArbExecutorV2.sol:644-664: staticcall getReserves() (0x0902f1ac)
                    res = self.chain.call({"to": target, "data": "0x0902f1ac"}, block_hex)
                    raw_b = bytes.fromhex(res[2:] if res.startswith("0x") else res)
                    if len(raw_b) < 96:
                        g_err = True
                    else:
                        if which == 0:
                            obs_now = int.from_bytes(raw_b[0:32], "big")
                        elif which == 1:
                            obs_now = int.from_bytes(raw_b[32:64], "big")
                        else:
                            g_err = True
                        if not g_err:
                            # contracts/ArbExecutorV2.sol:664: if (observed > type(uint112).max) return (false, observed);
                            if obs_now > ((1 << 112) - 1):
                                g_pass = False
                            else:
                                g_pass = (lo <= obs_now <= hi)
                elif kind == 2:
                    # contracts/ArbExecutorV2.sol:665-682: staticcall slot0() (0x3850c7bd), lower 160 bits
                    res = self.chain.call({"to": target, "data": "0x3850c7bd"}, block_hex)
                    raw_b = bytes.fromhex(res[2:] if res.startswith("0x") else res)
                    if len(raw_b) < 32:
                        g_err = True
                    else:
                        first_word = int.from_bytes(raw_b[0:32], "big")
                        obs_now = first_word & ((1 << 160) - 1)
                        g_pass = (lo <= obs_now <= hi)
                elif kind == 3:
                    # contracts/ArbExecutorV2.sol:683-707: extsload(keccak256(poolId, 6)), lower 160 bits
                    from eth_utils import keccak
                    pid_hex = pool_id[2:] if str(pool_id).startswith("0x") else str(pool_id)
                    slot = bytes(keccak(bytes.fromhex(pid_hex) + (6).to_bytes(32, "big")))
                    cd = "0x1e2eaeaf" + slot.hex()
                    res = self.chain.call({"to": target, "data": cd}, block_hex)
                    raw_b = bytes.fromhex(res[2:] if res.startswith("0x") else res)
                    if len(raw_b) < 32:
                        g_err = True
                    else:
                        first_word = int.from_bytes(raw_b[0:32], "big")
                        obs_now = first_word & ((1 << 160) - 1)
                        g_pass = (lo <= obs_now <= hi)
                else:
                    g_err = True
            except Exception:
                g_err = True

            if g_err:
                eval_error = True
                g_pass = False

            orig_obs = None
            if kind == 1:
                item = obs_map.get(str(target).lower())
                if item is not None:
                    orig_obs = item.get("reserve0") if which == 0 else item.get("reserve1")
                elif lo == hi:
                    orig_obs = lo
            elif kind == 2:
                item = obs_map.get(str(target).lower())
                if item is not None:
                    orig_obs = item.get("value") if item.get("value") is not None else item.get("sqrt_price_x96")
                elif lo == hi:
                    orig_obs = lo
            elif kind == 3:
                pid_clean = str(pool_id).lower()
                item = obs_map.get(pid_clean)
                if item is not None:
                    orig_obs = item.get("value") if item.get("value") is not None else item.get("sqrt_price_x96")
                elif lo == hi:
                    orig_obs = lo

            exact_pass = False
            if obs_now is not None and orig_obs is not None and not g_err:
                exact_pass = (obs_now == int(orig_obs))
            elif obs_now is not None and lo == hi and not g_err:
                exact_pass = g_pass

            item_eval: Dict[str, Any] = {
                "kind": kind,
                "target": target,
                "lo": lo,
                "hi": hi,
                "observed_now": obs_now,
                "pass": g_pass,
            }
            if getattr(getattr(self, "cfg", None), "v2_guard_band", "exact") != "exact":
                item_eval["exact_pass"] = exact_pass
            eval_list.append(item_eval)

        all_pass = (not eval_error) and all(e["pass"] for e in eval_list)
        return (eval_list, all_pass, eval_error)

    def _fast_tail(self, oid: str, order: Mapping[str, Any], pr: Any, gov_order: GovOrder, plan: Any, quote_block: Optional[int],
                   quote_usd: float, head: int, head_first: int, head_lag: Optional[int], wait_ms: float, gas_price: int, eth_usd: float,
                   gas_limit: int, max_fee: int, observed: float, bal: Optional[int]) -> None:
        """--live-fast-path, refuse / live only (the caller guarantees it). Reached after the Governor said yes. NO eth_call and NO
        eth_estimateGas on N: the signing plan is built from max(N, highest head seen), then ONE final-gate eth_call pinned to the
        highest head seen decides send / don't send (same semantics as the normal path's final gate: it must be OK_PROFIT). Nothing
        else is removed: the Governor ran above, the window margins are checked here (and again by the pre-charge guard after the
        submitter's own reads), the submitter and the signer apply all their guard rails inside _submit."""
        m, cfg = self.m, self.cfg
        assert self.fast_path and cfg.mode in FAST_PATH_MODES
        if self._max_head <= 0:  # cannot happen after a successful head read; fail closed
            m.rpc_errors += 1
            m.rej_other["rpc_error_inputs"] += 1
            self._journal(oid, "rpc_error_inputs", error="no head seen", stage="fast_path")
            return
        send_head = self._max_head
        pr = self._build_plan(order, quote_block, send_head, gas_price, eth_usd, quote_usd)
        if not pr.ok:
            m.rej_plan[pr.reject_code] += 1
            self._journal(oid, "rejected_plan", code=pr.reject_code, detail=pr.reject_detail[:200], stage="fast_path")
            return
        plan = pr.plan
        assert plan is not None
        gov_order.target_block = int(plan.max_block_number)  # the reservation carries the window actually signed
        if cfg.v2_guard_replaces_gate:
            if not pr.needs_gate:
                self._fast_tail_v2_guard(oid, order, pr, gov_order, plan, quote_block, quote_usd, head, head_first, head_lag, wait_ms,
                                         gas_price, eth_usd, gas_limit, max_fee, observed, bal, send_head)
                return
            m.hook_gate_kept += 1

        # the ONE gate: pinned to the highest head seen (never `latest`), must be OK_PROFIT
        gate = self._simulate(pr.sim_calldata or pr.calldata, hex(self._max_head), estimate=False)
        if gate.head_unavailable:
            self._skip_gate_head_unavailable(oid, gate, "latest_gate")
            return
        m.latest_gate_classes[gate.cls] += 1
        self._write_sim_record(oid, order, pr, gate, send_head, gas_price, eth_usd=eth_usd, quote_block=quote_block,
                               head_first=head_first, head_lag=head_lag, wait_ms=wait_ms, sim_q=None, sim_l=gate)
        if gate.cls != OK_PROFIT:
            m.skipped_dead_at_latest += 1
            self._journal(oid, "skipped_dead_at_latest", cls=gate.cls, reason=gate.reason[:160], head=send_head, fast_path=True)
            return
        m.fp_gate_ok += 1
        # window margin against the highest head seen (no extra read: the submitter reads the head itself and the pre-charge guard
        # re-checks both margins after its nonce read, strictly before the charge)
        send_head = max(send_head, self._max_head)
        block_margin = int(plan.max_block_number) - send_head
        deadline_margin = float(plan.deadline) - self.clock.utc_epoch()
        m.block_margin.append(float(block_margin))
        m.deadline_margin_s.append(deadline_margin)
        if block_margin < cfg.min_block_margin or deadline_margin < cfg.min_deadline_margin_s:
            m.skipped_window_margin += 1
            self._journal(oid, "skipped_window_margin", block_margin=block_margin, deadline_margin_s=round(deadline_margin, 3),
                          min_block_margin=cfg.min_block_margin, min_deadline_margin_s=cfg.min_deadline_margin_s, head=send_head)
            return
        m.would_send += 1
        m.fp_submitted += 1
        worst_wei = max_fee * gas_limit  # (the fixed gas limit that is signed)
        worst_usd = worst_wei / 1e18 * eth_usd
        self._submit(oid, order, pr, gov_order, send_head, gas_limit, max_fee, observed, bal, worst_wei, worst_usd, eth_usd)

    def _validate_v2_guarded_calldata(self, pr: Any, order: Optional[Mapping[str, Any]] = None) -> Tuple[bool, str]:
        from tools.live.arbplan_decode import decode_execute_arb_calldata, decode_execute_arb_guarded_calldata
        from tools.live.arbplan import _extract_leg_target_info, build_guards_for_plan, ArbPlan
        from tools.shadow.pool_watchlist import V4_POOL_MANAGER_ADDRESS
        from tools.live.range_guard import is_valid_excess_bps

        calldata = getattr(pr, "calldata", None)
        sim_calldata = getattr(pr, "sim_calldata", None)
        if not calldata or not isinstance(calldata, str) or not calldata.startswith("0x"):
            return False, "calldata missing or not 0x hex"
        if not sim_calldata or not isinstance(sim_calldata, str) or not sim_calldata.startswith("0x"):
            return False, "sim_calldata missing or not 0x hex"

        if len(calldata) < 10 or calldata[:10].lower() != "0x38c73b70":
            return False, "calldata selector is not executeArbGuarded"
        if len(sim_calldata) < 10 or sim_calldata[:10].lower() != "0x5e24f239":
            return False, "sim_calldata selector is not executeArb"

        try:
            d_guarded = decode_execute_arb_guarded_calldata(calldata)
        except Exception as exc:
            return False, f"decode executeArbGuarded failed: {exc}"

        try:
            d_sim = decode_execute_arb_calldata(sim_calldata)
        except Exception as exc:
            return False, f"decode executeArb failed: {exc}"

        fields = ("legA", "legB", "tokenQuote", "tokenBase", "direction", "amountIn", "minProfit", "deadline", "maxBlockNumber")
        for f in fields:
            val_g = d_guarded.get(f)
            val_s = d_sim.get(f)
            if isinstance(val_g, str):
                if val_g.lower() != str(val_s).lower():
                    return False, f"plan field {f} mismatch: {val_g} != {val_s}"
            else:
                if val_g != val_s:
                    return False, f"plan field {f} mismatch: {val_g} != {val_s}"

        guards = d_guarded.get("guards") or []
        if not (1 <= len(guards) <= 4):
            return False, f"guards count must be between 1 and 4, got {len(guards)}"

        v2_guard_band = getattr(getattr(self, "cfg", None), "v2_guard_band", "exact")
        if v2_guard_band == "exact":
            for idx, g in enumerate(guards):
                if g.get("lo") != g.get("hi"):
                    return False, f"guard {idx} lo != hi: {g.get('lo')} != {g.get('hi')}"

        try:
            leg_a_bytes = bytes.fromhex(d_guarded["legA"][2:])
            leg_b_bytes = bytes.fromhex(d_guarded["legB"][2:])
            info_a = _extract_leg_target_info(leg_a_bytes)
            info_b = _extract_leg_target_info(leg_b_bytes)
        except Exception as exc:
            return False, f"extract leg target info failed: {exc}"

        for name, info in (("legA", info_a), ("legB", info_b)):
            if info[0] == "unknown":
                return False, f"{name} venue kind is unknown"

        required_guards: Set[Tuple] = set()
        for name, info in (("legA", info_a), ("legB", info_b)):
            kind, target, pool_id_bytes = info[0], info[1].lower(), info[2]
            if kind == "v2":
                required_guards.add((1, target, 0))
                required_guards.add((1, target, 1))
            elif kind == "v3":
                required_guards.add((2, target, 0))
            elif kind == "v4":
                pool_id = "0x" + pool_id_bytes.hex().lower()
                required_guards.add((3, V4_POOL_MANAGER_ADDRESS.lower(), 0, pool_id))
            else:
                return False, f"{name} unsupported venue kind: {kind}"

        actual_guards: Set[Tuple] = set()
        for idx, g in enumerate(guards):
            k = g.get("kind")
            tgt = str(g.get("target", "")).lower()
            wh = g.get("which")
            pid = str(g.get("poolId", "")).lower()
            if k == 1:
                if wh not in (0, 1):
                    return False, f"guard {idx} invalid which for kind 1: {wh}"
                actual_guards.add((1, tgt, wh))
            elif k == 2:
                if wh != 0:
                    return False, f"guard {idx} invalid which for kind 2: {wh}"
                actual_guards.add((2, tgt, 0))
            elif k == 3:
                if wh != 0:
                    return False, f"guard {idx} invalid which for kind 3: {wh}"
                if tgt != V4_POOL_MANAGER_ADDRESS.lower():
                    return False, f"guard {idx} target must be pool manager for kind 3: {tgt}"
                actual_guards.add((3, tgt, 0, pid))
            else:
                return False, f"guard {idx} invalid kind: {k}"

        missing = required_guards - actual_guards
        if missing:
            return False, f"missing required guards: {missing}"

        extra = actual_guards - required_guards
        if extra:
            return False, f"extra unexpected guards: {extra}"

        if v2_guard_band == "profit_band":
            excess_bps = order.get("excess_bps") if order is not None else None
            if not is_valid_excess_bps(excess_bps):
                for idx, g in enumerate(guards):
                    if g.get("lo") != g.get("hi"):
                        return False, f"guard {idx} lo != hi: {g.get('lo')} != {g.get('hi')}"
            else:
                guard_observed = order.get("guard_observed") if order is not None else None
                if not guard_observed:
                    return False, "order missing guard_observed for band validation"
                plan_obj = ArbPlan(
                    leg_a=leg_a_bytes,
                    leg_b=leg_b_bytes,
                    token_quote=d_guarded["tokenQuote"],
                    token_base=d_guarded["tokenBase"],
                    direction=d_guarded["direction"],
                    amount_in=d_guarded["amountIn"],
                    min_profit=d_guarded["minProfit"],
                    deadline=d_guarded["deadline"],
                    max_block_number=d_guarded["maxBlockNumber"],
                )
                algebra_pools = getattr(getattr(self, "plan_cfg", None), "algebra_pools", None)
                adverse_frac = getattr(getattr(self, "cfg", None), "v2_guard_adverse_frac", 0.5)
                favorable_bps = getattr(getattr(self, "cfg", None), "v2_guard_favorable_bps", 500.0)
                max_excess_bps = getattr(getattr(self, "cfg", None), "v2_guard_band_max_excess_bps", 1000.0)
                residual_cap_bps = pr.breakdown.get("residual_cap_bps") if getattr(pr, "breakdown", None) else None
                try:
                    exp_guards = build_guards_for_plan(
                        plan_obj, guard_observed, algebra_pools=algebra_pools,
                        guard_band_mode="profit_band",
                        adverse_frac=adverse_frac,
                        favorable_bps=favorable_bps,
                        excess_bps=excess_bps,
                        max_excess_bps=max_excess_bps,
                        residual_cap_bps=residual_cap_bps,
                    )
                except Exception as exc:
                    return False, f"expected guards build failed: {exc}"

                if exp_guards is None or len(guards) != len(exp_guards):
                    return False, f"expected guards mismatch: {len(guards)} != {len(exp_guards) if exp_guards else None}"

                obs_map: Dict[str, Dict[str, Any]] = {}
                if isinstance(guard_observed, (list, tuple)):
                    for item in guard_observed:
                        if isinstance(item, dict):
                            p = item.get("pool")
                            if p: obs_map[str(p).lower()] = item
                            pid = item.get("poolId") or item.get("pool_id")
                            if pid: obs_map[str(pid).lower()] = item

                def _guard_key(kind_val: Any, target_val: Any, pid_val: Any, which_val: Any) -> Tuple[int, str, str, int]:
                    k_int = int(kind_val) if kind_val is not None else 0
                    t_str = str(target_val).lower() if target_val is not None else ""
                    if isinstance(pid_val, (bytes, bytearray)):
                        p_str = "0x" + bytes(pid_val).hex().lower()
                    elif isinstance(pid_val, str):
                        p_str = pid_val.lower()
                    else:
                        p_str = "0x" + ("0" * 64)
                    w_int = int(which_val) if which_val is not None else 0
                    return (k_int, t_str, p_str, w_int)

                exp_map: Dict[Tuple[int, str, str, int], Any] = {}
                for exp_g in exp_guards:
                    ekey = _guard_key(exp_g.kind, exp_g.target, exp_g.pool_id, exp_g.which)
                    if ekey in exp_map:
                        return False, f"duplicate expected guard key: {ekey}"
                    exp_map[ekey] = exp_g

                matched_keys = set()
                for idx, g in enumerate(guards):
                    gkey = _guard_key(g.get("kind"), g.get("target"), g.get("poolId"), g.get("which"))
                    if gkey not in exp_map:
                        return False, f"guard {idx} unexpected key: {gkey}"
                    if gkey in matched_keys:
                        return False, f"guard {idx} duplicate guard key: {gkey}"
                    matched_keys.add(gkey)
                    exp_g = exp_map[gkey]

                    lo = g.get("lo", 0)
                    hi = g.get("hi", 0)
                    if lo > hi:
                        return False, f"guard {idx} band too wide: lo {lo} > hi {hi}"

                    k = g.get("kind")
                    tgt = str(g.get("target", "")).lower()
                    wh = g.get("which", 0)
                    pid = str(g.get("poolId", "")).lower()
                    obs_item = obs_map.get(pid if k == 3 else tgt)
                    if not obs_item:
                        return False, f"guard {idx} observed state missing in order"
                    if k == 1:
                        obs_val = obs_item.get("reserve0") if wh == 0 else obs_item.get("reserve1")
                    else:
                        obs_val = obs_item.get("value") if obs_item.get("value") is not None else obs_item.get("sqrt_price_x96")
                    if obs_val is None:
                        return False, f"guard {idx} observed value missing in order"
                    obs_val = int(obs_val)

                    if not (lo <= obs_val <= hi):
                        return False, f"guard {idx} band too wide: observed {obs_val} not in [lo, hi]=[{lo}, {hi}]"

                    if lo < exp_g.lo - 1 or hi > exp_g.hi + 1:
                        return False, f"guard {idx} band too wide: [{lo}, {hi}] exceeds [{exp_g.lo}, {exp_g.hi}]"

        return True, ""

    @staticmethod
    def _classify_v2_guard_fail_reason(detail: str) -> str:
        """Classify the failure reason of _validate_v2_guarded_calldata into canonical categories:
        selector, count, lo_ne_hi, leg_coverage, extra_guard, v4_target, plan_mismatch, decode_error, band_too_wide.
        """
        d = detail.lower()
        if "selector" in d:
            return "selector"
        if "between 1 and 4" in d or "guards count" in d:
            return "count"
        if "band too wide" in d or "band_too_wide" in d:
            return "band_too_wide"
        if "lo != hi" in d:
            return "lo_ne_hi"
        if "pool manager" in d or "v4_target" in d:
            return "v4_target"
        if "extra unexpected guards" in d:
            return "extra_guard"
        if "missing required guards" in d or "venue kind" in d or "invalid which" in d:
            return "leg_coverage"
        if "plan field" in d or "mismatch" in d:
            return "plan_mismatch"
        return "decode_error"

    def _fast_tail_v2_guard(self, oid: str, order: Mapping[str, Any], pr: Any, gov_order: GovOrder, plan: Any, quote_block: Optional[int],
                            quote_usd: float, head: int, head_first: int, head_lag: Optional[int], wait_ms: float, gas_price: int, eth_usd: float,
                            gas_limit: int, max_fee: int, observed: float, bal: Optional[int], send_head: int) -> None:
        m, cfg = self.m, self.cfg
        if not getattr(pr, "sim_calldata", None) or pr.calldata == pr.sim_calldata:
            m.rej_plan["v2_guard_calldata_missing"] += 1
            self._journal(oid, "rejected_plan", code="v2_guard_calldata_missing", detail="sim_calldata missing or equals calldata", stage="fast_path")
            return

        # 守卫校验失败语义（主脑裁决）：直接拒单、不跑闸门、不发送（比走闸门更保守，防止宽松守卫导致非预期发出）
        valid, fail_reason = self._validate_v2_guarded_calldata(pr, order)
        if not valid:
            m.v2_guard_check_failed += 1
            reason_cat = self._classify_v2_guard_fail_reason(fail_reason)
            m.v2_guard_check_failed_by_reason[reason_cat] += 1
            m.rej_plan["v2_guard_check_failed"] += 1
            self._journal(oid, "rejected_plan", code="v2_guard_check_failed", reason_category=reason_cat, detail=fail_reason, stage="fast_path")
            return

        m.v2_gate_skipped += 1

        if cfg.mode == "live":
            self._write_sim_record(oid, order, pr, None, send_head, gas_price, eth_usd=eth_usd, quote_block=quote_block,
                                   head_first=head_first, head_lag=head_lag, wait_ms=wait_ms, sim_q=None, sim_l=None)

        send_head = max(send_head, self._max_head)
        b_margin = int(plan.max_block_number) - send_head
        d_margin = float(plan.deadline) - self.clock.utc_epoch()
        m.block_margin.append(float(b_margin))
        m.deadline_margin_s.append(d_margin)
        if b_margin < cfg.min_block_margin or d_margin < cfg.min_deadline_margin_s:
            m.skipped_window_margin += 1
            self._journal(oid, "skipped_window_margin", block_margin=b_margin, deadline_margin_s=round(d_margin, 3),
                          min_block_margin=cfg.min_block_margin, min_deadline_margin_s=cfg.min_deadline_margin_s, head=send_head)
            return

        m.would_send += 1
        m.fp_submitted += 1
        worst_wei = max_fee * gas_limit
        worst_usd = worst_wei / 1e18 * eth_usd
        self._submit(oid, order, pr, gov_order, send_head, gas_limit=gas_limit, max_fee=max_fee,
                     observed=observed, balance=bal, worst_wei=worst_wei, worst_usd=worst_usd, eth_usd=eth_usd)

        if cfg.mode != "live":
            gate = None
            gate_infra_error = False
            try:
                gate = self._simulate(pr.sim_calldata, hex(self._max_head), estimate=False)
                m.latest_gate_classes[gate.cls] += 1
                if gate.cls == RPC_ERROR or gate.head_unavailable:
                    gate_infra_error = True
            except (fast_read.FastRateLimited, ls.RpcError, Exception):
                gate_infra_error = True
                exc = sys.exc_info()[1]
                cls = RPC_ERROR if isinstance(exc, ls.RpcError) else "GATE_ERROR"
                gate = SimOutcome(cls, reason=f"gate call error: {exc}", block=hex(self._max_head))

            guards_eval, guard_all_pass, eval_err = [], False, True
            try:
                guards_eval, guard_all_pass, eval_err = self._eval_v2_guards(pr, self._max_head, order=order)
            except Exception:
                eval_err = True

            if eval_err:
                m.v2_shadow_table["guard_eval_error"] += 1
            elif gate_infra_error:
                m.v2_shadow_gate_error += 1
            elif guard_all_pass:
                if gate.cls == OK_PROFIT:
                    m.v2_shadow_table["guard_pass_gate_ok"] += 1
                else:
                    m.v2_shadow_table["guard_pass_gate_fail"] += 1
            else:
                if gate.cls == OK_PROFIT:
                    m.v2_shadow_table["guard_fail_gate_ok"] += 1
                else:
                    m.v2_shadow_table["guard_fail_gate_fail"] += 1

            exact_all_pass = (not eval_err) and bool(guards_eval) and all(e.get("exact_pass", False) for e in guards_eval)
            extra = {"guard_eval": guards_eval, "guard_all_pass": guard_all_pass}
            if cfg.v2_guard_band != "exact":
                extra["exact_guard_pass"] = exact_all_pass
                extra["band_guard_pass"] = guard_all_pass
                if not eval_err and not gate_infra_error:
                    if exact_all_pass:
                        m.exact_guard_pass_count += 1
                    if guard_all_pass:
                        m.band_guard_pass_count += 1

            self._write_sim_record(oid, order, pr, gate, send_head, gas_price, eth_usd=eth_usd, quote_block=quote_block,
                                   head_first=head_first, head_lag=head_lag, wait_ms=wait_ms, sim_q=None, sim_l=gate,
                                   extra=extra)

    # ---- simulation ----
    @staticmethod
    def _is_head_unavailable(ex: Exception) -> bool:
        msg = str(ex).lower()
        return getattr(ex, "kind", "rpc") == "rpc" and ("header not found" in msg or "unknown block" in msg)

    def _skip_gate_head_unavailable(self, oid: str, out: SimOutcome, stage: str) -> None:
        """Fail closed: the block the reference / final call is pinned to (the highest head seen) is not served by the
        backend that answered, twice in a row. The order is skipped, never simulated on an older state."""
        self.m.skipped_gate_head_unavailable += 1
        self._journal(oid, "skipped_gate_head_unavailable", stage=stage, block=out.block, reason=out.reason[:160])

    def _at_block(self, fn: Any, block: str) -> Any:
        """Run a state read pinned to the explicit block `block`. A load-balanced endpoint may not have block N yet
        ("header not found"): retry ONCE after one head-poll interval (R20-LIVE-SPEED). `latest` is never retried."""
        try:
            return fn()
        except ls.RpcError as ex:
            if block == "latest" or not self._is_head_unavailable(ex):
                raise
            self.m.header_not_found_retries += 1
            self.clock.sleep(self.cfg.head_poll_ms / 1000.0)
            return fn()

    def _simulate(self, calldata: str, block: str = "latest", *, estimate: bool = True) -> SimOutcome:
        """eth_call (+ eth_estimateGas when `estimate`) at the explicit block tag `block` -- the caller passes hex(N)
        for the quote block; `latest` only for the informational "alive now?" call."""
        tx = {"from": self.sim_from, "to": self.sim_to, "data": calldata, "gas": ARB_EXEC_GAS_HEX}
        t0 = self.clock.monotonic()
        try:
            self._at_block(lambda: self.chain.call(tx, block, self.sim_override), block)
        except ls.RpcError as ex:
            cls, reason = classify_sim_error(ex)
            if cls == RPC_ERROR:
                self.m.rpc_errors += 1
            return SimOutcome(cls, reason, call_ms=(self.clock.monotonic() - t0) * 1000.0, block=block,
                              head_unavailable=block != "latest" and self._is_head_unavailable(ex))
        call_ms = (self.clock.monotonic() - t0) * 1000.0
        out = SimOutcome(OK_PROFIT, "eth_call succeeded: balanceAfter >= balanceBefore + minProfit", call_ms=call_ms, block=block)
        if not estimate:
            return out
        t1 = self.clock.monotonic()
        try:
            out.gas_estimate = self._at_block(lambda: self.chain.estimate_gas(
                {"from": self.sim_from, "to": self.sim_to, "data": calldata}, block, self.sim_override
            ), block)
        except ls.RpcError as ex:
            out.gas_estimate_error = f"{getattr(ex, 'kind', 'rpc')}: {ex}"[:200]
        out.estimate_ms = (self.clock.monotonic() - t1) * 1000.0
        return out

    def _write_sim_record(self, oid: str, order: Mapping[str, Any], pr: Any, sim: Optional[SimOutcome], head: int, gas_price: int, eth_usd: float,
                          *, quote_block: Optional[int], head_first: int, head_lag: Optional[int], wait_ms: float,
                          sim_q: Optional[SimOutcome], sim_l: Optional[SimOutcome],
                          extra: Optional[Dict[str, Any]] = None) -> None:
        rec = {
            "quote_block": quote_block,
            "head_at_sim": head,  # public-RPC head when the simulation ran (>= quote_block unless it is unknown)
            "head_first": head_first,  # ... at the first read of this order, before any waiting
            "head_lag_blocks": head_lag,  # quote_block - head_first (positive: the RPC was behind the signal)
            "wait_ms": round(wait_ms, 1),
            "sim_block": sim.block if sim is not None else None,
            "sim_at_quote_block": sim_q.as_dict() if sim_q is not None else None,
            "sim_at_latest": sim_l.as_dict() if sim_l is not None else None,
            "ts": self.clock.utc_epoch(),
            "order_id": oid,
            "class": sim.cls if sim is not None else "GATE_SKIPPED_V2_GUARD",
            "reason": sim.reason if sim is not None else "gate skipped (v2 guard replaces gate)",
            "state_basis": "override" if self.override_mode else "deployed",
            "gas_estimate": sim.gas_estimate if sim is not None else None,
            "gas_estimate_error": sim.gas_estimate_error if sim is not None else None,
            "realized_profit_raw": None,  # eth_call returns no logs/return value: not observable here
            "profit_floor_raw": pr.min_profit_raw,
            "call_ms": round(sim.call_ms, 2) if sim is not None and sim.call_ms is not None else None,
            "estimate_ms": round(sim.estimate_ms, 2) if sim is not None and sim.estimate_ms is not None else None,
            "l2_head": head,
            "gas_price_wei": gas_price,
            "eth_usd": eth_usd,
            "token_quote": pr.plan.token_quote,
            "token_base": pr.plan.token_base,
            "amount_in": pr.plan.amount_in,
            "direction": pr.plan.direction,
            "pool_cheap": order.get("pool_cheap"),
            "pool_expensive": order.get("pool_expensive"),
            "rpc_calls_used": self.budget.calls,
        }
        if getattr(self.cfg, "executor_version", "v1") == "v2":
            def _k8(cd: str) -> str:
                if not cd:
                    return ""
                b = bytes.fromhex(cd[2:] if cd.startswith("0x") else cd)
                from eth_utils import keccak
                return bytes(keccak(b)).hex()[:8]

            k_guarded = _k8(pr.calldata)
            assert getattr(pr, "sim_calldata", None) is not None, "v2 requires sim_calldata"
            k_sim = _k8(pr.sim_calldata)
            rec["guarded_calldata_keccak8"] = k_guarded
            rec["sim_calldata_keccak8"] = k_sim
            rec["calldata_guarded_keccak8"] = k_guarded
            rec["calldata_sim_keccak8"] = k_sim

        if extra:
            rec.update(extra)

        self._append(self._sim_path, rec)

    # ---- sign / submit ----
    def _release_pre(self, oid: str) -> None:
        """Nothing was charged: give the pre-reservation (Governor + ledger) back."""
        pj = self.presend_journal or (getattr(self.submitter, "presend_journal", None) if self.submitter else None)
        if pj is not None:
            try:
                pj.record_aborted(oid, reason="release_pre", fsync=True)
            except Exception:
                pass
        if self.ledger is None:
            return
        self.governor.release_reservation(oid)
        self.ledger.sync_with_governor()  # the ledger entry becomes `settled` (source governor_settled), no outcome booked

    def _submit(self, oid: str, order: Mapping[str, Any], pr: Any, gov_order: GovOrder, head: int, gas_limit: int,
                max_fee: int, observed: float, balance: Optional[int], worst_wei: int, worst_usd: float, eth_usd: float) -> None:
        m, cfg = self.m, self.cfg
        self._await_post_settlement()
        if cfg.async_post_settlement == "on":
            if self._post_settlement_error is not None or (self.submitter is not None and self.submitter.halted) or self.stopped:
                if self.submitter is not None and self.submitter.halted:
                    self._journal(oid, "halted", error=self.submitter.halted)
                self._release_pre(oid)
                return
            fresh_bal, bal_ok = self._balance_for_order(oid)
            if not bal_ok:
                self._release_pre(oid)
                return
            balance = fresh_bal
        assert self.submitter is not None and self._nonce is not None
        nonce = self._nonce
        live = cfg.mode == "live"
        if self.late_log_tracker and self.late_log_tracker.enabled:
            inval = self.late_log_tracker.check_invalidation(oid)
            if inval:
                m.dropped_late_log += 1
                kw = {k: v for k, v in inval.items() if k != "order_id"}
                self._journal(oid, "dropped_late_log", **kw)
                self.late_log_tracker.mark_completed(oid, invalidated=True)
                return
        if live:
            # the runner reserves FIRST (ledger entry + Governor reservation); LiveSubmitter then upgrades it
            try:
                assert self.ledger is not None
                if cfg.presend_durability == "journal":
                    self.ledger.register_order(oid, gas_wei_estimate=worst_wei, worst_loss_usd=worst_usd, target_block=gov_order.target_block, persist=False)
                else:
                    self.ledger.register_order(oid, gas_wei_estimate=worst_wei, worst_loss_usd=worst_usd, target_block=gov_order.target_block)
            except (LedgerError, LedgerCorrupt) as exc:
                self._event("ledger_failure_before_send", order_id=oid, error=str(exc)[:200])
                self._fault("ledger_failure_before_send")
                return
        options = None
        if live and cfg.conditional_ttl_s:
            options = {"timestampMax": int(self.clock.utc_epoch()) + int(cfg.conditional_ttl_s)}
        guard = getattr(self, "_pre_charge", None)
        if guard is not None:
            guard.arm(int(pr.plan.max_block_number), float(pr.plan.deadline))
        sim_cd = getattr(pr, "sim_calldata", None)
        if getattr(self.cfg, "executor_version", "v1") == "v2":
            assert sim_cd is not None, "v2 submit requires sim_calldata"
        try:
            out = self.submitter.submit(
                pr.calldata, order_id=oid, nonce=nonce, gas_limit=gas_limit, max_fee_per_gas=max_fee,
                gov_order=gov_order, current_block=head, eoa_balance_wei=balance,
                min_profit_floor=pr.min_profit_raw,  # gas + tax + target-net floor, raw tokenQuote units (build_live_plan)
                options=options,
                sim_calldata=sim_cd,
            )
        except LateLogInvalidation as exc:
            m.dropped_late_log += 1
            kw = {k: v for k, v in exc.info.items() if k != "order_id"}
            self._journal(oid, "dropped_late_log", **kw)
            self._release_pre(oid)
            self.late_log_tracker.mark_completed(oid, invalidated=True)
            return
        except (fast_read.FastRateLimited, PreChargeSkip) as exc:
            # raised by a READ inside submit(), i.e. strictly before the charge: nothing is reserved at the submitter, nothing
            # is signed-and-sent. Anything that left an in-flight record or a halt is NOT a free skip: re-raise (fail closed).
            if self.submitter.in_flight is not None or self.submitter.halted:
                raise
            if isinstance(exc, PreChargeSkip):
                m.skipped_window_margin += 1
                self._journal(oid, "skipped_window_margin", stage="before_charge", **exc.detail)
            else:
                m.skipped_fast_rate_limited += 1
                self._journal(oid, "skipped_fast_rate_limited", stage="before_charge")
            self._release_pre(oid)
            return
        finally:
            if guard is not None:
                guard.disarm()
            if self._fp_reads0 is not None:
                self._fp_reads_end = self.budget.calls  # fast path: the reads before the send end here (receipt polling is not counted)
        if out.kind == adapter.SIGN_REFUSED or out.kind == adapter.SEND_REFUSED:
            if out.kind == adapter.SIGN_REFUSED:
                m.rej_other["sign_refused"] += 1
                self._journal(oid, "sign_refused", error=out.error)
            else:
                m.rej_other["send_refused"] += 1
                self._journal(oid, "send_refused", reason=out.error)
            self._release_pre(oid)
            return
        if out.kind == adapter.CONDITIONAL_REJECTED:
            # free rejection: not sent, nonce unchanged, does not use up --max-orders (m.sent is untouched)
            m.rej_other["conditional_rejected"] += 1
            self._journal(oid, "conditional_rejected")
            self._release_pre(oid)
            return
        if out.kind in (adapter.HALTED, adapter.HALTED_AFTER_CHARGE, adapter.INTERRUPTED):
            self._journal(oid, out.kind, error=out.error)
            if not self._keep_in_flight(oid, nonce, out.in_flight):
                self._release_pre(oid)
            if out.kind == adapter.INTERRUPTED:
                self.request_stop(self.stop_reason or "signal")
            else:
                self._fault("submitter_halted" if out.kind == adapter.HALTED else "send_refused_after_charge")
            return
        if out.kind == adapter.REFUSED_AT_SEND_RAW:
            m.refused_at_send_raw += 1
            self._record_sign_latency(order, observed)
            self._journal(oid, "refused_at_send_raw", reason=out.error)
            return
        self._record_sign_latency(order, observed)
        if out.kind == adapter.DRY_SIGNED:
            m.signed += 1
            self._journal(oid, "dry_signed", tx_hash=out.tx_hash, path=out.signed_path, nonce=nonce)
            return
        # live: the tx is out. Bind it in the ledger, then chase the receipt.
        assert out.kind == adapter.SENT and out.tx_hash is not None
        m.sent += 1
        self._nonce = nonce + 1
        self._journal(oid, "sent", tx_hash=out.tx_hash, nonce=nonce,
                      **({"send_outcome_recovered_from_receipt": True} if getattr(out, "recovered_from_receipt", False) else {}))
        try:
            assert self.ledger is not None
            self.ledger.bind_tx(oid, out.tx_hash, nonce)
        except (LedgerError, LedgerCorrupt) as exc:
            self._event("ledger_failure_after_send", order_id=oid, tx_hash=out.tx_hash, error=str(exc)[:200])
            self.unresolved.append({"order_id": oid, "tx_hash": out.tx_hash, "state": "sent_not_in_ledger"})
            self._fault("ledger_failure_after_send")
            return
        if cfg.presend_durability == "journal":
            if self.governor is not None and hasattr(self.governor, "_persist_state"):
                self.governor._persist_state()
            if self.submitter is not None:
                if hasattr(self.submitter, "_write_state"):
                    self.submitter._write_state()
                elif hasattr(getattr(self.submitter, "_sub", None), "_write_state"):
                    self.submitter._sub._write_state()
            pj = self.presend_journal or (getattr(self.submitter, "presend_journal", None) if self.submitter else None)
            if pj is not None:
                pj.record_completed(oid, out.tx_hash, fsync=True)
        if hasattr(self, "durability"):
            self.durability.flush()
        self._await_receipt(oid, out.tx_hash, eth_usd)
        self._apply_durability_error()
        if cfg.max_orders is not None and m.sent >= cfg.max_orders:
            self.request_stop("max_orders_reached")

    def _keep_in_flight(self, oid: str, nonce: int, inf: Optional[Dict[str, Any]]) -> bool:
        """True when the submitter holds a charged in-flight tx for this order: bind it in the ledger and list it
        as unresolved (the Governor reservation stays; a human / the next start settles it)."""
        if not inf:
            return False
        self.unresolved.append({"order_id": oid, "tx_hash": inf.get("tx_hash"), "state": "in_flight_at_halt"})
        if self.ledger is not None:
            try:
                self.ledger.bind_tx(oid, str(inf["tx_hash"]), int(inf.get("nonce", nonce)))
            except (LedgerError, LedgerCorrupt, KeyError, ValueError) as exc:
                self._event("ledger_failure_after_halt", order_id=oid, error=str(exc)[:200])
        return True

    def _record_sign_latency(self, order: Mapping[str, Any], observed: float) -> None:
        done = self.clock.monotonic()
        self.m.observe_to_sign_ms.append((done - observed) * 1000.0)
        if self.fast_path:
            self.m.fp_observe_to_sign_ms.append((done - observed) * 1000.0)
        ts = order.get(self.cfg.age_field) or order.get("detected_at")
        if isinstance(ts, (int, float)) and not isinstance(ts, bool):
            self.m.detect_to_sign_ms.append((self.clock.utc_epoch() - float(ts)) * 1000.0)

    def _await_receipt(self, oid: str, tx_hash: str, eth_usd: float) -> None:
        assert self.submitter is not None and self.ledger is not None
        self._awaiting_receipt = True  # the tx is out: a rate-limited read must not abandon the order -> the limiter turns patient
        if self.fast_limiter is not None:
            self.fast_limiter.patient = True
        deadline = self.clock.monotonic() + self.cfg.receipt_timeout_s
        while True:
            if self._stop:
                break
            if self.budget.remaining <= 0:
                break
            try:
                parsed = self.submitter.poll_receipt(1.0)
            except adapter.HaltError:
                self._fault("submitter_halted")
                break
            if parsed is not None:
                sr = settle_order_receipt(self.ledger, parsed["raw"], eth_usd=eth_usd)
                self.m.settled[sr.result or sr.outcome] += 1
                self._journal(oid, "settled", result=sr.result, gas_wei=sr.gas_wei, gross_usd=sr.gross_usd, pnl_usd=sr.pnl_usd)
                if self.cfg.spend_cap_settle_actual == "on":
                    settle_info = parsed.get("spend_settled")
                    if settle_info:
                        self._journal(
                            oid,
                            "spend_settled",
                            worst=settle_info["worst"],
                            actual=settle_info["actual"],
                            spent_upper_after=settle_info["spent_upper_after"],
                        )
                if self.cfg.async_post_settlement == "on":
                    self._start_async_post_settlement(oid)
                else:
                    self._after_settlement(oid)
                return
            if self.clock.monotonic() >= deadline:
                break
        # unresolved: stays `submitted` in the ledger (the Governor reservation TTL books the worst case later)
        self.unresolved.append({"order_id": oid, "tx_hash": tx_hash, "state": "submitted"})
        self._journal(oid, "unresolved", tx_hash=tx_hash)

    def _start_async_post_settlement(self, oid: str) -> None:
        self._await_post_settlement()
        self._post_settlement_done.clear()
        self._post_settlement_error = None

        def _worker() -> None:
            try:
                self._after_settlement(oid)
            except Exception as exc:  # noqa: BLE001
                self._post_settlement_error = exc
            finally:
                self._post_settlement_done.set()
                _cur_err = sys.exc_info()[1]
                if _cur_err is not None:
                    self._post_settlement_error = _cur_err
                    self._fault("post_settlement_failed")

        try:
            self._post_settlement_thread = threading.Thread(target=_worker, name=f"post-settle-{oid}", daemon=True)
            self._post_settlement_thread.start()
        except BaseException as exc:
            self._post_settlement_error = exc
            self._post_settlement_done.set()
            self._fault("post_settlement_start_failed")
            raise

    def _await_post_settlement(self) -> None:
        if self.cfg.async_post_settlement != "on":
            return
        if not self._post_settlement_done.is_set():
            self._post_settlement_done.wait()
        if self._post_settlement_thread is not None:
            self._post_settlement_thread.join()
            self._post_settlement_thread = None
        if self._post_settlement_error is not None:
            err = self._post_settlement_error
            raise err

    def _after_settlement(self, oid: str) -> None:
        """R20-ENGINE, right after a receipt was booked (no-op when both engine options are off): (1) refresh the balance cache
        (user-approved change 1: its own transport, synchronous), (2) verify the local nonce (user-approved change 2)."""
        if self._balance_cache is not None:
            self._balance_cache.refresh()  # a failed read leaves value + timestamp alone (the cache simply ages)
        if self.cfg.nonce_local:
            self._verify_local_nonce(oid)

    def _verify_local_nonce(self, oid: str) -> None:
        """user-approved change 2: the local nonce must equal eth_getTransactionCount(latest) once the receipt is booked (no tx of
        ours is pending then, so on chain count == the nonce of the next tx).
          * on-chain count ABOVE the local nonce: somebody else used a nonce of this EOA -> halt AT ONCE;
          * BELOW it (a load-balanced node that has not seen our block yet), or a read that fails / is rate limited / is refused by the
            budget: re-read every NONCE_CHECK_POLL_S for at most NONCE_CHECK_WINDOW_S; equal at any point -> fine;
          * still below / still failing when the window is used up: halt (fail closed).
        Halt = the submitter is halted (persisted: it needs a human, also across a restart) and the runner stops taking orders. Nothing is
        sent after that: submit() refuses on a halted submitter."""
        assert self.signer is not None and self.submitter is not None
        deadline = self.clock.monotonic() + NONCE_CHECK_WINDOW_S
        reason: Optional[str] = None
        while True:
            try:
                with getattr(self, "_rpc_lock", threading.Lock()):
                    onchain = self.chain.nonce(self.signer.address, "latest")
            except fast_read.FastRateLimited:
                left = deadline - self.clock.monotonic()
                if left <= 0:
                    reason = f"nonce_check_failed: FastRateLimited (still failing after {NONCE_CHECK_WINDOW_S:g} s)"
                    break
                self.m.nonce_check_retries = self.m.nonce_check_retries + 1
                self.clock.sleep(min(NONCE_CHECK_POLL_S, left))
                continue
            except Exception as exc:  # noqa: BLE001 -- RpcError (transport / budget / malformed), FastRateLimited, a timeout: retried, then fail closed
                last = f"nonce_check_failed: {type(exc).__name__} (still failing after {NONCE_CHECK_WINDOW_S:g} s)"
            else:
                if onchain == self._nonce:
                    self.m.nonce_checks_ok += 1
                    return
                if onchain > self._nonce:
                    reason = f"nonce_mismatch: on-chain {onchain} > local {self._nonce} (a tx of this EOA we did not send)"
                    break
                last = f"nonce_mismatch: on-chain {onchain} < local {self._nonce} (still behind after {NONCE_CHECK_WINDOW_S:g} s)"
            left = deadline - self.clock.monotonic()
            if left <= 0:
                reason = last
                break
            self.m.nonce_check_retries += 1
            self.clock.sleep(min(NONCE_CHECK_POLL_S, left))
        self.m.nonce_halts += 1
        try:
            self.submitter.halt(reason)  # FIRST: the (persisted) halt is what matters; the event below is observability
            self._event("nonce_halt", order_id=oid, reason=reason[:200])
        finally:
            self._fault("nonce_mismatch_halt")  # whatever failed above: stop taking orders, exit code 4

    # ---- summary ----
    def summary(self) -> Dict[str, Any]:
        s = self._summary_base()
        eng = self._engine_options_summary()
        if eng is not None:  # only with the engine options on: the default summary is byte-for-byte the old one (golden)
            s["engine_options"] = eng
            s["rejections"]["skipped_balance_stale"] = self.m.skipped_balance_stale
        if self.cfg.v2_guard_replaces_gate:
            s["v2_gate_skipped"] = self.m.v2_gate_skipped
            s["v2_guard_check_failed"] = self.m.v2_guard_check_failed
            s["v2_guard_check_failed_by_reason"] = dict(self.m.v2_guard_check_failed_by_reason)
            s["v2_shadow_gate_error"] = self.m.v2_shadow_gate_error
            s["v2_shadow_table"] = {
                "guard_pass_gate_ok": self.m.v2_shadow_table["guard_pass_gate_ok"],
                "guard_pass_gate_fail": self.m.v2_shadow_table["guard_pass_gate_fail"],
                "guard_fail_gate_ok": self.m.v2_shadow_table["guard_fail_gate_ok"],
                "guard_fail_gate_fail": self.m.v2_shadow_table["guard_fail_gate_fail"],
                "guard_eval_error": self.m.v2_shadow_table["guard_eval_error"],
            }
        if self.cfg.v2_guard_band != "exact":
            s["v2_guard_band"] = self.cfg.v2_guard_band
            s["v2_guard_adverse_frac"] = self.cfg.v2_guard_adverse_frac
            s["v2_guard_favorable_bps"] = self.cfg.v2_guard_favorable_bps
            s["v2_guard_band_max_excess_bps"] = self.cfg.v2_guard_band_max_excess_bps
            s["v2_guard_band_fallback_exact"] = self.m.v2_guard_band_fallback_exact
            s["v2_guard_band_fallback_large_excess"] = self.m.v2_guard_band_fallback_large_excess
            if self.cfg.mode == "refuse":
                s["refuse_guard_comparison"] = {
                    "exact_guard_pass": self.m.exact_guard_pass_count,
                    "band_guard_pass": self.m.band_guard_pass_count,
                }
        if getattr(self.cfg, "v2_guard_residual_cap", "off") in ("on",):
            s["v2_guard_residual_cap"] = self.cfg.v2_guard_residual_cap
        if getattr(self.cfg, "v2_guard_residual_gas", "double") in ("once",):
            s["v2_guard_residual_gas"] = self.cfg.v2_guard_residual_gas
        if isinstance(getattr(self.cfg, "min_effective_excess_bps", 0.0), (int, float)) and not isinstance(getattr(self.cfg, "min_effective_excess_bps", 0.0), bool) and self.cfg.min_effective_excess_bps > 0:
            s["min_effective_excess_bps"] = self.cfg.min_effective_excess_bps
        if getattr(self.cfg, "effective_fee_hurdle", "off") in ("on",):
            s["effective_fee_hurdle"] = self.cfg.effective_fee_hurdle
        if self.cfg.submitter_head_source == "provider":
            s["submitter_head_from_provider"] = self.m.submitter_head_from_provider
            s["submitter_head_rpc_fallback"] = self.m.submitter_head_rpc_fallback
        if self.cfg.gas_price_cache == "background":
            s["gas_price_cache_hits"] = self.m.gas_price_cache_hits
            s["gas_price_cache_stale_fallbacks"] = self.m.gas_price_cache_stale_fallbacks
            s["gas_price_refresh_ok"] = self._bg_gas_price_cache.stats()["refresh_ok"] if self._bg_gas_price_cache else 0
            s["gas_price_refresh_failed"] = self._bg_gas_price_cache.stats()["refresh_failed"] if self._bg_gas_price_cache else 0
        if self.cfg.gas_price_stale_ok_s > 0:
            s["gas_price_stale_ok_s"] = self.cfg.gas_price_stale_ok_s
            s["gas_price_stale_served"] = self.m.gas_price_stale_served
            s["gas_price_sync_fallback"] = self.m.gas_price_sync_fallback
            s["stale_served"] = self.m.gas_price_stale_served
            s["sync_fallback"] = self.m.gas_price_sync_fallback
        if self.cfg.head_anchor_refresh == "background":
            s["head_anchor_fallback_sync"] = self.m.head_anchor_fallback_sync
            if self._bg_anchor_refresher is not None:
                stats = self._bg_anchor_refresher.stats()
                s["head_anchor_refresh_ok"] = stats["refresh_ok"]
                s["head_anchor_refresh_failed"] = stats["refresh_failed"]
        if self.cfg.send_keepalive == "on" or self.cfg.send_uncertain_receipt_check_s > 0:
            sub = self.submitter
            s["send_keepalive_pings"] = sub.send_keepalive_pings if sub is not None else 0
            s["send_keepalive_failures"] = sub.send_keepalive_failures if sub is not None else 0
            s["send_reconnects_idle"] = sub.send_reconnects_idle if sub is not None else 0
            s["send_uncertain_recovered"] = sub.send_uncertain_recovered if sub is not None else 0
            s["send_uncertain_unrecovered"] = sub.send_uncertain_unrecovered if sub is not None else 0
        if getattr(self, "_trace", None) is not None:
            try:
                self._trace.flush(timeout=0.5)
            except Exception:
                pass
            s["latency_trace"] = {
                "enabled": True,
                "orders_traced": self._trace.orders_traced,
                "write_errors": self._trace.write_errors,
                "latency_trace_write_errors": self._trace.write_errors,
                "latency_trace_dropped": getattr(self._trace, "dropped_orders", 0),
                "trace_file": str(self._trace.trace_file),
            }
        if self.late_log_tracker and getattr(self.late_log_tracker, "enabled", False):
            s["dropped_late_log"] = self.m.dropped_late_log
            if "rejections" in s and isinstance(s["rejections"], dict):
                s["rejections"]["dropped_late_log"] = self.m.dropped_late_log
        return s

    def _engine_options_summary(self) -> Optional[Dict[str, Any]]:
        cfg = self.cfg
        if cfg.order_source == "file" and self.head_provider is None and self._balance_cache is None and not cfg.nonce_local:
            return None
        m = self.m
        return {
            "order_source": cfg.order_source,
            "head_provider": None if self.head_provider is None else {"used": m.head_provider_used, "fallbacks_to_rpc": m.head_provider_fallbacks,
                                                                      "rejected_implausible": m.head_provider_rejected},
            "balance_cache": None if self._balance_cache is None else dict(self._balance_cache.stats(), skipped_balance_stale=m.skipped_balance_stale),
            "nonce_local": None if not cfg.nonce_local else {"checks_ok": m.nonce_checks_ok, "halts": m.nonce_halts, "retries": m.nonce_check_retries,
                                                            "local_nonce": self._nonce},
        }

    def _summary_base(self) -> Dict[str, Any]:
        m = self.m
        return {
            "mode": self.cfg.mode,
            "stage": self.cfg.stage,
            "stop_reason": self.stop_reason,
            "exit_code": self.exit_code,
            "elapsed_s": round(self.clock.monotonic() - self._started_mono, 3),
            "orders_file": str(self.cfg.orders_path),
            "orders_seen": m.orders_seen,
            "orders_processed": m.orders_processed,
            "duplicates": m.duplicates,
            "would_send": m.would_send,
            "signed_dry": m.signed,
            "refused_at_send_raw": m.refused_at_send_raw,
            "sent": m.sent,
            "settled": dict(m.settled),
            "rejections": {
                "freshness_stale": m.dropped_stale,
                "freshness_age_unknown": m.dropped_age_unknown,
                "plan": dict(m.rej_plan),
                "governor": dict(m.rej_governor),
                "other": dict(m.rej_other),
                "simulation_not_ok": {k: v for k, v in m.sim_classes.items() if k != OK_PROFIT},
                "skipped_rpc_budget": m.skipped_rpc_budget,
                "skipped_head_lag": m.skipped_head_lag,
                "skipped_dead_at_latest": m.skipped_dead_at_latest,
                "skipped_window_margin": m.skipped_window_margin,
                "skipped_superseded": m.skipped_superseded,
                "skipped_fast_rate_limited": m.skipped_fast_rate_limited,
                "skipped_gate_head_unavailable": m.skipped_gate_head_unavailable,
            },
            "window_margin": {
                # measured at signing time in dry_sign / refuse / live: what maxBlock / deadline really leave
                "block_margin": _dist(m.block_margin), "deadline_margin_s": _dist(m.deadline_margin_s),
                "min_block_margin": self.cfg.min_block_margin, "min_deadline_margin_s": self.cfg.min_deadline_margin_s,
                "skipped_window_margin": m.skipped_window_margin,
            },
            "latest_gate_classes": {k: m.latest_gate_classes.get(k, 0) for k in SIM_CLASSES},
            "simulation_classes": {k: m.sim_classes.get(k, 0) for k in SIM_CLASSES},
            "simulation_classes_at_quote_block": {k: m.sim_classes_quote_block.get(k, 0) for k in SIM_CLASSES},
            "simulation_classes_at_latest": {k: m.sim_classes_latest.get(k, 0) for k in SIM_CLASSES},
            "head_lag": {
                "blocks_behind_quote_block": _dist(m.head_lag_blocks),  # N - head at the first read (>0 = RPC behind)
                "n_behind": sum(1 for v in m.head_lag_blocks if v > 0),
                "wait_ms": _dist(m.head_wait_ms),
                "skipped_head_lag": m.skipped_head_lag,
            },
            "queue_backlog": {
                # orders are processed strictly one after another: rows still waiting behind the one being started,
                # the age (detected_at -> processing start) of every order, the tailer -> start delay, and the age
                # of the orders that were dropped as stale (see RUNBOOK: known limitation)
                "backlog_rows": _dist(m.backlog_rows),
                "detect_to_start_ms": _dist(m.detect_to_start_ms),
                "observe_to_start_ms": _dist(m.observe_to_start_ms),
                "dropped_stale": m.dropped_stale,
                "dropped_stale_age_ms": _dist(m.stale_age_ms),
                # R20-LIVE-SPEED
                "queue_policy": self.cfg.queue_policy,
                "skipped_superseded": m.skipped_superseded,
                "superseded_per_pick": _dist(m.superseded_per_pick),
                "dropped_stale_in_head_wait": m.dropped_stale_head_wait,
                "processed_detect_to_start_ms": _dist(m.processed_detect_to_start_ms),  # age at the start of the orders that were really worked on
            },
            "plan_params": {
                "slack_blocks": self.plan_cfg.slack_blocks, "slack_seconds": self.plan_cfg.slack_seconds,
                "gas_limit_est": self.plan_cfg.gas_limit_est, "gas_limit_multiplier": self.cfg.gas_limit_multiplier,
                "max_head_wait_ms": self.cfg.max_head_wait_ms, "head_poll_ms": self.cfg.head_poll_ms,
                "also_latest": self.cfg.also_latest, "queue_policy": self.cfg.queue_policy, "max_spend_wei": self.cfg.max_spend_wei,
                "max_clock_behind_s": self.cfg.max_clock_behind_s, "max_clock_ahead_s": self.cfg.max_clock_ahead_s,
            },
            "gas_estimate": _dist(m.gas_estimates),
            "latency_ms": {
                "observe_to_sign": _dist(m.observe_to_sign_ms),
                "detect_to_sign": _dist(m.detect_to_sign_ms),
            },
            "rpc": {
                "max_calls": self.budget.max_calls, "used": self.budget.calls, "refused_after_cap": self.budget.refused,
                "by_method": dict(self.budget.by_method),
            },
            "fast_read": {
                # OFF by default. The URL carries the API key: only host + REDACTED are ever shown. With it on, EVERY read
                # (runner + submitter) goes there (rpc.used counts them; Chainstack bills RU per call); never the public RPC.
                "enabled": self.fast_limiter is not None,
                "endpoint": self.fast_display,
                "source": ("secrets_file" if self.cfg.fast_read_secrets_file is not None else
                           ("env_var:" + str(self.cfg.fast_read_endpoint_env) if self.cfg.fast_read_endpoint_env else None)),
                "max_rps": self.cfg.fast_read_max_rps if self.fast_limiter is not None else None,
                "calls": self.budget.calls if self.fast_limiter is not None else 0,
                "http_requests": self.fast_limiter.http_requests if self.fast_limiter is not None else 0,
                "http_429": self.fast_limiter.http_429 if self.fast_limiter is not None else 0,
                "slot_waits": self.fast_limiter.slot_waits if self.fast_limiter is not None else 0,
                "refused_rate_limited": self.fast_limiter.refused if self.fast_limiter is not None else 0,
                "skipped_fast_rate_limited": m.skipped_fast_rate_limited,
                "header_not_found_retries": m.header_not_found_retries,
                "max_head_seen": self._max_head,
            },
            "fast_path": {
                # --live-fast-path (OFF by default; refuse / live only; in simulate / dry_sign it is accepted and ignored)
                "requested": bool(self.cfg.live_fast_path),
                "enabled": self.fast_path,
                "orders": m.fp_orders,
                "gate_ok": m.fp_gate_ok,
                "submitted": m.fp_submitted,
                "reads_per_order": _dist(m.fp_reads_per_order),  # budgeted reads from processing start to the end of submit()
                "reads_per_order_histogram": {str(int(k)): v for k, v in sorted(Counter(m.fp_reads_per_order).items())},
                "observe_to_sign_ms": _dist(m.fp_observe_to_sign_ms),
                "gas_limit_fixed": self._fast_gas_limit() if self.fast_path else None,
                **({"gate_skipped": self.m.v2_gate_skipped} if self.cfg.v2_guard_replaces_gate else {}),
            },
            "durability": dict(
                {
                    "mode": self.cfg.durability_mode,
                    "deferred_fsyncs": self.durability.deferred_fsyncs if hasattr(self, "durability") else 0,
                    "deferred_flush_batches": self.durability.deferred_flush_batches if hasattr(self, "durability") else 0,
                },
                **({k: v for k, v in self.durability.stats().items() if k not in ("mode", "deferred_fsyncs", "deferred_flush_batches")} if hasattr(self, "durability") else {})
            ),
            "rpc_channel": self.budget.channel,
            "rpc_errors": m.rpc_errors,
            "bad_order_lines": self.tailer.bad_lines if self.tailer is not None else 0,
            "unresolved_orders": list(self.unresolved),
            "startup_checks": self.startup_checks,
            "eth_usd_start": self.eth_usd_start,
            "eth_usd_source": getattr(self, "eth_usd_source", None),
            "eoa_floor_skipped": self._eoa_floor_skipped,
            "limits_file": str(self.cfg.limits_file), "limits_sha256": self.limits.source_sha256, "limits_approved": self.limits.approved,
            "state_dir": str(self.state_root), "stage_state": (self._read_runner_state() or {}).get("stage") if self.cfg.mode == "live" else None,
            "executor": {"address": self.sim_to, "state_basis": "override" if self.override_mode else "deployed",
                         "runtime_sha256_pinned": self.pins.runtime_sha256, "build_info_sha256": self.pins.build_info_sha256},
            **(
                {
                    "hook_allowlist_orders": m.hook_allowlist_orders,
                    "hook_gate_kept": m.hook_gate_kept,
                }
                if self.cfg.v4_hook_allowlist is not None
                else {}
            ),
        }

    def write_summary(self) -> None:
        text = self._scrub(json.dumps(self.summary(), indent=2, sort_keys=True, default=str))
        ls._write_private_file(str(self.out_dir / "runner_summary.json.tmp"), text, exclusive=False)
        os.replace(self.out_dir / "runner_summary.json.tmp", self.out_dir / "runner_summary.json")

    # ---- external order source (R20-ENGINE): the caller drives startup() / process_order() and ends with finish() ----
    @property
    def stopped(self) -> bool:
        return self._stop

    def check_stop_conditions(self) -> bool:
        """The two checks at the head of run()'s loop (--max-runtime-s, kill file), for a caller that owns the loop. -> stopped?"""
        if self.cfg.max_runtime_s is not None and self.clock.monotonic() - self._started_mono >= self.cfg.max_runtime_s:
            self.request_stop("max_runtime_reached")
        elif kill_file_present(self.cfg.kill_file):
            self.request_stop("kill_file_present")
        return self._stop

    def abort_startup(self, reason: str) -> None:
        """What run() does when startup() fails (exit code, stop reason, event), then finish(): for a caller that owns the loop."""
        self.exit_code = EXIT_STARTUP
        self.stop_reason = f"startup_check_failed: {reason}"
        self._event("startup_failed", error=reason[:300])
        self.finish()

    def finish(self) -> None:
        """The end of run(): book what is still in flight as unresolved, write runner_summary.json, close budget / submitter."""
        if self._bg_gas_price_cache is not None:
            try:
                self._bg_gas_price_cache.close()
            except Exception:  # noqa: BLE001
                pass
        if self._bg_anchor_refresher is not None:
            try:
                self._bg_anchor_refresher.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            if not self._post_settlement_done.is_set():
                self._post_settlement_done.wait(timeout=10.0)
            self._await_post_settlement()
        except BaseException as exc:  # noqa: BLE001
            self.exit_code = EXIT_FAULT
            self._fault("post_settlement_failed_at_finish")
        if hasattr(self, "durability"):
            self.durability.flush()
        if self._balance_cache is not None:
            try:
                self._balance_cache.close()
            except Exception:  # noqa: BLE001 -- never let it skip the summary / the submitter's state lock below
                pass
        self._apply_durability_error()
        if self.ledger is not None:
            for e in self.ledger.in_flight():
                if not any(u.get("order_id") == e["order_id"] for u in self.unresolved):
                    self.unresolved.append({"order_id": e["order_id"], "tx_hash": e.get("tx_hash"), "state": e.get("state")})
        try:
            self.write_summary()
        finally:
            if self.tailer is not None:
                self.tailer.close()
            self.budget.close()
            if self.submitter is not None:
                self.submitter.close()

    # ---- main loop ----
    def run(self) -> int:
        if self.tailer is None:
            raise RuntimeError("run() needs an order tailer: with order_source == 'external' the caller drives process_order() and finish()")
        try:
            try:
                self.startup()
            except StartupCheckFailed as exc:
                self.exit_code = EXIT_STARTUP
                self.stop_reason = f"startup_check_failed: {exc}"
                self._event("startup_failed", error=str(exc)[:300])
                return self.exit_code
            except fast_read.FastRateLimited:
                self.exit_code = EXIT_STARTUP
                self.stop_reason = "startup_check_failed: fast read endpoint rate limited (HTTP 429 back-off exhausted)"
                self._event("startup_failed", error=self.stop_reason)
                return self.exit_code
            self._event("started", mode=self.cfg.mode, orders_file=str(self.cfg.orders_path))
            while not self._stop:
                if self.cfg.max_runtime_s is not None and self.clock.monotonic() - self._started_mono >= self.cfg.max_runtime_s:
                    self.request_stop("max_runtime_reached")
                    break
                if kill_file_present(self.cfg.kill_file):
                    self.request_stop("kill_file_present")
                    break
                recs = self.tailer.poll()
                if not recs:
                    self.clock.sleep(self.cfg.poll_interval_s)
                    continue
                observed = self.clock.monotonic()
                try:
                    picked = self._pick_orders(recs)
                except Exception as exc:  # noqa: BLE001 -- fail closed, like a failure inside process_order
                    self._event("internal_error", error=f"{type(exc).__name__}: {exc}"[:300])
                    self._fault(f"internal_error:{type(exc).__name__}")
                    break
                for rec, backlog in picked:
                    if self._stop:
                        break
                    try:
                        self.process_order(rec, observed, backlog=backlog)
                    except Exception as exc:  # noqa: BLE001 -- fail closed: stop on ANY unexpected error
                        self._event("internal_error", error=f"{type(exc).__name__}: {exc}"[:300])
                        self._fault(f"internal_error:{type(exc).__name__}")
                        break
                    self.write_summary()
            return self.exit_code
        finally:
            self.finish()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
class _ArgSink:
    """Wraps an argparse parser: add_argument() silently drops the options in `skip` (the host parser already declares them)."""

    def __init__(self, parser: argparse.ArgumentParser, skip: Tuple[str, ...]) -> None:
        self._parser = parser
        self._skip = frozenset(skip)

    def add_argument(self, *names: str, **kw: Any) -> Any:
        if names and names[0] in self._skip:
            return None
        return self._parser.add_argument(*names, **kw)

    def add_mutually_exclusive_group(self, **kw: Any) -> Any:
        return self._parser.add_mutually_exclusive_group(**kw)


def add_live_runner_args(parser: argparse.ArgumentParser, *, include_sources: bool = True, require_out_dir: bool = True,
                         skip: Tuple[str, ...] = ()) -> None:
    """The micro-live runner's CLI definition, shared by live_runner and the in-process engine (tools/live/engine.py), which adds it to the
    shadow runner's parser: include_sources=False (no --session-dir / --orders-file: the engine feeds the orders itself),
    require_out_dir=False, skip=<options the host parser already declares: they must exist there, else ValueError>.
    With the defaults this is exactly the old build_arg_parser() definition."""
    missing = [o for o in skip if o not in parser._option_string_actions]
    if missing:
        raise ValueError(f"skipped options must already exist on the host parser: {missing}")
    p = _ArgSink(parser, skip)
    if include_sources:
        src = p.add_mutually_exclusive_group(required=True)
        src.add_argument("--session-dir", type=Path, help="shadow session directory (follows <dir>/shadow_orders.jsonl)")
        src.add_argument("--orders-file", type=Path, help="explicit shadow_orders.jsonl path")
    p.add_argument("--out-dir", type=Path, required=require_out_dir, help="runner output dir (created 0700)")
    p.add_argument("--mode", choices=MODES, default="simulate")
    p.add_argument("--tax-cache", type=Path, required=True, dest="tax_cache",
                   help="rh_tax_probe_cache.json (REQUIRED in every mode; use the day's freshly refreshed cache)")
    p.add_argument("--limits-file", type=Path, default=DEFAULT_LIMITS_PATH)
    p.add_argument("--stage", choices=STAGES, default=None, help="limits [stages.<name>] (required when the file defines stages)")
    p.add_argument("--eth-usd", type=float, default=None,
                   help="ETH/USD used to convert USD caps at load time (default: newest eth_price_usd_used in the shadow orders file)")
    p.add_argument("--executor-address", default=None, help="deployed ArbExecutor (V1 or V2, EIP-55). Omit => state-override rehearsal")
    p.add_argument("--owner-address", default=None, help="eth_call sender for --mode simulate against a deployed executor")
    p.add_argument("--key-file", type=Path, default=None, help="owner key FILE (0600, dir 0700); never passed on the command line")
    p.add_argument("--pool-whitelist", type=Path, default=None, dest="pool_whitelist")
    p.add_argument("--max-order-age-ms", type=float, default=DEFAULT_MAX_ORDER_AGE_MS)
    p.add_argument("--age-field", default="detected_at_utc", help="order timestamp used for freshness (epoch seconds)")
    p.add_argument("--max-rpc-calls", type=int, default=DEFAULT_MAX_RPC_CALLS, help="hard cap on ALL RPC calls (eth_call/estimateGas included)")
    p.add_argument("--max-orders", type=int, default=None, help="hard cap on orders (REQUIRED in --mode live)")
    p.add_argument("--max-runtime-s", type=float, default=None)
    p.add_argument("--kill-file", default=ls.DEFAULT_KILL_FILE, help="live: ABSOLUTE path (no ~) whose parent exists")
    p.add_argument("--state-dir", type=Path, default=None,
                   help="Governor + ledger + submitter + runner state: ABSOLUTE path, REQUIRED in --mode live; the SAME dir for canary and window")
    p.add_argument("--first-run", action="store_true", default=False,
                   help="live: the state dir may only be created with this flag (the very first canary run); otherwise a missing state file is refused")
    p.add_argument("--conditional-ttl-s", type=int, default=None, help="live: send conditionally (timestampMax = now + N s)")
    p.add_argument("--read-rpc-url", default=ls.READ_RPC_URL, help="must be on the host allow-list (RH public RPC)")
    p.add_argument("--poll-interval-ms", type=float, default=20.0)
    p.add_argument("--gas-limit-multiplier", type=float, default=DEFAULT_GAS_LIMIT_MULTIPLIER)
    p.add_argument("--max-fee-multiplier", type=float, default=DEFAULT_MAX_FEE_MULTIPLIER)
    p.add_argument("--gas-limit-est", type=int, default=None, help="override the limits file's plan gas_limit_est")
    p.add_argument("--max-spend-wei", type=int, default=DEFAULT_RUNNER_MAX_SPEND_WEI,
                   help="session spend cap (default 1e15 wei); live: must not exceed the EOA balance at startup")
    p.add_argument("--max-clock-behind-s", type=float, default=MAX_CLOCK_BEHIND_S,
                   help="startup: refuse if the local clock is SLOWER than the latest block timestamp by more than this")
    p.add_argument("--max-clock-ahead-s", type=float, default=MAX_CLOCK_AHEAD_S,
                   help="startup: refuse if the local clock is FASTER than the latest block timestamp by more than this")
    p.add_argument("--first-run-marker-dir", type=Path, default=None,
                   help="live --first-run: directory of the external first-run marker (default ~/rh/secrets; must NOT be inside the state dir)")
    p.add_argument("--min-block-margin", type=int, default=MIN_BLOCK_MARGIN, help="pre-send: skip unless maxBlock - head >= this")
    p.add_argument("--min-deadline-margin-s", type=float, default=MIN_DEADLINE_MARGIN_S, help="pre-send: skip unless deadline - now >= this")
    p.add_argument("--receipt-timeout-s", type=float, default=30.0)
    p.add_argument("--max-head-wait-ms", type=float, default=DEFAULT_MAX_HEAD_WAIT_MS,
                   help="wait at most this long for the public RPC head to reach the shadow quote block N; then skip (skipped_head_lag)")
    p.add_argument("--head-poll-ms", type=float, default=DEFAULT_HEAD_POLL_MS, help="eth_blockNumber poll interval while waiting (50-100 recommended)")
    p.add_argument("--also-latest", action=argparse.BooleanOptionalAction, default=True,
                   help="also simulate on `latest` (sim_at_latest: is the opportunity still alive now?); --no-also-latest to skip")
    p.add_argument("--eth-usd-drift-max", type=float, default=DEFAULT_ETH_USD_DRIFT_MAX)
    p.add_argument("--queue-policy", choices=QUEUE_POLICIES, default=DEFAULT_QUEUE_POLICY,
                   help="newest (default): per poll batch only the newest order is worked on, the rest is skipped_superseded without any RPC; "
                        "fifo: every order in arrival order (old behaviour)")
    p.add_argument("--fast-read-secrets-file", type=Path, default=None, metavar="PATH",
                   help="OFF by default. Dotenv file (same format as the shadow's --secrets-file) whose RH_SHADOW_RPC_HTTP_URL is a Chainstack URL "
                        "(it contains an API key: the URL is never passed on the command line). When set, EVERY read of the runner and the submitter "
                        "goes to that endpoint instead of the public RPC (no fallback). The send endpoint stays the sequencer. "
                        "SAFETY REVIEW REQUIRED before use (RUNBOOK)")
    p.add_argument("--fast-read-endpoint-env", default=None, metavar="ENV_VAR_NAME",
                   help="alternative to --fast-read-secrets-file: the NAME of an environment variable holding the URL")
    p.add_argument("--fast-read-host", default=None, metavar="HOST",
                   help="optional: the loaded fast URL's host must EQUAL this (it must end with a Chainstack domain either way)")
    p.add_argument("--fast-read-max-rps", type=float, default=fast_read.DEFAULT_MAX_RPS,
                   help="process-local rate limit on the fast endpoint (default 8; the Chainstack account is shared with the shadow, ~25 RPS in total, the shadow limits itself to 22)")
    p.add_argument("--live-fast-path", action="store_true", default=False, dest="live_fast_path",
                   help="OFF by default; only acts in --mode refuse / live (ignored in simulate / dry_sign). Drops the diagnostic eth_call / eth_estimateGas on N: "
                        "the signing plan is built from max(N, highest head seen), gas_limit = ceil(gas_limit_est x multiplier) (fixed), and ONE final-gate "
                        "eth_call pinned to the highest head seen decides send / don't send (must be OK_PROFIT). Governor, the four keys, signer / submitter "
                        "guard rails and the pre-charge margin checks are unchanged. With --fast-read-*: the rate limiter gets a burst of 6 tokens. "
                        "Explicitly approved by the user on 10/2 (RUNBOOK)")
    p.add_argument("--governor-live-trading-config-flag", action="store_true", default=False)
    p.add_argument(ls.CLI_FLAG, action="store_true", dest="i_understand_this_sends_real_transactions")
    p.add_argument("--executor-version", choices=["v1", "v2"], default="v1", help="executor version (v1 or v2, default v1)")
    p.add_argument("--v2-guard-replaces-gate", choices=["off", "on"], default="off", help="V2 guard replaces final gate eth_call")
    p.add_argument("--submitter-head-source", choices=["rpc", "provider"], default="rpc", help="submitter head block source")
    p.add_argument("--gas-price-cache", choices=["sync", "background"], default="sync", help="gas price cache mode")
    p.add_argument("--gas-price-refresh-s", type=float, default=1.0, help="gas price background refresh interval in seconds")
    p.add_argument("--gas-price-refresh-max-per-hour", type=int, default=3600, help="gas price background refresh max attempts per hour")
    p.add_argument("--gas-price-stale-ok-s", type=float, default=0.0,
                   help="serve stale cached gas price up to this age in seconds (0 or 3-15, default 0=off)")
    p.add_argument("--send-keepalive", choices=["off", "on"], default="off", help="send keepalive mode (off or on, default off)")
    p.add_argument("--send-idle-reconnect-s", type=float, default=20.0, help="idle reconnect threshold in seconds (default 20.0)")
    p.add_argument("--send-keepalive-interval-s", type=float, default=15.0, help="keepalive ping interval in seconds (default 15.0)")
    p.add_argument("--send-keepalive-max-per-hour", type=int, default=300, help="max keepalive pings per rolling hour (default 300)")
    p.add_argument("--send-uncertain-receipt-check-s", type=float, default=0.0, help="check receipt on transport error in seconds (default 0.0, 0=off)")
    p.add_argument("--v2-guard-band", choices=["exact", "profit_band"], default="exact", help="V2 guard band mode: exact (default) or profit_band")
    p.add_argument("--v2-guard-adverse-frac", type=float, default=0.5, help="fraction of excess_bps allowed in adverse direction (default 0.5, 0 < f <= 0.5)")
    p.add_argument("--v2-guard-favorable-bps", type=float, default=500.0, help="favorable price bound in bps (default 500, 0 < v <= 2000)")
    p.add_argument("--v2-guard-band-max-excess-bps", type=float, default=1000.0, help="max excess_bps before falling back to exact guards (default 1000, 0 < v <= 2000)")
    p.add_argument("--v2-guard-residual-cap", choices=["off", "on"], default="off", help="cap guard band by residual margin ((est_gross - minProfit - gas) / 2) (default off)")
    p.add_argument("--v2-guard-residual-gas", choices=["double", "once"], default="double", help="residual gas deduction mode in guard band calculation: double (default) or once")
    p.add_argument("--min-effective-excess-bps", type=float, default=0.0, help="reject plan if effective excess_bps < X (default 0.0=off)")
    p.add_argument("--effective-fee-hurdle", choices=["off", "on"], default="off", help="use effective fee for hurdle and excess calculation (default off)")
    p.add_argument("--latency-trace", choices=("off", "on"), default="off", help="per-order timing and latency instrumentation (default off)")
    p.add_argument("--head-anchor-refresh", choices=["off", "background"], default="off", help="head anchor refresh mode (off or background, default off)")
    p.add_argument("--head-anchor-refresh-s", type=float, default=5.0, help="head anchor refresh interval in seconds (default 5.0, 1 <= v <= 10)")
    p.add_argument("--dedupe-reserve-fsync", choices=["off", "on"], default="off", help="skip duplicate reserve fsync when amount and target match existing reservation")
    p.add_argument("--await-head-mode", choices=["poll", "event"], default="poll", help="await head mode in v2 guard path (poll or event, default poll)")
    p.add_argument("--receipt-poll-interval-s", type=float, default=0.5, help="receipt polling sleep interval in seconds (default 0.5, 0.1 <= v <= 1.0)")
    p.add_argument("--async-post-settlement", choices=["off", "on"], default="off", help="async post-settlement balance refresh and nonce check (default off)")
    p.add_argument("--allow-modeled-hook-dynfee", choices=["off", "on"], default="off", help="allow V4 pools with dynamic fee (0x800000) if hook is modeled and trusted (default off)")
    p.add_argument("--v4-hook-models", type=str, default="", help="comma-separated list of modeled V4 hook addresses")
    p.add_argument("--spend-cap-settle-actual", choices=["off", "on"], default="off", help="settle submitter spend cap from actual receipt cost (default off)")
    p.add_argument("--presend-durability", choices=["strict", "journal"], default="strict",
                   help="presend durability mode: strict (default, 4 fsyncs) or journal (single intent fsync)")
    p.add_argument("--node-read-http", default=None,
                   help="own Nitro node HTTP read RPC (e.g. http://172.31.19.150:8547): ALL reads (quotes, head, gas, balance, nonce, receipt) go there instead of "
                        "the Chainstack / public RPC. Needs --node-read-ws and --node-read-allow-host. Sends still go ONLY to the official sequencer https host")
    p.add_argument("--node-read-ws", default=None,
                   help="own Nitro node WS (e.g. ws://172.31.19.150:8548): the log subscription goes there (engine; the shadow session reads it). Needs --node-read-http")
    p.add_argument("--node-read-allow-host", default=None,
                   help="the node's EXACT host: an RFC1918 private IPv4 literal (10/8, 172.16/12, 192.168/16). Plain http/ws is allowed ONLY for this host; "
                        "both node URLs must name it exactly")
    p.add_argument("--ru-limit-mode", choices=["chainstack", "off"], default="chainstack",
                   help="chainstack (default): the Chainstack RU budget / degradation ladder as before. off: RU is still counted (ru_meter.jsonl) but never limits "
                        "or degrades anything -- only allowed together with the node read endpoints. --max-rpc-calls / --cu-budget stay in force")
    p.add_argument("--node-max-lag-blocks", type=int, default=3,
                   help="node mode startup: refuse to start when the node's head is more than this many blocks behind the official read RPC (default 3)")


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="R20-LIVE-RUN micro-live runner (tails a shadow session's orders).")
    add_live_runner_args(p)
    return p


def config_from_args(args: argparse.Namespace) -> RunnerConfig:
    orders_file, session_dir = getattr(args, "orders_file", None), getattr(args, "session_dir", None)  # the engine's CLI has neither
    orders = orders_file or (session_dir / "shadow_orders.jsonl" if session_dir is not None else None)
    return RunnerConfig(
        mode=args.mode, orders_path=(Path(orders) if orders is not None else None), out_dir=args.out_dir, tax_cache_path=args.tax_cache,
        limits_file=args.limits_file, stage=args.stage, eth_usd=args.eth_usd, executor_address=args.executor_address,
        owner_address=args.owner_address, key_file=args.key_file, pool_whitelist_path=args.pool_whitelist,
        max_order_age_ms=args.max_order_age_ms, age_field=args.age_field, max_rpc_calls=args.max_rpc_calls,
        max_orders=args.max_orders, max_runtime_s=args.max_runtime_s, kill_file=args.kill_file,
        state_dir=args.state_dir, first_run=args.first_run, conditional_ttl_s=args.conditional_ttl_s,
        read_rpc_url=args.read_rpc_url, poll_interval_s=args.poll_interval_ms / 1000.0,
        gas_limit_multiplier=args.gas_limit_multiplier, max_fee_multiplier=args.max_fee_multiplier,
        gas_limit_est=args.gas_limit_est, max_spend_wei=args.max_spend_wei, receipt_timeout_s=args.receipt_timeout_s,
        max_clock_behind_s=args.max_clock_behind_s, max_clock_ahead_s=args.max_clock_ahead_s,
        first_run_marker_dir=args.first_run_marker_dir, min_block_margin=args.min_block_margin, min_deadline_margin_s=args.min_deadline_margin_s,
        max_head_wait_ms=args.max_head_wait_ms, head_poll_ms=args.head_poll_ms, also_latest=args.also_latest,
        eth_usd_drift_max=args.eth_usd_drift_max, queue_policy=args.queue_policy,
        fast_read_secrets_file=args.fast_read_secrets_file, fast_read_endpoint_env=args.fast_read_endpoint_env,
        fast_read_host=args.fast_read_host, fast_read_max_rps=args.fast_read_max_rps, live_fast_path=args.live_fast_path,
        governor_live_trading_config_flag=args.governor_live_trading_config_flag,
        i_understand_this_sends_real_transactions=args.i_understand_this_sends_real_transactions,
        executor_version=getattr(args, "executor_version", "v1"),
        v2_guard_replaces_gate=(getattr(args, "v2_guard_replaces_gate", "off") == "on"),
        submitter_head_source=getattr(args, "submitter_head_source", "rpc"),
        gas_price_cache=getattr(args, "gas_price_cache", "sync"),
        gas_price_refresh_s=float(getattr(args, "gas_price_refresh_s", 1.0)),
        gas_price_refresh_max_per_hour=int(getattr(args, "gas_price_refresh_max_per_hour", 3600)),
        durability_mode=getattr(args, "durability_mode", MODE_STRICT),
        send_keepalive=getattr(args, "send_keepalive", "off"),
        send_idle_reconnect_s=float(getattr(args, "send_idle_reconnect_s", 20.0)),
        send_keepalive_interval_s=float(getattr(args, "send_keepalive_interval_s", 15.0)),
        send_keepalive_max_per_hour=int(getattr(args, "send_keepalive_max_per_hour", 300)),
        send_uncertain_receipt_check_s=float(getattr(args, "send_uncertain_receipt_check_s", 0.0)),
        v2_guard_band=getattr(args, "v2_guard_band", "exact"),
        v2_guard_adverse_frac=float(getattr(args, "v2_guard_adverse_frac", 0.5)),
        v2_guard_favorable_bps=float(getattr(args, "v2_guard_favorable_bps", 500.0)),
        v2_guard_band_max_excess_bps=float(getattr(args, "v2_guard_band_max_excess_bps", 1000.0)),
        v2_guard_residual_cap=getattr(args, "v2_guard_residual_cap", "off"),
        v2_guard_residual_gas=getattr(args, "v2_guard_residual_gas", "double"),
        min_effective_excess_bps=float(getattr(args, "min_effective_excess_bps", 0.0)),
        effective_fee_hurdle=getattr(args, "effective_fee_hurdle", "off"),
        v4_hook_allowlist=getattr(args, "v4_hook_allowlist", None),
        latency_trace=getattr(args, "latency_trace", "off"),
        head_anchor_refresh=getattr(args, "head_anchor_refresh", "off"),
        head_anchor_refresh_s=float(getattr(args, "head_anchor_refresh_s", 5.0)),
        dedupe_reserve_fsync=getattr(args, "dedupe_reserve_fsync", "off"),
        await_head_mode=getattr(args, "await_head_mode", "poll"),
        receipt_poll_interval_s=float(getattr(args, "receipt_poll_interval_s", 0.5)),
        async_post_settlement=getattr(args, "async_post_settlement", "off"),
        allow_modeled_hook_dynfee=getattr(args, "allow_modeled_hook_dynfee", "off"),
        v4_hook_models=getattr(args, "v4_hook_models", ""),
        gas_price_stale_ok_s=float(getattr(args, "gas_price_stale_ok_s", 0.0)),
        spend_cap_settle_actual=getattr(args, "spend_cap_settle_actual", "off"),
        presend_durability=getattr(args, "presend_durability", "strict"),
        node_read_http=getattr(args, "node_read_http", None),
        node_read_ws=getattr(args, "node_read_ws", None),
        node_read_allow_host=getattr(args, "node_read_allow_host", None),
        ru_limit_mode=getattr(args, "ru_limit_mode", "chainstack"),
        node_max_lag_blocks=int(getattr(args, "node_max_lag_blocks", 3)),
    )


def install_signal_handlers(runner: LiveRunner) -> None:
    def _h(signum: int, _frame: Any) -> None:
        runner.request_stop(f"signal:{signal.Signals(signum).name}")

    signal.signal(signal.SIGTERM, _h)
    signal.signal(signal.SIGINT, _h)
    if runner.submitter is not None:
        # LiveSubmitter.install_signal_handlers() (stop.json) chained behind the runner's flag-setting callback
        runner.submitter.install_signal_handlers(lambda name: runner.request_stop(f"signal:{name}"))


_URL_RE = re.compile(r"https?://[^\s'\"<>]+")


def scrub_text(text: str, secrets: Any = ()) -> str:
    """Everything the process prints goes through this: known secrets (the fast URL and its key) and ANY URL on a Chainstack
    host become REDACTED, whatever produced the text (a message, an exception, a stop reason)."""
    for sec in secrets:
        if sec and sec in text:
            text = text.replace(sec, fast_read.REDACTED)

    def _url(mo: Any) -> str:
        host = (urlparse(mo.group(0)).hostname or "").lower()
        return mo.group(0) if not host.endswith(".chainstack.com") else fast_read.redacted_display(host)

    return _URL_RE.sub(_url, text)


def main(argv: Optional[List[str]] = None) -> int:
    args = build_arg_parser().parse_args(argv)
    try:
        runner = LiveRunner(config_from_args(args))
    except ConfigError as exc:
        print(scrub_text(f"[live_runner] config error: {exc}"), file=sys.stderr)
        return EXIT_CONFIG
    install_signal_handlers(runner)
    try:
        code = runner.run()
        if code == EXIT_OK and runner.exit_code != EXIT_OK:
            code = runner.exit_code
    except Exception as exc:  # noqa: BLE001 -- nothing escapes as a raw traceback: it could carry the fast URL
        print(runner._scrub(scrub_text(f"[live_runner] fatal {type(exc).__name__}: {exc}")), file=sys.stderr)
        return EXIT_FAULT
    print(runner._scrub(scrub_text(f"[live_runner] exit {code}: {runner.stop_reason}; summary at {runner.out_dir / 'runner_summary.json'}")))
    return code


if __name__ == "__main__":
    sys.exit(main())
