#!/usr/bin/env python3
"""Bounded offline replay of frozen Berachain and PulseChain evidence."""
from __future__ import annotations

import copy
import csv
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen')
OUT = DATA / 'g024bc/repair-offline'
BERA = DATA / 'g024b/berachain'
PULSE = DATA / 'g024ab/pulsechain'
PULSE_LEDGER = DATA / 'g024ab/ledger/pulsechain.jsonl'
MAX_FILES, MAX_PAIRS, PER_CHAIN, MAX_EXAMPLES = 400, 100, 50, 3
sys.path.insert(0, str(ROOT))
from tools.onchain_research import cycle_closure as m  # noqa: E402
from tools.onchain_research import gen_g024ba_real_fixture as ba  # noqa: E402


def sha_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def sha(path: Path) -> str:
    return sha_bytes(path.read_bytes())


class SourceReader:
    """Single admission/read/hash/parse gate; cached bytes count once per file."""
    def __init__(self, max_files=MAX_FILES):
        self.max_files = max_files
        self.raw: dict[str, bytes] = {}
        self.inputs: dict[str, str] = {}
        self.not_scanned: list[dict] = []
        self.parsed: set[str] = set()

    @staticmethod
    def key(path: Path) -> str:
        return str(path.resolve())

    def read(self, path: Path):
        key = self.key(path)
        if key in self.raw:
            return self.raw[key]
        if len(self.raw) >= self.max_files:
            self.not_scanned.append({'locator': key, 'reason': 'max_input_files_reached'})
            return None
        # Admission is recorded before opening, hashing, or parsing the file.
        try:
            raw = path.read_bytes()
        except OSError as exc:
            self.not_scanned.append({'locator': key, 'reason': 'read_error', 'error': type(exc).__name__})
            return None
        self.raw[key] = raw
        self.inputs[key] = sha_bytes(raw)
        return raw

    def json(self, path: Path):
        key = self.key(path)
        raw = self.read(path)
        if raw is None:
            return None
        try:
            value = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            return None
        self.parsed.add(key)
        return value


def hx(v):
    try:
        return m.hxint(v)
    except (ValueError, TypeError, OverflowError):
        return None


def fee_wei(receipt):
    if not isinstance(receipt, dict):
        return None
    used, price = hx(receipt.get('gasUsed')), hx(receipt.get('effectiveGasPrice'))
    return str(used * price) if used is not None and price is not None else None


def same_to_coverage(sample_count, full_window_count=None):
    if full_window_count is None:
        return {'status': 'SAMPLE_ONLY', 'sample_count': sample_count, 'full_window_count': 'UNKNOWN'}
    return {'status': 'FULL_WINDOW', 'sample_count': sample_count, 'full_window_count': full_window_count}


def strict_positive(result, flows, status, actor_match):
    if status != 1 or result.get('swap_event_count', 0) < 2 or not actor_match:
        return False
    return ba._positive(result, flows)


def exact_copy_matches(original, copied):
    return original == copied


def pair_identity(chain, tx):
    return chain, (tx.get('hash') or '').lower(), hx(tx.get('transactionIndex'))


def _identity_conflict(identity, seen_hash, seen_index):
    tx_hash, index, block_hash, _ = identity
    return seen_hash.get(tx_hash) or (seen_index.get((block_hash, index)) if index is not None else None)


def _request_status(row, line):
    return {'line': line, 'locator': row.get('raw_path', f"ledger:{line}"),
            'request_id': row.get('request_id') or 'UNKNOWN',
            'status': row.get('state', 'UNKNOWN'), 'method': row.get('method', 'UNKNOWN'),
            'namespace_chain': row.get('chain', 'UNKNOWN'),
            'http_status': row.get('http_status', row.get('httpStatus')) or 'UNKNOWN',
            'rpc_error': row.get('error', row.get('rpc_error')) or 'UNKNOWN',
            'request_intent': row.get('request_intent', 'UNKNOWN')}


