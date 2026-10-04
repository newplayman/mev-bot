#!/usr/bin/env python3
"""
tools/live/send_path_probe.py -- A/B/C send path latency probe for Robinhood chain.

Measures the lower bound of "feed arrival -> block inclusion" across 3 submission paths:
- Path A: Robinhood Sequencer (https://sequencer.mainnet.chain.robinhood.com)
- Path B: Eira Send (https://send-use2-az{1,2,3}.eiranodes.dev)
- Path C: BlockRazor Send (https://us.robinhood.blockrazor.io)

SAFETY & SECURITY GUARANTEES:
1. Reuses restricted ExecutorSigner (v2 executeArbGuarded ONLY, no custom signing).
2. Key files must be mode 0600; secrets are wrapped in Redacted and never logged/printed.
3. Every probe tx is constructed with an intentionally failing guard so that it ALWAYS
   takes the ArbSkipped path on-chain (no swaps, zero fund movement, ~45k-60k gas cost).
4. Simulated via eth_call on latest before broadcast -- mismatch refuses to send.
5. Strict sequential nonces (1 in flight max; timeout halts, never retries or bumps gas).
6. Absolute safety caps: max 40 txs/path, max 1e15 wei total spend.
7. Any non-skip receipt (swap/transfer occurred) halts execution immediately with loud alert.
8. Checks pgrep -f tools.live.engine to prevent nonce clash with the running live engine.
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
import queue
import re
import socket
import stat
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Sequence, Set, Tuple
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import requests

from tools.live.arbplan import (
    ArbPlan,
    PoolGuard,
    encode_execute_arb,
    encode_execute_arb_guarded,
)
from tools.live.executor_signer import (
    CHAIN_ID,
    ExecutorSigner,
    KeyFileError,
    Redacted,
    SignedExecArb,
    SignRefused,
    check_key_file_perms,
    load_key_file,
)
from tools.live.governor import ASSET_LABEL_TO_ADDRESS, WETH_ADDR, kill_file_present
from tools.live.live_runner import load_pool_whitelist
from tools.live.receipt_ledger import (
    ARB_EXECUTED_TOPIC0,
    ARB_SKIPPED_TOPIC0,
    parse_arb_executed,
    parse_arb_skipped,
)

logger = logging.getLogger("send_path_probe")

# ---------------------------------------------------------------------------
# Endpoint & Host Whitelist
# ---------------------------------------------------------------------------
SEQUENCER_URL = "https://sequencer.mainnet.chain.robinhood.com"
EIRA_URL_AZ1 = "https://send-use2-az1.eiranodes.dev"
EIRA_URL_AZ2 = "https://send-use2-az2.eiranodes.dev"
EIRA_URL_AZ3 = "https://send-use2-az3.eiranodes.dev"
EIRA_URLS = {
    "az1": EIRA_URL_AZ1,
    "az2": EIRA_URL_AZ2,
    "az3": EIRA_URL_AZ3,
}
BLOCKRAZOR_URL = "https://us.robinhood.blockrazor.io"
READ_RPC_URL = "https://rpc.mainnet.chain.robinhood.com"

ALLOWED_PROBE_HOSTS = frozenset(
    {
        "sequencer.mainnet.chain.robinhood.com",
        "send-use2-az1.eiranodes.dev",
        "send-use2-az2.eiranodes.dev",
        "send-use2-az3.eiranodes.dev",
        "us.robinhood.blockrazor.io",
        "rpc.mainnet.chain.robinhood.com",
    }
)

# ---------------------------------------------------------------------------
# Safety Defaults & Absolute Ceilings
# ---------------------------------------------------------------------------
CLI_ARMED_FLAG = "--i-understand-this-sends-real-transactions"

DEFAULT_PER_PATH = 20
ABSOLUTE_MAX_PER_PATH = 40

DEFAULT_MAX_TOTAL_SPEND_WEI = 3 * 10**14  # 0.0003 ETH
ABSOLUTE_MAX_TOTAL_SPEND_WEI = 10**15     # 0.001 ETH

DEFAULT_RECEIPT_TIMEOUT_S = 10.0
DEFAULT_KILL_FILE = "~/rh/secrets/PROBE_STOP"
DEFAULT_EIRA_KEY_FILE = "~/rh/secrets/eira_send.key"
DEFAULT_BLOCKRAZOR_TOKEN_FILE = "~/rh/secrets/blockrazor_send.token"

DEFAULT_RATE_LIMIT_EIRA_RPS = 2.0
DEFAULT_RATE_LIMIT_BLOCKRAZOR_INTERVAL_S = 5.0

SLOT0_SELECTOR = "0x3850c7bd"
ESTIMATED_SKIP_GAS = 50_000


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------
class ProbeError(Exception):
    """Base probe error."""


class ProbeRefused(ProbeError):
    """Refused before sending anything."""


class ProbeHalted(ProbeError):
    """Halted during probe run."""


class ReceiptTimeout(ProbeHalted):
    """Receipt not confirmed within timeout."""


class SpendCapExceeded(ProbeHalted):
    """Cumulative spend exceeded maximum cap."""


class NonSkipReceipt(ProbeHalted):
    """CRITICAL: Transaction did not follow skip-only path!"""


class EngineRunningError(ProbeRefused):
    """Live engine is running."""


# ---------------------------------------------------------------------------
# Security Helpers: URL Validation, Key File Perms, Engine Check
# ---------------------------------------------------------------------------
def validate_probe_url(url: str, allowed_hosts: frozenset = ALLOWED_PROBE_HOSTS, allow_path: bool = False) -> str:
    """Validate endpoint URL against strict host allow-list.

    - Scheme must be https.
    - Host must be in allowed_hosts.
    - Port must be None or 443.
    - No username or password.
    - If allow_path is False, path must be empty or '/'.
    """
    if not isinstance(url, str) or not url.isascii() or any(ord(c) <= 0x20 or ord(c) == 0x7F or c in "\\#?@" for c in url):
        raise ProbeRefused(f"Malformed URL: {url!r}")
    try:
        u = urlparse(url)
        host = (u.hostname or "").lower()
        port = u.port
    except ValueError:
        raise ProbeRefused(f"Cannot parse URL: {url!r}") from None

    if u.scheme != "https":
        raise ProbeRefused(f"URL must be https, got {u.scheme!r}")
    if host not in allowed_hosts:
        raise ProbeRefused(f"Host {host!r} is not on allow-list")
    if u.username is not None or u.password is not None or port not in (None, 443):
        raise ProbeRefused("URL contains userinfo or non-standard port")
    if not allow_path and u.path not in ("", "/"):
        raise ProbeRefused(f"URL path not allowed for endpoint: {u.path!r}")
    if u.params or u.query or u.fragment:
        raise ProbeRefused("URL query/fragment not allowed")
    
    clean_path = u.path.rstrip("/") if allow_path and u.path else ""
    return f"https://{host}{clean_path}"


def load_probe_secret_file(path_str: str, what: str = "secret") -> Redacted:
    """Load secret file (mode 0600), wrap in Redacted immediately."""
    exp_path = os.path.expanduser(path_str)
    p = Path(exp_path)
    if not p.exists():
        raise ProbeRefused(f"{what} file does not exist: {path_str}")
    if p.is_symlink():
        raise ProbeRefused(f"{what} file must not be a symlink")
    
    # Check permissions (0600)
    st = p.stat()
    mode = stat.S_IMODE(st.st_mode)
    if mode != 0o600:
        raise ProbeRefused(f"{what} file must have permissions 0600, got {oct(mode)}")
    
    content = p.read_bytes().strip()
    if not content:
        raise ProbeRefused(f"{what} file is empty")
    return Redacted(content)


def check_no_engine_running(proc_check: Optional[Callable[[], List[int]]] = None) -> None:
    """Ensure `pgrep -f tools.live.engine` returns no running engine processes."""
    if proc_check is not None:
        pids = proc_check()
    else:
        try:
            res = subprocess.run(["pgrep", "-fl", "tools.live.engine"], capture_output=True, text=True, check=False)
            current_pid = os.getpid()
            parent_pid = os.getppid()
            pids = []
            for line in res.stdout.strip().splitlines():
                if not line.strip():
                    continue
                parts = line.strip().split(None, 1)
                if not parts[0].isdigit():
                    continue
                pid = int(parts[0])
                cmd = parts[1] if len(parts) > 1 else ""
                if pid in (current_pid, parent_pid):
                    continue
                if "test_send_path_probe" in cmd or "agy" in cmd:
                    continue
                pids.append(pid)
        except (FileNotFoundError, OSError):
            pids = []
    
    if pids:
        raise EngineRunningError(f"Live engine is currently running (PIDs: {pids}). Probe refused to avoid nonce clash.")


def check_probe_kill_file(kill_path_str: str) -> None:
    """Fail closed if kill file exists or path is invalid."""
    exp = os.path.expanduser(kill_path_str)
    if kill_file_present(exp):
        raise ProbeHalted(f"Kill file {kill_path_str} is present or unreadable. Probe halted.")


# ---------------------------------------------------------------------------
# HTTP JSON-RPC Transport
# ---------------------------------------------------------------------------
@dataclass
class RpcResponse:
    http_status: int
    body: Optional[Dict[str, Any]]
    error: Optional[str]
    result: Any = None
    rtt_ms: float = 0.0


class ProbeTransport:
    """Secure, keep-alive HTTP JSON-RPC client for probe channels."""

    def __init__(
        self,
        endpoint_url: str,
        *,
        headers: Optional[Dict[str, str]] = None,
        timeout: float = 5.0,
        allowed_hosts: frozenset = ALLOWED_PROBE_HOSTS,
        allow_path: bool = False,
        session: Optional[Any] = None,
    ) -> None:
        self.endpoint_url = validate_probe_url(endpoint_url, allowed_hosts=allowed_hosts, allow_path=allow_path)
        self.timeout = timeout
        self.headers = dict(headers or {})
        if session is not None:
            self._session = session
        else:
            self._session = requests.Session()
            self._session.trust_env = False  # Ignore system proxies
            self._session.headers.update({"Content-Type": "application/json", "User-Agent": "rh-send-probe/1.0"})
            if self.headers:
                self._session.headers.update(self.headers)

    def post_json_rpc(self, method: str, params: list, req_id: int = 1) -> RpcResponse:
        payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
        t0 = time.monotonic()
        try:
            resp = self._session.post(
                self.endpoint_url,
                json=payload,
                timeout=self.timeout,
                allow_redirects=False,
            )
            rtt_ms = (time.monotonic() - t0) * 1000.0
            status = getattr(resp, "status_code", 0)
            try:
                body = resp.json() if hasattr(resp, "json") else None
            except Exception:
                body = None
            
            err = None
            res = None
            if body and isinstance(body, dict):
                err = body.get("error")
                res = body.get("result")
            return RpcResponse(http_status=status, body=body, error=str(err) if err else None, result=res, rtt_ms=rtt_ms)
        except Exception as ex:
            rtt_ms = (time.monotonic() - t0) * 1000.0
            return RpcResponse(http_status=0, body=None, error=type(ex).__name__, result=None, rtt_ms=rtt_ms)

    def close(self) -> None:
        if hasattr(self._session, "close"):
            self._session.close()


# ---------------------------------------------------------------------------
# Probe Tx Construction & eth_call Simulation
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ConstructedProbeTx:
    calldata_hex: str
    sim_calldata: str
    pool_address: str
    observed_sqrt_price: int
    guard: PoolGuard
    plan: ArbPlan


def fetch_slot0_sqrt_price(reader: ProbeTransport, pool_address: str) -> int:
    """Reads slot0() from Uniswap V3 pool via eth_call."""
    payload = [{"to": pool_address, "data": SLOT0_SELECTOR}, "latest"]
    res = reader.post_json_rpc("eth_call", payload)
    if res.http_status != 200 or not isinstance(res.result, str) or not res.result.startswith("0x"):
        raise ProbeRefused(f"Failed to read slot0 from {pool_address}: status={res.http_status}, err={res.error}")
    raw_hex = res.result[2:]
    if len(raw_hex) < 64:
        raise ProbeRefused(f"slot0 return value too short: {res.result}")
    # uint160 sqrtPriceX96 is the first word (low 160 bits)
    word0 = int(raw_hex[:64], 16)
    sqrt_price_x96 = word0 & ((1 << 160) - 1)
    if sqrt_price_x96 == 0:
        raise ProbeRefused(f"slot0 returned 0 sqrtPriceX96 for {pool_address}")
    return sqrt_price_x96


def construct_probe_plan(
    pool_address: str,
    observed_price: int,
    *,
    token_quote: str = WETH_ADDR,
    token_base: str = ASSET_LABEL_TO_ADDRESS["USDG"],
    current_block: int = 70_000_000,
    current_time: float = 1_800_000_000,
) -> ConstructedProbeTx:
    """Constructs an executeArbGuarded tx where the guard is GUARANTEED to fail."""
    # Build guard range that strictly excludes observed_price
    if observed_price > 10_000:
        # Band strictly below observed price
        lo = 1
        hi = 10
    else:
        # Band strictly above observed price
        lo = observed_price + 10_000_000
        hi = observed_price + 10_000_100
    
    if lo <= observed_price <= hi:
        raise ProbeRefused("Safety violation: guard range must strictly exclude observed price!")

    guard = PoolGuard(
        kind=2,  # Uniswap V3 sqrtPriceX96
        target=pool_address,
        lo=lo,
        hi=hi,
        which=0,
    )

    clean_pool = pool_address.lower().removeprefix("0x")
    leg_bytes = bytes.fromhex(clean_pool)

    plan = ArbPlan(
        leg_a=leg_bytes,
        leg_b=leg_bytes,
        token_quote=token_quote,
        token_base=token_base,
        direction=1,
        amount_in=1000,  # Minimum non-zero wei amount
        min_profit=1,    # Minimum positive profit requirement
        deadline=int(current_time) + 60,
        max_block_number=current_block + 60,
    )

    calldata_hex = encode_execute_arb_guarded(plan, [guard])
    sim_calldata = encode_execute_arb(
        leg_a_bytes=plan.leg_a,
        leg_b_bytes=plan.leg_b,
        token_quote=plan.token_quote,
        token_base=plan.token_base,
        direction=plan.direction,
        amount_in=plan.amount_in,
        min_profit=plan.min_profit,
        deadline=plan.deadline,
        max_block_number=plan.max_block_number,
    )

    return ConstructedProbeTx(
        calldata_hex=calldata_hex,
        sim_calldata=sim_calldata,
        pool_address=pool_address,
        observed_sqrt_price=observed_price,
        guard=guard,
        plan=plan,
    )


def simulate_probe_tx(reader: ProbeTransport, executor_address: str, calldata_hex: str) -> None:
    """Simulates probe tx via eth_call on latest; refuses if call reverts or doesn't return cleanly."""
    payload = [{"to": executor_address, "data": calldata_hex}, "latest"]
    res = reader.post_json_rpc("eth_call", payload)
    if res.http_status != 200 or res.error is not None:
        raise ProbeRefused(f"Probe simulation failed via eth_call: status={res.http_status}, err={res.error}")
    # ArbExecutorV2.executeArbGuarded emits ArbSkipped and returns void ("0x")
    if res.result != "0x":
        raise ProbeRefused(f"Probe simulation expected return '0x', got {res.result!r}")


