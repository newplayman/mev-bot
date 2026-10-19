import os, sys, json, time
from Crypto.Hash import keccak

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from b_rpc import call, rpc, count

FREEZE_BLOCK = 92414432
MORPHO = '0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010'
USDG = '0x5fc5360d0400a0fd4f2af552add042d716f1d168'.lower()
WETH = '0x0bd7d308f8e1639fab988df18a8011f41eacad73'.lower()
V2_FACTORY = '0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f'.lower()
V3_FACTORY = '0x1f7d7550b1b028f7571e69a784071f0205fd2efa'.lower()

ZERO_ADDR = '0x0000000000000000000000000000000000000000'

def k256(data_bytes):
    return '0x' + keccak.new(digest_bits=256, data=data_bytes).hexdigest()

def clean_addr(val):
    if not val:
        return ZERO_ADDR
    if len(val) >= 40:
        return ('0x' + val[-40:]).lower()
    return ZERO_ADDR

def dec_str(hex_val):
    if not hex_val or hex_val == '0x':
        return None
    try:
        raw = bytes.fromhex(hex_val[2:])
        if len(raw) >= 64:
            length = int.from_bytes(raw[32:64], 'big')
            return raw[64:64+length].decode('utf-8', errors='replace').strip('\x00')
        return raw.rstrip(b'\x00').decode('utf-8', errors='replace')
    except Exception:
        return None

token_cache = {}
code_cache = {}
storage_cache = {}
v2_cache = {}
v3_cache = {}

def get_code(addr):
    addr = clean_addr(addr)
    if addr == ZERO_ADDR:
        return '0x'
    if addr not in code_cache:
        try:
            code = call('eth_getCode', [addr, hex(FREEZE_BLOCK)], label=f'code_{addr[:10]}')
            code_cache[addr] = code
        except Exception as e:
            print(f"Error getting code for {addr}: {e}")
            code_cache[addr] = '0x'
    return code_cache[addr]

def get_storage(addr, slot):
    addr = clean_addr(addr)
    key = (addr, slot.lower())
    if key not in storage_cache:
        try:
            val = call('eth_getStorageAt', [addr, slot, hex(FREEZE_BLOCK)], label=f'slot_{addr[:10]}')
            storage_cache[key] = val
        except Exception as e:
            print(f"Error getting storage {slot} for {addr}: {e}")
            storage_cache[key] = '0x0'
    return storage_cache[key]

def safe_call(to, data, label=""):
    try:
        return call('eth_call', [{'to': to, 'data': data}, hex(FREEZE_BLOCK)], label=label)
    except Exception:
        return None

def get_token_info(token_addr):
    token_addr = clean_addr(token_addr)
    if token_addr == ZERO_ADDR:
        return {
            'address': ZERO_ADDR,
            'name': 'None / Zero Address',
            'symbol': 'NONE',
            'decimals': 0,
            'is_proxy': False,
            'implementation': None,
            'codehash': None,
            'impl_codehash': None
        }
    if token_addr in token_cache:
        return token_cache[token_addr]

    code = get_code(token_addr)
    code_bytes = bytes.fromhex(code[2:]) if len(code) > 2 else b''
    codehash = k256(code_bytes) if code_bytes else None

    # Name: 0x06fdde03
    name_hex = safe_call(token_addr, '0x06fdde03', label=f'name_{token_addr[:8]}')
    name = dec_str(name_hex)

    # Symbol: 0x95d89b41
    sym_hex = safe_call(token_addr, '0x95d89b41', label=f'symbol_{token_addr[:8]}')
    symbol = dec_str(sym_hex)

    # Decimals: 0x313ce567
    dec_hex = safe_call(token_addr, '0x313ce567', label=f'dec_{token_addr[:8]}')
    decimals = None
    if dec_hex and len(dec_hex) > 2:
        try:
            decimals = int(dec_hex, 16)
        except Exception:
            pass

    # Proxy detection
    is_proxy = False
    impl_addr = None
    impl_codehash = None

    # 1. EIP-1967 Implementation Slot
    slot_1967 = '0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc'
    s_val = get_storage(token_addr, slot_1967)
    cand = clean_addr(s_val)
    if cand != ZERO_ADDR:
        cand_code = get_code(cand)
        if len(cand_code) > 2:
            is_proxy = True
            impl_addr = cand
            impl_codehash = k256(bytes.fromhex(cand_code[2:]))

    # 2. EIP-1967 Beacon Slot
    if not is_proxy:
        beacon_slot = '0xa3f0ad74e5423aebfd80d3ef4346578335a9a72aeaee59ff6cb3582b35133d50'
        b_val = get_storage(token_addr, beacon_slot)
        beacon_addr = clean_addr(b_val)
        if beacon_addr != ZERO_ADDR:
            r = safe_call(beacon_addr, '0x5c60da1b', label=f'beacon_impl_{token_addr[:8]}')
            cand = clean_addr(r)
            if cand != ZERO_ADDR:
                cand_code = get_code(cand)
                if len(cand_code) > 2:
                    is_proxy = True
                    impl_addr = cand
                    impl_codehash = k256(bytes.fromhex(cand_code[2:]))

    # 3. OZ legacy slot
    if not is_proxy:
        oz_slot = '0x7050c9e0f4ca769c69bd3a8ef740bc37934f8e2c036e5a723fd8ee048ed3f8c3'
        s_val = get_storage(token_addr, oz_slot)
        cand = clean_addr(s_val)
        if cand != ZERO_ADDR:
            cand_code = get_code(cand)
            if len(cand_code) > 2:
                is_proxy = True
                impl_addr = cand
                impl_codehash = k256(bytes.fromhex(cand_code[2:]))

    # 4. Direct implementation() call
    if not is_proxy:
        r = safe_call(token_addr, '0x5c60da1b', label=f'impl_{token_addr[:8]}')
        cand = clean_addr(r)
        if cand != ZERO_ADDR:
            cand_code = get_code(cand)
            if len(cand_code) > 2:
                is_proxy = True
                impl_addr = cand
                impl_codehash = k256(bytes.fromhex(cand_code[2:]))

    info = {
        'address': token_addr,
        'name': name,
        'symbol': symbol,
        'decimals': decimals,
        'is_proxy': is_proxy,
        'implementation': impl_addr,
        'codehash': codehash,
        'impl_codehash': impl_codehash
    }
    token_cache[token_addr] = info
    return info

