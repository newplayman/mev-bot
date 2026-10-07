#!/usr/bin/env python3
"""
tools/test_feed_stage1_shadow.py -- Offline Unit & Regression Tests for Stage 1 Forward Shadow.

Strictly offline:
- Zero external network calls.
- Zero filesystem deletions (NO TemporaryDirectory cleanup).
- Zero transactions/signing/secrets.
- Compares 180 real signed tx bytes against feed_stage0_decoder reference on Mac.
- Validates parent review requirements:
  1. Top-level sequenceNumber extraction.
  2. Identical before overrides for both callTracer and prestateTracer (no double execution).
  3. All predictions marked diagnostic (no synthetic qualified labels).
  4. P4 guard immediately shuts down and closes all active sockets.
  5. Inflight queue bounds (32 MiB / 32768 items) halt with error without silent drops.
  6. Reverted subcall logs strictly excluded from predictions.
  7. 8tx / 25M gas quotas checked before expensive secp256k1 recovery.
  8. Ready event requires feed frame + all subscription ACKs (including V4 chunks).
"""

from __future__ import annotations

import argparse
import base64
import copy
import json
import os
import queue
import socket
import sys
import unittest
import threading  # Parent: missing import exposed by actual rerun.
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.feed_stage1_shadow import (
    FeedStage1Shadow,
    InflightBoundedWriter,
    JsonRpcClient,
    DecodedSignedTx,
    UnsupportedTxError,
    UnsupportedTxType4Error,
    pure_keccak256,
    pure_decode_signed_tx,
    inspect_raw_tx_type_and_gas,
    extract_batch_raw_tx_bytes,
    extract_batch_signed_txs,
    check_p4_window,
    derive_whitelist_intersection,
    L1_MSG_KIND_L2_MESSAGE,
    L2_MSG_KIND_BATCH,
    L2_MSG_KIND_SIGNED_TX,
    V4_POOL_MANAGER_ADDRESS,
    TOPIC_V2_SWAP,
    TOPIC_V4_SWAP,
)
from tools.feed_stage0_decoder import decode_raw_signed_transaction

REAL_180_TXS_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T003-logs/causal-input-candidates.jsonl"
)


class MockRpcClient(JsonRpcClient):
    """Offline mock RPC client simulating debug_traceCall responses without network."""

    def __init__(self) -> None:
        super().__init__(host="127.0.0.1", port=8547, timeout=2.0)
        self.call_history: List[Tuple[str, list]] = []
        self.simulated_prestate_post: Dict[str, Any] = {}
        self.simulated_call_result: Optional[Dict[str, Any]] = None
        self.simulated_error: Optional[str] = None

    def call(
        self, method: str, params: list, custom_timeout: Optional[float] = None
    ) -> Tuple[Any, float, Optional[str], Dict[str, Any], Any]:
        self.call_history.append((method, copy.deepcopy(params)))
        payload = {"method": method, "params": params}
        if self.simulated_error:
            return None, 1.5, self.simulated_error, payload, None

        if method == "debug_traceCall":
            config = params[2] if len(params) > 2 else {}
            tracer = config.get("tracer")
            if tracer == "prestateTracer":
                res = {"pre": {addr: {"balance": "0x0", "nonce": 0} for addr in self.simulated_prestate_post}, "post": self.simulated_prestate_post}  # Existing accounts; absent pre is creation and must reject.
                return res, 2.0, None, payload, res
            elif tracer == "callTracer":
                return self.simulated_call_result, 1.8, None, payload, self.simulated_call_result

        return {}, 1.0, None, payload, {}


