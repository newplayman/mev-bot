import hashlib
import importlib.util
import json
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1] / 'tools/r045u_exchange_flow_census.py'
spec = importlib.util.spec_from_file_location('r045u', MODULE)
u = importlib.util.module_from_spec(spec)
spec.loader.exec_module(u)


def word(val: int) -> str:
    return f'{val:064x}'


def pad_addr(addr: str) -> str:
    return '0x' + '0' * 24 + addr.lower().replace('0x', '')


def test_decode_canonical_transfer_strict():
    transfer_topic = u.TRANSFER_TOPIC
    good_from = '0x' + '1' * 40
    good_to = '0x' + '2' * 40

    # Normal valid transfer
    good_log = {
        'address': '0x' + 'a' * 40,
        'topics': [transfer_topic, pad_addr(good_from), pad_addr(good_to)],
        'data': '0x' + word(12345),
        'logIndex': '0x1',
    }
    dec = u.decode_canonical_transfer(good_log)
    assert dec is not None
    assert dec['from'] == good_from
    assert dec['to'] == good_to
    assert dec['amount'] == 12345

    # Bad padding in from (upper bits non-zero)
    bad_pad_from = {
        'address': '0x' + 'a' * 40,
        'topics': [transfer_topic, '0x' + '1' + '0' * 23 + '1' * 40, pad_addr(good_to)],
        'data': '0x' + word(100),
    }
    assert u.decode_canonical_transfer(bad_pad_from) is None

    # Bad padding in to (upper bits non-zero)
    bad_pad_to = {
        'address': '0x' + 'a' * 40,
        'topics': [transfer_topic, pad_addr(good_from), '0x' + 'f' + '0' * 23 + '2' * 40],
        'data': '0x' + word(100),
    }
    assert u.decode_canonical_transfer(bad_pad_to) is None

    # Bad topic count (not 3)
    bad_topics_len = {
        'address': '0x' + 'a' * 40,
        'topics': [transfer_topic, pad_addr(good_from)],
        'data': '0x' + word(100),
    }
    assert u.decode_canonical_transfer(bad_topics_len) is None

    # Bad data word length (extra bytes)
    bad_data_len = {
        'address': '0x' + 'a' * 40,
        'topics': [transfer_topic, pad_addr(good_from), pad_addr(good_to)],
        'data': '0x' + word(100) + '00',
    }
    assert u.decode_canonical_transfer(bad_data_len) is None


def test_classify_flow_rules():
    assert u.classify_flow(0, 0, {}) == 'no-Transfer'
    assert u.classify_flow(100, 0, {'tok': 100}) == 'inbound-only'
    assert u.classify_flow(0, 100, {'tok': -100}) == 'outbound-only'
    assert u.classify_flow(100, 100, {'tok': 0}) == 'netzero'
    assert u.classify_flow(100, 100, {'tok1': 1, 'tok2': -1}) == 'both'
    assert u.classify_flow(101, 100, {'tok': 1}) == 'both'


def test_getlogs_cannot_substitute_receipt(tmp_path):
    cache = tmp_path / 'cache.jsonl'
    tx = '0x' + '1' * 64
    log = {
        'transactionHash': tx,
        'blockNumber': '0x1',
        'blockHash': '0x' + '2' * 64,
        'transactionIndex': '0x0',
        'logIndex': '0x0',
        'address': u.TARGET_EMITTER,
        'topics': [u.TARGET_TOPIC],
        'data': '0x',
        'removed': False,
    }
    # Write only eth_getLogs, no receipt
    cache.write_text(json.dumps(['eth_getLogs', [log]]) + '\n')
    receipts, stats = u.load_receipts([cache])
    assert tx not in receipts
    assert stats['getlogs_rows_observed'] == 1


