#!/usr/bin/env python3
"""Rebuild three fixed RH candidate ledgers from immutable repair-out8 RPC bodies."""
from __future__ import annotations
import argparse, hashlib, json
from pathlib import Path
from tools.onchain_research.gen_gh_rh_incumbent import signed_asset_flows, hexint

CASES = {
 "0x42eb9c0b9af38c7e14f30e794cf97f70e40978acd0f1d553f8abce1ff24e047c": 82204615,
 "0x7f68dda715325d0595caba56a0f85580edc1a5c8e0cb8ba139a0e81d9505ae60": 82460259,
 "0xba2a6b49283bf6ea4f3f2a38d3e71db179db2dac3107cc767d1633a990c1adde": 82460259,
}

def sha(b): return hashlib.sha256(b).hexdigest()
def canonical(v): return json.dumps(v, separators=(",", ":")).encode()

def raw_index(root):
    ledger = [json.loads(x) for x in (root/'rpc_ledger.jsonl').read_text().splitlines() if x.strip()]
    posts = [x for x in ledger if x.get('dispatch') == 'post' and x.get('raw_path')]
    index = {}
    for row in posts:
        body = Path(row['raw_path']).read_bytes()
        if sha(body) != row.get('response_sha256'): raise ValueError('raw body SHA mismatch')
        rpc = json.loads(body)
        if rpc.get('id') != row.get('response_id') or rpc.get('id') != row.get('id'):
            raise ValueError('response ID mismatch')
        req = {'jsonrpc':'2.0','id':row['id'],'method':row['method'],'params':row['params']}
        if sha(canonical(req)) != row.get('request_sha256'): raise ValueError('request params/body SHA mismatch')
        key=(row['method'], canonical(row['params']))
        index.setdefault(key, []).append((row,rpc.get('result'),body))
    return index

def lookup(index, method, params):
    found=index.get((method,canonical(params)),[])
    if len(found)!=1: raise ValueError(f'expected unique raw {method} {params}; found {len(found)}')
    return found[0]

def run(rawdir):
    root=Path(rawdir); index=raw_index(root); out=[]
    for txhash, blockno in CASES.items():
        blockrow, block, blockbody=lookup(index,'eth_getBlockByNumber',[hex(blockno),True])
        if hexint(block['number']) != blockno: raise ValueError('block number mismatch')
        txs=block['transactions']; matches=[(i,t) for i,t in enumerate(txs) if t['hash'].lower()==txhash]
        if len(matches)!=1: raise ValueError('candidate not unique in source block')
        txi,tx=matches[0]
        receiptrow, receipt, receiptbody=lookup(index,'eth_getTransactionReceipt',[txhash])
        traces=[]
        for k,vals in index.items():
            method,params=k
            if method=='debug_traceBlockByNumber' and json.loads(params)[0]==hex(blockno):
                traces.extend(vals)
        if len(traces)!=1: raise ValueError(f'expected one trace block raw for {blockno}, got {len(traces)}')
        tracerow, trace_result, tracebody=traces[0]
        if len(trace_result)!=len(txs) or [x.get('txHash','').lower() for x in trace_result] != [x['hash'].lower() for x in txs]:
            raise ValueError('trace block does not bind complete ordered block transaction list')
        trace=trace_result[txi].get('result',trace_result[txi])
        evidence=signed_asset_flows(receipt,trace,expected_hash=txhash,expected_block=blockno,
                 expected_block_hash=block['hash'],expected_index=txi,tx=tx)
        def src(row,body): return {'raw_pointer':row['raw_path'],'request_method':row['method'],'request_params':row['params'],'request_sha256':row['request_sha256'],'response_id':row['response_id'],'body_sha256':sha(body)}
        out.append({'tx_hash':txhash,'block':blockno,'block_hash':block['hash'],'tx_index':txi,
          'from':tx['from'].lower(),'to':tx.get('to'),'native_value_wei':hexint(tx.get('value','0x0')),
          'flows_by_endpoint':evidence,'raw':{'block':src(blockrow,blockbody),'receipt':src(receiptrow,receiptbody),'callTracer_block':src(tracerow,tracebody)},
          'pricing':{'token_decimals':'UNKNOWN','swap_token0_token1':'UNKNOWN','pool_state_or_quote':'UNKNOWN','same_block_WETH_USDC':'UNKNOWN','usd_cash_pnl':'UNKNOWN'},
          'recipient_attribution':'UNKNOWN: recipient identity/ownership not proven; no beneficiary consolidation',
          'strict_realized_net_usd':'UNKNOWN: no proven cash settlement, beneficiary consolidation, all fees, and same-block valuations'})
    return out

def main():
 p=argparse.ArgumentParser(); p.add_argument('--raw',required=True); p.add_argument('--out',required=True); a=p.parse_args()
 cases=run(a.raw)
 code_path=Path(__file__)
 doc={'scope':'3 fixed candidate transactions only; not fleet/week extrapolation','code_sha256':sha(code_path.read_bytes()),'cases':cases,
      'P3_baseline_pointer':'docs/onchain-research/gen/GH_RH_INCUMBENT_CN.md; inherited baseline 14,458 tx / 14,278 priced / 180 unknown / net estimate $2,450.61 / gross estimate $2,722.23; not recomputed or realized',
      'exclusions_and_gaps':['No protocol/factory deployment proof; V4 poolId/hooks UNKNOWN','No verified token0/token1+decimals+same-block pool state price','No chain-specific trusted WETH/USDC price evidence or USD peg assumption','Unseen balances, inventory, lending/flash liabilities and wrap accounting are not sufficient to claim cash realization','Infrastructure cost UNKNOWN; G015 is UNKNOWN','Sample cannot estimate P3 full-period, fleet 10.6k/day, Bitquery 46k/day, capture, or weekly volume'],
      'source_integrity':'Each body rehashed; JSON-RPC ID checked; full params canonical request body SHA checked against original ledger; no summary SHA used as source of truth'}
 b=(json.dumps(doc,indent=2,sort_keys=True)+'\n').encode(); Path(a.out).write_bytes(b)
 summary={'output':a.out,'output_sha256':sha(b),'code_sha256':doc['code_sha256'],'input_bodies':sum(len(c['raw']) for c in cases),'case_count':len(cases),'strict_realized_net_usd':'UNKNOWN'}
 (Path(a.out).parent/'stdout.json').write_text(json.dumps(summary,indent=2)+'\n')
 print(json.dumps(summary,indent=2))
if __name__=='__main__': main()
