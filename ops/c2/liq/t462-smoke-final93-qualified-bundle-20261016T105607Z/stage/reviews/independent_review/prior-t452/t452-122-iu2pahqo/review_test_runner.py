import os, pathlib, socket, subprocess, sys, tempfile, unittest, shutil
candidate=pathlib.Path(__file__).parent/'candidate'
retained=pathlib.Path(__file__).parent/'retained-tempdirs'
os.environ['PYTHONDONTWRITEBYTECODE']='1'
sys.dont_write_bytecode=True
retained.mkdir(exist_ok=True)
tempfile.tempdir=str(retained)
class RetainedTemporaryDirectory:
    def __init__(self,suffix=None,prefix=None,dir=None): self.name=tempfile.mkdtemp(suffix=suffix,prefix=prefix,dir=dir)
    def __enter__(self): return self.name
    def __exit__(self,*args): return False
    def cleanup(self): return None
    def __del__(self): return None
tempfile.TemporaryDirectory=RetainedTemporaryDirectory
# Enforce no egress and no deletion in this test process.
def denied(*args,**kwargs): raise PermissionError('T452_OFFLINE_OR_NO_DELETE_GUARD')
socket.create_connection=denied
socket.socket.connect=denied
socket.socket.connect_ex=denied
socket.socket.sendto=denied
os.unlink=denied
os.remove=denied
os.rmdir=denied
pathlib.Path.unlink=denied
pathlib.Path.rmdir=denied
shutil.rmtree=denied
# Permit only local git fixture commands and the known child socket-block negative test.
_real_run=subprocess.run
def safe_run(args,*a,**kw):
    seq=list(args) if not isinstance(args,str) else args.split()
    if not seq: raise PermissionError('T452_SUBPROCESS_BLOCKED')
    name=pathlib.Path(seq[0]).name
    if name=='git':
        if '-C' not in seq: raise PermissionError('T452_GIT_PATH_REQUIRED')
        root=pathlib.Path(seq[seq.index('-C')+1]).resolve()
        if candidate.resolve() not in root.parents: raise PermissionError('T452_GIT_OUTSIDE_TEST_COPY')
        if any(x in seq for x in ('fetch','push','pull','clone','remote','submodule')): raise PermissionError('T452_GIT_NETWORK_COMMAND_BLOCKED')
        return _real_run(args,*a,**kw)
    if name==pathlib.Path(sys.executable).name and '-c' in seq and 'socket.create_connection' in seq[seq.index('-c')+1]:
        env=kw.get('env') or {}
        if env.get('PYTHONPATH')!=str(candidate/'network-guard'): raise PermissionError('T452_CHILD_NETWORK_GUARD_MISSING')
        return _real_run(args,*a,**kw)
    raise PermissionError('T452_SUBPROCESS_BLOCKED')
subprocess.run=safe_run
sys.path.insert(0,str(candidate))
# Load the audited candidate network guard before test discovery.
sys.path.insert(0,str(candidate/'network-guard'))
import sitecustomize
pattern=sys.argv[1] if len(sys.argv)>1 else 'test*.py'
loader=unittest.TestLoader()
suite=loader.discover(str(candidate/'tests'),pattern=pattern,top_level_dir=str(candidate/'tests'))
result=unittest.TextTestRunner(stream=sys.stdout,verbosity=2).run(suite)
raise SystemExit(0 if result.wasSuccessful() else 1)
