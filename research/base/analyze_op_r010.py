"""Offline summaries for the OP WETH/WETH R-010 sample and full-detail capture."""
from __future__ import annotations
import glob, json, statistics
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-003b')
LOG_DIR = ROOT / 'OP-r009'
DATA_DIR = ROOT / 'OP-r010'
LEDGER = Path('/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.jsonl')
WETH = '0x4200000000000000000000000000000000000006'
PERIOD = 21600
MIN_PRICE = 100
UINT192_MAX = (1 << 192) - 1  # Factory PairCreated targetAuctionPeriod, official manifest.

def timestamp(value: str) -> int:
    return int(datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp())

def quantile(values: list[int], p: int) -> int | None:
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    if not 1 <= p <= 99:
        raise ValueError('p must be between 1 and 99')
    return int(statistics.quantiles(sorted(values), n=100, method='inclusive')[p - 1])

def tpda_quote(last_at: int, last_price: int, period: int, now: int) -> int:
    if now < last_at:
        raise ValueError('now precedes last auction')
    if now == last_at:
        return UINT192_MAX
    return max(MIN_PRICE, (period * last_price) // (now - last_at))

def load_logs() -> list[dict]:
    rows = {}
    for filename in glob.glob(str(LOG_DIR / 'pair_weth_weth*.json')):
        if 'checkpoint' in filename:
            continue
        try:
            page = json.loads(Path(filename).read_text())
        except (OSError, ValueError):
            continue
        for item in page.get('body', {}).get('items', []):
            params = {p.get('name'): p.get('value') for p in item.get('decoded', {}).get('parameters', [])}
            tx_hash = item.get('transaction_hash')
            if tx_hash:
                rows[tx_hash] = {
                    'tx_hash': tx_hash, 'block': int(item['block_number']),
                    'index': int(item.get('index', 0)), 'timestamp': item['block_timestamp'],
                    'amountOut': int(params['amountOut']), 'amountIn': int(params['amountIn']),
                    'event_sender': params.get('sender'), 'event_receiver': params.get('receiver'),
                }
    return sorted(rows.values(), key=lambda row: (row['block'], row['index']))

def load_details() -> dict[str, dict]:
    rows = {}
    for filename in (DATA_DIR / 'tx_details_sample50.jsonl', DATA_DIR / 'tx_details_rest751.jsonl'):
        try:
            handle = filename.open()
        except FileNotFoundError:
            continue
        with handle:
            for line in handle:
                try:
                    row = json.loads(line)
                    if row.get('tx_hash') and row.get('body'):
                        rows[row['tx_hash']] = row
                except ValueError:
                    continue
    return rows

def load_ledger() -> dict[str, dict]:
    events = {}
    try:
        handle = LEDGER.open()
    except FileNotFoundError:
        return events
    with handle:
        for line in handle:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get('attempt_id') and row.get('provider') == 'blockscout_pro':
                if row.get('method') == 'blockscout_pro_tx_transaction' and row.get('outcome') == 'success':
                    events[row['attempt_id']] = row
    return events

def analyze(include_partial: bool = False) -> dict:
    logs = load_logs()
    details = load_details()
    ledger = load_ledger()
    # While the full capture is in flight, keep the interim result to the
    # predeclared evenly spaced 50-event sample. Once all hashes are present,
    # report the full population automatically.
    sample_hashes = set()
    try:
        for line in (DATA_DIR / 'tx_details_sample50.jsonl').read_text().splitlines():
            sample_hashes.add(json.loads(line)['tx_hash'])
    except (OSError, ValueError, KeyError):
        pass
    full_population = len(logs) > 0 and all(row['tx_hash'] in details for row in logs)
    if not include_partial and not full_population and sample_hashes:
        details = {h: row for h, row in details.items() if h in sample_hashes}
    metrics = []
    senders = {}
    for index, log in enumerate(logs):
        saved = details.get(log['tx_hash'])
        if not saved:
            continue
        body = saved['body']
        tx_from = (body.get('from') or {}).get('hash', '').lower()
        tx_to = (body.get('to') or {}).get('hash', '').lower()
        deltas = {}
        for transfer in body.get('token_transfers') or []:
            token = (transfer.get('token') or {}).get('address_hash', '').lower()
            value = int((transfer.get('total') or {}).get('value') or 0)
            source = (transfer.get('from') or {}).get('hash', '').lower()
            dest = (transfer.get('to') or {}).get('hash', '').lower()
            if dest == tx_from:
                deltas[token] = deltas.get(token, 0) + value
            if source == tx_from:
                deltas[token] = deltas.get(token, 0) - value
        sender_weth = deltas.get(WETH, 0)
        fee = int((body.get('fee') or {}).get('value') or 0)
        gas = int(body.get('gas_used') or 0)
        gas_price = int(body.get('gas_price') or 0)
        l1_fee = int(body.get('l1_fee') or 0)
        native_value = int(body.get('value') or 0)
        gross = log['amountOut'] - log['amountIn']
        previous = logs[index - 1] if index else None
        predicted = None
        gross_be_delay = None
        net_be_delay = None
        previous_gap = None
        if previous:
            anchor = timestamp(previous['timestamp'])
            now = timestamp(log['timestamp'])
            previous_gap = now - anchor
            predicted = tpda_quote(anchor, previous['amountIn'], PERIOD, now)
            if log['amountOut'] >= 100:
                be = anchor + (PERIOD * previous['amountIn']) // (log['amountOut'] + 1) + 1
                gross_be_delay = now - be
            net_threshold = log['amountOut'] - fee  # assumes 1 ETH == 1 WETH and one actor bears both legs
            if net_threshold >= 100:
                be = anchor + (PERIOD * previous['amountIn']) // (net_threshold + 1) + 1
                net_be_delay = now - be
        attempt = saved.get('attempt_id')
        ledger_event = ledger.get(attempt, {})
        metrics.append({
            'tx_hash': log['tx_hash'], 'block': log['block'], 'timestamp': log['timestamp'],
            'event_index': log['index'], 'tx_from': tx_from, 'tx_to': tx_to,
            'event_sender': log['event_sender'], 'event_receiver': log['event_receiver'],
            'amountOut_raw_WETH': log['amountOut'], 'amountIn_raw_WETH': log['amountIn'],
            'pair_gross_raw_WETH': gross, 'sender_direct_WETH_net_raw': sender_weth,
            'sender_WETH_net_matches_pair_spread': sender_weth == gross,
            'sender_direct_other_erc20_deltas_raw': {k: v for k, v in deltas.items() if k != WETH and v},
            'tx_value_native_raw': native_value, 'reported_fee_raw_ETH': fee,
            'is_pending_update': body.get('is_pending_update'),
            'fee_matches_gas_plus_l1': fee == gas * gas_price + l1_fee,
            'gas_used': gas, 'gas_price': gas_price, 'l1_fee_raw_ETH': l1_fee,
            'token_transfers_overflow': body.get('token_transfers_overflow'),
            'curve_input_reconstructed_raw': predicted,
            'curve_matches_event_amountIn': predicted == log['amountIn'] if predicted is not None else None,
            'previous_auction_elapsed_seconds': previous_gap,
            'gross_pair_BE_delay_seconds_conditional': gross_be_delay,
            'fee_adjusted_BE_delay_seconds_conditional': net_be_delay,
            'request_id': saved.get('request_id'), 'attempt_id': attempt,
            'credits_remaining': ledger_event.get('credits_remaining'),
            'status': body.get('status'),
        })
        senders[tx_from] = senders.get(tx_from, 0) + 1
    total = len(metrics)
    ordered_senders = sorted(senders.items(), key=lambda item: (-item[1], item[0]))
    same_sender = [m for m in metrics if m['sender_WETH_net_matches_pair_spread']
                   and m['token_transfers_overflow'] is False
                   and m['is_pending_update'] is False
                   and m['tx_value_native_raw'] == 0
                   and m['status'] == 'ok'
                   and m['fee_matches_gas_plus_l1']
                   and not m['sender_direct_other_erc20_deltas_raw']]
    sender_fee_margin = [m['sender_direct_WETH_net_raw'] - m['reported_fee_raw_ETH'] for m in same_sender]
    nonzero_fee = [m for m in same_sender if m['reported_fee_raw_ETH'] > 0]
    reward_fee_ratios = [m['sender_direct_WETH_net_raw'] / m['reported_fee_raw_ETH'] for m in nonzero_fee]
    net_fee_ratios = [(m['sender_direct_WETH_net_raw'] - m['reported_fee_raw_ETH']) / m['reported_fee_raw_ETH'] for m in nonzero_fee]
    def ratio_distribution(values):
        if not values:
            return {'n': 0, 'median': None, 'p90': None}
        sorted_values = sorted(values)
        q90 = statistics.quantiles(sorted_values, n=100, method='inclusive')[89] if len(values) > 1 else values[0]
        return {'n': len(values), 'median': round(statistics.median(values), 6), 'p90': round(q90, 6)}
    gross_delays = [m['gross_pair_BE_delay_seconds_conditional'] for m in metrics if m['gross_pair_BE_delay_seconds_conditional'] is not None]
    net_delays = [m['fee_adjusted_BE_delay_seconds_conditional'] for m in same_sender if m['fee_adjusted_BE_delay_seconds_conditional'] is not None]
    latest_credit_event = max((event for event in ledger.values() if event.get('credits_remaining') is not None), key=lambda event: event.get('utc', ''), default={})
    summary = {
        'population_logs': len(logs), 'transaction_details_saved': total,
        'coverage_fraction': total / len(logs) if logs else 0,
        'block_range': [logs[0]['block'], logs[-1]['block']] if logs else None,
        'successful_detail_count': sum(m['status'] == 'ok' for m in metrics),
        'transfer_complete_count': sum(m['token_transfers_overflow'] is False for m in metrics),
        'tx_fee_matches_gas_plus_l1': sum(m['fee_matches_gas_plus_l1'] for m in metrics),
        'reconstructed_price_matches_event': sum(m['curve_matches_event_amountIn'] is True for m in metrics),
        'reconstructed_price_n': sum(m['curve_matches_event_amountIn'] is not None for m in metrics),
        'tx_from_sender_unique': len(senders),
        'tx_from_top_shares': [{'address': a, 'count': c, 'share': c / total if total else None} for a, c in ordered_senders[:5]],
        'sender_visible_weth_minus_fee_proxy': {
            'n_equal_to_pair_spread_no_other_direct_costs_no_overflow': len(sender_fee_margin),
            'median_raw': int(statistics.median(sender_fee_margin)) if sender_fee_margin else None,
            'p90_raw': quantile(sender_fee_margin, 90),
            'positive_count': sum(x > 0 for x in sender_fee_margin),
            'negative_count': sum(x < 0 for x in sender_fee_margin),
            'zero_fee_count': sum(m['reported_fee_raw_ETH'] == 0 for m in same_sender),
            'gross_sender_WETH_reward_to_API_fee_ratio': ratio_distribution(reward_fee_ratios),
            'net_sender_proxy_to_API_fee_ratio': ratio_distribution(net_fee_ratios),
            'qualification': 'Only tx.from direct WETH delta rows equal to Pair amountOut-amountIn, with no non-WETH ERC-20 delta, no tx.value, non-pending detail and no transfer overflow; ETH fees converted 1:1 to WETH. Internal native flows, operator-beneficiary control, and USD valuation remain unverified.'
        },
        'pair_level_gross_BE_delay_seconds_conditional': {'n': len(gross_delays), 'median': int(statistics.median(gross_delays)) if gross_delays else None, 'p90': quantile(gross_delays, 90)},
        'pair_level_fee_adjusted_BE_delay_seconds_conditional': {'n': len(net_delays), 'median': int(statistics.median(net_delays)) if net_delays else None, 'p90': quantile(net_delays, 90)},
        'batch_share': 'Unknown across other pairs; this sample contains 1 pair event per 1 distinct transaction hash.',
        'net_profit_usd': None,
        'credits_remaining_last_observation': latest_credit_event.get('credits_remaining'),
        'credits_observation_utc': latest_credit_event.get('utc'),
        'ledger_usage_source': str(LEDGER),
        'caveats': [
            'Break-even delay is conditional on unchanged WETH amountOut being available and 1 ETH = 1 WETH; maxAmountOut/source inventory was not historical-state checked.',
            'Pair-level curve/reward margin is not attributed to tx.from where their direct WETH delta differs from pair spread.',
            'Native internal transfers, beneficiary control and USD prices are unverified; do not call this complete net PnL.',
            'Block-time conversion not calculated; timestamps have second precision.',
        ]
    }
    return {'captured_utc': datetime.now(timezone.utc).isoformat(), 'summary': summary, 'transactions': metrics}

if __name__ == '__main__':
    result = analyze()
    target = DATA_DIR / 'analysis_current.json'
    target.write_text(json.dumps(result, indent=2))
    print(json.dumps(result['summary'], indent=2))
