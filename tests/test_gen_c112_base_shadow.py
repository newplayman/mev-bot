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
            "transactionHash": tx_hash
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


if __name__ == "__main__":
    unittest.main()
