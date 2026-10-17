"""Consume reviewed exact-point tax evidence; never collect or mint tax facts.

All RPC reads here use the existing eth_getCode whitelist. Proxy/state slots and
execution balance attribution must already exist in reviewed archived sources.
The input contract is a consumer schema, not a production-proof certificate.
"""
from __future__ import annotations
import json
import re
from dataclasses import replace
import time
from pathlib import Path
import arb_runtime_adapter as rt

EIP1967_IMPLEMENTATION = '0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc'
KIND = 'FULL_SWAP_BALANCE_ATTRIBUTION'

def fail(code, **details):
    raise rt.GateFailure('TAX_SCOPE_' + code, **details)

def addr(value):
    return rt.rpc_address(value, 'TAX_SCOPE_ADDRESS_INVALID').lower()

def integer(value):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        return int(value)
    fail('INTEGER_INVALID')

def blob(base, ref):
    import record_inputs as ri
    if not isinstance(ref, dict) or not isinstance(ref.get('path'), str):
        fail('SOURCE_REFERENCE_REQUIRED')
    path=Path(ref['path'])
    if not path.is_absolute():path=base/path
    path,raw=rt.read_regular(path,expected_sha256=ref.get('sha256'))
    if ref.get('sha256')!=rt.sha256(raw):fail('SOURCE_SHA_REQUIRED')
    return path,raw

def document(base, ref):
    p,raw=blob(base,ref)
    return p,rt._json_bytes(raw,'TAX_SCOPE_SOURCE_JSON_INVALID')

def exchange(base, ref, method, params=None):
    path,doc=document(base,ref)
    rp,request=document(path.parent,doc.get('request'))
    sp,response=document(path.parent,doc.get('response'))
    if (request.get('jsonrpc')!='2.0' or type(request.get('id')) not in (int,str) or request.get('method')!=method
            or response.get('jsonrpc')!='2.0' or response.get('id')!=request.get('id') or response.get('error') is not None
            or 'result' not in response or (params is not None and request.get('params')!=params)):
        fail('ARCHIVE_RPC_BINDING_INVALID',path=str(path))
    return path,request,response

def context(config, proof, *, block_hash, source_record_sha256, producer_mono_ns, boot_id, clock_basis):
    plan=rt.ac.decode_arb_calldata(proof['transformed_calldata'])
    legs=[{'index':i,'venue':l.venue,'pool':addr(l.pool),'token_in':addr(l.token_in),
           'token_out':addr(l.token_out),'zero_for_one':l.zero_for_one,
           'min_out_wei':str(l.min_out),'sqrt_price_limit_x96':str(l.sqrt_price_limit_x96)}
          for i,l in enumerate(plan.legs)]
    return {'chain_id':config.chain_id,'owner':addr(config.owner),'executor':addr(config.contract),
        'executor_runtime_sha256':config.runtime_sha256,'block_number':proof['observed_head'],
        'block_hash':block_hash.lower(),'source_head_ts_s':plan.deadline-60,
        'source_record_sha256':source_record_sha256,'producer_constructed_mono_ns':producer_mono_ns,
        'producer_boot_id':boot_id,'clock_basis':clock_basis,
        'value_wei':0,'original_final_sha256':proof['original_sha256'],
        'tightened_final_sha256':proof['transformed_sha256'],
        'original_final_calldata':proof['calldata'], 'tightened_final_calldata':proof['transformed_calldata'],
        'transformation':'frozen_bridge:maxBlock=N_obs+1;other_fields_identical',
        'amount_in_wei':str(plan.amount_in),'min_profit_wei':str(plan.min_profit),
        'deadline':plan.deadline,'tightened_max_block':plan.max_block_number,'legs':legs}

