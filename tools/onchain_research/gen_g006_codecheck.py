#!/usr/bin/env python3
import json,time,datetime,urllib.request,hashlib,sys
ENDPOINT='https://eth.drpc.org'; BLOCK=hex(int(sys.argv[1])) if len(sys.argv)>1 else hex(26154311)
ADDRS=['0x9F983115741D0F7F2EAE07831415057AD3de34d2','0xD08d519D6e91575C4e7AE1e49bd54da369521c0e','0xecE51FE8f29a514441fB5D414faD449482eAA3c1','0x9B4655239E91dc9E1f7599bB88FBA41B4542de5B','0xcC319eF091BC520cf6835565826212024B2D25EC']
def post(req):
 q=urllib.request.Request(ENDPOINT,data=json.dumps(req).encode(),headers={'Content-Type':'application/json','User-Agent':'Mozilla/5.0 g006-readonly-research'})
 with urllib.request.urlopen(q,timeout=20) as r:return json.loads(r.read())
start=datetime.datetime.now(datetime.timezone.utc).isoformat();out=[]
for i,a in enumerate(ADDRS):
 if i:time.sleep(4.2)
 req={'jsonrpc':'2.0','id':i+1,'method':'eth_getCode','params':[a,BLOCK]};resp=post(req);code=resp.get('result','0x');
 out.append({'address':a,'request':req,'response':resp,'code_bytes':(len(code)-2)//2,'sha256_code':hashlib.sha256(bytes.fromhex(code[2:])).hexdigest() if code else None,'embedded_eip1167_target':('0x'+code[code.lower().find('363d3d373d3d3d363d73')+len('363d3d373d3d3d363d73'):code.lower().find('363d3d373d3d3d363d73')+len('363d3d373d3d3d363d73')+40] if '363d3d373d3d3d363d73' in code.lower() else None)})
obj={'utc_start':start,'utc_end':datetime.datetime.now(datetime.timezone.utc).isoformat(),'chain_id':1,'endpoint':ENDPOINT,'block_number':int(BLOCK,16),'block_tag':BLOCK,'results':out};p=sys.argv[2] if len(sys.argv)>2 else '/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g006/codecheck_1039.json';json.dump(obj,open(p,'w'),indent=2)
print(p)
for x in out:print(x['address'],x['code_bytes'],x['embedded_eip1167_target'],x['sha256_code'])
print('file sha256',hashlib.sha256(open(p,'rb').read()).hexdigest())
