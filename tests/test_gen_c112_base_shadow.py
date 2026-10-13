#!/usr/bin/env python3
"""Unit tests for Task C112-A Base Morpho Blue Passive Shadow Observer.

Verifies:
1. Real HTTP 403 archive fixture handling: method-level deactivation without poisoning other methods.
2. Chain-tip receipt 403 uses eth_getBlockReceipts (or drpc fallback) without skipping block.
3. eth_getBlockReceipts caching, missing txHash, wrong block, or null fallback to drpc.
4. Fail-closed receipt validation: drpc failure never fakes 0 gasUsed/effectiveGasPrice/l1Fee.
5. Only out-of-window eth_getLogs archive 403 records explicit gap.
6. Transient 429 recovery without skip, head read failure without blind-jump.
7. Atomic gap write before cursor, restart recovery preventing re-processing of recorded gaps.
8. --no-key2 enforcement: read_secret_key2 never called, no Alchemy URL loaded even with dirty gate.json.
9. Candidate process serialization lock prevents concurrent candidate runs.
10. Cross-process HostRateLimiter enforces <= 1.0 rps endpoint and <= 1.8 rps host limits.
11. Morpho Blue HF math, LIF formula min(1.15, 1 / (0.3*LLTV + 0.7)), reachable and k arrival distance.
"""
from __future__ import annotations

import json
import os
import pathlib
import time
import unittest
import urllib.error
import urllib.request
from decimal import Decimal
from unittest.mock import MagicMock, patch

from tools.onchain_research import gen_c112_base_shadow as shadow

EXTERNAL_TMP_ROOT = pathlib.Path(os.environ.get("TMPDIR", "/Volumes/My Passport/Local-Migrations/codex-t2/tmp"))
if not EXTERNAL_TMP_ROOT.exists():
    EXTERNAL_TMP_ROOT = pathlib.Path("/tmp/c112_test_tmp")
EXTERNAL_TMP_ROOT.mkdir(parents=True, exist_ok=True)

# 403 Archive fixture extracted from R1 logs (DATA_R1/new_host_first_stall.txt)
FIXTURE_403_ARCHIVE_BODY = b'{"jsonrpc":"2.0","error":{"code":-32602,"message":"Archive requests require a personal token. Get one at: https://www.allnodes.com/publicnode"},"id":1}\n'


def make_test_dir(name: str) -> pathlib.Path:
    p = EXTERNAL_TMP_ROOT / f"test_{int(time.time()*1000)}_{os.getpid()}_{name}"
    p.mkdir(parents=True, exist_ok=True)
    return p


class TestCandidateLockAndRateLimiter(unittest.TestCase):
    def setUp(self):
        self.test_dir = make_test_dir(self._testMethodName)
        self.lock_file = self.test_dir / "candidate.lock"
        self.rate_state_file = self.test_dir / "host_rate.json"

    def test_candidate_process_lock_serialization(self):
        lock1 = shadow.CandidateProcessLock(self.lock_file)
        lock2 = shadow.CandidateProcessLock(self.lock_file)

        lock1.acquire()
        try:
            with self.assertRaises(RuntimeError) as ctx:
                lock2.acquire()
            self.assertIn("CANDIDATE_ALREADY_RUNNING", str(ctx.exception))
        finally:
            lock1.release()

        # After lock1 releases, lock2 can acquire
        lock2.acquire()
        lock2.release()

    def test_host_rate_limiter_enforces_spacing(self):
        limiter = shadow.HostRateLimiter(
            self.rate_state_file,
            min_endpoint_interval=0.08,
            min_host_interval=0.04
        )
        t0 = time.time()
        limiter.wait_and_dispatch("ep1")
        limiter.wait_and_dispatch("ep1")
        t1 = time.time()
        self.assertGreaterEqual(t1 - t0, 0.075)

        # Different endpoint on same host must still respect min_host_interval
        t2 = time.time()
        limiter.wait_and_dispatch("ep2")
        t3 = time.time()
        self.assertGreaterEqual(t3 - t2, 0.035)


class TestConnectionGateAndNoKey2(unittest.TestCase):
    def setUp(self):
        self.test_dir = make_test_dir(self._testMethodName)
        self.gate_file = self.test_dir / "gate.json"
        self.journal_path = self.test_dir / "journal.jsonl"
        # Zero-delay rate limiter for fast unit test execution
        self.fast_limiter = shadow.HostRateLimiter(
            self.test_dir / "host_rate.json",
            min_endpoint_interval=0.0,
            min_host_interval=0.0
        )

    def test_no_key2_enforcement_and_no_alchemy_loading(self):
        # Write gate.json with historical key2 active alias and spent CU
        historical_gate = {
            "active_endpoint_idx": 2,
            "active_alias": "key2",
            "endpoints": {
                "publicnode": {"consecutive_backoffs": 2, "backoff_until": 0, "total_requests": 97000, "total_errors": 400},
                "base_org": {"consecutive_backoffs": 3, "backoff_until": 0, "total_requests": 500, "total_errors": 400},
                "key2": {"consecutive_backoffs": 6, "backoff_until": 0, "total_requests": 6, "total_errors": 6}
            },
            "key2_cu_spent_this_task": 401
        }
        self.gate_file.write_text(json.dumps(historical_gate))

        with patch("tools.onchain_research.gen_c112_base_shadow.read_secret_key2") as mock_read_sec:
            gate = shadow.ConnectionGate(
                gate_state_file=self.gate_file,
                journal_path=self.journal_path,
                host_rate_limiter=self.fast_limiter,
                no_key2=True
            )
            mock_read_sec.assert_not_called()

        # Key2 must not be present in endpoints
        endpoint_aliases = [alias for alias, _ in gate.endpoints]
        self.assertNotIn("key2", endpoint_aliases)
        self.assertEqual(gate.key2_secret, "")
        self.assertEqual(gate.active_endpoint_idx, 0)
        self.assertEqual(gate.endpoints[0][0], "publicnode")

    def test_real_403_archive_fixture_disables_single_receipt_method_without_poisoning_other_methods(self):
        endpoints = [
            ("publicnode", "https://base-rpc.publicnode.com"),
            ("drpc", "https://base.drpc.org")
        ]
        gate = shadow.ConnectionGate(
            endpoints=endpoints,
            gate_state_file=self.gate_file,
            host_rate_limiter=self.fast_limiter,
            no_key2=True
        )

        # Mock publicnode returning real 403 fixture on eth_getTransactionReceipt, and drpc returning 200
        ok_receipt_drpc = {
            "transactionHash": "0x123",
            "blockNumber": "0x3e8",
            "blockHash": "0x" + "aa" * 32,
            "gasUsed": "0x5208",
            "effectiveGasPrice": "0x3b9aca00",
            "l1Fee": "0x100"
        }

        def fake_post(alias, url, payload):
            req = json.loads(payload.decode("utf-8"))
            m = req["method"]
            if alias == "publicnode" and m == "eth_getTransactionReceipt":
                return 403, FIXTURE_403_ARCHIVE_BODY
            elif alias == "publicnode" and m in ("eth_blockNumber", "eth_getBlockReceipts", "eth_getLogs"):
                return 200, json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0x3e8" if m == "eth_blockNumber" else []}).encode()
            elif alias == "drpc" and m == "eth_getTransactionReceipt":
                return 200, json.dumps({"jsonrpc": "2.0", "id": 1, "result": ok_receipt_drpc}).encode()
            return 200, json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0x1"}).encode()

        with patch.object(gate, "_post_keepalive", side_effect=fake_post):
            # Call eth_getTransactionReceipt: should encounter 403 on publicnode,
            # disable eth_getTransactionReceipt for publicnode, rotate to drpc, and succeed!
            res = gate.rpc_call("eth_getTransactionReceipt", ["0x123"])
            self.assertEqual(res["transactionHash"], "0x123")

            # Check method-level disabled methods: publicnode disabled for eth_getTransactionReceipt
            self.assertIn("eth_getTransactionReceipt", gate.disabled_methods["publicnode"])

            # Crucially: publicnode's consecutive_backoffs was NOT poisoned!
            self.assertEqual(gate.endpoint_states["publicnode"]["consecutive_backoffs"], 0)

            # Other methods on publicnode still work normally!
            block_num = gate.rpc_call("eth_blockNumber", [], preferred_endpoint="publicnode")
            self.assertEqual(block_num, "0x3e8")


