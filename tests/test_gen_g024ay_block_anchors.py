import hashlib
import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / 'tools/onchain_research/gen_g024ay_block_anchors.py'
BHASH = '0x' + 'a' * 64


def row(method, status, params, call_id, raw_path=None, sha=None, error=None):
    return {'caller': 'fixture', 'call_id': call_id, 'started_at_utc': 't0', 'method': method,
            'is_rpc': True, 'params': params, 'status': status, 'raw_path': str(raw_path) if raw_path else None,
            'response_sha256': sha, 'error': error, 'url': 'https://fixture.invalid'}


def pair(tmp_path, method, params, call_id, body, status='SUCCESS', error=None, expected=None):
    rawdir = tmp_path / 'raw'
    rawdir.mkdir(exist_ok=True)
    raw = rawdir / f'{call_id}.json'
    raw.write_text(json.dumps(body, separators=(',', ':')))
    actual = hashlib.sha256(raw.read_bytes()).hexdigest()
    pre = row(method, 'PENDING', params, call_id)
    post = row(method, status, params, call_id, raw, expected or actual, error)
    return pre, post


def run(tmp_path, records, budget=600):
    tmp_path.mkdir(parents=True, exist_ok=True)
    ledger = tmp_path / 'ledger.jsonl'
    ledger.write_text(''.join(json.dumps(r) + '\n' for r in records))
    out = tmp_path / 'out'
    p = subprocess.run([sys.executable, str(SCRIPT), '--base', str(tmp_path), '--out', str(out),
                        '--max-inputs', str(budget)], capture_output=True, text=True, check=True)
    return out, json.loads(p.stdout)


def block_pair(tmp_path, number='0x10', block_hash=BHASH, call_id='block'):
    body = {'jsonrpc': '2.0', 'id': 1, 'result': {'number': number, 'hash': block_hash, 'timestamp': '0x65'}}
    return pair(tmp_path, 'eth_getBlockByNumber', [number, False], call_id, body)


def call_pair(tmp_path, scope='0x10', call_id='call', body=None):
    return pair(tmp_path, 'eth_call', [{'to': '0x1', 'data': '0x'}, scope], call_id,
                body or {'jsonrpc': '2.0', 'id': 2, 'result': '0x'})


def read(out, name):
    return json.loads((out / name).read_text())


def test_real_block_and_call_samples_and_complete_provenance(tmp_path):
    bp, br = block_pair(tmp_path)
    cp, cr = call_pair(tmp_path)
    out, _ = run(tmp_path, [cp, cr, bp, br])
    anchors, calls = read(out, 'block_anchors.json'), read(out, 'call_block_alignment.json')
    assert len(anchors) == len(calls) == 1
    assert anchors[0]['timestamp_epochseconds_candidate'] == 101
    assert anchors[0]['result_locators']['hash']['pointer'] == '/result/hash'
    assert anchors[0]['response_locator']['ledger_line'] == 4
    assert calls[0]['alignment'] == 'NUMBER_ONLY'
    assert not calls[0]['same_canonical_hash_guaranteed']
    assert calls[0]['request_id'] == 'UNKNOWN'


def test_anchor_discovery_is_order_independent(tmp_path):
    bp, br = block_pair(tmp_path)
    cp, cr = call_pair(tmp_path)
    a, _ = run(tmp_path / 'first', [cp, cr, bp, br])
    b, _ = run(tmp_path / 'second', [bp, br, cp, cr])
    ca, cb = read(a, 'call_block_alignment.json'), read(b, 'call_block_alignment.json')
    assert ca[0]['alignment'] == cb[0]['alignment'] == 'NUMBER_ONLY'
    assert ca[0]['anchor_hash'] == cb[0]['anchor_hash'] == BHASH


def test_wrong_request_number_and_wrong_body_number_excluded(tmp_path):
    body = {'jsonrpc': '2.0', 'result': {'number': '0x11', 'hash': BHASH, 'timestamp': '0x65'}}
    pre, post = pair(tmp_path, 'eth_getBlockByNumber', ['0x10', False], 'wrong', body)
    out, _ = run(tmp_path, [pre, post])
    assert read(out, 'block_anchors.json') == []
    assert read(out, 'exclusions.json')[0]['reason'] == 'wrong_request_or_body_number'


def test_bad_sha_is_excluded_and_not_manifested_as_verified(tmp_path):
    pre, post = block_pair(tmp_path)
    post['response_sha256'] = '0' * 64
    out, _ = run(tmp_path, [pre, post])
    assert read(out, 'block_anchors.json') == []
    assert read(out, 'exclusions.json')[0]['reason'] == 'bad_sha'


def test_conflicting_hashes_exclude_all_anchors_and_number_call(tmp_path):
    a = block_pair(tmp_path, block_hash=BHASH, call_id='b1')
    b = block_pair(tmp_path, block_hash='0x' + 'b' * 64, call_id='b2')
    c = call_pair(tmp_path)
    out, _ = run(tmp_path, [*a, *c, *b])
    assert read(out, 'block_anchors.json') == []
    call = read(out, 'call_block_alignment.json')[0]
    assert call['alignment'] == call['anchor_hash'] == 'UNKNOWN'
    assert any(x['reason'] == 'duplicate_number_conflicting_hash' for x in read(out, 'exclusions.json'))


