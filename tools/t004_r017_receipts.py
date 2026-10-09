#!/usr/bin/env python3
"""Fetch only missing R017 sample receipts via the shared read-only RpcPool."""
import hashlib, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from research.base.rpc_pool import RpcCallError, RpcPool
DATA=Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R017/costs')
MANIFEST=DATA/'sample_manifest.json'
LEDGER=Path('/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.jsonl')
CACHE_DIRS=[Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R016/chain_verify/raw'),Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R015'),Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-004/raw')]
def txhash(receipt):
    return str(receipt.get('transactionHash','')).lower() if isinstance(receipt,dict) else ''
def find_cached(tx):
    for d in CACHE_DIRS:
        if not d.exists(): continue
        for p in d.rglob('*.json'):
            try:
                x=json.loads(p.read_text()); r=x.get('result',x)
                if txhash(r)==tx: return r,str(p)
            except Exception: pass
    return None,None
def begin_count():
    n=0
    if LEDGER.exists():
        for ln in LEDGER.open():
            try:
                e=json.loads(ln)
                if e.get('outcome')=='begin' and e.get('method')=='eth_getTransactionReceipt': n+=1
            except Exception: pass
    return n

def main():
    doc=json.loads(MANIFEST.read_text()); targets=doc['targets']; seen={}
    for t in targets: seen[t['tx_hash'].lower()]=t['tx_hash']
    DATA.mkdir(parents=True,exist_ok=True); rawdir=DATA/'receipt_raw'; metadir=DATA/'receipt_meta'; rawdir.mkdir(exist_ok=True); metadir.mkdir(exist_ok=True)
    pool=RpcPool.from_env(start_rps=.5)
    before=begin_count(); ok=cached=fail=0; total_bytes=0
    for i,tx in enumerate(seen.values(),1):
        outpath=rawdir/f'{tx}.json'; metapath=metadir/f'{tx}.json'
        if outpath.exists() and metapath.exists():
            cached+=1; continue
        value,source=find_cached(tx)
        if value is not None:
            raw=json.dumps(value,separators=(',',':'))+'\n'; outpath.write_text(raw); size=len(raw.encode()); total_bytes+=size
            metapath.write_text(json.dumps({'tx_hash':tx,'status':'reused','source_path':source,'raw_sha256':hashlib.sha256(raw.encode()).hexdigest(),'bytes':size},indent=2)+'\n'); cached+=1
            continue
        try:
            meta=pool.call_with_meta('base','eth_getTransactionReceipt',[tx],timeout=12)
            receipt=meta.get('result')
            raw=json.dumps(receipt,separators=(',',':'))+'\n'; outpath.write_text(raw); size=len(raw.encode()); total_bytes+=size
            metaout={k:meta.get(k) for k in ('provider','request_id','attempt_id')}; metaout.update({'tx_hash':tx,'status':'success' if receipt else 'null_receipt','raw_sha256':hashlib.sha256(raw.encode()).hexdigest(),'bytes':size})
            metapath.write_text(json.dumps(metaout,indent=2)+'\n')
            if receipt: ok+=1
            else: fail+=1
        except RpcCallError as exc:
            fail+=1; metapath.write_text(json.dumps({'tx_hash':tx,'status':'error','error_type':type(exc).__name__},indent=2)+'\n')
        if i%10==0 or i==len(seen): print(f'progress={i}/{len(seen)} rpc_success={ok} reused={cached} failed={fail} bytes={total_bytes}',flush=True)
        if total_bytes>200*1024*1024: raise RuntimeError('raw byte budget exceeded')
    after=begin_count()
    summary={'selected_unique_tx':len(seen),'rpc_success':ok,'reused':cached,'failed':fail,'rpc_receipt_begins_delta':after-before,'raw_bytes_new':total_bytes,'finished_utc':__import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat()}
    (DATA/'receipt_fetch_summary.json').write_text(json.dumps(summary,indent=2)+'\n'); print('summary='+json.dumps(summary,sort_keys=True))
    pool.close()
if __name__=='__main__':main()
