#!/usr/bin/env python3
"""Build a bounded offline tx/receipt corpus from original full-block RPC bodies."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tools.onchain_research import cycle_closure
from tools.onchain_research.gen_g024au_m_corpus import (
    _identity_conflicts, _swap_count, canonical, quantity, sha, load_json,
    HASH, TX_METHOD, RECEIPT_METHOD,
)

DATA = Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen')
SOURCES = [DATA / 'g024d', DATA / 'g024ab']
OUT = DATA / 'g024av/out'
REPAIR_OUT = DATA / 'g024av/repair-offline'
MAX_RAW, MAX_SAMPLES = 1200, 5


def _ledger(root):
    return sorted((root / 'ledger').glob('*.jsonl'))


def _chain(row, ledger):
    return str(row.get('chain') or ledger.stem)


def _frozen_request(dispatch):
    req = dispatch.get('request')
    if isinstance(req, dict):
        frozen = {'id': req.get('id'), 'method': req.get('method'), 'params': req.get('params')}
        aliases = (dispatch.get('rpc_id'), dispatch.get('jsonrpc_id'))
        ids = [x for x in [*aliases, req.get('id')] if x is not None]
        methods = [x for x in (dispatch.get('request_method'), req.get('method')) if x is not None]
        params = [x for x in (dispatch.get('request_params'), req.get('params')) if x is not None]
        frozen['dispatch_conflict'] = (len({canonical(x) for x in ids}) > 1 or
                                       len({canonical(x) for x in methods}) > 1 or
                                       len({canonical(x) for x in params}) > 1)
        return frozen
    return {
        'id': dispatch.get('rpc_id', dispatch.get('jsonrpc_id')),
        'method': dispatch.get('request_method'),
        'params': dispatch.get('request_params'),
    }


def _binding(method, request, rpc_response_id, result):
    """Return scope without trusting method/params copied into the response body."""
    if request.get('dispatch_conflict'):
        return 'UNKNOWN', 'dispatch_request_conflict'
    if request.get('method') is not None and request['method'] != method:
        return 'UNKNOWN', 'request_method_conflict'
    if request.get('id') is not None and rpc_response_id != request['id']:
        return 'UNKNOWN', 'response_id_mismatch'
    if request.get('id') is None or request.get('method') != method or not isinstance(request.get('params'), list):
        return 'UNKNOWN', None
    params = request['params']
    if method == RECEIPT_METHOD:
        wanted = params[0] if params else None
        actual = result.get('transactionHash')
        if not isinstance(wanted, str) or not HASH.fullmatch(wanted):
            return 'UNKNOWN', None
        if not isinstance(actual, str) or not HASH.fullmatch(actual):
            return 'UNKNOWN', None
        return ('MATCH', None) if wanted.lower() == actual.lower() else ('UNKNOWN', 'request_hash_conflict')
    if method == 'eth_getBlockByNumber':
        if len(params) >= 2 and params[1] is not True:
            return 'UNKNOWN', 'request_full_transactions_conflict'
        if len(params) < 2:
            return 'UNKNOWN', None
        requested = params[0]
        actual = quantity(result.get('number'))
        requested_number = quantity(requested)
        if requested_number is None or actual is None:
            return 'UNKNOWN', None
        return ('MATCH', None) if requested_number == actual else ('UNKNOWN', 'request_block_number_conflict')
    return 'UNKNOWN', None


def _raw_path(root, ledger, raw_path):
    """Resolve a ledger locator only within its source root and raw subtree."""
    if not isinstance(raw_path, str) or not raw_path or Path(raw_path).is_absolute():
        return None
    candidate = (ledger.parent.parent / raw_path).resolve()
    try:
        rel = candidate.relative_to(root)
    except ValueError:
        return None
    return candidate if 'raw' in rel.parts else None


def _collect_ledgers(sources):
    rows, excluded, errors = [], [], []
    state_counts = Counter()
    ledger_denominator = 0
    ledger_files = []
    raw_requested = set()
    for root in sources:
        for lp in _ledger(root):
            ledger_files.append(lp)
            try:
                lines = lp.read_text(errors='replace').splitlines()
            except OSError as exc:
                errors.append({'ledger': str(lp), 'reason': 'ledger_unreadable', 'detail': type(exc).__name__})
                continue
            for line_no, line in enumerate(lines, 1):
                if not line.strip():
                    continue
                ledger_denominator += 1
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    errors.append({'ledger': str(lp), 'line': line_no, 'reason': 'ledger_json_invalid'})
                    continue
                if not isinstance(row, dict):
                    excluded.append({'ledger': str(lp), 'line': line_no, 'reason': 'ledger_row_not_object'})
                    continue
                state = str(row.get('state', 'UNKNOWN')).lower()
                state_counts[state] += 1
                if state in ('error', 'timeout') or 'timeout' in state:
                    errors.append({'ledger': str(lp), 'line': line_no, 'state': state, 'reason': 'ledger_error_timeout'})
                raw_requested.add((root, lp, row.get('raw_path')))
                rows.append((root, lp, line_no, row))
    return rows, excluded, errors, state_counts, ledger_denominator, ledger_files, raw_requested


def _pair_rows(rows, excluded):
    groups = defaultdict(list)
    for root, lp, line_no, row in rows:
        rid = row.get('request_id')
        if rid is None:
            excluded.append({'ledger': str(lp), 'line': line_no, 'reason': 'request_id_missing'})
            continue
        groups[(str(root), str(lp), str(rid))].append((root, lp, line_no, row))
    pairs = []
    for (_, _, rid), records in groups.items():
        if len(records) != 2:
            excluded.append({'request_id': rid, 'reason': 'unexpected_request_record_count'})
            continue
        dispatches = [x for x in records if str(x[3].get('state', '')).lower() in ('dispatch', 'dispatched', 'pre')]
        responses = [x for x in records if str(x[3].get('state', '')).lower() in ('complete', 'post')]
        if len(dispatches) != 1 or len(responses) != 1:
            if not any(str(x[3].get('state', '')).lower() in ('error', 'timeout') for x in records):
                excluded.append({'request_id': rid, 'reason': 'dispatch_or_complete_missing_or_duplicate'})
            continue
        dispatch, response = dispatches[0], responses[0]
        drow, rrow = dispatch[3], response[3]
        methods = {x[3].get('method') for x in records if x[3].get('method') is not None}
        chains = {str(x[3].get('chain')) for x in records if x[3].get('chain') not in (None, '')}
        if len(methods) > 1 or len(chains) > 1:
            excluded.append({'request_id': rid, 'reason': 'method_or_chain_conflict'})
            continue
        method = rrow.get('method') or drow.get('method')
        request = _frozen_request(drow)
        pairs.append((dispatch[0], response[1], response[2], rrow, drow, request,
                      (str(dispatch[0]), str(response[1]), _chain(rrow, response[1])), method))
    return pairs


def analyze(sources=SOURCES, out=REPAIR_OUT):
    sources = [Path(x).resolve() for x in sources]
    rows, excluded, errors, state_counts, ledger_denominator, ledger_files, raw_requested = _collect_ledgers(sources)
    raw_locators = []
    for root, lp, rel in sorted(raw_requested, key=lambda x: (str(x[0]), str(x[1]), str(x[2]))):
        p = _raw_path(root, lp, rel)
        if p is None:
            excluded.append({'ledger': str(lp), 'raw_path': rel, 'reason': 'raw_path_outside_source_or_not_raw'})
        elif p not in raw_locators:
            raw_locators.append(p)
    raw_locators.sort()
    scan = set(raw_locators[:MAX_RAW])
    input_inventory = {}
    for p in ledger_files:
        input_inventory[str(p)] = {'kind': 'ledger', 'sha256': sha(p), 'status': 'KNOWN'}
    for p in raw_locators:
        if p in scan and p.is_file():
            input_inventory[str(p)] = {'kind': 'raw_body', 'sha256': sha(p), 'status': 'KNOWN'}
        elif p in scan:
            input_inventory[str(p)] = {'kind': 'raw_body', 'sha256': 'UNKNOWN', 'status': 'MISSING'}
        else:
            input_inventory[str(p)] = {'kind': 'raw_body', 'sha256': 'UNKNOWN', 'status': 'OVER_BUDGET'}

    pairs = _pair_rows(rows, excluded)
    blocks, receipts = defaultdict(list), defaultdict(list)
    intent_counts = Counter()
    for root, lp, line_no, row, dispatch, request, ns, method in pairs:
        if method not in ('eth_getBlockByNumber', RECEIPT_METHOD):
            continue
        raw = row.get('raw_path')
        p = _raw_path(root, lp, raw)
        expected = row.get('raw_sha256')
        if p is None or p not in scan:
            excluded.append({'request_id': row.get('request_id'), 'reason': 'raw_path_not_scanned_or_invalid'})
            continue
        actual_sha = input_inventory.get(str(p), {}).get('sha256')
        if not isinstance(expected, str) or actual_sha in (None, 'UNKNOWN'):
            excluded.append({'request_id': row.get('request_id'), 'reason': 'raw_sha_missing_or_body_missing'})
            continue
        if actual_sha.lower() != expected.lower():
            excluded.append({'request_id': row.get('request_id'), 'reason': 'declared_body_sha_mismatch'})
            continue
        try:
            body = load_json(p)
        except (OSError, json.JSONDecodeError):
            excluded.append({'request_id': row.get('request_id'), 'reason': 'body_json_invalid'})
            continue
        result = body.get('result') if isinstance(body, dict) else None
        if not isinstance(result, dict):
            excluded.append({'request_id': row.get('request_id'), 'reason': 'result_not_object'})
            continue
        binding, binding_problem = _binding(method, request, body.get('id'), result)
        if binding_problem in ('response_id_mismatch', 'request_hash_conflict',
                               'request_block_number_conflict', 'dispatch_request_conflict',
                               'request_method_conflict', 'request_full_transactions_conflict'):
            excluded.append({'request_id': row.get('request_id'), 'reason': binding_problem})
            continue
        intent_counts[binding] += 1
        ref = {'result': result, 'body': str(p), 'body_sha256': actual_sha,
               'ledger': str(lp), 'ledger_sha256': input_inventory[str(lp)]['sha256'],
               'line': line_no, 'request_id': row.get('request_id'), 'request': request,
               'binding': binding, 'ns': ns, 'root': str(root)}
        (blocks if method == 'eth_getBlockByNumber' else receipts)[ns].append(ref)

    by_hash, block_count, tx_obj_count = defaultdict(list), 0, 0
    for ns, refs in blocks.items():
        for b in refs:
            txs = b['result'].get('transactions')
            if not isinstance(txs, list):
                excluded.append({'request_id': b['request_id'], 'reason': 'transactions_not_array'})
                continue
            block_count += 1
            for i, tx in enumerate(txs):
                if not isinstance(tx, dict):
                    excluded.append({'request_id': b['request_id'], 'json_pointer': f'/result/transactions/{i}', 'reason': 'fullblock_transaction_not_object'})
                    continue
                tx_obj_count += 1
                h = tx.get('hash')
                if not isinstance(h, str) or not HASH.fullmatch(h):
                    excluded.append({'request_id': b['request_id'], 'reason': 'tx_hash_invalid'})
                    continue
                by_hash[(ns, h.lower())].append((tx, b, i))
    receipt_index = defaultdict(list)
    for ns, refs in receipts.items():
        for r in refs:
            h = r['result'].get('transactionHash')
            if isinstance(h, str) and HASH.fullmatch(h):
                receipt_index[(ns, h.lower())].append(r)

    candidates, paircount = [], 0
    for (ns, h), txrefs in by_hash.items():
        rr = receipt_index.get((ns, h), [])
        if not rr:
            continue
        paircount += 1
        txgroups, receiptgroups = defaultdict(list), defaultdict(list)
        for tx, b, idx in txrefs:
            txgroups[canonical(tx)].append((tx, b, idx))
        for ref in rr:
            receiptgroups[canonical(ref['result'])].append(ref)
        if len(txgroups) != 1 or len(receiptgroups) != 1:
            excluded.append({'tx_hash': h, 'reason': 'conflicting_duplicate_original_results',
                             'tx_variants': len(txgroups), 'receipt_variants': len(receiptgroups)})
            continue
        txrefs = next(iter(txgroups.values()))
        rr = next(iter(receiptgroups.values()))
        tx, b, idx = txrefs[0]
        if len({x[2] for x in txrefs}) != 1:
            excluded.append({'tx_hash': h, 'reason': 'duplicate_fullblock_array_position_conflict'})
            continue
        receipt_ref = rr[0]
        receipt, block = receipt_ref['result'], b['result']
        conflicts, unknown = [], []
        for field, left, right in [('blockHash', block.get('hash'), tx.get('blockHash')),
                                   ('blockNumber', block.get('number'), tx.get('blockNumber')),
                                   ('blockHash', block.get('hash'), receipt.get('blockHash')),
                                   ('blockNumber', block.get('number'), receipt.get('blockNumber'))]:
            if left is None or right is None:
                unknown.append(field + '_identity_missing')
            elif field == 'blockNumber':
                if quantity(left) is None or quantity(right) is None:
                    unknown.append(field + '_identity_malformed')
                elif quantity(left) != quantity(right):
                    conflicts.append(field + '_identity_conflict')
            elif str(left).lower() != str(right).lower():
                conflicts.append(field + '_identity_conflict')
        conflicts += _identity_conflicts(tx, receipt)
        actual_index = quantity(tx.get('transactionIndex'))
        receipt_index_value = quantity(receipt.get('transactionIndex'))
        if actual_index is None:
            unknown.append('transactionIndex_missing_or_invalid')
        elif actual_index != idx:
            conflicts.append('transactionIndex_array_position_conflict')
        if receipt_index_value is None:
            unknown.append('receipt_transactionIndex_missing_or_invalid')
        elif actual_index is not None and receipt_index_value != actual_index:
            conflicts.append('receipt_transactionIndex_conflict')
        for field in ('from', 'to'):
            if field in tx and field in receipt and tx[field] is not None and receipt[field] is not None:
                if str(tx[field]).lower() != str(receipt[field]).lower():
                    conflicts.append(field + '_identity_conflict')
            elif field not in tx or field not in receipt:
                unknown.append(field + '_identity_missing')
        if conflicts:
            excluded.append({'tx_hash': h, 'reason': 'identity_contradiction:' + ','.join(sorted(set(conflicts)))})
            continue
        if unknown:
            excluded.append({'tx_hash': h, 'reason': 'identity_UNKNOWN:' + ','.join(sorted(set(unknown)))})
            continue
        status = quantity(receipt.get('status'))
        swaps, swap_unknown = _swap_count(receipt, h)
        if swaps is None or swap_unknown:
            excluded.append({'tx_hash': h, 'reason': 'swap_identity_or_shape_unknown', 'details': swap_unknown})
            continue
        kind = 'failed' if status == 0 else 'singleSwap' if status == 1 and swaps == 1 else None
        if not kind:
            continue
        candidates.append((kind, h, tx, receipt, b, idx, receipt_ref, txrefs, rr))

    selected = []
    for kind, limit in [('failed', 3), ('singleSwap', 2)]:
        selected.extend([x for x in candidates if x[0] == kind][:limit])
    fixtures, diagnostics = [], []
    msha = sha(ROOT / 'tools/onchain_research/cycle_closure.py')
    for n, (kind, h, tx, receipt, b, idx, r, txrefs, rrefs) in enumerate(selected, 1):
        sample = f'g024av-{n:02d}'
        def prov(refs, pointer):
            first = refs[0]
            return {'original_rpc_body_path': first['body'], 'body_sha256': first['body_sha256'],
                    'json_pointer': pointer, 'ledger_path': first['ledger'],
                    'ledger_sha256': first['ledger_sha256'], 'request_id': first['request_id'],
                    'chain_namespace': first['ns'][2], 'request_intent': first['request'],
                    'request_binding': first['binding'], 'duplicate_original_count': len(refs),
                    'original_locators': [{'body_path': x['body'], 'body_sha256': x['body_sha256'],
                        'ledger_path': x['ledger'], 'ledger_sha256': x['ledger_sha256'],
                        'line': x['line'], 'request_id': x['request_id'],
                        'request_binding': x['binding']} for x in refs]}
        fixture = {'sample_id': sample, 'classification': kind, 'tx': tx, 'receipt': receipt,
                   'namespace': {'source_root': b['root'], 'ledger_path': b['ledger'], 'chain': b['ns'][2]},
            'provenance': {'tx': prov([x[1] for x in txrefs], f'/result/transactions/{idx}'),
                                  'receipt': prov(rrefs, '/result')},
                   'facts': {'hash': h, 'status': quantity(receipt.get('status')),
                       'blockHash': b['result'].get('hash'), 'blockNumber': b['result'].get('number'),
                       'transactionIndex': tx.get('transactionIndex', 'UNKNOWN'),
                       'gasUsed': receipt.get('gasUsed', 'UNKNOWN'),
                       'effectiveGasPrice': receipt.get('effectiveGasPrice', 'UNKNOWN'),
                       'standard_swap_shape_count': _swap_count(receipt, h)[0]},
                   'economic_net': 'UNKNOWN', 'real_cycle': 'UNKNOWN'}
        fixtures.append(fixture)
        diagnostics.append({'sample_id': sample, 'analysis': cycle_closure.analyze(tx, receipt),
                            'cycle_closure_sha256': msha, 'scope': 'diagnostic only; no accounting inference'})

    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    summary = {'source_roots': [str(x) for x in sources], 'raw_body_denominator': len(raw_locators),
        'raw_bodies_scanned': len(scan), 'raw_bodies_not_scanned': max(0, len(raw_locators) - len(scan)),
        'raw_body_budget': MAX_RAW, 'ledger_rows': ledger_denominator, 'ledger_states': dict(state_counts),
        'ledger_error_count': sum(1 for x in errors if x.get('state') == 'error'),
        'ledger_timeout_count': sum(1 for x in errors if x.get('state') == 'timeout' or 'timeout' in str(x.get('state', ''))),
        'malformed_ledger_count': sum(1 for x in errors if x.get('reason') == 'ledger_json_invalid'),
        'fullblock_results': block_count, 'fullblock_transaction_objects': tx_obj_count,
        'hash_matched_pairs': paircount, 'request_binding_counts': dict(intent_counts),
        'candidate_counts': dict(Counter(x[0] for x in candidates)),
        'selected_counts': dict(Counter(x['classification'] for x in fixtures)),
        'selected_samples': len(fixtures), 'excluded_count': len(excluded) + len(errors),
        'excluded': excluded + errors,
        'NOT_TESTED': {k: 'no qualifying original evidence' for k in ('failed', 'singleSwap')
                       if not any(x['classification'] == k for x in fixtures)},
        'native': 'UNKNOWN', 'internal': 'UNKNOWN', 'L1': 'UNKNOWN', 'FX': 'UNKNOWN',
        'net': 'UNKNOWN', 'real_cycle': 'UNKNOWN', 'M_sha256': msha}
    files = {'fixtures.json': fixtures, 'manifest.json': summary, 'diagnostics.json': diagnostics}
    for name, obj in files.items():
        (out / name).write_text(json.dumps(obj, indent=2, sort_keys=True) + '\n')
    outputs = {name: sha(out / name) for name in files}
    sha_manifest = {'generator_sha256': sha(Path(__file__)), 'generator_path': str(Path(__file__).resolve()),
        'inputs': input_inventory, 'outputs': {str(out / name): digest for name, digest in outputs.items()},
        'sha256_manifest_path': str(out / 'sha256.json')}
    (out / 'sha256.json').write_text(json.dumps(sha_manifest, indent=2, sort_keys=True) + '\n')
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, action='append')
    parser.add_argument('--out', type=Path, default=REPAIR_OUT)
    args = parser.parse_args()
    summary = analyze(args.source or SOURCES, args.out)
    keys = ('raw_body_denominator', 'raw_bodies_scanned', 'raw_bodies_not_scanned',
            'ledger_rows', 'fullblock_results', 'fullblock_transaction_objects',
            'hash_matched_pairs', 'request_binding_counts', 'candidate_counts',
            'selected_counts', 'NOT_TESTED', 'M_sha256')
    print(json.dumps({k: summary[k] for k in keys} | {'out': str(args.out)}, sort_keys=True))


if __name__ == '__main__':
    main()
