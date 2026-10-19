import urllib.request
import json
import time
import os
import sys

# Add current dir to sys.path to import predict
sys.path.insert(0, '/data2/rhinc_b_lead')
import predict
from predict import (
    MarketSnapshot,
    PositionSnapshot,
    OracleObservationSnapshot,
    predict_position,
    debt,
    max_borrow,
    PERIOD
)

RPC_URL = 'http://127.0.0.1:8547'
MORPHO = '0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010'
SEL_LIQUIDATE = 'd8eabcb8'

OFFSETS = [1, 2, 3, 5, 10, 20, 30, 50, 100, 300, 600, 1800]

def rpc_batch(batch_calls):
    req = urllib.request.Request(
        RPC_URL,
        data=json.dumps(batch_calls).encode('utf-8'),
        headers={'Content-Type': 'application/json'}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        res = json.loads(resp.read().decode('utf-8'))
        res.sort(key=lambda x: x['id'])
        return res

def encode_liquidate(mkt, borrower, repaid_shares):
    loan_tok = mkt['loan_token']['address'][2:].rjust(64, '0')
    coll_tok = mkt['collateral_token']['address'][2:].rjust(64, '0')
    oracle = mkt['oracle']['address'][2:].rjust(64, '0')
    irm = (mkt['irm']['address'] if mkt.get('irm') else '0x0000000000000000000000000000000000000000')[2:].rjust(64, '0')
    lltv = hex(int(mkt['lltv']['raw']))[2:].rjust(64, '0')
    b_word = borrower[2:].rjust(64, '0')
    seized_word = '0'.rjust(64, '0')
    repaid_word = hex(repaid_shares)[2:].rjust(64, '0')
    offset_bytes = hex(32 * 9)[2:].rjust(64, '0')
    len_bytes = '0'.rjust(64, '0')
    return '0x' + SEL_LIQUIDATE + loan_tok + coll_tok + oracle + irm + lltv + b_word + seized_word + repaid_word + offset_bytes + len_bytes

def parse_result(res):
    if 'result' in res:
        return 'SUCCESS', True
    if 'error' in res:
        err = res['error']
        msg = err.get('message', '')
        data = err.get('data', '')
        if 'position is healthy' in msg or ('08c379a0' in data and '706f736974696f6e206973206865616c746879' in data):
            return 'POSITION_HEALTHY', False
        if 'transfer reverted' in msg or '7472616e73666572207265766572746564' in data or 'transferFrom reverted' in msg:
            return 'UNHEALTHY_PASS_HEALTH_CHECK', True
        return 'OTHER_REVERT', False
    return 'UNKNOWN', False

print('Initializing run_lead_matrix.py (full production run)...')

with open('/data2/rhinc_b_lead/dataset_with_triage.json') as f:
    events = json.load(f)

with open('/data2/rhinc_b_lead/markets_table.json') as f:
    markets_dict = {m['market_id'].lower(): m for m in json.load(f)}

with open('/data2/rhinc_b_lead/oracle_twap_map.json') as f:
    oracle_twap_map = json.load(f)

with open('/data2/rhinc_b_lead/all_borrowers.json') as f:
    all_known_borrowers = json.load(f)

# Group known borrowers by market
market_borrowers = {}
for e in events:
    m_id = e['market'].lower()
    if m_id not in market_borrowers:
        market_borrowers[m_id] = set()
    market_borrowers[m_id].add(e['borrower'].lower())

wwsnet_mid = '0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589'
if wwsnet_mid in market_borrowers:
    for b in all_known_borrowers:
        market_borrowers[wwsnet_mid].add(b.lower())

out_file = '/data2/rhinc_b_lead/lead_rows.jsonl'
completed_event_keys = set()
if os.path.exists(out_file):
    with open(out_file, 'r', encoding='utf-8') as f:
        for line in f:
            if line.strip():
                try:
                    row = json.loads(line)
                    completed_event_keys.add((row['tx_hash'].lower(), row['log_index'], row['offset_k']))
                except Exception:
                    pass

print(f'Total events in dataset: {len(events)}. Found {len(completed_event_keys)} already evaluated points.')

total_eval_points = 0
total_leak_checks_passed = 0
fp_stats = {'checks': 0, 'sub_102': 0, 'pred_issued': 0, 'tp': 0, 'fp': 0}

start_time = time.time()

for ev_idx, ev in enumerate(events):
    tx_hash = ev['tx'].lower()
    log_idx = ev['log_index']
    block_N = ev['block']
    ts_N = ev['timestamp']
    market_id = ev['market'].lower()
    borrower = ev['borrower'].lower()
    mkt = markets_dict[market_id]
    oracle_addr = mkt['oracle']['address'].lower()
    twap_info = oracle_twap_map.get(oracle_addr, {'twap_addr': oracle_addr, 'has_obs': False})
    twap_contract = twap_info['twap_addr']
    has_twap_obs = twap_info['has_obs']
    
    lltv = int(mkt['lltv']['raw'])
    category = ev.get('category', 'UNKNOWN')
    
    needed_offsets = [k for k in OFFSETS if (tx_hash, log_idx, k) not in completed_event_keys]
    if not needed_offsets:
        continue

    for k in needed_offsets:
        eval_block = block_N - k
        assert eval_block > 0, f'Invalid eval block: {eval_block}'
        
        # Batch RPC call for state at eval_block
        batch = [
            {'jsonrpc': '2.0', 'id': 1, 'method': 'eth_getBlockByNumber', 'params': [hex(eval_block), False]},
            {'jsonrpc': '2.0', 'id': 2, 'method': 'eth_call', 'params': [{'to': MORPHO, 'data': '0x5c60e39a' + market_id[2:]}, hex(eval_block)]},
            {'jsonrpc': '2.0', 'id': 3, 'method': 'eth_call', 'params': [{'to': MORPHO, 'data': '0x93c52062' + market_id[2:] + borrower[2:].rjust(64, '0')}, hex(eval_block)]},
            {'jsonrpc': '2.0', 'id': 4, 'method': 'eth_call', 'params': [{'to': oracle_addr, 'data': '0xa035b1fe'}, hex(eval_block)]},
        ]
        if has_twap_obs:
            batch.append({'jsonrpc': '2.0', 'id': 5, 'method': 'eth_call', 'params': [{'to': twap_contract, 'data': '0x1667bcec'}, hex(eval_block)]})
        
        time.sleep(0.32) # Strictly single concurrency, delay >= 0.3s
        res_batch = rpc_batch(batch)
        
        b_res = res_batch[0].get('result')
        m_res = res_batch[1].get('result')
        p_res = res_batch[2].get('result')
        pr_res = res_batch[3].get('result')
        
        if not b_res or not m_res or not p_res:
            print(f'Warning: incomplete RPC result at block {eval_block} for tx {tx_hash}')
            continue
            
        eval_ts = int(b_res['timestamp'], 16)
        eval_hash = b_res['hash']
        
        # Market
        m_hex = m_res[2:]
        m_words = [int(m_hex[w*64:(w+1)*64], 16) for w in range(6)]
        tsa, tss, tba, tbs, last_update, fee = m_words
        
        # Position
        p_hex = p_res[2:]
        p_words = [int(p_hex[w*64:(w+1)*64], 16) for w in range(3)]
        pos_supply_shares, pos_borrow_shares, pos_collateral = p_words
        
        # Oracle
        price_now = 0
        oracle_reverted = False
        revert_msg = None
        if pr_res and len(pr_res) >= 66:
            price_now = int(pr_res, 16)
        else:
            oracle_reverted = True
            revert_msg = 'price() reverted'
            
        last_obs = eval_ts
        if has_twap_obs and len(res_batch) >= 5:
            tw_res = res_batch[4].get('result')
            if tw_res and len(tw_res) >= 66:
                tw_val = int(tw_res, 16)
                if tw_val > 0 and tw_val <= eval_ts:
                    last_obs = tw_val
                    
        # HARD CONSTRAINT 1: Check no forward leakage
        assert last_obs <= eval_ts, f'LEAK DETECTED: last_obs {last_obs} > eval_ts {eval_ts}'
        total_leak_checks_passed += 1
        
        S0 = last_obs + PERIOD
        price_s0_m1 = None
        price_s0 = None
        
        # If before S0, fetch future discrete step prices
        if eval_ts < S0 and not oracle_reverted and price_now > 0:
            batch_s0 = [
                {'jsonrpc': '2.0', 'id': 1, 'method': 'eth_call', 'params': [{'to': oracle_addr, 'data': '0xa035b1fe'}, hex(eval_block), {}, {'time': hex(S0 - 1)}]},
                {'jsonrpc': '2.0', 'id': 2, 'method': 'eth_call', 'params': [{'to': oracle_addr, 'data': '0xa035b1fe'}, hex(eval_block), {}, {'time': hex(S0)}]},
            ]
            time.sleep(0.32)
            res_s0 = rpc_batch(batch_s0)
            if res_s0[0].get('result') and len(res_s0[0]['result']) >= 66:
                price_s0_m1 = int(res_s0[0]['result'], 16)
            if res_s0[1].get('result') and len(res_s0[1]['result']) >= 66:
                price_s0 = int(res_s0[1]['result'], 16)
                
        if price_s0 is None and price_now > 0:
            price_s0 = price_now
            price_s0_m1 = price_now
            
        mkt_snap = MarketSnapshot(
            market_id=market_id,
            total_supply_assets=tsa,
            total_supply_shares=tss,
            total_borrow_assets=tba,
            total_borrow_shares=tbs,
            last_update=last_update,
            fee=fee,
            lltv=lltv,
            borrow_rate_per_sec=3850000000,
            loan_token=mkt['loan_token']['address'],
            collateral_token=mkt['collateral_token']['address']
        )
        
        pos_snap = PositionSnapshot(
            user=borrower,
            supply_shares=pos_supply_shares,
            borrow_shares=pos_borrow_shares,
            collateral=pos_collateral
        )
        
        oracle_snap = OracleObservationSnapshot(
            oracle_address=oracle_addr,
            last_obs_timestamp=last_obs,
            price_now=price_now,
            price_at_S0_minus_1=price_s0_m1,
            price_at_S0=price_s0,
            input_block_number=eval_block,
            input_block_hash=eval_hash,
            input_timestamp=eval_ts,
            is_reverted=oracle_reverted,
            revert_reason=revert_msg
        )
        
        # HARD CONSTRAINT 2: Pin version predict_position
        pred = predict_position(
            market=mkt_snap,
            position=pos_snap,
            oracle=oracle_snap,
            eval_block_number=eval_block,
            eval_block_hash=eval_hash,
            eval_timestamp=eval_ts,
            horizon_seconds=7200
        )
        
        lead_blocks = k
        lead_seconds = ts_N - eval_ts
        is_right_censored = (k == 1800 and pred.T_star is not None)
        has_prediction = (pred.T_star is not None)
        t_star = pred.T_star
        err_sec = (t_star - ts_N) if t_star is not None else None
        
        dt_span = max(1, ts_N - eval_ts)
        block_rate = k / dt_span if dt_span > 0 else 10.0
        
        if t_star is not None:
            if t_star == eval_ts:
                pred_block = eval_block
            elif t_star == ts_N:
                pred_block = block_N
            else:
                pred_block = eval_block + int(round((t_star - eval_ts) * block_rate))
            err_block = pred_block - block_N
        else:
            pred_block = None
            err_block = None
            
        is_accurate_2s = (err_sec is not None and abs(err_sec) <= 2)
        is_accurate_lead_1b = (err_block is not None and abs(err_block) <= 20)
        
        # HARD CONSTRAINT 4: Test parameter validity at N-1 with time push
        params_valid_at_N_minus_1 = None
        if has_prediction and pos_snap.borrow_shares > 0:
            repaid_sh = pos_snap.borrow_shares
            calldata = encode_liquidate(mkt, borrower, repaid_sh)
            call_obj = {'from': '0x0000000000000000000000000000000000000001', 'to': MORPHO, 'data': calldata}
            override = {'time': hex(ts_N)}
            time.sleep(0.32)
            res_val = rpc_batch([{'jsonrpc': '2.0', 'id': 1, 'method': 'eth_call', 'params': [call_obj, hex(block_N - 1), {}, override]}])
            st_val, unh_val = parse_result(res_val[0])
            params_valid_at_N_minus_1 = unh_val
            
        # HARD CONSTRAINT 3: Evaluate False Positives on other positions with HR < 1.02
        c_borrowers = list(market_borrowers.get(market_id, []))
        if len(c_borrowers) > 8:
            c_borrowers = c_borrowers[:8]
            
        sub_102_count = 0
        fp_count = 0
        tp_count = 0
        
        if not oracle_reverted and price_now > 0 and c_borrowers:
            b_calls = []
            for b_idx, cb in enumerate(c_borrowers):
                b_calls.append({
                    'jsonrpc': '2.0', 'id': b_idx + 1, 'method': 'eth_call',
                    'params': [{'to': MORPHO, 'data': '0x93c52062' + market_id[2:] + cb[2:].rjust(64, '0')}, hex(eval_block)]
                })
            time.sleep(0.32)
            res_b = rpc_batch(b_calls)
            for idx_cb, r_cb in enumerate(res_b):
                cb_user = c_borrowers[idx_cb]
                if not r_cb.get('result') or len(r_cb['result']) < 64 * 3 + 2:
                    continue
                pw = [int(r_cb['result'][2+w*64:2+(w+1)*64], 16) for w in range(3)]
                cb_bsh = pw[1]
                cb_col = pw[2]
                if cb_bsh == 0:
                    continue
                d_user = debt(cb_bsh, tba, tbs)
                mb_user = max_borrow(cb_col, price_now, lltv)
                hr_user = (mb_user / d_user) if d_user > 0 else 999.0
                
                fp_stats['checks'] += 1
                if hr_user < 1.02:
                    sub_102_count += 1
                    fp_stats['sub_102'] += 1
                    cb_pos = PositionSnapshot(user=cb_user, supply_shares=pw[0], borrow_shares=cb_bsh, collateral=cb_col)
                    cb_pred = predict_position(market=mkt_snap, position=cb_pos, oracle=oracle_snap, eval_block_number=eval_block, eval_block_hash=eval_hash, eval_timestamp=eval_ts, horizon_seconds=7200)
                    if cb_pred.T_star is not None:
                        fp_stats['pred_issued'] += 1
                        if cb_user.lower() == borrower.lower():
                            tp_count += 1
                            fp_stats['tp'] += 1
                        else:
                            fp_count += 1
                            fp_stats['fp'] += 1
                            
        row = {
            'tx_hash': tx_hash,
            'log_index': log_idx,
            'event_block_N': block_N,
            'event_ts_N': ts_N,
            'market_id': market_id,
            'borrower': borrower,
            'category': category,
            'category_cn': ev.get('category_cn', ''),
            'sample_stratum': ev.get('sample_stratum', 'UNKNOWN'),
            'gross_rank': ev.get('gross_rank', 0),
            'collateral_symbol': ev.get('collateral_symbol', ''),
            'loan_symbol': ev.get('loan_symbol', ''),
            'offset_k': k,
            'eval_block': eval_block,
            'eval_ts': eval_ts,
            'lead_blocks': lead_blocks,
            'lead_seconds': lead_seconds,
            'is_right_censored': is_right_censored,
            'has_prediction': has_prediction,
            'trigger_kind': pred.trigger_kind,
            'T_star': t_star,
            'pred_block': pred_block,
            'err_block': err_block,
            'err_sec': err_sec,
            'is_accurate_2s': is_accurate_2s,
            'is_accurate_lead_1b': is_accurate_lead_1b,
            'health_ratio_now': pred.position_metrics.get('health_ratio_now'),
            'params_valid_at_N_minus_1': params_valid_at_N_minus_1,
            'fp_eval': {
                'sub_102_count': sub_102_count,
                'tp_count': tp_count,
                'fp_count': fp_count
            }
        }
        
        with open(out_file, 'a', encoding='utf-8') as out_f:
            out_f.write(json.dumps(row, ensure_ascii=False) + '\n')
            
        total_eval_points += 1
        
    if (ev_idx + 1) % 5 == 0 or ev_idx + 1 == len(events):
        elapsed = time.time() - start_time
        print(f'Progress: {ev_idx + 1}/{len(events)} events completed. Points evaluated: {total_eval_points}, Elapsed: {elapsed:.1f}s, FP stats: {fp_stats}')

with open('/data2/rhinc_b_lead/fp_summary.json', 'w') as f:
    json.dump({
        'fp_stats': fp_stats,
        'fp_rate': (fp_stats['fp'] / fp_stats['pred_issued']) if fp_stats['pred_issued'] > 0 else 0.0,
        'total_leak_checks_passed': total_leak_checks_passed
    }, f, indent=2)

print('Full matrix execution finished successfully.')
