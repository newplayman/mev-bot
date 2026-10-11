#!/usr/bin/env python3
"""R-046 Winability Analysis Tool (Opponent Ranking x Probe Ranking).

Offline only; read-only; no network access.
Implements the 11:50Z criteria for RH first-come-first-served ordering:
- k=0 share (count and dollar-weighted)
- Win rate by profit quantile x trigger type
- Dollar-weighted reachable share
- Same-pool first rate
- Trimmed daily net profit and reachability assessment
"""

import argparse
import csv
import json
import math
import os
import sys
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

# Event topics
TRANSFER = '0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef'
V2_SWAP = '0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822'
V3_SWAP = '0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67'
V4_SWAP = '0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f'
DEPOSIT = '0xe1fffcc4923d04b559f4d29a8bfc6cda04eb5b0d3c460751c2402c5c5cc9109c'
WITHDRAW = '0x7fcf532c15f0a6db0bd6d0e038bea71d30d808c7d98cb3bf7268a95bf5081b65'
V3_MINT = '0x7a53080ba414158be7ec69b987b5fb7d07dee101fe85488f0853ae16239d0bde'
V3_BURN = '0x0c396cd989a39f4459b5fa1aed6a9a8dcdbc45908acfd67e028cd568da98982c'
V4_MODIFY = '0xf208f4912782fd25c7f114ca3723a2d5dd6f3bcc3ac8db5af63baa85f711d5ec'

SWAP_TOPICS = {V2_SWAP: 'V2_SWAP', V3_SWAP: 'V3_SWAP', V4_SWAP: 'V4_SWAP'}
LIQUIDITY_TOPICS = {V3_MINT: 'V3_MINT', V3_BURN: 'V3_BURN', V4_MODIFY: 'V4_MODIFY'}
STATE_MUTATION_TOPICS = {**SWAP_TOPICS, **LIQUIDITY_TOPICS}

ZERO_ADDR = '0x' + '0' * 40
MIN_SAMPLE_N = 5


def hx(v):
    if v is None:
        return None
    if isinstance(v, int):
        return v
    if not isinstance(v, str) or not v:
        raise ValueError(f'missing integer: {v}')
    return int(v, 16) if v.startswith('0x') else int(v)


def quantile(xs, p):
    if not xs:
        return None
    z = sorted(xs)
    if len(z) == 1:
        return float(z[0])
    x = (len(z) - 1) * p
    i = math.floor(x)
    j = math.ceil(x)
    return float(z[i] + (z[j] - z[i]) * (x - i))


def load_opponents_data(opponents_dir):
    """Load normalized blocks, receipts, traces, transactions from opponent data directory."""
    opp_path = Path(opponents_dir)
    target_json = None
    if opp_path.is_file():
        target_json = opp_path
    else:
        # Check priority files
        for fname in ('actual-sample-normalized.json', 'normalized.json', 'actual-sample-bundle.json'):
            candidate = opp_path / fname
            if candidate.exists():
                target_json = candidate
                break
        if not target_json:
            for p in opp_path.glob('*.json'):
                if 'rank' not in p.name and 'analysis' not in p.name:
                    target_json = p
                    break

    if not target_json or not target_json.exists():
        raise FileNotFoundError(f"No valid opponent dataset found in {opponents_dir}")

    with open(target_json, 'r', encoding='utf-8') as f:
        data = json.load(f)

    # If wrapped under context or root
    blocks = data.get('blocks', [])
    transactions = data.get('transactions', [])
    receipts = data.get('receipts', [])
    traces = data.get('traces', [])
    pools = data.get('pools', [])
    prices = data.get('prices', {})
    token_decimals = data.get('token_decimals', {})

    return {
        'source_file': str(target_json),
        'blocks': blocks,
        'transactions': transactions,
        'receipts': receipts,
        'traces': traces,
        'pools': pools,
        'prices': prices,
        'token_decimals': token_decimals,
        'source_manifest': data.get('run_manifest')
    }