def test_production_entry_synthetic_comprehensive(tmp_path):
    # Synthetic fixture explicitly marked non-real
    src_dir = tmp_path / 'src'
    t_dir = tmp_path / 'r045t'
    s_dir = tmp_path / 'r045s'
    out_dir = tmp_path / 'out'
    cache = tmp_path / 'cache.jsonl'
    reg_path = tmp_path / 'registry.json'
    src_dir.mkdir()
    t_dir.mkdir()
    s_dir.mkdir()

    # Create 3 synthetic positive txs with multi-token, self transfer, netzero, and both (1 wei)
    pool_addr = '0x' + '9' * 40
    reg_path.write_text(json.dumps({pool_addr: ['0x' + 'a' * 40, '0x' + 'b' * 40]}))
    (t_dir / 'summary.json').write_text(json.dumps({
        'cache_sha256': {},
        'registry_sha256': {},
    }))
    (t_dir / 'output_sha256.json').write_text('{}')

    records = []
    # tx1: Multi-token, netzero
    tx1 = '0x' + '1' * 64
    bh1 = '0x' + 'a' * 64
    log_target1 = {
        'transactionHash': tx1, 'blockNumber': '0x1', 'blockHash': bh1,
        'transactionIndex': '0x0', 'logIndex': '0x0', 'address': u.TARGET_EMITTER,
        'topics': [u.TARGET_TOPIC], 'data': '0x', 'removed': False,
    }
    # Transfer token A in and out
    tok_a = '0x' + 'a' * 40
    tr1_in = {
        'transactionHash': tx1, 'blockNumber': '0x1', 'blockHash': bh1,
        'transactionIndex': '0x0', 'logIndex': '0x1', 'address': tok_a,
        'topics': [u.TRANSFER_TOPIC, pad_addr(pool_addr), pad_addr(u.TARGET_EMITTER)],
        'data': '0x' + word(1000), 'removed': False,
    }
    tr1_out = {
        'transactionHash': tx1, 'blockNumber': '0x1', 'blockHash': bh1,
        'transactionIndex': '0x0', 'logIndex': '0x2', 'address': tok_a,
        'topics': [u.TRANSFER_TOPIC, pad_addr(u.TARGET_EMITTER), pad_addr(pool_addr)],
        'data': '0x' + word(1000), 'removed': False,
    }
    # Swap event for cooccurrence
    swap1 = {
        'transactionHash': tx1, 'blockNumber': '0x1', 'blockHash': bh1,
        'transactionIndex': '0x0', 'logIndex': '0x3', 'address': pool_addr,
        'topics': [list(u.SWAP_TOPICS)[0]], 'data': '0x', 'removed': False,
    }
    r1 = {
        'transactionHash': tx1, 'blockNumber': '0x1', 'blockHash': bh1,
        'transactionIndex': '0x0', 'status': '0x1', 'to': '0x' + '8' * 40,
        'gasUsed': '0x5208', 'effectiveGasPrice': '0x100',
        'logs': [log_target1, tr1_in, tr1_out, swap1],
    }
    records.append(['eth_getTransactionReceipt', r1])

    # tx2: Self transfer (emitter -> emitter), netzero
    tx2 = '0x' + '2' * 64
    bh2 = '0x' + 'b' * 64
    log_target2 = {
        'transactionHash': tx2, 'blockNumber': '0x2', 'blockHash': bh2,
        'transactionIndex': '0x0', 'logIndex': '0x0', 'address': u.TARGET_EMITTER,
        'topics': [u.TARGET_TOPIC], 'data': '0x', 'removed': False,
    }
    tr2_self = {
        'transactionHash': tx2, 'blockNumber': '0x2', 'blockHash': bh2,
        'transactionIndex': '0x0', 'logIndex': '0x1', 'address': tok_a,
        'topics': [u.TRANSFER_TOPIC, pad_addr(u.TARGET_EMITTER), pad_addr(u.TARGET_EMITTER)],
        'data': '0x' + word(500), 'removed': False,
    }
    r2 = {
        'transactionHash': tx2, 'blockNumber': '0x2', 'blockHash': bh2,
        'transactionIndex': '0x0', 'status': '0x1', 'to': '0x' + '8' * 40,
        'gasUsed': '0x5208', 'effectiveGasPrice': '0x100',
        'logs': [log_target2, tr2_self],
    }
    records.append(['eth_getTransactionReceipt', r2])

    # tx3: Transfer with 1 wei net residue ('both')
    tx3 = '0x' + '3' * 64
    bh3 = '0x' + 'c' * 64
    log_target3 = {
        'transactionHash': tx3, 'blockNumber': '0x3', 'blockHash': bh3,
        'transactionIndex': '0x0', 'logIndex': '0x0', 'address': u.TARGET_EMITTER,
        'topics': [u.TARGET_TOPIC], 'data': '0x', 'removed': False,
    }
    tr3_in = {
        'transactionHash': tx3, 'blockNumber': '0x3', 'blockHash': bh3,
        'transactionIndex': '0x0', 'logIndex': '0x1', 'address': tok_a,
        'topics': [u.TRANSFER_TOPIC, pad_addr(pool_addr), pad_addr(u.TARGET_EMITTER)],
        'data': '0x' + word(1001), 'removed': False,
    }
    tr3_out = {
        'transactionHash': tx3, 'blockNumber': '0x3', 'blockHash': bh3,
        'transactionIndex': '0x0', 'logIndex': '0x2', 'address': tok_a,
        'topics': [u.TRANSFER_TOPIC, pad_addr(u.TARGET_EMITTER), pad_addr(pool_addr)],
        'data': '0x' + word(1000), 'removed': False,
    }
    r3 = {
        'transactionHash': tx3, 'blockNumber': '0x3', 'blockHash': bh3,
        'transactionIndex': '0x0', 'status': '0x1', 'to': '0x' + '8' * 40,
        'gasUsed': '0x5208', 'effectiveGasPrice': '0x100',
        'logs': [log_target3, tr3_in, tr3_out],
    }
    records.append(['eth_getTransactionReceipt', r3])

    # Add conflicting tx variant: tx4 with success and failed
    tx4 = '0x' + '4' * 64
    r4_success = {
        'transactionHash': tx4, 'blockNumber': '0x4', 'blockHash': '0x' + 'd' * 64,
        'transactionIndex': '0x0', 'status': '0x1', 'logs': [],
    }
    r4_failed = dict(r4_success, status='0x0')
    records.append(['eth_getTransactionReceipt', r4_success])
    records.append(['eth_getTransactionReceipt', r4_failed])

    # Add malformed log variant: tx5 with wrong identity
    tx5 = '0x' + '5' * 64
    r5 = {
        'transactionHash': tx5, 'blockNumber': '0x5', 'blockHash': '0x' + 'e' * 64,
        'transactionIndex': '0x0', 'status': '0x1',
        'logs': [{
            'transactionHash': '0x' + 'f' * 64,  # mismatched tx
            'blockNumber': '0x5', 'blockHash': '0x' + 'e' * 64,
            'transactionIndex': '0x0', 'logIndex': '0x0',
            'address': u.TARGET_EMITTER, 'topics': [], 'data': '0x',
        }],
    }
    records.append(['eth_getTransactionReceipt', r5])

    # Write cache with synthetic data, including malformed line and getLogs
    raw_lines = [json.dumps(rec) for rec in records]
    raw_lines.append('{bad json line')
    raw_lines.append(json.dumps(['eth_getLogs', [{'address': '0x1'}]]))
    cache.write_text('\n'.join(raw_lines) + '\n')

    # Execute production entry
    res = u.run_census(
        out_dir=out_dir,
        r045t_dir=t_dir,
        r045s_dir=s_dir,
        caches=[cache],
        registry_path=reg_path,
        synthetic=True,
        synthetic_expected=(3, 3),
    )

    assert res['synthetic'] is True
    assert res['degenerate'] is False
    assert res['verdict'] == 'FLOW_CENSUS_COMPLETED'
    assert res['independent_recalculation']['recalculated_unique_txs'] == 3
    assert res['independent_recalculation']['recalculated_events'] == 3
    assert res['emitter_classifications']['netzero'] == 2
    assert res['emitter_classifications']['both'] == 1
    assert res['swap_cooccurrence']['swap_cooccur_tx_count'] == 1

    # Verify output files existence
    assert (out_dir / 'flows.csv').exists()
    assert (out_dir / 'raw3.json').exists()
    assert (out_dir / 'summary.json').exists()
    assert (out_dir / 'stdout.txt').exists()
    assert (out_dir / 'output_sha256.json').exists()