def get_v2_pool(token_a, token_b):
    token_a = clean_addr(token_a)
    token_b = clean_addr(token_b)
    if token_a == ZERO_ADDR or token_b == ZERO_ADDR or token_a == token_b:
        return "无直连池"
    pair_key = tuple(sorted([token_a, token_b]))
    if pair_key in v2_cache:
        cached = v2_cache[pair_key]
        if isinstance(cached, dict):
            # adjust reserves based on token_a
            if cached.get('token0') == token_a:
                return {
                    'pair': cached['pair'],
                    'reserve_collateral': cached['reserve0'],
                    'reserve_counter': cached['reserve1']
                }
            else:
                return {
                    'pair': cached['pair'],
                    'reserve_collateral': cached['reserve1'],
                    'reserve_counter': cached['reserve0']
                }
        return cached

    data = '0xe6a43905' + token_a[2:].rjust(64, '0') + token_b[2:].rjust(64, '0')
    r = safe_call(V2_FACTORY, data, label=f'v2_pair_{token_a[:6]}_{token_b[:6]}')
    pair = clean_addr(r)
    if pair == ZERO_ADDR:
        v2_cache[pair_key] = "无直连池"
        return "无直连池"
    p_code = get_code(pair)
    if len(p_code) <= 2:
        v2_cache[pair_key] = "无直连池"
        return "无直连池"
    
    # Read reserves: getReserves() selector 0x0902f1ac
    r_data = safe_call(pair, '0x0902f1ac', label=f'v2_res_{pair[:8]}')
    if not r_data or len(r_data) < 130:
        res = {
            'pair': pair,
            'status': 'exists_uninitialized_or_reverted',
            'reserve_collateral': 0,
            'reserve_counter': 0
        }
        v2_cache[pair_key] = res
        return res

    raw = r_data[2:]
    res0 = int(raw[0:64], 16)
    res1 = int(raw[64:128], 16)
    
    # Read token0: selector 0x0dfe1681
    t0_data = safe_call(pair, '0x0dfe1681', label=f'v2_t0_{pair[:8]}')
    t0 = clean_addr(t0_data)
    
    v2_cache[pair_key] = {
        'pair': pair,
        'token0': t0,
        'reserve0': res0,
        'reserve1': res1
    }

    if t0 == token_a:
        return {
            'pair': pair,
            'reserve_collateral': res0,
            'reserve_counter': res1
        }
    else:
        return {
            'pair': pair,
            'reserve_collateral': res1,
            'reserve_counter': res0
        }

