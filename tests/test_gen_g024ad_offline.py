"""Offline invariants for bounded G024AD collection; no economics are simulated."""
import hashlib
import json
import tempfile
import unittest
import urllib.error
import io
from pathlib import Path
from unittest.mock import patch

from tools.onchain_research import gen_g024ad_collector as g


class G024ADOfflineTests(unittest.TestCase):
    def test_runtime_topics_and_shape_gate(self):
        self.assertEqual(g.TOPICS[0], "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822")
        self.assertEqual(g.TOPICS[1], "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67")
        for topic, size in ((g.TOPICS[0], 258), (g.TOPICS[1], 322)):
            self.assertTrue(g.shape({"topics": [topic, "0x"+"0"*64, "0x"+"0"*64], "data": "0x"+"0"*(size-2)}))
            self.assertFalse(g.shape({"topics": [topic, "0x"+"0"*64], "data": "0x"+"0"*(size-2)}))
        self.assertTrue(g.v4_shape({"topics": [g.V4_TOPIC, "0x"+"0"*64, "0x"+"0"*64], "data": "0x"+"0"*384}))
        self.assertFalse(g.v4_shape({"topics": [g.V4_TOPIC, "0x"+"0"*64, "0x"+"0"*64, "0x"+"0"*64], "data": "0x"+"0"*384}))

    def test_boundary_uses_observed_timestamp_bracket_not_fixed_block_time(self):
        class FakeRPC:
            def __init__(self): self.seen = []
            def call(self, method, params, span=None):
                n = int(params[0], 16); self.seen.append(n)
                return {"timestamp": hex(n * 2)}
        rpc = FakeRPC()
        # Timestamp mapping is deliberately supplied by the fake chain response.
        self.assertEqual(g.boundary(rpc, 4096, 8192, 8092), 4046)
        self.assertTrue(rpc.seen)
        self.assertTrue(all(0 <= n <= 4096 for n in rpc.seen))

    def test_rpc_persists_unique_pre_post_and_raw_digest(self):
        with tempfile.TemporaryDirectory() as d:
            raw = b'{"jsonrpc":"2.0","result":"0x1"}'
            class Response:
                status = 200
                def __enter__(self): return self
                def __exit__(self, *a): pass
                def read(self): return raw
            g.GLOBAL_LAST[0] = 0.0; g.GLOBAL_HALT[0] = False
            with patch.object(g.urllib.request, "urlopen", return_value=Response()):
                rpc = g.RPC("morph", Path(d))
                self.assertEqual(rpc.call("eth_chainId", []), "0x1")
            rows = [json.loads(x) for x in (Path(d)/"ledger/morph.jsonl").read_text().splitlines()]
            self.assertEqual([x["state"] for x in rows], ["pre", "post"])
            self.assertEqual(rows[0]["request_id"], rows[1]["request_id"])
            self.assertEqual(rows[1]["method"], "eth_chainId")
            self.assertEqual(rows[1]["raw_sha256"], hashlib.sha256(raw).hexdigest())
            self.assertTrue((Path(d)/rows[1]["raw_path"]).exists())

    def test_ledger_recovery_counts_pre_dispatch_and_restores_global_last(self):
        with tempfile.TemporaryDirectory() as d:
            ledger = Path(d)/"ledger"/"morph.jsonl"; ledger.parent.mkdir()
            from datetime import datetime, timezone, timedelta
            stamp = (datetime.now(timezone.utc)-timedelta(seconds=3)).isoformat()
            ledger.write_text(json.dumps({"request_id":"morph-000007","state":"pre","request_utc":stamp})+"\n")
            g.GLOBAL_LAST[0] = 0.0
            rpc = g.RPC("morph", Path(d))
            self.assertEqual(rpc.count, 1)
            self.assertEqual(rpc.seq, 7)
            self.assertGreater(g.GLOBAL_LAST[0], 0.0)

    def test_429_persists_failure_body_and_stops_all_chains(self):
        with tempfile.TemporaryDirectory() as d:
            body = b"rate limited"
            g.GLOBAL_LAST[0] = 0.0; g.GLOBAL_HALT[0] = False
            err = urllib.error.HTTPError("https://example.invalid", 429, "Too Many Requests", {}, io.BytesIO(body))
            with patch.object(g.urllib.request, "urlopen", side_effect=err):
                rpc = g.RPC("morph", Path(d))
                with self.assertRaisesRegex(RuntimeError, "HTTP 429"):
                    rpc.call("eth_chainId", [])
            rows = [json.loads(x) for x in (Path(d)/"ledger/morph.jsonl").read_text().splitlines()]
            self.assertTrue(g.GLOBAL_HALT[0])
            self.assertEqual(rows[-1]["status_code"], 429)
            self.assertEqual(rows[-1]["raw_sha256"], hashlib.sha256(body).hexdigest())


if __name__ == "__main__":
    unittest.main()
