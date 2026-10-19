import sys; sys.path.insert(0,'.')
from t1r_util import *
ev=json.load(open('../rh_incremental_20261017/evidence.json'))
rt=ev['B_nitro_fee_simulation']['runtime_hex']; OWN=ev['B_nitro_fee_simulation']['owner']; VEX=ev['B_nitro_fee_simulation']['virtual_executor']
rows=ev['B_historical_fee_scenarios']['rows']
# pick: biggest 3 by repaid + 2 small + the 10/14 case
sel=sorted(rows,key=lambda r:-r['source']['repaid_assets_raw'])
picks=[sel[0],sel[1],sel[2],sel[len(sel)//2],sel[-8],[r for r in rows if r['source']['date_utc']=='2026-10-14'][0]]
FR=[(1,100),(5,100),(10,100),(25,100),(50,100),(75,100),(100,100),(150,100)]
def sim(r,shares):
    s=r['source']; b=s['block']
    th=r['results']['target_header']['result']
    data='0xc52ab778'+'%064x'%int(s['borrower'],16)+'%064x'%shares+'%064x'%1
    ov={VEX:{'code':rt,'state':{}},OWN:{'balance':'0xde0b6b3a7640000'}}
    bo={'number':hex(b),'time':th['timestamp']}
    res=rpc('eth_call',[{'from':OWN,'to':VEX,'data':data,'gas':'0x2dc6c0','value':'0x0'},hex(b-1),ov,bo],'sweep')
    gas=rpc('eth_estimateGas',[{'from':OWN,'to':VEX,'data':data,'gas':'0x2dc6c0','value':'0x0'},hex(b-1),ov,bo],'sweep_gas')
    return res,gas
out=[]
for r in picks:
    s=r['source']
    for n,d in FR:
        sh=s['repaid_shares_raw']*n//d
        if sh==0: continue
        res,gas=sim(r,sh)
        row={'tx':s['transaction_hash'],'block':s['block'],'date':s['date_utc'],'borrower':s['borrower'],'orig_repaid_shares':s['repaid_shares_raw'],'frac_pct':100*n//d,'shares':sh}
        if 'result' in res: row['owner_payout_usdg_raw']=int(res['result'],16); row['gas']=int(gas.get('result','0x0'),16)
        else: row['error']=json.dumps(res.get('error',res))[:200]
        out.append(row)
        print(row['date'],row['frac_pct'],row.get('owner_payout_usdg_raw'),row.get('error','')[:80],flush=True)
json.dump(out,open('sweep_sizing.json','w'),indent=1)
print('requests',count())
