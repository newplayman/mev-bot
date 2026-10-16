#!/usr/bin/env python3
"""Offline, SHA-pinned decoder for the archived T632 debug_traceCall pair."""
import argparse, hashlib, json, pathlib, sys
REQ_SHA='f3ea217a989fd68f44e845c8381a01d88cc98a4c3adcf5aaa0289dd3dfb29434'
RESP_SHA='914329a6014b4de0d064b28cb9aa930917fdfa23e40d780f5f15a5b8b30d6631'
SEL_BAL='70a08231'; SEL_SWAP='128acb08'; SEL_T0='0dfe1681'; SEL_T1='d21220a7'

def sha(b): return hashlib.sha256(b).hexdigest()
def word(data, i): return int(data[i*64:(i+1)*64],16)
def addr(w): return '0x'+w[-40:].lower()
def signed(v): return v-(1<<256) if v>>(255) else v
def decode_plan(data):
    assert data[:10].lower()=='0xac832dd5', 'unexpected ArbPlanN selector'
    b=data[10:].lower(); W=lambda i: word(b,i)
    struct_start=W(0)//32
    leg_offset=W(struct_start)//32
    arr=struct_start+leg_offset
    count=W(arr); base=arr+1
    legs=[]
    for i in range(count):
        tup=base+W(base+i)//32
        venue=W(tup); pool=addr(f'{W(tup+1):064x}')
        keyoff=W(tup+2)//32
        keyidx=tup+keyoff; keylen=W(keyidx); keybytes=b[(keyidx+1)*64:(keyidx+1)*64+keylen*2]
        legs.append({'index':i,'venue':venue,'pool':pool,'tokenIn':addr(f'{W(tup+3):064x}'),'tokenOut':addr(f'{W(tup+4):064x}'),'zeroForOne':bool(W(tup+5)),'sqrtPriceLimitX96':W(tup+6),'minOut':W(tup+7),'poolKeyBytes':'0x'+keybytes})
    return {'selector':'0x'+data[2:10].lower(),'tokenQuote':addr(f'{W(struct_start+1):064x}'),'amountIn':W(struct_start+2),'minProfit':W(struct_start+3),'deadline':W(struct_start+4),'maxBlockNumber':W(struct_start+5),'legs':legs}

def traverse(node, ptr='/result', out=None, parent=None):
    if out is None: out=[]
    rec={'order':len(out),'pointer':ptr,'type':node.get('type'),'from':node.get('from','').lower(),'to':node.get('to','').lower(),'input':node.get('input'),'output':node.get('output'),'error':node.get('error'),'parentPointer':parent,'callFields':list(node.keys())}
    out.append(rec)
    for i,c in enumerate(node.get('calls',[]) if isinstance(node.get('calls',[]),list) else []): traverse(c, f'{ptr}/calls/{i}',out,ptr)
    return out

def bal_arg(f):
    d=f.get('input') or ''
    if d[:10].lower()=='0x'+SEL_BAL and len(d)>=74: return addr(d[10:74])
    return None

def ret_uint(f):
    o=f.get('output')
    if not isinstance(o,str) or len(o)<66: return None
    try:return int(o[2:66],16)
    except ValueError:return None

