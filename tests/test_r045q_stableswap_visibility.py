import importlib.util
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('r045q', ROOT/'tools/r045q_stableswap_visibility.py')
r = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(r)

TX = '0x' + '11'*32
BH = '0x' + '22'*32
EMITTER = '0x' + '33'*20
BUYER = '0x' + '44'*20


def word(n):
    return f'{n % (1 << 256):064x}'


def log(kind='local_token_exchange_uint256_layout', *, tx=TX, block='0x10', bh=BH,
        ti='0x0', li='0x0', removed=False, data=None, buyer=BUYER):
    topic0 = next(t for t,k in r.TOPICS.items() if k == kind)
    return {'address': EMITTER, 'topics': [topic0, '0x' + '0'*24 + buyer[2:]],
            'data': data if data is not None else '0x'+word(0)+word(123)+word(1)+word(456),
            'transactionHash': tx, 'blockNumber': block, 'blockHash': bh,
            'transactionIndex': ti, 'logIndex': li, 'removed': removed}


def receipt(event, status='0x1', *, tx=TX, block='0x10', bh=BH, ti='0x0'):
    return {'transactionHash': tx, 'blockNumber': block, 'blockHash': bh,
            'transactionIndex': ti, 'status': status, 'from': BUYER, 'to': EMITTER,
            'gasUsed': '0x5208', 'effectiveGasPrice': '0x3b9aca00', 'logs': [event]}


def cache_line(key, value):
    return json.dumps([key, value], separators=(',', ':'))+'\n'


def write_cache(path, *rows):
    path.write_text(''.join(cache_line(k,v) for k,v in rows))


def test_int128_and_uint256_boundaries_and_padding():
    int_kind = 'curve_token_exchange_int128'
    max_i128 = (1 << 127)-1
    decoded = r.decode_event(int_kind, log(int_kind, data='0x'+word(max_i128)+word(7)+word(0)+word(9))['topics'],
                             '0x'+word(max_i128)+word(7)+word(0)+word(9))
    assert decoded and decoded['coin_i'] == str(max_i128)
    uint_kind = 'local_token_exchange_uint256_layout'
    max_u256 = (1 << 256)-1
    topics = log(uint_kind)['topics']
    decoded_u = r.decode_event(uint_kind, topics, '0x'+word(max_u256)+word(7)+word(0)+word(9))
    assert decoded_u and decoded_u['coin_i'] == str(max_u256)
    assert decoded_u['coin_i_token'] == 'UNKNOWN'
    assert decoded_u['coin_mapping_status'] == 'UNMAPPED_COIN_INDEX'
    assert r.decode_event(int_kind, topics, '0x'+word((1 << 256)-1)+word(7)+word(0)+word(9)) is None
    assert r.decode_event(int_kind, topics, '0x'+word((1 << 128)+1)+word(7)+word(0)+word(9)) is None
    bad_topic = ['0x' + '0'*64, '0x'+'01'+'0'*22+BUYER[2:]]
    assert r.decode_event(uint_kind, bad_topic, '0x'+word(0)*4) is None


def test_production_run_fixture_wrong_getlogs_payload_cannot_borrow_success(tmp_path):
    candidate = log()
    actual = dict(candidate)
    actual['data'] = '0x'+word(1)+word(123)+word(0)+word(456)
    receipt_row = receipt(actual)
    normal_topic = '0x'+r.keccak256(b'Swap(address,uint256,uint256,uint256,uint256,address)').hex()
    normal = dict(candidate)
    normal['topics'] = [normal_topic, '0x'+'0'*24+BUYER[2:], '0x'+'0'*24+EMITTER[2:]]
    normal['data'] = '0x'+word(1)+word(0)+word(0)+word(2)
    normal['logIndex'] = '0x1'
    # Same tx/log identity with a different full payload is a conflict, not receipt-backed evidence.
    cache = tmp_path/'fixture.jsonl'
    write_cache(cache,
        ('eth_getTransactionReceipt["'+TX+'"]', receipt_row),
        ('eth_getLogs[{}]', [candidate, normal]))
    registry = tmp_path/'registry.json'
    registry.write_text('{}')
    out = tmp_path/'artifact'
    summary = r.write_artifacts(out, [cache], registry, check_sha=False)
    assert summary['counts']['getLogs_topic0_rows'] == 1
    assert summary['counts']['receipt_topic0_rows'] == 1
    assert summary['counts']['receipt_backed_success_rows'] == 0
    assert summary['counts']['verified_stableswap_rows'] == 0
    assert summary['rejections']['conflict_identity'] == 1
    assert (out/'raw3.csv').exists() and (out/'artifact_sha256.json').exists()
    raw3 = (out/'raw3.csv').read_text()
    assert 'NORMAL_SWAP_NEGATIVE_NOT_TARGET' in raw3


