"""Fetch V2 pool reserves for the 102 target blocks (+1h, +6h, +24h).
Writes results to reports/rhinc_t1r_20261019/CAP_B/v2_reserves_holding.json
"""
import sys, os, json, time
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
from cap_b_rpc import call

PAIR_V2 = "0x59F95461E68e0c77605299791E1449f175165B54"
DATA_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "v2_reserves_holding.json")
META_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "case_blocks_meta.json")
HOURLY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "oracle_pair_hourly.json")

with open(META_PATH) as f:
    case_meta = json.load(f)

with open(HOURLY_PATH) as f:
    hourly = sorted(json.load(f), key=lambda h: h['ts'])

def get_block_for_ts(target_ts):
    for i in range(len(hourly)-1):
        h0 = hourly[i]
        h1 = hourly[i+1]
        if h0['ts'] <= target_ts <= h1['ts']:
            ratio = (target_ts - h0['ts']) / (h1['ts'] - h0['ts'])
            return int(h0['block'] + ratio * (h1['block'] - h0['block']))
    return hourly[-1]['block']

# Prepare target map
targets = {}
for blk_str, meta in case_meta.items():
    b0 = int(blk_str)
    ts0 = meta['ts']
    targets[b0] = {
        'ts0': ts0,
        '1h': {'ts': ts0 + 3600, 'block': get_block_for_ts(ts0 + 3600)},
        '6h': {'ts': ts0 + 21600, 'block': get_block_for_ts(ts0 + 21600)},
        '24h': {'ts': ts0 + 86400, 'block': get_block_for_ts(ts0 + 86400)},
    }

# Load existing results if any
reserves_cache = {}
if os.path.exists(DATA_PATH):
    try:
        with open(DATA_PATH) as f:
            reserves_cache = json.load(f)
    except Exception:
        pass

# Collect all blocks to fetch
all_target_blocks = set()
for b0, data in targets.items():
    for horizon in ['1h', '6h', '24h']:
        all_target_blocks.add(data[horizon]['block'])

sorted_blocks = sorted(all_target_blocks)
print(f"Total target blocks: {len(sorted_blocks)}, cached: {len(reserves_cache)}")

count_fetched = 0
for i, blk in enumerate(sorted_blocks):
    blk_key = str(blk)
    if blk_key in reserves_cache:
        continue
    
    # RPC eth_call getReserves
    # 0x0902f1ac
    res = call('eth_call', [{'to': PAIR_V2, 'data': '0x0902f1ac'}, hex(blk)], f'reserves_{blk}')
    data = res[2:]
    r0 = int(data[0:64], 16) # usdg
    r1 = int(data[64:128], 16) # net
    block_ts_last = int(data[128:192], 16)
    
    reserves_cache[blk_key] = {
        'block': blk,
        'usdg_res': r0,
        'net_res': r1,
        'block_ts_last': block_ts_last
    }
    count_fetched += 1
    if count_fetched % 10 == 0 or count_fetched == len(sorted_blocks):
        print(f"[{count_fetched}/{len(sorted_blocks)}] Block {blk}: usdg={r0}, net={r1}")
        with open(DATA_PATH, 'w') as f:
            json.dump(reserves_cache, f, indent=2)

# Final save
with open(DATA_PATH, 'w') as f:
    json.dump(reserves_cache, f, indent=2)

# Also save the mapped targets
MAP_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "targets_map.json")
with open(MAP_PATH, 'w') as f:
    json.dump(targets, f, indent=2)

print(f"Done. Successfully cached {len(reserves_cache)} block reserves.")
