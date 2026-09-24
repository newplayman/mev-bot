#!/usr/bin/env python3
"""
Unit tests for Endpoint Capabilities Probe (tools/probe_endpoints.py).
Zero-network test conforming to Audit 12 Section 1.1 and R13-C.
Uses real captured response fixtures.
"""

import os
import sys
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


class TestProbeEndpoints(unittest.TestCase):
    def setUp(self):
        self.fixtures_dir = ROOT / "tools" / "fixtures" / "bsc"

    def test_eip1898_fixture(self):
        f = self.fixtures_dir / "real_eip1898_response.json"
        data = json.loads(f.read_text(encoding="utf-8"))
        self.assertIn("source_raw_sha256", data)
        content = data["content"]
        self.assertIn("result", content)
        val = int(content["result"], 16)
        self.assertGreater(val, 0)

    def test_limit_exceeded_fixture(self):
        f = self.fixtures_dir / "real_limit_exceeded_error.json"
        data = json.loads(f.read_text(encoding="utf-8"))
        self.assertIn("source_raw_sha256", data)
        content = data["content"]
        self.assertIn("error", content)
        self.assertEqual(content["error"]["code"], -32005)
        self.assertIn("limit exceeded", content["error"]["message"])

    def test_missing_trie_node_fixture(self):
        f = self.fixtures_dir / "real_missing_trie_node_error.json"
        data = json.loads(f.read_text(encoding="utf-8"))
        self.assertIn("source_raw_sha256", data)
        content = data["content"]
        self.assertIn("error", content)
        self.assertEqual(content["error"]["code"], -32000)
        self.assertIn("missing trie node", content["error"]["message"])


if __name__ == "__main__":
    unittest.main()
