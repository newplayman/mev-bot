import ast, concurrent.futures, contextlib, hashlib, importlib.util, io, json, os, pathlib, socket, stat, sys, tarfile, tempfile, unittest, uuid
from unittest import mock
BASE=pathlib.Path(__file__).parent
RUN=BASE/'test-runs'/('run-'+uuid.uuid4().hex); RUN.mkdir(parents=True,exist_ok=False)
def load(n):
 s=importlib.util.spec_from_file_location(n,BASE/(n+'.py')); m=importlib.util.module_from_spec(s); s.loader.exec_module(m); return m
boot=load('bootstrap_first_init'); stage=load('stage_payload'); trans=load('transport_stdin')
COLLECTOR=pathlib.Path.cwd()/'ops/c2/liq/t621-collector-eof-only-native-review-intake-20261016T213631Z/originals/scripts/collector_t618.py'
spec=importlib.util.spec_from_file_location('collector_t618',COLLECTOR); collector=importlib.util.module_from_spec(spec); spec.loader.exec_module(collector)
GOOD={'observed_utc':'2026-10-17T00:00:00+00:00','scopes':[{'unit':u,'rc':0,'stdout':'LoadState=not-found\nActiveState=inactive\nSubState=dead\n','stderr':''} for u in boot.SCOPES],'pids':[{'pid':p,'rc':1,'stdout':'','stderr':''} for p in boot.PIDS]}
OLD={'sha256':boot.ACCOUNTING_SHA,'counters':dict(boot.COUNTERS),'bytes':3695897}
# Independent full expected argv literals; deliberately not assembled from production constants.
EXPECTED_CALLS=[
 ['systemctl','--user','show','t578-fixed20-final-calldata-ethcall-20261016T190438Z.scope','--no-pager','--property=LoadState,ActiveState,SubState'],
 ['systemctl','--user','show','t569-fixed20-sim-start-path-only-20261016T184234Z-v3.scope','--no-pager','--property=LoadState,ActiveState,SubState'],
 ['ps','-p','1985455','-o','pid='],['ps','-p','1856303','-o','pid=']]
REMOTE=trans.REMOTE_SOURCE
def remote_at(dest):
 code=REMOTE.replace('D="/data2/liq-t622-prepared-20261016T213730Z"',f'D={str(dest).__repr__()}')
 parent=str(pathlib.Path(dest).parent)
 return code.replace('os.path.islink("/data2")',f'os.path.islink({parent!r})').replace('os.path.isdir("/data2")',f'os.path.isdir({parent!r})')
NET={'attempts':0,'listeners':0}
def blocked(*a,**k): NET['attempts']+=1; raise AssertionError('network API blocked')
def execute_remote(code,data):
 class S: buffer=io.BytesIO(data)
 o=io.StringIO()
 with mock.patch.object(sys,'stdin',S()),contextlib.redirect_stdout(o): exec(code,{'__name__':'__main__'})
 return o.getvalue()
def mk_tar(path,mutate=None,duplicate=False):
 src=BASE/'transport-package.tar'
 with tarfile.open(src,'r:') as tf: rows=[(m.name,tf.extractfile(m).read()) for m in tf.getmembers()]
 if mutate: rows=[(n,(b[:-1]+bytes([b[-1]^1]) if n==mutate else b)) for n,b in rows]
 if duplicate: rows.append(rows[0])
 with tarfile.open(path,'w',format=tarfile.USTAR_FORMAT) as tf:
  for n,b in rows:
   x=tarfile.TarInfo(n); x.size=len(b); x.mode=0o600; x.uid=x.gid=0; x.uname=x.gname=''; x.mtime=0; tf.addfile(x,io.BytesIO(b))
 return path.read_bytes()
