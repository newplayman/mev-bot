import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).with_name("analyze.py")
SPEC = importlib.util.spec_from_file_location("t006_analyze", SCRIPT)
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)


def make_guard_rpc_fixture():
    ga = mod.guard_attribution
    executor = "0x" + "aa" * 20
    pool = "0x" + "bb" * 20
    dummy_pool = "0x" + "ee" * 20
    own_hash = "0x" + "dd" * 32
    competitor_hash = "0x" + "01" * 32
    def word(value):
        if isinstance(value, str) and value.startswith("0x"):
            return bytes.fromhex(value[2:]).rjust(32, b"\0")
        return int(value).to_bytes(32, "big")
    body = word(64) + word(128) + word(0) + word(0) + word(2)
    body += word(1) + word(dummy_pool) + word(0) + word(1) + word(10) + word(0)
    body += word(2) + word(pool) + word(0) + word(100) + word(200) + word(0)
    own = {"hash": own_hash, "to": executor, "input": "0x" + ga.EXECUTE_GUARDED_SELECTOR + body.hex(), "transactionIndex": "0x5"}
    skip = {"address": executor, "topics": [ga.ARBSKIPPED_TOPIC],
            "data": "0x" + (1).to_bytes(32, "big").hex() + (90).to_bytes(32, "big").hex()}
    receipt = {"transactionHash": own_hash, "status": "0x1", "to": executor,
               "blockNumber": "0xc", "transactionIndex": "0x5", "logs": [skip]}
    data = word(1) + word(2) + word(90) + word(3) + word(4)
    swap = {"address": pool, "topics": [next(iter(ga.V3_SWAP_TOPICS))], "data": "0x" + data.hex(),
            "blockNumber": "0xb", "transactionHash": competitor_hash, "transactionIndex": "0x2", "logIndex": "0x0"}
    coverage = {"type": "node_rpc_coverage", "order_tx_hash": own_hash, "coverage_status": "REQUESTED_CALLS_RECORDED",
                "quote_block": 10, "landing_block": 12, "queried_blocks": [10, 11, 12], "clipped": False,
                "own_pool_candidates": [pool, dummy_pool]}
    calls = []
    def add(method, params, result):
        calls.append({"type": "node_rpc_record", "order_tx_hash": own_hash, "call": len(calls)+1,
                      "method": method, "params": params, "result": result})
    add("eth_getTransactionReceipt", [own_hash], receipt)
    add("eth_getTransactionByHash", [own_hash], own)
    for bn in (10, 11, 12):
        add("eth_getBlockByNumber", [hex(bn), True], {"number": hex(bn), "transactions": []})
        topics = [sorted(mod.SWAP_TOPICS - {ga.V4_SWAP_TOPIC})]
        add("eth_getLogs", [{"fromBlock": hex(bn), "toBlock": hex(bn), "address": [pool, dummy_pool], "topics": topics}], [swap] if bn == 11 else [])
    return own_hash, own, receipt, swap, coverage, calls


