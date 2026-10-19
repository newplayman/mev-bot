"""CAP_B Historical Replay & Risk Analysis Computation.
Computes:
1. Atomic baseline with serial reserve deduction in same block.
2. Holding versions (+1h, +6h, +24h, 3-part TWAP).
3. Risk readings (max drawdown relative to liquidation block, delta distributions).
4. Capital requirements and capital recycling simulation under 1k, 10k, 100k USDG tiers for burst window.
Outputs:
- reports/rhinc_t1r_20261019/CAP_B/cap_b_cases.jsonl
- reports/rhinc_t1r_20261019/CAP_B/cap_b_summary.json
"""
import sys, os, json, math

HERE = os.path.dirname(os.path.abspath(__file__))
CALIB_PATH = os.path.join(HERE, "..", "calib_inputs.json")
LEDGER_PATH = os.path.join(HERE, "..", "ledger_B_historical_cases.jsonl")
META_PATH = os.path.join(HERE, "case_blocks_meta.json")
RESERVES_PATH = os.path.join(HERE, "v2_reserves_holding.json")
TARGETS_PATH = os.path.join(HERE, "targets_map.json")
HOURLY_PATH = os.path.join(HERE, "..", "oracle_pair_hourly.json")

CASES_OUT_PATH = os.path.join(HERE, "cap_b_cases.jsonl")
SUMMARY_OUT_PATH = os.path.join(HERE, "cap_b_summary.json")

# 1. Load data
with open(CALIB_PATH) as f:
    calib = json.load(f)

with open(LEDGER_PATH) as f:
    ledger = [json.loads(line) for line in f if line.strip()]

with open(META_PATH) as f:
    case_meta = json.load(f)

with open(RESERVES_PATH) as f:
    holding_reserves = json.load(f)

with open(TARGETS_PATH) as f:
    targets_map = json.load(f)

with open(HOURLY_PATH) as f:
    hourly = sorted(json.load(f), key=lambda h: h['ts'])

# Match calib and ledger
ledger_pool = list(ledger)
matched_cases = []
for c in calib:
    candidates = [l for l in ledger_pool if l['block'] == c['block'] and l['repaid_assets_raw'] == c['repaid'] and l['seized_assets_raw'] == c['seized']]
    if not candidates:
        raise RuntimeError(f"Could not match case block {c['block']}")
    match = candidates[0]
    ledger_pool.remove(match)
    matched_cases.append({
        'calib': c,
        'ledger': match,
        'block': c['block'],
        'repaid': c['repaid'],
        'seized': c['seized'],
        'k': c['k_wsnet_per_wwsnet_x1e9'],
        'tx': c['tx'],
        'ts': case_meta[str(c['block'])]['ts'],
        'date_utc': match['date_utc'],
        'borrower': match['borrower'],
        'case_id': match['case_id']
    })

# Helper for Uniswap V2 output
def v2_get_amount_out(amount_in, reserve_in, reserve_out):
    if amount_in <= 0 or reserve_in <= 0 or reserve_out <= 0:
        return 0
    amount_in_with_fee = amount_in * 997
    numerator = amount_in_with_fee * reserve_out
    denominator = reserve_in * 1000 + amount_in_with_fee
    return numerator // denominator

# Helper for pool price (USDG per NET)
def get_pool_price(usdg_res, net_res):
    # usdg_res has 6 decimals, net_res has 9 decimals
    # Price in USDG / NET = (usdg_res / 1e6) / (net_res / 1e9) = (usdg_res * 1000) / net_res
    return (usdg_res * 1000.0) / net_res

# 2. Step 1: Compute Atomic Baseline with Serial Deduction
current_block = None
cur_usdg = 0
cur_net = 0

