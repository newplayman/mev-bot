from pathlib import Path
import contextlib,hashlib,http.client,io,json,re,socket,sys,tempfile,urllib.request,unittest
OUT=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t443-smoke-a-native-independent-20261016T100105Z/evidence-t488-20261016T133705Z')
ROOT=Path.cwd();sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'tests'));tempfile.tempdir=str(ROOT/'test-artifacts')
attempts=[]
def blocked(*args,**kwargs):attempts.append({'api':'blocked_network','index':len(attempts)+1});raise RuntimeError('T488_EXTERNAL_NETWORK_DENIED')
for target,name in [(socket,'socket'),(socket,'socketpair'),(socket,'create_connection'),(socket,'getaddrinfo'),(socket,'gethostbyname'),(urllib.request,'urlopen'),(http.client.HTTPConnection,'connect'),(http.client.HTTPSConnection,'connect')]:
 try:setattr(target,name,blocked)
 except Exception:pass
def audit(event,args):
 if event in ('socket.connect','socket.sendto','socket.getaddrinfo','socket.gethostbyname'):attempts.append({'api':'sys.audit.'+event,'index':len(attempts)+1});raise RuntimeError('T488_EXTERNAL_NETWORK_DENIED')
sys.addaudithook(audit)
import test_t488_local_flock_preflight_v3 as probe
suite=unittest.defaultTestLoader.loadTestsFromModule(probe);stdout_buf=io.StringIO();stderr_buf=io.StringIO()
with contextlib.redirect_stdout(stdout_buf),contextlib.redirect_stderr(stderr_buf):result=unittest.TextTestRunner(stream=stderr_buf,verbosity=2).run(suite)
def redact(s):return re.sub(r'0x[0-9a-fA-F]{130,}','<REDACTED_LONG_HEX>',s)
stdout=redact(stdout_buf.getvalue());stderr=redact(stderr_buf.getvalue());prefix='T488-LOCALFLOCK-V3'
for suff,body in [('STDOUT.txt',stdout),('STDERR.txt',stderr)]:
 with (OUT/(prefix+'-'+suff)).open('x',encoding='utf-8') as f:f.write(body)
cls=probe.T488PreflightLocalFlockTests;ids=[cls(name).id() for name in unittest.defaultTestLoader.getTestCaseNames(cls)]
rec={'schema':'t488-localflock-test-run/v2','command':'python3 '+str(OUT/'run_t488_localflock_v3.py'),'cwd':str(ROOT),'test_ids':ids,'test_count':len(ids),'exit_status':0 if result.wasSuccessful() and not attempts else 1,'network_attempts':attempts,'network_attempt_count':len(attempts),'stdout_path':prefix+'-STDOUT.txt','stdout_sha256':hashlib.sha256(stdout.encode()).hexdigest(),'stderr_path':prefix+'-STDERR.txt','stderr_sha256':hashlib.sha256(stderr.encode()).hexdigest(),'long_hex_redacted_before_persist':stdout!=stdout_buf.getvalue() or stderr!=stderr_buf.getvalue()}
with (OUT/(prefix+'-INDEX.json')).open('x',encoding='utf-8') as f:json.dump(rec,f,ensure_ascii=False,indent=2,sort_keys=True);f.write('\n')
print(json.dumps({'tests':len(ids),'exit_status':rec['exit_status'],'network_attempt_count':len(attempts),'index':prefix+'-INDEX.json'},sort_keys=True));raise SystemExit(rec['exit_status'])
