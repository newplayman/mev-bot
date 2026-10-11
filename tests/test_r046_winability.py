#!/usr/bin/env python3
"""Unit tests for tools/r046_winability.py and tools/r046_trace_poolkey.py.

Covers:
1. PoolKey extraction and keccak256 positive/negative validation.
2. Atomic arbitrage closed-loop identification, including:
   - Positive closed-loop arbitrage (>=2 swaps, net gain > 0)
   - Counterexample: "Loss 100 -> 80 + Mint 100" (rejected by zero-address mint and loss)
3. k calculation strictly bounded to {0, 1, '>=2_or_UNKNOWN'} (no out-of-range assumptions like k=182).
4. Same-pool first rate calculation.
5. Pricing from contemporaneous WETH/USDG sqrtPriceX96 and USDG direct pricing.
6. Quantile splitting (<p50, p50-p90, p90-p99, >=p99) and dollar weighting.
7. Trimmed daily net profit calculation.
8. DEGENERATE sample status when n < 5.
9. Full pipeline dry-run with FAKE probe fixture.
"""

import json
import math
import pytest
from pathlib import Path
import sys

# Ensure tools is in path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))
import r046_winability as w
import r046_trace_poolkey as tp


def test_poolkey_extraction_and_keccak_validation():
    """Verify PoolKey extraction from callTracer trace and keccak256 validation (positive and negative)."""
    # Sample 0 from key_from_trace.out.json:
    # currency0: 0x5fc5360d0400a0fd4f2af552add042d716f1d168 (USDG)
    # currency1: 0xca9c78dd337a67f6e0077f65f5e9218719d30edf
    # fee: 9000, tickSpacing: 90, hooks: 0x0
    # Expected poolId = 0x0d662a58507a46cd6a22632228306dc0d9c26f5fce90c37ced3b8358db33deb3
    keyhex = "0000000000000000000000005fc5360d0400a0fd4f2af552add042d716f1d168000000000000000000000000ca9c78dd337a67f6e0077f65f5e9218719d30edf0000000000000000000000000000000000000000000000000000000000002328000000000000000000000000000000000000000000000000000000000000005a0000000000000000000000000000000000000000000000000000000000000000"
    raw_bytes = bytes.fromhex(keyhex)
    expected_pool_id = "0x0d662a58507a46cd6a22632228306dc0d9c26f5fce90c37ced3b8358db33deb3"

    # 1. Positive case: valid selector, target PoolManager, correct keccak
    assert tp.compute_keccak256(raw_bytes) == expected_pool_id

    mock_trace = {
        "result": {
            "type": "CALL",
            "from": "0xuser",
            "to": "0xrouter",
            "calls": [
                {
                    "type": "CALL",
                    "from": "0xrouter",
                    "to": tp.V4_POOL_MANAGER,
                    "input": "0xf3cd914c" + keyhex + "00" * 32,
                    "value": "0x0"
                }
            ]
        }
    }

    extracted = tp.extract_v4_pool_keys_from_trace(mock_trace)
    assert len(extracted) == 1
    item = extracted[0]
    assert item["poolId"] == expected_pool_id
    assert item["currency0"] == "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    assert item["currency1"] == "0xca9c78dd337a67f6e0077f65f5e9218719d30edf"
    assert item["fee"] == 9000
    assert item["tickSpacing"] == 90
    assert item["binding_source"] == "TRACE_POOLKEY_KECCAK"
    assert item["status"] == "VALID"

    # 2. Negative case: modified byte produces mismatching poolId
    tampered_bytes = bytearray(raw_bytes)
    tampered_bytes[0] ^= 0xFF
    assert tp.compute_keccak256(tampered_bytes) != expected_pool_id

    # 3. Negative case: call to non-PoolManager address or wrong selector
    wrong_selector_trace = {
        "result": {
            "to": tp.V4_POOL_MANAGER,
            "input": "0x12345678" + keyhex
        }
    }
    assert len(tp.extract_v4_pool_keys_from_trace(wrong_selector_trace)) == 0

    wrong_address_trace = {
        "result": {
            "to": "0x1111111111111111111111111111111111111111",
            "input": "0xf3cd914c" + keyhex
        }
    }
    assert len(tp.extract_v4_pool_keys_from_trace(wrong_address_trace)) == 0