def assert_sender_plan(expected, plan, config):
    if not isinstance(expected,dict):fail('SENDER_CONTEXT_REQUIRED_OR_CHANGED')
    try:
        original=rt.ac.decode_arb_calldata(expected['original_final_calldata'])
        final=rt.ac.decode_arb_calldata(expected['tightened_final_calldata'])
        original_sha=rt.sha256(bytes.fromhex(expected['original_final_calldata'][2:]))
        final_sha=rt.sha256(bytes.fromhex(expected['tightened_final_calldata'][2:]))
    except (KeyError,ValueError,TypeError):fail('PUBLIC_BYTES_INVALID')
    if (final!=plan or replace(original,max_block_number=expected['block_number']+1)!=final
            or expected.get('original_final_sha256')!=original_sha
            or expected.get('tightened_final_sha256')!=final_sha
            or expected.get('chain_id')!=config.chain_id or expected.get('owner')!=addr(config.owner)
            or expected.get('executor')!=addr(config.contract)
            or expected.get('executor_runtime_sha256')!=config.runtime_sha256
            or expected.get('amount_in_wei')!=str(plan.amount_in)
            or expected.get('min_profit_wei')!=str(plan.min_profit)
            or expected.get('deadline')!=plan.deadline or expected.get('tightened_max_block')!=plan.max_block_number
            or expected.get('source_head_ts_s')!=plan.deadline-60):fail('ACTUAL_PLAN_CONTEXT_MISMATCH')
    actual_legs=[{'index':i,'venue':l.venue,'pool':addr(l.pool),'token_in':addr(l.token_in),
        'token_out':addr(l.token_out),'zero_for_one':l.zero_for_one,'min_out_wei':str(l.min_out),
        'sqrt_price_limit_x96':str(l.sqrt_price_limit_x96)} for i,l in enumerate(plan.legs)]
    if expected.get('legs')!=actual_legs:fail('ACTUAL_LEG_CONTEXT_MISMATCH')


def from_intent(intent, config):
    try:
        proof=rt.bind_sender_record_tightened(intent.bridge_binding,observed_head=intent.prepared_block,
                now_epoch=int(time.time()),provided_transformed_calldata=intent.calldata)
    except rt.BridgeBindingError as exc:
        raise rt.GateFailure(exc.code) from None
    return context(config,proof,block_hash=intent.prepared_block_hash,
            source_record_sha256=intent.source_record_sha256,producer_mono_ns=intent.producer_constructed_mono_ns,
            boot_id=intent.producer_boot_id,clock_basis=intent.producer_clock_basis)

def subject(doc):
    return rt.sha256(rt.canonical_json({k:v for k,v in doc.items() if k!='review'}))

def load_point(inputs, expected, config):
    import record_inputs as ri
    refs=inputs['qualification'].get('candidate_tax_scope_proofs')
    if not isinstance(refs,list) or not refs:fail('EXACT_POINT_PROOF_REQUIRED')
    found=[]
    for ref in refs:
        path,doc=document(inputs['qualification_path'].parent,ref)
        c=doc.get('context')
        if isinstance(c,dict) and c.get('source_record_sha256')==expected['source_record_sha256']:
            found.append((path,doc))
    if len(found)!=1:fail('POINT_MISSING_OR_AMBIGUOUS')
    path,doc=found[0]
    fixture=config.test_only_fixture
    origin='synthetic-test-fixture' if fixture else 'primary'
    if (doc.get('schema')!='t595-exact-candidate-tax-scope/v1' or doc.get('context')!=expected
            or doc.get('evidence_kind')!=KIND or doc.get('scope_kind')!='EXACT_CANDIDATE_POINT'
            or doc.get('origin')!=origin or doc.get('test_only_fixture') is not fixture):
        fail('CANDIDATE_BINDING_INVALID')
    if not fixture and doc.get('production_eligible') is not True:fail('NOT_PRODUCTION_ELIGIBLE')
    if fixture and doc.get('synthetic_eligible') is not True:fail('SYNTHETIC_POINT_NOT_ELIGIBLE')
    rp,review=document(path.parent,doc.get('review'))
    if (review.get('schema')!='t595-tax-scope-review/v1' or review.get('subject_sha256')!=subject(doc)
            or review.get('origin')!=origin or review.get('verdict')!=('MOCK_ACCEPT' if fixture else 'ACCEPT')
            or not review.get('author_id') or not review.get('reviewer_id')
            or review['author_id']==review['reviewer_id']
            or review.get('scope_kind')!='EXACT_CANDIDATE_POINT'):
        fail('REVIEW_SUBJECT_BINDING_INVALID')
    # This origin/eligibility check is on the original fact document, not the overlay.
    fp,facts=document(path.parent,doc.get('execution_facts'))
    if (facts.get('schema')!='t595-reviewed-execution-balance-facts/v1'
            or facts.get('evidence_kind')!=KIND or facts.get('origin')!=origin
            or facts.get('test_only_fixture') is not fixture):fail('RAW_FACT_KIND_INVALID')
    if not fixture and facts.get('production_eligible') is not True:fail('ORIGINAL_NOT_PRODUCTION_ELIGIBLE')
    if fixture and facts.get('synthetic_eligible') is not True:fail('ORIGINAL_NOT_SYNTHETIC_ELIGIBLE')
    if facts.get('context')!=expected:fail('ORIGINAL_CONTEXT_MISMATCH')
    # Exact state anchor, not "latest", simulated default N+1, mtime, or a historical range.
    if (facts.get('execution_state_block')!=expected['block_number']
            or facts.get('execution_state_hash')!=expected['block_hash']
            or facts.get('execution_timestamp_s')!=expected['source_head_ts_s']
            or type(facts.get('expires_at_epoch')) is not int
            or not expected['source_head_ts_s'] < facts['expires_at_epoch'] <= expected['deadline']
            or int(time.time())>=facts['expires_at_epoch']):fail('ANCHOR_OR_EXPIRY_INVALID')
    return path,doc,fp,facts

