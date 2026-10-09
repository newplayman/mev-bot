#!/usr/bin/env python3
"""Bounded, resumable R017 Base direct Uniswap V3 quote probe via RpcPool.

This is the corrected durable form of the bounded batch probe. It is intentionally
not run after the R017 shared-begin ceiling was reached. Each event/tier result is
appended before the next request; a shared-ledger budget guard stops before a new
RPC begin once the conservative window cap is met.
"""
from __future__ import annotations
import hashlib, json, time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from eth_abi import decode, encode
from eth_utils import keccak
from research.base.rpc_pool import RpcCallError, RpcPool

DATA=Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R017/costs')
LEDGER=Path('/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.jsonl')
QUOTER='0x3d4e44Eb1374240CE5F1B871ab261CD16335B76a'
FACTORY='0x33128a8fC17869897dcE68Ed026d694621f6FDfD'
TIERS=(500,3000,10000)

class BudgetReached(RuntimeError): pass

def count_unique_begins(ledger: Path, since_utc: str) -> int:
    seen=set()
    if not ledger.exists(): return 0
    for line in ledger.read_text(encoding='utf-8').splitlines():
        try: row=json.loads(line)
        except ValueError: continue
        if row.get('outcome')!='begin' or not row.get('request_id'): continue
        if str(row.get('utc','')) >= since_utc: seen.add(row['request_id'])
    return len(seen)

def append_checkpoint(path: Path, record: dict[str, Any]) -> None:
    """Durably append one request result, including errors/local guard failures."""
    path.parent.mkdir(parents=True,exist_ok=True)
    line=json.dumps(record,sort_keys=True,separators=(',',':'),ensure_ascii=False)+'\n'
    with path.open('a',encoding='utf-8') as f:
        f.write(line); f.flush()
        import os; os.fsync(f.fileno())

def budget_guard(ledger: Path, since_utc: str, cap: int) -> None:
    if count_unique_begins(ledger,since_utc)>=cap:
        raise BudgetReached('shared conservative begin cap reached')

def request(pool: RpcPool, ledger: Path, since_utc: str, cap: int,
            method: str, params: list[Any], *, label: str, timeout: float=12) -> dict[str,Any]:
    budget_guard(ledger,since_utc,cap)
    before=count_unique_begins(ledger,since_utc)
    started=datetime.now(timezone.utc).isoformat()
    try:
        result=pool.call_with_meta('base',method,params,timeout=timeout)
        row={'label':label,'method':method,'status':'success','started_utc':started,
             'provider':result.get('provider'),'request_id':result.get('request_id'),
             'attempt_id':result.get('attempt_id'),'result':result.get('result')}
    except RpcCallError as exc:
        # Never include exception text; it may include endpoint/key material.
        row={'label':label,'method':method,'status':'error','started_utc':started,
             'safe_error_type':type(exc).__name__}
    row['begin_count_after']=count_unique_begins(ledger,since_utc)
    append_checkpoint(DATA/'quote_probe'/'event_checkpoints.jsonl',row)
    return row

def getpool_calldata(token_in: str, token_out: str, fee: int) -> str:
    return '0x'+(keccak(text='getPool(address,address,uint24)')[:4]+
        encode(['address','address','uint24'],[token_in,token_out,fee])).hex()

def quote_calldata(token_in: str, token_out: str, amount_in: int, fee: int) -> str:
    sig='quoteExactInputSingle((address,address,uint256,uint24,uint160))'
    return '0x'+(keccak(text=sig)[:4]+
        encode(['(address,address,uint256,uint24,uint160)'],[(token_in,token_out,amount_in,fee,0)])).hex()

def decode_quote(result: str) -> dict[str,str]:
    amount,sqrt_price,ticks,gas=decode(['uint256','uint160','uint32','uint256'],bytes.fromhex(result[2:]))
    return {'amount_out_raw':str(amount),'sqrt_price_x96_after':str(sqrt_price),
            'initialized_ticks_crossed':str(ticks),'quoter_gas_estimate':str(gas)}

def probe(*, since_utc: str, max_begins: int=1200) -> None:
    manifest=json.loads((DATA/'sample_manifest.json').read_text())
    checkpoint=DATA/'quote_probe'/'event_checkpoints.jsonl'
    completed=set()
    if checkpoint.exists():
        for line in checkpoint.read_text().splitlines():
            try:r=json.loads(line)
            except ValueError:continue
            if r.get('label','').startswith('event:') and r.get('status') in {'success','error'}:
                completed.add(r['label'])
    pool=RpcPool.from_env(start_rps=.5)
    try:
        for target in manifest['targets']:
            # Only the selected target event is quoted; batch event details remain
            # in the manifest, and full transaction cost is separately assigned once.
            e=target['target_event']; ek=e['event_key']; name=f"event:{ek}"
            if name in completed: continue
            if e['loan_asset']['address'].lower()==e['collateral_asset']['address'].lower():
                append_checkpoint(checkpoint,{'label':name,'status':'same_asset_no_swap','event':ek})
                continue
            token_in=e['collateral_asset']['address']; token_out=e['loan_asset']['address']; blocktag=hex(int(e['block_number']))
            evrow={'label':name,'status':'running','event_key':ek,'tx_hash':target['tx_hash'],
                   'block_number':e['block_number'],'amount_in_raw':e['seized_assets_raw'],
                   'amount_repaid_raw':e['repaid_assets_raw'],'token_in':token_in,'token_out':token_out,
                   'block_state':'block-end eth_call; not transaction-internal state','pool_checks':[],'quotes':[]}
            for fee in TIERS:
                try:
                    p=request(pool,LEDGER,since_utc,max_begins,'eth_call',
                        [{'to':FACTORY,'data':getpool_calldata(token_in,token_out,fee)},blocktag],
                        label=f'{name}:getPool:{fee}')
                except BudgetReached:
                    evrow['status']='budget_stopped'; append_checkpoint(checkpoint,evrow); pool.close(); return
                pooladdr=None
                if p.get('status')=='success' and isinstance(p.get('result'),str) and len(p['result'])>=66:
                    candidate='0x'+p['result'][-40:]
                    if int(candidate,16)!=0: pooladdr=candidate
                evrow['pool_checks'].append({'fee':fee,'pool':pooladdr,'status':p['status'],
                    'request_id':p.get('request_id'),'provider':p.get('provider')})
                if pooladdr:
                    try:
                        q=request(pool,LEDGER,since_utc,max_begins,'eth_call',
                            [{'to':QUOTER,'data':quote_calldata(token_in,token_out,int(e['seized_assets_raw']),fee)},blocktag],
                            label=f'{name}:quote:{fee}')
                    except BudgetReached:
                        evrow['status']='budget_stopped'; append_checkpoint(checkpoint,evrow); pool.close(); return
                    decoded=decode_quote(q['result']) if q.get('status')=='success' else None
                    evrow['quotes'].append({'fee':fee,'request_id':q.get('request_id'),'provider':q.get('provider'),
                        'status':q['status'],'decoded':decoded})
            evrow['status']='quoted' if any(q.get('decoded') for q in evrow['quotes']) else 'unknown'
            append_checkpoint(checkpoint,evrow)
    finally:
        pool.close()

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser(); p.add_argument('--since-utc',required=True);p.add_argument('--max-begins',type=int,default=1200)
    a=p.parse_args(); probe(since_utc=a.since_utc,max_begins=a.max_begins)
