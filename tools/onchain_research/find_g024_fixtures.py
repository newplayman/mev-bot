#!/usr/bin/env python3
"""Offline bounded navigator for existing full-block / receipt evidence."""
from __future__ import annotations
import hashlib, json, shutil
from pathlib import Path

ROOT = Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen')
OUT = ROOT / 'g024mf/parent-replay'
DATASETS = ('g024', 'g024b', 'g024c', 'g018', 'g023')
MAX_FILES = 2500
# Runtime Ethereum Keccak (Crypto.Hash.keccak); never substitute NIST SHA3.
from Crypto.Hash import keccak

def sig(s: str) -> str:
    h=keccak.new(digest_bits=256); h.update(s.encode()); return '0x'+h.hexdigest()
SWAPS={sig('Swap(address,uint256,uint256,uint256,uint256,address)'), sig('Swap(address,address,int256,int256,uint160,uint128,int24)')}
TRANSFER=sig('Transfer(address,address,uint256)')

def sha(b: bytes) -> str: return hashlib.sha256(b).hexdigest()
def rel(p: Path) -> str: return str(p)
def load(p: Path):
    try: return json.loads(p.read_text())
    except Exception: return None

def walk(o):
    if isinstance(o,dict):
        yield o
        for v in o.values(): yield from walk(v)
    elif isinstance(o,list):
        for v in o: yield from walk(v)

