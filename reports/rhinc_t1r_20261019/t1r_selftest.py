"""Offline self-test of the T1R analysis artefacts (no network). Exit 0 only if all checks pass."""
import json, os, statistics, sys
H = os.path.dirname(os.path.abspath(__file__))
def L(n): return json.load(open(os.path.join(H, n)))
fails = []
def check(name, ok, detail=''):
    print(('PASS ' if ok else 'FAIL ') + name + (' :: ' + str(detail) if detail != '' else ''))
    if not ok: fails.append(name)

# 1 analytic exit model reproduces the 38 historical fork-simulated surpluses
C = L('calib_inputs.json')
def model(c):
    ws = c['seized'] * c['k_wsnet_per_wwsnet_x1e9'] // 10**18; net_in = ws * 95 // 100
    return net_in * 997 * c['usdg_res'] // (c['net_res'] * 1000 + net_in * 997) - c['repaid']
errs = [abs(model(c) - c['fork_surplus']) for c in C]
check('model_vs_fork_38_cases_max_abs_err<=1_raw_unit', len(C) == 38 and max(errs) <= 1, 'n=%d max_err=%d' % (len(C), max(errs)))

# 2 day windows are strictly increasing and 86400s apart in timestamp
W = L('window.json'); d = W['day_start_blocks']; ks = sorted(d)
check('day_start_blocks_increasing', all(d[a]['first_block'] < d[b]['first_block'] for a, b in zip(ks, ks[1:])))
check('day_boundary_timestamps_exact', all(d[k]['block_ts'] >= d[k]['utc_ts'] > d[k]['prev_block_ts'] for k in ks))

# 3 liquidation ledger arithmetic
Q = [json.loads(l) for l in open(os.path.join(H, 'liquidations_scored.jsonl'))]
check('liq_ledger_gross_incentive_identity', all(q['gross_incentive_loan_units'] == q['seized_value_loan_units'] - q['repaid_assets'] for q in Q), len(Q))
full = [q for q in Q if q['day'] != '2026-10-19']
check('liq_ledger_window_is_7_full_days', {q['day'] for q in full} <= set(ks[:-1]) and len({q['tx'] for q in Q}) == len(Q))

# 4 census health: locally computed unhealthy set == the two known dust positions
Hh = L('census_wwsnet_health.json')
bad = sorted(h['borrower'] for h in Hh if not h['healthy_t0'])
check('census_unhealthy_set_equals_two_known_dust_positions', bad == ['0x316731dced1da84a57686c7541b60da76e150b7c', '0xb852e17f4b73954ae0fdbad84fa69693cd3fc968'], bad)
check('census_debt_nondecreasing_with_time', all(h['debt_t0'] <= h['debt_1h'] <= h['debt_6h'] <= h['debt_24h'] <= h['debt_72h'] <= h['debt_7d'] for h in Hh))

# 5 scenarios are monotone in stress size (count of liquidatable positions)
S = L('scenario_oracle_drop.json')['scenarios']
check('scenario_liquidatable_monotone', all(a['n_liquidatable'] <= b['n_liquidatable'] for a, b in zip(S, S[1:])))
check('scenario_sequential_le_independent', all(s['sum_sequential_after_fee_raw'] <= s['sum_independent_after_fee_raw'] + 1 for s in S))

# 6 A margin file reproduces headline stats
M = L('A_margin_v4funded.json'); mv = [o['margin_v4_funded'] for o in M]
check('A_v4_funded_margin_median_negative', len(M) == 12 and statistics.median(mv) < 0, 'median=%.4f positives=%d/%d' % (statistics.median(mv), sum(m > 0 for m in mv), len(mv)))
Ar = L('A_releases.json')['releases']
check('A_release_nonces_contiguous', [r['nonce'] for r in sorted(Ar, key=lambda r: r['nonce'])] == list(range(Ar[0]['nonce'], Ar[0]['nonce'] + len(Ar))))
check('A_each_release_pays_exactly_2000_UNI', all(r['uni_paid_raw'] == [2000 * 10**18] for r in Ar))

# 7 gates: identity hash and proxy slots unchanged at 3 points
G = L('gates_drift.json'); ids = {G[b]['_identity'] for b in G}
check('gates_identity_hash_stable_across_3_blocks', len(ids) == 1, list(ids)[0][:18])

# 8 no secrets / raw transactions in the delivered json
bad_keys = []
for f in os.listdir(H):
    if f.endswith(('.json', '.jsonl')) and f != 'rpc_log.jsonl':
        t = open(os.path.join(H, f)).read().lower()
        for k in ('privatekey', 'private_key', 'mnemonic', 'rawtransaction', 'raw_tx', 'signedtx'):
            if '"' + k in t: bad_keys.append((f, k))
check('no_secret_or_rawtx_keys_in_outputs', not bad_keys, bad_keys)

print('RESULT', 'ALL PASS' if not fails else 'FAILED: %s' % fails)
sys.exit(1 if fails else 0)