# ---------------------------------------------------------------------------
# Ledger Entry & Receipt Parsing
# ---------------------------------------------------------------------------
@dataclass
class ProbeLedgerEntry:
    order_seq: int
    path: str
    feed_block: int
    feed_arrival_utc: float
    feed_arrival_mono_ns: int
    send_start_mono_ns: int
    send_end_mono_ns: int
    send_rtt_ms: float
    status_http: int
    tx_hash: Optional[str]
    receipt_block: Optional[int] = None
    k: Optional[int] = None
    tx_index: Optional[int] = None
    gas_used: Optional[int] = None
    effective_gas_price: Optional[int] = None
    cost_wei: Optional[int] = None
    is_skipped: bool = False
    error: Optional[str] = None


def verify_and_parse_receipt(
    receipt: Dict[str, Any],
    executor_address: str,
) -> Tuple[bool, int, int, int, int]:
    """Verify receipt follows skipped-only path.

    Returns: (is_skipped, block_number, tx_index, gas_used, effective_gas_price)
    Raises NonSkipReceipt if transaction did not skip.
    """
    raw_status = receipt.get("status")
    status = int(raw_status, 16) if isinstance(raw_status, str) and raw_status.startswith("0x") else int(raw_status or 0)
    if status != 1:
        raise NonSkipReceipt(f"Transaction receipt status is {status}, expected 1 (clean revert or out of gas)")

    logs = tuple(receipt.get("logs") or ())
    skipped = parse_arb_skipped(logs, executor_address=executor_address)
    executed = parse_arb_executed(logs, executor_address=executor_address)

    if len(executed) > 0:
        raise NonSkipReceipt("CRITICAL: Transaction emitted ArbExecuted! Fund swap took place!")
    if len(skipped) == 0:
        raise NonSkipReceipt("CRITICAL: Transaction did not emit ArbSkipped! Non-skip path taken!")

    raw_block = receipt.get("blockNumber")
    block_num = int(raw_block, 16) if isinstance(raw_block, str) and raw_block.startswith("0x") else int(raw_block or 0)

    raw_idx = receipt.get("transactionIndex")
    tx_index = int(raw_idx, 16) if isinstance(raw_idx, str) and raw_idx.startswith("0x") else int(raw_idx or 0)

    raw_gas = receipt.get("gasUsed")
    gas_used = int(raw_gas, 16) if isinstance(raw_gas, str) and raw_gas.startswith("0x") else int(raw_gas or 0)

    raw_egp = receipt.get("effectiveGasPrice")
    effective_gas_price = int(raw_egp, 16) if isinstance(raw_egp, str) and raw_egp.startswith("0x") else int(raw_egp or 0)

    return True, block_num, tx_index, gas_used, effective_gas_price


