from pathlib import Path
import contextlib, hashlib, http.client, io, json, re, socket, sys, tempfile, urllib.request, unittest
OUT=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t443-smoke-a-native-independent-20261016T100105Z/evidence-t488-20261016T133705Z')
ROOT=Path.cwd(); sys.path.insert(0,str(ROOT)); sys.path.insert(0,str(ROOT/'tests'))
(ROOT/'test-artifacts').mkdir(exist_ok=True); tempfile.tempdir=str(ROOT/'test-artifacts')
attempts=[]
def blocked(*args,**kwargs):
 attempts.append({'api':'blocked_socket_or_http','index':len(attempts)+1})
 raise RuntimeError('T488_EXTERNAL_NETWORK_DENIED')
class BlockedSocket:
 def __init__(self,*args,**kwargs): blocked(*args,**kwargs)
for target,name in [(socket,'socket'),(socket,'socketpair'),(socket,'create_connection'),(socket,'getaddrinfo'),(socket,'gethostbyname'),(socket,'gethostbyaddr'),(urllib.request,'urlopen'),(http.client.HTTPConnection,'connect'),(http.client.HTTPSConnection,'connect')]:
 try:setattr(target,name,blocked)
 except Exception:pass
def audit(event,args):
 if event.startswith('socket.'):
  if event in ('socket.connect','socket.getaddrinfo','socket.gethostbyname','socket.gethostbyaddr','socket.sendto'):
   attempts.append({'api':'sys_audit_'+event,'index':len(attempts)+1})
   raise RuntimeError('T488_EXTERNAL_NETWORK_DENIED')
try:sys.addaudithook(audit)
except Exception:pass
GROUPS={
 'terminal15':['test_t472_cost_terminal'],
 'fee2':['test_t472_cost_terminal'],
 'compat42':['test_t273_non_submitted_terminal','test_t436_append_entrypoint','test_t464_live_rpc42_replay'],
 'gas8':['test_t238_authorized_fixes'],
 'localflock':['test_t488_local_flock_preflight']
}
if len(sys.argv)!=2 or sys.argv[1] not in GROUPS: raise SystemExit('usage: run_t488_suite_v2.py GROUP')
group=sys.argv[1]; loader=unittest.TestLoader()
def flatten(s):
 r=[]
 for item in s:r.extend(flatten(item) if isinstance(item,unittest.TestSuite) else [item])
 return r
cases=[]
for name in GROUPS[group]:cases.extend(flatten(loader.loadTestsFromName(name)))
if group=='terminal15':cases=[c for c in cases if not c.id().endswith(('test_basefee_plus_0_6_percent_uses_actual_signer_transaction','test_basefee_above_actual_maxfee_and_cost_cap_fail'))]
elif group=='fee2':cases=[c for c in cases if c.id().endswith(('test_basefee_plus_0_6_percent_uses_actual_signer_transaction','test_basefee_above_actual_maxfee_and_cost_cap_fail'))]
elif group=='gas8' and len(cases)==17:cases=[c for c in cases if c.id().endswith(('test_basefee_plus_0_6_percent_uses_actual_signer_transaction','test_basefee_above_actual_maxfee_and_cost_cap_fail'))]
stdout=io.StringIO();stderr=io.StringIO()
with contextlib.redirect_stdout(stdout),contextlib.redirect_stderr(stderr):
 result=unittest.TextTestRunner(stream=stderr,verbosity=2).run(unittest.TestSuite(cases))
def redact(s):return re.sub(r'0x[0-9a-fA-F]{130,}','<REDACTED_LONG_HEX>',s)
out_text=redact(stdout.getvalue());err_text=redact(stderr.getvalue())
base='T488-'+group.upper()
for suffix,content in [('STDOUT.txt',out_text),('STDERR.txt',err_text)]:
 p=OUT/(base+'-'+suffix)
 with p.open('x',encoding='utf-8') as f:f.write(content)
ids=[c.id() for c in cases]
rec={'schema':'t488-test-run/v2','group':group,'cwd':str(ROOT),'command':'python3 '+str(OUT/'run_t488_suite_v2.py')+' '+group,'test_count':len(ids),'test_ids':ids,'exit_status':0 if result.wasSuccessful() and not attempts else 1,'successful':result.wasSuccessful() and not attempts,'network_attempt_count':len(attempts),'network_attempts':attempts,'network_guard':'socket/socketpair/create_connection/DNS/urllib/HTTP(S) patched to deny; Python socket audit denies network events','stdout_path':base+'-STDOUT.txt','stdout_sha256':hashlib.sha256(out_text.encode()).hexdigest(),'stderr_path':base+'-STDERR.txt','stderr_sha256':hashlib.sha256(err_text.encode()).hexdigest(),'long_hex_redacted_before_persist':(out_text!=stdout.getvalue() or err_text!=stderr.getvalue())}
idx=OUT/(base+'-INDEX.json')
with idx.open('x',encoding='utf-8') as f:json.dump(rec,f,ensure_ascii=False,indent=2,sort_keys=True);f.write('\n')
print(json.dumps({'group':group,'tests':len(ids),'exit_status':rec['exit_status'],'network_attempt_count':len(attempts),'index':idx.name},sort_keys=True))
raise SystemExit(rec['exit_status'])
