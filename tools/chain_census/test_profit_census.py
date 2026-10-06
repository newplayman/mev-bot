import gzip
import json
from pathlib import Path

import pytest

from tools.chain_census.collect import build_txmeta_record
from tools.chain_census.topic_census import ReadOnlyRpc, census, sampled_blocks
from tools.chain_census.profit_census import trace_sample
from tools.chain_census.profit_census import classify


def test_txmeta_keeps_value_receipt_logs_and_l1_fields():
    tx={"from":"0xabc","to":"0xdef","value":"0x10"}
    rc={"gasUsed":"0x2","effectiveGasPrice":"0x3","l1Fee":"0x4","logs":[{"topics":[]}]}
    row=build_txmeta_record("0xhash",tx,rc)
    assert (row["value"],row["l1Fee"],row["gasUsed"]) == (16,4,2)
    assert row["logs"] == rc["logs"]


def test_sampling_is_deterministic_and_bounded():
    assert sampled_blocks(1,100,.1)==sampled_blocks(1,100,.1)
    assert len(sampled_blocks(1,100,.1))==10


def test_rpc_write_method_is_denied_before_transport():
    rpc=ReadOnlyRpc.__new__(ReadOnlyRpc)
    with pytest.raises(PermissionError): rpc.call("eth_sendRawTransaction",["0x"])


def test_topic_census_counts_known_and_unknown_unfiltered_logs():
    class Rpc:
        def call(self,method,params):
            assert method=="eth_getLogs"
            assert "address" not in params[0] and "topics" not in params[0]
            return {"result":[{"address":"0xbeef","topics":["0xunknown"],"blockNumber":"0x2","transactionHash":"0xtx"}]}
    out=census(Rpc(),1,3,1.0,50)
    assert out["unknown"][0]["count"]==1
    assert out["unknown"][0]["examples"]==["0xtx"]


def test_trace_unavailable_degrades_without_retry():
    class Rpc:
        calls=0
        def call(self,*args):
            self.calls+=1
            raise RuntimeError("method not found: debug_traceTransaction")
    rpc=Rpc(); out=trace_sample(rpc,["0xone","0xtwo"],10)
    assert out["status"]=="DEBUG_UNAVAILABLE" and rpc.calls==1


def test_trace_respects_limit():
    class Rpc:
        calls=0
        def call(self,*args): self.calls+=1; return {"result":{}}
    rpc=Rpc(); out=trace_sample(rpc,[str(x) for x in range(20)],3)
    assert out["status"]=="OK" and rpc.calls==3


def _transfer(token, receiver, amount, log_index):
    return {"address":token,"topics":["0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef",
            "0x"+"0"*24+"00000000000000000000000000000000000001",
            "0x"+"0"*24+receiver.removeprefix("0x")],"data":hex(amount),"blockNumber":"0x64","logIndex":hex(log_index)}


def test_classifier_reports_priced_unknown_and_drop_top5_clusters(tmp_path):
    shards=tmp_path/"shards"; shards.mkdir()
    token="0x"+"2"*40; wallet="0x"+"1"*40
    metas=[]
    for i,block in enumerate((100,101,102,103,104,110)):
        h=f"0x{i+1:064x}"
        metas.append({"hash":h,"from":wallet,"to":None,"blockNumber":block,"transactionIndex":i,
                      "gasUsed":1,"effectiveGasPrice":0,"logs":[_transfer(token,wallet,1_000_000,i)]})
    txmeta=tmp_path/"txmeta.jsonl"
    txmeta.write_text("".join(json.dumps(x)+"\n" for x in metas))
    decimals=tmp_path/"decimals.json"; decimals.write_text(json.dumps({token:6}))
    prices=tmp_path/"prices.json"; prices.write_text(json.dumps({token:1}))
    out=classify(shards,txmeta,decimals,prices)
    assert out["summary"]["UNKNOWN"]["count"]==6
    assert out["summary"]["UNKNOWN"]["realized_net_usd"]==6
    assert out["summary"]["UNKNOWN"]["drop_top5_clusters_usd"]==0
    assert out["summary"]["UNKNOWN"]["cluster_count"]==2


def test_classifier_preserves_unpriced_positive_receipt(tmp_path):
    shards=tmp_path/"shards"; shards.mkdir(); token="0x"+"2"*40; wallet="0x"+"1"*40
    h="0x"+"a"*64; txmeta=tmp_path/"txmeta.jsonl"
    txmeta.write_text(json.dumps({"hash":h,"from":wallet,"blockNumber":5,"logs":[_transfer(token,wallet,100,1)]})+"\n")
    out=classify(shards,txmeta)
    assert out["unpriced"]["count"]==1
    assert out["unpriced"]["rows"][0]["tx_hash"]==h
