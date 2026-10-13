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

import datetime as dt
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



class TestMulticallChunkingAndBatchSlicing(unittest.TestCase):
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
            endpoints=[("drpc", "https://mock.drpc.org"), ("publicnode", "https://mock.publicnode.com")],
            gate_state_file=self.runtime_dir / "gate.json",
            host_rate_limiter=self.fast_limiter,
            no_key2=True
        )

    def _encode_aggregate3_return(self, items):
        count = len(items)
        head = [f"{32:064x}", f"{count:064x}"]
        offsets = []
        blobs = []
        cur_struct_off = count * 32
        for succ, val in items:
            offsets.append(f"{cur_struct_off:064x}")
            pad = (32 - len(val) % 32) % 32
            data_hex = val.hex() + "00" * pad
            blob = f"{int(succ):064x}" + f"{64:064x}" + f"{len(val):064x}" + data_hex
            blobs.append(blob)
            cur_struct_off += len(blob) // 2
        return "0x" + "".join(head) + "".join(offsets) + "".join(blobs)
    def _decode_aggregate3_calldata(self, data_hex: str) -> List[Tuple[str, bool, str]]:
        raw = bytes.fromhex(data_hex.removeprefix("0x"))
        arr_off = int.from_bytes(raw[4:36], "big")
        count = int.from_bytes(raw[4 + arr_off:4 + arr_off + 32], "big")
        offsets = [int.from_bytes(raw[4 + arr_off + 32 + i * 32:4 + arr_off + 32 + (i + 1) * 32], "big") for i in range(count)]
        calls = []
        for off in offsets:
            item_start = 4 + arr_off + 32 + off
            target = "0x" + raw[item_start + 12:item_start + 32].hex()
            allow_fail = int.from_bytes(raw[item_start + 32:item_start + 64], "big") != 0
            data_rel_off = int.from_bytes(raw[item_start + 64:item_start + 96], "big")
            data_start = item_start + data_rel_off
            data_len = int.from_bytes(raw[data_start:data_start + 32], "big")
            cdata = "0x" + raw[data_start + 32:data_start + 32 + data_len].hex()
            calls.append((target, allow_fail, cdata))
        return calls

    def test_multicall_dual_constraint_chunking_and_http_body_limits(self):
        """Verifies dual-constraint chunking (payload size & count) and proves body <= 24.5KB."""
        # 1. 70 position calls (which previously produced 36118 bytes in R1)
        mid = "0x" + "11" * 32
        borrower = "0x" + "22" * 20
        pos_calls = [(shadow.MORPHO_BLUE, True, shadow.SEL_POSITION + mid[2:] + borrower.removeprefix("0x").rjust(64, "0")) for _ in range(70)]
        chunks = shadow.split_multicall_calls(pos_calls, max_payload_chars=24000, max_chunk_calls=50)
        self.assertEqual(len(chunks), 2)
        self.assertEqual(len(chunks[0]), 46)
        self.assertEqual(len(chunks[1]), 24)
        for idx, ch in enumerate(chunks):
            p = shadow.encode_aggregate3(ch)
            body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_call", "params": [{"to": shadow.MULTICALL3, "data": p}, "0x1234"]})
            body_bytes = len(body.encode("utf-8"))
            self.assertLessEqual(len(p), 24000)
            self.assertLessEqual(body_bytes, 24500)

        # 2. 102 markets (205 calls)
        calls_205 = [(shadow.MULTICALL3, False, shadow.SEL_MC3_BLOCK_TS)]
        for i in range(102):
            calls_205.append((f"0x{i+1:040x}", True, shadow.SEL_PRICE))
            calls_205.append((shadow.MORPHO_BLUE, True, shadow.SEL_MARKET + f"{i+1:064x}"))
        chunks_205 = shadow.split_multicall_calls(calls_205, max_payload_chars=24000, max_chunk_calls=50)
        self.assertEqual(len(chunks_205), 5)
        for ch in chunks_205:
            p = shadow.encode_aggregate3(ch)
            body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_call", "params": [{"to": shadow.MULTICALL3, "data": p}, "0x1234"]})
            body_bytes = len(body.encode("utf-8"))
            self.assertLessEqual(len(p), 24000)
            self.assertLessEqual(body_bytes, 24500)

        # 3. Small bundle (5 markets, 11 calls) stays unsplit (1 chunk)
        small_calls = [(shadow.MULTICALL3, False, shadow.SEL_MC3_BLOCK_TS)]
        for i in range(5):
            small_calls.append((f"0x{i+1:040x}", True, shadow.SEL_PRICE))
            small_calls.append((shadow.MORPHO_BLUE, True, shadow.SEL_MARKET + f"{i+1:064x}"))
        small_chunks = shadow.split_multicall_calls(small_calls, max_payload_chars=24000, max_chunk_calls=50)
        self.assertEqual(len(small_chunks), 1)
        self.assertEqual(len(small_chunks[0]), 11)

    def test_chunked_multicall_preserves_order_and_matches_unsplit_result(self):
        """Verifies that chunked multicall produces 100% identical state to unsplit baseline with distinct payloads."""
        block_num = 52500000
        block_ts = 1700000000

        oracle_prices = {}
        market_payloads = {}
        position_payloads = {}

        # 30 markets with distinct oracle prices and distinct 6-word payloads
        for i in range(30):
            mid = f"0x{i+1:064x}"
            oracle = f"0x{i+1000:040x}"
            price = int((2000 + i * 50) * (10**18))
            oracle_prices[oracle.lower()] = price

            w_sa = (10**24 + i * 10**20).to_bytes(32, "big")
            w_ss = (10**24 + i * 10**20).to_bytes(32, "big")
            w_ba = (5 * 10**23 + i * 10**20).to_bytes(32, "big")
            w_bs = (5 * 10**23 + i * 10**20).to_bytes(32, "big")
            w_lu = int(block_ts - 3600 + i * 10).to_bytes(32, "big")
            w_fee = int(0).to_bytes(32, "big")
            market_payloads[mid.lower()] = w_sa + w_ss + w_ba + w_bs + w_lu + w_fee

        # 30 positions with distinct 3-word payloads
        for j in range(30):
            mid = f"0x{j+1:064x}"
            borrower = f"0x{j+5000:040x}"
            w_ss = int(0).to_bytes(32, "big")
            w_bs = int(10**21 + j * 10**19).to_bytes(32, "big")
            w_col = int(2 * 10**21 + j * 10**19).to_bytes(32, "big")
            position_payloads[(mid.lower(), borrower.lower())] = w_ss + w_bs + w_col

        def make_observer(sub_dir_name):
            od = self.out_dir / sub_dir_name
            rd = self.runtime_dir / sub_dir_name
            od.mkdir(parents=True, exist_ok=True)
            rd.mkdir(parents=True, exist_ok=True)
            obs = shadow.MorphoBlueShadowObserver(gate=self.gate, out_dir=od, runtime_dir=rd)
            obs.last_processed_block = block_num - 1
            for i in range(30):
                mid = f"0x{i+1:064x}"
                oracle = f"0x{i+1000:040x}"
                obs.markets[mid] = {
                    "oracle": oracle,
                    "lltv": 860 * 10**15,
                    "total_borrow_assets": 0,
                    "total_borrow_shares": 0,
                    "last_update": 0,
                    "oracle_price": 0
                }
                borrower = f"0x{i+5000:040x}"
                obs.positions[(mid, borrower)] = {
                    "market_id": mid,
                    "borrower": borrower,
                    "borrow_shares": 1,
                    "collateral": 1,
                    "last_hf": 999.0,
                    "hf_src": "chain"
                }
            return obs

        obs_baseline = make_observer("baseline")
        obs_chunked = make_observer("chunked")

        def rpc_dispatcher(method, params, preferred_endpoint=None):
            if method == "eth_getLogs":
                logs = []
                for j in range(30):
                    m_id = f"0x{j+1:064x}"
                    b_addr = f"0x{j+5000:040x}"
                    logs.append({
                        "topics": [
                            shadow.TOPIC_BORROW,
                            m_id,
                            "0x" + "00"*32,
                            "0x" + b_addr.removeprefix("0x").rjust(64, "0")
                        ],
                        "data": "0x",
                        "blockNumber": hex(block_num)
                    })
                return logs
            if method == "eth_call":
                b_tag = params[1]
                self.assertEqual(b_tag, hex(block_num))
                calldata = params[0].get("data")
                calls = self._decode_aggregate3_calldata(calldata)
                items = []
                for target, allow_fail, cdata in calls:
                    t_lower = target.lower()
                    if cdata == shadow.SEL_MC3_BLOCK_TS:
                        items.append((True, int(block_ts).to_bytes(32, "big")))
                    elif cdata.startswith(shadow.SEL_PRICE):
                        price = oracle_prices.get(t_lower, 0)
                        items.append((True, int(price).to_bytes(32, "big")))
                    elif cdata.startswith(shadow.SEL_MARKET):
                        mid_hex = "0x" + cdata[len(shadow.SEL_MARKET):].lower()
                        m_bytes = market_payloads.get(mid_hex, b"\x00" * 192)
                        items.append((True, m_bytes))
                    elif cdata.startswith(shadow.SEL_POSITION):
                        mid_hex = "0x" + cdata[len(shadow.SEL_POSITION):len(shadow.SEL_POSITION)+64].lower()
                        b_hex = "0x" + cdata[len(shadow.SEL_POSITION)+64:][-40:].lower()
                        p_bytes = position_payloads.get((mid_hex, b_hex), b"\x00" * 96)
                        items.append((True, p_bytes))
                    else:
                        items.append((False, b""))
                return self._encode_aggregate3_return(items)
            return None

        # 1. Run baseline by forcing split_multicall_calls to return a single chunk
        with patch.object(self.gate, "rpc_call", side_effect=rpc_dispatcher):
            with patch("tools.onchain_research.gen_c112_base_shadow.split_multicall_calls", side_effect=lambda c, **kw: [c]):
                obs_baseline.process_block(block_num)

        # 2. Run candidate with real split_multicall_calls (splits 91 calls into 2 chunks [50, 41])
        recorded_chunk_sizes = []
        def recorded_rpc_dispatcher(method, params, preferred_endpoint=None):
            if method == "eth_call":
                calldata = params[0].get("data")
                calls = self._decode_aggregate3_calldata(calldata)
                recorded_chunk_sizes.append(len(calls))
            return rpc_dispatcher(method, params, preferred_endpoint=preferred_endpoint)

        with patch.object(self.gate, "rpc_call", side_effect=recorded_rpc_dispatcher):
            obs_chunked.process_block(block_num)

        # Verify candidate chunked into 2 chunks under dual constraints
        self.assertEqual(recorded_chunk_sizes, [50, 41])
        self.assertGreaterEqual(len(recorded_chunk_sizes), 2)

        # 3. Comprehensive equality check: candidate vs unsplit baseline
        self.assertEqual(obs_chunked.last_processed_block, obs_baseline.last_processed_block)
        self.assertEqual(obs_chunked.blocks_processed, obs_baseline.blocks_processed)
        self.assertEqual(len(obs_chunked.markets), len(obs_baseline.markets))
        self.assertEqual(len(obs_chunked.positions), len(obs_baseline.positions))

        for mid, m_base in obs_baseline.markets.items():
            m_cand = obs_chunked.markets[mid]
            self.assertEqual(m_cand["oracle_price"], m_base["oracle_price"])
            self.assertEqual(m_cand["total_borrow_assets"], m_base["total_borrow_assets"])
            self.assertEqual(m_cand["total_borrow_shares"], m_base["total_borrow_shares"])
            self.assertEqual(m_cand["last_update"], m_base["last_update"])
            self.assertGreater(m_cand["oracle_price"], 0)

        for pos_key, p_base in obs_baseline.positions.items():
            p_cand = obs_chunked.positions[pos_key]
            self.assertEqual(p_cand["borrow_shares"], p_base["borrow_shares"])
            self.assertEqual(p_cand["collateral"], p_base["collateral"])
            self.assertEqual(p_cand["last_hf"], p_base["last_hf"])
            self.assertNotEqual(p_cand["last_hf"], 999.0)

        def strip_timing(transitions_dict):
            cleaned = {}
            for k, v in transitions_dict.items():
                v_copy = dict(v)
                v_copy.pop("observed_at_utc", None)
                v_copy.pop("lag_sec", None)
                cleaned[k] = v_copy
            return cleaned

        self.assertEqual(strip_timing(obs_chunked.b0_transitions), strip_timing(obs_baseline.b0_transitions))

    def test_chunk_failure_and_decode_mismatch_does_not_advance_cursor(self):
        """Verifies that chunk RPC failure, count mismatch, or corrupt data strictly prevents cursor advance."""
        block_num = 52500000

        def make_obs():
            obs = shadow.MorphoBlueShadowObserver(gate=self.gate, out_dir=self.out_dir, runtime_dir=self.runtime_dir)
            obs.last_processed_block = block_num - 1
            for i in range(102):
                mid = f"0x{i+1:064x}"
                obs.markets[mid] = {
                    "oracle": f"0x{i+1:040x}",
                    "lltv": 860 * 10**15,
                    "total_borrow_assets": 0,
                    "total_borrow_shares": 0,
                    "last_update": 0,
                    "oracle_price": 0
                }
                obs.positions[(mid, "0x1111111111111111111111111111111111111111")] = {
                    "market_id": mid,
                    "borrower": "0x1111111111111111111111111111111111111111",
                    "borrow_shares": 1,
                    "collateral": 1,
                    "last_hf": 1.1,
                    "hf_src": "chain"
                }
            return obs

        # Sub-test 1: Second chunk fails with HTTP 408
        obs1 = make_obs()
        call_idx = 0
        def fail_second_chunk(method, params, preferred_endpoint=None):
            nonlocal call_idx
            if method == "eth_getLogs":
                return []
            if method == "eth_call":
                call_idx += 1
                if call_idx == 2:
                    raise RuntimeError("HTTP 408 Request timeout")
                return self._encode_aggregate3_return([(True, int(1700000000).to_bytes(32, "big"))] * 50)
            return None

        with patch.object(self.gate, "rpc_call", side_effect=fail_second_chunk):
            with self.assertRaises(RuntimeError) as cm:
                obs1.process_block(block_num)
            self.assertIn("408", str(cm.exception))
        self.assertEqual(obs1.last_processed_block, block_num - 1)
        self.assertEqual(obs1.blocks_processed, 0)
        self.assertEqual(obs1.markets[f"0x{1:064x}"]["oracle_price"], 0)

        # Sub-test 2: Chunk returns fewer decoded items than requested (count mismatch)
        obs2 = make_obs()
        call_idx_2 = 0
        def mismatch_count(method, params, preferred_endpoint=None):
            nonlocal call_idx_2
            if method == "eth_getLogs":
                return []
            if method == "eth_call":
                call_idx_2 += 1
                if call_idx_2 == 2:
                    return self._encode_aggregate3_return([(True, int(1700000000).to_bytes(32, "big"))] * 49)
                return self._encode_aggregate3_return([(True, int(1700000000).to_bytes(32, "big"))] * 50)
            return None

        with patch.object(self.gate, "rpc_call", side_effect=mismatch_count):
            with self.assertRaises(RuntimeError) as cm:
                obs2.process_block(block_num)
            self.assertIn("MULTICALL_CHUNK_DECODE_MISMATCH", str(cm.exception))
        self.assertEqual(obs2.last_processed_block, block_num - 1)

        # Sub-test 3: Corrupt non-hex return
        obs3 = make_obs()
        def corrupt_rpc(method, params, preferred_endpoint=None):
            if method == "eth_getLogs":
                return []
            if method == "eth_call":
                return "INVALID_NOT_HEX"
            return None

        with patch.object(self.gate, "rpc_call", side_effect=corrupt_rpc):
            with self.assertRaises(RuntimeError) as cm:
                obs3.process_block(block_num)
            self.assertIn("INVALID_MULTICALL_RAW_RESPONSE", str(cm.exception))
        self.assertEqual(obs3.last_processed_block, block_num - 1)

    def test_catchup_time_slicing_and_periodic_head_refresh(self):
        """Verifies that catchup slices by max_blocks and respects max_elapsed_sec."""
        observer = shadow.MorphoBlueShadowObserver(
            gate=self.gate,
            out_dir=self.out_dir,
            runtime_dir=self.runtime_dir
        )
        observer.last_processed_block = 100
        observer.head_block = 120

        processed = []
        def mock_process_block(b):
            processed.append(b)
            observer.last_processed_block = b

        with patch.object(observer, "process_block", side_effect=mock_process_block):
            observer.catchup_to_head(120, max_blocks=5)
            self.assertEqual(processed, [101, 102, 103, 104, 105])
            self.assertEqual(observer.last_processed_block, 105)

            observer.catchup_to_head(120, max_blocks=5)
            self.assertEqual(processed, [101, 102, 103, 104, 105, 106, 107, 108, 109, 110])
            self.assertEqual(observer.last_processed_block, 110)

        # Verify max_elapsed_sec constraint
        processed_timed = []
        t_now = [100.0]
        def mock_time_elapsed():
            return t_now[0]

        def mock_process_timed(b):
            processed_timed.append(b)
            observer.last_processed_block = b
            t_now[0] += 3.0

        with patch("time.time", side_effect=mock_time_elapsed):
            with patch.object(observer, "process_block", side_effect=mock_process_timed):
                observer.catchup_to_head(120, max_blocks=10, max_elapsed_sec=8.0)
                self.assertEqual(processed_timed, [111, 112, 113])
                self.assertEqual(observer.last_processed_block, 113)

    def test_run_loop_slices_and_refreshes_head_and_heartbeat_with_clock_advancement(self):
        """Verifies that time advancement triggers >= 2 periodic heartbeats during run loop with recorded sequence."""
        class MockClock:
            def __init__(self, start_time: float = 1700000000.0):
                self._current_time = start_time

            def time(self) -> float:
                return self._current_time

            def sleep(self, delta: float):
                self._current_time += delta

            def advance(self, delta: float):
                self._current_time += delta

        clock = MockClock(1700000000.0)
        observer = shadow.MorphoBlueShadowObserver(
            gate=self.gate,
            out_dir=self.out_dir,
            runtime_dir=self.runtime_dir
        )
        observer.last_processed_block = 100
        observer.head_block = 100

        events = []
        head_call_count = 0
        def mock_rpc(method, params, preferred_endpoint=None):
            nonlocal head_call_count
            if method == "eth_blockNumber":
                head_call_count += 1
                curr_t = clock.time()
                events.append(("head", 115, curr_t))
                return hex(115)
            return None

        def mock_process_block(b):
            observer.last_processed_block = b
            observer.blocks_processed += 1
            observer.last_success_at_utc = dt.datetime.now(dt.timezone.utc).isoformat()
            clock.advance(2.5)
            if b >= 115:
                observer.stop_requested = True

        orig_write_hb = observer.write_heartbeat
        def mock_write_heartbeat():
            events.append(("heartbeat", clock.time(), observer.last_processed_block))
            orig_write_hb()

        with patch("time.time", side_effect=clock.time), \
             patch("time.sleep", side_effect=clock.sleep), \
             patch.object(self.gate, "rpc_call", side_effect=mock_rpc), \
             patch.object(observer, "bootstrap_universe", return_value=None), \
             patch.object(observer, "process_block", side_effect=mock_process_block), \
             patch.object(observer, "write_heartbeat", side_effect=mock_write_heartbeat), \
             patch.object(observer.candidate_lock, "acquire", return_value=None), \
             patch.object(observer.candidate_lock, "release", return_value=None):
            observer.run(max_duration_sec=100.0)

        hb_events = [ev for ev in events if ev[0] == "heartbeat"]
        head_events = [ev for ev in events if ev[0] == "head"]

        # Must record at least 2 periodic updates in run loop prior to final exit
        self.assertGreaterEqual(len(hb_events), 3)  # 3 periodic + final exit
        self.assertGreaterEqual(len(head_events), 3)

        # Verify ordering of interleaved head read and periodic heartbeat
        self.assertEqual(head_events[0][0], "head")
        self.assertEqual(hb_events[0][0], "heartbeat")
        self.assertLess(head_events[0][2], hb_events[0][1])

        self.assertTrue(observer.heartbeat_file.exists())
        hb_data = json.loads(observer.heartbeat_file.read_text(encoding="utf-8"))
        self.assertEqual(hb_data["last_processed_block"], 115)
        self.assertTrue(hb_data["data_fresh"])

    def test_run_head_failure_marks_stale_and_does_not_blind_jump(self):
        """Verifies that head read failure marks data_fresh False after 30s, emits heartbeat, and does not jump cursor."""
        class MockClock:
            def __init__(self, start_time: float = 1700000000.0):
                self._current_time = start_time
            def time(self) -> float:
                return self._current_time
            def sleep(self, delta: float):
                self._current_time += delta
            def advance(self, delta: float):
                self._current_time += delta

        clock = MockClock(1700000000.0)
        observer = shadow.MorphoBlueShadowObserver(
            gate=self.gate,
            out_dir=self.out_dir,
            runtime_dir=self.runtime_dir
        )
        observer.last_processed_block = 100
        observer.head_block = 100
        observer.last_success_at_utc = dt.datetime.now(dt.timezone.utc).isoformat()

        call_count = 0
        def mock_rpc(method, params, preferred_endpoint=None):
            nonlocal call_count
            if method == "eth_blockNumber":
                call_count += 1
                if call_count == 1:
                    return hex(100)
                elif call_count == 2:
                    clock.advance(35.0)
                    observer.stop_requested = True
                    raise RuntimeError("DRPC head read timeout")
                return hex(100)
            return None

        with patch("time.time", side_effect=clock.time), \
             patch("time.sleep", side_effect=clock.sleep), \
             patch.object(self.gate, "rpc_call", side_effect=mock_rpc), \
             patch.object(observer, "bootstrap_universe", return_value=None), \
             patch.object(observer.candidate_lock, "acquire", return_value=None), \
             patch.object(observer.candidate_lock, "release", return_value=None):
            observer.run(max_duration_sec=100.0)

        self.assertEqual(observer.last_processed_block, 100)
        self.assertTrue(observer.heartbeat_file.exists())
        hb = json.loads(observer.heartbeat_file.read_text(encoding="utf-8"))
        self.assertEqual(hb["last_processed_block"], 100)
        self.assertFalse(hb["data_fresh"])

    def test_run_duration_and_stop_requested_boundaries(self):
        """Verifies duration exit across slices and stop_requested exit between blocks."""
        class MockClock:
            def __init__(self, start_time: float = 1700000000.0):
                self._current_time = start_time
            def time(self) -> float:
                return self._current_time
            def sleep(self, delta: float):
                self._current_time += delta
            def advance(self, delta: float):
                self._current_time += delta

        clock = MockClock(1700000000.0)
        obs_dur = shadow.MorphoBlueShadowObserver(gate=self.gate, out_dir=self.out_dir, runtime_dir=self.runtime_dir)
        obs_dur.last_processed_block = 100

        def mock_rpc_dur(method, params, preferred_endpoint=None):
            if method == "eth_blockNumber":
                return hex(150)
            return None

        def mock_process_block_dur(b):
            obs_dur.last_processed_block = b
            obs_dur.blocks_processed += 1
            obs_dur.last_success_at_utc = dt.datetime.now(dt.timezone.utc).isoformat()
            clock.advance(1.8)

        with patch("time.time", side_effect=clock.time), \
             patch("time.sleep", side_effect=clock.sleep), \
             patch.object(self.gate, "rpc_call", side_effect=mock_rpc_dur), \
             patch.object(obs_dur, "bootstrap_universe", return_value=None), \
             patch.object(obs_dur, "process_block", side_effect=mock_process_block_dur), \
             patch.object(obs_dur.candidate_lock, "acquire", return_value=None), \
             patch.object(obs_dur.candidate_lock, "release", return_value=None):
            obs_dur.run(max_duration_sec=15.0)

        self.assertEqual(obs_dur.blocks_processed, 10)
        self.assertEqual(obs_dur.last_processed_block, 110)

        obs_stop = shadow.MorphoBlueShadowObserver(gate=self.gate, out_dir=self.out_dir, runtime_dir=self.runtime_dir)
        obs_stop.last_processed_block = 100
        processed = []
        def mock_process_block_stop(b):
            processed.append(b)
            obs_stop.last_processed_block = b
            if b == 102:
                obs_stop.stop_requested = True

        with patch.object(obs_stop, "process_block", side_effect=mock_process_block_stop):
            obs_stop.catchup_to_head(120, max_blocks=10)

        self.assertEqual(processed, [101, 102])
        self.assertEqual(obs_stop.last_processed_block, 102)


if __name__ == "__main__":
    unittest.main()