for item in matched_cases:
    b = item['block']
    c = item['calib']
    seized = item['seized']
    k = item['k']
    repaid = item['repaid']
    
    if b != current_block:
        current_block = b
        cur_usdg = c['usdg_res']
        cur_net = c['net_res']
    
    # NET received after 5% tax
    net_raw = (seized * k) // 10**18
    dx_net = (net_raw * 95) // 100
    item['dx_net'] = dx_net
    item['net_raw'] = net_raw
    
    # Store initial reserves before this tx
    item['atomic_res_before'] = [cur_usdg, cur_net]
    
    # Serial swap execution
    dy_serial = v2_get_amount_out(dx_net, cur_net, cur_usdg)
    surplus_serial = dy_serial - repaid
    
    # Update reserves for next tx in same block
    cur_net += dx_net
    cur_usdg -= dy_serial
    item['atomic_res_after'] = [cur_usdg, cur_net]
    
    # Independent swap execution (as in raw calib)
    dy_indep = v2_get_amount_out(dx_net, c['net_res'], c['usdg_res'])
    surplus_indep = dy_indep - repaid
    
    item['atomic_serial'] = {
        'dy_raw': dy_serial,
        'surplus_raw': surplus_serial,
        'surplus_usdg': surplus_serial / 1e6,
    }
    item['atomic_indep'] = {
        'dy_raw': dy_indep,
        'surplus_raw': surplus_indep,
        'surplus_usdg': surplus_indep / 1e6,
        'diff_serial_vs_indep_usdg': (surplus_serial - surplus_indep) / 1e6
    }

# 3. Step 2: Compute Holding Versions (+1h, +6h, +24h, 3-part TWAP)
for item in matched_cases:
    b0 = item['block']
    dx_net = item['dx_net']
    repaid = item['repaid']
    t_info = targets_map[str(b0)]
    
    # For +1h, +6h, +24h
    for horizon in ['1h', '6h', '24h']:
        target_blk = t_info[horizon]['block']
        target_ts = t_info[horizon]['ts']
        res_entry = holding_reserves[str(target_blk)]
        u_res = res_entry['usdg_res']
        n_res = res_entry['net_res']
        
        dy_hold = v2_get_amount_out(dx_net, n_res, u_res)
        surplus_hold = dy_hold - repaid
        
        item[f'holding_{horizon}'] = {
            'target_block': target_blk,
            'target_ts': target_ts,
            'usdg_res': u_res,
            'net_res': n_res,
            'dy_raw': dy_hold,
            'dy_usdg': dy_hold / 1e6,
            'surplus_raw': surplus_hold,
            'surplus_usdg': surplus_hold / 1e6,
            'delta_vs_atomic_serial_usdg': (surplus_hold - item['atomic_serial']['surplus_raw']) / 1e6,
            'delta_vs_atomic_indep_usdg': (surplus_hold - item['atomic_indep']['surplus_raw']) / 1e6,
        }
    
    # 3-part TWAP
    part1 = dx_net // 3
    part2 = dx_net // 3
    part3 = dx_net - part1 - part2
    
    u_1, n_1 = holding_reserves[str(t_info['1h']['block'])]['usdg_res'], holding_reserves[str(t_info['1h']['block'])]['net_res']
    u_6, n_6 = holding_reserves[str(t_info['6h']['block'])]['usdg_res'], holding_reserves[str(t_info['6h']['block'])]['net_res']
    u_24, n_24 = holding_reserves[str(t_info['24h']['block'])]['usdg_res'], holding_reserves[str(t_info['24h']['block'])]['net_res']
    
    dy1 = v2_get_amount_out(part1, n_1, u_1)
    dy2 = v2_get_amount_out(part2, n_6, u_6)
    dy3 = v2_get_amount_out(part3, n_24, u_24)
    dy_twap = dy1 + dy2 + dy3
    surplus_twap = dy_twap - repaid
    
    item['holding_twap'] = {
        'dy_1h_raw': dy1,
        'dy_6h_raw': dy2,
        'dy_24h_raw': dy3,
        'dy_total_raw': dy_twap,
        'dy_total_usdg': dy_twap / 1e6,
        'surplus_raw': surplus_twap,
        'surplus_usdg': surplus_twap / 1e6,
        'delta_vs_atomic_serial_usdg': (surplus_twap - item['atomic_serial']['surplus_raw']) / 1e6,
        'delta_vs_atomic_indep_usdg': (surplus_twap - item['atomic_indep']['surplus_raw']) / 1e6,
    }

