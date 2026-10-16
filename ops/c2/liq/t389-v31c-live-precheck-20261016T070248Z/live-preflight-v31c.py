from pathlib import Path
import os,json,hashlib,subprocess,time,urllib.request,stat,re
b=Path('/home/ubuntu/ohio_research/g31c-20261016T070248Z')
for p in b.iterdir():
 if p.is_dir() and not p.is_symlink():os.chmod(p,0o700)
for p in (b/'bin').iterdir():os.chmod(p,0o700)
for p in (b/'config').iterdir():os.chmod(p,0o600)
sha=lambda p:hashlib.file_digest(p.open('rb'),'sha256').hexdigest()
out={'base':str(b),'base_bytes':len(str(b).encode()),'checked_utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),'mode':'PRECHECK_ONLY_NOT_STARTED','package_checks':[]}
for line in (b/'SHA256SUMS').read_text().splitlines():
 h,rel=line.split(None,1);p=b/rel.strip();out['package_checks'].append({'path':rel.strip(),'sha256':sha(p),'match':sha(p)==h})
out['sums_sha256']=sha(b/'SHA256SUMS');out['universe_sha256']=sha(b/'config/universe.json');out['evidence_sha256']=sha(b/'config/evidence.jsonl');out['layout_sha256']=sha(b/'config/layouts.json');out['active_conf_sha256']=sha(b/'config/live-shadow.conf');out['modes']={str(p):oct(p.stat().st_mode&0o777) for p in [b,b/'bin',b/'config',b/'runs',b/'logs',b/'preflight']};out['ordinary_nonsymlink']=all(p.is_file() and not p.is_symlink() for p in [b/'config/universe.json',b/'config/evidence.jsonl',b/'bin/g2-live-shadow']);wd=b/'runs/20261016T070248Z';out['uds_bytes']=len(str(wd/'nodestate/uds/budget.sock').encode());out['run_directory_exists']=wd.exists()
for label,cmd in [('arch',['uname','-m']),('file',['file',str(b/'bin/g2-live-shadow')]),('memory',['free','-m']),('disk',['df','-h',str(b)]),('uptime',['uptime']),('relay_connections',['ss','-Htn','state','established','( dport = :9642 )']),('newhead_connections',['ss','-Htn','state','established','( dport = :8548 )']),('r4_safe_pid',['ps','-p','1665321','-o','pid=,stat=,comm=,pcpu=,rss=,etime='])]:
 p=subprocess.run(cmd,capture_output=True,text=True);out[label]={'returncode':p.returncode,'stdout':p.stdout,'stderr':p.stderr}
ledger=Path('/home/ubuntu/ohio_research/g2_live_shadow/host-ledger');out['shared_ledger_exists']=ledger.is_dir();out['shared_ledger_mode']=oct(ledger.stat().st_mode&0o777) if ledger.exists() else None;out['shared_ledger_summary']={}
for name in ['host-connect.jsonl','host-connect-nodews-8548.jsonl']:
 p=ledger/name;rows=[]
 if p.is_file():
  for line in p.read_text().splitlines():
   try:rows.append(json.loads(line))
   except Exception:rows.append({'parse_error':True})
 out['shared_ledger_summary'][name]={'rows':len(rows),'parse_errors':sum(bool(x.get('parse_error')) for x in rows),'permanent_rows':[x for x in rows if x.get('event')=='permanent_stop' or x.get('kind')=='permanent_stop' or x.get('permanent_stop') is True],'last_public_rows':rows[-3:]}
headers={'Content-Type':'application/json'};req=[{'jsonrpc':'2.0','id':1,'method':'eth_chainId','params':[]},{'jsonrpc':'2.0','id':2,'method':'eth_syncing','params':[]},{'jsonrpc':'2.0','id':3,'method':'eth_getBlockByNumber','params':['latest',False]}];rawreq=json.dumps(req,separators=(',',':')).encode();t=time.monotonic();opener=urllib.request.build_opener(urllib.request.ProxyHandler({}));raw=opener.open(urllib.request.Request('http://172.31.20.134:8547',data=rawreq,headers=headers),timeout=5).read(1048577);rtt=(time.monotonic()-t)*1000;assert len(raw)<=1048576;res=json.loads(raw);out['health_batch_rtt_ms']=rtt;out['health_batch_ids']=sorted(x.get('id') for x in res);mp={x.get('id'):x for x in res};out['chain_id']=mp[1].get('result');out['syncing']=mp[2].get('result');head=mp[3].get('result') or {};out['head_number']=head.get('number');out['head_hash']=head.get('hash');out['head_age_seconds']=time.time()-int(head['timestamp'],16)
for n,data in [('health-request.json',rawreq),('health-response.json',raw)]: (b/'preflight'/n).open('xb').write(data)
cmd=['strace','-f','-e','trace=network,openat','-o',str(b/'preflight/help-strace.txt'),str(b/'bin/g2-live-shadow'),'--help'];p=subprocess.run(cmd,capture_output=True,text=True,env={'PATH':'/usr/bin:/bin'},timeout=15);(b/'preflight/help.stdout').open('x').write(p.stdout);(b/'preflight/help.stderr').open('x').write(p.stderr);trace=(b/'preflight/help-strace.txt').read_text();out['help_returncode']=p.returncode;out['help_output_sha256']=sha(b/'preflight/help.stdout');out['strace_scope']='actual ARM --help only; no runtime/feed started';out['network_connect_lines']=[x for x in trace.splitlines() if 'connect(' in x or 'sendto(' in x];out['key_file_open_hits']=[x for x in trace.splitlines() if 'openat(' in x and any(y in x.lower() for y in ['probe_key','/secrets/','keystore'])];out['key_content_read']=False;out['submit_observed']=0;out['runtime_submit_count']='NOT_RUNNING';out['layout_check']='PENDING_T388_INDEPENDENT_OHIO';out['ws_probe_performed']=False;out['installed_only_not_started']=True
(b/'preflight/precheck.json').open('x').write(json.dumps(out,indent=2)+chr(10));print(json.dumps(out,separators=(',',':')))
