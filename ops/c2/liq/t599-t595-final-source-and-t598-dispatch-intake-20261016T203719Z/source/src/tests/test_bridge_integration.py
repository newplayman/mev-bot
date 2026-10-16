from __future__ import annotations
import copy
import hashlib
import http.client
import json
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import frozen_bridge_binding as binding
import sender_primitive as sender
from base import r2_sender
from frozen_bridge_binding import BridgeBindingError

CANDIDATE = Path(__file__).resolve().parents[2]
FIXTURES = CANDIDATE / "fixtures" / "bridge"
EXPECTED_BRIDGE_SHA = "d8566d32d31a94cc54f4fda220f65e74266f526b8daf190f24b0a924cc3959b9"
EXPECTED_HASHES = {
    "89990566:nodestate": ("a91f03e03c7952c9c47293c9b66433863366acaffa5623b0379c72c8d1ace5b5", 1572),
    "89991226:nodestate": ("f8032e38f599d8b9a55e4d0f50e7514d9bdb4d58376a3721370d632510533269", 932),
}
FAKE_RAW_BYTES = b"\x01\x02\x03"  # deliberately invalid; never signed or persisted
FAKE_TX_HASH = "0x" + "ab" * 32


def load_items():
    output = json.loads((FIXTURES / "bridge_verified_output.json").read_text())
    journal = [json.loads(line) for line in (FIXTURES / "nodestate-would-send-journal.jsonl").read_text().splitlines() if line]
    events = [json.loads(line) for line in (FIXTURES / "nodestate-events-would-send-selected.jsonl").read_text().splitlines() if line]
    by_id = {row["event_id"]: row for row in journal}
    by_block = {row["event"]["block"]: row for row in events}
    return [
        {"bridge_output": result,
         "journal_record": by_id[result["event_id"]],
         "event_record": by_block[result["block"]]}
        for result in output
    ]


class BridgeBindingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.items = load_items()

    def test_both_history_records_rebuild_exact_hash_and_length(self):
        self.assertEqual(binding.FROZEN_BRIDGE_SHA256, EXPECTED_BRIDGE_SHA)
        summaries = binding.verify_posthoc_records(self.items)
        self.assertEqual(len(summaries), 2)
        self.assertEqual({row["event_id"]: (row["sha256"], row["bytes"]) for row in summaries}, EXPECTED_HASHES)
        for item, summary in zip(self.items, summaries):
            out = item["bridge_output"]
            self.assertEqual(summary["bound_status"], "BOUND")
            self.assertEqual(summary["min_profit_wei"], int(out["minProfit"]))
            self.assertEqual(summary["max_block"], int(out["maxBlock"]))
            self.assertEqual(summary["sha256"], item["journal_record"]["calldata_sha256"])
            self.assertEqual(summary["sha256"], item["event_record"]["event"]["would_send"]["calldata_sha256"])
            self.assertEqual(summary["bytes"], item["event_record"]["event"]["would_send"]["calldata_bytes"])

    def test_sender_keeps_final_protected_profit_and_rejects_cd0(self):
        item = self.items[0]
        proof = binding.bind_posthoc_record(item)
        out = item["bridge_output"]
        frozen = __import__("frozen_bridge").decode_plan(proof["calldata"])
        cd0 = __import__("frozen_bridge").decode_plan(out["cd0_hex"])
        self.assertEqual(proof["calldata"], out["final_calldata_hex"])
        self.assertEqual(proof["min_profit_wei"], int(out["minProfit"]))
        self.assertGreater(proof["min_profit_wei"], 1)
        self.assertEqual(int(frozen["min_profit_wei"]), int(out["minProfit"]))
        self.assertEqual(int(cd0["min_profit_wei"]), 1)
        with self.assertRaises(BridgeBindingError) as caught:
            binding.bind_sender_record(item, prepared_block=proof["block"],
                                       now_epoch=proof["deadline"] - 1,
                                       provided_calldata=out["cd0_hex"])
        self.assertEqual(caught.exception.code, "BRIDGE_CALLDATA_OVERRIDE_MISMATCH")

    def test_historical_n_plus_8_is_bound_but_not_sender_eligible(self):
        for item in self.items:
            proof = binding.bind_posthoc_record(item)
            self.assertEqual(proof["max_block"], proof["block"] + 8)
            with self.assertRaises(BridgeBindingError) as caught:
                binding.bind_sender_record(item, prepared_block=proof["block"],
                                           now_epoch=proof["deadline"] - 1)
            self.assertEqual(caught.exception.code, "BRIDGE_MAX_BLOCK_NOT_N_PLUS_ONE")

    def test_expired_sender_record_is_rejected(self):
        proof = binding.bind_posthoc_record(self.items[0])
        with self.assertRaises(BridgeBindingError) as caught:
            binding.bind_sender_record(self.items[0], prepared_block=proof["block"],
                                       now_epoch=proof["deadline"])
        self.assertEqual(caught.exception.code, "BRIDGE_DEADLINE_EXPIRED")

    def test_wrong_authoritative_hash_rejected_despite_claimed_bound(self):
        item = copy.deepcopy(self.items[0])
        item["bridge_output"]["bound_status"] = "BOUND"
        item["bridge_output"]["hash"] = "0" * 64
        item["bridge_output"]["final_calldata_sha256"] = "0" * 64
        with self.assertRaises(BridgeBindingError) as caught:
            binding.bind_posthoc_record(item)
        self.assertEqual(caught.exception.code, "BRIDGE_JOURNAL_EVENT_HASH_MISMATCH")

    def test_bad_route_hash_rejected_even_if_input_claims_bound(self):
        item = copy.deepcopy(self.items[0])
        item["bridge_output"]["bound_status"] = "BOUND"
        item["bridge_output"]["route"][0]["min_out_wei"] = str(
            int(item["bridge_output"]["route"][0]["min_out_wei"]) + 1)
        with self.assertRaises(BridgeBindingError) as caught:
            binding.bind_posthoc_record(item)
        self.assertEqual(caught.exception.code, "BRIDGE_BUILD_NOT_BOUND")

    def test_missing_min_out_field_rejected_even_if_input_claims_bound(self):
        item = copy.deepcopy(self.items[0])
        item["bridge_output"]["bound_status"] = "BOUND"
        item["bridge_output"]["route"][0].pop("min_out_wei")
        with self.assertRaises(BridgeBindingError) as caught:
            binding.bind_posthoc_record(item)
        self.assertEqual(caught.exception.code, "BRIDGE_ROUTE_FIELDS_MISSING")

    def test_route_identity_and_zero_value_are_rechecked(self):
        wrong_route = copy.deepcopy(self.items[0])
        wrong_route["bridge_output"]["route"][0]["token_out"] = "0x" + "00" * 20
        with self.assertRaises(BridgeBindingError):
            binding.bind_posthoc_record(wrong_route)
        wrong_value = copy.deepcopy(self.items[0])
        wrong_value["bridge_output"]["value0"] = 1
        with self.assertRaises(BridgeBindingError) as caught:
            binding.bind_posthoc_record(wrong_value)
        self.assertEqual(caught.exception.code, "BRIDGE_OWNER_TARGET_OR_VALUE_MISMATCH")

    def test_posthoc_and_sender_call_the_same_frozen_builder(self):
        original = binding.frozen_build
        with mock.patch.object(binding, "frozen_build", wraps=original) as shared_build:
            binding.bind_posthoc_record(self.items[0])
            proof = binding.bind_posthoc_record(self.items[0])
            with self.assertRaises(BridgeBindingError):
                binding.bind_sender_record(self.items[0], prepared_block=proof["block"],
                                           now_epoch=proof["deadline"] - 1)
        self.assertEqual(shared_build.call_count, 3)

    def test_posthoc_requires_all_records_and_rejects_duplicates(self):
        with self.assertRaises(BridgeBindingError) as caught:
            binding.verify_posthoc_records([])
        self.assertEqual(caught.exception.code, "POSTHOC_BRIDGE_RECORDS_REQUIRED")
        with self.assertRaises(BridgeBindingError) as caught2:
            binding.verify_posthoc_records([self.items[0], self.items[0]])
        self.assertEqual(caught2.exception.code, "POSTHOC_BRIDGE_DUPLICATE_EVENT")