def identify_state_mutations(receipts):
    """Map of (block_number, tx_index) -> list of state mutations (pools touched)."""
    # Returns list of dicts: {'block_number', 'tx_index', 'tx_hash', 'pools', 'types'}
    mutations = []
    for r in receipts:
        bn = hx(r.get('blockNumber'))
        idx = hx(r.get('transactionIndex'))
        th = str(r.get('transactionHash', '')).lower()
        if bn is None or idx is None:
            continue

        pools_touched = set()
        types = set()
        for log in r.get('logs', []):
            topics = log.get('topics') or []
            if not topics:
                continue
            sig = str(topics[0]).lower()
            if sig in STATE_MUTATION_TOPICS:
                emitter = str(log.get('address', '')).lower()
                pools_touched.add(emitter)
                types.add(STATE_MUTATION_TOPICS[sig])

        if pools_touched:
            mutations.append({
                'block_number': bn,
                'tx_index': idx,
                'tx_hash': th,
                'pools': pools_touched,
                'types': list(types)
            })

    mutations.sort(key=lambda m: (m['block_number'], m['tx_index']))
    return mutations


def extract_arbitrage_txs(dataset):
    """Extract atomic arbitrage transactions matching the 08:48Z criteria."""
    receipts = dataset['receipts']
    txs = {str(t.get('hash', '')).lower(): t for t in dataset['transactions']}
    traces = {str(t.get('txHash', '')).lower(): t for t in dataset['traces']}
    prices = dataset['prices']
    token_decimals = dataset['token_decimals']

    arbs = []
    field_audit = {
        'total_txs': len(receipts),
        'has_block': 0,
        'has_index': 0,
        'has_receipt': 0,
        'has_trace': 0,
        'has_l1_fee': 0,
        'has_gas_used': 0,
        'has_usd_price': 0,
        'arb_classified': 0
    }

    for r in receipts:
        th = str(r.get('transactionHash', '')).lower()
        bn = hx(r.get('blockNumber'))
        idx = hx(r.get('transactionIndex'))

        if bn is not None:
            field_audit['has_block'] += 1
        if idx is not None:
            field_audit['has_index'] += 1
        field_audit['has_receipt'] += 1

        t = traces.get(th)
        if t is not None:
            field_audit['has_trace'] += 1

        tx = txs.get(th, {})
        sender = str(tx.get('from', r.get('from', ''))).lower()
        to_addr = str(tx.get('to', r.get('to', ''))).lower()

        gas_used = hx(r.get('gasUsed'))
        gas_price = hx(r.get('effectiveGasPrice'))
        if gas_used is not None and gas_price is not None:
            field_audit['has_gas_used'] += 1
        l1_fee = hx(r.get('l1Fee'))
        if l1_fee is not None:
            field_audit['has_l1_fee'] += 1

        gas_cost = (gas_used * gas_price) if (gas_used is not None and gas_price is not None) else None

        swaps = []
        liq_events = []
        zero_mint = False
        token_flows = defaultdict(int)

        for log in r.get('logs', []):
            topics = log.get('topics') or []
            if not topics:
                continue
            sig = str(topics[0]).lower()
            emitter = str(log.get('address', '')).lower()

            if sig in SWAP_TOPICS:
                swaps.append((SWAP_TOPICS[sig], emitter, log))
            elif sig in LIQUIDITY_TOPICS:
                liq_events.append((LIQUIDITY_TOPICS[sig], emitter))
            elif sig == TRANSFER and len(topics) == 3:
                src = '0x' + topics[1][-40:].lower()
                dst = '0x' + topics[2][-40:].lower()
                try:
                    data_hex = log.get('data', '0x0')
                    amt = int(data_hex, 16) if data_hex.startswith('0x') else int(data_hex)
                except Exception:
                    amt = 0
                token_flows[(emitter, src)] -= amt
                token_flows[(emitter, dst)] += amt

                # Check mint from zero address (non-WETH deposit)
                if src == ZERO_ADDR and dst in (sender, to_addr):
                    # Check if emitter is WETH
                    zero_mint = True

        # Check native flows from trace
        native_flows = defaultdict(int)
        def walk_calls(node):
            if not isinstance(node, dict):
                return
            val_hex = node.get('value', '0x0')
            try:
                v = int(val_hex, 16) if str(val_hex).startswith('0x') else int(val_hex)
            except Exception:
                v = 0
            if v > 0 and node.get('from') and node.get('to'):
                f_a = str(node['from']).lower()
                t_a = str(node['to']).lower()
                native_flows[f_a] -= v
                native_flows[t_a] += v
            for c in node.get('calls', []) or []:
                walk_calls(c)

        if t and t.get('result'):
            walk_calls(t['result'])

        # Atomic arbitrage criteria:
        # 1. >= 2 identified Swaps
        # 2. No Mint/Burn/Collect/ModifyLiquidity
        # 3. No zero-address mint (unless WETH Deposit)
        # 4. Status = success (receipt status == 1)
        is_success = hx(r.get('status')) == 1
        is_arb = (len(swaps) >= 2) and (len(liq_events) == 0) and (not zero_mint) and is_success

        if is_arb:
            field_audit['arb_classified'] += 1
            pools_touched = [emitter for _, emitter, _ in swaps]
            distinct_pools = sorted(set(pools_touched))

            # Profit calculation:
            # Check participant net balance changes (sender or to_addr)
            # An arbitrageur typically extracts profit to sender EOA or retains in executor contract
            token_net_sender = defaultdict(int)
            token_net_to = defaultdict(int)
            for (tok, who), amt in token_flows.items():
                if who == sender:
                    token_net_sender[tok] += amt
                if who == to_addr:
                    token_net_to[tok] += amt

            native_sender = native_flows.get(sender, 0)
            native_to = native_flows.get(to_addr, 0)

            # Choose the primary beneficiary: sender preferred if positive, else to_addr or combined positive
            start_asset = None
            start_gain = 0

            # 1. Check sender native
            if native_sender > 0:
                start_asset = 'native'
                start_gain = native_sender
            elif (native_sender + native_to) > 0:
                start_asset = 'native'
                start_gain = native_sender + native_to
            else:
                # Check tokens
                for tok, amt in token_net_sender.items():
                    if amt > 0 and amt > start_gain:
                        start_asset = tok
                        start_gain = amt
                if not start_asset:
                    for tok, amt in token_net_to.items():
                        if amt > 0 and amt > start_gain:
                            start_asset = tok
                            start_gain = amt

            # Net profit (gross - gas)
            net_profit_native = start_gain - (gas_cost or 0) if start_asset == 'native' else start_gain

            # USD evaluation if available
            profit_usd = None
            if start_asset in prices and prices[start_asset].get('usd'):
                try:
                    price_usd = Decimal(str(prices[start_asset]['usd']))
                    dec = int(token_decimals.get(start_asset, 18))
                    profit_usd = float(Decimal(net_profit_native) * price_usd / (Decimal(10) ** dec))
                    field_audit['has_usd_price'] += 1
                except Exception:
                    profit_usd = None

            arbs.append({
                'tx_hash': th,
                'block_number': bn,
                'tx_index': idx,
                'from': sender,
                'to': to_addr,
                'swaps_count': len(swaps),
                'pools': distinct_pools,
                'gas_used': gas_used,
                'gas_cost': gas_cost,
                'l1_fee': l1_fee,
                'start_asset': start_asset,
                'start_gain': start_gain,
                'net_profit_native': net_profit_native,
                'profit_usd': profit_usd
            })

    # Sort arbs by blockNumber, txIndex
    arbs.sort(key=lambda a: (a['block_number'], a['tx_index']))
    return arbs, field_audit