# 4. Step 3: Risk Readings & Max Drawdown
# For each case, look at pool prices from ts0 to ts0 + 86400
for item in matched_cases:
    ts0 = item['ts']
    ts_end = ts0 + 86400
    
    # Price at liquidation block
    u0, n0 = item['atomic_res_before']
    p0 = get_pool_price(u0, n0)
    
    # Collect all price points during holding window [ts0, ts_end]
    # Points from hourly that fall within [ts0, ts_end]
    window_prices = [p0]
    for h in hourly:
        if ts0 <= h['ts'] <= ts_end:
            window_prices.append(get_pool_price(h['usdg_reserve'], h['net_reserve']))
    
    # Also include +1h, +6h, +24h exact points
    t_info = targets_map[str(item['block'])]
    for horizon in ['1h', '6h', '24h']:
        entry = holding_reserves[str(t_info[horizon]['block'])]
        window_prices.append(get_pool_price(entry['usdg_res'], entry['net_res']))
    
    min_p = min(window_prices)
    max_p = max(window_prices)
    
    # Max drawdown relative to liquidation block price p0
    # Defined as (min_p - p0) / p0. If price never dropped below p0, max drawdown is 0%
    drawdown_rel = (min_p - p0) / p0
    max_drawdown_pct = min(0.0, drawdown_rel) * 100.0
    
    # Price changes at horizons
    p_1h = get_pool_price(holding_reserves[str(t_info['1h']['block'])]['usdg_res'], holding_reserves[str(t_info['1h']['block'])]['net_res'])
    p_6h = get_pool_price(holding_reserves[str(t_info['6h']['block'])]['usdg_res'], holding_reserves[str(t_info['6h']['block'])]['net_res'])
    p_24h = get_pool_price(holding_reserves[str(t_info['24h']['block'])]['usdg_res'], holding_reserves[str(t_info['24h']['block'])]['net_res'])
    
    item['risk'] = {
        'p0_pool_price_usdg_per_net': p0,
        'min_pool_price_24h': min_p,
        'max_pool_price_24h': max_p,
        'max_drawdown_pct': max_drawdown_pct,
        'lowest_rel_change_pct': drawdown_rel * 100.0,
        'price_change_1h_pct': (p_1h - p0) / p0 * 100.0,
        'price_change_6h_pct': (p_6h - p0) / p0 * 100.0,
        'price_change_24h_pct': (p_24h - p0) / p0 * 100.0,
    }

# 5. Step 4: Capital Recycling Simulation
# Focus on burst days 10/10 - 10/11 (33 cases)
burst_cases = [c for c in matched_cases if c['date_utc'] in ['2026-10-10', '2026-10-11']]
print(f"Total cases: {len(matched_cases)}, Burst cases: {len(burst_cases)}")

tiers = [1000.0, 10000.0, 100000.0]
strategies = [
    ('atomic_serial', 'Atomic Serial (Instant Recycle)'),
    ('holding_1h', 'Hold +1h'),
    ('holding_6h', 'Hold +6h'),
    ('holding_24h', 'Hold +24h'),
    ('holding_twap', 'Hold TWAP (1/3 at 1h, 6h, 24h)')
]

capital_sim_results = {}

