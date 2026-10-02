#!/usr/bin/env python3
"""
tools/live/latency_probe.py -- RH chain (Robinhood Chain, chain id 4663, Arbitrum
Nitro, FCFS) submit-latency probe.

PURPOSE
    Measure, from a fixed vantage point (Ohio), (a) JSON-RPC submit RTT to the
    sequencer on a kept-alive connection vs a fresh connection, (b) time from
    send until the tx hash first appears on the public sequencer feed, (c) the
    block / in-block position the tx lands at (read from the receipt via a
    read-only RPC), and (d) how eth_sendRawTransactionConditional behaves when
    its condition can never hold. The probe only ever sends 0-ETH self-transfers.
    No DEX/contract interaction, so there is no market risk; the only cost is gas.

RISK BOUNDARY (read this before approving a live run)
    * Default mode is ``dry-run``: builds the plan, estimates cost, runs the
      SAME loop/caps/stop logic against a simulated clock. It never signs, never
      touches a private key (unless --key-file is given just to print the address),
      and never opens a network connection (unless --dry-run-read-chain is given,
      which performs READ-ONLY JSON-RPC calls only).
    * ``--mode live`` is refused unless ALL of: the flag
      --i-understand-this-sends-real-transactions, env RH_PROBE_ARMED=1, a key file
      that exists / is a regular non-symlink file owned by the current user / mode
      0600 with a parent directory mode 0700, and a sequencer URL whose host is on
      LIVE_ALLOWED_SEQUENCER_HOSTS (https only).
    * The ONLY code path that broadcasts anything is ``Probe._send_raw``. The two
      broadcast method names appear as string literals in that function and
      nowhere else (a unit test enforces this). The read path (``Reader``) has an
      allow-list of read-only methods and refuses everything else.
    * Every transaction is: to=self, value=0, gas limit 21000 by default,
      chainId 4663, EIP-1559 type 2. Spend is bounded by
      gas_limit * max_fee_per_gas per sent tx (worst-case upper bound, including
      ambiguous/timeout sends and conditional attempts), accumulated and checked
      BEFORE each send. Hard ceilings (HARD_*) cap what CLI flags may request.
    * Stops (no automatic retry of any send, ever): --max-txs, --window-seconds,
      --max-spend-eth, kill file existing, nonce conflict, ANY unexpected
      error/rejection (incl. compliance rejections), hash mismatch, transport
      failure. On stop the scene (stop.json + jsonl records) is saved and the
      probe exits non-zero for abnormal reasons.
    * Conditional test: the unsatisfiable condition is timestampMax = now - 120 s. NOTE (learned in the first
      real run): on Arbitrum/Nitro the block numbers inside conditional options (blockNumberMin/Max) are L1
      block numbers (receipt l1BlockNumber ~26M), NOT L2 numbers (~77M); an "L2 block - 10" blockNumberMax is
      in the future of L1, is satisfied, and the tx gets included. Do not use L2 numbers there.
    * Spend accounting: every tx that may be on chain (accepted sends, an unexpectedly accepted conditional tx,
      ambiguous sends) is receipt-checked; spend_actual_kind is "exact" only if all receipts parsed AND the
      balance difference (start - end, reported as spend_balance_diff_wei) equals the receipts sum.
    * HTTP sessions use trust_env=False (no proxy/netrc/env overrides). Output dir is 0700,
      records/summary/stop files 0600 (default out dir probe_out/ is git-ignored).
    * Two endpoints. SEND: the sequencer (sequencer.mainnet.chain.robinhood.com) which only serves send
      methods -- it answers eth_chainId with HTTP 200 + "method does not exist/is not available". READ: the
      public RPC (default https://rpc.mainnet.chain.robinhood.com; override ONLY via env RH_PROBE_READ_RPC,
      never argv; in live it must be https and on the allow-list or named by --allow-read-rpc-host). EVERY
      read (chainId, gasPrice, priority fee, nonce, balance, estimateGas, blockNumber, receipts) goes to the
      read endpoint and chain id 4663 is verified there only. The send endpoint only gets a reachability
      check (an "unavailable method" reply counts as reachable) plus the handshake/warm-up eth_chainId
      probes, where that same reply is a valid RTT sample (error_code recorded).
    * Signing lives in tools/live/probe_signer.py: a restricted signer that can only produce the
      0-ETH self-transfer shape (every field hard-asserted before signing). SIGTERM/SIGINT set a
      stop, then stop.json + summary.json are written. Receipt polling is <= 10 reads/s and bounded.
    * The private key is read only from --key-file (raw hex, or JSON keystore plus
      --keystore-password-file). Never from argv/env. It is held in ``Redacted``
      (repr/str/format/pickle all safe) and is never logged or put in exceptions.
    * gas limit caveat: on Nitro the L1-posting component is part of gasUsed, so
      21000 may be too low for a real transfer. Preflight calls eth_estimateGas and
      refuses to run if the estimate exceeds --gas-limit (raise it deliberately).

DEPENDENCY (not in requirements-dev.txt; install on the Ohio host explicitly):
    pip install eth-account==0.13.7        # needed for signing, key generation, keystore decrypt

USAGE
    python3 -m tools.live.latency_probe generate-key --out ~/rh/secrets/probe_key.json
    python3 -m tools.live.latency_probe run --key-file PATH --print-address
    python3 -m tools.live.latency_probe run                      # dry-run (default)
    RH_PROBE_ARMED=1 python3 -m tools.live.latency_probe run --mode live \\
        --i-understand-this-sends-real-transactions --key-file PATH

Exit codes: 0 normal finish (incl. kill file), 2 abnormal stop / bad arguments,
3 live refused (arming / key-file checks).
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
import secrets
import signal
import socket
import stat
import sys
import threading
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union
from urllib.parse import urlparse

from tools.live.probe_signer import HARD_MAX_FEE, HARD_MAX_GAS, ProbeSigner
from tools.shadow import seq_feed

log = logging.getLogger("latency_probe")

CHAIN_ID = 4663
SEQUENCER_URL = "https://sequencer.mainnet.chain.robinhood.com"  # SEND endpoint: only accepts send-type methods
LIVE_ALLOWED_SEQUENCER_HOSTS = frozenset({"sequencer.mainnet.chain.robinhood.com"})
READ_RPC_URL = "https://rpc.mainnet.chain.robinhood.com"  # READ endpoint (every read goes here)
LIVE_ALLOWED_READ_HOSTS = frozenset({"rpc.mainnet.chain.robinhood.com"})
DEFAULT_KILL_FILE = "~/rh/secrets/PROBE_STOP"
WEI_PER_ETH = 10**18
WEI_PER_GWEI = 10**9

# Absolute ceilings: CLI flags may lower these, never raise them.
HARD_MAX_TXS = 1000
HARD_MAX_RATE_PER_SEC = 5.0
HARD_MAX_SPEND_ETH = Decimal("0.01")
HARD_MAX_FEE_GWEI = Decimal(HARD_MAX_FEE) / WEI_PER_GWEI  # 2 gwei; same ceiling the signer enforces
HARD_MAX_RECEIPT_SECONDS = 120.0
RECEIPT_MIN_INTERVAL = 0.1  # <= 10 receipt reads per second
RECEIPT_ROUND_SLEEP = 0.5
SIGNAL_FINALIZE_SECONDS = 5.0
NONCE_LAG_RETRY_SECONDS = 3.0
NONCE_LAG_POLL_SECONDS = 0.25
CONDITIONAL_PAST_SECONDS = 120

NORMAL_STOP_REASONS = frozenset({"max_txs", "window", "max_spend", "kill_file", "ka_tests_done"})

READ_ONLY_METHODS = frozenset(
    {
        "eth_chainId",
        "eth_blockNumber",
        "eth_gasPrice",
        "eth_maxPriorityFeePerGas",
        "eth_getTransactionCount",
        "eth_getBalance",
        "eth_getTransactionReceipt",
        "eth_estimateGas",
        "eth_getStorageAt",
        "eth_getLogs",
    }
)

V3_SWAP_TOPIC = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
DEFAULT_KA_STABLE_ADDRESS = "0xD5285F7F548794EB09e1834A94B7a344Fd72bFE9"

_NONCE_ERR = re.compile(r"nonce too (low|high)|already known|replacement transaction|known transaction", re.I)
_COMPLIANCE_ERR = re.compile(r"compliance|sanction|blocked address|blacklist|not permitted|forbidden|denied", re.I)
# EXPECTED rejection of the conditional test:
#   (a) JSON-RPC error code in CONDITIONAL_REJECT_CODES ({-32003, -32000}), AND
#   (b) message contains one of the 6 exact Nitro condition phrases (case-insensitive),
#   AND the message must not contain any exclusion word or veto code (-32601, -32602, -32005).
CONDITIONAL_REJECT_CODES = frozenset({-32003, -32000})
_CONDITIONAL_EXCLUDE = re.compile(r"insufficient|underpriced|rate|limit|gas|fee|balance|nonce|compliance", re.I)
_VETO_CODES = frozenset({-32601, -32602, -32005})

_CONDITIONAL_PATTERNS = (
    ("timestamp_max", re.compile(r"TimestampMax condition not met", re.I)),
    ("timestamp_min", re.compile(r"TimestampMin condition not met", re.I)),
    ("blocknumber_max", re.compile(r"BlockNumberMax condition not met", re.I)),
    ("blocknumber_min", re.compile(r"BlockNumberMin condition not met", re.I)),
    ("slot_value", re.compile(r"Storage slot value condition not met", re.I)),
    ("storage_root", re.compile(r"Storage root hash condition not met", re.I)),
)
_OLD_STATE_PREFIX = re.compile(r"conditions check failed for old state:", re.I)

# The sequencer (send) endpoint only serves send-type methods; any other method (eth_chainId ...) gets a
# JSON-RPC "method not available" error over HTTP 200. That still proves the endpoint is reachable and
# answers JSON-RPC, so it is a VALID reachability / RTT sample, not a failure.
_METHOD_UNAVAILABLE = re.compile(r"does not exist|is not available|method not found|not supported|unknown method", re.I)
_HEX_KEY = re.compile(r"^(0x)?[0-9a-fA-F]{64}$")


def format_hex32(val: int) -> str:
    """Format non-negative integer into exact 0x + 64 lowercase hex characters."""
    if val < 0 or val >= (1 << 256):
        raise ValueError(f"value out of 256-bit range: {val}")
    return f"0x{val:064x}"


def to_hex32(val: Union[int, str]) -> str:
    """Convert int or hex string into exact 0x + 64 lowercase hex characters."""
    if isinstance(val, str):
        v = val.strip()
        n = int(v, 16) if v.startswith(("0x", "0X")) else int(v)
    else:
        n = int(val)
    return format_hex32(n)


# ---------------------------------------------------------------------------
# Secret handling
# ---------------------------------------------------------------------------
class Redacted:
    """Holds secret bytes; every string/serialization path is redacted."""

    __slots__ = ("_v",)

    def __init__(self, value: bytes) -> None:
        object.__setattr__(self, "_v", bytes(value))

    def reveal(self) -> bytes:
        return self._v

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("Redacted is immutable")

    def __repr__(self) -> str:
        return "Redacted(****)"

    __str__ = __repr__

    def __format__(self, spec: str) -> str:
        return "Redacted(****)"

    def __reduce__(self):  # blocks pickle/copy
        raise TypeError("Redacted cannot be serialized")

    def __eq__(self, other: object) -> bool:
        return self is other

    def __hash__(self) -> int:
        return id(self)


def match_expected_conditional_rejection(err: Optional[Dict[str, Any]]) -> Optional[str]:
    """Return category label for expected conditional rejection, else None.
    Accepts codes -32003 and -32000. Matches the 6 exact Nitro condition phrases (case-insensitive).
    Prefix 'conditions check failed for old state:' yields 'old_state:<kind>'.
    Vetoes on exclusion words, nonce/compliance errors, or veto codes (-32601, -32602, -32005)."""
    if not isinstance(err, dict):
        return None
    code = err.get("code")
    msg = str(err.get("message") or "")
    if code in _VETO_CODES or _CONDITIONAL_EXCLUDE.search(msg) or _NONCE_ERR.search(msg) or _COMPLIANCE_ERR.search(msg):
        return None
    if code not in CONDITIONAL_REJECT_CODES:
        return None
    for kind, pat in _CONDITIONAL_PATTERNS:
        if pat.search(msg):
            if _OLD_STATE_PREFIX.search(msg):
                return f"old_state:{kind}"
            return kind
    return None


def classify_send_endpoint_probe(res: Any) -> Tuple[bool, Optional[int], str]:
    """Judge one eth_chainId probe sent to the SEND endpoint. Returns (ok, error_code, detail).
    ok only for: HTTP 200 + JSON body that is either a "method unavailable" JSON-RPC error
    (-32601 or matching text; error_code is returned) or a valid chainId result equal to 4663.
    Any transport error, non-200 status, unparsable body or any other JSON-RPC error is a failure."""
    if getattr(res, "error", None):
        return False, None, f"transport error {res.error}"
    if res.http_status != 200:
        return False, None, f"http status {res.http_status}"
    body = res.body
    if not isinstance(body, dict):
        return False, None, "no JSON body"
    err = body.get("error")
    if isinstance(err, dict):
        code, msg = err.get("code"), str(err.get("message") or "")
        if code == -32601 or _METHOD_UNAVAILABLE.search(msg):
            return True, code, "method unavailable (expected on the sequencer endpoint)"
        return False, code if isinstance(code, int) else None, f"unexpected rpc error code={code}: {msg[:200]}"
    if "result" in body:
        try:
            chain = _hex_int(body["result"])
        except RpcError:
            return False, None, "malformed chainId result"
        if chain != CHAIN_ID:
            return False, None, f"send endpoint chain id {chain} != {CHAIN_ID}"
        return True, None, "chainId ok"
    return False, None, "neither result nor error"


class ProbeError(Exception):
    """Base for probe errors. Messages must never contain key material."""


class KeyFileError(ProbeError):
    pass


class PlanError(ProbeError):
    pass


class RpcError(ProbeError):
    def __init__(self, message: str, code: Optional[int] = None, kind: str = "rpc") -> None:
        super().__init__(message)
        self.code = code
        self.kind = kind


class SendRefused(ProbeError):
    pass


def _lazy_eth_account():
    try:
        import eth_account  # noqa: local import by design (not a declared repo dependency)
    except ImportError as ex:  # pragma: no cover
        raise ProbeError("eth_account is required for signing/key generation but is not installed") from ex
    return eth_account


def check_key_file_perms(path: str) -> List[str]:
    """Return a list of problems (empty == OK): regular non-symlink file, owned by
    the current user, mode exactly 0600, parent dir mode exactly 0700."""
    problems: List[str] = []
    try:
        st = os.lstat(path)
    except OSError:
        return ["key file does not exist or is not accessible"]
    if stat.S_ISLNK(st.st_mode):
        problems.append("key file is a symlink")
        return problems
    if not stat.S_ISREG(st.st_mode):
        problems.append("key file is not a regular file")
    if hasattr(os, "getuid") and st.st_uid != os.getuid():
        problems.append("key file is not owned by the current user")
    if stat.S_IMODE(st.st_mode) != 0o600:
        problems.append(f"key file mode is {stat.S_IMODE(st.st_mode):04o}, must be 0600")
    try:
        pst = os.stat(os.path.dirname(os.path.abspath(path)))
        if stat.S_IMODE(pst.st_mode) != 0o700:
            problems.append(f"key file parent directory mode is {stat.S_IMODE(pst.st_mode):04o}, must be 0700")
    except OSError:
        problems.append("key file parent directory is not accessible")
    return problems


def check_secret_file_perms(path: str) -> List[str]:
    """Password-file check: regular non-symlink file owned by us, no group/world access at all."""
    try:
        st = os.lstat(path)
    except OSError:
        return ["cannot read password file"]
    problems: List[str] = []
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        problems.append("not a regular non-symlink file")
    if hasattr(os, "getuid") and st.st_uid != os.getuid():
        problems.append("not owned by the current user")
    if stat.S_IMODE(st.st_mode) & 0o077:
        problems.append("must not be group/world accessible")
    return problems


def load_key(path: str, password_file: Optional[str] = None) -> Redacted:
    """Load a private key from a file (raw hex, or JSON keystore + password file).
    Error messages never include file contents."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read().strip()
    except (OSError, UnicodeDecodeError):
        raise KeyFileError("cannot read key file") from None
    if content.startswith("{"):
        if not password_file:
            raise KeyFileError("keystore JSON key file requires --keystore-password-file")
        problems = check_secret_file_perms(password_file)
        if problems:
            raise KeyFileError("password file rejected: " + "; ".join(problems))
        try:
            with open(password_file, "r", encoding="utf-8") as f:
                password = f.read().rstrip("\r\n")
            keystore = json.loads(content)
            key_bytes = bytes(_lazy_eth_account().Account.decrypt(keystore, password))
        except ProbeError:
            raise
        except Exception:  # noqa: BLE001 -- never leak details
            raise KeyFileError("cannot decrypt keystore (bad password or malformed keystore)") from None
        return Redacted(key_bytes)
    if not _HEX_KEY.match(content):
        raise KeyFileError("key file is neither a JSON keystore nor 64 hex characters")
    return Redacted(bytes.fromhex(content[2:] if content.startswith("0x") else content))


