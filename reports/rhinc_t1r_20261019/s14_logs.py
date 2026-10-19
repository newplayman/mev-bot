import sys; sys.path.insert(0,'.')
from t1r_util import *
def scan(flt, a, b, step=100_000, label=''):
    out, cov = [], []
    s = a
    while s <= b:
        e = min(b, s + step - 1)
        r = rpc('eth_getLogs', [dict(flt, fromBlock=hex(s), toBlock=hex(e))], label)
        if 'result' not in r:
            if step > 12_500:
                sub = scan(flt, s, e, step // 4, label); out += sub[0]; cov += sub[1]
            else: cov.append({'from': s, 'to': e, 'status': 'ERROR', 'err': str(r)[:200]})
        else: out += r['result']; cov.append({'from': s, 'to': e, 'status': 'OK', 'n': len(r['result'])})
        s = e + 1
    return out, cov
start=W['day_start_blocks']['2026-10-12']['first_block']
REACTOR='0x000000007A1C8e570011EeDF86A2A35593013cBA'
UNI='0xf177d86a28b520e3e396e4f3b96cd8e72d7dabd8'
TR='0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef'
PM='0x8366a39cc670b4001a1121b8f6a443a643e40951'
V3F='0x1f7d7550b1b028f7571e69a784071f0205fd2efa'
res={}
res['fills'],c1=scan({'address':REACTOR,'topics':['0x78ad7ec0e9f89e74012afa58738b6b661c024cb0fd185ee2f616c0a28924bd66']},start,FZ,label='ux_fill'); print('fills',len(res['fills']),flush=True)
res['v4init'],c2=scan({'address':PM,'topics':['0xdd466e674ea557f56295e2d0218a125ea4b4f0f6f3307b95f85e6110838d6438']},start,FZ,label='v4init'); print('v4init',len(res['v4init']),flush=True)
res['v3pool'],c3=scan({'address':V3F,'topics':['0x783cca1c0412dd0d695e784568c96da2e9c22ff989357a2e8b1d9b2b4e6b7118']},start,FZ,label='v3pool'); print('v3pool',len(res['v3pool']),flush=True)
res['uni'],c4=scan({'address':UNI,'topics':[TR]},start,FZ,label='uni_tr'); print('uni',len(res['uni']),flush=True)
res['cov']={'fills':c1,'v4init':c2,'v3pool':c3,'uni':c4}
json.dump(res,open('logs_misc.json','w'))
print('gaps',[c for c in c1+c2+c3+c4 if c['status']!='OK'],count())