def test_failed_removed_cross_receipt_identity_and_zero_denominator(tmp_path):
    failed = log(tx='0x'+'55'*32, block='0x11', bh='0x'+'66'*32)
    removed = log(tx='0x'+'77'*32, block='0x12', bh='0x'+'88'*32, removed=True)
    foreign_identity = log(tx='0x'+'99'*32, block='0x13', bh='0x'+'aa'*32)
    # Receipt is same tx but points at another block/hash/index.
    wrong_receipt = receipt(foreign_identity, tx=foreign_identity['transactionHash'], block='0x14', bh='0x'+'bb'*32)
    cache = tmp_path/'fixture.jsonl'
    write_cache(cache,
        ('eth_getTransactionReceipt["'+failed['transactionHash']+'"]', receipt(failed, '0x0', tx=failed['transactionHash'], block=failed['blockNumber'], bh=failed['blockHash'])),
        ('eth_getTransactionReceipt["'+foreign_identity['transactionHash']+'"]', wrong_receipt),
        ('eth_getLogs[{}]', [failed, removed, foreign_identity]))
    registry = tmp_path/'registry.json'; registry.write_text('{}')
    summary, negatives = r.run([cache], registry, check_sha=False)
    assert summary['counts']['receipt_backed_success_rows'] == 0
    assert summary['counts']['verified_stableswap_rows'] == 0
    assert summary['conclusion_basis']['degenerate'] is True
    assert summary['removed_rows'] == 1
    assert summary['rejections'].get('malformed_or_invalid_shape', 0) == 0
    assert summary['counts']['decoded_shape_rows'] == 2
    assert summary['events'][0]['receipt_status'] == 'FAILED'
    assert summary['events'][0]['coin_i_token'] == 'UNKNOWN'
    assert summary['events'][0]['primary_pool_identity'] == 'PRIMARY_UNKNOWN'
    # Empty production cache is explicitly degenerate; negatives are not counted as target events.
    empty = tmp_path/'empty.jsonl'; empty.write_text('')
    empty_summary, _ = r.run([empty], registry, check_sha=False)
    assert empty_summary['counts']['topic0_rows_total_both_layers'] == 0
    assert 'NO_OBSERVATION_IN_CACHE' in empty_summary['conclusion']
    assert 'DEGENERATE denominator=0' in empty_summary['conclusion']


