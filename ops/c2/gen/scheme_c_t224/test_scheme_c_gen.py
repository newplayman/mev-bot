"""Explicit offline tests for the T222-A minimal observer change; no discovery."""
import ast
import copy
import importlib.util
import json
import os
from pathlib import Path
import socket
import tempfile
import time
import unittest
from unittest.mock import patch


SOURCE = Path(os.environ.get("SCHEME_C_GEN_SOURCE", str(Path(__file__).with_name("gen_c112_base_shadow.py"))))
ARTIFACT_ROOT = Path(os.environ["SCHEME_C_TEST_ARTIFACTS"])
NETWORK_ATTEMPTS = []
TRACE = []


def deny_network(*args, **kwargs):
    NETWORK_ATTEMPTS.append("blocked")
    raise AssertionError("OFFLINE_NETWORK_FORBIDDEN")


spec = importlib.util.spec_from_file_location("scheme_c_candidate", SOURCE)
module = importlib.util.module_from_spec(spec)
with patch.object(socket.socket, "connect", deny_network), patch.object(socket, "create_connection", deny_network):
    spec.loader.exec_module(module)

MID = "0x" + "11" * 32
BORROWER = "0x" + "22" * 20
CALLER = "0x" + "33" * 20


def log_at(block=100, tx=1, index=0, topic=None):
    return {
        "blockNumber": hex(block), "blockHash": "0x" + f"{block:064x}",
        "transactionHash": "0x" + f"{tx:064x}", "transactionIndex": hex(tx),
        "logIndex": hex(index), "address": module.MORPHO_BLUE,
        "topics": [topic or module.TOPIC_LIQUIDATE, MID,
                   "0x" + CALLER[2:].rjust(64, "0"),
                   "0x" + BORROWER[2:].rjust(64, "0")],
        "data": "0x" + f"{1:064x}" * 5,
    }


class Gate:
    def __init__(self, logs):
        self.logs = logs
        self.calls = []

    def rpc_call(self, method, params, preferred_endpoint=None):
        self.calls.append({"method": method, "params": params, "preferred": preferred_endpoint})
        if method == "eth_getLogs":
            return copy.deepcopy(self.logs)
        if method == "eth_call":
            return "OFFLINE_DECODE_FIXTURE"
        raise AssertionError("UNEXPECTED_METHOD_" + method)


class PendingStore:
    def __init__(self):
        self.logs = []

    def enqueue(self, log):
        self.logs.append(copy.deepcopy(log))


def observer(logs):
    obj = module.MorphoBlueShadowObserver.__new__(module.MorphoBlueShadowObserver)
    obj.gate = Gate(logs)
    obj.stop_requested = False
    obj._paid_morpho_logs_by_block = {}
    obj.checkpoints = []
    obj.poll_head = lambda **kw: obj.checkpoints.append(("poll", kw))
    obj.write_heartbeat = lambda **kw: obj.checkpoints.append(("heartbeat", kw))
    return obj


