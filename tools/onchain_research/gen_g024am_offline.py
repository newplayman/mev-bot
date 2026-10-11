#!/usr/bin/env python3
"""Offline, source-bound event evidence index for the frozen World Chain sample."""
from __future__ import annotations
import argparse, csv, hashlib, json, re
from collections import Counter
from pathlib import Path

ROOT = Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ae')
OUT = Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024am/out')
HEX = re.compile(r'^0x[0-9a-fA-F]*$')


def keccak(data: bytes) -> bytes:
    from Crypto.Hash import keccak as _k
    h = _k.new(digest_bits=256); h.update(data); return h.digest()

V2 = '0x' + keccak(b'Swap(address,uint256,uint256,uint256,uint256,address)').hex()
V3 = '0x' + keccak(b'Swap(address,address,int256,int256,uint160,uint128,int24)').hex()
TRANSFER = '0x' + keccak(b'Transfer(address,address,uint256)').hex()


def valid_shape(log):
    try:
        address, topics, data, index = log['address'], log['topics'], log['data'], log['logIndex']
        if not isinstance(address, str) or not re.fullmatch(r'0x[0-9a-fA-F]{40}', address): return False
        if not isinstance(data, str) or not HEX.fullmatch(data) or len(data[2:]) % 2: return False
        if not isinstance(index, str) or not re.fullmatch(r'0x[0-9a-fA-F]+', index): return False
        if not isinstance(topics, list) or not topics or any(not isinstance(t, str) or not re.fullmatch(r'0x[0-9a-fA-F]{64}', t) for t in topics): return False
        sig = topics[0].lower()
        return (sig == V2 and len(topics) == 3 and len(data) == 2 + 4 * 64) or (sig == V3 and len(topics) == 3 and len(data) == 2 + 5 * 64)
    except (KeyError, TypeError):
        return False


