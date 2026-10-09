#!/usr/bin/env python3
"""Bounded read-only onchain checks of up to five unhealthy API positions."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from eth_abi import decode, encode
from eth_utils import keccak

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from research.base.rpc_pool import RpcCallError, RpcPool  # noqa: E402

DATA = Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-009/R018')
MORPHO = '0xbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb'
WAD = 10**18
ORACLE_SCALE = 10**36
VIRTUAL_SHARES = 10**6


def utc() -> str:
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def selector(signature: str) -> bytes:
    return keccak(text=signature)[:4]


def call_data(signature: str, types: list[str], values: list[Any]) -> str:
    return '0x' + (selector(signature) + encode(types, values)).hex()


def save_call(label: str, response: dict[str, Any]) -> None:
    (DATA / 'raw').mkdir(parents=True, exist_ok=True)
    (DATA / 'meta').mkdir(parents=True, exist_ok=True)
    obj = {k: response.get(k) for k in ('provider', 'request_id', 'attempt_id', 'result')}
    obj['stored_at_utc'] = utc()
    (DATA / 'raw' / f'chain_{label}.json').write_text(json.dumps(obj, sort_keys=True, indent=2) + '\n')
    meta = {k: response.get(k) for k in ('provider', 'request_id', 'attempt_id')}
    meta.update({'method': 'eth_call', 'label': label, 'stored_at_utc': obj['stored_at_utc']})
    (DATA / 'meta' / f'chain_{label}.json').write_text(json.dumps(meta, sort_keys=True, indent=2) + '\n')


def call(pool: RpcPool, label: str, to: str, data: str, block: str) -> dict[str, Any] | None:
    try:
        response = pool.call('base', 'eth_call', [{'to': to, 'data': data}, block],
                             timeout=25, retries=1, return_meta=True)
        save_call(label, response)
        print(f'{label}: provider={response.get("provider")} request_id={response.get("request_id")} attempt_id={response.get("attempt_id")}')
        return response
    except RpcCallError as exc:
        details = getattr(exc, 'details', {}) or {}
        meta = {k: details.get(k) for k in ('provider', 'request_id', 'attempt_id', 'reason')}
        meta.update({'label': label, 'method': 'eth_call', 'error_type': type(exc).__name__, 'stored_at_utc': utc()})
        (DATA / 'meta').mkdir(parents=True, exist_ok=True)
        (DATA / 'meta' / f'chain_{label}_error.json').write_text(json.dumps(meta, sort_keys=True, indent=2) + '\n')
        print(f'{label}: ERROR provider={meta.get("provider")} request_id={meta.get("request_id")} type={meta["error_type"]}')
        return None


def as_int(value: Any) -> int:
    return int(value, 16) if isinstance(value, str) and value.startswith('0x') else int(value)


def accrued(rate: int, elapsed: int) -> int:
    if elapsed <= 0:
        return 0
    first = rate * elapsed
    second = first * first // (2 * WAD)
    third = second * first // (3 * WAD)
    return first + second + third


def ceil_assets(shares: int, assets: int, total_shares: int) -> int:
    return (shares * (assets + 1) + total_shares + VIRTUAL_SHARES - 1) // (total_shares + VIRTUAL_SHARES)


def load_rows() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for path in sorted((DATA / 'raw').glob('positions_unhealthy_page_*.json')):
        rows.extend(json.loads(path.read_text())['data']['marketPositions']['items'])
    return rows


def choose(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    wanted = [
        ('0xff0f2bd52ca786a4f8149f96622885e880222d8bed12bbbf5950296be8d03f89', 'USR_USDC_largest_collateral'),
        ('0x669b68ae003954dde5b2be025fa373bfc6b6134fc3180ea746c31e892243ae81', 'PT_USR_USDC_largest_collateral'),
        ('0x1478d70d1fde3fd5b8eb5766e82b03aa56a1df72a54fc8cd33aad666b0bd5008', 'RLP_USDC_largest_collateral'),
        ('0x5b347b3dcfed096f09040cd30a174ae354ecc0a35c996493b8fa490d6d3e79d7', 'sAMM_USDC_cUSDO_T008_overlap'),
        ('0xde70aae6f81a39f4144149ba97e48f547cc6a9f36163f856acbf29e0e02ed8fd', 'AFAKE_WETH_largest_collateral'),
    ]
    chosen = []
    for mid, label in wanted:
        matches = [r for r in rows if r['market']['marketId'].lower() == mid]
        if matches:
            row = max(matches, key=lambda r: Decimal(str((r.get('state') or {}).get('collateralUsd') or 0)))
            chosen.append({'label': label, 'row': row})
    return chosen


def main() -> int:
    DATA.mkdir(parents=True, exist_ok=True)
    rows = load_rows()
    selected = choose(rows)
    pool = RpcPool.from_env(start_rps=0.5)
    head_response = pool.call('base', 'eth_blockNumber', [], timeout=20, retries=1, return_meta=True)
    head = as_int(head_response['result'])
    head_hex = hex(head)
    (DATA / 'raw' / 'current_head_check.json').write_text(json.dumps({k: head_response.get(k) for k in ('provider','request_id','attempt_id','result')} | {'observed_utc': utc()}, sort_keys=True, indent=2) + '\n')
    (DATA / 'meta' / 'current_head_check.json').write_text(json.dumps({k: head_response.get(k) for k in ('provider','request_id','attempt_id')} | {'method':'eth_blockNumber','observed_utc': utc()}, sort_keys=True, indent=2) + '\n')
    header = pool.call('base', 'eth_getBlockByNumber', [head_hex, False], timeout=20, retries=1, return_meta=True)
    (DATA / 'raw' / 'current_head_header.json').write_text(json.dumps({k: header.get(k) for k in ('provider','request_id','attempt_id','result')} | {'observed_utc': utc()}, sort_keys=True, indent=2) + '\n')
    (DATA / 'meta' / 'current_head_header.json').write_text(json.dumps({k: header.get(k) for k in ('provider','request_id','attempt_id')} | {'method':'eth_getBlockByNumber','requested_block':head_hex,'observed_utc': utc()}, sort_keys=True, indent=2) + '\n')
    header_number = as_int(header['result']['number'])
    if header_number != head:
        raise RuntimeError(f'head/header mismatch: {head} vs {header_number}')
    block_ts = as_int(header['result']['timestamp'])
    results = []
    failed = 0
    for sample in selected:
        label, row = sample['label'], sample['row']
        market_id = bytes.fromhex(row['market']['marketId'][2:])
        user = row['user']['address']
        suffix = label.lower()
        params = call(pool, suffix + '_params', MORPHO,
                      call_data('idToMarketParams(bytes32)', ['bytes32'], [market_id]), head_hex)
        market = call(pool, suffix + '_market', MORPHO,
                      call_data('market(bytes32)', ['bytes32'], [market_id]), head_hex)
        position = call(pool, suffix + '_position', MORPHO,
                        call_data('position(bytes32,address)', ['bytes32','address'], [market_id,user]), head_hex)
        if not params or not market or not position:
            failed += 1
            results.append({'label': label, 'marketId': row['market']['marketId'], 'user': user,
                            'api_health_factor': row['healthFactor'], 'status': 'incomplete_chain_check'})
            if failed >= 3:
                print('stopped_after_three_failed_candidates')
                break
            continue
        loan, coll, oracle, irm, lltv = decode(['address','address','address','address','uint256'], bytes.fromhex(params['result'][2:]))
        supply_assets, supply_shares, borrow_assets, borrow_shares, last_update, fee = decode(
            ['uint128','uint128','uint128','uint128','uint128','uint128'], bytes.fromhex(market['result'][2:]))
        user_supply, user_borrow, collateral_assets = decode(['uint256','uint128','uint128'], bytes.fromhex(position['result'][2:]))
        oracle_result = call(pool, suffix + '_oracle_price', oracle,
                             '0x' + selector('price()').hex(), head_hex)
        rate_data = call_data('borrowRateView((address,address,address,address,uint256),(uint128,uint128,uint128,uint128,uint128,uint128))',
            ['(address,address,address,address,uint256)','(uint128,uint128,uint128,uint128,uint128,uint128)'],
            [(loan, coll, oracle, irm, int(lltv)), (supply_assets, supply_shares, borrow_assets, borrow_shares, last_update, fee)])
        rate_response = call(pool, suffix + '_rate', irm, rate_data, head_hex)
        if not oracle_result or not rate_response:
            failed += 1
            results.append({'label': label, 'marketId': row['market']['marketId'], 'user': user,
                            'api_health_factor': row['healthFactor'], 'status': 'incomplete_oracle_or_rate'})
            continue
        oracle_price = int(oracle_result['result'], 16)
        rate = int(rate_response['result'], 16)
        if int(last_update) > block_ts:
            results.append({'label': label, 'marketId': row['market']['marketId'], 'user': user,
                            'api_health_factor': row['healthFactor'], 'status': 'invalid_future_market_last_update',
                            'market_last_update': int(last_update), 'chain_timestamp': block_ts})
            failed += 1
            continue
        interest_elapsed = block_ts - int(last_update)
        interest_factor = accrued(rate, interest_elapsed)
        accrued_borrow_assets = int(borrow_assets) + int(borrow_assets) * interest_factor // WAD
        debt = ceil_assets(int(user_borrow), accrued_borrow_assets, int(borrow_shares))
        collateral_value = int(collateral_assets) * oracle_price // ORACLE_SCALE
        max_debt = collateral_value * int(lltv) // WAD
        hf = (Decimal(max_debt) / Decimal(debt)) if debt else None
        item = {
            'label': label, 'marketId': row['market']['marketId'], 'user': user,
            'api_health_factor': float(row['healthFactor']), 'api_collateral_raw': str(row['state'].get('collateral')),
            'api_borrow_assets_raw': str(row['state'].get('borrowAssets')),
            'chain_block': head, 'chain_timestamp': block_ts, 'chain_position_collateral_raw': str(collateral_assets),
            'chain_position_borrow_shares': str(user_borrow), 'chain_position_supply_shares': str(user_supply),
            'loan_token': loan, 'collateral_token': coll, 'oracle': oracle, 'oracle_price_raw': str(oracle_price),
            'lltv': str(lltv), 'market_last_update': int(last_update), 'market_interest_elapsed_seconds': interest_elapsed,
            'chain_debt_assets_accrued_up': str(debt), 'chain_collateral_value_loan_raw': str(collateral_value),
            'chain_max_debt_loan_raw': str(max_debt), 'chain_health_factor_estimate': str(hf) if hf is not None else None,
            'chain_is_unhealthy_estimate': bool(hf is not None and hf < 1),
            'bad_debt_api_usd': (json.loads((DATA/'raw'/'market_bad_debt_snapshot.json').read_text())['data']['markets']['items']),
            'request_ids': [params.get('request_id'), market.get('request_id'), position.get('request_id'), oracle_result.get('request_id'), rate_response.get('request_id')],
        }
        # Replace bulky API market listing with this market's aggregate bad debt values.
        try:
            market_rows = item.pop('bad_debt_api_usd')
            m = next(x for x in market_rows if x['marketId'].lower() == item['marketId'].lower())
            item['market_bad_debt_api'] = m.get('badDebt')
            item['market_realized_bad_debt_api'] = m.get('realizedBadDebt')
        except Exception:
            item.pop('bad_debt_api_usd', None)
        results.append(item)
        (DATA / 'meta' / 'chain_checks_partial.json').write_text(json.dumps({'observed_utc': utc(),'head':head,'block_timestamp':block_ts,'checks':results}, sort_keys=True, indent=2) + '\n')
        print(f"{label}: API_HF={item['api_health_factor']:.6g} chain_HF={item['chain_health_factor_estimate']} unhealthy={item['chain_is_unhealthy_estimate']} debtRaw={item['chain_debt_assets_accrued_up']} collRaw={item['chain_position_collateral_raw']}")
    final = {'observed_utc': utc(), 'chain': 'base', 'morpho': MORPHO, 'head': head,
             'head_request_id': head_response.get('request_id'), 'header_request_id': header.get('request_id'),
             'header_timestamp': block_ts, 'candidate_count': len(selected), 'failed_candidates': failed,
             'checks': results}
    (DATA / 'meta' / 'chain_checks.json').write_text(json.dumps(final, sort_keys=True, indent=2) + '\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
