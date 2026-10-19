import sys,json; sys.path.insert(0,'.')
from t1r_util import *
POOL='0x8315627976cab8bd937eb53d44d009e265d0e4dc'; WW='0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA'; PAIR='0x59F95461E68e0c77605299791E1449f175165B54'
I=json.load(open('scen_inputs.json'))
t0=addr(words(ec(POOL,'0x0dfe1681'))[0]); t1=addr(words(ec(POOL,'0xd21220a7'))[0])
s0=words(ec(POOL,'0x3850c7bd')); liq=int(ec(POOL,'0x1a686502'),16)
sqrt=int(s0[0],16)/2**96; tick=int(s0[1],16); tick=tick-2**256 if tick>=2**255 else tick
b_usdg=int(ec('0x5fc5360D0400a0Fd4f2af552ADD042D716f1d168','0x70a08231'+'%064x'%int(POOL,16)),16); b_ww=int(ec(WW,'0x70a08231'+'%064x'%int(POOL,16)),16)
print(t0,t1,tick,liq,b_usdg/1e6,b_ww/1e18)
# price: token1 raw per token0 raw
p=sqrt**2
if t0.lower().startswith('0x5fc5'):   # USDG token0, wwsNET token1
    ww_per_usdg_raw=p; usdg_per_ww=(1/p)*1e18/1e6   # USDG per 1 wwsNET (human)
else:
    usdg_per_ww=p*1e18/1e6
# exit value per wwsNET at V2 (small size) 
k=I['k']; ru,rn=I['usdg_res'],I['net_res']
def exit_usdg(ww_raw):
    net=ww_raw*k//10**18*95//100; return net*997*ru//(rn*1000+net*997)
ex1=exit_usdg(10**18)/1e6; ex10=exit_usdg(10*10**18)/1e6/10; ex100=exit_usdg(100*10**18)/1e6/100
orc=int(ec('0xCDE9599059f8Ae6D6B9F33A0aF7877827ec75F16','0xa035b1fe'),16)/1e24
out={'v3_pool':POOL,'token0':t0,'token1':t1,'tick':tick,'liquidity':liq,'pool_usdg':b_usdg/1e6,'pool_wwsnet':b_ww/1e18,'v3_price_usdg_per_wwsnet':usdg_per_ww,'v2_exit_usdg_per_wwsnet_1':ex1,'_10':ex10,'_100':ex100,'oracle_usdg_per_wwsnet':orc,'block':FZ}
json.dump(out,open('D_spread.json','w'),indent=1); print(json.dumps(out,indent=1))
