#!/usr/bin/env python3
"""Unit tests for tools/r046_winability.py.

Covers:
- Trigger identification (same-block, prior-block, out-of-range)
- k calculation (k=0, k=1, k>=2, >=2_or_UNKNOWN)
- Pairwise winability in three cases:
    * k=0 -> always loss (P=0)
    * k>=2 -> win if probe lands at N+1 (j=1)
    * k=1 -> win if probe lands at N+1 and p_s < q_o
- Quantile splitting (<p50, p50-p90, p90-p99, >=p99)
- Dollar weighting ($ weighted reachable share & k0 share)
- Trimmed daily net profit
- DEGENERATE sample size (n < 5)
"""

import json
import pytest
from pathlib import Path
import sys

# Ensure tools is in path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))
import r046_winability as w


def test_trigger_identification_and_k_calculation():
    """Verify triggers are correctly identified across same block, prior block, and out-of-range."""
    state_mutations = [
        {
            'block_number': 100,
            'tx_index': 2,
            'tx_hash': '0xtrig100',
            'pools': {'0xpool_a'},
            'types': ['V2_SWAP']
        },
        {
            'block_number': 101,
            'tx_index': 0,
            'tx_hash': '0xtrig101',
            'pools': {'0xpool_b'},
            'types': ['V3_SWAP']
        },
        {
            'block_number': 101,
            'tx_index': 1,
            'tx_hash': '0xtrig101_same',
            'pools': {'0xpool_c'},
            'types': ['V3_MINT']
        }
    ]

    arbs = [
        # Arb 1: touches pool_c in block 101, index 3 -> trigger is 0xtrig101_same at index 1 -> k=0
        {
            'tx_hash': '0xarb_k0',
            'block_number': 101,
            'tx_index': 3,
            'pools': ['0xpool_c'],
            'net_profit_native': 1000,
            'profit_usd': 10.0
        },
        # Arb 2: touches pool_b in block 102, index 4 -> trigger is 0xtrig101 at block 101 -> k=1
        {
            'tx_hash': '0xarb_k1',
            'block_number': 102,
            'tx_index': 4,
            'pools': ['0xpool_b'],
            'net_profit_native': 2000,
            'profit_usd': 20.0
        },
        # Arb 3: touches pool_a in block 103, index 1 -> trigger is 0xtrig100 at block 100 -> k=3 (>=2)
        {
            'tx_hash': '0xarb_k3',
            'block_number': 103,
            'tx_index': 1,
            'pools': ['0xpool_a'],
            'net_profit_native': 3000,
            'profit_usd': 30.0
        },
        # Arb 4: touches pool_unknown -> no trigger in range -> k='>=2_or_UNKNOWN'
        {
            'tx_hash': '0xarb_unknown',
            'block_number': 104,
            'tx_index': 2,
            'pools': ['0xpool_unseen'],
            'net_profit_native': 4000,
            'profit_usd': 40.0
        }
    ]

    matched = w.match_triggers(arbs, state_mutations)
    assert len(matched) == 4

    # Check k=0
    m_k0 = matched[0]
    assert m_k0['k'] == 0
    assert m_k0['trigger_block'] == 101
    assert m_k0['trigger_index'] == 1
    assert m_k0['trigger_type'] == 'V3_MINT'
    # Same pool first should be False because 0xtrig101_same touched 0xpool_c at index 1 in block 101
    assert m_k0['same_pool_first'] is False

    # Check k=1
    m_k1 = matched[1]
    assert m_k1['k'] == 1
    assert m_k1['trigger_block'] == 101
    assert m_k1['trigger_type'] == 'V3_SWAP'
    # In block 102, no other tx touched pool_b before index 4 -> same_pool_first is True
    assert m_k1['same_pool_first'] is True

    # Check k>=2
    m_k3 = matched[2]
    assert m_k3['k'] == 3
    assert m_k3['trigger_block'] == 100
    assert m_k3['same_pool_first'] is True

    # Check >=2_or_UNKNOWN
    m_un = matched[3]
    assert m_un['k'] == '>=2_or_UNKNOWN'
    assert m_un['trigger_hash'] == 'UNKNOWN_OUT_OF_RANGE'
    assert m_un['same_pool_first'] is True


