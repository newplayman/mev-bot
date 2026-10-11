#!/usr/bin/env python3
"""Reconstruct GHN sample pricing evidence from immutable RPC and source raw bodies."""
from __future__ import annotations
import argparse, hashlib, json
from decimal import Decimal, getcontext
from pathlib import Path
from tools.onchain_research.ghn_sample_net import CASES, run as rebuild_source

DATA=Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/ghn_sample_net')
GEN=Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/gh_rh_incumbent')
RAW=GEN/'final-repair/repair-out8'
BLOCKS=(82204615,82460259)
POOLS=('0x0a2121a50a09ed0796ae81f9c53ff9398355a398','0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca')
TRANSFER='0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef'
V4_SWAP='0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f'

def sha(b): return hashlib.sha256(b).hexdigest()
def canon(x): return json.dumps(x,sort_keys=True,separators=(',',':')).encode()
def read_json(p): return json.loads(Path(p).read_text())
def decode_abi_string(value):
    try:
        raw=bytes.fromhex(value[2:]); offset=int.from_bytes(raw[:32],'big'); length=int.from_bytes(raw[offset:offset+32],'big')
        return raw[offset+32:offset+32+length].decode('utf-8')
    except Exception: return 'UNKNOWN_DECODE'

def verify_evidence_file(path):
    doc=read_json(path); verified=[]; seen=set()
    for item in doc['evidence']:
        if item['request_id'] in seen: raise ValueError('duplicate request ID in evidence')
        seen.add(item['request_id']); raw=Path(item['raw_pointer']).read_bytes()
        if sha(raw)!=item['body_sha256'] or len(raw)!=item['response_bytes']: raise ValueError('raw response SHA/length mismatch')
        payload=canon({'jsonrpc':'2.0','id':item['request_id'],'method':item['method'],'params':item['params']})
        if sha(payload)!=item['request_body_sha256']: raise ValueError('request body reconstruction mismatch')
        rpc=json.loads(raw)
        if rpc.get('id')!=item['response_id'] or item['response_id']!=item['request_id']: raise ValueError('raw JSON-RPC ID mismatch')
        if rpc.get('result')!=item.get('result') or rpc.get('error')!=item.get('rpc_error'): raise ValueError('summary disagrees with raw RPC body')
        if item['status']!=200: raise ValueError('non-200 RPC body')
        verified.append((item,rpc))
    return doc,verified

def verify_task_ledger(all_rows):
    ledger=DATA/'rpc/ledger.jsonl'; rows=[json.loads(x) for x in ledger.read_text().splitlines() if x.strip()]
    pre={}; post={}
    for r in rows:
        table=pre if r['state']=='pre' else post if r['state']=='post' else None
        if table is None or r['request_id'] in table: raise ValueError('invalid/duplicate pre-post ledger state')
        table[r['request_id']]=r
    if set(pre)!=set(post): raise ValueError('unpaired request pre/post record')
    expected={x['request_id']:x for x,rpc in all_rows}
    if set(expected)!=set(pre): raise ValueError('ledger request IDs do not match raw evidence')
    for rid,item in expected.items():
        a,b=pre[rid],post[rid]
        for row in (a,b):
            if row.get('method')!=item['method'] or row.get('params')!=item['params'] or row.get('request_body_sha256')!=item['request_body_sha256']:
                raise ValueError('pre/post params/request binding mismatch')
        if b.get('response_id')!=item['response_id'] or b.get('body_sha256')!=item['body_sha256'] or b.get('raw_pointer')!=item['raw_pointer']:
            raise ValueError('ledger response ID/body pointer mismatch')
    budget_path=GEN/'range-budget/journal.jsonl'; budget=[json.loads(x) for x in budget_path.read_text().splitlines() if x.strip()]
    reserves={}; completes={}; baseline_req=0; baseline_bytes=0
    for row in budget:
        if row['type']=='baseline': baseline_req+=int(row['requests']); baseline_bytes+=int(row['bytes'])
        elif row['type']=='reserve':
            if row['request_id'] in reserves: raise ValueError('duplicate shared budget reserve')
            reserves[row['request_id']]=int(row['reserve_bytes'])
        elif row['type']=='complete':
            rid=row['request_id']
            if rid in completes or rid not in reserves: raise ValueError('invalid shared budget completion')
            if int(row['reserved_bytes'])!=reserves[rid] or int(row['actual_bytes'])>reserves[rid]: raise ValueError('budget byte settlement mismatch')
            completes[rid]=int(row['actual_bytes'])
    if set(expected)-set(reserves) or set(expected)-set(completes): raise ValueError('task requests are not fully budget-settled')
    return {'ledger_path':str(ledger),'ledger_sha256':sha(ledger.read_bytes()),'request_count':len(pre),
       'pre_count':len(pre),'post_count':len(post),'budget_path':str(budget_path),'budget_sha256':sha(budget_path.read_bytes()),
       'shared_requests_including_baseline':baseline_req+len(reserves),
       'shared_bytes_including_baseline':baseline_bytes+sum(completes.get(k,v) for k,v in reserves.items()),
       'task_request_count':len(expected),'task_actual_bytes':sum(completes[rid] for rid in expected)}

