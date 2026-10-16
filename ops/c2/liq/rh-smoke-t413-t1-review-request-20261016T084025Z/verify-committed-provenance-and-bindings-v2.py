from pathlib import Path
import sys,json,hashlib,ast,copy,types
sys.dont_write_bytecode=True
repo,req,ind=map(Path,sys.argv[1:4]);candidate=repo/'ops/c2/liq/rh-smoke-t361-negative-ni-20261016T060000Z';network_events=[]
def guard(event,args):
 if event in ('socket.connect','socket.connect_ex','socket.getaddrinfo','socket.bind'):
  network_events.append(event);raise RuntimeError('NETWORK_FORBIDDEN')
sys.addaudithook(guard);sys.path.insert(0,str(candidate));import early_smoke as es;import create_entrypoint as ce
j=json.loads((req/'INDEPENDENT-COMMITTED.json').read_text());r=json.loads((ind/'review.json').read_text());prov=ce.verify_review_provenance(ind/'review.json',r,{'art_git_commit':j['commit'],'art_review_path':j['review_path']},author=es.AUTHOR)
e=json.loads((req/'EXPECTED-BINDINGS.json').read_text());tree=ast.parse((candidate/'early_smoke.py').read_text());main=next(n for n in tree.body if isinstance(n,ast.FunctionDef)and n.name=='main');nodes=[]
for n in ast.walk(main):
 if isinstance(n,ast.Assign)and any(isinstance(t,ast.Name)and t.id in ('bundle','binding')for t in n.targets):nodes.append(n)
 elif isinstance(n,ast.Expr)and isinstance(n.value,ast.Call)and isinstance(n.value.func,ast.Attribute)and isinstance(n.value.func.value,ast.Name)and n.value.func.value.id=='binding'and n.value.func.attr=='update':nodes.append(n)
nodes.sort(key=lambda x:(x.lineno,x.col_offset));assert len(nodes)==3
scope=dict(vars(es));scope.update(root=candidate,a=types.SimpleNamespace(gas_plan=req/'materials/gas-plan.json',asset_plan=req/'materials/asset-plan.json',deployment_evidence=req/'materials/deployment-evidence.json'));exec(compile(ast.fix_missing_locations(ast.Module(body=copy.deepcopy(nodes),type_ignores=[])),'frozen-main-binding-ast','exec'),scope)
b=scope['binding'];assert len(b)==18 and b==e['full_stage_bindings'];assert all(r[k]==v for k,v in b.items());assert r['role']=='independent_review'and r['verdict']=='ACCEPT'
plan=json.loads((req/'materials/gas-plan.json').read_text());rp=(req/'materials'/plan['gas_bound_review_path']).resolve(strict=True);gasprov=ce.verify_review_provenance(rp,json.loads(rp.read_text()),plan,author=es.AUTHOR);assert not network_events
print(json.dumps({'status':'ACCEPT_COMMITTED_INDEPENDENT_PROVENANCE_AND_REQUEST_BINDINGS','full_bindings_count':len(b),'independent_provenance':prov,'gas_review_provenance':gasprov,'source_manifest_count':len(json.loads((candidate/es.SOURCE_MANIFEST).read_text())['files']),'material_copies_match_signed_18_keys':True,'network_events':network_events,'level1_issued':False,'key_read':False,'signed':False,'sent':False},indent=2))