def test_pairwise_winability_three_cases():
    """Verify win rate computation for k=0 (loss), k>=2 (j=1 win), and k=1 (j=1 and p_s < q_o)."""
    arbs = [
        # o.k = 0 -> always lose
        {'tx_hash': '0x1', 'k': 0, 'tx_index': 10, 'net_profit_native': 100, 'profit_usd': 1.0, 'pools': [], 'same_pool_first': False, 'trigger_type': 'V2_SWAP'},
        # o.k >= 2 -> wins if probe j=1
        {'tx_hash': '0x2', 'k': 2, 'tx_index': 5, 'net_profit_native': 200, 'profit_usd': 2.0, 'pools': [], 'same_pool_first': True, 'trigger_type': 'V2_SWAP'},
        # o.k = '>=2_or_UNKNOWN' -> wins if probe j=1
        {'tx_hash': '0x3', 'k': '>=2_or_UNKNOWN', 'tx_index': 5, 'net_profit_native': 300, 'profit_usd': 3.0, 'pools': [], 'same_pool_first': True, 'trigger_type': 'UNKNOWN'},
        # o.k = 1, q_o = 4 -> wins if probe j=1 and probe tx_index < 4
        {'tx_hash': '0x4', 'k': 1, 'tx_index': 4, 'net_profit_native': 400, 'profit_usd': 4.0, 'pools': [], 'same_pool_first': True, 'trigger_type': 'V3_SWAP'},
    ]

    # Probe distribution (10 probes in channel official, group A0):
    # - 6 probes land at j=1:
    #     indices: 1, 2, 3, 4, 5, 6
    # - 4 probes land at j=2 (or later):
    #     indices: 0, 1, 2, 3
    probes = [
        # 6 landed at j=1
        {'channel': 'official', 'group': 'A0', 'j': 1, 'tx_index': 1, 'status': 'SUCCESS'},
        {'channel': 'official', 'group': 'A0', 'j': 1, 'tx_index': 2, 'status': 'SUCCESS'},
        {'channel': 'official', 'group': 'A0', 'j': 1, 'tx_index': 3, 'status': 'SUCCESS'},
        {'channel': 'official', 'group': 'A0', 'j': 1, 'tx_index': 4, 'status': 'SUCCESS'},
        {'channel': 'official', 'group': 'A0', 'j': 1, 'tx_index': 5, 'status': 'SUCCESS'},
        {'channel': 'official', 'group': 'A0', 'j': 1, 'tx_index': 6, 'status': 'SUCCESS'},
        # 4 landed at j=2
        {'channel': 'official', 'group': 'A0', 'j': 2, 'tx_index': 0, 'status': 'SUCCESS'},
        {'channel': 'official', 'group': 'A0', 'j': 2, 'tx_index': 1, 'status': 'SUCCESS'},
        {'channel': 'official', 'group': 'A0', 'j': 2, 'tx_index': 2, 'status': 'SUCCESS'},
        {'channel': 'official', 'group': 'A0', 'j': 2, 'tx_index': 3, 'status': 'SUCCESS'},
    ]

    scored, strata = w.compute_winability(arbs, probes)
    assert len(scored) == 4

    # 1. k = 0: win rate must be 0.0
    assert scored[0]['win_rates']['overall'] == 0.0
    assert scored[0]['win_rates']['official_A0'] == 0.0

    # 2. k = 2: win rate = P(j=1) = 6/10 = 0.60
    assert scored[1]['win_rates']['overall'] == 0.60

    # 3. k = '>=2_or_UNKNOWN': win rate = P(j=1) = 6/10 = 0.60
    assert scored[2]['win_rates']['overall'] == 0.60

    # 4. k = 1, q_o = 4:
    # probes with j=1 and tx_index < 4:
    # indices are 1, 2, 3 -> exactly 3 probes out of 10!
    # P(win) = 3/10 = 0.30
    assert scored[3]['win_rates']['overall'] == 0.30


def test_quantiles_dollar_weighting_and_trimmed_profit():
    """Verify profit quantile splitting, dollar-weighted reachable share, and trimmed profit."""
    # Create 10 arbs with diverse USD profits to test quantiles
    scored_arbs = []
    profits = [10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0, 100.0]
    win_rates = [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]

    for i in range(10):
        scored_arbs.append({
            'tx_hash': f'0x{i}',
            'block_number': 100 + i,
            'tx_index': i,
            'k': 0 if i < 2 else 1,
            'net_profit_native': int(profits[i] * 1e18),
            'profit_usd': profits[i],
            'pools': [f'0xpool_{i}'],
            'same_pool_first': True,
            'trigger_type': 'SWAP',
            'win_rates': {'overall': win_rates[i]}
        })

    mock_dataset = {
        'source_manifest': {
            'wall_start_ns': 1_000_000_000_000,
            'wall_end_ns': 1_000_000_000_000 + 86_400 * 10**9  # exactly 86400 seconds = 1 day
        }
    }

    metrics = w.aggregate_metrics(scored_arbs, {}, mock_dataset)
    assert metrics['status'] == 'MEASURED'
    assert metrics['n_total'] == 10

    # k=0 share: 2 arbs out of 10 -> count share 0.20
    assert metrics['k0_share']['count_share'] == 0.20
    # dollar share of k=0: (10 + 20) / (sum 10..100 = 550) = 30 / 550 = 0.0545
    assert metrics['k0_share']['dollar_share'] == pytest.approx(30 / 550, abs=1e-4)

    # Quantiles should have 4 buckets
    q_labels = [q['quantile'] for q in metrics['quantiles']]
    assert q_labels == ['<p50', 'p50-p90', 'p90-p99', '>=p99']

    # Dollar weighted reachable share should be positive float
    reachable_share = metrics['reachable_share_dollar']
    assert isinstance(reachable_share, float)
    assert 0.0 < reachable_share < 1.0

    # Trimmed profit: trims top 1% (at least 1 row from 10)
    # top row is 100.0, trimmed sum = 450.0
    assert metrics['trimmed_net']['trimmed_sum'] == 450.0
    # wall span is exactly 86400s -> daily factor = 1.0 -> daily net = 450.0
    assert metrics['trimmed_net']['trimmed_daily_net'] == pytest.approx(450.0, abs=0.1)


