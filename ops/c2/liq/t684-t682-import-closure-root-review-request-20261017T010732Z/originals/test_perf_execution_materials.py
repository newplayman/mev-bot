#!/usr/bin/env python3
import builtins, hashlib, importlib.util, io, json, os, socket, subprocess, sys, tarfile, tempfile, types, unittest
from pathlib import Path

OUT=Path(__file__).resolve().parent
ROOT=Path('/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t681-perf-execution-materials-receiver-luna-high-20261017T004906Z')
PACKAGE=Path('/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t677-t672-profiler-cursor-performance-package-luna-high-20261017T003438Z/evidence/t677-ohio-cursor-perf-package.tar.gz')
TMP=Path(os.environ['TMPDIR'])

def load(path,name):
    spec=importlib.util.spec_from_file_location(name,path); module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module); return module

receiver=load(OUT/'receive_perf_package.py','receiver_fixture')
importer=load(OUT/'import_perf_only.py','importer_fixture')

class MaterialTests(unittest.TestCase):
    def setUp(self): self.temp=tempfile.TemporaryDirectory(prefix='t681-fixture-',dir=TMP); self.root=Path(self.temp.name)
    def tearDown(self): self.temp.cleanup()
    def package(self): return PACKAGE.read_bytes()
    def test_01_original_46_member_tar_installs_byte_identically(self):
        stage=Path(receiver._install_fixture(self.package(),str(self.root)))
        self.assertEqual(stage,self.root/receiver.BASE_NAME/'stage')
        self.assertEqual(len(list((stage/'bundle').rglob('*'))),50)
        for name,meta in receiver.MEMBERS.items():
            p=stage/name
            self.assertTrue(p.is_file(),name)
            raw=p.read_bytes(); self.assertEqual(len(raw),meta['bytes']); self.assertEqual(hashlib.sha256(raw).hexdigest(),meta['sha256'])
        self.assertFalse((self.root/receiver.BASE_NAME/'run-out').exists())
    def test_02_existing_base_and_stage_are_fail_closed(self):
        base=self.root/receiver.BASE_NAME; base.mkdir(); sentinel=base/'keep'; sentinel.write_text('preserve')
        with self.assertRaises(FileExistsError): receiver._install_fixture(self.package(),str(self.root))
        self.assertEqual(sentinel.read_text(),'preserve')
    def test_03_existing_base_symlink_is_rejected_without_target_change(self):
        target=self.root/'safe-target'; target.mkdir(); marker=target/'keep'; marker.write_text('stay')
        (self.root/receiver.BASE_NAME).symlink_to(target,target_is_directory=True)
        with self.assertRaises(FileExistsError): receiver._install_fixture(self.package(),str(self.root))
        self.assertEqual(marker.read_text(),'stay')
    def test_04_parent_symlink_rejected_before_creation(self):
        real=self.root/'real'; real.mkdir(); link=self.root/'parent-link'; link.symlink_to(real,target_is_directory=True)
        with self.assertRaises((OSError,receiver.Refusal)): receiver._install_fixture(self.package(),str(link))
        self.assertEqual(list(real.iterdir()),[])
    def _rewrite(self, mutate):
        source=self.package(); buf=io.BytesIO()
        with tarfile.open(fileobj=io.BytesIO(source),mode='r:gz') as old, tarfile.open(fileobj=buf,mode='w:gz') as new:
            for member in old.getmembers():
                f=old.extractfile(member); raw=f.read() if f else b''
                name,data=mutate(member.name,raw)
                info=tarfile.TarInfo(name); info.size=len(data); info.mode=0o600
                new.addfile(info,io.BytesIO(data))
        changed=buf.getvalue(); receiver.ARCHIVE_BYTES=len(changed); receiver.ARCHIVE_SHA256=hashlib.sha256(changed).hexdigest()
        return changed
    def test_05_traversal_member_rejected_before_any_write(self):
        payload=self._rewrite(lambda n,b: ('bundle/../escape',b) if n=='bundle/perf-config.json' else (n,b))
        with self.assertRaises(receiver.Refusal): receiver._install_fixture(payload,str(self.root))
        self.assertFalse((self.root/receiver.BASE_NAME).exists())
    def test_06_member_sha_mismatch_rejected_before_any_write(self):
        payload=self._rewrite(lambda n,b: (n,bytes([b[0]^1])+b[1:]) if n=='bundle/perf-config.json' else (n,b))
        with self.assertRaises(receiver.Refusal): receiver._install_fixture(payload,str(self.root))
        self.assertFalse((self.root/receiver.BASE_NAME).exists())
    def test_07_archive_digest_rejected_before_any_write(self):
        raw=bytearray(self.package()); raw[-1]^=1
        with self.assertRaises(receiver.Refusal): receiver._install_fixture(bytes(raw),str(self.root))
        self.assertFalse((self.root/receiver.BASE_NAME).exists())
    def test_08_metadata_does_not_claim_import_or_ohio_runnable(self):
        facts=json.loads((OUT/'DEPENDENCY-BINDINGS.json').read_text())
        self.assertEqual(facts['actual_import'],'MAC_T677_REAL_IMPORT_PASS_LINUX_NOT_EXECUTED')
        self.assertFalse(facts['ohio_runnable'])
        self.assertEqual(facts['metadata_status'],'METADATA_AND_FILEHASH_ONLY')
        self.assertEqual(facts['required_runtime_modules'],['eth_utils','Crypto'])
        self.assertEqual(facts['lazy_signer_only_modules'],['eth_account'])
        self.assertIn('sitecustomize',facts['static_unobserved_import_roots'])
        self.assertTrue(all('/tests/' not in row['path'] for row in facts['runtime_import_closure']))
    def test_09_import_only_never_calls_harness_or_sensitive_io(self):
        fake=self.root/'bundle'; fake.mkdir(); source=fake/'perf_cursor.py'
        source.write_text('NETWORK_ATTEMPTS=0\ndef main(): raise AssertionError("main called")\ndef run(): raise AssertionError("run called")\n')
        importer.EXPECTED_PERF_SHA=hashlib.sha256(source.read_bytes()).hexdigest()
        saved={n:sys.modules.get(n) for n in importer.REQUIRED_MODULES}
        made=[]
        for n in importer.REQUIRED_MODULES:
            p=self.root/(n+'.py'); p.write_text('# fixture module\n'); m=types.ModuleType(n); m.__file__=str(p); sys.modules[n]=m; made.append(n)
        old_abi=importer._abi; old_guard=importer._guard_network
        importer._abi=lambda:{'implementation':'CPython','version':'3.14.4','system':'Linux','machine':'aarch64','platform':'linux'}
        network_calls=[]; sensitive_paths=[]
        socket_names=('create_connection',)
        socket_methods=('connect','connect_ex','send','sendall','sendto') + (('sendmsg',) if hasattr(socket.socket,'sendmsg') else ())
        old_socket={n:getattr(socket,n) for n in socket_names}
        old_methods={n:getattr(socket.socket,n) for n in socket_methods}
        old_open=builtins.open; old_os_open=os.open
        def monitored(*a,**k): network_calls.append('socket'); raise AssertionError('network attempted')
        def check_sensitive(file):
            value=str(file).lower()
            if any(token in value for token in ('ledger','lock','key','/home/ubuntu/rh')): sensitive_paths.append(value)
        def monitored_open(file,*a,**k):
            check_sensitive(file); return old_open(file,*a,**k)
        def monitored_os_open(file,*a,**k):
            check_sensitive(file); return old_os_open(file,*a,**k)
        def install_monitor():
            old_guard()
            for n in socket_names: setattr(socket,n,monitored)
            for n in socket_methods: setattr(socket.socket,n,monitored)
        importer._guard_network=install_monitor; builtins.open=monitored_open; os.open=monitored_os_open
        try:
            result=importer.probe_import(fake)
            self.assertFalse(result['harness_entrypoint_called'])
            self.assertEqual(network_calls,[])
            self.assertEqual(sensitive_paths,[])
            self.assertTrue(result['local_modules'])
            fixture=sys.modules['t677_perf_cursor_import_only']
            absent=dict(sys.modules); absent.pop('Crypto',None)
            with self.assertRaisesRegex(importer.Refusal,'RUNTIME_IMPORT_MISSING:Crypto'): importer.verify_loaded(fixture,fake,absent)
            bad=dict(sys.modules); broken=types.ModuleType('Crypto'); broken.__file__=None; bad['Crypto']=broken
            with self.assertRaisesRegex(importer.Refusal,'MODULE_PATH_MISSING:Crypto'): importer.verify_loaded(fixture,fake,bad)
            saved_path=fixture.__file__; fixture.__file__=str(self.root/'wrong.py')
            with self.assertRaisesRegex(importer.Refusal,'PERF_MODULE_PATH_MISMATCH'): importer.verify_loaded(fixture,fake,sys.modules)
            fixture.__file__=saved_path; saved_sha=importer.EXPECTED_PERF_SHA; importer.EXPECTED_PERF_SHA='0'*64
            with self.assertRaisesRegex(importer.Refusal,'PERF_MODULE_BINDING'): importer.verify_loaded(fixture,fake,sys.modules)
            importer.EXPECTED_PERF_SHA=saved_sha
        finally:
            builtins.open=old_open; os.open=old_os_open
            for n,v in old_socket.items(): setattr(socket,n,v)
            for n,v in old_methods.items(): setattr(socket.socket,n,v)
            importer._abi=old_abi; importer._guard_network=old_guard
            for n in made:
                if saved[n] is None: sys.modules.pop(n,None)
                else: sys.modules[n]=saved[n]
            sys.modules.pop('t677_perf_cursor_import_only',None)

    def test_10_real_t677_bundle_import_regression_mac_only(self):
        helper=str((OUT/'import_perf_only.py').resolve()); bundle=str(PACKAGE.parent/'bundle')
        code=(
            "import importlib.util,json,socket,sys; from pathlib import Path; sys.dont_write_bytecode=True; "
            "deny=lambda *a,**k: (_ for _ in ()).throw(RuntimeError('TEST_NETWORK_BLOCKED')); socket.create_connection=deny; "
            "[setattr(socket.socket,n,deny) for n in ('connect','connect_ex','send','sendall','sendto','sendmsg') if hasattr(socket.socket,n)]; "
            "hs=importlib.util.spec_from_file_location('t682_import_helper_regression',"+repr(helper)+"); h=importlib.util.module_from_spec(hs); hs.loader.exec_module(h); "
            "bundle=Path("+repr(bundle)+"); calls=[]; sys.setprofile(lambda f,e,a: calls.append(f.f_code.co_name) if e=='call' and f.f_globals.get('__name__')=='t677_real_import_regression' and f.f_code.co_name in ('main','run') else None); "
            "ts=importlib.util.spec_from_file_location('t677_real_import_regression',bundle/'perf_cursor.py'); t=importlib.util.module_from_spec(ts); ts.loader.exec_module(t); sys.setprofile(None); "
            "r=h.verify_loaded(t,bundle,sys.modules); r.update({'scope':'MAC_LOCAL_T677_IMPORT_ONLY_NOT_OHIO','main_called':('main' in calls),'run_called':('run' in calls),'network_attempts':t.NETWORK_ATTEMPTS,'eth_account_loaded':('eth_account' in sys.modules)}); print(json.dumps(r,sort_keys=True))")
        argv=[sys.executable,'-B','-c',code]; env={k:os.environ[k] for k in ('PATH',) if k in os.environ}; env['TMPDIR']=str(TMP)
        result=subprocess.run(argv,cwd=str(OUT),env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=False)
        (OUT/'T677-REAL-IMPORT.stdout').write_bytes(result.stdout); (OUT/'T677-REAL-IMPORT.stderr').write_bytes(result.stderr); (OUT/'T677-REAL-IMPORT.rc').write_text(str(result.returncode)+'\n')
        command={'argv':argv,'cwd':str(OUT),'environment':{'TMPDIR':str(TMP),'PATH':env.get('PATH'),'inherited_variables':[],'PYTHONPATH':'unset','python_bytecode':'-B; sys.dont_write_bytecode=True'},'returncode':result.returncode,'stdout_bytes':len(result.stdout),'stdout_sha256':hashlib.sha256(result.stdout).hexdigest(),'stderr_bytes':len(result.stderr),'stderr_sha256':hashlib.sha256(result.stderr).hexdigest()}
        (OUT/'T677-REAL-IMPORT-COMMAND.json').write_text(json.dumps(command,indent=2,sort_keys=True)+'\n')
        self.assertEqual(result.returncode,0,result.stderr.decode(errors='replace'))
        observed=json.loads(result.stdout); self.assertEqual(observed['scope'],'MAC_LOCAL_T677_IMPORT_ONLY_NOT_OHIO')
        self.assertFalse(observed['eth_account_loaded']); self.assertEqual(observed['network_attempts'],0)
        self.assertFalse(observed['main_called']); self.assertFalse(observed['run_called'])
        self.assertTrue({'eth_utils','Crypto'}<=observed['third_party_modules'].keys())

if __name__=='__main__': unittest.main(verbosity=2)
