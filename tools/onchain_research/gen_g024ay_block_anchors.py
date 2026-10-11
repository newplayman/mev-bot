#!/usr/bin/env python3
"""Freeze verified G027 block responses before aligning eth_call scopes."""
import argparse
import csv
import hashlib
import json
import pathlib
import re
from collections import defaultdict

BASE = pathlib.Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g027')
OUT = pathlib.Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ay/out')
UNKNOWN = 'UNKNOWN'
HASH_RE = re.compile(r'^0x[0-9a-fA-F]{64}$')
PAIR_FIELDS = ('caller', 'call_id', 'started_at_utc', 'method', 'params', 'url', 'request_id', 'jsonrpc_id')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def hx(value):
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and re.fullmatch(r'0x[0-9a-fA-F]+', value):
        return int(value, 16)
    return None


def request_key(row):
    # This is a ledger pairing key, not an independent JSON-RPC request id.
    return tuple(json.dumps(row.get(k), sort_keys=True, separators=(',', ':')) for k in
                 ('caller', 'call_id', 'started_at_utc', 'method'))


def pointer(row, field):
    if field in ('number', 'hash', 'timestamp'):
        return f"/result/{field}"
    return '/' + field.replace('~', '~0').replace('/', '~1')


def loc(row, ledger, line):
    return {'ledger': str(ledger), 'ledger_line': line,
            'field_pointer': '/params', 'request_params': row.get('params', UNKNOWN)}


def request_id_evidence(req, body):
    request_id = req.get('jsonrpc_id', req.get('request_id', UNKNOWN))
    response_id = body.get('id', UNKNOWN) if isinstance(body, dict) else UNKNOWN
    proven = request_id != UNKNOWN and request_id is not None and response_id == request_id
    return {'request_id': request_id if proven else UNKNOWN, 'response_id': response_id,
            'independent_id_match': bool(proven),
            'request_id_locator': '/jsonrpc_id' if 'jsonrpc_id' in req else
                                  '/request_id' if 'request_id' in req else UNKNOWN,
            'response_id_pointer': '/id' if isinstance(body, dict) and 'id' in body else UNKNOWN}


def raw_result(row, budget):
    raw_path = pathlib.Path(row['raw_path']) if row.get('raw_path') else None
    if not raw_path or not raw_path.is_file():
        return None, None, 'raw_missing'
    if budget['used'] >= budget['limit']:
        budget['exhausted'] = True
        return None, None, 'budget_exhausted'
    data = raw_path.read_bytes()
    budget['used'] += 1
    actual = digest(data)
    if not row.get('response_sha256') or actual != row['response_sha256']:
        return None, actual, 'bad_sha'
    try:
        body = json.loads(data)
    except (ValueError, UnicodeDecodeError):
        return None, actual, 'invalid_json_body'
    code = row.get('status_code')
    if code is not None and (not isinstance(code, int) or isinstance(code, bool) or not 200 <= code < 300):
        return body, actual, 'http_status_code_not_success'
    expected_id = row.get('jsonrpc_id', row.get('request_id', UNKNOWN))
    if expected_id not in (None, UNKNOWN) and isinstance(body, dict) and body.get('id', UNKNOWN) != expected_id:
        return body, actual, 'response_request_id_mismatch'
    return body, actual, None


def pair_groups(rows):
    groups = defaultdict(list)
    for line, row in rows:
        if row.get('method') in ('eth_getBlockByNumber', 'eth_call') and row.get('is_rpc') is True:
            groups[(row.get('method'), request_key(row))].append((line, row))
    return groups


def pair(group):
    pre = [(n, r) for n, r in group if r.get('status') == 'PENDING']
    post = [(n, r) for n, r in group if r.get('status') != 'PENDING']
    if len(pre) != 1 or len(post) != 1:
        return None, None, 'not_unique_prepost'
    pn, p = pre[0]
    rn, r = post[0]
    for field in PAIR_FIELDS:
        if p.get(field) != r.get(field):
            return None, None, 'request_intent_conflict:' + field
    return (pn, p), (rn, r), None


def block_requested(row):
    ps = row.get('params')
    return hx(ps[0]) if isinstance(ps, list) and ps else None


