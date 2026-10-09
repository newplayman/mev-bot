import json,time,datetime,urllib.request,hashlib
AA=['0x9F983115741D0F7F2EAE07831415057AD3de34d2','0xD08d519D6e91575C4e7AE1e49bd54da369521c0e','0xecE51FE8f29a514441fB5D414faD449482eAA3c1']
rows=[]
for i,a in enumerate(AA):
 if i:time.sleep(4.2)
 u='https://eth.blockscout.com/api/v2/addresses/'+a+'/logs';req=urllib.request.Request(u,headers={'User-Agent':'Mozilla/5.0 g006-readonly-research'})
 with urllib.request.urlopen(req,timeout=20) as r: body=r.read(); rows.append({'address':a,'url':u,'status':r.status,'body':json.loads(body)})
out={'utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'source':'Blockscout v2 address logs','results':rows}
p='/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g006/event_logs.json';json.dump(out,open(p,'w'),indent=2)
for x in rows:print(x['address'],'items',len(x['body'].get('items',[])),'next',x['body'].get('next_page_params'),'events',[(z.get('block_timestamp'),(z.get('decoded') or {}).get('method_call')) for z in x['body'].get('items',[])])
print('sha256',hashlib.sha256(open(p,'rb').read()).hexdigest())