def verify_exact_block_headers(headers_doc, source_cases):
    expected={c['block']:c['block_hash'].lower() for c in source_cases}; got={}
    for item in headers_doc['evidence']:
        if item['method']!='eth_getBlockByNumber': raise ValueError('unexpected header evidence method')
        result=item['result']; n=int(item['params'][0],16)
        if int(result['number'],16)!=n or n not in BLOCKS: raise ValueError('header block number mismatch')
        got[n]=result
    if set(got)!=set(BLOCKS): raise ValueError('missing exact block header')
    for n,h in got.items():
        if h['hash'].lower()!=expected[n]: raise ValueError('header hash disagrees with source block raw')
    return got

def audit_rpc_bundle(evidence_path, header_path):
    evidence, rows=verify_evidence_file(evidence_path); headers, hrows=verify_evidence_file(header_path)
    token_doc, trows=verify_evidence_file(DATA/'rpc-token-evidence.json')
    all_rows=rows+hrows+trows
    task_ledger=verify_task_ledger(all_rows)
    code_groups=[('initial-26.py',rows),('header-2.py',hrows),('token-5.py',trows)]
    snapshot_root=DATA/'rpc/code-snapshot'
    code_bindings=[]; code_sources=[]
    for name,group in code_groups:
        snapshot=snapshot_root/name; code_sha=sha(snapshot.read_bytes())
        code_sources.append({'path':str(snapshot),'sha256':code_sha,
          'provenance':'reconstructed from sequential source edits; initial run ledger did not embed code SHA' if name=='initial-26.py' else 'saved exact source snapshot for this request batch'})
        for item,rpc in group:
            code_bindings.append({'request_id':item['request_id'],'request_method':item['method'],'request_params':item['params'],
              'request_body_sha256':item['request_body_sha256'],'response_id':item['response_id'],
              'response_body_sha256':item['body_sha256'],'collector_code_sha256':code_sha})
    chain=[rpc['result'] for item,rpc in rows if item['method']=='eth_chainId']
    if chain!=['0x1237']: raise ValueError('raw chainId gate missing or wrong')
    source_for_headers=rebuild_source(RAW)
    block_headers=verify_exact_block_headers(headers,source_for_headers)
    by_key={}; duplicate_params=[]
    for item,rpc in rows+trows:
        key=(item['method'],canon(item['params']))
        if key in by_key:
            duplicate_params.append({'method':item['method'],'params':item['params'],'duplicate_request_id':item['request_id'],
                                     'reused_request_id':by_key[key]['request_id']})
        else: by_key[key]={'result':rpc['result'],'request_id':item['request_id']}
    def get(method,params):
        try: return by_key[(method,canon(params))]['result']
        except KeyError: raise ValueError('required RPC evidence missing: '+method+' '+str(params))
    pool_data=[]
    for pool in POOLS:
        code=get('eth_getCode',[pool,hex(82460259)])
        token0=get('eth_call',[{'to':pool,'data':'0x0dfe1681'},hex(82460259)])
        token1=get('eth_call',[{'to':pool,'data':'0xd21220a7'},hex(82460259)])
        factory=get('eth_call',[{'to':pool,'data':'0xc45a0155'},hex(82460259)])
        slot=get('eth_call',[{'to':pool,'data':'0x3850c7bd'},hex(82460259)])
        if len(code)<4 or not all(isinstance(x,str) and x.startswith('0x') for x in (token0,token1,factory,slot)):
            raise ValueError('pool raw call returned invalid shape')
        t0='0x'+token0[-40:].lower(); t1='0x'+token1[-40:].lower(); decimal_values=[]
        for token in (t0,t1):
            dec=get('eth_call',[{'to':token,'data':'0x313ce567'},hex(82460259)])
            decimal_values.append(int(dec,16))
        # slot0 returns sqrtPriceX96 first; retain exact rational without presenting it as USD.
        sqrt_x96=int(slot[2:66],16)
        if not sqrt_x96: raise ValueError('zero sqrtPriceX96 cannot define a spot ratio')
        ratio=Decimal(sqrt_x96)**2/(Decimal(2)**192)* (Decimal(10)**(decimal_values[0]-decimal_values[1]))
        pool_data.append({'emitter':pool,'block':82460259,'block_hash':block_headers[82460259]['hash'],
          'code_sha256':sha(bytes.fromhex(code[2:])),'token0':t0,'token1':t1,'decimals0':decimal_values[0],
          'decimals1':decimal_values[1],'factory_return':factory.lower(),'slot0_raw':slot,
          'sqrt_price_x96':str(sqrt_x96),'token1_per_token0_spot':format(ratio,'.18g'),
          'valuation_kind':'same-block pool-state spot MTM ratio; not executable quote or USD price',
          'factory_protocol_identity':'UNKNOWN; returned factory address is not an official deployment proof'})
    v4manager='0x8366a39cc670b4001a1121b8f6a443a643e40951'
    v4_code=get('eth_getCode',[v4manager,hex(82204615)])
    token_decimals={}
    token_symbols={}
    token_code_hashes={}
    for item,rpc in rows+trows:
        if item['method']=='eth_call' and item['params'][0].get('data')=='0x313ce567':
            token=item['params'][0]['to'].lower(); token_decimals[token]=int(rpc['result'],16)
        if item['method']=='eth_call' and item['params'][0].get('data')=='0x95d89b41':
            token=item['params'][0]['to'].lower(); token_symbols[token]={'raw':rpc['result'],'decoded_hint':decode_abi_string(rpc['result'])}
        if item['method']=='eth_getCode':
            token=item['params'][0].lower(); token_code_hashes[token]=sha(bytes.fromhex(rpc['result'][2:]))
    if not v4_code or not token_decimals: raise ValueError('V4 emitter/token raw checks missing')
    source_cases=source_for_headers
    source_manifest=RAW/'manifest.json'; source_ledger=RAW/'rpc_ledger.jsonl'; source_replay=RAW/'replay.json'
    refs=[]; uniq={}
    for case in source_cases:
        for key,ref in case['raw'].items():
            body=Path(ref['raw_pointer']).read_bytes(); refs.append(ref)
            uniq.setdefault(sha(body),ref['raw_pointer'])
    tx_receipts={}
    for case in source_cases:
        receipt_ref=case['raw']['receipt']; raw=json.loads(Path(receipt_ref['raw_pointer']).read_text())['result']
        tx_receipts[case['tx_hash']]=raw
    cases=[]
    for case in source_cases:
        receipt=tx_receipts[case['tx_hash']]
        v4ids=sorted({x['topics'][1].lower() for x in receipt['logs'] if x['topics'] and x['topics'][0].lower()==V4_SWAP})
        flow=case['flows_by_endpoint']
        cases.append({'tx_hash':case['tx_hash'],'block':case['block'],'block_hash':case['block_hash'],'tx_index':case['tx_index'],
          'from':case['from'],'to':case['to'],'from_assets_integer':flow['from'],'to_assets_integer':flow['to'],
          'native_net_wei_by_endpoint':flow['native_wei'],'execution_gas_wei':flow['fee_wei'],'gas_currency':'RH native asset; identity is not asserted as ETH',
          'l1_fee_wei':'UNKNOWN' if flow['l1_fee_wei'] is None else flow['l1_fee_wei'],
          'recipient_attribution':'UNKNOWN; no ownership linkage proves to/trace recipients share a beneficiary',
          'v4_pool_ids':v4ids,'v4_pool_token_mapping':'UNKNOWN; manager emitter has code but poolId-to-token mapping is unproven',
          'usd_mtm':'UNKNOWN','strict_realized_net_usd':'UNKNOWN; no beneficiary-linked cash settlement and complete fee basis',
          'raw':case['raw']})
    return {'status':'PARTIAL','sample_scope':{'transactions':len(cases),'blocks':list(BLOCKS),'not_full_wave_or_week':True},
      'cases':cases,'same_block_pool_state_spot':pool_data,
      'v4_manager':{'address':v4manager,'block':82204615,'block_hash':block_headers[82204615]['hash'],'code_sha256':sha(bytes.fromhex(v4_code[2:])),
         'transfer_token_decimals':token_decimals,'protocol_deployment_identity':'UNKNOWN','poolId_mapping':'UNKNOWN'},
      'candidate_token_checks':{'block':82460259,'decimals':token_decimals,'symbol_responses':token_symbols,
         'symbol_is_identity_evidence':False,'code_sha256':token_code_hashes},
      'pricing_conclusion':'Exact-block V3-style spot token ratios are evidenced for the two logged emitters in block 82460259. USD price/bounds are UNKNOWN because token canonical identity and trusted RH WETH/USDC pool are unproven. No same-block executable quote was established.',
      'cash_conclusion':'Strict realized net USD UNKNOWN. Noncash inventory marked from spot ratios remains MTM, never realized cash.',
      'repeated_new_request_params':duplicate_params,
      'source_binding':{'source_root':str(RAW),'manifest_sha256':sha(source_manifest.read_bytes()),
        'ledger_sha256':sha(source_ledger.read_bytes()),'replay_sha256':sha(source_replay.read_bytes()),
        'source_raw_references':len(refs),'unique_source_response_bodies':len(uniq),
        'unique_source_body_sha256':sorted(uniq),'source_raw_pointers':[{'role':r['request_method'],'pointer':r['raw_pointer'],'request_params':r['request_params'],
          'request_sha256':r['request_sha256'],'response_id':r['response_id'],'body_sha256':r['body_sha256']} for r in refs]},
      'new_rpc_binding':{'endpoint':evidence['endpoint'],'chain_id':'0x1237','rpc_count':len(all_rows),'request_ledger':str(DATA/'rpc/ledger.jsonl'),
        'raw_root':str(DATA/'rpc/raw'),'request_sha256_response_id_body_sha256_verified_from_raw':True,
        'collector_source_sha256':sha(Path('tools/onchain_research/ghn_sample_net_rpc.py').read_bytes()),
        'collector_code_sources':code_sources,'request_code_bindings':code_bindings,
        'audit_source_sha256':sha(Path(__file__).read_bytes()),'task_ledger':task_ledger},
      'source_accounting_code_sha256':sha(Path('tools/onchain_research/gen_gh_rh_incumbent.py').read_bytes()),
      'baseline_comparison':{'pointer':'docs/onchain-research/gen/GH_RH_INCUMBENT_CN.md','p3_estimate_usd_net':2450.61,
        'p3_hours':22.64,'actual_vs_estimate_delta':'UNKNOWN; the P3 number is an estimated MTM portfolio aggregate, while strict realized sample USD is UNKNOWN'},
      'gaps':['No canonical RH WETH/USDC addresses and verified same-block pool located in local P3 evidence','V4 poolId/hooks and token mapping UNKNOWN',
        'Recipient ownership/beneficiary consolidation UNKNOWN','L1 fee field/chain fee rule UNKNOWN','Infrastructure cost UNKNOWN; G015 disposition UNKNOWN',
        'No sample extrapolation to P3 fleet 10.6k/day, Bitquery 46k/day, capture rate, or weekly volume'],
      'excluded':['No broad chain scan','No mainnet price or stablecoin peg','No symbol-only token identity','No inventory MTM described as realized cash']}

