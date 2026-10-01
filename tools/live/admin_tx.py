#!/usr/bin/env python3
"""
tools/live/admin_tx.py -- R20-LIVE-RUN: shared plumbing for the two human-driven transaction tools
(deploy_executor.py, executor_admin.py).

It holds the pieces both tools need and that must stay IDENTICAL between them:

  * ``RawSender`` -- the ONLY broadcast point of those tools. The broadcast RPC method name appears in this file
    inside ``RawSender._send_raw`` and nowhere else (an AST test enforces it, comments included; the conditional
    variant is not used at all). ``_send_raw`` refuses unless ALL of these hold at the moment of the call:
        1. the tool was invoked with --send
        2. environment variable RH_LIVE_ARMED=1
        3. the CLI flag --i-understand-this-sends-real-transactions was passed
    and it only ever talks to a transport whose host is on the sequencer allow-list (https, exact host).
  * ``InstanceLock`` -- one tool process per out-dir (flock); ``RawSender`` also owns the kill-file check of the
    tools that must honour it (deploy, withdraw; NOT set-paused, the emergency brake).
  * ``fee_plan`` / ``predict_contract_address`` / ``wait_receipt`` / ``build_read_chain`` helpers.

No key handling here: the restricted signers (``DeploySigner`` / ``AdminSigner``) live in their own tool files
and each signs exactly ONE transaction shape. There is no generic ``sign(tx)`` anywhere.
"""
from __future__ import annotations

import fcntl
import math
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import rlp  # noqa: E402
from eth_utils import keccak, to_checksum_address  # noqa: E402

from tools.live import live_submitter as ls  # noqa: E402
from tools.live.governor import kill_file_present  # noqa: E402
from tools.live.live_rpc import BudgetedTransport, ChainReader  # noqa: E402

CHAIN_ID = 4663
ARMED_ENV_VAR = ls.ARMED_ENV_VAR
CLI_FLAG = ls.CLI_FLAG
DEFAULT_MAX_READ_CALLS = 60
# fee ceilings the tools refuse to exceed (same ceiling as the executeArb signer's placeholder default: 1 gwei)
MAX_FEE_PER_GAS_WEI = 1 * 10**9
DEFAULT_FEE_MULTIPLIER = 2.0
RECEIPT_INTERVAL_S = 1.0  # <= 1 receipt read per second
DEFAULT_RECEIPT_TIMEOUT_S = 120.0
HARD_MAX_RECEIPT_TIMEOUT_S = 600.0


class AdminTxError(Exception):
    """A tool refused (bad input, failed pre-check, missing key). Nothing was sent unless the message says so."""


class SendFailed(AdminTxError):
    """The broadcast call itself failed or returned something unexpected: the tx MAY be on chain (ambiguous)."""


def predict_contract_address(sender: str, nonce: int) -> str:
    """CREATE address: keccak256(rlp([sender, nonce]))[12:], EIP-55 checksummed."""
    s = bytes.fromhex(sender[2:])
    if len(s) != 20 or type(nonce) is not int or nonce < 0:
        raise AdminTxError("bad sender/nonce for address prediction")
    return to_checksum_address("0x" + keccak(rlp.encode([s, nonce]))[12:].hex())


@dataclass(frozen=True)
class FeePlan:
    gas_price_wei: int
    max_fee_per_gas: int
    gas_limit: int
    worst_case_wei: int


def fee_plan(gas_price_wei: int, gas_estimate: int, *, gas_multiplier: float, gas_cap: int,
             fee_multiplier: float = DEFAULT_FEE_MULTIPLIER, max_fee_cap: int = MAX_FEE_PER_GAS_WEI) -> FeePlan:
    """gas_limit = ceil(estimate x gas_multiplier); REFUSES (does not truncate) above `gas_cap`: a truncated gas
    limit would burn gas on an out-of-gas deployment. maxFeePerGas = ceil(gas price x fee_multiplier), refused
    above `max_fee_cap`."""
    if gas_estimate <= 0 or gas_price_wei <= 0:
        raise AdminTxError("gas estimate and gas price must be positive")
    if not (isinstance(fee_multiplier, (int, float)) and not isinstance(fee_multiplier, bool) and math.isfinite(fee_multiplier)
            and fee_multiplier >= 1.0):
        raise AdminTxError("fee multiplier must be a finite number >= 1.0 (a lower one under-prices the fee)")
    gas_limit = math.ceil(gas_estimate * gas_multiplier)
    if gas_limit > gas_cap:
        raise AdminTxError(f"gas limit {gas_limit} (estimate {gas_estimate} x {gas_multiplier}) exceeds the hard cap {gas_cap}")
    max_fee = max(1, math.ceil(gas_price_wei * fee_multiplier))
    if max_fee > max_fee_cap:
        raise AdminTxError(f"maxFeePerGas {max_fee} exceeds the ceiling {max_fee_cap}")
    return FeePlan(gas_price_wei, max_fee, gas_limit, gas_limit * max_fee)