def analyze(req_path,resp_path,check_sha=True):
    rb=pathlib.Path(req_path).read_bytes(); sb=pathlib.Path(resp_path).read_bytes()
    hashes={'request':sha(rb),'response':sha(sb)}
    if check_sha and (hashes['request']!=REQ_SHA or hashes['response']!=RESP_SHA): raise ValueError('pinned input SHA mismatch: '+json.dumps(hashes))
    req=json.loads(rb); resp=json.loads(sb); root=resp['result']
    if resp.get('id')!=req.get('id'): raise ValueError('request/response id mismatch')
    plan=decode_plan(req['params'][0]['data']); frames=traverse(root)
    execaddr=req['params'][0]['to'].lower()
    # A node is an outer balanceOf observation only when it is a token call (not delegate implementation).
    balances=[]
    for f in frames:
        account=bal_arg(f)
        if account is not None and f['type']=='STATICCALL' and f['output'] is not None:
            balances.append({'order':f['order'],'pointer':f['pointer'],'token':f['to'],'account':account,'rawInput':f['input'],'rawOutput':f['output'],'value':ret_uint(f),'from':f['from'],'delegateChildren':[x['pointer'] for x in frames if x['parentPointer']==f['pointer'] and x['type']=='DELEGATECALL']})
    swaps=[]
    for f in frames:
        d=f.get('input') or ''
        if f['type']=='CALL' and d[:10].lower()=='0x'+SEL_SWAP:
            b=d[10:]; words=[int(b[i:i+64],16) for i in range(0,min(len(b),10*64),64)]
            o=f.get('output') or ''; vals=[int(o[i:i+64],16) for i in range(2,min(len(o),130),64)] if o.startswith('0x') else []
            swaps.append({'order':f['order'],'pointer':f['pointer'],'pool':f['to'],'recipient':addr(f'{words[0]:064x}') if len(words)>0 else None,'zeroForOne':bool(words[1]) if len(words)>1 else None,'amountSpecified':signed(words[2]) if len(words)>2 else None,'limit':words[3] if len(words)>3 else None,'delta0':signed(vals[0]) if len(vals)>0 else None,'delta1':signed(vals[1]) if len(vals)>1 else None,'rawInput':d,'rawOutput':o})
    if len(plan['legs'])!=3 or len(swaps)!=3: raise ValueError(f'expected 3 plan legs and 3 swap frames; got {len(plan["legs"])} and {len(swaps)}')
    for leg,sw in zip(plan['legs'],swaps):
        if leg['pool']!=sw['pool']: raise ValueError(f'plan/swap pool mismatch leg {leg["index"]}')
    # Attach token0/token1 reads nearest before each swap, and all balance queries for auditable manual mapping.
    for sw in swaps:
        sw['nearbyPoolTokenReads']=[f for f in frames if f['to']==sw['pool'] and (f.get('input') or '')[:10].lower() in ('0x'+SEL_T0,'0x'+SEL_T1) and f['order']<sw['order']]
    matrix=[]
    for leg,sw in zip(plan['legs'],swaps):
        prior_exec=[b for b in balances if b['account']==execaddr and b['token'] in (leg['tokenIn'],leg['tokenOut']) and b['order']<sw['order']]
        after_exec=[b for b in balances if b['account']==execaddr and b['token'] in (leg['tokenIn'],leg['tokenOut']) and b['order']>sw['order']]
        # Standard V3 signed deltas identify the nominal pool input and output by direction; report disagreement as UNKNOWN.
        if leg['zeroForOne']:
            din,dout=sw['delta0'], (-(sw['delta1']) if sw['delta1'] is not None else None)
        else:
            din,dout=sw['delta1'], (-(sw['delta0']) if sw['delta0'] is not None else None)
        # Amount paid by executor is evidenced by token transfer calldata in callback; proxy DELEGATECALL is a child, not a second transfer.
        swap_prefix=sw['pointer']+'/calls/'
        transfers=[]
        for f in frames:
            d=f.get('input') or ''
            if f['type']=='CALL' and f['from']==execaddr and d[:10].lower()=='0xa9059cbb' and f['to']==leg['tokenIn'] and f['pointer'].startswith(swap_prefix):
                words=[d[i:i+64] for i in range(10,len(d),64)]
                transfers.append({'order':f['order'],'pointer':f['pointer'],'selector':d[:10],'from':execaddr,'to':addr(words[0]) if words else None,'amount':int(words[1],16) if len(words)>1 else None,'delegateChildren':[x['pointer'] for x in frames if x['parentPointer']==f['pointer'] and x['type']=='DELEGATECALL']})
        pool_in_during=[b for b in balances if b['account']==leg['pool'] and b['token']==leg['tokenIn'] and b['pointer'].startswith(swap_prefix)]
        pool_out_during=[b for b in balances if b['account']==leg['pool'] and b['token']==leg['tokenOut'] and b['pointer'].startswith(swap_prefix)]
        payer_during=[b for b in balances if b['account']==execaddr and b['token']==leg['tokenIn'] and b['pointer'].startswith(swap_prefix)]
        for b in payer_during:
            b['relativeToObservedTransfer']=[('before' if b['order']<t['order'] else 'after') for t in transfers]
        recipient_before=[b for b in prior_exec if b['token']==leg['tokenOut']]
        recipient_after=[b for b in after_exec if b['token']==leg['tokenOut']]
        pool_input=[b for b in balances if b['account']==leg['pool'] and b['token']==leg['tokenIn']]
        pool_output=[b for b in balances if b['account']==leg['pool'] and b['token']==leg['tokenOut']]
        def closest(xs,before):
            xs=[x for x in xs if x['order']<sw['order']] if before else [x for x in xs if x['order']>sw['order']]
            return (max(xs,key=lambda x:x['order']) if before else min(xs,key=lambda x:x['order'])) if xs else None
        pb,pa=closest(pool_input,True),closest(pool_input,False)
        outb,outa=closest(pool_output,True),closest(pool_output,False)
        pool_in_pair=(pool_in_during[0],pool_in_during[1]) if len(pool_in_during)==2 and len(transfers)==1 and pool_in_during[0]['order']<transfers[0]['order']<pool_in_during[1]['order'] else None
        rb=max(recipient_before,key=lambda x:x['order']) if recipient_before else None
        ra=min(recipient_after,key=lambda x:x['order']) if recipient_after else None
        inc=(ra['value']-rb['value']) if rb and ra else None
        matrix.append({'leg':leg['index']+1,'pool':leg['pool'],'tokenIn':leg['tokenIn'],'tokenOut':leg['tokenOut'],'direction':{'zeroForOne':leg['zeroForOne'],'token0ToToken1':leg['zeroForOne']},'minOut':leg['minOut'],'swap':{'pointer':sw['pointer'],'rawInput':sw['rawInput'],'rawOutput':sw['rawOutput'],'amountSpecified':sw['amountSpecified'],'nominalInputFromSignedDelta':din,'nominalOutputFromSignedDelta':dout,'deltaConsistentWithPlan':sw['zeroForOne']==leg['zeroForOne']},'recipientBalance':{'before':rb,'after':ra,'increment':inc,'equalsNominalOutput':inc==dout if inc is not None and dout is not None else None},'poolInputBalance':{'before':pool_in_pair[0] if pool_in_pair else None,'after':pool_in_pair[1] if pool_in_pair else None,'delta':pool_in_pair[1]['value']-pool_in_pair[0]['value'] if pool_in_pair else None,'observationsDuringSwap':pool_in_during,'evidenceQuality':'direct pair brackets the executor-to-pool token CALL' if pool_in_pair else 'UNKNOWN: no direct before/after pair bracketing the payment CALL'},'paymentAccount':{'executorBalanceReadsForInputToken':[b for b in balances if b['account']==execaddr and b['token']==leg['tokenIn']],'readsInsideSwap':payer_during,'transferFrames':transfers,'postPaymentBalanceRead':'UNKNOWN: no direct executor balanceOf after the callback payment is paired to this transfer'},'poolOutputBalance':{'before':None,'after':None,'delta':None,'observationsDuringSwap':pool_out_during,'directDebitVisible':False,'evidenceQuality':'UNKNOWN: isolated in-swap balanceOf snapshot(s) do not form a before/after pair or prove debit'}})
    summary={'sha256':hashes,'rpcId':req.get('id'),'method':req.get('method'),'request':{'from':req['params'][0].get('from'),'to':req['params'][0].get('to'),'blockTag':req['params'][1] if len(req['params'])>1 else None,'stateOverridesPresent':any(isinstance(x,dict) and any(k in x for k in ('state','stateDiff','blockOverrides')) for x in req['params'][2:]),'traceOptions':req['params'][2] if len(req['params'])>2 else None},'rootError':root.get('error'),'rootHasOutputKey':'output' in root,'rootCallChildCount':len(root.get('calls',[])),'frameCount':len(frames),'externalBalanceOfStaticcallCount':len(balances),'delegatecallCount':sum(f['type']=='DELEGATECALL' for f in frames),'frameTypeCounts':{t:sum(f['type']==t for f in frames) for t in sorted({f['type'] for f in frames})},'plan':plan,'swaps':swaps,'balanceMatrix':matrix,'frames':frames,'balanceObservations':balances}
    return summary

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--request',required=True); ap.add_argument('--response',required=True); ap.add_argument('--frame-index',required=True); ap.add_argument('--balance-matrix',required=True); ap.add_argument('--allow-unpinned',action='store_true')
    a=ap.parse_args(); result=analyze(a.request,a.response,not a.allow_unpinned)
    pathlib.Path(a.frame_index).write_text(json.dumps({'inputSha256':result['sha256'],'rpcId':result['rpcId'],'requestContext':result['request'],'counts':{'frames':result['frameCount'],'externalBalanceOfStaticcalls':result['externalBalanceOfStaticcallCount'],'delegatecalls':result['delegatecallCount']},'frames':result['frames'],'balanceObservations':result['balanceObservations'],'swaps':result['swaps']},indent=2)+'\n')
    pathlib.Path(a.balance_matrix).write_text(json.dumps({'inputSha256':result['sha256'],'rpcId':result['rpcId'],'requestContext':result['request'],'plan':result['plan'],'counts':{'frames':result['frameCount'],'externalBalanceOfStaticcalls':result['externalBalanceOfStaticcallCount']},'legs':result['balanceMatrix']},indent=2)+'\n')
    print(json.dumps({'status':'OK','sha256':result['sha256'],'counts':{'frames':result['frameCount'],'externalBalanceOfStaticcalls':result['externalBalanceOfStaticcallCount'],'delegatecalls':result['delegatecallCount']},'plan':result['plan'],'legs':result['balanceMatrix'],'rootError':result['rootError'],'rootHasOutputKey':result['rootHasOutputKey']},indent=2))
if __name__=='__main__':
    try: main()
    except Exception as e: print(f'ERROR {type(e).__name__}: {e}',file=sys.stderr); sys.exit(2)
