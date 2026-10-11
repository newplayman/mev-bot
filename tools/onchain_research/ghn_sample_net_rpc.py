#!/usr/bin/env python3
"""Bounded, immutable RH RPC evidence collector for GHN fixed samples."""
from __future__ import annotations
import argparse, fcntl, hashlib, json, os, time, urllib.error, urllib.request, uuid
from datetime import datetime, timezone
from pathlib import Path

DATA = Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/ghn_sample_net')
GEN = Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/gh_rh_incumbent')
ENDPOINT = 'http://192.168.3.111:8547'
EXPECTED_CHAIN = '0x1237'
MAX_BODY = 64 * 1024 * 1024
BUDGET = GEN / 'range-budget/journal.jsonl'
LOCK = GEN / 'home-node-task.lock'

def sha(b: bytes) -> str: return hashlib.sha256(b).hexdigest()
def canon(x) -> bytes: return json.dumps(x, sort_keys=True, separators=(',', ':')).encode()
def utc() -> str: return datetime.now(timezone.utc).isoformat()

def budget_totals():
    rows=[json.loads(x) for x in BUDGET.read_text().splitlines() if x.strip()]
    req=0; base=0; reserve={}; done={}
    for r in rows:
        if r['type']=='baseline': req+=int(r['requests']); base+=int(r['bytes'])
        elif r['type']=='reserve':
            if r['request_id'] in reserve: raise ValueError('duplicate shared reserve')
            reserve[r['request_id']]=int(r['reserve_bytes']); req+=1
        elif r['type']=='complete':
            if r['request_id'] in done or r['request_id'] not in reserve: raise ValueError('invalid shared completion')
            done[r['request_id']]=int(r['actual_bytes'])
    return req, base+sum(done.get(k,v) for k,v in reserve.items())

def append(path: Path, row):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('ab') as f: f.write(canon(row)+b'\n'); f.flush(); os.fsync(f.fileno())

class Collector:
    def __init__(self):
        self.out=DATA/'rpc'; (self.out/'raw').mkdir(parents=True,exist_ok=True)
        self.ledger=self.out/'ledger.jsonl'; self.seq=0
    def call(self, method, params, reserve=262144):
        if method not in ('eth_chainId','eth_getCode','eth_call','eth_getBlockByNumber'): raise ValueError('method not allowlisted')
        rid=uuid.uuid4().hex; payload=canon({'jsonrpc':'2.0','id':rid,'method':method,'params':params})
        if len(payload)>1024*1024: raise ValueError('request too large')
        with BUDGET.open('a+') as bf:
            fcntl.flock(bf,fcntl.LOCK_EX)
            req,used=budget_totals()
            if req>=3000 or used+reserve>2*1024**3: raise RuntimeError('shared budget limit prevents request')
            append(BUDGET,{'type':'reserve','request_id':rid,'reserve_bytes':reserve,'utc':utc(),'run_id':'ghn_sample_net'})
        pre={'request_id':rid,'state':'pre','endpoint':ENDPOINT,'method':method,'params':params,
             'request_body_sha256':sha(payload),'reserve_bytes':reserve,'utc':utc()}
        append(self.ledger,pre)
        request=urllib.request.Request(ENDPOINT,data=payload,headers={'Content-Type':'application/json'})
        status=None; error=None
        try:
            with urllib.request.urlopen(request,timeout=15) as response:
                status=response.status; body=response.read(MAX_BODY+1)
        except urllib.error.HTTPError as e:
            status=e.code; body=e.read(MAX_BODY+1); error=f'HTTPError:{e.code}'
        except Exception as e:
            body=b''; error=type(e).__name__+':'+str(e)
        raw=self.out/'raw'/(rid+'.body'); raw.write_bytes(body)
        rpc=None
        if body and len(body)<=MAX_BODY:
            try: rpc=json.loads(body)
            except Exception as e: error='invalid_json:'+str(e)
        post={**pre,'state':'post','status':status,'response_id':rpc.get('id') if isinstance(rpc,dict) else None,
              'body_sha256':sha(body),'response_bytes':len(body),'raw_pointer':str(raw),'error':error,'utc':utc()}
        append(self.ledger,post)
        with BUDGET.open('a+') as bf:
            fcntl.flock(bf,fcntl.LOCK_EX)
            append(BUDGET,{'type':'complete','request_id':rid,'actual_bytes':len(body),'reserved_bytes':reserve,'status':status,'utc':utc()})
        if status==429: raise RuntimeError('HTTP 429; stopped with raw evidence')
        if error or len(body)>MAX_BODY: raise RuntimeError(f'RPC response unusable; stopped: {error or "oversized"}')
        if rpc.get('id')!=rid: raise RuntimeError('wrong response id; stopped with raw evidence')
        return {'request_id':rid,'method':method,'params':params,'request_body_sha256':sha(payload),
                'response_id':rpc['id'],'status':status,'body_sha256':sha(body),'response_bytes':len(body),
                'raw_pointer':str(raw),'result':rpc.get('result'),'rpc_error':rpc.get('error')}

