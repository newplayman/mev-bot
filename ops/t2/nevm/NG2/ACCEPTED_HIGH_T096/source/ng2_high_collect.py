#!/usr/bin/env python3
"""One-shot, bounded NAVI high-pass collector; all network evidence is checksummed."""
from __future__ import annotations
import datetime as dt, hashlib, json, pathlib, time, urllib.error, urllib.parse, urllib.request

ROOT = pathlib.Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/ng2/20261011T101816Z/high')
RAW = ROOT / 'raw'
MANIFEST = ROOT / 'raw_manifest.jsonl'
SUI = 'https://graphql.mainnet.sui.io/graphql'
DEADLINE = dt.datetime.fromisoformat('2026-10-11T11:32:36.356978+00:00').timestamp()
MAX_TOTAL, MAX_RESPONSE = 1 << 30, 8 << 20

class Collector:
    def __init__(self):
        RAW.mkdir(parents=True, exist_ok=True)
        self.seq = sum(1 for _ in MANIFEST.open()) if MANIFEST.exists() else 0
        self.bytes = sum(p.stat().st_size for p in RAW.glob('*'))
        self.last = {'sui': 0.0, 'price': 0.0}
        self.cache = {}
        if MANIFEST.exists():
            for line in MANIFEST.open():
                try:
                    r=json.loads(line); b=(ROOT/r['response_file']).read_bytes()
                    if hashlib.sha256(b).hexdigest()==r['response_sha256'] and not r.get('error'):
                        parsed=json.loads(b)
                        if not (isinstance(parsed,dict) and (parsed.get('errors') or parsed.get('error'))):
                            self.cache[r['request_sha256']]=b
                except Exception: pass
    def get(self, source, url, payload=None):
        body=json.dumps(payload,separators=(',',':')).encode() if payload is not None else b''
        key=hashlib.sha256(source.encode()+b'\0'+url.encode()+b'\0'+body).hexdigest()
        if key in self.cache: return json.loads(self.cache[key])
        delay={'sui':2.51,'price':5.01}[source]-(time.monotonic()-self.last[source])
        if delay>0: time.sleep(delay)
        if time.time()>=DEADLINE: raise TimeoutError('hard UTC deadline reached')
        headers={'User-Agent':'NAVI-read-only-economic-research/1.0'}
        req=urllib.request.Request(url,data=body or None,headers=({'Content-Type':'application/json'} if payload is not None else {})|headers)
        b=b''; status=None; err=None; response_headers={}
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req,timeout=25) as r:
                    status=r.status; response_headers=dict(r.headers.items()); b=r.read(MAX_RESPONSE+1)
                if len(b)>MAX_RESPONSE: b=b''; err='response_over_8MiB'; break
                err=None; break
            except urllib.error.HTTPError as e:
                status=e.code; response_headers=dict(e.headers.items()); b=e.read(MAX_RESPONSE+1)[:MAX_RESPONSE]; err=f'HTTP {e.code}'
                if e.code!=429 or attempt==3: break
            except Exception as e:
                err=f'{type(e).__name__}: {e}'
                if attempt==3: break
            if attempt<3: time.sleep(min(16,2**(attempt+1)))
        self.last[source]=time.monotonic()
        if self.bytes+len(body)+len(b)>MAX_TOTAL: raise RuntimeError('1 GiB cap reached before persistence')
        self.seq+=1; stem=f'{self.seq:06d}'
        (RAW/f'{stem}.request.bin').write_bytes(body if payload is not None else url.encode())
        (RAW/f'{stem}.response.bin').write_bytes(b); self.bytes+=len(body)+len(b)
        rec={'seq':self.seq,'source':source,'url':url,'request':payload if payload is not None else {'url':url},'request_sha256':key,'request_bytes':len(body or url.encode()),'response_file':f'raw/{stem}.response.bin','response_sha256':hashlib.sha256(b).hexdigest(),'response_bytes':len(b),'http_status':status,'response_headers':{k:v for k,v in response_headers.items() if k.lower() in ('content-type','date','retry-after')},'error':err,'recorded_utc':dt.datetime.now(dt.timezone.utc).isoformat()}
        with MANIFEST.open('a') as f: f.write(json.dumps(rec,separators=(',',':'))+'\n')
        if not b: raise RuntimeError(err or 'empty response')
        parsed=json.loads(b)
        if err: raise RuntimeError(err)
        if source=='sui' and parsed.get('errors'): raise RuntimeError(str(parsed['errors'])[:700])
        return parsed

def main():
    c=Collector()
    import sys
    sys.path.insert(0,'tools/onchain_research')
    import ng2_navi_analyze as a
    events=a.parse_events(); txs=sorted({e['transaction']['digest'] for e in events})
    # Retry previously rejected large metadata batches with no more than 16 aliases.
    types=a.load_types(); norm={i:('0x'+types[i][2:] if types[i].startswith('0x') else '0x'+types[i]) for i in types}
    for off in range(0,32,16):
        part=list(range(off,min(off+16,32)))
        fields=' '.join(f'm{i}: coinMetadata(coinType:"{norm[i]}") {{ decimals }}' for i in part)
        c.get('sui',SUI,{'query':'query { '+fields+' }'})
    # Batch effects for the entire frozen event set; transaction unit, <=10 digests/request.
    for off in range(0,len(txs),10):
        part=txs[off:off+10]
        fields=' '.join(f't{i}: transaction(digest:"{d}") {{ digest sender {{ address }} gasInput {{ gasSponsor {{ address }} gasBudget gasPrice }} effects {{ timestamp status gasEffects {{ gasSummary {{ computationCost storageCost storageRebate nonRefundableStorageFee }} }} }} }}' for i,d in enumerate(part))
        c.get('sui',SUI,{'query':'query { '+fields+' }'})
        if off%200==0: print(f'effects_batches={off//10+1} tx={min(off+10,len(txs))}/{len(txs)}',flush=True)
    # 30 UTC-day historical price marks, all known NAVI asset coin types in <=16-id batches.
    # CoinGecko fallback IDs are unnecessary: DefiLlama accepts Sui coin type identifiers.
    coin_ids=[f'sui:{norm[i]}' for i in range(32)]
    for day in range(30):
        stamp=int((a.START+dt.timedelta(days=day,hours=12)).timestamp())
        for off in range(0,len(coin_ids),16):
            ids=','.join(coin_ids[off:off+16])
            url=f'https://coins.llama.fi/prices/historical/{stamp}/{urllib.parse.quote(ids,safe=":,")}?searchWidth=4h'
            c.get('price',url)
        print(f'price_days={day+1}/30',flush=True)
    print(f'complete tx={len(txs)} bytes={c.bytes} requests={c.seq}',flush=True)

if __name__=='__main__': main()
