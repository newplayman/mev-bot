import gzip
import hashlib
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("g018", ROOT / "tools/gen_g018_swap_logs.py")
g018 = importlib.util.module_from_spec(SPEC); sys.modules["g018"] = g018; SPEC.loader.exec_module(g018)


class G018Tests(unittest.TestCase):
    def test_v4_pool_identity_includes_poolid(self):
        a = {"kind":"V4","address":g018.V4_MANAGER,"topics":[g018.TOPICS["V4"],"0x"+"01"*32]}
        b = {"kind":"V4","address":g018.V4_MANAGER,"topics":[g018.TOPICS["V4"],"0x"+"02"*32]}
        self.assertNotEqual(g018.pool_key(a),g018.pool_key(b))
        v2={"kind":"V2","address":"0x"+"aa"*20,"topics":[g018.TOPICS["V2"]]}
        v3={"kind":"V3","address":"0x"+"aa"*20,"topics":[g018.TOPICS["V3"]]}
        self.assertNotEqual(g018.pool_key(v2),g018.pool_key(v3))

    def test_log_validator_requires_removed_false_and_event_abi_shape(self):
        x={"removed":False,"address":"0x"+"aa"*20,"transactionHash":"0x"+"bb"*32,
           "blockHash":"0x"+"cc"*32,"blockNumber":"0xa","transactionIndex":"0x0","logIndex":"0x1",
           "topics":[g018.TOPICS["V2"],"0x"+"00"*32,"0x"+"00"*32],"data":"0x"+"00"*128}
        self.assertEqual(g018.validate_swap_log(x,10,10)["kind"],"V2")
        self.assertIsNone(g018.validate_swap_log({**x,"removed":True},10,10))
        self.assertIsNone(g018.validate_swap_log({k:v for k,v in x.items() if k!="removed"},10,10))
        self.assertIsNone(g018.validate_swap_log({**x,"data":"0x00"},10,10))

    def test_logs_join_only_by_txhash_and_require_valid_status(self):
        with tempfile.TemporaryDirectory() as td:
            txs=[{"tx_hash":"0xaaa","sender":"0x01","seq":10,"frame_sha256":"f1","arrival_monotonic_ns":100},
                 {"tx_hash":"0xbbb","sender":"0x02","seq":11,"frame_sha256":"f2","arrival_monotonic_ns":200}]
            base={"kind":"V2","address":"0xpool","topics":[g018.TOPICS["V2"]],"blockNumber":"0x1","transactionIndex":"0x0","logIndex":"0x0","blockHash":"0xb","removed":False}
            logs=[dict(base,transactionHash="0xbbb",transactionIndex="0x1"),dict(base,transactionHash="0xnotindexed"),dict(base,transactionHash="0xaaa")]
            result=g018.analyze(txs,logs,Path(td))
            self.assertEqual(result["unique_txhash_joined"],2)
            # Sequence values do not provide a block-number join.
            rows=[json.loads(x) for x in (Path(td)/"candidate_pairs.jsonl").read_text().splitlines()]
            self.assertEqual(rows[0]["bot_block"],1)
            self.assertNotEqual(rows[0]["bot_block"],txs[1]["seq"])

    def test_same_frame_censor_and_log_dedup_and_self_exclusion(self):
        with tempfile.TemporaryDirectory() as td:
            pool="0xpool"; txs=[]; logs=[]
            for i,(sender,frame,ns) in enumerate([("0xa","f1",1), ("0xb","f1",2), ("0xb","f2",3), ("0xb","f3",4)]):
                h=f"0x{i+1:064x}"; txs.append({"tx_hash":h,"sender":sender,"seq":100+i,"frame_sha256":frame,"arrival_monotonic_ns":ns})
                lg={"kind":"V2","address":pool,"topics":[g018.TOPICS["V2"]],"blockNumber":"0x5","transactionIndex":hex(i),"logIndex":"0x0","blockHash":"0xb","transactionHash":h,"removed":False}
                logs.append(lg)
                if i==0: logs.append(dict(lg,logIndex="0x1"))
            r=g018.analyze(txs,logs,Path(td))
            self.assertEqual(r["dedup_pool_tx_events"],4)
            self.assertGreaterEqual(r["counts"]["same_frame_censored_pairs"],1)
            self.assertGreaterEqual(r["counts"]["self_or_same_sender"],1)
            self.assertEqual(r["bot_candidate_count"],1)
            self.assertGreaterEqual(r["recurring_bot_candidates"][0]["same_frame_censored_pairs"],1)

    def test_raw_feed_hash_sender_are_recomputed(self):
        decoder_path=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-g017-reaction/tools/gen_g017_decoder.py")
        sys.path.insert(0,str(decoder_path.parent)); import gen_g017_decoder as decoder
        raw=Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/R029-phase2/feed_raw/feed_20261009_21.raw.gz")
        with gzip.open(raw,"rb") as f:
            for _,frame in decoder.stream_length_prefixed_frames(f):
                txs=g018.extract_raw_transactions(frame,decoder)
                if txs:
                    tx=txs[0]
                    self.assertEqual(tx["tx_hash"],"0xc0993e0d07df36874d1e75a1b4682078208bbbd4fbf592b20e6b03f2126a98aa")
                    self.assertEqual(tx["sender"],"0xffee2a44da5e2acae52db34637df968e08fd34b4")
                    self.assertEqual(tx["seq"],84461901)
                    return
        self.fail("no signed raw tx found in captured feed")

    def test_provider_error_is_not_successful_empty_range(self):
        with tempfile.TemporaryDirectory() as td:
            out=Path(td); n=0
            def fake(payload, attempt):
                nonlocal n; n+=1
                return 503,b"unavailable","http_error"
            with patch.object(g018,"START",10),patch.object(g018,"END",10),patch.object(g018,"rpc_call",fake):
                logs,counts=g018.collect_logs(out,max_attempts=4)
            ledger=json.loads((out/"coverage_ledger.jsonl").read_text().splitlines()[0])
            self.assertEqual(logs,[])
            self.assertEqual(ledger["status"],"error_or_partial")
            self.assertEqual(counts["ranges_completed"],0)

    def test_successful_empty_response_preserves_exact_body_and_digest(self):
        body=b'{"jsonrpc": "2.0", "id":1,"result":[]}'
        with tempfile.TemporaryDirectory() as td:
            with patch.object(g018,"START",10),patch.object(g018,"END",10),patch.object(g018,"rpc_call",lambda payload,attempt:(200,body,None)):
                logs,counts=g018.collect_logs(Path(td),max_attempts=1)
            row=json.loads((Path(td)/"rpc_raw/getlogs_responses.jsonl").read_text())
            self.assertEqual(logs,[])
            self.assertEqual(row["response_body"],body.decode())
            self.assertEqual(hashlib.sha256(row["response_body"].encode()).hexdigest(),row["response_body_sha256"])
            self.assertEqual(counts["ranges_completed"],1)


if __name__ == "__main__": unittest.main()
