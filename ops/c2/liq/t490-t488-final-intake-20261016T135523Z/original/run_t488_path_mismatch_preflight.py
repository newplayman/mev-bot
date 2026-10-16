from pathlib import Path
import contextlib,hashlib,http.client,io,json,re,socket,sys,tempfile,urllib.request,unittest
OUT=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t443-smoke-a-native-independent-20261016T100105Z/evidence-t488-20261016T133705Z');ROOT=Path.cwd();sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'tests'));tempfile.tempdir=str(ROOT/'test-artifacts');attempts=[]
def block(*args,**kwargs):attempts.append('blocked');raise RuntimeError('T488_EXTERNAL_NETWORK_DENIED')
for t,n in [(socket,'socket'),(socket,'socketpair'),(socket,'create_connection'),(socket,'getaddrinfo'),(socket,'gethostbyname'),(urllib.request,'urlopen'),(http.client.HTTPConnection,'connect'),(http.client.HTTPSConnection,'connect')]:
 try:setattr(t,n,block)
 except Exception:pass
def audit(event,args):
 if event in ('socket.connect','socket.sendto','socket.getaddrinfo','socket.gethostbyname'):attempts.append(event);raise RuntimeError('T488_EXTERNAL_NETWORK_DENIED')
sys.addaudithook(audit);import test_t488_path_mismatch_preflight as probe;out=io.StringIO();err=io.StringIO()
with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):result=unittest.TextTestRunner(stream=err,verbosity=2).run(unittest.defaultTestLoader.loadTestsFromModule(probe))
def red(s):return re.sub(r'0x[0-9a-fA-F]{130,}','<REDACTED_LONG_HEX>',s)
stdout=red(out.getvalue());stderr=red(err.getvalue());prefix='T488-PATH-MISMATCH'
for n,v in [('STDOUT.txt',stdout),('STDERR.txt',stderr)]:
 with (OUT/(prefix+'-'+n)).open('x') as f:f.write(v)
cls=probe.T488WrongPathPreflight;ids=[cls(n).id() for n in unittest.defaultTestLoader.getTestCaseNames(cls)]
idx={'schema':'t488-test-run/v1','command':'python3 '+str(OUT/'run_t488_path_mismatch_preflight.py'),'cwd':str(ROOT),'test_count':len(ids),'test_ids':ids,'exit_status':0 if result.wasSuccessful() and not attempts else 1,'network_attempt_count':len(attempts),'network_attempts':attempts,'socket_blocked':True,'stdout_path':prefix+'-STDOUT.txt','stdout_sha256':hashlib.sha256(stdout.encode()).hexdigest(),'stderr_path':prefix+'-STDERR.txt','stderr_sha256':hashlib.sha256(stderr.encode()).hexdigest()}
with (OUT/(prefix+'-INDEX.json')).open('x') as f:json.dump(idx,f,ensure_ascii=False,indent=2,sort_keys=True);f.write('\n')
print(json.dumps({'tests':len(ids),'exit_status':idx['exit_status'],'network_attempt_count':len(attempts),'index':prefix+'-INDEX.json'},sort_keys=True));raise SystemExit(idx['exit_status'])
