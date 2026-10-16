"""Test-only process wrapper: exact native public-artifact mapping, no gate mocks."""
from pathlib import Path
import sys,json,socket,runpy
sys.dont_write_bytecode=True
candidate=Path(__file__).resolve().parents[2]
if sys.argv[1]!='--guard-output':raise SystemExit(2)
guard=Path(sys.argv[2]);pending=sys.argv[3:]
waiting=None
if pending and pending[0]=='--await-argv':
    waiting=(Path(pending[1]),Path(pending[3]))
    pending=[]
sys.argv=[str(candidate/'src/arb_candidate.py'),*pending]
allowed=[];denied=[]
def audit(event,args):
    if event in ('os.remove','os.rmdir','os.rename'):raise RuntimeError('No deletion or rename')
    if event in ('socket.connect','socket.bind','socket.getaddrinfo'):
        addr=args[1] if event!='socket.getaddrinfo' else (args[0],args[1])
        ok=isinstance(addr,tuple) and addr[0]=='127.0.0.1'
        if isinstance(addr,str):
            try:Path(addr).absolute().relative_to(candidate);ok=True
            except ValueError:pass
        (allowed if ok else denied).append({'event':event,'address':str(addr)})
        if not ok:raise RuntimeError('Offline CLI non-loopback denied')
sys.addaudithook(audit)
sys.path[:0]=[str(candidate/'src'),str(candidate/'src/tests')]
import test_t518_native_loader_authority as nf
import arb_runtime_adapter as rt
for row in nf.MAP_DOC['mappings']:
    path=candidate/row['offline_fixture_path']
    if rt.sha256(path.read_bytes())!=row['source_sha256']:raise SystemExit(2)
if waiting:
    import time
    import r7_batch, tax_scope, record_inputs
    argv_path,ready_path=waiting
    with ready_path.open('x') as f:f.write('sender imports ready before producer construction\n')
    began=time.monotonic()
    while not argv_path.exists():
        if time.monotonic()-began>8:raise SystemExit(2)
        time.sleep(.001)
    sys.argv=json.loads(argv_path.read_bytes())
try:
    with nf.offline_mapping():runpy.run_path(str(candidate/'src/arb_candidate.py'),run_name='__main__')
finally:
    with guard.open('x') as f:json.dump({'policy':'127-or-candidate-uds-only','allowed':allowed,'denied':denied,
        'public_artifact_mapping_only':True,'signer_read':False,'fixture_only':True},f,indent=2)
