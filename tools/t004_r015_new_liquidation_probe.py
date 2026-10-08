#!/usr/bin/env python3
"""Bounded RpcPool-only evidence probe for one new Base Morpho Liquidate event."""
from __future__ import annotations
import json
from datetime import datetime, timezone
from pathlib import Path
from eth_abi import decode, encode
from eth_utils import keccak
from research.base.rpc_pool import RpcCallError, RpcPool
from tools.t004_r015_health_probe import WAD, ORACLE_SCALE, LLTV_SCALE, to_assets_up, w_taylor_compounded

ROOT = Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R015/new_liquidation')
TX = '0xcc5953dfdd0ba1e8f6bfa7fa5fd62cce7ff5f8ac5fb8309ac3a6eba2046b9bbe'
BLOCK = 52356126
MORPHO = '0xbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb'
MARKET_ID = '0x9197544ad59609e7b6c00b441b2f1fd7e0bf11fc6ea234642b6434949cf14df6'
BORROWER = '0x17f5c446dc942bfa92209147bec80b644bf1f132'


def call_data(sig: str, types: list[str], values: list[object]) -> str:
    return '0x' + (keccak(text=sig)[:4] + encode(types, values)).hex()


def main() -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    pool = RpcPool.from_env(start_rps=0.5)
    preblock = BLOCK - 1
    bn = hex(preblock)
    items = [
        ('receipt', 'eth_getTransactionReceipt', [TX]),
        ('transaction', 'eth_getTransactionByHash', [TX]),
        ('preblock_header', 'eth_getBlockByNumber', [bn, False]),
        ('preblock_market_params', 'eth_call', [{'to': MORPHO,
            'data': call_data('idToMarketParams(bytes32)', ['bytes32'], [bytes.fromhex(MARKET_ID[2:])])}, bn]),
        ('preblock_market', 'eth_call', [{'to': MORPHO,
            'data': call_data('market(bytes32)', ['bytes32'], [bytes.fromhex(MARKET_ID[2:])])}, bn]),
        ('preblock_position', 'eth_call', [{'to': MORPHO,
            'data': call_data('position(bytes32,address)', ['bytes32','address'],
                [bytes.fromhex(MARKET_ID[2:]), BORROWER])}, bn]),
    ]
    meta = {'started_utc': datetime.now(timezone.utc).isoformat(), 'tx': TX, 'block': BLOCK,
        'market_id': MARKET_ID, 'borrower': BORROWER, 'preblock': preblock, 'queries': []}
    results = {}
    for name, method, params in items:
        try:
            out = pool.call('base', method, params, return_meta=True, retries=1)
            value = out['result']
            (ROOT / f'{name}.json').write_text(json.dumps(value, separators=(',', ':')))
            row = {'name': name, 'method': method, 'status': 'ok', 'provider': out.get('provider'),
                'request_id': out.get('request_id'), 'attempt_id': out.get('attempt_id'),
                'raw_path': str(ROOT / f'{name}.json'),
                'raw_bytes': (ROOT / f'{name}.json').stat().st_size}
            results[name] = value
        except RpcCallError as exc:
            row = {'name': name, 'method': method, 'status': 'error', 'error_type': type(exc).__name__}
        meta['queries'].append(row)
        (ROOT / 'probe_metadata.json').write_text(json.dumps(meta, indent=2))
        print(name, row['status'], row.get('request_id', 'no-id'), row.get('error_type', '-'))
    if all(k in results for k in ('preblock_header','preblock_market_params','preblock_market','preblock_position')):
        params = decode(['address','address','address','address','uint256'], bytes.fromhex(results['preblock_market_params'][2:]))
        loan, collateral, oracle, irm, lltv = params
        market = tuple(int(x) for x in decode(['uint128']*6, bytes.fromhex(results['preblock_market'][2:])))
        position = decode(['uint256','uint128','uint128'], bytes.fromhex(results['preblock_position'][2:]))
        header = results['preblock_header']
        meta['decoded'] = {'loan_token': loan, 'collateral_token': collateral, 'oracle': oracle,
            'irm': irm, 'lltv_wad': str(lltv), 'market_raw': [str(x) for x in market],
            'preblock_timestamp': int(header['timestamp'],16), 'position_raw': [str(x) for x in position]}
        if 'preblock_rate' in results:
            rate = int(results['preblock_rate'],16)
            elapsed = max(0, int(header['timestamp'],16)-market[4])
            interest_factor = w_taylor_compounded(rate,elapsed)
            accrued_borrow = market[2] + market[2]*interest_factor//WAD
            debt = to_assets_up(int(position[1]),accrued_borrow,market[3])
            if 'preblock_oracle' in results:
                price = int(results['preblock_oracle'],16)
                collateral_value = int(position[2])*price//ORACLE_SCALE
                max_borrow = collateral_value*int(lltv)//LLTV_SCALE
                meta['decoded'].update({'rate_per_second_wad':str(rate),'interest_elapsed':elapsed,
                    'interest_factor_wad':str(interest_factor),'debt_assets_up':str(debt),
                    'oracle_price_raw':str(price),'max_borrow_raw':str(max_borrow),
                    'healthy':debt<=max_borrow})
    for name, method, params in [
        ('preblock_oracle','eth_call',[{'to': results['preblock_market_params'] and decode(
            ['address','address','address','address','uint256'], bytes.fromhex(results['preblock_market_params'][2:]))[2],
            'data':'0x'+keccak(text='price()')[:4].hex()},bn]),
        ('preblock_rate','eth_call',[{'to': decode(['address','address','address','address','uint256'],
            bytes.fromhex(results['preblock_market_params'][2:]))[3],
            'data':call_data('borrowRateView((address,address,address,address,uint256),(uint128,uint128,uint128,uint128,uint128,uint128))',
            ['(address,address,address,address,uint256)','(uint128,uint128,uint128,uint128,uint128,uint128)'],
            [decode(['address','address','address','address','uint256'], bytes.fromhex(results['preblock_market_params'][2:])),
             tuple(int(x) for x in decode(['uint128']*6,bytes.fromhex(results['preblock_market'][2:])))])},bn]),
    ] if all(k in results for k in ('preblock_market_params','preblock_market')) else []:
        try:
            out=pool.call('base',method,params,return_meta=True,retries=1)
            value=out['result']; (ROOT/f'{name}.json').write_text(json.dumps(value,separators=(',',':')))
            row={'name':name,'method':method,'status':'ok','provider':out.get('provider'),
                'request_id':out.get('request_id'),'attempt_id':out.get('attempt_id'),
                'raw_path':str(ROOT/f'{name}.json'),'raw_bytes':(ROOT/f'{name}.json').stat().st_size}
            results[name]=value
        except RpcCallError as exc:
            row={'name':name,'method':method,'status':'error','error_type':type(exc).__name__}
        meta['queries'].append(row); (ROOT/'probe_metadata.json').write_text(json.dumps(meta,indent=2))
        print(name,row['status'],row.get('request_id','no-id'),row.get('error_type','-'))
    if 'preblock_header' in results and 'preblock_market_params' in results and 'preblock_market' in results and 'preblock_position' in results and 'preblock_rate' in results and 'preblock_oracle' in results:
        params_dec=decode(['address','address','address','address','uint256'],bytes.fromhex(results['preblock_market_params'][2:]))
        market_dec=tuple(int(x) for x in decode(['uint128']*6,bytes.fromhex(results['preblock_market'][2:])))
        pos=decode(['uint256','uint128','uint128'],bytes.fromhex(results['preblock_position'][2:]))
        ts=int(results['preblock_header']['timestamp'],16); rate=int(results['preblock_rate'],16)
        factor=w_taylor_compounded(rate,max(0,ts-market_dec[4]))
        debt_tot=market_dec[2]+market_dec[2]*factor//WAD
        debt=to_assets_up(int(pos[1]),debt_tot,market_dec[3]); price=int(results['preblock_oracle'],16)
        maxb=(int(pos[2])*price//ORACLE_SCALE)*int(params_dec[4])//LLTV_SCALE
        meta['health_result']={'debt_assets_up_raw':str(debt),'max_borrow_raw':str(maxb),'healthy':debt<=maxb,
            'note':'Exact block N-1 sampled state; no post-block state used as transaction prestate.'}
    meta['finished_utc']=datetime.now(timezone.utc).isoformat()
    (ROOT/'probe_metadata.json').write_text(json.dumps(meta,indent=2))
    print('summary',json.dumps(meta.get('health_result',{'health_result':'unknown'}),sort_keys=True))

if __name__=='__main__':
    main()