def match_triggers(arbs, state_mutations):
    """Find the nearest prior state-mutating transaction for each arb and compute k."""
    # Mut map by block for fast lookup
    # Global ordered mutations
    results = []

    for arb in arbs:
        arb_pools = set(arb['pools'])
        arb_bn = arb['block_number']
        arb_idx = arb['tx_index']
        arb_hash = arb['tx_hash']

        # Find nearest preceding mutation touching any pool in arb_pools
        # Scan backward from mutations before (arb_bn, arb_idx)
        nearest_mut = None
        for m in reversed(state_mutations):
            if (m['block_number'] < arb_bn) or (m['block_number'] == arb_bn and m['tx_index'] < arb_idx):
                # Ensure it's not the arb itself
                if m['tx_hash'] != arb_hash and (m['pools'] & arb_pools):
                    nearest_mut = m
                    break

        if nearest_mut is not None:
            trig_bn = nearest_mut['block_number']
            trig_idx = nearest_mut['tx_index']
            trig_hash = nearest_mut['tx_hash']
            k = arb_bn - trig_bn
            trig_types = nearest_mut['types']
            trig_type = trig_types[0] if trig_types else 'UNKNOWN'
        else:
            trig_bn = None
            trig_idx = None
            trig_hash = 'UNKNOWN_OUT_OF_RANGE'
            k = '>=2_or_UNKNOWN'
            trig_type = 'UNKNOWN_OUT_OF_RANGE'

        # Same pool first rate check:
        # In the same block arb_bn, did any tx before arb_idx touch these pools?
        same_block_prior = any(
            m['block_number'] == arb_bn and m['tx_index'] < arb_idx and (m['pools'] & arb_pools) and m['tx_hash'] != arb_hash
            for m in state_mutations
        )
        same_pool_first = not same_block_prior

        results.append({
            **arb,
            'trigger_block': trig_bn,
            'trigger_index': trig_idx,
            'trigger_hash': trig_hash,
            'trigger_type': trig_type,
            'k': k,
            'same_pool_first': same_pool_first
        })

    return results