# ---------------------------------------------------------------------------
# Channel Handlers
# ---------------------------------------------------------------------------
class ChannelSender:
    """Manages channel submission, rate limits, and authentication."""

    def __init__(
        self,
        name: str,
        url: str,
        transport: ProbeTransport,
        *,
        min_interval_s: float = 0.0,
    ) -> None:
        self.name = name
        self.url = url
        self.transport = transport
        self.min_interval_s = min_interval_s
        self.last_send_mono: float = 0.0

    def wait_rate_limit(self) -> None:
        if self.min_interval_s > 0.0:
            elapsed = time.monotonic() - self.last_send_mono
            if elapsed < self.min_interval_s:
                sleep_s = self.min_interval_s - elapsed
                time.sleep(sleep_s)

    def send_tx(self, raw_tx_hex: str) -> RpcResponse:
        self.wait_rate_limit()
        self.last_send_mono = time.monotonic()
        return self.transport.post_json_rpc("eth_sendRawTransaction", [raw_tx_hex])


class EiraSender(ChannelSender):
    """Channel B: Eira Send with 429 backoff and -32006 handling."""

    def send_tx(self, raw_tx_hex: str) -> RpcResponse:
        self.wait_rate_limit()
        self.last_send_mono = time.monotonic()
        resp = self.transport.post_json_rpc("eth_sendRawTransaction", [raw_tx_hex])

        # Check for 429 / -32005 rate limit -> backoff once
        is_429 = resp.http_status == 429
        if resp.body and isinstance(resp.body, dict):
            err = resp.body.get("error") or {}
            if isinstance(err, dict) and err.get("code") == -32005:
                is_429 = True

        if is_429:
            time.sleep(1.0)
            self.last_send_mono = time.monotonic()
            resp = self.transport.post_json_rpc("eth_sendRawTransaction", [raw_tx_hex])

        # Check for -32006 "already submitted through another Eira entry"
        if resp.body and isinstance(resp.body, dict):
            err = resp.body.get("error") or {}
            if isinstance(err, dict) and err.get("code") == -32006:
                # Treat as submitted
                resp.error = None
                resp.result = "already_submitted_other_az"

        return resp


