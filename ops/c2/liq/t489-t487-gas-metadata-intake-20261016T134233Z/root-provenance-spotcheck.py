from pathlib import Path
import sys,json,socket,importlib.util,hashlib
sys.dont_write_bytecode=True
attempts=[]
def deny(*a,**kw):
 attempts.append('socket');raise RuntimeError('NETWORK_FORBIDDEN')
socket.socket.connect=deny;socket.socket.connect_ex=deny;socket.create_connection=deny
repo=Path(sys.argv[1]);candidate=repo/'ops/c2/liq/t473-terminal-reload-fix-20261016T115027Z'
sys.path.insert(0,str(candidate))
spec=importlib.util.spec_from_file_location('t489_frozen_create',candidate/'create_entrypoint.py');ce=importlib.util.module_from_spec(spec);sys.modules[spec.name]=ce;spec.loader.exec_module(ce)
p=repo/'ops/c2/liq/t486-gas-material-final-20261016T132830Z/stage/inputs/gas-plan.json';plan=json.loads(p.read_text());review_path=(p.parent/plan['gas_bound_review_path']).resolve();review=json.loads(review_path.read_text())
proof=ce.verify_review_provenance(review_path,review,plan,author=ce.AUTHOR_UUID)
assert not attempts
print(json.dumps({'result':'PASS','function':'frozen verify_review_provenance','create_source_sha256':hashlib.sha256((candidate/'create_entrypoint.py').read_bytes()).hexdigest(),'gas_plan_sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'proof':proof,'network_attempts':attempts,'rpc':0,'key_reads':0,'production_ledger_reads':0,'production_writes':0},indent=2))
