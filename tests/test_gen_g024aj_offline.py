import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from tools.onchain_research.gen_g024aj_offline import (
    analyze_receipt, index_sources, verify_body_against_ledger,
)


class OfflineEvidenceTests(unittest.TestCase):
    def test_log_order_and_transfer_actor_are_observations_only(self):
        topic = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
        a, b = "0x" + "11" * 20, "0x" + "22" * 20
        receipt = {"transactionHash": "0xabc", "logs": [
            {"logIndex": "0x2", "address": "0xpool", "topics": [topic, "0x" + "0" * 24 + "11" * 20, "0x" + "0" * 24 + "22" * 20]},
            {"logIndex": "0x0", "address": "0xpool", "topics": ["0xdead"]},
        ]}
        row = analyze_receipt("test", receipt, None, "r", None, "b", "rpath", None, "bpath")
        self.assertEqual(row["log_indices"], ["0x0", "0x2"])
        self.assertTrue(row["repeated_emitter"])
        self.assertEqual(row["transfer_actor_switch_count"], 1)
        self.assertEqual(row["economic_closure"], "UNKNOWN_NOT_INFERRED_FROM_EMITTER_OR_TRANSFER")
        self.assertEqual(row["token_metadata"], "UNKNOWN")

    def _fixture(self, root: Path):
        conflux = root / "g024aa/conflux"
        raw = conflux / "raw"
        raw.mkdir(parents=True)
        roster, ledger = [], []
        for i in range(39):
            txh = "0x" + f"{i + 1:064x}"
            receipt = {"transactionHash": txh, "from": "0xfrom", "to": "0xto", "logs": [{"logIndex": "0x0", "address": "0xpool", "data": "0x01"}]}
            tx = {"hash": txh, "from": "0xfrom", "to": "0xto", "value": hex(i)}
            (conflux / f"{i:02}.receipt.json").write_text(json.dumps(receipt))
            (conflux / f"{i:02}.tx.json").write_text(json.dumps(tx))
            for j, (method, result) in enumerate((("eth_getTransactionReceipt", receipt), ("eth_getTransactionByHash", tx))):
                body = raw / f"{i:02}-{j}.body"
                body.write_text(json.dumps({"jsonrpc": "2.0", "id": i * 2 + j, "result": result}))
                ledger.append({"method": method, "state": "complete", "raw_path": str(body), "raw_sha256": hashlib.sha256(body.read_bytes()).hexdigest()})
            roster.append({"txHash": txh})
        for rel, rows in (("g024ac/parent-review1/evidence.json", []), ("g024ad/parent-review1/evidence.json", [])):
            p = root / rel; p.parent.mkdir(parents=True, exist_ok=True)
            key = "parent_replay_raw_pairs" if "g024ac" in rel else "raw_replay_pairs"
            p.write_text(json.dumps({key: rows}))
        ev = root / "g024aa/parent-review1/evidence.json"; ev.parent.mkdir(parents=True, exist_ok=True)
        ev.write_text(json.dumps({"parent_replay_raw_pairs": roster}))
        lp = root / "g024aa/ledger/conflux.jsonl"; lp.parent.mkdir(parents=True, exist_ok=True)
        lp.write_text("\n".join(json.dumps(x) for x in ledger) + "\n")
        for rel in ("g024ac/ledger/immutable_zkevm.jsonl", "g024ad/ledger/morph.jsonl"):
            p = root / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_text("")
        return conflux, raw

    def test_conflux_copied_receipt_and_tx_must_equal_original_rpc_results(self):
        for kind, field in (("receipt", "data"), ("receipt", "from"), ("receipt", "to"), ("tx", "value")):
            with self.subTest(kind=kind, field=field), tempfile.TemporaryDirectory() as d:
                root = Path(d); conflux, _ = self._fixture(root)
                path = conflux / f"00.{kind}.json"
                obj = json.loads(path.read_text())
                if field == "data": obj["logs"][0][field] = "0x02"
                elif field == "value": obj[field] = "0xdead"
                else: obj[field] = "0xchanged"
                path.write_text(json.dumps(obj))
                with self.assertRaisesRegex(ValueError, "differs from RPC result"):
                    index_sources(root)

    def test_original_rpc_body_sha_change_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); conflux, raw = self._fixture(root)
            body = raw / "00-0.body"
            body.write_text(body.read_text().replace("0x01", "0x02"))
            with self.assertRaisesRegex(ValueError, "original body SHA mismatch"):
                index_sources(root)

    def test_missing_original_body_and_missing_hash_join_are_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); conflux, raw = self._fixture(root)
            ledger = root / "g024aa/ledger/conflux.jsonl"
            rows = [json.loads(x) for x in ledger.read_text().splitlines()]
            rows = [x for x in rows if x["raw_path"] != str(raw / "00-0.body")]
            ledger.write_text("\n".join(json.dumps(x) for x in rows) + "\n")
            with self.assertRaisesRegex(ValueError, "no original receipt RPC body join"):
                index_sources(root)

    def test_ledger_sha_mismatch_and_per_chain_roster_denominator(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); conflux, raw = self._fixture(root)
            ledger = root / "g024aa/ledger/conflux.jsonl"
            rows = [json.loads(x) for x in ledger.read_text().splitlines()]
            rows[0]["raw_sha256"] = "0" * 64
            ledger.write_text("\n".join(json.dumps(x) for x in rows) + "\n")
            with self.assertRaisesRegex(ValueError, "original body SHA mismatch"):
                index_sources(root)
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); self._fixture(root)
            path = root / "g024aa/parent-review1/evidence.json"
            obj = json.loads(path.read_text()); obj["parent_replay_raw_pairs"].pop(); path.write_text(json.dumps(obj))
            with self.assertRaisesRegex(ValueError, "roster denominator mismatch"):
                index_sources(root)

    def test_changed_original_body_against_ledger_helper_rejects(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); body = root / "raw/sample.body"; body.parent.mkdir()
            body.write_bytes(b'{"result":[]}'); digest = hashlib.sha256(body.read_bytes()).hexdigest()
            ledger = root / "ledger.jsonl"
            ledger.write_text(json.dumps({"raw_path": "raw/sample.body", "raw_sha256": digest}) + "\n")
            self.assertEqual(verify_body_against_ledger(body, ledger), digest)
            body.write_bytes(b'{"result":[1]}')
            with self.assertRaisesRegex(ValueError, "SHA mismatch"):
                verify_body_against_ledger(body, ledger)


if __name__ == "__main__":
    unittest.main()
