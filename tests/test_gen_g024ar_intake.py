import hashlib
import json
from pathlib import Path

from tools.onchain_research import gen_g024ar_intake as intake


TX = '0x' + '11' * 32
ADDR = '0x' + '22' * 20


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, separators=(',', ':')))
    return path


def frozen_tree(root, *, corrupt_copy=False):
    chain = 'worldchain'
    base = root / chain
    manifest = {'chain': chain, 'expected_chainId': 480, 'status': 'PARTIAL', 'requests_start_cumulative': 0,
                'window': {'from_block': 10, 'to_block': 10, 'actual_seconds': 12},
                'fee_sampling': {'sampled_blocks': [10], 'candidate_top3_to': [], 'coverage_fraction': 1}}
    dump(base / 'manifest.json', manifest)
    data0 = '0x' + '00' * 128
    logs = [{'address': ADDR, 'topics': [intake.V2, '0x' + '00' * 32, '0x' + '00' * 32], 'data': data0,
             'transactionHash': TX, 'blockNumber': '0xa', 'logIndex': '0x0'},
            {'address': ADDR, 'topics': [intake.V2, '0x' + '00' * 32, '0x' + '00' * 32], 'data': data0,
             'transactionHash': TX, 'blockNumber': '0xa', 'logIndex': '0x1'}]
    tx = {'hash': TX, 'from': '0x' + '33' * 20, 'to': '0x' + '44' * 20, 'value': '0x0', 'blockNumber': '0xa'}
    receipt = {'transactionHash': TX, 'status': '0x1', 'gasUsed': '0x5208', 'effectiveGasPrice': '0x2', 'logs': logs,
               'blockNumber': '0xa', 'transactionIndex': '0x0'}
    dump(base / f'{TX[2:]}.receipt.json', receipt)
    if corrupt_copy:
        receipt['from'] = '0x' + '55' * 20
    dump(base / f'{TX[2:]}.tx.json', tx)
    body_dir = base / 'raw'
    rows = []
    requests = [
        ('eth_getLogs', {'result': logs}, [10, 10]),
        ('eth_getTransactionReceipt', {'result': receipt}, None),
        ('eth_getTransactionByHash', {'result': tx}, None),
    ]
    for i, (method, obj, span) in enumerate(requests, 1):
        rid = f'{chain}-{i:06d}'
        obj = {'jsonrpc': '2.0', 'id': rid, **obj}
        body = json.dumps(obj, separators=(',', ':')).encode()
        sha = hashlib.sha256(body).hexdigest()
        rel = f'{chain}/raw/{rid}-{sha[:12]}.body'
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
        common = {'request_id': rid, 'request_jsonrpc_id': rid, 'chain': chain, 'method': method, 'block_span': span}
        rows += [{**common, 'state': 'dispatched'}, {**common, 'state': 'complete', 'raw_path': rel,
                 'raw_sha256': sha, 'status_code': 200}]
    (root / 'ledger').mkdir(parents=True, exist_ok=True)
    (root / 'ledger' / f'{chain}.jsonl').write_text(''.join(json.dumps(x) + '\n' for x in rows))
    # Input is purposefully only this chain; caller can add absent manifests to exercise full CLI defaults.
    return TX


def test_frozen_source_rebuilds_and_preserves_unknowns(tmp_path):
    report = intake.analyze_chain(intake.SOURCE, 'worldchain')
    # Frozen dispatch records contain no actual JSON-RPC id or params; the
    # matching response/ledger labels alone cannot prove request binding.
    assert report['candidate_denominator_recomputed'] == 0
    assert not report['candidate_hashes_sampled']
    assert report['scope_params_completeness'].startswith('UNKNOWN')
    assert report['source_result_comparisons']
    assert all(x['response_binding'] == 'UNKNOWN' for x in report['source_result_comparisons'])
    assert report['ledger_summary']['dispatch_total'] == 320
    assert report['ledger_summary']['no_body'] >= 1
    assert report['initial_vs_recovery_windows']['initial_failure_window']['ledger_failure_attempts'][0]['ledger_state'] == 'recovered_error'
    assert report['unknowns']['native/L1/USD/net/infra'] == 'UNKNOWN'
    assert report['fee_sample']['unsampled_window_fees'] == 'UNKNOWN'
    assert report['fee_sample']['known_failure_execution_fee_partial_sum_wei'] == 'UNKNOWN'
    assert report['fee_sample']['scope_params_alignment'].startswith('UNKNOWN')


