#!/usr/bin/env python3
"""Raw-first bounded Morpho position schema and snapshot probe for T009."""
from __future__ import annotations

import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-009/R018')
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from research.base.rpc_pool import RpcCallError, RpcPool  # noqa: E402


def utc() -> str:
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def save(name: str, result: dict[str, Any], category: str) -> Path:
    raw = result['raw_text']
    digest = hashlib.sha256(raw.encode()).hexdigest()
    raw_path = ROOT / 'raw' / f'{name}.json'
    meta_path = ROOT / 'meta' / f'{name}.json'
    if raw_path.exists() or meta_path.exists():
        raise FileExistsError(f'preserving existing T009 response: {name}')
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    raw_path.write_text(raw, encoding='utf-8')
    meta = {k: result.get(k) for k in ('provider', 'request_id', 'attempt_id', 'http_status')}
    meta.update({'raw_sha256': digest, 'raw_bytes': len(raw.encode()), 'stored_at_utc': utc(),
                 'category': category})
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    meta_path.write_text(json.dumps(meta, sort_keys=True, indent=2) + '\n', encoding='utf-8')
    return raw_path


def query(pool: RpcPool, name: str, q: str, variables: dict[str, Any] | None = None,
          category: str = 'schema') -> dict[str, Any]:
    try:
        result = pool.query_morpho_graphql(q, variables, timeout=40, return_meta=True)
    except RpcCallError as e:
        details = getattr(e, 'details', {}) or {}
        raw = details.get('raw_text')
        if raw is not None:
            fake = dict(details, raw_text=raw)
            save(name + '_error', fake, category + '_error')
        (ROOT / 'meta').mkdir(parents=True, exist_ok=True)
        (ROOT / 'meta' / f'{name}_error.json').write_text(json.dumps({
            'stored_at_utc': utc(), 'provider': details.get('provider'),
            'request_id': details.get('request_id'), 'attempt_id': details.get('attempt_id'),
            'http_status': details.get('http_status'), 'error_type': details.get('error_type'),
            'raw_sha256': details.get('raw_sha256')}, sort_keys=True, indent=2) + '\n')
        raise
    save(name, result, category)
    print(f'{name}: HTTP {result.get("http_status")} request_id={result.get("request_id")} sha256={result.get("raw_sha256")} bytes={len(result["raw_text"].encode())}')
    return result['body']


def main() -> int:
    ROOT.mkdir(parents=True, exist_ok=True)
    pool = RpcPool.from_env(public_endpoints=False, start_rps=0.2)
    introspection = '''query T009PositionSchema {
      filters: __type(name:"MarketPositionFilters") { name inputFields { name type { kind name ofType { kind name ofType { kind name } } } } }
      position: __type(name:"MarketPosition") { name fields { name type { kind name ofType { kind name ofType { kind name } } } } }
      marketState: __type(name:"MarketState") { name fields { name type { kind name ofType { kind name } } } }
      positionState: __type(name:"MarketPositionState") { name fields { name type { kind name ofType { kind name } } } }
      pageInfo: __type(name:"PageInfo") { name fields { name type { kind name ofType { kind name } } } }
    }'''
    body = query(pool, 'schema_position_filters_state', introspection)
    data = body.get('data') or {}
    for k, v in data.items():
        if isinstance(v, dict):
            print(k, 'fields=', [x.get('name') for x in v.get('fields', [])],
                  'filters=', [x.get('name') for x in v.get('inputFields', [])])
    details = '''query T009PositionNestedSchema {
      market: __type(name:"Market") { fields { name type { kind name ofType { kind name ofType { kind name } } } } }
      asset: __type(name:"Asset") { fields { name type { kind name ofType { kind name } } } }
      positionState: __type(name:"MarketPositionState") { fields { name type { kind name ofType { kind name ofType { kind name } } } } }
      oracle: __type(name:"Oracle") { fields { name type { kind name ofType { kind name } } } }
    }'''
    body = query(pool, 'schema_position_nested_fields', details)
    for k, v in (body.get('data') or {}).items():
        if isinstance(v, dict):
            print(k, 'fields=', [x.get('name') for x in v.get('fields', [])])
    page = '''query T009UnhealthyBase($first:Int!, $skip:Int!, $where:MarketPositionFilters!) {
      marketPositions(first:$first, skip:$skip, where:$where) {
        items {
          id healthFactor listed priceVariationToLiquidationPrice
          user { address }
          market { marketId listed lltv loanAsset { address symbol decimals }
            collateralAsset { address symbol decimals } oracle { address type }
            state { blockNumber timestamp borrowAssets borrowAssetsUsd collateralAssets collateralAssetsUsd } }
          state { id timestamp collateral collateralUsd borrowAssets borrowAssetsUsd
            borrowShares supplyAssets supplyShares collateralValue margin marginUsd }
        }
        pageInfo { countTotal count limit skip }
      }
    }'''
    variables = {'first': 100, 'skip': 0, 'where': {'chainId_in': [8453], 'healthFactor_lte': 1}}
    result = query(pool, 'positions_unhealthy_page_000', page, variables, 'snapshot')
    node = (result.get('data') or {}).get('marketPositions')
    if node is not None:
        info = node.get('pageInfo', {})
        print('snapshot pageInfo=', json.dumps(info, sort_keys=True))
        print('returned_items=', len(node.get('items') or []))
        (ROOT / 'meta').mkdir(parents=True, exist_ok=True)
        (ROOT / 'meta' / 'snapshot_page_000_summary.json').write_text(json.dumps({
            'stored_at_utc': utc(), 'filter': variables['where'], 'pageInfo': info,
            'returned_items': len(node.get('items') or [])}, sort_keys=True, indent=2) + '\n')
        total = int(info.get('countTotal', 0))
        if int(info.get('skip', -1)) != 0 or int(info.get('count', -1)) != len(node.get('items') or []):
            raise ValueError('first pageInfo does not match returned rows')
        seen_ids = {str(x.get('id')) for x in (node.get('items') or [])}
        next_skip = int(info['count'])
        while next_skip < total:
            skip = next_skip
            variables['skip'] = skip
            next_body = query(pool, f'positions_unhealthy_page_{skip:03d}', page, variables, 'snapshot')
            next_node = (next_body.get('data') or {}).get('marketPositions')
            next_info = next_node.get('pageInfo', {}) if next_node else {}
            next_items = next_node.get('items') or [] if next_node else []
            if int(next_info.get('skip', -1)) != skip or int(next_info.get('count', -1)) != len(next_items):
                raise ValueError('pageInfo does not match requested skip or returned rows')
            if int(next_info.get('countTotal', -1)) != total:
                raise ValueError('countTotal changed during non-atomic pagination')
            new_ids = [str(x.get('id')) for x in next_items]
            if len(new_ids) != len(set(new_ids)) or any(x in seen_ids for x in new_ids):
                raise ValueError('duplicate position ids across pages')
            seen_ids.update(new_ids)
            (ROOT / 'meta' / f'snapshot_page_{skip:03d}_summary.json').write_text(json.dumps({
                'stored_at_utc': utc(), 'filter': variables['where'], 'pageInfo': next_info,
                'returned_items': len(next_items)},
                sort_keys=True, indent=2) + '\n')
            print(f'skip={skip} pageInfo={json.dumps(next_info, sort_keys=True)}')
            if not next_items:
                raise ValueError('empty page before countTotal was reached')
            next_skip += len(next_items)
        if next_skip != total or len(seen_ids) != total:
            raise ValueError('unique position count did not reach countTotal')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