class TestReceiptHandlingAndMorphoObserver(unittest.TestCase):
    def setUp(self):
        self.test_dir = make_test_dir(self._testMethodName)
        self.out_dir = self.test_dir / "out"
        self.runtime_dir = self.test_dir / "runtime"
        self.fast_limiter = shadow.HostRateLimiter(
            self.test_dir / "host_rate.json",
            min_endpoint_interval=0.0,
            min_host_interval=0.0
        )
        self.gate = shadow.ConnectionGate(
            gate_state_file=self.runtime_dir / "gate.json",
            host_rate_limiter=self.fast_limiter,
            no_key2=True
        )

    def test_get_block_receipts_caching_and_drpc_fallback_fail_closed(self):
        observer = shadow.MorphoBlueShadowObserver(
            gate=self.gate,
            out_dir=self.out_dir,
            runtime_dir=self.runtime_dir
        )
        target_tx = "0x" + "11" * 32
        block_num = 1000
        block_hash = "0x" + "bb" * 32

        valid_receipt = {
            "transactionHash": target_tx,
            "blockNumber": hex(block_num),
            "blockHash": block_hash,
            "gasUsed": "0x5208",
            "effectiveGasPrice": "0x3b9aca00",
            "l1Fee": "0x200"
        }

        # Case 1: getBlockReceipts returns list containing target_tx -> cached and returned
        with patch.object(self.gate, "rpc_call", return_value=[valid_receipt]) as mock_call:
            rc1 = observer.get_transaction_receipt(block_num, target_tx, expected_block_hash=block_hash)
            self.assertEqual(rc1["transactionHash"], target_tx)
            self.assertEqual(rc1["_fetch_method"], "getBlockReceipts")
            mock_call.assert_called_once_with("eth_getBlockReceipts", [hex(block_num)], preferred_endpoint="publicnode")

            # Second call for same block hits cache without network call
            rc2 = observer.get_transaction_receipt(block_num, target_tx, expected_block_hash=block_hash)
            self.assertEqual(rc2["transactionHash"], target_tx)
            self.assertEqual(mock_call.call_count, 1)

        # Case 2: getBlockReceipts returns list missing target_tx -> falls back to drpc single receipt
        observer._block_receipts_cache.clear()
        other_receipt = dict(valid_receipt, transactionHash="0x" + "22" * 32)

        def rpc_side_effect(method, params, preferred_endpoint=None):
            if method == "eth_getBlockReceipts":
                return [other_receipt]  # target_tx missing
            elif method == "eth_getTransactionReceipt":
                return valid_receipt
            return []

        with patch.object(self.gate, "rpc_call", side_effect=rpc_side_effect):
            rc_fallback = observer.get_transaction_receipt(block_num, target_tx, expected_block_hash=block_hash)
            self.assertEqual(rc_fallback["transactionHash"], target_tx)
            self.assertEqual(rc_fallback["_fetch_method"], "drpc_single")

        # Case 3: Both getBlockReceipts and drpc fallback fail -> fail closed, never fake 0 gas
        observer._block_receipts_cache.clear()

        def rpc_fail_all(method, params, preferred_endpoint=None):
            if method == "eth_getBlockReceipts":
                return None
            elif method == "eth_getTransactionReceipt":
                raise RuntimeError("DRPC_500_ERROR")
            return None

        with patch.object(self.gate, "rpc_call", side_effect=rpc_fail_all):
            with self.assertRaises(RuntimeError) as ctx:
                observer.get_transaction_receipt(block_num, target_tx, expected_block_hash=block_hash)
            self.assertIn("RECEIPT_FETCH_FAILED", str(ctx.exception))

    def test_chain_tip_receipt_does_not_skip_block_and_logs_morpho_evidence(self):
        observer = shadow.MorphoBlueShadowObserver(
            gate=self.gate,
            out_dir=self.out_dir,
            runtime_dir=self.runtime_dir,
            max_stall_retries=3,
            max_lag_skip_threshold=300
        )
        block_num = 500
        block_hash = "0x" + "cc" * 32
        tx_hash = "0x" + "33" * 32

        # Mock aggregate3 return for timestamp
        raw_ts_ret = f"{32:064x}" + f"{1:064x}" + f"{32:064x}" + f"{1:064x}" + f"{64:064x}" + f"{32:064x}" + f"{1700000000:064x}"

        morpho_event = {
            "address": shadow.MORPHO_BLUE,
            "topics": [shadow.TOPIC_ACCRUE_INTEREST, "0x" + "11" * 32],
            "data": "0x" + "00" * 32,
            "blockNumber": hex(block_num),
            "blockHash": block_hash,
            "transactionHash": tx_hash,
            "transactionIndex": "0x0",
            "logIndex": "0x1"
        }

        receipt = {
            "transactionHash": tx_hash,
            "blockNumber": hex(block_num),
            "blockHash": block_hash,
            "gasUsed": "0x186a0",
            "effectiveGasPrice": "0x3b9aca00",
            "l1Fee": "0x500"
        }

        def fake_rpc(method, params, preferred_endpoint=None):
            if method == "eth_getLogs":
                return [morpho_event]
            elif method == "eth_call":
                return "0x" + raw_ts_ret
            elif method == "eth_getBlockReceipts":
                return [receipt]
            return None

        with patch.object(self.gate, "rpc_call", side_effect=fake_rpc):
            observer.last_processed_block = 499
            observer.catchup_to_head(500)

            # Block 500 must complete cleanly with 0 gaps
            self.assertEqual(observer.last_processed_block, 500)
            self.assertEqual(observer.blocks_processed, 1)
            self.assertEqual(len(observer.gaps), 0)
            self.assertEqual(observer.blocks_with_morpho_events, 1)
            self.assertEqual(observer.morpho_events_processed, 1)

            # Morpho event evidence must be recorded
            events_file = observer.out_dir / "morpho_events.jsonl"
            self.assertTrue(events_file.exists())
            lines = [json.loads(line) for line in events_file.read_text().splitlines() if line.strip()]
            self.assertEqual(len(lines), 1)
            self.assertEqual(lines[0]["block"], 500)
            self.assertEqual(lines[0]["tx_hash"], tx_hash)
            self.assertEqual(lines[0]["gas_used"], 100000)

    def test_cursor_and_gap_atomic_ordering_and_restart_recovery(self):
        observer = shadow.MorphoBlueShadowObserver(
            gate=self.gate,
            out_dir=self.out_dir,
            runtime_dir=self.runtime_dir
        )
        observer.last_processed_block = 500
        observer.head_block = 1000

        # Record gap [501, 800]
        observer._record_gap_and_advance(501, 800, "ARCHIVE_RANGE_EXCEEDED")
        self.assertEqual(observer.last_processed_block, 800)
        self.assertEqual(len(observer.gaps), 1)

        # Simulate interrupted restart where cursor.json had an older block (e.g. 500),
        # but gaps.jsonl has [501, 800]
        cursor_data = {
            "last_processed_block": 500,
            "blocks_processed": 0,
            "head_block": 1000
        }
        observer.cursor_file.write_text(json.dumps(cursor_data))

        # Start new observer pointing to same directory
        observer2 = shadow.MorphoBlueShadowObserver(
            gate=self.gate,
            out_dir=self.out_dir,
            runtime_dir=self.runtime_dir
        )
        # Must load gap and advance cursor to 800 to never re-process already recorded gap!
        self.assertEqual(observer2.last_processed_block, 800)
        self.assertEqual(len(observer2.gaps), 1)
        self.assertEqual(observer2.gaps[0]["from_block"], 501)
        self.assertEqual(observer2.gaps[0]["to_block"], 800)

    def test_get_block_receipts_wrong_block_or_hash_or_null_fallback_and_drpc_fail_closed(self):
        observer = shadow.MorphoBlueShadowObserver(
            gate=self.gate,
            out_dir=self.out_dir,
            runtime_dir=self.runtime_dir
        )
        target_tx = "0x" + "aa" * 32
        block_num = 2000
        block_hash = "0x" + "11" * 32

        # 1. getBlockReceipts returns wrong blockNumber -> falls back to drpc
        receipt_wrong_block = {
            "transactionHash": target_tx,
            "blockNumber": hex(1999),  # Wrong!
            "blockHash": block_hash,
            "gasUsed": "0x5208",
            "effectiveGasPrice": "0x3b9aca00",
            "l1Fee": "0x100"
        }
        valid_drpc = dict(receipt_wrong_block, blockNumber=hex(block_num))

        def rpc_mock_1(method, params, preferred_endpoint=None):
            if method == "eth_getBlockReceipts":
                return [receipt_wrong_block]
            elif method == "eth_getTransactionReceipt":
                return valid_drpc
            return None

        with patch.object(self.gate, "rpc_call", side_effect=rpc_mock_1):
            rc = observer.get_transaction_receipt(block_num, target_tx, expected_block_hash=block_hash)
            self.assertEqual(rc["_fetch_method"], "drpc_single")
            self.assertEqual(int(rc["blockNumber"], 16), block_num)

        # 2. getBlockReceipts returns null -> falls back to drpc
        observer._block_receipts_cache.clear()
        def rpc_mock_2(method, params, preferred_endpoint=None):
            if method == "eth_getBlockReceipts":
                return None
            elif method == "eth_getTransactionReceipt":
                return valid_drpc
            return None

        with patch.object(self.gate, "rpc_call", side_effect=rpc_mock_2):
            rc = observer.get_transaction_receipt(block_num, target_tx, expected_block_hash=block_hash)
            self.assertEqual(rc["_fetch_method"], "drpc_single")

        # 3. drpc also returns invalid/null -> fail closed, never fake 0 gas
        observer._block_receipts_cache.clear()
        def rpc_mock_3(method, params, preferred_endpoint=None):
            if method == "eth_getBlockReceipts":
                return []
            elif method == "eth_getTransactionReceipt":
                return None
            return None

        with patch.object(self.gate, "rpc_call", side_effect=rpc_mock_3):
            with self.assertRaises(RuntimeError) as ctx:
                observer.get_transaction_receipt(block_num, target_tx, expected_block_hash=block_hash)
            self.assertIn("RECEIPT_FETCH_FAILED", str(ctx.exception))

    def test_transient_429_and_error_recovery_without_skipping_block(self):
        observer = shadow.MorphoBlueShadowObserver(
            gate=self.gate,
            out_dir=self.out_dir,
            runtime_dir=self.runtime_dir,
            max_stall_retries=5
        )
        block_num = 3000
        observer.last_processed_block = block_num - 1
        raw_ts_ret = f"{32:064x}" + f"{1:064x}" + f"{32:064x}" + f"{1:064x}" + f"{64:064x}" + f"{32:064x}" + f"{1700000000:064x}"

        attempts = 0
        def flappy_rpc(method, params, preferred_endpoint=None):
            nonlocal attempts
            if method == "eth_getLogs":
                attempts += 1
                if attempts < 3:
                    raise RuntimeError("HTTP Error 429: Too Many Requests")
                return []
            elif method == "eth_call":
                return "0x" + raw_ts_ret
            return None

        with patch.object(self.gate, "rpc_call", side_effect=flappy_rpc):
            # Simulate poll loop calling catchup_to_head across 3 poll ticks
            observer.catchup_to_head(block_num)  # attempt 1 -> 429
            self.assertEqual(observer.consecutive_block_failures, 1)
            observer.catchup_to_head(block_num)  # attempt 2 -> 429
            self.assertEqual(observer.consecutive_block_failures, 2)
            observer.catchup_to_head(block_num)  # attempt 3 -> recovers!
            # Must successfully process block 3000 without skipping!
            self.assertEqual(observer.last_processed_block, block_num)
            self.assertEqual(observer.consecutive_block_failures, 0)
            self.assertEqual(len(observer.gaps), 0)
            self.assertEqual(observer.blocks_processed, 1)

    def test_head_read_failure_does_not_blind_jump(self):
        observer = shadow.MorphoBlueShadowObserver(
            gate=self.gate,
            out_dir=self.out_dir,
            runtime_dir=self.runtime_dir
        )
        observer.last_processed_block = 4000
        observer.head_block = 4000

        # Simulate invalid/0 head returned on RPC read failure
        observer.catchup_to_head(0)
        self.assertEqual(observer.last_processed_block, 4000)
        self.assertEqual(len(observer.gaps), 0)

    def test_only_out_of_window_getlogs_archive_403_records_gap(self):
        observer = shadow.MorphoBlueShadowObserver(
            gate=self.gate,
            out_dir=self.out_dir,
            runtime_dir=self.runtime_dir,
            max_stall_retries=3,
            max_lag_skip_threshold=300,
            skip_head_offset=5
        )
        observer.last_processed_block = 100
        curr_head = 500

        def archive_fail_rpc(method, params, preferred_endpoint=None):
            if method == "eth_getLogs":
                raise RuntimeError("GETLOGS_ARCHIVE_RANGE_EXCEEDED: eth_getLogs HTTP 403 Archive requests require a personal token")
            return None

        with patch.object(self.gate, "rpc_call", side_effect=archive_fail_rpc):
            observer.catchup_to_head(curr_head)  # attempt 1
            self.assertEqual(len(observer.gaps), 0)
            observer.catchup_to_head(curr_head)  # attempt 2
            self.assertEqual(len(observer.gaps), 0)
            observer.catchup_to_head(curr_head)  # attempt 3 -> records explicit gap [101, 494]
            self.assertEqual(len(observer.gaps), 1)
            self.assertEqual(observer.gaps[0]["from_block"], 101)
            self.assertEqual(observer.gaps[0]["to_block"], 494)
            self.assertEqual(observer.gaps[0]["status"], "UNBACKFILLED_GAP")
            self.assertEqual(observer.last_processed_block, 494)


