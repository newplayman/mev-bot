#!/usr/bin/env python3
"""One bounded same-provider N-2 Morpho health snapshot via RpcPool."""
from __future__ import annotations
import json
from datetime import datetime, timezone
from pathlib import Path
from eth_abi import decode, encode
from eth_utils import keccak
from research.base.rpc_pool import RpcCallError, RpcPool
from tools.t004_r015_health_probe import WAD, ORACLE_SCALE, LLTV_SCALE, to_assets_up, w_taylor_compounded

ROOT = Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R015/new_liquidation')
EVENT_BLOCK = 52356126
BLOCK = EVENT_BLOCK - 2
MORPHO = '0xbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb'
MARKET_ID = '0x9197544ad59609e7b6c00b441b2f1fd7e0bf11fc6ea234642b6434949cf14df6'
BORROWER = '0x17f5c446dc942bfa92209147bec80b644bf1f132'

def cd(sig: str, types: list[str], values: list[object]) -> str:
    return '0x' + (keccak(text=sig)[:4] + encode(types, values)).hex()

def main() -> None:
    pool = RpcPool.from_env(start_rps=0.5)
    meta = {'started_utc': datetime.now(timezone.utc).isoformat(), 'target_block': BLOCK,
            'market_id': MARKET_ID, 'borrower': BORROWER, 'queries': []}
    # This actual head response updates only the endpoint that returns it.
    head = pool.call('base', 'eth_blockNumber', [], return_meta=True, retries=0)
    provider = head.get('provider')
    head_number = int(head['result'], 16)
    meta['observed_head'] = {'provider': provider, 'block': head_number,
                             'request_id': head.get('request_id'), 'attempt_id': head.get('attempt_id')}
    if provider.startswith('alchemy_'):
        meta['stop_reason'] = 'head_only_available_via_alchemy; no target calls made'
        print('head', provider, head_number, 'stop', meta['stop_reason'])
        (ROOT/'nminus2_metadata.json').write_text(json.dumps(meta, indent=2))
        return
    endpoint = next((e for e in pool.endpoints if e.alias == provider and e.chain == 'base'), None)
    if endpoint is None or not endpoint.archive or 'eth_call' not in (endpoint.capabilities or set()):
        meta['stop_reason'] = 'observed_public_provider_not_manifest_eligible_for_historical_eth_call'
        print('head', provider, head_number, 'stop', meta['stop_reason'])
        (ROOT/'nminus2_metadata.json').write_text(json.dumps(meta, indent=2))
        return
    if head_number < BLOCK or head_number-BLOCK > endpoint.archive_max_depth_blocks:
        meta['stop_reason'] = 'observed_head_depth_outside_provider_manifest'
        print('head', provider, head_number, 'stop', meta['stop_reason'])
        (ROOT/'nminus2_metadata.json').write_text(json.dumps(meta, indent=2))
        return
    bn = hex(BLOCK)
    mp_raw = json.loads((ROOT/'preblock_market_params.json').read_text())
    mp = decode(['address','address','address','address','uint256'], bytes.fromhex(mp_raw[2:]))
    calls = [
      ('nminus2_header','eth_getBlockByNumber',[bn,False]),
      ('nminus2_market','eth_call',[{'to':MORPHO,'data':cd('market(bytes32)',['bytes32'],[bytes.fromhex(MARKET_ID[2:])])},bn]),
      ('nminus2_position','eth_call',[{'to':MORPHO,'data':cd('position(bytes32,address)',['bytes32','address'],[bytes.fromhex(MARKET_ID[2:]),BORROWER])},bn]),
    ]
    values = {}
    for name, method, params in calls:
      try:
        out = pool.call('base',method,params,return_meta=True,retries=0,endpoint_alias=provider)
        value=out['result']; values[name]=value
        raw=ROOT/f'{name}.json'; raw.write_text(json.dumps(value,separators=(',',':')))
        row={'name':name,'method':method,'status':'ok','provider':out.get('provider'),
             'request_id':out.get('request_id'),'attempt_id':out.get('attempt_id'),'raw_path':str(raw)}
      except RpcCallError as exc:
        row={'name':name,'method':method,'status':'error','error_type':type(exc).__name__}
        meta['queries'].append(row); meta['stop_reason']='public_exact_provider_probe_failed'
        print(name,'error',row.get('error_type')); break
      meta['queries'].append(row); print(name,'ok',row['request_id'])
    if all(k in values for k in ('nminus2_header','nminus2_market','nminus2_position')):
      market=tuple(int(x) for x in decode(['uint128']*6,bytes.fromhex(values['nminus2_market'][2:])))
      rate_data=cd('borrowRateView((address,address,address,address,uint256),(uint128,uint128,uint128,uint128,uint128,uint128))',
       ['(address,address,address,address,uint256)','(uint128,uint128,uint128,uint128,uint128,uint128)'],[mp,market])
      try:
        out=pool.call('base','eth_call',[{'to':mp[3],'data':rate_data},bn],return_meta=True,retries=0,endpoint_alias=provider)
        rate_raw=out['result']; raw=ROOT/'nminus2_rate.json';raw.write_text(json.dumps(rate_raw))
        meta['queries'].append({'name':'nminus2_rate','method':'eth_call','status':'ok','provider':out.get('provider'),
          'request_id':out.get('request_id'),'attempt_id':out.get('attempt_id'),'raw_path':str(raw)})
        pos=decode(['uint256','uint128','uint128'],bytes.fromhex(values['nminus2_position'][2:]))
        ts=int(values['nminus2_header']['timestamp'],16); rate=int(rate_raw,16)
        factor=w_taylor_compounded(rate,max(0,ts-market[4])); total=market[2]+market[2]*factor//WAD
        debt=to_assets_up(int(pos[1]),total,market[3])
        oracle=int(json.loads((ROOT/'price_minus_2.json').read_text()),16)
        cap=(int(pos[2])*oracle//ORACLE_SCALE)*int(mp[4])//LLTV_SCALE
        meta['health']={'timestamp':ts,'borrow_shares_raw':str(pos[1]),'collateral_raw':str(pos[2]),
          'oracle_price_raw':str(oracle),'rate_per_second_wad':str(rate),'interest_elapsed':max(0,ts-market[4]),
          'debt_assets_up_raw':str(debt),'max_borrow_raw':str(cap),'healthy':debt<=cap}
        print('health',meta['health'])
      except RpcCallError as exc:
        meta['queries'].append({'name':'nminus2_rate','method':'eth_call','status':'error','error_type':type(exc).__name__})
        meta['stop_reason']='public_exact_provider_probe_failed'
        print('nminus2_rate','error',type(exc).__name__)
    meta['finished_utc']=datetime.now(timezone.utc).isoformat()
    (ROOT/'nminus2_metadata.json').write_text(json.dumps(meta,indent=2))

if __name__=='__main__': main()
