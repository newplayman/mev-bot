#!/usr/bin/env python3
"""
Unit tests for BscRpcClient (tools/bsc_rpc_client.py).
Zero-network test conforming to Audit 12 Section 1.1 and R13-C.
Uses real captured response fixtures.
"""

import os
import sys
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.bsc_rpc_client import BscRpcClient


class TestBscRpcClient(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)
        self.audit_file = self.temp_path / "test_audit.jsonl"
        self.raw_dir = self.temp_path / "raw"
        self.client = BscRpcClient(audit_file=self.audit_file, raw_dir=self.raw_dir)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_record_audit_with_real_fixture(self):
        fixture_file = ROOT / "tools" / "fixtures" / "bsc" / "real_eip1898_response.json"
        fixture_data = json.loads(fixture_file.read_text(encoding="utf-8"))
        raw_sha256 = fixture_data["source_raw_sha256"]
        content_bytes = json.dumps(fixture_data["content"]).encode("utf-8")

        sha256, line_no = self.client._record_audit(
            endpoint_alias="bsc-dataseed1.bnbchain.org",
            method="eth_call",
            params_summary=[{"to": "0xbb4CdB9CBd36B01bD1cBaEBF2De08d9173bc095c"}],
            http_status=200,
            duration_ms=680.5,
            response_bytes=content_bytes,
        )

        self.assertEqual(line_no, 1)
        self.assertTrue(self.audit_file.exists())
        self.assertTrue((self.raw_dir / f"{sha256}.json").exists())

        # Verify audit record content
        record = json.loads(self.audit_file.read_text(encoding="utf-8").strip())
        self.assertEqual(record["endpoint_alias"], "bsc-dataseed1.bnbchain.org")
        self.assertEqual(record["http_status"], 200)
        self.assertEqual(record["duration_ms"], 680.5)

    def test_consecutive_429_cooldown(self):
        alias = "test-node"
        self.client.consecutive_429s[alias] = 2
        # Trigger 3rd 429
        self.client.consecutive_429s[alias] += 1
        if self.client.consecutive_429s[alias] >= 3:
            self.client.cooldown_until[alias] = 9999999999.0

        with self.assertRaises(RuntimeError) as ctx:
            self.client._wait_for_rate_limit(alias)
        self.assertIn("in 429 cooldown", str(ctx.exception))

    def test_global_request_limit(self):
        self.client.total_requests = 20000
        with self.assertRaises(RuntimeError) as ctx:
            self.client.call("alias", "http://dummy", "eth_blockNumber", [])
        self.assertIn("Global RPC request limit reached", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
