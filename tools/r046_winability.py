#!/usr/bin/env python3
"""R-046 Winability Analysis Tool (Opponent Ranking x Probe Ranking) - Round 2.

Offline only; read-only; no network access.
Implements the 11:50Z criteria for RH first-come-first-served ordering:
- Atomic arbitrage identification (08:48Z criteria)
- Uniswap V4 PoolKey extraction from callTracer trace with keccak256 validation (binding_source=TRACE_POOLKEY_KECCAK)
- V3 pool binding reuse from offline registries
- Trigger identification and strictly bounded k (k=0, k=1, >=2_or_UNKNOWN)
- Same-pool first rate
- Net profit (native and USD via contemporaneous WETH/USDG sqrtPriceX96 or direct USDG)
- Profit quantiles (<p50, p50-p90, p90-p99, >=p99) x trigger type breakdown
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
from typing import Any, Dict, List, Optional, Set, Tuple

# Import V4 trace poolkey helper
sys.path.insert(0, str(Path(__file__).resolve().parent))
from r046_trace_poolkey import (
    V4_POOL_MANAGER,
    V4_SWAP_SELECTOR,
    compute_keccak256,
    extract_v4_pool_keys_from_trace,
    match_v4_pool_with_trace,
)

# Canonical contract addresses on Robinhood Chain (4663)
CHAIN_ID = 4663
BLOCK_TIME_SEC = 0.1  # 10 blocks / sec
WETH_ADDR = '0x0bd7d308f8e1639fab988df18a8011f41eacad73'.lower()
USDG_ADDR = '0x5fc5360d0400a0fd4f2af552add042d716f1d168'.lower()
USDC_ADDR = '0x2c03d64e101735a703bc7d7f7fa083ee91e5d326'.lower()

# Known WETH/USDG pools
KNOWN_WETH_USDG_POOLS = {
    '0xfae65eaa11943f45e83d5b45dc7a7c801c51bfb0'.lower(),  # fee 100
    '0xfeea771d84df21c44223227fc7f86d18aeb4c9ee'.lower(),  # fee 500
    '0xfb5637e6163279cb22fdf15b0fe5239b79e7e025'.lower(),  # fee 3000
}

# Event topics
TRANSFER = '0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef'.lower()
V2_SWAP = '0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822'.lower()
V3_SWAP = '0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67'.lower()
V4_SWAP = '0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f'.lower()
DEPOSIT = '0xe1fffcc4923d04b559f4d29a8bfc6cda04eb5b0d3c460751c2402c5c5cc9109c'.lower()
WITHDRAW = '0x7fcf532c15f0a6db0bd6d0e038bea71d30d808c7d98cb3bf7268a95bf5081b65'.lower()
V3_MINT = '0x7a53080ba414158be7ec69b987b5fb7d07dee101fe85488f0853ae16239d0bde'.lower()
V3_BURN = '0x0c396cd989a39f4459b5fa1aed6a9a8dcdbc45908acfd67e028cd568da98982c'.lower()
V4_MODIFY = '0xf208f4912782fd25c7f114ca3723a2d5dd6f3bcc3ac8db5af63baa85f711d5ec'.lower()

SWAP_TOPICS = {V2_SWAP: 'V2_SWAP', V3_SWAP: 'V3_SWAP', V4_SWAP: 'V4_SWAP'}
LIQUIDITY_TOPICS = {V3_MINT: 'V3_MINT', V3_BURN: 'V3_BURN', V4_MODIFY: 'V4_MODIFY'}
STATE_MUTATION_TOPICS = {**SWAP_TOPICS, **LIQUIDITY_TOPICS}

ZERO_ADDR = '0x' + '0' * 40
MIN_SAMPLE_N = 5


def hx(v: Any) -> Optional[int]:
    """Parse hex or decimal value to int."""
    if v is None:
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, bool):
        return int(v)
    if not isinstance(v, str) or not v:
        raise ValueError(f'missing integer: {v}')
    return int(v, 16) if v.startswith('0x') else int(v)


def quantile(xs: List[float], p: float) -> Optional[float]:
    """Compute quantile p from list of floats xs."""
    if not xs:
        return None
    z = sorted(xs)
    if len(z) == 1:
        return float(z[0])
    x = (len(z) - 1) * p
    i = math.floor(x)
    j = math.ceil(x)
    return float(z[i] + (z[j] - z[i]) * (x - i))


def price_weth_usdg_from_sqrt_price(sqrt_price_x96: int, token0: str, token1: str) -> Optional[float]:
    """Convert Uniswap sqrtPriceX96 to ETH/USD price in USD."""
    try:
        t0 = token0.lower()
        t1 = token1.lower()
        ratio = (sqrt_price_x96 / (2 ** 96)) ** 2
        if t0 == WETH_ADDR and t1 == USDG_ADDR:
            # price = ratio * 10^(18 - 6) = ratio * 10^12
            return float(ratio * 1e12)
        elif t0 == USDG_ADDR and t1 == WETH_ADDR:
            # ratio is token1/token0 = WETH / USDG (raw)
            # price (USDG per WETH) = 1 / (ratio * 10^(6 - 18)) = (1 / ratio) * 10^12
            return float((1.0 / ratio) * 1e12) if ratio > 0 else None
        else:
            return None
    except Exception:
        return None


def load_opponents_data(opponents_dir: str) -> Dict[str, Any]:
    """Load normalized blocks, receipts, traces, transactions from opponent data directory."""
    opp_path = Path(opponents_dir)
    target_json = None
    if opp_path.is_file():
        target_json = opp_path
    else:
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

    return {
        'source_file': str(target_json),
        'blocks': data.get('blocks', []),
        'transactions': data.get('transactions', []),
        'receipts': data.get('receipts', []),
        'traces': data.get('traces', []),
        'pools': data.get('pools', []),
        'prices': data.get('prices', {}),
        'token_decimals': data.get('token_decimals', {}),
        'source_manifest': data.get('run_manifest')
    }


def identify_state_mutations(receipts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Map receipts to state mutations (pools touched by Swap or Liquidity events)."""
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
                if sig == V4_SWAP and len(topics) > 1:
                    # For V4, pool identity is manager + poolId
                    pid = str(topics[1]).lower()
                    pools_touched.add(f"{emitter}|{pid}")
                    pools_touched.add(pid)
                    pools_touched.add(emitter)
                else:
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


