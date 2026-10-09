from tools.onchain_research.gen_g002b_collect import (
    TRANSFER_TOPIC,
    aggregate_transfer_logs,
    build_transfer_filter,
    coverage_metrics,
    _topic_address,
    is_standard_erc20_transfer,
    log_response_disposition,
    partition_ranges,
)

TOKEN = "0x1111111111111111111111111111111111111111"
ALICE = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
BOB = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
ZERO = "0x" + "0" * 40


def topic(address):
    return "0x" + address[2:].rjust(64, "0")


def transfer(src, dst, amount, index):
    return {
        "address": TOKEN,
        "topics": [TRANSFER_TOPIC, topic(src), topic(dst)],
        "data": "0x" + format(amount, "064x"),
        "blockHash": "0xblock",
        "logIndex": hex(index),
    }


def test_aggregate_deduplicates_logs_and_nets_all_directions():
    incoming = transfer(ALICE, BOB, 900, 1)
    logs = [incoming, transfer(BOB, ALICE, 250, 2), incoming]
    deltas = aggregate_transfer_logs([logs])
    assert deltas[TOKEN][ALICE] == -650
    assert deltas[TOKEN][BOB] == 650


def test_mint_and_burn_do_not_create_zero_address_holder_rank():
    deltas = aggregate_transfer_logs([[transfer(ZERO, ALICE, 400, 3), transfer(ALICE, ZERO, 125, 4)]])
    assert deltas[TOKEN] == {ALICE: 275}
    assert ZERO not in deltas[TOKEN]


def test_all_transfer_filter_omits_address_and_validates_erc20_shape():
    assert build_transfer_filter(100, 199, None) == {
        "fromBlock": "0x64", "toBlock": "0xc7", "topics": [TRANSFER_TOPIC]
    }
    assert build_transfer_filter(100, 199, [TOKEN])["address"] == [TOKEN]
    standard = transfer(ALICE, BOB, 5, 7)
    erc721 = dict(standard, topics=standard["topics"] + [topic("0x" + "c" * 40)])
    malformed_uint = dict(standard, data="0x1234")
    assert is_standard_erc20_transfer(standard)
    assert not is_standard_erc20_transfer(erc721)
    assert not is_standard_erc20_transfer(malformed_uint)


def test_out_of_scope_assets_keep_signed_raw_legs_and_priceable_negative_leg():
    from tools.onchain_research.gen_g002b_analyze import decimal_add, usd_from_raw
    other = "0x2222222222222222222222222222222222222222"
    raw = aggregate_transfer_logs([[
        transfer(ALICE, BOB, 10_000_000, 8),
        dict(transfer(BOB, ALICE, 5 * 10**18, 9), address=other),
    ]])
    assert raw[TOKEN][BOB] == 10_000_000
    assert raw[other][BOB] == -5 * 10**18
    value = decimal_add(usd_from_raw(raw[TOKEN][BOB], 6, "1.25"),
                        usd_from_raw(raw[other][BOB], 18, "2.5"))
    assert value == 0


def test_removed_logs_and_bad_address_padding_fail_closed():
    removed = transfer(ALICE, BOB, 50, 5)
    removed['removed'] = True
    assert aggregate_transfer_logs([[removed]]) == {}
    malformed = transfer(ALICE, BOB, 50, 6)
    malformed['topics'][1] = '0x' + '1' + '0' * 63
    try:
        aggregate_transfer_logs([[malformed]])
    except ValueError:
        pass
    else:
        raise AssertionError('non-zero indexed address padding must fail closed')


def test_topic_address_rejects_malformed_topic():
    assert _topic_address(topic(ALICE)) == ALICE
    try:
        _topic_address("0x1234")
    except ValueError:
        pass
    else:
        raise AssertionError("malformed address topic must fail closed")


def test_drpc_guard_is_conservative_and_leaves_minimum_span_uncovered():
    assert log_response_disposition("rh_drpc", 1999, 100) == "accept"
    assert log_response_disposition("rh_drpc", 2000, 100) == "split"
    assert log_response_disposition("rh_drpc", 2000, 64) == "uncovered_at_limit"


def test_drpc_partition_is_exact_nonoverlapping_and_never_over_100_blocks():
    ranges = partition_ranges(1000, 1499, 100)
    assert ranges == [(1000, 1099), (1100, 1199), (1200, 1299),
                      (1300, 1399), (1400, 1499)]
    assert all(b - a + 1 <= 100 for a, b in ranges)
    assert sum(b - a + 1 for a, b in ranges) == 500


def test_endpoint_split_guards_match_verified_result_boundaries():
    # Pocket corpus showed exact parent/child log-key equality through 32767;
    # equality therefore still splits until a strictly smaller response is observed.
    assert log_response_disposition("rh_pocket", 32766, 2000) == "accept"
    assert log_response_disposition("rh_pocket", 32767, 2000) == "split"
    # Official endpoint retains its separate conservative guard.
    assert log_response_disposition("rh_official", 8999, 2000) == "accept"
    assert log_response_disposition("rh_official", 9000, 2000) == "split"
    # At the irreducible minimum span, a threshold response is explicitly
    # uncovered rather than accepted or recursively split forever.
    from tools.onchain_research.gen_g002b_collect import MIN_SPLIT_SPAN
    assert log_response_disposition("rh_pocket", 32767, MIN_SPLIT_SPAN) == "uncovered_at_limit"
    # Because the capped minimum-span range never enters the covered interval set,
    # the reported full-window coverage retains the exact gap.
    assert coverage_metrics([(1, 63), (128, 200)], 1, 200) == {
        "covered_blocks": 136,
        "contiguous_prefix_blocks": 63,
        "gap_ranges": [[64, 127]],
    }


def test_resume_uses_frozen_window_and_rejects_scope_drift():
    import json
    from pathlib import Path
    from tools.onchain_research.gen_g002b_collect import load_frozen_inputs

    run = Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g002b/test_runs/frozen_resume_test')
    run.mkdir(parents=True, exist_ok=True)
    window = {'head_block': 12345, 'start_block': 6789, 'cutoff_utc': 'fixed'}
    tokens = [TOKEN]
    (run / 'window.json').write_text(json.dumps(window))
    (run / 'tokens.json').write_text(json.dumps({'addresses': tokens}))
    got_window, got_tokens = load_frozen_inputs(run, tokens)
    assert got_window == window
    assert got_tokens == tokens
    try:
        load_frozen_inputs(run, [TOKEN, BOB])
    except RuntimeError as exc:
        assert 'scope differs' in str(exc)
    else:
        raise AssertionError('scope drift must fail closed')


def test_run_lock_rejects_second_process():
    import os
    import subprocess
    import sys
    from pathlib import Path
    from tools.onchain_research.gen_g002b_collect import RunLock

    run = Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g002b/test_runs') / f'locktest_{os.getpid()}'
    run.mkdir(parents=True, exist_ok=True)
    with RunLock(run):
        code = (
            'import sys\nfrom pathlib import Path\n'
            'from tools.onchain_research.gen_g002b_collect import RunLock\n'
            'p=Path(sys.argv[1])\n'
            'try:\n RunLock(p)\n print("UNEXPECTED")\n'
            'except RuntimeError:\n print("LOCKED")\n'
        )
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
        child = subprocess.run([sys.executable, '-c', code, str(run)], cwd=os.getcwd(), env=env,
                               text=True, capture_output=True, check=True)
        assert child.stdout.strip() == 'LOCKED'