def generate_key_file(out: str) -> str:
    """Create a NEW key file (dir 0700 if we create it, file 0600, O_EXCL) and return
    the address. Refuses to overwrite. The key is never printed."""
    eth_account = _lazy_eth_account()
    path = os.path.abspath(os.path.expanduser(out))
    parent = os.path.dirname(path)
    if os.path.lexists(path):
        raise KeyFileError("refusing to overwrite existing file")
    if not os.path.isdir(parent):
        os.makedirs(parent, mode=0o700)
        os.chmod(parent, 0o700)
    elif stat.S_IMODE(os.stat(parent).st_mode) != 0o700:
        raise KeyFileError("existing parent directory is not mode 0700; refusing (fix it yourself)")
    while True:
        key = secrets.token_bytes(32)
        try:
            acct = eth_account.Account.from_key(key)
            break
        except Exception:  # noqa: BLE001 -- out-of-range scalar, draw again
            continue
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(key.hex() + "\n")
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise
    return acct.address


# ---------------------------------------------------------------------------
# Clocks
# ---------------------------------------------------------------------------
class RealClock:
    def monotonic(self) -> float:
        return time.monotonic()

    def utc_epoch(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)


class SimClock:
    """Deterministic clock: sleep() advances virtual time instantly (dry-run + tests)."""

    def __init__(self, mono: float = 1000.0, epoch: float = 1_800_000_000.0) -> None:
        self._mono = mono
        self._epoch = epoch

    def monotonic(self) -> float:
        return self._mono

    def utc_epoch(self) -> float:
        return self._epoch

    def sleep(self, seconds: float) -> None:
        self.advance(max(0.0, seconds))

    def advance(self, seconds: float) -> None:
        self._mono += seconds
        self._epoch += seconds


