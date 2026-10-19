from d_common import *
out={}
codes={}
for n,a in [('wwsNET',WWS),('wsNET',WS),('NET',NET),('STAKING',STK)]:
    c=call('eth_getCode',[a,hex(FZ)],'code_'+n); codes[n]={'addr':a,'code_len':(len(c)-2)//2,'keccak':subprocess.check_output(['cast','keccak',c]).decode().strip()}
    out[n]=tinfo(a)
out['codes']=codes
cands=['asset()','totalAssets()','convertToAssets(uint256)','convertToShares(uint256)','previewRedeem(uint256)','previewDeposit(uint256)','maxRedeem(address)','maxWithdraw(address)','maxDeposit(address)','underlying()','token()','stakingToken()','wrapped()','staking()','owner()','paused()','getWrappedAmount(uint256)','getUnderlyingAmount(uint256)','wrappedToUnderlying(uint256)','underlyingToWrapped(uint256)','sNET()','wsNET()','NET()','index()','exchangeRate()','pricePerShare()','getPricePerFullShare()','unwrap(uint256)','wrap(uint256)','stake(address,uint256)','unstake(address,uint256)','rebase()','epoch()','warmupPeriod()','cooldown()','cooldownDuration()','unstakeFee()','fee()','feeBps()','tax()','sellTax()','whitelist(address)','isWhitelisted(address)','locked()','circulatingSupply()','balanceFrom(uint256)','balanceTo(uint256)','gonsForBalance(uint256)','balanceForGons(uint256)','wsNETTosNET(uint256)','sNETTowsNET(uint256)','wTokenToToken(uint256)','tokenToWToken(uint256)']
res={}
for n,a in [('wwsNET',WWS),('wsNET',WS),('NET',NET),('STAKING',STK)]:
    res[n]={}
    for c in cands:
        s=sig(c)
        arg='' 
        if '(' in c and not c.endswith('()'):
            t=c[c.index('(')+1:-1]
            arg='%064x'%(10**9 if t=='uint256' else int('0x'+'00'*19+'01',16)) if t=='uint256' else '%064x'%1
            if ',' in t: arg='%064x%064x'%(1,10**9)
        r=ecs(a,s+arg,label='probe_%s_%s'%(n,c))
        res[n][c]=r
out['sel_probe']=res
json.dump(out,open('D_probe_raw.json','w'),indent=1)
for n in res:
    print(n,{k:(v if v is None else v[:66]) for k,v in res[n].items() if v is not None})
print(count())
