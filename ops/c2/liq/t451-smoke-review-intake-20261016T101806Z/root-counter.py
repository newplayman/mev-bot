from pathlib import Path
import sys,json,importlib.util,hashlib
sys.dont_write_bytecode=True
root=Path(__file__).resolve().parent
repo=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3')
new=repo/'ops/c2/liq/rh-smoke-t273-nonsubmitted-checksum-20261016T094022Z'
old=repo/'ops/c2/liq/rh-smoke-t361-negative-ni-20261016T060000Z'
fixture=(new/'test-fixtures/production-ledger-readonly-copy.jsonl').read_bytes()
class FakeHeld:held=True
results=[]
for name,src in [('old',old/'native_wei.py'),('new',new/'native_wei.py')]:
 spec=importlib.util.spec_from_file_location('root_counter_'+name,src);m=importlib.util.module_from_spec(spec);sys.modules[spec.name]=m;spec.loader.exec_module(m)
 p=root/(name+'-ledger-copy.jsonl');p.open('xb').write(fixture);ledger=m.NativeWeiLedger(p)
 _,before=ledger._load(allow_pending=True)
 event=ledger.append({'event':'settle','reservation_id':'rh-smoke-3e5ddb0623504d39ae0f19e9e2a85ccb','actual_fee_wei':0,'reverted':False},lock_token=FakeHeld())
 _,after=ledger._load(allow_pending=True)
 try:ledger._load();outcome='ACCEPT'
 except Exception as e:outcome=type(e).__name__+':'+str(e)
 results.append({'source':str(src),'source_sha256':hashlib.sha256(src.read_bytes()).hexdigest(),'before_nonce':before['next_nonce'],'after_nonce':after['next_nonce'],'unknown':after['unknown'],'ordinary_load_after':outcome,'append_event':event.get('event'),'lock_object':'FakeHeld.held=True; not a real production lock','scope':'offline copied5lines only; generic settle path, not append_not_submitted'})
(root/'ROOT-SETTLE-COMPARISON.json').open('x').write(json.dumps(results,indent=2)+'\n');print(json.dumps(results,indent=2))