class TestMorphoMathAndLogic(unittest.TestCase):
    def test_calculate_lif(self):
        lif_86 = shadow.calculate_lif(860_000_000_000_000_000)
        self.assertAlmostEqual(lif_86, 1.043841, places=5)

        lif_625 = shadow.calculate_lif(625_000_000_000_000_000)
        self.assertAlmostEqual(lif_625, 1.126760, places=5)

        lif_0 = shadow.calculate_lif(0)
        self.assertEqual(lif_0, 1.15)

    def test_health_factor_wad_and_to_assets_up(self):
        assets = shadow.to_assets_up(10, 100, 100)
        self.assertEqual(assets, 1)

        col = 10**18
        price = 2500 * 10**36
        lltv = 860 * 10**15
        bs = 1000 * 10**18
        tba = 1000 * 10**18
        tbs = 1000 * 10**18
        hf, borrow_assets, max_borrow = shadow.health_factor_wad(col, price, lltv, bs, tba, tbs)
        self.assertAlmostEqual(hf / shadow.WAD, 2.15, places=2)


class TestRequirementAGetLogsPrefetch(unittest.TestCase):
    def setUp(self):
        self.test_dir = make_test_dir(self._testMethodName)
        self.out_dir = self.test_dir / "out"
        self.runtime_dir = self.test_dir / "runtime"
        self.fast_limiter = shadow.HostRateLimiter(
            self.test_dir / "host_rate.json", min_endpoint_interval=0.0, min_host_interval=0.0
        )
        self.gate = shadow.ConnectionGate(
            gate_state_file=self.runtime_dir / "gate.json",
            host_rate_limiter=self.fast_limiter,
            no_key2=True
        )

    def test_baseline_and_batch_equivalence_and_ordering(self):
        """Verifies baseline per-block getLogs vs batch prefetch yield identical events and deterministic ordering."""
        observer = shadow.MorphoBlueShadowObserver(
            gate=self.gate,
            out_dir=self.out_dir,
            runtime_dir=self.runtime_dir,
            max_logs_range_blocks=16
        )
        observer.head_block = 1005

        sample_raw_logs = [
            {"address": shadow.MORPHO_BLUE, "blockNumber": hex(1002), "transactionIndex": hex(3), "logIndex": hex(1), "blockHash": "0x" + "a1"*32, "transactionHash": "0x" + "b1"*32, "topics": [shadow.TOPIC_BORROW, "0x" + "aa"*32, "0x" + "00"*12 + "bb"*20, "0x" + "00"*12 + "cc"*20], "data": "0x"},
            {"address": shadow.MORPHO_BLUE, "blockNumber": hex(1000), "transactionIndex": hex(1), "logIndex": hex(0), "blockHash": "0x" + "a2"*32, "transactionHash": "0x" + "b2"*32, "topics": [shadow.TOPIC_LIQUIDATE, "0x" + "11"*32, "0x" + "00"*12 + "22"*20, "0x" + "00"*12 + "33"*20], "data": "0x" + "00"*96},
            {"address": shadow.MORPHO_BLUE, "blockNumber": hex(1000), "transactionIndex": hex(0), "logIndex": hex(5), "blockHash": "0x" + "a3"*32, "transactionHash": "0x" + "b3"*32, "topics": [shadow.TOPIC_SUPPLY_COLLATERAL, "0x" + "11"*32, "0x" + "00"*12 + "22"*20, "0x" + "00"*12 + "33"*20], "data": "0x"},
        ]

        with patch.object(self.gate, "rpc_call", return_value=list(sample_raw_logs)) as mock_rpc:
            # Block 1000 triggers range query [1000, 1005] (since head is 1005, capped at head)
            logs_1000 = observer._fetch_morpho_logs_for_block(1000)
            mock_rpc.assert_called_once()
            self.assertEqual(len(logs_1000), 2)
            # Must be sorted by (block, txIndex, logIndex) -> tx 0 log 5 comes before tx 1 log 0
            self.assertEqual(int(logs_1000[0]["transactionIndex"], 16), 0)
            self.assertEqual(int(logs_1000[1]["transactionIndex"], 16), 1)

            # Block 1001 should hit cache without RPC call
            mock_rpc.reset_mock()
            logs_1001 = observer._fetch_morpho_logs_for_block(1001)
            mock_rpc.assert_not_called()
            self.assertEqual(len(logs_1001), 0)

            # Block 1002 should hit cache
            logs_1002 = observer._fetch_morpho_logs_for_block(1002)
            mock_rpc.assert_not_called()
            self.assertEqual(len(logs_1002), 1)
            self.assertEqual(logs_1002[0]["topics"][0], shadow.TOPIC_BORROW)

    def test_getlogs_range_failure_fail_closed_does_not_advance_cursor(self):
        """Range query error fails closed immediately and preserves cursor."""
        observer = shadow.MorphoBlueShadowObserver(
            gate=self.gate,
            out_dir=self.out_dir,
            runtime_dir=self.runtime_dir,
            max_logs_range_blocks=32
        )
        observer.last_processed_block = 500
        observer.head_block = 510

        def fail_getlogs(method, params, preferred_endpoint=None):
            if method == "eth_getLogs":
                raise RuntimeError("RPC_TIMEOUT_GETLOGS")
            return []

        with patch.object(self.gate, "rpc_call", side_effect=fail_getlogs):
            observer.catchup_to_head(510)
            # Must remain at 500 without advancing cursor
            self.assertEqual(observer.last_processed_block, 500)
            self.assertEqual(observer.consecutive_block_failures, 1)


class TestRequirementBMC3AdaptiveFallback(unittest.TestCase):
    def setUp(self):
        self.test_dir = make_test_dir(self._testMethodName)
        self.out_dir = self.test_dir / "out"
        self.runtime_dir = self.test_dir / "runtime"
        self.fast_limiter = shadow.HostRateLimiter(
            self.test_dir / "host_rate.json", min_endpoint_interval=0.0, min_host_interval=0.0
        )
        self.gate = shadow.ConnectionGate(
            gate_state_file=self.runtime_dir / "gate.json",
            host_rate_limiter=self.fast_limiter,
            no_key2=True
        )
        self.observer = shadow.MorphoBlueShadowObserver(
            gate=self.gate,
            out_dir=self.out_dir,
            runtime_dir=self.runtime_dir
        )

    def test_single_bundle_success_normal_path(self):
        """Normal single bundle execution without error."""
        calls = [
            (shadow.MULTICALL3, False, shadow.SEL_MC3_BLOCK_TS),
            (shadow.MORPHO_BLUE, True, shadow.SEL_MARKET + "11"*32)
        ]
        with patch.object(self.gate, "rpc_call", return_value="0x" + "00"*64):
            with patch("tools.onchain_research.gen_c112_base_shadow.decode_aggregate3", return_value=[(True, "0x" + "01"*32), (True, "0x" + "02"*32)]):
                res = self.observer._execute_multicall3_bundle(calls, "0x100")
                self.assertEqual(len(res), 2)
                self.assertTrue(res[0][0])
                self.assertTrue(res[1][0])

    def test_adaptive_bisection_on_408_504_fixture(self):
        """Encountering 408/504 causes adaptive bisection and preserves original order."""
        calls = [
            (shadow.MULTICALL3, False, shadow.SEL_MC3_BLOCK_TS),
            ("0x" + "aa"*20, True, shadow.SEL_PRICE),
            (shadow.MORPHO_BLUE, True, shadow.SEL_MARKET + "11"*32),
            (shadow.MORPHO_BLUE, True, shadow.SEL_POSITION + "11"*32 + "00"*12 + "22"*20)
        ]

        attempt_count = 0
        def side_effect_rpc(method, params, preferred_endpoint=None):
            nonlocal attempt_count
            attempt_count += 1
            if attempt_count == 1:
                raise urllib.error.HTTPError("https://base.drpc.org", 504, "Gateway Timeout", {}, None)
            return "0x1234"

        def mock_decode(res_hex):
            return [(True, "0x11"), (True, "0x22")]

        with patch.object(self.gate, "rpc_call", side_effect=side_effect_rpc):
            with patch("tools.onchain_research.gen_c112_base_shadow.decode_aggregate3", side_effect=mock_decode):
                res = self.observer._execute_multicall3_bundle(calls, "0x100")
                self.assertEqual(len(res), 4)
                self.assertGreaterEqual(attempt_count, 3)