for tier in tiers:
    capital_sim_results[int(tier)] = {}
    for strat_key, strat_name in strategies:
        cash = tier
        peak_used = 0.0
        covered = []
        missed = []
        
        # Events queue: list of (event_ts, cash_inflow)
        inflows = []
        
        for case in burst_cases:
            t_curr = case['ts']
            repay_needed = case['repaid'] / 1e6
            
            # Settle inflows that occurred at or before t_curr
            new_inflows = []
            for (ts_in, amount) in inflows:
                if ts_in <= t_curr:
                    cash += amount
                else:
                    new_inflows.append((ts_in, amount))
            inflows = new_inflows
            
            # Check peak capital used
            used_capital = tier - cash
            if used_capital > peak_used:
                peak_used = used_capital
            
            # Check if we can cover this case
            if cash >= repay_needed:
                cash -= repay_needed
                covered.append(case)
                
                # Schedule inflow
                if strat_key == 'atomic_serial':
                    # Instant recycle within same block / timestamp
                    cash += case['atomic_serial']['dy_raw'] / 1e6
                elif strat_key == 'holding_1h':
                    inflows.append((case['holding_1h']['target_ts'], case['holding_1h']['dy_usdg']))
                elif strat_key == 'holding_6h':
                    inflows.append((case['holding_6h']['target_ts'], case['holding_6h']['dy_usdg']))
                elif strat_key == 'holding_24h':
                    inflows.append((case['holding_24h']['target_ts'], case['holding_24h']['dy_usdg']))
                elif strat_key == 'holding_twap':
                    inflows.append((case['holding_1h']['target_ts'], case['holding_twap']['dy_1h_raw'] / 1e6))
                    inflows.append((case['holding_6h']['target_ts'], case['holding_twap']['dy_6h_raw'] / 1e6))
                    inflows.append((case['holding_24h']['target_ts'], case['holding_twap']['dy_24h_raw'] / 1e6))
            else:
                missed.append(case)
        
        # Final settlement of all remaining inflows
        for (ts_in, amount) in inflows:
            cash += amount
        
        # Calculate totals
        total_covered_repaid = sum(c['repaid'] / 1e6 for c in covered)
        total_missed_repaid = sum(c['repaid'] / 1e6 for c in missed)
        if strat_key == 'atomic_serial':
            realized_surplus = sum(c['atomic_serial']['surplus_usdg'] for c in covered)
        elif strat_key == 'holding_1h':
            realized_surplus = sum(c['holding_1h']['surplus_usdg'] for c in covered)
        elif strat_key == 'holding_6h':
            realized_surplus = sum(c['holding_6h']['surplus_usdg'] for c in covered)
        elif strat_key == 'holding_24h':
            realized_surplus = sum(c['holding_24h']['surplus_usdg'] for c in covered)
        elif strat_key == 'holding_twap':
            realized_surplus = sum(c['holding_twap']['surplus_usdg'] for c in covered)
        
        capital_sim_results[int(tier)][strat_key] = {
            'strategy_name': strat_name,
            'tier_usdg': tier,
            'covered_count': len(covered),
            'missed_count': len(missed),
            'coverage_ratio_count': len(covered) / len(burst_cases),
            'covered_repaid_usdg': total_covered_repaid,
            'missed_repaid_usdg': total_missed_repaid,
            'coverage_ratio_volume': total_covered_repaid / sum(c['repaid'] / 1e6 for c in burst_cases),
            'realized_surplus_usdg': realized_surplus,
            'final_cash_usdg': cash,
            'peak_capital_used_usdg': peak_used,
            'covered_case_ids': [c['case_id'] for c in covered],
            'missed_case_ids': [c['case_id'] for c in missed],
        }

# 6. Aggregate Statistics & Quantiles
def get_stats(vals):
    s = sorted(vals)
    n = len(s)
    def q(p):
        idx = int(round(p * (n - 1)))
        return s[idx]
    return {
        'count': n,
        'sum': sum(s),
        'mean': sum(s) / n,
        'median': q(0.5),
        'min': s[0],
        'max': s[-1],
        'p10': q(0.10),
        'p25': q(0.25),
        'p75': q(0.75),
        'p90': q(0.90),
    }

