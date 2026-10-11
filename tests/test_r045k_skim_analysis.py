import importlib.util
import json
from pathlib import Path

P = Path(__file__).resolve().parents[1] / 'tools/r045k_skim_analysis.py'
S = importlib.util.spec_from_file_location('r045k', P)
m = importlib.util.module_from_spec(S)
S.loader.exec_module(m)

POOL = '0x' + '11' * 20
TOKEN = '0x' + '22' * 20
RECEIVER = '0x' + '33' * 20
OTHER = '0x' + '44' * 20


def topic_addr(address):
    return '0x' + '0' * 24 + address[2:]


def transfer(pool=POOL, receiver=RECEIVER, token=TOKEN, log_index=0, padding='0' * 24):
    return {'address': token, 'topics': [m._r.TOPIC_TRANSFER, '0x' + padding + pool[2:],
            topic_addr(receiver)], 'data': '0x' + '0' * 63 + '1', 'logIndex': hex(log_index)}


def tx(h, inp, to=POOL):
    return {'hash': h, 'blockNumber': '0x10', 'blockHash': '0x' + 'ab' * 32,
            'transactionIndex': '0x0', 'from': OTHER, 'to': to, 'value': '0x0', 'input': inp}


def receipt(h, status='0x1', logs=None, to=POOL):
    return {'transactionHash': h, 'blockNumber': '0x10', 'blockHash': '0x' + 'ab' * 32,
            'transactionIndex': '0x0', 'from': OTHER, 'to': to, 'status': status,
            'logs': logs or [], 'gasUsed': '0x5208'}


def fixture(tmp_path):
    skim, sync = m.selector('skim(address)'), m.selector('sync()')
    no_calldata = '0x' + 'a1' * 32
    failed = '0x' + 'a2' * 32
    conflict = '0x' + 'a3' * 32
    unknown = '0x' + 'a4' * 32
    malformed = '0x' + 'a5' * 32
    receiver_miss = '0x' + 'a6' * 32
    sync_hash = '0x' + 'a7' * 32
    badpad = skim + '1' + '0' * 23 + '55' * 20
    txs = [tx(failed, skim + '0' * 24 + RECEIVER[2:]),
           tx(receiver_miss, skim + '0' * 24 + RECEIVER[2:]),
           tx(sync_hash, sync), tx(malformed, badpad)]
    receipts = [receipt(no_calldata, logs=[transfer()]),
                receipt(failed, '0x0', [transfer(log_index=1)]),
                receipt(conflict, logs=[transfer(log_index=2)]),
                receipt(unknown, logs=[transfer(pool='0x' + '55' * 20, log_index=3)]),
                receipt(malformed, logs=[transfer(log_index=4, padding='1' + '0' * 23)]),
                receipt(receiver_miss, logs=[]), receipt(sync_hash, logs=[])]
    # Second source gives conflict hash a different receipt body; loader must exclude it.
    conflict_copy = receipt(conflict, logs=[transfer(receiver=OTHER, log_index=2)])
    a, b = tmp_path / 'a.jsonl', tmp_path / 'b.jsonl'
    a.write_text('\n'.join(json.dumps(x) for x in [
        ['eth_getBlockByNumber[0x10]', {'number': '0x10', 'transactions': txs}],
        ['eth_getBlockReceipts[0x10]', receipts]]) + '\n')
    b.write_text(json.dumps(['eth_getTransactionReceipt[' + conflict + ']', conflict_copy]) + '\n')
    reg = tmp_path / 'registry.json'
    reg.write_text(json.dumps({POOL: [TOKEN, OTHER, 'UniswapV2'], OTHER: [TOKEN, POOL, 'UniswapV3']}))
    return a, b, reg, no_calldata, failed, conflict, unknown, malformed, receiver_miss, sync_hash


def test_run_scans_receipt_scope_and_keeps_unknowns(tmp_path):
    a, b, reg, no_calldata, failed, conflict, unknown, malformed, receiver_miss, sync_hash = fixture(tmp_path)
    out = tmp_path / 'fake-out'
    summary = m.run(out, a, b, reg)
    rows = list(__import__('csv').DictReader((out / 'pool_transfers.csv').open()))
    hashes = {x['txhash'] for x in rows}
    assert no_calldata in hashes
    assert failed not in hashes and conflict not in hashes
    assert unknown not in hashes and malformed not in hashes
    assert receiver_miss not in hashes and sync_hash not in hashes
    assert all(x['event_class'] == 'UNCLASSIFIED_POOL_TRANSFER' for x in rows)
    assert summary['audit']['source_coverage']['raw_receipts_success'] == 5
    assert summary['audit']['source_coverage']['fulltx_objects_unique'] == 4
    assert summary['audit']['economic_status'] == 'UNKNOWN'
    assert summary['audit']['prestate_reachability'] == 'UNKNOWN'
    assert summary['audit']['internal_trace_status'] == 'UNKNOWN'
    assert summary['audit']['tier'] if 'tier' in summary['audit'] else summary['tier'] == 'DEGENERATE'


def test_run_callshape_only_for_strict_join_and_no_verified_v2(tmp_path):
    a, b, reg, *_ = fixture(tmp_path)
    out = tmp_path / 'fake-out'
    summary = m.run(out, a, b, reg)
    candidates = list(__import__('csv').DictReader((out / 'call_candidates.csv').open()))
    assert all(x['classification'] != 'VERIFIED_V2' for x in candidates)
    assert summary['audit']['verified_calls_n'] == 0
    assert summary['audit']['economic_n'] == 0
    assert summary['audit']['economic_status'] == 'UNKNOWN'


def test_runtime_selectors_and_strict_shapes():
    skim, sync = m.selector('skim(address)'), m.selector('sync()')
    assert skim == '0xbc25cf77' and sync == '0xfff6cae9'
    assert m.decode_calldata(skim + '0' * 24 + '12' * 20, skim, sync) == ('skim_shape', '0x' + '12' * 20)
    assert m.decode_calldata(sync, skim, sync) == ('sync_shape', '')
    assert m.decode_calldata(skim + '1' + '0' * 23 + '12' * 20, skim, sync) is None
    assert m.decode_calldata(sync + '0' * 64, skim, sync) is None