def call_scope(params):
    if isinstance(params, list) and len(params) > 1:
        return params[1]
    if isinstance(params, dict):
        return params.get('block', UNKNOWN)
    return UNKNOWN


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', type=pathlib.Path, default=BASE)
    ap.add_argument('--out', type=pathlib.Path, default=OUT)
    ap.add_argument('--max-inputs', type=int, default=600,
                    help='maximum ledger/raw files read (default: 600)')
    a = ap.parse_args()
    if a.max_inputs < 1:
        ap.error('--max-inputs must be positive')
    ledger = a.base / 'ledger.jsonl'
    budget = {'limit': a.max_inputs, 'used': 0, 'exhausted': False}
    if budget['used'] >= budget['limit']:
        ap.error('input budget does not allow reading ledger.jsonl')
    ledger_bytes = ledger.read_bytes()
    budget['used'] = 1
    ledger_sha = digest(ledger_bytes)
    rows = []
    for line, content in enumerate(ledger_bytes.splitlines(), 1):
        if not content.strip():
            continue
        try:
            rows.append((line, json.loads(content)))
        except ValueError:
            rows.append((line, {'_invalid_json': True}))
    complete_ledger = True
    scanned_lines = rows[-1][0] if rows else 0
    groups = pair_groups(rows)
    exclusions, anchors = [], []
    raw_manifest = {}

    # Phase 1: validate every block response, independent of ledger ordering.
    for (method, _), group in groups.items():
        if method != 'eth_getBlockByNumber':
            continue
        pre, post, problem = pair(group)
        base = {'kind': 'block', 'request_locator': loc(group[0][1], ledger, group[0][0])}
        if problem:
            exclusions.append({**base, 'reason': problem})
            continue
        (_, req), (line, res) = pre, post
        response_loc = loc(res, ledger, line)
        body, raw_sha, issue = raw_result(res, budget)
        if res.get('raw_path') and raw_sha:
            raw_manifest[str(pathlib.Path(res['raw_path']))] = raw_sha
        if issue:
            exclusions.append({**base, 'response_locator': response_loc, 'reason': issue,
                               'raw_sha256': raw_sha or UNKNOWN})
            continue
        if res.get('status') not in ('SUCCESS', 'OK') or res.get('error') is not None:
            exclusions.append({**base, 'response_locator': response_loc,
                               'reason': 'ledger_http_status_or_error', 'raw_sha256': raw_sha})
            continue
        if isinstance(body, dict) and body.get('error') is not None:
            exclusions.append({**base, 'response_locator': response_loc,
                               'reason': 'jsonrpc_error', 'raw_sha256': raw_sha,
                               'jsonrpc_error_pointer': '/error'})
            continue
        result = body.get('result') if isinstance(body, dict) else None
        number = hx(result.get('number')) if isinstance(result, dict) else None
        requested = block_requested(req)
        block_hash = result.get('hash') if isinstance(result, dict) else None
        timestamp = result.get('timestamp') if isinstance(result, dict) else None
        ts = hx(timestamp)
        if number is None or requested != number:
            exclusions.append({**base, 'response_locator': response_loc,
                               'reason': 'wrong_request_or_body_number', 'raw_sha256': raw_sha,
                               'requested_number': requested if requested is not None else UNKNOWN,
                               'result_number': number if number is not None else UNKNOWN})
            continue
        if not isinstance(block_hash, str) or not HASH_RE.fullmatch(block_hash) or ts is None:
            exclusions.append({**base, 'response_locator': response_loc,
                               'reason': 'incomplete_block_number_hash_timestamp_schema',
                               'raw_sha256': raw_sha})
            continue
        anchors.append({'number': number, 'number_hex': result['number'], 'hash': block_hash,
                        'timestamp': timestamp, 'timestamp_epochseconds_candidate': ts,
                        'timestamp_interpretation': 'hex_integer_epochseconds_schema_candidate',
                        'request_params': req.get('params', UNKNOWN),
                        'request_locator': loc(req, ledger, pre[0]),
                        'response_locator': response_loc,
                        'result_locators': {f: {'raw_path': res['raw_path'], 'raw_sha256': raw_sha,
                                                'pointer': pointer(res, f)}
                                            for f in ('number', 'hash', 'timestamp')},
                        'raw_sha256': raw_sha, 'expected_sha256': res.get('response_sha256')})

    by_number = defaultdict(list)
    for anchor in anchors:
        by_number[anchor['number']].append(anchor)
    conflicts = {number for number, group in by_number.items()
                 if len({a['hash'].lower() for a in group}) > 1}
    for number in sorted(conflicts):
        exclusions.append({'kind': 'block_number', 'number': number,
                           'reason': 'duplicate_number_conflicting_hash',
                           'anchors': [x['response_locator'] for x in by_number[number]]})
    anchors = [x for x in anchors if x['number'] not in conflicts]
    number_index = {x['number']: x for x in anchors}
    hash_index = {x['hash'].lower(): x for x in anchors}

    # Phase 2: only verified frozen anchors are visible to call alignment.
    calls = []
    for (method, _), group in groups.items():
        if method != 'eth_call':
            continue
        pre, post, problem = pair(group)
        base = {'kind': 'call', 'request_locator': loc(group[0][1], ledger, group[0][0])}
        if problem:
            exclusions.append({**base, 'reason': problem})
            continue
        (_, req), (line, res) = pre, post
        response_loc = loc(res, ledger, line)
        body, raw_sha, issue = raw_result(res, budget)
        if res.get('raw_path') and raw_sha:
            raw_manifest[str(pathlib.Path(res['raw_path']))] = raw_sha
        if issue:
            exclusions.append({**base, 'response_locator': response_loc, 'reason': issue,
                               'raw_sha256': raw_sha or UNKNOWN})
            continue
        if res.get('status') not in ('SUCCESS', 'OK') or res.get('error') is not None:
            exclusions.append({**base, 'response_locator': response_loc,
                               'reason': 'ledger_http_status_or_error', 'raw_sha256': raw_sha})
            continue
        if isinstance(body, dict) and body.get('error') is not None:
            exclusions.append({**base, 'response_locator': response_loc,
                               'reason': 'jsonrpc_error', 'raw_sha256': raw_sha,
                               'jsonrpc_error_pointer': '/error'})
            continue
        scope = call_scope(req.get('params'))
        mode, anchor = UNKNOWN, None
        if isinstance(scope, str) and scope.lower() not in ('latest', 'pending', 'earliest', 'safe', 'finalized'):
            n = hx(scope)
            if n is not None:
                mode, anchor = 'number', number_index.get(n)
        elif isinstance(scope, dict) and 'blockNumber' in scope:
            n = hx(scope.get('blockNumber'))
            if n is not None:
                mode, anchor = 'number', number_index.get(n)
        elif isinstance(scope, dict) and 'blockHash' in scope:
            h = scope.get('blockHash')
            if isinstance(h, str) and HASH_RE.fullmatch(h):
                mode, anchor = 'hash', hash_index.get(h.lower())
        aligned = anchor is not None
        id_evidence = request_id_evidence(req, body)
        calls.append({'request_locator': loc(req, ledger, pre[0]), 'response_locator': response_loc,
                      'request_params': req.get('params', UNKNOWN), 'raw_sha256': raw_sha,
                      'expected_sha256': res.get('response_sha256'), 'block_scope': scope,
                      'scope_mode': mode, 'alignment': ('HASH_EXPLICIT' if mode == 'hash' and aligned else
                                                          'NUMBER_ONLY' if mode == 'number' and aligned else UNKNOWN),
                      'anchor_number': anchor['number'] if aligned else UNKNOWN,
                      'anchor_hash': anchor['hash'] if aligned else UNKNOWN,
                      'same_canonical_hash_guaranteed': False,
                      'canonicality_note': ('explicit request blockHash matches observed response hash; '
                                            'canonicality and requireCanonical are not independently proven'
                                            if mode == 'hash' and aligned else UNKNOWN),
                      **id_evidence})

    a.out.mkdir(parents=True, exist_ok=True)
    outputs = {'block_anchors.json': anchors, 'call_block_alignment.json': calls,
               'exclusions.json': exclusions}
    for name, value in outputs.items():
        (a.out / name).write_text(json.dumps(value, indent=2) + '\n')
    with (a.out / 'call_block_alignment.csv').open('w', newline='') as f:
        fields = ['request_locator', 'response_locator', 'request_params', 'block_scope', 'scope_mode',
                  'alignment', 'anchor_number', 'anchor_hash', 'same_canonical_hash_guaranteed',
                  'request_id', 'response_id', 'independent_id_match']
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for call in calls:
            w.writerow({k: json.dumps(call.get(k), sort_keys=True) if isinstance(call.get(k), (dict, list))
                        else call.get(k) for k in fields})
    counts = defaultdict(int)
    for _, row in rows:
        if row.get('status') == 'PENDING':
            counts['request_attempts_total'] += 1
            counts['by_method:' + str(row.get('method', UNKNOWN))] += 1
        if row.get('method') == 'eth_call' and row.get('status') == 'PENDING': counts['eth_call_request_attempts'] += 1
        if row.get('method') == 'eth_getBlockByNumber' and row.get('status') == 'PENDING': counts['block_request_attempts'] += 1
    summary = {'ledger_rows_scanned': len(rows), 'ledger_rows_not_scanned': UNKNOWN if not complete_ledger else 0,
               'inputs_budget': {'limit': budget['limit'], 'used': budget['used'],
                                 'remaining': budget['limit'] - budget['used'],
                                 'exhausted': budget['exhausted']},
               'ledger_sha256': ledger_sha if complete_ledger else UNKNOWN,
               'request_attempt_denominators_scanned': dict(counts),
               'anchors': len(anchors), 'call_alignments': len(calls),
               'call_exclusions_and_other_exclusions': len(exclusions), 'out': str(a.out)}
    stdout = json.dumps(summary, sort_keys=True)
    (a.out / 'stdout.txt').write_text(stdout + '\n')
    manifest = {'inputs': {'ledger': {'path': str(ledger), 'sha256': ledger_sha if complete_ledger else UNKNOWN},
                           'raw_responses': raw_manifest}, 'outputs': {}}
    for p in sorted(a.out.iterdir()):
        if p.name != 'input_output_sha_manifest.json':
            manifest['outputs'][p.name] = digest(p.read_bytes())
    (a.out / 'input_output_sha_manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print(stdout)


if __name__ == '__main__':
    main()