class TestRequirementCArchiveHardBoundary(unittest.TestCase):
    def setUp(self):
        self.test_dir = make_test_dir(self._testMethodName)
        self.out_dir = self.test_dir / "out"
        self.runtime_dir = self.test_dir / "runtime"
        self.fast_limiter = shadow.HostRateLimiter(
            self.test_dir / "host_rate.json", min_endpoint_interval=0.0, min_host_interval=0.0
        )
        self.gate = shadow.ConnectionGate(
            gate_state_file=self.runtime_dir / "gate.json",
            host_rate_limiter=self.fast_limiter,
            no_key2=True
        )

    def test_active_gap_jump_on_hard_boundary_threshold(self):
        """When curr_head - cursor >= 4000, active gap jump triggers with durable write and marks b0_censored."""
        observer = shadow.MorphoBlueShadowObserver(
            gate=self.gate,
            out_dir=self.out_dir,
            runtime_dir=self.runtime_dir,
            max_archive_gap_threshold=4000,
            skip_head_offset=5
        )
        observer.last_processed_block = 1000
        observer.last_head_read_time = time.time()  # fresh head

        curr_head = 5100  # lag = 4100 >= 4000
        observer.catchup_to_head(curr_head)

        # Gap should be recorded [1001, 5094], cursor advances to 5094 (5100 - 5 - 1 = 5094)
        self.assertEqual(len(observer.gaps), 1)
        self.assertEqual(observer.gaps[0]["from_block"], 1001)
        self.assertEqual(observer.gaps[0]["to_block"], 5094)
        self.assertEqual(observer.gaps[0]["status"], "UNBACKFILLED_GAP")
        self.assertEqual(observer.last_processed_block, 5094)
        self.assertTrue(observer._just_jumped_gap)

        # Gap file must be written durably
        gaps_content = (self.out_dir / "gaps.jsonl").read_text(encoding="utf-8")
        self.assertIn("ACTIVE_HARD_BOUNDARY_ARCHIVE_GAP", gaps_content)

    def test_stale_head_refuses_gap_jump_and_sets_unknown_stall(self):
        """When head read time > 30s, refusing blind jump and heartbeat shows UNKNOWN_STALL."""
        observer = shadow.MorphoBlueShadowObserver(
            gate=self.gate,
            out_dir=self.out_dir,
            runtime_dir=self.runtime_dir,
            max_archive_gap_threshold=4000
        )
        observer.last_processed_block = 1000
        observer.last_head_read_time = time.time() - 35.0  # stale > 30s

        curr_head = 5100
        observer.catchup_to_head(curr_head)

        # Must NOT jump
        self.assertEqual(len(observer.gaps), 0)
        self.assertEqual(observer.last_processed_block, 1000)

        # Heartbeat must mark UNKNOWN_STALL
        observer.write_heartbeat()
        hb = json.loads((self.runtime_dir / "heartbeat.json").read_text(encoding="utf-8"))
        self.assertEqual(hb["gap_status"], "UNKNOWN_STALL")
        self.assertTrue(hb["head_stale"])
        self.assertFalse(hb["data_fresh"])

    def test_crash_recovery_order_and_no_regression(self):
        """Crash after writing gaps.jsonl but before cursor.json recovers gracefully without regression."""
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        gaps_file = self.out_dir / "gaps.jsonl"
        gap_record = {
            "from_block": 1001,
            "to_block": 5000,
            "missing_blocks": 4000,
            "status": "UNBACKFILLED_GAP",
            "reason": "CRASH_TEST"
        }
        gaps_file.write_text(json.dumps(gap_record) + "\n", encoding="utf-8")

        # Create new observer with stale cursor file at 1000
        cursor_file = self.runtime_dir / "cursor.json"
        cursor_file.write_text(json.dumps({"last_processed_block": 1000}), encoding="utf-8")

        observer = shadow.MorphoBlueShadowObserver(
            gate=self.gate,
            out_dir=self.out_dir,
            runtime_dir=self.runtime_dir
        )
        # Cursor must advance to max_gap_to = 5000 without regressing
        self.assertEqual(observer.last_processed_block, 5000)
        self.assertEqual(len(observer.gaps), 1)


class TestRequirementDGlobalHttpBudgetAndAudit(unittest.TestCase):
    def setUp(self):
        self.test_dir = make_test_dir(self._testMethodName)
        self.runtime_dir = self.test_dir / "runtime"
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.ledger_path = self.runtime_dir / "ats-http-budget-journal.jsonl"
        self.raw_body_dir = self.runtime_dir / "raw_responses"
        self.fast_limiter = shadow.HostRateLimiter(
            self.test_dir / "host_rate.json", min_endpoint_interval=0.0, min_host_interval=0.0
        )

    def test_http_budget_includes_graphql_and_failed_fallback_and_blocks_on_exhaustion(self):
        """Budget covers GraphQL and failed RPC attempts; raises HTTP_BUDGET_EXHAUSTED once limit is reached."""
        gate = shadow.ConnectionGate(
            gate_state_file=self.runtime_dir / "gate.json",
            host_rate_limiter=self.fast_limiter,
            no_key2=True,
            http_budget=3,
            audit_ledger_path=self.ledger_path,
            raw_body_dir=self.raw_body_dir
        )

        # Attempt 1: mock GraphQL call
        with patch("urllib.request.urlopen") as mock_open:
            mock_resp = MagicMock()
            mock_resp.status = 200
            mock_resp.read.return_value = b'{"data":{"test":1}}'
            mock_open.return_value.__enter__.return_value = mock_resp
            data = gate.graphql_call("{ test }")
            self.assertEqual(data, {"test": 1})
        self.assertEqual(gate.cumulative_attempts, 1)

        # Attempt 2: mock failed RPC call with single endpoint to trigger quick exhaustion
        single_ep_gate = shadow.ConnectionGate(
            endpoints=[("ep1", "https://ep1.test")],
            gate_state_file=self.runtime_dir / "gate.json",
            host_rate_limiter=self.fast_limiter,
            no_key2=True,
            http_budget=3,
            audit_ledger_path=self.ledger_path,
            raw_body_dir=self.raw_body_dir
        )
        single_ep_gate.cumulative_attempts = 1
        with patch.object(single_ep_gate, "_post_keepalive", side_effect=urllib.error.HTTPError("http://err", 500, "Err", {}, None)):
            # Force st consecutive_backoffs >= 3 so it advances without sleeping
            single_ep_gate.endpoint_states["ep1"]["consecutive_backoffs"] = 3
            with self.assertRaises(RuntimeError):
                single_ep_gate.rpc_call("eth_blockNumber", [])
        self.assertGreaterEqual(single_ep_gate.cumulative_attempts, 2)

        gate.cumulative_attempts = single_ep_gate.cumulative_attempts

        # If budget exhausted, dispatch must be blocked
        gate.cumulative_attempts = 3
        with self.assertRaises(RuntimeError) as ctx:
            gate.graphql_call("{ test }")
        self.assertIn("HTTP_BUDGET_EXHAUSTED", str(ctx.exception))

    def test_restart_preserves_cumulative_budget_ledger(self):
        """Audit journal persistence ensures budget cannot be reset by restarting process."""
        record = {
            "attempt_id": "test-000001",
            "alias": "drpc",
            "method": "eth_blockNumber",
            "cumulative_attempts": 1
        }
        self.ledger_path.write_text(json.dumps(record) + "\n" + json.dumps(record) + "\n", encoding="utf-8")

        gate = shadow.ConnectionGate(
            gate_state_file=self.runtime_dir / "gate.json",
            host_rate_limiter=self.fast_limiter,
            no_key2=True,
            http_budget=2,
            audit_ledger_path=self.ledger_path,
            raw_body_dir=self.raw_body_dir
        )
        self.assertEqual(gate.cumulative_attempts, 2)
        with self.assertRaises(RuntimeError) as ctx:
            gate._check_budget()
        self.assertIn("HTTP_BUDGET_EXHAUSTED", str(ctx.exception))

    def test_http_429_triggers_10min_lockout(self):
        """HTTP 429 triggers a 10-minute backoff lock on endpoint."""
        gate = shadow.ConnectionGate(
            gate_state_file=self.runtime_dir / "gate.json",
            host_rate_limiter=self.fast_limiter,
            no_key2=True,
            audit_ledger_path=self.ledger_path,
            raw_body_dir=self.raw_body_dir
        )
        ep_alias = gate.endpoints[0][0]
        t0 = time.time()
        gate._handle_error_backoff(ep_alias, is_429=True)
        st = gate.endpoint_states[ep_alias]
        self.assertGreaterEqual(st["backoff_until"] - t0, 590.0)


