from pathlib import Path
import json,hashlib,stat
b=Path('/home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z');h=lambda p:hashlib.sha256(p.read_bytes()).hexdigest();inv=json.loads((b/'INPUT-FILES-SHA256.json').read_text());bad=[]
for e in inv['files']:
 p=b/e['path']
 if h(p)!=e['sha256'] or p.stat().st_size!=e['size_bytes']:bad.append(e['path'])
a=json.loads((b/'EXACT-COMMANDS.json').read_text());r=a['readonly_argv'];l=a['future_live_argv_not_executed'];diff=[r[i-1] for i in range(len(r)) if r[i]!=l[i]]
prod=Path('/home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl');snap=b/'verification/readonly-ledger.jsonl';s=json.loads((b/'INPUT-STATIC-CHECK.json').read_text());outputs=[Path(x[x.index('--out')+1]) for x in [r,l]]
o={'base':str(b),'base_mode':oct(stat.S_IMODE(b.stat().st_mode)),'inventory_count':len(inv['files']),'inventory_bad':bad,'argv_diff_flags':diff,'five_sha':{n:h(b/'inputs'/n) for n in a['five_input_sha256']},'exact_commands_sha256':h(b/'EXACT-COMMANDS.json'),'static_check_sha256':h(b/'INPUT-STATIC-CHECK.json'),'prod_sha256':h(prod),'readonly_copy_sha256':h(snap),'prod_rows':len(prod.read_bytes().splitlines()),'readonly_rows':len(snap.read_bytes().splitlines()),'outputs_exist':[p.exists() for p in outputs],'static_status':s['status'],'static_qualification':s['qualification']['state'],'static_events':s['ledger_state']['events'],'static_unknown':s['ledger_state']['unknown'],'static_next_nonce':s['ledger_state']['next_nonce'],'proof_sha256':h(b/'package/bootstrap-evidence/daily-bootstrap-proof.json'),'rpc':0,'key_read':False,'production_lock':False,'write':False,'cli':False}
assert not bad and len(inv['files'])==476 and set(diff)=={'--mode','--out','--ledger','--lock'} and o['prod_sha256']==o['readonly_copy_sha256']=='1094b19c3dc96e9707f36b4008859c69ad7abf5b835d79563466618cc58546a2' and not any(o['outputs_exist']) and o['static_events']==9 and not o['static_unknown'] and o['static_next_nonce']==319
print(json.dumps(o,sort_keys=True))