def test_degenerate_when_sample_under_five():
    """Verify DEGENERATE status when sample size n < 5."""
    arbs = [
        {
            'tx_hash': '0x1',
            'block_number': 100,
            'tx_index': 1,
            'k': 1,
            'net_profit_native': 1000,
            'profit_usd': 5.0,
            'pools': ['0xpool_1'],
            'same_pool_first': True,
            'trigger_type': 'SWAP',
            'win_rates': {'overall': 0.5}
        },
        {
            'tx_hash': '0x2',
            'block_number': 101,
            'tx_index': 2,
            'k': '>=2_or_UNKNOWN',
            'net_profit_native': 2000,
            'profit_usd': 10.0,
            'pools': ['0xpool_2'],
            'same_pool_first': True,
            'trigger_type': 'UNKNOWN',
            'win_rates': {'overall': 0.8}
        }
    ]

    metrics = w.aggregate_metrics(arbs, {})
    assert metrics['status'] == 'DEGENERATE'
    assert metrics['n_total'] == 2
    assert metrics['same_pool_first_rate']['status'] == 'DEGENERATE'
    # All quantile rows marked DEGENERATE
    for q_row in metrics['quantiles']:
        assert q_row['status'] == 'DEGENERATE'


def test_cli_pipeline_with_fake_probe(tmp_path):
    """Test full pipeline end-to-end using synthetic opponent fixtures and fake probe."""
    opp_dir = tmp_path / 'opponents'
    opp_dir.mkdir()
    probe_file = Path(__file__).resolve().parent / 'fixtures' / 'r046_probe_fake.jsonl'
    out_dir = tmp_path / 'out'

    # Create synthetic normalized opponent JSON
    opp_data = {
        'blocks': [{'number': '0x10', 'hash': '0xb10'}, {'number': '0x11', 'hash': '0xb11'}],
        'transactions': [
            {'hash': '0xt1', 'blockNumber': '0x10', 'transactionIndex': '0x0', 'from': '0xuser', 'to': '0xpool1'},
            {'hash': '0xt2', 'blockNumber': '0x11', 'transactionIndex': '0x1', 'from': '0xbot', 'to': '0xrouter'}
        ],
        'receipts': [
            {
                'transactionHash': '0xt1',
                'blockNumber': '0x10',
                'transactionIndex': '0x0',
                'status': '0x1',
                'gasUsed': '0x1000',
                'effectiveGasPrice': '0x10',
                'logs': [{'topics': [w.V2_SWAP], 'address': '0xpool1'}]
            },
            {
                'transactionHash': '0xt2',
                'blockNumber': '0x11',
                'transactionIndex': '0x1',
                'status': '0x1',
                'gasUsed': '0x20000',
                'effectiveGasPrice': '0x10',
                'logs': [
                    {'topics': [w.V2_SWAP], 'address': '0xpool1'},
                    {'topics': [w.V3_SWAP], 'address': '0xpool2'}
                ]
            }
        ],
        'traces': [
            {'txHash': '0xt1', 'result': {'type': 'CALL'}},
            {'txHash': '0xt2', 'result': {'type': 'CALL', 'calls': [{'from': '0xrouter', 'to': '0xbot', 'value': '0x1000'}]}}
        ],
        'prices': {},
        'token_decimals': {}
    }
    (opp_dir / 'actual-sample-normalized.json').write_text(json.dumps(opp_data))

    summary, audit, scored = w.run_pipeline(str(opp_dir), str(probe_file), str(out_dir))

    assert summary['n_total'] == 1
    assert scored[0]['k'] == 1  # triggered by 0xt1 in 0x10, landed in 0x11
    assert (out_dir / 'summary.json').exists()
    assert (out_dir / 'summary_FAKE.json').exists()
    assert (out_dir / 'per_quantile.csv').exists()
    assert (out_dir / 'k_dist.csv').exists()
    assert (out_dir / 'opponents.json').exists()