def get_v3_pools(token_a, token_b):
    token_a = clean_addr(token_a)
    token_b = clean_addr(token_b)
    if token_a == ZERO_ADDR or token_b == ZERO_ADDR or token_a == token_b:
        return "无直连池"
    pair_key = tuple(sorted([token_a, token_b]))
    if pair_key in v3_cache:
        return v3_cache[pair_key]
    
    fee_tiers = [100, 500, 3000, 10000]
    valid_pools = []
    
    for fee in fee_tiers:
        fee_hex = hex(fee)[2:].rjust(64, '0')
        data = '0x1698ee82' + token_a[2:].rjust(64, '0') + token_b[2:].rjust(64, '0') + fee_hex
        r = safe_call(V3_FACTORY, data, label=f'v3_pool_{token_a[:6]}_{token_b[:6]}_{fee}')
        pool = clean_addr(r)
        if pool == ZERO_ADDR:
            continue
        p_code = get_code(pool)
        if len(p_code) <= 2:
            continue
        
        # Read liquidity: selector 0x1a686502
        liq_data = safe_call(pool, '0x1a686502', label=f'v3_liq_{pool[:8]}')
        liquidity = int(liq_data, 16) if liq_data and len(liq_data) > 2 else 0
        
        # Read slot0: selector 0x3850c7bd
        slot0_data = safe_call(pool, '0x3850c7bd', label=f'v3_s0_{pool[:8]}')
        sqrtPriceX96 = 0
        tick = 0
        if slot0_data and len(slot0_data) >= 130:
            raw = slot0_data[2:]
            sqrtPriceX96 = int(raw[0:64], 16)
            tick_u = int(raw[64:128], 16)
            tick = tick_u if tick_u < (1 << 23) else tick_u - (1 << 24)
        
        valid_pools.append({
            'pool': pool,
            'fee': fee,
            'liquidity': str(liquidity),
            'sqrtPriceX96': str(sqrtPriceX96),
            'tick': tick
        })
            
    res = valid_pools if valid_pools else "无直连池"
    v3_cache[pair_key] = res
    return res

def calculate_lif(lltv):
    lltv_f = lltv / 1e18
    denom = 1.0 - 0.3 * (1.0 - lltv_f)
    if denom <= 0:
        return 1.15
    return min(1.15, 1.0 / denom)

def load_liquidation_stats():
    liq_file = os.path.join(HERE, '..', 'liquidations_scored.jsonl')
    stats_7d = {}
    stats_total = {}
    if os.path.exists(liq_file):
        with open(liq_file) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                item = json.loads(line)
                m = item['market'].lower()
                stats_total[m] = stats_total.get(m, 0) + 1
                if item.get('day') != '2026-10-19':
                    stats_7d[m] = stats_7d.get(m, 0) + 1
    return stats_7d, stats_total

