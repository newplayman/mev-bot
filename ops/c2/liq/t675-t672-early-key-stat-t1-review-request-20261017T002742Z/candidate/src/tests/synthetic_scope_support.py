"""Synthetic-only exact-point facts. This is not a collector or production proof."""
from pathlib import Path
import copy,tempfile,time
import arb_runtime_adapter as rt
import tax_scope as ts
import r7_batch as batch


def code(address):
    return bytes.fromhex('60006000')+rt.keccak(text='T595-SYNTHETIC-ONLY:'+address)[:8]

def attach(env,record):
    from test_t579_complete_cli import write
    folder=Path(tempfile.mkdtemp(prefix='SYNTHETIC-tax-scope-',dir=env.folder))
    proof=batch.bind_t551_record(record,rt.canonical_json(record),env.config)
    tight=rt.bind_sender_record_tightened(proof['bridge_binding'],observed_head=record['block'],
              now_epoch=int(time.time()),provided_original_calldata=proof['calldata'])
    context=ts.context(env.config,tight,block_hash=record['block_hash'],source_record_sha256=proof['source_record_sha256'],
          producer_mono_ns=record['would_send']['calldata_constructed_mono_ns'],boot_id=record['would_send']['producer_boot_id'],
          clock_basis=record['would_send']['clock_basis'])
    roots={l[k] for l in context['legs'] for k in ('pool','token_in','token_out')}
    proxy=env.config.required_weth.lower();implementation='0x'+'e'*40
    if proxy in roots:roots.add(implementation)
    env.chain.scope_codes={address:code(address) for address in roots}
    anchor_request=write(folder/'anchor-request.json',{'jsonrpc':'2.0','id':3000,'method':'eth_getBlockByNumber',
                       'params':[hex(record['block']),False]})
    anchor_response=write(folder/'anchor-response.json',{'jsonrpc':'2.0','id':3000,
                       'result':{'number':hex(record['block']),'hash':record['block_hash']}})
    anchor=write(folder/'anchor-exchange.json',{'request':anchor_request,'response':anchor_response})
    contracts=[]
    for index,address in enumerate(sorted(roots)):
        raw=code(address);digest='0x'+rt.keccak(raw).hex()
        source=write(folder/f'synthetic-source-{index}.txt',b'SYNTHETIC COMPILED SOURCE ONLY\n'+address.encode())
        compiled=write(folder/f'synthetic-compiler-output-{index}.json',{'deployed_runtime_hex':'0x'+raw.hex(),'source_sha256':[source['sha256']]})
        slots=[];proxy_kind='EIP1967_COMPILED' if address==proxy else 'DIRECT_COMPILED'
        if address==proxy:
            value='0x'+'0'*24+implementation[2:]
            request=write(folder/f'implementation-request-{index}.json',{'jsonrpc':'2.0','id':index+1000,'method':'eth_getStorageAt',
                       'params':[address,ts.EIP1967_IMPLEMENTATION,hex(record['block'])]})
            response=write(folder/f'implementation-response-{index}.json',{'jsonrpc':'2.0','id':index+1000,'result':value})
            archive=write(folder/f'implementation-exchange-{index}.json',{'request':request,'response':response})
            slots=[{'slot':ts.EIP1967_IMPLEMENTATION,'value':value,'raw':archive,'state_anchor':anchor}]
        review=write(folder/f'static-review-{index}.json',{'schema':'t595-static-contract-resolution/v1','chain_id':rt.CHAIN_ID,
             'origin':'synthetic-test-fixture','verdict':'MOCK_ACCEPT','reviewer_id':'SYNTHETIC-SCOPE-REVIEWER',
             'author_id':'SYNTHETIC-AUTHOR','address':address,'runtime_keccak256':digest,'proxy_kind':proxy_kind,
             'proxy_resolution_complete':True,'required_state_slots':[s['slot'] for s in slots],
             'compiler_output':compiled,'source_files':[source]})
        contracts.append({'address':address,'runtime_keccak256':digest,'proxy_kind':proxy_kind,
             'implementation':implementation if address==proxy else None,'state_slots':slots,'static_review':review})
    amounts=[];transfers=[];incoming=int(context['amount_in_wei'])
    for index,leg in enumerate(context['legs']):
        outgoing=max(int(leg['min_out_wei'])+1,incoming+int(context['min_profit_wei'])+1)
        amounts.append({'leg_index':index,'pool':leg['pool'],'zero_for_one':leg['zero_for_one'],
             'domain_kind':'EXACT_POINT','amount_in_wei':str(incoming),'amount_out_wei':str(outgoing)})
        for token,sender,recipient,n in [(leg['token_in'],context['executor'],leg['pool'],incoming),
                                        (leg['token_out'],leg['pool'],context['executor'],outgoing)]:
            transfers.append({'leg_index':index,'token':token,'sender':sender,'recipient':recipient,'nominal_wei':str(n),
                'sender_before_wei':str(4*n),'sender_after_wei':str(3*n),'recipient_before_wei':str(n),'recipient_after_wei':str(2*n)})
        incoming=outgoing
    transaction={'from':env.config.owner,'to':env.config.contract,'value':'0x0',
        'data':context['tightened_final_calldata'],'nonce':hex(env.chain.nonce),'chainId':hex(rt.CHAIN_ID),
        'type':'0x2','gas':hex(rt.ac.gas_limit_with_margin(max(1,env.chain.estimate_gas))),
        'maxFeePerGas':'0x3','maxPriorityFeePerGas':'0x0'}
    rawfacts={'transaction_scope':transaction,'execution_state_block' :record['block'],'execution_state_hash':record['block_hash'],
       'execution_timestamp_s':context['source_head_ts_s'],'expires_at_epoch':context['deadline'],
       'evidence_kind':ts.KIND,'production_eligible':False,'execution_status':1,'transfers':transfers,'leg_amounts':amounts,
       'loan':{'borrowed_wei':context['amount_in_wei'],'repaid_wei':context['amount_in_wei'],
               'lender_before_wei':str(10**24),'lender_after_wei':str(10**24)}}
    request=write(folder/'execution-request.json',{'jsonrpc':'2.0','id':2000,'method':'eth_simulateV1',
        'params':[{'blockStateCalls':[{'calls':[transaction]}]},hex(record['block'])]})
    response=write(folder/'execution-response.json',{'jsonrpc':'2.0','id':2000,
         'result':{'SYNTHETIC_REVIEWED_BALANCE_FACTS_NOT_NATIVE_RPC_SCHEMA':rawfacts}})
    exchange=write(folder/'execution-exchange.json',{'request':request,'response':response})
    facts=dict(rawfacts,schema='t595-reviewed-execution-balance-facts/v1',origin='synthetic-test-fixture',
        test_only_fixture=True,synthetic_eligible=True,context=context,raw_execution=exchange,
        raw_bindings={k:'/result/SYNTHETIC_REVIEWED_BALANCE_FACTS_NOT_NATIVE_RPC_SCHEMA/'+k for k in rawfacts})
    facts_ref=write(folder/'execution-facts.json',facts)
    scope={'schema':'t595-exact-candidate-tax-scope/v1','scope_kind':'EXACT_CANDIDATE_POINT',
       'evidence_kind':ts.KIND,'origin':'synthetic-test-fixture','test_only_fixture':True,'production_eligible':False,
       'synthetic_eligible':True,'context':context,'contracts':contracts,'execution_facts':facts_ref}
    review=write(folder/'scope-review.json',{'schema':'t595-tax-scope-review/v1','origin':'synthetic-test-fixture',
          'verdict':'MOCK_ACCEPT','author_id':'SYNTHETIC-AUTHOR','reviewer_id':'SYNTHETIC-SCOPE-REVIEWER',
          'scope_kind':'EXACT_CANDIDATE_POINT','subject_sha256':ts.subject(scope)})
    scope['review']=review;scope_ref=write(folder/'scope.json',scope)
    if not hasattr(env,'scope_refs'):env.scope_refs=[]
    env.scope_refs.append(scope_ref)
    q=copy.deepcopy(env.qualification);q['candidate_tax_scope_proofs']=list(env.scope_refs)
    qref=write(folder/'qualification.json',q)
    inputs=dict(env.inputdoc,arb_qualification=qref)
    env.inputref=write(folder/'sender-inputs.json',inputs)
    env.inputs=__import__('record_inputs').load_inputs(env.inputref['path'],env.config)
    return {'folder':folder,'scope':scope,'facts':facts,'rawfacts':rawfacts,'context':context,'q':q,'inputs':inputs}
