import sys,json,subprocess; sys.path.insert(0,'.')
from t1r_util import *
# --- D: is there any market for wwsNET/wsNET outside Morpho? (V2 + V3 factories) ---
V2F='0x8bcEaA40B9AcdfAedF85AdF4FF01F5Ad6517937f'; V3F='0x1f7d7550b1b028f7571e69a784071f0205fd2efa'
WW='0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA'; WS='0xb773ec2C326B7f98a5a83fc098825492F020a4c7'; NET='0xCA9c78Dd337A67F6e0077F65F5E9218719d30eDf'
USDG='0x5fc5360D0400a0Fd4f2af552ADD042D716f1d168'; WETH='0x0bd7d308f8e1639fab988df18a8011f41eacad73'
def pad(a): return '%064x'%int(a,16)
D={'v2':{},'v3':{}}
for t in (WW,WS):
    for q in (USDG,WETH,NET):
        r=ecs(V2F,'0xe6a43905'+pad(t)+pad(q)); D['v2'][f'{t[:8]}/{q[:8]}']=None if r is None else '0x'+r[-40:]
        for fee in (100,500,3000,10000):
            r=ecs(V3F,'0x1698ee82'+pad(t)+pad(q)+'%064x'%fee); D['v3'][f'{t[:8]}/{q[:8]}/{fee}']=None if r is None else '0x'+r[-40:]
print('D markets (nonzero = exists):',{k:v for s in D.values() for k,v in s.items() if v and int(v,16)})
json.dump(D,open('D_markets.json','w'),indent=1)
# --- validate local health calc vs Morpho's own liquidate() eth_call ---
H=json.load(open('census_wwsnet_health.json'))
MKT='0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589'
mp=mparams(MKT)
liq_sel=subprocess.check_output(['cast','sig','liquidate((address,address,address,address,uint256),address,uint256,uint256,bytes)']).decode().strip()
def enc(x): return '%064x'%x
def liq_call(b,shares):
    data=liq_sel+''.join(pad(mp[k]) for k in ('loan','coll','oracle','irm'))+enc(mp['lltv'])+pad(b)+enc(0)+enc(shares)+enc(0x120)+enc(0)
    r=rpc('eth_call',[{'from':'0x000000000000000000000000000000000000dEaD','to':MORPHO,'data':data},hex(FZ)],'health_validate')
    if 'result' in r: return 'OK'
    d=r.get('error',{}).get('data','')
    msg=bytes.fromhex(d[10+128:]) .rstrip(b'\0').decode(errors='replace') if d.startswith('0x08c379a0') else json.dumps(r.get('error'))[:80]
    return msg
sample=H[:8]+H[len(H)//2:len(H)//2+3]+H[-3:]
val=[]
for h in sample:
    sh=max(1,h['borrow_shares']//10) if h['borrow_shares']>1 else 1
    res=liq_call(h['borrower'],sh)
    morpho_unhealthy = 'healthy' not in res
    val.append({'borrower':h['borrower'],'ratio':h['health_ratio_t0'],'local_healthy':h['healthy_t0'],'morpho_result':res,'morpho_says_unhealthy':morpho_unhealthy,'agree': (not h['healthy_t0'])==morpho_unhealthy})
json.dump(val,open('health_validation.json','w'),indent=1)
for v in val: print(v['borrower'][:10],round(v['ratio'],4) if v['ratio'] is not None else None,v['local_healthy'],v['morpho_result'][:40],v['agree'])
print('agree',sum(v['agree'] for v in val),'/',len(val))