def test_latest_and_pending_never_infer_historical_anchor(tmp_path):
    bp, br = block_pair(tmp_path)
    calls = [call_pair(tmp_path, s, 'c' + s) for s in ('latest', 'pending')]
    out, _ = run(tmp_path, [bp, br, *(x for pair_ in calls for x in pair_)])
    assert [x['alignment'] for x in read(out, 'call_block_alignment.json')] == ['UNKNOWN', 'UNKNOWN']


def test_rpc_error_body_excluded_even_when_http_status_says_success(tmp_path):
    body = {'jsonrpc': '2.0', 'id': 5, 'error': {'code': -32603, 'message': 'failure'}}
    pre, post = call_pair(tmp_path, '0x10', 'rpcerr', body)
    out, _ = run(tmp_path, [pre, post])
    assert read(out, 'call_block_alignment.json') == []
    exclusion = read(out, 'exclusions.json')[0]
    assert exclusion['reason'] == 'jsonrpc_error' and exclusion['jsonrpc_error_pointer'] == '/error'


def test_five_rpc_error_responses_all_rejected(tmp_path):
    records = []
    for i in range(5):
        body = {'jsonrpc': '2.0', 'id': i, 'error': {'code': -32000, 'message': 'failure'}}
        records.extend(call_pair(tmp_path, '0x10', f'err{i}', body))
    out, _ = run(tmp_path, records)
    assert read(out, 'call_block_alignment.json') == []
    assert sum(x['reason'] == 'jsonrpc_error' for x in read(out, 'exclusions.json')) == 5


def test_incomplete_requests_and_invalid_eip1898_hash_stay_unknown(tmp_path):
    bp, br = block_pair(tmp_path)
    c1 = call_pair(tmp_path, {'blockHash': '0x12'}, 'invalidhash')
    c2 = call_pair(tmp_path, 'latest', 'missing')
    out, _ = run(tmp_path, [bp, br, *c1, *c2])
    calls = read(out, 'call_block_alignment.json')
    assert all(x['alignment'] == 'UNKNOWN' for x in calls)
    # A missing call params field cannot be used to invent a scope.
    rows = [bp, br, *c1]
    rows[-2].pop('params')
    rows[-1].pop('params')
    out, _ = run(tmp_path / 'missing-params', rows)
    assert read(out, 'call_block_alignment.json')[0]['alignment'] == 'UNKNOWN'


def test_input_budget_boundary_does_not_hash_raw_after_ledger(tmp_path):
    records = list(block_pair(tmp_path))
    out, summary = run(tmp_path, records, budget=1)
    assert summary['inputs_budget'] == {'limit': 1, 'used': 1, 'remaining': 0, 'exhausted': True}
    assert read(out, 'block_anchors.json') == []
    assert read(out, 'exclusions.json')[0]['reason'] == 'budget_exhausted'
    manifest = read(out, 'input_output_sha_manifest.json')
    assert manifest['inputs']['raw_responses'] == {}


def test_eip1898_hash_join_is_explicitly_labeled_and_canonicality_limited(tmp_path):
    bp, br = block_pair(tmp_path)
    cp, cr = call_pair(tmp_path, {'blockHash': BHASH, 'requireCanonical': True})
    out, _ = run(tmp_path, [cp, cr, bp, br])
    call = read(out, 'call_block_alignment.json')[0]
    assert call['alignment'] == 'HASH_EXPLICIT'
    assert not call['same_canonical_hash_guaranteed']
    assert 'not independently proven' in call['canonicality_note']


def test_eip1898_number_and_independent_request_id_evidence(tmp_path):
    bp, br = block_pair(tmp_path)
    cp, cr = call_pair(tmp_path, {'blockNumber': '0x10'}, 'blocknumber',
                       {'jsonrpc': '2.0', 'id': 22, 'result': '0x'})
    cp['request_id'] = cr['request_id'] = 22
    out, _ = run(tmp_path, [cp, cr, bp, br])
    call = read(out, 'call_block_alignment.json')[0]
    assert call['alignment'] == 'NUMBER_ONLY'
    assert call['request_id'] == call['response_id'] == 22
    assert call['independent_id_match']


UNKNOWN = 'UNKNOWN'


def test_parent_unmatched_explicit_hash_not_aligned(tmp_path):
    bp, br = block_pair(tmp_path)
    cp, cr = call_pair(tmp_path, {'blockHash': '0x' + 'b' * 64})
    out, _ = run(tmp_path, [bp, br, cp, cr])
    c = read(out, 'call_block_alignment.json')[0]
    assert c['alignment'] == 'UNKNOWN' and not c['same_canonical_hash_guaranteed']


def test_parent_known_response_id_mismatch_rejected(tmp_path):
    cp, cr = call_pair(tmp_path)
    cp['request_id'] = cr['request_id'] = 99
    out, _ = run(tmp_path, [cp, cr])
    assert read(out, 'call_block_alignment.json') == []
    assert read(out, 'exclusions.json')[0]['reason'] == 'response_request_id_mismatch'


def test_parent_http_status_code_conflict_rejected(tmp_path):
    cp, cr = call_pair(tmp_path)
    cr['status_code'] = 429
    out, _ = run(tmp_path, [cp, cr])
    assert read(out, 'call_block_alignment.json') == []
    assert read(out, 'exclusions.json')[0]['reason'] == 'http_status_code_not_success'