def pointer(value,path):
    if not isinstance(path,str) or not path.startswith('/'):fail('RAW_FACT_POINTER_INVALID')
    for part in path[1:].split('/'):
        part=part.replace('~1','/').replace('~0','~')
        try:value=value[int(part)] if isinstance(value,list) else value[part]
        except (KeyError,IndexError,TypeError,ValueError):fail('RAW_FACT_POINTER_MISSING')
    return value

def verify_execution(path, facts, expected):
    # A reviewed adapter records pointers to original RPC fields. Hashing an
    # overlay or calling its state "PROVEN" cannot supply missing balance data.
    ep,request,response=exchange(path.parent,facts.get('raw_execution'),'eth_simulateV1')
    params=request.get('params')
    try:
        spec,anchor=params
        blocks=spec['blockStateCalls']
        calls=blocks[0]['calls']
    except (ValueError,TypeError,KeyError,IndexError):fail('EXECUTION_REQUEST_INVALID')
    if (anchor!=hex(expected['block_number']) or len(blocks)!=1
            or 'stateOverrides' in blocks[0] or 'blockOverrides' in blocks[0]
            or 'stateOverrides' in spec or 'blockOverrides' in spec):fail('EXECUTION_STATE_OVERRIDE_OR_ANCHOR')
    executions=[c for c in calls if isinstance(c,dict) and c.get('to','').lower()==expected['executor']]
    if len(executions)!=1:fail('EXECUTION_CALL_NOT_UNIQUE')
    call=executions[0]
    if (call.get('from','').lower()!=expected['owner'] or call.get('value')!='0x0'
            or call.get('data')!=expected['tightened_final_calldata']):fail('EXECUTION_OWNER_OR_SHAPE_MISMATCH')
    bindings=facts.get('raw_bindings')
    required={'execution_state_block','execution_state_hash','execution_timestamp_s','expires_at_epoch',
              'evidence_kind','production_eligible','execution_status','transaction_scope','transfers','loan','leg_amounts'}
    if not isinstance(bindings,dict) or set(bindings)!=required:fail('RAW_BALANCE_BINDINGS_REQUIRED')
    for field in required:
        if pointer(response,bindings[field])!=facts.get(field):fail('RAW_FACT_METADATA_MISMATCH',field=field)
    if type(facts.get('execution_status')) is not int or facts['execution_status']!=1:fail('EXECUTION_NOT_SUCCESSFUL')
    if facts.get('transaction_scope')!=call:fail('RAW_EXECUTION_TRANSACTION_SCOPE_MISMATCH')
    amounts=facts.get('leg_amounts')
    transfers=facts.get('transfers')
    if not isinstance(amounts,list) or len(amounts)!=len(expected['legs']):fail('PER_LEG_AMOUNT_MISSING')
    if not isinstance(transfers,list) or len(transfers)!=2*len(expected['legs']):fail('PER_TRANSFER_BALANCE_MISSING')
    previous=None
    for i,(amount,leg) in enumerate(zip(amounts,expected['legs'])):
        if (not isinstance(amount,dict) or amount.get('domain_kind')!='EXACT_POINT'
                or amount.get('leg_index')!=i or amount.get('pool')!=leg['pool']
                or amount.get('zero_for_one') is not leg['zero_for_one']):fail('LEG_DIRECTION_OR_DOMAIN_INVALID')
        incoming=integer(amount.get('amount_in_wei'));outgoing=integer(amount.get('amount_out_wei'))
        if incoming<=0 or outgoing<integer(leg['min_out_wei']):fail('LEG_AMOUNT_INVALID')
        if incoming!=(integer(expected['amount_in_wei']) if i==0 else previous):fail('LEG_EXACT_AMOUNT_CHAIN_MISMATCH')
        previous=outgoing
        for transfer,token,sender,recipient,nominal in (
            (transfers[2*i],leg['token_in'],expected['executor'],leg['pool'],incoming),
            (transfers[2*i+1],leg['token_out'],leg['pool'],expected['executor'],outgoing)):
            if (not isinstance(transfer,dict) or transfer.get('leg_index')!=i or transfer.get('token')!=token
                    or transfer.get('sender')!=sender or transfer.get('recipient')!=recipient
                    or integer(transfer.get('nominal_wei'))!=nominal):fail('TRANSFER_IDENTITY_OR_AMOUNT_INVALID')
            sb=integer(transfer.get('sender_before_wei'));sa=integer(transfer.get('sender_after_wei'))
            rb=integer(transfer.get('recipient_before_wei'));ra=integer(transfer.get('recipient_after_wei'))
            if sb-sa!=nominal or ra-rb!=nominal:fail('TRANSFER_ACTUAL_BALANCE_DELTA_INVALID')
    loan=facts.get('loan')
    if (not isinstance(loan,dict) or integer(loan.get('borrowed_wei'))!=integer(expected['amount_in_wei'])
            or integer(loan.get('repaid_wei'))!=integer(loan.get('borrowed_wei'))
            or integer(loan.get('lender_before_wei'))!=integer(loan.get('lender_after_wei'))):fail('LOAN_ATTRIBUTION_INVALID')
    if previous<integer(expected['amount_in_wei'])+integer(expected['min_profit_wei']):fail('EXECUTION_PROFIT_OR_REPAYMENT_INVALID')

