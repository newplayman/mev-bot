import json
import os
import pathlib
import tempfile
import unittest
from unittest.mock import patch

from tools.onchain_research import gen_ga1_base_wave as pilot


class Response:
    status = 200
    def __init__(self, body): self.body = body
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def read(self): return self.body


class GenGa1BaseWaveTests(unittest.TestCase):
    def test_real_original_body_and_stratified_denominator(self):
        rows, evidence = pilot.load_source()
        selected = pilot.select_stratified(rows)
        self.assertEqual(len(selected), 30)
        self.assertEqual(sum(1 for r in rows if r["chain_id"] == 8453 and pilot.START <= r["timestamp"] < pilot.END), 1369)
        pointers = [pilot.verify_raw_pointer(e, evidence["raw_pages"], evidence["expected"]) for e in selected]
        self.assertEqual(len(pointers), 30)
        self.assertTrue(all(x["collateral_asset"] and x["loan_asset"] and x["borrower"] for x in pointers))

    def test_share_math_uses_integer_flooring(self):
        self.assertEqual(pilot.to_shares_down(3, 9, 6), 300_001)
        self.assertEqual(pilot.from_shares_down(300_001, 9, 6), 2)
        self.assertEqual(pilot.mul_div_down(10, 3, 4), 7)
        self.assertEqual(pilot.to_assets_up(3, 9, 6), 1)

    def test_taylor_accrual_and_health_factor_use_wad_integer_math(self):
        rate = 10**9
        self.assertEqual(pilot.taylor_compounded(rate, 2), 2_000_000_002)
        self.assertEqual(pilot.accrued_market_totals([1000, 1000, 500, 500, 10, 0], rate, 12), (500, 1000))
        hf, borrow_assets, max_borrow = pilot.health_factor_wad(10**18, 2 * 10**36, 5 * 10**17, 100, 1000, 100)
        self.assertEqual((hf, borrow_assets, max_borrow), (10**36, 1, 10**18))
        self.assertEqual(pilot.format_wad(125 * 10**16), "1.25")

    def test_position_log_deltas_sort_by_transaction_then_log(self):
        mid = "0x" + "11" * 32
        borrower = "0x" + "22" * 20
        topic_addr = "0x" + "00" * 12 + "22" * 20
        def log(kind, ix, tx, share):
            selector = pilot.LIQUIDATION_TOPICS[kind]
            payload = [0, share] if kind != "liquidate" else [0, share, 0, 0, 0]
            return {"topics": [selector, mid, "0x" + "00" * 32, topic_addr],
                    "data": "0x" + "".join(f"{x:064x}" for x in payload),
                    "logIndex": hex(ix), "transactionIndex": hex(tx), "transactionHash": f"0x{tx:064x}"}
        logs = [log("liquidate", 9, 3, 4), log("borrow", 2, 1, 7), log("repay", 1, 2, 2)]
        result = pilot.borrower_log_deltas(logs, mid, borrower)
        self.assertEqual([(x["kind"], x["share_delta"]) for x in result], [("borrow", 7), ("repay", -2), ("liquidate", -4)])
        liquidation_with_bad_debt = dict(logs[0])
        liquidation_with_bad_debt["data"] = "0x" + "".join(f"{x:064x}" for x in [0, 4, 0, 0, 3])
        decoded = pilot.borrower_log_deltas([liquidation_with_bad_debt], mid, borrower)[0]
        self.assertEqual(decoded["share_delta"], -7)
        self.assertEqual((decoded["repaid_shares"], decoded["bad_debt_shares"]), (4, 3))

    def test_wrong_response_id_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            client = pilot.RpcClient("https://unused", pathlib.Path(td), prior_count=0)
            with patch("urllib.request.urlopen", return_value=Response(b'{"jsonrpc":"2.0","id":"wrong","result":"0x2105"}')):
                result, record = client.call("eth_chainId", [])
            self.assertIsNone(result)
            self.assertEqual(record["error"]["type"], "WRONG_RESPONSE_ID")
            self.assertEqual(record["response_id"], "wrong")
            self.assertEqual(json.loads((pathlib.Path(td) / "rpc_request_ledger.jsonl").read_text())["response_id"], "wrong")

    def test_unknown_history_gate_does_not_assert_chain_or_code(self):
        with tempfile.TemporaryDirectory() as td:
            gate = pilot.build(pathlib.Path(td), do_rpc=False)
        self.assertEqual(gate["status"], "NOT_RUN")
        self.assertEqual(gate["chain_id"], "UNKNOWN")
        self.assertEqual(gate["morpho_code_present"], "UNKNOWN")

    def test_historical_gate_reports_access_block_not_archive_absence(self):
        gate = pilot.classify_history_gate([{"method": "eth_call", "http_status": 403, "endpoint": "https://mainnet.base.org"}])
        self.assertEqual(gate["status"], "BLOCKED_HISTORY")
        self.assertIn("not archive absence", gate["reason"])

    def test_budget_is_checked_before_dispatch(self):
        with tempfile.TemporaryDirectory() as td:
            ledger = pathlib.Path(td) / "rpc_request_ledger.jsonl"
            ledger.write_text("{}\n{}\n")
            client = pilot.RpcClient("https://unused", pathlib.Path(td), max_http=2, prior_count=2)
            with patch("urllib.request.urlopen") as send:
                with self.assertRaisesRegex(RuntimeError, "HTTP_BUDGET_EXHAUSTED"):
                    client.call("eth_chainId", [])
                send.assert_not_called()

    def test_resume_preserves_cumulative_budget_and_unique_attempts(self):
        with tempfile.TemporaryDirectory() as td:
            ledger = pathlib.Path(td) / "rpc_request_ledger.jsonl"
            ledger.write_text(json.dumps({"cumulative_seq": 42, "unique_attempt": 7}) + "\n")
            client = pilot.RpcClient("https://unused", pathlib.Path(td), prior_count=15)
            self.assertEqual(client.count, 42)
            self.assertEqual(client.unique_attempt, 7)

    def test_429_stops_without_retry_and_is_ledgered(self):
        with tempfile.TemporaryDirectory() as td:
            client = pilot.RpcClient("https://unused", pathlib.Path(td), prior_count=0)
            import io
            exc = __import__("urllib.error", fromlist=["HTTPError"]).HTTPError("https://unused", 429, "rate limit", {}, io.BytesIO(b'{"error":"rate limit"}'))
            with patch("urllib.request.urlopen", side_effect=exc) as send:
                with self.assertRaisesRegex(RuntimeError, "RATE_LIMIT_STOP"):
                    client.call("eth_chainId", [])
                self.assertEqual(send.call_count, 1)
            rec = json.loads((pathlib.Path(td) / "rpc_request_ledger.jsonl").read_text())
            self.assertEqual(rec["http_status"], 429)
            self.assertTrue(rec["request_body_sha256"] and rec["response_body_sha256"])
            self.assertEqual(rec["response_body"], '{"error":"rate limit"}')
            self.assertEqual(rec["response_body_b64"], "eyJlcnJvciI6InJhdGUgbGltaXQifQ==")

    def test_public_http_error_keeps_original_body_bytes(self):
        with tempfile.TemporaryDirectory() as td:
            client = pilot.RpcClient("https://unused", pathlib.Path(td), prior_count=0)
            import io
            raw = b'{ "error" : "forbidden", "raw":true }'
            exc = __import__("urllib.error", fromlist=["HTTPError"]).HTTPError("https://unused", 403, "Forbidden", {}, io.BytesIO(raw))
            with patch("urllib.request.urlopen", side_effect=exc):
                value, rec = client.call("eth_call", [{"to": pilot.MORPHO_BASE}, "0x1"])
            self.assertIsNone(value)
            self.assertEqual(rec["http_status"], 403)
            self.assertEqual(rec["response_body"].encode(), raw)
            self.assertEqual(rec["response_body_b64"], "eyAiZXJyb3IiIDogImZvcmJpZGRlbiIsICJyYXciOnRydWUgfQ==")

    def test_key2_secret_response_stops_and_never_persists_secret(self):
        sentinel = "SENTINEL_KEY_DO_NOT_LEAK"
        with tempfile.TemporaryDirectory() as td:
            out = pathlib.Path(td) / "out"; out.mkdir()
            client = pilot.RpcClient("https://base-mainnet.g.alchemy.com/v2/" + sentinel, out,
                                     prior_count=0, key2=True, journal=pathlib.Path(td) / "journal.jsonl", secret=sentinel)
            body = json.dumps({"jsonrpc":"2.0", "id":"ga1-r1-0001", "error":{"message":sentinel}}).encode()
            with patch("urllib.request.urlopen", return_value=Response(body)):
                with self.assertRaisesRegex(RuntimeError, "SECRET_IN_RESPONSE_STOP_UNVERIFIABLE"):
                    client.call("eth_chainId", [])
            saved = (out / "rpc_request_ledger.jsonl").read_text()
            self.assertNotIn(sentinel, saved)
            self.assertIn("https://base-mainnet.g.alchemy.com/v2/***", saved)
            self.assertTrue(json.loads(saved)["response_body_redacted_unverifiable"])
            self.assertNotIn(sentinel, (pathlib.Path(td) / "journal.jsonl").read_text())

    def test_key2_cu_precharge_and_cap_prevent_dispatch(self):
        with tempfile.TemporaryDirectory() as td:
            journal = pathlib.Path(td) / "journal.jsonl"
            journal.write_text(json.dumps({"cu_reserved": pilot.KEY2_LIMIT_CU}) + "\n")
            client = pilot.RpcClient("https://unused", pathlib.Path(td), prior_count=0, key2=True, journal=journal)
            with patch("urllib.request.urlopen") as send:
                with self.assertRaisesRegex(RuntimeError, "KEY2_CU_BUDGET_EXHAUSTED"):
                    client.call("eth_chainId", [])
                send.assert_not_called()

    def test_key2_resume_adds_to_shared_journal_and_failure_stays_precharged(self):
        with tempfile.TemporaryDirectory() as td:
            journal = pathlib.Path(td) / "journal.jsonl"
            journal.write_text(json.dumps({"cu_reserved": 52, "utc": "2020-01-01T00:00:00+00:00"}) + "\n")
            client = pilot.RpcClient("https://unused", pathlib.Path(td), prior_count=0, key2=True, journal=journal)
            import io
            exc = __import__("urllib.error", fromlist=["HTTPError"]).HTTPError("https://unused", 500, "error", {}, io.BytesIO(b"failure"))
            with patch("urllib.request.urlopen", side_effect=exc):
                value, record = client.call("eth_call", [{"to": pilot.MORPHO_BASE}, "0x1"])
            self.assertIsNone(value)
            entries = [json.loads(x) for x in journal.read_text().splitlines()]
            self.assertEqual(sum(x["cu_reserved"] for x in entries), 78)
            self.assertEqual(record["cu_reserved"], 26)
            self.assertTrue(entries[-1]["request_id"].startswith("ga1-r1-"))

    def test_key2_request_sequence_does_not_include_public_ledger_counts(self):
        with tempfile.TemporaryDirectory() as td:
            client = pilot.RpcClient("https://unused", pathlib.Path(td), prior_count=53,
                                     key2=True, journal=pathlib.Path(td) / "journal.jsonl")
            self.assertEqual(client.count, 0)

    def test_log_span_and_unlisted_method_fail_before_charge(self):
        with tempfile.TemporaryDirectory() as td:
            journal = pathlib.Path(td) / "journal.jsonl"
            client = pilot.RpcClient("https://unused", pathlib.Path(td), prior_count=0, key2=True, journal=journal)
            with patch("urllib.request.urlopen") as send:
                with self.assertRaisesRegex(RuntimeError, "LOG_RANGE_EXCEEDS_10_BLOCKS"):
                    client.call("eth_getLogs", [{"fromBlock":"0x1", "toBlock":"0xc"}])
                with self.assertRaisesRegex(RuntimeError, "METHOD_NOT_ALLOWLISTED"):
                    client.call("eth_sendRawTransaction", [])
                send.assert_not_called()
            self.assertFalse(journal.exists())

    def test_endpoint_provider_and_network_are_runtime_configurable(self):
        with patch.dict(os.environ, {"STATE_RPC_URL":"https://source.invalid/v2/SECRET_SENTINEL", "GA_RPC_NETWORK":"eth", "GA_RPC_PROVIDER":"alchemy"}):
            endpoint, secret = pilot.endpoint_from_env()
        self.assertEqual(endpoint, "https://eth-mainnet.g.alchemy.com/v2/SECRET_SENTINEL")
        self.assertEqual(secret, "SECRET_SENTINEL")
        with patch.dict(os.environ, {"STATE_RPC_URL":"https://source.invalid/token", "GA_RPC_PROVIDER":"custom", "GA_RPC_ENDPOINT":"http://127.0.0.1:8545"}):
            endpoint, secret = pilot.endpoint_from_env()
        self.assertEqual(endpoint, "http://127.0.0.1:8545")
        self.assertEqual(secret, "token")


if __name__ == "__main__":
    unittest.main()
