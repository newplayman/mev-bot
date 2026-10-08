#!/usr/bin/env python3
"""Offline monthly reconciliation of OP R-010 WETH/WETH evidence vs T-007."""
from __future__ import annotations

import json
import statistics
from decimal import Decimal
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

DATA = Path('/Volumes/My Passport/Local-Migrations/base-research-data')
R009 = DATA / 'T-003b/OP-r009'
R010 = DATA / 'T-003b/OP-r010/sample50_economics.json'
T007 = DATA / 'T-007/OP-r012'
COVERAGE = T007 / 'coverage_summary_checkpoint_20261008T215734922595+0000.json'
START = datetime.fromisoformat('2026-09-08T21:13:55+00:00')
END = datetime.fromisoformat('2026-10-08T21:13:55+00:00')
WETH = '0x4200000000000000000000000000000000000006'
E288 = '0xe288c8a0cebaca52e68b1414b03fe0625af0698c'


def as_int(value: object) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return int(value, 0) if value.startswith('0x') else int(value)
    raise ValueError(f'not an integer: {value!r}')


def event_values(item: dict) -> tuple[int, int]:
    params = item.get('decoded', {}).get('parameters', [])
    by_name = {p.get('name'): p.get('value') for p in params}
    return as_int(by_name['amountOut']), as_int(by_name['amountIn'])


def event_row(item: dict, pair: str) -> dict:
    ts = datetime.fromisoformat(item['block_timestamp'].replace('Z', '+00:00')).astimezone(timezone.utc)
    out_amount, in_amount = event_values(item)
    index = as_int(item.get('index', item.get('log_index')))
    return {
        'pair': pair.lower(), 'tx_hash': item['transaction_hash'].lower(),
        'block_hash': item['block_hash'].lower(), 'log_index': index,
        'topics': [str(x or '').lower() for x in item.get('topics', [])], 'data': str(item.get('data') or '').lower(),
        'timestamp': ts, 'month': ts.strftime('%Y-%m'),
        'amount_out_raw': out_amount, 'amount_in_raw': in_amount,
        'gross_raw': out_amount - in_amount,
    }


