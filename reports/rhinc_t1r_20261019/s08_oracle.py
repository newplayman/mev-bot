import sys; sys.path.insert(0,'.')
from t1r_util import *
ORA='0xCDE9599059f8Ae6D6B9F33A0aF7877827ec75F16'; PAIR='0x59F95461E68e0c77605299791E1449f175165B54'
d8=W['day_start_blocks']['2026-10-12']['first_block']
start=83_245_994  # codex raw window start 2026-10-08 10:32 UTC
step=36_000  # ~1h
rows=[]
b=start
while b<=FZ:
    pr=int(ec(ORA,'0xa035b1fe',b,'oracle_hist'),16)
    res=words(ec(PAIR,'0x0902f1ac',b,'pair_hist'))
    hdr=call('eth_getBlockByNumber',[hex(b),False],'ts')
    rows.append({'block':b,'ts':int(hdr['timestamp'],16),'oracle':pr,'usdg_reserve':int(res[0],16),'net_reserve':int(res[1],16)})
    b+=step
rows.append  # noqa
json.dump(rows,open('oracle_pair_hourly.json','w'))
print(len(rows),count())
