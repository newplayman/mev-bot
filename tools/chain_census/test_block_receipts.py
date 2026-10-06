import gzip
import json

import pytest

from tools.chain_census import collect as C


class StrictRpc:
    def __init__(self, unsupported=False):
        self.calls = []
        self.unsupported = unsupported
    def call(self, method, params):
        self.calls.append((method, params))
        assert method in C.BlockReceiptRpc.ALLOWED
        if method == "eth_getBlockReceipts":
            if self.unsupported: raise RuntimeError("method not found")
            return {"result": [{"transactionHash":"0xabc", "blockNumber":"0x1", "transactionIndex":"0x0", "gasUsed":"0x10", "status":"0x1", "logs":[]}]}
        if method == "eth_getBlockByNumber":
            full = params[1]
            return {"result":{"transactions":[{"hash":"0xabc", "from":"0x1", "to":"0x2", "value":"0x5"}] if full else [{"hash":"0xabc"}], "timestamp":"0x0"}}
        if method == "eth_getTransactionReceipt":
            return {"result":{"transactionHash":params[0], "blockNumber":"0x1", "transactionIndex":"0x0", "gasUsed":"0x10", "status":"0x1", "logs":[]}}
        raise AssertionError(method)


def test_stratified_sampling_reproducible_and_spans_strata():
    a=C.stratified_sample_blocks(0,999,0.1,10,7)
    assert a==C.stratified_sample_blocks(0,999,0.1,10,7)
    assert a[:10]==[6, 9, 12, 19, 41, 46, 50, 68, 74, 83]
    assert len(a)==100 and len({x//100 for x in a})==10


def test_block_receipts_resume_without_duplicate_block(tmp_path):
    rpc=StrictRpc(); out=tmp_path/"r.jsonl.gz"; man=tmp_path/"manifest.json"
    C.collect_block_receipts(rpc,1,1,out,man,1,1,with_tx=True)
    calls=len(rpc.calls)
    result=C.collect_block_receipts(rpc,1,1,out,man,1,1,with_tx=True)
    assert len(rpc.calls)==calls and result["actual_calls"]==0
    with gzip.open(out,"rt") as f: assert len(f.readlines())==1


def test_fallback_to_per_transaction_receipts(tmp_path):
    rpc=StrictRpc(unsupported=True)
    C.collect_block_receipts(rpc,1,1,tmp_path/"r.gz",tmp_path/"m.json",1,1,with_tx=True)
    assert [x[0] for x in rpc.calls]==["eth_getBlockReceipts","eth_getBlockByNumber","eth_getTransactionReceipt","eth_getBlockByNumber"]


def test_max_calls_refuses_and_writes_incrementally(tmp_path):
    rpc=StrictRpc(); out=tmp_path/"r.gz"; man=tmp_path/"m.json"
    with pytest.raises(ValueError,match="exceed"):
        C.collect_block_receipts(rpc,1,3,out,man,1,1,max_calls=1)
    assert not rpc.calls
    C.collect_block_receipts(rpc,1,1,out,man,1,1)
    assert out.exists() and json.loads(man.read_text())["completed_blocks"]==[1]


def test_rpc_write_method_is_denied():
    with pytest.raises(PermissionError): C.BlockReceiptRpc(StrictRpc()).call("eth_sendRawTransaction", ["0x"])
