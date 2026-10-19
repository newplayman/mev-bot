import os, sys, json, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from b_rpc import call, rpc, count

MORPHO = '0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010'
TOPIC_CREATE_MARKET = '0xac4b2400f169220b0c0afdde7a0b32e775ba727ea1cb30b35f935cdaab8683ac'

START_BLOCK = 286
FREEZE_BLOCK = 92414432
CHUNK_SIZE = 100000

CHECKPOINT_FILE = os.path.join(HERE, 'create_market_logs.json')

def load_checkpoint():
    if os.path.exists(CHECKPOINT_FILE):
        try:
            with open(CHECKPOINT_FILE, 'r') as f:
                data = json.load(f)
                return data.get('last_scanned_block', START_BLOCK - 1), data.get('logs', [])
        except Exception as e:
            print(f"Error loading checkpoint: {e}")
    return START_BLOCK - 1, []

def save_checkpoint(last_block, logs):
    temp_file = CHECKPOINT_FILE + '.tmp'
    with open(temp_file, 'w') as f:
        json.dump({
            'start_block': START_BLOCK,
            'freeze_block': FREEZE_BLOCK,
            'last_scanned_block': last_block,
            'total_logs': len(logs),
            'logs': logs
        }, f, indent=2)
    os.replace(temp_file, CHECKPOINT_FILE)

def main():
    last_block, logs = load_checkpoint()
    cur_block = last_block + 1
    total_blocks = FREEZE_BLOCK - START_BLOCK + 1
    
    print(f"Starting scan from block {cur_block} to {FREEZE_BLOCK} (total blocks: {total_blocks})")
    print(f"Already loaded {len(logs)} logs up to block {last_block}")
    
    chunks_done = 0
    start_time = time.time()
    
    while cur_block <= FREEZE_BLOCK:
        to_block = min(cur_block + CHUNK_SIZE - 1, FREEZE_BLOCK)
        label = f"scan_{cur_block}_{to_block}"
        
        # Retry loop for robustness
        retries = 3
        res = None
        for attempt in range(retries):
            try:
                res = call('eth_getLogs', [{
                    'address': MORPHO,
                    'topics': [TOPIC_CREATE_MARKET],
                    'fromBlock': hex(cur_block),
                    'toBlock': hex(to_block)
                }], label=label)
                break
            except Exception as e:
                print(f"Error at {cur_block}-{to_block} (attempt {attempt+1}/{retries}): {e}")
                time.sleep(1.0)
                if attempt == retries - 1:
                    raise
        
        if res:
            logs.extend(res)
            print(f"[{cur_block}..{to_block}] Found {len(res)} events (total so far: {len(logs)})")
            
        chunks_done += 1
        if chunks_done % 20 == 0 or to_block == FREEZE_BLOCK:
            save_checkpoint(to_block, logs)
            elapsed = time.time() - start_time
            blocks_scanned = to_block - START_BLOCK + 1
            pct = blocks_scanned / total_blocks * 100
            print(f"Checkpoint saved at block {to_block} ({pct:.2f}%). Logs: {len(logs)}. RPC calls: {count()}. Elapsed: {elapsed:.1f}s", flush=True)
            
        cur_block = to_block + 1
        
    save_checkpoint(FREEZE_BLOCK, logs)
    print(f"Scan complete. Total CreateMarket logs found: {len(logs)}")

if __name__ == '__main__':
    main()