def main():
    logs_file = os.path.join(HERE, 'create_market_logs.json')
    if not os.path.exists(logs_file):
        print(f"Error: {logs_file} does not exist!")
        return

    with open(logs_file) as f:
        data = json.load(f)

    logs = data.get('logs', [])
    print(f"Loaded {len(logs)} CreateMarket logs.")

    stats_7d, stats_total = load_liquidation_stats()

    unique_markets = {}
    for log in logs:
        mid = log['topics'][1].lower()
        if mid not in unique_markets:
            raw = log['data'][2:]
            words = [raw[i:i+64] for i in range(0, len(raw), 64)]
            loan = clean_addr(words[0])
            coll = clean_addr(words[1])
            oracle = clean_addr(words[2])
            irm = clean_addr(words[3])
            lltv = int(words[4], 16)
            unique_markets[mid] = {
                'market_id': mid,
                'created_block': int(log['blockNumber'], 16),
                'created_tx': log['transactionHash'],
                'loan_addr': loan,
                'coll_addr': coll,
                'oracle_addr': oracle,
                'irm_addr': irm,
                'lltv': lltv
            }

    print(f"Total unique markets: {len(unique_markets)}")

    partial_file = os.path.join(HERE, 'markets_table_partial.json')
    final_file = os.path.join(HERE, 'markets_table.json')
    
    processed_dict = {}
    if os.path.exists(partial_file):
        try:
            with open(partial_file, 'r', encoding='utf-8') as f:
                prev_list = json.load(f)
                for item in prev_list:
                    processed_dict[item['market_id']] = item
            print(f"Resuming from partial file with {len(processed_dict)} markets already processed.")
        except Exception as e:
            print(f"Error loading partial: {e}")

    # Well-known test results from SPEC_RUN / audits
    KNOWN_COLLATERAL_ASSESSMENTS = {
        '0x63c12667638f2ae6fc6ae09b43d98ec84a8586ea': { # wwsNET
            'transfer_tax': '底层NET存在转账税，实际到账扣除',
            'exit_viability': '已实测（RhMorphoWwsNetExecutor / unstake / V2出口），可闭合退出'
        }
    }

    total_count = len(unique_markets)
    for idx, (mid, m) in enumerate(unique_markets.items()):
        if mid in processed_dict:
            continue
            
        print(f"Processing market [{idx+1}/{total_count}]: {mid[:10]}... (RPC calls: {count()})")
        
        # 1. Tokens info
        loan_info = get_token_info(m['loan_addr'])
        coll_info = get_token_info(m['coll_addr'])
        
        # 2. Oracle & IRM codehash
        oracle_code = get_code(m['oracle_addr'])
        oracle_codehash = k256(bytes.fromhex(oracle_code[2:])) if len(oracle_code) > 2 else None

        irm_code = get_code(m['irm_addr'])
        irm_codehash = k256(bytes.fromhex(irm_code[2:])) if len(irm_code) > 2 else None

        # 3. LLTV & LIF
        lltv = m['lltv']
        lif = calculate_lif(lltv)

        # 4. Freeze state: call Morpho.market(mid) -> selector 0x5c60e39a
        st_data = safe_call(MORPHO, '0x5c60e39a' + mid[2:], label=f'mkt_st_{mid[:8]}')
        if st_data and len(st_data) >= 2 + 6 * 64:
            st_words = [st_data[2+i*64:2+(i+1)*64] for i in range(6)]
            state = {
                'totalSupplyAssets': str(int(st_words[0], 16)),
                'totalSupplyShares': str(int(st_words[1], 16)),
                'totalBorrowAssets': str(int(st_words[2], 16)),
                'totalBorrowShares': str(int(st_words[3], 16)),
                'lastUpdate': int(st_words[4], 16),
                'fee': int(st_words[5], 16)
            }
        else:
            state = {
                'totalSupplyAssets': "0",
                'totalSupplyShares': "0",
                'totalBorrowAssets': "0",
                'totalBorrowShares': "0",
                'lastUpdate': 0,
                'fee': 0
            }

        # 5. Direct pools for collateral (against USDG and WETH)
        coll_addr = m['coll_addr']
        v2_usdg = get_v2_pool(coll_addr, USDG)
        v2_weth = get_v2_pool(coll_addr, WETH)
        v3_usdg = get_v3_pools(coll_addr, USDG)
        v3_weth = get_v3_pools(coll_addr, WETH)

        # 6. Assessments
        assessment = KNOWN_COLLATERAL_ASSESSMENTS.get(coll_addr, {
            'transfer_tax': 'UNKNOWN',
            'exit_viability': 'UNKNOWN'
        })

        # 7. Liquidations count
        liq_7d = stats_7d.get(mid, 0)
        liq_total = stats_total.get(mid, 0)

        market_entry = {
            'market_id': mid,
            'created_block': m['created_block'],
            'created_tx': m['created_tx'],
            'loan_token': loan_info,
            'collateral_token': coll_info,
            'oracle': {
                'address': m['oracle_addr'],
                'codehash': oracle_codehash
            },
            'irm': {
                'address': m['irm_addr'],
                'codehash': irm_codehash
            },
            'lltv': {
                'raw': str(lltv),
                'wad': lltv,
                'pct': f"{lltv / 1e16:.2f}%" if lltv > 0 else "0%"
            },
            'lif': {
                'value': lif,
                'formatted': f"{lif:.4f}",
                'formula': "min(1.15, 1/(1-0.3*(1-LLTV)))"
            },
            'freeze_state': state,
            'direct_pools': {
                'v2_usdg': v2_usdg,
                'v2_weth': v2_weth,
                'v3_usdg': v3_usdg,
                'v3_weth': v3_weth
            },
            'collateral_assessment': assessment,
            'liquidations_count_7d': liq_7d,
            'liquidations_count_total': liq_total
        }
        processed_dict[mid] = market_entry

        # Save checkpoint periodically
        if len(processed_dict) % 5 == 0 or len(processed_dict) == total_count:
            ordered_list = [processed_dict[k] for k in unique_markets.keys() if k in processed_dict]
            temp_p = partial_file + '.tmp'
            with open(temp_p, 'w', encoding='utf-8') as f:
                json.dump(ordered_list, f, indent=2, ensure_ascii=False)
            os.replace(temp_p, partial_file)
            print(f"Checkpoint saved: {len(processed_dict)}/{total_count} markets processed.", flush=True)

    # Final save
    final_list = [processed_dict[k] for k in unique_markets.keys()]
    temp_f = final_file + '.tmp'
    with open(temp_f, 'w', encoding='utf-8') as f:
        json.dump(final_list, f, indent=2, ensure_ascii=False)
    os.replace(temp_f, final_file)
    print(f"\nAll {len(final_list)} markets processed and saved to {final_file}!")

if __name__ == '__main__':
    main()
