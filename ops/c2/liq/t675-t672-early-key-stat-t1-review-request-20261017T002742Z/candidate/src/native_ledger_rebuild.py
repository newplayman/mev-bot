"""Offline, source-pinned daily wei ledger proof rebuilder. It never performs RPC."""
from __future__ import annotations
import hashlib, json, re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

SCHEMA = 'rh-daily-native-ledger-rebuild-input/v1'
PROOF_SCHEMA = 'rh-daily-native-ledger-proof/v1'
EOA = '0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A'
CHAIN_ID = 4663
WINDOW_START = '2026-10-14T19:38:20Z'
WINDOW_END = '2026-10-21T19:38:20Z'
SENDER_GLOBAL_CAP = 48
SENDER_CALLS_ALREADY_USED = 2
SENDER_REMAINING = SENDER_GLOBAL_CAP - SENDER_CALLS_ALREADY_USED

def sha(data: bytes) -> str: return hashlib.sha256(data).hexdigest()
def canonical(v) -> bytes: return json.dumps(v, sort_keys=True, separators=(',', ':')).encode()
def hx(v):
    if not isinstance(v, str) or not re.fullmatch(r'0x[0-9a-fA-F]+', v): raise ValueError('RPC_HEX_UNKNOWN')
    return int(v, 16)
def valid_hash(v): return isinstance(v, str) and re.fullmatch(r'0x[0-9a-fA-F]{64}', v) is not None

def verify_record(rec, *, method=None, params=None):
    if not isinstance(rec, dict) or rec.get('http_status') != 200: raise ValueError('RPC_RECORD_HTTP_UNKNOWN')
    req=rec.get('request'); raw=rec.get('response_raw')
    if not isinstance(req,dict) or req.get('jsonrpc')!='2.0' or type(req.get('id')) not in (int,str) or not isinstance(raw,str): raise ValueError('RPC_RECORD_SHAPE_UNKNOWN')
    if method is not None and req.get('method') != method: raise ValueError('RPC_METHOD_MISMATCH')
    if params is not None and req.get('params') != params: raise ValueError('RPC_PARAMS_MISMATCH')
    if sha(raw.encode()) != rec.get('response_sha256'): raise ValueError('RPC_RAW_SHA_MISMATCH')
    try: response=json.loads(raw)
    except Exception: raise ValueError('RPC_RAW_JSON_INVALID') from None
    if response.get('id') != req['id'] or response.get('error') is not None or 'result' not in response: raise ValueError('RPC_ID_OR_ERROR_UNKNOWN')
    return response['result']

def _block(record, number):
    result=verify_record(record,method='eth_getBlockByNumber',params=[hex(number),False])
    if not isinstance(result,dict) or hx(result.get('number'))!=number or not valid_hash(result.get('hash')) or not valid_hash(result.get('parentHash')): raise ValueError('BOUNDARY_HEADER_UNKNOWN')
    return result