def median_raw(rows: list[dict], key: str) -> str | None:
    values = sorted(r[key] for r in rows)
    if not values:
        return None
    n = len(values)
    if n % 2:
        return str(values[n // 2])
    return str(Decimal(values[n // 2 - 1] + values[n // 2]) / 2)


def read_wrapped_pages() -> list[dict]:
    result = []
    files = [R009 / 'pair_weth_weth_148870810_logs_page1.json']
    files += sorted(R009.glob('pair_weth_weth_page_*.json'))
    for path in files:
        body = json.loads(path.read_text())['body']
        for item in body.get('items', []):
            if item.get('decoded', {}).get('method_call', '').startswith('SwappedExactAmountOut('):
                result.append(event_row(item, E288))
    return result


def main() -> dict:
    historical = read_wrapped_pages()
    history_keys = {(r['pair'], r['tx_hash'], r['log_index']) for r in historical}
    if len(historical) != 801 or len(history_keys) != 801:
        raise SystemExit(f'expected 801 unique historical events, got rows={len(historical)} unique={len(history_keys)}')

    coverage = json.loads(COVERAGE.read_text())
    same_asset_pairs = {row['pair'].lower() for row in coverage['same_asset_pairs']}
    if E288 not in same_asset_pairs or any(row['token_in'].lower() != WETH or row['token_out'].lower() != WETH for row in coverage['same_asset_pairs']):
        raise SystemExit('coverage same-asset pair inventory does not match expected WETH/WETH scope')

    recent_rows: dict[tuple[str, str, int], dict] = {}
    # R009 contributes the reused 801-event e288 history that the R012 summary joins offline.
    for row in historical:
        if START <= row['timestamp'] <= END:
            recent_rows[(row['pair'], row['tx_hash'], row['log_index'])] = row
    raw_dir = T007 / 'raw-pages'
    payload_conflicts = 0
    for path in sorted(raw_dir.glob('pair-*-page-*.json')):
        payload = json.loads(path.read_text())
        pair = str(payload.get('address') or '').lower()
        if pair not in same_asset_pairs:
            continue
        for item in payload.get('body', {}).get('items', []):
            if not item.get('decoded', {}).get('method_call', '').startswith('SwappedExactAmountOut('):
                continue
            row = event_row(item, pair)
            if not (START <= row['timestamp'] <= END):
                continue
            key = (row['pair'], row['tx_hash'], row['log_index'])
            previous = recent_rows.get(key)
            if previous and any(previous[k] != row[k] for k in ('block_hash', 'topics', 'data', 'gross_raw')):
                payload_conflicts += 1
            recent_rows[key] = row
    recent = list(recent_rows.values())
    if len(recent) != 129:
        raise SystemExit(f'expected 129 unique recent same-asset events, got {len(recent)}')

    economy = json.loads(R010.read_text())
    tx_rows = economy['transactions']
    strict = []
    for row in tx_rows:
        if not row.get('caller_WETH_equals_eventdiff'):
            continue
        if not row.get('fee_matches_exec_plus_l1') or row.get('token_transfers_overflow'):
            continue
        if as_int(row.get('tx_value_native_raw', '0')) != 0:
            continue
        other = row.get('other_sender_token_deltas_raw') or {}
        if other:
            continue
        net = as_int(row['caller_WETH_net_raw']) - as_int(row['fee_ETH_raw'])
        ts = datetime.fromisoformat(row['timestamp'].replace('Z', '+00:00')).astimezone(timezone.utc)
        strict.append({'tx_hash': row['hash'].lower(), 'month': ts.strftime('%Y-%m'), 'net_proxy_raw': net, 'timestamp': ts})
    if len(strict) != 34:
        raise SystemExit(f'R-010 strict proxy definition yielded {len(strict)}, expected 34')

    def monthly(rows: list[dict], value_key: str) -> list[dict]:
        grouped: dict[str, list[dict]] = defaultdict(list)
        for row in rows:
            grouped[row['month']].append(row)
        return [
            {'month': month, 'n': len(grouped[month]), 'median_raw': median_raw(grouped[month], value_key)}
            for month in sorted(grouped)
        ]

    strict_by_hash = {r['tx_hash']: r for r in strict}
    historical_by_month: dict[str, list[dict]] = defaultdict(list)
    for row in historical:
        historical_by_month[row['month']].append(row)
    strict_by_month: dict[str, list[dict]] = defaultdict(list)
    for row in strict:
        strict_by_month[row['month']].append(row)
    recent_by_month: dict[str, list[dict]] = defaultdict(list)
    for row in recent:
        recent_by_month[row['month']].append(row)
    matched_recent_strict = [r for r in strict if START <= r['timestamp'] <= END and r['tx_hash'] in {x['tx_hash'] for x in recent if x['pair'] == E288}]

    months = sorted(set(historical_by_month) | set(strict_by_month) | set(recent_by_month))
    monthly_rows = []
    for month in months:
        hist = historical_by_month.get(month, [])
        fee_rows = strict_by_month.get(month, [])
        rec = recent_by_month.get(month, [])
        def date_range(items: list[dict]) -> dict:
            if not items:
                return {'min_utc': None, 'max_utc': None}
            times = [r['timestamp'] for r in items]
            return {'min_utc': min(times).isoformat().replace('+00:00', 'Z'), 'max_utc': max(times).isoformat().replace('+00:00', 'Z')}
        recent_e288_month = [r for r in rec if r['pair'] == E288]
        monthly_rows.append({
            'month': month,
            'r010_e288_date_range': date_range(hist),
            'r010_fee_proxy_date_range': date_range(fee_rows),
            't007_recent_three_pair_date_range': date_range(rec),
            't007_recent_e288_date_range': date_range(recent_e288_month),
            'r010_e288_captured_log_n': len(hist),
            'r010_e288_captured_log_gross_median_wei': median_raw(hist, 'gross_raw'),
            'r010_even_sample_fee_proxy_n': len(fee_rows),
            'r010_fee_proxy_median_wei': median_raw(fee_rows, 'net_proxy_raw'),
            't007_recent_three_pair_n': len(rec),
            't007_recent_three_pair_gross_median_wei': median_raw(rec, 'gross_raw'),
            't007_recent_e288_n': sum(1 for r in rec if r['pair'] == E288),
            't007_recent_e288_gross_median_wei': median_raw([r for r in rec if r['pair'] == E288], 'gross_raw'),
        })

    strict_values = [r['net_proxy_raw'] for r in strict]
    recent_e288 = [r for r in recent if r['pair'] == E288]
    older_e288 = [r for r in historical if r['timestamp'] < START]
    result = {
        'generated_utc': datetime.now(timezone.utc).isoformat(),
        'source_scope': {
            'r010_pair': E288,
            'r010_history': '801 R009 Swap logs, block 149140506..157940999, 2026-03-19 through 2026-10-08; sampled fee details n=50 deterministic evenly spaced over 801, strict direct-caller fee proxy n=34',
            't007_recent': 'fixed window 2026-09-08T21:13:55Z..2026-10-08T21:13:55Z, all 3 WETH/WETH pairs, unique events n=129; e288 n=120',
            'recent_overlap_pair_e288_only': True,
            'payload_conflicts_recent': payload_conflicts,
        },
        'r010_full_801_date_range_utc': {'min': min(r['timestamp'] for r in historical).isoformat().replace('+00:00','Z'), 'max': max(r['timestamp'] for r in historical).isoformat().replace('+00:00','Z')},
        'r010_pre_window_e288_date_range_utc': {'min': min(r['timestamp'] for r in older_e288).isoformat().replace('+00:00','Z'), 'max': max(r['timestamp'] for r in older_e288).isoformat().replace('+00:00','Z')},
        'r010_recent_window_e288_date_range_utc': {'min': min(r['timestamp'] for r in recent_e288).isoformat().replace('+00:00','Z'), 'max': max(r['timestamp'] for r in recent_e288).isoformat().replace('+00:00','Z')},
        'r010_captured_801_gross_median_wei': median_raw(historical, 'gross_raw'),
        'r010_pre_window_e288_n': len(older_e288),
        'r010_pre_window_e288_gross_median_wei': median_raw(older_e288, 'gross_raw'),
        'r010_recent_window_e288_gross_under_1e14_wei_n': sum(r['gross_raw'] < 100_000_000_000_000 for r in recent_e288),
        'r010_captured_801_gross_under_1e14_wei_n': sum(r['gross_raw'] < 100_000_000_000_000 for r in historical),
        'r010_detail_sample_n': len(tx_rows),
        'r010_strict_fee_proxy_n': len(strict),
        'r010_strict_fee_proxy_median_wei': median_raw(strict, 'net_proxy_raw'),
        'r010_strict_fee_proxy_p90_nearest_rank_wei': sorted(strict_values)[int(0.9 * len(strict_values) + 0.999999) - 1],
        'r010_strict_fee_proxy_recent_window_n_same_e288': len(matched_recent_strict),
        'r010_strict_fee_proxy_recent_window_values_wei': [r['net_proxy_raw'] for r in matched_recent_strict],
        't007_recent_three_pair_n': len(recent),
        't007_recent_three_pair_gross_median_wei': median_raw(recent, 'gross_raw'),
        't007_recent_three_pair_gross_under_1e14_wei_n': sum(r['gross_raw'] < 100_000_000_000_000 for r in recent),
        't007_recent_e288_n': len(recent_e288),
        't007_recent_e288_gross_median_wei': median_raw(recent_e288, 'gross_raw'),
        'r010_pre_window_to_recent_e288_median_ratio': float(Decimal(median_raw(older_e288, 'gross_raw')) / Decimal(median_raw(recent_e288, 'gross_raw'))),
        'monthly': monthly_rows,
        'limitations': [
            'R010 strict fee proxy sample n=34 is a subset of deterministic n=50 transaction details; it is direct tx.from WETH delta minus reported L2+L1 fee, 1:1 ETH/WETH assumption, not total beneficiary PnL; operator/native/internal costs remain unknown.',
            'The 34 strict transactions are selected across the entire 801-event chronology, not a monthly random sample; monthly n is too small for trend inference.',
            'R010 captured 801 logs are one pair and extend from March through October; T007 recent 129 comprise three WETH/WETH pairs, with 120 e288 events. Compare same e288 pair separately before discussing recent compression.',
            'Historical raw logs stop at block 157940999, 6630 blocks before frozen head; T007 index freshness is incomplete for empty pages. Monthly observations are sample/capture coverage, not full-chain monthly populations.',
            'No fees are attached to all 801 logs or the 129 recent events. Recent zero-fee gross <0.0001 is not a recent net margin estimate.',
        ],
    }
    return result


if __name__ == '__main__':
    output = main()
    out = DATA / 'T-007/OP-r012/monthly_same_asset_reconciliation_r014.json'
    out.write_text(json.dumps(output, indent=2, sort_keys=True) + '\n')
    print(json.dumps({
        'output': str(out),
        'r010_captured_801_gross_median_wei': output['r010_captured_801_gross_median_wei'],
        'r010_pre_window_e288_n': output['r010_pre_window_e288_n'],
        'r010_pre_window_e288_gross_median_wei': output['r010_pre_window_e288_gross_median_wei'],
        'r010_pre_to_recent_median_ratio': output['r010_pre_window_to_recent_e288_median_ratio'],
        'r010_recent_e288_under_1e14': output['r010_recent_window_e288_gross_under_1e14_wei_n'],
        'r010_captured_801_n_gross_lt_1e14': output['r010_captured_801_gross_under_1e14_wei_n'],
        'r010_fee_proxy_n': output['r010_strict_fee_proxy_n'],
        'r010_fee_proxy_median_wei': output['r010_strict_fee_proxy_median_wei'],
        'r010_recent_same_pair_fee_proxy_n': output['r010_strict_fee_proxy_recent_window_n_same_e288'],
        't007_recent_3_pair_n': output['t007_recent_three_pair_n'],
        't007_recent_3_pair_gross_median_wei': output['t007_recent_three_pair_gross_median_wei'],
        't007_recent_3_pair_under_1e14': output['t007_recent_three_pair_gross_under_1e14_wei_n'],
        't007_recent_e288_n': output['t007_recent_e288_n'],
        't007_recent_e288_gross_median_wei': output['t007_recent_e288_gross_median_wei'],
        'recent_payload_conflicts': output['source_scope']['payload_conflicts_recent'],
    }, ensure_ascii=False, separators=(',', ':')))
