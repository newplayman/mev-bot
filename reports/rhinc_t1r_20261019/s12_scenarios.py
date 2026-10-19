import json
C=json.load(open('census_wwsnet_health.json')); I=json.load(open('scen_inputs.json')); R=json.load(open('census_wwsnet_raw.json'))
price=R['price']; lltv=R['params']['lltv']; WAD=10**18
LIF=min(1.15, 1/(1-0.3*(1-lltv/WAD)))
LIF_wad=int(WAD*WAD//(WAD-3*(WAD-lltv)//10)) ; LIF_wad=min(LIF_wad, 1150000000000000000)
k=I['k']
def exit_out(seized, ru, rn):
    ws=seized*k//10**18; net=ws*95//100
    out=net*997*ru//(rn*1000+net*997); return out, net
FEE=46370
def best_size(d,p,ru,rn):
    repaid_max=min(d['debt_t0'], d['collateral']*p//10**36*WAD//LIF_wad)
    best=(0,0,0)
    for f in [1,2,5,10,20,30,40,50,60,70,80,90,100]:
        repaid=repaid_max*f//100
        if repaid<=0: continue
        seized=min(d['collateral'], repaid*LIF_wad//WAD*10**36//p)
        o,_=exit_out(seized,ru,rn); s=o-repaid
        if s>best[0]: best=(s,repaid,seized)
    return best
def scenario(drop_bp, sequential=True):
    p=price*(10000-drop_bp)//10000
    ru2,rn2=I['usdg_res'],I['net_res']
    liq=[d for d in C if d['collateral']*p//10**36*lltv//WAD < d['debt_t0']]
    rows=[]; tot_ind=0; tot_seq=0; rep=0
    ind=0
    for d in liq:
        s,r,z=best_size(d,p,I['usdg_res'],I['net_res']); ind+=max(0,s-FEE)
    pending=list(liq)
    while pending:
        cand=[(best_size(d,p,ru2,rn2),d) for d in pending]
        (s,r,z),d=max(cand,key=lambda x:x[0][0])
        if s<=FEE: break
        o,_=exit_out(z,ru2,rn2); net_in=(z*k//10**18)*95//100
        ru2-=o; rn2+=net_in; tot_seq+=s-FEE; rep+=r
        rows.append({'borrower':d['borrower'],'repaid':r,'seized':z,'surplus_raw':s,'surplus_after_fee_raw':s-FEE})
        pending.remove(d)
    return {'drop_bp':drop_bp,'n_liquidatable':len(liq),'n_executed_positive':len(rows),'repaid_usdg_raw':rep,'sum_independent_after_fee_raw':ind,'sum_sequential_after_fee_raw':tot_seq,'rows':rows}
out=[]
for bp in [0,10,22,50,100,200,300,500,750,1000,1500,2000]:
    s=scenario(bp); out.append(s)
    print('drop %.2f%%: liq=%d exec=%d repaid=%.2f USDG ind=%.3f seq=%.3f'%(bp/100,s['n_liquidatable'],s['n_executed_positive'],s['repaid_usdg_raw']/1e6,s['sum_independent_after_fee_raw']/1e6,s['sum_sequential_after_fee_raw']/1e6))
json.dump({'inputs':I,'LIF_wad':LIF_wad,'note':'ANALYTIC model calibrated vs 38 fork-sim cases (<=1 raw unit); oracle drop is a synthetic stress, NOT a historical profit sample. Tax 95% assumed from fork cases.','scenarios':out},open('scenario_oracle_drop.json','w'),indent=1)
