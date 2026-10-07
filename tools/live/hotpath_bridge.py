#!/usr/bin/env python3
"""tools/live/hotpath_bridge.py -- Python Hotpath Bridge for rh-hotpath.

Controls rh-hotpath over Unix Domain Socket per CTL_INTERFACE_v0.3 (398d5aa).
Acts as the single authoritative controller for risk gates & accounting (Governor).
Does NOT sign, send, or submit transactions on chain.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from decimal import Decimal
import json
import logging
import os
from pathlib import Path
import re
import select
import socket
import sys
import threading
import time
from typing import Any, Dict, List, Mapping, Optional, Tuple
from urllib import request as url_request
from urllib.error import URLError
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.live.governor import (
    DEFAULT_RESERVATION_TTL_SECONDS,
    Governor,
    GovernorConfig,
    GovernorDecision,
    WETH_ADDR,
    add_governor_cli_arguments,
    build_governor_from_cli_args,
    kill_file_present,
    read_live_trading_env_flag,
)
from tools.live.limits import DEFAULT_LIMITS_PATH, LimitsError, load_live_limits
from tools.live.receipt_ledger import (
    STATE_SETTLED,
    ReceiptError,
    ReceiptLedger,
    SettleResult,
    normalize_receipt,
    parse_arb_executed,
    parse_arb_skipped,
)
from tools.live.live_runner import settle_order_receipt

log = logging.getLogger("tools.live.hotpath_bridge")

STABLE_USD = 1.0
HEARTBEAT_TIMEOUT_S = 3.0
RECEIPT_POLL_TIMEOUT_S = 30.0
DEFAULT_DRAIN_TIMEOUT_S = 120.0
MAX_LEASE_ORDERS = 3
MAX_LEASE_SPEND_WEI = 6_000_000_000_000_000  # 6e15 wei
DEFAULT_LEASE_TTL_S = 60.0
DEFAULT_ETH_USD = 2000.0
DEFAULT_MAX_SPEND_WEI = 10**15  # 1e15 wei, aligns with live_runner default
DEFAULT_STARTUP_RECONCILE_TIMEOUT_S = 120.0


_HEX20_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
_DECIMAL_INT_RE = re.compile(r"^[+-]?[0-9]+$")
ERC20_TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"


def validate_token_deltas(
    deltas: Any, executor_address: Optional[str]
) -> Tuple[bool, Optional[str], Dict[str, int]]:
    """Strictly validates v0.3 token_deltas structure.

    Structure: List[Dict]: [{"token": "0x...", "holder": "0x...(executor_address)", "amount": "<decimal signed string>"}]
    Returns (ok, error_reason, dict_of_token_to_amount).
    """
    if not isinstance(deltas, list):
        return False, "TOKEN_DELTAS_NOT_LIST", {}

    parsed: Dict[str, int] = {}
    exec_lower = (executor_address or "").lower()

    for item in deltas:
        if not isinstance(item, dict):
            return False, "TOKEN_DELTAS_ITEM_NOT_DICT", {}
        if "token" not in item or "holder" not in item or "amount" not in item:
            return False, "TOKEN_DELTAS_MISSING_REQUIRED_KEYS", {}

        token = item["token"]
        holder = item["holder"]
        amount = item["amount"]

        if not isinstance(token, str) or not _HEX20_RE.match(token):
            return False, f"TOKEN_DELTAS_INVALID_TOKEN_HEX:{token}", {}

        if not isinstance(holder, str) or not _HEX20_RE.match(holder):
            return False, f"TOKEN_DELTAS_INVALID_HOLDER_HEX:{holder}", {}

        if not exec_lower or holder.lower() != exec_lower:
            return False, f"TOKEN_DELTAS_HOLDER_MISMATCH:{holder}", {}

        if not isinstance(amount, str) or not _DECIMAL_INT_RE.match(amount.strip()):
            return False, f"TOKEN_DELTAS_AMOUNT_NOT_DECIMAL_STRING:{amount}", {}

        try:
            val = int(amount.strip(), 10)
        except Exception:
            return False, f"TOKEN_DELTAS_AMOUNT_CONVERSION_ERROR:{amount}", {}

        tok_lower = token.lower()
        parsed[tok_lower] = parsed.get(tok_lower, 0) + val

    return True, None, parsed


def compute_receipt_token_deltas(
    raw_receipt: Mapping[str, Any], executor_address: Optional[str]
) -> Dict[str, int]:
    deltas: Dict[str, int] = {}
    if not executor_address:
        return deltas
    exec_lower = executor_address.lower()
    logs = raw_receipt.get("logs") or []

    has_transfers = False
    for lg in logs:
        topics = lg.get("topics") or []
        if not topics or str(topics[0]).lower() != ERC20_TRANSFER_TOPIC:
            continue
        if len(topics) < 3:
            continue
        token = str(lg.get("address", "")).lower()
        if not token:
            continue
        from_acc = "0x" + str(topics[1])[-40:].lower()
        to_acc = "0x" + str(topics[2])[-40:].lower()
        data_str = str(lg.get("data", "0x0"))
        try:
            val = int(data_str, 16) if str(data_str).startswith("0x") else int(data_str)
        except Exception:
            val = 0

        if to_acc == exec_lower:
            deltas[token] = deltas.get(token, 0) + val
            has_transfers = True
        if from_acc == exec_lower:
            deltas[token] = deltas.get(token, 0) - val
            has_transfers = True

    if not has_transfers:
        executed_events = parse_arb_executed(tuple(logs), executor_address)
        for ev in executed_events:
            tok = str(ev.get("tokenQuote", "")).lower()
            profit = int(ev.get("realizedProfit", 0))
            if tok and profit != 0:
                deltas[tok] = deltas.get(tok, 0) + profit

    return {k: v for k, v in deltas.items() if v != 0}


class DummyShadowOrder:
    """Minimal ShadowOrderLike struct for evaluate() checks."""

    def __init__(self, gas_wei: int, worst_loss_usd: float = 0.0) -> None:
        self.flashloan_amount_wei = 0
        self.flashloan_asset = WETH_ADDR
        self.gas_estimate_units = 1
        self.gas_price_wei = int(gas_wei)
        self.gas_cost_usd = float(worst_loss_usd)


class ReadRpcClient:
    """Minimal read-only JSON-RPC client."""

    def __init__(self, rpc_url: str, timeout_s: float = 5.0) -> None:
        self.rpc_url = rpc_url
        self.timeout_s = timeout_s
        self._req_id = 0

    def _call(self, method: str, params: List[Any]) -> Any:
        self._req_id += 1
        payload = json.dumps(
            {"jsonrpc": "2.0", "id": self._req_id, "method": method, "params": params}
        ).encode("utf-8")
        req = url_request.Request(
            self.rpc_url,
            data=payload,
            headers={"Content-Type": "application/json", "User-Agent": "hotpath-bridge/0.3"},
        )
        try:
            with url_request.urlopen(req, timeout=self.timeout_s) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if "error" in data:
                    raise RuntimeError(f"RPC error: {data['error']}")
                return data.get("result")
        except URLError as exc:
            raise RuntimeError(f"RPC request failed: {exc}") from exc

    def get_nonce(self, address: str, block: str = "pending") -> int:
        res = self._call("eth_getTransactionCount", [address, block])
        if res is None:
            raise RuntimeError("RPC returned null for getTransactionCount")
        return int(res, 16) if isinstance(res, str) else int(res)

    def get_balance(self, address: str, block: str = "latest") -> int:
        res = self._call("eth_getBalance", [address, block])
        if isinstance(res, bool):
            raise RuntimeError("RPC returned invalid balance")
        try:
            balance = int(res, 16) if isinstance(res, str) else int(res)
        except (TypeError, ValueError) as exc:
            raise RuntimeError("RPC returned invalid balance") from exc
        if balance < 0:
            raise RuntimeError("RPC returned negative balance")
        return balance

    def get_receipt(self, tx_hash: str) -> Optional[Dict[str, Any]]:
        return self._call("eth_getTransactionReceipt", [tx_hash])


MOCK_LIVE_BANNER = (
    "================================================================================\n"
    "                      MOCK-LIVE TEST MODE (loopback only)                       \n"
    "================================================================================"
)


def is_under_forbidden_path(path: Any, forbidden_root: str = "/home/ubuntu/rh") -> bool:
    """Check if path or its realpath target is under forbidden_root.

    Protects against symlink escapes by resolving realpath as well as raw path.
    """
    if path is None or not str(path).strip():
        return False
    path_str = str(path).strip()
    try:
        p_abs = os.path.abspath(os.path.expanduser(path_str))
        p_real = os.path.realpath(p_abs)
    except Exception:
        return False

    f_abs = os.path.abspath(os.path.expanduser(forbidden_root))
    f_real = os.path.realpath(f_abs)
    roots = [f_abs]
    if f_real not in roots:
        roots.append(f_real)

    for r in roots:
        r_clean = r.rstrip(os.sep)
        for p in (p_abs, p_real):
            p_clean = p.rstrip(os.sep)
            if p_clean == r_clean or p_clean.startswith(r_clean + os.sep):
                return True
    return False


def is_loopback_rpc_url(rpc_url: Optional[str]) -> bool:
    """Check if RPC URL hostname is strictly 127.0.0.1 or localhost."""
    if not rpc_url or not str(rpc_url).strip():
        return False
    raw = str(rpc_url).strip()
    to_parse = raw if "://" in raw else f"//{raw}"
    try:
        parsed = urlparse(to_parse)
        host = (parsed.hostname or "").lower()
        return host in ("127.0.0.1", "localhost")
    except Exception:
        return False


def validate_mock_live_safety(cfg: BridgeConfig, gov: Optional[Governor] = None) -> None:
    """Validate safety invariants when --accept-mock-live is enabled.

    Must fail-closed and exit non-zero if:
    1. --state-dir, --out-dir, --ctl-sock, or Governor state/audit/kill are under /home/ubuntu/rh
    2. --read-rpc-url is not loopback (127.0.0.1 or localhost)
    3. --limits-file is under /home/ubuntu/rh/secrets/
    """
    forbidden_rh = "/home/ubuntu/rh"
    paths_to_check: List[Tuple[str, Any]] = [
        ("--ctl-sock", cfg.ctl_sock),
        ("--out-dir", cfg.out_dir),
    ]
    if cfg.state_dir is not None:
        paths_to_check.append(("--state-dir", cfg.state_dir))

    if gov is not None:
        paths_to_check.extend([
            ("governor.state_file", gov.config.state_file),
            ("governor.audit_log_path", gov.config.audit_log_path),
            ("governor.kill_switch_file", gov.config.kill_switch_file),
        ])

    for name, p in paths_to_check:
        if p is not None and is_under_forbidden_path(p, forbidden_rh):
            sys.stderr.write(
                f"FATAL: [mock-live safety check] {name} ({p}) is under {forbidden_rh}\n"
            )
            sys.exit(1)

    if not is_loopback_rpc_url(cfg.read_rpc_url):
        sys.stderr.write(
            f"FATAL: [mock-live safety check] --read-rpc-url host must be 127.0.0.1 or localhost (got: {cfg.read_rpc_url})\n"
        )
        sys.exit(1)

    forbidden_secrets = "/home/ubuntu/rh/secrets"
    if cfg.limits_file is not None and is_under_forbidden_path(cfg.limits_file, forbidden_secrets):
        sys.stderr.write(
            f"FATAL: [mock-live safety check] --limits-file ({cfg.limits_file}) is under {forbidden_secrets}\n"
        )
        sys.exit(1)


@dataclass
class BridgeConfig:
    ctl_sock: Path
    out_dir: Path
    state_dir: Optional[Path] = None
    limits_file: Path = DEFAULT_LIMITS_PATH
    read_rpc_url: Optional[str] = None
    grant_leases: bool = False
    stage: Optional[str] = None
    eth_usd: float = DEFAULT_ETH_USD
    poll_interval_s: float = 0.1
    receipt_timeout_s: float = RECEIPT_POLL_TIMEOUT_S
    heartbeat_timeout_s: float = HEARTBEAT_TIMEOUT_S
    listen: bool = False
    executor_address: Optional[str] = None
    max_spend_wei: Optional[int] = DEFAULT_MAX_SPEND_WEI
    max_gas_wei_per_order: Optional[int] = None
    accept_mock_live: bool = False
    drain_timeout_s: float = DEFAULT_DRAIN_TIMEOUT_S
    startup_reconcile_timeout_s: float = DEFAULT_STARTUP_RECONCILE_TIMEOUT_S


class HotpathBridge:
    def __init__(
        self,
        config: BridgeConfig,
        governor: Governor,
        rpc_client: Optional[Any] = None,
        clock: Optional[Any] = None,
        monotonic: Optional[Any] = None,
    ) -> None:
        self.cfg = config
        self.gov = governor
        self.rpc = rpc_client
        self.clock = clock or time.time
        self.monotonic = monotonic or time.monotonic

        if self.cfg.accept_mock_live:
            validate_mock_live_safety(self.cfg, self.gov)

        self.out_dir = Path(config.out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.events_path = self.out_dir / "bridge_events.jsonl"
        self.journal_path = self.out_dir / "runner_orders.jsonl"

        if self.cfg.accept_mock_live:
            print(MOCK_LIVE_BANNER)
            self.log_event("MOCK_LIVE_ENABLED")

        self.executor_address = config.executor_address.lower() if config.executor_address else None
        self._sent_orders: Dict[str, Dict[str, Any]] = {}
        ledger_dir = (Path(self.cfg.state_dir) if self.cfg.state_dir else self.out_dir) / "ledger"
        self.ledger = ReceiptLedger(
            ledger_dir,
            self.gov,
            executor_address=self.executor_address,
            clock=self.clock,
        )
        self.settle_ledger = self.ledger

        self.seq = 0
        self.rx_seq = 0
        self.last_rx_from_rust: float = self.clock()
        self.last_rx_time: float = self.last_rx_from_rust
        self.rust_silent: bool = False
        self.last_heartbeat_time: float = 0.0

        self.rust_hello: Optional[Dict[str, Any]] = None
        self.active_lease: Optional[Dict[str, Any]] = None
        self.in_flight_order_id: Optional[str] = None
        self.halted: bool = False
        self.halt_reason: Optional[str] = None
        self.disconnected: bool = False
        self.stop_requested: bool = False

        self.draining: bool = False
        self.drain_start_time: Optional[float] = None
        self.startup_reconciled: bool = False
        self.startup_reconcile_start_time: Optional[float] = None
        self.unacked_processed: bool = False
        self._drain_alerted_unbroadcast: Set[str] = set()
        self.initial_unsettled_oids: Set[str] = {
            oid for oid, e in self.ledger._entries.items()
            if e.state != STATE_SETTLED
        }

        self._lease_counter = 0
        self._sock: Optional[socket.socket] = None
        self._conn: Optional[socket.socket] = None
        self._rx_buffer = ""

    # -- Persistence & Logging --

    def _append_jsonl(self, path: Path, record: Dict[str, Any]) -> None:
        line = json.dumps(record, separators=(",", ":"), default=str) + "\n"
        with open(path, "a", encoding="utf-8") as f:
            f.write(line)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass

    def log_event(self, kind: str, **kw: Any) -> None:
        rec = {"ts": self.clock(), "kind": kind, **kw}
        self._append_jsonl(self.events_path, rec)

    def log_journal(self, order_id: str, outcome: str, **kw: Any) -> None:
        rec = {"ts": self.clock(), "order_id": order_id, "outcome": outcome, **kw}
        self._append_journal(self.journal_path, rec) if hasattr(self, "_append_journal") else self._append_jsonl(self.journal_path, rec)

    # -- Transport Message Sending --

    def _next_seq(self) -> int:
        self.seq += 1
        return self.seq

    def send_msg(self, msg_type: str, **payload: Any) -> Dict[str, Any]:
        msg = {
            "type": msg_type,
            "seq": self._next_seq(),
            "ts_ms": int(self.clock() * 1000),
            **payload,
        }
        line = json.dumps(msg, separators=(",", ":"), default=str) + "\n"
        if self.disconnected or self._conn is None:
            return msg
        self.log_event("MSG_TX", msg_type=msg_type, msg=msg)
        try:
            self._conn.sendall(line.encode("utf-8"))
        except Exception as exc:
            self.disconnected = True
            conn = self._conn
            self._conn = None
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
            self.log_event("SEND_ERROR", error=str(exc))
            self.halt("SOCKET_SEND_ERROR")
        return msg

    # -- Risk & Governor Evaluation --

    def is_governor_ok(self) -> bool:
        """Evaluate if Governor allows continuing operations.

        Checks: consecutive failures, daily loss, cumulative loss, daily gas, kill file, live flags.
        """
        gov = self.gov
        # 1. Kill file
        kill_file = Path(gov.config.kill_switch_file)
        if kill_file_present(kill_file):
            return False

        # 2. Live trading flags
        if not read_live_trading_env_flag():
            return False
        if not gov.config.live_trading_config_flag:
            return False

        # 3. Consecutive failures
        if gov.state.consecutive_failures >= gov.config.max_consecutive_failures:
            return False

        # 4. Daily loss cap
        if gov.state.daily_loss_usd >= gov.config.max_loss_usd_per_day:
            return False

        # 5. Total stop loss
        if gov.state.cumulative_loss_from_baseline_usd >= gov.config.total_stop_loss_usd:
            return False

        # 6. Daily gas cap
        projected = gov.state.daily_gas_wei_used + gov.state.daily_gas_wei_reserved
        if projected > gov.config.max_gas_wei_per_day:
            return False

        # 7. Max orders total (if configured)
        if gov.config.max_orders_total is not None:
            if gov.state.orders_total >= gov.config.max_orders_total:
                return False

        return True

    def check_live_keys(self) -> Tuple[bool, str]:
        """Check all 4 live keys required to grant leases."""
        if not self.cfg.grant_leases:
            return False, "GRANT_LEASES_FLAG_NOT_SET"
        if not read_live_trading_env_flag():
            return False, "LIVE_TRADING_ENV_FALSE"
        if not self.gov.config.live_trading_config_flag:
            return False, "LIVE_TRADING_CONFIG_FALSE"
        if kill_file_present(self.gov.config.kill_switch_file):
            return False, "KILL_FILE_PRESENT"
        if self.rust_silent:
            return False, "RUST_SILENT"
        if self.rust_hello is None:
            return False, "RUST_HELLO_NOT_RECEIVED"
        if not self.rust_hello.get("state_flock_held"):
            return False, "STATE_FLOCK_NOT_HELD"
        if self.rust_hello.get("armed") not in (True, 1):
            return False, "RUST_NOT_ARMED"
        mode = self.rust_hello.get("mode")
        if self.cfg.accept_mock_live:
            if mode == "live":
                return False, "live_mode_rejected_in_mock_live"
            if mode != "mock-live":
                return False, "RUST_MODE_NOT_MOCK_LIVE"
        else:
            if mode == "mock-live":
                return False, "mock_live_not_accepted"
            if mode != "live":
                return False, "RUST_MODE_NOT_LIVE"
        ver = self.rust_hello.get("version")
        if ver is None or str(ver).strip() != "0.3":
            return False, "UNSUPPORTED_VERSION"
        return True, "OK"

    # -- Lifecycle Step 6: Startup Reconciliation --

    def startup_reconcile(self) -> None:
        """Entry point for startup reconciliation; calls startup_reconcile_step()."""
        self.startup_reconcile_step()

    def startup_reconcile_step(self) -> None:
        """Re-entrant startup reconcile: settle in-flight orders via receipts until all settled or timeout.

        Fail-closed: startup_reconciled remains False as long as any unsettled order with tx_hash exists.
        """
        if self.startup_reconciled:
            return

        stale_leases = [
            oid
            for oid in list(self.gov.state.pending_orders.keys())
            if oid.startswith("lease:") and oid not in self.ledger._entries
        ]
        for oid in stale_leases:
            released = self.gov.release_reservation(oid)
            self.log_event("STARTUP_RELEASE_STALE_LEASE", order_id=oid, released=released)

        unsettled_with_tx = [
            e for e in list(self.ledger._entries.values())
            if e.state != STATE_SETTLED and e.tx_hash
        ]

        if not unsettled_with_tx:
            self.startup_reconciled = True
            self.log_event("STARTUP_INDEPENDENT_RECONCILE_COMPLETE")
            return

        if self.rpc is None:
            self.log_event("STARTUP_NO_RPC_WITH_UNSETTLED", count=len(unsettled_with_tx))
            self.halt("STARTUP_NO_RPC_WITH_UNSETTLED")
            return

        if self.startup_reconcile_start_time is None:
            self.startup_reconcile_start_time = self.monotonic()
            self.log_event("STARTUP_INDEPENDENT_RECONCILE_START", count=len(unsettled_with_tx))

        now = self.monotonic()
        elapsed = now - self.startup_reconcile_start_time
        timeout = elapsed >= self.cfg.startup_reconcile_timeout_s

        if not timeout:
            for entry in list(unsettled_with_tx):
                order_id = entry.order_id
                tx_hash = entry.tx_hash
                try:
                    raw_receipt = self.rpc.get_receipt(tx_hash)
                    if raw_receipt is not None:
                        sr = settle_order_receipt(self.ledger, raw_receipt, eth_usd=self.cfg.eth_usd)
                        self.log_journal(order_id, "settled", result=sr.result, gas_wei=sr.gas_wei, gross_usd=sr.gross_usd, pnl_usd=sr.pnl_usd)
                        self.log_event("STARTUP_ORDER_SETTLED_FROM_RECEIPT", order_id=order_id, tx_hash=tx_hash, result=sr.result)
                except Exception as exc:
                    self.log_event("STARTUP_ORDER_RECEIPT_ERROR", order_id=order_id, error=str(exc))
                    self.halt(f"STARTUP_ORDER_RECEIPT_ERROR: {exc}")
                    return

            remaining = [
                e for e in list(self.ledger._entries.values())
                if e.state != STATE_SETTLED and e.tx_hash
            ]
            if not remaining:
                self.startup_reconciled = True
                self.log_event("STARTUP_INDEPENDENT_RECONCILE_COMPLETE")
        else:
            # Timeout: final receipt poll first
            for entry in list(unsettled_with_tx):
                order_id = entry.order_id
                tx_hash = entry.tx_hash
                try:
                    raw_receipt = self.rpc.get_receipt(tx_hash)
                    if raw_receipt is not None:
                        sr = settle_order_receipt(self.ledger, raw_receipt, eth_usd=self.cfg.eth_usd)
                        self.log_journal(order_id, "settled", result=sr.result, gas_wei=sr.gas_wei, gross_usd=sr.gross_usd, pnl_usd=sr.pnl_usd)
                        self.log_event("STARTUP_ORDER_SETTLED_FROM_RECEIPT", order_id=order_id, tx_hash=tx_hash, result=sr.result)
                except Exception as exc:
                    self.log_event("STARTUP_ORDER_RECEIPT_ERROR", order_id=order_id, error=str(exc))
                    self.halt(f"STARTUP_ORDER_RECEIPT_ERROR: {exc}")
                    return

            still_unsettled = [
                e for e in list(self.ledger._entries.values())
                if e.state != STATE_SETTLED and e.tx_hash
            ]
            for e in still_unsettled:
                sr = self.ledger.settle_expired_unknown(e.order_id)
                self.log_journal(
                    e.order_id,
                    "settled",
                    result="expired_unknown",
                    gas_wei=0,
                    gross_usd=0.0,
                    pnl_usd=0.0,
                )
                self.log_event(
                    "ALERT",
                    alert="STARTUP_RECONCILE_TIMEOUT_EXPIRED_UNKNOWN",
                    order_id=e.order_id,
                    tx_hash=e.tx_hash,
                )
                if hasattr(self.ledger, "_commit"):
                    try:
                        self.ledger._commit("alert", order_id=e.order_id, kind="STARTUP_RECONCILE_TIMEOUT_EXPIRED_UNKNOWN")
                    except Exception:
                        pass
            self.startup_reconciled = True
            self.log_event("STARTUP_INDEPENDENT_RECONCILE_COMPLETE")

    def reconcile_open_orders(self, open_orders: List[Dict[str, Any]]) -> None:
        """Settle open orders reported by Rust hello before granting any lease and detect mismatches."""
        rust_oids = {oo.get("order_id") for oo in open_orders if oo.get("order_id")}

        # Check mismatches:
        # 1. Orders present in ledger at startup but missing from Rust hello (excluding already settled)
        for oid in sorted(self.initial_unsettled_oids):
            entry = self.ledger.get(oid)
            if entry is not None and entry.get("state") == STATE_SETTLED:
                continue
            if oid not in rust_oids:
                self.log_event("RECONCILE_MISMATCH", side="ledger_extra", order_id=oid)

        # 2. Orders reported by Rust hello but missing from ledger
        for oo in open_orders:
            order_id = oo.get("order_id")
            if not order_id:
                continue
            if order_id not in self.ledger._entries:
                self.log_event("RECONCILE_MISMATCH", side="rust_extra", order_id=order_id)

        if not open_orders:
            return
        self.log_event("RECONCILE_OPEN_ORDERS_START", count=len(open_orders))
        for oo in open_orders:
            order_id = oo.get("order_id")
            tx_hash = oo.get("tx_hash")
            if not order_id:
                continue

            entry = self.ledger.get(order_id)
            if entry is not None and entry.get("state") == STATE_SETTLED:
                continue

            # Ensure order is in ledger if historical/unregistered
            if order_id not in self.ledger._entries:
                if self.cfg.max_spend_wei is None or self.cfg.max_spend_wei <= 0:
                    self.log_event("RECONCILE_FAILED_MISSING_CONFIG", reason="MISSING_MAX_SPEND_WEI", order_id=order_id)
                    self.halt("MISSING_MAX_SPEND_WEI")
                    raise RuntimeError(f"Cannot reconcile unknown open order {order_id}: max_spend_wei missing from bridge config")

                lease_max_gas = self.cfg.max_gas_wei_per_order or self.gov.config.max_gas_wei_per_trade
                conservative_cap = max(int(lease_max_gas), int(self.cfg.max_spend_wei))

                if order_id in self.gov.state.pending_orders and self.gov.state.pending_orders[order_id].get("gas_wei_estimate") is not None:
                    worst_wei = self.gov.state.pending_orders[order_id]["gas_wei_estimate"]
                else:
                    self.log_event("OPEN_ORDER_UNKNOWN_TO_LEDGER", order_id=order_id)
                    worst_wei = conservative_cap

                worst_usd = worst_wei / 1e18 * float(self.cfg.eth_usd)
                self.ledger.register_order(
                    order_id,
                    gas_wei_estimate=worst_wei,
                    worst_loss_usd=worst_usd,
                    target_block=oo.get("quote_block"),
                )
            if tx_hash:
                entry = self.ledger.get(order_id)
                if entry is not None and entry.get("tx_hash") is None:
                    nonce = oo.get("nonce")
                    if nonce is None or type(nonce) is not int or nonce < 0:
                        self.log_event("PROTOCOL_VIOLATION_MISSING_NONCE", order_id=order_id, nonce=nonce)
                        self.halt("PROTOCOL_VIOLATION_MISSING_NONCE")
                        return
                    try:
                        self.ledger.bind_tx(order_id, tx_hash, nonce)
                    except Exception as exc:
                        self.log_event("STARTUP_BIND_TX_ERROR", order_id=order_id, tx_hash=tx_hash, error=str(exc))
                        self.halt(f"BIND_TX_FAILED: {exc}")
                        return

            # Attempt receipt fetch if tx_hash is present
            settled = False
            if tx_hash and self.rpc is not None:
                try:
                    raw_receipt = self.rpc.get_receipt(tx_hash)
                    if raw_receipt is not None:
                        sr = settle_order_receipt(self.ledger, raw_receipt, eth_usd=self.cfg.eth_usd)
                        self.log_journal(order_id, "settled", result=sr.result, gas_wei=sr.gas_wei, gross_usd=sr.gross_usd, pnl_usd=sr.pnl_usd)
                        self.log_event("OPEN_ORDER_SETTLED_FROM_RECEIPT", order_id=order_id, tx_hash=tx_hash, result=sr.result)
                        settled = True
                except Exception as exc:
                    self.log_event("OPEN_ORDER_RECEIPT_ERROR", order_id=order_id, error=str(exc))
                    self.halt(f"OPEN_ORDER_RECEIPT_ERROR: {exc}")
                    return

            if not settled:
                if not tx_hash:
                    # Settle as expired_unknown via ledger only if no tx_hash
                    sr = self.ledger.settle_expired_unknown(order_id)
                    self.log_journal(order_id, "settled", result="expired_unknown", gas_wei=0, gross_usd=0.0, pnl_usd=0.0)
                    self.log_event("OPEN_ORDER_SETTLED_EXPIRED_UNKNOWN", order_id=order_id)
                else:
                    # fix6b: in-flight order with tx_hash and no receipt joins the A1 pending set.
                    # Fail-closed: reopen the startup gate (no lease) until startup_reconcile_step
                    # settles it from a receipt, or books worst-case after the timeout + final poll.
                    if self.startup_reconciled:
                        self.startup_reconciled = False
                        self.startup_reconcile_start_time = None
                        self.log_event("STARTUP_RECONCILE_REOPENED_OPEN_ORDER", order_id=order_id, tx_hash=tx_hash)
        self.log_event("RECONCILE_OPEN_ORDERS_COMPLETE")

    # -- Lease Management (Steps 1, 4, 5, 7) --

    def maybe_grant_lease(self) -> Optional[Dict[str, Any]]:
        """Issue a new lease if eligible and none active."""
        if self.active_lease is not None:
            return None
        if self.halted or self.draining:
            return None
        if not self.startup_reconciled or not self.unacked_processed:
            return None
        if self.rust_silent:
            self.log_event("LEASE_NOT_GRANTED", reason="RUST_SILENT")
            return None

        keys_ok, reason = self.check_live_keys()
        if not keys_ok:
            self.log_event("LEASE_NOT_GRANTED", reason=reason)
            return None

        if not self.is_governor_ok():
            self.log_event("LEASE_NOT_GRANTED", reason="GOVERNOR_NOT_OK")
            return None

        # Compute limits
        used_and_reserved = self.gov.state.daily_gas_wei_used + self.gov.state.daily_gas_wei_reserved
        daily_remaining_wei = max(0, self.gov.config.max_gas_wei_per_day - used_and_reserved)
        max_spend_wei = min(MAX_LEASE_SPEND_WEI, daily_remaining_wei)
        if max_spend_wei <= 0:
            self.log_event("LEASE_NOT_GRANTED", reason="INSUFFICIENT_DAILY_GAS")
            return None

        max_orders = MAX_LEASE_ORDERS
        if self.gov.config.max_orders_total is not None:
            orders_left = max(0, self.gov.config.max_orders_total - self.gov.state.orders_total)
            max_orders = min(max_orders, orders_left)
            if max_orders <= 0:
                self.log_event("LEASE_NOT_GRANTED", reason="MAX_ORDERS_REACHED")
                return None

        max_gas_per_order = min(self.gov.config.max_gas_wei_per_trade, max_spend_wei)

        # evaluate equivalent check (worst case of an order in this lease)
        self._lease_counter += 1
        lease_id = f"lease-{self._lease_counter}"
        lease_order_id = f"lease:{lease_id}"

        if self.rpc is None or self.rust_hello is None or not self.rust_hello.get("address"):
            self.log_event("LEASE_NOT_GRANTED", reason="NO_RPC_OR_ADDRESS",
                           eoa_balance_wei=None,
                           min_eoa_balance_wei=self.gov.config.min_eoa_balance_wei)
            return None

        addr = self.rust_hello["address"]
        try:
            eoa_balance_wei = self.rpc.get_balance(addr, "latest")
        except Exception:
            self.log_event("LEASE_NOT_GRANTED", reason="EOA_BALANCE_RPC_ERROR",
                           eoa_balance_wei=None,
                           min_eoa_balance_wei=self.gov.config.min_eoa_balance_wei)
            return None

        dummy_order = DummyShadowOrder(gas_wei=max_gas_per_order)
        decision: GovernorDecision = self.gov.evaluate(
            dummy_order, lease_order_id, eoa_balance_wei=eoa_balance_wei
        )
        if not decision.allowed:
            self.log_event("LEASE_EVALUATE_REJECTED", lease_id=lease_id, stop_reason=decision.stop_reason,
                           eoa_balance_wei=eoa_balance_wei,
                           min_eoa_balance_wei=self.gov.config.min_eoa_balance_wei)
            return None

        # Reserve for lease
        self.gov.reserve(lease_order_id, gas_wei_estimate=max_spend_wei)

        # Get expected nonce from RPC
        try:
            nonce_expected = self.rpc.get_nonce(addr, "pending")
        except Exception as exc:
            self.log_event("RPC_GET_NONCE_ERROR", error=str(exc))
            # Release lease if cannot get nonce
            self.gov.release_reservation(lease_order_id)
            return None

        ttl_s = DEFAULT_LEASE_TTL_S
        self.active_lease = {
            "lease_id": lease_id,
            "order_id": lease_order_id,
            "max_orders": max_orders,
            "orders_left": max_orders,
            "max_spend_wei": max_spend_wei,
            "spend_left_wei": max_spend_wei,
            "ttl_s": ttl_s,
            "granted_at": self.clock(),
            "nonce_expected": nonce_expected,
        }

        msg = self.send_msg(
            "grant_lease",
            lease_id=lease_id,
            max_orders=max_orders,
            max_spend_wei=max_spend_wei,
            max_gas_wei_per_order=max_gas_per_order,
            ttl_s=ttl_s,
            nonce_expected=nonce_expected,
        )
        self.log_event("LEASE_GRANTED", lease_id=lease_id, max_orders=max_orders,
                       max_spend_wei=max_spend_wei, eoa_balance_wei=eoa_balance_wei,
                       min_eoa_balance_wei=self.gov.config.min_eoa_balance_wei)
        return msg

    def revoke_lease(self, reason: str) -> None:
        """Revoke current lease and release lease:* reservation."""
        if self.active_lease is None:
            return
        lease = self.active_lease
        self.active_lease = None
        lease_id = lease["lease_id"]
        lease_order_id = lease["order_id"]
        self.gov.release_reservation(lease_order_id)
        if not self.disconnected and self._conn is not None:
            self.send_msg("revoke_lease", lease_id=lease_id, reason=reason)
        self.log_event("LEASE_REVOKED", lease_id=lease_id, reason=reason)

    def refresh_lease_ttl(self) -> bool:
        """Step 3.4: Re-reserve on same lease:<id> to refresh TTL clock."""
        if self.active_lease is None:
            return False
        lease_order_id = self.active_lease["order_id"]
        spend_left = self.active_lease["spend_left_wei"]
        self.gov.reserve(lease_order_id, gas_wei_estimate=spend_left)
        self.active_lease["granted_at"] = self.clock()
        self.log_event("LEASE_TTL_REFRESHED", lease_id=self.active_lease["lease_id"])
        return True

    # -- Message Handling (Rust -> Python) --

    def handle_msg(self, msg: Dict[str, Any]) -> None:
        self.last_rx_from_rust = self.clock()
        self.last_rx_time = self.last_rx_from_rust
        msg_type = msg.get("type")
        self.rx_seq = msg.get("seq", self.rx_seq + 1)
        self.log_event("MSG_RX", msg_type=msg_type, msg=msg)

        if msg_type == "hello":
            self.handle_hello(msg)
        elif msg_type == "lease_ack":
            self.handle_lease_ack(msg)
        elif msg_type == "order_sent":
            self.handle_order_sent(msg)
        elif msg_type == "order_outcome":
            self.handle_order_outcome(msg)
        elif msg_type == "refused":
            self.handle_refused(msg)
        elif msg_type == "halted":
            self.handle_halted(msg)
        else:
            self.log_event("UNKNOWN_MSG_TYPE", msg=msg)

    def handle_hello(self, msg: Dict[str, Any]) -> None:
        self.rust_hello = msg
        self.rust_silent = False
        executor = msg.get("executor")
        if executor:
            self.executor_address = str(executor).lower()
            self.settle_ledger.executor_address = str(executor).lower()
        version = msg.get("version")
        if version is None or str(version).strip() != "0.3":
            self.log_event("ALERT", alert="HELLO_REJECTED_VERSION", version=version)
            self.log_event(
                "HELLO_RECEIVED",
                instance_id=msg.get("instance_id"),
                version=version,
                mode=msg.get("mode"),
                state_flock_held=msg.get("state_flock_held"),
                armed=msg.get("armed"),
            )
            self.halt("HELLO_UNSUPPORTED_VERSION")
            return

        # Check extensions (ext is incremental)
        ext = msg.get("ext", [])
        if not isinstance(ext, list):
            ext = []
        for e in ext:
            if e != "unacked_outcomes":
                self.log_event("HELLO_UNKNOWN_EXT", ext=e)

        if "unacked_outcomes" in msg and "unacked_outcomes" not in ext:
            self.log_event("ALERT", alert="UNACKED_OUTCOMES_EXT_UNDECLARED")
            self.halt("UNACKED_OUTCOMES_EXT_UNDECLARED")
            return

        # fix6b: every hello brings a fresh unacked set; reopen the gate before (re)processing.
        self.unacked_processed = False
        if "unacked_outcomes" not in ext:
            self.unacked_processed = True

        self.log_event(
            "HELLO_RECEIVED",
            instance_id=msg.get("instance_id"),
            version=version,
            mode=msg.get("mode"),
            state_flock_held=msg.get("state_flock_held"),
            armed=msg.get("armed"),
            ext=ext,
        )
        # Settle any stale leases and open orders before allowing leases
        self.startup_reconcile()
        open_orders = msg.get("open_orders", [])
        self.reconcile_open_orders(open_orders)
        if self.startup_reconciled and not self.unacked_processed:
            self.process_unacked_outcomes()
        if self.startup_reconciled and self.unacked_processed:
            self.maybe_grant_lease()

    def send_outcome_ack(self, order_id: str) -> Optional[Dict[str, Any]]:
        lease = self.active_lease
        rem_orders = lease["orders_left"] if lease is not None else 0
        rem_spend = lease["spend_left_wei"] if lease is not None else 0
        gov_ok = self.is_governor_ok()
        msg = self.send_msg(
            "outcome_ack",
            order_id=order_id,
            governor_ok=gov_ok,
            lease_remaining_orders=rem_orders,
            lease_remaining_wei=rem_spend,
        )
        self.log_event("OUTCOME_ACK_SENT", order_id=order_id, governor_ok=gov_ok)
        return msg

    def process_unacked_outcomes(self) -> None:
        if self.rust_hello is None:
            return
        ext = self.rust_hello.get("ext", [])
        if not isinstance(ext, list) or "unacked_outcomes" not in ext:
            self.unacked_processed = True
            return

        raw_list = self.rust_hello.get("unacked_outcomes", [])
        if not isinstance(raw_list, list):
            self.log_event("ALERT", alert="UNACKED_OUTCOMES_MALFORMED")
            self.halt("UNACKED_OUTCOMES_MALFORMED")
            return

        # Deduplicate by (order_id, tx_hash)
        seen = set()
        unique_items = []
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            key = (str(item.get("order_id")), str(item.get("tx_hash", "")).lower())
            if key in seen:
                continue
            seen.add(key)
            unique_items.append(item)

        for item in unique_items:
            order_id = item.get("order_id")
            tx_hash = item.get("tx_hash")
            rust_result = item.get("result")
            rust_gas = item.get("gas_spent_wei")

            # 1. Ledger has no such order_id -> ALERT + halt, do not ack
            if order_id not in self.ledger._entries:
                self.log_event(
                    "ALERT",
                    alert="UNACKED_OUTCOME_UNKNOWN_ORDER",
                    order_id=order_id,
                    tx_hash=tx_hash,
                )
                self.halt("UNACKED_OUTCOME_UNKNOWN_ORDER")
                return

            entry = self.ledger.get(order_id)
            ledger_tx = entry.get("tx_hash") if entry else None

            # 2. Ledger tx_hash mismatch -> ALERT + halt, do not ack
            if not tx_hash or not ledger_tx or tx_hash.strip().lower() != ledger_tx.strip().lower():
                self.log_event(
                    "ALERT",
                    alert="UNACKED_OUTCOME_TX_MISMATCH",
                    order_id=order_id,
                    received_tx_hash=tx_hash,
                    ledger_tx_hash=ledger_tx,
                )
                self.halt("UNACKED_OUTCOME_TX_MISMATCH")
                return

            # 3. Ledger entry not settled yet -> wait for A1
            if entry.get("state") != STATE_SETTLED:
                return

            # 4. Ledger settled -> do NOT re-settle; compare result and gas_spent_wei
            settlement = entry.get("settlement", {})
            ledger_result = settlement.get("result")
            ledger_gas = settlement.get("gas_wei", 0)

            # If ledger settled as expired_unknown while Rust reports success/revert -> conflict
            if ledger_result == "expired_unknown" and rust_result in ("success", "revert"):
                self.log_event(
                    "ALERT",
                    alert="UNACKED_OUTCOME_CONFLICT",
                    order_id=order_id,
                    rust_result=rust_result,
                    ledger_result=ledger_result,
                    rust_gas=rust_gas,
                    ledger_gas=ledger_gas,
                )
                self.halt("UNACKED_OUTCOME_CONFLICT")
                return

            gas_match = (rust_gas is not None and int(rust_gas) == int(ledger_gas))
            result_match = (rust_result == ledger_result)

            if not (result_match and gas_match):
                self.log_event(
                    "ALERT",
                    alert="UNACKED_OUTCOME_CONFLICT",
                    order_id=order_id,
                    rust_result=rust_result,
                    ledger_result=ledger_result,
                    rust_gas=rust_gas,
                    ledger_gas=ledger_gas,
                )
                self.halt("UNACKED_OUTCOME_CONFLICT")
                return

            # Consistent: send outcome_ack and record UNACKED_OUTCOME_ACKED
            self.send_outcome_ack(order_id)
            self.log_event(
                "UNACKED_OUTCOME_ACKED",
                order_id=order_id,
                tx_hash=tx_hash,
                result=rust_result,
                gas_spent_wei=rust_gas,
            )

        self.unacked_processed = True
        self.log_event("UNACKED_OUTCOMES_PROCESSED", count=len(unique_items))

    def handle_lease_ack(self, msg: Dict[str, Any]) -> None:
        lease_id = msg.get("lease_id")
        self.log_event("LEASE_ACK", lease_id=lease_id, orders_left=msg.get("orders_left"))

    def handle_order_sent(self, msg: Dict[str, Any]) -> None:
        """Step 2: reserve order_id and re-reserve lease:<id> with remaining spend."""
        order_id = msg["order_id"]
        lease_id = msg.get("lease_id")
        worst_case_wei = int(msg["worst_case_wei"])
        quote_block = msg.get("quote_block")
        tx_hash = msg.get("tx_hash")
        nonce = msg.get("nonce")

        # Invariant check: Fail-closed #3: Previous outcome_ack must have arrived
        if self.in_flight_order_id is not None:
            self.log_event(
                "VIOLATION_SENT_BEFORE_ACK",
                in_flight=self.in_flight_order_id,
                new_order=order_id,
            )
            self.revoke_lease("ORDER_SENT_BEFORE_PREVIOUS_ACK")
            return

        if self.active_lease is None or self.active_lease["lease_id"] != lease_id:
            self.log_event("VIOLATION_UNKNOWN_LEASE", lease_id=lease_id, order_id=order_id)
            self.revoke_lease("ORDER_SENT_ON_INVALID_LEASE")
            return

        # Fail-closed: nonce is required for order_sent
        if nonce is None or type(nonce) is not int or nonce < 0:
            self.log_event("PROTOCOL_VIOLATION_MISSING_NONCE", order_id=order_id, nonce=nonce)
            self.halt("PROTOCOL_VIOLATION_MISSING_NONCE")
            return

        self.in_flight_order_id = order_id
        lease = self.active_lease
        lease["orders_left"] = max(0, lease["orders_left"] - 1)
        lease["spend_left_wei"] = max(0, lease["spend_left_wei"] - worst_case_wei)

        # Context tracking for backtracking tx_hash and ledger binding
        self._sent_orders[order_id] = {
            "tx_hash": tx_hash,
            "nonce": nonce,
            "worst_case_wei": worst_case_wei,
            "quote_block": quote_block,
            "lease_id": lease_id,
        }

        # 1. Register order in ledger (internally reserves in Governor)
        worst_usd = worst_case_wei / 1e18 * float(self.cfg.eth_usd)
        self.ledger.register_order(
            order_id,
            gas_wei_estimate=worst_case_wei,
            worst_loss_usd=worst_usd,
            target_block=quote_block,
        )

        # 2. Bind tx in ledger if tx_hash is present
        if tx_hash:
            self.ledger.bind_tx(order_id, tx_hash, nonce)

        # 3. Overwrite lease reservation with remaining spend
        self.gov.reserve(lease["order_id"], gas_wei_estimate=lease["spend_left_wei"])

        # Journal sent event
        self.log_journal(order_id, "sent", tx_hash=tx_hash, nonce=nonce)
        self.log_event("ORDER_SENT_RECORDED", order_id=order_id, worst_case_wei=worst_case_wei)

    def handle_order_outcome(self, msg: Dict[str, Any]) -> None:
        """Step 3: Fetch receipt via read RPC, verify, record outcome, then outcome_ack."""
        order_id = msg["order_id"]
        rust_result = msg.get("result")
        rust_gas = msg.get("gas_spent_wei")
        rust_deltas = msg.get("token_deltas")
        tx_hash = msg.get("tx_hash")

        # In v0.3: outcome tx_hash is mandatory and must match order_sent record
        sent_record = self._sent_orders.get(order_id)
        expected_tx_hash = sent_record.get("tx_hash") if sent_record else None

        if not tx_hash or not isinstance(tx_hash, str) or not tx_hash.strip():
            self.log_event(
                "PROTOCOL_VIOLATION_OUTCOME_MISSING_TX_HASH",
                order_id=order_id,
                backtracked_tx_hash=expected_tx_hash,
            )
            self.halt("PROTOCOL_VIOLATION_OUTCOME_MISSING_TX_HASH")
            return

        if expected_tx_hash is None or tx_hash.strip().lower() != expected_tx_hash.strip().lower():
            self.log_event(
                "PROTOCOL_VIOLATION_OUTCOME_TX_HASH_MISMATCH",
                order_id=order_id,
                received_tx_hash=tx_hash,
                expected_tx_hash=expected_tx_hash,
            )
            self.halt("PROTOCOL_VIOLATION_OUTCOME_TX_HASH_MISMATCH")
            return

        # v0.3: strictly validate token_deltas structure
        deltas_ok, deltas_err, rust_token_deltas = validate_token_deltas(
            rust_deltas, self.executor_address
        )
        if not deltas_ok:
            self.log_event(
                "PROTOCOL_VIOLATION_TOKEN_DELTAS_STRUCTURE",
                order_id=order_id,
                reason=deltas_err,
                token_deltas=rust_deltas,
            )
            self.halt(f"PROTOCOL_VIOLATION_TOKEN_DELTAS: {deltas_err}")
            return

        # Poll receipt from RPC
        raw_receipt = None
        if self.rpc is not None and tx_hash:
            raw_receipt = self.rpc.get_receipt(tx_hash)

        outcome_recorded = False
        revoked = False

        if raw_receipt is not None:
            sr = settle_order_receipt(self.ledger, raw_receipt, eth_usd=self.cfg.eth_usd)
            real_result = sr.result
            real_gas = sr.gas_wei
            gross_usd = sr.gross_usd
            pnl_usd = sr.pnl_usd

            # Cross-check against Rust reported values
            mismatch = False
            if rust_gas is not None and int(rust_gas) != real_gas:
                mismatch = True
                self.log_event(
                    "OUTCOME_GAS_MISMATCH",
                    order_id=order_id,
                    rust_gas=rust_gas,
                    real_gas=real_gas,
                )
            if rust_result is not None and rust_result != real_result:
                mismatch = True
                self.log_event(
                    "OUTCOME_RESULT_MISMATCH",
                    order_id=order_id,
                    rust_result=rust_result,
                    real_result=real_result,
                )

            # Cross-check token deltas against receipt
            receipt_deltas = compute_receipt_token_deltas(raw_receipt, self.executor_address)
            rust_non_zero = {k: v for k, v in rust_token_deltas.items() if v != 0}
            receipt_non_zero = {k: v for k, v in receipt_deltas.items() if v != 0}
            if rust_non_zero != receipt_non_zero:
                mismatch = True
                self.log_event(
                    "OUTCOME_DELTAS_MISMATCH",
                    order_id=order_id,
                    rust_deltas=rust_non_zero,
                    receipt_deltas=receipt_non_zero,
                )

            if mismatch:
                self.revoke_lease("OUTCOME_MISMATCH_WITH_RECEIPT")
                revoked = True

            self.log_journal(order_id, "settled", result=real_result, gas_wei=real_gas, gross_usd=gross_usd, pnl_usd=pnl_usd)
            outcome_recorded = True
        else:
            # 30 s no receipt or unavailable -> expired_unknown via ledger
            sr = self.ledger.settle_expired_unknown(order_id)
            self.revoke_lease("MISSING_RECEIPT_OR_TX_HASH")
            revoked = True
            self.log_journal(order_id, "settled", result="expired_unknown", gas_wei=0, gross_usd=0.0, pnl_usd=0.0)
            self.log_event("ORDER_SETTLED_EXPIRED_UNKNOWN", order_id=order_id)
            outcome_recorded = True

        # Check governor_ok after recording outcome
        gov_ok = self.is_governor_ok()
        if not gov_ok and not revoked:
            self.revoke_lease("GOVERNOR_NOT_OK_AFTER_OUTCOME")

        # Step 4: outcome_ack
        lease = self.active_lease
        rem_orders = lease["orders_left"] if lease is not None else 0
        rem_spend = lease["spend_left_wei"] if lease is not None else 0

        self.send_msg(
            "outcome_ack",
            order_id=order_id,
            governor_ok=gov_ok,
            lease_remaining_orders=rem_orders,
            lease_remaining_wei=rem_spend,
        )

        self.in_flight_order_id = None
        self.log_event("OUTCOME_ACK_SENT", order_id=order_id, governor_ok=gov_ok)

        # If lease exhausted, release reservation and reset active_lease
        if lease is not None and (lease["orders_left"] <= 0 or lease["spend_left_wei"] <= 0):
            self.gov.release_reservation(lease["order_id"])
            self.active_lease = None

        # Try to grant next lease if eligible
        self.maybe_grant_lease()

    def handle_refused(self, msg: Dict[str, Any]) -> None:
        order_id = msg.get("order_id")
        reason = msg.get("reason", "unknown")
        self.log_journal(
            order_id,
            "refused",
            reason=reason,
            quote_block=msg.get("quote_block"),
            head_block=msg.get("head_block"),
        )
        self.log_event("ORDER_REFUSED", order_id=order_id, reason=reason)

    def handle_halted(self, msg: Dict[str, Any]) -> None:
        reason = msg.get("reason", "unknown")
        self.halt(f"RUST_HALTED: {reason}")

    def enter_drain(self, reason: str) -> None:
        """Enter drain state: cancel leases, poll receipts for in-flight orders until settled or timeout."""
        if self.draining:
            return
        self.draining = True
        self.drain_start_time = self.monotonic()
        self.log_event("BRIDGE_DRAIN_START", reason=reason)
        self.revoke_lease(f"DRAIN: {reason}")
        self.drain_step()

    def drain_step(self) -> None:
        """Poll and settle in-flight orders with tx_hash; handle timeouts and unbroadcast intents."""
        if not self.draining:
            return

        # 1. Unbroadcast intents (no tx_hash): keep Governor reservation, emit ALERT, do NOT release or clear
        for e in list(self.ledger._entries.values()):
            if e.state != STATE_SETTLED and not e.tx_hash:
                if e.order_id not in self._drain_alerted_unbroadcast:
                    self._drain_alerted_unbroadcast.add(e.order_id)
                    self.log_event(
                        "ALERT",
                        alert="DRAIN_UNBROADCAST_INTENT_UNKNOWN",
                        order_id=e.order_id,
                    )
                    if hasattr(self.ledger, "_commit"):
                        try:
                            self.ledger._commit("alert", order_id=e.order_id, kind="DRAIN_UNBROADCAST_INTENT_UNKNOWN")
                        except Exception:
                            pass

        # 2. In-flight orders with tx_hash
        unsettled_with_tx = [
            e for e in list(self.ledger._entries.values())
            if e.state != STATE_SETTLED and e.tx_hash
        ]

        if not unsettled_with_tx:
            self.draining = False
            self.log_event("BRIDGE_DRAIN_COMPLETE")
            return

        now = self.monotonic()
        elapsed = now - (self.drain_start_time if self.drain_start_time is not None else now)
        timeout = elapsed >= self.cfg.drain_timeout_s

        if not timeout:
            if self.rpc is not None:
                for e in unsettled_with_tx:
                    try:
                        raw_receipt = self.rpc.get_receipt(e.tx_hash)
                        if raw_receipt is not None:
                            sr = settle_order_receipt(self.ledger, raw_receipt, eth_usd=self.cfg.eth_usd)
                            self.log_journal(
                                e.order_id,
                                "settled",
                                result=sr.result,
                                gas_wei=sr.gas_wei,
                                gross_usd=sr.gross_usd,
                                pnl_usd=sr.pnl_usd,
                            )
                            self.log_event(
                                "DRAIN_ORDER_SETTLED_FROM_RECEIPT",
                                order_id=e.order_id,
                                tx_hash=e.tx_hash,
                                result=sr.result,
                            )
                    except Exception as exc:
                        self.log_event(
                            "DRAIN_RECEIPT_ERROR",
                            order_id=e.order_id,
                            tx_hash=e.tx_hash,
                            error=str(exc),
                        )

            # Re-check remaining after fetching receipts
            remaining = [
                e for e in list(self.ledger._entries.values())
                if e.state != STATE_SETTLED and e.tx_hash
            ]
            if not remaining:
                self.draining = False
                self.log_event("BRIDGE_DRAIN_COMPLETE")
                return
        else:
            # Timed out: final receipt poll first
            if self.rpc is not None:
                for e in unsettled_with_tx:
                    try:
                        raw_receipt = self.rpc.get_receipt(e.tx_hash)
                        if raw_receipt is not None:
                            sr = settle_order_receipt(self.ledger, raw_receipt, eth_usd=self.cfg.eth_usd)
                            self.log_journal(
                                e.order_id,
                                "settled",
                                result=sr.result,
                                gas_wei=sr.gas_wei,
                                gross_usd=sr.gross_usd,
                                pnl_usd=sr.pnl_usd,
                            )
                            self.log_event(
                                "DRAIN_ORDER_SETTLED_FROM_RECEIPT",
                                order_id=e.order_id,
                                tx_hash=e.tx_hash,
                                result=sr.result,
                            )
                    except Exception as exc:
                        self.log_event(
                            "DRAIN_RECEIPT_ERROR",
                            order_id=e.order_id,
                            tx_hash=e.tx_hash,
                            error=str(exc),
                        )

            # Settle still-unsettled orders via expired_unknown (worst-case full amount) and log ALERT
            still_unsettled = [
                e for e in list(self.ledger._entries.values())
                if e.state != STATE_SETTLED and e.tx_hash
            ]
            for e in still_unsettled:
                sr = self.ledger.settle_expired_unknown(e.order_id)
                self.log_journal(
                    e.order_id,
                    "settled",
                    result="expired_unknown",
                    gas_wei=0,
                    gross_usd=0.0,
                    pnl_usd=0.0,
                )
                self.log_event(
                    "ALERT",
                    alert="DRAIN_TIMEOUT_EXPIRED_UNKNOWN",
                    order_id=e.order_id,
                    tx_hash=e.tx_hash,
                )
                if hasattr(self.ledger, "_commit"):
                    try:
                        self.ledger._commit("alert", order_id=e.order_id, kind="DRAIN_TIMEOUT_EXPIRED_UNKNOWN")
                    except Exception:
                        pass
            self.draining = False
            self.log_event("BRIDGE_DRAIN_TIMEOUT_COMPLETE")

    def halt(self, reason: str) -> None:
        if self.halted:
            return
        self.halted = True
        self.halt_reason = reason
        self.revoke_lease(f"HALTED: {reason}")
        self.log_event("BRIDGE_HALTED", reason=reason)
        self.enter_drain(reason)

    # -- Heartbeat & Fail-closed Timers --

    def check_heartbeat_and_timers(self) -> None:
        now = self.clock()

        # Fail-closed #2: Heartbeat timeout > 3 s
        if self.rust_hello is not None and (now - self.last_rx_from_rust) > self.cfg.heartbeat_timeout_s:
            if not self.rust_silent:
                self.rust_silent = True
                self.log_event("RUST_SILENT", age_s=now - self.last_rx_from_rust)
                if self.active_lease is not None:
                    self.revoke_lease("RUST_SILENT_HEARTBEAT_TIMEOUT")

        # Fail-closed: Governor ok / kill file check
        gov_ok = self.is_governor_ok()
        if not gov_ok and self.active_lease is not None:
            self.revoke_lease("GOVERNOR_NOT_OK_OR_KILL_FILE")

        # Heartbeat send interval (every 1s)
        if now - self.last_heartbeat_time >= 1.0:
            self.last_heartbeat_time = now
            used_and_reserved = self.gov.state.daily_gas_wei_used + self.gov.state.daily_gas_wei_reserved
            rem_wei = max(0, self.gov.config.max_gas_wei_per_day - used_and_reserved)
            # Refresh lease TTL if expiring soon
            ttl_refreshed = False
            if self.active_lease is not None and not self.rust_silent:
                # If half TTL elapsed, refresh TTL
                if (now - self.active_lease["granted_at"]) >= (self.active_lease["ttl_s"] / 2.0):
                    ttl_refreshed = self.refresh_lease_ttl()

            # F2: CTL_INTERFACE_v0.3 heartbeat: omit lease_id when no active lease to avoid Rust null rejection
            hb_kwargs: Dict[str, Any] = {
                "governor_ok": gov_ok,
                "daily_remaining_wei": rem_wei,
                "lease_ttl_refreshed": ttl_refreshed,
            }
            if self.active_lease is not None:
                hb_kwargs["lease_id"] = self.active_lease["lease_id"]

            self.send_msg("heartbeat", **hb_kwargs)

    # -- Socket Connect / Listen / Poll Loop --

    def attach_socket(self, sock: socket.socket) -> None:
        """Attach an already connected or paired socket (useful for tests)."""
        self._conn = sock
        self._conn.setblocking(False)

    def connect(self) -> None:
        sock_path = Path(self.cfg.ctl_sock)
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(str(sock_path))
        s.setblocking(False)
        self._sock = s
        self._conn = s
        self.last_rx_from_rust = self.clock()
        self.last_rx_time = self.last_rx_from_rust
        self.log_event("SOCKET_CONNECTED", path=str(sock_path))

    def listen(self) -> None:
        sock_path = Path(self.cfg.ctl_sock)
        sock_path.parent.mkdir(parents=True, exist_ok=True)
        if sock_path.exists():
            sock_path.unlink()
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.bind(str(sock_path))
        os.chmod(str(sock_path), 0o700)
        s.listen(1)
        s.setblocking(False)
        self._sock = s
        self.log_event("SOCKET_LISTENING", path=str(sock_path))

    def poll_once(self) -> None:
        """Single non-blocking poll iteration of socket and timers."""
        if self._conn is None and self._sock is not None and self.cfg.listen:
            try:
                conn, _ = self._sock.accept()
                conn.setblocking(False)
                self._conn = conn
                self.last_rx_from_rust = self.clock()
                self.last_rx_time = self.last_rx_from_rust
                self.log_event("CLIENT_ACCEPTED")
            except BlockingIOError:
                pass

        if self._conn is not None:
            try:
                data = self._conn.recv(65536)
                if not data:
                    self.disconnected = True
                    conn = self._conn
                    self._conn = None
                    if conn is not None:
                        try:
                            conn.close()
                        except Exception:
                            pass
                    self.log_event("CONNECTION_CLOSED")
                    self.halt("CONNECTION_CLOSED")
                else:
                    self._rx_buffer += data.decode("utf-8", errors="replace")
                    while "\n" in self._rx_buffer:
                        line, self._rx_buffer = self._rx_buffer.split("\n", 1)
                        line = line.strip()
                        if line:
                            try:
                                msg = json.loads(line)
                            except Exception as exc:
                                self.log_event("JSON_DECODE_ERROR", line=line, error=str(exc))
                                self.halt(f"JSON_DECODE_ERROR: {exc}")
                                continue
                            if self.draining:
                                self.log_event("DRAIN_RUST_MSG_IGNORED", msg_type=msg.get("type"), msg=msg)
                                continue
                            try:
                                self.handle_msg(msg)
                            except Exception as exc:
                                self.log_event("MSG_DISPATCH_ERROR", line=line, error=str(exc))
                                self.halt(f"MSG_DISPATCH_ERROR: {exc}")
            except BlockingIOError:
                pass
            except Exception as exc:
                self.disconnected = True
                conn = self._conn
                self._conn = None
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass
                self.log_event("SOCKET_RECV_ERROR", error=str(exc))
                self.halt("SOCKET_RECV_ERROR")

        self.check_heartbeat_and_timers()
        if not self.startup_reconciled:
            self.startup_reconcile_step()
            if self.startup_reconciled and self.rust_hello is not None:
                if not self.unacked_processed:
                    self.process_unacked_outcomes()
                if self.unacked_processed:
                    self.maybe_grant_lease()
        if self.draining:
            self.drain_step()

    def get_unexpected_ledger_alerts(self) -> List[Dict[str, Any]]:
        """Filter ledger alerts: ignore expected lease:* pending reservation alerts.

        During ReceiptLedger sync_with_governor(), Governor pending reservations like
        'lease:<id>' are reported with kind='GOVERNOR_PENDING_NOT_IN_LEDGER' because
        leases are operational reservations, not trading orders. This is expected
        and must not cause a halt.
        """
        unexpected = []
        for alert in getattr(self.ledger, "alerts", []):
            order_id = str(alert.get("order_id", ""))
            if order_id.startswith("lease:"):
                continue
            unexpected.append(alert)
        return unexpected

    def run(self) -> int:
        if self.halted or self.disconnected:
            return 1
        self.startup_reconcile_step()
        if not (self.halted or self.disconnected):
            if self._conn is None:
                if self.cfg.listen:
                    self.listen()
                else:
                    self.connect()

        while not self.stop_requested and (not (self.halted or self.disconnected) or self.draining):
            self.poll_once()
            time.sleep(self.cfg.poll_interval_s)

        if self.halted or self.disconnected:
            return 1
        return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Python hotpath bridge for rh-hotpath.")
    p.add_argument("--ctl-sock", type=Path, default=Path("~/hotpath/run/ctl.sock").expanduser(),
                   help="Path to Unix socket for rh-hotpath ctl.sock")
    p.add_argument("--state-dir", type=Path, default=None,
                   help="State root directory for Governor and Bridge")
    p.add_argument("--limits-file", type=Path, default=DEFAULT_LIMITS_PATH,
                   help="Path to live_limits.approved.toml")
    p.add_argument("--read-rpc-url", default=None,
                   help="Read-only RPC URL for transaction receipts and nonces")
    p.add_argument("--out-dir", type=Path, default=None,
                   help="Output directory for bridge_events.jsonl and runner_orders.jsonl")
    p.add_argument("--grant-leases", action="store_true", default=False,
                   help="Enable granting leases (requires live keys). Default is dry/observe.")
    p.add_argument("--stage", choices=["canary", "window"], default=None,
                   help="Limits stage")
    p.add_argument("--eth-usd", type=float, default=DEFAULT_ETH_USD,
                   help="ETH/USD price")
    p.add_argument("--listen", action="store_true", default=False,
                   help="Listen on ctl-sock rather than connect")
    p.add_argument("--executor-address", default=None,
                   help="ArbExecutor contract address for receipt log parsing")
    p.add_argument("--max-spend-wei", type=int, default=DEFAULT_MAX_SPEND_WEI,
                   help="Maximum spend limit in wei (aligns with live_runner)")
    p.add_argument("--max-gas-wei-per-order", type=int, default=None,
                   help="Maximum gas wei per order for lease")
    p.add_argument("--accept-mock-live", action="store_true", default=False,
                   help="Accept mock-live mode from Rust harness (TEST ENV ONLY; loopback RPC only, non-production paths)")
    p.add_argument("--drain-timeout-s", type=float, default=DEFAULT_DRAIN_TIMEOUT_S,
                   help="Drain timeout in seconds after halt or disconnect (default: 120)")
    p.add_argument("--startup-reconcile-timeout-s", type=float, default=DEFAULT_STARTUP_RECONCILE_TIMEOUT_S,
                   help="Startup reconcile timeout in seconds for unsettled orders (default: 120)")
    add_governor_cli_arguments(p)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    state_dir = args.state_dir or (Path.home() / ".local" / "state" / "ats" / "bridge")
    out_dir = args.out_dir or (state_dir / "logs")

    if args.accept_mock_live:
        early_cfg = BridgeConfig(
            ctl_sock=args.ctl_sock,
            out_dir=out_dir,
            state_dir=state_dir,
            limits_file=args.limits_file,
            read_rpc_url=args.read_rpc_url,
            accept_mock_live=True,
            drain_timeout_s=args.drain_timeout_s,
            startup_reconcile_timeout_s=args.startup_reconcile_timeout_s,
        )
        validate_mock_live_safety(early_cfg, gov=None)

    # Build Governor
    governor = None
    if args.governor_audit_log is not None:
        governor = build_governor_from_cli_args(parser, args)
    else:
        live_env = read_live_trading_env_flag()
        gov_dir = state_dir / "governor"
        lim = load_live_limits(
            args.limits_file,
            state_dir=gov_dir,
            allow_unapproved=not args.grant_leases,
            live_trading_env_flag=live_env,
            live_trading_config_flag=args.governor_live_trading_config_flag,
            stage=args.stage,
            eth_usd=args.eth_usd,
        )
        governor = Governor(lim.governor)

    rpc_client = ReadRpcClient(args.read_rpc_url) if args.read_rpc_url else None

    cfg = BridgeConfig(
        ctl_sock=args.ctl_sock,
        out_dir=out_dir,
        state_dir=state_dir,
        limits_file=args.limits_file,
        read_rpc_url=args.read_rpc_url,
        grant_leases=args.grant_leases,
        stage=args.stage,
        eth_usd=args.eth_usd,
        listen=args.listen,
        executor_address=args.executor_address,
        max_spend_wei=args.max_spend_wei,
        max_gas_wei_per_order=args.max_gas_wei_per_order,
        accept_mock_live=args.accept_mock_live,
        drain_timeout_s=args.drain_timeout_s,
        startup_reconcile_timeout_s=args.startup_reconcile_timeout_s,
    )

    bridge = HotpathBridge(cfg, governor, rpc_client)
    exit_code = bridge.run()
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
