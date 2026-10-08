import base64
import hashlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1] / "tools" / "feed_round2_snapshot"
spec = importlib.util.spec_from_file_location("snapshot_once", TOOL / "snapshot_once.py")
snapshot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(snapshot)
remote_spec = importlib.util.spec_from_file_location("remote_reader", TOOL / "remote_reader.py")
remote_reader = importlib.util.module_from_spec(remote_spec)
remote_spec.loader.exec_module(remote_reader)


class SnapshotTests(unittest.TestCase):
    def test_path_allowlist_is_narrow(self):
        self.assertTrue(snapshot.allowed_rel("run/canary/state/events.jsonl"))
        self.assertTrue(snapshot.allowed_rel("run/window/diag/engine_diag.1.jsonl"))
        self.assertTrue(snapshot.allowed_rel("bridge-state/ledger/receipt_ledger.jsonl"))
        for bad in ("../../etc/passwd", "/home/ubuntu/.ssh/id_rsa", "run/window/state/other.jsonl", "inputs/secrets.json"):
            self.assertFalse(snapshot.allowed_rel(bad), bad)

    def test_v2_v3_and_v4_log_filters_are_separate(self):
        v2_pool = "0x" + "11" * 20
        v4_id = "0x" + "22" * 32
        filters = snapshot.build_log_filters(123, [v2_pool, v4_id])
        self.assertEqual([kind for kind, _ in filters], ["v2v3", "v4"])
        v2 = filters[0][1]
        self.assertEqual(v2["address"], [v2_pool])
        self.assertEqual(len(v2["topics"]), 1)
        self.assertIn(snapshot.V2V3_SWAP_TOPICS[0], v2["topics"][0])
        self.assertNotIn(snapshot.V4_SWAP_TOPIC, v2["topics"][0])
        v4 = filters[1][1]
        self.assertEqual(v4["address"], snapshot.V4_POOL_MANAGER)
        self.assertEqual(v4["topics"], [snapshot.V4_SWAP_TOPIC, [v4_id]])

    def test_landing_block_is_included_outside_four_block_window(self):
        blocks, clipped = snapshot.competition_block_numbers(100, 104)
        self.assertEqual(blocks, [100, 101, 102, 103, 104])
        self.assertTrue(clipped)
        blocks, clipped = snapshot.competition_block_numbers(100, 102)
        self.assertEqual(blocks, [100, 101, 102])
        self.assertFalse(clipped)

    def test_rpc_endpoint_is_loopback_8547_only(self):
        self.assertEqual(snapshot.validate_rpc_endpoint("http://127.0.0.1:8547"), "http://127.0.0.1:8547")
        for endpoint in ("https://example.com:8547", "http://127.0.0.1:8548", "http://user:pass@127.0.0.1:8547"):
            with self.assertRaises(ValueError):
                snapshot.validate_rpc_endpoint(endpoint)

    def test_block_projection_keeps_calldata_but_not_nonce(self):
        tx = {"hash":"0xabc","transactionIndex":"0x2","from":"0xfrom","to":"0xto","input":"0xcalldata","nonce":"0x19","value":"0x1"}
        row = snapshot.compact_block_transactions([tx])[0]
        self.assertEqual(row["input"], "0xcalldata")
        self.assertEqual(row["transactionIndex"], "0x2")
        self.assertNotIn("nonce", row)
        self.assertNotIn("value", row)

    def test_ingest_verifies_hash_and_writes_manifest(self):
        rel = "run/canary/state/events.jsonl"
        content = b'{"event_type":"order_sent"}\n'
        meta = {"path":rel,"source_bytes":len(content),"stored_bytes":len(content),"truncated":False,"selection":"full","sha256":hashlib.sha256(content).hexdigest(),"missing":False}
        stream = "\n".join(json.dumps(x) for x in [
            {"type":"snapshot_start","schema":"t006.snapshot.v1"},
            {"type":"file_start",**meta},
            {"type":"file_chunk","path":rel,"offset":0,"data_b64":base64.b64encode(content).decode()},
            {"type":"file_end","path":rel},
            {"type":"manifest","schema":"t006.snapshot.v1","files":[meta],"missing_paths":[],"snapshot_truncated":False,"total_stored_bytes":len(content)},
        ]) + "\n"
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "snapshot"
            result = snapshot.ingest(io.StringIO(stream), out)
            self.assertEqual((out / "files" / rel).read_bytes(), content)
            self.assertEqual(result["materialized_total_bytes"], len(content))
            self.assertTrue((out / "manifest.json").is_file())

    def test_ingest_rejects_unlisted_path(self):
        stream = json.dumps({"type":"file_start","path":"../../tmp/x"}) + "\n"
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                snapshot.ingest(io.StringIO(stream), Path(tmp) / "snapshot")

    def test_remote_body_is_read_only_and_caps_are_declared(self):
        source = (TOOL / "remote_reader.py").read_text()
        self.assertIn("EVENT_LIMIT = 8 * 1024 * 1024", source)
        self.assertIn("FILE_LIMIT = 32 * 1024 * 1024", source)
        self.assertIn("TOTAL_LIMIT = 256 * 1024 * 1024", source)
        for forbidden in ("subprocess.", "urllib.", "socket.", "open(\"/tmp"):
            self.assertNotIn(forbidden, source)
        redacted = json.loads(remote_reader.redact('{"message":"{\\"api_key\\":\\"abc\\",\\"event_type\\":\\"order_sent\\"}"}\n'))
        nested = json.loads(redacted["message"])
        self.assertEqual(nested["api_key"], "[REDACTED]")
        self.assertEqual(nested["event_type"], "order_sent")


if __name__ == "__main__":
    unittest.main()
