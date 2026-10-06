#!/usr/bin/env python3
"""tools/live/mutation_check_hotpath_bridge.py -- Mutation tests for hotpath bridge.

Validates that test_hotpath_bridge.py kills >= 20 critical regressions:
  M01: Missing release of stale lease:* on startup
  M02: outcome_ack sent before record_outcome
  M03: Trusting Rust gas instead of RPC receipt gas
  M04: Heartbeat timeout threshold loosened/skipped
  M05: Kill-file check ignored
  M06: governor_ok hardcoded True
  M07: Lease renewal does not refresh TTL
  M08: order_sent fails to reserve order_id
  M09: expired_unknown releases or books 0 instead of Governor full amount
  M10: Lease granted when state_flock_held is false
  M21: Outcome tx_hash mismatch ignored
  M22: Rust silence detection bypassed
  M23: Token deltas holder check bypassed
  M24: Path under /home/ubuntu/rh check bypassed
  M25: Non-loopback RPC allowed in mock-live mode
  M26: Bridge accepts mode=live when accept_mock_live is True
  M27: Disconnected state ignored, writes to socket anyway
  M28: Halt non-idempotent or recursive
  M29: Drain bypassed on halt
  M30: Bridge grants lease during drain
  M31: Startup reconcile depends on hello rather than independent settlement
  M32: Drain timeout releases reservation instead of worst-case ledger settlement
  M33: Unbroadcast intent reservation released during drain
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
BRIDGE_FILE = "tools/live/hotpath_bridge.py"
TESTS = ["tools/live/test_hotpath_bridge.py"]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    (
        "M01",
        BRIDGE_FILE,
        "        for oid in stale_leases:\n            released = self.gov.release_reservation(oid)",
        "        for oid in stale_leases:\n            pass",
        "startup reconcile: stale lease:* reservations are never released",
    ),
    (
        "M02",
        BRIDGE_FILE,
        "        if raw_receipt is not None:\n            sr = settle_order_receipt(self.ledger, raw_receipt, eth_usd=self.cfg.eth_usd)",
        "        if raw_receipt is not None:\n            self.send_msg('outcome_ack', order_id=order_id, governor_ok=self.is_governor_ok(), lease_remaining_orders=0, lease_remaining_wei=0)\n            sr = settle_order_receipt(self.ledger, raw_receipt, eth_usd=self.cfg.eth_usd)",
        "ordering: outcome_ack emitted before settle_order_receipt updates risk state",
    ),
    (
        "M03",
        BRIDGE_FILE,
        "        if raw_receipt is not None:\n            sr = settle_order_receipt(self.ledger, raw_receipt, eth_usd=self.cfg.eth_usd)",
        "        if raw_receipt is not None:\n            if rust_gas is not None: raw_receipt = dict(raw_receipt); raw_receipt[\"gasUsed\"] = int(rust_gas) // (int(raw_receipt.get(\"effectiveGasPrice\", 1)) or 1)\n            sr = settle_order_receipt(self.ledger, raw_receipt, eth_usd=self.cfg.eth_usd)",
        "untrusted input: books gas_spent_wei from Rust peer rather than verified receipt",
    ),
    (
        "M04",
        BRIDGE_FILE,
        "        if self.rust_hello is not None and (now - self.last_rx_from_rust) > self.cfg.heartbeat_timeout_s:",
        "        if self.rust_hello is not None and (now - self.last_rx_from_rust) > 30.0:",
        "fail-closed: heartbeat timeout check loosened beyond 3s",
    ),
    (
        "M05",
        BRIDGE_FILE,
        "        kill_file = Path(gov.config.kill_switch_file)\n        if kill_file_present(kill_file):\n            return False",
        "        kill_file = Path(gov.config.kill_switch_file)\n        if False and kill_file_present(kill_file):\n            return False",
        "risk gate: kill_file_present check bypassed in is_governor_ok",
    ),
    (
        "M06",
        BRIDGE_FILE,
        "    def is_governor_ok(self) -> bool:\n        \"\"\"Evaluate if Governor allows continuing operations.",
        "    def is_governor_ok(self) -> bool:\n        return True\n        \"\"\"Evaluate if Governor allows continuing operations.",
        "risk gate: is_governor_ok hardcoded to True",
    ),
    (
        "M07",
        BRIDGE_FILE,
        "        self.gov.reserve(lease_order_id, gas_wei_estimate=spend_left)\n        self.active_lease[\"granted_at\"] = self.clock()",
        "        pass\n        self.active_lease[\"granted_at\"] = self.clock()",
        "lease lifecycle: refresh_lease_ttl fails to re-reserve and refresh TTL in Governor",
    ),
    (
        "M08",
        BRIDGE_FILE,
        "        # 1. Register order in ledger (internally reserves in Governor)\n        worst_usd = worst_case_wei / 1e18 * float(self.cfg.eth_usd)\n        self.ledger.register_order(\n            order_id,\n            gas_wei_estimate=worst_case_wei,\n            worst_loss_usd=worst_usd,\n            target_block=quote_block,\n        )",
        "        # 1. Register order in ledger (internally reserves in Governor)\n        pass",
        "accounting: order_sent fails to register order in ledger and reserve against daily limits",
    ),
    (
        "M09",
        BRIDGE_FILE,
        "        else:\n            # 30 s no receipt or unavailable -> expired_unknown via ledger\n            sr = self.ledger.settle_expired_unknown(order_id)",
        "        else:\n            # 30 s no receipt or unavailable -> expired_unknown via ledger\n            self.gov.release_reservation(order_id)",
        "accounting: missing receipt settled by releasing reservation instead of charging full worst-case gas via ledger",
    ),
    (
        "M11",
        BRIDGE_FILE,
        "        # Invariant check: Fail-closed #3: Previous outcome_ack must have arrived\n        if self.in_flight_order_id is not None:",
        "        # Invariant check: Fail-closed #3: Previous outcome_ack must have arrived\n        if False and self.in_flight_order_id is not None:",
        "concurrency invariant: order_sent accepted while previous order still in flight without outcome_ack",
    ),
    (
        "M12",
        BRIDGE_FILE,
        "        # 3. Overwrite lease reservation with remaining spend\n        self.gov.reserve(lease[\"order_id\"], gas_wei_estimate=lease[\"spend_left_wei\"])",
        "        # 3. Overwrite lease reservation with remaining spend\n        pass",
        "lease accounting: order_sent fails to overwrite lease reservation with remaining spend",
    ),
    (
        "M10",
        BRIDGE_FILE,
        "        if not self.rust_hello.get(\"state_flock_held\"):\n            return False, \"STATE_FLOCK_NOT_HELD\"",
        "        if False and not self.rust_hello.get(\"state_flock_held\"):\n            return False, \"STATE_FLOCK_NOT_HELD\"",
        "key validation: lease granted even when rust_hello reports state_flock_held=false",
    ),
    (
        "M13",
        BRIDGE_FILE,
        "            pnl_usd = sr.pnl_usd",
        "            pnl_usd = float(gross_usd)  # mutant: bypass settle_order_receipt pnl",
        "settlement: bypass settle_order_receipt pnl with self-computed pnl",
    ),
    (
        "M14",
        BRIDGE_FILE,
        "            real_result = sr.result",
        "            real_result = 'success' if sr.result == 'skipped_onchain' else sr.result",
        "classification: skipped_onchain outcome misclassified as success",
    ),
    (
        "M15",
        BRIDGE_FILE,
        "        self.ledger = ReceiptLedger(\n            ledger_dir,\n            self.gov,\n            executor_address=self.executor_address,\n            clock=self.clock,\n        )",
        "        self.ledger = ReceiptLedger(\n            ledger_dir,\n            type(\"NullGov\", (), {\"state\": type(\"S\", (), {\"pending_orders\": {}})(), \"record_outcome\": lambda *a, **k: None, \"reserve\": lambda *a, **k: None})(),\n            executor_address=self.executor_address,\n            clock=self.clock,\n        )",
        "ledger integrity: ReceiptLedger constructed with NullGovernor instead of shared Governor",
    ),
    (
        "M16",
        BRIDGE_FILE,
        "        if raw_receipt is not None:\n            sr = settle_order_receipt(self.ledger, raw_receipt, eth_usd=self.cfg.eth_usd)",
        "        if raw_receipt is not None:\n            sr = settle_order_receipt(self.ledger, raw_receipt, eth_usd=self.cfg.eth_usd)\n            self.gov.record_outcome(order_id, sr.result, sr.pnl_usd, sr.gas_wei)",
        "double accounting: bridge invokes Governor.record_outcome redundantly on receipt",
    ),
    (
        "M17",
        BRIDGE_FILE,
        "        # 2. Bind tx in ledger if tx_hash is present\n        if tx_hash:\n            self.ledger.bind_tx(order_id, tx_hash, nonce)",
        "        # 2. Bind tx in ledger if tx_hash is present\n        if tx_hash:\n            pass",
        "tx tracking: order_sent skips binding tx_hash and nonce into ledger",
    ),
    (
        "M18",
        BRIDGE_FILE,
        "        # Fail-closed: nonce is required for order_sent\n        if nonce is None or type(nonce) is not int or nonce < 0:\n            self.log_event(\"PROTOCOL_VIOLATION_MISSING_NONCE\", order_id=order_id, nonce=nonce)\n            self.halt(\"PROTOCOL_VIOLATION_MISSING_NONCE\")\n            return",
        "        # Fail-closed: nonce is required for order_sent\n        if nonce is None or type(nonce) is not int or nonce < 0:\n            nonce = 0",
        "missing nonce: order_sent falls back to nonce 0 instead of fail-closed halt",
    ),
    (
        "M19",
        BRIDGE_FILE,
        "                if order_id in self.gov.state.pending_orders and self.gov.state.pending_orders[order_id].get(\"gas_wei_estimate\") is not None:\n                    worst_wei = self.gov.state.pending_orders[order_id][\"gas_wei_estimate\"]\n                else:\n                    self.log_event(\"OPEN_ORDER_UNKNOWN_TO_LEDGER\", order_id=order_id)\n                    worst_wei = conservative_cap",
        "                if order_id in self.gov.state.pending_orders and self.gov.state.pending_orders[order_id].get(\"gas_wei_estimate\") is not None:\n                    worst_wei = self.gov.state.pending_orders[order_id][\"gas_wei_estimate\"]\n                else:\n                    self.log_event(\"OPEN_ORDER_UNKNOWN_TO_LEDGER\", order_id=order_id)\n                    worst_wei = 50000",
        "accounting: unknown open order registered with 50000 wei instead of conservative cap",
    ),
    (
        "M20",
        BRIDGE_FILE,
        "                    try:\n                        self.ledger.bind_tx(order_id, tx_hash, nonce)\n                    except Exception as exc:\n                        self.log_event(\"STARTUP_BIND_TX_ERROR\", order_id=order_id, tx_hash=tx_hash, error=str(exc))\n                        self.halt(f\"BIND_TX_FAILED: {exc}\")\n                        return",
        "                    try:\n                        self.ledger.bind_tx(order_id, tx_hash, nonce)\n                    except Exception:\n                        pass",
        "startup reconcile: swallows bind_tx exception instead of halting",
    ),
    (
        "M21",
        BRIDGE_FILE,
        "        if expected_tx_hash is None or tx_hash.strip().lower() != expected_tx_hash.strip().lower():\n            self.log_event(\n                \"PROTOCOL_VIOLATION_OUTCOME_TX_HASH_MISMATCH\",\n                order_id=order_id,\n                received_tx_hash=tx_hash,\n                expected_tx_hash=expected_tx_hash,\n            )\n            self.halt(\"PROTOCOL_VIOLATION_OUTCOME_TX_HASH_MISMATCH\")\n            return",
        "        if False and (expected_tx_hash is None or tx_hash.strip().lower() != expected_tx_hash.strip().lower()):\n            self.log_event(\n                \"PROTOCOL_VIOLATION_OUTCOME_TX_HASH_MISMATCH\",\n                order_id=order_id,\n                received_tx_hash=tx_hash,\n                expected_tx_hash=expected_tx_hash,\n            )\n            self.halt(\"PROTOCOL_VIOLATION_OUTCOME_TX_HASH_MISMATCH\")\n            return",
        "protocol violation: ignores outcome tx_hash mismatch with order_sent record",
    ),
    (
        "M22",
        BRIDGE_FILE,
        "        # Fail-closed #2: Heartbeat timeout > 3 s\n        if self.rust_hello is not None and (now - self.last_rx_from_rust) > self.cfg.heartbeat_timeout_s:\n            if not self.rust_silent:\n                self.rust_silent = True",
        "        # Fail-closed #2: Heartbeat timeout > 3 s\n        if False and self.rust_hello is not None and (now - self.last_rx_from_rust) > self.cfg.heartbeat_timeout_s:\n            if not self.rust_silent:\n                self.rust_silent = True",
        "fail-closed: Rust silence detection bypassed or disabled",
    ),
    (
        "M23",
        BRIDGE_FILE,
        "        if not exec_lower or holder.lower() != exec_lower:\n            return False, f\"TOKEN_DELTAS_HOLDER_MISMATCH:{holder}\", {}",
        "        if False and (not exec_lower or holder.lower() != exec_lower):\n            return False, f\"TOKEN_DELTAS_HOLDER_MISMATCH:{holder}\", {}",
        "protocol validation: token_deltas holder check bypassed",
    ),
    (
        "M24",
        BRIDGE_FILE,
        '        if p is not None and is_under_forbidden_path(p, forbidden_rh):\n            sys.stderr.write(\n                f"FATAL: [mock-live safety check] {name} ({p}) is under {forbidden_rh}\\n"\n            )\n            sys.exit(1)',
        '        if False and (p is not None and is_under_forbidden_path(p, forbidden_rh)):\n            sys.stderr.write(\n                f"FATAL: [mock-live safety check] {name} ({p}) is under {forbidden_rh}\\n"\n            )\n            sys.exit(1)',
        "safety preflight: path under /home/ubuntu/rh check bypassed",
    ),
    (
        "M25",
        BRIDGE_FILE,
        '    if not is_loopback_rpc_url(cfg.read_rpc_url):\n        sys.stderr.write(\n            f"FATAL: [mock-live safety check] --read-rpc-url host must be 127.0.0.1 or localhost (got: {cfg.read_rpc_url})\\n"\n        )\n        sys.exit(1)',
        '    if False and not is_loopback_rpc_url(cfg.read_rpc_url):\n        sys.stderr.write(\n            f"FATAL: [mock-live safety check] --read-rpc-url host must be 127.0.0.1 or localhost (got: {cfg.read_rpc_url})\\n"\n        )\n        sys.exit(1)',
        "safety preflight: non-loopback RPC allowed in mock-live mode",
    ),
    (
        "M26",
        BRIDGE_FILE,
        '        mode = self.rust_hello.get("mode")\n        if self.cfg.accept_mock_live:\n            if mode == "live":\n                return False, "live_mode_rejected_in_mock_live"',
        '        mode = self.rust_hello.get("mode")\n        if self.cfg.accept_mock_live:\n            if False and mode == "live":\n                return False, "live_mode_rejected_in_mock_live"',
        "mock-live isolation: bridge accepts mode=live when accept_mock_live is True",
    ),
    (
        "M27",
        BRIDGE_FILE,
        "        if self.disconnected or self._conn is None:\n            return msg",
        "        if self._conn is None:\n            return msg",
        "disconnection: writes to socket even when disconnected",
    ),
    (
        "M28",
        BRIDGE_FILE,
        "    def halt(self, reason: str) -> None:\n        if self.halted:\n            return\n        self.halted = True",
        "    def halt(self, reason: str) -> None:\n        self.halted = True",
        "halt idempotency: halt is non-idempotent and allows re-entrant side-effects",
    ),
    (
        "M29",
        BRIDGE_FILE,
        '        self.log_event("BRIDGE_HALTED", reason=reason)\n        self.enter_drain(reason)',
        '        self.log_event("BRIDGE_HALTED", reason=reason)\n        pass',
        "drain: halt exits immediately without entering drain mode",
    ),
    (
        "M30",
        BRIDGE_FILE,
        "        if self.halted or self.draining:\n            return None",
        "        if self.halted:\n            return None",
        "drain: bridge grants lease during drain mode",
    ),
    (
        "M31",
        BRIDGE_FILE,
        "        stale_leases = [\n            oid\n            for oid in list(self.gov.state.pending_orders.keys())\n            if oid.startswith(\"lease:\") and oid not in self.ledger._entries\n        ]\n        for oid in stale_leases:\n            released = self.gov.release_reservation(oid)\n            self.log_event(\"STARTUP_RELEASE_STALE_LEASE\", order_id=oid, released=released)\n\n        unsettled_with_tx = [\n            e for e in list(self.ledger._entries.values())\n            if e.state != STATE_SETTLED and e.tx_hash\n        ]",
        "        stale_leases = [\n            oid\n            for oid in list(self.gov.state.pending_orders.keys())\n            if oid.startswith(\"lease:\") and oid not in self.ledger._entries\n        ]\n        for oid in stale_leases:\n            released = self.gov.release_reservation(oid)\n            self.log_event(\"STARTUP_RELEASE_STALE_LEASE\", order_id=oid, released=released)\n\n        unsettled_with_tx = []",
        "startup reconcile: independent settlement skipped and relies on hello",
    ),
    (
        "M32",
        BRIDGE_FILE,
        "            # Settle still-unsettled orders via expired_unknown (worst-case full amount) and log ALERT\n            still_unsettled = [\n                e for e in list(self.ledger._entries.values())\n                if e.state != STATE_SETTLED and e.tx_hash\n            ]\n            for e in still_unsettled:\n                sr = self.ledger.settle_expired_unknown(e.order_id)",
        "            # Settle still-unsettled orders via expired_unknown (worst-case full amount) and log ALERT\n            still_unsettled = [\n                e for e in list(self.ledger._entries.values())\n                if e.state != STATE_SETTLED and e.tx_hash\n            ]\n            for e in still_unsettled:\n                self.gov.release_reservation(e.order_id)",
        "drain timeout: releases reservation instead of booking full worst-case gas via ledger",
    ),
    (
        "M33",
        BRIDGE_FILE,
        "        # 1. Unbroadcast intents (no tx_hash): keep Governor reservation, emit ALERT, do NOT release or clear\n        for e in list(self.ledger._entries.values()):\n            if e.state != STATE_SETTLED and not e.tx_hash:",
        "        # 1. Unbroadcast intents (no tx_hash): keep Governor reservation, emit ALERT, do NOT release or clear\n        for e in list(self.ledger._entries.values()):\n            if e.state != STATE_SETTLED and not e.tx_hash:\n                self.gov.release_reservation(e.order_id)",
        "drain: unbroadcast intent reservation released instead of preserved",
    ),
    (
        "N02",
        BRIDGE_FILE,
        '        if not timeout:\n            for entry in list(unsettled_with_tx):\n                order_id = entry.order_id\n                tx_hash = entry.tx_hash\n                try:\n                    raw_receipt = self.rpc.get_receipt(tx_hash)\n                    if raw_receipt is not None:\n                        sr = settle_order_receipt(self.ledger, raw_receipt, eth_usd=self.cfg.eth_usd)\n                        self.log_journal(order_id, "settled", result=sr.result, gas_wei=sr.gas_wei, gross_usd=sr.gross_usd, pnl_usd=sr.pnl_usd)\n                        self.log_event("STARTUP_ORDER_SETTLED_FROM_RECEIPT", order_id=order_id, tx_hash=tx_hash, result=sr.result)\n                except Exception as exc:\n                    self.log_event("STARTUP_ORDER_RECEIPT_ERROR", order_id=order_id, error=str(exc))\n                    self.halt(f"STARTUP_ORDER_RECEIPT_ERROR: {exc}")\n                    return',
        '        if not timeout:\n            for entry in list(unsettled_with_tx):\n                order_id = entry.order_id\n                tx_hash = entry.tx_hash\n                try:\n                    raw_receipt = self.rpc.get_receipt(tx_hash)\n                    if raw_receipt is not None:\n                        sr = settle_order_receipt(self.ledger, raw_receipt, eth_usd=self.cfg.eth_usd)\n                        self.log_journal(order_id, "settled", result=sr.result, gas_wei=sr.gas_wei, gross_usd=sr.gross_usd, pnl_usd=sr.pnl_usd)\n                        self.log_event("STARTUP_ORDER_SETTLED_FROM_RECEIPT", order_id=order_id, tx_hash=tx_hash, result=sr.result)\n                except Exception as exc:\n                    self.log_event("STARTUP_ORDER_RECEIPT_ERROR", order_id=order_id, error=str(exc))\n                    pass',
        "startup reconcile: swallows RPC exception instead of halting",
    ),
    (
        "N02T",
        BRIDGE_FILE,
        '        else:\n            # Timeout: final receipt poll first\n            for entry in list(unsettled_with_tx):\n                order_id = entry.order_id\n                tx_hash = entry.tx_hash\n                try:\n                    raw_receipt = self.rpc.get_receipt(tx_hash)\n                    if raw_receipt is not None:\n                        sr = settle_order_receipt(self.ledger, raw_receipt, eth_usd=self.cfg.eth_usd)\n                        self.log_journal(order_id, "settled", result=sr.result, gas_wei=sr.gas_wei, gross_usd=sr.gross_usd, pnl_usd=sr.pnl_usd)\n                        self.log_event("STARTUP_ORDER_SETTLED_FROM_RECEIPT", order_id=order_id, tx_hash=tx_hash, result=sr.result)\n                except Exception as exc:\n                    self.log_event("STARTUP_ORDER_RECEIPT_ERROR", order_id=order_id, error=str(exc))\n                    self.halt(f"STARTUP_ORDER_RECEIPT_ERROR: {exc}")\n                    return',
        '        else:\n            # Timeout: final receipt poll first\n            for entry in list(unsettled_with_tx):\n                order_id = entry.order_id\n                tx_hash = entry.tx_hash\n                try:\n                    raw_receipt = self.rpc.get_receipt(tx_hash)\n                    if raw_receipt is not None:\n                        sr = settle_order_receipt(self.ledger, raw_receipt, eth_usd=self.cfg.eth_usd)\n                        self.log_journal(order_id, "settled", result=sr.result, gas_wei=sr.gas_wei, gross_usd=sr.gross_usd, pnl_usd=sr.pnl_usd)\n                        self.log_event("STARTUP_ORDER_SETTLED_FROM_RECEIPT", order_id=order_id, tx_hash=tx_hash, result=sr.result)\n                except Exception as exc:\n                    self.log_event("STARTUP_ORDER_RECEIPT_ERROR", order_id=order_id, error=str(exc))\n                    pass',
        "startup reconcile: swallows RPC exception in timeout final poll instead of halting",
    ),
    (
        "N06",
        BRIDGE_FILE,
        "        for oo in open_orders:\n            order_id = oo.get(\"order_id\")\n            if not order_id:\n                continue\n            if order_id not in self.ledger._entries:\n                self.log_event(\"RECONCILE_MISMATCH\", side=\"rust_extra\", order_id=order_id)",
        "        for oo in open_orders:\n            pass",
        "reconcile open orders: skips detecting and reporting rust_extra mismatch",
    ),
    (
        "N07",
        BRIDGE_FILE,
        '                            if self.draining:\n                                self.log_event("DRAIN_RUST_MSG_IGNORED", msg_type=msg.get("type"), msg=msg)\n                                continue',
        '                            if self.draining:\n                                self.log_event("DRAIN_RUST_MSG_IGNORED", msg_type=msg.get("type"), msg=msg)\n                                self.drain_start_time = self.monotonic()\n                                continue',
        "drain timing: ignored Rust messages during drain reset drain_start_time",
    ),
    (
        "N08",
        BRIDGE_FILE,
        "        if not self.startup_reconciled or not self.unacked_processed:\n            return None",
        "        if not self.unacked_processed:\n            return None",
        "lease gate: skips startup_reconciled gate and grants lease prematurely",
    ),
    (
        "N11",
        BRIDGE_FILE,
        "        if self.halted or self.disconnected:\n            return 1\n        return 0",
        "        if self.halted or self.disconnected:\n            return 0\n        return 0",
        "exit code: run() returns 0 on halted or disconnected instead of 1",
    ),
    (
        "N12",
        BRIDGE_FILE,
        "        while not self.stop_requested and (not (self.halted or self.disconnected) or self.draining):",
        "        while not self.stop_requested and not (self.halted or self.disconnected):",
        "run loop: exits immediately on halt without allowing drain loop to complete",
    ),
    (
        "A1_NONE_RECONCILED",
        BRIDGE_FILE,
        "        if not timeout:\n            for entry in list(unsettled_with_tx):",
        "        if not timeout:\n            self.startup_reconciled = True\n            for entry in list(unsettled_with_tx):",
        "startup reconcile: marks startup_reconciled=True even while receipts are None",
    ),
    (
        "A1_TIMEOUT_NO_FINAL_POLL",
        BRIDGE_FILE,
        "        else:\n            # Timeout: final receipt poll first\n            for entry in list(unsettled_with_tx):\n                order_id = entry.order_id\n                tx_hash = entry.tx_hash\n                try:\n                    raw_receipt = self.rpc.get_receipt(tx_hash)\n                    if raw_receipt is not None:\n                        sr = settle_order_receipt(self.ledger, raw_receipt, eth_usd=self.cfg.eth_usd)\n                        self.log_journal(order_id, \"settled\", result=sr.result, gas_wei=sr.gas_wei, gross_usd=sr.gross_usd, pnl_usd=sr.pnl_usd)\n                        self.log_event(\"STARTUP_ORDER_SETTLED_FROM_RECEIPT\", order_id=order_id, tx_hash=tx_hash, result=sr.result)\n                except Exception as exc:\n                    self.log_event(\"STARTUP_ORDER_RECEIPT_ERROR\", order_id=order_id, error=str(exc))\n                    self.halt(f\"STARTUP_ORDER_RECEIPT_ERROR: {exc}\")\n                    return",
        "        else:\n            # Mutant: skips final receipt poll on timeout\n            pass",
        "startup reconcile: skips final receipt poll on timeout and directly settles worst-case",
    ),
    (
        "B1_MISSING_VERSION_PASS",
        BRIDGE_FILE,
        "        version = msg.get(\"version\")\n        if version is None or str(version).strip() != \"0.3\":",
        "        version = msg.get(\"version\")\n        if version is not None and str(version).strip() != \"0.3\":",
        "version handshake: permits missing version instead of fail-closed halt",
    ),
    (
        "B2_CONFLICT_STILL_ACKS",
        BRIDGE_FILE,
        "            if not (result_match and gas_match):\n                self.log_event(\n                    \"ALERT\",\n                    alert=\"UNACKED_OUTCOME_CONFLICT\",\n                    order_id=order_id,\n                    rust_result=rust_result,\n                    ledger_result=ledger_result,\n                    rust_gas=rust_gas,\n                    ledger_gas=ledger_gas,\n                )\n                self.halt(\"UNACKED_OUTCOME_CONFLICT\")\n                return",
        "            if not (result_match and gas_match):\n                self.send_outcome_ack(order_id)\n                self.halt(\"UNACKED_OUTCOME_CONFLICT\")\n                return",
        "unacked outcomes: emits outcome_ack despite conflict with ledger",
    ),
    (
        "B2_RESETTLE_ALREADY_SETTLED",
        BRIDGE_FILE,
        "            # 4. Ledger settled -> do NOT re-settle; compare result and gas_spent_wei\n            settlement = entry.get(\"settlement\", {})",
        "            # 4. Ledger settled -> do NOT re-settle; compare result and gas_spent_wei\n            if entry.get(\"state\") == STATE_SETTLED: self.ledger.settle_expired_unknown(order_id)\n            settlement = entry.get(\"settlement\", {})",
        "unacked outcomes: re-settles already settled order instead of comparing results",
    ),
    (
        "B2_GRANT_BEFORE_UNACKED_PROCESSED",
        BRIDGE_FILE,
        "        if not self.startup_reconciled or not self.unacked_processed:\n            return None",
        "        if not self.startup_reconciled:\n            return None",
        "lease gate: grants lease before unacked_outcomes processing completes",
    ),
    (
        "B2_UNKNOWN_ORDER_DIRECT_ACK",
        BRIDGE_FILE,
        "            # 1. Ledger has no such order_id -> ALERT + halt, do not ack\n            if order_id not in self.ledger._entries:\n                self.log_event(\n                    \"ALERT\",\n                    alert=\"UNACKED_OUTCOME_UNKNOWN_ORDER\",\n                    order_id=order_id,\n                    tx_hash=tx_hash,\n                )\n                self.halt(\"UNACKED_OUTCOME_UNKNOWN_ORDER\")\n                return",
        "            # 1. Ledger has no such order_id -> ALERT + halt, do not ack\n            if order_id not in self.ledger._entries:\n                self.send_outcome_ack(order_id)\n                return",
        "unacked outcomes: directly sends outcome_ack for unknown order instead of halting",
    ),
    (
        "F6B_OPEN_ORDER_NO_REOPEN",
        BRIDGE_FILE,
        '                    if self.startup_reconciled:\n                        self.startup_reconciled = False\n                        self.startup_reconcile_start_time = None\n',
        '                    if False:\n                        self.startup_reconciled = False\n                        self.startup_reconcile_start_time = None\n',
        'MAJOR-3: open order with tx_hash and no receipt no longer reopens startup gate (lease released)',
    ),
    (
        "F6B_UNACKED_NOT_RESET",
        BRIDGE_FILE,
        '        self.unacked_processed = False\n        if "unacked_outcomes" not in ext:',
        '        if "unacked_outcomes" not in ext:',
        'fix6b: later hello does not reset unacked_processed, new unacked set silently skipped',
    ),
    (
        "Q12_GAS_CONFLICT_IGNORED",
        BRIDGE_FILE,
        '            gas_match = (rust_gas is not None and int(rust_gas) == int(ledger_gas))',
        '            gas_match = True',
        'unacked outcomes: gas_spent_wei mismatch ignored',
    ),
]


def _copy_tree(dst: Path) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    for sub in ("tools", "config", "contracts"):
        src = ROOT / sub
        if src.is_dir():
            shutil.copytree(src, dst / sub, symlinks=True)


MUTANT_TIMEOUT_S = 120


def _pytest(work_dir: Path, timeout: int = MUTANT_TIMEOUT_S) -> subprocess.CompletedProcess[str]:
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        *TESTS,
    ]
    return subprocess.run(
        cmd,
        cwd=str(work_dir),
        env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=timeout,
    )


def run_one(m: Tuple[str, str, str, str, str]) -> Tuple[str, str, str]:
    mid, rel, old, new, desc = m
    work = Path(tempfile.mkdtemp(prefix="muthp_"))
    try:
        _copy_tree(work)
        src = (ROOT / rel).read_text()
        if src.count(old) != 1:
            return mid, "INVALID", f"pattern occurs {src.count(old)}x: {desc}"
        (work / rel).write_text(src.replace(old, new))
        try:
            p = _pytest(work)
        except subprocess.TimeoutExpired:
            return mid, "KILLED(timeout)", f"pytest exceeded {MUTANT_TIMEOUT_S}s (hang counts as detected): {desc}"
        fails = [
            ln
            for ln in p.stdout.splitlines()
            if ln.startswith("FAILED") or ln.startswith("ERROR")
        ][:1]
        status = "KILLED" if p.returncode == 1 else ("SURVIVED" if p.returncode == 0 else "INVALID")
        detail = desc + (" [" + fails[0][:100] + "]" if fails else (f" [rc={p.returncode}]" if status == "INVALID" else ""))
        return mid, status, detail
    finally:
        shutil.rmtree(work, ignore_errors=True)


def control() -> int:
    work = Path(tempfile.mkdtemp(prefix="muthp_ctl_"))
    try:
        _copy_tree(work)
        try:
            p = _pytest(work)
        except subprocess.TimeoutExpired:
            print(f"control run exceeded {MUTANT_TIMEOUT_S}s")
            return 3
        if p.returncode != 0:
            print(p.stdout[-3000:])
        return p.returncode
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="Mutation checks for hotpath bridge.")
    ap.add_argument("--only", default="")
    ap.add_argument("--jobs", type=int, default=4)
    args = ap.parse_args()

    c = control()
    print(f"control (unmutated): {'PASS' if c == 0 else 'FAIL'}", flush=True)
    if c != 0:
        return 2

    only = {x.strip() for x in args.only.split(",") if x.strip()}
    ms = [m for m in MUTANTS if not only or m[0] in only]
    bad = []
    timeouts = []

    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as ex:
        for mid, status, desc in ex.map(run_one, ms):
            print(f"{mid} {status}: {desc}", flush=True)
            if status == "KILLED(timeout)":
                timeouts.append(mid)
            elif status != "KILLED":
                bad.append(mid)

    killed = len(ms) - len(bad)
    print(
        f"\nResult: {len(ms)} mutants, {killed} killed ({len(timeouts)} by timeout {timeouts or ''}); "
        f"survivors/invalid: {bad or 'none'}",
        flush=True,
    )
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
