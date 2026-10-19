import sys; sys.path.insert(0,'.')
from t1r_util import *
MKT='0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589'
ev=json.load(open('../rh_incremental_20261017/evidence.json'))
b0=set(a.lower() for a in ev['overnight_b']['index']['borrowers'])|set(a.lower() for a in ev['B_borrower_index']['borrowers'])
E=json.load(open('events_raw.json'))
newb=set()
for l in E['bor_new']: newb.add('0x'+l['topics'][2][-40:])
allb=sorted(b0|newb)
print(len(b0),len(newb),len(newb-b0),len(allb),flush=True)
p=mparams(MKT); st=mstate(MKT); price=int(ec(p['oracle'],'0xa035b1fe'),16)
hdr=call('eth_getBlockByNumber',[hex(FZ),False]); T0=int(hdr['timestamp'],16)
def enc(x): return '%064x'%x
rate_data='0x'+'0x'  # placeholder
sel='0x'+__import__('subprocess').check_output(['cast','sig','borrowRateView((address,address,address,address,uint256),(uint128,uint128,uint128,uint128,uint128,uint128))']).decode().strip()[2:]
data=sel+''.join('%064x'%int(x,16) for x in [p['loan'],p['coll'],p['oracle'],p['irm']])+enc(p['lltv'])+''.join(enc(st[k]) for k in ['totalSupplyAssets','totalSupplyShares','totalBorrowAssets','totalBorrowShares','lastUpdate','fee'])
rate=int(ec(p['irm'],data),16)  # per second, 1e18
rows=[]
for a in allb:
    r=words(ec(MORPHO,'0x93c52062'+MKT[2:]+'%064x'%int(a,16),FZ,'census_pos'))
    rows.append({'borrower':a,'supply_shares':int(r[0],16),'borrow_shares':int(r[1],16),'collateral':int(r[2],16)})
json.dump({'freeze_block':FZ,'T0':T0,'params':p,'state':st,'price':price,'rate_per_sec_1e18':rate,'rows':rows,'requests':count()},open('census_wwsnet_raw.json','w'))
print('debt positions',sum(1 for r in rows if r['borrow_shares']>0), 'requests',count())
