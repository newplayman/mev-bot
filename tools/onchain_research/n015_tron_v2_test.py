#!/usr/bin/env python3
"""Offline checks for N015 Tron gross-flow loop predicate; fixtures are explicitly synthetic."""
import importlib.util
import os
import subprocess
import sys

PATH = os.path.join(os.path.dirname(__file__), "n015_tron_v2.py")
spec = importlib.util.spec_from_file_location("n015_tron_v2", PATH)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

OWNER = "41" + "11" * 20
OTHER = "22" * 20
A = "41" + "aa" * 20
B = "41" + "bb" * 20
def topic(address): return "0x" + address[-40:].lower().rjust(64, "0")
def transfer(token, source, target, amount):
    return {"address":token,"topics":[m.TRANSFER,topic(source),topic(target)],"data":hex(amount)}
def swap(): return {"address":A,"topics":[next(iter(m.SWAPS))]}
def fixture(a_out=100,a_in=110,b_delta=0,owner=OWNER):
    logs=[transfer(A,OWNER,OTHER,a_out),transfer(A,OTHER,OWNER,a_in),swap(),swap()]
    if b_delta>0: logs.append(transfer(B,OTHER,OWNER,b_delta))
    if b_delta<0: logs.append(transfer(B,OWNER,OTHER,-b_delta))
    return m.classify(owner,logs,True)

def main():
    positive=fixture()
    assert positive["strict"] and positive["asset_gross_out"]==100 and positive["asset_gross_in"]==110 and positive["asset_net"]==10
    assert not fixture(owner="33"*20)["strict"], "wrong owner must fail"
    assert not fixture(b_delta=1001)["strict"], "above dust must fail"
    assert not fixture(b_delta=-1)["strict"], "negative intermediate inventory must fail"
    assert not m.classify(OWNER,[transfer(A,OWNER,OTHER,10),transfer(A,OTHER,OWNER,11)],True)["strict"], "single swap evidence must fail"
    print("synthetic_positive=PASS gross_out=100 gross_in=110 net=10")
    print("synthetic_wrong_owner=REJECT synthetic_dust_1001=REJECT synthetic_negative_intermediate=REJECT synthetic_single_swap=REJECT")
    print("note=all synthetic cases are fixtures, not observed chain transactions")
    p=subprocess.run([sys.executable,PATH],check=True,text=True,capture_output=True)
    print("frozen_cache_recompute=PASS")
    print(p.stdout,end="")
    result=m.json.load(open(os.path.join(os.path.dirname(PATH),"../../ops/t2/nevm/N015/TRON/RESULT.json")))
    assert len(result["exclusion_samples"])>=3, f"real sample assertions only {len(result['exclusion_samples'])}"
    for x in result["exclusion_samples"]:
        for key in ("raw_block_sha256","raw_receipt_sha256","owner_token_flows","criterion_result"):
            assert key in x and x[key] not in (None,""), f"missing {key} in {x.get('txid')}"
        assert os.path.isfile(os.path.join(m.DATA,x["raw_block_file"]))
        assert os.path.isfile(os.path.join(m.DATA,x["raw_receipt_file"]))
    print(f"real_cached_exclusions=PASS count={len(result['exclusion_samples'])} raw_sha_and_owner_flow_assertions=PASS")

if __name__=="__main__": main()
