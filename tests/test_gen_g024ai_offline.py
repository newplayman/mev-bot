import hashlib
import json
import shutil
from pathlib import Path

import pytest

from tools.onchain_research.gen_g024ai_offline import analyze, supported_swap

SOURCE = Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ab')


def copied_source(root):
    source = root / 'source'
    source.mkdir()
    shutil.copytree(SOURCE / 'pulsechain', source / 'pulsechain')
    (source / 'ledger').mkdir()
    shutil.copy2(SOURCE / 'ledger/pulsechain.jsonl', source / 'ledger/pulsechain.jsonl')
    return source


def test_correct_frozen_data_replays_with_distinct_denominators_and_hashes(tmp_path):
    first = analyze(SOURCE, tmp_path / 'one')
    second = analyze(SOURCE, tmp_path / 'two')
    assert first == second
    assert first['supported_swap_logs_from_bodies'] == 6805
    assert first['unique_candidate_txs_denominator'] == 1692
    assert first['receipt_join']['sampled_tx_count'] == 50
    assert first['receipt_join']['sampled_receipt_count'] == 50
    assert first['receipt_join']['full_field_match_count'] == 166
    assert first['receipt_join']['overall_match'] == 'MATCH'
    assert first['sampled_from_signer_only']['denominator_rows'] == 50
    assert first['sampled_from_signer_only']['top1_share'] == pytest.approx(0.12)
    assert first['ten_minute_timestamp_coverage']['candidate_txs_timestamp_unknown'] == 1537
    provenance = json.loads((tmp_path / 'one/provenance_manifest.json').read_text())
    assert len(provenance['inputs']) == 277
    assert all(len(item['sha256']) == 64 for item in provenance['inputs'] + provenance['outputs'])
    assert provenance['counts']['sampled_tx_denominator'] == 50
    assert provenance['counts']['sampled_receipt_denominator'] == 50


@pytest.mark.parametrize('mutation', ['receipt_data', 'receipt_from', 'receipt_to', 'tx_value'])
def test_rejects_mutated_copied_rpc_objects(tmp_path, mutation):
    source = copied_source(tmp_path)
    if mutation.startswith('receipt_'):
        path = None
        obj = None
        for candidate in (source / 'pulsechain').glob('*.receipt.json'):
            candidate_obj = json.loads(candidate.read_text())
            if any(supported_swap(log) for log in candidate_obj.get('logs', [])):
                path, obj = candidate, candidate_obj
                break
        assert path is not None
        if mutation == 'receipt_data':
            log = next(log for log in obj['logs'] if supported_swap(log))
            log['data'] = log['data'][:-1] + ('0' if log['data'][-1] != '0' else '1')
        elif mutation == 'receipt_from':
            obj['from'] = '0x' + '11' * 20
        else:
            obj['to'] = '0x' + '22' * 20
    else:
        path = next((source / 'pulsechain').glob('*.tx.json'))
        obj = json.loads(path.read_text())
        obj['value'] = '0x1' if obj['value'] != '0x1' else '0x2'
    path.write_text(json.dumps(obj))
    with pytest.raises(ValueError, match='no exact original RPC result join'):
        analyze(source, tmp_path / 'out')


def test_rejects_original_body_hash_tampering(tmp_path):
    source = copied_source(tmp_path)
    body = next((source / 'pulsechain/raw').glob('*.body'))
    body.write_bytes(body.read_bytes() + b' ')
    with pytest.raises(ValueError, match='body SHA mismatch'):
        analyze(source, tmp_path / 'out')


def test_missing_original_body_is_unknown_and_fails_closed(tmp_path):
    source = copied_source(tmp_path)
    body = next((source / 'pulsechain/raw').glob('*.body'))
    body.rename(body.with_suffix('.held'))
    with pytest.raises(ValueError, match='missing original raw body'):
        analyze(source, tmp_path / 'out')


def test_original_result_without_selected_transaction_join_is_rejected(tmp_path):
    source = copied_source(tmp_path)
    ledger_path = source / 'ledger/pulsechain.jsonl'
    rows = [json.loads(line) for line in ledger_path.read_text().splitlines() if line.strip()]
    request = next(row for row in rows if row.get('method') == 'eth_getTransactionByHash'
                   and row.get('state') == 'complete')
    body_path = source / request['raw_path']
    body = json.loads(body_path.read_text())
    original_hash = body['result']['hash']
    body['result']['hash'] = '0x' + 'ff' * 32
    body_path.write_text(json.dumps(body))
    request['raw_sha256'] = hashlib.sha256(body_path.read_bytes()).hexdigest()
    ledger_path.write_text('\n'.join(json.dumps(row) for row in rows) + '\n')
    with pytest.raises(ValueError, match='no exact original RPC result join'):
        analyze(source, tmp_path / 'out')
    assert original_hash != body['result']['hash']


def test_recognized_topic_with_wrong_shape_is_not_counted():
    assert supported_swap({'topics': [
        '0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822',
        '0x' + '00' * 32,
    ]}) is None
