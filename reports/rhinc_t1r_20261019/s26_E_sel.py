import sys,json,collections; sys.path.insert(0,'.')
from t1r_util import *
F=json.load(open('fills_sample.json'))
REACTOR='0x000000007a1c8e570011eedf86a2a35593013cba'
out=[]
for f in F:
    tx=call('eth_getTransactionByHash',[f['tx']],'e_sel')
    out.append({'tx':f['tx'],'filler':f['filler'],'to':tx['to'],'to_is_reactor':(tx['to'] or '').lower()==REACTOR,'sel':tx['input'][:10],'input_len':(len(tx['input'])-2)//2,'tx_index':f['tx_index'],'block':f['block']})
json.dump(out,open('E_selectors.json','w'))
print(collections.Counter(o['to_is_reactor'] for o in out), collections.Counter(o['sel'] for o in out).most_common(6), count())
print('tx_index',collections.Counter(min(o['tx_index'],10) for o in out).most_common(6))
