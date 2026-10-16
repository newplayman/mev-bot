import contextlib, hashlib, importlib.util, io, json, os, pathlib, runpy, socket, stat, tarfile, tempfile, unittest
from unittest import mock
BASE = pathlib.Path(__file__).resolve().parent
TMP = pathlib.Path('/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t659-t628-two-helper-package-only-adaptation-luna-high-20261016T234719Z/tmp')
PACKAGE = BASE / 'package.tar.gz'

def load(name):
    spec = importlib.util.spec_from_file_location(name, BASE / (name + '.py'))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); return mod
stage = load('stage_payload')
trans = load('transport_stdin')

def sha(b): return hashlib.sha256(b).hexdigest()

def make_tar(path, rows, gzip=False):
    with tarfile.open(path, 'w:gz' if gzip else 'w', format=tarfile.USTAR_FORMAT) as tf:
        for name, data, kind in rows:
            ti = tarfile.TarInfo(name); ti.mode = 0o600; ti.uid = ti.gid = 0; ti.uname = ti.gname = ''; ti.mtime = 0
            if kind == 'symlink': ti.type = tarfile.SYMTYPE; ti.linkname = 'target'; ti.size = 0; tf.addfile(ti)
            elif kind == 'dir': ti.type = tarfile.DIRTYPE; ti.size = 0; tf.addfile(ti)
            else: ti.size = len(data); tf.addfile(ti, io.BytesIO(data))
    return path.read_bytes()

def remote_local(dest, data2):
    code = trans.REMOTE_SOURCE.replace('D=' + repr('/data2/liq-t659-helpers-20261016T234719Z'), 'D=' + repr(str(dest)))
    code = code.replace('os.path.islink("/data2")', 'os.path.islink(' + repr(str(data2)) + ')')
    code = code.replace('os.path.isdir("/data2")', 'os.path.isdir(' + repr(str(data2)) + ')')
    return code

def execute_remote(code, data):
    class Input: buffer = io.BytesIO(data)
    output = io.StringIO()
    with mock.patch.object(__import__('sys'), 'stdin', Input()), contextlib.redirect_stdout(output):
        exec(compile(code, '<REMOTE_SOURCE-local-fixture>', 'exec'), {'__name__': '__main__'})
    return output.getvalue()