def main():
    files=[]
    for d in DATASETS:
        files.extend((ROOT/d).rglob('*.json'))
    files=sorted(set(files))
    scanned=files[:MAX_FILES]
    blocks=[]; receipts={}; swaplogs=[]
    for p in scanned:
        n=p.name.lower(); o=load(p)
        if o is None: continue
        if 'getblockbynumber' in n:
            b=o.get('result') if isinstance(o,dict) else None
            txs=b.get('transactions') if isinstance(b,dict) else None
            if isinstance(txs,list) and txs and all(isinstance(t,dict) and t.get('hash') for t in txs): blocks.append((p,o,b,txs))
        if 'gettransactionreceipt' in n:
            r=o.get('result') if isinstance(o,dict) else None
            if isinstance(r,dict) and r.get('transactionHash'): receipts[r['transactionHash'].lower()]=(p,o,r)
        for x in walk(o):
            if x.get('transactionHash') and isinstance(x.get('logs'),list) and ('status' in x or 'blockHash' in x):
                receipts.setdefault(str(x['transactionHash']).lower(),(p,o,x))
            if 'topics' in x and isinstance(x.get('topics'),list) and x['topics']:
                if str(x['topics'][0]).lower() in SWAPS: swaplogs.append((p,x))
    txmap={}
    for bp,bo,b,txs in blocks:
        for t in txs: txmap[str(t['hash']).lower()]=(bp,bo,b,t)
    linked=[]
    for h,(rp,ro,r) in receipts.items():
        if h in txmap:
            bp,bo,b,t=txmap[h]
            linked.append((h,bp,bo,b,t,rp,ro,r))
    # Prefer protocol chains in user order; exact status and log evidence determine kind.
    def rank(x):
        s=str(x[1]).lower(); return next((i for i,k in enumerate(('arbitrum','unichain','ink','berachain')) if k in s),9)
    linked.sort(key=lambda x:(rank(x), x[1].as_posix(), x[5].as_posix()))
    chosen={};
    for x in linked:
        h,bp,bo,b,t,rp,ro,r=x; logs=r.get('logs',[]); topics=[str((l.get('topics') or [''])[0]).lower() for l in logs]
        kind='ordinary_swap' if str(r.get('status','')).lower() in ('0x1','1') and any(q in SWAPS for q in topics) else None
        if kind and kind not in chosen: chosen[kind]=x
        transfers=[(i,l) for i,l in enumerate(logs) if (l.get('topics') or [''])[0].lower()==TRANSFER]
        swaps=[(i,l) for i,l in enumerate(logs) if (l.get('topics') or [''])[0].lower() in SWAPS]
        if str(r.get('status','')).lower() in ('0x1','1') and len(swaps)>=2 and transfers and 'suspected_cycle' not in chosen:
            # Keep raw log order only; do not infer economic closure from event topics alone.
            chosen['suspected_cycle']=x
    # Required known failed examples, require real complete transaction objects + receipt file.
    known=['6071397985bafb2222f2449731e70289a12e604c250c0f50cfd5ab05c2676e0d','e6d7bbc421e13c4f25396276fd456bf569d5abd48334d0d8dbc0fc40a5d86572']
    failed=[]
    for x in linked:
        if x[0].removeprefix('0x').lower() in known and str(x[7].get('status','')).lower() in ('0x0','0'):
            failed.append(x)
    for i,x in enumerate(failed,1): chosen[f'failed_{i}']=x
    OUT.mkdir(parents=True,exist_ok=True)
    pairs=[]; manifest=[]
    def write_source(pairid,label,p,obj):
        # Preserve exact source bytes, no JSON normalization or field completion.
        dest=OUT/'sources'/pairid/(label+'.json'); dest.parent.mkdir(parents=True,exist_ok=True)
        raw=p.read_bytes(); dest.write_bytes(raw)
        manifest.append({'pair_id':pairid,'role':label,'source_path':rel(p),'source_sha256':sha(raw),'copy_path':str(dest.relative_to(OUT)),'copy_sha256':sha(dest.read_bytes())})
        return str(dest.relative_to(OUT))
    for kind,x in chosen.items():
        h,bp,bo,b,t,rp,ro,r=x; pid=kind+'-'+h.removeprefix('0x')[:12]
        bcopy=write_source(pid,'full_block_response',bp,bo); rcopy=write_source(pid,'receipt_response',rp,ro)
        ev=[]
        for idx,l in enumerate(r.get('logs',[])):
            topic=str((l.get('topics') or [''])[0]).lower()
            if topic in SWAPS or topic==TRANSFER: ev.append({'log_index_in_receipt':idx,'event':'Swap' if topic in SWAPS else 'Transfer','topic0':topic,'address':l.get('address'),'transaction_hash':l.get('transactionHash',r.get('transactionHash'))})
        pairs.append({'pair_id':pid,'kind':kind,'chain':next((k for k in ('arbitrum','unichain','ink','berachain') if k in bp.as_posix().lower()),'UNKNOWN'),'tx_hash':h,'block_number':b.get('number'),'block_hash':b.get('hash'),'transaction_index':t.get('transactionIndex'),'full_block_response_copy':bcopy,'receipt_response_copy':rcopy,'event_evidence':ev,'classification_note':('仅依据原始事件顺序记录候选；需另审地址流向与资产守恒，非已证经济闭环。' if kind=='suspected_cycle' else '原始对象按txHash连接，未补字段。')})
    (OUT/'pairs.json').write_text(json.dumps({'pairs':pairs,'event_signatures_runtime_keccak':{'SwapV2':sig('Swap(address,uint256,uint256,uint256,uint256,address)'),'SwapV3':sig('Swap(address,address,int256,int256,uint160,uint128,int24)'),'Transfer':TRANSFER}},ensure_ascii=False,indent=2)+'\n')
    (OUT/'sha256_manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n')
    counts={'files_discovered':len(files),'files_scanned':len(scanned),'scan_limit':MAX_FILES,'full_block_files_with_dict_transactions':len(blocks),'receipt_txhashes':len(receipts),'joined_txhashes':len(linked),'swap_logs_seen':len(swaplogs),'pairs_written':len(pairs),'categories':{'ordinary_swap':int('ordinary_swap' in chosen),'failed':len(failed),'suspected_cycle':int('suspected_cycle' in chosen)},'unscanned_files':max(0,len(files)-len(scanned))}
    (OUT/'scan_summary.json').write_text(json.dumps(counts,indent=2)+'\n')
    print(json.dumps(counts,ensure_ascii=False))
    for p in pairs: print(p['kind'],p['chain'],p['tx_hash'],p['full_block_response_copy'],p['receipt_response_copy'])
    print('SwapV2',sig('Swap(address,uint256,uint256,uint256,uint256,address)'),'SwapV3',sig('Swap(address,address,int256,int256,uint160,uint128,int24)'),'Transfer',TRANSFER)
    print('UNAVAILABLE',','.join(k for k,v in counts['categories'].items() if not v))
if __name__=='__main__': main()
