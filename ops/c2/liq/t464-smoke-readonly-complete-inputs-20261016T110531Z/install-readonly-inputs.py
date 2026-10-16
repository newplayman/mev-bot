import sys,os,json,hashlib,tarfile,subprocess
from pathlib import Path
from datetime import datetime,timezone
sys.dont_write_bytecode=True
base=Path('/home/ubuntu/ohio_research/rh-smoke-ready-20261016T110531Z');base.mkdir(mode=0o700,exist_ok=False)
with tarfile.open(fileobj=sys.stdin.buffer,mode='r|') as tf:
 for m in tf:
  rel=Path(m.name)
  if not m.isfile() or rel.is_absolute() or '..' in rel.parts:raise RuntimeError('UNSAFE_MEMBER')
  dest=base/rel;dest.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
  with dest.open('xb') as f:f.write(tf.extractfile(m).read())
  dest.chmod(0o600)
for p in base.rglob('*'):
 if p.is_dir():p.chmod(0o700)
hashfile=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
inventory=json.loads((base/'INPUT-FILES-SHA256.json').read_text())
for x in inventory['files']:
 p=base/x['path'];assert hashfile(p)==x['sha256'] and p.stat().st_size==x['size_bytes'],x['path']
subprocess.run(['git','init','-q',str(base)],check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
index=json.loads((base/'git-objects/INDEX-T464.json').read_text())
for oid,x in index.items():
 raw=(base/'git-objects'/oid).read_bytes();r=subprocess.run(['git','-C',str(base),'hash-object','-t',x['type'],'-w','--stdin'],input=raw,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True);assert r.stdout.decode().strip()==oid
production=Path('/home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl');before=production.read_bytes();assert hashlib.sha256(before).hexdigest()=='81020cf021ec534c9f397c85b19e746465c2639f83aef631322b39c75f81967c'
v=base/'verification';v.mkdir(mode=0o700);(v/'readonly-ledger.jsonl').write_bytes(before);(v/'readonly-ledger.jsonl').chmod(0o600);(base/'execution').mkdir(mode=0o700)
events=[]
def guard(e,args):
 if e in ('socket.connect','socket.bind','socket.getaddrinfo'):events.append(e);raise RuntimeError('NETWORK_BLOCKED')
 if e=='open' and isinstance(args[0],str) and ('/secrets/' in args[0] or args[0].endswith('/probe_key')):raise RuntimeError('KEY_OPEN_BLOCKED')
sys.addaudithook(guard);sys.path.insert(0,str(base/'package'));import early_smoke as es
binding={k:json.loads((base/'inputs/qualification-manifest.json').read_text())[k] for k in ['stage','smoke_entry_sha256','smoke_module_sha256','create_entry_sha256','create_native_sha256','create_sender_sha256','runtime_config_sha256','runtime_sha256','source_sha256','initcode_sha256','stage_manifest_sha256','smoke_config_sha256','calldata_template_sha256','cross_sender_rules_sha256','gas_plan_sha256','asset_plan_sha256','deployment_evidence_sha256','candidate_manifest_sha256']}
trust=base/'package/REVIEW-T1-RH-STANDING-R2-20261014T1935Z.md';es.SmokeBundle(base/'package').verify();q=es.SmokeQualification(base/'inputs/qualification-manifest.json',binding,trusted_root_path=trust,trusted_root_sha256=hashfile(trust)).check();assert q['state']=='ACCEPT',q
plan=json.loads((base/'inputs/gas-plan.json').read_text());gp=base/'gas-review/GAS-BOUND-REVIEW.json';gas_prov=es.ce.verify_review_provenance(gp,json.loads(gp.read_text()),plan,author=es.AUTHOR)
proof=es.nw.BootstrapProof.load(base/'package/bootstrap-evidence');events_loaded,state=es.nw.NativeWeiLedger(v/'readonly-ledger.jsonl')._load();assert state['events']==6 and state['next_nonce']==319 and not state['unknown'] and state['envelope_spent_wei']==70145101650000
preview=es.nw.NativeWeiLedger(v/'readonly-ledger.jsonl').evaluate(today='2026-10-16',observed_latest=319,observed_pending=319,stage='smoke',new_cost=30000000000000,balance=1798090000727195,daily_proof=proof)
assert production.read_bytes()==before and not events
argv=json.loads((base/'EXACT-COMMANDS.json').read_text());assert not Path(argv['readonly_argv'][argv['readonly_argv'].index('--out')+1]).exists()
result={'status':'INPUTS_ASSEMBLED_STATIC_CHECKS_PASS_WAIT_T1J_CLI_APPROVAL','base':str(base),'utc':datetime.now(timezone.utc).isoformat(),'inventory_files':len(inventory['files']),'git_objects':len(index),'qualification':q,'gas_review_provenance':gas_prov,'gas_plan_sha256':hashfile(base/'inputs/gas-plan.json'),'daily_bootstrap':{'utc_day':proof.utc_day,'proof_sha256':proof.proof_sha256,'baseline_nonce':proof.baseline_nonce,'covered_through_nonce':proof.covered_through_nonce,'envelope_spent_wei':proof.envelope_spent_wei,'proof_file_sha256':hashfile(base/'package/bootstrap-evidence/daily-bootstrap-proof.json')},'ledger_sha256':hashlib.sha256(before).hexdigest(),'ledger_state':state,'preview_at_max_smoke_cap':preview,'production_ledger_unchanged':True,'network_events':events,'production_lock':False,'key_read':False,'sign':False,'send':False,'cli_executed':False,'readonly_output_not_created':True,'exact_commands_sha256':hashfile(base/'EXACT-COMMANDS.json')}
with (base/'INPUT-STATIC-CHECK.json').open('x') as f:json.dump(result,f,indent=2)
print(json.dumps(result,sort_keys=True))
