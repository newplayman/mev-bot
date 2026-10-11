import hashlib
import importlib.util
import json
import pathlib
import tempfile
import unittest

MOD_PATH = pathlib.Path(__file__).parents[1] / "tools/onchain_research/gen_g024ax_rpc_words.py"
spec = importlib.util.spec_from_file_location("rpc_words", MOD_PATH)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class RpcWordTests(unittest.TestCase):
    def fixture(self, params=None, body=None, expected=None, preparams=None, status="SUCCESS",
                request_id=None, pre_request_id=None, include_response_id=True):
        td = tempfile.TemporaryDirectory()
        root = pathlib.Path(td.name)
        (root / "raw").mkdir()
        out = root / "out"
        raw = root / "raw" / "body.raw"
        if body is None:
            body = {"jsonrpc": "2.0", "id": 7, "result": "0x" + "00" * 32}
        if not include_response_id and isinstance(body, dict):
            body.pop("id", None)
        data = json.dumps(body).encode()
        raw.write_bytes(data)
        sha = hashlib.sha256(data).hexdigest()
        params = params or {"to": "0xabc", "data": "0x12345678", "block": "0x10"}
        q = dict(params if preparams is None else preparams)
        pre = {"caller": "x", "call_id": "1", "started_at_utc": "t", "status": "PENDING",
               "method": "eth_call", "url": "u", "params": q, "is_rpc": True}
        post = {"caller": "x", "call_id": "1", "started_at_utc": "t", "status": status,
                "method": "eth_call", "url": "u", "params": params, "is_rpc": True,
                "raw_path": str(raw), "response_sha256": sha if expected is None else expected}
        if status == "HTTP_ERROR":
            post["status_code"] = 429
        if pre_request_id is not None:
            pre["request_id"] = pre_request_id
        if request_id is not None:
            post["request_id"] = request_id
        (root / "ledger.jsonl").write_text(json.dumps(pre) + "\n" + json.dumps(post) + "\n")
        mod.run(root, out)
        record = json.loads((out / "rpc_word_index.json").read_text())["attempts"][0]
        return td, record

    def test_frozen_181_attempts_132_observed_and_two_raw_deep(self):
        root = pathlib.Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g027")
        if not root.exists():
            self.skipTest("frozen corpus unavailable")
        with tempfile.TemporaryDirectory() as td:
            summary = mod.run(root, pathlib.Path(td), 600)
            index = json.loads((pathlib.Path(td) / "rpc_word_index.json").read_text())
            manifest = json.loads((pathlib.Path(td) / "sha256_manifest.json").read_text())
            ledger_rows = [json.loads(line) for line in (root / "ledger.jsonl").read_text().splitlines()]
            attempts = index["attempts"]
            self.assertEqual(summary["attempts"], 181)
            self.assertEqual(summary["observed"], 110)
            self.assertEqual(summary["observed_empty_return"], 22)
            self.assertEqual(summary["accepted_total_including_empty"], 132)
            self.assertEqual(summary["excluded"] + summary["accepted_total_including_empty"], 181)
            self.assertEqual(manifest["scanned_file_count_including_ledger"], 181)
            self.assertEqual(len(manifest["inputs"]), 181)
            for attempt in [a for a in attempts if a["pair_status"] == "OBSERVED"][:2]:
                path = pathlib.Path(attempt["body_locator"]["path"])
                raw = json.loads(path.read_text())
                pre_line = int(attempt["ledger_locators"]["pre"].split(":")[1])
                post_line = int(attempt["ledger_locators"]["post"].split(":")[1])
                pre, post = ledger_rows[pre_line - 1], ledger_rows[post_line - 1]
                self.assertEqual(pre["params"], post["params"])
                self.assertEqual(attempt["request_binding"]["to"], post["params"]["to"])
                self.assertEqual(attempt["request_binding"]["calldata"], post["params"]["data"])
                self.assertEqual(attempt["request_binding"]["block_rawscope"], post["params"]["block"])
                self.assertEqual(attempt["body_locator"]["json_pointer"], "/result")
                self.assertEqual(attempt["body_locator"]["path"], post["raw_path"])
                self.assertEqual(attempt["body_locator"]["sha256_observed"], hashlib.sha256(path.read_bytes()).hexdigest())
                self.assertEqual(attempt["return_words"], [
                    {"index": i, "hex": "0x" + f"{v:064x}", "uint256_decimal": str(v), "unit": "UNKNOWN"}
                    for i, v in enumerate(mod.decode_words(raw["result"]))
                ])

    def test_error_sha_excluded(self):
        td, attempt = self.fixture(expected="0" * 64)
        self.addCleanup(td.cleanup)
        self.assertIn("body_sha_mismatch_or_unbound", attempt["exclusions"])

    def test_request_params_conflict_excluded(self):
        td, attempt = self.fixture(preparams={"to": "other", "data": "0x12345678", "block": "latest"})
        self.addCleanup(td.cleanup)
        self.assertIn("request_binding_conflict", attempt["exclusions"])

    def test_jsonrpc_error_excluded(self):
        td, attempt = self.fixture(body={"jsonrpc": "2.0", "id": 7, "error": {"code": -1, "message": "bad"}})
        self.addCleanup(td.cleanup)
        self.assertIn("jsonrpc_error", attempt["exclusions"])

    def test_http_error_with_result_is_not_promoted_and_status_retained(self):
        td, attempt = self.fixture(status="HTTP_ERROR", body={"jsonrpc": "2.0", "id": 7, "result": "0x" + "00" * 32})
        self.addCleanup(td.cleanup)
        self.assertEqual(attempt["http_status"], 429)
        self.assertIn("http_or_transport_status_not_success", attempt["exclusions"])
        self.assertEqual(attempt["pair_status"], "EXCLUDED")

    def test_malformed_return_length_and_bare_hex_excluded(self):
        td, attempt = self.fixture(body={"jsonrpc": "2.0", "id": 7, "result": "0x12"})
        self.addCleanup(td.cleanup)
        self.assertIn("malformed_return_word_length", attempt["exclusions"])
        td2, bare = self.fixture(body="0x" + "00" * 32)
        self.addCleanup(td2.cleanup)
        self.assertIn("result_not_jsonrpc_hex", bare["exclusions"])

    def test_odd_calldata_excluded(self):
        td, attempt = self.fixture(params={"to": "0xabc", "data": "0x123", "block": "0x10"})
        self.addCleanup(td.cleanup)
        self.assertIn("calldata_not_even_jsonrpc_data", attempt["exclusions"])

    def test_packed_calldata_tail_is_preserved(self):
        td, attempt = self.fixture(params={"to": "0xabc", "data": "0x12345678" + "11" * 32 + "aabb", "block": "0x10"})
        self.addCleanup(td.cleanup)
        binding = attempt["request_binding"]
        self.assertEqual(binding["parameter_words"], ["0x" + "11" * 32])
        self.assertEqual(binding["parameter_tail_hex"], "0xaabb")
        self.assertEqual(binding["parameter_decode_status"], "ABI_UNKNOWN_WITH_TAIL")
        self.assertEqual(attempt["pair_status"], "OBSERVED")

    def test_missing_response_and_request_ids_remain_unknown(self):
        td, attempt = self.fixture(include_response_id=False)
        self.addCleanup(td.cleanup)
        self.assertEqual(attempt["request_binding"]["ledger_request_id_status"], "UNKNOWN")
        self.assertEqual(attempt["request_binding"]["response_id_status"], "UNKNOWN")

    def test_independent_request_id_mismatch_excluded(self):
        td, attempt = self.fixture(request_id="req-8", pre_request_id="req-8")
        self.addCleanup(td.cleanup)
        self.assertIn("response_request_id_mismatch", attempt["exclusions"])

    def test_uint256_precision_and_unknown_unit(self):
        n = 2**256 - 1
        self.assertEqual(mod.decode_words("0x" + f"{n:064x}"), [n])
        td, attempt = self.fixture(body={"jsonrpc": "2.0", "id": 7, "result": "0x" + f"{n:064x}"})
        self.addCleanup(td.cleanup)
        self.assertEqual(attempt["return_words"][0]["uint256_decimal"], str(n))
        self.assertEqual(attempt["return_words"][0]["unit"], "UNKNOWN")
        self.assertEqual(attempt["abi_binding"]["status"], "UNKNOWN")

    def test_selector_keccak_known_transfer(self):
        self.assertEqual(mod.selector("transfer(address,uint256)"), "a9059cbb")


if __name__ == "__main__":
    unittest.main()


def test_parent_success_label_with_http_429_is_excluded(tmp_path):
    root = tmp_path / "in"; (root / "raw").mkdir(parents=True)
    body = root / "raw" / "response.raw"
    body.write_text(json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0x" + "00" * 32}))
    pre = {"caller": "parent", "call_id": "a", "started_at_utc": "t", "status": "PENDING", "method": "eth_call", "is_rpc": True, "url": "offline", "params": {"to": "0xabc", "data": "0x12345678", "block": "latest"}}
    post = {**pre, "status": "SUCCESS", "status_code": 429, "raw_path": str(body), "response_sha256": hashlib.sha256(body.read_bytes()).hexdigest()}
    (root / "ledger.jsonl").write_text(json.dumps(pre) + "\n" + json.dumps(post) + "\n")
    out = tmp_path / "out"; mod.run(root, out)
    record = json.loads((out / "rpc_word_index.json").read_text())["attempts"][0]
    assert record["pair_status"] == "EXCLUDED" and "http_status_code_not_success" in record["exclusions"]