def test_root_counterexample_and_corrupt_transfer_handling(tmp_path):
    # Test with the exact root counterexample file
    counter_cache = Path('/Volumes/My Passport/Local-Migrations/codex-t2/r045/R045u-root-review/counter/cache.jsonl')
    assert counter_cache.exists()
    out_dir = tmp_path / 'counter_out'
    res = u.run_census(
        out_dir=out_dir,
        caches=[counter_cache],
        synthetic=True,
        synthetic_expected=(3, 3),
    )
    # B1: Must classify as UNKNOWN or quarantine; NEVER inbound-only
    assert res['emitter_classifications']['UNKNOWN'] == 3
    assert res['emitter_classifications'].get('inbound-only', 0) == 0
    assert 'inbound-only' not in res['emitter_classifications']


def test_receipt_header_variants_and_quarantine(tmp_path):
    # B2: Test same tx with differing blockHash, differing to, differing gas, or same identity different payload
    cache = tmp_path / 'variants_cache.jsonl'
    tx1 = '0x' + '1' * 64
    r1_a = {
        'transactionHash': tx1, 'blockNumber': '0x1', 'blockHash': '0x' + 'a' * 64,
        'transactionIndex': '0x0', 'status': '0x1', 'to': '0x' + '1' * 40,
        'gasUsed': '0x10', 'effectiveGasPrice': '0x10', 'logs': [],
    }
    # Differing to address
    r1_b = dict(r1_a, to='0x' + '2' * 40)

    tx2 = '0x' + '2' * 64
    r2_a = {
        'transactionHash': tx2, 'blockNumber': '0x2', 'blockHash': '0x' + 'b' * 64,
        'transactionIndex': '0x0', 'status': '0x1', 'to': '0x' + '1' * 40,
        'gasUsed': '0x10', 'effectiveGasPrice': '0x10', 'logs': [],
    }
    # Differing gasUsed
    r2_b = dict(r2_a, gasUsed='0x20')

    tx3 = '0x' + '3' * 64
    r3_a = {
        'transactionHash': tx3, 'blockNumber': '0x3', 'blockHash': '0x' + 'c' * 64,
        'transactionIndex': '0x0', 'status': '0x1', 'to': '0x' + '1' * 40,
        'gasUsed': '0x10', 'effectiveGasPrice': '0x10',
        'logs': [{
            'transactionHash': tx3, 'blockNumber': '0x3', 'blockHash': '0x' + 'c' * 64,
            'transactionIndex': '0x0', 'logIndex': '0x0',
            'address': u.TARGET_EMITTER, 'topics': [u.TARGET_TOPIC], 'data': '0x',
        }],
    }
    # Same identity (tx3, logIndex 0) but different data payload
    r3_b = {
        'transactionHash': tx3, 'blockNumber': '0x3', 'blockHash': '0x' + 'c' * 64,
        'transactionIndex': '0x0', 'status': '0x1', 'to': '0x' + '1' * 40,
        'gasUsed': '0x10', 'effectiveGasPrice': '0x10',
        'logs': [{
            'transactionHash': tx3, 'blockNumber': '0x3', 'blockHash': '0x' + 'c' * 64,
            'transactionIndex': '0x0', 'logIndex': '0x0',
            'address': u.TARGET_EMITTER, 'topics': [u.TARGET_TOPIC], 'data': '0x1234',
        }],
    }

    records = [
        ['eth_getTransactionReceipt', r1_a],
        ['eth_getTransactionReceipt', r1_b],
        ['eth_getTransactionReceipt', r2_a],
        ['eth_getTransactionReceipt', r2_b],
        ['eth_getTransactionReceipt', r3_a],
        ['eth_getTransactionReceipt', r3_b],
    ]
    cache.write_text('\n'.join(json.dumps(x) for x in records) + '\n')

    receipts, stats = u.load_receipts([cache])
    assert tx1 not in receipts
    assert tx2 not in receipts
    assert tx3 not in receipts
    assert stats['quarantined_txs_count'] == 3


