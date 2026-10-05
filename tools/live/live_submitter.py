"""
tools/live/live_submitter.py -- R20-LIVE-SIGN: LiveSubmitter for micro-live (RH chain 4663).

Three modes (SubmitterConfig.mode):
    dry_sign  sign through ExecutorSigner and write the signed tx to a 0600 file in a 0700 directory.
              Touches no network. Nothing is broadcast. NOTE: the artefact is a BEARER transaction -- anyone who
              reads the file can broadcast it until it expires (``expires_at`` in the file and in its name).
    refuse    run the WHOLE flow (kill-file, signing, nonce reconcile, caps) and refuse at the broadcast
              choke point: ``_send_raw`` raises SendRefused. Reads are allowed (read endpoint only).
    live      real broadcast. Locked behind FOUR keys that must all hold at once, checked before anything is
              charged AND again inside ``_send_raw``:
                1. mode == "live"
                2. environment variable RH_LIVE_ARMED=1 (os.environ, read at every call)
                3. the CLI flag --i-understand-this-sends-real-transactions was passed
                4. Governor LIVE_TRADING is true: both GovernorConfig flags AND the LIVE_TRADING environment
                   variable, re-read from os.environ at every call
              A missing key raises SendRefused. In live mode the constructor additionally requires: env is None
              (no injected environment), clock is None/RealClock (no simulated time), an explicit absolute
              ``state_file``, a non-empty ABSOLUTE ``kill_file`` whose parent directory can be stat'ed.
              NOTE: this repo's tests drive the live path ONLY through in-memory fake transports; no test ever
              opens a socket (requests' adapter and socket.connect are patched to fail).

Only ``LiveSubmitter._send_raw`` may broadcast: the two broadcast RPC method names appear in this file inside
that function and nowhere else (a unit test enforces this on the raw source text, comments included).
``_send_raw`` defends itself: it takes the SignedExecArb, re-checks the keys, requires that this exact tx is the
charged in-flight one, that keccak(raw) == tx_hash, re-checks the kill file and re-validates conditional options.

Concurrency / persistence (R20 review B1, M5): the state file (explicit path, independent of out_dir) is guarded
by ``<state_file>.lock`` taken with flock(LOCK_EX|LOCK_NB) for the whole life of the instance (a second
instance/process on the same state is refused at construction), ``submit``/``poll_receipt`` run under a
threading.Lock, and the state is re-read from disk right before every charge (spent_upper / in_flight /
halted / seen ids reconciled). The state file is bound to {address, chainId, executor}; a mismatch refuses to
start. Already-submitted order_ids and calldata hashes are refused (replay protection).

Flow per transaction (``submit``): [live: keys] -> conditional-options check -> replay check -> kill-file check
#1 -> read the head block -> sign (ExecutorSigner re-validates the plan; the order must match the plan) ->
nonce reconcile against eth_getTransactionCount(pending) (mismatch => stop) -> [live: Governor evaluate must
allow] -> kill-file check #2 -> charge-then-send (worst-case gas*maxFee is checked against the session spend cap
and the Governor per-trade/daily gas caps, booked + persisted + reserved in the Governor BEFORE the broadcast)
-> ``_send_raw``. At most ONE transaction may be in flight; any unexpected response or error halts the submitter
permanently (state file) and a send is NEVER retried automatically. Only READ calls are retried (3 times).
A conditional transaction the sequencer rejects as "condition not met" is the one expected, free rejection:
it is classified ``conditional_rejected`` (no halt, charge released, nonce unchanged).

Endpoints: SEND = https://sequencer.mainnet.chain.robinhood.com (only the broadcast methods), READ =
https://rpc.mainnet.chain.robinhood.com (a read-method allow-list only). Both hosts are allow-listed; https only.
HTTP sessions use trust_env=False and never follow redirects.

NOT IN THIS MODULE (left to the live_runner, R20 review item 2): settling the Governor with real outcomes
(record_outcome / USD pnl from receipts). ``poll_receipt`` only parses the receipt and frees the in-flight slot;
the Governor reservation then ages out through its TTL (expired_unknown) unless the runner settles it.
Injected transports are a TEST SEAM: production code must pass none (the live_runner must not).

LIMITS THAT NEED USER APPROVAL (R20-LIVE-SIGN): DEFAULT_MAX_SPEND_WEI (5e15 wei = 0.005 ETH cumulative worst-case
spend, persisted across restarts; hard ceiling ABSOLUTE_MAX_SPEND_WEI = 0.01 ETH) and
DEFAULT_MAX_CONDITIONAL_HORIZON_S. Placeholders, not approved values.
"""
from __future__ import annotations

import argparse
import copy
import fcntl
import inspect
import json
import logging
import math
import os
import re
import signal
import stat
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional
from urllib.parse import urlparse

from tools.live.executor_signer import ExecutorSigner, SignedExecArb, SignRefused
from tools.live.governor import ASSET_LABEL_TO_ADDRESS, WETH_ADDR, kill_file_present, read_live_trading_env_flag
from tools.live.late_log_hook import LateLogInvalidation

__all__ = [
    "LiveSubmitter",
    "SubmitterConfig",
    "SendRefused",
    "SubmitterHalted",
    "NonceMismatch",
    "SpendCapExceeded",
    "PassThroughSkip",
    "Reader",
    "HttpTransport",
    "RealClock",
    "SimClock",
    "SendOutcome",
    "SubmitResult",
    "READ_ONLY_METHODS",
    "LIVE_ALLOWED_SEQUENCER_HOSTS",
    "LIVE_ALLOWED_READ_HOSTS",
    "add_cli_arguments",
    "config_from_args",
    "validate_endpoint",
    "DEFAULT_MAX_SPEND_WEI",
    "ABSOLUTE_MAX_SPEND_WEI",
]

logger = logging.getLogger("live_submitter")

CHAIN_ID = 4663
SEQUENCER_URL = "https://sequencer.mainnet.chain.robinhood.com"
LIVE_ALLOWED_SEQUENCER_HOSTS = frozenset({"sequencer.mainnet.chain.robinhood.com"})
READ_RPC_URL = "https://rpc.mainnet.chain.robinhood.com"
LIVE_ALLOWED_READ_HOSTS = frozenset({"rpc.mainnet.chain.robinhood.com"})
ARMED_ENV_VAR = "RH_LIVE_ARMED"
CLI_FLAG = "--i-understand-this-sends-real-transactions"
MODES = ("dry_sign", "refuse", "live")

# R20-LIVE-SIGN: PLACEHOLDER -- NEEDS USER APPROVAL.
DEFAULT_MAX_SPEND_WEI = 5 * 10**15
ABSOLUTE_MAX_SPEND_WEI = 10**16  # 0.01 ETH: the config refuses anything larger
DEFAULT_MAX_CONDITIONAL_HORIZON_S = 60
RECEIPT_MIN_INTERVAL = 0.1  # <= 10 receipt reads per second
HARD_MAX_RECEIPT_SECONDS = 120.0
READ_RETRIES = 3  # reads only; a send is never retried
READ_RETRY_SLEEP_S = 0.2
DEFAULT_KILL_FILE = "~/rh/secrets/LIVE_STOP"  # fine for dry_sign/refuse; live requires an explicit absolute path
CONDITIONAL_METHOD_SUFFIX = "Conditional"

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
        "eth_call",
        "eth_getCode",  # R20-LIVE-RUN: startup self-check (runtime code hash of the deployed executor)
        "eth_getBlockByNumber",  # R20-LIVE-RUN: startup clock-skew check (latest block timestamp vs the local clock)
    }
)

_NONCE_ERR = re.compile(r"nonce too (low|high)|already known|replacement transaction|known transaction", re.I)
_COMPLIANCE_ERR = re.compile(r"compliance|sanction|blocked address|blacklist|not permitted|forbidden|denied", re.I)
# The ONE expected, free rejection: "<Something> condition not met". Exclusion words veto first.
_COND_EXCLUDE = re.compile(r"insufficient|underpriced|rate|limit|gas|fee|balance|nonce|compliance|sanction", re.I)
_COND_PHRASE = re.compile(
    r"conditions? not (met|satisfied)|condition check failed|options check failed|block number (is )?out of range", re.I
)
COND_REJECT_CODES = frozenset({-32000, -32003})
_HEX_QTY = re.compile(r"0x[0-9a-fA-F]+")  # fullmatch only
_SAFE_ID = re.compile(r"[A-Za-z0-9_.:-]{1,80}")  # fullmatch only


class SubmitterError(Exception):
    """Base. Messages must never contain key material."""


class SendRefused(SubmitterError):
    """A broadcast (or a step leading to it) was refused. Nothing was sent."""