class T006AdapterTests(unittest.TestCase):
    def test_old_t009_data_preserves_unknowns_and_recovers_known_timing(self):
        root = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T009-logs")
        self.assertTrue((root / "per_order.jsonl").is_file())
        _, provenance, orders, diag, feed, receipts, blocks, comps, batches, arrivals, block_txs, pool_logs, clock_map, coverage, history, rpc_records, rpc_coverage = mod.load_inputs(root)
        self.assertEqual(len(orders), 26)
        self.assertGreaterEqual(len(provenance), 2)
        first_id = next(iter(orders))
        row = mod.normalize(first_id, orders[first_id], diag.get(first_id, {}), feed, receipts, blocks, comps)
        self.assertIsNotNone(row["times"]["log_recv_mono_ns"])
        self.assertIsNotNone(row["times"]["send_raw_returned_mono_ns"])
        self.assertIsNone(row["times"]["feed_trigger_mono_ns"])
        self.assertIsNone(row["times"]["eval_start_mono_ns"])
        self.assertIsNone(row["durations_ms"]["feed_to_log_ms"])
        self.assertEqual(row["skip_attribution"]["class"], "UNKNOWN")

    def test_receipt_log_decode(self):
        row = {"tx_hash": "0xabc", "quote_block": 100, "_source_path": "sample"}
        skip_topic = "0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad"
        receipt = {"status": "0x1", "to": "0xexecutor", "blockNumber": "0x65", "transactionIndex": "0x2",
                   "logs": [{"address": "0xexecutor", "topics": [skip_topic], "data": "0x" + (3).to_bytes(32, "big").hex() + (9).to_bytes(32, "big").hex()}]}
        out = mod.normalize("id", row, {}, [], {"0xabc": receipt}, {}, {})
        self.assertEqual(out["result"]["arb_skipped_guard_index"], 3)
        self.assertEqual(out["landing"]["qb_plus_n"], 1)
        self.assertEqual(out["landing"]["index_zero_based"], 2)
        self.assertEqual(out["skip_attribution"]["class"], "UNKNOWN")


    def test_identical_outcome_topic_from_other_contract_is_rejected(self):
        topic = "0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad"
        receipt = {"status": "0x1", "to": "0xexecutor", "logs": [{"address": "0xother", "topics": [topic], "data": "0x" + (3).to_bytes(32,"big").hex() + (9).to_bytes(32,"big").hex()}]}
        out = mod.normalize("id", {"tx_hash":"0xabc","quote_block":100}, {}, [], {"0xabc":receipt}, {}, {})
        self.assertIsNone(out["result"]["arb_skipped_guard_index"])

    def test_feed_join_requires_decoded_exact_transaction_hash(self):
        raw_frame = {"kind": "feed", "raw": "payload mentions 0xabc", "mono_ns": 1}
        decoded = {"kind": "feed_tx", "tx_hash": "0xabc", "mono_ns": 7}
        self.assertIsNone(mod.matching_feed([raw_frame], "0xabc"))
        self.assertEqual(mod.matching_feed([raw_frame, decoded], "0xabc"), decoded)

    def test_live_batch_eval_and_exact_node_log_join(self):
        order = {"order_id": "o", "quote_block": 50, "tx_hash": "0xown"}
        timing = {"t_log_recv": 1_000, "t_send_raw_returned": 6_000}
        arrivals = [{"record": "node_ws_log_arrival", "block": 50, "tx_hash": "0xtrigger", "recv_ns": 1_000}]
        decoded = [{"kind": "feed_tx", "tx_hash": "0xtrigger", "block": 50, "mono_ns": 500, "wall_ns": 1_700_000_000_000_000_000},
                   {"kind": "feed_tx", "tx_hash": "0xown", "block": 51, "encounter_ordinal": 8, "mono_ns": 7_000, "wall_ns": 1_700_000_000_000_006_500}]
        batches = {50: {"record": "canonical_batch_eval", "block": 50, "eval_start_ns": 4_000}}
        row = mod.normalize("o", order, timing, decoded, {}, {}, {}, batches, arrivals)
        self.assertEqual(row["trigger_tx_hash"], "0xtrigger")
        self.assertEqual(row["times"]["feed_trigger_mono_ns"], 500)
        self.assertEqual(row["times"]["eval_start_mono_ns"], 4_000)
        self.assertEqual(row["times"]["own_tx_feed_mono_ns"], 7_000)
        self.assertEqual(row["eval_start_source"], "same_qb_canonical_batch_eval")
        self.assertEqual(row["durations_ms"]["feed_to_log_ms"], 0.0005)
        self.assertEqual(row["durations_ms"]["log_to_eval_ms"], 0.003)
        self.assertEqual(row["durations_ms"]["send_to_own_feed_ms"], 0.001)
        self.assertEqual(row["landing"]["own_tx_feed_block"], 51)

    def test_exact_log_block_selects_its_eval_batch_instead_of_stale_quote_block(self):
        order = {"order_id": "o", "quote_block": 50, "tx_hash": "0xown"}
        timing = {"t_log_recv": 1_000, "t_send_raw_returned": 6_000}
        arrivals = [{"record": "node_ws_log_arrival", "block": 51, "tx_hash": "0xtrigger", "recv_ns": 1_000}]
        batches = {50: {"block": 50, "eval_start_ns": 500}, 51: {"block": 51, "eval_start_ns": 2_000}}
        row = mod.normalize("o", order, timing, [], {}, {}, {}, batches, arrivals)
        self.assertEqual(row["eval_block"], 51)
        self.assertEqual(row["times"]["eval_start_mono_ns"], 2_000)
        self.assertEqual(row["durations_ms"]["log_to_eval_ms"], 0.001)
        self.assertEqual(row["eval_start_source"], "exact_node_log_block_canonical_batch_eval")

    def test_guard_pool_pair_competitor_joins_logs_and_full_block_position(self):
        def word(value):
            if isinstance(value, str) and value.startswith("0x"):
                return bytes.fromhex(value[2:].rjust(64, "0"))
            return int(value).to_bytes(32, "big")
        pool_a, pool_b = "0x" + "11" * 20, "0x" + "22" * 20
        args = word(64) + word(64) + word(2)
        for address in (pool_a, pool_b):
            args += word(1) + word(address) + bytes(32) + word(0) + word(100) + word(0)
        calldata = "0x38c73b70" + args.hex()
        self.assertEqual({p["address"] for p in mod.decode_guard_pools(calldata)}, {pool_a, pool_b})
        order = {"order_id": "o", "quote_block": 50, "tx_hash": "0xown", "trigger_tx_hash": "0xtrigger"}
        receipts = {"0xown": {"blockNumber": "0x34", "transactionIndex": "0x5", "logs": []}}
        blocks = {51: {"transactions": ["a", "b", "c", "d", "e"]}, 52: {"transactions": list(range(8))}}
        txs = {"0xown": {"hash": "0xown", "input": calldata, "blockNumber": 52, "transactionIndex": 5},
               "0xtrigger": {"hash": "0xtrigger", "blockNumber": 51, "transactionIndex": 3},
               "0xcomp": {"hash": "0xcomp", "from": "0xfrom", "to": "0xto", "blockNumber": 51, "transactionIndex": 4}}
        swap = next(iter(mod.SWAP_TOPICS))
        logs = [{"transactionHash": "0xcomp", "blockNumber": "0x33", "address": address, "topics": [swap], "logIndex": "0x1"} for address in (pool_a, pool_b)]
        logs += [{**log, "blockHash": "0xblockhash-from-rpc", "_source_path": "rpc.jsonl"} for log in logs]
        out = mod.normalize("o", order, {}, [], receipts, blocks, {}, {}, [], {}, txs, logs)
        comp = out["competitors_same_pool_pair"][0]
        self.assertEqual((comp["block"], comp["index"], comp["block_count"]), (51, 4, 5))
        self.assertEqual((comp["from"], comp["to"], comp["relative_to_trigger"]), ("0xfrom", "0xto", 1))
        self.assertEqual(out["competitor_search"]["selected_pool_log_rows_in_range_raw"], 4)
        self.assertEqual(out["competitor_search"]["selected_pool_log_rows_in_range_deduplicated"], 2)

    def test_successful_query_coverage_distinguishes_empty_block_from_missing_range(self):
        order = {"order_id": "o", "quote_block": 50, "tx_hash": "0xown"}
        receipt = {"blockNumber": "0x34", "transactionIndex": "0x1", "logs": []}
        coverage = {"from_block": 50, "to_block": 52, "exit": 0, "no_rpc_error": True,
                    "empty_blocks_are_successfully_queried": True, "_source_path": "coverage.json"}
        row = mod.normalize("o", order, {}, [], {"0xown": receipt}, {}, {}, coverage=coverage)
        search = row["competitor_search"]
        self.assertEqual(search["covered_blocks"], [50, 51, 52])
        self.assertEqual(search["uncovered_blocks"], [])
        self.assertEqual(search["blocks_without_observed_pool_log"], [50, 51, 52])
        self.assertTrue(search["zero_both_pool_touch_transactions_in_covered_range"])
        self.assertEqual(search["completeness"], "SELECTED_FILTERS_COVERED")

    def test_guard_attribution_requires_verified_per_order_rpc_calls(self):
        own_hash, own, receipt, swap, coverage, calls = make_guard_rpc_fixture()
        out = mod.normalize("o", {"order_id": "o", "tx_hash": own_hash, "quote_block": 10}, {}, [],
            {own_hash: receipt}, {}, {}, block_transactions={own_hash: own}, pool_logs=[],
            rpc_records_by_order={own_hash: calls}, rpc_coverages_by_order={own_hash: coverage})
        skip = out["skip_attribution"]
        self.assertEqual(skip["class"], "LATER_BLOCK_POOL_MOVE")
        self.assertTrue(skip["coverage"]["complete"])
        self.assertEqual(skip["fact"]["evidence_label"], "LATER_BLOCK_PRICE_MATCH")
        self.assertEqual(skip["fact"]["price_source_transactions"], [swap["transactionHash"]])
        self.assertFalse(skip["root_cause_established"])

    def test_guard_attribution_without_per_order_coverage_preserves_fact_as_unknown(self):
        own_hash, own, receipt, swap, coverage, calls = make_guard_rpc_fixture()
        arrival_only = {**swap, "blockNumber": mod.as_int(swap["blockNumber"]), "data": None}
        weak_calls = [{**c, "params": None} if c["method"] == "eth_getLogs" else c for c in calls]
        out = mod.normalize("o", {"order_id": "o", "tx_hash": own_hash, "quote_block": 10}, {}, [],
            {own_hash: receipt}, {}, {}, block_transactions={own_hash: own}, pool_logs=[arrival_only, swap],
            rpc_records_by_order={own_hash: weak_calls}, rpc_coverages_by_order={"0xother": coverage})
        skip = out["skip_attribution"]
        self.assertEqual(skip["class"], "UNKNOWN")
        self.assertFalse(skip["coverage"]["complete"])
        self.assertEqual(skip["fact"]["evidence_label"], "LATER_BLOCK_PRICE_MATCH")
        self.assertEqual(skip["fact"]["price_source_transactions"], [swap["transactionHash"]])

    def test_requested_calls_recorded_is_not_accepted_without_rpc_params(self):
        own_hash, own, receipt, swap, coverage, calls = make_guard_rpc_fixture()
        weak_calls = [{**c, "params": None} if c["method"] == "eth_getLogs" else c for c in calls]
        out = mod.normalize("o", {"order_id": "o", "tx_hash": own_hash, "quote_block": 10}, {}, [],
            {own_hash: receipt}, {}, {}, block_transactions={own_hash: own}, pool_logs=[swap],
            rpc_records_by_order={own_hash: weak_calls}, rpc_coverages_by_order={own_hash: coverage})
        self.assertEqual(coverage["coverage_status"], "REQUESTED_CALLS_RECORDED")
        self.assertEqual(out["skip_attribution"]["class"], "UNKNOWN")
        self.assertFalse(out["skip_attribution"]["coverage"]["complete"])
        self.assertEqual(out["skip_attribution"]["fact"]["evidence_label"], "LATER_BLOCK_PRICE_MATCH")

    def test_input_loader_groups_rpc_records_by_exact_order_hash(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            own_hash = "0x" + "12" * 32
            rows = [
                {"type": "node_rpc_record", "order_tx_hash": own_hash, "method": "eth_getTransactionReceipt", "params": [own_hash], "result": {"status": "0x1", "logs": []}},
                {"type": "node_rpc_coverage", "order_tx_hash": own_hash, "coverage_status": "REQUESTED_CALLS_RECORDED"}
            ]
            (root / "node_rpc_raw.jsonl").write_text("\n".join(json.dumps(x) for x in rows) + "\n")
            loaded = mod.load_inputs(root)
            self.assertEqual(len(loaded[-2][own_hash]), 1)
            self.assertEqual(loaded[-1][own_hash]["coverage_status"], "REQUESTED_CALLS_RECORDED")
            self.assertEqual(loaded[5][own_hash]["status"], "0x1")

    def test_snapshot_envelope_expands_events_without_using_snapshot_clock_as_event_clock(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            event = {"event_type": "order_sent", "message": json.dumps({"event_type": "order_sent", "order_id": "o1", "tx_hash": "0x01", "t_send_raw_returned": 50})}
            envelope = {"kind": "events_snapshot", "stage": "canary", "path": "/remote/events.jsonl",
                        "lines": [json.dumps(event)], "mono_ns": 999, "wall_ns": 888}
            (root / "events-and-inventory.jsonl").write_text(json.dumps(envelope) + "\n")
            _, _, orders, diag, feed, receipts, blocks, comps, batches, arrivals, block_txs, pool_logs, clock_map, coverage, history, rpc_records, rpc_coverage = mod.load_inputs(root)
            self.assertIn("o1", orders)
            row = mod.normalize("o1", orders["o1"], {}, feed, receipts, blocks, comps, batches, arrivals, clock_map)
            self.assertEqual(row["times"]["send_raw_returned_mono_ns"], 50)
            self.assertIsNone(row["times"]["feed_trigger_mono_ns"])
            self.assertEqual(row["times_utc_source"]["send_raw_returned"], "estimated_from_same_node_wall_mono_calibration")
            self.assertEqual(clock_map["anchor_count"], 1)

    def test_latest_snapshot_recovers_exact_history_timing_eval_and_stage(self):
        with tempfile.TemporaryDirectory() as temp:
            snapshots = Path(temp) / "snapshots"
            old = snapshots / "s1"
            current = snapshots / "s2"
            old_events = old / "files/run/canary/state/events.jsonl"
            old_diag = old / "files/run/canary/diag/engine_diag.jsonl"
            old_eval = old / "files/run/canary/diag/blockfinal_timing.jsonl"
            current_events = current / "files/run/canary/state/events.jsonl"
            for path in (old_events, old_diag, old_eval, current_events):
                path.parent.mkdir(parents=True, exist_ok=True)
            current_events.write_text(json.dumps({"event_type": "order_sent", "message": json.dumps({"event_type": "order_sent", "order_id": "o1", "tx_hash": "0xown", "quote_block": 9})}) + "\n")
            old_diag.write_text("\n".join([
                json.dumps({"tag": "order_timing", "order_id": "o1", "t_log_recv": 100, "t_pipeline_done": 200, "t_send_raw_returned": 250}),
                json.dumps({"record": "node_ws_log_arrival", "block": 10, "tx_hash": "0xtrigger", "recv_ns": 100})
            ]) + "\n")
            old_eval.write_text(json.dumps({"record": "canonical_batch_eval", "block": 10, "eval_start_ns": 150, "eval_end_ns": 200}) + "\n")
            result = mod.load_inputs(current)
            _, provenance, orders, diag, feed, receipts, blocks, comps, batches, arrivals, txs, logs, clock, coverage, history, rpc_records, rpc_coverage = result
            self.assertEqual(orders["o1"]["stage"], "canary")
            self.assertEqual(diag["o1"]["t_log_recv"], 100)
            self.assertEqual(batches[10]["eval_end_ns"], 200)
            self.assertEqual(len(arrivals), 1)
            self.assertEqual(history["recovered_order_records"], 1)
            self.assertEqual(history["recovered_eval_records"], 1)
            self.assertEqual(history["recovered_log_arrivals"], 1)
            self.assertTrue(all(item["sha256"] for item in history["evidence"]))
            out = mod.normalize("o1", orders["o1"], diag["o1"], feed, receipts, blocks, comps, batches, arrivals)
            self.assertEqual(out["eval_block"], 10)
            self.assertTrue(out["eval_end_alignment"]["exact_match"])
            self.assertEqual(out["stage"], "canary")

    def test_history_scan_budget_overflow_raises(self):
        with tempfile.TemporaryDirectory() as temp:
            snapshots = Path(temp) / "snapshots"
            old_file = snapshots / "s1/files/run/window/state/events.jsonl"
            current_file = snapshots / "s2/files/run/window/state/events.jsonl"
            old_file.parent.mkdir(parents=True)
            current_file.parent.mkdir(parents=True)
            old_file.write_text("{}\n")
            current_file.write_text("{}\n")
            previous_limit = mod.MAX_HISTORY_SCAN_BYTES
            try:
                mod.MAX_HISTORY_SCAN_BYTES = 1
                with self.assertRaisesRegex(ValueError, "history scan budget exceeded"):
                    mod.load_inputs(snapshots / "s2")
            finally:
                mod.MAX_HISTORY_SCAN_BYTES = previous_limit


if __name__ == "__main__":
    unittest.main()
