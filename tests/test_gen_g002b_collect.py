from tools.onchain_research.gen_g002b_collect import (
    TRANSFER_TOPIC,
    aggregate_transfer_logs,
    coverage_metrics,
    _topic_address,
    log_response_disposition,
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
        "data": hex(amount),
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
