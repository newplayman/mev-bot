#!/usr/bin/env python3
"""
tools/live/send_path_probe.py -- A/B/C send path latency probe for Robinhood chain.

Measures the lower bound of "feed arrival -> block inclusion" across 3 submission paths:
- Path A: Robinhood Sequencer (https://sequencer.mainnet.chain.robinhood.com)
- Path B: Eira Send (https://send-use2-az{1,2,3}.eiranodes.dev / https://send.eiranodes.dev), header X-Api-Key
- Path C: BlockRazor Send (https://us.robinhood.blockrazor.io), header Authorization: Bearer <token>

SAFETY & SECURITY GUARANTEES:
1. Reuses the restricted ExecutorSigner (v2 executeArbGuarded ONLY, no custom signing, no relaxed checks).
2. Key / token files must be regular, non-symlink, mode 0600 and non-empty; they are required (for the selected
   channels) at start-up, wrapped in Redacted and never logged/printed. Credentials only ever travel in request
   HEADERS (never in a URL); every probe exception message is scrubbed of registered secrets.
3. Every probe tx is constructed with an intentionally unreachable guard (V3 sqrtPriceX96 in [1,10]) so that it
   ALWAYS takes the ArbSkipped path on-chain (no swaps, zero fund movement, ~45k-60k gas cost).
4. Pre-constructed, dual-condition simulated via eth_call (from = wallet) on latest before broadcast:
   (a) the guarded calldata succeeds and returns "0x"
   (b) the unguarded sim_calldata of the SAME plan MUST revert (JSON-RPC error on HTTP 200)
5. Strict sequential nonces (1 in flight max; timeout halts, never retries or bumps gas).
6. Absolute safety caps: max 40 txs/path, max 1e15 wei total spend; --limits-file is really enforced.
7. Any non-skip receipt halts execution immediately with a loud alert (its gas cost is still booked).
8. Checks for a running live engine fail-closed (ps parse, no substring exemptions) at start and again
   immediately before every send; the kill file is checked at the loop top and immediately before every send.
9. Time base: real feed trigger (tools.shadow.seq_feed.SeqFeedClient) with pre-built / pre-simulated / pre-signed
   transactions; at trigger time only "engine check + kill check -> send" runs. Rate-limit waiting happens BEFORE
   the transaction is armed, never after the trigger.
"""
from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import logging
import math
import os
import queue
import re
import stat
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Set, Tuple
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
    ExecutorSigner,
    Redacted,
    SignedExecArb,
)
from tools.live.governor import ASSET_LABEL_TO_ADDRESS, WETH_ADDR, kill_file_present
from tools.live.limits import LimitsError, LimitsNotApproved, LiveLimits, load_live_limits
from tools.live.live_runner import load_pool_whitelist
from tools.live.receipt_ledger import (
    parse_arb_executed,
    parse_arb_skipped,
)

logger = logging.getLogger("send_path_probe")

# ---------------------------------------------------------------------------
# Endpoint & Host Whitelist (F13)
# ---------------------------------------------------------------------------
SEQUENCER_URL = "https://sequencer.mainnet.chain.robinhood.com"
EIRA_URL_DEFAULT = "https://send.eiranodes.dev"
EIRA_URL_AZ1 = "https://send-use2-az1.eiranodes.dev"
EIRA_URL_AZ2 = "https://send-use2-az2.eiranodes.dev"
EIRA_URL_AZ3 = "https://send-use2-az3.eiranodes.dev"
EIRA_URLS = {
    "default": EIRA_URL_DEFAULT,
    "az1": EIRA_URL_AZ1,
    "az2": EIRA_URL_AZ2,
    "az3": EIRA_URL_AZ3,
}

BLOCKRAZOR_US_URL = "https://us.robinhood.blockrazor.io"
BLOCKRAZOR_GLOBAL_URL = "https://robinhood.blockrazor.io"
BLOCKRAZOR_URL = BLOCKRAZOR_US_URL

READ_RPC_URL = "https://rpc.mainnet.chain.robinhood.com"
FEED_WS_URL = "wss://feed.mainnet.chain.robinhood.com"
ALLOWED_FEED_HOSTS = frozenset({"feed.mainnet.chain.robinhood.com"})

