import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from t003_pooltogether_census import (CensusError, RpcClient, coverage_record,
    enrich_transaction, load_manifest, scan_logs, summarize_executors)
from t003_live_sample import SWAP_TOPIC, decode_pair_swap


class FakeClient:
    def __init__(self):
        self.calls = 0
    def call(self, method, params):
        self.calls += 1
        return [{"blockNumber": params[0]["fromBlock"], "blockHash": params[0]["fromBlock"],
                 "transactionHash": "0xabc", "logIndex": "0x0"}]


class CensusTests(unittest.TestCase):
    def test_scan_resumes_from_checkpoint_and_covers_range(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = FakeClient()
            out = Path(tmp)
            first = scan_logs(client, address="0x1", topic="0xt", start=10, end=11,
                              step=1, out_dir=out, chain="base", event_name="created")
            self.assertEqual(first["last_complete_block"], 11)
            self.assertEqual(first["log_count"], 2)
            resumed = scan_logs(client, address="0x1", topic="0xt", start=10, end=12,
                                step=1, out_dir=out, chain="base", event_name="created")
            self.assertEqual(resumed["last_complete_block"], 12)
            self.assertEqual(client.calls, 3)
            self.assertTrue(coverage_record(chain="base", start_block=10, end_block=12,
                                            checkpoint=resumed, deployment_scope="verified")["complete"])

    def test_mismatched_checkpoint_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            scan_logs(FakeClient(), address="0x1", topic="0xt", start=1, end=1,
                      step=1, out_dir=out, chain="base", event_name="events")
            with self.assertRaises(CensusError):
                scan_logs(FakeClient(), address="0x2", topic="0xt", start=1, end=2,
                          step=1, out_dir=out, chain="base", event_name="events")

    def test_non_list_log_response_fails_closed(self):
        class BadClient(FakeClient):
            def call(self, method, params):
                return {"error": "not a result list"}
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(CensusError):
                scan_logs(BadClient(), address="0x1", topic="0xt", start=1, end=1,
                          step=1, out_dir=Path(tmp), chain="base", event_name="events")

    def test_append_before_checkpoint_crash_deduplicates_on_resume(self):
        from unittest.mock import patch
        import t003_pooltogether_census as census
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            original_replace = census.os.replace
            calls = {"n": 0}
            def crash_once(src, dst):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise OSError("simulated crash")
                original_replace(src, dst)
            with patch.object(census.os, "replace", side_effect=crash_once):
                with self.assertRaises(OSError):
                    scan_logs(FakeClient(), address="0x1", topic="0xt", start=1, end=1,
                              step=1, out_dir=out, chain="base", event_name="events")
            result = scan_logs(FakeClient(), address="0x1", topic="0xt", start=1, end=1,
                               step=1, out_dir=out, chain="base", event_name="events")
            self.assertEqual(result["log_count"], 1)
            streams = list(out.glob("*.jsonl"))
            self.assertEqual(len(streams), 1)
            self.assertEqual(len(streams[0].read_text().splitlines()), 1)

    def test_checkpoint_rejects_step_mismatch_and_rpc_disallows_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            scan_logs(FakeClient(), address="0x1", topic="0xt", start=1, end=1,
                      step=1, out_dir=out, chain="base", event_name="events")
            with self.assertRaises(CensusError):
                scan_logs(FakeClient(), address="0x1", topic="0xt", start=1, end=2,
                          step=2, out_dir=out, chain="base", event_name="events")
        with self.assertRaises(CensusError):
            RpcClient("https://example.invalid").call("eth_sendRawTransaction", ["0x"])

    def test_manifest_requires_verification_sources_and_topics(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "m.json"
            p.write_text(json.dumps({"verified": True, "sources": ["official"], "chains": {
                "base": {"factories": ["0x1"], "start_block": 1,
                         "pair_created_topic": "0xp", "liquidation_topics": ["0xl"]}}}))
            self.assertTrue(load_manifest(p)["verified"])
            p.write_text('{"verified": false}')
            with self.assertRaises(CensusError):
                load_manifest(p)

    def test_enrichment_uses_receipt_and_block_but_keeps_usd_unknown(self):
        class MetadataClient:
            def call(self, method, params):
                if method == "eth_getTransactionByHash": return {"from": "0xa", "to": "0xb", "gasPrice": "0x2"}
                if method == "eth_getTransactionReceipt": return {"gasUsed": "0x3", "effectiveGasPrice": "0x4"}
                return {"timestamp": "0x10"}
        row = enrich_transaction(MetadataClient(), {"transactionHash": "0xt", "blockHash": "0xb",
                                                    "blockNumber": "0x5"})
        self.assertEqual(row["tx_from"], "0xa")
        self.assertEqual(row["gas_l2_execution_wei"], "12")
        self.assertIsNone(row["gas_cost_native_wei"])
        self.assertEqual(row["gas_fee_status"], "l1_fee_unknown")
        self.assertIsNone(row["gas_cost_usd"])

    def test_executor_summary_keeps_unpriced_rows_out_of_profit_stats(self):
        summary = summarize_executors([{"tx_from": "0xa", "net_profit_usd": 10},
                                       {"tx_from": "0xb", "net_profit_usd": None}])
        self.assertEqual(summary["priced_rows"], 1)
        self.assertEqual(summary["net_profit_median_usd"], 10)
        self.assertEqual(summary["unpriced_rows"], 1)

    def test_pair_swap_event_decoder(self):
        words = [format(12, "064x"), format(15, "064x"), format(13, "064x"), format(128, "064x"),
                 format(2, "064x"), "aabb".ljust(64, "0")]
        log = {"address": "0xpair", "topics": [SWAP_TOPIC, "0x" + "0"*63 + "1",
                "0x" + "0"*63 + "2"], "data": "0x" + "".join(words)}
        row = decode_pair_swap(log)
        self.assertEqual(row["amount_out_raw"], "12")
        self.assertEqual(row["amount_in_raw"], "13")
        self.assertEqual(row["sender"], "0x" + "0"*39 + "1")

    def test_rpc_budget_is_durable_across_client_instances(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self): return b'{"jsonrpc":"2.0","id":1,"result":"0x2105"}'
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "rpc_usage_state.json"
            with patch("t003_pooltogether_census.urllib.request.urlopen", return_value=Response()):
                RpcClient("https://example.invalid", rps=1000, call_budget=2,
                          usage_path=ledger, provider_alias="mock").call("eth_chainId", [])
                RpcClient("https://example.invalid", rps=1000, call_budget=2,
                          usage_path=ledger, provider_alias="mock").call("eth_chainId", [])
                final = RpcClient("https://example.invalid", rps=1000, call_budget=2,
                                  usage_path=ledger, provider_alias="mock")
                with self.assertRaises(CensusError):
                    final.call("eth_chainId", [])
            saved = json.loads(ledger.read_text())
            self.assertEqual(saved["calls_total"], 2)
            self.assertEqual(saved["calls_by_method"]["eth_chainId"], 2)

    def test_receipt_fee_total_requires_l1_and_operator_components(self):
        from t003_pooltogether_census import receipt_fee_components
        full = receipt_fee_components({"l1Fee": "0x5", "operatorFee": "0x7", "l1GasUsed": "0x1"}, 10)
        self.assertEqual(full["gas_total_known_wei"], "22")
        self.assertEqual(full["gas_fee_status"], "complete_components_known")
        partial = receipt_fee_components({"l1Fee": "0x5"}, 10)
        self.assertIsNone(partial["gas_total_known_wei"])
        self.assertEqual(partial["gas_fee_status"], "operator_fee_unknown")


if __name__ == "__main__":
    unittest.main()