def iso_utc(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat(timespec="microseconds")


# ---------------------------------------------------------------------------
# HTTP transport + read path
# ---------------------------------------------------------------------------
@dataclass
class TransportResult:
    http_status: Optional[int]
    body: Optional[Dict[str, Any]]
    error: Optional[str]  # transport-level failure class name, never a URL/secret
    conn: str  # "new" | "reused"
    conn_source: str = "heuristic"  # "urllib3_connect_counter" (real connect() counter) | "fresh_session" | "heuristic"


class ConnCounter:
    """Thread-safe count of sockets actually connect()ed by a session's pools."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._n = 0

    def bump(self) -> None:
        with self._lock:
            self._n += 1

    @property
    def value(self) -> int:
        with self._lock:
            return self._n


def _nodelay_adapter():
    """Adapter factory: TCP_NODELAY + a connect() counter.

    The counter lives in HTTP(S)Connection subclasses installed through the pool manager's
    pool_classes_by_scheme (requests/urllib3 build the REAL pools, keyed by key_cert_reqs etc., via
    that table -- so counting in the connection class is independent of which pool object is used;
    reading PoolManager.connection_from_url() would return a different pool and always see 0)."""
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.connection import HTTPConnection, HTTPSConnection
    from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool

    class _NoDelayAdapter(HTTPAdapter):
        def __init__(self, *a: Any, **k: Any) -> None:
            self.conn_counter = ConnCounter()  # must exist before HTTPAdapter.__init__ builds the poolmanager
            super().__init__(*a, **k)

        def init_poolmanager(self, connections, maxsize, block=False, **pool_kwargs):  # type: ignore[override]
            counter = self.conn_counter
            base = getattr(HTTPConnection, "default_socket_options", None) or getattr(HTTPConnection, "default_options", [])
            pool_kwargs["socket_options"] = list(base) + [(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)]

            class _CountingHTTP(HTTPConnection):
                def connect(self) -> None:
                    counter.bump()
                    super().connect()

            class _CountingHTTPS(HTTPSConnection):
                def connect(self) -> None:
                    counter.bump()
                    super().connect()

            class _PoolHTTP(HTTPConnectionPool):
                ConnectionCls = _CountingHTTP

            class _PoolHTTPS(HTTPSConnectionPool):
                ConnectionCls = _CountingHTTPS

            super().init_poolmanager(connections, maxsize, block=block, **pool_kwargs)
            self.poolmanager.pool_classes_by_scheme = {"http": _PoolHTTP, "https": _PoolHTTPS}

    return requests, _NoDelayAdapter


class HttpTransport:
    """JSON-RPC over a kept-alive requests.Session (TCP_NODELAY). fresh=True uses a
    throw-away session, i.e. a brand-new TCP+TLS connection, measured separately.

    Connection type ("new"/"reused") comes from a counter bumped in connect() of our own
    HTTP(S)Connection subclasses (installed on the session's pools by the adapter), read before and
    after each request: it increases iff a socket was really connect()ed for that request, including
    a silent reconnect after the server dropped an idle keep-alive, or a failed connect attempt.
    conn_source="urllib3_connect_counter". If the counter is unavailable (foreign session object) we
    fall back to a first-request heuristic and say so with conn_source="heuristic". LIMITS: TLS
    session resumption is not distinguished from a full handshake; a request that fails drops the
    long-lived session so the next one is (correctly) "new"."""

    def __init__(self, url: str, timeout: float = 5.0) -> None:
        self.url = url
        self.timeout = timeout
        self._session = None
        self._used = False

    def _new_session(self):
        requests, adapter_cls = _nodelay_adapter()
        s = requests.Session()
        s.trust_env = False  # never pick up HTTP(S)_PROXY / NETRC / CA-bundle env overrides
        s.mount("https://", adapter_cls())
        s.mount("http://", adapter_cls())
        s.headers.update({"Content-Type": "application/json", "User-Agent": "rh-latency-probe/1.0"})
        return s

    def _pool_count(self, session: Any) -> Optional[int]:
        try:
            return int(session.get_adapter(self.url).conn_counter.value)
        except Exception:  # noqa: BLE001 -- counter unavailable => heuristic
            return None

    @staticmethod
    def _judge(fresh: bool, heuristic: str, before: Optional[int], after: Optional[int]) -> Tuple[str, str]:
        if fresh:
            return "new", "fresh_session"
        if before is None or after is None:
            return heuristic, "heuristic"
        return ("new" if after > before else "reused"), "urllib3_connect_counter"

    def post(self, payload: Dict[str, Any], fresh: bool = False) -> TransportResult:
        if fresh:
            session, heuristic = self._new_session(), "new"
        else:
            if self._session is None:
                self._session = self._new_session()
            session, heuristic = self._session, ("reused" if self._used else "new")
        before = self._pool_count(session)
        try:
            resp = session.post(self.url, data=json.dumps(payload), timeout=self.timeout, allow_redirects=False)
            if not fresh:
                self._used = True
            conn, src = self._judge(fresh, heuristic, before, self._pool_count(session))
            try:
                body = resp.json()
            except ValueError:
                return TransportResult(resp.status_code, None, "invalid_json", conn, src)
            return TransportResult(resp.status_code, body if isinstance(body, dict) else None, None, conn, src)
        except Exception as ex:  # noqa: BLE001 -- report class only (messages may embed URLs)
            conn, src = self._judge(fresh, heuristic, before, self._pool_count(session))
            if not fresh:
                self._session, self._used = None, False  # force reconnect next time
            return TransportResult(None, None, type(ex).__name__, conn, src)
        finally:
            if fresh:
                session.close()

    def close(self) -> None:
        if self._session is not None:
            self._session.close()


class Reader:
    """Read-only JSON-RPC. Refuses any method not in READ_ONLY_METHODS."""

    def __init__(self, transport: Any) -> None:
        self.transport = transport
        self._id = 0

    def call(self, method: str, params: Optional[list] = None, fresh: bool = False) -> Any:
        if method not in READ_ONLY_METHODS:
            raise RpcError("method not allowed on read path", kind="refused")
        self._id += 1
        payload = {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params or []}
        res = self.transport.post(payload, fresh=True) if fresh else self.transport.post(payload)
        if res.error or res.body is None:
            raise RpcError(f"transport failure: {res.error or 'no body'}", kind="transport")
        if "error" in res.body:
            err = res.body["error"] or {}
            raise RpcError(str(err.get("message", "rpc error"))[:300], code=err.get("code"))
        return res.body.get("result")


_HEX_QTY = re.compile(r"^0x[0-9a-fA-F]+$")


def _hex_int(v: Any) -> int:
    """Strict JSON-RPC quantity parser: hex string (or plain int), never bool, never negative."""
    if isinstance(v, bool) or v is None:
        raise RpcError("malformed numeric result", kind="malformed")
    if isinstance(v, str):
        if not _HEX_QTY.match(v):
            raise RpcError("malformed numeric result", kind="malformed")
        n = int(v, 16)
    elif isinstance(v, int):
        n = v
    else:
        raise RpcError("malformed numeric result", kind="malformed")
    if n < 0:
        raise RpcError("negative numeric result", kind="malformed")
    return n


# ---------------------------------------------------------------------------
# Plan (shared by dry-run and live)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ProbeConfig:
    mode: str = "dry-run"
    max_txs: int = 300
    max_rate_per_sec: float = 1.0
    max_spend_wei: int = 3 * 10**15
    window_seconds: float = 1200.0
    kill_file: str = DEFAULT_KILL_FILE
    conditional_tests: int = 0
    max_fee_gwei: Decimal = Decimal("0.2")
    fee_headroom: float = 1.5
    gas_limit: int = 21000
    new_conn_every: int = 10
    settle_seconds: float = 10.0
    receipt_timeout_seconds: float = 30.0
    nonce_check_every: int = 20
    handshake_probes: int = 10
    fee_refresh_every: int = 25
    dry_run_read_chain: bool = False
    assume_gas_price_wei: int = 20_000_000  # 0.02 gwei
    assume_nonce: int = 0
    assume_balance_wei: int = 5 * 10**15
    sequencer_url: str = SEQUENCER_URL
    read_rpc_url: str = READ_RPC_URL
    feed_url: str = seq_feed.FEED_URL
    http_timeout: float = 5.0
    out_dir: str = ""
    ka_tests: Tuple[str, ...] = ()
    ka_stable_address: str = DEFAULT_KA_STABLE_ADDRESS
    ka_stable_slot: int = 0
    ka_fresh_tries: int = 3
    ka_ttl_s: int = 10
    skip_latency_window: bool = False

    @property
    def max_fee_cap_wei(self) -> int:
        return int(self.max_fee_gwei * WEI_PER_GWEI)


@dataclass
class ChainState:
    chain_id: int
    gas_price: int
    max_priority: int
    latest_nonce: int
    pending_nonce: int
    balance: int
    block_number: int
    gas_estimate: Optional[int]


@dataclass(frozen=True)
class Plan:
    address: str
    nonce_start: int
    max_fee_per_gas: int
    max_priority_fee_per_gas: int
    gas_limit: int
    worst_cost_per_tx: int
    planned_txs: int
    predicted_stop: str


def fees_for(cfg: ProbeConfig, gas_price: int, max_priority: int) -> Tuple[int, int]:
    """Validated (maxFeePerGas, maxPriorityFeePerGas). Guarantees 0 < max_fee <= cap and
    0 <= prio <= max_fee, or raises PlanError (so a zero/negative feed can never shrink the
    per-tx worst-case cost used by the spend cap)."""
    cap = cfg.max_fee_cap_wei
    if cap <= 0 or cap > HARD_MAX_FEE:
        raise PlanError("fee cap out of bounds")
    if not (21000 <= cfg.gas_limit <= HARD_MAX_GAS):
        raise PlanError("gas limit out of bounds")
    if gas_price <= 0:
        raise PlanError("gas price must be positive")
    if max_priority < 0:
        raise PlanError("priority fee must be non-negative")
    if gas_price > cap:
        raise PlanError(f"gas price {gas_price} wei exceeds --max-fee-gwei cap {cap} wei")
    max_fee = min(cap, max(gas_price + 1, int(gas_price * cfg.fee_headroom)))
    prio = min(max_priority, max_fee)
    if not (0 < max_fee <= cap) or not (0 <= prio <= max_fee) or cfg.gas_limit * max_fee <= 0:
        raise PlanError("computed fees out of bounds")
    return max_fee, prio


def build_plan(cfg: ProbeConfig, address: str, st: ChainState) -> Plan:
    if st.chain_id != CHAIN_ID:
        raise PlanError(f"chain id {st.chain_id} != {CHAIN_ID}")
    if st.pending_nonce != st.latest_nonce:
        raise PlanError("account has pending transactions at start (pending nonce != latest nonce)")
    if st.gas_estimate is not None and st.gas_estimate > cfg.gas_limit:
        raise PlanError(f"eth_estimateGas {st.gas_estimate} exceeds gas limit {cfg.gas_limit}; raise --gas-limit deliberately")
    max_fee, prio = fees_for(cfg, st.gas_price, st.max_priority)
    worst = cfg.gas_limit * max_fee
    if worst <= 0:
        raise PlanError("worst-case cost is zero; refusing (cannot bound spend)")
    if st.balance < cfg.max_spend_wei:
        raise PlanError("balance below --max-spend-eth; fund the account or lower the cap")
    by_rate = int(cfg.window_seconds * cfg.max_rate_per_sec) + 1
    by_spend = cfg.max_spend_wei // worst
    planned = max(0, min(cfg.max_txs, by_rate, by_spend))
    predicted = min(
        (("max_txs", cfg.max_txs), ("window", by_rate), ("max_spend", by_spend)), key=lambda kv: kv[1]
    )[0]
    return Plan(address, st.latest_nonce, max_fee, prio, cfg.gas_limit, worst, planned, predicted)


def percentile(values: Sequence[float], p: float) -> Optional[float]:
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * p / 100.0
    lo = int(k)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def stats(values: Sequence[float]) -> Dict[str, Any]:
    v = list(values)
    return {
        "n": len(v),
        "min": min(v) if v else None,
        "p50": percentile(v, 50),
        "p90": percentile(v, 90),
        "p99": percentile(v, 99),
        "max": max(v) if v else None,
    }


# ---------------------------------------------------------------------------
# Feed matching
# ---------------------------------------------------------------------------
class FeedWatcher:
    """Records the first local time a watched tx hash is seen on the sequencer feed.
    Hashes must be registered BEFORE the send (the feed can beat the HTTP ack)."""

    def __init__(self, clock: Any) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._watch: set = set()
        self.first_seen: Dict[str, Tuple[float, int]] = {}  # hash -> (monotonic, feed block/sequence)

    def watch(self, tx_hash: str) -> None:
        with self._lock:
            self._watch.add(tx_hash.lower())

    def on_tx_hashes(self, block_number: int, hashes: Sequence[str]) -> None:
        t = self._clock.monotonic()
        with self._lock:
            for h in hashes:
                h = h.lower()
                if h in self._watch and h not in self.first_seen:
                    self.first_seen[h] = (t, block_number)

    def get(self, tx_hash: str) -> Optional[Tuple[float, int]]:
        with self._lock:
            return self.first_seen.get(tx_hash.lower())


class FeedThread:
    """Runs tools.shadow.seq_feed.SeqFeedClient (decoding kind=4 signed txs) in a
    background thread, forwarding decoded hashes to a FeedWatcher. Read-only."""

    def __init__(self, watcher: FeedWatcher, feed_url: str, max_runtime_seconds: float) -> None:
        self.watcher = watcher
        self._url = feed_url
        self._max_runtime = max_runtime_seconds
        self._thread: Optional[threading.Thread] = None
        self._loop = None
        self._task = None

    def start(self) -> None:
        import asyncio

        client = seq_feed.SeqFeedClient(
            on_block=lambda block, ns: None, feed_url=self._url, on_tx_hashes=self.watcher.on_tx_hashes
        )

        async def _main() -> None:
            self._task = asyncio.current_task()
            try:
                await client.run_forever(max_runtime_seconds=self._max_runtime)
            except asyncio.CancelledError:
                pass

        def _run() -> None:
            self._loop = asyncio.new_event_loop()
            try:
                self._loop.run_until_complete(_main())
            finally:
                self._loop.close()

        self._thread = threading.Thread(target=_run, name="probe-feed", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._loop is not None and self._task is not None and not self._loop.is_closed():
            try:
                self._loop.call_soon_threadsafe(self._task.cancel)
            except RuntimeError:
                pass
        if self._thread is not None:
            self._thread.join(timeout=5.0)


class NullFeed:
    def __init__(self, watcher: FeedWatcher) -> None:
        self.watcher = watcher

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
class RecordWriter:
    """Output dir is created 0700 (an EXISTING dir must already be 0700 -- we never chmod
    a directory we did not create); every file is created/forced to 0600."""

    def __init__(self, out_dir: str) -> None:
        self.dir = Path(out_dir)
        if self.dir.exists():
            if stat.S_IMODE(self.dir.stat().st_mode) != 0o700:
                raise ProbeError("existing output directory is not mode 0700; refusing")
        else:
            os.makedirs(self.dir, mode=0o700, exist_ok=True)
            os.chmod(self.dir, 0o700)
        self.jsonl = self.dir / "records.jsonl"
        self._tmp_seq = 0

    @staticmethod
    def _open(path: Path, flags: int) -> int:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | flags, 0o600)
        os.fchmod(fd, 0o600)
        return fd

    def append(self, kind: str, **fields: Any) -> Dict[str, Any]:
        rec = {"kind": kind, **fields}
        with os.fdopen(self._open(self.jsonl, os.O_APPEND), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, sort_keys=True, default=str) + "\n")
            f.flush()
            os.fsync(f.fileno())
        return rec

    def write_json(self, name: str, obj: Any) -> None:
        """Atomic (tmp + rename), so a signal handler that re-writes stop.json while the main flow is
        mid-write can never leave an interleaved/corrupt file. The file ends up 0600."""
        self._tmp_seq += 1
        tmp = self.dir / f".{name}.{os.getpid()}.{self._tmp_seq}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(json.dumps(obj, indent=2, sort_keys=True, default=str) + "\n")
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.dir / name)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise


@dataclass
class SendOutcome:
    start_mono: float
    ack_mono: float
    start_utc: str
    ack_utc: str
    conn: str
    http_status: Optional[int]
    result: Optional[str]
    rpc_error: Optional[Dict[str, Any]]
    transport_error: Optional[str]
    conn_source: str = "heuristic"

    @property
    def rtt_ms(self) -> float:
        return (self.ack_mono - self.start_mono) * 1000.0


# ---------------------------------------------------------------------------
# The probe
# ---------------------------------------------------------------------------
class Probe:
    def __init__(
        self,
        cfg: ProbeConfig,
        *,
        clock: Any,
        writer: RecordWriter,
        reader: Any = None,
        transport: Any = None,
        signer: Any = None,
        feed: Any = None,
        armed: bool = False,
        address: Optional[str] = None,
        timer: Any = None,
    ) -> None:
        if cfg.mode not in ("dry-run", "live"):
            raise ProbeError("mode must be dry-run or live")
        if cfg.mode == "live":
            if not armed:
                raise SendRefused("live mode requires an armed probe (see check_live_armed)")
            if reader is None or transport is None or signer is None or feed is None:
                raise SendRefused("live mode requires reader, transport, signer and feed")
        self.cfg, self.clock, self.writer = cfg, clock, writer
        self.reader, self.transport, self.signer, self.feed = reader, transport, signer, feed
        self._armed = armed
        # RTT timer for the send-endpoint probes (handshake/warm-up): defaults to the injected clock; the
        # dry-run read-chain drill passes time.monotonic because its SimClock does not advance during real I/O.
        self.timer = timer or clock.monotonic
        self.finalize_errors: List[str] = []
        self.unparsed_receipts: set = set()
        self.signals: List[str] = []
        self._signalled = False
        self._finishing = False  # set once shutdown/finalize has begun: further signals are only recorded
        self._finished = False
        self._in_send = False  # critical section: from signing until the send record is persisted
        self._outcome_in = False
        self._abort_after_send = False  # 2nd signal arrived inside the critical section
        self.in_flight: Optional[Dict[str, Any]] = None
        self.handshakes: List[Dict[str, Any]] = []
        self.warmup_rtt_ms: Optional[float] = None
        self.warmup_error_code: Optional[int] = None
        self.address = signer.address if signer is not None else (address or "0x" + "00" * 18 + "dead")
        self.plan: Optional[Plan] = None
        self.fees: Tuple[int, int] = (0, 0)
        self.nonce = 0
        self.n_sent = 0  # normal + conditional attempts that were (or may have been) sent
        self.n_normal = 0
        self.n_conditional = 0
        self.spent_upper = 0
        self.stop_reason: Optional[str] = None
        self.stop_detail: Optional[str] = None
        self.sent: List[Dict[str, Any]] = []  # send records (normal txs accepted by the sequencer)
        # Everything else that may have been included on chain and must therefore be receipt-checked and
        # counted in the real-spend accounting: a conditional tx that was (unexpectedly) accepted, and any
        # send whose outcome is ambiguous (timeout / 5xx / hash mismatch).
        self.extra_tracked: List[Dict[str, Any]] = []
        self.cond_records: List[Dict[str, Any]] = []
        self.ka_records: List[Dict[str, Any]] = []
        self.n_ka_on_chain = 0
        self._dry_run_ka_accepted = False
        self.balance_start: Optional[int] = None
        self.balance_before_cond: Optional[int] = None
        self.balance_after_cond: Optional[int] = None
        self._start_utc = clock.utc_epoch()
        self._window_start = clock.monotonic()
        self._last_send_start: Optional[float] = None
        self._fresh_counter = 0

    # ---- stop handling ----
    def _stop(self, reason: str, detail: Optional[str] = None) -> None:
        if self.stop_reason is None:
            self.stop_reason, self.stop_detail = reason, detail
            log.warning("probe stop: %s %s", reason, detail or "")
            self._write_stop_json()  # provisional scene; _finish rewrites it with final counters

    def _write_stop_json(self) -> None:
        try:
            self.writer.write_json("stop.json", {
                "reason": self.stop_reason, "detail": self.stop_detail, "nonce_local": self.nonce,
                "n_attempts": self.n_sent, "spend_upper_bound_wei": self.spent_upper,
                "mode": self.cfg.mode, "address": self.address, "finalize_error": self.finalize_errors[:5] or None,
                "signals_received": list(self.signals),
                "in_flight": self.in_flight,  # tx handed (or about to be handed) to the transport, outcome not yet persisted
            })
        except Exception:  # noqa: BLE001 -- never let scene-saving mask the stop itself
            log.error("could not write stop.json")

    def _on_signal(self, signum: int, frame: Any) -> None:
        """First SIGTERM/SIGINT: set stop (if none yet) and mark the run as signalled, which shortens
        finalize to a few seconds even if another stop reason was already set. Second signal: write
        stop.json FIRST, then exit (SystemExit 130) -- immediately if nothing is in flight, otherwise
        right after the in-flight send has been charged, sent and recorded. run() catches the exit,
        runs a short _finish (stop.json + summary.json) and re-raises."""
        try:
            name = signal.Signals(signum).name
        except ValueError:
            name = str(signum)
        self.signals.append(name)
        if self._finishing:  # shutdown already in progress (short, bounded): just record it
            return
        if self._signalled and self._in_send:
            # 2nd signal inside the send critical section: never abandon a send whose spend is not yet
            # recorded. Flag it; _complete_send exits as soon as the send record is persisted.
            self._abort_after_send = True
            self.stop_detail = self.stop_detail or "second signal, exiting right after the in-flight send"
            self._write_stop_json()
            return
        if self._signalled:  # second signal, nothing in flight: get out now, but keep the scene
            if self.stop_reason is None:
                self.stop_reason = "signal_" + name
            self.stop_detail = self.stop_detail or "second signal, immediate exit"
            self._write_stop_json()
            raise SystemExit(130)
        self._signalled = True
        self._stop("signal_" + name)
        self._write_stop_json()  # also when _stop was a no-op because a reason was already set

    def _should_stop(self) -> Optional[str]:
        if self.stop_reason:
            return self.stop_reason
        if os.path.exists(os.path.expanduser(self.cfg.kill_file)):
            return "kill_file"
        if self.n_sent >= self.cfg.max_txs:
            return "max_txs"
        if self.clock.monotonic() - self._window_start >= self.cfg.window_seconds:
            return "window"
        if self.plan and self.spent_upper + self.plan.worst_cost_per_tx > self.cfg.max_spend_wei:
            return "max_spend"
        return None

    def _pace(self) -> None:
        if self._last_send_start is not None and self.cfg.max_rate_per_sec > 0:
            wait = self._last_send_start + 1.0 / self.cfg.max_rate_per_sec - self.clock.monotonic()
            self.clock.sleep(wait)

    # ---- state ----
    def _check_send_endpoint(self) -> None:
        """Preflight for the SEND endpoint: reachability only (see classify_send_endpoint_probe).
        HTTP 200 + "method unavailable" JSON-RPC error counts as reachable; anything else => plan_error."""
        res = self.transport.post({"jsonrpc": "2.0", "id": 0, "method": "eth_chainId", "params": []})
        ok, code, detail = classify_send_endpoint_probe(res)
        if not ok:
            raise PlanError(f"send endpoint not usable: {detail}")

    def _chain_state(self) -> ChainState:
        c = self.cfg
        if c.mode == "dry-run" and not c.dry_run_read_chain:
            return ChainState(CHAIN_ID, c.assume_gas_price_wei, 0, c.assume_nonce, c.assume_nonce, c.assume_balance_wei, 0, None)
        r, a = self.reader, self.address
        try:
            chain_id = _hex_int(r.call("eth_chainId"))  # chain id is verified on the READ endpoint only
            gas_price = _hex_int(r.call("eth_gasPrice"))
            try:
                prio = _hex_int(r.call("eth_maxPriorityFeePerGas"))
            except RpcError:
                prio = 0
            latest = _hex_int(r.call("eth_getTransactionCount", [a, "latest"]))
            pending = _hex_int(r.call("eth_getTransactionCount", [a, "pending"]))
            balance = _hex_int(r.call("eth_getBalance", [a, "latest"]))
            block = _hex_int(r.call("eth_blockNumber"))
            try:
                est = _hex_int(r.call("eth_estimateGas", [{"from": a, "to": a, "value": "0x0"}]))
            except RpcError:
                est = None
        except RpcError as ex:
            raise PlanError(f"preflight read failed: {ex}") from None
        if self.transport is not None:
            self._check_send_endpoint()  # reachability only: the sequencer does not serve eth_chainId
        return ChainState(chain_id, gas_price, prio, latest, pending, balance, block, est)

    # ---- THE ONLY BROADCAST PATH ----
    def _send_raw(self, raw: bytes, options: Optional[Dict[str, Any]] = None) -> SendOutcome:
        """Single choke point for broadcasting. Refuses unless live + armed."""
        if self.cfg.mode != "live" or not self._armed:
            raise SendRefused("broadcast attempted outside armed live mode")
        if options is None:
            method, params = "eth_sendRawTransaction", ["0x" + raw.hex()]
        else:
            method, params = "eth_sendRawTransactionConditional", ["0x" + raw.hex(), options]
        self._fresh_counter += 1
        n = self.cfg.new_conn_every
        fresh = bool(n) and self._fresh_counter % n == 0
        payload = {"jsonrpc": "2.0", "id": self._fresh_counter, "method": method, "params": params}
        start_m, start_u = self.clock.monotonic(), self.clock.utc_epoch()
        res = self.transport.post(payload, fresh=fresh)
        ack_m, ack_u = self.clock.monotonic(), self.clock.utc_epoch()
        body = res.body or {}
        err = body.get("error")
        result = body.get("result")
        return SendOutcome(
            start_m, ack_m, iso_utc(start_u), iso_utc(ack_u), res.conn, res.http_status,
            result if isinstance(result, str) else None,
            {"code": err.get("code"), "message": str(err.get("message"))[:500]} if isinstance(err, dict) else None,
            res.error, getattr(res, "conn_source", "heuristic"),
        )

    def _simulate_send(self, conditional: bool, options: Optional[Dict[str, Any]] = None) -> SendOutcome:
        """dry-run stand-in for _send_raw: no signing, no network, mock clock only."""
        self._fresh_counter += 1
        n = self.cfg.new_conn_every
        fresh = bool(n) and self._fresh_counter % n == 0
        start_m, start_u = self.clock.monotonic(), self.clock.utc_epoch()
        self.clock.sleep(0.045 if fresh else 0.005)
        ack_m, ack_u = self.clock.monotonic(), self.clock.utc_epoch()
        err = None
        result = None
        if conditional:
            if getattr(self, "_dry_run_ka_accepted", False):
                result = "0x" + "aa" * 32
                err = None
            elif options and "knownAccounts" in options:
                err = {"code": -32003, "message": "Storage slot value condition not met"}
            else:
                err = {"code": -32003, "message": "TimestampMax condition not met"}
        return SendOutcome(start_m, ack_m, iso_utc(start_u), iso_utc(ack_u), "new" if fresh or self._fresh_counter == 1 else "reused",
                           200, result, err, None, "simulated")

    # ---- one transaction ----
    def _do_send(self, conditional_options: Optional[Dict[str, Any]] = None) -> Tuple[SendOutcome, Optional[str]]:
        """Charge-then-send: the worst-case cost and the attempt are booked (and in_flight persisted in
        stop.json) BEFORE the transport is called, so no exit path can under-count a send."""
        live = self.cfg.mode == "live"
        tx_hash: Optional[str] = None
        raw: Optional[bytes] = None
        self._in_send = True
        self._outcome_in = False
        if live:
            raw, tx_hash = self.signer.sign_self_transfer(self.nonce, self.fees[0], self.fees[1], self.cfg.gas_limit)
            self.feed.watcher.watch(tx_hash)
        worst = self.plan.worst_cost_per_tx
        self.n_sent += 1
        self.spent_upper += worst  # conservative: rejected/ambiguous attempts count too
        self.in_flight = {"seq": self.n_sent, "nonce": self.nonce, "tx_hash": tx_hash, "worst_wei": worst,
                          "conditional": conditional_options is not None}
        self._write_stop_json()
        if live:
            outcome = self._send_raw(raw, conditional_options)
        else:
            outcome = self._simulate_send(conditional_options is not None, conditional_options)
            if outcome.result is not None:
                tx_hash = outcome.result
        self._outcome_in = True
        self._last_send_start = outcome.start_mono
        return outcome, tx_hash

    def _complete_send(self) -> None:
        """Called once the send outcome is persisted: clear in_flight, leave the critical section, and
        honour a deferred second-signal exit."""
        if not self._outcome_in:
            return  # exception path: in_flight stays in stop.json as the truthful record
        self.in_flight = None
        self._in_send = False
        self._outcome_in = False
        self._write_stop_json()
        if self._abort_after_send:
            raise SystemExit(130)

    def _base_record(self, outcome: SendOutcome, tx_hash: Optional[str], seq: int) -> Dict[str, Any]:
        return {
            "seq": seq,
            "nonce": self.nonce,
            "tx_hash": tx_hash,
            "simulated": self.cfg.mode != "live",
            "send_start_mono": outcome.start_mono,
            "send_ack_mono": outcome.ack_mono,
            "send_start_utc": outcome.start_utc,
            "send_ack_utc": outcome.ack_utc,
            "rtt_ms": outcome.rtt_ms,
            "conn": outcome.conn,
            "conn_source": outcome.conn_source,
            "http_status": outcome.http_status,
            "rpc_result": outcome.result,
            "rpc_error": outcome.rpc_error,
            "transport_error": outcome.transport_error,
            "worst_cost_wei": self.plan.worst_cost_per_tx,
            "max_fee_per_gas": self.fees[0],
        }

    def _classify_failure(self, outcome: SendOutcome) -> Tuple[str, str]:
        if outcome.transport_error:
            return "transport_error", outcome.transport_error
        if outcome.rpc_error:
            msg = outcome.rpc_error.get("message") or ""
            if _NONCE_ERR.search(msg):
                return "nonce_conflict", msg
            if _COMPLIANCE_ERR.search(msg):
                return "compliance_reject", msg
            return "send_rejected", msg
        return "unexpected_response", f"http={outcome.http_status} result={outcome.result}"

    def _send_normal(self) -> None:
        outcome, tx_hash = self._do_send()
        seq = self.n_sent
        rec = self._base_record(outcome, tx_hash, seq)
        ok = (
            outcome.http_status == 200
            and outcome.transport_error is None
            and outcome.rpc_error is None
            and (self.cfg.mode != "live" or (outcome.result is not None and outcome.result.lower() == tx_hash))
        )
        if self.cfg.mode == "live" and outcome.result and tx_hash and outcome.result.lower() != tx_hash and not outcome.rpc_error:
            rec["note"] = "returned hash differs from locally computed hash"
            self._stop("hash_mismatch", rec["note"])
        if ok:
            rec["tracked_kind"] = "ok"
            self.writer.append("send", **rec)
            self.sent.append(rec)
            self.n_normal += 1
            self.nonce += 1
            self._complete_send()
            return
        reason, detail = self._classify_failure(outcome)
        rec["failure"] = {"reason": reason, "detail": detail}
        if tx_hash and self._maybe_included(outcome):
            rec["tracked_kind"] = "ambiguous"
            self.extra_tracked.append(rec)
        self.writer.append("send_failed", **rec)
        self._stop(reason, detail)
        self._complete_send()

    @staticmethod
    def _maybe_included(outcome: SendOutcome) -> bool:
        """True when the send outcome does not prove the tx was rejected (timeout, 5xx, odd body)."""
        return bool(outcome.transport_error or (outcome.http_status or 0) >= 500
                    or (outcome.rpc_error is None and outcome.result is not None))

    def _refresh_fees(self) -> None:
        r = self.reader
        gp = _hex_int(r.call("eth_gasPrice"))
        try:
            prio = _hex_int(r.call("eth_maxPriorityFeePerGas"))
        except RpcError:
            prio = 0
        fees = fees_for(self.cfg, gp, prio)  # raises PlanError unless 0 < max_fee <= cap
        new_worst = self.cfg.gas_limit * fees[0]
        if not (0 < fees[0] <= self.cfg.max_fee_cap_wei) or new_worst <= 0:
            raise PlanError("refreshed fees out of bounds")
        self.fees = fees
        self.plan = replace(self.plan, max_fee_per_gas=self.fees[0], max_priority_fee_per_gas=self.fees[1],
                            worst_cost_per_tx=new_worst)

    def _verify_nonce(self) -> None:
        """pending > local => an EXTERNAL tx used our nonce: stop at once. pending < local is normally just
        read-node lag: re-read for up to NONCE_LAG_RETRY_SECONDS and stop only if it stays low."""
        deadline = self.clock.monotonic() + NONCE_LAG_RETRY_SECONDS
        while True:
            pending = _hex_int(self.reader.call("eth_getTransactionCount", [self.address, "pending"]))
            if pending == self.nonce:
                return
            if pending > self.nonce:
                self._stop("nonce_mismatch", f"pending nonce {pending} > local nonce {self.nonce} (external transaction?)")
                return
            if self.clock.monotonic() >= deadline:
                self._stop("nonce_mismatch", f"pending nonce {pending} < local nonce {self.nonce} for "
                                             f">{NONCE_LAG_RETRY_SECONDS:g}s (sent tx not visible)")
                return
            self.clock.sleep(NONCE_LAG_POLL_SECONDS)

    # ---- phases ----
    def _conditional_phase(self) -> None:
        live = self.cfg.mode == "live"
        if live and self.cfg.conditional_tests:
            self.balance_before_cond = _hex_int(self.reader.call("eth_getBalance", [self.address, "latest"]))
        for _ in range(self.cfg.conditional_tests):
            self._pace()
            reason = self._should_stop()
            if reason:
                self._stop(reason)
                break
            # Unsatisfiable condition: timestampMax 120 s in the past. NOT blockNumberMax: on Arbitrum/Nitro the
            # block numbers in conditional options are L1 block numbers (receipt l1BlockNumber ~26M), not the L2
            # numbers (~77M) our reader returns, so "L2 block - 10" was in the FUTURE of L1 and the tx got included.
            options = {"timestampMax": int(self.clock.utc_epoch()) - CONDITIONAL_PAST_SECONDS}
            outcome, tx_hash = self._do_send(options)
            try:
                proceed = self._conditional_outcome(outcome, tx_hash, options, live)
            finally:
                self._complete_send()
            if not proceed:
                break
            if live:
                self._verify_nonce()
                if self.stop_reason:
                    break
        if live and self.cfg.conditional_tests:
            try:
                self.balance_after_cond = _hex_int(self.reader.call("eth_getBalance", [self.address, "latest"]))
            except RpcError as ex:
                self._stop("read_error", str(ex))

    def _conditional_outcome(self, outcome: SendOutcome, tx_hash: Optional[str], options: Dict[str, Any], live: bool) -> bool:
        """Record + classify one conditional attempt. Returns False when the phase must stop."""
        rec = self._base_record(outcome, tx_hash, self.n_sent)
        rec.update(conditional=True, options=options)
        match = None
        unexpected_rejection = False
        if outcome.transport_error or (outcome.http_status or 0) >= 500:
            failure = True
        elif outcome.rpc_error is not None:
            match = match_expected_conditional_rejection(outcome.rpc_error)
            failure = match not in ("timestamp_max", "old_state:timestamp_max")  # ONLY the whitelisted timestamp_max rejection is expected
            unexpected_rejection = failure
        else:
            failure = outcome.result is None and live  # neither result nor error: malformed
        if failure:
            reason, detail = self._classify_failure(outcome)
            if unexpected_rejection and reason == "send_rejected":
                reason = "conditional_unexpected_rejection"
            rec["failure"] = {"reason": reason, "detail": detail}
            if tx_hash and self._maybe_included(outcome):
                rec["tracked_kind"] = "ambiguous"
                self.extra_tracked.append(rec)
            self.writer.append("conditional_failed", **rec)
            self.cond_records.append(rec)
            self._stop(reason, detail)
            return False
        if outcome.rpc_error is None and outcome.result is not None and live:
            rec["outcome"] = "accepted_unexpectedly"
            rec["tracked_kind"] = "conditional_accepted"
            self.extra_tracked.append(rec)
            self.writer.append("conditional", **rec)
            self.cond_records.append(rec)
            self.nonce += 1
            self.n_conditional += 1
            self._stop("conditional_unexpectedly_accepted", "sequencer accepted an unsatisfiable condition")
            return False
        rec["outcome"] = "rejected"
        rec["rejection_match"] = match
        self.writer.append("conditional", **rec)
        self.cond_records.append(rec)
        self.n_conditional += 1
        return True

    def _wait_receipt_single(self, tx_hash: Optional[str], timeout_seconds: float = 30.0) -> Optional[Dict[str, Any]]:
        """Wait for a single transaction receipt. Bounded poll at <= 10 reads/sec."""
        if not tx_hash:
            return None
        if self.cfg.mode != "live":
            return {
                "blockNumber": hex(1001),
                "transactionIndex": "0x0",
                "gasUsed": hex(21000),
                "effectiveGasPrice": hex(self.fees[0]),
                "status": "0x1",
            }
        deadline = self.clock.monotonic() + min(timeout_seconds, HARD_MAX_RECEIPT_SECONDS)
        last_req: Optional[float] = None
        while self.clock.monotonic() < deadline:
            if last_req is not None:
                wait_t = last_req + RECEIPT_MIN_INTERVAL - self.clock.monotonic()
                if wait_t > 0:
                    self.clock.sleep(wait_t)
                if self.clock.monotonic() >= deadline:
                    break
            last_req = self.clock.monotonic()
            try:
                rc = self.reader.call("eth_getTransactionReceipt", [tx_hash])
            except RpcError:
                rc = None
            if isinstance(rc, dict) and rc:
                return rc
            self.clock.sleep(RECEIPT_ROUND_SLEEP)
        return None

    def _run_ka_wrong(self, live: bool) -> None:
        self._pace()
        slot_hex = to_hex32(self.cfg.ka_stable_slot)
        if self.reader is not None:
            raw_v = self.reader.call("eth_getStorageAt", [self.cfg.ka_stable_address, slot_hex, "latest"])
        else:
            raw_v = "0x0"
        v_int = int(raw_v or "0x0", 16)
        wrong_val_hex = format_hex32(v_int ^ 1)
        options = {
            "knownAccounts": {
                self.cfg.ka_stable_address: {
                    slot_hex: wrong_val_hex,
                }
            },
            "timestampMax": int(self.clock.utc_epoch()) + self.cfg.ka_ttl_s,
        }
        print(f"[ka_test:ka_wrong] options={json.dumps(options, sort_keys=True)}")
        head_at_send: Optional[int] = None
        if self.reader is not None:
            try:
                head_at_send = _hex_int(self.reader.call("eth_blockNumber"))
            except RpcError:
                pass
        outcome, tx_hash = self._do_send(options)
        try:
            kind = None
            if outcome.rpc_error:
                kind = match_expected_conditional_rejection(outcome.rpc_error)
            timestamps = {
                "send_start_utc": outcome.start_utc,
                "send_ack_utc": outcome.ack_utc,
            }
            rec: Dict[str, Any] = {
                "test": "ka_wrong",
                "options": options,
                "error_code": outcome.rpc_error.get("code") if outcome.rpc_error else None,
                "error_message": outcome.rpc_error.get("message") if outcome.rpc_error else None,
                "classification": kind,
                "timestamps": timestamps,
                "tx_hash": tx_hash,
                "receipt": None,
                "head_at_send": head_at_send,
            }
            if outcome.transport_error or (outcome.http_status or 0) >= 500:
                fail_reason, fail_detail = self._classify_failure(outcome)
                rec["outcome"] = "transport_error"
                self.writer.append("ka_test", **rec)
                self.ka_records.append(rec)
                self._stop(fail_reason, fail_detail)
                return
            if outcome.rpc_error is None and outcome.result is not None:
                rec["outcome"] = "accepted_unexpectedly"
                rec["classification"] = "accepted_unexpectedly"
                self.nonce += 1
                self.n_ka_on_chain += 1
                base = self._base_record(outcome, tx_hash, self.n_sent)
                base.update(conditional=True, options=options, tracked_kind="conditional_accepted")
                self.extra_tracked.append(base)
                self.writer.append("ka_test", **rec)
                self.ka_records.append(rec)
                self._stop("ka_wrong_unexpectedly_accepted", "sequencer accepted wrong storage condition")
                return
            if kind in ("slot_value", "old_state:slot_value"):
                rec["outcome"] = "rejected"
                self.writer.append("ka_test", **rec)
                self.ka_records.append(rec)
                return
            rec["outcome"] = "unexpected_rejection"
            self.writer.append("ka_test", **rec)
            self.ka_records.append(rec)
            reason, detail = self._classify_failure(outcome)
            self._stop("conditional_unexpected_rejection", detail or f"unexpected rejection kind {kind}")
        finally:
            self._complete_send()

    def _run_ka_right(self, live: bool) -> bool:
        self._pace()
        slot_hex = to_hex32(self.cfg.ka_stable_slot)
        if self.reader is not None:
            raw_v = self.reader.call("eth_getStorageAt", [self.cfg.ka_stable_address, slot_hex, "latest"])
        else:
            raw_v = "0x0"
        v_int = int(raw_v or "0x0", 16)
        right_val_hex = format_hex32(v_int)
        options = {
            "knownAccounts": {
                self.cfg.ka_stable_address: {
                    slot_hex: right_val_hex,
                }
            },
            "timestampMax": int(self.clock.utc_epoch()) + self.cfg.ka_ttl_s,
        }
        print(f"[ka_test:ka_right] options={json.dumps(options, sort_keys=True)}")
        head_at_send: Optional[int] = None
        if self.reader is not None:
            try:
                head_at_send = _hex_int(self.reader.call("eth_blockNumber"))
            except RpcError:
                pass

        if not live:
            self._dry_run_ka_accepted = True
        try:
            outcome, tx_hash = self._do_send(options)
        finally:
            self._dry_run_ka_accepted = False

        try:
            kind = None
            if outcome.rpc_error:
                kind = match_expected_conditional_rejection(outcome.rpc_error)
            timestamps = {
                "send_start_utc": outcome.start_utc,
                "send_ack_utc": outcome.ack_utc,
            }
            rec: Dict[str, Any] = {
                "test": "ka_right",
                "options": options,
                "error_code": outcome.rpc_error.get("code") if outcome.rpc_error else None,
                "error_message": outcome.rpc_error.get("message") if outcome.rpc_error else None,
                "classification": kind,
                "timestamps": timestamps,
                "tx_hash": tx_hash,
                "receipt": None,
                "head_at_send": head_at_send,
            }
            if outcome.transport_error or (outcome.http_status or 0) >= 500:
                fail_reason, fail_detail = self._classify_failure(outcome)
                rec["outcome"] = "transport_error"
                self.writer.append("ka_test", **rec)
                self.ka_records.append(rec)
                self._stop(fail_reason, fail_detail)
                return True
            if outcome.rpc_error is not None:
                if kind is None:
                    rec["outcome"] = "unexpected_rejection"
                    self.writer.append("ka_test", **rec)
                    self.ka_records.append(rec)
                    reason, detail = self._classify_failure(outcome)
                    self._stop("conditional_unexpected_rejection", detail)
                    return True
                rec["outcome"] = "rejected"
                self.writer.append("ka_test", **rec)
                self.ka_records.append(rec)
                return True

            rec["outcome"] = "accepted"
            rec["classification"] = "accepted"
            self.nonce += 1
            self.n_ka_on_chain += 1
            base = self._base_record(outcome, tx_hash, self.n_sent)
            base.update(conditional=True, options=options, tracked_kind="conditional_accepted")
            self.extra_tracked.append(base)

            rc = self._wait_receipt_single(tx_hash, self.cfg.receipt_timeout_seconds)
            if rc:
                st_code = _hex_int(rc.get("status")) if rc.get("status") is not None else None
                gas_used = _hex_int(rc.get("gasUsed")) if rc.get("gasUsed") is not None else None
                bn = _hex_int(rc.get("blockNumber")) if rc.get("blockNumber") is not None else None
                rec["receipt"] = {
                    "status": st_code,
                    "gas_used": gas_used,
                    "block_number": bn,
                }
            self.writer.append("ka_test", **rec)
            self.ka_records.append(rec)
            return False
        finally:
            self._complete_send()

    def _run_ka_fresh(self, live: bool, ka_max_on_chain: int) -> None:
        for try_idx in range(self.cfg.ka_fresh_tries):
            if self.stop_reason:
                break
            reason = self._should_stop()
            if reason:
                self._stop(reason)
                break
            if self.n_ka_on_chain >= ka_max_on_chain:
                break

            self._pace()
            if self.reader is not None:
                try:
                    H = _hex_int(self.reader.call("eth_blockNumber"))
                except RpcError as ex:
                    self._stop("read_error", str(ex))
                    break
            else:
                H = 10000

            logs: List[Dict[str, Any]] = []
            if self.reader is not None:
                try:
                    logs = self.reader.call("eth_getLogs", [{"fromBlock": hex(H), "toBlock": hex(H), "topics": [V3_SWAP_TOPIC]}]) or []
                except RpcError:
                    logs = []
                if not logs:
                    start_b = max(0, H - 3)
                    if start_b <= H - 1:
                        try:
                            logs = self.reader.call("eth_getLogs", [{"fromBlock": hex(start_b), "toBlock": hex(H - 1), "topics": [V3_SWAP_TOPIC]}]) or []
                        except RpcError:
                            logs = []
            if not logs and not live:
                logs = [{"address": "0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640", "blockNumber": hex(H - 1)}]

            if not logs:
                rec = {
                    "test": "ka_fresh",
                    "try": try_idx + 1,
                    "options": {},
                    "outcome": "no_swap_logs",
                    "queried_head": H,
                    "timestamps": {"utc": iso_utc(self.clock.utc_epoch())},
                }
                self.writer.append("ka_test", **rec)
                self.ka_records.append(rec)
                self.clock.sleep(0.5)
                continue

            P = logs[0]["address"]
            B = _hex_int(logs[0]["blockNumber"])

            read_s_utc = iso_utc(self.clock.utc_epoch())
            read_s_mono = self.clock.monotonic()
            slot0_hex = "0x" + "0" * 64
            if self.reader is not None:
                try:
                    s_raw = self.reader.call("eth_getStorageAt", [P, slot0_hex, "latest"])
                except RpcError as ex:
                    self._stop("read_error", str(ex))
                    break
            else:
                s_raw = "0x0"
            s_val = to_hex32(s_raw or "0x0")

            options = {
                "knownAccounts": {
                    P: {
                        slot0_hex: s_val,
                    }
                },
                "timestampMax": int(self.clock.utc_epoch()) + self.cfg.ka_ttl_s,
            }
            print(f"[ka_test:ka_fresh try={try_idx + 1}] options={json.dumps(options, sort_keys=True)}")
            head_at_send = H
            if self.reader is not None:
                try:
                    head_at_send = _hex_int(self.reader.call("eth_blockNumber"))
                except RpcError:
                    pass

            outcome, tx_hash = self._do_send(options)
            try:
                kind = None
                if outcome.rpc_error:
                    kind = match_expected_conditional_rejection(outcome.rpc_error)
                timestamps = {
                    "read_s_utc": read_s_utc,
                    "read_s_mono": read_s_mono,
                    "send_start_utc": outcome.start_utc,
                    "send_ack_utc": outcome.ack_utc,
                }
                rec = {
                    "test": "ka_fresh",
                    "try": try_idx + 1,
                    "options": options,
                    "error_code": outcome.rpc_error.get("code") if outcome.rpc_error else None,
                    "error_message": outcome.rpc_error.get("message") if outcome.rpc_error else None,
                    "classification": kind,
                    "timestamps": timestamps,
                    "tx_hash": tx_hash,
                    "receipt": None,
                    "head_at_send": head_at_send,
                    "queried_head": H,
                    "swap_block": B,
                    "pool_address": P,
                }

                if outcome.transport_error or (outcome.http_status or 0) >= 500:
                    fail_reason, fail_detail = self._classify_failure(outcome)
                    rec["outcome"] = "transport_error"
                    self.writer.append("ka_test", **rec)
                    self.ka_records.append(rec)
                    self._stop(fail_reason, fail_detail)
                    break

                if outcome.rpc_error is not None:
                    if kind is None:
                        rec["outcome"] = "unexpected_rejection"
                        self.writer.append("ka_test", **rec)
                        self.ka_records.append(rec)
                        reason, detail = self._classify_failure(outcome)
                        self._stop("conditional_unexpected_rejection", detail)
                        break
                    if kind.startswith("old_state:"):
                        rec["outcome"] = "stopped_old_state"
                        self.writer.append("ka_test", **rec)
                        self.ka_records.append(rec)
                        break
                    if kind == "slot_value":
                        rec["outcome"] = "race_condition"
                        self.writer.append("ka_test", **rec)
                        self.ka_records.append(rec)
                        continue
                    rec["outcome"] = "unexpected_rejection"
                    self.writer.append("ka_test", **rec)
                    self.ka_records.append(rec)
                    self._stop("conditional_unexpected_rejection", f"expected slot_value/old_state, got {kind}")
                    break

                rec["outcome"] = "accepted"
                rec["classification"] = "accepted"
                self.nonce += 1
                self.n_ka_on_chain += 1
                base = self._base_record(outcome, tx_hash, self.n_sent)
                base.update(conditional=True, options=options, tracked_kind="conditional_accepted")
                self.extra_tracked.append(base)

                rc = self._wait_receipt_single(tx_hash, self.cfg.receipt_timeout_seconds)
                if rc:
                    st_code = _hex_int(rc.get("status")) if rc.get("status") is not None else None
                    gas_used = _hex_int(rc.get("gasUsed")) if rc.get("gasUsed") is not None else None
                    bn = _hex_int(rc.get("blockNumber")) if rc.get("blockNumber") is not None else None
                    rec["receipt"] = {
                        "status": st_code,
                        "gas_used": gas_used,
                        "block_number": bn,
                    }
                self.writer.append("ka_test", **rec)
                self.ka_records.append(rec)
                break
            finally:
                self._complete_send()

    def _ka_phase(self) -> None:
        if not self.cfg.ka_tests:
            return
        live = self.cfg.mode == "live"
        if live and self.reader is not None:
            if self.balance_before_cond is None:
                try:
                    self.balance_before_cond = _hex_int(self.reader.call("eth_getBalance", [self.address, "latest"]))
                except RpcError:
                    pass
        ka_max_on_chain = 1 + self.cfg.ka_fresh_tries
        stop_subsequent = False
        for test_name in self.cfg.ka_tests:
            if self.stop_reason or stop_subsequent:
                break
            reason = self._should_stop()
            if reason:
                self._stop(reason)
                break
            if self.n_ka_on_chain >= ka_max_on_chain:
                break
            if test_name == "ka_wrong":
                self._run_ka_wrong(live)
            elif test_name == "ka_right":
                stop_subsequent = self._run_ka_right(live)
            elif test_name == "ka_fresh":
                self._run_ka_fresh(live, ka_max_on_chain)
        if live and self.reader is not None:
            try:
                self.balance_after_cond = _hex_int(self.reader.call("eth_getBalance", [self.address, "latest"]))
            except RpcError:
                pass

    def _external_stop(self) -> Optional[str]:
        """Stop conditions that apply before the measurement window opens."""
        if self.stop_reason:
            return self.stop_reason
        if os.path.exists(os.path.expanduser(self.cfg.kill_file)):
            return "kill_file"
        return None

    def _timed_chain_id(self, fresh: bool) -> Tuple[float, str, Optional[int]]:
        """One eth_chainId against the SEND endpoint, timed. Never spends anything. The sequencer answers
        "method unavailable" over HTTP 200: that is a VALID RTT sample (error_code recorded). Transport
        errors, non-200 statuses and any other JSON-RPC error are failures (RpcError => stop)."""
        code: Optional[int] = None
        t0 = self.timer()
        if self.transport is not None:
            res = self.transport.post({"jsonrpc": "2.0", "id": 0, "method": "eth_chainId", "params": []}, fresh=fresh)
            t1 = self.timer()
            ok, code, detail = classify_send_endpoint_probe(res)
            if not ok:
                raise RpcError(f"send endpoint probe failed: {detail}", kind="transport")
        else:
            self.clock.sleep(0.045 if fresh else 0.005)  # simulated
            t1 = self.timer()
        return (t1 - t0) * 1000.0, iso_utc(self.clock.utc_epoch()), code

    def _handshake_phase(self) -> None:
        """N fresh-connection eth_chainId calls to the send endpoint BEFORE the window: handshake
        (TCP+TLS+RPC) statistics, recorded separately, no transaction, no spend."""
        for i in range(self.cfg.handshake_probes):
            if self._external_stop():
                self._stop(self._external_stop())
                return
            rtt, utc, code = self._timed_chain_id(fresh=True)
            rec = {"i": i + 1, "rtt_ms": rtt, "utc": utc, "fresh": True, "error_code": code,
                   "simulated": self.transport is None}
            self.handshakes.append(rec)
            self.writer.append("handshake", **rec)
            self.clock.sleep(0.1)  # polite spacing (<= 10/s)

    def _warmup(self) -> None:
        """One more eth_chainId on the long-lived SEND session right before the first send."""
        if self._external_stop():
            self._stop(self._external_stop())
            return
        rtt, utc, code = self._timed_chain_id(fresh=False)
        self.warmup_rtt_ms = rtt
        self.warmup_error_code = code
        self.writer.append("warmup", rtt_ms=rtt, utc=utc, error_code=code, simulated=self.transport is None)

    def _main_phase(self) -> None:
        live = self.cfg.mode == "live"
        while not self.stop_reason:
            self._pace()
            reason = self._should_stop()
            if reason:
                self._stop(reason)
                break
            if live and self.n_normal and self.cfg.fee_refresh_every and self.n_normal % self.cfg.fee_refresh_every == 0:
                self._refresh_fees()
            self._send_normal()
            if live and not self.stop_reason and self.cfg.nonce_check_every and self.n_normal % self.cfg.nonce_check_every == 0:
                self._verify_nonce()

    # ---- finalize ----
    def _finalize_live(self) -> Dict[str, Any]:
        """Read-only: settle for feed, fetch receipts (<= 10 reads/s, bounded total time),
        final balance and pending check."""
        extra: Dict[str, Any] = {}
        if not self._signalled:
            self.clock.sleep(self.cfg.settle_seconds)
        timeout = min(max(self.cfg.receipt_timeout_seconds, 0.0), HARD_MAX_RECEIPT_SECONDS)
        if self._signalled:
            timeout = min(timeout, SIGNAL_FINALIZE_SECONDS)
        receipts: Dict[str, Dict[str, Any]] = {}
        todo = [r["tx_hash"] for r in self.sent + self.extra_tracked if r.get("tx_hash")]
        deadline = self.clock.monotonic() + timeout
        last_req: Optional[float] = None
        shrunk = self._signalled
        while todo and self.clock.monotonic() < deadline:
            still: List[str] = []
            for i, h in enumerate(todo):
                if self._signalled and not shrunk:  # signal arrived during finalize: cut the deadline short
                    deadline = min(deadline, self.clock.monotonic() + SIGNAL_FINALIZE_SECONDS)
                    shrunk = True
                if self.clock.monotonic() >= deadline:
                    still.extend(todo[i:])
                    break
                if last_req is not None:
                    self.clock.sleep(last_req + RECEIPT_MIN_INTERVAL - self.clock.monotonic())
                    if self.clock.monotonic() >= deadline:  # pacing itself may cross the deadline
                        still.extend(todo[i:])
                        break
                last_req = self.clock.monotonic()
                try:
                    rc = self.reader.call("eth_getTransactionReceipt", [h])
                except RpcError:
                    rc = None
                if isinstance(rc, dict) and rc:
                    receipts[h] = rc
                else:
                    if rc:  # non-empty, non-dict: malformed
                        self.finalize_errors.append("malformed_receipt")
                        self.unparsed_receipts.add(h)
                    still.append(h)
            todo = still
            if todo:
                self.clock.sleep(min(RECEIPT_ROUND_SLEEP, max(0.0, deadline - self.clock.monotonic())))
        extra["receipts"] = receipts
        try:
            extra["balance_end"] = _hex_int(self.reader.call("eth_getBalance", [self.address, "latest"]))
            latest = _hex_int(self.reader.call("eth_getTransactionCount", [self.address, "latest"]))
            pending = _hex_int(self.reader.call("eth_getTransactionCount", [self.address, "pending"]))
            extra.update(nonce_latest_end=latest, nonce_pending_end=pending, pending_txs_at_end=pending != latest or bool(todo))
        except RpcError as ex:
            extra["finalize_read_error"] = str(ex)
        return extra

    def _final_records(self, extra: Dict[str, Any]) -> List[Dict[str, Any]]:
        out = []
        receipts = extra.get("receipts", {})
        for rec in self.sent + self.extra_tracked:
            f = dict(rec)
            h = rec["tx_hash"]
            try:
                seen = self.feed.watcher.get(h) if (self.feed is not None and h) else None
                if seen:
                    f["feed_first_seen_mono"] = seen[0]
                    f["feed_sequence_number"] = seen[1]
                    f["send_to_feed_ms"] = (seen[0] - rec["send_start_mono"]) * 1000.0
                    f["ack_to_feed_ms"] = (seen[0] - rec["send_ack_mono"]) * 1000.0
                rc = receipts.get(h) if h else None
                if rc:
                    rcf: Dict[str, Any] = {}
                    rcf["block_number"] = _hex_int(rc.get("blockNumber"))
                    rcf["transaction_index"] = _hex_int(rc.get("transactionIndex"))
                    rcf["gas_used"] = _hex_int(rc.get("gasUsed"))
                    rcf["effective_gas_price"] = _hex_int(rc.get("effectiveGasPrice"))
                    rcf["actual_cost_wei"] = rcf["gas_used"] * rcf["effective_gas_price"]
                    rcf["receipt_status"] = rc.get("status")
                    rcf["l1_fields"] = {k: rc[k] for k in ("gasUsedForL1", "l1BlockNumber", "l1GasUsed", "l1Fee", "l1FeeScalar") if k in rc}
                    f.update(rcf)  # only after the whole receipt parsed cleanly
            except Exception as ex:  # noqa: BLE001 -- malformed receipt/feed entry must not lose the scene
                f["receipt_error"] = type(ex).__name__
                self.unparsed_receipts.add(h)
                self.finalize_errors.append(type(ex).__name__)
            out.append(f)
        return out

    def summarize(self, finals: List[Dict[str, Any]], extra: Dict[str, Any]) -> Dict[str, Any]:
        live = self.cfg.mode == "live"
        by_conn = {"reused": [], "new": []}
        first = next((r for r in list(finals) + list(self.cond_records) if r.get("seq") == 1), None)
        ok_finals = [f for f in finals if f.get("tracked_kind", "ok") == "ok"]  # latency stats: clean normal sends only
        for f in ok_finals:
            if f.get("seq") == 1:  # the very first send is reported on its own, never in reused/new stats
                continue
            by_conn.setdefault(f["conn"], []).append(f["rtt_ms"])
        actual = [f["actual_cost_wei"] for f in finals if "actual_cost_wei" in f]
        positions = [f["transaction_index"] for f in finals if "transaction_index" in f]
        unparsed = len(self.unparsed_receipts)
        tracked_total = len([r for r in self.sent + self.extra_tracked if r.get("tx_hash")]) if live else 0
        missing = max(0, tracked_total - len(actual) - unparsed)
        # Real-spend accounting. Every tx that MAY be on chain (accepted normal sends, an unexpectedly accepted
        # conditional tx, ambiguous sends) must have a parsed receipt, otherwise the receipt sum is only a floor.
        # The balance difference (start - end) is the independent cross-check.
        bal_end = extra.get("balance_end")
        bal_diff = (self.balance_start - bal_end) if (live and self.balance_start is not None and bal_end is not None) else None
        receipts_sum = sum(actual)
        incomplete = live and (unparsed > 0 or missing > 0)
        if not live:
            spend_kind = None
        elif incomplete:
            spend_kind = "lower_bound"
        elif bal_diff is not None and bal_diff != receipts_sum:
            spend_kind = "mismatch"
        else:
            spend_kind = "exact"
        lower_bound = spend_kind in ("lower_bound", "mismatch")
        if spend_kind == "lower_bound":
            spend_note = (f"下界 (lower bound): {unparsed} receipt(s) unparsed, {missing} not found; true spend may be higher"
                          + (f"; balance difference start-end = {bal_diff} wei" if bal_diff is not None else ""))
        elif spend_kind == "mismatch":
            spend_note = (f"mismatch: receipts sum {receipts_sum} wei != balance difference {bal_diff} wei "
                          "(external transfer, or a tx outside the receipt set?)")
        else:
            spend_note = None
        delta = None
        if self.balance_before_cond is not None and self.balance_after_cond is not None:
            delta = self.balance_after_cond - self.balance_before_cond
        return {
            "mode": self.cfg.mode,
            "simulated": not live,
            "stop_reason": self.stop_reason,
            "stop_detail": self.stop_detail,
            "started_utc": iso_utc(self._start_utc),
            "ended_utc": iso_utc(self.clock.utc_epoch()),
            "address": self.address,
            "n_sent_normal": self.n_normal,
            "n_conditional": self.n_conditional,
            "n_attempts": self.n_sent,
            "handshake": {"n": len(self.handshakes), "fresh_connections": True,
                          "rtt_ms": stats([h["rtt_ms"] for h in self.handshakes]),
                          "error_codes": sorted({h["error_code"] for h in self.handshakes if h.get("error_code") is not None})},
            "warmup_rtt_ms": self.warmup_rtt_ms,
            "warmup_error_code": self.warmup_error_code,
            "first_send": ({"seq": 1, "rtt_ms": first["rtt_ms"], "conn": first["conn"], "conn_source": first.get("conn_source"),
                            "kind": "conditional" if first.get("conditional") else "normal"} if first else None),
            "conn_detection": sorted({r.get("conn_source", "heuristic") for r in list(finals) + list(self.cond_records)}),
            "latency_ms": {
                "rtt_all": stats([f["rtt_ms"] for f in ok_finals]),
                "rtt_reused_conn": stats(by_conn["reused"]),
                "rtt_new_conn": stats(by_conn["new"]),
                "send_to_feed": stats([f["send_to_feed_ms"] for f in finals if "send_to_feed_ms" in f]),
                "ack_to_feed": stats([f["ack_to_feed_ms"] for f in finals if "ack_to_feed_ms" in f]),
            },
            "feed_matched": sum(1 for f in finals if "send_to_feed_ms" in f),
            "receipts_found": len(actual),
            "distinct_blocks": len({f["block_number"] for f in finals if "block_number" in f}),
            "tx_index_stats": stats(positions),
            "spend_upper_bound_wei": self.spent_upper,
            "spend_upper_bound_eth": str(Decimal(self.spent_upper) / WEI_PER_ETH),
            "spend_actual_wei": receipts_sum if live else None,
            "spend_actual_eth": str(Decimal(receipts_sum) / WEI_PER_ETH) if live else None,
            "spend_balance_diff_wei": bal_diff,
            "spend_balance_diff_eth": str(Decimal(bal_diff) / WEI_PER_ETH) if bal_diff is not None else None,
            "spend_tracked_txs": tracked_total,
            "receipts_unparsed_count": unparsed,
            "receipts_missing_count": missing,
            "spend_actual_kind": spend_kind,
            "spend_actual_note": spend_note,
            "balance_start_wei": self.balance_start,
            "balance_end_wei": extra.get("balance_end"),
            "conditional_balance_delta_wei": delta,
            "conditional_outcomes": [
                {"outcome": c.get("outcome"), "rpc_error": c.get("rpc_error"), "http_status": c.get("http_status"),
                 "rtt_ms": c.get("rtt_ms")} for c in self.cond_records
            ],
            "ka_results": [
                {
                    k: v
                    for k, v in {
                        "test": r.get("test"),
                        "outcome": r.get("outcome"),
                        "classification": r.get("classification"),
                        "error_code": r.get("error_code"),
                        "receipt_status": r["receipt"].get("status") if r.get("receipt") else None,
                        "gas_used": r["receipt"].get("gas_used") if r.get("receipt") else None,
                        "block_number": r["receipt"].get("block_number") if r.get("receipt") else None,
                        "tx_hash": r.get("tx_hash"),
                        "try": r.get("try"),
                    }.items()
                    if v is not None
                }
                for r in self.ka_records
            ],
            "pending_txs_at_end": extra.get("pending_txs_at_end"),
            "nonce_local": self.nonce,
            "nonce_latest_end": extra.get("nonce_latest_end"),
            "nonce_pending_end": extra.get("nonce_pending_end"),
            "finalize_read_error": extra.get("finalize_read_error"),
            "finalize_error": self.finalize_errors[:5] or None,
        }

    def run(self) -> Dict[str, Any]:
        """Runs the probe. A BaseException (second-signal SystemExit, KeyboardInterrupt, ...) never
        skips the scene: stop.json + summary.json are written via a SHORT _finish, then it is re-raised."""
        try:
            return self._run_body()
        except BaseException as ex:  # noqa: BLE001 -- re-raised below
            if not self._finished:
                self._finishing = True
                self._signalled = True
                self._in_send = False
                if self.stop_reason is None:
                    self._stop("aborted_" + type(ex).__name__)
                try:
                    finals = self._final_records({})
                except Exception:  # noqa: BLE001
                    finals = []
                try:
                    self._finish({}, finals)
                except Exception:  # noqa: BLE001
                    log.error("finish after abort failed")
            raise

    def _run_body(self) -> Dict[str, Any]:
        live = self.cfg.mode == "live"
        try:
            st = self._chain_state()
            self.plan = build_plan(self.cfg, self.address, st)
        except PlanError as ex:
            self._stop("plan_error", str(ex))
            return self._finish({}, [])
        self.balance_start = st.balance
        self.fees = (self.plan.max_fee_per_gas, self.plan.max_priority_fee_per_gas)
        self.nonce = self.plan.nonce_start
        self.writer.append("plan", **{k: v for k, v in self.plan.__dict__.items()}, mode=self.cfg.mode, simulated=not live)
        if live:
            self.feed.start()
        extra: Dict[str, Any] = {}
        fatal: Optional[BaseException] = None
        try:
            try:
                self._handshake_phase()  # before the window; free (read-only)
                if not self.stop_reason:
                    self._warmup()
                self._window_start = self.clock.monotonic()  # window opens only now
                if not self.stop_reason:
                    self._conditional_phase()
                if not self.stop_reason:
                    self._ka_phase()
                if not self.stop_reason and not self.cfg.skip_latency_window:
                    self._main_phase()
                if not self.stop_reason and self.cfg.skip_latency_window:
                    self._stop("ka_tests_done")
            except RpcError as ex:
                self._stop("read_error", str(ex))
            except PlanError as ex:
                self._stop("plan_error", str(ex))
            except Exception as ex:  # noqa: BLE001 -- stop + save scene; record the class only (never the message)
                self._stop("unexpected_exception", type(ex).__name__)
            except BaseException as ex:  # noqa: BLE001 -- e.g. SystemExit from a 2nd signal: finish briefly, then re-raise
                fatal = ex
                self._finishing = True
                self._signalled = True
                if self.stop_reason is None:
                    self._stop("aborted_" + type(ex).__name__)
            self._in_send = False
            if self._abort_after_send and fatal is None:
                fatal = SystemExit(130)
                self._finishing = True
                self._signalled = True
            if live:
                try:
                    extra = self._finalize_live()
                except Exception as ex:  # noqa: BLE001 -- best-effort read-only finalize
                    extra = {"finalize_read_error": type(ex).__name__}
                    self.finalize_errors.append(type(ex).__name__)
        finally:
            if live:
                try:
                    self.feed.stop()
                except Exception as ex:  # noqa: BLE001
                    self.finalize_errors.append(type(ex).__name__)
        try:
            finals = self._final_records(extra)
        except Exception as ex:  # noqa: BLE001 -- the scene (stop.json/summary) must still be written
            self.finalize_errors.append(type(ex).__name__)
            finals = []
        summary = self._finish(extra, finals)
        if fatal is not None:
            raise fatal
        return summary

    def _finish(self, extra: Dict[str, Any], finals: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Always writes stop.json and summary.json, each step best-effort and independent."""
        self._finishing = True
        self._write_stop_json()
        try:
            summary = self.summarize(finals, extra)
        except Exception as ex:  # noqa: BLE001
            self.finalize_errors.append(type(ex).__name__)
            summary = {
                "mode": self.cfg.mode, "simulated": self.cfg.mode != "live", "stop_reason": self.stop_reason,
                "stop_detail": self.stop_detail, "address": self.address, "n_attempts": self.n_sent,
                "n_sent_normal": self.n_normal, "spend_upper_bound_wei": self.spent_upper,
                "ka_results": [],
                "finalize_error": self.finalize_errors[:5] or None,
            }
        for step in (
            lambda: self.writer.write_json("summary.json", summary),
            lambda: [self.writer.append("final", **f) for f in finals],
            lambda: self.writer.append("stop", reason=self.stop_reason, detail=self.stop_detail, nonce=self.nonce,
                                       n_attempts=self.n_sent, spend_upper_bound_wei=self.spent_upper),
        ):
            try:
                step()
            except Exception as ex:  # noqa: BLE001
                log.error("output write failed: %s", type(ex).__name__)
        self._finished = True
        return summary


# ---------------------------------------------------------------------------
# Arming + CLI
# ---------------------------------------------------------------------------
def check_live_armed(args: argparse.Namespace, env: Dict[str, str]) -> List[str]:
    """Return refusal reasons for --mode live (empty == armed). Never reads the key."""
    problems: List[str] = []
    if not getattr(args, "i_understand_this_sends_real_transactions", False):
        problems.append("missing --i-understand-this-sends-real-transactions")
    if env.get("RH_PROBE_ARMED") != "1":
        problems.append("environment variable RH_PROBE_ARMED=1 is not set")
    if not args.key_file:
        problems.append("--key-file is required")
    else:
        problems.extend(check_key_file_perms(os.path.expanduser(args.key_file)))
    u = urlparse(args.sequencer_url)
    if u.scheme != "https" or u.hostname not in LIVE_ALLOWED_SEQUENCER_HOSTS:
        problems.append("sequencer host is not on the live allow-list (https only)")
    # Read endpoint: ONLY via env RH_PROBE_READ_RPC (it may carry an API key; never argv).
    read_url = env.get("RH_PROBE_READ_RPC") or READ_RPC_URL
    r = urlparse(read_url)
    allowed_extra = (getattr(args, "allow_read_rpc_host", None) or "").strip().lower()
    host = (r.hostname or "").lower()
    if r.scheme != "https" or not host:
        problems.append("read RPC must be https")
    elif host not in LIVE_ALLOWED_READ_HOSTS and host != allowed_extra:
        problems.append("read RPC host is not on the live allow-list (pass --allow-read-rpc-host HOST to allow it explicitly)")
    return problems


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="latency_probe run", description="RH latency probe (self-transfer, 0 ETH)")
    p.add_argument("--mode", choices=("dry-run", "live"), default="dry-run")
    p.add_argument("--i-understand-this-sends-real-transactions", action="store_true",
                   dest="i_understand_this_sends_real_transactions")
    p.add_argument("--key-file")
    p.add_argument("--keystore-password-file")
    p.add_argument("--print-address", action="store_true")
    p.add_argument("--sequencer-url", default=SEQUENCER_URL)
    # NOTE: there is deliberately NO --read-rpc-url flag: the read endpoint may carry an API key and
    # must come from env RH_PROBE_READ_RPC (default: the sequencer URL), never from argv.
    p.add_argument("--allow-read-rpc-host", default=None, metavar="HOST",
                   help="live only: explicitly allow this (https) read-RPC host from RH_PROBE_READ_RPC")
    p.add_argument("--feed-url", default=seq_feed.FEED_URL)
    p.add_argument("--max-txs", type=int, default=300)
    p.add_argument("--max-rate-per-sec", type=float, default=1.0)
    p.add_argument("--max-spend-eth", default="0.003")
    p.add_argument("--window-seconds", type=float, default=1200.0)
    p.add_argument("--kill-file", default=DEFAULT_KILL_FILE)
    p.add_argument("--conditional-tests", type=int, default=0)
    p.add_argument("--max-fee-gwei", default="0.2")
    p.add_argument("--fee-headroom", type=float, default=1.5)
    p.add_argument("--gas-limit", type=int, default=21000)
    p.add_argument("--handshake-probes", type=int, default=10,
                   help="read-only eth_chainId over N fresh connections BEFORE the window (handshake stats, no spend)")
    p.add_argument("--new-conn-every", type=int, default=10, help="every Nth send uses a fresh connection (0=never)")
    p.add_argument("--settle-seconds", type=float, default=10.0)
    p.add_argument("--receipt-timeout-seconds", type=float, default=30.0)
    p.add_argument("--http-timeout", type=float, default=5.0)
    p.add_argument("--out-dir", default=None)
    p.add_argument("--dry-run-read-chain", action="store_true", help="dry-run only: do READ-ONLY RPC calls for fees/nonce")
    p.add_argument("--assume-gas-price-gwei", default="0.02")
    p.add_argument("--assume-nonce", type=int, default=0)
    p.add_argument("--assume-balance-eth", default="0.005")
    p.add_argument("--ka-tests", default="", help="comma-separated knownAccounts tests: ka_wrong,ka_right,ka_fresh")
    p.add_argument("--ka-stable-address", default=DEFAULT_KA_STABLE_ADDRESS)
    p.add_argument("--ka-stable-slot", default="0")
    p.add_argument("--ka-fresh-tries", type=int, default=3)
    p.add_argument("--ka-ttl-s", type=int, default=10)
    p.add_argument("--skip-latency-window", action="store_true")
    return p


def config_from_args(args: argparse.Namespace, env: Dict[str, str]) -> Tuple[Optional[ProbeConfig], List[str]]:
    errs: List[str] = []
    try:
        spend = Decimal(args.max_spend_eth)
        fee = Decimal(args.max_fee_gwei)
        assume_gp = Decimal(args.assume_gas_price_gwei)
        assume_bal = Decimal(args.assume_balance_eth)
    except Exception:  # noqa: BLE001
        return None, ["numeric argument is not a valid decimal"]
    if not all(d.is_finite() for d in (spend, fee, assume_gp, assume_bal)):  # Decimal NaN/Infinity
        return None, ["numeric argument must be finite (nan/inf rejected)"]
    floats = {"--max-rate-per-sec": args.max_rate_per_sec, "--window-seconds": args.window_seconds,
              "--fee-headroom": args.fee_headroom, "--settle-seconds": args.settle_seconds,
              "--receipt-timeout-seconds": args.receipt_timeout_seconds, "--http-timeout": args.http_timeout}
    bad = [k for k, v in floats.items() if not math.isfinite(v)]
    if bad:
        return None, [f"{', '.join(bad)} must be finite (nan/inf rejected)"]
    if not (1 <= args.max_txs <= HARD_MAX_TXS):
        errs.append(f"--max-txs must be 1..{HARD_MAX_TXS}")
    if not (0 < args.max_rate_per_sec <= HARD_MAX_RATE_PER_SEC):
        errs.append(f"--max-rate-per-sec must be >0 and <= {HARD_MAX_RATE_PER_SEC}")
    if not (0 < spend <= HARD_MAX_SPEND_ETH):
        errs.append(f"--max-spend-eth must be >0 and <= {HARD_MAX_SPEND_ETH}")
    if not (0 < fee <= HARD_MAX_FEE_GWEI):
        errs.append(f"--max-fee-gwei must be >0 and <= {HARD_MAX_FEE_GWEI}")
    if args.window_seconds <= 0:
        errs.append("--window-seconds must be > 0")
    if args.conditional_tests < 0 or args.conditional_tests > args.max_txs:
        errs.append("--conditional-tests must be 0..max-txs")
    if not (21000 <= args.gas_limit <= HARD_MAX_GAS):
        errs.append(f"--gas-limit must be 21000..{HARD_MAX_GAS}")
    if not (1.0 <= args.fee_headroom <= 10.0):
        errs.append("--fee-headroom must be 1.0..10.0")
    if args.settle_seconds < 0 or args.settle_seconds > 300:
        errs.append("--settle-seconds must be 0..300")
    if not (0 <= args.receipt_timeout_seconds <= HARD_MAX_RECEIPT_SECONDS):
        errs.append(f"--receipt-timeout-seconds must be 0..{HARD_MAX_RECEIPT_SECONDS}")
    if not (0 < args.http_timeout <= 60):
        errs.append("--http-timeout must be >0 and <= 60")
    if not (0 <= args.handshake_probes <= 100):
        errs.append("--handshake-probes must be 0..100")
    if args.new_conn_every < 0 or args.assume_nonce < 0 or assume_gp < 0 or assume_bal < 0:
        errs.append("--new-conn-every, --assume-* must be non-negative")
    su = urlparse(args.sequencer_url)
    if su.username or su.password or su.query or su.fragment or su.path not in ("", "/"):
        errs.append("--sequencer-url must be a bare origin (no credentials/path/query); keyed URLs go in env RH_PROBE_READ_RPC")

    ka_tests_tuple: Tuple[str, ...] = ()
    if getattr(args, "ka_tests", None):
        raw_tests = [t.strip() for t in args.ka_tests.split(",") if t.strip()]
        allowed_ka = {"ka_wrong", "ka_right", "ka_fresh"}
        for t in raw_tests:
            if t not in allowed_ka:
                errs.append(f"--ka-tests unknown test '{t}' (allowed: ka_wrong, ka_right, ka_fresh)")
        ka_tests_tuple = tuple(raw_tests)
    ka_addr = (getattr(args, "ka_stable_address", None) or DEFAULT_KA_STABLE_ADDRESS).strip()
    if not (ka_addr.startswith("0x") and len(ka_addr) == 42 and all(c in "0123456789abcdefABCDEF" for c in ka_addr[2:])):
        errs.append("--ka-stable-address must be a 20-byte hex address (0x...)")
    raw_slot = getattr(args, "ka_stable_slot", "0")
    try:
        if isinstance(raw_slot, str) and raw_slot.strip().startswith(("0x", "0X")):
            stable_slot = int(raw_slot.strip(), 16)
        else:
            stable_slot = int(raw_slot)
        if not (0 <= stable_slot < (1 << 256)):
            errs.append("--ka-stable-slot must be 0..2^256-1")
    except (ValueError, TypeError):
        errs.append("--ka-stable-slot must be an integer or hex quantity")
        stable_slot = 0
    fresh_tries = getattr(args, "ka_fresh_tries", 3)
    if not (1 <= fresh_tries <= 5):
        errs.append("--ka-fresh-tries must be 1..5")
    ttl_s = getattr(args, "ka_ttl_s", 10)
    if not (1 <= ttl_s <= 30):
        errs.append("--ka-ttl-s must be 1..30")

    if errs:
        return None, errs
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    cfg = ProbeConfig(
        mode=args.mode, max_txs=args.max_txs, max_rate_per_sec=args.max_rate_per_sec,
        max_spend_wei=int(spend * WEI_PER_ETH), window_seconds=args.window_seconds, kill_file=args.kill_file,
        conditional_tests=args.conditional_tests, max_fee_gwei=fee, fee_headroom=args.fee_headroom,
        gas_limit=args.gas_limit, new_conn_every=args.new_conn_every, settle_seconds=args.settle_seconds,
        receipt_timeout_seconds=args.receipt_timeout_seconds, dry_run_read_chain=args.dry_run_read_chain, handshake_probes=args.handshake_probes,
        assume_gas_price_wei=int(assume_gp * WEI_PER_GWEI), assume_nonce=args.assume_nonce,
        assume_balance_wei=int(assume_bal * WEI_PER_ETH), sequencer_url=args.sequencer_url,
        read_rpc_url=env.get("RH_PROBE_READ_RPC") or READ_RPC_URL,
        feed_url=args.feed_url, http_timeout=args.http_timeout,
        out_dir=args.out_dir or os.path.join("probe_out", stamp),
        ka_tests=ka_tests_tuple, ka_stable_address=ka_addr, ka_stable_slot=stable_slot,
        ka_fresh_tries=fresh_tries, ka_ttl_s=ttl_s, skip_latency_window=bool(getattr(args, "skip_latency_window", False)),
    )
    return cfg, []


def _print_plan(cfg: ProbeConfig, plan: Plan) -> None:
    eth = lambda w: str(Decimal(w) / WEI_PER_ETH)  # noqa: E731
    print(f"[plan] mode={cfg.mode} chain={CHAIN_ID} address={plan.address}")
    print(f"[plan] nonce_start={plan.nonce_start} gas_limit={plan.gas_limit} maxFee={plan.max_fee_per_gas} wei "
          f"prio={plan.max_priority_fee_per_gas} wei worst_cost/tx={eth(plan.worst_cost_per_tx)} ETH")
    print(f"[plan] planned_txs<={plan.planned_txs} (first limiter: {plan.predicted_stop}) "
          f"max_spend={eth(cfg.max_spend_wei)} ETH rate<={cfg.max_rate_per_sec}/s window={cfg.window_seconds}s "
          f"conditional_tests={cfg.conditional_tests} ka_tests={','.join(cfg.ka_tests) if cfg.ka_tests else 'none'} "
          f"skip_latency_window={cfg.skip_latency_window} kill_file={cfg.kill_file}")


def run_main(argv: Sequence[str], env: Dict[str, str]) -> int:
    args = _build_parser().parse_args(list(argv))
    cfg, errs = config_from_args(args, env)
    if errs:
        print("argument errors: " + "; ".join(errs), file=sys.stderr)
        return 2
    assert cfg is not None
    if args.print_address:
        if not args.key_file:
            print("--print-address requires --key-file", file=sys.stderr)
            return 2
        problems = check_key_file_perms(os.path.expanduser(args.key_file))
        if problems:
            print("refused: " + "; ".join(problems), file=sys.stderr)
            return 3
        try:
            print(ProbeSigner(load_key(os.path.expanduser(args.key_file), args.keystore_password_file)).address)
        except ProbeError as ex:
            print(f"error: {ex}", file=sys.stderr)
            return 2
        return 0

    clock: Any
    if cfg.mode == "live":
        problems = check_live_armed(args, env)
        if problems:
            print("LIVE REFUSED: " + "; ".join(problems), file=sys.stderr)
            return 3
        try:
            signer = ProbeSigner(load_key(os.path.expanduser(args.key_file), args.keystore_password_file))
        except ProbeError as ex:
            print(f"LIVE REFUSED: {ex}", file=sys.stderr)
            return 3
        clock = RealClock()
        watcher = FeedWatcher(clock)
        feed = FeedThread(watcher, cfg.feed_url, cfg.window_seconds + cfg.settle_seconds + cfg.receipt_timeout_seconds + 60)
        transport = HttpTransport(cfg.sequencer_url, cfg.http_timeout)
        reader = Reader(HttpTransport(cfg.read_rpc_url, cfg.http_timeout))
        try:
            writer = RecordWriter(cfg.out_dir)
        except (ProbeError, OSError) as ex:
            print(f"error: {ex}", file=sys.stderr)
            return 2
        probe = Probe(cfg, clock=clock, writer=writer, reader=reader, transport=transport,
                      signer=signer, feed=feed, armed=True)
    else:
        clock = SimClock()
        address = None
        reader = None
        dry_transport = None
        if cfg.dry_run_read_chain:
            reader = Reader(HttpTransport(cfg.read_rpc_url, cfg.http_timeout))
            dry_transport = HttpTransport(cfg.sequencer_url, cfg.http_timeout)  # only ever sent eth_chainId probes
        if args.key_file and os.path.exists(os.path.expanduser(args.key_file)):
            problems = check_key_file_perms(os.path.expanduser(args.key_file))
            if problems:
                print("refused: " + "; ".join(problems), file=sys.stderr)
                return 3
            try:
                address = ProbeSigner(load_key(os.path.expanduser(args.key_file), args.keystore_password_file)).address
            except ProbeError as ex:
                print(f"error: {ex}", file=sys.stderr)
                return 2
        try:
            writer = RecordWriter(cfg.out_dir)
        except (ProbeError, OSError) as ex:
            print(f"error: {ex}", file=sys.stderr)
            return 2
        probe = Probe(cfg, clock=clock, writer=writer, reader=reader, address=address, transport=dry_transport,
                      timer=time.monotonic if dry_transport is not None else None)
    old_handlers = {sg: signal.signal(sg, probe._on_signal) for sg in (signal.SIGTERM, signal.SIGINT)}
    try:
        summary = probe.run()
    finally:
        for sg, h in old_handlers.items():
            signal.signal(sg, h)
    if probe.plan:
        _print_plan(cfg, probe.plan)
    print(f"[done] stop_reason={summary['stop_reason']} attempts={summary['n_attempts']} "
          f"spend_upper_bound_eth={summary['spend_upper_bound_eth']} out={cfg.out_dir}")
    return 0 if summary["stop_reason"] in NORMAL_STOP_REASONS else 2


def generate_key_main(argv: Sequence[str]) -> int:
    p = argparse.ArgumentParser(prog="latency_probe generate-key")
    p.add_argument("--out", required=True)
    args = p.parse_args(list(argv))
    try:
        print(generate_key_file(args.out))
    except (ProbeError, OSError) as ex:
        print(f"error: {ex}", file=sys.stderr)
        return 2
    return 0


def main(argv: Optional[Sequence[str]] = None, env: Optional[Dict[str, str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    env = dict(os.environ) if env is None else env
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if argv and argv[0] == "generate-key":
        return generate_key_main(argv[1:])
    if argv and argv[0] == "run":
        argv = argv[1:]
    return run_main(argv, env)


if __name__ == "__main__":
    sys.exit(main())