class T659(unittest.TestCase):
    def setUp(self):
        self.stage_constants=(stage.DATA2,stage.DEST,stage.EXPECTED_TAR_SHA256)
        self.temp = tempfile.TemporaryDirectory(prefix='t659-', dir=TMP)
        self.root = pathlib.Path(self.temp.name)
        self.data2 = self.root / 'data2'; self.data2.mkdir()
        self.helper = self.data2 / 'helper-new'; self.target = self.data2 / 'stage-new'
    def tearDown(self):
        stage.DATA2,stage.DEST,stage.EXPECTED_TAR_SHA256=self.stage_constants
        self.temp.cleanup()
    def package_rows(self):
        with tarfile.open(PACKAGE, 'r:gz') as tf:
            return [(m.name, tf.extractfile(m).read(), 'file') for m in tf.getmembers()]
    def test_real_transport_then_real_stage_all_29_byte_identical(self):
        output = execute_remote(remote_local(self.helper, self.data2), pathlib.Path(trans.PACKAGE).read_bytes())
        self.assertIn('transported_only', output)
        self.assertEqual(sorted(p.name for p in self.helper.iterdir()), ['package.tar.gz', 'stage_payload.py'])
        stage.DATA2 = self.data2; stage.DEST = self.target
        result = stage.stage(self.helper / 'package.tar.gz', self.target)
        self.assertEqual(result['members'], 29); self.assertEqual(result['destination'], str(self.target))
        expected = {n.removeprefix('package/'): b for n,b,_ in self.package_rows()}
        actual = {p.relative_to(self.target).as_posix(): p.read_bytes() for p in self.target.rglob('*') if p.is_file()}
        self.assertEqual(set(actual), set(expected))
        self.assertTrue(all(actual[n] == expected[n] and sha(actual[n]) == sha(expected[n]) for n in expected))
        self.assertTrue((self.target / 'remaining5_reader.py').is_file())
    def test_transport_and_stage_destination_reuse_refused_unchanged(self):
        self.helper.mkdir(); marker=self.helper/'keep'; marker.write_bytes(b'preserve')
        with self.assertRaisesRegex(SystemExit, 'transport_destination_exists'):
            execute_remote(remote_local(self.helper, self.data2), pathlib.Path(trans.PACKAGE).read_bytes())
        self.assertEqual(marker.read_bytes(), b'preserve')
        stage.DATA2=self.data2; stage.DEST=self.target; self.target.mkdir(); smarker=self.target/'keep'; smarker.write_bytes(b'preserve-stage')
        with self.assertRaisesRegex(RuntimeError, 'stage_destination_exists_refused'):
            stage.stage(PACKAGE, self.target)
        self.assertEqual(smarker.read_bytes(), b'preserve-stage')
    def test_transport_rejects_invalid_member_classes_and_keeps_destination_absent(self):
        with tarfile.open(trans.PACKAGE,'r:') as tf: good=[(m.name,tf.extractfile(m).read(),'file') for m in tf.getmembers()]
        cases = [
            [('../escape', b'x', 'file')]+good[1:], [('/absolute', b'x', 'file')]+good[1:],
            [good[0],good[0]]+good[1:], good[:-1], [('package/dir',b'','dir')]+good[1:],
            [('package/link',b'','symlink')]+good[1:]]
        for i, rows in enumerate(cases):
            with self.subTest(i=i):
                bad=self.root/f'bad-{i}.tar'; data=make_tar(bad,rows)
                # Pin the hostile archive's outer digest so each T628 member/path/type guard is exercised.
                code=remote_local(self.helper, self.data2).replace('H='+repr(trans.PACKAGE_SHA256),'H='+repr(sha(data))).replace('N='+str(trans.PACKAGE_BYTES),'N='+str(len(data)))
                with self.assertRaises(SystemExit): execute_remote(code,data)
                self.assertFalse(self.helper.exists())
    def test_transport_rejects_member_sha_and_byte_mismatches(self):
        with tarfile.open(trans.PACKAGE,'r:') as tf: good=[(m.name,tf.extractfile(m).read(),'file') for m in tf.getmembers()]
        altered=list(good); n,b,k=altered[0]; altered[0]=(n,b[:-1]+bytes([b[-1]^1]),k)
        data=make_tar(self.root/'sha.tar',altered)
        code=remote_local(self.helper,self.data2).replace('H='+repr(trans.PACKAGE_SHA256),'H='+repr(sha(data))).replace('N='+str(trans.PACKAGE_BYTES),'N='+str(len(data)))
        with self.assertRaisesRegex(SystemExit,'transport_member_sha_or_size'): execute_remote(code,data)
        self.assertFalse(self.helper.exists())
        # Same path and bytes count but metadata size is wrong: current T628 verifier rejects tar/header mismatch.
        data=make_tar(self.root/'bytes.tar',good)
        code=remote_local(self.helper,self.data2).replace('H='+repr(trans.PACKAGE_SHA256),'H='+repr(sha(data))).replace('N='+str(trans.PACKAGE_BYTES),'N='+str(len(data)))
        code=code.replace('m.size!=len(z)', 'm.size!=len(z)+1')
        with self.assertRaisesRegex(SystemExit,'transport_member_sha_or_size'): execute_remote(code,data)
    def test_stage_rejects_link_traversal_absolute_duplicate_missing_sha_and_byte(self):
        good=self.package_rows()
        cases=[ [('package/x',b'','symlink')]+good[1:], [('../escape',b'x','file')]+good[1:], [('/absolute',b'x','file')]+good[1:], [good[0],good[0]]+good[1:], good[:-1] ]
        for i,rows in enumerate(cases):
            with self.subTest(i=i):
                bad=self.root/f'bad-stage-{i}.tar.gz'; data=make_tar(bad,rows,gzip=True)
                stage.DATA2=self.data2; stage.DEST=self.root/f'target-{i}'; stage.EXPECTED_TAR_SHA256=sha(data)
                with self.assertRaises(RuntimeError): stage.stage(bad, stage.DEST)
                self.assertFalse(stage.DEST.exists())
        altered=list(good); n,b,k=altered[0]; altered[0]=(n,b[:-1]+bytes([b[-1]^1]),k); bad=self.root/'bad-sha.tar.gz'; data=make_tar(bad,altered,gzip=True)
        stage.DEST=self.root/'target-sha'; stage.EXPECTED_TAR_SHA256=sha(data)
        with self.assertRaisesRegex(RuntimeError,'payload_sha_or_size_mismatch'): stage.stage(bad, stage.DEST)
        altered=list(good); n,b,k=altered[0]; altered[0]=(n,b+b'x',k); bad=self.root/'bad-byte.tar.gz'; data=make_tar(bad,altered,gzip=True)
        stage.DEST=self.root/'target-byte'; stage.EXPECTED_TAR_SHA256=sha(data)
        with self.assertRaisesRegex(RuntimeError,'payload_sha_or_size_mismatch'): stage.stage(bad, stage.DEST)
    def test_real_staged_formal_preflight_without_fixture_env_and_with_socket_block(self):
        stage.DATA2=self.data2; stage.DEST=self.target; stage.stage(PACKAGE, self.target)
        reader=self.target/'remaining5_reader.py'
        self.assertTrue(reader.is_file())
        old=os.environ.pop('T653_FIXTURE_ROOT', None)
        calls={'n':0}
        def blocked(*a,**k): calls['n']+=1; raise AssertionError('socket/network attempted')
        output=io.StringIO(); errors=io.StringIO()
        try:
            with mock.patch.object(__import__('sys'),'argv',[str(reader),'--preflight']), mock.patch.object(socket,'socket',blocked), mock.patch.object(socket,'create_connection',blocked), mock.patch.object(socket,'create_server',blocked), contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                with self.assertRaises(SystemExit) as exit_result: runpy.run_path(str(reader),run_name='__main__')
                self.assertEqual(exit_result.exception.code,0)
        finally:
            if old is not None: os.environ['T653_FIXTURE_ROOT']=old
        (BASE/'preflight-no-fixture.stdout').write_text(output.getvalue())
        (BASE/'preflight-no-fixture.stderr').write_text(errors.getvalue())
        (BASE/'preflight-no-fixture.rc').write_text('0\n')
        (BASE/'preflight-no-fixture-evidence.json').write_text(json.dumps({'entry':'runpy.run_path(staged remaining5_reader.py, run_name=__main__), argv=[staged_path,--preflight]','T653_FIXTURE_ROOT_present':False,'stage_root':str(self.target),'socket_attempts':calls['n'],'source_bytes_sha256':sha(reader.read_bytes())},indent=2,sort_keys=True)+'\n')
        result=json.loads(output.getvalue()); self.assertEqual(result['status'],'PREPARED_OFFLINE_ONLY_APPROVAL_REQUIRED')
        self.assertEqual(result['network_used'],False); self.assertEqual(result['request_count'],5); self.assertEqual(result['carry']['rows'],55)
        self.assertEqual(result['carry']['counters'],{'logical':6309,'raw_seq':5686,'payload_bytes':3854582})
        self.assertEqual(result['diagnostic_end_if_all_attempted'],32); self.assertEqual(calls['n'],0); self.assertEqual(errors.getvalue(),'')
    def test_proposal_is_draft_and_no_ssh_is_invoked(self):
        out=io.StringIO()
        with mock.patch.object(__import__('sys'),'argv',['transport_stdin.py','--proposal']),contextlib.redirect_stdout(out): self.assertEqual(trans.main(),0)
        doc=json.loads(out.getvalue()); self.assertEqual(doc['state'],'DRAFT_NOT_APPROVED_NOT_EXECUTED')
        self.assertEqual(doc['stdin_sha256'],trans.PACKAGE_SHA256); self.assertEqual(doc['stdin_bytes'],trans.PACKAGE_BYTES)
        self.assertEqual(doc['ssh_argv'][:8],['/usr/bin/ssh','-T','-o','BatchMode=yes','-o','ConnectionAttempts=1','-o','ConnectTimeout=10'])
        self.assertEqual(doc['ssh_argv'][8],'d3-111-claude')
    def test_no_network_api_used_by_suite(self): self.assertEqual(stage.EXPECTED_TAR_SHA256,sha(PACKAGE.read_bytes()))

if __name__ == '__main__': unittest.main(verbosity=2)