ALLOWED_PROBE_HOSTS = frozenset(
    {
        "sequencer.mainnet.chain.robinhood.com",
        "send.eiranodes.dev",
        "send-use2-az1.eiranodes.dev",
        "send-use2-az2.eiranodes.dev",
        "send-use2-az3.eiranodes.dev",
        "us.robinhood.blockrazor.io",
        "robinhood.blockrazor.io",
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
DEFAULT_MIN_BALANCE_WEI = 2 * 10**15       # 0.002 ETH (F9)

DEFAULT_RECEIPT_TIMEOUT_S = 10.0
DEFAULT_KILL_FILE = "~/rh/secrets/PROBE_STOP"
DEFAULT_KEY_FILE = "~/rh/secrets/live_key"
DEFAULT_EIRA_KEY_FILE = "~/rh/secrets/eira_send.key"
DEFAULT_BLOCKRAZOR_TOKEN_FILE = "~/rh/secrets/blockrazor_send.token"

DEFAULT_RATE_LIMIT_EIRA_RPS = 2.0
DEFAULT_RATE_LIMIT_BLOCKRAZOR_INTERVAL_S = 5.0
DEFAULT_READ_RPC_RPS = 4.0          # F14: read RPC budget (calls per second)
DEFAULT_READ_RPC_MAX_CALLS = 5000   # F14: total read RPC calls per process
DEFAULT_MAX_STALE_BLOCKS = 20       # F4: M blocks between pre-simulation and trigger
DEFAULT_FEED_STALL_S = 30.0

SLOT0_SELECTOR = "0x3850c7bd"
PROBE_GAS_LIMIT = 150_000
PROBE_AMOUNT_IN = 1000
ESTIMATED_SKIP_GAS = 50_000
# Used only when the limits file expresses the borrow cap in USD and no --eth-usd was given: a deliberately HIGH
# price converts the WETH cap DOWN (conservative). The probe borrows 1000 wei, so any sane cap is far above it.
PROBE_CONSERVATIVE_ETH_USD = 100_000.0

FEED_MODES = ("feed", "poll")
PATH_CHOICES = ("A", "B", "C")


# ---------------------------------------------------------------------------
# Secret scrubbing (F7): every registered secret (key / token file contents) is removed from any text that is
# about to leave the process (exception messages, ledger errors, stderr).
# ---------------------------------------------------------------------------
_REGISTERED_SECRETS: Set[str] = set()
_MIN_SECRET_LEN = 4
_GENERIC_SECRET_PATTERNS = (
    (re.compile(r"(?i)(bearer\s+)\S+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(x-api-key['\"]?\s*[:=]\s*['\"]?)[^\s'\",}]+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(authorization['\"]?\s*[:=]\s*['\"]?)[^\s'\",}]+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(https?|wss?)://[^/\s@]*@"), r"\1://[REDACTED]@"),
)


def register_secret(value: Any) -> None:
    """Register secret material (str / bytes / Redacted) so scrub_text() removes it (and its 0x / case variants)."""
    if isinstance(value, Redacted):
        value = value.reveal()
    if isinstance(value, (bytes, bytearray)):
        value = bytes(value).decode("latin-1")
    if not isinstance(value, str):
        return
    s = value.strip()
    if len(s) < _MIN_SECRET_LEN:
        return
    variants = {s, s.lower(), s.upper()}
    low = s.lower()
    if low.startswith("0x"):
        variants.update({s[2:], low[2:], s[2:].upper()})
    else:
        variants.update({"0x" + s, "0x" + low, "0x" + s.upper()})
    _REGISTERED_SECRETS.update(v for v in variants if len(v) >= _MIN_SECRET_LEN)


def scrub_text(text: Any) -> str:
    out = str(text)
    for sec in sorted(_REGISTERED_SECRETS, key=len, reverse=True):
        if sec in out:
            out = out.replace(sec, "[REDACTED]")
    for pat, repl in _GENERIC_SECRET_PATTERNS:
        out = pat.sub(repl, out)
    return out


# ---------------------------------------------------------------------------
# Exceptions (all messages are scrubbed at construction time)
# ---------------------------------------------------------------------------
class ProbeError(Exception):
    """Base probe error."""

    def __init__(self, message: Any = "", *args: Any) -> None:
        super().__init__(scrub_text(message), *args)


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
# Security Helpers: URL Validation, Secret File Perms, Engine Check, Kill File
# ---------------------------------------------------------------------------
def validate_probe_url(url: str, allowed_hosts: frozenset = ALLOWED_PROBE_HOSTS) -> str:
    """Validate endpoint URL against strict host allow-list.

    - Scheme must be https.
    - Host must be in allowed_hosts.
    - Port must be None or 443.
    - No username or password.
    - Path must be empty or '/'.
    - No query or fragment.
    - Never echoes the URL (it might carry a credential) in errors (F7).
    """
    if not isinstance(url, str) or not url.isascii() or any(ord(c) <= 0x20 or ord(c) == 0x7F or c in "\\#?@" for c in url):
        raise ProbeRefused("Malformed URL: illegal characters")
    try:
        u = urlparse(url)
        host = (u.hostname or "").lower()
        port = u.port
    except Exception:
        raise ProbeRefused("Cannot parse URL") from None

    if u.scheme != "https":
        raise ProbeRefused(f"URL must be https, got {u.scheme!r}")
    if host not in allowed_hosts:
        raise ProbeRefused(f"Host {host!r} is not on allow-list")
    if u.username is not None or u.password is not None or port not in (None, 443):
        raise ProbeRefused("URL contains userinfo or non-standard port")
    if u.path not in ("", "/"):
        raise ProbeRefused("URL path not allowed for endpoint")
    if u.params or u.query or u.fragment:
        raise ProbeRefused("URL query/fragment not allowed")

    return f"https://{host}"


def validate_feed_url(url: str) -> str:
    """The feed websocket must be the official feed host over wss (no userinfo / path / query)."""
    if not isinstance(url, str) or not url.isascii() or any(ord(c) <= 0x20 or ord(c) == 0x7F or c in "\\#?@" for c in url):
        raise ProbeRefused("Malformed feed URL: illegal characters")
    try:
        u = urlparse(url)
        host = (u.hostname or "").lower()
        port = u.port
    except Exception:
        raise ProbeRefused("Cannot parse feed URL") from None
    if u.scheme != "wss":
        raise ProbeRefused(f"Feed URL must be wss, got {u.scheme!r}")
    if host not in ALLOWED_FEED_HOSTS:
        raise ProbeRefused(f"Feed host {host!r} is not on allow-list")
    if port not in (None, 443) or u.username is not None or u.password is not None:
        raise ProbeRefused("Feed URL contains userinfo or non-standard port")
    if u.path not in ("", "/") or u.params or u.query or u.fragment:
        raise ProbeRefused("Feed URL path/query not allowed")
    return f"wss://{host}"


def load_probe_secret_file(path_str: str, what: str = "secret") -> Redacted:
    """Load secret file (regular, non-symlink, mode 0600, non-empty), wrap in Redacted immediately and register
    the content with the scrubber (F7/F8)."""
    exp_path = os.path.expanduser(str(path_str))
    p = Path(exp_path)
    if not p.exists():
        raise ProbeRefused(f"{what} file does not exist: {path_str}")
    if p.is_symlink():
        raise ProbeRefused(f"{what} file must not be a symlink")

    st = p.stat()
    mode = stat.S_IMODE(st.st_mode)
    if mode != 0o600:
        raise ProbeRefused(f"{what} file must have permissions 0600, got {oct(mode)}")

    content = p.read_bytes().strip()
    if not content:
        raise ProbeRefused(f"{what} file is empty")
    red = Redacted(content)
    register_secret(red)
    return red


def secret_header_value(secret: Redacted, what: str) -> str:
    """Token text for an HTTP header: printable ASCII without whitespace, else refuse (never echoes the value)."""
    raw = secret.reveal()
    if not raw or not all(0x21 <= b <= 0x7E for b in raw):
        raise ProbeRefused(f"{what} must be printable ASCII without whitespace")
    return raw.decode("ascii")


ENGINE_MODULE = "tools.live.engine"
ENGINE_SCRIPT_SUFFIX = "tools/live/engine.py"


def argv_is_engine(args_str: str) -> bool:
    """True if the command line is a python run of the live engine: '-m' immediately followed by
    'tools.live.engine' (or '-mtools.live.engine' / the engine.py script path). Pure argv-token matching:
    a mere substring (e.g. inside an ssh/bash -c command line or a path such as /home/agy/...) does NOT count."""
    toks = args_str.split()
    for i, t in enumerate(toks):
        if t == "-m" and i + 1 < len(toks) and toks[i + 1] == ENGINE_MODULE:
            return True
        if t == "-m" + ENGINE_MODULE:
            return True
        if t.endswith(ENGINE_SCRIPT_SUFFIX) and i > 0 and "python" in toks[0].lower():
            return True
    return False


def find_engine_pids(ps_stdout: str, self_pid: Optional[int] = None) -> List[int]:
    """Parse `ps -eo pid,ppid,args` output; return engine PIDs, excluding the probe's own pid and its ancestor chain."""
    self_pid = os.getpid() if self_pid is None else self_pid
    table: Dict[int, Tuple[int, str]] = {}
    for line in ps_stdout.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) < 2 or not parts[0].isdigit() or not parts[1].isdigit():
            continue
        table[int(parts[0])] = (int(parts[1]), parts[2] if len(parts) > 2 else "")
    excluded = {self_pid}
    cur = self_pid
    for _ in range(64):
        ent = table.get(cur)
        if ent is None:
            break
        ppid = ent[0]
        if ppid <= 0 or ppid in excluded:
            break
        excluded.add(ppid)
        cur = ppid
    return sorted(pid for pid, (_pp, args) in table.items() if pid not in excluded and argv_is_engine(args))


def check_no_engine_running(proc_check: Optional[Callable[[], List[int]]] = None) -> None:
    """Ensure no live engine process is running. Fail-closed (F6).

    Parses `ps -eo pid,ppid,args`; any failure to inspect (ps missing, non-zero exit, timeout, garbage) refuses.
    No command-line substring exemptions: only the probe's own pid and its parent chain are excluded.
    """
    if proc_check is not None:
        pids = proc_check()
    else:
        try:
            res = subprocess.run(["ps", "-eo", "pid,ppid,args"], capture_output=True, text=True, check=False, timeout=10)
        except Exception as ex:
            raise ProbeRefused(f"Failed to inspect processes for engine check: {type(ex).__name__}") from None
        if res.returncode != 0:
            raise ProbeRefused(f"Failed to inspect processes via ps (exit code {res.returncode})")
        if not res.stdout.strip():
            raise ProbeRefused("Failed to inspect processes via ps (empty output)")
        pids = find_engine_pids(res.stdout)

    if pids:
        raise EngineRunningError(f"Live engine is currently running (PIDs: {pids}). Probe refused to avoid nonce clash.")


class EngineGuardStale(ProbeHalted):
    """The cached engine-check state is unusable (stale / watcher dead / ps failed): sending is not allowed."""


class EngineWatcher:
    """Keeps the live-engine check OFF the trigger path (F10).

    A background thread re-runs the (fail-closed, ps-parsing) engine check every `poll_s` and caches the outcome.
    `assert_clear()` is what runs right before a send: it only READS the cache and refuses unless
      - the watcher thread is alive,
      - the last check is no older than `max_age_s` (default 250 ms; poll_s is kept well below that),
      - the last check found no engine and did not fail.
    A ps failure / timeout puts the state at "not clear" (cache cannot become fresh again until a check succeeds);
    a detected engine is LATCHED (an engine that was seen once is never forgotten during this run).
    """

    def __init__(
        self,
        check: Callable[[], None],
        *,
        poll_s: float = 0.15,
        max_age_s: float = 0.25,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._check = check
        self.poll_s = poll_s
        self.max_age_s = max_age_s
        self._clock = clock
        self._lock = threading.Lock()
        self._last_ok: Optional[float] = None
        self._failure: Optional[Tuple[str, str]] = None  # (kind, message); kind in {"engine", "unavailable"}
        self._engine_latched: Optional[str] = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def refresh(self) -> None:
        """Run one check now and update the cached state (also what the background thread calls)."""
        try:
            self._check()
        except EngineRunningError as ex:
            with self._lock:
                self._engine_latched = str(ex)
                self._failure = ("engine", str(ex))
            return
        except Exception as ex:  # noqa: BLE001 - ps failed / timed out / anything else: fail closed
            with self._lock:
                self._failure = ("unavailable", f"{type(ex).__name__}: {scrub_text(ex)}")
            return
        with self._lock:
            self._failure = None
            self._last_ok = self._clock()

    def _loop(self) -> None:
        while not self._stop.wait(self.poll_s):
            self.refresh()

    def start(self) -> None:
        self.refresh()
        self._thread = threading.Thread(target=self._loop, name="probe-engine-watch", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def assert_clear(self) -> None:
        with self._lock:
            latched, failure, last_ok = self._engine_latched, self._failure, self._last_ok
        if latched is not None:
            raise EngineRunningError(latched)
        if self._thread is None or not self._thread.is_alive():
            raise EngineGuardStale("Engine watcher thread is not running: refusing to send")
        if failure is not None:
            raise EngineGuardStale(f"Engine check unavailable ({failure[1]}): refusing to send")
        if last_ok is None or (self._clock() - last_ok) > self.max_age_s:
            raise EngineGuardStale(f"Engine check result is stale (> {self.max_age_s}s): refusing to send")


def check_probe_kill_file(kill_path_str: str) -> None:
    """Fail closed if kill file exists or path is invalid."""
    exp = os.path.expanduser(kill_path_str)
    if kill_file_present(exp):
        raise ProbeHalted(f"Kill file {kill_path_str} is present or unreadable. Probe halted.")


# ---------------------------------------------------------------------------
# HTTP JSON-RPC Transport & Rate Limiter
# ---------------------------------------------------------------------------
@dataclass
class RpcResponse:
    http_status: int
    body: Optional[Dict[str, Any]]
    error: Optional[str]
    result: Any = None
    rtt_ms: float = 0.0


def rpc_error_present(res: RpcResponse) -> bool:
    """True when the response carries a JSON-RPC error member (callers must check the HTTP status first: a
    transport failure is NOT a contract revert)."""
    if isinstance(res.body, dict) and res.body.get("error") is not None:
        return True
    return res.error is not None


class ReadRpcRateLimiter:
    """Enforces rate limit and call budget on read RPC (F14)."""

    def __init__(self, max_rps: float = DEFAULT_READ_RPC_RPS, max_calls: int = DEFAULT_READ_RPC_MAX_CALLS) -> None:
        self.min_interval_s = 1.0 / max_rps if max_rps > 0 else 0.0
        self.max_calls = max_calls
        self.call_count = 0
        self.last_call_mono = 0.0
        self._lock = threading.Lock()

    def acquire(self) -> None:
        with self._lock:
            self.call_count += 1
            if self.call_count > self.max_calls:
                raise ProbeHalted(f"Read RPC call budget ({self.max_calls}) exceeded")
            if self.min_interval_s > 0:
                elapsed = time.monotonic() - self.last_call_mono
                if elapsed < self.min_interval_s:
                    time.sleep(self.min_interval_s - elapsed)
                self.last_call_mono = time.monotonic()


class ProbeTransport:
    """Secure, keep-alive HTTP JSON-RPC client for probe channels. Credentials only via headers."""

    def __init__(
        self,
        endpoint_url: str,
        *,
        headers: Optional[Dict[str, str]] = None,
        timeout: float = 5.0,
        allowed_hosts: frozenset = ALLOWED_PROBE_HOSTS,
        session: Optional[Any] = None,
        rate_limiter: Optional[ReadRpcRateLimiter] = None,
    ) -> None:
        self.endpoint_url = validate_probe_url(endpoint_url, allowed_hosts=allowed_hosts)
        self.timeout = timeout
        self.headers = dict(headers or {})
        self.rate_limiter = rate_limiter
        if session is not None:
            self._session = session
        else:
            self._session = requests.Session()
            self._session.trust_env = False  # Ignore system proxies
            self._session.headers.update({"Content-Type": "application/json", "User-Agent": "rh-send-probe/1.0"})
            if self.headers:
                self._session.headers.update(self.headers)

    def post_json_rpc(self, method: str, params: list, req_id: int = 1) -> RpcResponse:
        if self.rate_limiter is not None:
            self.rate_limiter.acquire()

        payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
        max_retries = 3
        for attempt in range(max_retries):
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

                # F14: 429 backoff for the budgeted read RPC
                if status == 429 and self.rate_limiter is not None and attempt < max_retries - 1:
                    time.sleep(1.0 * (2 ** attempt))
                    continue

                try:
                    body = resp.json() if hasattr(resp, "json") else None
                except Exception:
                    body = None

                err = None
                res = None
                if body and isinstance(body, dict):
                    err = body.get("error")
                    res = body.get("result")
                return RpcResponse(
                    http_status=status, body=body, error=scrub_text(err) if err else None, result=res, rtt_ms=rtt_ms
                )
            except Exception as ex:
                rtt_ms = (time.monotonic() - t0) * 1000.0
                # exception TEXT may echo request headers / URLs: only the class name is kept
                return RpcResponse(http_status=0, body=None, error=type(ex).__name__, result=None, rtt_ms=rtt_ms)

        return RpcResponse(http_status=429, body=None, error="RateLimitExceeded", result=None, rtt_ms=0.0)

    def close(self) -> None:
        if hasattr(self._session, "close"):
            self._session.close()


# ---------------------------------------------------------------------------
# Probe Tx Construction & Dual-Condition eth_call Simulation (F1)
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
    word0 = int(raw_hex[:64], 16)
    sqrt_price_x96 = word0 & ((1 << 160) - 1)
    if sqrt_price_x96 == 0:
        raise ProbeRefused(f"slot0 returned 0 sqrtPriceX96 for {pool_address}")
    return sqrt_price_x96


def construct_probe_plan(
    pool_address: str,
    observed_price: int,
    *,
    current_block: int,
    current_time: float,
    token_quote: str = WETH_ADDR,
    token_base: str = ASSET_LABEL_TO_ADDRESS["USDG"],
    guard_lo: Optional[int] = None,
    guard_hi: Optional[int] = None,
) -> ConstructedProbeTx:
    """Constructs an executeArbGuarded tx where the guard is GUARANTEED to fail.

    A V3 pool's sqrtPriceX96 is always >= MIN_SQRT_RATIO (4295128740) so the interval [1, 10] can never contain
    it, regardless of price movement between construction and inclusion."""
    # Build guard range that strictly excludes observed_price
    if guard_lo is not None and guard_hi is not None:
        lo, hi = guard_lo, guard_hi
    elif observed_price > 10_000:
        lo = 1
        hi = 10
    else:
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
        amount_in=PROBE_AMOUNT_IN,  # 1000 wei
        min_profit=1,               # Minimum positive profit requirement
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


def simulate_probe_tx(
    reader: ProbeTransport,
    executor_address: str,
    calldata_hex: str,
    sim_calldata: str,
    sender_address: str,
) -> None:
    """Simulates probe tx via eth_call on latest FROM the wallet (F1; executeArbGuarded is onlyOwner).

    Dual condition:
    (a) Guarded calldata succeeds cleanly with "0x" (guaranteed ArbSkipped path).
    (b) Unguarded sim_calldata of the same plan MUST revert (JSON-RPC error on HTTP 200). A transport failure
        (HTTP != 200, timeout, ...) is NOT a revert: it is inconclusive and refuses too.
    """
    if not isinstance(sender_address, str) or not re.fullmatch(r"0x[0-9a-fA-F]{40}", sender_address):
        raise ProbeRefused("simulation requires from = wallet address (0x + 40 hex)")

    # 1. Guarded call must succeed and return "0x"
    payload_guarded = [{"from": sender_address, "to": executor_address, "data": calldata_hex}, "latest"]
    res_guarded = reader.post_json_rpc("eth_call", payload_guarded)
    if res_guarded.http_status != 200 or res_guarded.error is not None or rpc_error_present(res_guarded):
        raise ProbeRefused(f"Probe guarded simulation failed via eth_call: status={res_guarded.http_status}, err={res_guarded.error}")
    if res_guarded.result != "0x":
        raise ProbeRefused(f"Probe guarded simulation expected return '0x', got {res_guarded.result!r}")

    # 2. Unguarded call MUST revert
    payload_unguarded = [{"from": sender_address, "to": executor_address, "data": sim_calldata}, "latest"]
    res_unguarded = reader.post_json_rpc("eth_call", payload_unguarded)
    if res_unguarded.http_status != 200:
        raise ProbeRefused(
            f"Probe unguarded simulation inconclusive (HTTP {res_unguarded.http_status}, err={res_unguarded.error}); refusing"
        )
    if not rpc_error_present(res_unguarded):
        raise ProbeRefused(
            "Probe simulation safety violation: unguarded sim_calldata eth_call did not revert! "
            "Arbitrage would unexpectedly execute if guard were breached."
        )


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
    trigger_to_send_ms: float
    status_http: int
    tx_hash: Optional[str]
    send_to_receipt_ms: Optional[float] = None
    receipt_block: Optional[int] = None
    k: Optional[int] = None
    tx_index: Optional[int] = None
    gas_used: Optional[int] = None
    effective_gas_price: Optional[int] = None
    cost_wei: Optional[int] = None
    is_skipped: bool = False
    retried_429: bool = False
    error: Optional[str] = None
    channel_hash_mismatch: bool = False
    pre_send_check_ms: float = 0.0  # engine + kill check time ON the trigger path (included in trigger_to_send_ms)


def _hex_or_int(raw: Any) -> int:
    if isinstance(raw, str) and raw.startswith("0x"):
        return int(raw, 16)
    return int(raw or 0)


def verify_and_parse_receipt(
    receipt: Dict[str, Any],
    executor_address: str,
) -> Tuple[bool, int, int]:
    """Verify receipt follows skipped-only path.

    Returns: (is_skipped, block_number, tx_index)
    Raises NonSkipReceipt if transaction did not skip.
    """
    status = _hex_or_int(receipt.get("status"))
    if status != 1:
        raise NonSkipReceipt(f"Transaction receipt status is {status}, expected 1")

    logs = tuple(receipt.get("logs") or ())
    skipped = parse_arb_skipped(logs, executor_address=executor_address)
    executed = parse_arb_executed(logs, executor_address=executor_address)

    if len(executed) > 0:
        raise NonSkipReceipt("CRITICAL: Transaction emitted ArbExecuted! Fund swap took place!")
    if len(skipped) == 0:
        raise NonSkipReceipt("CRITICAL: Transaction did not emit ArbSkipped! Non-skip path taken!")

    return True, _hex_or_int(receipt.get("blockNumber")), _hex_or_int(receipt.get("transactionIndex"))


# ---------------------------------------------------------------------------
# Channel Handlers (F2, F5)
# ---------------------------------------------------------------------------
class ChannelSender:
    """Manages channel submission and rate limits."""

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

    def is_rate_limit_ready(self) -> bool:
        if self.min_interval_s <= 0.0:
            return True
        return (time.monotonic() - self.last_send_mono) >= self.min_interval_s

    def wait_rate_limit(self, on_tick: Optional[Callable[[], None]] = None) -> float:
        """Wait out the rate-limit window. Called while ARMING the next tx, i.e. BEFORE a trigger block is
        selected, never after it. Sleeps in short slices so `on_tick` (kill-file check) stays responsive.
        Returns the total seconds waited."""
        if self.min_interval_s <= 0.0:
            return 0.0
        elapsed = time.monotonic() - self.last_send_mono
        if elapsed >= self.min_interval_s:
            return 0.0
        total = self.min_interval_s - elapsed
        waited = 0.0
        while waited < total:
            if on_tick is not None:
                on_tick()
            step = min(0.25, total - waited)
            time.sleep(step)
            waited += step
        return total

    def send_tx(self, raw_tx_hex: str) -> Tuple[RpcResponse, bool]:
        """Send tx immediately on trigger. NO sleeping / waiting here (F5)."""
        self.last_send_mono = time.monotonic()
        resp = self.transport.post_json_rpc("eth_sendRawTransaction", [raw_tx_hex])
        return resp, False


class EiraSender(ChannelSender):
    """Channel B: Eira Send with 429 backoff and -32006 handling."""

    def send_tx(self, raw_tx_hex: str) -> Tuple[RpcResponse, bool]:
        self.last_send_mono = time.monotonic()
        resp = self.transport.post_json_rpc("eth_sendRawTransaction", [raw_tx_hex])
        retried_429 = False

        # Check for 429 / -32005 rate limit -> backoff once
        is_429 = resp.http_status == 429
        if resp.body and isinstance(resp.body, dict):
            err = resp.body.get("error") or {}
            if isinstance(err, dict) and err.get("code") == -32005:
                is_429 = True

        if is_429:
            retried_429 = True
            time.sleep(1.0)
            self.last_send_mono = time.monotonic()
            resp = self.transport.post_json_rpc("eth_sendRawTransaction", [raw_tx_hex])

        # Check for -32006 "already submitted through another Eira entry"
        if resp.body and isinstance(resp.body, dict):
            err = resp.body.get("error") or {}
            if isinstance(err, dict) and err.get("code") == -32006:
                resp.error = None
                resp.result = "already_submitted_other_az"

        return resp, retried_429


@dataclass
class ArmedProbeTx:
    path: str
    signed: SignedExecArb
    plan: ConstructedProbeTx
    sim_block: int
    armed_mono_ns: int


# ---------------------------------------------------------------------------
# Probe Core Runner
# ---------------------------------------------------------------------------
def _read_hex_int(res: RpcResponse, what: str) -> int:
    """Strict hex-quantity read: any failure refuses (never falls back to a default)."""
    if res.http_status != 200 or not isinstance(res.result, str) or not res.result.startswith("0x"):
        raise ProbeRefused(f"Failed to read {what}: status={res.http_status}, err={res.error}")
    try:
        return int(res.result, 16)
    except ValueError:
        raise ProbeRefused(f"Failed to parse {what}") from None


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
        max_stale_blocks: int = DEFAULT_MAX_STALE_BLOCKS,
        limits: Optional[LiveLimits] = None,
        min_balance_wei: int = DEFAULT_MIN_BALANCE_WEI,
        engine_check: Optional[Callable[[], None]] = None,
        engine_poll_s: float = 0.15,
        engine_max_age_s: float = 0.25,
    ) -> None:
        if per_path > ABSOLUTE_MAX_PER_PATH:
            raise ProbeRefused(f"--per-path {per_path} exceeds absolute maximum {ABSOLUTE_MAX_PER_PATH}")
        if max_total_spend_wei > ABSOLUTE_MAX_TOTAL_SPEND_WEI:
            raise ProbeRefused(f"--max-total-spend-wei {max_total_spend_wei} exceeds absolute maximum {ABSOLUTE_MAX_TOTAL_SPEND_WEI}")
        if per_path <= 0 or max_total_spend_wei <= 0:
            raise ProbeRefused("--per-path and --max-total-spend-wei must be positive")
        if not paths:
            raise ProbeRefused("No paths requested")
        for p in paths:
            if p not in senders:
                raise ProbeRefused(f"Requested path {p} is not configured in senders")

        self.signer = signer
        self.reader = reader
        self.senders = senders
        self.pool_address = pool_address
        self.out_dir = Path(out_dir)
        self.paths = list(paths)
        self.per_path = per_path
        self.max_total_spend_wei = max_total_spend_wei
        self.kill_file = kill_file
        self.receipt_timeout_s = receipt_timeout_s
        self.block_step_interval = max(2, block_step_interval)
        self.max_stale_blocks = max_stale_blocks
        self.limits = limits
        self.min_balance_wei = min_balance_wei
        # engine checker is injectable for tests; the default is the real fail-closed ps parser
        self._engine_check: Callable[[], None] = engine_check if engine_check is not None else (lambda: check_no_engine_running())
        self.engine_poll_s = engine_poll_s
        self.engine_max_age_s = engine_max_age_s
        self._engine_watcher: Optional[EngineWatcher] = None

        self.ledger_path = self.out_dir / "probe_ledger.jsonl"
        self.cumulative_spent_wei = 0
        self.order_seq = 0
        self.path_counts: Dict[str, int] = {p: 0 for p in self.paths}

    # ---- ledger / meta ----
    def _ensure_out_dir(self) -> None:
        self.out_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    def _write_ledger_entry(self, entry: ProbeLedgerEntry) -> None:
        self._ensure_out_dir()
        with open(self.ledger_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(entry)) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def _write_run_meta(self, feed_mode: str, start_nonce: int) -> None:
        self._ensure_out_dir()
        meta = {
            "feed_mode": feed_mode,
            "paths": self.paths,
            "per_path": self.per_path,
            "max_total_spend_wei": self.max_total_spend_wei,
            "max_stale_blocks": self.max_stale_blocks,
            "block_step_interval": self.block_step_interval,
            "start_nonce": start_nonce,
            "eoa_address": self.signer.address,
            "executor_address": self.signer.executor_address,
            "pool_address": self.pool_address,
            "started_utc": time.time(),
        }
        with open(self.out_dir / "run_meta.json", "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2)

    # ---- receipts ----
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

    # ---- start-up state (F9) ----
    def read_start_state(self, eoa_address: str) -> Tuple[int, int]:
        """Reads balance and pending/latest nonce. Any read failure aborts (never falls back to 0). Refuses when
        the balance is below the floor or pending != latest (in-flight transactions). Returns (balance, nonce)."""
        balance_wei = _read_hex_int(self.reader.post_json_rpc("eth_getBalance", [eoa_address, "latest"]), "EOA balance")
        floor = self.min_balance_wei
        if self.limits is not None:
            floor = max(floor, self.limits.governor.min_eoa_balance_wei)
        if balance_wei < floor:
            raise ProbeRefused(f"EOA balance {balance_wei} wei is below required minimum {floor} wei")

        pending_nonce = _read_hex_int(
            self.reader.post_json_rpc("eth_getTransactionCount", [eoa_address, "pending"]), "pending nonce"
        )
        latest_nonce = _read_hex_int(
            self.reader.post_json_rpc("eth_getTransactionCount", [eoa_address, "latest"]), "latest nonce"
        )
        if pending_nonce != latest_nonce:
            raise ProbeRefused(
                f"Pending nonce ({pending_nonce}) does not match latest nonce ({latest_nonce}). "
                f"In-flight transactions detected! Probe refused to avoid collisions."
            )
        return balance_wei, latest_nonce

    def _read_gas_price(self) -> int:
        gp = _read_hex_int(self.reader.post_json_rpc("eth_gasPrice", []), "gas price")
        if gp <= 0:
            raise ProbeRefused("eth_gasPrice returned 0")
        return gp

    @staticmethod
    def _fee_params(gas_price: int) -> Tuple[int, int]:
        max_fee = max(gas_price * 2, 10**8)
        priority_fee = min(max_fee, 10**7)
        return max_fee, priority_fee

    def _check_gas_cap(self, max_fee: int) -> None:
        if self.limits is not None:
            worst = PROBE_GAS_LIMIT * max_fee
            if worst > self.limits.governor.max_gas_wei_per_trade:
                raise ProbeRefused(f"Probe gas {worst} exceeds limits cap {self.limits.governor.max_gas_wei_per_trade}")

    # ---- arming (F4/F5) ----
    def _arm_next_tx(self, path: str, nonce: int, gas_price: int, ref_block: Optional[int] = None) -> ArmedProbeTx:
        """Pre-construct, simulate (dual condition) and sign the next probe transaction (F4).

        The channel's rate-limit wait happens HERE, before the trigger block is selected (F5)."""
        sender = self.senders[path]
        sender.wait_rate_limit(on_tick=lambda: check_probe_kill_file(self.kill_file))
        self._engine_check()  # full synchronous check at arming time (off the trigger path)

        latest_b = _read_hex_int(self.reader.post_json_rpc("eth_blockNumber", []), "block number")
        if ref_block is not None and ref_block > latest_b:
            latest_b = ref_block
        observed = fetch_slot0_sqrt_price(self.reader, self.pool_address)
        probe_plan = construct_probe_plan(
            self.pool_address,
            observed,
            current_block=latest_b,
            current_time=time.time(),
        )

        simulate_probe_tx(
            self.reader,
            self.signer.executor_address,
            probe_plan.calldata_hex,
            probe_plan.sim_calldata,
            self.signer.address,
        )

        max_fee, priority_fee = self._fee_params(gas_price)
        self._check_gas_cap(max_fee)

        signed = self.signer.sign_execute_arb(
            probe_plan.calldata_hex,
            nonce=nonce,
            gas_limit=PROBE_GAS_LIMIT,
            max_fee_per_gas=max_fee,
            max_priority_fee_per_gas=priority_fee,
            current_block=latest_b,
            now=time.time(),
            sim_calldata=probe_plan.sim_calldata,
        )

        return ArmedProbeTx(
            path=path,
            signed=signed,
            plan=probe_plan,
            sim_block=latest_b,
            armed_mono_ns=time.monotonic_ns(),
        )

    # ---- preflight ----
    def run_preflight(self, eoa_address: str) -> Dict[str, Any]:
        """Preflight: engine status, balance/nonce, endpoint checks (selected paths only), dual simulation.
        Signs nothing, sends no transaction."""
        self._engine_check()
        check_probe_kill_file(self.kill_file)

        balance_wei, nonce = self.read_start_state(eoa_address)

        # Endpoint checks: ONLY the selected --paths
        rtt_stats: Dict[str, Dict[str, Any]] = {}
        for p in self.paths:
            sender = self.senders[p]
            rtts: List[float] = []
            if p == "C":
                # F2: BlockRazor has no read method (eth_chainId -> 400). ONE eth_sendRawTransaction with the
                # undecodable payload 0xdeadbeef is used purely as an AUTH check (200 = auth ok, 401 = failed).
                # The returned "hash" is ignored. BlockRazor is rate limited to 1 tx / 5 s: exactly one call.
                resp = sender.transport.post_json_rpc("eth_sendRawTransaction", ["0xdeadbeef"])
                sender.last_send_mono = time.monotonic()
                if resp.http_status == 401:
                    raise ProbeRefused("BlockRazor authentication failed (HTTP 401 Unauthorized)")
                if resp.http_status != 200:
                    raise ProbeRefused(f"BlockRazor auth check returned unexpected status {resp.http_status}: {resp.error}")
                rtts.append(resp.rtt_ms)
                auth_check = "auth check via undecodable 0xdeadbeef eth_sendRawTransaction (HTTP 200 = auth ok; returned hash ignored)"
            else:
                for _ in range(10):
                    resp = sender.transport.post_json_rpc("eth_chainId", [])
                    if resp.http_status == 200:
                        rtts.append(resp.rtt_ms)
                    time.sleep(max(0.05, sender.min_interval_s))
                auth_check = "eth_chainId"
            if not rtts:
                raise ProbeRefused(f"Path {p} ({sender.url}) is unreachable or returned non-200")
            rtts.sort()
            rtt_stats[p] = {
                "p50_ms": round(_pct(rtts, 0.5), 2),
                "p90_ms": round(_pct(rtts, 0.9), 2),
                "samples": len(rtts),
                "auth_check": auth_check,
            }

        # Read slot0 and simulate the probe tx (F1)
        latest_b = _read_hex_int(self.reader.post_json_rpc("eth_blockNumber", []), "block number")
        observed = fetch_slot0_sqrt_price(self.reader, self.pool_address)
        probe_tx = construct_probe_plan(
            self.pool_address,
            observed,
            current_block=latest_b,
            current_time=time.time(),
        )
        simulate_probe_tx(
            self.reader,
            self.signer.executor_address,
            probe_tx.calldata_hex,
            probe_tx.sim_calldata,
            eoa_address,
        )

        # Estimate spend / check limits
        gas_price = self._read_gas_price()
        max_fee, _prio = self._fee_params(gas_price)
        self._check_gas_cap(max_fee)
        est_tx_cost_wei = ESTIMATED_SKIP_GAS * gas_price
        total_txs = len(self.paths) * self.per_path
        est_total_spend_wei = total_txs * est_tx_cost_wei

        return {
            "eoa_address": eoa_address,
            "balance_wei": balance_wei,
            "pending_nonce": nonce,
            "latest_nonce": nonce,
            "rtt_stats": rtt_stats,
            "slot0_sqrt_price": observed,
            "sim_status": "OK_SKIPPED (dual-condition confirmed)",
            "gas_price_wei": gas_price,
            "est_cost_per_tx_wei": est_tx_cost_wei,
            "est_total_spend_wei": est_total_spend_wei,
            "max_spend_cap_wei": self.max_total_spend_wei,
        }

    # ---- main loop ----
    def _next_path_idx(self, current_idx: int) -> Optional[int]:
        """Round-robin A->B->C: next path (after current_idx) that still has quota; None when all are done."""
        n = len(self.paths)
        for step in range(1, n + 1):
            j = (current_idx + step) % n
            if self.path_counts[self.paths[j]] < self.per_path:
                return j
        return None

    @staticmethod
    def _drain_feed(feed_source: Any) -> None:
        """Discard feed events that queued up while we were busy (receipt wait, arming): a trigger must be a
        FRESH block arrival, never a stale queued one."""
        drain = getattr(feed_source, "drain", None)
        if callable(drain):
            drain()

    def run_probe_loop(
        self,
        feed_source: Iterable[Tuple[int, int, float]],
        start_nonce: int,
        eoa_balance_wei: int,
        *,
        feed_mode: str = "feed",
    ) -> None:
        """Runs the live probe loop with pre-armed transactions (F4, F5, F10)."""
        self._engine_check()
        check_probe_kill_file(self.kill_file)
        if eoa_balance_wei < self.min_balance_wei:
            raise ProbeRefused(f"EOA balance {eoa_balance_wei} wei is below required minimum {self.min_balance_wei} wei")
        if self.ledger_path.exists():
            raise ProbeRefused(f"{self.ledger_path} already exists: refusing to append to an earlier run (use a fresh --out-dir)")
        self._write_run_meta(feed_mode, start_nonce)

        watcher = EngineWatcher(self._engine_check, poll_s=self.engine_poll_s, max_age_s=self.engine_max_age_s)
        self._engine_watcher = watcher
        watcher.start()
        try:
            self._loop(feed_source, start_nonce, watcher)
        finally:
            watcher.stop()

    def _loop(self, feed_source: Iterable[Tuple[int, int, float]], start_nonce: int, watcher: EngineWatcher) -> None:
        nonce = start_nonce
        last_sent_block = 0

        gas_price = self._read_gas_price()

        path_idx = self._next_path_idx(-1)
        if path_idx is None:
            return
        armed = self._arm_next_tx(self.paths[path_idx], nonce, gas_price)
        self._drain_feed(feed_source)

        for feed_block, feed_mono_ns, feed_utc in feed_source:
            check_probe_kill_file(self.kill_file)

            if last_sent_block > 0 and (feed_block - last_sent_block) < self.block_step_interval:
                continue

            # F4: freshness -- rebuild + re-simulate and skip this trigger block if the pre-sim is too old
            if feed_block - armed.sim_block > self.max_stale_blocks:
                armed = self._arm_next_tx(armed.path, nonce, gas_price, ref_block=feed_block)
                self._drain_feed(feed_source)
                continue

            sender = self.senders[armed.path]

            # F10: final safety checks immediately before the send (the ONLY work on the trigger path)
            t_check_start = time.monotonic_ns()
            watcher.assert_clear()  # cached (<= max_age_s), fail-closed; no ps on the trigger path
            check_probe_kill_file(self.kill_file)  # synchronous stat

            t_send_start = time.monotonic_ns()
            pre_send_check_ms = (t_send_start - t_check_start) / 1_000_000.0
            res, retried_429 = sender.send_tx("0x" + armed.signed.raw.hex())
            t_send_end = time.monotonic_ns()
            rtt_ms = (t_send_end - t_send_start) / 1_000_000.0
            trigger_to_send_ms = (t_send_start - feed_mono_ns) / 1_000_000.0

            self.order_seq += 1
            returned = res.result if isinstance(res.result, str) else None
            hash_mismatch = bool(
                returned is not None
                and returned.startswith("0x")
                and len(returned) == 66
                and returned.lower() != armed.signed.tx_hash.lower()
            )
            entry = ProbeLedgerEntry(
                order_seq=self.order_seq,
                path=armed.path,
                feed_block=feed_block,
                feed_arrival_utc=feed_utc,
                feed_arrival_mono_ns=feed_mono_ns,
                send_start_mono_ns=t_send_start,
                send_end_mono_ns=t_send_end,
                send_rtt_ms=rtt_ms,
                trigger_to_send_ms=trigger_to_send_ms,
                status_http=res.http_status,
                tx_hash=armed.signed.tx_hash,
                retried_429=retried_429,
                channel_hash_mismatch=hash_mismatch,
                pre_send_check_ms=pre_send_check_ms,
            )

            if res.http_status != 200 or res.error is not None:
                entry.error = scrub_text(f"BroadcastFailed: status={res.http_status}, err={res.error}")
                self._write_ledger_entry(entry)
                raise ProbeHalted(f"Path {armed.path} broadcast failed: status={res.http_status}, err={res.error}")

            try:
                # A channel's 200 / returned hash is NOT acceptance (BlockRazor returns 200 even for garbage):
                # only the receipt counts; no receipt within the timeout halts the whole run (no resend / bump).
                receipt = self.poll_receipt(armed.signed.tx_hash)
                receipt_mono_ns = time.monotonic_ns()
                entry.send_to_receipt_ms = (receipt_mono_ns - t_send_start) / 1_000_000.0

                # F12: book the gas cost BEFORE the non-skip check so a non-skip receipt's cost is counted too
                gas_used = _hex_or_int(receipt.get("gasUsed"))
                egp = _hex_or_int(receipt.get("effectiveGasPrice"))
                cost_wei = gas_used * egp
                self.cumulative_spent_wei += cost_wei
                entry.gas_used = gas_used
                entry.effective_gas_price = egp
                entry.cost_wei = cost_wei

                is_skip, block_num, tx_idx = verify_and_parse_receipt(receipt, self.signer.executor_address)
                entry.receipt_block = block_num
                entry.k = block_num - feed_block
                entry.tx_index = tx_idx
                entry.is_skipped = is_skip
            except KeyboardInterrupt as ex:
                entry.error = scrub_text(f"KeyboardInterrupt: tx_hash={armed.signed.tx_hash}")
                self._write_ledger_entry(entry)
                raise ProbeHalted(f"Interrupted while waiting for receipt: tx_hash={armed.signed.tx_hash}") from ex
            except Exception as ex:
                entry.error = scrub_text(f"{type(ex).__name__}: {ex}")
                self._write_ledger_entry(entry)
                raise

            self._write_ledger_entry(entry)
            self.path_counts[armed.path] += 1
            last_sent_block = feed_block
            nonce += 1

            if self.cumulative_spent_wei >= self.max_total_spend_wei:
                raise SpendCapExceeded(f"Cumulative spend {self.cumulative_spent_wei} reached max {self.max_total_spend_wei}")

            nxt = self._next_path_idx(path_idx)
            if nxt is None:
                break
            path_idx = nxt
            armed = self._arm_next_tx(self.paths[path_idx], nonce, gas_price)
            self._drain_feed(feed_source)


# ---------------------------------------------------------------------------
# Report Generator (F12)
# ---------------------------------------------------------------------------
def _pct(sorted_vals: Sequence[float], q: float) -> float:
    """Nearest-rank percentile of an ascending list (0.0 for an empty list)."""
    if not sorted_vals:
        return 0.0
    idx = max(0, min(len(sorted_vals) - 1, math.ceil(q * len(sorted_vals)) - 1))
    return sorted_vals[idx]


def generate_report(run_dir: Path, eth_usd: Optional[float] = None, feed_mode: Optional[str] = None) -> Tuple[Dict[str, Any], str]:
    """Generates JSON and Markdown report from probe_ledger.jsonl (+ run_meta.json for the time base)."""
    run_dir = Path(run_dir)
    ledger_file = run_dir / "probe_ledger.jsonl"
    if not ledger_file.exists():
        raise ProbeRefused(f"No ledger file found at {ledger_file}")

    meta: Dict[str, Any] = {}
    meta_file = run_dir / "run_meta.json"
    if meta_file.exists():
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        except ValueError:
            meta = {}
    effective_mode = feed_mode or meta.get("feed_mode") or "unknown"

    entries: List[ProbeLedgerEntry] = []
    failure_counts: Dict[str, int] = {}
    with open(ledger_file, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                e = ProbeLedgerEntry(**json.loads(line))
                entries.append(e)
                if e.error:
                    err_cls = e.error.split(":", 1)[0]
                    failure_counts[err_cls] = failure_counts.get(err_cls, 0) + 1

    if not entries:
        return {"feed_mode": effective_mode, "total_probes": 0}, "Empty ledger."

    by_path: Dict[str, List[ProbeLedgerEntry]] = {}
    for e in entries:
        by_path.setdefault(e.path, []).append(e)

    summary_by_path: Dict[str, Any] = {}
    total_spent_wei = sum(e.cost_wei or 0 for e in entries)

    for path, p_entries in by_path.items():
        # Entries that needed a 429 retry are excluded from the clean k statistics
        valid_receipts = [e for e in p_entries if e.k is not None and e.is_skipped and not e.retried_429]
        k_dist: Dict[str, int] = {"k=0": 0, "k=1": 0, "k=2": 0, "k=3": 0, "k>=4": 0}
        for e in valid_receipts:
            assert e.k is not None
            if e.k <= 0:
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

        rtts = sorted(e.send_rtt_ms for e in p_entries if e.send_rtt_ms > 0)
        trig = sorted(e.trigger_to_send_ms for e in p_entries if e.trigger_to_send_ms >= 0)
        rcpt = sorted(e.send_to_receipt_ms for e in p_entries if e.send_to_receipt_ms is not None)
        idxs = sorted(e.tx_index for e in valid_receipts if e.tx_index is not None)
        idx_hist: Dict[str, int] = {}
        for i in idxs:
            idx_hist[str(i)] = idx_hist.get(str(i), 0) + 1

        summary_by_path[path] = {
            "total_sent": len(p_entries),
            "valid_receipts": len(valid_receipts),
            "retried_429_count": sum(1 for e in p_entries if e.retried_429),
            "channel_hash_mismatch_count": sum(1 for e in p_entries if e.channel_hash_mismatch),
            "k_distribution": k_dist,
            "k1_ratio": round(k1_ratio, 4),
            "trigger_to_send_p50_ms": round(_pct(trig, 0.5), 2),
            "trigger_to_send_p90_ms": round(_pct(trig, 0.9), 2),
            "pre_send_check_p50_ms": round(_pct(sorted(e.pre_send_check_ms for e in p_entries), 0.5), 2),
            "send_rtt_p50_ms": round(_pct(rtts, 0.5), 2),
            "send_rtt_p90_ms": round(_pct(rtts, 0.9), 2),
            "send_to_receipt_p50_ms": round(_pct(rcpt, 0.5), 2),
            "send_to_receipt_p90_ms": round(_pct(rcpt, 0.9), 2),
            "tx_index_min": idxs[0] if idxs else None,
            "tx_index_p50": _pct(idxs, 0.5) if idxs else None,
            "tx_index_p90": _pct(idxs, 0.9) if idxs else None,
            "tx_index_max": idxs[-1] if idxs else None,
            "tx_index_hist": idx_hist,
            "total_spent_wei": sum(e.cost_wei or 0 for e in p_entries),
            "failures": sum(1 for e in p_entries if e.error),
        }

    report_data = {
        "run_dir": str(run_dir),
        "feed_mode": effective_mode,
        "total_probes": len(entries),
        "total_spent_wei": total_spent_wei,
        "total_spent_eth": total_spent_wei / 10**18,
        "total_spent_usd": (total_spent_wei / 10**18 * eth_usd) if eth_usd else None,
        "failures_by_reason": failure_counts,
        "by_path": summary_by_path,
    }

    if effective_mode == "feed":
        mode_badge = "**时间基准=官方 Sequencer Feed (WebSocket)**"
    elif effective_mode == "poll":
        mode_badge = "**【警告：时间基准=轮询 (RPC eth_blockNumber poll)，k 系统性偏大且有 0~250ms+RTT 误差，不可与车队 k=1 直接比较】**"
    else:
        mode_badge = f"**时间基准=未知 ({effective_mode})**"
    lines = [
        "# Send Path Probe Report",
        "",
        f"- **Run Directory**: `{run_dir}`",
        f"- **Time Base**: {mode_badge}",
        f"- **Total Probes**: {len(entries)}",
        f"- **Total Spend**: {total_spent_wei} wei ({total_spent_wei / 10**18:.6f} ETH"
        + (f", ${total_spent_wei / 10**18 * eth_usd:.4f} USD)" if eth_usd else ")"),
        f"- **Failure Reasons**: {json.dumps(failure_counts) if failure_counts else 'None'}",
        "",
        "## Path Comparison",
        "",
        "| Path | Sent | Valid (k) | k=1 Ratio | k=0 | k=1 | k=2 | k=3 | k>=4 | Trig->Send p50/p90 (ms) [of which engine+kill checks p50] | RTT p50/p90 (ms) | Send->Receipt p50/p90 (ms) | txIdx (min/p50/p90/max) |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for p, s in summary_by_path.items():
        kd = s["k_distribution"]
        idx_str = f"{s['tx_index_min']}/{s['tx_index_p50']}/{s['tx_index_p90']}/{s['tx_index_max']}"
        lines.append(
            f"| **{p}** | {s['total_sent']} | {s['valid_receipts']} | {s['k1_ratio'] * 100:.1f}% | "
            f"{kd['k=0']} | {kd['k=1']} | {kd['k=2']} | {kd['k=3']} | {kd['k>=4']} | "
            f"{s['trigger_to_send_p50_ms']}/{s['trigger_to_send_p90_ms']} [{s['pre_send_check_p50_ms']}] | "
            f"{s['send_rtt_p50_ms']}/{s['send_rtt_p90_ms']} | "
            f"{s['send_to_receipt_p50_ms']}/{s['send_to_receipt_p90_ms']} | {idx_str} |"
        )

    lines.append("")
    md_text = "\n".join(lines)
    return report_data, md_text


# ---------------------------------------------------------------------------
# Feed Sources: SeqFeedClient (real feed trigger) & RPC Poll fallback (F4)
# ---------------------------------------------------------------------------
class SeqFeedSource:
    """Iterator of (block_number, arrival_monotonic_ns, arrival_utc) driven by tools.shadow.seq_feed.SeqFeedClient
    (official sequencer feed, RFC7692 compression). Runs the client on a daemon thread. A dead feed thread or a
    stalled feed raises ProbeHalted (never blocks forever). drain() drops queued (stale) events."""

    def __init__(
        self,
        feed_url: str = FEED_WS_URL,
        *,
        client_factory: Optional[Callable[[Callable[[int, int], None], str], Any]] = None,
        stall_timeout_s: float = DEFAULT_FEED_STALL_S,
        queue_max: int = 1000,
        poll_s: float = 0.5,
    ) -> None:
        self.feed_url = validate_feed_url(feed_url)
        self._client_factory = client_factory
        self._stall_timeout_s = stall_timeout_s
        self._poll_s = poll_s
        self._q: "queue.Queue[Tuple[int, int, float]]" = queue.Queue(maxsize=queue_max)
        self._thread: Optional[threading.Thread] = None
        self._error: Optional[str] = None
        self._last_item_mono = time.monotonic()
        self.client: Any = None

    def _on_block(self, block_number: int, received_ns: int) -> None:
        item = (int(block_number), int(received_ns), time.time())
        while True:
            try:
                self._q.put_nowait(item)
                return
            except queue.Full:
                try:
                    self._q.get_nowait()  # drop the OLDEST, keep the newest
                except queue.Empty:
                    pass

    def start(self) -> None:
        if self._thread is not None:
            return
        if self._client_factory is not None:
            self.client = self._client_factory(self._on_block, self.feed_url)
        else:
            from tools.shadow.seq_feed import SeqFeedClient

            self.client = SeqFeedClient(on_block=self._on_block, feed_url=self.feed_url)

        def run_loop() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                loop.run_until_complete(self.client.run_forever())
            except Exception as ex:  # noqa: BLE001 - recorded and surfaced as ProbeHalted by __next__
                self._error = type(ex).__name__
            finally:
                loop.close()

        self._last_item_mono = time.monotonic()
        self._thread = threading.Thread(target=run_loop, name="probe-seq-feed", daemon=True)
        self._thread.start()

    def __iter__(self) -> "SeqFeedSource":
        return self

    def __next__(self) -> Tuple[int, int, float]:
        self.start()
        assert self._thread is not None
        while True:
            try:
                item = self._q.get(timeout=self._poll_s)
            except queue.Empty:
                if not self._thread.is_alive():
                    raise ProbeHalted(f"Sequencer feed thread terminated ({self._error or 'no error recorded'})") from None
                if time.monotonic() - self._last_item_mono > self._stall_timeout_s:
                    raise ProbeHalted(f"Sequencer feed stalled for > {self._stall_timeout_s}s") from None
                continue
            self._last_item_mono = time.monotonic()
            return item

    def drain(self) -> int:
        n = 0
        while True:
            try:
                self._q.get_nowait()
                n += 1
            except queue.Empty:
                break
        self._last_item_mono = time.monotonic()
        return n


class PollFeedSource:
    """FALLBACK time base: polls eth_blockNumber on the (budgeted) read RPC. Block discovery is delayed by up to
    one poll interval + RTT, so k is systematically inflated -- the report flags this prominently."""

    def __init__(self, reader: ProbeTransport, interval_s: float = 0.25) -> None:
        self.reader = reader
        self.interval_s = interval_s
        self._last_block = 0

    def __iter__(self) -> "PollFeedSource":
        return self

    def __next__(self) -> Tuple[int, int, float]:
        while True:
            res = self.reader.post_json_rpc("eth_blockNumber", [])
            if res.http_status == 200 and isinstance(res.result, str):
                try:
                    b = int(res.result, 16)
                except ValueError:
                    b = 0
                if b > self._last_block:
                    self._last_block = b
                    return b, time.monotonic_ns(), time.time()
            time.sleep(self.interval_s)

    def drain(self) -> int:
        return 0  # a poll always observes the CURRENT head on the next call: nothing is queued


# ---------------------------------------------------------------------------
# CLI Argument Parsing & Runner Setup
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Send Path Probe: A/B/C latency lower-bound probe")
    sub = p.add_subparsers(dest="subcommand", required=True)

    def add_common_signer_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--key-file", type=Path, required=True, help="Signer 0600 private key file (required; same file as the engine's --key-file)")
        sp.add_argument("--executor-address", required=True, help="Deployed ArbExecutorV2 address (required)")
        sp.add_argument("--pool-whitelist", type=Path, required=True, help="Pool whitelist file (required; same file as the engine)")
        sp.add_argument("--pool", default=None, help="Probe pool (V3) address; must be in the whitelist (default: the first V3 pool of the whitelist; none -> refuse)")
        sp.add_argument("--limits-file", type=Path, required=True, help="Approved live limits TOML file (required, enforced)")
        sp.add_argument("--limits-stage", default=None, help="Limits TOML stage name (required iff the file defines [stages])")
        sp.add_argument("--eth-usd", type=float, default=None, help="ETH/USD (only used if the limits file expresses the borrow cap in USD)")
        sp.add_argument("--paths", default="A,B", help="Comma-separated paths to test (default: A,B)")
        sp.add_argument("--read-rpc-url", default=READ_RPC_URL, help="Robinhood read RPC URL")
        sp.add_argument("--read-rps", type=float, default=DEFAULT_READ_RPC_RPS, help="Read RPC budget: calls per second")
        sp.add_argument("--read-call-budget", type=int, default=DEFAULT_READ_RPC_MAX_CALLS, help="Read RPC budget: total calls")
        sp.add_argument("--kill-file", default=DEFAULT_KILL_FILE, help="Kill file path")
        sp.add_argument("--min-balance-wei", type=int, default=DEFAULT_MIN_BALANCE_WEI, help="Minimum EOA balance in wei")
        sp.add_argument("--eira-key-file", default=DEFAULT_EIRA_KEY_FILE, help="Eira API key file (0600)")
        sp.add_argument("--eira-az", choices=sorted(EIRA_URLS), default="az2", help="Eira entry")
        sp.add_argument("--blockrazor-token-file", default=DEFAULT_BLOCKRAZOR_TOKEN_FILE, help="BlockRazor token file (0600; token only)")
        sp.add_argument("--blockrazor-url", choices=[BLOCKRAZOR_US_URL, BLOCKRAZOR_GLOBAL_URL], default=BLOCKRAZOR_US_URL, help="BlockRazor endpoint")

    sp_pre = sub.add_parser("preflight", help="Safety preflight check (no signing, no tx sent)")
    add_common_signer_args(sp_pre)
    sp_pre.add_argument("--per-path", type=int, default=DEFAULT_PER_PATH, help="Probes per path for estimation")
    sp_pre.add_argument("--max-total-spend-wei", type=int, default=DEFAULT_MAX_TOTAL_SPEND_WEI, help="Max total spend cap in wei")

    sp_run = sub.add_parser("run", help="Execute real probe transactions")
    add_common_signer_args(sp_run)
    sp_run.add_argument(CLI_ARMED_FLAG, action="store_true", dest="armed", required=True, help="Acknowledge sending real txs")
    sp_run.add_argument("--per-path", type=int, default=DEFAULT_PER_PATH, help="Number of probes per path (max 40)")
    sp_run.add_argument("--max-total-spend-wei", type=int, default=DEFAULT_MAX_TOTAL_SPEND_WEI, help="Max total spend cap in wei")
    sp_run.add_argument("--out-dir", type=Path, default=Path("probe_out"), help="Output directory (must not contain an earlier ledger)")
    sp_run.add_argument("--feed-mode", choices=list(FEED_MODES), default="feed", help="Time base: feed (official sequencer feed) or poll (RPC polling fallback)")
    sp_run.add_argument("--feed-url", default=FEED_WS_URL, help="Feed websocket URL (official host only)")
    sp_run.add_argument("--max-stale-blocks", type=int, default=DEFAULT_MAX_STALE_BLOCKS, help="Rebuild the pre-signed tx if older than this many blocks at trigger")

    sp_rep = sub.add_parser("report", help="Generate summary report from probe ledger")
    sp_rep.add_argument("run_dir", type=Path, help="Probe run directory containing probe_ledger.jsonl")
    sp_rep.add_argument("--eth-usd", type=float, default=None, help="ETH price in USD for cost calculation")
    sp_rep.add_argument("--feed-mode", choices=list(FEED_MODES), default=None, help="Override the time base (default: read from run_meta.json)")

    return p


def select_v3_pool(reader: ProbeTransport, pool_list: Sequence[str], explicit: Optional[str] = None) -> str:
    """The probe pool must be a V3 pool (slot0() readable). Default: the FIRST V3 pool of the whitelist (V2 pairs and
    V4 pool ids, which cannot answer slot0(), are skipped); no V3 pool -> refuse. Whitelist entries of 0x+64 hex are
    V4 pool ids and never candidates."""
    if explicit:
        fetch_slot0_sqrt_price(reader, explicit)  # raises ProbeRefused if it is not a readable V3 pool
        return explicit
    for cand in pool_list:
        if not re.fullmatch(r"0x[0-9a-fA-F]{40}", cand):
            continue
        try:
            fetch_slot0_sqrt_price(reader, cand)
        except ProbeRefused:
            continue
        return cand
    raise ProbeRefused("No V3 pool (slot0() readable) found in the pool whitelist: refusing to start")


def enforce_limits_on_probe(limits: LiveLimits, *, max_total_spend_wei: int) -> None:
    """The probe's own parameters may never exceed the (approved) limits file."""
    gov = limits.governor
    for label in ("WETH", "USDG"):
        cap = gov.max_borrow_wei_per_trade_by_asset.get(ASSET_LABEL_TO_ADDRESS[label])
        if cap is not None and PROBE_AMOUNT_IN > cap:
            raise ProbeRefused(f"Probe amount_in ({PROBE_AMOUNT_IN}) exceeds limits {label} cap ({cap})")
    if max_total_spend_wei > gov.max_gas_wei_per_day:
        raise ProbeRefused(
            f"--max-total-spend-wei {max_total_spend_wei} exceeds limits max_gas_wei_per_day {gov.max_gas_wei_per_day}"
        )
    if PROBE_GAS_LIMIT * 10**8 > gov.max_gas_wei_per_trade:
        raise ProbeRefused(f"Probe worst-case gas (floor maxFee) exceeds limits max_gas_wei_per_trade {gov.max_gas_wei_per_trade}")


def _load_limits(args: Any) -> LiveLimits:
    limits_path = Path(os.path.expanduser(str(args.limits_file)))
    if not limits_path.exists():
        raise ProbeRefused(f"Limits file does not exist: {limits_path}")
    try:
        return load_live_limits(
            limits_path,
            state_dir=Path(tempfile.gettempdir()) / "probe_gov_state",  # never written: the probe has no Governor
            allow_unapproved=False,
            eth_usd=args.eth_usd if args.eth_usd is not None else PROBE_CONSERVATIVE_ETH_USD,
            stage=args.limits_stage,
        )
    except LimitsNotApproved as exc:
        raise ProbeRefused(f"Limits file is not approved: {exc}") from None
    except LimitsError as exc:
        raise ProbeRefused(f"Failed to parse limits file: {exc}") from None


def _parse_paths(raw: str) -> List[str]:
    req = [x.strip().upper() for x in raw.split(",") if x.strip()]
    if not req:
        raise ProbeRefused("No valid paths requested")
    if len(set(req)) != len(req) or any(x not in PATH_CHOICES for x in req):
        raise ProbeRefused(f"--paths must be a duplicate-free subset of {','.join(PATH_CHOICES)}")
    return req


def _main_impl(args: Any) -> int:
    if args.subcommand == "report":
        data, md = generate_report(args.run_dir, eth_usd=args.eth_usd, feed_mode=args.feed_mode)
        print(md)
        with open(args.run_dir / "probe_report.json", "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        with open(args.run_dir / "probe_report.md", "w", encoding="utf-8") as f:
            f.write(md)
        return 0

    if args.subcommand == "run":
        if not getattr(args, "armed", False):
            raise ProbeRefused(f"Missing required confirmation flag {CLI_ARMED_FLAG}")
    if args.per_path > ABSOLUTE_MAX_PER_PATH:
        raise ProbeRefused(f"--per-path {args.per_path} exceeds absolute maximum {ABSOLUTE_MAX_PER_PATH}")
    if args.max_total_spend_wei > ABSOLUTE_MAX_TOTAL_SPEND_WEI:
        raise ProbeRefused(f"--max-total-spend-wei {args.max_total_spend_wei} exceeds absolute maximum {ABSOLUTE_MAX_TOTAL_SPEND_WEI}")

    # Fail-closed engine check and kill file BEFORE anything else happens
    check_no_engine_running()
    try:
        check_probe_kill_file(args.kill_file)
    except ProbeHalted as ex:  # nothing has been sent yet: this is a refusal to start
        raise ProbeRefused(str(ex)) from None

    if not re.fullmatch(r"0x[0-9a-fA-F]{40}", str(args.executor_address)):
        raise ProbeRefused("--executor-address must be 0x + 40 hex")
    req_paths = _parse_paths(args.paths)

    # F3/F8: key + the selected channels' secret files are REQUIRED and checked before any network / send
    load_probe_secret_file(str(args.key_file), "Signer key")
    eira_header = blockrazor_header = ""
    if "B" in req_paths:
        eira_header = secret_header_value(load_probe_secret_file(str(args.eira_key_file), "Eira API key"), "Eira API key")
    if "C" in req_paths:
        blockrazor_header = secret_header_value(
            load_probe_secret_file(str(args.blockrazor_token_file), "BlockRazor token"), "BlockRazor token"
        )

    try:
        pool_list = load_pool_whitelist(args.pool_whitelist)
    except (OSError, ValueError) as exc:
        raise ProbeRefused(f"pool whitelist: {type(exc).__name__}") from None
    if not pool_list:
        raise ProbeRefused("Pool whitelist is empty")
    if args.pool:
        if args.pool.lower() not in {x.lower() for x in pool_list}:
            raise ProbeRefused("--pool is not in the pool whitelist")
        if not re.fullmatch(r"0x[0-9a-fA-F]{40}", args.pool):
            raise ProbeRefused("The probe pool must be a V3 pool address (0x + 40 hex)")

    # F9: the limits file really applies
    limits = _load_limits(args)
    enforce_limits_on_probe(limits, max_total_spend_wei=args.max_total_spend_wei)

    if args.subcommand == "run":
        if (Path(args.out_dir) / "probe_ledger.jsonl").exists():
            raise ProbeRefused("--out-dir already contains probe_ledger.jsonl: use a fresh directory")
        if args.feed_mode == "feed":
            validate_feed_url(args.feed_url)

    read_limiter = ReadRpcRateLimiter(max_rps=args.read_rps, max_calls=args.read_call_budget)
    reader = ProbeTransport(args.read_rpc_url, allowed_hosts=frozenset({"rpc.mainnet.chain.robinhood.com"}), rate_limiter=read_limiter)

    pool_address = select_v3_pool(reader, pool_list, args.pool)

    senders: Dict[str, ChannelSender] = {}
    if "A" in req_paths:
        senders["A"] = ChannelSender("A", SEQUENCER_URL, ProbeTransport(SEQUENCER_URL))
    if "B" in req_paths:
        eira_url = EIRA_URLS[args.eira_az]
        t_b = ProbeTransport(eira_url, headers={"X-Api-Key": eira_header})
        senders["B"] = EiraSender("B", eira_url, t_b, min_interval_s=1.0 / DEFAULT_RATE_LIMIT_EIRA_RPS)
    if "C" in req_paths:
        t_c = ProbeTransport(args.blockrazor_url, headers={"Authorization": f"Bearer {blockrazor_header}"})
        senders["C"] = ChannelSender("C", args.blockrazor_url, t_c, min_interval_s=DEFAULT_RATE_LIMIT_BLOCKRAZOR_INTERVAL_S)

    # Signer: the restricted ExecutorSigner, whitelist + per-token amountIn caps from the limits file
    signer = ExecutorSigner.from_key_file(
        str(args.key_file),
        executor_address=args.executor_address,
        allowed_tokens=[WETH_ADDR, ASSET_LABEL_TO_ADDRESS["USDG"]],
        allowed_pools=pool_list,
        max_amount_in_by_token=dict(limits.plan.max_amount_in_by_asset),
        executor_version="v2",
    )

    probe = SendPathProbe(
        signer=signer,
        reader=reader,
        senders=senders,
        pool_address=pool_address,
        out_dir=getattr(args, "out_dir", Path("probe_out")),
        paths=req_paths,
        per_path=args.per_path,
        max_total_spend_wei=args.max_total_spend_wei,
        kill_file=args.kill_file,
        limits=limits,
        min_balance_wei=args.min_balance_wei,
        max_stale_blocks=getattr(args, "max_stale_blocks", DEFAULT_MAX_STALE_BLOCKS),
    )

    if args.subcommand == "preflight":
        res = probe.run_preflight(signer.address)
        print("=== Preflight Report ===")
        print(f"EOA Address:         {res['eoa_address']}")
        print(f"Balance:             {res['balance_wei']} wei ({res['balance_wei'] / 10**18:.6f} ETH)")
        print(f"Pending Nonce:       {res['pending_nonce']}")
        print(f"Latest Nonce:        {res['latest_nonce']}")
        print(f"Slot0 sqrtPriceX96:  {res['slot0_sqrt_price']}")
        print(f"Simulation:          {res['sim_status']}")
        print(f"Est Cost Per Tx:     {res['est_cost_per_tx_wei']} wei")
        print(f"Est Total Spend:     {res['est_total_spend_wei']} wei")
        print(f"Spend Cap:           {res['max_spend_cap_wei']} wei")
        print("Engine Check:        PASS (no tools.live.engine process found; ps parse is fail-closed)")
        print("Channel checks (selected paths only):")
        for p, stat_d in res["rtt_stats"].items():
            print(f"  Path {p}: p50={stat_d['p50_ms']}ms, p90={stat_d['p90_ms']}ms [{stat_d['auth_check']}]")
        return 0

    # ---- run ----
    balance_wei, start_nonce = probe.read_start_state(signer.address)
    if args.feed_mode == "feed":
        feed_source: Any = SeqFeedSource(args.feed_url)
    else:
        print("[警告: 时间基准=轮询 (RPC poll)，k 系统性偏大，报告将醒目标注]", file=sys.stderr)
        feed_source = PollFeedSource(reader)

    probe.run_probe_loop(feed_source, start_nonce, balance_wei, feed_mode=args.feed_mode)
    print("Probe run finished successfully.")
    data, md = generate_report(args.out_dir)
    print(md)
    with open(Path(args.out_dir) / "probe_report.json", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    with open(Path(args.out_dir) / "probe_report.md", "w", encoding="utf-8") as f:
        f.write(md)
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Exit codes: 0 ok, 2 refused (nothing sent), 3 halted during the run, 4 unexpected error."""
    parser = build_parser()
    args = parser.parse_args(argv)  # argparse errors -> SystemExit(2)
    try:
        return _main_impl(args)
    except NonSkipReceipt as ex:
        print("!!! CRITICAL: NON-SKIP RECEIPT -- PROBE STOPPED !!!", file=sys.stderr)
        print(f"HALTED: {type(ex).__name__}: {scrub_text(ex)}", file=sys.stderr)
        return 3
    except ProbeHalted as ex:
        print(f"HALTED: {type(ex).__name__}: {scrub_text(ex)}", file=sys.stderr)
        return 3
    except ProbeError as ex:
        print(f"REFUSED: {type(ex).__name__}: {scrub_text(ex)}", file=sys.stderr)
        return 2
    except Exception as ex:  # noqa: BLE001 - any other failure: scrubbed one-liner, never a traceback with locals
        print(f"ERROR: {type(ex).__name__}: {scrub_text(ex)}", file=sys.stderr)
        return 4


if __name__ == "__main__":
    sys.exit(main())
