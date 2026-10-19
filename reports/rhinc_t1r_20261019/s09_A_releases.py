import sys; sys.path.insert(0,'.')
from t1r_util import *
REL='0x7a8f74C2585F84c781F951B7f2FF21337D5b630b'; JAR='0x2aC03e14Cfe755426DaAEe0a4994184Ce81482F8'
UNI='0xf177d86a28b520e3e396e4f3b96cd8e72d7dabd8'
TR='0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef'
E=json.load(open('events_raw.json'))
st={}
for n,sel in [('nonce','0xaffed0e0'),('threshold','0x42cde4e8'),('resource','0x...')]:
    pass
st['nonce']=int(ec(REL,'0xaffed0e0'),16)
st['threshold']=int(ec(REL,'0x42cde4e8'),16)
for n,s in [('RESOURCE','RESOURCE()'),('RESOURCE_RECIPIENT','RESOURCE_RECIPIENT()'),('L2_GATEWAY_ROUTER','L2_GATEWAY_ROUTER()'),('thresholdSetter','thresholdSetter()'),('owner','owner()'),('TOKEN_JAR','TOKEN_JAR()'),('L1_RESOURCE','L1_RESOURCE()')]:
    import subprocess; sel=subprocess.check_output(['cast','sig',s]).decode().strip()
    r=ecs(REL,sel); st[n]=None if r is None else '0x'+r[-40:]
st['jar_releaser']='0x'+ec(JAR,'0x02691bcb')[-40:]; st['jar_owner']='0x'+ec(JAR,'0x8da5cb5b')[-40:]
st['jar_native_balance']=int(call('eth_getBalance',[JAR,hex(FZ)]),16)
print(st,flush=True)
rels=[]
for l in E['rel']:
    h=l['transactionHash']
    rc=call('eth_getTransactionReceipt',[h],'rel_receipt'); tx=call('eth_getTransactionByHash',[h],'rel_tx')
    d=l['data'][2:]
    # data: dynamic array of addresses: offset, len, items  (Released(uint256 indexed nonce,address indexed recipient,Currency[] assets))
    off=int(d[0:64],16)*2; n=int(d[off:off+64],16); assets=['0x'+d[off+64+i*64+24:off+64+(i+1)*64] for i in range(n)]
    logs=rc['logs']; jar_out=[g for g in logs if g['topics'][0]==TR and g['topics'][1][-40:]==JAR.lower()[2:]]
    uni_paid=[int(g['data'],16) for g in logs if g['address'].lower()==UNI and g['topics'][0]==TR and g['topics'][2][-40:]==REL.lower()[2:]]
    rels.append({'tx':h,'block':int(l['blockNumber'],16),'tx_index':int(l['transactionIndex'],16),'nonce':int(l['topics'][1],16),'recipient':'0x'+l['topics'][2][-40:],
      'from':tx['from'],'to':tx['to'],'n_assets':n,'assets':assets,'status':rc['status'],'gasUsed':int(rc['gasUsed'],16),'effectiveGasPrice':int(rc['effectiveGasPrice'],16),
      'fee_wei':int(rc['gasUsed'],16)*int(rc['effectiveGasPrice'],16),'tx_value':int(tx['value'],16),'uni_paid_raw':uni_paid,'jar_transfers_out':[(g['address'],int(g['data'],16)) for g in jar_out],'n_logs':len(logs)})
json.dump({'state':st,'releases':rels,'requests':count()},open('A_releases.json','w'),indent=1)
print(len(rels),count())
