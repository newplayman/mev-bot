import gzip
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1] / "tools/r044f_offline_prepare.py"


class OfflinePrepareTests(unittest.TestCase):
    def make_frozen(self, root):
        (root / "formal").mkdir(); (root / "pack/inputs").mkdir(parents=True)
        files = {
            "formal/decisions.jsonl": b"{}\n", "formal/tri_decisions.jsonl": b"{}\n",
            "formal/bridge.range_ledger.jsonl": b"{}\n", "formal/rpc.responses.jsonl.gz": None,
            "pack/inputs/watchlist.json": b"[]", "pack/inputs/tax_cache.json": b"{}",
            "pack/inputs/INPUTS_MANIFEST.json": b"{}",
        }
        with gzip.open(root / "formal/rpc.responses.jsonl.gz", "wt") as f:
            f.write(json.dumps({"ts": 1, "methods": "eth_call", "response_raw": "0x"}) + "\n")
        files["formal/rpc.responses.jsonl.gz"] = (root / "formal/rpc.responses.jsonl.gz").read_bytes()
        for name, value in files.items():
            if value is not None: (root / name).write_bytes(value)
        pins = {n: hashlib.sha256((root / n).read_bytes()).hexdigest() for n in files}
        (root / "FROZEN_SHA256.json").write_text(json.dumps(pins))

    def run_tool(self, *args):
        return subprocess.run([sys.executable, str(TOOL), *map(str, args)], text=True, capture_output=True)

    def test_missing_input_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); self.make_frozen(root); (root / "formal/decisions.jsonl").unlink()
            p = self.run_tool("audit", root)
            self.assertEqual(p.returncode, 2)
            self.assertIn('"status": "MISSING"', p.stdout)

    def test_hash_mismatch_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); self.make_frozen(root); (root / "pack/inputs/tax_cache.json").write_text("changed")
            p = self.run_tool("audit", root)
            self.assertEqual(p.returncode, 2)
            self.assertIn('"status": "HASH_MISMATCH"', p.stdout)

    def test_different_semantic_order_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); left = root / "left.jsonl"; right = root / "right.jsonl"
            left.write_text('{"block":10,"order":"buy","amount":4}\n')
            right.write_text('{"block":10,"order":"sell","amount":4}\n')
            p = self.run_tool("compare", left, right, root / "diff.csv")
            self.assertEqual(p.returncode, 3)
            self.assertIn('"semantic_diff_records": 1', p.stdout)
            self.assertIn("order", (root / "diff.csv").read_text())


if __name__ == "__main__": unittest.main()


def test_empty_and_nested_comparison_cannot_fake_agreement(tmp_path):
    import importlib.util
    s = importlib.util.spec_from_file_location('r044f_root_check', TOOL)
    m = importlib.util.module_from_spec(s); s.loader.exec_module(m)
    a, b, c = tmp_path/'a.jsonl', tmp_path/'b.jsonl', tmp_path/'diff.csv'
    a.write_text(''); b.write_text('')
    assert m.compare(a,b,c)['comparison_verdict']=='DEGENERATE'
    a.write_text(json.dumps({'cycle':{'pools':['p1']},'signals':[{'amount':1}]})+'\n')
    b.write_text(json.dumps({'cycle':{'pools':['p2']},'signals':[{'amount':2}]})+'\n')
    assert m.compare(a,b,c)['comparison_verdict']=='DIFFERENT'
