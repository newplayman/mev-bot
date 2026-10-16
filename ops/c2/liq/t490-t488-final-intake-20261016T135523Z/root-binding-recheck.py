from pathlib import Path
import ast,sys,json,socket,hashlib
from types import SimpleNamespace
sys.dont_write_bytecode=True
repo=Path(sys.argv[1]);out=Path(sys.argv[2]);candidate=repo/'ops/c2/liq/t473-terminal-reload-fix-20261016T115027Z';sys.path.insert(0,str(candidate))
attempts=[]
def deny(*a,**kw):attempts.append('network');raise RuntimeError('NETWORK_FORBIDDEN')
socket.socket.connect=deny;socket.socket.connect_ex=deny;socket.create_connection=deny
import early_smoke as es
source=(candidate/'early_smoke.py').read_text();tree=ast.parse(source);main=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='main')
assign=next(n for n in ast.walk(main) if isinstance(n,ast.Assign) and any(isinstance(q,ast.Name) and q.id=='binding' for q in n.targets));update=next(n for n in ast.walk(main) if isinstance(n,ast.Expr) and isinstance(n.value,ast.Call) and isinstance(n.value.func,ast.Attribute) and isinstance(n.value.func.value,ast.Name) and n.value.func.value.id=='binding' and n.value.func.attr=='update')
stage=repo/'ops/c2/liq/t486-gas-material-final-20261016T132830Z/stage/inputs';a=SimpleNamespace(gas_plan=stage/'gas-plan.json',asset_plan=stage/'asset-plan.json',deployment_evidence=stage/'deployment-evidence.json')
ctx=dict(es.__dict__);ctx.update(root=candidate,bundle=es.SmokeBundle(candidate).verify(),a=a);exec(compile(ast.Module(body=[assign,update],type_ignores=[]),'<frozen-main-bindings>','exec'),ctx)
b=ctx['binding'];expected=json.loads((out/'original/EXPECTED-BINDINGS.json').read_text());assert b==expected['bindings'] and len(b)==18
canonical=hashlib.sha256(es.nw.canonical_json(b)).hexdigest();assert canonical==expected['binding_canonical_sha256'] and not attempts
obj={'result':'PASS','binding_key_count':len(b),'full_stage_bindings':b,'binding_canonical_sha256':canonical,'network_attempts':attempts,'rpc':0,'production_actions':0,'prior_probe_note':'Two selected tests passed in original command; subsequent binding check failed due importing replica while verifying original path. This isolated command imports original frozen path; no candidate source changed.'}
(out/'ROOT-18-RECHECK.json').write_text(json.dumps(obj,indent=2)+'\n');print(json.dumps({'result':'PASS','bindings':len(b),'canonical':canonical}))