def test_atomic_arb_rejection_loss_plus_mint_counterexample():
    """Verify that 'Loss 100 -> 80 + Mint 100' counterexample is strictly rejected."""
    # Scenario:
    # A transaction performs 2 swaps: swaps 100 TokenA for 80 TokenA (net loss 20).
    # Then receives a mint from 0x0 of 100 TokenA (so final token delta is +80).
    # Expected: REJECTED because:
    # 1. Zero-address mint to participant violates atomic arbitrage criteria.
    # 2. In addition, actual swap loop was loss-making.
    token_a = "0xaaaa000000000000000000000000000000000001"
    sender = "0xbot0000000000000000000000000000000000001"

    receipt_counterexample = {
        'transactionHash': '0xtx_counterexample',
        'blockNumber': '0x100',
        'transactionIndex': '0x1',
        'status': '0x1',
        'gasUsed': '0x1000',
        'effectiveGasPrice': '0x10',
        'logs': [
            # Swap 1 on Pool 1
            {'topics': [w.V2_SWAP], 'address': '0xpool1'},
            # Swap 2 on Pool 2
            {'topics': [w.V3_SWAP], 'address': '0xpool2'},
            # Transfer: Swap net loss (e.g. sent 100, received 80)
            {
                'topics': [
                    w.TRANSFER,
                    '0x' + '0' * 24 + sender[2:],
                    '0x' + '0' * 24 + '0xpool1'[2:]
                ],
                'address': token_a,
                'data': hex(100)
            },
            {
                'topics': [
                    w.TRANSFER,
                    '0x' + '0' * 24 + '0xpool2'[2:],
                    '0x' + '0' * 24 + sender[2:]
                ],
                'address': token_a,
                'data': hex(80)
            },
            # Zero-address mint: 100 TokenA minted from 0x0 to sender
            {
                'topics': [
                    w.TRANSFER,
                    '0x' + '0' * 64,  # from 0x0
                    '0x' + '0' * 24 + sender[2:]
                ],
                'address': token_a,
                'data': hex(100)
            }
        ]
    }

    mock_dataset = {
        'receipts': [receipt_counterexample],
        'transactions': [{'hash': '0xtx_counterexample', 'from': sender, 'to': '0xrouter'}],
        'traces': [{'txHash': '0xtx_counterexample', 'result': {'type': 'CALL'}}],
        'prices': {},
        'token_decimals': {}
    }

    arbs, audit = w.extract_arbitrage_txs(mock_dataset)
    # Must be 0 classified arbs because the zero-address mint and underlying loss disqualify it!
    assert len(arbs) == 0
    assert audit['arb_classified'] == 0


def test_trigger_identification_and_k_calculation():
    """Verify triggers are bounded to k=0, k=1, and >=2_or_UNKNOWN."""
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
        # Arb 1: touches pool_c in block 101, index 3 -> trigger is in block 101, index 1 -> k=0
        {
            'tx_hash': '0xarb_k0',
            'block_number': 101,
            'tx_index': 3,
            'pools': ['0xpool_c'],
            'net_profit_native': 1000,
            'profit_usd': 10.0
        },
        # Arb 2: touches pool_b in block 102, index 4 -> trigger is in block 101 -> k=1
        {
            'tx_hash': '0xarb_k1',
            'block_number': 102,
            'tx_index': 4,
            'pools': ['0xpool_b'],
            'net_profit_native': 2000,
            'profit_usd': 20.0
        },
        # Arb 3: touches pool_a in block 103 -> nearest mutation was in block 100 (gap >= 2)
        # Under strict windowing [B-1, B], this must be labeled '>=2_or_UNKNOWN'
        {
            'tx_hash': '0xarb_k3',
            'block_number': 103,
            'tx_index': 1,
            'pools': ['0xpool_a'],
            'net_profit_native': 3000,
            'profit_usd': 30.0
        },
        # Arb 4: touches unseen pool -> no trigger -> '>=2_or_UNKNOWN'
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
    assert m_k0['same_pool_first'] is False

    # Check k=1
    m_k1 = matched[1]
    assert m_k1['k'] == 1
    assert m_k1['trigger_block'] == 101
    assert m_k1['trigger_type'] == 'V3_SWAP'
    assert m_k1['same_pool_first'] is True

    # Check k>=2 (block 103 vs mutation in 100) -> strictly labeled '>=2_or_UNKNOWN'
    m_k3 = matched[2]
    assert m_k3['k'] == '>=2_or_UNKNOWN'
    assert m_k3['same_pool_first'] is True

    # Check out-of-range -> '>=2_or_UNKNOWN'
    m_un = matched[3]
    assert m_un['k'] == '>=2_or_UNKNOWN'
    assert m_un['trigger_hash'] == 'UNKNOWN_OUT_OF_RANGE'
    assert m_un['same_pool_first'] is True


