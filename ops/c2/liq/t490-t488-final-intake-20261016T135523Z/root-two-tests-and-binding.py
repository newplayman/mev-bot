from pathlib import Path
import ast,sys,json,socket,urllib.request,http.client,tempfile,unittest,hashlib
sys.dont_write_bytecode=True
repo=Path(sys.argv[1]);out=Path(sys.argv[2]);candidate=repo/'ops/c2/liq/t473-terminal-reload-fix-20261016T115027Z'
replica=Path(sys.argv[3]);sys.path[:0]=[str(replica),str(replica/'tests')];tempfile.tempdir=str(out)
attempts=[]
def deny(*a,**kw):attempts.append('network');raise RuntimeError('NETWORK_FORBIDDEN')
for obj,n in [(socket,'socket'),(socket,'socketpair'),(socket,'create_connection'),(socket,'getaddrinfo'),(urllib.request,'urlopen'),(http.client.HTTPConnection,'connect'),(http.client.HTTPSConnection,'connect')]:setattr(obj,n,deny)
import test_t472_cost_terminal as t
names=['test_preflight_failures_leave_no_evidence_files','test_production_mode_rejects_injected_rpc_and_nondefault_stop_paths']
suite=unittest.TestSuite(t.T472LedgerTerminalTests(n) for n in names);result=unittest.TextTestRunner(verbosity=2).run(suite)
assert result.wasSuccessful() and not attempts
import early_smoke as es
source=(candidate/'early_smoke.py').read_text();tree=ast.parse(source);main=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='main')
assign=next(n for n in ast.walk(main) if isinstance(n,ast.Assign) and any(isinstance(q,ast.Name) and q.id=='binding' for q in n.targets));update=next(n for n in ast.walk(main) if isinstance(n,ast.Expr) and isinstance(n.value,ast.Call) and isinstance(n.value.func,ast.Attribute) and isinstance(n.value.func.value,ast.Name) and n.value.func.value.id=='binding' and n.value.func.attr=='update')
from types import SimpleNamespace
stage=repo/'ops/c2/liq/t486-gas-material-final-20261016T132830Z/stage/inputs'
a=SimpleNamespace(gas_plan=stage/'gas-plan.json',asset_plan=stage/'asset-plan.json',deployment_evidence=stage/'deployment-evidence.json')
# Source bytes are the frozen candidate; imports use the independent retained identical-code replica.
assert hashlib.sha256((replica/'early_smoke.py').read_bytes()).hexdigest()==hashlib.sha256((candidate/'early_smoke.py').read_bytes()).hexdigest()
ctx=dict(es.__dict__);ctx.update(root=candidate,bundle=es.SmokeBundle(candidate).verify(),a=a)
exec(compile(ast.Module(body=[assign,update],type_ignores=[]),'<frozen-main-bindings>','exec'),ctx)
b=ctx['binding'];expected=json.loads((Path(sys.argv[4])/'EXPECTED-BINDINGS.json').read_text());assert b==expected['bindings'] and len(b)==18
canonical=hashlib.sha256(es.nw.canonical_json(b)).hexdigest();assert canonical==expected['binding_canonical_sha256']
obj={'result':'PASS','tests':names,'test_count':result.testsRun,'network_attempts':attempts,'full_stage_bindings':b,'binding_canonical_sha256':canonical,'candidate_count':410,'candidate_manifest_sha256':hashlib.sha256((candidate/es.SOURCE_MANIFEST).read_bytes()).hexdigest(),'rpc':0,'production_actions':0}
(out/'ROOT-TWO-TESTS-AND-18.json').write_text(json.dumps(obj,indent=2)+'\n');print(json.dumps({'result':'PASS','tests':result.testsRun,'bindings':len(b),'canonical':canonical}))