def rebuild(input_value: dict, *, expected_program_sha256: str, actual_program_sha256: str) -> dict:
    """Validate exact raw RPC inputs, then return a deterministic daily proof or fail closed."""
    if actual_program_sha256 != expected_program_sha256: raise ValueError('REBUILDER_PROGRAM_SHA_MISMATCH')
    if not isinstance(input_value,dict) or input_value.get('schema')!=SCHEMA: raise ValueError('REBUILD_INPUT_SCHEMA_UNKNOWN')
    if input_value.get('rebuild_program_sha256') != expected_program_sha256: raise ValueError('REBUILD_INPUT_PROGRAM_SHA_MISMATCH')
    try: day=date.fromisoformat(input_value['utc_day'])
    except Exception: raise ValueError('UTC_DAY_INVALID') from None
    midnight=datetime.combine(day,datetime.min.time(),tzinfo=timezone.utc).timestamp()
    records=input_value.get('records')
    if not isinstance(records,dict): raise ValueError('RPC_RECORDS_MISSING_UNKNOWN')
    if any(not isinstance(r,dict) or type(r.get('new_attempt')) is not bool or r.get('source_class') not in ('archive','cached','sender_new') for r in records.values()):
        raise ValueError('RPC_ATTEMPT_PROVENANCE_UNKNOWN')
    if any(not isinstance(rid,str) or str(record.get('request',{}).get('id'))!=rid for rid,record in records.items()):
        raise ValueError('RPC_RECORD_ID_KEY_MISMATCH')
    if any((r['source_class']=='sender_new') != r['new_attempt'] for r in records.values()):
        raise ValueError('RPC_SOURCE_CLASS_ATTEMPT_MISMATCH')
    new_rpc_count=sum(1 for r in records.values() if r['new_attempt'] is True)
    if new_rpc_count < 0 or new_rpc_count>SENDER_REMAINING: raise ValueError('SENDER_REMAINING_RPC_CAP_EXCEEDED')
    declared_new_ids=input_value.get('new_rpc_record_ids')
    actual_new_ids={rid for rid,record in records.items() if record['new_attempt'] is True}
    if not isinstance(declared_new_ids,list) or any(not isinstance(rid,str) for rid in declared_new_ids) or len(set(declared_new_ids))!=len(declared_new_ids) or set(declared_new_ids)!=actual_new_ids:
        raise ValueError('NEW_RPC_RECORD_IDS_MISMATCH')
    reported_new_rpc_count=input_value.get('new_rpc_count')
    if type(reported_new_rpc_count) is not int or reported_new_rpc_count < 0:
        raise ValueError('NEW_RPC_COUNT_INVALID')
    if reported_new_rpc_count!=new_rpc_count: raise ValueError('NEW_RPC_COUNT_MISMATCH')
    sender_calls=[]
    for rid,record in records.items():
        if record['source_class']!='sender_new': continue
        seq=record.get('sender_rpc_seq'); stamp=record.get('attempted_at_utc')
        if type(seq) is not int or seq<0 or not isinstance(stamp,str) or not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z',stamp): raise ValueError('SENDER_RPC_RATE_PROVENANCE_UNKNOWN')
        try: instant=datetime.strptime(stamp,'%Y-%m-%dT%H:%M:%S.%fZ').replace(tzinfo=timezone.utc).timestamp()
        except Exception: raise ValueError('SENDER_RPC_RATE_PROVENANCE_UNKNOWN') from None
        sender_calls.append((seq,instant,rid))
    sender_calls.sort()
    if len({x[0] for x in sender_calls})!=len(sender_calls) or any(b[0]!=a[0]+1 for a,b in zip(sender_calls,sender_calls[1:])): raise ValueError('SENDER_RPC_SEQUENCE_GAP_OR_DUPLICATE')
    if any(b[1]-a[1]<0.5 for a,b in zip(sender_calls,sender_calls[1:])): raise ValueError('SENDER_RPC_RATE_EXCEEDS_2_PER_SECOND')
    ids=input_value.get('record_ids',{})
    legacy=input_value.get('legacy_reconciliation')
    if not isinstance(legacy,dict) or type(legacy.get('journal_rows')) is not int or type(legacy.get('uncertain_rows')) is not int or not isinstance(legacy.get('uncertain_nonces'),list): raise ValueError('LEGACY_RECONCILIATION_MISSING_UNKNOWN')
    def rec(k):
        rid=ids.get(k)
        if not isinstance(rid,str) or rid not in records: raise ValueError('REQUIRED_RECORD_MISSING:'+k)
        return records[rid]
    def ensure_registered(raw):
        if not isinstance(raw,dict): raise ValueError('RPC_RECORD_NOT_REGISTERED_OR_PROVENANCE_MISMATCH')
        rid=str(raw.get('request',{}).get('id'))
        registered=records.get(rid)
        if not isinstance(registered,dict) or any(raw.get(k)!=registered.get(k) for k in ('request','response_raw','response_sha256','http_status','new_attempt','source_class')):
            raise ValueError('RPC_RECORD_NOT_REGISTERED_OR_PROVENANCE_MISMATCH')
    chain=verify_record(rec('chain_id'),method='eth_chainId',params=[])
    if hx(chain)!=CHAIN_ID: raise ValueError('CHAIN_ID_MISMATCH')
    syncing=verify_record(rec('syncing'),method='eth_syncing',params=[])
    if syncing is not False: raise ValueError('SYNCING_UNKNOWN_OR_ACTIVE')
    mode=input_value.get('proof_mode')
    if mode not in ('historical_closed_day','current_day'): raise ValueError('PROOF_MODE_UNKNOWN')
    if mode=='historical_closed_day':
        for record in records.values():
            params=record['request'].get('params',[])
            if 'latest' in params or 'pending' in params: raise ValueError('HISTORICAL_QUERY_NOT_HEIGHT_PINNED')
    before_n=input_value.get('day_start_parent_number')
    if type(before_n) is not int or before_n<0: raise ValueError('UTC_BOUNDARY_BLOCK_NUMBER_UNKNOWN')
    before=_block(rec('day_start_parent'),before_n)
    first=_block(rec('first_day_block'),before_n+1)
    bt=hx(before['timestamp']); ft=hx(first['timestamp'])
    if not bt < midnight <= ft or first['parentHash'].lower()!=before['hash'].lower(): raise ValueError('UTC_START_BOUNDARY_NOT_ADJACENT_CANONICAL')
    anchor_nonce=hx(verify_record(rec('nonce_at_day_start'),method='eth_getTransactionCount',params=[EOA,hex(before_n)]))
    anchor_balance=hx(verify_record(rec('balance_at_day_start'),method='eth_getBalance',params=[EOA,hex(before_n)]))
    if mode=='historical_closed_day':
        end_n=input_value.get('day_end_parent_number')
        if type(end_n) is not int or end_n<before_n+1: raise ValueError('UTC_END_BOUNDARY_BLOCK_NUMBER_UNKNOWN')
        end_header=_block(rec('day_end_parent'),end_n)
        next_header=_block(rec('first_next_day_block'),end_n+1)
        end_ts=hx(end_header['timestamp']); next_ts=hx(next_header['timestamp'])
        if not (midnight+86399 >= end_ts >= midnight) or not (end_ts < midnight+86400 <= next_ts) or next_header['parentHash'].lower()!=end_header['hash'].lower(): raise ValueError('UTC_END_BOUNDARY_NOT_ADJACENT_CANONICAL')
        head_n=end_n; head_hash=end_header['hash'].lower()
        n_latest=hx(verify_record(rec('nonce_at_day_end'),method='eth_getTransactionCount',params=[EOA,hex(end_n)]))
        bal_latest=hx(verify_record(rec('balance_at_day_end'),method='eth_getBalance',params=[EOA,hex(end_n)]))
    else:
        head=verify_record(rec('current_head'),method='eth_getBlockByNumber',params=['latest',False])
        if not isinstance(head,dict) or not valid_hash(head.get('hash')) or hx(head.get('number'))<before_n+1: raise ValueError('CURRENT_HEAD_UNKNOWN')
        head_n=hx(head['number']); head_hash=head['hash'].lower()
        head_ts=hx(head.get('timestamp'))
        if not (midnight<=head_ts<midnight+86400): raise ValueError('CURRENT_HEAD_OUTSIDE_UTC_DAY')
        n_latest=hx(verify_record(rec('nonce_latest'),method='eth_getTransactionCount',params=[EOA,hex(head_n)]))
        n_pending=hx(verify_record(rec('nonce_pending'),method='eth_getTransactionCount',params=[EOA,'pending']))
        bal_latest=hx(verify_record(rec('balance_latest'),method='eth_getBalance',params=[EOA,hex(head_n)]))
        if n_latest != n_pending: raise ValueError('PENDING_NONCE_AMBIGUOUS')
    if n_latest < anchor_nonce: raise ValueError('NONCE_REGRESSION_UNKNOWN')
    txs=input_value.get('known_transactions')
    if not isinstance(txs,list) or len(txs)!=n_latest-anchor_nonce: raise ValueError('KNOWN_TX_NONCE_COVERAGE_UNKNOWN')
    fees=0; outgoing_value=0; tx_hashes=[]
    for offset,item in enumerate(txs):
        if not isinstance(item,dict): raise ValueError('KNOWN_TX_RECORD_UNKNOWN')
        for field in ('transaction','receipt','canonical_block'): ensure_registered(item.get(field))
        tx=verify_record(item.get('transaction'),method='eth_getTransactionByHash',params=[item.get('hash')])
        receipt=verify_record(item.get('receipt'),method='eth_getTransactionReceipt',params=[item.get('hash')])
        if not isinstance(tx,dict) or not isinstance(receipt,dict): raise ValueError('KNOWN_TX_RESULT_UNKNOWN')
        if tx.get('hash','').lower()!=str(item.get('hash','')).lower() or tx.get('from','').lower()!=EOA.lower() or hx(tx.get('nonce'))!=anchor_nonce+offset or hx(tx.get('blockNumber'))!=hx(receipt.get('blockNumber')) or tx.get('blockHash','').lower()!=str(receipt.get('blockHash','')).lower(): raise ValueError('KNOWN_TX_IDENTITY_OR_NONCE_UNKNOWN')
        if receipt.get('transactionHash','').lower()!=tx['hash'].lower() or hx(receipt.get('status')) not in (0,1): raise ValueError('KNOWN_TX_RECEIPT_UNKNOWN')
        block_n=hx(receipt.get('blockNumber')); blockrec=verify_record(item.get('canonical_block'),method='eth_getBlockByNumber',params=[hex(block_n),False])
        if not isinstance(blockrec,dict) or blockrec.get('hash','').lower()!=str(receipt.get('blockHash','')).lower() or hx(blockrec.get('number'))!=block_n or not (before_n < block_n <= head_n): raise ValueError('KNOWN_TX_NOT_CANONICAL_OR_IN_DAY')
        block_ts=hx(blockrec.get('timestamp'))
        if not (midnight <= block_ts < midnight+86400): raise ValueError('KNOWN_TX_TIMESTAMP_OUTSIDE_UTC_DAY')
        fees += hx(receipt.get('gasUsed')) * hx(receipt.get('effectiveGasPrice'))
        val=hx(tx.get('value','0x0'))
        if (tx.get('to') or '').lower()!=EOA.lower(): outgoing_value += val
        tx_hashes.append(tx['hash'].lower())
    expected_balance=anchor_balance-fees-outgoing_value
    # This narrow proof accepts only a fully explained net balance delta. Any unexplained
    # inbound movement, token-independent native movement, or balance source mismatch blocks.
    if bal_latest != expected_balance: raise ValueError('NATIVE_BALANCE_DELTA_UNEXPLAINED')
    prior=input_value.get('prior_daily_proofs',[])
    if not isinstance(prior,list) or len(prior)>7: raise ValueError('PRIOR_PROOF_CHAIN_UNKNOWN')
    carry=0; prev_sha=None; prior_day=None; first_prior_day=None
    for wrapper in prior:
        if not isinstance(wrapper,dict) or not isinstance(wrapper.get('input'),dict) or not isinstance(wrapper.get('proof'),dict): raise ValueError('PRIOR_CLOSED_DAY_INPUT_OR_PROOF_MISSING')
        prior_input=wrapper['input']; claimed=wrapper['proof']
        if prior_input.get('proof_mode')!='historical_closed_day' or prior_input.get('rebuild_program_sha256')!=expected_program_sha256: raise ValueError('PRIOR_DAY_NOT_CLOSED_OR_PROGRAM_MISMATCH')
        rebuilt_prior=rebuild(prior_input,expected_program_sha256=expected_program_sha256,actual_program_sha256=actual_program_sha256)
        if claimed!=rebuilt_prior: raise ValueError('PRIOR_CLOSED_DAY_REPLAY_MISMATCH')
        pd=date.fromisoformat(rebuilt_prior.get('utc_day',''))
        if first_prior_day is None: first_prior_day=pd
        if prior_day is not None and pd != prior_day+timedelta(days=1): raise ValueError('PRIOR_PROOF_DAY_GAP')
        if pd>=day or rebuilt_prior.get('previous_proof_sha256')!=prev_sha: raise ValueError('PRIOR_PROOF_NOT_BEFORE_CURRENT_DAY_OR_CHAIN_MISMATCH')
        if type(rebuilt_prior.get('window_fee_spent_wei')) is not int or rebuilt_prior['window_fee_spent_wei']<0: raise ValueError('PRIOR_WINDOW_FEE_UNKNOWN')
        if int(rebuilt_prior.get('envelope_spent_through_day_wei',-1)) != carry + rebuilt_prior['window_fee_spent_wei']: raise ValueError('PRIOR_PROOF_CARRY_ARITHMETIC_INVALID')
        carry=int(rebuilt_prior['envelope_spent_through_day_wei']); prev_sha=rebuilt_prior['proof_sha256']; prior_day=pd
    sender_by_seq={}
    def collect_sender_calls(value,depth=0):
        if depth>7: raise ValueError('SENDER_GLOBAL_CALL_CHAIN_TOO_DEEP')
        for rid,record in value.get('records',{}).items():
            if record.get('source_class')!='sender_new': continue
            seq=record['sender_rpc_seq'];signature=(record['request'],record['response_sha256'],record['attempted_at_utc'])
            if seq in sender_by_seq and sender_by_seq[seq]!=signature: raise ValueError('SENDER_GLOBAL_SEQUENCE_REBOUND')
            sender_by_seq[seq]=signature
        for item in value.get('prior_daily_proofs',[]): collect_sender_calls(item['input'],depth+1)
    collect_sender_calls(input_value)
    if SENDER_CALLS_ALREADY_USED+len(sender_by_seq)>SENDER_GLOBAL_CAP: raise ValueError('SENDER_GLOBAL_RPC_CAP_EXCEEDED')
    global_times=[]
    for seq,signature in sorted(sender_by_seq.items()):
        try: global_times.append(datetime.strptime(signature[2],'%Y-%m-%dT%H:%M:%S.%fZ').replace(tzinfo=timezone.utc).timestamp())
        except Exception: raise ValueError('SENDER_RPC_RATE_PROVENANCE_UNKNOWN') from None
    if any(b-a<0.5 for a,b in zip(global_times,global_times[1:])): raise ValueError('SENDER_GLOBAL_RPC_RATE_EXCEEDS_2_PER_SECOND')
    if prior_day is not None and prior_day+timedelta(days=1)!=day: raise ValueError('PRIOR_DAILY_PROOF_MISSING')
    if not (WINDOW_START[:10] <= day.isoformat() <= WINDOW_END[:10]): raise ValueError('UTC_DAY_OUTSIDE_AUTH_WINDOW')
    if day.isoformat()==WINDOW_START[:10]:
        if prior_day is not None: raise ValueError('WINDOW_OPENING_PROOF_MUST_HAVE_EMPTY_PRIOR_CHAIN')
        carry=0;prev_sha=None
    else:
        if prior_day is None or first_prior_day != date.fromisoformat(WINDOW_START[:10]): raise ValueError('WINDOW_START_DAILY_PROOF_CHAIN_MISSING')
        if prior_day != day-timedelta(days=1): raise ValueError('PRIOR_DAILY_PROOF_MISSING')
    window_start_ts=int(datetime.strptime(WINDOW_START,'%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc).timestamp())
    window_fee=fees if day.isoformat()!=WINDOW_START[:10] else 0
    if day.isoformat()==WINDOW_START[:10]:
        for item in txs:
            receipt=verify_record(item['receipt'],method='eth_getTransactionReceipt',params=[item.get('hash')]); bn=hx(receipt['blockNumber'])
            block=verify_record(item['canonical_block'],method='eth_getBlockByNumber',params=[hex(bn),False])
            if hx(block['timestamp'])>=window_start_ts: window_fee += hx(receipt['gasUsed'])*hx(receipt['effectiveGasPrice'])
    proof={
      'schema':PROOF_SCHEMA,'rebuild_program_sha256':expected_program_sha256,'utc_day':day.isoformat(),'proof_mode':mode,
      'previous_proof_sha256':prev_sha,'window_start_utc':WINDOW_START,'window_end_utc':WINDOW_END,
      'chain_id':CHAIN_ID,'deployer':EOA,'day_start_parent_number':before_n,'day_start_parent_hash':before['hash'].lower(),
      'first_day_block_number':before_n+1,'first_day_block_hash':first['hash'].lower(),'current_head_number':head_n,'current_head_hash':head_hash,
      'baseline_nonce':anchor_nonce,'covered_through_nonce':n_latest,'baseline_balance_wei':anchor_balance,'current_balance_wei':bal_latest,
      'daily_gas_spent_wei':fees,'daily_outgoing_value_wei':outgoing_value,'window_fee_spent_wei':window_fee,'envelope_spent_through_day_wei':carry+window_fee,
      'known_transaction_hashes':tx_hashes,'rpc_record_ids':sorted(str(v) for v in ids.values()),
      'legacy_reconciliation_sha256':sha(canonical(legacy)),'legacy_uncertain_rows':legacy['uncertain_rows'],'legacy_uncertain_nonces':legacy['uncertain_nonces'],
      'inputs_sha256':sha(canonical(input_value)),'balance_delta_wei':anchor_balance-bal_latest,'new_rpc_count':new_rpc_count,
      'sender_calls_used_before':SENDER_CALLS_ALREADY_USED,'sender_global_unique_calls':len(sender_by_seq),'sender_global_total_after':SENDER_CALLS_ALREADY_USED+len(sender_by_seq),'sender_global_cap':SENDER_GLOBAL_CAP,
    }
    if mode=='historical_closed_day':
        proof.update({'day_end_parent_number':end_n,'day_end_parent_hash':end_header['hash'].lower(),'first_next_day_block_number':end_n+1,'first_next_day_block_hash':next_header['hash'].lower(),'closed_day':True})
    proof['proof_sha256']=sha(canonical(proof))
    return proof

def load_input(path:Path):
    value=json.loads(path.read_text())
    if not isinstance(value,dict): raise ValueError('REBUILD_INPUT_NOT_OBJECT')
    return value

def main(argv=None):
    import argparse
    ap=argparse.ArgumentParser(); ap.add_argument('--input',type=Path,required=True); ap.add_argument('--output',type=Path,required=True)
    args=ap.parse_args(); own=sha(Path(__file__).read_bytes())
    try:
        import native_wei
        proof=rebuild(load_input(args.input),expected_program_sha256=native_wei.REBUILD_PROGRAM_SHA,actual_program_sha256=own)
        with args.output.open('xb') as f: f.write(canonical(proof)+b'\n'); f.flush()
        print(json.dumps({'status':'PROOF_WRITTEN','proof_sha256':proof['proof_sha256'],'program_sha256':own,'rpc_count':0},sort_keys=True)); return 0
    except Exception as e:
        print(json.dumps({'status':'BLOCKED','reason':type(e).__name__+':'+str(e),'rpc_count':0},sort_keys=True)); return 2
if __name__=='__main__': raise SystemExit(main())
