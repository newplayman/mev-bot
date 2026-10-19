import json, math
C=json.load(open('census_wwsnet_raw.json'))
st=C['state']; p=C['params']; price=C['price']; rate=C['rate_per_sec_1e18']; T0=C['T0']
WAD=10**18
def accrue(tba, dt, rate):
    ft=rate*dt; sec=ft*ft//(2*WAD); th=sec*ft//(3*WAD)
    return tba+tba*(ft+sec+th)//WAD
def borrowed(sh, tba, tbs): return -(-(sh*(tba+1))//(tbs+10**6))
def maxb(col, price, lltv): return col*price//10**36*lltv//WAD
out=[]
for r in C['rows']:
    if r['borrow_shares']==0: continue
    d=dict(r)
    for lab,dt in [('t0',0),('1h',3600),('6h',21600),('24h',86400),('72h',259200),('7d',604800)]:
        tba=accrue(st['totalBorrowAssets'], (T0-st['lastUpdate'])+dt, rate)
        b=borrowed(r['borrow_shares'], tba, st['totalBorrowShares']); m=maxb(r['collateral'], price, p['lltv'])
        d['debt_'+lab]=b; d['maxborrow']=m; d['healthy_'+lab]= m>=b
    d['health_ratio_t0']=(d['maxborrow']/d['debt_t0']) if d['debt_t0'] else None
    b=d['debt_t0']; d['oracle_drop_to_liquidatable_pct']=(max(0.0,1-(b*10**36*WAD/(r['collateral']*p['lltv']))/price)*100) if r['collateral'] else None
    out.append(d)
out.sort(key=lambda d: d['health_ratio_t0'] if d['health_ratio_t0'] is not None else 9e9)
json.dump(out,open('census_wwsnet_health.json','w'),indent=1)
print('debt positions',len(out))
print('unhealthy_t0',[d['borrower'] for d in out if not d['healthy_t0']][:20])
for lab in ['1h','6h','24h','72h','7d']:
    print(lab,'unhealthy count',sum(1 for d in out if not d['healthy_'+lab]),'of',len(out))
for d in out[:15]:
    print(d['borrower'][:12], d['borrow_shares'], d['debt_t0'], d['collateral'], round(d['health_ratio_t0'],5), round(d['oracle_drop_to_liquidatable_pct'],3))