def test_degeneracy_when_samples_lt_3(tmp_path):
    out_dir = tmp_path / 'out'
    t_dir = tmp_path / 'r045t'
    s_dir = tmp_path / 'r045s'
    cache = tmp_path / 'cache.jsonl'
    reg_path = tmp_path / 'registry.json'
    t_dir.mkdir()
    s_dir.mkdir()
    reg_path.write_text('{}')

    # 2 txs only (less than 3)
    records = []
    for i in range(1, 3):
        tx = '0x' + f'{i:064x}'
        bh = '0x' + f'{i:064x}'
        log = {
            'transactionHash': tx, 'blockNumber': hex(i), 'blockHash': bh,
            'transactionIndex': '0x0', 'logIndex': '0x0', 'address': u.TARGET_EMITTER,
            'topics': [u.TARGET_TOPIC], 'data': '0x', 'removed': False,
        }
        r = {
            'transactionHash': tx, 'blockNumber': hex(i), 'blockHash': bh,
            'transactionIndex': '0x0', 'status': '0x1', 'logs': [log],
        }
        records.append(['eth_getTransactionReceipt', r])
    cache.write_text('\n'.join(json.dumps(x) for x in records) + '\n')

    res = u.run_census(
        out_dir=out_dir,
        r045t_dir=t_dir,
        r045s_dir=s_dir,
        caches=[cache],
        registry_path=reg_path,
        synthetic=True,
        synthetic_expected=(2, 2),
    )
    assert res['degenerate'] is True
    assert res['verdict'] == 'DEGENERATE_EXCLUDED'
    assert 'DEGENERATE_EXCLUDED' in res['conclusion']


