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


@pytest.mark.parametrize("message", [
    "the method eth_getBlockReceipts does not exist (code -32601)",
    "the method eth_getBlockReceipts is not available (code -32601)",
    "JSON-RPC error -32601: method not found",
])
def test_get_block_receipts_geth_nitro_unsupported_errors_fallback(tmp_path, message):
    class Unsupported(StrictRpc):
        def call(self, method, params):
            self.calls.append((method, params))
            if method == "eth_getBlockReceipts": raise RuntimeError(message)
            if method == "eth_getBlockByNumber":
                return {"result":{"transactions":[{"hash":"0xabc","from":"0x1","to":"0x2","value":"0x5"}]}}
            if method == "eth_getTransactionReceipt":
                return {"result":{"transactionHash":"0xabc","blockNumber":"0x1","transactionIndex":"0x0","gasUsed":"0x10","status":"0x1","logs":[]}}
            raise AssertionError(method)
    rpc=Unsupported()
    C.collect_block_receipts(rpc,1,1,tmp_path/"r.gz",tmp_path/"m.json",1,1,with_tx=True)
    assert rpc.calls[0][0]=="eth_getBlockReceipts"
    assert any(call[0]=="eth_getTransactionReceipt" for call in rpc.calls)


def test_max_calls_refuses_and_writes_incrementally(tmp_path):
    rpc=StrictRpc(); out=tmp_path/"r.gz"; man=tmp_path/"m.json"
    with pytest.raises(ValueError,match="exceed"):
        C.collect_block_receipts(rpc,1,3,out,man,1,1,max_calls=1)
    assert not rpc.calls
    C.collect_block_receipts(rpc,1,1,out,man,1,1)
    assert out.exists() and json.loads(man.read_text())["completed_blocks"]==[1]


def test_rpc_write_method_is_denied():
    with pytest.raises(PermissionError): C.BlockReceiptRpc(StrictRpc()).call("eth_sendRawTransaction", ["0x"])


def test_block_receipts_has_its_own_readonly_rpc_allowlist():
    assert C.BlockReceiptRpc.ALLOWED == frozenset({
        "eth_blockNumber", "eth_getBlockByNumber", "eth_getBlockReceipts", "eth_getTransactionReceipt"
    })


def test_block_receipts_max_rps_is_capped_at_twenty(tmp_path):
    with pytest.raises(ValueError,match="20"):
        C.main(["block-receipts","--rpc","http://offline","--from-block","1","--to-block","1",
                "--out",str(tmp_path/"r.gz"),"--manifest",str(tmp_path/"m.json"),"--max-rps","21","--dry-run"])


def test_block_receipts_pacer_blocks_receipt_rpc_until_run(monkeypatch):
    class Pacer:
        def __init__(self): self.states=iter(("PAUSED_LAG","RUN")); self.calls=0
        def tick(self): self.calls+=1; return next(self.states)
    rpc=StrictRpc(); pacer=Pacer()
    monkeypatch.setattr(C.time,"sleep",lambda _:None)
    wrapped=C.BlockReceiptRpc(rpc,pacer=pacer)
    wrapped.call("eth_getBlockReceipts",["0x1"])
    assert pacer.calls==2 and rpc.calls==[("eth_getBlockReceipts",["0x1"])]


def test_block_receipts_main_wires_shared_limiter_and_health_pacer(monkeypatch,tmp_path):
    from tools.chain_census import onchain_quoter
    class TokenBucket:
        def __init__(self,*args): pass
    class BucketLimiter:
        def __init__(self,bucket): self.bucket=bucket
        def wait(self): pass
    class MeteredClient:
        def __init__(self,*args,**kwargs): pass
    class Pacer:
        def __init__(self,*args): self.args=args
    class Shared:
        def __init__(self,rps): self.rps=rps
    class Client:
        def __init__(self,*args,**kwargs): self.rate_limiter=kwargs.get("rate_limiter",args[1] if len(args)>1 else None)
    observed={}
    monkeypatch.setattr(C,"set_low_process_priority",lambda *_:False)
    monkeypatch.setattr(C,"HttpRpcClient",Client)
    monkeypatch.setattr(C,"SharedP5RateLimiter",Shared)
    monkeypatch.setattr(C,"collect_block_receipts",lambda rpc,*args: observed.update(rpc=rpc) or {})
    monkeypatch.setattr(onchain_quoter,"TokenBucket",TokenBucket)
    monkeypatch.setattr(onchain_quoter,"BucketLimiter",BucketLimiter)
    monkeypatch.setattr(onchain_quoter,"MeteredClient",MeteredClient)
    monkeypatch.setattr(onchain_quoter,"Pacer",Pacer)
    C.main(["block-receipts","--from-block","1","--to-block","1","--sample-frac","1","--strata","1",
            "--out",str(tmp_path/"r.gz"),"--manifest",str(tmp_path/"m.json")])
    rpc=observed["rpc"]
    assert isinstance(rpc.client.rate_limiter.shared,Shared)
    assert isinstance(rpc.pacer,Pacer)