def verify_transaction(config, intent, *, nonce, gas_limit, fee):
    import record_inputs as ri
    inputs=ri.load_inputs(intent.inputs_path,config)
    if inputs['sha256']!=intent.inputs_sha256:fail('INPUT_MANIFEST_CHANGED')
    expected=from_intent(intent,config)
    path,doc,fp,facts=load_point(inputs,expected,config)
    verify_execution(fp,facts,expected)
    signing={'from':config.owner,'to':config.contract,'value':'0x0','data':intent.calldata,
        'nonce':hex(nonce),'chainId':hex(config.chain_id),'type':'0x2','gas':hex(gas_limit),
        'maxFeePerGas':hex(fee),'maxPriorityFeePerGas':'0x0'}
    actual=facts.get('transaction_scope')
    if not isinstance(actual,dict):fail('EXACT_TRANSACTION_SCOPE_REQUIRED')
    actual=dict(actual)
    for key in ('from','to'):
        actual[key]=rt.rpc_address(actual.get(key),'TAX_SCOPE_TRANSACTION_ADDRESS_INVALID')
    if actual!=signing:fail('FINAL_TRANSACTION_SCOPE_MISMATCH')


def contract_nodes(path, doc, expected, config):
    nodes=doc.get('contracts')
    if not isinstance(nodes,list) or not nodes:fail('CONTRACT_CODE_AND_PROXY_SCOPE_REQUIRED')
    by_address={}
    roots={l[k] for l in expected['legs'] for k in ('pool','token_in','token_out')}
    for node in nodes:
        if not isinstance(node,dict):fail('CONTRACT_NODE_INVALID')
        address=addr(node.get('address'))
        if address in by_address:fail('DUPLICATE_CONTRACT')
        by_address[address]=node
    required=set()
    def visit(address,parents):
        if address in parents:fail('PROXY_RESOLUTION_CYCLE')
        if address not in by_address:fail('IMPLEMENTATION_OR_CONTRACT_MISSING',address=address)
        if address in required:return
        required.add(address);node=by_address[address]
        rp,review=document(path.parent,node.get('static_review'))
        origin='synthetic-test-fixture' if config.test_only_fixture else 'primary'
        kind=node.get('proxy_kind');slots=node.get('state_slots')
        if (review.get('schema')!='t595-static-contract-resolution/v1' or review.get('chain_id')!=config.chain_id
                or review.get('origin')!=origin
                or review.get('verdict')!=('MOCK_ACCEPT' if config.test_only_fixture else 'ACCEPT')
                or not review.get('reviewer_id') or not review.get('author_id')
                or review['reviewer_id']==review['author_id']
                or review.get('address')!=address or review.get('runtime_keccak256')!=node.get('runtime_keccak256')
                or review.get('proxy_kind')!=kind or review.get('proxy_resolution_complete') is not True
                or kind not in ('DIRECT_COMPILED','EIP1967_COMPILED')
                or not isinstance(slots,list) or any(not isinstance(s,dict) for s in slots) or review.get('required_state_slots')!=[s.get('slot') for s in slots]):
            fail('STATIC_PROXY_RESOLUTION_NOT_REVIEWED',address=address)
        cp,compiled=document(rp.parent,review.get('compiler_output'))
        sources=review.get('source_files')
        if not isinstance(sources,list) or not sources:fail('COMPILED_SOURCE_CLOSURE_REQUIRED')
        digests=[]
        for ref in sources:
            sp,raw=blob(rp.parent,ref);digests.append(rt.sha256(raw))
        code=compiled.get('deployed_runtime_hex')
        if (not isinstance(code,str) or not code.startswith('0x') or len(code)%2
                or compiled.get('source_sha256')!=digests):fail('COMPILER_OUTPUT_BINDING_INVALID')
        try:actual='0x'+rt.keccak(bytes.fromhex(code[2:])).hex()
        except ValueError:fail('COMPILED_CODE_HEX_INVALID')
        if actual!=node.get('runtime_keccak256'):fail('COMPILED_RUNTIME_MISMATCH')
        observed=[]
        seen_slots=set()
        for slot in slots:
            slotid=slot.get('slot')
            if not isinstance(slotid,str) or not re.fullmatch(r'0x[0-9a-f]{64}',slotid) or slotid in seen_slots:fail('STATE_SLOT_INVALID')
            seen_slots.add(slotid)
            ep,req,resp=exchange(path.parent,slot.get('raw'), 'eth_getStorageAt',
                          [address,slotid,hex(expected['block_number'])])
            ap,areq,aresp=exchange(path.parent,slot.get('state_anchor'),'eth_getBlockByNumber',
                             [hex(expected['block_number']),False])
            header=aresp.get('result')
            if (not isinstance(header,dict) or header.get('number')!=hex(expected['block_number'])
                    or header.get('hash')!=expected['block_hash']):fail('ARCHIVED_STATE_BLOCK_HASH_MISMATCH')
            value=resp.get('result')
            if (not isinstance(value,str) or len(value)!=66 or value[:2]!='0x'
                    or any(c not in '0123456789abcdefABCDEF' for c in value[2:])
                    or value.lower()!=slot.get('value')):fail('STATE_SCOPE_VALUE_MISMATCH')
            observed.append((slotid,value.lower()))
        if kind=='DIRECT_COMPILED':
            if node.get('implementation') is not None:fail('DIRECT_IMPLEMENTATION_UNEXPECTED')
        else:
            matches=[v for slot,v in observed if slot==EIP1967_IMPLEMENTATION]
            if len(matches)!=1 or int(matches[0],16)==0 or int(matches[0],16)>>160:fail('IMPLEMENTATION_SLOT_UNKNOWN')
            impl='0x'+matches[0][-40:]
            if impl!=node.get('implementation'):fail('PROXY_IMPLEMENTATION_MISMATCH')
            visit(impl,parents|{address})
    for address in sorted(roots):visit(address,set())
    if required!=set(by_address):fail('CONTRACT_SCOPE_NOT_EXACT_CLOSURE')
    return by_address