class SubmitterHalted(SubmitterError):
    """The submitter stopped (unexpected error / mismatch / unresolved in-flight). Needs a human."""


class NonceMismatch(SubmitterHalted):
    pass


class SpendCapExceeded(SendRefused):
    pass


class PassThroughSkip(Exception):
    """Base class for runner-level pre-charge skips that submitter must pass through without halting."""
    pass


class RpcError(SubmitterError):
    def __init__(self, message: str, code: Optional[int] = None, kind: str = "rpc", data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.kind = kind
        self.data = data  # R20-LIVE-RUN: JSON-RPC error.data (revert payload) for the runner's classifier


# ---------------------------------------------------------------------------
# Endpoint validation, clocks, transports
# ---------------------------------------------------------------------------
def _validate_node_endpoint(url: str, allowed_hosts: frozenset, what: str) -> str:
    """validate_endpoint(allow_rfc1918=True): the exact allow-listed RFC1918 private IPv4 host, http or https, explicit or default port."""
    from tools.live.node_provider import is_rfc1918_ipv4
    if not isinstance(url, str) or not url.isascii() or any(ord(c) <= 0x20 or ord(c) == 0x7F or c in "\\#?%@" for c in url):
        raise SendRefused(f"{what}: malformed url (control/whitespace/special characters)")
    try:
        u = urlparse(url)
        host = (u.hostname or "").lower()
        port = u.port
    except ValueError:
        raise SendRefused(f"{what}: malformed url") from None
    if host not in allowed_hosts or not is_rfc1918_ipv4(host):
        raise SendRefused(f"{what} host is not an allow-listed RFC1918 private IPv4")
    if u.scheme not in ("http", "https"):
        raise SendRefused(f"{what}: scheme must be http or https")
    if u.username is not None or u.password is not None:
        raise SendRefused(f"{what}: userinfo not allowed")
    if u.path not in ("", "/") or u.params or u.query or u.fragment:
        raise SendRefused(f"{what}: path/query not allowed")
    return f"{u.scheme}://{host}:{port or (443 if u.scheme == 'https' else 80)}"


def validate_endpoint(url: str, allowed_hosts: frozenset, what: str, *, allow_rfc1918: bool = False) -> str:
    """https only, exact host allow-list, no userinfo / custom port / path / query / control characters.
    Returns the NORMALISED url (``https://<lowercase host>``) -- use the return value, not the input.
    NODE-READ ONLY (``allow_rfc1918=True``, never set for the sequencer / public read hosts): an allow-listed host that is an RFC1918
    private IPv4 literal may use plain http or https and any port; the result is ``<scheme>://<host>:<port>``. Every other host
    keeps the https-only rule."""
    if allow_rfc1918:
        return _validate_node_endpoint(url, allowed_hosts, what)
    if not isinstance(url, str) or not url.isascii() or any(ord(c) <= 0x20 or ord(c) == 0x7F or c in "\\#?%@" for c in url):
        raise SendRefused(f"{what}: malformed url (control/whitespace/special characters)")
    try:
        u = urlparse(url)
        host = (u.hostname or "").lower()
        port = u.port
    except ValueError:
        raise SendRefused(f"{what}: malformed url") from None
    if u.scheme != "https" or host not in allowed_hosts:
        raise SendRefused(f"{what} host is not on the allow-list (https only)")
    if u.username is not None or u.password is not None or port not in (None, 443):
        raise SendRefused(f"{what}: userinfo / custom port not allowed")
    if u.path not in ("", "/") or u.params or u.query or u.fragment:
        raise SendRefused(f"{what}: path/query not allowed")
    return f"https://{host}"


def _assert_official_send_target(url: str) -> None:
    """NODE-PROVIDER invariant: a transaction goes ONLY to the official sequencer https host -- never to a node URL, an RFC1918 IP or any
    other host. Raises SendRefused (the node_provider NodeConfigError is converted so every caller's SendRefused handling applies)."""
    from tools.live.node_provider import NodeConfigError, assert_not_node_send_target
    try:
        assert_not_node_send_target(url)
    except NodeConfigError as exc:
        raise SendRefused(f"send target refused: {exc}") from None


class RealClock:
    def monotonic(self) -> float:
        return time.monotonic()

    def utc_epoch(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)


class SimClock:
    """Deterministic clock: sleep() advances virtual time instantly. NOT accepted in live mode."""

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


@dataclass
class TransportResult:
    http_status: Optional[int]
    body: Optional[Dict[str, Any]]
    error: Optional[str]  # transport-level failure class name, never a URL/secret


class HttpTransport:
    """JSON-RPC over a kept-alive requests.Session. Host allow-list is enforced in the constructor.
    Never follows redirects (a 3xx is returned as its status and judged a failure by every consumer)."""

    def __init__(self, url: str, allowed_hosts: frozenset, timeout: float = 5.0, *, allow_rfc1918: bool = False) -> None:
        self.url = validate_endpoint(url, allowed_hosts, "endpoint", allow_rfc1918=allow_rfc1918)
        self.timeout = timeout
        self._session = None

    def _new_session(self):
        import requests

        s = requests.Session()
        s.trust_env = False  # never pick up HTTP(S)_PROXY / NETRC / CA-bundle env overrides
        s.headers.update({"Content-Type": "application/json", "User-Agent": "rh-live-submitter/1.0"})
        return s

    def post(self, payload: Dict[str, Any], timeout: Optional[float] = None) -> TransportResult:
        from tools.live.node_provider import is_send_method
        if is_send_method(payload.get("method") if isinstance(payload, dict) else None):
            _assert_official_send_target(self.url)  # a read/node transport (or any non-sequencer host) can never carry a send
        if self._session is None:
            self._session = self._new_session()
        to = timeout
        try:
            resp = (
                self._session.post(self.url, data=json.dumps(payload), timeout=self.timeout, allow_redirects=False)
                if to is None
                else self._session.post(self.url, data=json.dumps(payload), timeout=to, allow_redirects=False)
            )
            try:
                body = resp.json()
            except ValueError:
                return TransportResult(resp.status_code, None, "invalid_json")
            return TransportResult(resp.status_code, body if isinstance(body, dict) else None, None)
        except Exception as ex:  # noqa: BLE001 -- report class only (messages may embed URLs)
            self._session = None
            return TransportResult(None, None, type(ex).__name__)

    def reset_session(self) -> None:
        if self._session is not None:
            try:
                self._session.close()
            except Exception:
                pass
            self._session = None

    def close(self) -> None:
        self.reset_session()


def _hex_int(v: Any) -> int:
    """Strict JSON-RPC quantity parser: hex string (or plain int), never bool, never negative."""
    if isinstance(v, bool) or v is None:
        raise RpcError("malformed numeric result", kind="malformed")
    if isinstance(v, str):
        if not _HEX_QTY.fullmatch(v):
            raise RpcError("malformed numeric result", kind="malformed")
        n = int(v, 16)
    elif isinstance(v, int):
        n = v
    else:
        raise RpcError("malformed numeric result", kind="malformed")
    if n < 0:
        raise RpcError("negative numeric result", kind="malformed")
    return n


class Reader:
    """Read-only JSON-RPC. Refuses any method not in READ_ONLY_METHODS; requires HTTP 200 and a matching
    JSON-RPC id."""

    def __init__(self, transport: Any) -> None:
        self.transport = transport
        self._id = 0

    def call(self, method: str, params: Optional[list] = None) -> Any:
        if method not in READ_ONLY_METHODS:
            raise RpcError("method not allowed on read path", kind="refused")
        self._id += 1
        payload = {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params or []}
        res = self.transport.post(payload)
        if res.error or res.body is None:
            raise RpcError(f"transport failure: {res.error or 'no body'}", kind="transport")
        if res.http_status != 200:
            raise RpcError(f"http status {res.http_status}", kind="http")
        if res.body.get("id") != payload["id"] or res.body.get("jsonrpc") != "2.0":
            raise RpcError("json-rpc id/version mismatch", kind="malformed")
        if "error" in res.body:
            err = res.body["error"] or {}
            data = err.get("data")
            raise RpcError(
                str(err.get("message", "rpc error"))[:300], code=err.get("code"),
                data=(data if isinstance(data, str) and len(data) <= 4096 else None),
            )
        return res.body.get("result")


# ---------------------------------------------------------------------------
# Config / results
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class SubmitterConfig:
    out_dir: str
    mode: str = "refuse"
    # CLI key: set from --i-understand-this-sends-real-transactions (see add_cli_arguments / config_from_args)
    i_understand_this_sends_real_transactions: bool = False
    kill_file: str = DEFAULT_KILL_FILE
    max_spend_wei: int = DEFAULT_MAX_SPEND_WEI  # cumulative worst-case (gas_limit*maxFee), NEEDS USER APPROVAL
    max_conditional_horizon_s: int = DEFAULT_MAX_CONDITIONAL_HORIZON_S
    sequencer_url: str = SEQUENCER_URL
    read_rpc_url: str = READ_RPC_URL
    http_timeout: float = 5.0
    receipt_timeout_seconds: float = 30.0
    # R20 review M5: fixed, explicit state path (does NOT follow out_dir). Required (absolute) in live mode.
    state_file: Optional[str] = None
    send_keepalive: str = "off"
    send_idle_reconnect_s: float = 20.0
    send_keepalive_interval_s: float = 15.0
    send_keepalive_max_per_hour: int = 300
    send_uncertain_receipt_check_s: float = 0.0
    dedupe_reserve_fsync: str = "off"
    receipt_poll_interval_s: float = 0.5
    spend_cap_settle_actual: str = "off"
    presend_durability: str = "strict"

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise SendRefused(f"mode must be one of {MODES}")
        if self.presend_durability not in ("strict", "journal"):
            raise SendRefused("presend_durability must be 'strict' or 'journal'")
        m = self.max_spend_wei
        if type(m) is not int or not (0 < m <= ABSOLUTE_MAX_SPEND_WEI):
            raise SendRefused(f"max_spend_wei must be an int in (0, {ABSOLUTE_MAX_SPEND_WEI}]")
        if self.spend_cap_settle_actual not in ("off", "on"):
            raise SendRefused("spend_cap_settle_actual must be 'off' or 'on'")
        if self.send_keepalive not in ("off", "on"):
            raise SendRefused("send_keepalive must be 'off' or 'on'")
        for name, val in [
            ("send_idle_reconnect_s", self.send_idle_reconnect_s),
            ("send_keepalive_interval_s", self.send_keepalive_interval_s),
            ("send_uncertain_receipt_check_s", self.send_uncertain_receipt_check_s),
        ]:
            if isinstance(val, int) and val.bit_length() > 1024:
                raise SendRefused(f"{name} must be a finite number")
            if not isinstance(val, (int, float)) or math.isnan(val) or math.isinf(val):
                raise SendRefused(f"{name} must be a finite number")
        if not isinstance(self.send_keepalive_max_per_hour, int) or isinstance(self.send_keepalive_max_per_hour, bool):
            raise SendRefused("send_keepalive_max_per_hour must be an int")
        if self.send_idle_reconnect_s <= 0:
            raise SendRefused("send_idle_reconnect_s must be > 0")
        if self.send_keepalive_interval_s <= 0:
            raise SendRefused("send_keepalive_interval_s must be > 0")
        if self.send_keepalive_max_per_hour <= 0:
            raise SendRefused("send_keepalive_max_per_hour must be > 0")
        if self.send_uncertain_receipt_check_s < 0:
            raise SendRefused("send_uncertain_receipt_check_s must be >= 0")
        if self.send_keepalive == "on" and self.send_idle_reconnect_s < self.send_keepalive_interval_s:
            raise SendRefused("send_idle_reconnect_s cannot be less than send_keepalive_interval_s when send_keepalive is 'on'")
        if self.send_uncertain_receipt_check_s > HARD_MAX_RECEIPT_SECONDS:
            object.__setattr__(self, "send_uncertain_receipt_check_s", HARD_MAX_RECEIPT_SECONDS)
        if self.dedupe_reserve_fsync not in ("off", "on"):
            raise SendRefused("dedupe_reserve_fsync must be 'off' or 'on'")
        if not (isinstance(self.receipt_poll_interval_s, (int, float)) and not isinstance(self.receipt_poll_interval_s, bool) and 0.1 <= self.receipt_poll_interval_s <= 1.0):
            raise SendRefused("receipt_poll_interval_s must be between 0.1 and 1.0")
        object.__setattr__(self, "sequencer_url", validate_endpoint(self.sequencer_url, LIVE_ALLOWED_SEQUENCER_HOSTS, "sequencer"))
        object.__setattr__(self, "read_rpc_url", validate_endpoint(self.read_rpc_url, LIVE_ALLOWED_READ_HOSTS, "read rpc"))
        if self.mode == "live":
            kf = self.kill_file
            if not isinstance(kf, str) or not kf or "\x00" in kf or not os.path.isabs(kf):
                raise SendRefused("live mode requires a non-empty ABSOLUTE kill_file path (no ~, no relative path)")
            try:
                if not stat.S_ISDIR(os.stat(os.path.dirname(kf)).st_mode):
                    raise OSError
            except OSError:
                raise SendRefused("live mode: the kill_file's parent directory cannot be stat'ed") from None
            sf = self.state_file
            if not isinstance(sf, str) or not sf or "\x00" in sf or not os.path.isabs(sf):
                raise SendRefused("live mode requires an explicit ABSOLUTE state_file path")

    @property
    def kill_path(self) -> str:
        return self.kill_file if self.mode == "live" else os.path.expanduser(self.kill_file)

    @property
    def state_path(self) -> str:
        if self.state_file:
            return os.path.abspath(os.path.expanduser(self.state_file)) if self.mode != "live" else self.state_file
        return os.path.join(os.path.abspath(os.path.expanduser(self.out_dir)), "state.json")


def add_cli_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("--mode", choices=MODES, default="refuse")
    p.add_argument(CLI_FLAG, action="store_true", dest="i_understand_this_sends_real_transactions")
    p.add_argument("--send-keepalive", choices=["off", "on"], default="off")
    p.add_argument("--send-idle-reconnect-s", type=float, default=20.0)
    p.add_argument("--send-keepalive-interval-s", type=float, default=15.0)
    p.add_argument("--send-keepalive-max-per-hour", type=int, default=300)
    p.add_argument("--send-uncertain-receipt-check-s", type=float, default=0.0)
    p.add_argument("--dedupe-reserve-fsync", choices=["off", "on"], default="off")
    p.add_argument("--receipt-poll-interval-s", type=float, default=0.5)
    p.add_argument("--spend-cap-settle-actual", choices=["off", "on"], default="off")


def config_from_args(args: argparse.Namespace, out_dir: str, **kwargs: Any) -> SubmitterConfig:
    return SubmitterConfig(
        out_dir=out_dir,
        mode=args.mode,
        i_understand_this_sends_real_transactions=bool(getattr(args, "i_understand_this_sends_real_transactions", False)),
        send_keepalive=getattr(args, "send_keepalive", "off"),
        send_idle_reconnect_s=float(getattr(args, "send_idle_reconnect_s", 20.0)),
        send_keepalive_interval_s=float(getattr(args, "send_keepalive_interval_s", 15.0)),
        send_keepalive_max_per_hour=int(getattr(args, "send_keepalive_max_per_hour", 300)),
        send_uncertain_receipt_check_s=float(getattr(args, "send_uncertain_receipt_check_s", 0.0)),
        dedupe_reserve_fsync=getattr(args, "dedupe_reserve_fsync", "off"),
        receipt_poll_interval_s=float(getattr(args, "receipt_poll_interval_s", 0.5)),
        spend_cap_settle_actual=getattr(args, "spend_cap_settle_actual", "off"),
        **kwargs,
    )


@dataclass
class SendOutcome:
    http_status: Optional[int]
    result: Optional[str]
    rpc_error: Optional[Dict[str, Any]]
    transport_error: Optional[str]
    method: str


@dataclass
class SubmitResult:
    mode: str
    order_id: str
    tx_hash: str
    nonce: int
    sent: bool
    signed_path: Optional[str] = None
    governor_allowed: Optional[bool] = None
    nonce_reconciled: bool = False
    note: str = ""
    expires_at: Optional[int] = None
    recovered_from_receipt: bool = False


def _ensure_private_dir(path: str) -> str:
    path = os.path.abspath(os.path.expanduser(path))
    if os.path.islink(path):
        raise SendRefused("directory is a symlink")
    if not os.path.exists(path):
        os.makedirs(path, mode=0o700)
        os.chmod(path, 0o700)
    st = os.lstat(path)
    if not stat.S_ISDIR(st.st_mode):
        raise SendRefused("not a directory")
    if hasattr(os, "getuid") and st.st_uid != os.getuid():
        raise SendRefused("directory is not owned by the current user")
    if stat.S_IMODE(st.st_mode) != 0o700:
        raise SendRefused("directory mode must be 0700 (fix it yourself)")
    return path


def _write_private_file(path: str, text: str, exclusive: bool) -> None:
    flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    flags |= os.O_EXCL if exclusive else os.O_TRUNC
    fd = os.open(path, flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            fd = -1
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
    finally:
        if fd != -1:
            os.close(fd)


def _accepts_kw(fn: Any, name: str) -> bool:
    try:
        return name in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


def _keccak_hex(data: bytes) -> str:
    from eth_utils import keccak

    return "0x" + bytes(keccak(data)).hex()


def _resolve_asset(identifier: Any) -> Optional[str]:
    """Governor-compatible asset label/address -> lowercase address; 0x0 means WETH (native-ETH borrow)."""
    if not isinstance(identifier, str) or not identifier:
        return None
    up = identifier.upper()
    if up in ASSET_LABEL_TO_ADDRESS:
        return ASSET_LABEL_TO_ADDRESS[up].lower()
    low = identifier.lower()
    if re.fullmatch(r"0x[0-9a-f]{40}", low):
        return WETH_ADDR.lower() if int(low, 16) == 0 else low
    return None


class LiveSubmitter:
    """Signs through ExecutorSigner and (only when every key is turned) broadcasts through _send_raw."""

    def __init__(
        self,
        cfg: SubmitterConfig,
        signer: ExecutorSigner,
        *,
        governor: Any = None,
        send_transport: Any = None,
        read_transport: Any = None,
        clock: Any = None,
        env: Optional[Mapping[str, str]] = None,
        nonce_source: str = "rpc",
        head_source: Optional[Callable[[], int]] = None,
        on_before_send_raw: Optional[Callable[[str, Any], None]] = None,
        pre_send_hook: Optional[Callable[..., None]] = None,
        presend_journal: Optional[Any] = None,
    ) -> None:
        live = cfg.mode == "live"
        if live and env is not None:
            raise SendRefused("live mode reads os.environ itself: an injected env is not accepted")
        if live and clock is not None and type(clock) is not RealClock:
            raise SendRefused("live mode requires the real clock")
        if nonce_source not in ("rpc", "local"):
            raise ValueError(f"invalid nonce_source {nonce_source!r}, must be 'rpc' or 'local'")
        self.nonce_source = nonce_source
        self.head_source = head_source
        # R20-ENGINE timing probe (default None = nothing happens): called as (order_id, signed) at the last moment before _send_raw()
        self.on_before_send_raw = on_before_send_raw
        self.pre_send_hook = pre_send_hook
        self.cfg = cfg
        self.signer = signer
        self.governor = governor
        self.clock = clock or RealClock()
        self._env = os.environ if env is None else env  # read at call time, never cached
        self.out_dir = _ensure_private_dir(cfg.out_dir)
        self._lock_fd = -1
        self._mutex = threading.Lock()
        self._busy = False
        self._stop_requested: Optional[str] = None
        self._send_transport = send_transport
        if self._send_transport is None and live:
            self._send_transport = HttpTransport(cfg.sequencer_url, LIVE_ALLOWED_SEQUENCER_HOSTS, cfg.http_timeout)
        if read_transport is None and cfg.mode in ("refuse", "live"):
            read_transport = HttpTransport(cfg.read_rpc_url, LIVE_ALLOWED_READ_HOSTS, cfg.http_timeout)
        self.reader: Optional[Reader] = Reader(read_transport) if read_transport is not None else None
        self.spent_upper = 0
        self.n_sent = 0
        self.halted: Optional[str] = None
        self.in_flight: Optional[Dict[str, Any]] = None
        self.sent: List[Dict[str, Any]] = []
        self.seen_order_ids: List[str] = []
        self.seen_calldata_hashes: List[str] = []
        self._last_receipt_read: Optional[float] = None
        self.send_keepalive_pings = 0
        self.send_keepalive_failures = 0
        self.send_reconnects_idle = 0
        self.send_uncertain_recovered = 0
        self.send_uncertain_unrecovered = 0
        self._send_transport_mutex = threading.Lock()
        self._send_last_success_mono: Optional[float] = None
        self._send_last_send_mono: Optional[float] = None
        self._send_needs_reconnect: bool = False
        self._keepalive_timestamps: List[float] = []
        self._stop_keepalive = threading.Event()
        self._keepalive_thread: Optional[threading.Thread] = None
        self._heartbeat_dispatched: bool = False
        self.presend_journal = presend_journal
        if self.presend_journal is None and live and cfg.state_path and cfg.presend_durability == "journal":
            try:
                from tools.live.presend_journal import PresendJournal
                self.presend_journal = PresendJournal(os.path.dirname(cfg.state_path), clock=getattr(self.clock, "utc_epoch", time.time))
                self.presend_journal.initialize()
            except Exception:
                pass
        self._state_path = cfg.state_path
        _ensure_private_dir(os.path.dirname(self._state_path))
        self._acquire_lock()
        try:
            self._load_state()
            if live and not os.path.lexists(self._state_path):
                self._write_state()  # creates the file with the binding
        except BaseException:
            self.close()
            raise
        if self.cfg.send_keepalive == "on":
            self._start_keepalive_thread()

    def _start_keepalive_thread(self) -> None:
        if self._keepalive_thread is None and not self._stop_keepalive.is_set():
            self._keepalive_thread = threading.Thread(
                target=self._keepalive_loop,
                name="submitter-keepalive",
                daemon=True,
            )
            self._keepalive_thread.start()

    def _keepalive_loop(self) -> None:
        interval = self.cfg.send_keepalive_interval_s
        while not self._stop_keepalive.is_set():
            if self._stop_keepalive.wait(interval):
                break
            self._keepalive_ping()

    def _send_keepalive_ping(self) -> None:
        """Dedicated method for keepalive heartbeat ping over self._send_transport.

        This is the ONLY place outside __init__ and _send_raw permitted to touch
        self._send_transport, and it only ever issues eth_chainId.
        """
        if self._send_transport is None:
            return
        payload = {"jsonrpc": "2.0", "id": 0, "method": "eth_chainId", "params": []}
        try:
            try:
                self._heartbeat_dispatched = True
                sig = inspect.signature(self._send_transport.post)
                if "timeout" not in sig.parameters and not any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
                    raise TypeError("timeout not supported")
                res = self._send_transport.post(payload, timeout=1.0)
            except TypeError:
                res = self._send_transport.post(payload)
            if res is not None:
                if res.error is not None and getattr(res, "http_status", None) is not None:
                    # HTTP response received (even if invalid_json): transport connection is alive
                    res = TransportResult(res.http_status, res.body, None)
                if res.error is not None:
                    self.send_keepalive_failures += 1
                    self._send_needs_reconnect = True
                else:
                    self._send_last_success_mono = self.clock.monotonic()
        except Exception:
            self.send_keepalive_failures += 1
            self._send_needs_reconnect = True

    def _keepalive_ping(self) -> None:
        if self._stop_keepalive.is_set():
            return
        now = self.clock.monotonic()
        cutoff = now - 3600.0
        self._keepalive_timestamps = [t for t in self._keepalive_timestamps if t > cutoff]
        if len(self._keepalive_timestamps) >= self.cfg.send_keepalive_max_per_hour:
            return

        acquired = self._send_transport_mutex.acquire(blocking=False)
        if not acquired:
            return
        try:
            if self._stop_keepalive.is_set():
                return
            self._keepalive_timestamps.append(now)
            self.send_keepalive_pings += 1
            self._send_keepalive_ping()
            if not self._heartbeat_dispatched:
                self.send_keepalive_pings -= 1
                self._keepalive_timestamps.pop()
        finally:
            self._send_transport_mutex.release()

    # ---- process lock ----
    def _acquire_lock(self) -> None:
        lock_path = self._state_path + ".lock"
        try:
            fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        except OSError:
            raise SendRefused("cannot open the state lock file") from None
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            raise SendRefused("state lock is held by another submitter instance/process") from None
        self._lock_fd = fd

    def close(self) -> None:
        """Release the state lock and stop keepalive thread. The instance must not be used afterwards."""
        self._stop_keepalive.set()
        t = self._keepalive_thread
        self._keepalive_thread = None
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=1.0)
        fd, self._lock_fd = self._lock_fd, -1
        if fd != -1:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    def __enter__(self) -> "LiveSubmitter":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def __del__(self) -> None:  # pragma: no cover - best effort
        try:
            self.close()
        except Exception:  # noqa: BLE001
            pass

    # ---- persistence (fail closed) ----
    def _binding(self) -> Dict[str, Any]:
        return {"address": self.signer.address, "chainId": CHAIN_ID, "executor": self.signer.executor_address}

    def _read_state_file(self) -> Dict[str, Any]:
        with open(self._state_path, "r", encoding="utf-8") as f:
            return json.load(f)

    def _apply_state(self, st: Dict[str, Any]) -> None:
        if st.get("binding") != self._binding():
            raise SendRefused("state file is bound to a different signer/chain/executor")
        self.spent_upper = int(st["spent_upper_wei"])
        self.n_sent = int(st["n_sent"])
        self.halted = st.get("halted")
        self.in_flight = st.get("in_flight")
        self.sent = list(st.get("sent", []))
        self.seen_order_ids = list(st.get("seen_order_ids", []))
        self.seen_calldata_hashes = list(st.get("seen_calldata_hashes", []))

    def _load_state(self) -> None:
        if not os.path.lexists(self._state_path):
            return
        try:
            st = self._read_state_file()
            if not isinstance(st, dict):
                raise ValueError
        except Exception:  # noqa: BLE001 -- corrupt state => refuse everything
            self.halted = "state_file_corrupt"
            return
        try:
            self._apply_state(st)
        except SendRefused:
            raise
        except Exception:  # noqa: BLE001
            self.halted = "state_file_corrupt"
            return
        if self.in_flight and not self.halted:
            self.halted = "in_flight_unresolved_at_start"

    def _reload_state(self) -> None:
        """Re-read the state from disk (called right before every charge): reconciles spent_upper, in_flight,
        halted and the seen-sets with whatever is persisted. A missing/corrupt file halts."""
        try:
            st = self._read_state_file()
            if not isinstance(st, dict):
                raise ValueError
            self._apply_state(st)
        except SendRefused as ex:
            self._halt("state_binding_mismatch")
            raise SubmitterHalted(str(ex)) from None
        except Exception:  # noqa: BLE001
            self._halt("state_file_missing_or_corrupt")
            raise SubmitterHalted("state file missing or corrupt") from None

    def _write_presend_intent(self) -> None:
        if self.presend_journal is None:
            raise RuntimeError("presend_journal is required in journal durability mode but is None")
        if not getattr(self, "_active_charge_params", None):
            raise RuntimeError("cannot write presend intent without active charge params")
        order_id, signed, calldata_hash, order, worst = self._active_charge_params
        g = self.governor
        gov_res = {}
        if g is not None:
            p_entry = g.state.pending_orders.get(order_id) or {}
            gov_res = {
                "gas_wei_estimate": p_entry.get("gas_wei_estimate", worst),
                "day_key": str(getattr(g.state, "current_day", "")),
                "target_block": p_entry.get("target_block"),
                "worst_loss_usd": p_entry.get("worst_loss_usd"),
            }
        plan_sum = {
            "amountIn": signed.plan.get("amountIn") if isinstance(signed.plan, dict) else None,
            "tokenQuote": signed.plan.get("tokenQuote") if isinstance(signed.plan, dict) else None,
            "calldata_hash": calldata_hash,
            "target_block": getattr(order, "target_block", None) if order is not None else None,
        }
        raw_tx_bytes = signed.raw if isinstance(signed.raw, bytes) else bytes.fromhex(str(signed.raw)[2:] if str(signed.raw).startswith("0x") else str(signed.raw))
        raw_tx_keccak = _keccak_hex(raw_tx_bytes)
        self.presend_journal.record_intent(
            order_id=order_id,
            nonce=signed.nonce,
            tx_hash=signed.tx_hash,
            raw_tx_keccak=raw_tx_keccak,
            worst_wei=worst,
            governor_reservation=gov_res,
            plan_summary=plan_sum,
            fsync=True,
        )

    def _write_state(self) -> None:
        if getattr(self, "_in_charge", False) and self.cfg.presend_durability == "journal":
            self._write_presend_intent()
            return
        payload = {
            "version": 1,
            "binding": self._binding(),
            "spent_upper_wei": self.spent_upper,
            "n_sent": self.n_sent,
            "halted": self.halted,
            "in_flight": self.in_flight,
            "sent": self.sent,
            "seen_order_ids": self.seen_order_ids,
            "seen_calldata_hashes": self.seen_calldata_hashes,
        }
        tmp = self._state_path + ".tmp"
        if os.path.lexists(tmp):
            os.unlink(tmp)
        _write_private_file(tmp, json.dumps(payload, sort_keys=True), exclusive=True)
        os.replace(tmp, self._state_path)

    def _halt(self, reason: str) -> None:
        if self.halted is None or reason == "spend_settle_negative":
            self.halted = reason
        try:
            self._write_state()
        except OSError:
            pass

    def release_start_halt(self) -> bool:
        """Lifts ONLY the halt "in_flight_unresolved_at_start", and only once the in-flight slot is empty (the caller
        has fetched the receipt through poll_receipt and booked it). Any other halt reason needs a human."""
        with self._mutex:
            if self.halted == "in_flight_unresolved_at_start" and self.in_flight is None:
                self.halted = None
                self._write_state()
                return True
        return False

    # ---- signals (R20 review minor 18) ----
    def install_signal_handlers(self) -> None:
        """SIGTERM/SIGINT: write stop.json, then exit (deferred until the in-progress submit finishes, so a
        charged send is never abandoned half-way). Main thread only."""
        signal.signal(signal.SIGTERM, self._on_signal)
        signal.signal(signal.SIGINT, self._on_signal)

    def _write_stop_json(self, reason: str) -> None:
        rec = {
            "reason": reason,
            "at_utc_epoch": self.clock.utc_epoch(),
            "halted": self.halted,
            "in_flight": self.in_flight,
            "spent_upper_wei": self.spent_upper,
            "n_sent": self.n_sent,
        }
        path = os.path.join(self.out_dir, "stop.json")
        tmp = path + ".tmp"
        if os.path.lexists(tmp):
            os.unlink(tmp)
        _write_private_file(tmp, json.dumps(rec, sort_keys=True), exclusive=True)
        os.replace(tmp, path)

    def _on_signal(self, signum: int, frame: Any) -> None:
        name = "signal_" + signal.Signals(signum).name
        self._stop_requested = self._stop_requested or name
        try:
            self._write_stop_json(self._stop_requested)
        except OSError:
            pass
        if not self._busy:
            raise SystemExit(130)

    def _finish_critical(self) -> None:
        self._busy = False
        if self._stop_requested:
            try:
                self._write_stop_json(self._stop_requested)
            except OSError:
                pass
            raise SystemExit(130)

    # ---- keys ----
    def _governor_live_trading(self) -> bool:
        g = self.governor
        c = getattr(g, "config", None)
        return bool(
            c is not None
            and c.live_trading_env_flag is True
            and c.live_trading_config_flag is True
            and read_live_trading_env_flag() is True  # re-read from the environment on EVERY call
        )

    def _refusal_reasons(self) -> List[str]:
        reasons: List[str] = []
        if self.cfg.mode != "live":
            reasons.append(f"mode is {self.cfg.mode!r}, not 'live'")
        if self._env.get(ARMED_ENV_VAR) != "1":
            reasons.append(f"environment variable {ARMED_ENV_VAR}=1 is not set")
        if self.cfg.i_understand_this_sends_real_transactions is not True:
            reasons.append(f"missing {CLI_FLAG}")
        if not self._governor_live_trading():
            reasons.append("Governor LIVE_TRADING is not true")
        return reasons

    def _require_keys(self) -> None:
        reasons = self._refusal_reasons()
        if reasons:
            raise SendRefused("broadcast refused: " + "; ".join(reasons))

    def _kill_file_present(self) -> bool:
        """Fail CLOSED: only a clean FileNotFoundError under a reachable parent directory means "no kill".
        Any other OSError (permissions, loop, not-a-directory ...), a dangling symlink, or an empty path counts
        as triggered."""
        return kill_file_present(self.cfg.kill_path)

    def _check_kill(self, where: str) -> None:
        if self._kill_file_present():
            raise SendRefused(f"kill file present or unreadable ({where})")

    # ---- THE ONLY BROADCAST PATH ----
    def _send_raw(self, signed: SignedExecArb, options: Optional[Dict[str, Any]] = None) -> SendOutcome:
        """Single choke point for broadcasting. Refuses unless every key is turned AND ``signed`` is exactly the
        charged in-flight transaction."""
        if self.pre_send_hook is not None:
            oid = (self.in_flight or {}).get("order_id") or getattr(self, "_cur_order_id", "")
            self.pre_send_hook(oid, signed)
        self._require_keys()
        if not isinstance(signed, SignedExecArb):
            raise SendRefused("_send_raw takes the SignedExecArb produced by ExecutorSigner")
        _assert_official_send_target(self.cfg.sequencer_url)
        if self._send_transport is None:
            raise SendRefused("no send transport")
        flight = self.in_flight
        if flight is None or flight.get("tx_hash") != signed.tx_hash:
            raise SendRefused("transaction is not the charged in-flight one (charge-then-send)")
        if _keccak_hex(signed.raw) != signed.tx_hash:
            raise SendRefused("keccak(raw) != tx_hash")
        self._check_kill("at broadcast")
        if options is not None:
            self._validate_options(options)
            method, params = "eth_sendRawTransactionConditional", ["0x" + signed.raw.hex(), options]
        else:
            method, params = "eth_sendRawTransaction", ["0x" + signed.raw.hex()]
        payload = {"jsonrpc": "2.0", "id": self.n_sent, "method": method, "params": params}
        with self._send_transport_mutex:
            now = self.clock.monotonic()
            self._send_last_send_mono = now
            if self.cfg.send_keepalive == "on":
                is_idle = (
                    self._send_last_success_mono is not None
                    and (now - self._send_last_success_mono) > self.cfg.send_idle_reconnect_s
                )
                if self._send_needs_reconnect or is_idle:
                    if hasattr(self._send_transport, "reset_session"):
                        self._send_transport.reset_session()
                    elif hasattr(self._send_transport, "_session"):
                        self._send_transport.close()
                    if is_idle:
                        self.send_reconnects_idle += 1
                    self._send_needs_reconnect = False
            res = self._send_transport.post(payload)
            if res.error is None:
                self._send_last_success_mono = self.clock.monotonic()
            else:
                self._send_needs_reconnect = True
        body = res.body or {}
        err = body.get("error")
        result = body.get("result")
        transport_error = res.error
        if transport_error is None and res.body is not None and body.get("id") != payload["id"]:
            transport_error = "id_mismatch"
        return SendOutcome(
            res.http_status,
            result if isinstance(result, str) else None,
            {"code": err.get("code"), "message": str(err.get("message"))[:500]} if isinstance(err, dict) else None,
            transport_error,
            method,
        )

    # ---- helpers ----
    def _validate_options(self, options: Optional[Dict[str, Any]]) -> None:
        if options is None:
            return
        if not isinstance(options, dict) or set(options) != {"timestampMax"}:
            raise SendRefused("conditional options must be exactly {'timestampMax': int} (block-number conditions are L1 numbers)")
        ts = options["timestampMax"]
        if type(ts) is not int:
            raise SendRefused("timestampMax must be an int")
        now = self.clock.utc_epoch()
        if not (ts > now):
            raise SendRefused("timestampMax is already in the past")
        if not (ts <= now + self.cfg.max_conditional_horizon_s):
            raise SendRefused("timestampMax is too far in the future")

    def _read(self, method: str, params: Optional[list] = None) -> Any:
        """Read call with up to READ_RETRIES retries on transport/http/rpc errors. READS ONLY."""
        last: Optional[RpcError] = None
        for attempt in range(READ_RETRIES + 1):
            try:
                return self.reader.call(method, params)
            except RpcError as ex:
                if ex.kind in ("refused", "malformed"):
                    raise
                last = ex
                if attempt < READ_RETRIES:
                    self.clock.sleep(READ_RETRY_SLEEP_S)
        assert last is not None
        raise last

    def _reconcile_nonce(self, nonce: int) -> None:
        pending = _hex_int(self._read("eth_getTransactionCount", [self.signer.address, "pending"]))
        if pending != nonce:
            self._halt("nonce_mismatch")
            raise NonceMismatch(f"pending nonce {pending} != caller nonce {nonce}")

    def _check_order_binding(self, order: Any, plan: Dict[str, Any]) -> None:
        """R20 review M1: the order the Governor evaluates must describe the calldata that will be signed."""
        amount = getattr(order, "flashloan_amount_wei", None)
        if type(amount) is not int or amount != plan["amountIn"]:
            raise SendRefused("order.flashloan_amount_wei does not match the calldata's amountIn")
        asset = _resolve_asset(getattr(order, "flashloan_asset", None))
        if asset is None or asset != plan["tokenQuote"].lower():
            raise SendRefused("order.flashloan_asset does not match the calldata's tokenQuote")

    @staticmethod
    def _reserve_kw(g: Any, prev: Dict[str, Any]) -> Dict[str, Any]:
        """worst_loss_usd is passed through only when the Governor's reserve() knows the keyword."""
        return {"worst_loss_usd": prev.get("worst_loss_usd")} if _accepts_kw(g.reserve, "worst_loss_usd") else {}

    def _check_caps_and_charge(self, order_id: str, signed: SignedExecArb, calldata_hash: str, live: bool, order: Any = None) -> int:
        if order is None:
            order = getattr(self, "_active_order", None)
        worst = signed.gas_limit * signed.max_fee_per_gas
        if worst <= 0:
            raise SendRefused("worst-case cost must be positive")
        if live:
            self._reload_state()  # reconcile with disk BEFORE trusting in-memory counters
            if self.halted:
                raise SubmitterHalted(f"submitter halted: {self.halted}")
            if self.in_flight is not None:
                raise SendRefused("a transaction is already in flight (max 1)")
            if order_id in self.seen_order_ids or calldata_hash in self.seen_calldata_hashes:
                raise SendRefused("order_id or calldata was already submitted")
        if self.spent_upper + worst > self.cfg.max_spend_wei:
            raise SpendCapExceeded("session spend cap would be exceeded")
        g = self.governor
        # R20-LIVE-RUN: the runner/ledger may already have reserved THIS order_id (with a worst_loss_usd and the
        # target block) before submitting. That reservation is upgraded, never replaced blindly.
        prev: Dict[str, Any] = dict(g.state.pending_orders.get(order_id) or {}) if (live and g is not None) else {}
        prev_gas = int(prev.get("gas_wei_estimate", 0))
        if live and g is not None:
            gc = g.config
            if worst > gc.max_gas_wei_per_trade:
                raise SpendCapExceeded("worst-case cost exceeds Governor per-trade gas cap")
            used = g.state.daily_gas_wei_used + g.state.daily_gas_wei_reserved - prev_gas  # own pre-reservation is not double counted
            if used + worst > gc.max_gas_wei_per_day:
                raise SpendCapExceeded("worst-case cost exceeds Governor daily gas cap")
        if live:
            # charge-then-send: reserve + book + persist BEFORE the transport is called
            if g is not None:
                # keep the caller's earlier target block and worst_loss_usd (reserve() replaces the whole entry;
                # dropping worst_loss_usd would silently zero this order's in-flight loss in the daily-loss gate);
                # the gas estimate becomes the exact worst case, never lower than what was already reserved.
                req_target = getattr(order, "target_block", None) if order is not None else None
                if req_target is None and isinstance(order, dict):
                    req_target = order.get("target_block")
                new_target = req_target if req_target is not None else prev.get("target_block")

                req_loss = getattr(order, "worst_loss_usd", None) if order is not None else None
                if req_loss is None and isinstance(order, dict):
                    req_loss = order.get("worst_loss_usd")
                new_loss = req_loss if req_loss is not None else prev.get("worst_loss_usd")

                kw = {"worst_loss_usd": new_loss} if (_accepts_kw(g.reserve, "worst_loss_usd") and new_loss is not None) else {}
                new_gas = max(worst, prev_gas)
                target = new_target
                prev_loss = prev.get("worst_loss_usd")
                req_loss = new_loss
                is_journal = (self.cfg.presend_durability == "journal")
                if is_journal and _accepts_kw(g.reserve, "persist"):
                    force_kw = {"force_no_persist": True} if _accepts_kw(g.reserve, "force_no_persist") else {}
                    g.reserve(order_id, new_gas, target, persist=False, **kw, **force_kw)
                elif self.cfg.dedupe_reserve_fsync == "on" and bool(prev) and _accepts_kw(g.reserve, "persist"):
                    if prev_gas == new_gas and prev.get("target_block") == target and prev_loss == req_loss:
                        g.reserve(order_id, new_gas, target, persist=False, **kw)
                    else:
                        g.reserve(order_id, new_gas, target, persist=True, **kw)
                else:
                    g.reserve(order_id, max(worst, prev_gas), prev.get("target_block"), **self._reserve_kw(g, prev))
            snapshot = (self.spent_upper, self.n_sent, self.in_flight, list(self.seen_order_ids), list(self.seen_calldata_hashes))
            self.spent_upper += worst
            self.n_sent += 1
            self.in_flight = {
                "order_id": order_id,
                "tx_hash": signed.tx_hash,
                "nonce": signed.nonce,
                "worst_wei": worst,
                "calldata_hash": calldata_hash,
            }
            self.seen_order_ids.append(order_id)
            self.seen_calldata_hashes.append(calldata_hash)
            self._active_charge_params = (order_id, signed, calldata_hash, order, worst)
            self._in_charge = True
            try:
                self._write_state()
            except OSError:
                self.spent_upper, self.n_sent, self.in_flight, self.seen_order_ids, self.seen_calldata_hashes = snapshot
                if g is not None:
                    if prev:  # put the runner's own reservation back exactly as it was
                        g.reserve(order_id, prev_gas, prev.get("target_block"), **self._reserve_kw(g, prev))
                    else:
                        g.release_reservation(order_id)
                raise SendRefused("cannot persist the charge; nothing was sent") from None
            finally:
                self._in_charge = False
                self._active_charge_params = None
        return worst

    def submit(
        self,
        calldata_hex: str,
        *,
        order_id: str,
        nonce: int,
        gas_limit: int,
        max_fee_per_gas: int,
        max_priority_fee_per_gas: int,
        order: Any = None,
        options: Optional[Dict[str, Any]] = None,
        current_block: Optional[int] = None,
        min_profit_floor: Optional[int] = None,
        eoa_balance_wei: Optional[int] = None,
        sim_calldata: Optional[str] = None,
    ) -> SubmitResult:
        options = copy.deepcopy(options)  # snapshot at the entry: later mutation by the caller cannot matter
        self._cur_order_id = order_id
        if self._stop_requested:
            raise SubmitterHalted(f"stop requested: {self._stop_requested}")
        with self._mutex:
            self._busy = True
            try:
                return self._submit_locked(
                    calldata_hex, order_id, nonce, gas_limit, max_fee_per_gas, max_priority_fee_per_gas, order, options,
                    current_block, min_profit_floor, eoa_balance_wei, sim_calldata=sim_calldata,
                )
            finally:
                self._finish_critical()

    def _submit_locked(
        self, calldata_hex, order_id, nonce, gas_limit, max_fee_per_gas, max_priority_fee_per_gas, order, options,
        current_block, min_profit_floor, eoa_balance_wei, sim_calldata: Optional[str] = None,
    ) -> SubmitResult:
        if self._stop_requested:
            raise SubmitterHalted(f"stop requested: {self._stop_requested}")
        if self.halted:
            raise SubmitterHalted(f"submitter halted: {self.halted}")
        if not isinstance(order_id, str) or not _SAFE_ID.fullmatch(order_id):
            raise SendRefused("order_id must match [A-Za-z0-9_.:-]{1,80}")
        mode = self.cfg.mode
        live = mode == "live"
        if self.in_flight is not None:
            raise SendRefused("a transaction is already in flight (max 1)")
        if live:
            self._require_keys()  # before signing / charging anything
        self._validate_options(options)
        if not isinstance(calldata_hex, str):
            raise SendRefused("calldata must be a hex string")
        calldata_hash = _keccak_hex(bytes.fromhex(calldata_hex[2:])) if re.fullmatch(r"0x([0-9a-fA-F]{2})+", calldata_hex) else None
        if calldata_hash is None:
            raise SendRefused("calldata must be 0x hex")
        if order_id in self.seen_order_ids or calldata_hash in self.seen_calldata_hashes:
            raise SendRefused("order_id or calldata was already submitted")
        self._check_kill("before signing")
        if self.head_source is not None:
            try:
                own_head = int(self.head_source())
            except PassThroughSkip:
                raise
            except RpcError as ex:
                self._halt("read_error")
                raise SubmitterHalted(f"read failed: {ex}") from None
            current_block = own_head if current_block is None else max(own_head, current_block)
        elif self.reader is not None:
            try:
                own_head = _hex_int(self._read("eth_blockNumber"))
            except RpcError as ex:
                self._halt("read_error")
                raise SubmitterHalted(f"read failed: {ex}") from None
            # the head the signer's maxBlockNumber window is checked against: never BELOW what the caller already saw
            # (a load-balanced RPC may answer with an older head than the caller's earlier read)
            current_block = own_head if current_block is None else max(own_head, current_block)
        if current_block is None:
            raise SendRefused("current_block is required when no read endpoint is available")
        signed = self.signer.sign_execute_arb(
            calldata_hex,
            nonce=nonce,
            gas_limit=gas_limit,
            max_fee_per_gas=max_fee_per_gas,
            max_priority_fee_per_gas=max_priority_fee_per_gas,
            current_block=current_block,
            now=self.clock.utc_epoch(),
            sim_calldata=sim_calldata,
            min_profit_floor=min_profit_floor,
        )
        if order is not None:
            self._check_order_binding(order, signed.plan)
        if mode == "dry_sign":
            return self._dry_sign_output(order_id, signed)

        # refuse / live: reconcile nonce (read-only), consult the Governor, then charge-then-send
        nonce_ok = False
        if self.nonce_source == "local":
            nonce_ok = True
        elif self.reader is not None:
            try:
                self._reconcile_nonce(nonce)
            except RpcError as ex:
                self._halt("read_error")
                raise SubmitterHalted(f"read failed: {ex}") from None
            nonce_ok = True
        gov_allowed: Optional[bool] = None
        if self.governor is not None and order is not None:
            # R20-LIVE-RUN: forward the caller's fresh EOA balance (a Governor with a configured balance floor
            # fails closed without it). Only passed when the Governor's evaluate() accepts the keyword, so this
            # module also works against a Governor that predates the balance gate.
            kw = {"eoa_balance_wei": eoa_balance_wei} if _accepts_kw(self.governor.evaluate, "eoa_balance_wei") else {}
            decision = self.governor.evaluate(order, order_id, **kw)
            gov_allowed = bool(decision.allowed)
        if live:
            if self.governor is None or order is None:
                raise SendRefused("live mode requires a Governor and an order to evaluate")
            if not gov_allowed:
                raise SendRefused("Governor did not allow this order")
        self._check_kill("before send")
        self._active_order = order
        self._check_caps_and_charge(order_id, signed, calldata_hash, live)
        if self.on_before_send_raw is not None:  # the probe never changes what is sent: its failure is ignored
            try:
                self.on_before_send_raw(order_id, signed)
            except Exception:  # noqa: BLE001
                pass
        try:
            outcome = self._send_raw(signed, options)
        except LateLogInvalidation:
            raise
        except SendRefused:
            if live:
                self._halt("send_refused_after_charge")  # charge stays booked: conservative, needs a human
            raise
        except Exception as ex:  # noqa: BLE001 -- ANY unexpected error halts, never retried
            self._halt("unexpected_error:" + type(ex).__name__)
            raise SubmitterHalted(f"unexpected error during send: {type(ex).__name__}") from None
        return self._handle_outcome(order_id, signed, outcome, gov_allowed, nonce_ok)

    @staticmethod
    def _is_conditional_rejection(outcome: SendOutcome) -> bool:
        """The sequencer's expected, FREE rejection of a conditional tx whose condition does not hold."""
        if not outcome.method.endswith(CONDITIONAL_METHOD_SUFFIX) or outcome.http_status != 200:
            return False
        if outcome.transport_error is not None or outcome.result is not None or not outcome.rpc_error:
            return False
        msg = str(outcome.rpc_error.get("message") or "")
        if _COND_EXCLUDE.search(msg) or _NONCE_ERR.search(msg) or _COMPLIANCE_ERR.search(msg):
            return False
        return outcome.rpc_error.get("code") in COND_REJECT_CODES and _COND_PHRASE.search(msg) is not None

    def _release_charge(self, order_id: str) -> None:
        """A conditional transaction rejected before execution costs nothing and consumes no nonce: undo the
        charge (spend, in-flight slot, replay marks, Governor reservation)."""
        flight = self.in_flight or {}
        self.spent_upper -= int(flight.get("worst_wei", 0))
        self.n_sent = max(0, self.n_sent - 1)
        ch = flight.get("calldata_hash")
        if order_id in self.seen_order_ids:
            self.seen_order_ids.remove(order_id)
        if ch in self.seen_calldata_hashes:
            self.seen_calldata_hashes.remove(ch)
        self.in_flight = None
        if self.governor is not None:
            self.governor.release_reservation(order_id)
        self._write_state()
        if self.presend_journal is not None:
            self.presend_journal.record_aborted(order_id, reason="conditional_rejected", fsync=True)

    def _handle_outcome(
        self, order_id: str, signed: SignedExecArb, outcome: SendOutcome, gov_allowed: Optional[bool], nonce_ok: bool
    ) -> SubmitResult:
        ok = (
            outcome.http_status == 200
            and outcome.transport_error is None
            and outcome.rpc_error is None
            and outcome.result is not None
            and outcome.result.lower() == signed.tx_hash
        )
        if ok:
            self.sent.append({"order_id": order_id, "tx_hash": signed.tx_hash, "nonce": signed.nonce, "method": outcome.method})
            self._write_state()
            return SubmitResult("live", order_id, signed.tx_hash, signed.nonce, True, None, gov_allowed, nonce_ok, outcome.method,
                                signed.plan["deadline"])
        if self._is_conditional_rejection(outcome):
            self._release_charge(order_id)
            return SubmitResult("live", order_id, signed.tx_hash, signed.nonce, False, None, gov_allowed, nonce_ok,
                                "conditional_rejected", None)
        reason = self._classify_failure(outcome, signed.tx_hash)
        if reason == "transport_error" and self.cfg.send_uncertain_receipt_check_s > 0:
            recovered = self._check_uncertain_receipt(signed)
            if recovered:
                self.send_uncertain_recovered += 1
                self.sent.append({"order_id": order_id, "tx_hash": signed.tx_hash, "nonce": signed.nonce, "method": outcome.method})
                self._write_state()
                return SubmitResult(
                    "live", order_id, signed.tx_hash, signed.nonce, True, None, gov_allowed, nonce_ok, outcome.method,
                    signed.plan["deadline"], recovered_from_receipt=True,
                )
            self.send_uncertain_unrecovered += 1
        # in_flight stays set (the tx may be on chain: ambiguous) and the state is persisted as halted
        self._halt(reason)
        raise SubmitterHalted(f"send failed: {reason}")

    def _check_uncertain_receipt(self, signed: SignedExecArb) -> bool:
        try:
            return self._do_check_uncertain_receipt(signed)
        except Exception:
            return False

    def _do_check_uncertain_receipt(self, signed: SignedExecArb) -> bool:
        if self.reader is None:
            return False
        tx_hash = signed.tx_hash
        expected_from = self.signer.address.lower()
        limit = min(float(self.cfg.send_uncertain_receipt_check_s), HARD_MAX_RECEIPT_SECONDS)
        deadline = self.clock.monotonic() + limit
        while True:
            if self._last_receipt_read is not None:
                wait_s = self._last_receipt_read + RECEIPT_MIN_INTERVAL - self.clock.monotonic()
                if wait_s > 0:
                    self.clock.sleep(wait_s)
            remaining = max(0.001, deadline - self.clock.monotonic())
            self._last_receipt_read = self.clock.monotonic()
            old_timeout = getattr(self.reader.transport, "timeout", None) if hasattr(self.reader, "transport") else None
            try:
                if old_timeout is not None:
                    try:
                        self.reader.transport.timeout = min(old_timeout, remaining)
                        rc = self.reader.call("eth_getTransactionReceipt", [signed.tx_hash])
                    finally:
                        self.reader.transport.timeout = old_timeout
                else:
                    rc = self.reader.call("eth_getTransactionReceipt", [signed.tx_hash])
            except Exception:
                rc = None
            if isinstance(rc, dict):
                rc_hash = rc.get("transactionHash")
                rc_from = rc.get("from")
                if (
                    isinstance(rc_hash, str)
                    and rc_hash.lower() == tx_hash.lower()
                    and isinstance(rc_from, str)
                    and rc_from.lower() == expected_from
                ):
                    return True
                return False
            if self.clock.monotonic() >= deadline:
                return False
            self.clock.sleep(min(self.cfg.receipt_poll_interval_s, max(0.0, deadline - self.clock.monotonic())))

    @staticmethod
    def _classify_failure(outcome: SendOutcome, tx_hash: str) -> str:
        if outcome.transport_error:
            return "transport_error"
        if outcome.rpc_error:
            msg = outcome.rpc_error.get("message") or ""
            if _NONCE_ERR.search(msg):
                return "nonce_conflict"
            if _COMPLIANCE_ERR.search(msg):
                return "compliance_reject"
            return "send_rejected"
        if outcome.result is not None and outcome.result.lower() != tx_hash:
            return "hash_mismatch"
        return "unexpected_response"

    def _dry_sign_output(self, order_id: str, signed: SignedExecArb) -> SubmitResult:
        expires = int(signed.plan["deadline"])
        name = f"signed_{signed.nonce}_{signed.tx_hash[2:12]}_exp{expires}.json"
        path = os.path.join(self.out_dir, name)
        rec = {
            "mode": "dry_sign",
            "NOT_BROADCAST": True,
            "WARNING": "BEARER TRANSACTION: anyone holding raw_tx can broadcast it until it expires",
            "expires_at": expires,
            "max_block_number": int(signed.plan["maxBlockNumber"]),
            "order_id": order_id,
            "tx_hash": signed.tx_hash,
            "nonce": signed.nonce,
            "to": signed.to,
            "gas_limit": signed.gas_limit,
            "max_fee_per_gas": signed.max_fee_per_gas,
            "max_priority_fee_per_gas": signed.max_priority_fee_per_gas,
            "raw_tx": "0x" + signed.raw.hex(),
        }
        _write_private_file(path, json.dumps(rec, sort_keys=True), exclusive=True)
        return SubmitResult("dry_sign", order_id, signed.tx_hash, signed.nonce, False, path, None, False,
                            "signed, not sent", expires)

    # ---- receipts (read-only, rate limited) ----
    def poll_receipt(self, timeout_seconds: Optional[float] = None) -> Optional[Dict[str, Any]]:
        """Poll the in-flight tx's receipt (<= 10 reads/s, bounded). Returns the parsed receipt and clears the
        in-flight slot when found; None on timeout (in-flight stays set, a human/reconciler must resolve it)."""
        with self._mutex:
            self._busy = True
            try:
                return self._poll_receipt_locked(timeout_seconds)
            finally:
                self._finish_critical()

    def _poll_receipt_locked(self, timeout_seconds: Optional[float]) -> Optional[Dict[str, Any]]:
        if self.reader is None or self.in_flight is None:
            return None
        tx_hash = self.in_flight["tx_hash"]
        limit = self.cfg.receipt_timeout_seconds if timeout_seconds is None else timeout_seconds
        limit = min(max(limit, 0.0), HARD_MAX_RECEIPT_SECONDS)
        deadline = self.clock.monotonic() + limit
        while True:
            if self._last_receipt_read is not None:
                self.clock.sleep(self._last_receipt_read + RECEIPT_MIN_INTERVAL - self.clock.monotonic())
            self._last_receipt_read = self.clock.monotonic()
            try:
                rc = self.reader.call("eth_getTransactionReceipt", [tx_hash])
            except RpcError:
                rc = None
            if rc:
                if not isinstance(rc, dict):
                    self._halt("malformed_receipt")
                    raise SubmitterHalted("malformed receipt")
                try:
                    seen_hash = rc.get("transactionHash")
                    if seen_hash is not None and (not isinstance(seen_hash, str) or seen_hash.lower() != tx_hash):
                        raise RpcError("receipt is for a different transaction", kind="malformed")
                    parsed = {
                        "tx_hash": tx_hash,
                        "block_number": _hex_int(rc.get("blockNumber")),
                        "status": _hex_int(rc.get("status")),
                        "gas_used": _hex_int(rc.get("gasUsed")),
                        "effective_gas_price": _hex_int(rc.get("effectiveGasPrice")),
                        "l1_fields": {k: rc[k] for k in ("gasUsedForL1", "l1BlockNumber", "l1GasUsed", "l1Fee") if k in rc},
                    }
                except RpcError:
                    self._halt("malformed_receipt")
                    raise SubmitterHalted("malformed receipt") from None
                parsed["actual_cost_wei"] = parsed["gas_used"] * parsed["effective_gas_price"]
                parsed["raw"] = rc  # R20-LIVE-RUN: the full receipt (logs) so the ledger can price ArbExecuted
                if self.cfg.spend_cap_settle_actual == "on":
                    gas_u = parsed["gas_used"]
                    eff_p = parsed["effective_gas_price"]
                    if gas_u <= 0 or eff_p <= 0:
                        self._halt("malformed_receipt")
                        raise SubmitterHalted("malformed receipt: non-positive gas metrics")
                    worst = int(self.in_flight.get("worst_wei", 0))
                    actual_fee = int(parsed["actual_cost_wei"])
                    diff = worst - actual_fee
                    if diff < 0:
                        logger.warning(
                            "receipt actual cost %d exceeds worst %d for order %s; halting without negative refund",
                            actual_fee, worst, self.in_flight.get("order_id"),
                        )
                        self._halt("malformed_receipt")
                        raise SubmitterHalted("malformed receipt: actual cost exceeds worst")
                    new_spent = self.spent_upper - diff
                    if new_spent < 0:
                        self._halt("spend_settle_negative")
                        raise SubmitterHalted(f"spend_settle_negative: {new_spent}")
                    self.spent_upper -= diff
                    parsed["spend_settled"] = {
                        "order_id": self.in_flight.get("order_id"),
                        "worst": worst,
                        "actual": actual_fee,
                        "spent_upper_after": self.spent_upper,
                    }
                self.in_flight = None
                self._write_state()
                return parsed
            if self.clock.monotonic() >= deadline:
                return None
            self.clock.sleep(self.cfg.receipt_poll_interval_s)