# Summarize for all 38 cases and burst 33 cases
def build_summary_for_group(group_cases, name):
    res = {'name': name, 'count': len(group_cases)}
    
    # Repaid & Debt stats
    repaids = [c['repaid'] / 1e6 for c in group_cases]
    res['debt_repaid_stats'] = get_stats(repaids)
    
    # Baselines
    atomic_indep_surplus = [c['atomic_indep']['surplus_usdg'] for c in group_cases]
    atomic_serial_surplus = [c['atomic_serial']['surplus_usdg'] for c in group_cases]
    res['atomic_indep'] = get_stats(atomic_indep_surplus)
    res['atomic_serial'] = get_stats(atomic_serial_surplus)
    res['atomic_serial_slippage_loss_total_usdg'] = sum(atomic_serial_surplus) - sum(atomic_indep_surplus)
    
    # Holding versions
    for strat in ['holding_1h', 'holding_6h', 'holding_24h', 'holding_twap']:
        surpluses = [c[strat]['surplus_usdg'] for c in group_cases]
        deltas_serial = [c[strat]['delta_vs_atomic_serial_usdg'] for c in group_cases]
        deltas_indep = [c[strat]['delta_vs_atomic_indep_usdg'] for c in group_cases]
        
        wins_serial = sum(1 for d in deltas_serial if d > 0)
        losses_serial = sum(1 for d in deltas_serial if d < 0)
        ties_serial = sum(1 for d in deltas_serial if d == 0)
        
        res[strat] = {
            'surplus_stats': get_stats(surpluses),
            'delta_vs_serial_stats': get_stats(deltas_serial),
            'delta_vs_indep_stats': get_stats(deltas_indep),
            'win_rate_vs_serial': wins_serial / len(group_cases),
            'loss_rate_vs_serial': losses_serial / len(group_cases),
            'tie_rate_vs_serial': ties_serial / len(group_cases),
            'negative_surplus_cases_count': sum(1 for s in surpluses if s < 0),
        }
    
    # Risk stats
    drawdowns = [c['risk']['max_drawdown_pct'] for c in group_cases]
    p1h_changes = [c['risk']['price_change_1h_pct'] for c in group_cases]
    p6h_changes = [c['risk']['price_change_6h_pct'] for c in group_cases]
    p24h_changes = [c['risk']['price_change_24h_pct'] for c in group_cases]
    
    res['risk_stats'] = {
        'max_drawdown_pct_stats': get_stats(drawdowns),
        'cases_drawdown_gt_5pct': sum(1 for d in drawdowns if d < -5.0),
        'cases_drawdown_gt_10pct': sum(1 for d in drawdowns if d < -10.0),
        'price_change_1h_pct_stats': get_stats(p1h_changes),
        'price_change_6h_pct_stats': get_stats(p6h_changes),
        'price_change_24h_pct_stats': get_stats(p24h_changes),
    }
    
    return res

summary_all_38 = build_summary_for_group(matched_cases, "All 38 Historical Cases")
summary_burst_33 = build_summary_for_group(burst_cases, "Burst 10/10-10/11 (33 Cases)")
non_burst_5 = [c for c in matched_cases if c['date_utc'] not in ['2026-10-10', '2026-10-11']]
summary_non_burst_5 = build_summary_for_group(non_burst_5, "Non-Burst 10/8, 10/9, 10/14 (5 Cases)")

full_summary = {
    'summary_burst_33': summary_burst_33,
    'summary_all_38': summary_all_38,
    'summary_non_burst_5': summary_non_burst_5,
    'capital_sim_burst': capital_sim_results
}

with open(SUMMARY_OUT_PATH, 'w') as f:
    json.dump(full_summary, f, indent=2)

# Write cap_b_cases.jsonl
with open(CASES_OUT_PATH, 'w') as f:
    for item in matched_cases:
        record = {
            'case_id': item['case_id'],
            'date_utc': item['date_utc'],
            'block': item['block'],
            'tx_hash': item['tx'],
            'borrower': item['borrower'],
            'timestamp': item['ts'],
            'repaid_usdg_raw': item['repaid'],
            'repaid_usdg': item['repaid'] / 1e6,
            'seized_collateral_raw': item['seized'],
            'net_raw': item['net_raw'],
            'dx_net_after_tax_raw': item['dx_net'],
            'atomic_baseline': {
                'serial_surplus_raw': item['atomic_serial']['surplus_raw'],
                'serial_surplus_usdg': item['atomic_serial']['surplus_usdg'],
                'indep_surplus_raw': item['atomic_indep']['surplus_raw'],
                'indep_surplus_usdg': item['atomic_indep']['surplus_usdg'],
                'slippage_diff_usdg': item['atomic_indep']['diff_serial_vs_indep_usdg'],
                'pool_reserves_before': item['atomic_res_before'],
                'pool_reserves_after': item['atomic_res_after']
            },
            'holding_1h': item['holding_1h'],
            'holding_6h': item['holding_6h'],
            'holding_24h': item['holding_24h'],
            'holding_twap_3parts': item['holding_twap'],
            'risk_metrics': item['risk'],
            'evidence_level': 'COUNTERFACTUAL_HISTORICAL_REPLAY (winner historical event; not our profit)',
            'own_arrival_proven': False,
            'own_actual_profit': None
        }
        f.write(json.dumps(record) + '\n')

print(f"Results written to:\n- {CASES_OUT_PATH}\n- {SUMMARY_OUT_PATH}")