class SchemeCTests(unittest.TestCase):
    def test_valid_range_keeps_empty_blocks_and_sorted_cache(self):
        rows = [log_at(101, 3, 9), log_at(100, 2, 8), log_at(100, 1, 7)]
        obj = observer(rows)
        obj._prefetch_paid_morpho_logs(100, 102)
        self.assertEqual(list(obj._paid_morpho_logs_by_block), [100, 101, 102])
        self.assertEqual([int(x["transactionIndex"], 16) for x in obj._paid_morpho_logs_by_block[100]], [1, 2])
        self.assertEqual(obj._paid_morpho_logs_by_block[102], [])
        self.assertEqual([x["method"] for x in obj.gate.calls], ["eth_getLogs"])
        self.assertEqual([x[0] for x in obj.checkpoints], ["poll", "heartbeat"] * 2)
        self.assertTrue(all(x[1] == {"min_interval_s": 4.0} for x in obj.checkpoints if x[0] == "poll"))
        TRACE.append({"case": self.id(), "dispatch": obj.gate.calls, "checkpoints": obj.checkpoints})

    def test_empty_logs_fill_every_cache_entry(self):
        obj = observer([])
        obj._prefetch_paid_morpho_logs(100, 119)
        self.assertEqual(len(obj._paid_morpho_logs_by_block), 20)
        self.assertTrue(all(v == [] for v in obj._paid_morpho_logs_by_block.values()))
        self.assertEqual(obj.checkpoints, [])

    def test_two_block_minimum(self):
        obj = observer([])
        obj._prefetch_paid_morpho_logs(100, 101)
        self.assertEqual(len(obj._paid_morpho_logs_by_block), 2)

    def test_invalid_ranges_dispatch_nothing(self):
        for first, last in [(100, 100), (100, 120), (100, 99)]:
            obj = observer([])
            with self.subTest(first=first, last=last), self.assertRaisesRegex(RuntimeError, "PAID_LOG_RANGE_OUTSIDE_2_20"):
                obj._prefetch_paid_morpho_logs(first, last)
            self.assertEqual(obj.gate.calls, [])

    def test_nonlist_fails(self):
        for bad in [None, {}, "bad"]:
            obj = observer(bad)
            with self.subTest(bad=bad), self.assertRaisesRegex(RuntimeError, "PAID_LOGS_UNKNOWN"):
                obj._prefetch_paid_morpho_logs(100, 101)

    def test_nondict_log_fails(self):
        obj = observer([None])
        with self.assertRaisesRegex(RuntimeError, "PAID_LOG_MALFORMED"):
            obj._prefetch_paid_morpho_logs(100, 101)

    def test_missing_indices_fail(self):
        for key in ["blockNumber", "transactionIndex", "logIndex"]:
            row = log_at()
            row.pop(key)
            obj = observer([row])
            with self.subTest(key=key), self.assertRaisesRegex(RuntimeError, "PAID_LOG_INDEX_UNKNOWN"):
                obj._prefetch_paid_morpho_logs(100, 101)

    def test_outside_range_fails(self):
        for b in [99, 102]:
            obj = observer([log_at(b)])
            with self.subTest(block=b), self.assertRaisesRegex(RuntimeError, "PAID_LOG_BLOCK_OR_HASH_INVALID"):
                obj._prefetch_paid_morpho_logs(100, 101)

    def test_bad_hashes_fail(self):
        for key in ["blockHash", "transactionHash"]:
            for bad in [None, "0x1234", "0x" + "g" * 64]:
                row = log_at()
                row[key] = bad
                obj = observer([row])
                with self.subTest(key=key, bad=bad), self.assertRaisesRegex(RuntimeError, "PAID_LOG_BLOCK_OR_HASH_INVALID"):
                    obj._prefetch_paid_morpho_logs(100, 101)

    def test_conflicting_block_hash_fails(self):
        a, b = log_at(), log_at(tx=2)
        b["blockHash"] = "0x" + "fe" * 32
        obj = observer([a, b])
        with self.assertRaisesRegex(RuntimeError, "PAID_LOG_REORG_CONFLICT"):
            obj._prefetch_paid_morpho_logs(100, 101)
        self.assertEqual(obj._paid_morpho_logs_by_block, {})

    def test_conflicting_duplicate_fails(self):
        a, b = log_at(), log_at()
        b["data"] = "0xbeef"
        obj = observer([a, b])
        with self.assertRaisesRegex(RuntimeError, "PAID_LOG_DUPLICATE_CONFLICT"):
            obj._prefetch_paid_morpho_logs(100, 101)

    def test_identical_duplicate_is_deduplicated(self):
        row = log_at()
        obj = observer([row, copy.deepcopy(row)])
        obj._prefetch_paid_morpho_logs(100, 101)
        self.assertEqual(obj._paid_morpho_logs_by_block[100], [row])

    def test_stop_after_checkpoint_prevents_cache_publication(self):
        obj = observer([log_at()])
        def stop(**kw):
            obj.checkpoints.append(("heartbeat", kw))
            obj.stop_requested = True
        obj.write_heartbeat = stop
        with self.assertRaisesRegex(RuntimeError, "PAID_LOG_PREFETCH_STOP_REQUESTED"):
            obj._prefetch_paid_morpho_logs(100, 101)
        self.assertEqual(obj._paid_morpho_logs_by_block, {})
        self.assertEqual([x[0] for x in obj.checkpoints], ["poll", "heartbeat"])
        TRACE.append({"case": self.id(), "dispatch": obj.gate.calls, "cache": obj._paid_morpho_logs_by_block})

    def test_poll_failure_propagates_without_cache(self):
        obj = observer([log_at()])
        obj.poll_head = lambda **kw: (_ for _ in ()).throw(RuntimeError("HEAD_UNAVAILABLE"))
        with self.assertRaisesRegex(RuntimeError, "HEAD_UNAVAILABLE"):
            obj._prefetch_paid_morpho_logs(100, 101)
        self.assertEqual(obj._paid_morpho_logs_by_block, {})

    def process_fixture(self, logs):
        obj = observer(logs)
        local = Path(tempfile.mkdtemp(prefix="block-", dir=ARTIFACT_ROOT))
        for name in ["morpho_events", "positions_liq", "liquidations", "oracle_updates"]:
            setattr(obj, name + "_file", local / (name + ".jsonl"))
        obj.tracked_feeds, obj.feed_logs_enabled = [], False
        obj.receipt_store = PendingStore()
        obj.morpho_events_processed = obj.blocks_with_morpho_events = 0
        obj.positions = {(MID, BORROWER): {"collateral": 1, "borrow_shares": 1000000, "last_hf": 2.0, "hf_src": "chain"}}
        obj.markets = {MID: {"oracle_price": 10 ** 36, "oracle": "0x" + "44" * 20, "total_borrow_assets": 100, "total_borrow_shares": 100000000, "lltv": module.WAD // 2}}
        obj.blocks_processed = 0
        obj.b0_transitions = {}
        obj.lag_records = []
        obj.earliest_landing_delay_blocks = 1
        obj.total_liquidations = obj.reachable_liquidations = 0
        obj.gross_estimate_usd_sum = obj.net_estimate_usd_sum = 0.0
        obj.last_processed_block = 99
        obj.gaps = [{"reason": "KEEP_EXISTING_GAP"}]
        obj.persisted = []
        obj._persist_cursor = lambda: obj.persisted.append(obj.last_processed_block)
        obj._paid_morpho_logs_by_block[100] = copy.deepcopy(logs)
        stamp = "0x" + f"{int(time.time()):064x}"
        decoded = [(True, stamp)] + [(False, "0x")] * 4
        return obj, local, decoded

    def test_actual_process_writes_three_unverified_rows_and_advances_cursor(self):
        obj, local, decoded = self.process_fixture([log_at()])
        with patch.object(module, "decode_aggregate3", return_value=decoded):
            obj.process_block(100)
        rows = {name: json.loads((local / (name + ".jsonl")).read_text().strip()) for name in ["morpho_events", "positions_liq", "liquidations"]}
        self.assertTrue(all(row["canonical"] == "UNVERIFIED" for row in rows.values()))
        self.assertEqual(rows["morpho_events"]["block_hash"], log_at()["blockHash"])
        self.assertEqual(rows["positions_liq"]["first_liq_block_B0"], 100)
        self.assertEqual(rows["liquidations"]["market_id"], MID)
        self.assertEqual(obj.persisted, [100])
        self.assertEqual(obj.blocks_processed, 1)
        self.assertEqual(obj.gaps, [{"reason": "KEEP_EXISTING_GAP"}])
        self.assertEqual(len(obj.receipt_store.logs), 1)
        self.assertEqual([x["method"] for x in obj.gate.calls], ["eth_call"])
        TRACE.append({"case": self.id(), "output_rows": rows, "dispatch": obj.gate.calls, "cursor": obj.last_processed_block, "gaps": obj.gaps})

    def test_no_log_block_research_still_advances_without_inventing_hash(self):
        obj, local, decoded = self.process_fixture([])
        with patch.object(module, "decode_aggregate3", return_value=decoded):
            obj.process_block(100)
        self.assertEqual(obj.persisted, [100])
        self.assertFalse((local / "morpho_events.jsonl").exists())
        row = json.loads((local / "positions_liq.jsonl").read_text())
        self.assertEqual(row["canonical"], "UNVERIFIED")
        self.assertNotIn("block_hash", row)

    def test_state_rpc_failure_cannot_advance_cursor(self):
        obj, local, decoded = self.process_fixture([])
        obj.gate.rpc_call = lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("STATE_UNAVAILABLE"))
        with patch.object(module, "decode_aggregate3", return_value=decoded), self.assertRaisesRegex(RuntimeError, "STATE_UNAVAILABLE"):
            obj.process_block(100)
        self.assertEqual(obj.last_processed_block, 99)
        self.assertEqual(obj.persisted, [])


if __name__ == "__main__":
    with patch.object(socket.socket, "connect", deny_network), patch.object(socket, "create_connection", deny_network):
        result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(SchemeCTests))
    details = {"tests_run": result.testsRun, "failures": len(result.failures), "errors": len(result.errors), "network_attempts": len(NETWORK_ATTEMPTS), "traces": TRACE}
    with (ARTIFACT_ROOT / "RESULT.json").open("x") as stream:
        json.dump(details, stream, indent=2)
    raise SystemExit(0 if result.wasSuccessful() and not NETWORK_ATTEMPTS else 1)
