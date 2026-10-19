import sys; sys.path.insert(0,'.')
from t1r_util import *
WW='0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA'; PAIR='0x59F95461E68e0c77605299791E1449f175165B54'
UNW='0xde0e9a3e'
k=int(call('eth_call',[{'from':MORPHO,'to':WW,'data':UNW+'%064x'%(10**18)},hex(FZ)]),16)
res=words(ec(PAIR,'0x0902f1ac'))
json.dump({'k':k,'usdg_res':int(res[0],16),'net_res':int(res[1],16),'block':FZ},open('scen_inputs.json','w'))
print(k,res)