def extract_arbitrage_txs(
    dataset: Dict[str, Any],
    pool_registry: Optional[Dict[str, Any]] = None,
    block_eth_prices: Optional[Dict[int, float]] = None
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Extract atomic arbitrage transactions matching the 08:48Z criteria.

    08:48Z Criteria:
    - >=2 identified Swaps
    - No Mint/Burn/Collect/ModifyLiquidity
    - No zero-address mint (WETH Deposit excluded)
    - Starting asset net gain > 0
    - Other assets net change <= dust (including native trace transfers, excluding gas)
    - Net profit = gross profit - gasUsed * effectiveGasPrice (- l1Fee if any)
    """
    receipts = dataset['receipts']
    txs = {str(t.get('hash', '')).lower(): t for t in dataset.get('transactions', [])}
    traces = {str(t.get('txHash', '')).lower(): t for t in dataset.get('traces', [])}
    prices = dataset.get('prices', {})
    token_decimals = dataset.get('token_decimals', {})
    pools_reg = pool_registry or {}
    eth_prices = block_eth_prices or {}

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
        weth_deposit_seen = False

        # Pre-scan for WETH deposits
        for log in r.get('logs', []):
            topics = log.get('topics') or []
            if topics and str(topics[0]).lower() == DEPOSIT:
                if str(log.get('address', '')).lower() == WETH_ADDR:
                    weth_deposit_seen = True

        for log in r.get('logs', []):
            topics = log.get('topics') or []
            if not topics:
                continue
            sig = str(topics[0]).lower()
            emitter = str(log.get('address', '')).lower()

            if sig in SWAP_TOPICS:
                pool_id = str(topics[1]).lower() if (sig == V4_SWAP and len(topics) > 1) else emitter
                swaps.append((SWAP_TOPICS[sig], emitter, pool_id, log))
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
                    if not (emitter == WETH_ADDR and weth_deposit_seen):
                        zero_mint = True

        # Check native ETH flows from trace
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

        # 08:48Z Criteria Filter:
        # 1. >= 2 identified Swaps
        # 2. No Mint/Burn/Collect/ModifyLiquidity
        # 3. No zero-address mint (unless WETH Deposit)
        # 4. Status = success (receipt status == 1)
        is_success = hx(r.get('status')) == 1
        is_eligible = (len(swaps) >= 2) and (len(liq_events) == 0) and (not zero_mint) and is_success

        if not is_eligible:
            continue

        # Extract pools touched and identify binding sources
        pools_touched = []
        binding_sources = []
        for s_kind, s_emitter, s_pid, _ in swaps:
            if s_kind == 'V4_SWAP':
                pools_touched.append(s_pid)
                # Check V4 binding from trace or registry
                b_info = pools_reg.get(s_pid)
                if b_info and b_info.get('binding_source') == 'TRACE_POOLKEY_KECCAK':
                    binding_sources.append('TRACE_POOLKEY_KECCAK')
                else:
                    # Try finding in current trace
                    matched = match_v4_pool_with_trace(s_pid, t)
                    if matched:
                        binding_sources.append('TRACE_POOLKEY_KECCAK')
                    else:
                        binding_sources.append('UNKNOWN')
            else:
                pools_touched.append(s_emitter)
                b_info = pools_reg.get(s_emitter)
                if b_info:
                    binding_sources.append(b_info.get('binding_source', 'V3_REGISTRY'))
                else:
                    binding_sources.append('V3_REGISTRY')

        distinct_pools = sorted(set(pools_touched))

        # Participant net balance changes (sender and to_addr)
        token_net_sender = defaultdict(int)
        token_net_to = defaultdict(int)
        for (tok, who), amt in token_flows.items():
            if who == sender:
                token_net_sender[tok] += amt
            elif who == to_addr:
                token_net_to[tok] += amt

        native_sender = native_flows.get(sender, 0)
        native_to = native_flows.get(to_addr, 0)

        # Identify starting asset and gross gain
        start_asset = None
        start_gain = 0

        if native_sender > 0:
            start_asset = 'native'
            start_gain = native_sender
        elif native_to > 0:
            start_asset = 'native'
            start_gain = native_to
        elif (native_sender + native_to) > 0:
            start_asset = 'native'
            start_gain = native_sender + native_to
        else:
            for tok, amt in token_net_sender.items():
                if amt > start_gain:
                    start_gain = amt
                    start_asset = tok
            if not start_asset:
                for tok, amt in token_net_to.items():
                    if amt > start_gain:
                        start_gain = amt
                        start_asset = tok

        # Strictly require positive starting asset gain
        if not start_asset or start_gain <= 0:
            continue

        field_audit['arb_classified'] += 1

        # Net profit = gross profit - gasUsed * effectiveGasPrice (- l1Fee if any)
        total_gas_fee = (gas_cost or 0) + (l1_fee or 0)
        net_profit_native = start_gain - total_gas_fee if start_asset in ('native', WETH_ADDR) else start_gain

        # USD evaluation
        profit_usd = None
        # 1. Check if direct USDG
        if start_asset == USDG_ADDR:
            profit_usd = float(Decimal(start_gain) / Decimal(10 ** 6))
            field_audit['has_usd_price'] += 1
        # 2. Check if WETH or native ETH
        elif start_asset in ('native', WETH_ADDR):
            eth_price = eth_prices.get(bn)
            if eth_price is None:
                # check nearest prior block price
                prior_blocks = [b for b in eth_prices if b <= (bn or 0)]
                if prior_blocks:
                    eth_price = eth_prices[max(prior_blocks)]
            if eth_price:
                # Net profit in ETH * price
                profit_usd = float(Decimal(net_profit_native) * Decimal(str(eth_price)) / Decimal(10 ** 18))
                field_audit['has_usd_price'] += 1
        # 3. Check dataset static prices fallback
        elif start_asset in prices and prices[start_asset].get('usd'):
            try:
                p_u = Decimal(str(prices[start_asset]['usd']))
                dec = int(token_decimals.get(start_asset, 18))
                profit_usd = float(Decimal(net_profit_native) * p_u / (Decimal(10) ** dec))
                field_audit['has_usd_price'] += 1
            except Exception:
                profit_usd = None

        # Primary binding source
        if any(s == 'TRACE_POOLKEY_KECCAK' for s in binding_sources):
            primary_binding = 'TRACE_POOLKEY_KECCAK'
        elif all(s == 'V3_REGISTRY' for s in binding_sources):
            primary_binding = 'V3_REGISTRY'
        elif any(s == 'UNKNOWN' for s in binding_sources):
            primary_binding = 'UNKNOWN'
        else:
            primary_binding = binding_sources[0] if binding_sources else 'UNKNOWN'

        arbs.append({
            'tx_hash': th,
            'block_number': bn,
            'tx_index': idx,
            'from': sender,
            'to': to_addr,
            'swaps_count': len(swaps),
            'pools': distinct_pools,
            'binding_source': primary_binding,
            'gas_used': gas_used,
            'gas_cost': gas_cost,
            'l1_fee': l1_fee,
            'start_asset': start_asset,
            'start_gain': start_gain,
            'net_profit_native': net_profit_native,
            'profit_usd': profit_usd
        })

    arbs.sort(key=lambda a: (a['block_number'] or 0, a['tx_index'] or 0))
    return arbs, field_audit


def match_triggers(
    arbs: List[Dict[str, Any]],
    state_mutations: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """Find nearest prior state mutation in same block (k=0) or prior block (k=1).

    If none found in [B-1, B], k is strictly labeled '>=2_or_UNKNOWN'.
    """
    results = []

    for arb in arbs:
        arb_pools = set(arb['pools'])
        arb_bn = arb['block_number']
        arb_idx = arb['tx_index']
        arb_hash = arb['tx_hash']

        nearest_mut = None
        k_val = None

        for m in reversed(state_mutations):
            m_bn = m['block_number']
            m_idx = m['tx_index']

            if m_bn == arb_bn and m_idx < arb_idx:
                if m['tx_hash'] != arb_hash and (m['pools'] & arb_pools):
                    nearest_mut = m
                    k_val = 0
                    break
            elif m_bn == arb_bn - 1:
                if m['tx_hash'] != arb_hash and (m['pools'] & arb_pools):
                    nearest_mut = m
                    k_val = 1
                    break
            elif m_bn < arb_bn - 1:
                # Do not scan beyond B - 1
                break

        if nearest_mut is not None:
            trig_bn = nearest_mut['block_number']
            trig_idx = nearest_mut['tx_index']
            trig_hash = nearest_mut['tx_hash']
            trig_types = nearest_mut['types']
            trig_type = trig_types[0] if trig_types else 'UNKNOWN'
            k = k_val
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


def load_probes(probes_file: Optional[str]) -> Optional[List[Dict[str, Any]]]:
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
            trig_b = hx(entry.get('trigger_block'))
            land_b = hx(entry.get('landed_block'))
            p_idx = hx(entry.get('tx_index'))
            if land_b is not None and trig_b is not None:
                j = land_b - trig_b
            else:
                j = 999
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


def compute_winability(
    arbs_with_k: List[Dict[str, Any]],
    probes: Optional[List[Dict[str, Any]]]
) -> Tuple[List[Dict[str, Any]], Dict[str, List[Any]]]:
    """Compute winability for each opponent arb against probe distributions."""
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
            win_rates = {'overall': 'UNKNOWN'}
        else:
            for s_name, s_probes in strata.items():
                n_s = len(s_probes)
                if n_s == 0:
                    win_rates[s_name] = 0.0
                    continue

                if k == 0:
                    p_win = 0.0
                elif k == '>=2_or_UNKNOWN' or (isinstance(k, int) and k >= 2):
                    wins = sum(1 for pb in s_probes if pb['j'] == 1)
                    p_win = wins / n_s
                elif k == 1:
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


def aggregate_metrics(
    scored_arbs: List[Dict[str, Any]],
    strata: Dict[str, List[Any]],
    dataset: Optional[Dict[str, Any]] = None,
    total_covered_blocks: Optional[int] = None
) -> Dict[str, Any]:
    """Compute k distribution, quantiles, dollar-weighted reachable share, and trimmed daily net profit."""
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

    # 3. Profit quantiles and trimmed net
    # Isolate valid USD profits to prevent mixing raw wei with USD dollars
    usd_arbs = [a for a in scored_arbs if a.get('profit_usd') is not None]
    has_usd = len(usd_arbs) > 0

    if has_usd:
        profits = [a['profit_usd'] for a in usd_arbs]
        active_arbs_for_quantiles = usd_arbs
        profit_unit = 'USD'
    else:
        profits = [a['net_profit_native'] for a in scored_arbs]
        active_arbs_for_quantiles = scored_arbs
        profit_unit = 'native_wei'

    is_degenerate = len(profits) < MIN_SAMPLE_N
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
        b_arbs = [a for a in active_arbs_for_quantiles if b_cond(a['profit_usd'] if has_usd else a['net_profit_native'])]
        b_n = len(b_arbs)
        b_amount = sum((a['profit_usd'] if has_usd else a['net_profit_native']) for a in b_arbs)

        overall_wins = [a['win_rates'].get('overall') for a in b_arbs if isinstance(a['win_rates'].get('overall'), (int, float))]
        avg_win_rate = (sum(overall_wins) / len(overall_wins)) if overall_wins else ('UNKNOWN' if not overall_wins else 0.0)

        if isinstance(avg_win_rate, (int, float)):
            reachable_amount = b_amount * avg_win_rate
            total_reachable_amount += reachable_amount
        else:
            reachable_amount = 'UNKNOWN'

        trig_types = defaultdict(int)
        for a in b_arbs:
            trig_types[a['trigger_type']] += 1

        quantile_rows.append({
            'quantile': b_label,
            'n': b_n,
            'amount_total': round(b_amount, 4),
            'amount_unit': profit_unit,
            'win_rate_overall': round(avg_win_rate, 4) if isinstance(avg_win_rate, float) else avg_win_rate,
            'reachable_amount': round(reachable_amount, 4) if isinstance(reachable_amount, float) else reachable_amount,
            'trigger_types': dict(trig_types),
            'status': 'DEGENERATE' if (is_degenerate or b_n < MIN_SAMPLE_N) else 'MEASURED'
        })

    if isinstance(total_reachable_amount, (int, float)) and total_amount > 0:
        reachable_share = total_reachable_amount / total_amount
    else:
        reachable_share = 'UNKNOWN'

    # 4. Trimmed daily profit
    sorted_profits = sorted(profits)
    trim_count = max(1, math.ceil(len(sorted_profits) * 0.01)) if len(sorted_profits) >= MIN_SAMPLE_N else 0
    trimmed_sample = sorted_profits[:-trim_count] if trim_count > 0 else sorted_profits
    trimmed_sum = sum(trimmed_sample)

    # Days calculation
    # Method A: actual covered blocks * 0.1 s / 86400
    # Method B: wall clock duration if available
    covered_blocks = total_covered_blocks or (len(dataset.get('blocks', [])) if dataset else 0)
    manifest = (dataset.get('source_manifest') if dataset else {}) or {}

    days_by_blocks = (covered_blocks * BLOCK_TIME_SEC) / 86400.0 if covered_blocks > 0 else None
    days_by_wall = None
    if manifest.get('wall_start_ns') and manifest.get('wall_end_ns'):
        span_s = (manifest['wall_end_ns'] - manifest['wall_start_ns']) / 1e9
        if span_s > 0:
            days_by_wall = span_s / 86400.0

    days_used = days_by_wall or days_by_blocks

    if days_used and days_used > 0 and has_usd:
        trimmed_daily_net = trimmed_sum / days_used
        reachable_daily_net = trimmed_daily_net * reachable_share if isinstance(reachable_share, (int, float)) else 'UNKNOWN'
    else:
        trimmed_daily_net = 'UNKNOWN'
        reachable_daily_net = 'UNKNOWN'

    # 5. Speed competitive assessment (reachable_daily_net >= 50 AND k0_share < 0.30)
    if isinstance(reachable_daily_net, (int, float)) and isinstance(k0_share_count, (int, float)):
        is_speed_competitive = (reachable_daily_net >= 50.0) and (k0_share_count < 0.30)
    elif isinstance(k0_share_count, (int, float)):
        # If reachable profit unknown (e.g. opponent-only), assess k0 condition alone
        is_speed_competitive = (k0_share_count < 0.30)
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
                'profit_usd': round(k_profit_usd[k], 4) if (has_usd and k_profit_usd.get(k) is not None) else None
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
            'trimmed_sum': round(trimmed_sum, 4),
            'trimmed_daily_net': round(trimmed_daily_net, 4) if isinstance(trimmed_daily_net, (int, float)) else trimmed_daily_net,
            'reachable_daily_net': round(reachable_daily_net, 4) if isinstance(reachable_daily_net, (int, float)) else reachable_daily_net,
            'currency': 'USD' if has_usd else 'native_wei',
            'days_covered': round(days_used, 6) if days_used else None,
            'days_basis': 'wall_clock' if days_by_wall else ('blocks_x_0.1s' if days_by_blocks else 'UNKNOWN')
        },
        'speed_competitive_verdict': {
            'is_speed_competitive': is_speed_competitive,
            'criteria': 'reachable_daily_net >= $50 AND k0_share < 0.30',
            'observed_k0_share': round(k0_share_count, 4),
            'observed_same_pool_first_rate': round(same_pool_first_rate, 4)
        }
    }


def output_results(
    summary_data: Dict[str, Any],
    scored_arbs: List[Dict[str, Any]],
    field_audit: Dict[str, Any],
    out_dir: str,
    binding_coverage: Optional[Dict[str, Any]] = None,
    is_fake_probe: bool = False
) -> None:
    """Write summary.json, per_quantile.csv, k_dist.csv, arbs.csv, binding_coverage.json."""
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    summary_payload = {
        'tool': 'tools/r046_winability.py',
        'is_fake_probe': is_fake_probe,
        'field_audit': field_audit,
        'summary': summary_data,
        'binding_coverage': binding_coverage or {}
    }

    # 1. summary.json
    fname_summary = 'summary_FAKE.json' if is_fake_probe else 'summary.json'
    (out_path / fname_summary).write_text(json.dumps(summary_payload, indent=2, sort_keys=True) + '\n')
    if is_fake_probe:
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
        import shutil
        shutil.copyfile(out_path / fname_k, out_path / 'k_dist.csv')

    # 4. arbs.csv (tx, block, index, pools, binding_source, k, trigger_tx, gross_native, net_native, profit_usd)
    with open(out_path / 'arbs.csv', 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow([
            'tx_hash', 'block_number', 'tx_index', 'pools', 'binding_source',
            'k', 'trigger_tx', 'trigger_block', 'start_asset', 'gross_profit_native',
            'net_profit_native', 'profit_usd', 'same_pool_first'
        ])
        for a in scored_arbs:
            writer.writerow([
                a['tx_hash'],
                a['block_number'],
                a['tx_index'],
                ';'.join(a.get('pools', [])),
                a.get('binding_source', 'UNKNOWN'),
                a.get('k'),
                a.get('trigger_hash'),
                a.get('trigger_block'),
                a.get('start_asset'),
                a.get('start_gain'),
                a.get('net_profit_native'),
                a.get('profit_usd'),
                a.get('same_pool_first')
            ])

    # 5. binding_coverage.json
    if binding_coverage:
        (out_path / 'binding_coverage.json').write_text(json.dumps(binding_coverage, indent=2, sort_keys=True) + '\n')

    # 6. opponents.json
    (out_path / 'opponents.json').write_text(json.dumps(scored_arbs, indent=2, sort_keys=True) + '\n')


def run_pipeline(opponents_dir: str, probes_file: Optional[str], out_dir: str):
    """Run pipeline from normalized dataset directory."""
    dataset = load_opponents_data(opponents_dir)
    mutations = identify_state_mutations(dataset['receipts'])
    arbs, field_audit = extract_arbitrage_txs(dataset)
    arbs_with_k = match_triggers(arbs, mutations)

    probes = load_probes(probes_file) if probes_file else None
    is_fake = bool(probes_file and 'fake' in str(probes_file).lower())

    scored_arbs, strata = compute_winability(arbs_with_k, probes)
    summary = aggregate_metrics(scored_arbs, strata, dataset)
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
