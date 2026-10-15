from pathlib import Path
import json,hashlib,collections
r=Path('/data2/liq-nc-top10-xhigh2-20261015T194824Z');o=r/'out';mraw=(o/'manifest.final.json').read_bytes();m=json.loads(mraw);bad=[]
for x in m['files']:
 p=r/x['path']
 if not p.is_file() or p.stat().st_size!=x['bytes'] or hashlib.sha256(p.read_bytes()).hexdigest()!=x['sha256']:bad.append(x['path'])
rows=[json.loads(x) for x in (o/'rows.constrained.jsonl').read_text().splitlines()];res=json.loads((o/'RESULT.constrained.json').read_text());ninth=next(x for x in rows if x['rank']==9)
names=['REPORT-CN.constrained.md','RESULT.constrained.json','rows.constrained.jsonl','spotcheck_constrained.jsonl','024-entrypoint-constrained.exit','025-tests-constrained.exit','025b-method-tests-constrained.exit','026-spotcheck-constrained.exit'];refs=[]
for n in names:
 p=o/n;refs.append({'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'bytes':p.stat().st_size})
z={'manifest_sha256':hashlib.sha256(mraw).hexdigest(),'manifest_entries':len(m['files']),'manifest_mismatches':bad,'refs':refs,'final_counts':dict(collections.Counter(x['classification'] for x in rows)),'result':res,'ninth':{'rank':9,'tx':ninth['tx'],'block_number':ninth['block_number'],'transaction_index':ninth['transaction_index'],'classification':ninth['classification'],'selection_score_usd':ninth['selection_score_usd'],'selection_score_use':ninth['selection_score_use'],'capital_source_evidence':ninth['capital_source_evidence'],'evidence':ninth['evidence'],'gas_used':ninth['gas_used'],'effective_gas_price_wei':ninth['effective_gas_price_wei'],'gas_fee_wei':ninth['gas_fee_wei']},'new_rpc':0}
print(json.dumps(z,ensure_ascii=False,indent=2))
