from pathlib import Path
import sys,json,hashlib,ast,copy,types
sys.dont_write_bytecode=True
candidate=Path('ops/c2/liq/rh-smoke-t273-nonsubmitted-checksum-20261016T094022Z').resolve();req=Path('ops/c2/liq/rh-smoke-final93-terminal-t1-request-20261016T102734Z').resolve();events=[]
def guard(event,args):
 if event in ('socket.connect','socket.connect_ex','socket.getaddrinfo','socket.bind'):
  events.append(event);raise RuntimeError('NETWORK_FORBIDDEN')
sys.addaudithook(guard);sys.path.insert(0,str(candidate));import early_smoke as es
main=next(n for n in ast.parse((candidate/'early_smoke.py').read_text()).body if isinstance(n,ast.FunctionDef) and n.name=='main');nodes=[]
for n in ast.walk(main):
 if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name)and t.id in ('bundle','binding')for t in n.targets):nodes.append(n)
 elif isinstance(n,ast.Expr)and isinstance(n.value,ast.Call)and isinstance(n.value.func,ast.Attribute)and isinstance(n.value.func.value,ast.Name)and n.value.func.value.id=='binding'and n.value.func.attr=='update':nodes.append(n)
nodes.sort(key=lambda x:(x.lineno,x.col_offset));assert len(nodes)==3
scope=dict(vars(es));scope.update(root=candidate,a=types.SimpleNamespace(gas_plan=req/'materials/gas-plan.json',asset_plan=req/'materials/asset-plan.json',deployment_evidence=req/'materials/deployment-evidence.json'));exec(compile(ast.fix_missing_locations(ast.Module(body=copy.deepcopy(nodes),type_ignores=[])),'frozen-main-binding-ast','exec'),scope)
b=scope['binding'];assert len(b)==18;assert not events
q={'status':'CANDIDATE_ONLY_NOT_QUALIFICATION','full_stage_bindings':b,'network_events':events,'independent_review':'PENDING_T452_SAME_UUID_FINAL93','level1_review':'PENDING_T1J_NEW_18_KEYS','append_entrypoint':'aee69098bd31c157decb53213582e3384c2669da71414eaa133f35702c2f03ef; T1J10:24 final af881af3; independent pending','old_roles_reused':False}
(req/'EXPECTED-BINDINGS.json').open('x').write(json.dumps(q,indent=2)+'\n');print(json.dumps(q,indent=2))