def test_usd_pricing_from_sqrt_price_and_direct_usdg():
    """Verify ETH/USD price conversion from sqrtPriceX96 and USDG direct pricing."""
    # 1. sqrtPriceX96 conversion
    # When ETH = 2500 USD, sqrtPriceX96 in WETH/USDG (token0=WETH, token1=USDG)
    # price = (sqrtPrice / 2^96)^2 * 10^12 = 2500
    # sqrtPrice = sqrt(2500 / 1e12) * 2^96 = 50 / 1e6 * 2^96 = 5e-5 * 2^96
    sqrt_price = int((5e-5) * (2 ** 96))
    calculated_price = w.price_weth_usdg_from_sqrt_price(sqrt_price, w.WETH_ADDR, w.USDG_ADDR)
    assert calculated_price == pytest.approx(2500.0, rel=1e-3)

    # Inverted tokens (token0=USDG, token1=WETH)
    # price(USD per WETH) = (1 / P_raw) * 1e12 = 2500 => P_raw = 1e12 / 2500
    inv_sqrt = int((math.sqrt(1e12 / 2500.0)) * (2 ** 96))
    calculated_inv = w.price_weth_usdg_from_sqrt_price(inv_sqrt, w.USDG_ADDR, w.WETH_ADDR)
    assert calculated_inv == pytest.approx(2500.0, rel=1e-3)

    # 2. extract_arbitrage_txs with block price
    receipt = {
        'transactionHash': '0xeth_arb',
        'blockNumber': '0x10',
        'transactionIndex': '0x1',
        'status': '0x1',
        'gasUsed': '0x10000',
        'effectiveGasPrice': '0x10',
        'logs': [
            {'topics': [w.V2_SWAP], 'address': '0xpool1'},
            {'topics': [w.V3_SWAP], 'address': '0xpool2'}
        ]
    }
    tx = {'hash': '0xeth_arb', 'from': '0xbot', 'to': '0xrouter'}
    trace = {
        'txHash': '0xeth_arb',
        'result': {
            'type': 'CALL',
            'calls': [{'from': '0xpool2', 'to': '0xbot', 'value': hex(int(1e18))}]  # 1 ETH gross gain
        }
    }
    dataset = {
        'receipts': [receipt],
        'transactions': [tx],
        'traces': [trace],
        'prices': {},
        'token_decimals': {}
    }

    # Pass contemporaneous ETH price = 2500.0 USD
    arbs, audit = w.extract_arbitrage_txs(dataset, block_eth_prices={16: 2500.0})
    assert len(arbs) == 1
    # 1 ETH net profit * 2500 USD/ETH ~ $2500
    assert arbs[0]['profit_usd'] == pytest.approx(2500.0, rel=1e-2)
    assert audit['has_usd_price'] == 1


def test_pairwise_winability_three_cases():
    """Verify win rate computation for k=0 (loss), k>=2 (j=1 win), and k=1 (j=1 and p_s < q_o)."""
    arbs = [
        # o.k = 0 -> always lose
        {'tx_hash': '0x1', 'k': 0, 'tx_index': 10, 'net_profit_native': 100, 'profit_usd': 1.0, 'pools': [], 'same_pool_first': False, 'trigger_type': 'V2_SWAP'},
        # o.k >= 2 -> wins if probe j=1
        {'tx_hash': '0x2', 'k': '>=2_or_UNKNOWN', 'tx_index': 5, 'net_profit_native': 200, 'profit_usd': 2.0, 'pools': [], 'same_pool_first': True, 'trigger_type': 'V2_SWAP'},
        # o.k = 1, q_o = 4 -> wins if probe j=1 and probe tx_index < 4
        {'tx_hash': '0x4', 'k': 1, 'tx_index': 4, 'net_profit_native': 400, 'profit_usd': 4.0, 'pools': [], 'same_pool_first': True, 'trigger_type': 'V3_SWAP'},
    ]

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
    assert len(scored) == 3

    # 1. k = 0: win rate must be 0.0
    assert scored[0]['win_rates']['overall'] == 0.0

    # 2. k = '>=2_or_UNKNOWN': win rate = P(j=1) = 6/10 = 0.60
    assert scored[1]['win_rates']['overall'] == 0.60

    # 3. k = 1, q_o = 4:
    # probes with j=1 and tx_index < 4: indices 1, 2, 3 -> 3/10 = 0.30
    assert scored[2]['win_rates']['overall'] == 0.30