class _LocalRPCServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    def __init__(self):
        self.requests = []
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                owner.requests.append({"method": self.command, "path": self.path,
                                       "host": self.headers.get("Host"),
                                       "user_agent": self.headers.get("User-Agent"),
                                       "body": body})
                response = json.dumps({"jsonrpc": "2.0", "id": 1, "result": FAKE_TX_HASH}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(response)))
                self.end_headers()
                self.wfile.write(response)
            def log_message(self, fmt, *args):
                return
        super().__init__(("127.0.0.1", 0), Handler)


class _ContextResponse:
    def __init__(self, connection, response):
        self.connection = connection
        self.response = response
        self.status = response.status
    def read(self, size=-1):
        return self.response.read(size)
    def __enter__(self):
        return self
    def __exit__(self, exc_type, exc, tb):
        self.response.close()
        self.connection.close()


class SubmitTransportBranchTests(unittest.TestCase):
    def setUp(self):
        self.server = _LocalRPCServer()
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]
        self.real_http_connection = http.client.HTTPConnection

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def _assert_local_request(self):
        self.assertEqual(len(self.server.requests), 1)
        req = self.server.requests[0]
        self.assertEqual(req["method"], "POST")
        self.assertEqual(req["host"], r2_sender.OFFICIAL_URL.split("//", 1)[1])
        self.assertEqual(req["user_agent"], r2_sender.USER_AGENT)
        payload = json.loads(req["body"])
        self.assertEqual(payload["method"], "eth_sendRawTransaction")
        self.assertEqual(payload["params"], ["0x" + FAKE_RAW_BYTES.hex()])

    def test_official_submit_post_callback_branch_one_loopback_request(self):
        calls = []
        fake_port = self.port
        real_http = self.real_http_connection
        class LoopbackHTTPS:
            def __init__(self, host, port=443, timeout=None, **kwargs):
                calls.append((host, port, timeout))
                if host != "rpc.mainnet.chain.robinhood.com" or port != 443 or timeout != 8.0:
                    raise AssertionError("frozen HTTPS route mismatch")
                self.inner = real_http("127.0.0.1", fake_port, timeout=timeout)
            def request(self, method, path, body=None, headers=None):
                local_headers = dict(headers or {})
                local_headers["Host"] = "rpc.mainnet.chain.robinhood.com"
                self.inner.request(method, "/mock", body=body, headers=local_headers)
            def getresponse(self):
                return self.inner.getresponse()
            def close(self):
                self.inner.close()
        callback = lambda url, body, headers: sender.official_submit_post(r2_sender, url, body, headers)
        with mock.patch.object(sender.http.client, "HTTPSConnection", LoopbackHTTPS):
            submitter = sender.R2Submitter(r2_sender, post=callback)
            tx_hash = submitter.submit_once(FAKE_RAW_BYTES)
        self.assertEqual(tx_hash, FAKE_TX_HASH)
        self.assertEqual(submitter.calls, 1)
        self.assertEqual(calls, [("rpc.mainnet.chain.robinhood.com", 443, 8.0)])
        self._assert_local_request()

    def test_post_none_direct_branch_mocked_to_loopback_once(self):
        calls = []
        port = self.port
        real_http = self.real_http_connection
        def local_urlopen(request, timeout=None, **kwargs):
            parsed = urllib.parse.urlsplit(request.full_url)
            if parsed.scheme != "https" or parsed.hostname != "rpc.mainnet.chain.robinhood.com":
                raise AssertionError("frozen direct route mismatch")
            if timeout != 8:
                raise AssertionError("frozen timeout mismatch")
            calls.append((request.full_url, timeout))
            headers = {key: value for key, value in request.header_items()}
            headers["Host"] = parsed.netloc
            connection = real_http("127.0.0.1", port, timeout=timeout)
            connection.request(request.get_method(), "/mock", body=request.data, headers=headers)
            response = connection.getresponse()
            return _ContextResponse(connection, response)
        with mock.patch.object(r2_sender.urllib.request, "urlopen", local_urlopen):
            submitter = sender.R2Submitter(r2_sender, post=None)
            tx_hash = submitter.submit_once(FAKE_RAW_BYTES)
        self.assertEqual(tx_hash, FAKE_TX_HASH)
        self.assertEqual(submitter.calls, 1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], r2_sender.OFFICIAL_URL)
        self._assert_local_request()


if __name__ == "__main__":
    unittest.main()
