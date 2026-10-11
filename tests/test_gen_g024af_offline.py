"""Offline invariants for the G024AF public-chain collector."""
import json
from pathlib import Path

from tools.onchain_research.gen_g024af_collector import (
    CHAINS, RPC, SIGNATURES, TOPICS, qualify_candidates, valid_swap,
)
from tools.onchain_research.keccak_topic import keccak256


def test_chain_identity_and_runtime_topics():
    assert {k: v['chain_id'] for k, v in CHAINS.items()} == {
        'viction': 88, 'neon': 245022934, 'oasys': 248,
    }
    assert tuple('0x' + keccak256(s.encode()).hex() for s in SIGNATURES) == TOPICS


def test_shape_validation_requires_two_supported_swap_logs_per_tx():
    def log(topic, data_bytes, tx='0x' + 'ab' * 32):
        return {'topics': [topic, '0x' + '11' * 32, '0x' + '22' * 32],
                'data': '0x' + '00' * data_bytes, 'transactionHash': tx}
    valid = [log(TOPICS[0], 128), log(TOPICS[1], 160)]
    malformed = log(TOPICS[0], 127)
    grouped, candidates = qualify_candidates(valid + [malformed])
    assert candidates == ['0x' + 'ab' * 32]
    assert len(grouped[candidates[0]]) == 2
    assert not valid_swap(malformed)


def test_ledger_recovers_dispatch_count_and_refuses_corruption(tmp_path):
    root = tmp_path / 'external-data'; ledger = root / 'ledger' / 'viction.jsonl'
    ledger.parent.mkdir(parents=True)
    ledger.write_text(json.dumps({'request_id': 'viction-000001', 'state': 'dispatched',
                                  'request_utc': '2026-10-11T00:00:00+00:00'}) + '\n')
    client = RPC('viction', root)
    assert client.count == 1
    assert client.seq == 1
    ledger.write_text('{broken\n')
    try:
        RPC('viction', root)
    except json.JSONDecodeError:
        pass
    else:
        raise AssertionError('corrupt ledger must fail closed')
