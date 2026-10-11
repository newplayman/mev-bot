import hashlib
import json
from pathlib import Path

from tools.onchain_research.gen_g024av_block_corpus import analyze

H = '0x' + 'ab' * 32
BH = '0x' + 'cd' * 32
A = '0x' + '11' * 20
V2 = '0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822'


def put(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(obj, sort_keys=True).encode()
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def source(tmp_path, receipt_hash=H, status=1, txobj=True, blockhash=BH,
           receipt_blockhash=BH, request_intent=True, chain='c', block_params=None,
           receipt_params=None, tx_index='0x0'):
    root = tmp_path / chain
    ledger = root / 'ledger' / f'{chain}.jsonl'
    rows = []
    tx = {'hash': H, 'blockHash': BH, 'blockNumber': '0x1',
          'transactionIndex': tx_index, 'from': A, 'to': A}
    log = {'address': A, 'topics': [V2, '0x' + '00' * 32, '0x' + '00' * 32],
           'data': '0x' + '00' * 128, 'transactionHash': H, 'blockHash': BH,
           'blockNumber': '0x1', 'logIndex': '0x1'}
    receipt = {'transactionHash': receipt_hash, 'blockHash': receipt_blockhash,
               'blockNumber': '0x1', 'transactionIndex': '0x0', 'from': A,
               'to': A, 'status': hex(status), 'gasUsed': '0x2',
               'effectiveGasPrice': '0x3', 'logs': [log, dict(log)] if status else []}
    requests = [
        ('b', 'eth_getBlockByNumber', {'hash': blockhash, 'number': '0x1',
         'transactions': [tx if txobj else H]}, block_params or ['0x1', True]),
        ('r', 'eth_getTransactionReceipt', receipt, receipt_params or [H]),
    ]
    for rid, method, result, params in requests:
        req = {'id': rid, 'method': method, 'params': params}
        dispatch = {'request_id': rid, 'method': method, 'state': 'pre', 'chain': chain}
        if request_intent:
            dispatch['request'] = req
        body = {'jsonrpc': '2.0', 'id': rid, 'result': result}
        rel = f'{chain}/raw/{rid}.body'
        digest = put(root / rel, body)
        rows += [dispatch, {'request_id': rid, 'method': method, 'state': 'post',
                            'chain': chain, 'raw_path': rel, 'raw_sha256': digest}]
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text(''.join(json.dumps(row) + '\n' for row in rows))
    return root


def load_output(out):
    return json.loads((out / 'fixtures.json').read_text())


def test_simulated_frozen_fullblock_receipt_and_duplicate_swap(tmp_path):
    root = source(tmp_path)
    out = tmp_path / 'out'
    summary = analyze([root], out)
    fixture = load_output(out)[0]
    assert summary['fullblock_transaction_objects'] == 1
    assert fixture['provenance']['tx']['json_pointer'] == '/result/transactions/0'
    original = json.loads(Path(fixture['provenance']['tx']['original_rpc_body_path']).read_text())
    assert original['result']['transactions'][0] == fixture['tx']
    assert fixture['facts']['standard_swap_shape_count'] == 1
    assert fixture['classification'] == 'singleSwap'
    assert fixture['provenance']['tx']['request_binding'] == 'MATCH'


def test_simulated_wrong_receipt_request_hash_and_block_number_are_excluded(tmp_path):
    root = source(tmp_path, receipt_params=['0x' + 'ef' * 32])
    summary = analyze([root], tmp_path / 'wrong-receipt')
    assert not summary['selected_samples']
    assert any(x['reason'] == 'request_hash_conflict' for x in summary['excluded'])
    root = source(tmp_path / 'block', block_params=['0x2', True])
    summary = analyze([root], tmp_path / 'wrong-block')
    assert not summary['selected_samples']
    assert any(x['reason'] == 'request_block_number_conflict' for x in summary['excluded'])


def test_simulated_latest_block_scope_is_unknown_and_response_id_conflict_excluded(tmp_path):
    root = source(tmp_path, block_params=['latest', True])
    out = tmp_path / 'tag'
    summary = analyze([root], out)
    assert summary['selected_samples'] == 1
    assert load_output(out)[0]['provenance']['tx']['request_binding'] == 'UNKNOWN'
    root = source(tmp_path / 'id')
    ledger = root / 'ledger/c.jsonl'
    rows = [json.loads(line) for line in ledger.read_text().splitlines()]
    body_path = root / rows[1]['raw_path']
    body = json.loads(body_path.read_text())
    body['id'] = 'wrong'
    rows[1]['raw_sha256'] = put(body_path, body)
    ledger.write_text(''.join(json.dumps(row) + '\n' for row in rows))
    summary = analyze([root], tmp_path / 'wrong-id')
    assert not summary['selected_samples']
    assert any(x['reason'] == 'response_id_mismatch' for x in summary['excluded'])


def test_simulated_missing_request_intent_keeps_sha_raw_facts_unknown(tmp_path):
    root = source(tmp_path, status=0, request_intent=False)
    out = tmp_path / 'out'
    summary = analyze([root], out)
    fixture = load_output(out)[0]
    assert summary['selected_counts'] == {'failed': 1}
    assert fixture['provenance']['tx']['request_binding'] == 'UNKNOWN'
    assert fixture['provenance']['receipt']['request_binding'] == 'UNKNOWN'
    assert fixture['provenance']['tx']['body_sha256']
    assert fixture['facts']['hash'] == H


def test_simulated_array_index_conflict_bad_sha_and_hash_only_are_excluded(tmp_path):
    root = source(tmp_path, tx_index='0x1')
    summary = analyze([root], tmp_path / 'index')
    assert not summary['selected_samples']
    assert any('transactionIndex_array_position_conflict' in x['reason'] for x in summary['excluded'])
    root = source(tmp_path / 'sha')
    ledger = root / 'ledger/c.jsonl'
    rows = [json.loads(line) for line in ledger.read_text().splitlines()]
    rows[-1]['raw_sha256'] = '0' * 64
    ledger.write_text(''.join(json.dumps(row) + '\n' for row in rows))
    assert not analyze([root], tmp_path / 'bad-sha')['selected_samples']
    root = source(tmp_path / 'hash-only', txobj=False)
    assert not analyze([root], tmp_path / 'hash-only-out')['selected_samples']


def test_simulated_conflicting_duplicate_original_fullblock_is_excluded(tmp_path):
    root = source(tmp_path)
    ledger = root / 'ledger/c.jsonl'
    rows = [json.loads(line) for line in ledger.read_text().splitlines()]
    block = json.loads((root / 'c/raw/b.body').read_text())
    block['id'] = 'b2'
    block['result']['transactions'][0]['nonce'] = '0x4'
    digest = put(root / 'c/raw/b2.body', block)
    rows += [dict(rows[0], request_id='b2', request=dict(rows[0]['request'], id='b2')),
             dict(rows[1], request_id='b2', raw_path='c/raw/b2.body', raw_sha256=digest)]
    ledger.write_text(''.join(json.dumps(row) + '\n' for row in rows))
    summary = analyze([root], tmp_path / 'out')
    assert not summary['selected_samples']
    assert any(x['reason'] == 'conflicting_duplicate_original_results' for x in summary['excluded'])


def test_simulated_malformed_ledger_and_escaping_raw_path_are_excluded(tmp_path):
    root = source(tmp_path)
    ledger = root / 'ledger/c.jsonl'
    ledger.write_text(ledger.read_text() + '{malformed\n')
    summary = analyze([root], tmp_path / 'malformed')
    assert summary['malformed_ledger_count'] == 1
    assert any(x['reason'] == 'ledger_json_invalid' for x in summary['excluded'])
    rows = [json.loads(line) for line in ledger.read_text().splitlines() if line.startswith('{') and 'malformed' not in line]
    rows[-1]['raw_path'] = '../../outside/raw/receipt.body'
    ledger.write_text(''.join(json.dumps(row) + '\n' for row in rows))
    summary = analyze([root], tmp_path / 'escaped')
    assert any(x['reason'] == 'raw_path_outside_source_or_not_raw' for x in summary['excluded'])


def test_simulated_hashes_do_not_join_across_chain_namespaces(tmp_path):
    a = source(tmp_path, chain='a')
    b = source(tmp_path, chain='b')
    ledger_a = a / 'ledger/a.jsonl'
    rows_a = [json.loads(line) for line in ledger_a.read_text().splitlines()]
    ledger_a.write_text(''.join(json.dumps(row) + '\n' for row in rows_a[:2]))
    ledger_b = b / 'ledger/b.jsonl'
    rows_b = [json.loads(line) for line in ledger_b.read_text().splitlines()]
    ledger_b.write_text(''.join(json.dumps(row) + '\n' for row in rows_b[2:]))
    assert analyze([a, b], tmp_path / 'out')['hash_matched_pairs'] == 0


def test_simulated_output_manifest_lists_each_input_and_output_hash(tmp_path):
    root = source(tmp_path)
    out = tmp_path / 'out'
    analyze([root], out)
    manifest = json.loads((out / 'sha256.json').read_text())
    assert manifest['generator_sha256']
    assert len(manifest['inputs']) == 3
    assert len(manifest['outputs']) == 3


def test_explicit_request_method_and_full_transactions_conflicts_are_excluded(tmp_path):
    root = source(tmp_path / 'flag', block_params=['0x1', False])
    summary = analyze([root], tmp_path / 'flag-out')
    assert not summary['selected_samples']
    assert any(x['reason'] == 'request_full_transactions_conflict' for x in summary['excluded'])
    root = source(tmp_path / 'method')
    ledger = root / 'ledger/c.jsonl'
    rows = [json.loads(line) for line in ledger.read_text().splitlines()]
    rows[2]['request']['method'] = 'eth_getTransactionByHash'
    ledger.write_text(''.join(json.dumps(row) + '\n' for row in rows))
    summary = analyze([root], tmp_path / 'method-out')
    assert not summary['selected_samples']
    assert any(x['reason'] == 'request_method_conflict' for x in summary['excluded'])


def test_cli_exclusions_are_reproducible_across_python_hash_seeds(tmp_path):
    import os, subprocess, sys
    root = source(tmp_path)
    out = tmp_path / 'out'
    prior = None
    for seed in ('17', '71'):
        subprocess.run([sys.executable, 'tools/onchain_research/gen_g024av_block_corpus.py', '--source', str(root), '--out', str(out)],
                       env={**os.environ, 'PYTHONHASHSEED': seed}, check=True, capture_output=True)
        output = {p.name: p.read_bytes() for p in out.iterdir() if p.is_file()}
        if prior is not None:
            assert output == prior
        prior = output
