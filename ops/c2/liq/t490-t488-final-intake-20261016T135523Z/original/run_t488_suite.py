from pathlib import Path
import contextlib,hashlib,http.client,io,json,re,socket,sys,tempfile,urllib.request,unittest
OUT=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t443-smoke-a-native-independent-20261016T100105Z/evidence-t488-20261016T133705Z')
ROOT=Path.cwd();sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'tests'))
(ROOT/'test-artifacts').mkdir(exist_ok=True);tempfile.tempdir=str(ROOT/'test-artifacts')
attempts=[]
def denied(*args,**kwargs):
 attempts.append({'api':'socket_or_http_connect','attempt':len(attempts)+1});raise RuntimeError('T488_EXTERNAL_NETWORK_DENIED')
def audit(event,args):
 if event=='socket.connect':
  attempts.append({'api':'sys_audit_socket.connect','attempt':len(attempts)+1});raise RuntimeError('T488_EXTERNAL_NETWORK_DENIED')
sys.addaudithook(audit)
for target,name in [(socket.socket,'connect'),(socket.socket,'connect_ex'),(socket.socket,'sendto'),(socket.socket,'sendall'),(socket,'create_connection'),(socket,'getaddrinfo'),(socket,'gethostbyname'),(urllib.request,'urlopen'),(http.client.HTTPConnection,'connect')]:
 try:setattr(target,name,denied)
 except Exception:pass
mods={'terminal15':['test_t472_cost_terminal'],'compat42':['test_t273_non_submitted_terminal','test_t436_append_entrypoint','test_t464_live_rpc42_replay'],'gas':['test_t238_authorized_fixes'],'localflock':['test_t488_local_flock_preflight']}
if len(sys.argv)!=2 or sys.argv[1] not in mods:raise SystemExit('usage: run_t488_suite.py GROUP')
group=sys.argv[1];loader=unittest.TestLoader();tests=[]
for name in mods[group]:tests.extend(loader.loadTestsFromName(name). _tests if False else [])
# loadTestsFromName returns nested suites; flatten without relying on private APIs.
def flatten(s):
 out=[]
 for x in s:
  out.extend(flatten(x) if isinstance(x,unittest.TestSuite) else [x])
 return out
cases=[]
for name in mods[group]:cases.extend(flatten(loader.loadTestsFromName(name)))
if group=='terminal15':cases=[c for c in cases if not c.id().endswith(('test_basefee_plus_0_6_percent_uses_actual_signer_transaction','test_basefee_above_actual_maxfee_and_cost_cap_fail'))]
if group=='gas':
 cases=[c for c in cases if c.id().endswith(('test_basefee_plus_0_6_percent_uses_actual_signer_transaction','test_basefee_above_actual_maxfee_and_cost_cap_fail'))] if len(cases)==17 else cases
suite=unittest.TestSuite(cases);buf=io.StringIO()
with contextlib.redirect_stdout(buf),contextlib.redirect_stderr(buf):result=unittest.TextTestRunner(stream=buf,verbosity=2).run(suite)
raw=buf.getvalue();safe=re.sub(r'0x[0-9a-fA-F]{130,}','<REDACTED_LONG_HEX>',raw)
ids=[c.id() for c in cases]
rec={'schema':'t488-test-run/v1','group':group,'cwd':str(ROOT),'command':'python3 '+str(OUT/'run_t488_suite.py')+' '+group,'test_count':len(ids),'test_ids':ids,'exit_status':0 if result.wasSuccessful() and not attempts else 1,'successful':result.wasSuccessful() and not attempts,'network_attempt_count':len(attempts),'network_attempts':attempts,'network_guard':'socket connect/connect_ex/sendto/sendall/create_connection/getaddrinfo/gethostbyname, urllib urlopen, HTTPConnection.connect patched to deny; sys audit denies socket.connect','long_hex_redacted_before_persist':bool(safe!=raw),'stderr_or_combined_log_sha256':hashlib.sha256(safe.encode()).hexdigest()}
name='T488-'+group.upper()+'-STDERR.txt';out=OUT/name
with out.open('x') as f:f.write(safe)
rec['stderr_path']=name;rec['stderr_sha256']=hashlib.sha256(out.read_bytes()).hexdigest();rec['stdout_path']='T488-'+group.upper()+'-STDOUT.txt'
with (OUT/rec['stdout_path']).open('x') as f:f.write(json.dumps(rec,ensure_ascii=False,indent=2,sort_keys=True)+'\n')
recpath=OUT/('T488-'+group.upper()+'-INDEX.json')
with recpath.open('x') as f:json.dump(rec,f,ensure_ascii=False,indent=2,sort_keys=True);f.write('\n')
print(json.dumps({'group':group,'tests':len(ids),'exit_status':rec['exit_status'],'network_attempt_count':len(attempts),'index':recpath.name,'stderr_sha256':rec['stderr_sha256']},sort_keys=True))
raise SystemExit(rec['exit_status'])