def test_quantiles_dollar_weighting_and_trimmed_profit():
    """Verify profit quantile splitting, dollar-weighted reachable share, and trimmed profit."""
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
            'wall_end_ns': 1_000_000_000_000 + 86_400 * 10**9  # 1 day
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

    reachable_share = metrics['reachable_share_dollar']
    assert isinstance(reachable_share, float)
    assert 0.0 < reachable_share < 1.0

    # Trimmed profit: trims top 1% (at least 1 row from 10) -> top is 100.0 -> sum 450.0
    assert metrics['trimmed_net']['trimmed_sum'] == 450.0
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
    for q_row in metrics['quantiles']:
        assert q_row['status'] == 'DEGENERATE'


def test_cli_pipeline_with_fake_probe(tmp_path):
    """Test full pipeline end-to-end using synthetic opponent fixtures and fake probe."""
    opp_dir = tmp_path / 'opponents'
    opp_dir.mkdir()
    probe_file = Path(__file__).resolve().parent / 'fixtures' / 'r046_probe_fake.jsonl'
    out_dir = tmp_path / 'out'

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
            {'txHash': '0xt2', 'result': {'type': 'CALL', 'calls': [{'from': '0xpool2', 'to': '0xbot', 'value': '0x1000'}]}}
        ],
        'prices': {},
        'token_decimals': {}
    }
    (opp_dir / 'actual-sample-normalized.json').write_text(json.dumps(opp_data))

    summary, audit, scored = w.run_pipeline(str(opp_dir), str(probe_file), str(out_dir))

    assert summary['n_total'] == 1
    assert scored[0]['k'] == 1
    assert (out_dir / 'summary.json').exists()
    assert (out_dir / 'summary_FAKE.json').exists()
    assert (out_dir / 'per_quantile.csv').exists()
    assert (out_dir / 'k_dist.csv').exists()
    assert (out_dir / 'arbs.csv').exists()
    assert (out_dir / 'opponents.json').exists()


def test_c2_sell_through_aggregator_is_not_arb():
    """c2 regression (tx 0xa557…): sender pays token A, receives USDG -> other asset not within dust -> rejected."""
    def tr(tok, src, dst, amt):
        return {'address': tok, 'topics': [w.TRANSFER, '0x' + '0' * 24 + src[2:], '0x' + '0' * 24 + dst[2:]], 'data': hex(amt)}
    A = '0x' + 'aa' * 20; bot = '0x' + 'b0' * 20; rt = '0x' + 'c0' * 20; p1 = '0x' + 'd1' * 20; p2 = '0x' + 'd2' * 20
    logs = [{'topics': [w.V3_SWAP], 'address': p1}, {'topics': [w.V3_SWAP], 'address': p2},
            tr(A, bot, p1, 2 * 10**24), tr(w.USDG_ADDR, p2, rt, 33614508897), tr(w.USDG_ADDR, rt, bot, 33614508897)]
    r = {'transactionHash': '0xsell', 'blockNumber': '0x10', 'transactionIndex': '0x0', 'status': '0x1',
         'gasUsed': '0x1', 'effectiveGasPrice': '0x1', 'logs': logs}
    ds = {'receipts': [r], 'transactions': [{'hash': '0xsell', 'from': bot, 'to': rt}], 'traces': [], 'prices': {}, 'token_decimals': {}}
    arbs, _ = w.extract_arbitrage_txs(ds)
    assert arbs == []
    # same tx where sender's token A is returned (closed loop) -> accepted with USDG start asset
    logs2 = logs + [tr(A, p2, bot, 2 * 10**24)]
    arbs2, _ = w.extract_arbitrage_txs(dict(ds, receipts=[dict(r, logs=logs2)]))
    assert len(arbs2) == 1 and arbs2[0]['start_asset'] == w.USDG_ADDR
