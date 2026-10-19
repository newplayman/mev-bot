import sys,json,statistics; sys.path.insert(0,'.')
from t1r_util import *
from fractions import Fraction
SV='0xf3334192d15450cdd385c8b70e03f9a6bd9e673b'; PID='0xd0ce400b5a20071718f4220cd5e49700337fe8ccaeefe6cfcea65bba99b85e54'
M=json.load(open('A_margin_raw.json')); out=[]
for x in M:
    e=[v for _,v in x['external_positive_eth_recipients']]
    if not e: continue
    b=x['block']-1
    s0=words(ec(SV,'0xc815641c'+PID[2:],b,'v4cost_slot0')); sqrt=int(s0[0],16)/2**96
    L=int(ec(SV,'0xfa6793d5'+PID[2:],b,'v4cost_liq'),16)
    dy=2000e18
    sq2=sqrt-dy/L
    eth_in=L*(1/sq2-1/sqrt)/1e18 if sq2>0 else float('inf')
    gross=eth_in/(1-0.01)
    proceeds=max(e)
    out.append({'block':x['block'],'proceeds_eth':proceeds,'spot_cost_eth':x['cost_2000uni_eth_at_v4_spot_nofee'],'v4_buy_cost_eth_incl_fee_impact':gross,'liquidity_in_range':L,'gas_eth':x['fee_eth'],
      'margin_vs_spot':proceeds-x['cost_2000uni_eth_at_v4_spot_nofee']-x['fee_eth'],'margin_v4_funded':proceeds-gross-x['fee_eth']})
json.dump(out,open('A_margin_v4funded.json','w'),indent=1)
mv=[o['margin_v4_funded'] for o in out]; ms=[o['margin_vs_spot'] for o in out]
print(len(out),'v4-funded margin ETH: median %.4f min %.4f max %.4f positive %d/%d'%(statistics.median(mv),min(mv),max(mv),sum(1 for m in mv if m>0),len(mv)))
print('spot margin median %.4f'%statistics.median(ms))
for o in out: print(o['block'],'proc %.3f spot %.3f v4buy %.3f margin_v4 %.4f'%(o['proceeds_eth'],o['spot_cost_eth'],o['v4_buy_cost_eth_incl_fee_impact'],o['margin_v4_funded']))