def make_mc3_result_hex(items: list) -> str:
    """ABI-encodes Multicall3 aggregate3 return value: (bool success, bytes returnData)[]."""
    head = [f"{32:064x}", f"{len(items):064x}"]
    offsets = []
    blobs = []
    curr_struct_offset = len(items) * 32
    for succ, data_hex in items:
        offsets.append(f"{curr_struct_offset:064x}")
        succ_field = f"{int(succ):064x}"
        offset_to_bytes = f"{64:064x}"
        d_bytes = bytes.fromhex(data_hex.removeprefix("0x"))
        d_len = f"{len(d_bytes):064x}"
        pad = (32 - len(d_bytes) % 32) % 32
        d_padded = d_bytes.hex() + "00" * pad
        blob = succ_field + offset_to_bytes + d_len + d_padded
        blobs.append(blob)
        curr_struct_offset += len(blob) // 2
    return "0x" + "".join(head) + "".join(offsets) + "".join(blobs)


def decode_aggregate3_calls(data_hex: str):
    raw = bytes.fromhex(data_hex.removeprefix("0x").removeprefix(shadow.SEL_AGGREGATE3[2:]))
    arr_offset = int.from_bytes(raw[0:32], "big")
    count = int.from_bytes(raw[arr_offset:arr_offset+32], "big")
    offsets = [int.from_bytes(raw[arr_offset+32+i*32:arr_offset+32+(i+1)*32], "big") for i in range(count)]
    calls = []
    for off in offsets:
        item_start = arr_offset + 32 + off
        target = "0x" + raw[item_start+12:item_start+32].hex()
        allow_fail = int.from_bytes(raw[item_start+32:item_start+64], "big") != 0
        data_rel_offset = int.from_bytes(raw[item_start+64:item_start+96], "big")
        data_start = item_start + data_rel_offset
        data_len = int.from_bytes(raw[data_start:data_start+32], "big")
        call_data = "0x" + raw[data_start+32:data_start+32+data_len].hex()
        calls.append((target, allow_fail, call_data))
    return calls


def respond_mc3(b_num: int, c_data: str, price_map: dict):
    calls = decode_aggregate3_calls(c_data)
    items = []
    m_state = ((0).to_bytes(64, "big") +
               (1000 * shadow.WAD).to_bytes(32, "big") +
               (1000 * shadow.WAD).to_bytes(32, "big") +
               (1700000000 + b_num).to_bytes(32, "big")).hex()
    p_state = ((0).to_bytes(32, "big") +
               (1000 * shadow.WAD).to_bytes(32, "big") +
               (1 * shadow.WAD).to_bytes(32, "big")).hex()

    for target, allow_fail, call_data in calls:
        if call_data.startswith(shadow.SEL_MC3_BLOCK_TS):
            items.append((True, f"0x{(1700000000 + b_num):064x}"))
        elif call_data.startswith(shadow.SEL_PRICE):
            price_val = 2000 * 10**36
            for ep_key, p_val in price_map.items():
                if ep_key.lower().removeprefix("0x") in target.lower():
                    price_val = p_val
                    break
            items.append((True, f"0x{price_val:064x}"))
        elif call_data.startswith(shadow.SEL_MARKET):
            items.append((True, "0x" + m_state))
        elif call_data.startswith(shadow.SEL_POSITION):
            items.append((True, "0x" + p_state))
        else:
            items.append((True, f"0x{(1700000000 + b_num):064x}"))
    return make_mc3_result_hex(items)


