import copy, hashlib, json
from pathlib import Path
import pytest
from tools.onchain_research.gen_g024am_offline import V2, TRANSFER, analyze, valid_shape

TX = '0x' + 'ab' * 32
BLOCK = '0x10'

def swap(index, tx=TX, data_byte='00'):
    return {'address': '0x' + '12' * 20, 'topics': [V2, '0x' + '00' * 32, '0x' + '11' * 32], 'data': '0x' + data_byte * 128, 'blockNumber': BLOCK, 'transactionHash': tx, 'logIndex': hex(index)}

def transfer(index=3):
    return {'address': '0x' + '34' * 20, 'topics': [TRANSFER, '0x' + '22' * 32, '0x' + '33' * 32], 'data': '0x' + '00' * 64, 'blockNumber': BLOCK, 'transactionHash': TX, 'logIndex': hex(index)}

def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True); path.write_text(json.dumps(value, separators=(',', ':')))

def fixture(root):
    base = root / 'worldchain'; raw = base / 'raw'; raw.mkdir(parents=True)
    (root / 'ledger').mkdir()
    logs = [swap(1), swap(2, data_byte='01')]
    receipt = {'transactionHash': TX, 'blockNumber': BLOCK, 'logs': logs + [transfer()]}
    tx = {'hash': TX, 'value': '0x5', 'from': '0x' + '44' * 20, 'to': '0x' + '55' * 20}
    dump(base / (TX[2:18] + '.receipt.json'), receipt); dump(base / (TX[2:18] + '.tx.json'), tx)
    rows = []
    payloads = [('eth_getLogs', {'result': logs}, [16, 16]), ('eth_getTransactionReceipt', {'result': receipt}, None), ('eth_getTransactionByHash', {'result': tx}, None)]
    for seq, (method, response, span) in enumerate(payloads, 1):
        rid = f'worldchain-{seq:06d}'; rel = f'worldchain/raw/{rid}.body'; body = json.dumps(response, separators=(',', ':')).encode()
        (root / rel).write_bytes(body); sha = hashlib.sha256(body).hexdigest()
        common = {'request_id': rid, 'method': method, 'block_span': span}
        rows += [{**common, 'state': 'dispatched'}, {**common, 'state': 'complete', 'raw_path': rel, 'raw_sha256': sha}]
    (root / 'ledger/worldchain.jsonl').write_text('\n'.join(json.dumps(x) for x in rows) + '\n')
    (base / 'manifest.json').write_text(json.dumps({'window': {'from_block': 16, 'to_block': 16}, 'requests_start_cumulative': 0, 'candidate_count_total': 99}))
    (base / 'transactions.jsonl').write_text(json.dumps({'tx_hash': TX}) + '\n')
    return root, base

def read_sample(out): return json.loads((out / 'sample.json').read_text())

def test_analyze_end_to_end_standard_swap_parity_excludes_transfer(tmp_path):
    root, _ = fixture(tmp_path / 'valid'); out = tmp_path / 'out'
    assert analyze(root, out) == (1, 2, 0, 0)
    sample = read_sample(out)
    assert sample['candidate_denominator_recomputed'] == 1
    assert sample['samples'][0]['receipt_status'] == 'VERIFIED'
    assert sample['samples'][0]['transaction_status'] == 'VERIFIED'
    assert sample['samples'][0]['getLogs_parity'] == 'MATCH'
    assert sample['samples'][0]['swap_event_count'] == 2
    assert len(sample['samples'][0]['transfers_observed']) == 1

def test_production_analyze_rejects_copied_receipt_data_and_transfer_from_to(tmp_path):
    for mutation in ('data', 'from', 'to'):
        root, base = fixture(tmp_path / mutation); orig = base / (TX[2:18] + '.receipt.json'); obj = json.loads(orig.read_text())
        if mutation == 'data': obj['logs'][0]['data'] = '0x' + 'ff' * 128
        else: obj['logs'][2]['topics'][1 if mutation == 'from' else 2] = '0x' + '99' * 32
        orig.write_text(json.dumps(obj)); out = tmp_path / (mutation + '-out')
        analyze(root, out); row = read_sample(out)['samples'][0]
        assert row['receipt_status'] == 'UNKNOWN'
        assert row['getLogs_parity'] == 'UNKNOWN'
        assert row['swap_event_count'] is None

def test_production_analyze_rejects_copied_transaction_value(tmp_path):
    root, base = fixture(tmp_path / 'txvalue'); copied = base / (TX[2:18] + '.tx.json'); obj = json.loads(copied.read_text()); obj['value'] = '0x6'; copied.write_text(json.dumps(obj))
    out = tmp_path / 'out'; analyze(root, out); row = read_sample(out)['samples'][0]
    assert row['transaction_status'] == 'UNKNOWN' and row['receipt_tx_value'] is None and row['getLogs_parity'] == 'UNKNOWN'

