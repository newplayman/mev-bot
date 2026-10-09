#!/usr/bin/env python3
"""Build deterministic T009 market and T008 cross-reference summaries offline."""
from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

DATA = Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-009/R018')
T008 = Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-008/R018/offline')


def dec(v: Any) -> Decimal | None:
    if v is None:
        return None
    try:
        return Decimal(str(v))
    except (InvalidOperation, ValueError):
        return None


def epoch(v: Any) -> str | None:
    if v is None:
        return None
    return datetime.fromtimestamp(int(v), timezone.utc).isoformat().replace('+00:00', 'Z')


def ceil_div(n: int, d: int) -> int:
    return (n + d - 1) // d


def morpho_repay_seize_branches(DATA: Path, check: dict[str, Any]) -> dict[str, Any]:
    """REJECTED arithmetic draft: do not use these branches as Morpho cap evidence.

    R018 acceptance found the seized-input and shares-input rounding directions
    disagree with the official Morpho.sol. Outputs from this function are
    withdrawn; raw snapshot and health checks remain separate evidence.

    The snapshot contains debt shares, market borrow totals, oracle price, collateral,
    rate and LLTV. It does not contain route execution or token behavior evidence.
    """
    WAD, ORACLE_SCALE, VIRTUAL_SHARES = 10**18, 10**36, 10**6
    prefix = 'chain_' + check['label'].lower()
    rawdir = DATA / 'raw'

    def words(suffix: str) -> list[int]:
        payload = json.loads((rawdir / f'{prefix}_{suffix}.json').read_text())['result'][2:]
        if len(payload) % 64:
            raise ValueError(f'invalid ABI words: {prefix}_{suffix}')
        return [int(payload[i:i + 64], 16) for i in range(0, len(payload), 64)]

    market = words('market')
    position = words('position')
    rate = words('rate')[0]
    price = words('oracle_price')[0]
    if len(market) < 6 or len(position) < 3:
        raise ValueError('required market/position raw fields unavailable')
    supply_assets, supply_shares, borrow_assets, borrow_shares, last_update, fee = market[:6]
    borrower_shares, borrower_collateral = position[1], position[2]
    block_ts = int(check['chain_timestamp'])
    if last_update > block_ts:
        raise ValueError('market lastUpdate is later than pinned block timestamp')
    elapsed = block_ts - last_update
    first = rate * elapsed
    interest_factor = first + first * first // (2 * WAD) + (first * first // (2 * WAD)) * first // (3 * WAD)
    interest = borrow_assets * interest_factor // WAD
    accrued_borrow_assets = borrow_assets + interest
    fee_amount = interest * fee // WAD
    fee_shares = (fee_amount * (supply_shares + VIRTUAL_SHARES)) // (supply_assets + 1)
    accrued_supply_assets = supply_assets + interest - fee_amount
    accrued_supply_shares = supply_shares + fee_shares
    cursor = 3 * WAD // 10
    lif = min(115 * WAD // 100, (WAD * WAD) // (WAD - cursor * (WAD - int(check['lltv'])) // WAD))

    def to_shares_up(assets: int) -> int:
        return ceil_div(assets * (borrow_shares + VIRTUAL_SHARES), accrued_borrow_assets + 1)

    def to_assets_up(shares: int) -> int:
        return ceil_div(shares * (accrued_borrow_assets + 1), borrow_shares + VIRTUAL_SHARES)

    def seized_collateral_for_shares(shares: int) -> tuple[int, int]:
        repaid = to_assets_up(shares)
        loan_value_up = ceil_div(repaid * lif, WAD)
        seized = ceil_div(loan_value_up * ORACLE_SCALE, price)
        return repaid, seized

    # Morpho's collateral-input branch: value seized collateral down, divide by
    # LIF down, convert to borrow shares up, then convert shares to assets up.
    collateral_value = borrower_collateral * price // ORACLE_SCALE
    target_repaid_assets = (collateral_value * WAD) // lif
    raw_repaid_shares = to_shares_up(target_repaid_assets)
    collateral_branch_shares = min(raw_repaid_shares, borrower_shares)
    collateral_branch_repaid = to_assets_up(collateral_branch_shares)
    collateral_branch_reward = collateral_value - collateral_branch_repaid

    # Morpho's shares-input branch: find the largest borrow-share amount for
    # which rounded-up LIF and oracle conversion still fit borrower collateral.
    low, high = 0, borrower_shares
    while low < high:
        mid = (low + high + 1) // 2
        _, seized = seized_collateral_for_shares(mid)
        if seized <= borrower_collateral:
            low = mid
        else:
            high = mid - 1
    shares_branch_shares = low
    shares_branch_repaid, shares_branch_seized = seized_collateral_for_shares(shares_branch_shares)
    shares_branch_seized_value = shares_branch_seized * price // ORACLE_SCALE
    shares_branch_reward = shares_branch_seized_value - shares_branch_repaid

    return {
        'raw_fields_complete': True,
        'market_accounting': {'stored_supply_assets': str(supply_assets), 'stored_supply_shares': str(supply_shares),
            'stored_borrow_assets': str(borrow_assets), 'stored_borrow_shares': str(borrow_shares),
            'accrued_supply_assets': str(accrued_supply_assets), 'accrued_supply_shares': str(accrued_supply_shares),
            'accrued_borrow_assets': str(accrued_borrow_assets), 'accrued_borrow_shares': str(borrow_shares),
            'fee_wad': str(fee), 'rate_per_second_wad': str(rate), 'elapsed_seconds': elapsed},
        'lif_wad': str(lif), 'oracle_price_raw': str(price),
        'collateral_input_branch': {'valid': collateral_branch_shares <= borrower_shares,
            'input_seized_collateral_raw': str(borrower_collateral), 'oracle_seized_value_loan_raw': str(collateral_value),
            'repaid_shares': str(collateral_branch_shares), 'repaid_assets_loan_raw': str(collateral_branch_repaid),
            'oracle_reward_estimate_loan_raw': str(collateral_branch_reward),
            'rounding_path': 'collateral*price/ORACLE_SCALE down; loanValue/LIF down; borrow toSharesUp; borrow toAssetsUp'},
        'repaid_shares_input_branch': {'valid': shares_branch_shares > 0 and shares_branch_seized <= borrower_collateral,
            'max_repaid_shares': str(shares_branch_shares), 'repaid_assets_loan_raw': str(shares_branch_repaid),
            'seized_collateral_raw': str(shares_branch_seized),
            'oracle_seized_value_loan_raw': str(shares_branch_seized_value),
            'oracle_reward_estimate_loan_raw': str(shares_branch_reward),
            'rounding_path': 'repaidShares toAssetsUp; loanAssets*LIF up; loanValue/oraclePrice up'},
        'cap_semantics': 'REJECTED R018 draft: rounding differs from official Morpho.sol; no exact cap or reward evidence.'}


def load_positions() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rows, page_meta = [], []
    for path in sorted((DATA / 'raw').glob('positions_unhealthy_page_*.json')):
        body = json.loads(path.read_text())
        node = body['data']['marketPositions']
        rows.extend(node['items'])
        meta_path = DATA / 'meta' / f'{path.stem}.json'
        page_meta.append({'name': path.name, 'pageInfo': node['pageInfo'],
                          'request': json.loads(meta_path.read_text()) if meta_path.exists() else {}})
    return rows, page_meta


def main() -> int:
    rows, pages = load_positions()
    market_counts = Counter(x['market']['marketId'].lower() for x in rows)
    markets_raw = json.loads((DATA / 'raw' / 'market_bad_debt_snapshot.json').read_text())['data']['markets']['items']
    debt_map = {x['marketId'].lower(): x for x in markets_raw}
    t8_manifest = json.loads((T008 / 'manifest.json').read_text())
    t8_rows = json.loads((T008 / 'market_matrix.json').read_text())
    t8_by_id = {x['marketId'].lower(): x for x in t8_rows}
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for x in rows:
        grouped[x['market']['marketId'].lower()].append(x)
    summary = []
    for mid, ps in sorted(grouped.items()):
        x = ps[0]
        m = x['market']
        state = m.get('state') or {}
        market_debt = debt_map.get(mid, {})
        t8 = t8_by_id.get(mid, {})
        hs = [float(v['healthFactor']) for v in ps if v.get('healthFactor') is not None]
        c_usd = [dec(v.get('state', {}).get('collateralUsd')) for v in ps]
        b_usd = [dec(v.get('state', {}).get('borrowAssetsUsd')) for v in ps]
        item = {
            'marketId': m['marketId'], 'position_count': len(ps), 'min_healthFactor': min(hs) if hs else None,
            'max_healthFactor': max(hs) if hs else None, 'healthFactor_lt_0_1': sum(h < 0.1 for h in hs),
            'collateral_symbol': (m.get('collateralAsset') or {}).get('symbol'),
            'loan_symbol': (m.get('loanAsset') or {}).get('symbol'),
            'collateral_address': (m.get('collateralAsset') or {}).get('address'),
            'loan_address': (m.get('loanAsset') or {}).get('address'),
            'oracle_type': (m.get('oracle') or {}).get('type'), 'oracle_address': (m.get('oracle') or {}).get('address'),
            'lltv_wad': m.get('lltv'), 'market_listed': m.get('listed'), 'position_listed_all': all(v.get('listed') is True for v in ps),
            'position_collateral_zero': sum((dec(v.get('state', {}).get('collateral')) or Decimal(0)) == 0 for v in ps),
            'position_borrow_zero': sum((dec(v.get('state', {}).get('borrowAssets')) or Decimal(0)) == 0 for v in ps),
            'collateral_usd_missing': sum(v is None for v in c_usd), 'borrow_usd_missing': sum(v is None for v in b_usd),
            'market_state_block': state.get('blockNumber'), 'market_state_timestamp': state.get('timestamp'),
            'market_state_time_utc': epoch(state.get('timestamp')),
            'market_bad_debt_usd': (market_debt.get('badDebt') or {}).get('usd'),
            'market_bad_debt_underlying': (market_debt.get('badDebt') or {}).get('underlying'),
            'market_realized_bad_debt_usd': (market_debt.get('realizedBadDebt') or {}).get('usd'),
            't008_events_90d': t8.get('events90d'), 't008_events_30d': t8.get('events30d'),
            't008_liquidators_90d': t8.get('liquidators90d'), 't008_low_competitor': t8.get('candidate_low_competitor'),
            't008_delay_candidate': t8.get('candidate_delay'), 't008_delay_sample_n': t8.get('delaySampleN'),
            't008_delay_atleast3_evidence_n': t8.get('delayAtLeast3EvidenceN'),
            't008_delay_conclusion': t8.get('delayConclusion'),
        }
        summary.append(item)
    ids = [x['marketId'].lower() for x in summary]
    unique_positions = {str(x.get('id')) for x in rows}
    zero_c = sum((dec(x.get('state', {}).get('collateral')) or Decimal(0)) == 0 for x in rows)
    zero_b = sum((dec(x.get('state', {}).get('borrowAssets')) or Decimal(0)) == 0 for x in rows)
    state_times = [int((x.get('market', {}).get('state') or {})['timestamp']) for x in rows if (x.get('market', {}).get('state') or {}).get('timestamp') is not None]
    state_blocks = [int((x.get('market', {}).get('state') or {})['blockNumber']) for x in rows if (x.get('market', {}).get('state') or {}).get('blockNumber') is not None]
    head = json.loads((DATA / 'raw' / 'current_head_check.json').read_text())
    head_num = int(head['result'], 16)
    header = json.loads((DATA / 'raw' / 'current_head_header.json').read_text())['result']
    header_num, head_ts = int(header['number'], 16), int(header['timestamp'], 16)
    chain = json.loads((DATA / 'meta' / 'chain_checks.json').read_text())
    page_checks = []
    expected_skip = 0
    for p in pages:
        info = p['pageInfo']
        page_rows = json.loads((DATA / 'raw' / p['name']).read_text())['data']['marketPositions']['items']
        page_checks.append({'name': p['name'], 'skip_matches': int(info['skip']) == expected_skip,
                            'count_matches_rows': int(info['count']) == sum(
                                [len(page_rows)]), 'countTotal': int(info['countTotal'])})
        expected_skip += len(page_rows)
    api_request_ids = [p['request'].get('request_id') for p in pages]
    bad_debt_nonzero = [x for x in summary if (dec(x.get('market_bad_debt_usd')) or Decimal(0)) > 0 or
                        (dec(x.get('market_bad_debt_underlying')) or Decimal(0)) > 0]
    delay_rows = [x for x in t8_rows if int(x.get('delayAtLeast3EvidenceN', 0)) > 0]
    low_active = [x for x in t8_rows if x.get('candidate_low_competitor') and int(x.get('events30d', 0)) > 0]
    candidate_ids = ['0x669b68ae003954dde5b2be025fa373bfc6b6134fc3180ea746c31e892243ae81',
        '0x1478d70d1fde3fd5b8eb5766e82b03aa56a1df72a54fc8cd33aad666b0bd5008',
        '0x5b347b3dcfed096f09040cd30a174ae354ecc0a35c996493b8fa490d6d3e79d7',
        '0xff0f2bd52ca786a4f8149f96622885e880222d8bed12bbbf5950296be8d03f89',
        '0xde70aae6f81a39f4144149ba97e48f547cc6a9f36163f856acbf29e0e02ed8fd']
    graphql_events = []
    ledger_path = Path('/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.jsonl')
    for line in ledger_path.read_text().splitlines():
        try: ev = json.loads(line)
        except json.JSONDecodeError: continue
        if ev.get('method') == 'morpho_graphql_query' and ev.get('utc','').startswith(('2026-10-09T02:08:','2026-10-09T02:09:','2026-10-09T02:10:')):
            graphql_events.append(ev)
    graphql_by_id: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for ev in graphql_events: graphql_by_id[str(ev.get('request_id'))].append(ev)
    rpc_ids: set[str] = set()
    for mp in (DATA / 'meta').glob('chain_*.json'):
        try: d = json.loads(mp.read_text())
        except (OSError, json.JSONDecodeError): continue
        if d.get('request_id'): rpc_ids.add(str(d['request_id']))
    for fn in ('current_head.json', 'current_head_check.json', 'current_head_header.json'):
        mp = DATA / 'meta' / fn
        if mp.exists():
            d = json.loads(mp.read_text())
            if d.get('request_id'): rpc_ids.add(str(d['request_id']))
    rpc_matched = []
    for line in ledger_path.read_text().splitlines():
        try: ev = json.loads(line)
        except json.JSONDecodeError: continue
        if ev.get('request_id') in rpc_ids:
            rpc_matched.append(ev)
    last_update_values = [x.get('market_last_update') for x in chain.get('checks', []) if x.get('market_last_update') is not None]
    for raw_path in (DATA / 'raw').glob('chain_*_market.json'):
        try:
            call_result = json.loads(raw_path.read_text()).get('result', '')
            words = call_result[2:]
            if len(words) >= 5*64:
                last_update_values.append(int(words[4*64:5*64], 16))
        except (OSError, json.JSONDecodeError, ValueError, TypeError):
            continue
    chain_header_valid = (chain.get('head') == header_num and int(chain.get('header_timestamp', -1)) == head_ts)
    chain_last_update_valid = all(int(v) <= head_ts for v in last_update_values)
    candidate_matrix = [{
        'marketId': mid, 'position_count': market_counts.get(mid, 0),
        'events90d': t8_by_id.get(mid, {}).get('events90d'), 'events30d': t8_by_id.get(mid, {}).get('events30d'),
        'liquidators90d': t8_by_id.get(mid, {}).get('liquidators90d'),
        'collateralType': t8_by_id.get(mid, {}).get('collateralType'),
        'delaySampleN': t8_by_id.get(mid, {}).get('delaySampleN'),
    } for mid in candidate_ids]
    exact_liquidation_branches = []
    branch_calculation_failures = []
    for x in chain.get('checks', []):
        if x.get('status'):
            branch_calculation_failures.append({'label': x.get('label'), 'marketId': x.get('marketId'),
                'status': x.get('status'), 'cap': 'not computed: required pinned-state raw fields unavailable'})
            continue
        try:
            branches = morpho_repay_seize_branches(DATA, x)
            branches.update({'label': x.get('label'), 'marketId': x.get('marketId')})
            exact_liquidation_branches.append(branches)
        except (KeyError, ValueError, TypeError, ZeroDivisionError) as exc:
            branch_calculation_failures.append({'label': x.get('label'), 'marketId': x.get('marketId'),
                'status': 'missing_or_invalid_raw_fields', 'reason': str(exc),
                'cap': 'optimistic oracle approximation only; not executable'})
    usds = next((x for x in rows if x['market']['marketId'].lower() ==
        '0x0068a56453f6b3f0a184bc17aab1b21eaa53cd817b7c4bd36dbf396e34b271b0'), None)
    archived_graphql_raw_ids = {p.stem.removeprefix('graphql_') for p in (DATA / 'raw').glob('graphql_*.json')}
    successful_graphql_ids = {rid for rid, es in graphql_by_id.items() if any(e.get('outcome') == 'success' for e in es)}
    failed_graphql_ids = {rid for rid, es in graphql_by_id.items() if any(e.get('outcome') == 'error' for e in es)}
    raw_total_bytes = sum(p.stat().st_size for p in (DATA / 'raw').glob('*') if p.is_file())
    meta_total_bytes = sum(p.stat().st_size for p in (DATA / 'meta').glob('*') if p.is_file())
    manifest = {
        'source': 'Morpho official public GraphQL API via RpcPool; Base chainId 8453',
        'snapshot_filter': {'chainId_in': [8453], 'healthFactor_lte': 1},
        'strict_result_rule': 'All returned HF values were <1; rows are source-index results, not an atomic global snapshot.',
        'page_count': len(pages), 'page_info': [p['pageInfo'] for p in pages],
        'pagination_check': {'all_count_matches_rows': all(x['count_matches_rows'] for x in page_checks),
            'countTotal_consistent': len({x['countTotal'] for x in page_checks}) == 1,
            'unique_ids_equal_countTotal': len(unique_positions) == int(pages[0]['pageInfo']['countTotal']),
            'pages': page_checks, 'non_atomic_race_caveat': True},
        'pages_stored_utc': {p['name']: p['request'].get('stored_at_utc') for p in pages},
        'page_request_ids': api_request_ids, 'returned_positions': len(rows),
        'unique_position_ids': len(unique_positions), 'duplicate_position_ids': len(rows)-len(unique_positions),
        'distinct_markets': len(grouped), 'position_listed_true': sum(x.get('listed') is True for x in rows),
        'market_listed_true_for_positions': sum(x['market'].get('listed') is True for x in rows),
        'zero_collateral_positions': zero_c, 'zero_borrow_positions': zero_b,
        'nonzero_collateral_and_borrow': sum(
            (dec(x.get('state', {}).get('collateral')) or Decimal(0)) > 0 and
            (dec(x.get('state', {}).get('borrowAssets')) or Decimal(0)) > 0 for x in rows),
        'collateral_usd_missing': sum(x.get('state', {}).get('collateralUsd') is None for x in rows),
        'borrow_assets_usd_missing': sum(x.get('state', {}).get('borrowAssetsUsd') is None for x in rows),
        'healthFactor_min': min(float(x['healthFactor']) for x in rows),
        'healthFactor_max': max(float(x['healthFactor']) for x in rows),
        'api_position_state_timestamp_range_utc': [epoch(min(int(x['state']['timestamp']) for x in rows if x.get('state',{}).get('timestamp') is not None)),
                                                     epoch(max(int(x['state']['timestamp']) for x in rows if x.get('state',{}).get('timestamp') is not None))],
        'market_state_block_range': [min(state_blocks), max(state_blocks)],
        'market_state_timestamp_range_utc': [epoch(min(state_times)), epoch(max(state_times))],
        'public_chain_head': head_num, 'head_request_id': head.get('request_id'),
        'head_header_number': header_num, 'head_header_timestamp_utc': epoch(head_ts),
        'head_header_valid': head_num == header_num,
        'market_state_lag_blocks': [head_num-max(state_blocks), head_num-min(state_blocks)],
        'market_state_lag_seconds_at_header_time': [head_ts-max(state_times), head_ts-min(state_times)],
        'market_bad_debt_nonzero_count': len(bad_debt_nonzero),
        'market_bad_debt_nonzero_ids': [x['marketId'] for x in bad_debt_nonzero],
        't008_crosscheck': {'input_pages': t8_manifest.get('inputPageCount'), 'events': t8_manifest.get('events'),
            'uniqueEvents': t8_manifest.get('uniqueEvents'), 'market_count': t8_manifest.get('markets'),
            'delay_unique_observations': t8_manifest.get('delayUniqueObservations'),
            'delay_input': t8_manifest.get('delayInput'), 'market_matrix_rows': len(t8_rows),
            'intersection_markets': len(set(ids) & set(t8_by_id)),
            'intersecting_market_ids': [x['marketId'] for x in summary if x['marketId'].lower() in t8_by_id],
            'low_competitor_active_30d_count': len(low_active),
            'low_competitor_active_30d': [{'marketId':x['marketId'],'events30d':x['events30d'],
                'events90d':x['events90d'],'liquidators90d':x['liquidators90d']} for x in low_active],
            'delay_ge3_event_samples': [{'marketId':x['marketId'],'unhealthyLag':x['delayCrossingBrackets'][0]['unhealthyLag'],
                'healthyLag':x['delayCrossingBrackets'][0]['healthyLag'],'events30d':x['events30d'],
                'events90d':x['events90d'],'liquidators90d':x['liquidators90d'],
                'current_unhealthy_positions':market_counts.get(x['marketId'].lower(),0)} for x in delay_rows],
            'focus_intersections': candidate_matrix,
            'focus_intersections_low_competition': [{
                'marketId':x['marketId'],'position_count':market_counts.get(x['marketId'].lower(),0),
                'events30d':x.get('events30d'),'events90d':x.get('events90d'),
                'liquidators90d':x.get('liquidators90d')}
                for x in summary if x['marketId'].lower() in t8_by_id and
                t8_by_id[x['marketId'].lower()].get('candidate_low_competitor')]},
        'requests': {'graphql_post_count_from_ledger': len(graphql_by_id),
            'graphql_success_count': sum(any(e.get('outcome') == 'success' for e in es) for es in graphql_by_id.values()),
            'graphql_error_count': sum(any(e.get('outcome') == 'error' for e in es) for es in graphql_by_id.values()),
            'graphql_error_ids': [rid for rid,es in graphql_by_id.items() if any(e.get('outcome') == 'error' for e in es)],
            'graphql_schema_requests': 9, 'graphql_schema_budget': 10,
            'graphql_success_raw_archived': len(successful_graphql_ids & archived_graphql_raw_ids),
            'graphql_success_raw_missing_after_reprobe': sorted(successful_graphql_ids - archived_graphql_raw_ids),
            'graphql_error_body_unavailable_ids': sorted(failed_graphql_ids),
            'saved_raw_bytes': raw_total_bytes, 'saved_meta_bytes': meta_total_bytes,
            'matched_rpc_request_ids': len(rpc_ids), 'matched_rpc_events': len(rpc_matched),
            'matched_rpc_unique_attempts': len({(e.get('request_id'),e.get('attempt_id')) for e in rpc_matched}),
            'matched_rpc_methods': dict(Counter(e.get('method') for e in rpc_matched if e.get('outcome') == 'begin')),
            'matched_rpc_outcomes': dict(Counter(e.get('outcome') for e in rpc_matched))},
        'chain_check': {'head': chain.get('head'), 'head_timestamp': epoch(chain.get('header_timestamp')),
            'header_number_valid': chain_header_valid, 'market_last_update_before_header_timestamp': chain_last_update_valid,
            'market_last_update_checks': len(last_update_values),
            'candidates': [{k:x.get(k) for k in ('label','marketId','api_health_factor','chain_health_factor_estimate',
                'chain_is_unhealthy_estimate','market_interest_elapsed_seconds','chain_position_collateral_raw',
                'chain_debt_assets_accrued_up','chain_max_debt_loan_raw','oracle_price_raw','lltv',
                'market_bad_debt_api','market_realized_bad_debt_api','request_ids')}
                for x in chain.get('checks', [])], 'liquidation_branches': exact_liquidation_branches,
            'branch_calculation_failures': branch_calculation_failures,
            'incomplete_candidates': [{'label': x.get('label'), 'marketId': x.get('marketId'),
                'status': x.get('status'), 'reason': 'No valid call result / not retried'}
                for x in chain.get('checks', []) if x.get('status') != 'complete']},
        'usds_usdc_overlap': None if usds is None else {
            'marketId': usds['market']['marketId'], 'healthFactor': usds.get('healthFactor'),
            'collateral_raw': usds.get('state', {}).get('collateral'),
            'collateral_usd': usds.get('state', {}).get('collateralUsd'),
            'borrow_raw': usds.get('state', {}).get('borrowAssets'),
            'borrow_assets_usd': usds.get('state', {}).get('borrowAssetsUsd'),
            'position_listed': usds.get('listed'), 'market_listed': usds['market'].get('listed'),
            'oracle_type': (usds['market'].get('oracle') or {}).get('type'),
            'oracle_address': (usds['market'].get('oracle') or {}).get('address'),
            'lltv_wad': usds['market'].get('lltv'), 'market_bad_debt': usds['market'].get('badDebt'),
            'chain_check_skipped_reason': 'API collateralUsd is dust (~$1.14e-7), oracle type Unknown'},
        't008_quote_audit': {'summary_sha256': 'e77383d3034761ebe7beb69629b2cde2446b92eb846c81f24c2f4f731d6b32ab',
            'samm_quotes_excluded': True,
            'reason': 'T008 quote used AERO collateral 0x940181..., while pinned-chain market params show actual collateral 0x5fede9d65714907381a76aa9bf949219dd1c5023; do not infer liquidity.'},
    }
    (DATA / 'meta').mkdir(parents=True, exist_ok=True)
    (DATA / 'meta' / 'snapshot_summary.json').write_text(json.dumps(manifest, sort_keys=True, indent=2, ensure_ascii=False) + '\n')
    with (DATA / 'meta' / 'market_positions_summary.csv').open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=list(summary[0]) if summary else [])
        writer.writeheader(); writer.writerows(summary)
    print(json.dumps({k: manifest[k] for k in ('page_count','page_info','returned_positions','unique_position_ids',
        'duplicate_position_ids','distinct_markets','zero_collateral_positions','zero_borrow_positions',
        'collateral_usd_missing','borrow_assets_usd_missing','healthFactor_min','healthFactor_max',
        'market_state_block_range','market_state_lag_blocks','market_state_lag_seconds_at_header_time',
        'market_bad_debt_nonzero_count','t008_crosscheck','chain_check')}, sort_keys=True, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
