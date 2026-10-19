import sys,json; sys.path.insert(0,'.')
from t1r_util import *
TR='0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef'
USDG='0x5fc5360d0400a0fd4f2af552add042d716f1d168'; WETH='0x0bd7d308f8e1639fab988df18a8011f41eacad73'
Q=[json.loads(l) for l in open('liquidations_scored.jsonl')]
out=[]
for q in Q:
    rc=call('eth_getTransactionReceipt',[q['tx']],'bwin_rc'); tx=call('eth_getTransactionByHash',[q['tx']],'bwin_tx')
    S={q['caller'].lower(),tx['from'].lower(),(tx['to'] or '').lower()}
    net={}
    for g in rc['logs']:
        if len(g['topics'])==3 and g['topics'][0]==TR and len(g['data'])>2:
            a='0x'+g['topics'][1][-40:]; b='0x'+g['topics'][2][-40:]; v=int(g['data'],16); t=g['address'].lower()
            if b in S: net[t]=net.get(t,0)+v
            if a in S: net[t]=net.get(t,0)-v
    usdg=net.get(USDG,0); weth=net.get(WETH,0)
    out.append({'tx':q['tx'],'day':q['day'],'market':q['market'],'caller':q['caller'],'tx_index':int(rc['transactionIndex'],16),'gasUsed':int(rc['gasUsed'],16),'fee_eth':int(rc['gasUsed'],16)*int(rc['effectiveGasPrice'],16)/1e18,
      'repaid':q['repaid_assets'],'gross_oracle':q['gross_incentive_loan_units'],'S_net_usdg_raw':usdg,'S_net_weth_raw':weth,'S_net_other_tokens':len([k for k in net if k not in(USDG,WETH) and net[k]])})
json.dump(out,open('B_winners_realized.json','w'),indent=1)
n=sum(1 for o in out if o['S_net_usdg_raw']>0); print(len(out),'with positive S-net USDG',n,count())