class TestRound2CounterexamplesRegression(unittest.TestCase):
    """Rigorous tests specifically covering Round-2 Counterexamples (1 through 7)."""

    def setUp(self):
        self.test_dir = make_test_dir(self._testMethodName)
        self.out_dir = self.test_dir / "out"
        self.runtime_dir = self.test_dir / "runtime"
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.ledger_path = self.runtime_dir / "budget-journal.jsonl"
        self.raw_body_dir = self.runtime_dir / "raw_responses"
        self.fast_limiter = shadow.HostRateLimiter(
            self.test_dir / "host_rate.json", min_endpoint_interval=0.0, min_host_interval=0.0
        )
        self.gate = shadow.ConnectionGate(
            gate_state_file=self.runtime_dir / "gate.json",
            host_rate_limiter=self.fast_limiter,
            no_key2=True,
            audit_ledger_path=self.ledger_path,
            raw_body_dir=self.raw_body_dir
        )

    def test_r2_counterexample_1_budget_pre_reservation_and_concurrency(self):
        """Counterexample 1: PRE reservation before socket HTTP, durable fsync, multi-gate concurrency, fail-closed."""
        shared_ledger = self.runtime_dir / "shared_ledger.jsonl"
        gate_a = shadow.ConnectionGate(
            endpoints=[("ep1", "https://ep1.test")],
            gate_state_file=self.runtime_dir / "gate_a.json",
            host_rate_limiter=self.fast_limiter,
            no_key2=True,
            http_budget=2,
            audit_ledger_path=shared_ledger,
            raw_body_dir=self.raw_body_dir
        )
        gate_b = shadow.ConnectionGate(
            endpoints=[("ep1", "https://ep1.test")],
            gate_state_file=self.runtime_dir / "gate_b.json",
            host_rate_limiter=self.fast_limiter,
            no_key2=True,
            http_budget=2,
            audit_ledger_path=shared_ledger,
            raw_body_dir=self.raw_body_dir
        )

        checked_pre_at_dispatch = False

        def mock_post_check_ledger(alias, url, payload, *args, **kwargs):
            nonlocal checked_pre_at_dispatch
            self.assertTrue(shared_ledger.exists(), "Ledger must exist before HTTP socket dispatch")
            lines = [json.loads(line) for line in shared_ledger.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertGreater(len(lines), 0)
            self.assertEqual(lines[-1]["status"], "PRE", "Last record must be PRE reservation at dispatch")
            checked_pre_at_dispatch = True
            return 200, b'{"jsonrpc":"2.0","id":1,"result":"0x1"}'

        with patch.object(gate_a, "_post_keepalive", side_effect=mock_post_check_ledger):
            res_a = gate_a.rpc_call("eth_blockNumber", [])
            self.assertEqual(res_a, "0x1")
            self.assertTrue(checked_pre_at_dispatch)

        # gate_b shares the same ledger, performs attempt 2
        with patch.object(gate_b, "_post_keepalive", return_value=(200, b'{"jsonrpc":"2.0","id":1,"result":"0x2"}')):
            res_b = gate_b.rpc_call("eth_blockNumber", [])
            self.assertEqual(res_b, "0x2")

        # Now 2 attempts are reserved. Attempt 3 from either gate must be blocked before socket dispatch!
        with patch.object(gate_a, "_post_keepalive") as mock_post_blocked:
            with self.assertRaises(shadow.HttpBudgetExhaustedError):
                gate_a.rpc_call("eth_blockNumber", [])
            mock_post_blocked.assert_not_called()

        with patch.object(gate_b, "_post_keepalive") as mock_post_blocked_b:
            with self.assertRaises(shadow.HttpBudgetExhaustedError):
                gate_b.rpc_call("eth_blockNumber", [])
            mock_post_blocked_b.assert_not_called()

        # Restarting a new gate instance must restore cumulative attempts based on PRE records
        gate_c = shadow.ConnectionGate(
            endpoints=[("ep1", "https://ep1.test")],
            gate_state_file=self.runtime_dir / "gate_c.json",
            host_rate_limiter=self.fast_limiter,
            no_key2=True,
            http_budget=2,
            audit_ledger_path=shared_ledger,
            raw_body_dir=self.raw_body_dir
        )
        self.assertEqual(gate_c.cumulative_attempts, 2)
        with self.assertRaises(shadow.HttpBudgetExhaustedError):
            gate_c._check_budget()

    def test_r2_counterexample_2_raw_body_untruncated_70kb_and_1mb(self):
        """Counterexample 2: raw response saving must NOT truncate at 65536 bytes; whole SHA and length match."""
        # 1. 70,000 bytes fixture
        big_70k = b'{"jsonrpc":"2.0","id":1,"result":"' + (b'x' * 69900) + b'"}'
        big_70k_len = len(big_70k)
        sha_70k = shadow.hashlib.sha256(big_70k).hexdigest()

        # 2. 1.09 MB fixture
        big_1mb = b'{"jsonrpc":"2.0","id":1,"result":"' + (b'y' * 1090000) + b'"}'
        big_1mb_len = len(big_1mb)
        sha_1mb = shadow.hashlib.sha256(big_1mb).hexdigest()

        with patch.object(self.gate, "_post_keepalive", side_effect=[(200, big_70k), (200, big_1mb)]):
            self.gate.rpc_call("eth_call", [{"to": shadow.MULTICALL3, "data": "0x"}, "latest"])
            self.gate.rpc_call("eth_getTransactionReceipt", ["0x123"])

        # Check 70k file
        file_70k = self.raw_body_dir / f"{sha_70k}.bin"
        self.assertTrue(file_70k.exists(), "70k raw body file must exist")
        bytes_70k_disk = file_70k.read_bytes()
        self.assertEqual(len(bytes_70k_disk), big_70k_len, f"Expected {big_70k_len} bytes, got {len(bytes_70k_disk)}")
        self.assertEqual(shadow.hashlib.sha256(bytes_70k_disk).hexdigest(), sha_70k)

        # Check 1.09MB file
        file_1mb = self.raw_body_dir / f"{sha_1mb}.bin"
        self.assertTrue(file_1mb.exists(), "1.09MB raw body file must exist")
        bytes_1mb_disk = file_1mb.read_bytes()
        self.assertEqual(len(bytes_1mb_disk), big_1mb_len, f"Expected {big_1mb_len} bytes, got {len(bytes_1mb_disk)}")
        self.assertEqual(shadow.hashlib.sha256(bytes_1mb_disk).hexdigest(), sha_1mb)

    def test_r2_counterexample_3_morpho_logs_fail_closed_and_cache_retry_safety(self):
        """Counterexample 3: Fail closed on None, wrong address/topic, missing fields, out of range; cache retry preserves events."""
        observer = shadow.MorphoBlueShadowObserver(
            gate=self.gate,
            out_dir=self.out_dir,
            runtime_dir=self.runtime_dir,
            max_logs_range_blocks=10
        )
        observer.last_processed_block = 999
        observer.head_block = 1005

        # 1. RPC returns None -> Fail closed (cannot treat None as [])
        with patch.object(self.gate, "rpc_call", return_value=None):
            with self.assertRaises(RuntimeError) as ctx:
                observer._fetch_morpho_logs_for_block(1000)
            self.assertIn("GETLOGS_FAILED", str(ctx.exception))
            self.assertEqual(len(observer._logs_prefetch_cache), 0)

        # 2. Wrong address -> Fail closed
        bad_addr_log = [{
            "address": "0x1111111111111111111111111111111111111111",
            "topics": [shadow.TOPIC_BORROW],
            "blockNumber": hex(1000),
            "transactionIndex": "0x0",
            "logIndex": "0x0",
            "blockHash": "0x" + "aa"*32,
            "transactionHash": "0x" + "bb"*32
        }]
        with patch.object(self.gate, "rpc_call", return_value=bad_addr_log):
            with self.assertRaises(RuntimeError) as ctx:
                observer._fetch_morpho_logs_for_block(1000)
            self.assertIn("GETLOGS_WRONG_ADDRESS", str(ctx.exception))

        # 3. Wrong topic -> Fail closed
        bad_topic_log = [{
            "address": shadow.MORPHO_BLUE,
            "topics": ["0xdeadbeef00000000000000000000000000000000000000000000000000000000"],
            "blockNumber": hex(1000),
            "transactionIndex": "0x0",
            "logIndex": "0x0",
            "blockHash": "0x" + "aa"*32,
            "transactionHash": "0x" + "bb"*32
        }]
        with patch.object(self.gate, "rpc_call", return_value=bad_topic_log):
            with self.assertRaises(RuntimeError) as ctx:
                observer._fetch_morpho_logs_for_block(1000)
            self.assertIn("GETLOGS_WRONG_TOPIC", str(ctx.exception))

        # 4. Out of range log -> Fail closed
        out_of_range_log = [{
            "address": shadow.MORPHO_BLUE,
            "topics": [shadow.TOPIC_BORROW],
            "blockNumber": hex(1020),  # beyond requested range [1000, 1005]
            "transactionIndex": "0x0",
            "logIndex": "0x0",
            "blockHash": "0x" + "aa"*32,
            "transactionHash": "0x" + "bb"*32
        }]
        with patch.object(self.gate, "rpc_call", return_value=out_of_range_log):
            with self.assertRaises(RuntimeError) as ctx:
                observer._fetch_morpho_logs_for_block(1000)
            self.assertIn("GETLOGS_OUT_OF_RANGE", str(ctx.exception))

        # 5. Cache retry safety: failed block processing does NOT evict cache
        valid_logs_range = [{
            "address": shadow.MORPHO_BLUE,
            "topics": [shadow.TOPIC_BORROW, "0x" + "11"*32, "0x" + "00"*12 + "22"*20, "0x" + "00"*12 + "33"*20],
            "blockNumber": hex(1000),
            "transactionIndex": "0x0",
            "logIndex": "0x0",
            "blockHash": "0x" + "aa"*32,
            "transactionHash": "0x" + "bb"*32
        }]
        # First call loads cache
        with patch.object(self.gate, "rpc_call", return_value=valid_logs_range):
            logs = observer._fetch_morpho_logs_for_block(1000)
            self.assertEqual(len(logs), 1)
            # The log must still be in cache!
            self.assertIn(1000, observer._logs_prefetch_cache)

        # If block 1000 processing fails, second attempt reads from cache without losing event
        logs_retry = observer._fetch_morpho_logs_for_block(1000)
        self.assertEqual(len(logs_retry), 1)

        # Only when block is successfully confirmed processed is it evicted
        observer._confirm_block_processed(1000)
        self.assertNotIn(1000, observer._logs_prefetch_cache)

    def test_r2_counterexample_4_real_gate_408_bisection_and_cross_process_429(self):
        """Counterexample 4: Real ConnectionGate path preserving 408 structure for adaptive bisection, not generic exhausted."""
        gate = shadow.ConnectionGate(
            endpoints=[("publicnode", "https://publicnode.test"), ("drpc", "https://drpc.test")],
            gate_state_file=self.runtime_dir / "gate.json",
            host_rate_limiter=self.fast_limiter,
            no_key2=True
        )
        observer = shadow.MorphoBlueShadowObserver(
            gate=gate,
            out_dir=self.out_dir,
            runtime_dir=self.runtime_dir
        )

        calls = [
            (shadow.MULTICALL3, True, "0x0f28c97d"),
            (shadow.MORPHO_BLUE, True, "0x5c60e39a" + "11" * 32),
            (shadow.MORPHO_BLUE, True, "0x5c60e39a" + "22" * 32),
            (shadow.MORPHO_BLUE, True, "0x5c60e39a" + "33" * 32),
            (shadow.MORPHO_BLUE, True, "0x5c60e39a" + "44" * 32),
            (shadow.MORPHO_BLUE, True, "0x5c60e39a" + "55" * 32),
            (shadow.MORPHO_BLUE, True, "0x5c60e39a" + "66" * 32),
            (shadow.MORPHO_BLUE, True, "0x5c60e39a" + "77" * 32)
        ]

        attempt_payload_sizes = []

        def mock_post(alias, url, payload, *args, **kwargs):
            attempt_payload_sizes.append(len(payload))
            # If payload contains 8 calls (length ~3783 > 2500), simulate gateway 408 timeout
            if len(payload) > 2500:
                return 408, b'{"error":{"code":-32000,"message":"Gateway Timeout (408)"}}'
            # Smaller chunks succeed
            req = json.loads(payload.decode("utf-8"))
            c_data = req["params"][0]["data"]
            call_cnt = int(c_data[10+64:10+128], 16)
            items = [(True, "0x" + "12345678" * 8) for _ in range(call_cnt)]
            encoded_res = make_mc3_result_hex(items)
            return 200, json.dumps({"jsonrpc": "2.0", "id": 1, "result": encoded_res}).encode()

        with patch.object(gate, "_post_keepalive", side_effect=mock_post):
            decoded = observer._execute_multicall3_bundle(calls, "0x100")
            self.assertEqual(len(decoded), 8)
            for succ, data in decoded:
                self.assertTrue(succ)
                self.assertGreater(len(data), 0)

        # Verify that payloads were bisected (not 3 identical large payloads!)
        self.assertGreater(len(attempt_payload_sizes), 1)
        self.assertTrue(any(s < attempt_payload_sizes[0] for s in attempt_payload_sizes))

        # Test cross-process 429 lockout
        gate._handle_error_backoff("publicnode", is_429=True)
        rem = self.fast_limiter.get_endpoint_pause_remaining("publicnode")
        self.assertGreater(rem, 500.0)

        # Another gate instance in a separate "process" must read the shared lockout
        gate2 = shadow.ConnectionGate(
            endpoints=[("publicnode", "https://publicnode.test"), ("drpc", "https://drpc.test")],
            gate_state_file=self.runtime_dir / "gate2.json",
            host_rate_limiter=self.fast_limiter,
            no_key2=True
        )
        gate2._check_and_advance_endpoint("eth_call")
        # Must have rotated away from publicnode
        self.assertEqual(gate2.endpoints[gate2.active_endpoint_idx][0], "drpc")

    def test_r2_counterexample_5_baseline_vs_prefetch_e2e_equivalence(self):
        """Counterexample 5: Comprehensive E2E equivalence between Baseline (range=1) and Prefetch (range=16).

        Tests: empty block price drop triggering B0, multi-log single tx, receipt gas/l1Fee, multi-market,
        and transactional fail-closed on error without committing partial state.
        """
        # Shared test fixtures for blocks 100..103
        mid1 = "0x" + "11" * 32
        mid2 = "0x" + "22" * 32
        borrower1 = "0x" + "aa" * 20
        borrower2 = "0x" + "bb" * 20

        # Market setup
        markets_init = {
            mid1: {
                "market_id": mid1, "lltv": int(0.85 * shadow.WAD), "oracle": "0x" + "01"*20,
                "loan_decimals": 18, "collateral_decimals": 18, "oracle_price": 2000 * 10**18,
                "total_borrow_assets": 1000 * shadow.WAD, "total_borrow_shares": 1000 * shadow.WAD, "last_update": 1700000000
            },
            mid2: {
                "market_id": mid2, "lltv": int(0.80 * shadow.WAD), "oracle": "0x" + "02"*20,
                "loan_decimals": 18, "collateral_decimals": 18, "oracle_price": 100 * 10**18,
                "total_borrow_assets": 500 * shadow.WAD, "total_borrow_shares": 500 * shadow.WAD, "last_update": 1700000000
            }
        }
        # Position setup: borrower1 initially healthy (HF > 1)
        positions_init = {
            (mid1, borrower1): {
                "market_id": mid1, "borrower": borrower1, "collateral": 1 * shadow.WAD,
                "borrow_shares": int(1600 * shadow.WAD), "last_hf": 1.0625, "hf_src": "chain", "postgap_healthy_seen": True, "last_chain_block": 99
            }
        }

        # Block 100: Empty block (no logs), but oracle price drops from 2000 to 1500 -> HF drops to 0.7968 -> B0!
        # Block 101: Multi-log tx (Supply + Borrow)
        # Block 102: Liquidate event with receipt having gasUsed=150000, l1Fee=30000
        # Block 103: Multi-market event

        def run_observer_mode(max_range: int):
            out_d = self.test_dir / f"out_mode_{max_range}"
            rt_d = self.test_dir / f"rt_mode_{max_range}"
            out_d.mkdir(parents=True, exist_ok=True)
            rt_d.mkdir(parents=True, exist_ok=True)

            gate = shadow.ConnectionGate(
                gate_state_file=rt_d / "gate.json",
                host_rate_limiter=self.fast_limiter,
                no_key2=True
            )
            obs = shadow.MorphoBlueShadowObserver(
                gate=gate,
                out_dir=out_d,
                runtime_dir=rt_d,
                max_logs_range_blocks=max_range
            )
            obs.markets = {k: dict(v) for k, v in markets_init.items()}
            obs.positions = {k: dict(v) for k, v in positions_init.items()}
            obs.last_processed_block = 99
            obs.head_block = 104

            # Mock RPC responses
            def mock_rpc(method, params, preferred_endpoint=None, **kwargs):
                if method == "eth_getLogs":
                    q = params[0]
                    fb = int(q["fromBlock"], 16)
                    tb = int(q["toBlock"], 16)
                    logs_out = []
                    # Block 101 event
                    if fb <= 101 <= tb:
                        logs_out.append({
                            "address": shadow.MORPHO_BLUE, "blockNumber": hex(101), "transactionIndex": "0x0", "logIndex": "0x0",
                            "blockHash": "0x" + "a1"*32, "transactionHash": "0x" + "t1"*32,
                            "topics": [shadow.TOPIC_SUPPLY_COLLATERAL, mid1, "0x" + "00"*12 + borrower1[2:], "0x" + "00"*12 + borrower1[2:]],
                            "data": "0x"
                        })
                        logs_out.append({
                            "address": shadow.MORPHO_BLUE, "blockNumber": hex(101), "transactionIndex": "0x0", "logIndex": "0x1",
                            "blockHash": "0x" + "a1"*32, "transactionHash": "0x" + "t1"*32,
                            "topics": [shadow.TOPIC_BORROW, mid1, "0x" + "00"*12 + borrower1[2:], "0x" + "00"*12 + borrower1[2:]],
                            "data": "0x"
                        })
                    # Block 102 event
                    if fb <= 102 <= tb:
                        liq_data = f"{1000*shadow.WAD:064x}" + f"{1000*shadow.WAD:064x}" + f"{1*shadow.WAD:064x}"
                        logs_out.append({
                            "address": shadow.MORPHO_BLUE, "blockNumber": hex(102), "transactionIndex": "0x0", "logIndex": "0x0",
                            "blockHash": "0x" + "a2"*32, "transactionHash": "0x" + "t2"*32,
                            "topics": [shadow.TOPIC_LIQUIDATE, mid1, "0x" + "00"*12 + "99"*20, "0x" + "00"*12 + borrower1[2:]],
                            "data": "0x" + liq_data
                        })
                    # Block 103 event
                    if fb <= 103 <= tb:
                        logs_out.append({
                            "address": shadow.MORPHO_BLUE, "blockNumber": hex(103), "transactionIndex": "0x0", "logIndex": "0x0",
                            "blockHash": "0x" + "a3"*32, "transactionHash": "0x" + "t3"*32,
                            "topics": [shadow.TOPIC_BORROW, mid2, "0x" + "00"*12 + borrower2[2:], "0x" + "00"*12 + borrower2[2:]],
                            "data": "0x"
                        })
                    return logs_out

                elif method == "eth_call":
                    req = params[0]
                    c_data = req.get("data", "")
                    b_num = int(params[1], 16)
                    call_cnt = int(c_data[10+64:10+128], 16)
                    price_val = 1500 * 10**18 if b_num == 100 else 2000 * 10**18
                    m_state = ((0).to_bytes(64, "big") +
                               (1000 * shadow.WAD).to_bytes(32, "big") +
                               (1000 * shadow.WAD).to_bytes(32, "big") +
                               (1700000000 + b_num).to_bytes(32, "big")).hex()
                    p_state = ((0).to_bytes(32, "big") +
                               int(1600 * shadow.WAD).to_bytes(32, "big") +
                               (1 * shadow.WAD).to_bytes(32, "big")).hex()
                    items = [(True, f"0x{(1700000000 + b_num):064x}")]
                    if call_cnt == 3:
                        items.append((True, f"0x{price_val:064x}"))
                        items.append((True, "0x" + m_state))
                    elif call_cnt == 4:
                        items.append((True, f"0x{price_val:064x}"))
                        items.append((True, "0x" + m_state))
                        items.append((True, "0x" + p_state))
                    elif call_cnt == 6:
                        items.append((True, f"0x{price_val:064x}"))
                        items.append((True, "0x" + m_state))
                        items.append((True, f"0x{price_val:064x}"))
                        items.append((True, "0x" + m_state))
                        items.append((True, "0x" + p_state))
                    else:
                        for _ in range(1, call_cnt):
                            items.append((True, f"0x{price_val:064x}"))
                    return make_mc3_result_hex(items)

                elif method == "eth_getBlockReceipts":
                    b_num = int(params[0], 16)
                    if b_num == 101:
                        return [{
                            "transactionHash": "0x" + "t1"*32, "blockNumber": hex(101), "blockHash": "0x" + "a1"*32,
                            "gasUsed": "0x186a0", "effectiveGasPrice": "0x3b9aca00", "l1Fee": "0x0"
                        }]
                    elif b_num == 102:
                        return [{
                            "transactionHash": "0x" + "t2"*32, "blockNumber": hex(102), "blockHash": "0x" + "a2"*32,
                            "gasUsed": hex(150000), "effectiveGasPrice": hex(1000000000), "l1Fee": hex(30000)
                        }]
                    elif b_num == 103:
                        return [{
                            "transactionHash": "0x" + "t3"*32, "blockNumber": hex(103), "blockHash": "0x" + "a3"*32,
                            "gasUsed": "0x186a0", "effectiveGasPrice": "0x3b9aca00", "l1Fee": "0x0"
                        }]
                    return []

                return None

            with patch.object(gate, "rpc_call", side_effect=mock_rpc):
                # Process blocks 100, 101, 102, 103
                for b in range(100, 104):
                    obs.process_block(b)

            return obs, out_d

        obs_base, out_base = run_observer_mode(max_range=1)
        obs_pref, out_pref = run_observer_mode(max_range=16)

        # Assert identical results across baseline and prefetch
        self.assertEqual(obs_base.last_processed_block, obs_pref.last_processed_block)

        def clean_rec(r):
            return {k: v for k, v in r.items() if k not in ("observed_at_utc", "lag_sec")}

        cleaned_base_b0 = {k: clean_rec(v) for k, v in obs_base.b0_transitions.items()}
        cleaned_pref_b0 = {k: clean_rec(v) for k, v in obs_pref.b0_transitions.items()}
        self.assertEqual(cleaned_base_b0, cleaned_pref_b0)
        self.assertIn((mid1, borrower1), obs_base.b0_transitions)
        self.assertEqual(obs_base.b0_transitions[(mid1, borrower1)]["first_liq_block_B0"], 100)
        self.assertEqual(obs_base.total_liquidations, obs_pref.total_liquidations)
        self.assertEqual(obs_base.total_liquidations, 1)

        # Output files must be semantically identical
        base_b0 = [clean_rec(json.loads(x)) for x in (out_base / "positions_liq.jsonl").read_text().splitlines() if x.strip()]
        pref_b0 = [clean_rec(json.loads(x)) for x in (out_pref / "positions_liq.jsonl").read_text().splitlines() if x.strip()]
        self.assertEqual(base_b0, pref_b0)

        base_liqs = [clean_rec(json.loads(x)) for x in (out_base / "liquidations.jsonl").read_text().splitlines() if x.strip()]
        pref_liqs = [clean_rec(json.loads(x)) for x in (out_pref / "liquidations.jsonl").read_text().splitlines() if x.strip()]
        self.assertEqual(base_liqs, pref_liqs)

    def test_r2_counterexample_6_active_gap_boundary_fresh_head_and_postgap_censorship(self):
        """Counterexample 6: Active hard boundary gap jump requires fresh head; post-gap censorship across restart."""
        observer = shadow.MorphoBlueShadowObserver(
            gate=self.gate,
            out_dir=self.out_dir,
            runtime_dir=self.runtime_dir,
            max_archive_gap_threshold=4000,
            skip_head_offset=5
        )
        mid_a = "0x" + "11" * 32
        mid_c = "0x" + "22" * 32
        borrower_a = "0x" + "aa" * 20
        borrower_c = "0x" + "cc" * 20

        observer.markets = {
            mid_a: {
                "market_id": mid_a, "lltv": int(0.85 * shadow.WAD), "oracle": "0x" + "01"*20,
                "loan_decimals": 18, "collateral_decimals": 18, "oracle_price": 2000 * 10**36,
                "total_borrow_assets": 1000 * shadow.WAD, "total_borrow_shares": 1000 * shadow.WAD, "last_update": 1700000000
            },
            mid_c: {
                "market_id": mid_c, "lltv": int(0.85 * shadow.WAD), "oracle": "0x" + "02"*20,
                "loan_decimals": 18, "collateral_decimals": 18, "oracle_price": 2000 * 10**36,
                "total_borrow_assets": 1000 * shadow.WAD, "total_borrow_shares": 1000 * shadow.WAD, "last_update": 1700000000
            }
        }
        observer.positions = {
            (mid_a, borrower_a): {"market_id": mid_a, "borrower": borrower_a, "collateral": 1 * shadow.WAD, "borrow_shares": 1000 * shadow.WAD, "last_hf": 1.7, "hf_src": "chain", "postgap_healthy_seen": True},
            (mid_c, borrower_c): {"market_id": mid_c, "borrower": borrower_c, "collateral": 1 * shadow.WAD, "borrow_shares": 1000 * shadow.WAD, "last_hf": 1.7, "hf_src": "chain", "postgap_healthy_seen": True}
        }
        observer.last_processed_block = 1000
        observer.last_head_read_time = time.time()  # fresh head

        curr_head = 6000  # lag 5000 >= 4000
        observer.catchup_to_head(curr_head)

        # Gap should be recorded: [1001, 5994]
        self.assertEqual(len(observer.gaps), 1)
        self.assertEqual(observer.gaps[0]["to_block"], 5994)
        self.assertEqual(observer.last_processed_block, 5994)

        # Positions must have postgap_healthy_seen reset
        self.assertFalse(observer.positions[(mid_a, borrower_a)]["postgap_healthy_seen"])
        self.assertFalse(observer.positions[(mid_c, borrower_c)]["postgap_healthy_seen"])

        # Simulate restart: new observer instance loading from disk
        obs_restarted = shadow.MorphoBlueShadowObserver(
            gate=self.gate,
            out_dir=self.out_dir,
            runtime_dir=self.runtime_dir,
            max_archive_gap_threshold=4000,
            skip_head_offset=5
        )
        self.assertEqual(obs_restarted.last_processed_block, 5994)
        self.assertEqual(len(obs_restarted.gaps), 1)
        obs_restarted.markets = dict(observer.markets)
        obs_restarted.positions = dict(observer.positions)

        # Mock block 5995: mid_a drops to HF < 1 on first postgap evaluation -> b0_censored = True
        log_5995 = [{
            "address": shadow.MORPHO_BLUE, "blockNumber": hex(5995), "transactionIndex": "0x0", "logIndex": "0x0",
            "blockHash": "0x" + "a1"*32, "transactionHash": "0x" + "t1"*32,
            "topics": [shadow.TOPIC_BORROW, mid_a, "0x" + "00"*12 + borrower_a[2:], "0x" + "00"*12 + borrower_a[2:]],
            "data": "0x"
        }]
        market_state_hex = (
            (0).to_bytes(64, "big") +
            (1000 * shadow.WAD).to_bytes(32, "big") +
            (1000 * shadow.WAD).to_bytes(32, "big") +
            (1700005995).to_bytes(32, "big")
        ).hex()
        pos_state_a = (
            (0).to_bytes(32, "big") +
            (1000 * shadow.WAD).to_bytes(32, "big") +
            (1 * shadow.WAD).to_bytes(32, "big")
        ).hex()
        raw_mc3_5995 = make_mc3_result_hex([
            (True, f"0x{1700005995:064x}"),
            (True, f"0x{(1000 * 10**36):064x}"), # mid_a price drops
            (True, "0x" + market_state_hex),
            (True, "0x" + pos_state_a)
        ])

        def rpc_5995(method, params, **kwargs):
            if method == "eth_getLogs":
                return log_5995
            elif method == "eth_getBlockReceipts":
                return [{
                    "transactionHash": "0x" + "t1"*32, "blockNumber": hex(5995), "blockHash": "0x" + "a1"*32,
                    "gasUsed": "0x186a0", "effectiveGasPrice": "0x3b9aca00", "l1Fee": "0x0"
                }]
            elif method == "eth_call":
                return respond_mc3(5995, params[0]["data"], {"01"*20: 1000 * 10**36, "02"*20: 2000 * 10**36})
            return []

        with patch.object(self.gate, "rpc_call", side_effect=rpc_5995):
            obs_restarted.process_block(5995)

        # borrower_a transitioned to HF < 1 on postgap, must be marked b0_censored = True!
        b0_rec_a = obs_restarted.b0_transitions.get((mid_a, borrower_a))
        self.assertIsNotNone(b0_rec_a)
        self.assertTrue(b0_rec_a["b0_censored"], "First post-gap evaluation without observing healthy state must be censored")

        # In later block 6000: mid_c is touched and observed healthy first (HF = 1.7)
        log_6000 = [{
            "address": shadow.MORPHO_BLUE, "blockNumber": hex(6000), "transactionIndex": "0x0", "logIndex": "0x0",
            "blockHash": "0x" + "a2"*32, "transactionHash": "0x" + "t2"*32,
            "topics": [shadow.TOPIC_SUPPLY_COLLATERAL, mid_c, "0x" + "00"*12 + borrower_c[2:], "0x" + "00"*12 + borrower_c[2:]],
            "data": "0x"
        }]

        def rpc_6000(method, params, **kwargs):
            if method == "eth_getLogs":
                return log_6000
            elif method == "eth_getBlockReceipts":
                return [{
                    "transactionHash": "0x" + "t2"*32, "blockNumber": hex(6000), "blockHash": "0x" + "a2"*32,
                    "gasUsed": "0x186a0", "effectiveGasPrice": "0x3b9aca00", "l1Fee": "0x0"
                }]
            elif method == "eth_call":
                return respond_mc3(6000, params[0]["data"], {"01"*20: 1000 * 10**36, "02"*20: 2000 * 10**36})
            return []

        with patch.object(self.gate, "rpc_call", side_effect=rpc_6000):
            obs_restarted.process_block(6000)

        self.assertTrue(obs_restarted.positions[(mid_c, borrower_c)]["postgap_healthy_seen"])

        # Then at block 6001: mid_c price drops -> genuine liquidation transition!
        log_6001 = [{
            "address": shadow.MORPHO_BLUE, "blockNumber": hex(6001), "transactionIndex": "0x0", "logIndex": "0x0",
            "blockHash": "0x" + "a3"*32, "transactionHash": "0x" + "t3"*32,
            "topics": [shadow.TOPIC_BORROW, mid_c, "0x" + "00"*12 + borrower_c[2:], "0x" + "00"*12 + borrower_c[2:]],
            "data": "0x"
        }]

        def rpc_6001(method, params, **kwargs):
            if method == "eth_getLogs":
                return log_6001
            elif method == "eth_getBlockReceipts":
                return [{
                    "transactionHash": "0x" + "t3"*32, "blockNumber": hex(6001), "blockHash": "0x" + "a3"*32,
                    "gasUsed": "0x186a0", "effectiveGasPrice": "0x3b9aca00", "l1Fee": "0x0"
                }]
            elif method == "eth_call":
                return respond_mc3(6001, params[0]["data"], {"01"*20: 1000 * 10**36, "02"*20: 1000 * 10**36})
            return []

        with patch.object(self.gate, "rpc_call", side_effect=rpc_6001):
            obs_restarted.process_block(6001)

        b0_rec_c = obs_restarted.b0_transitions.get((mid_c, borrower_c))
        self.assertIsNotNone(b0_rec_c)
        self.assertFalse(b0_rec_c["b0_censored"], "Position observed healthy postgap before transitioning must NOT be censored")

    def test_r2_counterexample_7_heartbeat_unknown_stall_and_clean_exit(self):
        """Counterexample 7: Heartbeat UNKNOWN_STALL when head is stale, and budget exhausted terminal exit."""
        observer = shadow.MorphoBlueShadowObserver(
            gate=self.gate,
            out_dir=self.out_dir,
            runtime_dir=self.runtime_dir
        )
        observer.last_processed_block = 1000
        observer.last_head_read_time = 0.0  # never read or stale

        observer.write_heartbeat()
        hb = json.loads((self.runtime_dir / "heartbeat.json").read_text(encoding="utf-8"))
        self.assertEqual(hb["gap_status"], "UNKNOWN_STALL")
        self.assertTrue(hb["head_stale"])
        self.assertFalse(hb["data_fresh"])

        # Terminal stop on budget exhaustion
        with patch.object(self.gate, "rpc_call", side_effect=shadow.HttpBudgetExhaustedError("BUDGET_EXHAUSTED")):
            observer.catchup_to_head(1005)
            self.assertTrue(observer.stop_requested)
            self.assertEqual(len(observer.gaps), 0, "Budget exhausted must not record fake gap")

        # Test every-poll heartbeat during run loop (Requirement: P1-ADDENDUM-1256Z-CN)
        hb_calls = 0
        original_write_hb = observer.write_heartbeat
        def counting_hb():
            nonlocal hb_calls
            hb_calls += 1
            original_write_hb()

        poll_heads = ["0x3e8", "0x3e9", "0x3ea"]
        head_idx = 0
        def fake_rpc(method, params, **kwargs):
            nonlocal head_idx
            if method == "eth_blockNumber":
                if head_idx < len(poll_heads):
                    res = poll_heads[head_idx]
                    head_idx += 1
                    return res
                return "0x3ea"
            elif method == "eth_getLogs":
                return []
            return "0x0"

        with patch.object(observer, "bootstrap_universe"):
            with patch.object(self.gate, "rpc_call", side_effect=fake_rpc):
                with patch.object(observer, "write_heartbeat", side_effect=counting_hb):
                    with patch("time.sleep", return_value=None):
                        # Force stop after 3 polls
                        observer.stop_requested = False
                        def stop_after_3():
                            counting_hb()
                            if hb_calls >= 3:
                                observer.stop_requested = True
                        with patch.object(observer, "write_heartbeat", side_effect=stop_after_3):
                            observer.run(max_duration_sec=30.0)

        self.assertGreaterEqual(hb_calls, 3, "Heartbeat must be emitted unconditionally on every poll cycle")
        hb_final = json.loads((self.runtime_dir / "heartbeat.json").read_text(encoding="utf-8"))
        self.assertIn("timestamp_utc", hb_final)
        self.assertIn("head_block", hb_final)
        self.assertIn("lag_blocks", hb_final)
        self.assertIn("head_stale", hb_final)


if __name__ == "__main__":
    unittest.main()
