import sys,json,math; sys.path.insert(0,'.')
from t1r_util import *
SV='0xf3334192d15450cdd385c8b70e03f9a6bd9e673b'
PID='0xd0ce400b5a20071718f4220cd5e49700337fe8ccaeefe6cfcea65bba99b85e54'
O=json.load(open('A_prestate.json')); A={a['tx']:a for a in json.load(open('A_releases.json'))['releases']}
rows=[]
for o in O:
    r=A[o['tx']]
    s0=words(ec(SV,'0xc815641c'+PID[2:],o['block']-1,'uni_eth_slot0'))
    tick=int(s0[1],16); tick=tick-2**256 if tick>=2**255 else tick
    sqrt=int(s0[0],16); price=(sqrt/2**96)**2   # token1/token0 raw = UNI per ETH
    cost_eth=2000/price
    # external recipients
    ext=[(a,(v['post']-v['pre'])/1e18) for a,v in o['deltas'].items() if v['pre'] is not None and v['post'] is not None and a not in (o['from'].lower(),o['to'].lower()) and 0.5<(v['post']-v['pre'])/1e18<50 and a[:8] not in ('0x8366a3','0x0bd7d3')]
    rows.append({'tx':o['tx'],'block':o['block'],'tick':tick,'uni_per_eth':price,'cost_2000uni_eth_at_v4_spot_nofee':cost_eth,'fee_eth':o['fee_wei']/1e18,'external_positive_eth_recipients':ext})
json.dump(rows,open('A_margin_raw.json','w'),indent=1)
for x in rows:
    e=[v for _,v in x['external_positive_eth_recipients']]
    print(x['block'],'UNI/ETH %.1f'%x['uni_per_eth'],'cost %.3f ETH'%x['cost_2000uni_eth_at_v4_spot_nofee'],'proceeds_visible',[round(v,3) for v in e],'margin %.3f'%((max(e)-x['cost_2000uni_eth_at_v4_spot_nofee']-x['fee_eth']) if e else float('nan')))
print(count())