def word_address(value):
    if not isinstance(value,str) or not value.startswith('0x') or len(value)<66: return None
    return '0x'+value[-40:].lower()

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--headers-only',action='store_true'); ap.add_argument('--candidate-token-checks',action='store_true'); args=ap.parse_args()
    DATA.mkdir(parents=True,exist_ok=True)
    with LOCK.open('a+') as tasklock:
        fcntl.flock(tasklock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        collector=Collector(); evidence=[]
        if args.headers_only:
            for block in (82204615,82460259):
                evidence.append(collector.call('eth_getBlockByNumber',[hex(block),False],reserve=65536))
            doc={'endpoint':ENDPOINT,'chain_id_gate':'0x1237','scope_blocks':[82204615,82460259],
                 'evidence':evidence,'purpose':'Exact block header/hash anchors for same-block state reads'}
            target=DATA/'rpc-header-evidence.json'; body=(json.dumps(doc,indent=2,sort_keys=True)+'\n').encode(); target.write_bytes(body)
            print(json.dumps({'status':'complete','rpc_count':len(evidence),'evidence_path':str(target),'evidence_sha256':sha(body)},sort_keys=True))
            return
        if args.candidate_token_checks:
            block=hex(82460259)
            targets=[('0xaf3d76f1834a1d425780943c99ea8a608f8a93f9',True),
                     ('0x4ea005168d7f09a7a0ba9d1def21a479950e44c2',False)]
            for token,need_code in targets:
                if need_code: evidence.append(collector.call('eth_getCode',[token,block]))
                evidence.append(collector.call('eth_call',[{'to':token,'data':'0x313ce567'},block]))
                evidence.append(collector.call('eth_call',[{'to':token,'data':'0x95d89b41'},block]))
            doc={'endpoint':ENDPOINT,'chain_id_gate':'0x1237','scope_block':82460259,'evidence':evidence,
                 'symbol_role':'descriptive response only; not canonical identity evidence'}
            target=DATA/'rpc-token-evidence.json'; body=(json.dumps(doc,indent=2,sort_keys=True)+'\n').encode(); target.write_bytes(body)
            print(json.dumps({'status':'complete','rpc_count':len(evidence),'evidence_path':str(target),'evidence_sha256':sha(body)},sort_keys=True))
            return
        # Chain identity gate is the first request while the whole-run lock is held.
        chain=collector.call('eth_chainId',[],reserve=65536); evidence.append(chain)
        if chain['result']!=EXPECTED_CHAIN: raise RuntimeError('chainId gate failed; no sample queries issued')
        # V4 manager code and transfer-token code/decimals checks at exact sample block tags.
        mgr='0x8366a39cc670b4001a1121b8f6a443a643e40951'
        v4tokens=['0x0bd7d308f8e1639fab988df18a8011f41eacad73','0x0f94a628a05a86bf2df6bebf8150132b27e6c9b4','0x5fc5360d0400a0fd4f2af552add042d716f1d168']
        for block in (82204615,82460259):
            tag=hex(block)
            if block==82204615:
                evidence.append(collector.call('eth_getCode',[mgr,tag]))
                for token in v4tokens:
                    evidence.append(collector.call('eth_getCode',[token,tag]))
                    evidence.append(collector.call('eth_call',[{'to':token,'data':'0x313ce567'},tag]))
            else:
                pools=['0x0a2121a50a09ed0796ae81f9c53ff9398355a398','0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca']
                for pool in pools:
                    evidence.append(collector.call('eth_getCode',[pool,tag]))
                    for selector in ('0x0dfe1681','0xd21220a7','0xc45a0155','0x3850c7bd'):
                        evidence.append(collector.call('eth_call',[{'to':pool,'data':selector},tag]))
                    # Re-query token identities at the same exact block, preserving each raw response.
                    # Decode token0/1 from the just returned original raw bodies, never summaries.
                    recent=evidence[-4:-2]
                    toks=[word_address(x['result']) for x in recent]
                    for token in [x for x in toks if x]:
                        evidence.append(collector.call('eth_getCode',[token,tag]))
                        evidence.append(collector.call('eth_call',[{'to':token,'data':'0x313ce567'},tag]))
        doc={'endpoint':ENDPOINT,'chain_id_gate':EXPECTED_CHAIN,'query_count':len(evidence),
             'scope_blocks':[82204615,82460259],'evidence':evidence,
             'protocol_identity':'UNKNOWN; emitter signature/code alone does not establish factory or deployment identity',
             'v4_poolId_token_mapping':'UNKNOWN; no mapping inferred from manager emitter or poolId',
             'WETH_USDC_same_block_price':'UNKNOWN; no locally sourced canonical RH token pair and pool identity established',
             'strict_realized_usd':'UNKNOWN; quoted inventory is not cash settlement'}
        target=DATA/'rpc-evidence.json'
        body=(json.dumps(doc,indent=2,sort_keys=True)+'\n').encode(); target.write_bytes(body)
        print(json.dumps({'status':'complete','rpc_count':len(evidence),'evidence_path':str(target),'evidence_sha256':sha(body),
                          'chain_id':chain['result'],'blocks':[82204615,82460259]},sort_keys=True))

if __name__=='__main__': main()