def build_read_chain(read_transport: Any, read_rpc_url: str, max_calls: int) -> tuple:
    """(BudgetedTransport, ChainReader) over an allow-listed read endpoint."""
    ls.validate_endpoint(read_rpc_url, ls.LIVE_ALLOWED_READ_HOSTS, "read rpc")
    if read_transport is None:
        read_transport = ls.HttpTransport(read_rpc_url, ls.LIVE_ALLOWED_READ_HOSTS)
    budget = BudgetedTransport(read_transport, max_calls)
    return budget, ChainReader(ls.Reader(budget))


def wait_receipt(chain: ChainReader, tx_hash: str, clock: Any, timeout_s: float) -> Optional[Dict[str, Any]]:
    """Polls eth_getTransactionReceipt at most once per RECEIPT_INTERVAL_S, up to `timeout_s` (hard-capped)."""
    limit = min(max(timeout_s, 0.0), HARD_MAX_RECEIPT_TIMEOUT_S)
    deadline = clock.monotonic() + limit
    while True:
        try:
            rc = chain.reader.call("eth_getTransactionReceipt", [tx_hash])
        except ls.RpcError:
            rc = None
        if isinstance(rc, dict):
            return rc
        if clock.monotonic() >= deadline:
            return None
        clock.sleep(RECEIPT_INTERVAL_S)


class InstanceLock:
    """Exclusive, non-blocking flock on ``<dir>/.instance.lock``: a second tool process on the same out-dir is
    refused (two senders would race on the nonce and on the record files). Released on exit / process death."""

    def __init__(self, directory: Path) -> None:
        self._path = str(Path(directory) / ".instance.lock")
        self._fd = -1

    def __enter__(self) -> "InstanceLock":
        fd = os.open(self._path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            raise AdminTxError(f"another deploy/admin process holds {self._path}: one at a time per out-dir") from None
        self._fd = fd
        return self

    def __exit__(self, *exc: Any) -> None:
        if self._fd != -1:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
            finally:
                os.close(self._fd)
                self._fd = -1


class RawSender:
    """Broadcasts one already-signed raw transaction. See the module docstring for the three keys."""

    def __init__(
        self,
        transport: Any,
        *,
        send: bool,
        i_understand: bool,
        env: Optional[Mapping[str, str]] = None,
        sequencer_url: str = ls.SEQUENCER_URL,
        kill_file: Optional[str] = None,
    ) -> None:
        ls.validate_endpoint(sequencer_url, ls.LIVE_ALLOWED_SEQUENCER_HOSTS, "sequencer")
        if transport is None and send:
            # the CLI never injects a transport: with --send the real one is built here (allow-listed host only)
            transport = ls.HttpTransport(sequencer_url, ls.LIVE_ALLOWED_SEQUENCER_HOSTS)
        self._transport = transport
        self._has_transport = transport is not None
        self._kill_file = kill_file  # None: the kill file is not consulted (set-paused)
        self._send = bool(send)
        self._i_understand = bool(i_understand)
        self._env = os.environ if env is None else env  # read at call time, never cached
        self._sequencer_url = sequencer_url
        self._n = 0

    def refusal_reasons(self) -> list:
        reasons = []
        if self._send is not True:
            reasons.append("--send was not given")
        if self._env.get(ARMED_ENV_VAR) != "1":
            reasons.append(f"environment variable {ARMED_ENV_VAR}=1 is not set")
        if self._i_understand is not True:
            reasons.append(f"missing {CLI_FLAG}")
        return reasons

    def require_keys(self) -> None:
        reasons = self.refusal_reasons()
        if reasons:
            raise AdminTxError("broadcast refused: " + "; ".join(reasons))

    def require_transport(self) -> None:
        """Called BEFORE anything is signed or recorded: a --send that cannot broadcast must fail up front."""
        if not self._has_transport:
            raise AdminTxError("no send transport: refusing before anything is signed or recorded")

    def check_kill(self) -> None:
        """Fail-closed kill-file test (the shared `kill_file_present`); a no-op when this tool does not honour it."""
        if self._kill_file is not None and kill_file_present(self._kill_file):
            raise AdminTxError(f"kill file present or unreadable ({self._kill_file}): refusing")

    def send(self, raw: bytes) -> str:
        """Public entry: broadcasts through `_send_raw` (the only function that names the broadcast method)."""
        return self._send_raw(raw)

    # ---- THE ONLY BROADCAST PATH of the admin tools ----
    def _send_raw(self, raw: bytes) -> str:
        """Single choke point. Re-checks every key, posts eth_sendRawTransaction, returns the node's tx hash."""
        self.require_keys()
        if self._transport is None:
            raise AdminTxError("no send transport")
        self.check_kill()
        self._n += 1
        payload = {"jsonrpc": "2.0", "id": self._n, "method": "eth_sendRawTransaction", "params": ["0x" + raw.hex()]}
        res = self._transport.post(payload)
        body = res.body or {}
        if res.error or body.get("error") is not None or not isinstance(body.get("result"), str):
            err = body.get("error")
            msg = str(err.get("message"))[:200] if isinstance(err, dict) else (res.error or "unexpected response")
            raise SendFailed(f"send failed ({msg}); the transaction may or may not be on chain -- check before retrying")
        return body["result"].lower()