def load_lines(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'))


def ledger_bodies(base, ledger_path):
    """Return only SHA-verified ledger bodies; every excluded body is explicit."""
    ledger = load_lines(ledger_path); out = []; issues = []
    dispatched = Counter(x.get('request_id') for x in ledger if x.get('state') == 'dispatched')
    complete = Counter(x.get('request_id') for x in ledger if x.get('state') == 'complete')
    for row in ledger:
        if row.get('state') != 'complete': continue
        rid, rel = row.get('request_id'), row.get('raw_path')
        if not rid or not rel:
            issues.append({'request_id': rid, 'method': row.get('method'), 'problem': 'missing request_id/raw_path; excluded'})
            continue
        if dispatched[rid] != 1 or complete[rid] != 1:
            issues.append({'request_id': rid, 'method': row.get('method'), 'problem': 'duplicate or unmatched ledger request; excluded'})
            continue
        path = base.parent / rel
        if not path.is_file():
            issues.append({'request_id': rid, 'method': row.get('method'), 'problem': 'missing raw body; excluded'})
            continue
        body = path.read_bytes(); sha = hashlib.sha256(body).hexdigest()
        if not isinstance(row.get('raw_sha256'), str) or row['raw_sha256'].lower() != sha:
            issues.append({'request_id': rid, 'method': row.get('method'), 'problem': 'ledger SHA mismatch; excluded'})
            continue
        try: obj = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            issues.append({'request_id': rid, 'method': row.get('method'), 'problem': 'invalid JSON body; excluded'})
            continue
        out.append((row, sha, obj))
    return out, Counter(x.get('method') for x in ledger if x.get('state') == 'dispatched'), ledger, issues


def rpc_result_matches(original, observed):
    return original is not None and observed is not None and original == observed


def _original_result(path):
    try:
        value = json.loads(path.read_text())
        return value.get('result') if isinstance(value, dict) and 'result' in value else value
    except (ValueError, OSError):
        return None


def _event_key(log):
    return canonical({k: log.get(k) for k in ('address', 'topics', 'data', 'transactionHash', 'blockNumber', 'logIndex')})


def analyze(input_root=ROOT, output_root=OUT):
    input_root, output_root = Path(input_root), Path(output_root)
    base = input_root / 'worldchain'; manifest = json.loads((base / 'manifest.json').read_text())
    bodies, cumulative, ledger, integrity_issues = ledger_bodies(base, input_root / 'ledger/worldchain.jsonl')
    state_counts = Counter(x.get('state', 'UNKNOWN') for x in ledger)
    dispatched_ids = {x.get('request_id') for x in ledger if x.get('state') == 'dispatched'}
    completed_ids = {x.get('request_id') for x in ledger if x.get('state') == 'complete'}
    verified_by_method = {}
    for row, sha, obj in bodies:
        verified_by_method.setdefault(row.get('method'), []).append((row, sha, obj))

    start, end = manifest.get('window', {}).get('from_block'), manifest.get('window', {}).get('to_block')
    floor = int(manifest.get('requests_start_cumulative', 0))
    selected = []
    for item in verified_by_method.get('eth_getLogs', []):
        row = item[0]; span = row.get('block_span')
        try: seq = int(row['request_id'].rsplit('-', 1)[-1])
        except (KeyError, ValueError): continue
        if seq > floor and isinstance(span, list) and len(span) == 2 and start is not None and end is not None and span[0] >= start and span[1] <= end:
            selected.append(item)
    selected.sort(key=lambda x: x[0]['request_id'])

    log_by_tx = {}; missing_hash_log_keys = set(); seen_log_keys = set(); malformed_swap_shapes = []; malformed_keys = set()
    for row, sha, obj in selected:
        result = obj.get('result')
        if not isinstance(result, list):
            integrity_issues.append({'request_id': row['request_id'], 'method': row.get('method'), 'problem': 'getLogs result is not array; excluded'})
            continue
        for log in result:
            if not isinstance(log, dict): continue
            fingerprint = _event_key(log)
            if fingerprint in seen_log_keys: continue
            seen_log_keys.add(fingerprint)
            txhash = log.get('transactionHash')
            has_hash = isinstance(txhash, str) and re.fullmatch(r'0x[0-9a-fA-F]{64}', txhash)
            if not has_hash: missing_hash_log_keys.add(fingerprint)
            topics = log.get('topics')
            sig = topics[0].lower() if isinstance(topics, list) and topics and isinstance(topics[0], str) else None
            if sig in (V2, V3) and not valid_shape(log):
                if fingerprint not in malformed_keys:
                    malformed_swap_shapes.append({'request_id': row['request_id'], 'transactionHash': log.get('transactionHash'), 'problem': 'recognized Swap topic with invalid shape; excluded'}); malformed_keys.add(fingerprint)
                continue
            if not valid_shape(log): continue
            if not has_hash: continue
            log_by_tx.setdefault(txhash.lower(), []).append(log)

    # Collapse repeated getLogs events across overlapping requests before denominator/parity.
    log_by_tx = {h: list({_event_key(log): log for log in logs}.values()) for h, logs in log_by_tx.items()}
    persisted_rows = load_lines(base / 'transactions.jsonl')
    duplicate_candidate_rows = len(persisted_rows) - len({x.get('tx_hash', '').lower() for x in persisted_rows})
    all_candidates = sorted(h for h, logs in log_by_tx.items() if len(logs) >= 2)
    candidates = all_candidates[:50]

    receipts = {}; txs = {}
    for method, target in [('eth_getTransactionReceipt', receipts), ('eth_getTransactionByHash', txs)]:
        for row, sha, obj in verified_by_method.get(method, []):
            result = obj.get('result')
            if isinstance(result, dict):
                key = result.get('transactionHash') or result.get('hash')
                if isinstance(key, str): target.setdefault(key.lower(), []).append((row, sha, result))
    originals_receipt = {}; originals_tx = {}
    for path in base.glob('*.receipt.json'):
        val = _original_result(path); key = val.get('transactionHash') if isinstance(val, dict) else None
        if key: originals_receipt[key.lower()] = val
    for path in base.glob('*.tx.json'):
        val = _original_result(path); key = val.get('hash') if isinstance(val, dict) else None
        if key: originals_tx[key.lower()] = val

    events = []; samples = []; emitter_counts = Counter(); mismatches = []; duplicate_responses_collapsed = {'receipt': 0, 'transaction': 0}
    for txhash in candidates:
        rr_all, tr_all = receipts.get(txhash, []), txs.get(txhash, [])
        rr_map = {canonical(x[2]): x for x in rr_all}; tr_map = {canonical(x[2]): x for x in tr_all}
        duplicate_responses_collapsed['receipt'] += max(0, len(rr_all) - len(rr_map))
        duplicate_responses_collapsed['transaction'] += max(0, len(tr_all) - len(tr_map))
        rr, tr = list(rr_map.values()), list(tr_map.values())
        receipt = rr[0][2] if len(rr) == 1 else None
        tx = tr[0][2] if len(tr) == 1 else None
        receipt_ok = len(rr) == 1 and rpc_result_matches(originals_receipt.get(txhash), receipt)
        tx_ok = len(tr) == 1 and rpc_result_matches(originals_tx.get(txhash), tx)
        if len(rr) > 1 or len(tr) > 1: mismatches.append({'tx_hash': txhash, 'kind': 'conflicting verified receipt/transaction results; excluded'})
        if receipt is not None and not receipt_ok: mismatches.append({'tx_hash': txhash, 'kind': 'receipt copy differs from source RPC result; excluded'})
        if tx is not None and not tx_ok: mismatches.append({'tx_hash': txhash, 'kind': 'transaction copy differs from source RPC result; excluded'})
        receipt_logs = receipt.get('logs', []) if receipt_ok and isinstance(receipt.get('logs'), list) else []
        getlogs = log_by_tx.get(txhash, [])
        receipt_swaps = [x for x in receipt_logs if isinstance(x, dict) and valid_shape(x)]
        getlogs_swaps = [x for x in getlogs if valid_shape(x)]
        receipt_counter = Counter(_event_key(x) for x in receipt_swaps)
        getlogs_counter = Counter(_event_key(x) for x in getlogs_swaps)
        parity = 'UNKNOWN' if not receipt_ok or not tx_ok or txhash not in log_by_tx else ('MATCH' if receipt_counter == getlogs_counter else 'MISMATCH')
        if parity == 'MISMATCH': mismatches.append({'tx_hash': txhash, 'kind': 'standard V2/V3 Swap multiset mismatch'})
        if receipt_ok and tx_ok:
            for log in receipt_swaps:
                event = {'tx_hash': txhash, 'blockNumber': receipt.get('blockNumber'), 'logIndex': log.get('logIndex'), 'emitter': log['address'].lower(), 'topics': log['topics'], 'data': log['data'], 'event': 'V2_SWAP' if log['topics'][0].lower() == V2 else 'V3_SWAP'}
                events.append(event); emitter_counts[event['emitter']] += 1
        transfer_obs = []
        if receipt_ok:
            for log in receipt_logs:
                topics = log.get('topics', []) if isinstance(log, dict) else []
                if len(topics) == 3 and isinstance(topics[0], str) and topics[0].lower() == TRANSFER and all(isinstance(t, str) and re.fullmatch(r'0x[0-9a-fA-F]{64}', t) for t in topics):
                    transfer_obs.append({'emitter': log.get('address'), 'from': '0x' + topics[1][-40:], 'to': '0x' + topics[2][-40:], 'data': log.get('data'), 'logIndex': log.get('logIndex')})
        samples.append({'tx_hash': txhash, 'receipt_status': 'VERIFIED' if receipt_ok else 'UNKNOWN', 'transaction_status': 'VERIFIED' if tx_ok else 'UNKNOWN', 'receipt_request_id': rr[0][0]['request_id'] if len(rr) == 1 else None, 'receipt_raw_path': rr[0][0].get('raw_path') if len(rr) == 1 else None, 'receipt_sha256': rr[0][1] if len(rr) == 1 else None, 'transaction_request_id': tr[0][0]['request_id'] if len(tr) == 1 else None, 'transaction_raw_path': tr[0][0].get('raw_path') if len(tr) == 1 else None, 'transaction_sha256': tr[0][1] if len(tr) == 1 else None, 'receipt_tx_value': tx.get('value') if tx_ok else None, 'getLogs_parity': parity, 'swap_event_count': len(receipt_swaps) if receipt_ok else None, 'transfers_observed': transfer_obs if receipt_ok else None, 'qualification': 'emitter is not verified pool; signature is not protocol; from is not bot; transfer is observation, not economic closure'})

    events.sort(key=lambda e: (int(e['blockNumber'], 16), int(e['logIndex'], 16), e['tx_hash']))
    missing_ids = sorted(dispatched_ids - completed_ids)
    output_root.mkdir(parents=True, exist_ok=True)
    payload = {'manifest': manifest, 'cumulative_dispatched_requests': dict(cumulative), 'ledger_state_counts': dict(state_counts), 'dispatched_without_complete_post': missing_ids, 'integrity_issues': integrity_issues, 'final_window_verified_getLogs_requests': len(selected), 'candidate_denominator_recomputed': len(all_candidates), 'manifest_candidate_count_total': manifest.get('candidate_count_total'), 'persisted_candidate_rows': len(persisted_rows), 'duplicate_candidate_rows': duplicate_candidate_rows, 'duplicate_rpc_responses_collapsed': duplicate_responses_collapsed, 'candidate_sample_size': len(candidates), 'candidate_sample_rule': 'unique lowercase transaction hashes with >=2 distinct standard V2/V3 Swap logs in verified final-window getLogs; lowest hashes, max 50', 'missing_hash_log_count': len(missing_hash_log_keys), 'invalid_swap_shape_count': len(malformed_swap_shapes), 'invalid_swap_shapes': malformed_swap_shapes, 'mismatches': mismatches, 'samples': samples, 'events': events, 'emitter_frequency': emitter_counts, 'unknowns': {'unsupported_topics_shapes': 'UNKNOWN', 'pool_identity': 'UNKNOWN', 'protocol_identity': 'UNKNOWN', 'bot_identity': 'UNKNOWN', 'route': 'UNKNOWN', 'net': 'UNKNOWN', 'native/L1/USD/infra': 'UNKNOWN', 'G015': 'UNKNOWN'}}
    (output_root / 'sample.json').write_text(json.dumps(payload, indent=2) + '\n')
    with (output_root / 'events.csv').open('w') as f:
        writer = csv.DictWriter(f, fieldnames=['tx_hash', 'blockNumber', 'logIndex', 'emitter', 'event', 'topics', 'data']); writer.writeheader()
        for event in events: writer.writerow({**event, 'topics': json.dumps(event['topics'])})
    fields = ['tx_hash', 'receipt_status', 'transaction_status', 'getLogs_parity', 'receipt_sha256', 'transaction_sha256', 'receipt_tx_value', 'swap_event_count']
    with (output_root / 'transactions.csv').open('w') as f:
        writer = csv.DictWriter(f, fieldnames=fields); writer.writeheader(); writer.writerows({k: x.get(k) for k in fields} for x in samples)
    inputs = [base / 'manifest.json', input_root / 'ledger/worldchain.jsonl', base / 'transactions.jsonl'] + [base.parent / x['raw_path'] for x in ledger if x.get('state') == 'complete' and x.get('raw_path')]
    inputs += list(base.glob('*.receipt.json')) + list(base.glob('*.tx.json'))
    inventory = [{'path': str(p), 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()} for p in sorted(set(inputs)) if p.is_file()]
    output_hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(output_root.iterdir()) if p.is_file() and p.name != 'sha256.json'}
    (output_root / 'sha256.json').write_text(json.dumps({'inputs': inventory, 'outputs': output_hashes}, indent=2) + '\n')
    return len(candidates), len(events), len(integrity_issues), len(mismatches)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(); parser.add_argument('--input-root', type=Path, default=ROOT); parser.add_argument('--output-root', type=Path, default=OUT); args = parser.parse_args()
    print('candidate_sample,events,integrity_issues,mismatches=', *analyze(args.input_root, args.output_root))