def build(out):
    out=Path(out)
    if out.exists(): raise FileExistsError('refusing to overwrite prior output: '+str(out))
    rpc=DATA/'rpc-evidence.json'; headers=DATA/'rpc-header-evidence.json'; token=DATA/'rpc-token-evidence.json'
    result=audit_rpc_bundle(rpc,headers)
    out.mkdir(parents=True)
    # Copy derived output only; immutable original bodies stay in the task DATA raw root.
    output=out/'sample_net.json'; blob=(json.dumps(result,indent=2,sort_keys=True)+'\n').encode(); output.write_bytes(blob)
    manifest={'status':result['status'],'output_path':str(output),'output_sha256':sha(blob),
      'collector_stdout_sha256':sha((DATA/'rpc/collector-stdout-captured.json').read_bytes()),
      'header_stdout_sha256':sha((DATA/'rpc/header-stdout-captured.json').read_bytes()),
      'token_stdout_sha256':sha((DATA/'rpc/token-stdout-captured.json').read_bytes()),'rpc_evidence_sha256':sha(rpc.read_bytes()),
      'rpc_header_evidence_sha256':sha(headers.read_bytes()),'rpc_token_evidence_sha256':sha(token.read_bytes()),'code_sha256':result['new_rpc_binding']['audit_source_sha256'],
      'collector_source_sha256':result['new_rpc_binding']['collector_source_sha256'],
      'source_accounting_code_sha256':result['source_accounting_code_sha256'],
      'test_sha256':sha(Path('tests/test_ghn_sample_net_audit.py').read_bytes()),
      'test_stdout_sha256':sha((DATA/'tests.stdout').read_bytes()),
      'offline_audit_stdout_sha256':sha((DATA/'offline-audit.stdout').read_bytes()),
      'doc_sha256':sha(Path('docs/onchain-research/gen/GHN_SAMPLE_NET_CN.md').read_bytes()),
      'source_manifest_sha256':result['source_binding']['manifest_sha256'],'source_ledger_sha256':result['source_binding']['ledger_sha256'],
      'source_replay_sha256':result['source_binding']['replay_sha256'],'input_raw_unique_body_count':result['source_binding']['unique_source_response_bodies'],
      'source_raw_reference_count':result['source_binding']['source_raw_references'],'new_rpc_count':result['new_rpc_binding']['rpc_count'],
      'new_rpc_ledger_sha256':result['new_rpc_binding']['task_ledger']['ledger_sha256'],
      'shared_budget_journal_sha256':result['new_rpc_binding']['task_ledger']['budget_sha256'],
      'shared_budget_requests_including_baseline':result['new_rpc_binding']['task_ledger']['shared_requests_including_baseline'],
      'shared_budget_actual_bytes_including_baseline':result['new_rpc_binding']['task_ledger']['shared_bytes_including_baseline'],
      'strict_realized_net_usd':'UNKNOWN','same_block_usd_prices':'UNKNOWN','sample_scope':'3 fixed tx / 2 blocks'}
    mblob=(json.dumps(manifest,indent=2,sort_keys=True)+'\n').encode(); (out/'manifest.json').write_bytes(mblob)
    summary={'status':manifest['status'],'output_path':str(output),'output_sha256':manifest['output_sha256'],
       'manifest_path':str(out/'manifest.json'),'manifest_sha256':sha(mblob),'strict_realized_net_usd':'UNKNOWN',
       'source_unique_response_bodies':manifest['input_raw_unique_body_count'],'new_rpc_count':manifest['new_rpc_count']}
    sblob=(json.dumps(summary,indent=2,sort_keys=True)+'\n').encode(); (out/'stdout.json').write_bytes(sblob)
    print(sblob.decode(),end='')
    return result

def verify_final_output(path):
    return verify_final_document(read_json(path))

def verify_final_document(observed):
    expected=audit_rpc_bundle(DATA/'rpc-evidence.json',DATA/'rpc-header-evidence.json')
    if observed!=expected: raise ValueError('final output does not match reconstruction from original source and RPC raw')
    return True

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--out',default=str(DATA/'final-repair-out')); ap.add_argument('--audit-only',action='store_true'); a=ap.parse_args()
    if a.audit_only:
        result=audit_rpc_bundle(DATA/'rpc-evidence.json',DATA/'rpc-header-evidence.json')
        print(json.dumps({'status':'PASS','new_rpc_count':result['new_rpc_binding']['rpc_count'],'source_unique_bodies':result['source_binding']['unique_source_response_bodies']}))
    else: build(a.out)
if __name__=='__main__': main()