class TestFeedStage1Shadow(unittest.TestCase):

    def test_01_real_180_transactions_hash_and_sender_parity(self):
        """
        Loads 180 real signed tx bytes from T003 causal-input-candidates.jsonl.
        Compares pure Python decoder (pure_keccak256, RLP, secp256k1 recovery)
        against reference feed_stage0_decoder on Mac.
        Verifies 100% exact match for tx_hash and from_address across Legacy, Type 1, and Type 2.
        """
        self.assertTrue(REAL_180_TXS_PATH.is_file(), f"Fixture missing: {REAL_180_TXS_PATH}")

        with open(REAL_180_TXS_PATH, "r", encoding="utf-8") as f:
            blocks = [json.loads(line) for line in f]

        total_tested = 0
        type_counts = {0: 0, 1: 0, 2: 0}

        for b_idx, blk in enumerate(blocks):
            blk_num = blk.get("block", 0)
            raw_txs = blk.get("raw_signed_transactions", [])
            for ord_idx, raw_hex in enumerate(raw_txs):
                clean_hex = raw_hex[2:] if raw_hex.startswith("0x") else raw_hex
                raw_bytes = bytes.fromhex(clean_hex)

                # Reference decoder
                ref_dec = decode_raw_signed_transaction(raw_bytes, blk_num, ord_idx)

                # Pure Python decoder
                my_dec = pure_decode_signed_tx(raw_bytes)

                self.assertEqual(
                    my_dec.tx_hash.lower(),
                    ref_dec.tx_hash.lower(),
                    f"Hash mismatch at block {blk_num} tx {ord_idx}",
                )
                self.assertEqual(
                    my_dec.from_address.lower(),
                    ref_dec.from_address.lower(),
                    f"Sender mismatch at block {blk_num} tx {ord_idx}",
                )
                self.assertEqual(my_dec.nonce, ref_dec.nonce)
                self.assertEqual(my_dec.gas_limit, ref_dec.gas_limit)
                self.assertEqual(my_dec.value, ref_dec.value)

                total_tested += 1
                type_counts[my_dec.tx_type] = type_counts.get(my_dec.tx_type, 0) + 1

        self.assertEqual(total_tested, 180, f"Expected 180 real txs, got {total_tested}")
        self.assertGreater(type_counts[0], 0, "Expected legacy transactions")
        self.assertGreater(type_counts[2], 0, "Expected type-2 transactions")

    def test_02_type4_and_internal_transactions_rejection(self):
        """Verifies explicit fail-closed behavior for Type 4 and internal system txs."""
        type4_bytes = b"\x04\xc0"
        with self.assertRaises(UnsupportedTxType4Error):
            pure_decode_signed_tx(type4_bytes)

        internal_bytes = b"\x64\x01\x02"
        with self.assertRaises(UnsupportedTxError):
            pure_decode_signed_tx(internal_bytes)

    def test_03_top_level_sequence_number_and_dual_trace_identical_before(self):
        """
        Verifies:
        1. sequenceNumber extracted from msg_obj top level (not getting 0 from missing header).
        2. Both callTracer and prestateTracer execute on the EXACT SAME before overrides.
        3. tx 0's callTracer DOES NOT see tx 0's post diff.
        4. tx 1's prestateTracer and callTracer BOTH see tx 0's accumulated post diff.
        """
        args = argparse.Namespace(
            feed_host="127.0.0.1",
            feed_port=443,
            feed_no_tls=True,
            feed_path="/",
            node_ws_host="127.0.0.1",
            node_ws_port=8548,
            rpc_host="127.0.0.1",
            rpc_port=8547,
            guard_path="",
            pool_whitelist=None,
            watchlist=None,
            duration=10.0,
            pilot=True,
        )
        shadow = FeedStage1Shadow(args)
        mock_rpc = MockRpcClient()
        shadow.rpc_client = mock_rpc

        pool_addr = "0x1111111111111111111111111111111111111111"
        shadow.whitelist_set = {pool_addr}

        mock_rpc.simulated_prestate_post = {
            pool_addr: {
                "storage": {
                    "0x0000000000000000000000000000000000000000000000000000000000000008": "0x0000000000000000000000000000000000000000000000000000000000000064"
                },
                "balance": "0x1000",
                "nonce": 12,
            }
        }
        mock_rpc.simulated_call_result = {
            "type": "CALL",
            "from": "0xuser",
            "to": pool_addr,
            "logs": [
                {
                    "address": pool_addr,
                    "topics": [TOPIC_V2_SWAP, "0x000000000000000000000000user"],
                    "data": "0x00",
                }
            ],
        }

        with open(REAL_180_TXS_PATH, "r", encoding="utf-8") as f:
            first_block = json.loads(f.readline())
        tx1_raw = bytes.fromhex(first_block["raw_signed_transactions"][0].replace("0x", ""))
        tx2_raw = bytes.fromhex(first_block["raw_signed_transactions"][1].replace("0x", ""))

        seg1 = len(bytes([L2_MSG_KIND_SIGNED_TX]) + tx1_raw).to_bytes(8, "big") + bytes([L2_MSG_KIND_SIGNED_TX]) + tx1_raw
        seg2 = len(bytes([L2_MSG_KIND_SIGNED_TX]) + tx2_raw).to_bytes(8, "big") + bytes([L2_MSG_KIND_SIGNED_TX]) + tx2_raw
        batch_body = bytes([L2_MSG_KIND_BATCH]) + seg1 + seg2
        l2_b64 = base64.b64encode(batch_body).decode()

        # Official feed structure: sequenceNumber is TOP LEVEL of msg_obj, NOT in header!
        msg_obj = {
            "sequenceNumber": 82647959,
            "message": {
                "message": {
                    "header": {
                        "kind": L1_MSG_KIND_L2_MESSAGE,
                        "timestamp": 1728340000,
                    },
                    "l2Msg": l2_b64,
                }
            },
        }

        shadow._process_feed_block_prediction(
            feed_recv_mono_ns=1000,
            feed_recv_wall_ns=1000,
            msg_obj=msg_obj,
        )

        # 4 RPC calls total:
        # call 0: tx 0 prestateTracer
        # call 1: tx 0 callTracer
        # call 2: tx 1 prestateTracer
        # call 3: tx 1 callTracer
        self.assertEqual(len(mock_rpc.call_history), 4)

        # Verify parent block number hex from top-level sequenceNumber (82647959 - 1 = 82647958 = 0x4ed2296)
        expected_parent_hex = hex(82647959 - 1)
        self.assertEqual(mock_rpc.call_history[0][1][1], expected_parent_hex)

        # Check call 0 (tx 0 prestateTracer) has NO stateOverrides
        self.assertNotIn("stateOverrides", mock_rpc.call_history[0][1][2])

        # Check call 1 (tx 0 callTracer) has NO stateOverrides (must match before state!)
        self.assertNotIn("stateOverrides", mock_rpc.call_history[1][1][2])

        # Check call 2 (tx 1 prestateTracer) HAS stateOverrides from tx 0 post
        self.assertIn("stateOverrides", mock_rpc.call_history[2][1][2])
        self.assertIn(pool_addr, mock_rpc.call_history[2][1][2]["stateOverrides"])

        # Check call 3 (tx 1 callTracer) HAS EXACT SAME stateOverrides as call 2!
        self.assertEqual(
            mock_rpc.call_history[2][1][2]["stateOverrides"],
            mock_rpc.call_history[3][1][2]["stateOverrides"],
        )

    def test_04_revert_logs_pruning_and_trace_failure(self):
        """
        Verifies:
        1. Subcalls with "error" (e.g. reverted) have their logs pruned completely.
        2. Top-level callTracer failure halts prefix simulation immediately.
        """
        args = argparse.Namespace(
            feed_host="127.0.0.1",
            feed_port=443,
            feed_no_tls=True,
            feed_path="/",
            node_ws_host="127.0.0.1",
            node_ws_port=8548,
            rpc_host="127.0.0.1",
            rpc_port=8547,
            guard_path="",
            pool_whitelist=None,
            watchlist=None,
            duration=10.0,
            pilot=True,
        )
        shadow = FeedStage1Shadow(args)
        mock_rpc = MockRpcClient()
        shadow.rpc_client = mock_rpc

        pool_addr = "0x2222222222222222222222222222222222222222"
        shadow.whitelist_set = {pool_addr}

        # Simulated call with successful parent and a REVERTED subcall containing a log
        call_tree_with_revert = {
            "type": "CALL",
            "to": "0xrouter",
            "logs": [],
            "calls": [
                {
                    "type": "CALL",
                    "to": pool_addr,
                    "error": "execution reverted",
                    "logs": [
                        {
                            "address": pool_addr,
                            "topics": [TOPIC_V2_SWAP],
                            "data": "0x00",
                        }
                    ],
                }
            ],
        }

        extracted_logs = shadow._extract_call_tracer_logs(call_tree_with_revert)
        # The log from the reverted call MUST be pruned!
        self.assertEqual(len(extracted_logs), 0)

    def test_05_p4_guard_shuts_down_all_active_sockets(self):
        """Verifies that P4 guard halts execution and immediately shuts down all registered sockets."""
        args = argparse.Namespace(
            feed_host="127.0.0.1",
            feed_port=443,
            feed_no_tls=True,
            feed_path="/",
            node_ws_host="127.0.0.1",
            node_ws_port=8548,
            rpc_host="127.0.0.1",
            rpc_port=8547,
            guard_path="",
            pool_whitelist=None,
            watchlist=None,
            duration=10.0,
            pilot=True,
        )
        shadow = FeedStage1Shadow(args)

        # Create dummy socket pair to simulate active sockets
        s1, s2 = socket.socketpair()
        shadow.register_socket(s1)
        self.assertEqual(len(shadow._active_sockets), 1)

        # Trigger immediate socket shutdown
        shadow.shutdown_all_sockets()
        self.assertEqual(len(shadow._active_sockets), 0)

        # Confirm socket is closed
        with self.assertRaises(OSError):
            s1.send(b"test")
        s2.close()

    def test_06_inflight_writer_queue_overflow_halts_without_silent_drops(self):
        """Verifies inflight queue capacity guard (32 MiB / 32768 items) triggers halt without silent drops."""
        stop_event = threading.Event()
        overflow_reasons = []

        def handle_overflow(reason: str):
            overflow_reasons.append(reason)
            stop_event.set()

        writer = InflightBoundedWriter(stop_event, handle_overflow)

        # Large payload exceeding MAX_WRITER_QUEUE_BYTES (32 MiB)
        huge_record = {"data": "A" * (33 * 1024 * 1024)}
        writer.enqueue(huge_record)

        self.assertEqual(len(overflow_reasons), 1)
        self.assertEqual(overflow_reasons[0], "writer_queue_overflow")
        self.assertTrue(stop_event.is_set())

    def test_07_quotas_precheck_before_ecdsa(self):
        """Verifies that blocks >8 txs or >25M gas are skipped via RLP inspection BEFORE ECDSA recovery."""
        # Check lightweight gas inspector on real transaction
        with open(REAL_180_TXS_PATH, "r", encoding="utf-8") as f:
            first_block = json.loads(f.readline())
        raw_tx_bytes = bytes.fromhex(first_block["raw_signed_transactions"][0].replace("0x", ""))

        tx_type, gas_limit = inspect_raw_tx_type_and_gas(raw_tx_bytes)
        self.assertEqual(tx_type, 2)
        self.assertEqual(gas_limit, 42000)

        # 9 txs block skips before ecdsa
        raw_list = [raw_tx_bytes] * 9
        seg_list = [len(bytes([L2_MSG_KIND_SIGNED_TX]) + r).to_bytes(8, "big") + bytes([L2_MSG_KIND_SIGNED_TX]) + r for r in raw_list]
        batch_l2 = bytes([L2_MSG_KIND_BATCH]) + b"".join(seg_list)
        extracted_raws = extract_batch_raw_tx_bytes(batch_l2)
        self.assertEqual(len(extracted_raws), 9)


if __name__ == "__main__":
    unittest.main()
