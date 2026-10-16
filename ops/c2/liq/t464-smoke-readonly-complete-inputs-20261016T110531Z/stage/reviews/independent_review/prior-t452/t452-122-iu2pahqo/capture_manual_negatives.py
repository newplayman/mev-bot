import json,subprocess,sys
from pathlib import Path
run=Path(__file__).parent;candidate=run/'candidate';guard=candidate/'network-guard';manual=run/'manual_negative_examples.py';out=run
baseenv={'PYTHONPATH':str(guard),'PATH':'/bin:/usr/bin:/usr/sbin:/sbin','TMPDIR':str(run/'retained-tempdirs'),'TEMP':str(run/'retained-tempdirs'),'TMP':str(run/'retained-tempdirs'),'PYTHONDONTWRITEBYTECODE':'1','HOME':str(run/'isolated-home')}
p=subprocess.run([sys.executable,str(manual)],cwd=run,env=baseenv,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
for suffix,data in [('stdout',p.stdout),('stderr',p.stderr)]:
 with (out/('manual-negative.'+suffix)).open('xb') as f:f.write(data)
with (out/'manual-negative.exit').open('x',encoding='ascii') as f:f.write(str(p.returncode)+'\n')
if p.returncode: raise SystemExit(p.returncode)
manual_result=json.loads(p.stdout)
execution=json.loads((run/'TEST-EXECUTION-METADATA.json').read_text())
targeted={}
for label in ['T452-new6','T452-entry4','T452-full122']:
 stdout=(run/(label+'.stdout')).read_text()
 targeted[label]={'exit':int((run/(label+'.exit')).read_text().strip()),'test_names':[x.split(' (',1)[0] for x in stdout.splitlines() if x.startswith('test_')]}
report={'schema':'t452-negative-examples/v1','targeted_and_full_regression':targeted,'manual_fixture_counterexamples':manual_result,'additional_coverage':['T273 six tests include real saved ledger fixture seq0..4 preservation, exact target-only release, no nonce consumption, cumulative envelope preservation, duplicate native append, proof facts/tamper, other unknown preservation, generic append cannot encode not_submitted, A contract address field/numeric equality, synthetic key lowercase rejection and checksummed acceptance.','T436 four tests include positive single append + permanent absolute artifacts/perms, latest/pending/balance/chain mismatch no append, submit-audit/ledger/live path pre-RPC refusal, duplicate second entry refusal before RPC.','Manual checks add missing/moved-reference and changed artifact copies, pre-existing EVIDENCE_DIR refusal before RPC, O_EXCL filename collision no overwrite.'],'gaps_and_limits':['Tests inject FakeLock; production CLI main binds WalletLock(LOCK), but this review did not acquire or test a production lock. Direct calls to the injected helper are a runbook hazard; production may invoke only the frozen script main command.','No test or production state proves a new chain snapshot; only local FakeRpc values were used. Production requires T1J same-round review and fresh locked reconciliation.','Current code records captured_utc after its four RPC responses but has no lock_acquired_utc/snapshot_utc pair; preserve both in the production runbook and require snapshot_utc > lock_acquired_utc.'],'network_and_key_boundary':{'external_connections':0,'rpc_calls':0,'real_key_accessed':False,'synthetic_key_test_in_memory':True,'signature_or_raw_transaction_output':False,'production_ledger_or_lock_touched':False}}
pth=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t443-smoke-a-native-independent-20261016T100105Z/evidence-t452-20261016T102623Z/negative-examples.json')
with pth.open('x',encoding='utf-8') as f:json.dump(report,f,indent=2,ensure_ascii=False);f.write('\n')
print('manual exit='+str(p.returncode),'negative-json='+str(pth),'target counts='+str({k:len(v['test_names']) for k,v in targeted.items()}))
