import sys, random; sys.path.insert(0,'.')
from t1r_util import *
TR='0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef'
L=json.load(open('logs_misc.json'))['fills']
random.seed(20261019)
N=int(sys.argv[1]) if len(sys.argv)>1 else 400
sample=random.sample(L,N)
out=[]
for l in sample:
    h=l['transactionHash']
    rc=call('eth_getTransactionReceipt',[h],'fill_receipt'); tx=call('eth_getTransactionByHash',[h],'fill_tx')
    filler='0x'+l['topics'][2][-40:]; swapper='0x'+l['topics'][3][-40:]
    S={filler, tx['from'].lower(), (tx['to'] or '').lower()}
    net={}; ntr=0
    for g in rc['logs']:
        if len(g['topics'])==3 and g['topics'][0]==TR and len(g['data'])>2:
            a='0x'+g['topics'][1][-40:]; b='0x'+g['topics'][2][-40:]; v=int(g['data'],16); ntr+=1
            if b in S: net[g['address']]=net.get(g['address'],0)+v
            if a in S: net[g['address']]=net.get(g['address'],0)-v
    out.append({'tx':h,'block':int(l['blockNumber'],16),'tx_index':int(l['transactionIndex'],16),'order_hash':l['topics'][1],'filler':filler,'swapper':swapper,'tx_from':tx['from'],'tx_to':tx['to'],
      'gasUsed':int(rc['gasUsed'],16),'fee_wei':int(rc['gasUsed'],16)*int(rc['effectiveGasPrice'],16),'status':rc['status'],'tx_value':int(tx['value'],16),'n_transfers':ntr,'net_S':{k:str(v) for k,v in net.items() if v},'S':sorted(S)})
json.dump(out,open('fills_sample.json','w'))
print(len(out),count())
