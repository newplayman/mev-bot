import sys; sys.path.insert(0,'.')
from t1r_util import *
WW='0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA'; PAIR='0x59F95461E68e0c77605299791E1449f175165B54'; ORA='0xCDE9599059f8Ae6D6B9F33A0aF7877827ec75F16'
UNW='0x'+__import__('subprocess').check_output(['cast','sig','unwrap(uint256)']).decode().strip()[2:]
def k_at(b):
    r=rpc('eth_call',[{'from':MORPHO,'to':WW,'data':UNW+'%064x'%(10**18)},hex(b)],'k_at')
    return int(r['result'],16) if 'result' in r else None
ev=json.load(open('../rh_incremental_20261017/evidence.json'))
rows=ev['B_historical_fee_scenarios']['rows']
out=[]
for r in rows:
    s=r['source']; b=s['block']-1
    k=k_at(b); res=words(ec(PAIR,'0x0902f1ac',b,'calib_pair')); ru,rn=int(res[0],16),int(res[1],16)
    out.append({'tx':s['transaction_hash'],'block':s['block'],'k_wsnet_per_wwsnet_x1e9':k,'usdg_res':ru,'net_res':rn,'seized':s['seized_assets_raw'],'repaid':s['repaid_assets_raw'],'fork_surplus':r['business_surplus_raw']})
json.dump(out,open('calib_inputs.json','w'))
print(len(out),count())