def test_rpc_result_copies_require_exact_deep_equality(tmp_path):
    frozen_tree(tmp_path, corrupt_copy=True)
    report = intake.analyze_chain(tmp_path, 'worldchain')
    sample = report['samples'][0]
    assert sample['receipt_binding']['status'] == 'UNKNOWN'
    assert sample['transaction_binding']['status'] == 'VERIFIED'
    assert sample['public_cycle_closure_diagnostic'] == 'UNKNOWN'
    assert sample['getLogs_receipt_swap_multiset'] == 'UNKNOWN'


def test_transaction_copy_mutation_is_unknown(tmp_path):
    frozen_tree(tmp_path)
    tx_path = next((tmp_path / 'worldchain').glob('*.tx.json'))
    tx = json.loads(tx_path.read_text())
    tx['value'] = '0x1'
    tx_path.write_text(json.dumps(tx))
    report = intake.analyze_chain(tmp_path, 'worldchain')
    assert report['samples'][0]['transaction_binding']['status'] == 'UNKNOWN'
    assert report['samples'][0]['public_cycle_closure_diagnostic'] == 'UNKNOWN'


def test_bad_body_sha_missing_body_and_duplicate_ids_never_verify(tmp_path):
    frozen_tree(tmp_path)
    ledger = tmp_path / 'ledger/worldchain.jsonl'
    rows = [json.loads(x) for x in ledger.read_text().splitlines()]
    # Break a body SHA and append a colliding dispatch ID. No source data is touched.
    rows[1]['raw_sha256'] = '0' * 64
    rows += [dict(rows[0])]
    ledger.write_text(''.join(json.dumps(x) + '\n' for x in rows))
    audit = intake.ledger_audit(tmp_path, 'worldchain')
    assert audit['request_id_collision_or_pairing_issues']
    assert any('SHA' in x['problem'] for x in audit['integrity_issues'])
    good, bad = intake.verified_bodies(tmp_path, 'worldchain', audit)
    assert len(good) < 3
    assert bad


def test_mutated_response_id_with_rehashed_body_is_excluded_by_production_path(tmp_path):
    frozen_tree(tmp_path)
    receipt_row = next(x for x in (tmp_path / 'ledger/worldchain.jsonl').read_text().splitlines()
                       if 'eth_getTransactionReceipt' in x and '"state": "complete"' in x)
    post = json.loads(receipt_row)
    body_path = tmp_path / post['raw_path']
    body = json.loads(body_path.read_text())
    body['id'] = 'PARENT_WRONG_RESPONSE_ID'
    body_path.write_text(json.dumps(body, separators=(',', ':')))
    post['raw_sha256'] = hashlib.sha256(body_path.read_bytes()).hexdigest()
    ledger = tmp_path / 'ledger/worldchain.jsonl'
    rows = [json.loads(x) for x in ledger.read_text().splitlines()]
    for row in rows:
        if row['request_id'] == post['request_id'] and row['state'] == 'complete':
            row['raw_sha256'] = post['raw_sha256']
    ledger.write_text(''.join(json.dumps(x) + '\n' for x in rows))

    audit = intake.ledger_audit(tmp_path, 'worldchain')
    good, bad = intake.verified_bodies(tmp_path, 'worldchain', audit)
    assert post['request_id'] not in {x['request_id'] for x in good}
    assert any(x['request_id'] == post['request_id'] and 'id mismatch' in x['problem'] for x in bad)
    report = intake.analyze_chain(tmp_path, 'worldchain')
    sample = report['samples'][0]
    assert sample['receipt_binding']['status'] == 'UNKNOWN'
    comparison = next(x for x in report['source_result_comparisons'] if x['request_id'] == post['request_id'])
    assert comparison['source_result_deep_equal'] is True
    assert report['scope_params_completeness'].startswith('UNKNOWN')


def test_missing_request_jsonrpc_id_is_unknown_not_guessed_from_ledger_key(tmp_path):
    frozen_tree(tmp_path)
    ledger = tmp_path / 'ledger/worldchain.jsonl'
    rows = [json.loads(x) for x in ledger.read_text().splitlines()]
    for row in rows:
        row.pop('request_jsonrpc_id', None)
    ledger.write_text(''.join(json.dumps(x) + '\n' for x in rows))
    good, bad = intake.verified_bodies(tmp_path, 'worldchain', intake.ledger_audit(tmp_path, 'worldchain'))
    assert not good
    assert len([x for x in bad if 'id absent/unproven' in x['problem']]) == 3