class T624(unittest.TestCase):
 def setUp(self): self.d=RUN/self._testMethodName; self.d.mkdir(parents=True,exist_ok=False); self.root=self.d/'scope'; self.legacy=self.d/'legacy'; self.legacy.write_bytes(b'fixture\n')
 def patch_prod(self,facts,legacy=None):
  from contextlib import ExitStack
  st=ExitStack(); st.enter_context(mock.patch.object(boot,'DATA2',self.d)); st.enter_context(mock.patch.object(boot,'ROOT',self.root)); st.enter_context(mock.patch.object(boot,'LEGACY',self.legacy)); st.enter_context(mock.patch.object(boot,'known_facts',side_effect=facts)); st.enter_context(mock.patch.object(boot,'legacy_check',side_effect=legacy or [OLD,OLD])); return st
 def test_lock_fresh_probe_then_proof_genesis_collector(self):
  seen={'n':0}
  def probe():
   seen['n']+=1
   if seen['n']==1: self.assertFalse((self.root/'carry.lock').exists()); return GOOD
   self.assertTrue((self.root/'carry.lock').exists())
   import fcntl
   fd=os.open(self.root/'carry.lock',os.O_RDWR)
   try:
    with self.assertRaises(BlockingIOError): fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
   finally: os.close(fd)
   locked=json.loads(json.dumps(GOOD)); locked['observed_utc']='2026-10-17T00:00:01+00:00'; return locked
  with self.patch_prod(probe): result=boot.prepare()
  obs=json.loads((self.root/'init-observations.json').read_bytes()); proof=json.loads((self.root/'proofs/t578-scope-inactive.json').read_bytes())
  self.assertEqual(seen['n'],2); self.assertEqual(obs['locked']['facts']['observed_utc'],'2026-10-17T00:00:01+00:00'); self.assertEqual(obs['locked']['facts']['scopes'],GOOD['scopes']); self.assertGreaterEqual(len(obs['lock_acquired_utc']),20)
  self.assertEqual(proof['observation_phase'],'fresh_queries_taken_while_carry_lock_exclusive'); self.assertEqual(proof['observed_utc'],'2026-10-17T00:00:01+00:00'); self.assertEqual(proof['scope_evidence'],GOOD['scopes']); self.assertEqual(proof['pid_evidence'],GOOD['pids']); self.assertEqual(collector.read_carry(self.root/'carry.jsonl')['counters'],boot.COUNTERS); self.assertIn('genesis_row_sha256',result)
 def test_lock_in_active_scope_preserves_observation_no_proof_genesis(self):
  bad=json.loads(json.dumps(GOOD)); bad['scopes'][0]['stdout']='LoadState=loaded\nActiveState=active\nSubState=running\n'
  with self.patch_prod([GOOD,bad]):
   with self.assertRaisesRegex(RuntimeError,'known_scope_not_closed'): boot.prepare()
  self.assertTrue((self.root/'carry.lock').exists()); self.assertTrue((self.root/'init-observations.json').exists()); self.assertFalse((self.root/'proofs').exists()); self.assertFalse((self.root/'carry.jsonl').exists()); self.assertEqual(json.loads((self.root/'init-observations.json').read_bytes())['locked']['facts']['scopes'],bad['scopes'])
 def test_lock_in_live_pid_preserves_observation_no_proof_genesis(self):
  bad=json.loads(json.dumps(GOOD)); bad['pids'][1].update(rc=0,stdout='1856303\n')
  with self.patch_prod([GOOD,bad]):
   with self.assertRaisesRegex(RuntimeError,'known_pid'): boot.prepare()
  self.assertTrue((self.root/'carry.lock').exists()); self.assertFalse((self.root/'proofs').exists()); self.assertFalse((self.root/'carry.jsonl').exists()); self.assertEqual(json.loads((self.root/'init-observations.json').read_bytes())['locked']['facts']['pids'],bad['pids'])
 def test_lock_in_legacy_advance_preserves_observation_no_proof_genesis(self):
  advanced={'sha256':'f'*64,'counters':dict(boot.COUNTERS),'bytes':1}
  with self.patch_prod([GOOD,GOOD],[OLD,advanced]):
   with self.assertRaisesRegex(RuntimeError,'legacy_changed_under_lock'): boot.prepare()
  o=json.loads((self.root/'init-observations.json').read_bytes()); self.assertEqual(o['locked']['legacy'],advanced); self.assertFalse((self.root/'proofs').exists()); self.assertFalse((self.root/'carry.jsonl').exists())
 def test_lock_in_legacy_read_failure_preserves_failure(self):
  calls={'n':0}
  def err(path):
   calls['n']+=1
   if calls['n']==1: return OLD
   raise RuntimeError('legacy_sha_or_eof_advanced')
  with self.patch_prod([GOOD,GOOD],err):
   with self.assertRaisesRegex(RuntimeError,'legacy_changed_under_lock'): boot.prepare()
  o=json.loads((self.root/'init-observations.json').read_bytes()); self.assertIn('advanced',o['locked']['legacy_error']); self.assertFalse((self.root/'proofs').exists())
 def test_fixed_systemctl_ps_argv_mocked(self):
  seen=[]
  class R: returncode=0; stdout='LoadState=not-found\nActiveState=inactive\nSubState=dead\n'; stderr=''
  def run(argv,**kw): seen.append(list(argv)); return R()
  with mock.patch.object(boot.subprocess,'run',run): f=boot.known_facts()
  self.assertEqual(seen,EXPECTED_CALLS); self.assertTrue(f['observed_utc'])
 def test_actual_cli_user_manager_active_counterexample_refuses(self):
  system_result={'rc':0,'stdout':'LoadState=not-found\nActiveState=inactive\nSubState=dead\n'}
  user_result={'rc':0,'stdout':'LoadState=loaded\nActiveState=active\nSubState=running\n'}
  seen=[]
  class R:
   def __init__(self,rc,stdout,stderr=''): self.returncode=rc; self.stdout=stdout; self.stderr=stderr
  def run(argv,**kw):
   seen.append(list(argv))
   if argv[0]=='systemctl': return R(**(user_result if '--user' in argv else system_result))
   return R(1,'','')
  with mock.patch.object(boot,'DATA2',self.d),mock.patch.object(boot,'ROOT',self.root),mock.patch.object(boot,'LEGACY',self.legacy),mock.patch.object(boot,'legacy_check',return_value=OLD),mock.patch.object(boot.subprocess,'run',run),mock.patch.object(sys,'argv',['bootstrap_first_init.py','--prepare-first-init']),contextlib.redirect_stderr(io.StringIO()):
   self.assertEqual(boot.main(),2)
  self.assertEqual(system_result['stdout'],'LoadState=not-found\nActiveState=inactive\nSubState=dead\n'); self.assertEqual(user_result['stdout'],'LoadState=loaded\nActiveState=active\nSubState=running\n')
  self.assertEqual(seen,EXPECTED_CALLS); self.assertFalse(self.root.exists()); self.assertFalse((self.root/'proofs/t578-scope-inactive.json').exists()); self.assertFalse((self.root/'carry.jsonl').exists())
 def test_lock_in_user_manager_active_counterexample_refuses(self):
  system_result='LoadState=not-found\nActiveState=inactive\nSubState=dead\n'; user_inactive=system_result; user_active='LoadState=loaded\nActiveState=active\nSubState=running\n'; seen=[]; scoped=0
  class R:
   def __init__(self,rc,stdout,stderr=''): self.returncode=rc; self.stdout=stdout; self.stderr=stderr
  def run(argv,**kw):
   nonlocal scoped
   seen.append(list(argv))
   if argv[0]=='systemctl':
    user='--user' in argv; state=(user_inactive if scoped<2 else user_active) if user else system_result
    if user: scoped+=1
    return R(0,state)
   return R(1,'','')
  with mock.patch.object(boot,'DATA2',self.d),mock.patch.object(boot,'ROOT',self.root),mock.patch.object(boot,'LEGACY',self.legacy),mock.patch.object(boot,'legacy_check',side_effect=[OLD,OLD]),mock.patch.object(boot.subprocess,'run',run),mock.patch.object(sys,'argv',['bootstrap_first_init.py','--prepare-first-init']),contextlib.redirect_stderr(io.StringIO()):
   self.assertEqual(boot.main(),2)
  self.assertEqual(seen,EXPECTED_CALLS+EXPECTED_CALLS); obs=json.loads((self.root/'init-observations.json').read_bytes()); self.assertEqual(obs['locked']['facts']['scopes'][0]['stdout'],user_active); self.assertEqual(obs['locked']['facts']['scopes'][0]['rc'],0); self.assertEqual([x['rc'] for x in obs['locked']['facts']['pids']],[1,1]); self.assertFalse((self.root/'proofs').exists()); self.assertFalse((self.root/'carry.jsonl').exists())
 def test_production_cli_uses_fixed_paths_and_rejects_fixture_options(self):
  with self.patch_prod([GOOD,GOOD]),mock.patch.object(sys,'argv',['bootstrap_first_init.py','--prepare-first-init']): self.assertEqual(boot.main(),0)
  self.assertTrue((self.root/'proofs/t578-scope-inactive.json').is_file())
  err=io.StringIO()
  with mock.patch.object(sys,'argv',['bootstrap_first_init.py','--prepare-first-init','--facts','fixture']),contextlib.redirect_stderr(err):
   with self.assertRaises(SystemExit) as x: boot.main()
  self.assertEqual(x.exception.code,2)
 def test_no_provider_or_fake_values_in_production_signature(self):
  self.assertEqual(list(__import__('inspect').signature(boot.prepare).parameters),[]); self.assertEqual(list(__import__('inspect').signature(boot.known_facts).parameters),[])
 def test_stage_path_and_members_remain_29(self):
  dest=self.d/'staged'; stage.DATA2=self.d; out=stage.stage(BASE/'research-payload.tar',dest); self.assertEqual(out['members'],29); self.assertEqual(hashlib.sha256((dest/'collector_t618.py').read_bytes()).hexdigest(),'a319ffb04fa48fd67db838d7efbd8d0414625b29e0dc6b4885de7af21bef6c32'); self.assertTrue((dest/'request-package/REQUEST-INDEX.json').is_file())
 def test_transport_valid_stdin_package_exclusive_modes(self):
  code=remote_at(self.d/'transport')
  output=execute_remote(code,(BASE/'transport-package.tar').read_bytes()); dest=self.d/'transport'; self.assertIn('transported_only',output); self.assertEqual(sorted(p.name for p in dest.iterdir()),['bootstrap_first_init.py','research-payload.tar','stage_payload.py']); self.assertEqual(stat.S_IMODE(dest.stat().st_mode),0o700); self.assertTrue(all((p.stat().st_mode&0o777)==0o600 for p in dest.iterdir()))
 def test_transport_existing_preserved(self):
  dest=self.d/'transport'; dest.mkdir(); marker=dest/'keep'; marker.write_text('keep'); code=remote_at(dest)
  with self.assertRaisesRegex(SystemExit,'transport_destination_exists'): execute_remote(code,(BASE/'transport-package.tar').read_bytes())
  self.assertEqual(marker.read_text(),'keep')
 def test_transport_symlink_preserved(self):
  dest=self.d/'transport'; target=self.d/'target'; target.mkdir(); marker=target/'keep'; marker.write_text('y'); dest.symlink_to(target, target_is_directory=True); code=remote_at(dest)
  with self.assertRaisesRegex(SystemExit,'transport_destination_exists'): execute_remote(code,(BASE/'transport-package.tar').read_bytes())
  self.assertTrue(dest.is_symlink()); self.assertEqual(marker.read_text(),'y')
 def test_transport_bad_member_sha_refused_before_destination(self):
  path=self.d/'bad-member.tar'; data=mk_tar(path,mutate='bootstrap_first_init.py'); digest=hashlib.sha256(data).hexdigest(); code=remote_at(self.d/'transport').replace('H='+repr(trans.PACKAGE_SHA256),'H='+repr(digest)).replace('N='+str(trans.PACKAGE_BYTES),'N='+str(len(data)))
  with self.assertRaisesRegex(SystemExit,'transport_member_sha_or_size'): execute_remote(code,data)
  self.assertFalse((self.d/'transport').exists())
 def test_transport_duplicate_name_rejected_before_destination(self):
  path=self.d/'duplicate.tar'; data=mk_tar(path,duplicate=True); digest=hashlib.sha256(data).hexdigest(); code=remote_at(self.d/'transport').replace('H='+repr(trans.PACKAGE_SHA256),'H='+repr(digest)).replace('N='+str(trans.PACKAGE_BYTES),'N='+str(len(data)))
  with self.assertRaisesRegex(SystemExit,'transport_member_type_path_or_allowlist'): execute_remote(code,data)
  self.assertFalse((self.d/'transport').exists())
 def test_transport_partial_write_is_preserved(self):
  dest=self.d/'transport'; code=remote_at(dest).replace('fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600); os.fchmod(fd,0o600)','fd=(os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600) if n!="research-payload.tar" else (_ for _ in ()).throw(OSError("injected partial"))); os.fchmod(fd,0o600)')
  with self.assertRaisesRegex(OSError,'injected partial'): execute_remote(code,(BASE/'transport-package.tar').read_bytes())
  self.assertTrue((dest/'bootstrap_first_init.py').exists()); self.assertFalse((dest/'research-payload.tar').exists())
 def test_proposal_has_exact_stdin_only_argv_no_run(self):
  o=io.StringIO()
  with mock.patch.object(sys,'argv',['transport_stdin.py','--proposal']),contextlib.redirect_stdout(o): self.assertEqual(trans.main(),0)
  p=json.loads(o.getvalue()); self.assertEqual(p['state'],'PROPOSAL_ONLY_NOT_EXECUTED'); self.assertEqual(p['ssh_argv'][:8],['/usr/bin/ssh','-T','-o','BatchMode=yes','-o','ConnectionAttempts=1','-o','ConnectTimeout=10']); self.assertEqual(p['ssh_argv'][8],'d3-111-claude'); self.assertEqual(p['stdin_sha256'],trans.PACKAGE_SHA256); self.assertEqual(len(p['members']),3)
 def test_all_python_sources_parse_and_stage_default_is_offline(self):
  for n in ['bootstrap_first_init.py','stage_payload.py','transport_stdin.py']:
   ast.parse((BASE/n).read_text())
  o=io.StringIO()
  with mock.patch.object(sys,'argv',['stage_payload.py']),contextlib.redirect_stdout(o): self.assertEqual(stage.main(),0)
 def test_network_api_guard_count_zero(self): self.assertEqual(NET,{'attempts':0,'listeners':0})
if __name__=='__main__':
 with mock.patch.object(socket,'socket',blocked),mock.patch.object(socket,'create_connection',blocked),mock.patch.object(socket,'create_server',blocked): unittest.main(verbosity=2)
