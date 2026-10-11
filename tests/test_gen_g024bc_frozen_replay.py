"""Focused regressions for G024BC provenance and accounting gates."""
from tools.onchain_research import gen_g024bc_frozen_replay as replay


def test_real_verified_positive_continues_with_m_and_ba_ledgers():
    # Re-run bounded frozen corpus and require at least one independently verified
    # observable positive if the frozen roots contain it.
    coverage = {'inputs':{}, 'files_listed':0, 'ledger_attempts':{}, 'request_status':{}, 'scanned_files':0}
    pairs, excluded = replay.pulse_pairs(coverage)
    rows, _ = replay.analyze(pairs)
    assert rows
    assert all(r['binding']['status'] == 'VERIFIED_ORIGINAL' for r in rows)
    assert all(r['m_actor_ledgers_match_independent'] for r in rows)
    assert any(r['strict_observable_positive'] for r in rows)
    reader = coverage['_reader']
    assert replay.PULSE_LEDGER.resolve().as_posix() in reader.inputs
    for row in rows:
        for original in row['binding']['originals'].values():
            path = replay.Path(original['path']).resolve().as_posix()
            assert path in reader.inputs
            assert reader.inputs[path] == original['expected_ledger_sha256']


def test_real_ten_positive_actor_is_tx_actor_and_cycle_asset_is_token():
    coverage = {'inputs': {}, 'excluded': []}
    pairs, _ = replay.pulse_pairs(coverage)
    rows, _ = replay.analyze(pairs)
    positives = [r for r in rows if r['strict_observable_positive']]
    assert len(positives) == 10
    for row in positives:
        tx = next(p['tx'] for p in pairs if p['tx']['hash'] == row['tx_hash'])
        assert row['actor'] in {tx['from'].lower(), tx['to'].lower()}
        assert row['cycle_asset_token'] != row['actor']
        cycle = row['cycle_asset_flow']
        assert cycle['out'].isdigit() and cycle['in'].isdigit() and cycle['delta'].isdigit()
        assert all(v['delta'] == '0' for v in cycle['other_tokens'].values())
    assert min(len(positives), replay.MAX_EXAMPLES) == 3


def test_real_small_file_budget_registers_only_admitted_reads():
    coverage = {'inputs': {}, 'excluded': []}
    replay.pulse_pairs(coverage, max_files=2)
    reader = coverage['_reader']
    assert len(reader.raw) == 2
    assert set(reader.raw) == set(reader.inputs)
    assert reader.not_scanned
    assert all(item['locator'] not in reader.inputs for item in reader.not_scanned)
    assert all(item['reason'] == 'max_input_files_reached' for item in reader.not_scanned)


def test_bad_copy_data_is_rejected_by_exact_body_equality():
    # A copy cannot gain provenance through its own hash; the independent-original
    # binding path is mandatory (and the exact-body gate rejects altered objects).
    original = {'hash':'0xabc','blockHash':'0x01','blockNumber':'0x2','transactionIndex':'0x0'}
    copied = dict(original, value='0x1')
    assert not replay.exact_copy_matches(original,copied)


def test_conflicting_hash_or_chain_namespace_never_cross_pairs():
    # Identity is namespaced in each call to pulse_pairs; equal hash strings alone
    # cannot join a second chain's pair.
    bera_hash = '0x' + 'ab'*32
    pulse_hash = bera_hash
    tx={'hash':bera_hash,'transactionIndex':'0x1'}
    assert replay.pair_identity('berachain',tx) != replay.pair_identity('pulsechain',tx)
    seen_hash = {bera_hash: {'locator': 'original-hash'}}
    assert replay._identity_conflict((bera_hash, 1, '0xb', 2), seen_hash, {})['locator'] == 'original-hash'
    seen_index = {('0xb', 1): {'locator': 'original-index'}}
    assert replay._identity_conflict(('0xcd', 1, '0xb', 2), {}, seen_index)['locator'] == 'original-index'
    # Transaction indexes restart in every block and must not be treated as conflicts.
    assert replay._identity_conflict(('0xcd', 1, '0xc', 3), {}, seen_index) is None


def test_missing_fee_and_incomplete_same_to_coverage_are_unknown():
    assert replay.fee_wei({'gasUsed':'0x5208'}) is None
    assert replay.fee_wei({'gasUsed':'0x5208','effectiveGasPrice':'0x2'}) == str(21000*2)
    assert replay.same_to_coverage(3)['status'] == 'SAMPLE_ONLY'
    assert replay.same_to_coverage(3)['full_window_count'] == 'UNKNOWN'
    assert replay.fee_wei({'gasUsed': 'garbage', 'effectiveGasPrice': '0x1'}) is None
    assert replay.fee_wei({'gasUsed': '0x1', 'effectiveGasPrice': 'bad'}) is None


def test_strict_positive_requires_two_swaps_and_independent_match():
    assert not replay.strict_positive({'swap_event_count':1},{},1,True)
    assert not replay.strict_positive({'swap_event_count':2},{},1,False)
    assert not replay.strict_positive({'swap_event_count':2},{},0,True)