def test_production_analyze_bad_ledger_sha_excludes_receipt_as_unknown(tmp_path):
    root, _ = fixture(tmp_path / 'badsha'); ledger = root / 'ledger/worldchain.jsonl'; rows = [json.loads(x) for x in ledger.read_text().splitlines()]
    next(row for row in rows if row.get('method') == 'eth_getTransactionReceipt' and row.get('state') == 'complete')['raw_sha256'] = '0' * 64
    ledger.write_text('\n'.join(json.dumps(x) for x in rows) + '\n'); out = tmp_path / 'out'; analyze(root, out); sample = read_sample(out)
    assert sample['samples'][0]['receipt_status'] == 'UNKNOWN'
    assert sample['samples'][0]['getLogs_parity'] == 'UNKNOWN'
    assert any('SHA mismatch' in x['problem'] for x in sample['integrity_issues'])

def test_production_analyze_missing_body_excludes_receipt_as_unknown(tmp_path):
    root, _ = fixture(tmp_path / 'missing'); ledger = root / 'ledger/worldchain.jsonl'; rows = [json.loads(x) for x in ledger.read_text().splitlines()]
    row = next(row for row in rows if row.get('method') == 'eth_getTransactionReceipt' and row.get('state') == 'complete')
    body = root / row['raw_path']; moved = body.with_suffix('.held'); body.rename(moved)
    try:
        out = tmp_path / 'out'; analyze(root, out); sample = read_sample(out)
        assert sample['samples'][0]['receipt_status'] == 'UNKNOWN' and sample['samples'][0]['getLogs_parity'] == 'UNKNOWN'
        assert any('missing raw body' in x['problem'] for x in sample['integrity_issues'])
    finally:
        moved.rename(body)

def test_production_analyze_reports_bad_swap_shape_and_does_not_count_it(tmp_path):
    root, base = fixture(tmp_path / 'shape'); ledger = root / 'ledger/worldchain.jsonl'; rows = [json.loads(x) for x in ledger.read_text().splitlines()]
    getlogs = next(row for row in rows if row.get('method') == 'eth_getLogs' and row.get('state') == 'complete')
    path = root / getlogs['raw_path']; response = json.loads(path.read_text()); response['result'][0]['topics'] = response['result'][0]['topics'][:2]
    path.write_text(json.dumps(response, separators=(',', ':'))); getlogs['raw_sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    ledger.write_text('\n'.join(json.dumps(x) for x in rows) + '\n'); out = tmp_path / 'out'; analyze(root, out); sample = read_sample(out)
    assert sample['candidate_denominator_recomputed'] == 0
    assert sample['invalid_swap_shape_count'] == 1
    assert valid_shape(swap(1)) and not valid_shape({**swap(1), 'topics': [V2]})

def test_duplicate_getlogs_request_does_not_multiply_denominator_and_missing_hash_is_reported(tmp_path):
    root, _ = fixture(tmp_path / 'duplicate'); ledger = root / 'ledger/worldchain.jsonl'; rows = [json.loads(x) for x in ledger.read_text().splitlines()]
    source = next(row for row in rows if row.get('method') == 'eth_getLogs' and row.get('state') == 'complete')
    response = json.loads((root / source['raw_path']).read_text())
    response['result'].append({'address': '0x' + '66' * 20, 'topics': [V2], 'data': '0x', 'logIndex': '0x9'})
    path = root / source['raw_path']; path.write_text(json.dumps(response, separators=(',', ':')))
    source['raw_sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    rid = 'worldchain-000004'; rel = f'worldchain/raw/{rid}.body'; raw = json.dumps(response, separators=(',', ':')).encode(); (root / rel).write_bytes(raw)
    common = {'request_id': rid, 'method': 'eth_getLogs', 'block_span': [16, 16]}
    rows.extend([{**common, 'state': 'dispatched'}, {**common, 'state': 'complete', 'raw_path': rel, 'raw_sha256': hashlib.sha256(raw).hexdigest()}])
    ledger.write_text('\n'.join(json.dumps(x) for x in rows) + '\n')
    out = tmp_path / 'out'; analyze(root, out); sample = read_sample(out)
    assert sample['candidate_denominator_recomputed'] == 1
    assert sample['candidate_sample_size'] == 1
    assert sample['missing_hash_log_count'] == 1
    assert sample['samples'][0]['getLogs_parity'] == 'MATCH'