def load_probes(probes_file):
    """Load probe distribution from JSONL."""
    if not probes_file or not Path(probes_file).exists():
        return None

    probes = []
    with open(probes_file, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            entry = json.loads(line)
            # Schema: channel, group, trigger_block, landed_block, tx_index, tx_hash, send_mono_ns, status
            trig_b = hx(entry.get('trigger_block'))
            land_b = hx(entry.get('landed_block'))
            p_idx = hx(entry.get('tx_index'))
            if land_b is not None and trig_b is not None:
                j = land_b - trig_b
            else:
                j = 999  # Failed / not landed
            probes.append({
                'channel': entry.get('channel', 'official'),
                'group': entry.get('group', 'A0'),
                'trigger_block': trig_b,
                'landed_block': land_b,
                'j': j,
                'tx_index': p_idx,
                'tx_hash': entry.get('tx_hash', ''),
                'status': entry.get('status', 'SUCCESS')
            })
    return probes


def compute_winability(arbs_with_k, probes):
    """Compute winability for each opponent arb against probe distributions."""
    # Probe distributions by (channel, group) and overall
    strata = defaultdict(list)
    if probes:
        for pb in probes:
            key = f"{pb['channel']}_{pb['group']}"
            strata[key].append(pb)
            strata['overall'].append(pb)

    scored_arbs = []
    for arb in arbs_with_k:
        k = arb['k']
        q_o = arb['tx_index']
        win_rates = {}

        if not probes:
            # Without probes, win rates are unknown
            win_rates = {'overall': 'UNKNOWN'}
        else:
            for s_name, s_probes in strata.items():
                n_s = len(s_probes)
                if n_s == 0:
                    win_rates[s_name] = 0.0
                    continue

                if k == 0:
                    # k = 0: opponent lands in block N, our probe earliest in N+1 -> guaranteed lose
                    p_win = 0.0
                elif k == '>=2_or_UNKNOWN' or (isinstance(k, int) and k >= 2):
                    # k >= 2: we win if probe lands in N+1 (j = 1); probe j >= 2 is loss
                    wins = sum(1 for pb in s_probes if pb['j'] == 1)
                    p_win = wins / n_s
                elif k == 1:
                    # k = 1: P(win) = P(j = 1 and p_s < q_o)
                    wins = sum(1 for pb in s_probes if pb['j'] == 1 and pb['tx_index'] is not None and pb['tx_index'] < q_o)
                    p_win = wins / n_s
                else:
                    p_win = 0.0

                win_rates[s_name] = round(p_win, 4)

        scored_arbs.append({
            **arb,
            'win_rates': win_rates
        })

    return scored_arbs, strata


def aggregate_metrics(scored_arbs, strata, dataset=None):
    """Compute k=0 shares, quantiles, dollar-weighted reachable share, trimmed daily profit."""
    n_total = len(scored_arbs)
    if n_total == 0:
        return {
            'status': 'DEGENERATE',
            'n_total': 0,
            'reason': 'NO_OPPONENT_ARBS_FOUND'
        }

    # 1. k distribution
    k_counts = defaultdict(int)
    k_profit = defaultdict(float)
    k_profit_usd = defaultdict(float)

    total_profit_native = sum(a['net_profit_native'] for a in scored_arbs)
    has_usd = any(a['profit_usd'] is not None for a in scored_arbs)
    total_profit_usd = sum(a['profit_usd'] for a in scored_arbs if a['profit_usd'] is not None) if has_usd else None

    for a in scored_arbs:
        k_str = str(a['k'])
        k_counts[k_str] += 1
        k_profit[k_str] += a['net_profit_native']
        if a['profit_usd'] is not None:
            k_profit_usd[k_str] += a['profit_usd']

    k0_n = k_counts.get('0', 0)
    k0_share_count = k0_n / n_total

    if has_usd and total_profit_usd and total_profit_usd > 0:
        k0_share_dollar = k_profit_usd.get('0', 0.0) / total_profit_usd
    elif total_profit_native > 0:
        k0_share_dollar = k_profit.get('0', 0.0) / total_profit_native
    else:
        k0_share_dollar = 0.0

    # 2. Same pool first rate
    first_n = sum(1 for a in scored_arbs if a['same_pool_first'])
    same_pool_first_rate = first_n / n_total

    # 3. Profit quantiles
    # Use USD if available, else native profit
    profit_metric = 'usd' if has_usd else 'native'
    profits = [a['profit_usd'] if has_usd else a['net_profit_native'] for a in scored_arbs]

    is_degenerate = n_total < MIN_SAMPLE_N
    status = 'DEGENERATE' if is_degenerate else 'MEASURED'

    p50 = quantile(profits, 0.50)
    p90 = quantile(profits, 0.90)
    p99 = quantile(profits, 0.99)

    quantile_rows = []
    bucket_defs = [
        ('<p50', lambda val: val < p50 if p50 is not None else True),
        ('p50-p90', lambda val: (p50 <= val < p90) if (p50 is not None and p90 is not None) else False),
        ('p90-p99', lambda val: (p90 <= val < p99) if (p90 is not None and p99 is not None) else False),
        ('>=p99', lambda val: val >= p99 if p99 is not None else False),
    ]

    total_reachable_amount = 0.0
    total_amount = sum(profits)

    for b_label, b_cond in bucket_defs:
        b_arbs = [a for a in scored_arbs if b_cond(a['profit_usd'] if has_usd else a['net_profit_native'])]
        b_n = len(b_arbs)
        b_amount = sum((a['profit_usd'] if has_usd else a['net_profit_native']) for a in b_arbs)

        # Average win rate in this quantile
        overall_wins = [a['win_rates'].get('overall') for a in b_arbs if isinstance(a['win_rates'].get('overall'), (int, float))]
        avg_win_rate = (sum(overall_wins) / len(overall_wins)) if overall_wins else ('UNKNOWN' if not overall_wins else 0.0)

        # Reachable amount
        if isinstance(avg_win_rate, (int, float)):
            reachable_amount = b_amount * avg_win_rate
            total_reachable_amount += reachable_amount
        else:
            reachable_amount = 'UNKNOWN'

        # Trigger types breakdown
        trig_types = defaultdict(int)
        for a in b_arbs:
            trig_types[a['trigger_type']] += 1

        quantile_rows.append({
            'quantile': b_label,
            'n': b_n,
            'amount_total': b_amount,
            'amount_unit': 'USD' if has_usd else 'native_wei',
            'win_rate_overall': avg_win_rate,
            'reachable_amount': reachable_amount,
            'trigger_types': dict(trig_types),
            'status': 'DEGENERATE' if (is_degenerate or b_n < MIN_SAMPLE_N) else 'MEASURED'
        })

    # Dollar-weighted reachable share
    if isinstance(total_reachable_amount, (int, float)) and total_amount > 0:
        reachable_share = total_reachable_amount / total_amount
    else:
        reachable_share = 'UNKNOWN'

    # 4. Trimmed profit and reachable daily profit
    # Trim top 1% (or at least top 1 row if n >= 5)
    sorted_profits = sorted(profits)
    trim_count = max(1, math.ceil(len(sorted_profits) * 0.01)) if len(sorted_profits) >= MIN_SAMPLE_N else 0
    trimmed_sample = sorted_profits[:-trim_count] if trim_count > 0 else sorted_profits
    trimmed_sum = sum(trimmed_sample)

    # Note on daily conversion:
    # If the observation window span in seconds is known from feed/manifest, convert to daily.
    # Otherwise record as UNKNOWN / per-sample window.
    daily_factor = None
    manifest = (dataset.get('source_manifest') if dataset else {}) or {}
    if manifest.get('wall_start_ns') and manifest.get('wall_end_ns'):
        span_s = (manifest['wall_end_ns'] - manifest['wall_start_ns']) / 1e9
        if span_s > 0:
            daily_factor = 86400.0 / span_s

    if daily_factor and has_usd:
        trimmed_daily_net = trimmed_sum * daily_factor
        reachable_daily_net = trimmed_daily_net * reachable_share if isinstance(reachable_share, (int, float)) else 'UNKNOWN'
    else:
        trimmed_daily_net = 'UNKNOWN'
        reachable_daily_net = 'UNKNOWN'

    # Speed competitive assessment:
    # reachable_daily_net >= 50 AND k=0 share < 30% -> speed competitive
    if isinstance(reachable_daily_net, (int, float)) and isinstance(k0_share_count, (int, float)):
        is_speed_competitive = (reachable_daily_net >= 50.0) and (k0_share_count < 0.30)
    else:
        is_speed_competitive = 'UNKNOWN'

    return {
        'status': status,
        'n_total': n_total,
        'k_distribution': {
            k: {
                'count': cnt,
                'count_share': round(cnt / n_total, 4),
                'profit_native': k_profit[k],
                'profit_usd': k_profit_usd.get(k) if has_usd else None
            }
            for k, cnt in sorted(k_counts.items())
        },
        'k0_share': {
            'count_share': round(k0_share_count, 4),
            'dollar_share': round(k0_share_dollar, 4) if isinstance(k0_share_dollar, float) else k0_share_dollar,
            'unit': 'USD' if has_usd else 'native_asset'
        },
        'same_pool_first_rate': {
            'rate': round(same_pool_first_rate, 4),
            'n_first': first_n,
            'n_total': n_total,
            'status': status
        },
        'quantiles': quantile_rows,
        'reachable_share_dollar': round(reachable_share, 4) if isinstance(reachable_share, (int, float)) else reachable_share,
        'trimmed_net': {
            'trimmed_sum': trimmed_sum,
            'trimmed_daily_net': trimmed_daily_net,
            'reachable_daily_net': reachable_daily_net,
            'currency': 'USD' if has_usd else 'native_wei',
            'daily_factor_available': daily_factor is not None
        },
        'speed_competitive_verdict': {
            'is_speed_competitive': is_speed_competitive,
            'criteria': 'reachable_daily_net >= $50 AND k0_share < 0.30',
            'secondary_indicator_same_pool_first_rate_target': 0.60,
            'observed_same_pool_first_rate': round(same_pool_first_rate, 4)
        }
    }


def output_results(summary_data, scored_arbs, field_audit, out_dir, is_fake_probe=False):
    """Write summary.json, per_quantile.csv, k_dist.csv, and opponents.json."""
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    summary_payload = {
        'tool': 'tools/r046_winability.py',
        'is_fake_probe': is_fake_probe,
        'field_audit': field_audit,
        'summary': summary_data
    }

    # 1. summary.json
    fname_summary = 'summary_FAKE.json' if is_fake_probe else 'summary.json'
    (out_path / fname_summary).write_text(json.dumps(summary_payload, indent=2, sort_keys=True) + '\n')
    if is_fake_probe:
        # Also maintain standard name
        (out_path / 'summary.json').write_text(json.dumps(summary_payload, indent=2, sort_keys=True) + '\n')

    # 2. per_quantile.csv
    fname_quantile = 'per_quantile_FAKE.csv' if is_fake_probe else 'per_quantile.csv'
    with open(out_path / fname_quantile, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(['quantile', 'n', 'amount_total', 'amount_unit', 'win_rate_overall', 'reachable_amount', 'status'])
        for q in summary_data.get('quantiles', []):
            writer.writerow([
                q['quantile'],
                q['n'],
                q['amount_total'],
                q['amount_unit'],
                q['win_rate_overall'],
                q['reachable_amount'],
                q['status']
            ])
    if is_fake_probe:
        import shutil
        shutil.copyfile(out_path / fname_quantile, out_path / 'per_quantile.csv')

    # 3. k_dist.csv
    fname_k = 'k_dist_FAKE.csv' if is_fake_probe else 'k_dist.csv'
    with open(out_path / fname_k, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(['k', 'count', 'count_share', 'profit_native', 'profit_usd'])
        for k, info in summary_data.get('k_distribution', {}).items():
            writer.writerow([k, info['count'], info['count_share'], info['profit_native'], info['profit_usd']])
    if is_fake_probe:
        shutil.copyfile(out_path / fname_k, out_path / 'k_dist.csv')

    # 4. opponents.json
    (out_path / 'opponents.json').write_text(json.dumps(scored_arbs, indent=2, sort_keys=True) + '\n')


def run_pipeline(opponents_dir, probes_file, out_dir):
    """Main execution pipeline."""
    # 1. Load opponent data
    dataset = load_opponents_data(opponents_dir)

    # 2. Identify state mutations (trigger candidates)
    mutations = identify_state_mutations(dataset['receipts'])

    # 3. Extract atomic arbitrage transactions
    arbs, field_audit = extract_arbitrage_txs(dataset)

    # 4. Match nearest trigger and compute k and same_pool_first
    arbs_with_k = match_triggers(arbs, mutations)

    # 5. Load probes (if provided)
    probes = load_probes(probes_file) if probes_file else None
    is_fake = False
    if probes_file:
        is_fake = ('fake' in str(probes_file).lower())

    # 6. Compute winability
    scored_arbs, strata = compute_winability(arbs_with_k, probes)

    # 7. Aggregate metrics
    summary = aggregate_metrics(scored_arbs, strata, dataset)

    # 8. Output deliverables
    output_results(summary, scored_arbs, field_audit, out_dir, is_fake_probe=is_fake)

    return summary, field_audit, scored_arbs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--opponents', required=True, help='Path to opponent dataset directory')
    parser.add_argument('--probes', default=None, help='Path to probes JSONL (optional for opponent-only)')
    parser.add_argument('--out', required=True, help='Output directory')
    args = parser.parse_args()

    summary, audit, scored = run_pipeline(args.opponents, args.probes, args.out)

    print(json.dumps({
        'status': summary.get('status'),
        'n_total': summary.get('n_total'),
        'k0_count_share': summary.get('k0_share', {}).get('count_share'),
        'k0_dollar_share': summary.get('k0_share', {}).get('dollar_share'),
        'same_pool_first_rate': summary.get('same_pool_first_rate', {}).get('rate'),
        'reachable_share_dollar': summary.get('reachable_share_dollar'),
        'trimmed_daily_net': summary.get('trimmed_net', {}).get('trimmed_daily_net'),
        'speed_verdict': summary.get('speed_competitive_verdict', {}).get('is_speed_competitive')
    }, indent=2))


if __name__ == '__main__':
    main()
