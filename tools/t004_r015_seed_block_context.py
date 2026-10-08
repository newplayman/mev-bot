#!/usr/bin/env python3
"""Small RpcPool-only receipt-block context probe for a previously saved Base seed."""
from __future__ import annotations
import json
from pathlib import Path
from datetime import datetime, timezone
from eth_utils import keccak
from research.base.rpc_pool import RpcCallError, RpcPool

ROOT = Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-004')
OUT = ROOT / 'R015' / 'block_context'
SEED_BLOCK = 52346290
TX_INDEX = 0x489
MORPHO = '0xbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb'
MARKET_ID = '0x8793cf302b8ffd655ab97bd1c695dbd967807e8367a65cb2f4edaf1380ba1bda'
ORACLE = '0xfea2d58cefcb9fcb597723c6bae66ffe4193afe4'
POOL = '0x72ab388e2e2f6facef59e3c3fa2c4e29011c2d38'
TX_HASH = '0x214dee8ea2a7a8da16a8a3ad841f60619e1710a1c515fbbde2ad8d35baddccd1'


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    pool = RpcPool.from_env(start_rps=0.5)
    b = hex(SEED_BLOCK)
    queries = [
        ('block_full_transactions', 'eth_getBlockByNumber', [b, True]),
        ('market_logs_same_block', 'eth_getLogs', [{'address': MORPHO, 'fromBlock': b, 'toBlock': b,
            'topics': [None, MARKET_ID]}]),
        ('oracle_logs_same_block', 'eth_getLogs', [{'address': ORACLE, 'fromBlock': b, 'toBlock': b}]),
        ('swap_pool_logs_same_block', 'eth_getLogs', [{'address': POOL, 'fromBlock': b, 'toBlock': b}]),
        ('oracle_price_postblock_only', 'eth_call', [{'to': ORACLE,
            'data': '0x' + keccak(text='price()')[:4].hex()}, b]),
    ]
    metadata = {'started_utc': datetime.now(timezone.utc).isoformat(), 'block': SEED_BLOCK,
        'seed_tx': TX_HASH, 'target_transaction_index': TX_INDEX, 'queries': []}
    for name, method, params in queries:
        raw_path = OUT / f'{name}.json'
        try:
            if name == 'block_full_transactions' and raw_path.exists():
                value = json.loads(raw_path.read_text())
                result = {'provider': 'base_public', 'request_id': 'b5248f076cd849afa19c0900e94b364b',
                          'attempt_id': 'b5186cbebfd24736b56521e3da14ee11'}
                reused = True
            else:
                result = pool.call('base', method, params, return_meta=True, retries=1)
                value = result['result']
                raw_path.write_text(json.dumps(value, separators=(',', ':')))
                reused = False
            item = {'name': name, 'method': method, 'status': 'ok', 'reused_existing_raw': reused,
                    'provider': result.get('provider'), 'request_id': result.get('request_id'),
                    'attempt_id': result.get('attempt_id'), 'raw_path': str(raw_path),
                    'raw_bytes': raw_path.stat().st_size}
            if name == 'block_full_transactions' and value:
                txs = value.get('transactions', [])
                item['transaction_count'] = len(txs)
                item['seed_tx_index_observed'] = next((i for i, tx in enumerate(txs)
                    if tx.get('hash', '').lower() == TX_HASH), None)
                earlier = txs[:TX_INDEX]
                known = {MORPHO.lower(), ORACLE.lower(), POOL.lower()}
                item['preceding_transaction_count'] = len(earlier)
                item['preceding_known_address_txs'] = [{'transactionIndex': i,
                    'hash': tx.get('hash'), 'from': tx.get('from'), 'to': tx.get('to')}
                    for i, tx in enumerate(earlier) if (tx.get('to') or '').lower() in known]
            elif isinstance(value, list):
                item['result_count'] = len(value)
                item['earlier_tx_count'] = sum(1 for log in value
                    if log.get('transactionHash', '').lower() != TX_HASH and
                    int(log.get('transactionIndex', '0x0'), 16) < TX_INDEX)
                item['event_summary'] = [{'transactionIndex': log.get('transactionIndex'),
                    'logIndex': log.get('logIndex'), 'transactionHash': log.get('transactionHash'),
                    'topic0': (log.get('topics') or [None])[0]} for log in value]
            elif name == 'oracle_price_postblock_only' and isinstance(value, str):
                item['result_raw'] = value
                item['warning'] = 'Block-end value only; never use as seed transaction prestate.'
        except RpcCallError as exc:
            item = {'name': name, 'method': method, 'status': 'error',
                    'error_type': type(exc).__name__}
        metadata['queries'].append(item)
        meta_path = OUT / 'probe_metadata.json'
        metadata['updated_utc'] = datetime.now(timezone.utc).isoformat()
        meta_path.write_text(json.dumps(metadata, indent=2))
        print(name, item['status'], item.get('request_id', 'no-id'),
              'count', item.get('result_count', item.get('transaction_count', '-')),
              'error_type', item.get('error_type', '-'))
    metadata['finished_utc'] = datetime.now(timezone.utc).isoformat()
    meta_path = OUT / 'probe_metadata.json'
    meta_path.write_text(json.dumps(metadata, indent=2))
    print('metadata', meta_path, 'queries', len(metadata['queries']))

if __name__ == '__main__':
    main()
