import pathlib,subprocess,json,datetime,urllib.request,time,sys
r=pathlib.Path('/data2/liq-t420-smoke-bootstrap-20261016T085140Z');url='http://127.0.0.1:8547'
def health():
 result={}
 for i,(method,params) in enumerate([('eth_chainId',[]),('eth_syncing',[]),('eth_getBlockByNumber',['latest',False])]):
  q=urllib.request.Request(url,data=json.dumps({'jsonrpc':'2.0','id':i,'method':method,'params':params}).encode(),headers={'Content-Type':'application/json','User-Agent':'c2-liq-t420-bootstrap-readonly/1.0'})
  with urllib.request.urlopen(q,timeout=10) as f:d=json.load(f)
  result[method]=d['result'];time.sleep(.5)
 age=time.time()-int(result['eth_getBlockByNumber']['timestamp'],16)
 return result,age
h,age=health();(r/'health-before.json').write_text(json.dumps({'values':h,'age_seconds':age,'actual_endpoint':url,'transport':'AMD direct loopback, no Mac tunnel','original_collector_source_label_is_historical':True},indent=2))
if int(h['eth_chainId'],16)!=4663 or h['eth_syncing'] is not False or age>30:raise SystemExit('HEALTH_NOT_READY_NO_COLLECTION')
for label,extra in [('collect',['--day','2026-10-16']),('syncing',['--with-syncing']),('assemble',[])]:
 phase='assemble' if label=='assemble' else 'collect'
 cmd=[sys.executable,str(r/'collect_bootstrap_inputs.py'),phase,'--out',str(r/'capture'),'--url',url,'--frozen',str(r/'package'),*extra]
 with (r/(label+'.stdout')).open('xb') as a,(r/(label+'.stderr')).open('xb') as b:p=subprocess.run(cmd,stdout=a,stderr=b)
 (r/(label+'.exit')).write_text(str(p.returncode)+'
')
 if p.returncode:raise SystemExit(p.returncode)
h,age=health();(r/'health-after.json').write_text(json.dumps({'values':h,'age_seconds':age},indent=2))
print('BOOTSTRAP_PHASES_COMPLETE',flush=True)
