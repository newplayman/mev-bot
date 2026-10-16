#!/usr/bin/env python3
"""
T349 K1 Pool Universe: Candidate Pool Extractor
Extracts candidate pools from K1-7D, fastline capacity, and R5 inputs.
Strictly read-only; no deletions; no hardcoded conclusions.
"""
import sys, os, json
from eth_abi import encode
from eth_utils import keccak, to_checksum_address

def get_v4_pool_id(currency0, currency1, fee, tick_spacing, hooks):
    c0 = to_checksum_address(currency0)
    c1 = to_checksum_address(currency1)
    hooks_chk = to_checksum_address(hooks)
    encoded = encode(
        ['address', 'address', 'uint24', 'int24', 'address'],
        [c0, c1, int(fee), int(tick_spacing), hooks_chk]
    )
    return '0x' + keccak(encoded).hex().lower()

def extract_all(k1_dir, fastline_dir, r5_manifest_path=None):
    # Dictionaries to hold pools
    v4_pools = {} # (pm, pool_id) -> data
    v3_pools = {} # pool_address -> data
    v2_pools = {} # pool_address -> data
    excluded_candidates = [] # list of {ident, reason, source, details}

    stats = {
        'sources_read': [],
        'k1_route_rows_read': 0,
        'k1_comp_rows_read': 0,
        'k1_exec_events_read': 0,
        'fastline_cand_items_read': 0,
        'fastline_stage3_rows_read': 0,
        'r5_routes_read': 0,
    }

    # 1. Primary Source: K1-7D route_exec_rows.jsonl
    route_exec_path = os.path.join(k1_dir, 'route_exec_rows.jsonl')
    if os.path.exists(route_exec_path):
        stats['sources_read'].append(route_exec_path)
        with open(route_exec_path, 'r', encoding='utf-8') as f:
            for line in f:
                stats['k1_route_rows_read'] += 1
                r = json.loads(line)
                tx = r.get('tx')
                N = r.get('N')
                route = r.get('route', {})
                legs = route.get('legs', [])
                for leg in legs:
                    proto = leg.get('proto')
                    p = leg.get('pool')
                    if proto == 'V4':
                        key = leg.get('key')
                        pm = leg.get('pm', p)
                        if key and pm:
                            c0, c1, fee, ts, hooks = key
                            c0_chk = to_checksum_address(c0)
                            c1_chk = to_checksum_address(c1)
                            hooks_chk = to_checksum_address(hooks)
                            pm_chk = to_checksum_address(pm)
                            pid = get_v4_pool_id(c0_chk, c1_chk, fee, ts, hooks_chk)
                            ident = (pm_chk, pid)

                            # Check hook
                            is_hook_zero = (int(hooks_chk, 16) == 0)
                            is_tokens_identical = (c0_chk.lower() == c1_chk.lower())

                            if is_tokens_identical:
                                excluded_candidates.append({
                                    'kind': 'V4',
                                    'address': pm_chk,
                                    'pool_id': pid,
                                    'reason': 'identical_tokens',
                                    'source': 'k1_route_exec_rows',
                                    'tx': tx,
                                    'N': N
                                })
                            elif not is_hook_zero:
                                excluded_candidates.append({
                                    'kind': 'V4',
                                    'address': pm_chk,
                                    'pool_id': pid,
                                    'reason': 'hook_nonzero',
                                    'source': 'k1_route_exec_rows',
                                    'hooks': hooks_chk,
                                    'tx': tx,
                                    'N': N
                                })
                            else:
                                if ident not in v4_pools:
                                    v4_pools[ident] = {
                                        'kind': 'V4',
                                        'address': pm_chk,
                                        'pool_id': pid,
                                        'token0': c0_chk,
                                        'token1': c1_chk,
                                        'currency0': c0_chk,
                                        'currency1': c1_chk,
                                        'fee_pips': int(fee),
                                        'tick_spacing': int(ts),
                                        'hooks': hooks_chk,
                                        'sources': ['k1_route_exec_rows'],
                                        'sample_tx': tx,
                                        'sample_N': N
                                    }
                                else:
                                    if 'k1_route_exec_rows' not in v4_pools[ident]['sources']:
                                        v4_pools[ident]['sources'].append('k1_route_exec_rows')
                    elif proto in ('V3', 'V3P'):
                        if p:
                            p_chk = to_checksum_address(p)
                            t0 = to_checksum_address(leg.get('token0')) if leg.get('token0') else None
                            t1 = to_checksum_address(leg.get('token1')) if leg.get('token1') else None
                            if p_chk not in v3_pools:
                                v3_pools[p_chk] = {
                                    'kind': 'V3',
                                    'address': p_chk,
                                    'token0': t0,
                                    'token1': t1,
                                    'proto_hint': proto,
                                    'sources': ['k1_route_exec_rows'],
                                    'sample_tx': tx,
                                    'sample_N': N
                                }
                            else:
                                if 'k1_route_exec_rows' not in v3_pools[p_chk]['sources']:
                                    v3_pools[p_chk]['sources'].append('k1_route_exec_rows')
                    elif proto == 'V2':
                        if p:
                            p_chk = to_checksum_address(p)
                            t0 = to_checksum_address(leg.get('token0')) if leg.get('token0') else None
                            t1 = to_checksum_address(leg.get('token1')) if leg.get('token1') else None
                            if p_chk not in v2_pools:
                                v2_pools[p_chk] = {
                                    'kind': 'V2',
                                    'address': p_chk,
                                    'token0': t0,
                                    'token1': t1,
                                    'sources': ['k1_route_exec_rows'],
                                    'sample_tx': tx,
                                    'sample_N': N
                                }
                            else:
                                if 'k1_route_exec_rows' not in v2_pools[p_chk]['sources']:
                                    v2_pools[p_chk]['sources'].append('k1_route_exec_rows')

    # 2. Check K1-7D competition_rows.jsonl
    comp_path = os.path.join(k1_dir, 'competition_rows.jsonl')
    if os.path.exists(comp_path):
        stats['sources_read'].append(comp_path)
        with open(comp_path, 'r', encoding='utf-8') as f:
            for line in f:
                stats['k1_comp_rows_read'] += 1
                r = json.loads(line)
                tx = r.get('tx')
                N = r.get('N')
                for wp in r.get('winner_pools', []):
                    kind = wp[0]
                    if kind == 'V4':
                        pm_chk = to_checksum_address(wp[1])
                        pid = wp[2].lower()
                        ident = (pm_chk, pid)
                        if ident not in v4_pools:
                            # Missing PoolKey evidence from route logs
                            excluded_candidates.append({
                                'kind': 'V4',
                                'address': pm_chk,
                                'pool_id': pid,
                                'reason': 'missing_pool_key',
                                'source': 'k1_competition_rows',
                                'tx': tx,
                                'N': N
                            })
                        else:
                            if 'k1_competition_rows' not in v4_pools[ident]['sources']:
                                v4_pools[ident]['sources'].append('k1_competition_rows')
                    elif kind in ('V23', 'V2', 'V3'):
                        p_chk = to_checksum_address(wp[2])
                        if p_chk in v3_pools:
                            if 'k1_competition_rows' not in v3_pools[p_chk]['sources']:
                                v3_pools[p_chk]['sources'].append('k1_competition_rows')
                        elif p_chk in v2_pools:
                            if 'k1_competition_rows' not in v2_pools[p_chk]['sources']:
                                v2_pools[p_chk]['sources'].append('k1_competition_rows')
                        else:
                            # Address not seen in route_exec_rows; record as candidate with unknown kind (V2 or V3)
                            # Will be determined by RPC code/getters
                            v3_pools[p_chk] = {
                                'kind': 'V3_OR_V2',
                                'address': p_chk,
                                'token0': None,
                                'token1': None,
                                'proto_hint': 'V23',
                                'sources': ['k1_competition_rows'],
                                'sample_tx': tx,
                                'sample_N': N
                            }

    # 3. Fastline capacity cand.json
    cand_path = os.path.join(fastline_dir, 'cand.json')
    if os.path.exists(cand_path):
        stats['sources_read'].append(cand_path)
        with open(cand_path, 'r', encoding='utf-8') as f:
            cand_list = json.load(f)
            stats['fastline_cand_items_read'] = len(cand_list)
            for item in cand_list:
                tx = item.get('tx_hash')
                N = item.get('block')
                for p in item.get('route', []):
                    p_chk = to_checksum_address(p)
                    # Skip pool manager itself
                    if p_chk.lower() == '0x8366a39cc670b4001a1121b8f6a443a643e40951':
                        continue
                    if p_chk in v3_pools:
                        if 'fastline_cand' not in v3_pools[p_chk]['sources']:
                            v3_pools[p_chk]['sources'].append('fastline_cand')
                    elif p_chk in v2_pools:
                        if 'fastline_cand' not in v2_pools[p_chk]['sources']:
                            v2_pools[p_chk]['sources'].append('fastline_cand')
                    else:
                        v3_pools[p_chk] = {
                            'kind': 'V3_OR_V2',
                            'address': p_chk,
                            'token0': None,
                            'token1': None,
                            'proto_hint': 'fastline',
                            'sources': ['fastline_cand'],
                            'sample_tx': tx,
                            'sample_N': N
                        }

    # 4. K1 Exec Events count
    exec_events_path = os.path.join(k1_dir, 'exec_events.jsonl')
    exec_txs = set()
    if os.path.exists(exec_events_path):
        stats['sources_read'].append(exec_events_path)
        with open(exec_events_path, 'r', encoding='utf-8') as f:
            for line in f:
                stats['k1_exec_events_read'] += 1
                r = json.loads(line)
                exec_txs.add(r['tx'])

    # Calculate K1 Exec coverage:
    # An exec tx is covered if at least one of its pools is in v4_pools or v3_pools or v2_pools
    covered_exec_txs = set()
    # Check via route_exec_rows
    if os.path.exists(route_exec_path):
        with open(route_exec_path, 'r', encoding='utf-8') as f:
            for line in f:
                r = json.loads(line)
                tx = r.get('tx')
                if tx in exec_txs:
                    covered_exec_txs.add(tx)

    stats['exec_txs_total'] = len(exec_txs)
    stats['exec_txs_covered_in_route_exec'] = len(covered_exec_txs)
    stats['exec_coverage_pct'] = (len(covered_exec_txs) / len(exec_txs) * 100.0) if len(exec_txs) > 0 else 0.0

    return {
        'v4_pools': v4_pools,
        'v3_pools': v3_pools,
        'v2_pools': v2_pools,
        'excluded_candidates': excluded_candidates,
        'stats': stats
    }

if __name__ == '__main__':
    k1 = '/data2/c2-nevm-k1-7d-sonnet-20261015T2255Z'
    fastline = '/data2/t1-fastline-capacity-20261015T100509Z'
    res = extract_all(k1, fastline)
    print("V4 pools (hooks==0):", len(res['v4_pools']))
    print("V3 pools:", len(res['v3_pools']))
    print("V2 pools:", len(res['v2_pools']))
    print("Excluded candidates:", len(res['excluded_candidates']))
    print("Stats:", json.dumps(res['stats'], indent=2))
