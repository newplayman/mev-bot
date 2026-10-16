from pathlib import Path
import sys,json,hashlib,shutil,ast,copy,types,datetime
sys.dont_write_bytecode=True
repo=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3');out=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/rh-smoke-final-materials-t412-20261016T082557Z');src=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t405-smoke-materials-20261016T080052Z/evidence-20261016T080052Z');cand=repo/'ops/c2/liq/rh-smoke-t361-negative-ni-20261016T060000Z';gasroot=repo/'ops/c2/liq/t404-smoke-gas-root-accepted-20261016T075939Z'
network_attempts=[]
def audit(event,args):
 if event in ('socket.connect','socket.connect_ex','socket.getaddrinfo','socket.bind'):
  network_attempts.append(event);raise RuntimeError('OFFLINE_NETWORK_FORBIDDEN')
sys.addaudithook(audit)
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
old=json.loads((src/'SHA-MANIFEST.json').read_text());assert all(sha(src/x['path'])==x['sha256']for x in old['files'])
mat=out/'materials';mat.mkdir();rev=out/'gas-review';rev.mkdir()
for n in ['GAS-BOUND-REVIEW.json','executor-dispatch.json','executor-output.txt']:shutil.copyfile(gasroot/n,rev/n)
for n in ['asset-plan.json','deployment-evidence.json','cross-sender-ledger.json','create-closeout-archive.json']:shutil.copyfile(src/'materials'/n,mat/n)
plan=json.loads((src/'materials/gas-plan.json').read_text());before=dict(plan);plan['gas_bound_review_path']='../gas-review/GAS-BOUND-REVIEW.json';(mat/'gas-plan.json').open('x').write(json.dumps(plan,sort_keys=True,indent=2)+'\n')
assert {k:v for k,v in plan.items()if k!='gas_bound_review_path'}=={k:v for k,v in before.items()if k!='gas_bound_review_path'}
sys.path.insert(0,str(cand));import early_smoke as es;import create_entrypoint as ce
review=json.loads((rev/'GAS-BOUND-REVIEW.json').read_text());provenance=ce.verify_review_provenance(rev/'GAS-BOUND-REVIEW.json',review,plan,author=es.AUTHOR)
main=next(n for n in ast.parse((cand/'early_smoke.py').read_text()).body if isinstance(n,ast.FunctionDef)and n.name=='main')
nodes=[]
for n in ast.walk(main):
 if isinstance(n,ast.Assign)and any(isinstance(t,ast.Name)and t.id in ('bundle','binding')for t in n.targets):nodes.append(n)
 elif isinstance(n,ast.Expr)and isinstance(n.value,ast.Call)and isinstance(n.value.func,ast.Attribute)and isinstance(n.value.func.value,ast.Name)and n.value.func.value.id=='binding'and n.value.func.attr=='update':nodes.append(n)
nodes.sort(key=lambda n:(n.lineno,n.col_offset));assert len(nodes)==3
g=dict(vars(es));g.update(root=cand,a=types.SimpleNamespace(gas_plan=mat/'gas-plan.json',asset_plan=mat/'asset-plan.json',deployment_evidence=mat/'deployment-evidence.json'))
exec(compile(ast.fix_missing_locations(ast.Module(body=copy.deepcopy(nodes),type_ignores=[])),'frozen-early-smoke-main-binding-only','exec'),g)
binding=g['binding'];assert len(binding)==18
static={k:v for k,v in binding.items()if k not in ['gas_plan_sha256','asset_plan_sha256','deployment_evidence_sha256','candidate_manifest_sha256']}
trust='REVIEW-T1-RH-STANDING-R2-20261014T1935Z.md';assert(cand/trust).is_file()
expected={'schema':'rh-smoke-expected-bindings.v1','stage':'smoke','candidate_root':str(cand),'full_stage_bindings':binding,'static_stage_bindings':static,'trusted_root_file':trust,'trusted_root_sha256':sha(cand/trust),'independent_review_sha256':None,'status':'WAIT_NEW_18_KEY_NONAUTHOR_REVIEW','bindings_source_ast_lines':[n.lineno for n in nodes],'binding_source_sha256':sha(cand/'early_smoke.py'),'cross_sender_ledger_sha256':sha(mat/'cross-sender-ledger.json'),'closeout_archive_sha256':sha(mat/'create-closeout-archive.json'),'gas_review_provenance':provenance,'material_assembler_origin':{'task':'T405','model':'gemini-3.8-flash','actual_pid':15604,'identity_kind':'known CLI executor PID, no native UUID asserted'},'metadata_finalizer':'c2-liq root; only portable review path and recomputed bindings; not independent review','code_author_uuid':es.AUTHOR,'candidate_source_manifest_entries':len(json.loads((cand/es.SOURCE_MANIFEST).read_text())['files'])}
(out/'EXPECTED-BINDINGS.json').open('x').write(json.dumps(expected,indent=2,sort_keys=True)+'\n')
(out/'PORTABLE-DELTA.json').open('x').write(json.dumps({'source_t405_sha_records':len(old['files']),'source_t405_full_sha_matches':len(old['files']),'only_plan_field_changed':'gas_bound_review_path','before':before['gas_bound_review_path'],'after':plan['gas_bound_review_path'],'old_gas_plan_sha256':sha(src/'materials/gas-plan.json'),'new_gas_plan_sha256':sha(mat/'gas-plan.json'),'other_material_bytes_identical':all((mat/n).read_bytes()==(src/'materials'/n).read_bytes()for n in ['asset-plan.json','deployment-evidence.json','cross-sender-ledger.json','create-closeout-archive.json']),'network_attempts':network_attempts,'original_provenance_verified':provenance},indent=2)+'\n')
print(json.dumps({'status':'MATERIALS_FINALIZED_WAIT_18KEY_REVIEW','bindings_count':len(binding),'gas_plan_sha256':sha(mat/'gas-plan.json'),'expected_bindings_sha256':sha(out/'EXPECTED-BINDINGS.json'),'source_manifest_entries':expected['candidate_source_manifest_entries'],'provenance_ok':provenance['review_sha256']==plan['gas_bound_review_sha256'],'network_attempts':network_attempts},indent=2))
