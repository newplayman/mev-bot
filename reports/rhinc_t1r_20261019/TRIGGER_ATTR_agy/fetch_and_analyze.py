"""
Phase 1: Fetch all debug_traceBlockByNumber (callTracer) and eth_getBlockReceipts for all blocks N and N-1.
Record RPC logs with single concurrency, >= 0.3s delay.
"""
import json, time, os, gzip, requests

RPC_URL = 'http://127.0.0.1:8547'
OUT_DIR = '/data2/t1r-trigger-attr-20261019'
TRACES_DIR = OUT_DIR + '/traces'
RECEIPTS_DIR = OUT_DIR + '/receipts'
os.makedirs(TRACES_DIR, exist_ok=True)
os.makedirs(RECEIPTS_DIR, exist_ok=True)

RPC_LOG_PATH = OUT_DIR + '/rpc_log.jsonl'
rpc_log_file = open(RPC_LOG_PATH, 'a')

def rpc_call(method, params):
    t0 = time.time()
    payload = {'jsonrpc': '2.0', 'id': int(t0 * 1000), 'method': method, 'params': params}
    resp = requests.post(RPC_URL, json=payload, timeout=180)
    elapsed = time.time() - t0
    status = resp.status_code
    res_bytes = len(resp.content)
    log_entry = {
        'ts': time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime(t0)),
        'method': method,
        'params': params,
        'elapsed_sec': round(elapsed, 4),
        'status_code': status,
        'resp_bytes': res_bytes
    }
    rpc_log_file.write(json.dumps(log_entry) + '\n')
    rpc_log_file.flush()
    time.sleep(0.35)  # satisfy >= 0.3s single concurrency
    return resp.json()

# Identify unique blocks needed
WD = '/data2/t1n-trigger-loc-7f3a2b'
rows = [json.loads(l) for l in open(WD + '/trigger_rows.jsonl')]
DEFS = {
    'STRICT': lambda c: c['cls'] == 'ORD' and c['n_pools'] == 1,
}

strict_sb = set()
for o in rows:
    pre = [c for c in o['same_block_cands'] if c['idx'] < o['winner_idx'] and DEFS['STRICT'](c)]
    if pre:
        strict_sb.add(o['tx'])

strict_nf = [o for o in rows if o['tx'] not in strict_sb and not any((o['lookback'].get(str(-k)) or {}).get('n_ord') for k in (1, 2, 3))]

blocks_N = sorted(list({o['N'] for o in strict_nf}))
all_blocks = sorted(list(set(blocks_N) | {b - 1 for b in blocks_N}))

print(f"Total blocks to fetch: {len(all_blocks)}")

for i, b in enumerate(all_blocks):
    hex_b = hex(b)
    trace_path = f"{TRACES_DIR}/{b}.json.gz"
    receipts_path = f"{RECEIPTS_DIR}/{b}.json.gz"
    
    # 1. Fetch trace if not exists
    if not os.path.exists(trace_path):
        print(f"[{i+1}/{len(all_blocks)}] Fetching callTracer for block {b} ({hex_b})...")
        res = rpc_call('debug_traceBlockByNumber', [hex_b, {'tracer': 'callTracer'}])
        trace_data = res.get('result', [])
        with gzip.open(trace_path, 'wt') as f:
            json.dump(trace_data, f)
    else:
        print(f"[{i+1}/{len(all_blocks)}] Trace for block {b} already exists.")
        
    # 2. Fetch receipts if not exists
    if not os.path.exists(receipts_path):
        print(f"[{i+1}/{len(all_blocks)}] Fetching receipts for block {b} ({hex_b})...")
        res = rpc_call('eth_getBlockReceipts', [hex_b])
        receipts_data = res.get('result', [])
        with gzip.open(receipts_path, 'wt') as f:
            json.dump(receipts_data, f)
    else:
        print(f"[{i+1}/{len(all_blocks)}] Receipts for block {b} already exists.")

print("All blocks fetched and cached successfully.")