def _read_ledger(reader: SourceReader):
    raw = reader.read(PULSE_LEDGER)
    if raw is None:
        return {'rows': [], 'counts': {}, 'request_status': {'rows': 0, 'status': 'NOT_SCANNED'},
                'raw_index': {}}
    rows = []
    for line_no, line in enumerate(raw.decode('utf-8', errors='replace').splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            rows.append({'_invalid_line': line_no, 'state': 'INVALID_JSON'})
            continue
        if isinstance(row, dict):
            row['_ledger_line'] = line_no
            rows.append(row)
    reader.parsed.add(reader.key(PULSE_LEDGER))
    counts = {}
    raw_index = {}
    for row in rows:
        method, state = row.get('method', 'UNKNOWN'), row.get('state', 'UNKNOWN')
        key = f"{method}/{state}"
        counts[key] = counts.get(key, 0) + 1
        if row.get('chain') == 'pulsechain' and row.get('state') == 'complete' and row.get('method') in (
                'eth_getTransactionByHash', 'eth_getTransactionReceipt') and row.get('raw_path'):
            path = DATA / 'g024ab' / row['raw_path']
            if not path.resolve().is_relative_to((DATA / 'g024ab').resolve()):
                continue
            raw_index.setdefault(str(path.resolve()), []).append(row)
    status = {'rows': len(rows), 'body_linked': 0, 'body_missing': 0,
              'request_lines': [_request_status(r, r.get('_ledger_line')) for r in rows]}
    for path_text in raw_index:
        if Path(path_text).is_file():
            status['body_linked'] += 1
        else:
            status['body_missing'] += 1
    return {'rows': rows, 'counts': counts, 'request_status': status, 'raw_index': raw_index}


def _raw_originals(reader, ledger):
    """Load each ledger-linked body once, indexing validated result objects."""
    indexed = {'eth_getTransactionByHash': {}, 'eth_getTransactionReceipt': {}}
    for path_text, rows in ledger['raw_index'].items():
        path = Path(path_text)
        body = reader.json(path)
        if not isinstance(body, dict):
            continue
        result = body.get('result')
        if not isinstance(result, dict):
            continue
        for row in rows:
            method = row.get('method')
            expected = row.get('raw_sha256')
            # SHA is sourced only from the already admitted bytes in the reader.
            actual = reader.inputs.get(path_text)
            if not expected or expected != actual:
                continue
            identity = result.get('hash') if method == 'eth_getTransactionByHash' else result.get('transactionHash')
            if identity:
                indexed[method].setdefault(identity.lower(), []).append((path, result, row))
    return indexed


def _bind_copy(tx, receipt, original_index):
    txhash = (tx.get('hash') or '').lower()
    if not txhash or txhash != (receipt.get('transactionHash') or '').lower():
        return {'status': 'UNKNOWN', 'reason': 'tx_receipt_hash_missing_or_mismatch'}
    methods = ('eth_getTransactionByHash', 'eth_getTransactionReceipt')
    candidates = {method: original_index[method].get(txhash, []) for method in methods}
    if any(len(candidates[meth]) != 1 for meth in methods):
        return {'status': 'UNKNOWN', 'reason': 'unique_original_getByHash_and_receipt_not_bound'}
    originals = {}
    for method, copied in ((methods[0], tx), (methods[1], receipt)):
        path, original, row = candidates[method][0]
        if not exact_copy_matches(original, copied):
            return {'status': 'UNKNOWN', 'reason': 'copy_differs_from_original_body', 'original': str(path)}
        originals[method] = {'path': str(path), 'sha256': row['raw_sha256'],
                             'expected_ledger_sha256': row['raw_sha256'],
                             'json_pointer': '/result', 'request_id': row.get('request_id'),
                             'request_intent': row.get('request_intent', 'UNKNOWN'),
                             'ledger_line': row.get('_ledger_line'),
                             'method': row.get('method'), 'namespace_chain': row.get('chain', 'UNKNOWN')}
        if not row.get('request_id'):
            originals[method]['request_intent'] = 'UNKNOWN'
    fields = ('blockNumber', 'blockHash', 'transactionIndex')
    for field in fields:
        left, right = tx.get(field), receipt.get(field)
        if left is None or right is None:
            return {'status': 'UNKNOWN', 'reason': f'independent_{field}_missing'}
        if (left.lower() != right.lower()) if field == 'blockHash' and isinstance(left, str) and isinstance(right, str) else (hx(left) != hx(right)):
            return {'status': 'UNKNOWN', 'reason': f'independent_{field}_mismatch'}
    return {'status': 'VERIFIED_ORIGINAL', 'originals': originals,
            'pair_body_sha256': ba.pair_sha(tx, receipt)}


def pulse_pairs(coverage, max_files=MAX_FILES):
    """Only pair same-stem frozen copies after independent original binding."""
    reader = coverage.setdefault('_reader', SourceReader(max_files))
    txs = sorted(PULSE.glob('*.tx.json'))
    recs = {p.name[:-13]: p for p in PULSE.glob('*.receipt.json')}
    coverage['candidate_files_listed'] = len(txs) + len(recs) + 1
    coverage.setdefault('listed_locators', []).extend(str(p) for p in txs + list(recs.values()))
    coverage['listed_locators'].append(str(PULSE_LEDGER))
    ledger = _read_ledger(reader)
    coverage['listed_locators'].extend(ledger['raw_index'].keys())
    original_index = _raw_originals(reader, ledger)
    pairs, excluded, seen_hash, seen_index = [], [], {}, {}
    for txp in txs:
        if len(pairs) >= PER_CHAIN:
            break
        stem = txp.name[:-8]
        rp = recs.get(stem)
        if not rp:
            excluded.append({'chain': 'pulsechain', 'locator': str(txp), 'reason': 'receipt_missing'})
            continue
        tx, receipt = reader.json(txp), reader.json(rp)
        if not isinstance(tx, dict) or not isinstance(receipt, dict):
            excluded.append({'chain': 'pulsechain', 'locator': stem, 'reason': 'NOT_SCANNED_or_unparseable'})
            continue
        binding = _bind_copy(tx, receipt, original_index)
        if binding['status'] != 'VERIFIED_ORIGINAL':
            excluded.append({'chain': 'pulsechain', 'locator': stem, 'reason': binding['reason']})
            continue
        identity = (tx.get('hash', '').lower(), hx(tx.get('transactionIndex')),
                    tx.get('blockHash', '').lower(), hx(tx.get('blockNumber')))
        tx_hash, index = identity[0], identity[1]
        block_index = (identity[2], index)
        other = _identity_conflict(identity, seen_hash, seen_index)
        if other:
            excluded.append({'chain': 'pulsechain', 'locator': stem,
                             'reason': 'duplicate_tx_hash_or_index_conflict', 'other': other['locator'],
                             'identity': identity, 'other_identity': other['identity']})
            continue
        item = {'identity': identity, 'locator': stem}
        seen_hash[tx_hash] = item
        if index is not None:
            seen_index[block_index] = item
        pairs.append({'chain': 'pulsechain', 'tx': tx, 'receipt': receipt, 'bindings': binding,
                      'locator': {'tx': str(txp), 'receipt': str(rp)}})
    coverage['ledger_attempts'] = ledger['counts']
    coverage['request_status'] = ledger['request_status']
    coverage.setdefault('excluded', []).extend(excluded)
    coverage['files_listed'] = coverage.get('files_listed', 0) + coverage['candidate_files_listed']
    coverage['valid_pairs'] = len(pairs)
    return pairs, excluded


def analyze(pairs):
    rows, flows_out = [], []
    for p in pairs:
        tx, rec, chain = p['tx'], p['receipt'], p['chain']
        snapshot = copy.deepcopy((tx, rec))
        result = m.analyze(tx, rec, chain=chain)
        if snapshot != (tx, rec):
            raise RuntimeError('M mutated frozen input')
        flows = ba.independent_flows(tx, rec) if hx(rec.get('status')) == 1 else {}
        match = ba._m_matches_independent(result, flows)
        strict = strict_positive(result, flows, hx(rec.get('status')), match)
        cycle = None
        for actor, tokens in flows.items():
            for token, f in tokens.items():
                if (f['in'] > 0 and f['out'] > 0 and f['delta'] > 0 and
                        all(g['delta'] == 0 for other, g in tokens.items() if other != token)):
                    cycle = {'actor': actor, 'cycle_asset_token': token, 'out': str(f['out']),
                             'in': str(f['in']), 'delta': str(f['delta']),
                             'other_tokens': {other: {'out': str(g['out']), 'in': str(g['in']),
                                                      'delta': str(g['delta'])}
                                              for other, g in tokens.items() if other != token}}
                    break
            if cycle:
                break
        fee = fee_wei(rec)
        row = {'chain': chain, 'locator': p['locator'], 'binding': p['bindings'],
               'tx_hash': tx.get('hash'), 'status': 'VERIFIED_PAIR',
               'receipt_status': hx(rec.get('status')), 'm_actor_ledgers_match_independent': match,
               'strict_observable_positive': bool(strict and cycle),
               'actor': cycle['actor'] if cycle else 'UNKNOWN',
               'actor_identity': 'UNKNOWN', 'cycle_asset_token': cycle['cycle_asset_token'] if cycle else 'UNKNOWN',
               'cycle_asset_flow': cycle, 'flows': flows,
               'm': {k: result.get(k) for k in ('swap_event_count', 'observed_token_cycle', 'full_closure',
                                                 'unknown_reasons', 'evidence_errors')},
               'fee_wei': fee if fee is not None else 'UNKNOWN',
               'fee_basis': 'gasUsed*effectiveGasPrice' if fee is not None else 'UNKNOWN',
               'to': tx.get('to'), 'block_timestamp_utc': 'UNKNOWN',
               'same_to_coverage': same_to_coverage(1)}
        rows.append(row)
        flows_out.append({'chain': chain, 'tx_hash': tx.get('hash'), 'actor_integer_flows': flows})
    return rows, flows_out


def run(max_files=MAX_FILES):
    OUT.mkdir(parents=True, exist_ok=True)
    reader = SourceReader(max_files)
    coverage = {'inputs': reader.inputs, 'files_listed': 0, 'ledger_attempts': {}, 'request_status': {},
                'scanned_files': 0, 'parsed_files': 0, 'valid_pairs': 0, 'excluded': [],
                'unscanned': reader.not_scanned}
    coverage['_reader'] = reader
    pulse, _ = pulse_pairs(coverage, max_files)
    # Berachain aggregate evidence is a candidate only; it cannot create a real fixture.
    bera_candidates = [BERA / 'raw/candidates_manifest.json', BERA / 'raw/receipts.json',
                       BERA / 'raw/failure_scan_evidence.json']
    for path in bera_candidates:
        coverage['listed_locators'].append(str(path))
        if path.is_file():
            reader.json(path)
    coverage['excluded'].append({'chain': 'berachain', 'locator': str(BERA / 'raw/receipts.json'),
                                 'reason': 'aggregate_receipts_no_independent_raw_provenance'})
    rows, flows = analyze(pulse)
    positives = [r for r in rows if r['strict_observable_positive']]
    coverage.update({'inputs': reader.inputs, 'scanned_files': len(reader.raw),
                     'parsed_files': len(reader.parsed), 'unscanned': reader.not_scanned,
                     'files_listed': len(set(coverage.get('listed_locators', []))),
                     'unscanned_count': len(reader.not_scanned),
                     'unscanned_locators': [x['locator'] for x in reader.not_scanned],
                     'unique_input_reads': len(reader.raw), 'valid_pairs': len(rows),
                     'excluded_count': len(coverage['excluded']),
                     'positive_total': len(positives), 'example_count': min(len(positives), MAX_EXAMPLES),
                     'unknown_fee_pairs': sum(x['fee_wei'] == 'UNKNOWN' for x in rows),
                     'failed_fee_samples': [{'chain': x['chain'], 'tx_hash': x['tx_hash'], 'to': x['to'],
                                             'fee_wei': x['fee_wei']} for x in rows if x['receipt_status'] == 0],
                     'failed_fee_sample_denominator': {'verified_pairs': len(rows),
                         'failed_pairs': sum(x['receipt_status'] == 0 for x in rows),
                         'full_window_failures': 'UNKNOWN', 'full_window_fee': 'UNKNOWN'},
                     'chain_counts': {c: {'valid_pairs': sum(x['chain'] == c for x in rows),
                         'observable_positive': sum(x['chain'] == c and x['strict_observable_positive'] for x in rows)}
                         for c in ('berachain', 'pulsechain')},
                     'window_utc': {'berachain': 'UNKNOWN', 'pulsechain': 'UNKNOWN'},
                     'sample_vs_full_window': 'sample only; no full-window denominator',
                     'same_to_top1': 'SAMPLE_ONLY', 'failed_fee_total': 'UNKNOWN: sample is not full-window coverage',
                     'full_economic_closure': 'NOT_TESTED: native/internal trace, FX, pool/bot identity and complete net costs unavailable',
                     'proof_limit': 'Observable positives do not establish reachable net profit or coverage ratio'})
    coverage.pop('_reader', None)
    examples = positives[:MAX_EXAMPLES]
    payloads = {'replay_pairs.json': rows, 'actor_integer_flows.json': flows,
                'coverage_and_gaps.json': {**coverage, 'examples': examples}}
    for name, obj in payloads.items():
        (OUT / name).write_text(json.dumps(obj, indent=2, sort_keys=True) + '\n')
    with (OUT / 'replay_pairs.csv').open('w', newline='') as f:
        fields = ['chain', 'tx_hash', 'status', 'receipt_status', 'strict_observable_positive', 'actor',
                  'cycle_asset_token', 'fee_wei', 'fee_basis', 'to', 'same_to_coverage']
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key) for key in fields})
    summary = {'valid_pairs': len(rows), 'positive_total': len(positives),
               'example_count': min(len(positives), MAX_EXAMPLES), 'scanned_files': len(reader.raw),
               'output': str(OUT)}
    (OUT / 'stdout.json').write_text(json.dumps(summary, sort_keys=True) + '\n')
    output_hashes = {path.name: sha(path) for path in OUT.iterdir()
                     if path.is_file() and path.name != 'inputoutputSHAmanifest.json'}
    manifest = {'inputs': reader.inputs, 'unique_input_reads': len(reader.raw), 'outputs': output_hashes}
    (OUT / 'inputoutputSHAmanifest.json').write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n')
    print(json.dumps(summary, sort_keys=True))
    return summary


if __name__ == '__main__':
    run()
