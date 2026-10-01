"""
tools/live/live_submitter.py -- R20-LIVE-SIGN: LiveSubmitter for micro-live (RH chain 4663).

Three modes (SubmitterConfig.mode):
    dry_sign  sign through ExecutorSigner and write the signed tx to a 0600 file in a 0700 directory.
              Touches no network. Nothing is broadcast.
    refuse    run the WHOLE flow (kill-file, signing, nonce reconcile, caps) and refuse at the broadcast
              choke point: ``_send_raw`` raises SendRefused. Reads are allowed (read endpoint only).
    live      real broadcast. Locked behind FOUR keys that must all hold at once, checked before anything is
              charged AND again inside ``_send_raw``:
                1. mode == "live"
                2. environment variable RH_LIVE_ARMED=1
                3. the CLI flag --i-understand-this-sends-real-transactions was passed
                4. Governor LIVE_TRADING is true (both the env flag and the config flag in GovernorConfig)
              A missing key raises SendRefused. NOTE: this repo's tests drive the live path ONLY through
              in-memory fake transports; no test ever opens a socket (HttpTransport.post is patched to fail).

Only ``LiveSubmitter._send_raw`` may broadcast: the two broadcast RPC method names appear in this file inside
that function and nowhere else (a unit test enforces this on the raw source text, comments included).

Flow per transaction (``submit``): [live: keys] -> conditional-options check -> kill-file check #1 -> read the
head block -> sign (ExecutorSigner re-validates the plan) -> nonce reconcile against eth_getTransactionCount(pending) (mismatch => stop) -> [live: Governor
evaluate must allow] -> kill-file check #2 -> charge-then-send (worst-case gas*maxFee is checked against the
session spend cap and the Governor per-trade/daily gas caps, booked + persisted + reserved in the Governor
BEFORE the broadcast) -> ``_send_raw``. At most ONE transaction may be in flight; any unexpected response or
error halts the submitter permanently (state file) and a send is NEVER retried automatically.

Endpoints: SEND = https://sequencer.mainnet.chain.robinhood.com (only the broadcast methods), READ =
https://rpc.mainnet.chain.robinhood.com (a read-method allow-list only). Both hosts are allow-listed; https only.
HTTP sessions use trust_env=False and never follow redirects.

LIMITS THAT NEED USER APPROVAL (R20-LIVE-SIGN): DEFAULT_MAX_SPEND_WEI (5e15 wei = 0.005 ETH cumulative worst-case
spend, persisted across restarts) and DEFAULT_MAX_CONDITIONAL_HORIZON_S. Placeholders, not approved values.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional
from urllib.parse import urlparse

from tools.live.executor_signer import ExecutorSigner, SignedExecArb, SignRefused

__all__ = [
    "LiveSubmitter",
    "SubmitterConfig",
    "SendRefused",
    "SubmitterHalted",
    "NonceMismatch",
    "SpendCapExceeded",
    "Reader",
    "HttpTransport",
    "SendOutcome",
    "SubmitResult",
    "READ_ONLY_METHODS",
    "LIVE_ALLOWED_SEQUENCER_HOSTS",
    "LIVE_ALLOWED_READ_HOSTS",
    "add_cli_arguments",
    "config_from_args",
    "validate_endpoint",
    "DEFAULT_MAX_SPEND_WEI",
]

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
DEFAULT_MAX_CONDITIONAL_HORIZON_S = 60
RECEIPT_MIN_INTERVAL = 0.1  # <= 10 receipt reads per second
HARD_MAX_RECEIPT_SECONDS = 120.0
DEFAULT_KILL_FILE = "~/rh/secrets/LIVE_STOP"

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
    }
)

_NONCE_ERR = re.compile(r"nonce too (low|high)|already known|replacement transaction|known transaction", re.I)
_COMPLIANCE_ERR = re.compile(r"compliance|sanction|blocked address|blacklist|not permitted|forbidden|denied", re.I)
_HEX_QTY = re.compile(r"^0x[0-9a-fA-F]+$")
_SAFE_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")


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


class RpcError(SubmitterError):
    def __init__(self, message: str, code: Optional[int] = None, kind: str = "rpc", data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.kind = kind
        self.data = data  # R20-LIVE-RUN: the JSON-RPC error.data (revert payload) for the runner's classifier


# ---------------------------------------------------------------------------
# Endpoint validation, clocks, transports
# ---------------------------------------------------------------------------
def validate_endpoint(url: str, allowed_hosts: frozenset, what: str) -> str:
    """https only, exact host allow-list, no userinfo, default port only. Returns the url."""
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
    if u.path not in ("", "/") or u.query or u.fragment:
        raise SendRefused(f"{what}: path/query not allowed")
    return url


class RealClock:
    def monotonic(self) -> float:
        return time.monotonic()

    def utc_epoch(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)


class SimClock:
    """Deterministic clock: sleep() advances virtual time instantly (tests)."""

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
    """JSON-RPC over a kept-alive requests.Session. Host allow-list is enforced in the constructor."""

    def __init__(self, url: str, allowed_hosts: frozenset, timeout: float = 5.0) -> None:
        self.url = validate_endpoint(url, allowed_hosts, "endpoint")
        self.timeout = timeout
        self._session = None

    def _new_session(self):
        import requests

        s = requests.Session()
        s.trust_env = False  # never pick up HTTP(S)_PROXY / NETRC / CA-bundle env overrides
        s.headers.update({"Content-Type": "application/json", "User-Agent": "rh-live-submitter/1.0"})
        return s

    def post(self, payload: Dict[str, Any]) -> TransportResult:
        if self._session is None:
            self._session = self._new_session()
        try:
            resp = self._session.post(self.url, data=json.dumps(payload), timeout=self.timeout, allow_redirects=False)
            try:
                body = resp.json()
            except ValueError:
                return TransportResult(resp.status_code, None, "invalid_json")
            return TransportResult(resp.status_code, body if isinstance(body, dict) else None, None)
        except Exception as ex:  # noqa: BLE001 -- report class only (messages may embed URLs)
            self._session = None
            return TransportResult(None, None, type(ex).__name__)

    def close(self) -> None:
        if self._session is not None:
            self._session.close()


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


class Reader:
    """Read-only JSON-RPC. Refuses any method not in READ_ONLY_METHODS."""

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

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise SendRefused(f"mode must be one of {MODES}")
        if not isinstance(self.max_spend_wei, int) or isinstance(self.max_spend_wei, bool) or self.max_spend_wei <= 0:
            raise SendRefused("max_spend_wei must be a positive int")
        validate_endpoint(self.sequencer_url, LIVE_ALLOWED_SEQUENCER_HOSTS, "sequencer")
        validate_endpoint(self.read_rpc_url, LIVE_ALLOWED_READ_HOSTS, "read rpc")


def add_cli_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("--mode", choices=MODES, default="refuse")
    p.add_argument(CLI_FLAG, action="store_true", dest="i_understand_this_sends_real_transactions")


def config_from_args(args: argparse.Namespace, out_dir: str, **kwargs: Any) -> SubmitterConfig:
    return SubmitterConfig(
        out_dir=out_dir,
        mode=args.mode,
        i_understand_this_sends_real_transactions=bool(getattr(args, "i_understand_this_sends_real_transactions", False)),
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


def _ensure_private_dir(path: str) -> str:
    path = os.path.abspath(os.path.expanduser(path))
    if os.path.islink(path):
        raise SendRefused("out_dir is a symlink")
    if not os.path.exists(path):
        os.makedirs(path, mode=0o700)
        os.chmod(path, 0o700)
    st = os.lstat(path)
    if not stat.S_ISDIR(st.st_mode):
        raise SendRefused("out_dir is not a directory")
    if hasattr(os, "getuid") and st.st_uid != os.getuid():
        raise SendRefused("out_dir is not owned by the current user")
    if stat.S_IMODE(st.st_mode) != 0o700:
        raise SendRefused("out_dir mode must be 0700 (fix it yourself)")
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
    ) -> None:
        self.cfg = cfg
        self.signer = signer
        self.governor = governor
        self.clock = clock or RealClock()
        self._env = os.environ if env is None else env  # read at call time, never cached
        self.out_dir = _ensure_private_dir(cfg.out_dir)
        self._send_transport = send_transport
        if self._send_transport is None and cfg.mode == "live":
            self._send_transport = HttpTransport(cfg.sequencer_url, LIVE_ALLOWED_SEQUENCER_HOSTS, cfg.http_timeout)
        if read_transport is None and cfg.mode in ("refuse", "live"):
            read_transport = HttpTransport(cfg.read_rpc_url, LIVE_ALLOWED_READ_HOSTS, cfg.http_timeout)
        self.reader: Optional[Reader] = Reader(read_transport) if read_transport is not None else None
        self.spent_upper = 0
        self.n_sent = 0
        self.halted: Optional[str] = None
        self.in_flight: Optional[Dict[str, Any]] = None
        self.sent: List[Dict[str, Any]] = []
        self._state_path = os.path.join(self.out_dir, "state.json")
        self._load_state()
        self._last_receipt_read: Optional[float] = None

    # ---- persistence (fail closed) ----
    def _load_state(self) -> None:
        if not os.path.lexists(self._state_path):
            return
        try:
            with open(self._state_path, "r", encoding="utf-8") as f:
                st = json.load(f)
            self.spent_upper = int(st["spent_upper_wei"])
            self.n_sent = int(st["n_sent"])
            self.halted = st.get("halted")
            self.in_flight = st.get("in_flight")
            self.sent = list(st.get("sent", []))
        except Exception:  # noqa: BLE001 -- corrupt state => refuse everything
            self.halted = "state_file_corrupt"
            return
        if self.in_flight and not self.halted:
            self.halted = "in_flight_unresolved_at_start"

    def _write_state(self) -> None:
        payload = {
            "spent_upper_wei": self.spent_upper,
            "n_sent": self.n_sent,
            "halted": self.halted,
            "in_flight": self.in_flight,
            "sent": self.sent,
        }
        tmp = self._state_path + ".tmp"
        if os.path.lexists(tmp):
            os.unlink(tmp)
        _write_private_file(tmp, json.dumps(payload, sort_keys=True), exclusive=True)
        os.replace(tmp, self._state_path)

    def _halt(self, reason: str) -> None:
        if self.halted is None:
            self.halted = reason
        try:
            self._write_state()
        except OSError:
            pass

    # ---- keys ----
    def _governor_live_trading(self) -> bool:
        g = self.governor
        c = getattr(g, "config", None)
        return bool(c is not None and c.live_trading_env_flag is True and c.live_trading_config_flag is True)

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
        return os.path.exists(os.path.expanduser(self.cfg.kill_file))

    def _check_kill(self, where: str) -> None:
        if self._kill_file_present():
            raise SendRefused(f"kill file present ({where})")

    # ---- THE ONLY BROADCAST PATH ----
    def _send_raw(self, raw: bytes, options: Optional[Dict[str, Any]] = None) -> SendOutcome:
        """Single choke point for broadcasting. Refuses unless every key is turned."""
        self._require_keys()
        if self._send_transport is None:
            raise SendRefused("no send transport")
        if options:
            if set(options) != {"timestampMax"} or type(options["timestampMax"]) is not int:
                raise SendRefused("conditional options may only contain an int timestampMax")
            method, params = "eth_sendRawTransactionConditional", ["0x" + raw.hex(), options]
        else:
            method, params = "eth_sendRawTransaction", ["0x" + raw.hex()]
        payload = {"jsonrpc": "2.0", "id": self.n_sent, "method": method, "params": params}
        res = self._send_transport.post(payload)
        body = res.body or {}
        err = body.get("error")
        result = body.get("result")
        return SendOutcome(
            res.http_status,
            result if isinstance(result, str) else None,
            {"code": err.get("code"), "message": str(err.get("message"))[:500]} if isinstance(err, dict) else None,
            res.error,
            method,
        )

    # ---- helpers ----
    def _validate_options(self, options: Optional[Dict[str, Any]]) -> None:
        if not options:
            return
        if set(options) != {"timestampMax"}:
            raise SendRefused("conditional options may only contain timestampMax (block-number conditions are L1 numbers)")
        ts = options["timestampMax"]
        if type(ts) is not int:
            raise SendRefused("timestampMax must be an int")
        now = self.clock.utc_epoch()
        if not (ts > now):
            raise SendRefused("timestampMax is already in the past")
        if not (ts <= now + self.cfg.max_conditional_horizon_s):
            raise SendRefused("timestampMax is too far in the future")

    def _reconcile_nonce(self, nonce: int) -> None:
        pending = _hex_int(self.reader.call("eth_getTransactionCount", [self.signer.address, "pending"]))
        if pending != nonce:
            self._halt("nonce_mismatch")
            raise NonceMismatch(f"pending nonce {pending} != caller nonce {nonce}")

    def _check_caps_and_charge(self, order_id: str, signed: SignedExecArb, live: bool) -> int:
        worst = signed.gas_limit * signed.max_fee_per_gas
        if worst <= 0:
            raise SendRefused("worst-case cost must be positive")
        if self.spent_upper + worst > self.cfg.max_spend_wei:
            raise SpendCapExceeded("session spend cap would be exceeded")
        g = self.governor
        if live and g is not None:
            gc = g.config
            if worst > gc.max_gas_wei_per_trade:
                raise SpendCapExceeded("worst-case cost exceeds Governor per-trade gas cap")
            used = g.state.daily_gas_wei_used + g.state.daily_gas_wei_reserved
            if used + worst > gc.max_gas_wei_per_day:
                raise SpendCapExceeded("worst-case cost exceeds Governor daily gas cap")
        if live:
            # charge-then-send: book + persist + reserve BEFORE the transport is called
            self.spent_upper += worst
            self.n_sent += 1
            self.in_flight = {
                "order_id": order_id,
                "tx_hash": signed.tx_hash,
                "nonce": signed.nonce,
                "worst_wei": worst,
            }
            if g is not None:
                # R20-LIVE-RUN: keep the target block / worst-case loss of a reservation the caller already
                # made for this order_id (reserve() replaces the whole entry; dropping worst_loss_usd would
                # silently zero this order's in-flight loss in the Governor's daily-loss gate).
                prev = g.state.pending_orders.get(order_id) or {}
                g.reserve(order_id, worst, prev.get("target_block"), worst_loss_usd=prev.get("worst_loss_usd"))
            self._write_state()
        return worst

    # ---- public API ----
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
        eoa_balance_wei: Optional[int] = None,
    ) -> SubmitResult:
        if self.halted:
            raise SubmitterHalted(f"submitter halted: {self.halted}")
        if not isinstance(order_id, str) or not _SAFE_ID.match(order_id):
            raise SendRefused("order_id must match [A-Za-z0-9_.:-]{1,80}")
        mode = self.cfg.mode
        live = mode == "live"
        if self.in_flight is not None:
            raise SendRefused("a transaction is already in flight (max 1)")
        if live:
            self._require_keys()  # before signing / charging anything
        self._validate_options(options)
        self._check_kill("before signing")
        if self.reader is not None:
            try:
                current_block = _hex_int(self.reader.call("eth_blockNumber"))
            except RpcError as ex:
                self._halt("read_error")
                raise SubmitterHalted(f"read failed: {ex}") from None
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
        )
        if mode == "dry_sign":
            return self._dry_sign_output(order_id, signed)

        # refuse / live: reconcile nonce (read-only), consult the Governor, then charge-then-send
        nonce_ok = False
        if self.reader is not None:
            try:
                self._reconcile_nonce(nonce)
            except RpcError as ex:
                self._halt("read_error")
                raise SubmitterHalted(f"read failed: {ex}") from None
            nonce_ok = True
        gov_allowed: Optional[bool] = None
        if self.governor is not None and order is not None:
            # R20-LIVE-RUN: forward the caller's fresh EOA balance (the Governor's balance floor fails closed
            # without it, so a configured min_eoa_balance_wei would otherwise block every live order).
            decision = self.governor.evaluate(order, order_id, eoa_balance_wei=eoa_balance_wei)
            gov_allowed = bool(decision.allowed)
        if live:
            if self.governor is None or order is None:
                raise SendRefused("live mode requires a Governor and an order to evaluate")
            if not gov_allowed:
                raise SendRefused("Governor did not allow this order")
        self._check_kill("before send")
        self._check_caps_and_charge(order_id, signed, live)
        try:
            outcome = self._send_raw(signed.raw, options)
        except SendRefused:
            if live:
                self._halt("send_refused_after_charge")  # charge stays booked: conservative, needs a human
            raise
        except Exception as ex:  # noqa: BLE001 -- ANY unexpected error halts, never retried
            self._halt("unexpected_error:" + type(ex).__name__)
            raise SubmitterHalted(f"unexpected error during send: {type(ex).__name__}") from None
        return self._handle_outcome(order_id, signed, outcome, gov_allowed, nonce_ok)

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
            return SubmitResult("live", order_id, signed.tx_hash, signed.nonce, True, None, gov_allowed, nonce_ok, outcome.method)
        reason = self._classify_failure(outcome, signed.tx_hash)
        # in_flight stays set (the tx may be on chain: ambiguous) and the state is persisted as halted
        self._halt(reason)
        raise SubmitterHalted(f"send failed: {reason}")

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
        name = f"signed_{signed.nonce}_{signed.tx_hash[2:12]}.json"
        path = os.path.join(self.out_dir, name)
        rec = {
            "mode": "dry_sign",
            "NOT_BROADCAST": True,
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
        return SubmitResult("dry_sign", order_id, signed.tx_hash, signed.nonce, False, path, None, False, "signed, not sent")

    # ---- receipts (read-only, rate limited) ----
    def poll_receipt(self, timeout_seconds: Optional[float] = None) -> Optional[Dict[str, Any]]:
        """Poll the in-flight tx's receipt (<= 10 reads/s, bounded). Returns the parsed receipt and clears the
        in-flight slot when found; None on timeout (in-flight stays set, a human/reconciler must resolve it)."""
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
                self.in_flight = None
                self._write_state()
                return parsed
            if self.clock.monotonic() >= deadline:
                return None
            self.clock.sleep(0.5)
