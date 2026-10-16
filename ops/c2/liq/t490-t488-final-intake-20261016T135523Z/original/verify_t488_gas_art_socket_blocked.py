from pathlib import Path
import hashlib,importlib,importlib.util,json,sys,types,socket,subprocess,urllib.request,http.client
OUT=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t443-smoke-a-native-independent-20261016T100105Z/evidence-t488-20261016T133705Z')
ROOT=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t443-smoke-a-native-independent-20261016T100105Z/evidence-t488-20261016T133705Z/t488-test-copy-v3-yidskfua')
CANDIDATE=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t473-terminal-reload-fix-20261016T115027Z')
GAS=OUT/'gas-materials'; attempts=[]
def blocked(*args,**kwargs):attempts.append('socket/http denied');raise RuntimeError('T488_EXTERNAL_NETWORK_DENIED')
for target,name in [(socket,'socket'),(socket,'socketpair'),(socket,'create_connection'),(socket,'getaddrinfo'),(socket,'gethostbyname'),(urllib.request,'urlopen'),(http.client.HTTPConnection,'connect'),(http.client.HTTPSConnection,'connect')]:
 try:setattr(target,name,blocked)
 except Exception:pass
def audit(event,args):
 if event in ('socket.connect','socket.sendto','socket.getaddrinfo','socket.gethostbyname'):attempts.append(event);raise RuntimeError('T488_EXTERNAL_NETWORK_DENIED')
sys.addaudithook(audit);sys.path.insert(0,str(ROOT))
import early_smoke as es,create_entrypoint as ce
class NarrowEnv:
 def items(self):return [('PATH','/usr/bin:/bin:/usr/local/bin')]
ce.REVIEW_REPOSITORY=CANDIDATE;ce.os=types.SimpleNamespace(environ=NarrowEnv())
plan=json.loads((GAS/'inputs/gas-plan.json').read_text());review_path=GAS/'gas-review/GAS-BOUND-REVIEW.json';review=json.loads(review_path.read_text())
verified=ce.verify_review_provenance(review_path,review,plan,author=es.AUTHOR)
obj={'schema':'t488-gas-review-provenance-socket-blocked/v1','status':'PASS','candidate_code_loaded_from':'t488-test-copy-v3-yidskfua/create_entrypoint.py','candidate_code_sha256':es.hash_file(ROOT/'create_entrypoint.py'),'candidate_repository_for_git_provenance':str(CANDIDATE),'gas_plan_sha256':es.hash_file(GAS/'inputs/gas-plan.json'),'gas_bound_review_sha256':es.hash_file(review_path),'art_git_commit':plan['art_git_commit'],'art_review_path':plan['art_review_path'],'verified_provenance':verified,'gas_rules_sha256':plan['gas_rules_sha256'],'gas_rules_canonical_sha256':es.canonical_sha(plan['gas_rules']),'expected_gas_rules_sha256':'45e5024d549a6ea08665805c6432ff3bc07fda77fab171377182ce6def6a7f8f','all_caps_match':plan['gas_rules_sha256']=='45e5024d549a6ea08665805c6432ff3bc07fda77fab171377182ce6def6a7f8f','socket_blocked':True,'network_attempt_count':len(attempts),'network_attempts':attempts,'environment_fields_passed_to_verified_git':'PATH only'}
p=OUT/'GAS-ART-PROVENANCE-SOCKET-BLOCKED.json'
with p.open('x',encoding='utf-8') as f:json.dump(obj,f,ensure_ascii=False,indent=2,sort_keys=True);f.write('\n')
print(json.dumps({'status':obj['status'],'art_commit':obj['art_git_commit'],'network_attempt_count':len(attempts),'sha256':es.hash_file(p)},sort_keys=True))