def test_real_recalculation_and_output_integrity():
    # Verify outputs generated by production entry against real corpus
    summary_path = u.DEFAULT_OUT / 'summary.json'
    assert summary_path.exists(), 'out/r045u/data/summary.json must exist'
    summary = json.loads(summary_path.read_text())

    assert summary['target_emitter'] == u.TARGET_EMITTER
    assert summary['target_topic'] == u.TARGET_TOPIC
    assert summary['independent_recalculation']['recalculated_unique_txs'] == 333
    assert summary['independent_recalculation']['recalculated_events'] == 872
    assert summary['independent_recalculation']['delta_txs'] == 0
    assert summary['independent_recalculation']['delta_events'] == 0
    assert summary['emitter_classifications'] == {'netzero': 325, 'both': 3, 'UNKNOWN': 5}
    assert summary['swap_cooccurrence']['swap_cooccur_tx_count'] == 315
    assert summary['counterparties_summary']['in_registry_pools_count'] == 103
    assert summary['counterparties_summary']['total_distinct_counterparties'] == 188

    # Check sha256 of all outputs in output_sha256.json
    out_sha_path = u.DEFAULT_OUT / 'output_sha256.json'
    assert out_sha_path.exists()
    out_sha = json.loads(out_sha_path.read_text())
    for fname, expected_hash in out_sha.items():
        actual_hash = u.sha_file(u.DEFAULT_OUT / fname)
        assert actual_hash == expected_hash, f'SHA mismatch for {fname}: expected={expected_hash} actual={actual_hash}'

