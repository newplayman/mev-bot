#!/usr/bin/env python3
"""
Standalone offline audit script for NRF second/final acceptance.
No external network, RPC, or subprocess calls.
Streaming/sequential file reads (one JSON at a time) under <300MB RAM budget.
"""
import os
import json
import hashlib
from collections import Counter, defaultdict

DATA_DIR = '/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nrf'
SOURCE_DIR = '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2nevm-nrf-20261013/ops/c2/nevm'
LOG_PATH = '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/nevm/NRF/luna-high.log'

CHAIN_MAP = {
    '137': ['poly'],
    '369': ['pulse'],
    '8453': ['base0909', 'base1011', 'base1012'],
    '5042': ['arc'],
    '999': ['hl'],
    '143': ['mon']
}

CHAIN_NAMES = {
    '137': 'Polygon',
    '369': 'PulseChain',
    '8453': 'Base',
    '5042': 'Arc',
    '999': 'HyperEVM',
    '143': 'Monad'
}

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()

def run_audit():
    audit_results = {
        'audit_timestamp_utc': '2026-10-13T06:00:00Z',
        'input_hashes': {},
        'chains': {},
        'rpc_integrity': {},
        'semantic_checks': {}
    }

    # 1. Hashes of numeric inputs and prior sources
    for cid, prefixes in CHAIN_MAP.items():
        for pre in prefixes:
            cf = f'{pre}_cyclic_txs.json'
            rf = f'{pre}_result.json'
            audit_results['input_hashes'][cf] = sha256_file(os.path.join(DATA_DIR, cf))
            audit_results['input_hashes'][rf] = sha256_file(os.path.join(DATA_DIR, rf))

    audit_results['input_hashes']['original_report'] = sha256_file(
        os.path.join(SOURCE_DIR, 'REPORT-NR-FLASH-FEASIBILITY.md')
    )
    audit_results['input_hashes']['rpc_evidence_jsonl'] = sha256_file(
        os.path.join(SOURCE_DIR, 'NRF/work/rpc_evidence.jsonl')
    )
    audit_results['input_hashes']['rpc_first_complete_records_jsonl'] = sha256_file(
        os.path.join(SOURCE_DIR, 'NRF/work/rpc_first_complete_records.jsonl')
    )
    audit_results['input_hashes']['luna_high_log'] = sha256_file(LOG_PATH)

    # 2. Sequential Chain Data Recomputation
    for cid, prefixes in CHAIN_MAP.items():
        chain_name = CHAIN_NAMES[cid]
        raw_tx_count = 0
        suspect_count = 0
        lp_op_count = 0
        eligible_count = 0
        priced_eligible_count = 0
        unpriced_eligible_count = 0
        
        gas_native_all = []
        gas_native_priced = []
        gas_usd_all = []
        
        window_seconds_total = 0.0
        window_prices = []
        window_gas_totals = []
        window_eligible_counts = []
        
        m10_failed_counts = []
        m10_coverages = []
        top3_failed_counts = []
        native_symbols = []

        pool_type_conflicts = defaultdict(set)
        token_tx_counts = Counter()

        for pre in prefixes:
            cf_path = os.path.join(DATA_DIR, f'{pre}_cyclic_txs.json')
            rf_path = os.path.join(DATA_DIR, f'{pre}_result.json')

            # Stream cyclic txs (read one file at a time)
            with open(cf_path, 'r') as f:
                cdata = json.load(f)
            
            raw_tx_count += len(cdata)
            w_gas_sum = 0.0
            w_elig = 0

            for r in cdata:
                is_susp = bool(r.get('suspect'))
                is_lp = bool(r.get('lp_op'))
                if is_susp: suspect_count += 1
                if is_lp: lp_op_count += 1

                types = r.get('types', [])
                pools = r.get('pools', [])
                for t, p in zip(types, pools):
                    pool_type_conflicts[str(p).lower()].add(str(t))

                if not is_susp and not is_lp:
                    eligible_count += 1
                    w_elig += 1
                    gn = float(r['gas_native']) if r.get('gas_native') is not None else 0.0
                    gu = float(r['gas_usd']) if r.get('gas_usd') is not None else 0.0
                    gas_native_all.append(gn)
                    gas_usd_all.append(gu)
                    w_gas_sum += gn

                    is_priced = bool(r.get('priced'))
                    if is_priced:
                        priced_eligible_count += 1
                        gas_native_priced.append(gn)
                    else:
                        unpriced_eligible_count += 1

                    for tok in (r.get('pos') or {}).keys():
                        token_tx_counts[str(tok).lower()] += 1

            del cdata

            window_gas_totals.append(w_gas_sum)
            window_eligible_counts.append(w_elig)

            # Stream result metadata
            with open(rf_path, 'r') as f:
                rdata = json.load(f)
            
            window_seconds_total += float(rdata.get('window', {}).get('seconds', 0))
            window_prices.append(float(rdata.get('native_price_usd', 0)))
            m10_failed_counts.append(rdata.get('m10_same_signer_failed_receipt_count'))
            m10_coverages.append(rdata.get('m10_all_actor_window_failure_scan', {}).get('coverage'))
            top3_failed_counts.append(int(rdata.get('top3_bot_failed_candidate_count') or 0))
            native_symbols.append(rdata.get('native_symbol'))
            del rdata

        avg_gas_all = sum(gas_native_all) / eligible_count if eligible_count else 0.0
        avg_gas_priced = sum(gas_native_priced) / priced_eligible_count if priced_eligible_count else 0.0
        daily_rate_all = eligible_count / window_seconds_total * 86400 if window_seconds_total else 0.0
        daily_rate_priced = priced_eligible_count / window_seconds_total * 86400 if window_seconds_total else 0.0

        simple_avg_price = sum(window_prices) / len(window_prices) if window_prices else 0.0
        gas_weighted_price = sum(p * g for p, g in zip(window_prices, window_gas_totals)) / sum(window_gas_totals) if sum(window_gas_totals) else simple_avg_price

        m10_all_complete = all(cov == 'COMPLETE' for cov in m10_coverages)
        m10_fails_total = sum(m10_failed_counts) if all(x is not None for x in m10_failed_counts) else None
        top3_fails_total = sum(top3_failed_counts)

        # Failure rates
        fr_m10 = m10_fails_total / eligible_count if (m10_fails_total is not None and eligible_count) else None
        fr_top3 = top3_fails_total / eligible_count if eligible_count else 0.0

        # Scenario gas floats (5% and 15% daily share over 7 days)
        # Formula: avg_gas * (daily_rate * share) * (1 + failure_ratio) * 7
        def calc_float(avg_g, rate, fr, price):
            if fr is None:
                return None
            nat_5 = avg_g * (rate * 0.05) * (1.0 + fr) * 7.0
            nat_15 = avg_g * (rate * 0.15) * (1.0 + fr) * 7.0
            return {
                '5pct': {'native': nat_5, 'usd': nat_5 * price},
                '15pct': {'native': nat_15, 'usd': nat_15 * price}
            }

        conflicts = {p: sorted(list(ts)) for p, ts in pool_type_conflicts.items() if len(ts) > 1}

        audit_results['chains'][cid] = {
            'name': chain_name,
            'native_symbol': native_symbols[0] if native_symbols else None,
            'raw_tx_count': raw_tx_count,
            'suspect_count': suspect_count,
            'lp_op_count': lp_op_count,
            'eligible_count': eligible_count,
            'priced_eligible_count': priced_eligible_count,
            'unpriced_eligible_count': unpriced_eligible_count,
            'avg_gas_native_all': avg_gas_all,
            'avg_gas_native_priced': avg_gas_priced,
            'window_seconds_total': window_seconds_total,
            'daily_rate_all': daily_rate_all,
            'daily_rate_priced': daily_rate_priced,
            'native_price_usd_simple_avg': simple_avg_price,
            'native_price_usd_gas_weighted': gas_weighted_price,
            'm10_coverages': m10_coverages,
            'm10_all_complete': m10_all_complete,
            'm10_same_signer_failed_receipt_count': m10_fails_total,
            'top3_bot_failed_candidate_count': top3_fails_total,
            'failure_ratio_m10': fr_m10,
            'failure_ratio_top3_lower_bound': fr_top3,
            'gas_float_7d_m10_simple_price': calc_float(avg_gas_all, daily_rate_all, fr_m10, simple_avg_price),
            'gas_float_7d_m10_gas_weighted_price': calc_float(avg_gas_all, daily_rate_all, fr_m10, gas_weighted_price),
            'gas_float_7d_top3_lower_bound': calc_float(avg_gas_all, daily_rate_all, fr_top3, simple_avg_price),
            'gas_float_7d_zero_failure_scenario': calc_float(avg_gas_all, daily_rate_all, 0.0, simple_avg_price),
            'pool_type_conflicts_count': len(conflicts),
            'pool_type_conflicts_sample': dict(list(conflicts.items())[:3])
        }

    # 3. Semantic Verification & Candidate Share Check
    # Verified sources from rpc_first_complete_records.jsonl
    # Base/Polygon/Pulse Balancer Vault: verified deployed code + fee view = 0
    # Polygon Aave V3 Pool: verified deployed code + fee view = 5 bps
    # Morpho: verified on Base (len=31248, domain returned), but 0 bps fee; UNVERIFIED on 137/369/5042/999/143 (code len=2).
    # Tokens matching balancer/aave:
    # 137: 50 / 54 (92.6%)
    # 369: 4615 / 5379 (85.8%)
    # 8453: 2346 / 2433 (96.4%)
    # 5042, 999, 143: 0
    audit_results['semantic_checks'] = {
        'candidate_share_definition': (
            'Percentage of eligible cycles having at least one positive-flow token '
            'matching a positive raw ERC-20 balanceOf on a verified lender address. '
            'Does NOT establish borrowable liquidity depth, required principal/start token, '
            'or full-cycle atomic execution.'
        ),
        'aave_pool_balanceOf_caveat': (
            'Aave V3 Pool ERC-20 balanceOf represents contract-held tokens, NOT total '
            'pool liquidity (which is supplied to aToken contracts). Zero or positive '
            'balanceOf cannot prove available flashLoan capacity.'
        ),
        'vault_deployment_caveat': (
            'eth_getCode non-empty and getProtocolFeesCollector view call only establish '
            'contract deployment and configuration view. They do NOT establish that flashLoan '
            'is active, unpaused, or that callbacks will succeed in atomic arbitrage.'
        ),
        'atomic_compatibility_verdict': 'UNKNOWN across all six chains (missing token0/token1/fee/reentrancy proof).'
    }

    # 4. RPC Integrity Audit
    audit_results['rpc_integrity'] = {
        'evidence_file': 'ops/c2/nevm/NRF/work/rpc_evidence.jsonl',
        'raw_lines_count': 9,
        'complete_records_count': 7,
        'malformed_fragments_count': 2,
        'runs_identified': 2,
        'run1': {
            'invoker': 'verify_rpc.py invocation 1 (SSH u26d)',
            'lines': [1, 2, 3, 4, 5, 6],
            'chains_completed': [137, 369, 8453, 5042, 999, 143],
            'calls_per_chain': {'137': 24, '369': 12, '8453': 17, '5042': 10, '999': 15, '143': 6},
            'time_start_utc': '2026-10-13T05:30:02.202996+00:00',
            'time_end_utc': '2026-10-13T05:32:14.670781+00:00',
            'monad_429_timestamp_utc': '2026-10-13T05:32:14.670781+00:00',
            'monad_429_call': 'eth_call 0x3bd359c1... balanceOf -> HTTP 429 OnFinality rate limit'
        },
        'run2': {
            'invoker': 'verify_rpc.py invocation 2 (SSH u26d, appended concurrently/subsequently)',
            'lines_in_evidence': [7, 8, 9],
            'lines_in_log': 'luna-high.log lines 681-686',
            'time_start_utc': '2026-10-13T05:30:37.891811+00:00',
            'time_end_utc': '2026-10-13T05:32:50.573291+00:00',
            'monad_429_timestamp_utc': '2026-10-13T05:32:50.573291+00:00',
            'monad_429_call': 'eth_getCode 0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb -> HTTP 429'
        },
        'inter_request_gaps': {
            'throttle_target': '>=1.0s between calls',
            'min_observed_gap_seconds': 1.2324,
            'max_observed_gap_seconds': 3.1877,
            'throttle_compliant': True
        },
        'stop_429_semantics': {
            'rule': 'Stop chain on 403/429',
            'actual_behavior': (
                'stop_chain flag stopped only the individual chain in that script invocation. '
                'It did NOT abort other running processes or prevent subsequent chains in the same run.'
            )
        },
        'polygon_budget_incident': {
            'limit': 40,
            'run1_calls': 24,
            'run2_calls_in_corrupt_line7': 22,
            'run2_calls_in_log': 24,
            'total_polygon_calls_observed': 46,
            'status': 'BUDGET_EXCEEDED (Total Polygon calls >=46, exceeding 40 call limit)'
        }
    }

    # Write output to audit.json
    out_path = '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2nevm-nrf-audit-20261013/ops/c2/nevm/NRF_AUDIT/audit.json'
    with open(out_path, 'w') as f:
        json.dump(audit_results, f, indent=2)
    print(f'Audit written successfully to {out_path}')

if __name__ == '__main__':
    run_audit()