def prepare(inputs, expected, config, rpc):
    path,doc,fp,facts=load_point(inputs,expected,config)
    verify_execution(fp,facts,expected)
    nodes=contract_nodes(path,doc,expected,config)
    observed={}
    for address,node in sorted(nodes.items()):
        code=rpc.call('eth_getCode',[address,hex(expected['block_number'])])
        try:raw=bytes.fromhex(code[2:]) if isinstance(code,str) and re.fullmatch(r'0x(?:[0-9a-fA-F]{2})+',code) else b''
        except ValueError:fail('CURRENT_CODE_INVALID')
        if not raw or '0x'+rt.keccak(raw).hex()!=node.get('runtime_keccak256'):fail('CURRENT_CODEHASH_MISMATCH',address=address)
        observed[address]={'runtime_keccak256':'0x'+rt.keccak(raw).hex(),'runtime_sha256':rt.sha256(raw),
                          'implementation':node.get('implementation'),'state_slots':node.get('state_slots')}
    return {'context':expected,'contracts':observed,'scope_proof_path':str(path),
            'scope_proof_sha256':rt.sha256(path.read_bytes()),'facts_sha256':rt.sha256(fp.read_bytes())}

def validate(inputs, expected, scope_context, config):
    if not isinstance(scope_context,dict) or scope_context.get('context')!=expected:fail('SENDER_CONTEXT_REQUIRED_OR_CHANGED')
    path,doc,fp,facts=load_point(inputs,expected,config)
    verify_execution(fp,facts,expected)
    nodes=contract_nodes(path,doc,expected,config)
    if (scope_context.get('scope_proof_path')!=str(path)
            or scope_context.get('scope_proof_sha256')!=rt.sha256(path.read_bytes())
            or scope_context.get('facts_sha256')!=rt.sha256(fp.read_bytes())):fail('PROOF_SOURCE_CHANGED')
    if set(scope_context.get('contracts',{}))!=set(nodes):fail('CODE_CONTEXT_MISSING')
    for address,node in nodes.items():
        obs=scope_context['contracts'][address]
        if (obs.get('runtime_keccak256')!=node.get('runtime_keccak256') or obs.get('implementation')!=node.get('implementation')
                or obs.get('state_slots')!=node.get('state_slots')):fail('CODE_OR_IMPLEMENTATION_CONTEXT_MISMATCH')
    return rt.sha256(rt.canonical_json(scope_context))

def refresh(rpc,config,intent):
    if intent.inputs_path is None:return
    import record_inputs as ri
    inputs=ri.load_inputs(intent.inputs_path,config)
    expected=from_intent(intent,config)
    observed=prepare(inputs,expected,config,rpc)
    if observed!=intent.tax_scope_context:fail('CURRENT_SCOPE_CHANGED')
    ri.qualify_route(inputs,rt.ac.decode_arb_calldata(intent.calldata),config,scope_context=observed,expected_context=expected)

def closure(inputs):
    """All reviewed normalized documents, raw RPC pairs and static source files."""
    result={};seen=set()
    def visit(base,ref):
        path,raw=blob(base,ref);key=str(path)
        if key in seen:return
        seen.add(key);result[key]=rt.sha256(raw)
        try:doc=json.loads(raw)
        except (ValueError,UnicodeDecodeError):return
        def walk(v):
            if isinstance(v,dict):
                if 'path' in v and 'sha256' in v:visit(path.parent,v)
                else:
                    for item in v.values():walk(item)
            elif isinstance(v,list):
                for item in v:walk(item)
        walk(doc)
    for ref in inputs['qualification'].get('candidate_tax_scope_proofs',[]):visit(inputs['qualification_path'].parent,ref)
    return result
