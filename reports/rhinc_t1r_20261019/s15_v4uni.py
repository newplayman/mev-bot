import sys; sys.path.insert(0,'.')
from t1r_util import *
PM='0x8366a39cc670b4001a1121b8f6a443a643e40951'; UNI='0xf177d86a28b520e3e396e4f3b96cd8e72d7dabd8'
INIT='0xdd466e674ea557f56295e2d0218a125ea4b4f0f6f3307b95f85e6110838d6438'
# deployment block of PoolManager
lo,hi=1,FZ
while lo<hi:
    m=(lo+hi)//2
    c=call('eth_getCode',[PM,hex(m)],'pm_deploy_bsearch')
    if len(c)>2: hi=m
    else: lo=m+1
print('PM first code block',lo,flush=True)
pad='0x'+'0'*24+UNI[2:]
logs=[]; cov=[]
for pos in (2,3):
    s=lo
    while s<=FZ:
        e=min(FZ,s+999_999)
        topics=[INIT,None,None,None]; topics[pos-1]=pad
        r=rpc('eth_getLogs',[{'address':PM,'topics':topics[:pos+1] if False else topics,'fromBlock':hex(s),'toBlock':hex(e)}],'v4_uni_pools')
        if 'result' in r: logs+=r['result']; cov.append((s,e,len(r['result'])))
        else:
            # fallback smaller chunks
            for ss in range(s,e+1,100_000):
                ee=min(e,ss+99_999)
                r2=rpc('eth_getLogs',[{'address':PM,'topics':topics,'fromBlock':hex(ss),'toBlock':hex(ee)}],'v4_uni_pools_small')
                if 'result' in r2: logs+=r2['result']; cov.append((ss,ee,len(r2['result'])))
                else: cov.append((ss,ee,'ERR'))
        s=e+1
pools={}
for l in logs:
    d=l['data'][2:]; w=[d[i*64:(i+1)*64] for i in range(5)]
    pools[l['topics'][1]]={'id':l['topics'][1],'c0':'0x'+l['topics'][2][-40:],'c1':'0x'+l['topics'][3][-40:],'fee':int(w[0],16),'tickSpacing':int(w[1],16) if int(w[1],16)<2**23 else int(w[1],16)-2**24,'hooks':'0x'+w[2][-40:],'init_block':int(l['blockNumber'],16)}
json.dump({'pm_first_block':lo,'pools':pools,'cov':cov},open('v4_uni_pools.json','w'),indent=1)
print(len(pools),[c for c in cov if c[2]=='ERR'],count())