def test_candidate_request_collision_does_not_masquerade_as_clean_pass(tmp_path):
    frozen_tree(tmp_path)
    ledger = tmp_path / 'ledger/worldchain.jsonl'
    rows = [json.loads(x) for x in ledger.read_text().splitlines()]
    rows.append(dict(rows[0]))
    ledger.write_text(''.join(json.dumps(x) + '\n' for x in rows))
    report = intake.analyze_chain(tmp_path, 'worldchain')
    assert report['ledger_summary']['missing_post_or_collision'] > 0
    assert report['ledger']['integrity_issues']


def test_missing_body_rename_is_reported_and_restored(tmp_path):
    frozen_tree(tmp_path)
    ledger_rows = [json.loads(x) for x in (tmp_path / 'ledger/worldchain.jsonl').read_text().splitlines()]
    body = tmp_path / ledger_rows[1]['raw_path']
    parked = body.with_suffix('.held')
    body.rename(parked)
    try:
        audit = intake.ledger_audit(tmp_path, 'worldchain')
        assert any(x['problem'] == 'missing raw body' for x in audit['integrity_issues'])
        good, bad = intake.verified_bodies(tmp_path, 'worldchain', audit)
        assert len(good) == 2
        assert any('missing' in x['problem'] for x in bad)
    finally:
        parked.rename(body)


def test_frozen_run_writes_hashable_replay_index(tmp_path):
    for chain in intake.CHAINS:
        if chain != 'worldchain':
            base = tmp_path / chain
            dump(base / 'manifest.json', {'chain': chain, 'expected_chainId': 0, 'status': 'UNKNOWN'})
            (tmp_path / 'ledger').mkdir(exist_ok=True)
            (tmp_path / 'ledger' / f'{chain}.jsonl').write_text('')
    frozen_tree(tmp_path)
    out = tmp_path / 'out'
    summary = intake.run(tmp_path, out)
    assert (out / 'intake.json').is_file()
    assert (out / 'ledger.csv').is_file()
    assert (out / 'candidates.csv').is_file()
    manifest = json.loads((out / 'sha256.json').read_text())
    assert manifest['outputs']['intake.json'] == hashlib.sha256((out / 'intake.json').read_bytes()).hexdigest()
    assert summary['chains']['worldchain']['candidate_denominator'] == 1


def test_incomplete_fee_sample_reports_partial_sum_and_unknown_total(tmp_path):
    chain = 'worldchain'
    base = tmp_path / chain
    tx1, tx2 = '0x' + 'aa' * 32, '0x' + 'bb' * 32
    to = '0x' + '44' * 20
    block = {'number': '0xa', 'transactions': [{'hash': tx1, 'to': to}, {'hash': tx2, 'to': to}]}
    body = {'json': {'result': block}, 'row': {'raw_path': f'{chain}/raw/block.body'}, 'request_id': 'worldchain-1', 'sha256': 'a' * 64}
    manifest = {'fee_sampling': {'sampled_blocks': [10], 'candidate_top3_to': [to], 'coverage_fraction': 1}}
    receipt = {'transactionHash': tx1, 'status': '0x0', 'gasUsed': '0x2', 'effectiveGasPrice': '0x3'}
    receipt_path = base / f'{tx1[2:]}.receipt.json'
    dump(receipt_path, receipt)
    wrapped = {'json': {'result': receipt}, 'row': {'raw_path': 'raw/receipt.body'}, 'request_id': 'worldchain-2', 'sha256': 'b' * 64}
    methods = {'eth_getBlockByNumber': [body], 'eth_getTransactionReceipt': [wrapped]}
    samples = [{'tx_to': to}]
    result = intake.fee_audit(tmp_path, chain, manifest, methods, samples)
    assert result['scope_alignment'] == 'MATCH'
    assert result['known_failure_execution_fee_partial_sum_wei'] == '6'
    assert result['receipt_unknowns']
    assert result['sample_total_complete'] is False
    assert result['sampled_failure_execution_fee_sum_wei'] == 'UNKNOWN'
    empty_scope = intake.fee_audit(tmp_path, chain, manifest, methods, [])
    assert empty_scope['scope_alignment'] == 'UNKNOWN'
    assert empty_scope['sampled_failure_execution_fee_sum_wei'] == 'UNKNOWN'