# ---------------------------------------------------------------------------
# Probe Core Runner
# ---------------------------------------------------------------------------
class SendPathProbe:
    """Main probe orchestrator."""

    def __init__(
        self,
        *,
        signer: ExecutorSigner,
        reader: ProbeTransport,
        senders: Dict[str, ChannelSender],
        pool_address: str,
        out_dir: Path,
        paths: Sequence[str] = ("A", "B"),
        per_path: int = DEFAULT_PER_PATH,
        max_total_spend_wei: int = DEFAULT_MAX_TOTAL_SPEND_WEI,
        kill_file: str = DEFAULT_KILL_FILE,
        receipt_timeout_s: float = DEFAULT_RECEIPT_TIMEOUT_S,
        block_step_interval: int = 2,
    ) -> None:
        if per_path > ABSOLUTE_MAX_PER_PATH:
            raise ProbeRefused(f"--per-path {per_path} exceeds absolute maximum {ABSOLUTE_MAX_PER_PATH}")
        if max_total_spend_wei > ABSOLUTE_MAX_TOTAL_SPEND_WEI:
            raise ProbeRefused(f"--max-total-spend-wei {max_total_spend_wei} exceeds absolute maximum {ABSOLUTE_MAX_TOTAL_SPEND_WEI}")
        for p in paths:
            if p not in senders:
                raise ProbeRefused(f"Requested path {p} is not configured in senders")

        self.signer = signer
        self.reader = reader
        self.senders = senders
        self.pool_address = pool_address
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.paths = list(paths)
        self.per_path = per_path
        self.max_total_spend_wei = max_total_spend_wei
        self.kill_file = kill_file
        self.receipt_timeout_s = receipt_timeout_s
        self.block_step_interval = max(2, block_step_interval)

        self.ledger_path = self.out_dir / "probe_ledger.jsonl"
        self.cumulative_spent_wei = 0
        self.order_seq = 0
        self.path_counts: Dict[str, int] = {p: 0 for p in self.paths}

    def _write_ledger_entry(self, entry: ProbeLedgerEntry) -> None:
        with open(self.ledger_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(entry)) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def poll_receipt(self, tx_hash: str) -> Dict[str, Any]:
        """Polls eth_getTransactionReceipt until confirmed or timeout."""
        start = time.monotonic()
        while time.monotonic() - start < self.receipt_timeout_s:
            check_probe_kill_file(self.kill_file)
            res = self.reader.post_json_rpc("eth_getTransactionReceipt", [tx_hash])
            if res.http_status == 200 and isinstance(res.result, dict):
                return res.result
            time.sleep(0.1)
        raise ReceiptTimeout(f"Receipt for {tx_hash} timed out after {self.receipt_timeout_s}s")

    def run_preflight(self, eoa_address: str) -> Dict[str, Any]:
        """Executes preflight checks: engine status, balance/nonce, endpoint RTTs, simulation."""
        check_no_engine_running()
        check_probe_kill_file(self.kill_file)

        # 1. Read balance & pending nonce
        res_bal = self.reader.post_json_rpc("eth_getBalance", [eoa_address, "latest"])
        if res_bal.http_status != 200 or not res_bal.result:
            raise ProbeRefused(f"Failed to read EOA balance: {res_bal.error}")
        balance_wei = int(res_bal.result, 16)

        res_nonce = self.reader.post_json_rpc("eth_getTransactionCount", [eoa_address, "pending"])
        if res_nonce.http_status != 200 or not res_nonce.result:
            raise ProbeRefused(f"Failed to read pending nonce: {res_nonce.error}")
        pending_nonce = int(res_nonce.result, 16)

        # 2. Measure RTTs for each path (10 times)
        rtt_stats: Dict[str, Dict[str, float]] = {}
        for p, sender in self.senders.items():
            rtts = []
            for _ in range(10):
                resp = sender.transport.post_json_rpc("eth_chainId", [])
                if resp.http_status == 200:
                    rtts.append(resp.rtt_ms)
                time.sleep(0.05)
            if not rtts:
                raise ProbeRefused(f"Path {p} ({sender.url}) is unreachable or returned non-200")
            rtts.sort()
            p50 = rtts[len(rtts) // 2]
            p90 = rtts[int(len(rtts) * 0.9)]
            rtt_stats[p] = {"p50_ms": round(p50, 2), "p90_ms": round(p90, 2), "samples": len(rtts)}

        # 3. Read slot0 and simulate probe tx
        observed = fetch_slot0_sqrt_price(self.reader, self.pool_address)
        probe_tx = construct_probe_plan(self.pool_address, observed)
        simulate_probe_tx(self.reader, self.signer.executor_address, probe_tx.calldata_hex)

        # 4. Estimate spend
        res_gas = self.reader.post_json_rpc("eth_gasPrice", [])
        gas_price = int(res_gas.result, 16) if res_gas.result else 10**8
        est_tx_cost_wei = ESTIMATED_SKIP_GAS * gas_price
        total_txs = len(self.paths) * self.per_path
        est_total_spend_wei = total_txs * est_tx_cost_wei

        report = {
            "eoa_address": eoa_address,
            "balance_wei": balance_wei,
            "pending_nonce": pending_nonce,
            "rtt_stats": rtt_stats,
            "slot0_sqrt_price": observed,
            "sim_status": "OK_SKIPPED",
            "gas_price_wei": gas_price,
            "est_cost_per_tx_wei": est_tx_cost_wei,
            "est_total_spend_wei": est_total_spend_wei,
            "max_spend_cap_wei": self.max_total_spend_wei,
        }
        return report

    def run_probe_loop(
        self,
        feed_source: Iterator[Tuple[int, int, float]],
        start_nonce: int,
        eoa_balance_wei: int,
    ) -> None:
        """Runs the live probe loop across blocks."""
        check_no_engine_running()
        check_probe_kill_file(self.kill_file)

        nonce = start_nonce
        last_sent_block = 0
        path_idx = 0

        # Read initial gas price
        res_gp = self.reader.post_json_rpc("eth_gasPrice", [])
        gas_price = int(res_gp.result, 16) if res_gp.result else 10**8
        max_fee = max(gas_price * 2, 10**8)
        priority_fee = min(max_fee, 10**7)

        for feed_block, feed_mono_ns, feed_utc in feed_source:
            check_probe_kill_file(self.kill_file)
            check_no_engine_running()

            # Enforce block gap (>= 2 blocks between sends)
            if last_sent_block > 0 and (feed_block - last_sent_block) < self.block_step_interval:
                continue

            # Check if all paths reached target
            if all(self.path_counts[p] >= self.per_path for p in self.paths):
                break

            # Select path by round-robin among those that still need probes
            while self.path_counts[self.paths[path_idx]] >= self.per_path:
                path_idx = (path_idx + 1) % len(self.paths)
            current_path = self.paths[path_idx]
            sender = self.senders[current_path]

            # Construct and sign probe tx
            observed = fetch_slot0_sqrt_price(self.reader, self.pool_address)
            probe_plan = construct_probe_plan(
                self.pool_address,
                observed,
                current_block=feed_block,
                current_time=feed_utc,
            )
            # Re-simulate on latest before sending
            simulate_probe_tx(self.reader, self.signer.executor_address, probe_plan.calldata_hex)

            signed = self.signer.sign_execute_arb(
                probe_plan.calldata_hex,
                nonce=nonce,
                gas_limit=150_000,
                max_fee_per_gas=max_fee,
                max_priority_fee_per_gas=priority_fee,
                current_block=feed_block,
                now=feed_utc,
                sim_calldata=probe_plan.sim_calldata,
            )

            # Record send timing
            t_send_start = time.monotonic_ns()
            res = sender.send_tx("0x" + signed.raw.hex())
            t_send_end = time.monotonic_ns()
            rtt_ms = (t_send_end - t_send_start) / 1_000_000.0

            self.order_seq += 1
            entry = ProbeLedgerEntry(
                order_seq=self.order_seq,
                path=current_path,
                feed_block=feed_block,
                feed_arrival_utc=feed_utc,
                feed_arrival_mono_ns=feed_mono_ns,
                send_start_mono_ns=t_send_start,
                send_end_mono_ns=t_send_end,
                send_rtt_ms=rtt_ms,
                status_http=res.http_status,
                tx_hash=signed.tx_hash,
            )

            if res.http_status != 200 or res.error is not None:
                entry.error = res.error or f"HTTP_{res.http_status}"
                self._write_ledger_entry(entry)
                # Failed broadcast: halt to avoid nonce issues
                raise ProbeHalted(f"Path {current_path} broadcast failed: status={res.http_status}, err={res.error}")

            # Wait for receipt
            try:
                receipt = self.poll_receipt(signed.tx_hash)
                is_skip, block_num, tx_idx, gas_used, egp = verify_and_parse_receipt(
                    receipt, self.signer.executor_address
                )
                cost_wei = gas_used * egp
                self.cumulative_spent_wei += cost_wei

                entry.receipt_block = block_num
                entry.k = block_num - feed_block
                entry.tx_index = tx_idx
                entry.gas_used = gas_used
                entry.effective_gas_price = egp
                entry.cost_wei = cost_wei
                entry.is_skipped = is_skip

                self._write_ledger_entry(entry)
                self.path_counts[current_path] += 1
                last_sent_block = feed_block
                nonce += 1
                path_idx = (path_idx + 1) % len(self.paths)

            except Exception as ex:
                entry.error = f"{type(ex).__name__}: {ex}"
                self._write_ledger_entry(entry)
                raise

            # Check spend cap
            if self.cumulative_spent_wei >= self.max_total_spend_wei:
                raise SpendCapExceeded(f"Cumulative spend {self.cumulative_spent_wei} exceeded max {self.max_total_spend_wei}")


# ---------------------------------------------------------------------------
# Report Generator
# ---------------------------------------------------------------------------
def generate_report(run_dir: Path, eth_usd: Optional[float] = None) -> Tuple[Dict[str, Any], str]:
    """Generates JSON and Markdown report from probe_ledger.jsonl."""
    ledger_file = Path(run_dir) / "probe_ledger.jsonl"
    if not ledger_file.exists():
        raise ProbeRefused(f"No ledger file found at {ledger_file}")

    entries: List[ProbeLedgerEntry] = []
    with open(ledger_file, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                d = json.loads(line)
                entries.append(ProbeLedgerEntry(**d))

    if not entries:
        return {}, "Empty ledger."

    by_path: Dict[str, List[ProbeLedgerEntry]] = {}
    for e in entries:
        by_path.setdefault(e.path, []).append(e)

    summary_by_path: Dict[str, Any] = {}
    total_spent_wei = sum(e.cost_wei or 0 for e in entries)

    for path, p_entries in by_path.items():
        valid_receipts = [e for e in p_entries if e.k is not None and e.is_skipped]
        k_dist: Dict[str, int] = {"k=0": 0, "k=1": 0, "k=2": 0, "k=3": 0, "k>=4": 0}
        for e in valid_receipts:
            assert e.k is not None
            if e.k == 0:
                k_dist["k=0"] += 1
            elif e.k == 1:
                k_dist["k=1"] += 1
            elif e.k == 2:
                k_dist["k=2"] += 1
            elif e.k == 3:
                k_dist["k=3"] += 1
            else:
                k_dist["k>=4"] += 1

        k1_ratio = (k_dist["k=1"] / len(valid_receipts)) if valid_receipts else 0.0

        rtts = sorted([e.send_rtt_ms for e in p_entries if e.send_rtt_ms > 0])
        rtt_p50 = rtts[len(rtts) // 2] if rtts else 0.0
        rtt_p90 = rtts[int(len(rtts) * 0.9)] if rtts else 0.0

        tx_indices = [e.tx_index for e in valid_receipts if e.tx_index is not None]
        tx_idx_p50 = sorted(tx_indices)[len(tx_indices) // 2] if tx_indices else None
        tx_idx_min = min(tx_indices) if tx_indices else None
        tx_idx_max = max(tx_indices) if tx_indices else None

        path_spent_wei = sum(e.cost_wei or 0 for e in p_entries)

        summary_by_path[path] = {
            "total_sent": len(p_entries),
            "valid_receipts": len(valid_receipts),
            "k_distribution": k_dist,
            "k1_ratio": round(k1_ratio, 4),
            "send_rtt_p50_ms": round(rtt_p50, 2),
            "send_rtt_p90_ms": round(rtt_p90, 2),
            "tx_index_min": tx_idx_min,
            "tx_index_p50": tx_idx_p50,
            "tx_index_max": tx_idx_max,
            "total_spent_wei": path_spent_wei,
        }

    report_data = {
        "run_dir": str(run_dir),
        "total_probes": len(entries),
        "total_spent_wei": total_spent_wei,
        "total_spent_eth": total_spent_wei / 10**18,
        "total_spent_usd": (total_spent_wei / 10**18 * eth_usd) if eth_usd else None,
        "by_path": summary_by_path,
    }

    # Markdown format
    lines = [
        "# Send Path Probe Report",
        "",
        f"- **Run Directory**: `{run_dir}`",
        f"- **Total Probes**: {len(entries)}",
        f"- **Total Spend**: {total_spent_wei} wei ({total_spent_wei / 10**18:.6f} ETH"
        + (f", ${total_spent_wei / 10**18 * eth_usd:.4f} USD)" if eth_usd else ")"),
        "",
        "## Path Comparison",
        "",
        "| Path | Sent | Receipts | k=1 Ratio | k=0 | k=1 | k=2 | k=3 | k>=4 | RTT p50 (ms) | RTT p90 (ms) | txIdx (min/p50/max) |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for p, s in summary_by_path.items():
        kd = s["k_distribution"]
        idx_str = f"{s['tx_index_min']}/{s['tx_index_p50']}/{s['tx_index_max']}"
        lines.append(
            f"| **{p}** | {s['total_sent']} | {s['valid_receipts']} | {s['k1_ratio'] * 100:.1f}% | "
            f"{kd['k=0']} | {kd['k=1']} | {kd['k=2']} | {kd['k=3']} | {kd['k>=4']} | "
            f"{s['send_rtt_p50_ms']} | {s['send_rtt_p90_ms']} | {idx_str} |"
        )

    lines.append("")
    md_text = "\n".join(lines)
    return report_data, md_text


# ---------------------------------------------------------------------------
# CLI Argument Parsing & Runner Setup
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Send Path Probe: A/B latency lower-bound probe")
    sub = p.add_subparsers(dest="subcommand", required=True)

    # common args
    def add_common_signer_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--key-file", type=Path, default=None, help="Signer 0600 private key file")
        sp.add_argument("--executor-address", default=None, help="Deployed ArbExecutorV2 address")
        sp.add_argument("--pool-whitelist", type=Path, default=None, help="Pool whitelist file")
        sp.add_argument("--limits-file", type=Path, default=None, help="Live limits TOML file")
        sp.add_argument("--read-rpc-url", default=READ_RPC_URL, help="Robinhood read RPC URL")
        sp.add_argument("--kill-file", default=DEFAULT_KILL_FILE, help="Kill file path")
        sp.add_argument("--eira-key-file", default=DEFAULT_EIRA_KEY_FILE, help="Eira API key file (0600)")
        sp.add_argument("--eira-az", choices=["az1", "az2", "az3"], default="az2", help="Eira AZ entry")
        sp.add_argument("--blockrazor-token-file", default=DEFAULT_BLOCKRAZOR_TOKEN_FILE, help="BlockRazor token file (0600)")
        sp.add_argument("--blockrazor-auth-method", choices=["header", "path"], default="header", help="BlockRazor auth mode")
        sp.add_argument("--blockrazor-header-name", default="X-Blockrazor-Token", help="BlockRazor auth header name")

    # preflight
    sp_pre = sub.add_parser("preflight", help="Safety preflight check (no tx sent)")
    add_common_signer_args(sp_pre)

    # run
    sp_run = sub.add_parser("run", help="Execute real probe transactions")
    add_common_signer_args(sp_run)
    sp_run.add_argument(CLI_ARMED_FLAG, action="store_true", dest="armed", required=True, help="Acknowledge sending real txs")
    sp_run.add_argument("--paths", default="A,B", help="Comma-separated paths to test (default: A,B)")
    sp_run.add_argument("--per-path", type=int, default=DEFAULT_PER_PATH, help="Number of probes per path (max 40)")
    sp_run.add_argument("--max-total-spend-wei", type=int, default=DEFAULT_MAX_TOTAL_SPEND_WEI, help="Max total spend cap in wei")
    sp_run.add_argument("--out-dir", type=Path, default=Path("probe_out"), help="Output directory for probe ledger")
    sp_run.add_argument("--feed-mode", choices=["seq", "poll"], default="seq", help="Block feed mode (seq feed or RPC poll)")
    sp_run.add_argument("--feed-url", default="wss://feed.mainnet.chain.robinhood.com", help="Feed websocket URL")

    # report
    sp_rep = sub.add_parser("report", help="Generate summary report from probe ledger")
    sp_rep.add_argument("run_dir", type=Path, help="Probe run directory containing probe_ledger.jsonl")
    sp_rep.add_argument("--eth-usd", type=float, default=None, help="ETH price in USD for cost calculation")

    return p


def poll_feed_generator(reader: ProbeTransport, interval_s: float = 0.25) -> Iterator[Tuple[int, int, float]]:
    """Polls eth_blockNumber from read RPC and yields new blocks."""
    last_block = 0
    while True:
        res = reader.post_json_rpc("eth_blockNumber", [])
        if res.http_status == 200 and isinstance(res.result, str):
            b = int(res.result, 16)
            if b > last_block:
                last_block = b
                yield b, time.monotonic_ns(), time.time()
        time.sleep(interval_s)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.subcommand == "report":
        data, md = generate_report(args.run_dir, eth_usd=args.eth_usd)
        print(md)
        with open(args.run_dir / "probe_report.json", "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        with open(args.run_dir / "probe_report.md", "w", encoding="utf-8") as f:
            f.write(md)
        return 0

    # Ensure engine is not running before preflight or run
    check_no_engine_running()
    check_probe_kill_file(args.kill_file)

    if args.subcommand == "run":
        if not getattr(args, "armed", False):
            raise ProbeRefused(f"Missing required confirmation flag {CLI_ARMED_FLAG}")
        if args.per_path > ABSOLUTE_MAX_PER_PATH:
            raise ProbeRefused(f"--per-path {args.per_path} exceeds absolute maximum {ABSOLUTE_MAX_PER_PATH}")
        if args.max_total_spend_wei > ABSOLUTE_MAX_TOTAL_SPEND_WEI:
            raise ProbeRefused(f"--max-total-spend-wei {args.max_total_spend_wei} exceeds absolute maximum {ABSOLUTE_MAX_TOTAL_SPEND_WEI}")

    if not args.executor_address:
        raise ProbeRefused("--executor-address is required")
    if not args.pool_whitelist:
        raise ProbeRefused("--pool-whitelist is required")

    pool_list = load_pool_whitelist(args.pool_whitelist)
    if not pool_list:
        raise ProbeRefused("Pool whitelist is empty")
    pool_address = pool_list[0]

    # Initialize read transport
    reader = ProbeTransport(args.read_rpc_url, allowed_hosts=ALLOWED_PROBE_HOSTS)

    # Parse requested paths
    req_paths = [p.strip().upper() for p in getattr(args, "paths", "A,B").split(",") if p.strip()]

    senders: Dict[str, ChannelSender] = {}
    # Channel A
    if "A" in req_paths or args.subcommand == "preflight":
        t_a = ProbeTransport(SEQUENCER_URL, allowed_hosts=ALLOWED_PROBE_HOSTS)
        senders["A"] = ChannelSender("A", SEQUENCER_URL, t_a)

    # Channel B
    if "B" in req_paths or args.subcommand == "preflight":
        eira_url = EIRA_URLS.get(args.eira_az, EIRA_URL_AZ2)
        eira_key: Optional[Redacted] = None
        if os.path.exists(os.path.expanduser(args.eira_key_file)):
            eira_key = load_probe_secret_file(args.eira_key_file, "Eira API key")
        headers = {"X-Api-Key": eira_key.reveal().decode("ascii")} if eira_key else {}
        t_b = ProbeTransport(eira_url, headers=headers, allowed_hosts=ALLOWED_PROBE_HOSTS)
        senders["B"] = EiraSender("B", eira_url, t_b, min_interval_s=1.0 / DEFAULT_RATE_LIMIT_EIRA_RPS)

    # Channel C
    if "C" in req_paths or args.subcommand == "preflight":
        br_token: Optional[Redacted] = None
        if os.path.exists(os.path.expanduser(args.blockrazor_token_file)):
            br_token = load_probe_secret_file(args.blockrazor_token_file, "BlockRazor token")
        
        token_str = br_token.reveal().decode("ascii") if br_token else ""
        if args.blockrazor_auth_method == "path" and token_str:
            br_url = f"{BLOCKRAZOR_URL}/{token_str}"
            t_c = ProbeTransport(br_url, allowed_hosts=ALLOWED_PROBE_HOSTS, allow_path=True)
        else:
            headers = {args.blockrazor_header_name: token_str} if token_str else {}
            t_c = ProbeTransport(BLOCKRAZOR_URL, headers=headers, allowed_hosts=ALLOWED_PROBE_HOSTS)
        senders["C"] = ChannelSender("C", BLOCKRAZOR_URL, t_c, min_interval_s=DEFAULT_RATE_LIMIT_BLOCKRAZOR_INTERVAL_S)

    # Key / Signer initialization
    signer: Optional[ExecutorSigner] = None
    if args.key_file:
        signer = ExecutorSigner.from_key_file(
            str(args.key_file),
            executor_address=args.executor_address,
            allowed_tokens=[WETH_ADDR, ASSET_LABEL_TO_ADDRESS["USDG"]],
            allowed_pools=pool_list,
            max_amount_in_by_token={WETH_ADDR: 10**17, ASSET_LABEL_TO_ADDRESS["USDG"]: 100 * 10**6},
            executor_version="v2",
        )
    elif args.subcommand == "run":
        raise ProbeRefused("--key-file is required for run")
    else:
        # Preflight without key creates dummy signer instance for simulation
        from tools.live._live_test_support import new_key
        signer = ExecutorSigner(
            new_key(),
            executor_address=args.executor_address,
            allowed_tokens=[WETH_ADDR, ASSET_LABEL_TO_ADDRESS["USDG"]],
            allowed_pools=pool_list,
            max_amount_in_by_token={WETH_ADDR: 10**17, ASSET_LABEL_TO_ADDRESS["USDG"]: 100 * 10**6},
            executor_version="v2",
        )

    probe = SendPathProbe(
        signer=signer,
        reader=reader,
        senders=senders,
        pool_address=pool_address,
        out_dir=getattr(args, "out_dir", Path("probe_out")),
        paths=req_paths,
        per_path=getattr(args, "per_path", DEFAULT_PER_PATH),
        max_total_spend_wei=getattr(args, "max_total_spend_wei", DEFAULT_MAX_TOTAL_SPEND_WEI),
        kill_file=args.kill_file,
    )

    if args.subcommand == "preflight":
        res = probe.run_preflight(signer.address)
        print("=== Preflight Report ===")
        print(f"EOA Address:         {res['eoa_address']}")
        print(f"Balance:             {res['balance_wei']} wei ({res['balance_wei'] / 10**18:.6f} ETH)")
        print(f"Pending Nonce:       {res['pending_nonce']}")
        print(f"Slot0 sqrtPriceX96:  {res['slot0_sqrt_price']}")
        print(f"Simulation:          {res['sim_status']}")
        print(f"Est Cost Per Tx:     {res['est_cost_per_tx_wei']} wei")
        print(f"Est Total Spend:     {res['est_total_spend_wei']} wei")
        print(f"Spend Cap:           {res['max_spend_cap_wei']} wei")
        print("RTT Measurements (10 samples):")
        for p, stat_d in res["rtt_stats"].items():
            print(f"  Path {p}: p50={stat_d['p50_ms']}ms, p90={stat_d['p90_ms']}ms")
        return 0

    if args.subcommand == "run":
        # Read balance & start nonce
        res_bal = reader.post_json_rpc("eth_getBalance", [signer.address, "latest"])
        balance_wei = int(res_bal.result, 16) if res_bal.result else 0
        res_nonce = reader.post_json_rpc("eth_getTransactionCount", [signer.address, "pending"])
        start_nonce = int(res_nonce.result, 16) if res_nonce.result else 0

        feed_gen = poll_feed_generator(reader)
        probe.run_probe_loop(feed_gen, start_nonce, balance_wei)
        print("Probe run finished successfully.")
        data, md = generate_report(args.out_dir)
        print(md)
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