def test_all_declared_signatures_success_receipts_write_production_artifacts(tmp_path):
    # Runtime hashing is compared to known values computed from the local signature strings.
    expected_topics = {
        'curve_token_exchange_int128': '0x8b3e96f2b889fa771c53c981b40daf005f63f637f1869f707052d15a3dd97140',
        'curve_token_exchange_underlying_int128': '0xd013ca23e77a65003c2c659c5442c00c805371b7fc1ebd4c206c41d1536bd90b',
        'local_token_exchange_uint256_layout': '0xb2e76ae99761dc136e598d4a629bb347eccb9532a5f8bbd72e18467c3c34cc98',
    }
    assert set(r.TOPICS.values()) == set(expected_topics)
    for kind, expected in expected_topics.items():
        actual = next(topic for topic, name in r.TOPICS.items() if name == kind)
        assert actual == expected

    logs = []
    rows = []
    kinds = list(r.SIGNATURES)
    for i, kind in enumerate(kinds, 1):
        tx = '0x' + f'{i:02x}' * 32
        bh = '0x' + f'{i+10:02x}' * 32
        event = log(kind, tx=tx, bh=bh, block=hex(0x20+i), li=hex(i),
                    data='0x'+word(i-1)+word(100+i)+word(i)+word(200+i))
        logs.append(event)
        rows.append(('eth_getTransactionReceipt["'+tx+'"]', receipt(
            event, tx=tx, block=event['blockNumber'], bh=bh)))
    assert len(rows) == 3 and {k for k in kinds} == set(r.SIGNATURES)
    cache = tmp_path/'success_fixture.jsonl'
    write_cache(cache, *rows)
    registry = tmp_path/'registry.json'; registry.write_text('{}')
    out = tmp_path/'success_artifacts'
    summary = r.write_artifacts(out, [cache], registry, check_sha=False)

    assert summary['counts']['receipt_backed_success_rows'] == 3
    assert summary['counts']['decoded_shape_rows'] == 3
    assert summary['counts']['verified_stableswap_rows'] == 0
    assert len(summary['events']) == 3
    assert {event['kind'] for event in summary['events']} == set(kinds)
    for event in summary['events']:
        assert event['receipt_backed'] is True
        assert event['verification'] == 'NOT_VERIFIED_STABLESWAP'
        assert event['coin_i_token'] == event['coin_j_token'] == 'UNKNOWN'
        assert event['primary_pool_identity'] == 'PRIMARY_UNKNOWN'
        assert event['cashflow_status'] == 'UNKNOWN_NO_BALANCE_TRACE_DECIMALS_OR_PRICES'
    with (out/'events.csv').open() as f:
        csv_events = list(csv.DictReader(f))
    json_events = json.loads((out/'events.json').read_text())
    assert len(csv_events) == len(json_events) == 3
    assert {row['kind'] for row in csv_events} == set(kinds)
    assert all(row['receipt_backed'] == 'True' and row['coin_i_token'] == 'UNKNOWN' for row in csv_events)
    assert json_events == summary['events']


def test_production_observation_conflict_bad_identity_and_padding_are_isolated(tmp_path):
    # A getLogs-only observation must stay observation-only even when its tx hash is valid.
    observed = log(tx='0x'+'ab'*32, block='0x31', bh='0x'+'bc'*32)
    conflict_tx = '0x'+'cd'*32
    conflict_a = log(tx=conflict_tx, block='0x32', bh='0x'+'de'*32, li='0x1')
    conflict_b = dict(conflict_a, data='0x'+word(1)+word(123)+word(0)+word(456))
    bad_hash = dict(log(tx='0x'+'ef'*32, block='0x33', bh='0x'+'fa'*32, li='0x2'), transactionHash='0x1234')
    bad_index = log(tx='0x'+'12'*32, block='0x34', bh='0x'+'23'*32, li='-1')
    bad_padding = log(kind='curve_token_exchange_int128', tx='0x'+'34'*32,
                      block='0x35', bh='0x'+'45'*32, li='0x3',
                      data='0x'+word(1 << 128)+word(4)+word(0)+word(5))
    cache = tmp_path/'isolations.jsonl'
    write_cache(cache,
        ('eth_getLogs[{}]', [observed, conflict_a, conflict_b, bad_hash, bad_index, bad_padding]),
        ('eth_getTransactionReceipt["'+conflict_tx+'"]', receipt(conflict_a, tx=conflict_tx,
            block=conflict_a['blockNumber'], bh=conflict_a['blockHash'])))
    registry = tmp_path/'registry.json'; registry.write_text('{}')
    out = tmp_path/'isolation_artifacts'
    summary = r.write_artifacts(out, [cache], registry, check_sha=False)
    assert summary['counts']['receipt_backed_success_rows'] == 0
    assert summary['counts']['verified_stableswap_rows'] == 0
    assert summary['rejections']['conflict_identity'] >= 1
    assert summary['malformed_identity_rows'] >= 2
    assert summary['rejections']['malformed_or_invalid_shape'] >= 1
    assert len(summary['events']) == 1
    event = summary['events'][0]
    assert event['transaction_hash'] == observed['transactionHash']
    assert event['receipt_status'] == 'UNKNOWN_RECEIPT' and event['receipt_backed'] is False
    assert event['coin_i_token'] == event['coin_j_token'] == 'UNKNOWN'
    assert len(json.loads((out/'events.json').read_text())) == 1
    with (out/'events.csv').open() as f:
        assert len(list(csv.DictReader(f))) == 1
