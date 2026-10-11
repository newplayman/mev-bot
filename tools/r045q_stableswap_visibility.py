#!/usr/bin/env python3
"""Offline visibility audit for Curve/Saddle-like swap event shapes.

All classifications are derived from local evidence and receipt payload joins.
No RPC, network, wallet, transaction, or signing operation is performed.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REVENUE = Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/fleet_revenue_20261004/rpc_cache.jsonl')
TACTICS = Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/fleet_tactics_20261004/rpc_cache.jsonl')
REGISTRY = Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/fleet_revenue_20261004/tools/registry_compact.json')
EXPECTED = {
    str(REVENUE): '7f4bc40952e2e5bbb400b58cf454be9b6886f273ccfcb80bb07f6871ca346653',
    str(TACTICS): '5c4882897ff3553c28724d1f1bfb1cd7b9ab4b3a7ea56429553899521f72e47a',
    str(REGISTRY): '772a97e347d641d4b8f259139c94c6bcb955666f6f353bc8d5928968758a0fab',
}
KECCAK_PATH = ROOT / 'tools/onchain_research/evm_arb_census.py'
_SPEC = importlib.util.spec_from_file_location('r045q_keccak_source', KECCAK_PATH)
_KECCAK = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(_KECCAK)
keccak256 = _KECCAK.keccak256

RECEIPT_PATH = ROOT / 'tools/r045i_settlement_analysis.py'
TEST_PATH = ROOT / 'tests/test_r045q_stableswap_visibility.py'
COVERAGE_SOURCE = ROOT / 'out/r045p/repair-data/summary.json'
COVERAGE_SOURCE_SHA256 = 'f4a9a7f7f58bdc74da1847b6721bf38a2afecceb2ed1ccbd41bb52970bf1d7a3'
_RSPEC = importlib.util.spec_from_file_location('r045q_receipt_source', RECEIPT_PATH)
_R = importlib.util.module_from_spec(_RSPEC)
assert _RSPEC and _RSPEC.loader
_RSPEC.loader.exec_module(_R)

SIGNATURES = {
    'curve_token_exchange_int128': 'TokenExchange(address,int128,uint256,int128,uint256)',
    'curve_token_exchange_underlying_int128': 'TokenExchangeUnderlying(address,int128,uint256,int128,uint256)',
    'local_token_exchange_uint256_layout': 'TokenExchange(address,uint256,uint256,uint256,uint256)',
}
TOPICS = {'0x' + keccak256(s.encode()).hex(): k for k, s in SIGNATURES.items()}
NORMAL_SWAP_TOPICS = {('0x' + keccak256(s.encode()).hex()) for s in (
    'Swap(address,uint256,uint256,uint256,uint256,address)',
    'Swap(address,address,int256,int256,uint160,uint128,int24)',
    'Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)',
)}
WORD = re.compile(r'^0x[0-9a-fA-F]{64}$')
ADDR = re.compile(r'^0x[0-9a-fA-F]{40}$')


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for part in iter(lambda: f.read(1 << 20), b''):
            h.update(part)
    return h.hexdigest()


def number(value):
    try:
        return int(value, 16) if isinstance(value, str) and value.startswith('0x') else int(value)
    except (TypeError, ValueError):
        return None


def event_id(log):
    return (str(log.get('transactionHash', '')).lower(), number(log.get('blockNumber')),
            number(log.get('transactionIndex')), number(log.get('logIndex')))


def payload(log):
    return (str(log.get('address', '')).lower(), tuple(str(t).lower() for t in log.get('topics', [])),
            str(log.get('data', '')).lower(), event_id(log), str(log.get('blockHash', '')).lower(),
            log.get('removed') is True)


def valid_identity(log):
    tx, bn, ti, li = event_id(log)
    return (bool(WORD.fullmatch(tx)) and bn is not None and bn >= 0 and
            isinstance(log.get('blockHash'), str) and bool(WORD.fullmatch(log['blockHash'])) and
            ti is not None and ti >= 0 and li is not None and li >= 0 and
            isinstance(log.get('address'), str) and bool(ADDR.fullmatch(log['address'])))


def decode_event(kind, topics, data):
    """Return ABI-shape decode or None. Coin index bounds need a pool coins() proof."""
    if not isinstance(topics, list) or len(topics) != 2 or not WORD.fullmatch(str(topics[1])):
        return None
    buyer_word = topics[1][2:]
    if buyer_word[:24] != '0' * 24:
        return None
    if not isinstance(data, str) or not data.startswith('0x') or len(data) != 2 + 4 * 64:
        return None
    raw_words = [data[2 + 64*i:2 + 64*(i+1)] for i in range(4)]
    if any(not re.fullmatch(r'[0-9a-fA-F]{64}', w) for w in raw_words):
        return None
    vals = [int(w, 16) for w in raw_words]
    is_int = 'int128' in SIGNATURES[kind]
    indices = []
    for v in (vals[0], vals[2]):
        if is_int:
            signed = v - (1 << 256) if v >> 255 else v
            if signed < -(1 << 127) or signed >= (1 << 127):
                return None
            # ABI int128 sign extension must fill all upper 128 bits.
            expected_hi = (1 << 128) - 1 if signed < 0 else 0
            if v >> 128 != expected_hi or signed < 0:
                return None
            indices.append(signed)
        else:
            indices.append(v)
    return {
        'buyer': '0x' + buyer_word[-40:].lower(), 'coin_i': str(indices[0]),
        'amount_i_raw': str(vals[1]), 'coin_j': str(indices[1]),
        'amount_j_raw': str(vals[3]), 'index_abi_type': 'int128' if is_int else 'uint256',
        'coin_i_token': 'UNKNOWN', 'coin_j_token': 'UNKNOWN',
        'coin_mapping_status': 'UNMAPPED_COIN_INDEX',
    }


def _load_cache_rows(path):
    observations, receipts, malformed = [], [], 0
    with path.open(encoding='utf8') as f:
        for line_no, line in enumerate(f, 1):
            try:
                rec = json.loads(line)
                key, value = rec[0], rec[1]
            except (ValueError, TypeError, IndexError):
                malformed += 1
                continue
            method = str(key).split('[', 1)[0].split('(', 1)[0]
            if method == 'eth_getLogs' and isinstance(value, list):
                observations.extend((x, str(path.resolve()), line_no, hashlib.sha256(line.encode()).hexdigest())
                                   for x in value if isinstance(x, dict))
            if method == 'eth_getTransactionReceipt' and isinstance(value, dict):
                receipts.append((value, str(path.resolve()), line_no, hashlib.sha256(line.encode()).hexdigest()))
            if method == 'eth_getBlockReceipts' and isinstance(value, list):
                receipts.extend((x, str(path.resolve()), line_no, hashlib.sha256(line.encode()).hexdigest())
                                for x in value if isinstance(x, dict))
    return observations, receipts, malformed


def run(paths=(REVENUE, TACTICS), registry=REGISTRY, check_sha=True):
    paths = [Path(p) for p in paths]
    registry = Path(registry)
    if check_sha:
        for p in paths + [registry]:
            expected = EXPECTED.get(str(p))
            if expected and sha256(p) != expected:
                raise ValueError(f'fixed input SHA mismatch: {p}')

    raw_obs, raw_receipts, malformed_cache_lines = [], [], 0
    for p in paths:
        obs, recs, malformed = _load_cache_rows(p)
        raw_obs.extend(obs); raw_receipts.extend(recs); malformed_cache_lines += malformed

    # Strict local receipt audit uses the existing sanitizer; duplicate/conflict hashes stay excluded.
    audit = _R.load_receipts_from_rpc_cache([str(p) for p in paths])
    receipt_map = {**audit['successful_receipts'], **audit['failed_receipts'], **audit['missing_receipts']}
    conflict_hashes = {str(x).lower() for x in audit['conflict_hashes']}
    receipt_payloads, receipt_meta = {}, {}
    receipt_log_conflicts = set()
    for rec, src, line_no, line_sha in raw_receipts:
        tx = str(rec.get('transactionHash', '')).lower()
        status = rec.get('status')
        if tx in conflict_hashes or not WORD.fullmatch(tx):
            continue
        if status not in ('0x1', 1, '1', '0x0', 0, '0'):
            continue
        for log in rec.get('logs', []) if isinstance(rec.get('logs'), list) else []:
            if not isinstance(log, dict) or not valid_identity(log) or log.get('removed') is True:
                continue
            if str(log.get('transactionHash', '')).lower() != tx:
                continue
            key = event_id(log)
            if key[1] != number(rec.get('blockNumber')) or key[2] != number(rec.get('transactionIndex')) or str(log.get('blockHash', '')).lower() != str(rec.get('blockHash', '')).lower():
                continue
            pld = payload(log)
            if key in receipt_payloads and receipt_payloads[key] != pld:
                receipt_log_conflicts.add(key)
            receipt_payloads[key] = pld
            receipt_meta[pld] = {'status': status, 'path': src, 'line': line_no, 'line_sha256': line_sha}

    topic_rows = Counter()
    by_identity = {}
    conflicting = set()
    source_for_identity = {}
    removed_count = 0
    malformed_identity_count = 0
    # Receipt logs are a separate evidence layer; retain both layers for identity/payload checks.
    layered_rows = [(x, src, line, line_sha, 'getLogs_observation') for x,src,line,line_sha in raw_obs]
    for rec, src, line_no, line_sha in raw_receipts:
        tx = str(rec.get('transactionHash', '')).lower()
        status = rec.get('status')
        if tx in conflict_hashes or status not in ('0x1', 1, '1', '0x0', 0, '0'):
            continue
        for log in rec.get('logs', []) if isinstance(rec.get('logs'), list) else []:
            if isinstance(log, dict):
                layered_rows.append((log, src, line_no, line_sha, 'receipt'))
    for log, src, line_no, line_sha, layer in layered_rows:
        ts = log.get('topics') if isinstance(log.get('topics'), list) else []
        topic0 = str(ts[0]).lower() if ts else ''
        if topic0 not in TOPICS:
            continue
        topic_rows[(layer, TOPICS[topic0])] += 1
        if not valid_identity(log):
            malformed_identity_count += 1
            continue
        if log.get('removed') is True:
            removed_count += 1
            continue
        key = event_id(log)
        pld = payload(log)
        if key in by_identity and payload(by_identity[key]['log']) != pld:
            conflicting.add(key)
        else:
            by_identity.setdefault(key, {'log': log, 'source': src, 'line': line_no, 'line_sha256': line_sha})
        source_for_identity.setdefault(key, []).append({'layer': layer, 'path': src, 'line': line_no, 'line_sha256': line_sha})

    dedup = 0
    events = []
    rejected = Counter()
    for key, item in sorted(by_identity.items(), key=lambda kv: (kv[0][1] or -1, kv[0][2] or -1, kv[0][3] or -1, kv[0][0])):
        log = item['log']
        if key in conflicting or key in receipt_log_conflicts:
            rejected['conflict_identity'] += 1; continue
        dedup += 1
        kind = TOPICS[str(log.get('topics', [''])[0]).lower()]
        decoded = decode_event(kind, log.get('topics'), log.get('data'))
        if decoded is None:
            rejected['malformed_or_invalid_shape'] += 1; continue
        pld = payload(log)
        strict_meta = receipt_meta.get(pld)
        rec = receipt_map.get(key[0])
        receipt_identity_ok = bool(rec and key[0] not in conflict_hashes and
            number(rec.get('blockNumber')) == key[1] and
            str(rec.get('blockHash', '')).lower() == str(log.get('blockHash', '')).lower() and
            number(rec.get('transactionIndex')) == key[2])
        successful = bool(strict_meta and receipt_identity_ok and strict_meta['status'] in ('0x1', 1, '1'))
        failed = bool(strict_meta and receipt_identity_ok and strict_meta['status'] in ('0x0', 0, '0'))
        events.append({
            'classification': 'EVENT_SHAPE_ONLY', 'verification': 'NOT_VERIFIED_STABLESWAP',
            'kind': kind, 'signature': SIGNATURES[kind], 'topic0': str(log['topics'][0]).lower(),
            'emitter': str(log.get('address', '')).lower(), 'buyer': decoded['buyer'],
            'coin_i': decoded['coin_i'], 'coin_j': decoded['coin_j'],
            'amount_i_raw': decoded['amount_i_raw'], 'amount_j_raw': decoded['amount_j_raw'],
            'coin_i_token': 'UNKNOWN', 'coin_j_token': 'UNKNOWN',
            'coin_mapping_status': 'UNMAPPED_COIN_INDEX',
            'cross_swap_path_status': 'UNMAPPED_COIN_INDEX_NO_BRIDGE',
            'transaction_hash': key[0], 'block_number': key[1], 'block_hash': str(log.get('blockHash','')).lower(),
            'transaction_index': key[2], 'log_index': key[3], 'removed': False,
            'receipt_backed': successful, 'receipt_status': 'SUCCESS' if successful else 'FAILED' if failed else 'UNKNOWN_RECEIPT',
            'tx_from': rec.get('from') if receipt_identity_ok else None, 'tx_to': rec.get('to') if receipt_identity_ok else None,
            'gas_used_raw': str(number(rec.get('gasUsed'))) if receipt_identity_ok and number(rec.get('gasUsed')) is not None else None,
            'native_gas_price_raw': str(number(rec.get('effectiveGasPrice'))) if receipt_identity_ok and number(rec.get('effectiveGasPrice')) is not None else None,
            'cashflow_status': 'UNKNOWN_NO_BALANCE_TRACE_DECIMALS_OR_PRICES',
            'primary_pool_identity': 'PRIMARY_UNKNOWN',
            'source_path': item['source'], 'source_line': item['line'], 'source_line_sha256': item['line_sha256'],
            'raw_topics': json.dumps(log.get('topics'), separators=(',', ':')),
            'raw_data': log.get('data'), 'raw_payload_sha256': hashlib.sha256(json.dumps(log, sort_keys=True, separators=(',', ':')).encode()).hexdigest(),
            'receipt_source_path': strict_meta['path'] if strict_meta else None,
            'receipt_source_line': strict_meta['line'] if strict_meta else None,
            'receipt_source_line_sha256': strict_meta['line_sha256'] if strict_meta else None,
        })
    observation_count = sum(v for (layer, _), v in topic_rows.items() if layer == 'getLogs_observation')
    receipt_count = sum(v for (layer, _), v in topic_rows.items() if layer == 'receipt')
    all_count = observation_count + receipt_count
    verified = sum(e['classification'] == 'VERIFIED_STABLESWAP' for e in events)
    backed = sum(e['receipt_backed'] for e in events)
    shape_n = len(events)
    primary_sources = []
    primary_unknown = len(primary_sources) == 0
    counts = {'getLogs_topic0_rows': observation_count, 'receipt_topic0_rows': receipt_count,
              'topic0_rows_total_both_layers': all_count, 'deduplicated_identity_rows': dedup,
              'receipt_backed_success_rows': backed, 'decoded_shape_rows': shape_n,
              'verified_stableswap_rows': verified}
    conclusion_parts = []
    if all_count == 0:
        conclusion_parts.append('NO_OBSERVATION_IN_CACHE')
    else:
        conclusion_parts.append(f'{shape_n} decoded EVENT_SHAPE_ONLY rows from {all_count} topic0 rows')
    if primary_unknown:
        conclusion_parts.append('primary ABI/deployment/chainId evidence absent; VERIFIED_STABLESWAP=0')
    if shape_n == 0:
        conclusion_parts.append('DEGENERATE denominator=0; excluded from any positive claim')
    elif shape_n < 3:
        conclusion_parts.append(f'DEGENERATE shape_n={shape_n}<3; excluded from aggregate judgment')
    conclusion_parts.append('cashflow UNKNOWN; no full-chain venue or economic claim')
    interval_coverage = {'source_path': str(COVERAGE_SOURCE.resolve()), 'source_sha256': None,
                         'complete_receipt_batch_blocks': None, 'min_complete_block': None,
                         'max_complete_block': None, 'interval_block_denominator': None,
                         'missing_blocks_between_complete_batches': None,
                         'observed_interval_batch_coverage_pct': None,
                         'scope': 'batch evidence only; not full-chain coverage'}
    if COVERAGE_SOURCE.exists() and sha256(COVERAGE_SOURCE) == COVERAGE_SOURCE_SHA256:
        prior = json.loads(COVERAGE_SOURCE.read_text())
        cov = prior.get('coverage', {})
        lo, hi = cov.get('min_complete_block'), cov.get('max_complete_block')
        span = hi-lo+1 if isinstance(lo, int) and isinstance(hi, int) and hi >= lo else None
        complete = cov.get('receipt_complete_blocks')
        interval_coverage.update({'source_sha256': COVERAGE_SOURCE_SHA256,
            'complete_receipt_batch_blocks': complete, 'min_complete_block': lo,
            'max_complete_block': hi, 'interval_block_denominator': span,
            'missing_blocks_between_complete_batches': cov.get('receipt_complete_block_missing_between_min_max'),
            'observed_interval_batch_coverage_pct': round(100*complete/span, 6) if isinstance(complete, int) and span else None})
    coverage = {'receipt_batch_interval_evidence': interval_coverage,
                'full_chain_coverage': 'UNKNOWN',
                'coverage_interpretation': 'cache/batch evidence only; gaps do not imply venue absence'}
    summary = {
        'inputs': {str(p): sha256(p) for p in paths},
        'registry': {'path': str(registry.resolve()), 'sha256': sha256(registry), 'use': 'metadata context only; not primary deployment proof'},
        'keccak_source': {'path': str(KECCAK_PATH.resolve()), 'sha256': sha256(KECCAK_PATH), 'runtime': True},
        'decoder_source': {'path': str(Path(__file__).resolve()), 'sha256': sha256(Path(__file__)), 'runtime': True},
        'local_signature_catalogue': {'path': str((ROOT/'tools/onchain_research/evm_arb_census.py').resolve()),
            'sha256': sha256(ROOT/'tools/onchain_research/evm_arb_census.py'), 'line_ranges': {'TokenExchange': '85-87'},
            'scope': 'local event signature strings only; does not establish indexed flags or deployment'},
        'event_signature_shapes': [{'kind': k, 'signature': s, 'topic0_runtime_keccak': t,
            'source_class': 'local signature string only; no local official primary ABI/source binding located',
            'index_layout': 'CONVENTIONAL_CANDIDATE_LAYOUT_ONLY: buyer topic1; data words coin_i,amount_i,coin_j,amount_j; indexed flags unverified',
            'index_type': 'int128 signed candidate word' if 'int128' in s else 'uint256 candidate word',
            'amount_types': ['uint256','uint256'], 'padding': 'strict sign extension for int128; full 256-bit uint256'}
            for t, k in TOPICS.items() for s in [SIGNATURES[k]]],
        'counts': counts, 'counts_by_signature_and_layer': {f'{layer}:{kind}': n for (layer,kind),n in topic_rows.items()},
        'malformed_cache_lines': malformed_cache_lines, 'malformed_identity_rows': malformed_identity_count,
        'removed_rows': removed_count, 'rejections': dict(rejected),
        'receipt_conflict_hash_count': len(conflict_hashes), 'receipt_log_conflict_count': len(receipt_log_conflicts),
        'raw_observation_rows': len(raw_obs), 'receipt_records_loaded': len(raw_receipts),
        'coverage': coverage,
        'pool_identity': 'PRIMARY_UNKNOWN', 'chain_id': 'UNKNOWN', 'official_abi_or_source_evidence': primary_sources,
        'conclusion': '; '.join(conclusion_parts),
        'conclusion_basis': {'topic0_rows': all_count, 'shape_rows': shape_n, 'verified_rows': verified,
                             'degenerate': shape_n < 3, 'threshold': 3},
        'events': events,
    }
    negatives = []
    for log, src, line, line_sha in raw_obs:
        topics = log.get('topics', []) if isinstance(log.get('topics'), list) else []
        if not topics or str(topics[0]).lower() not in NORMAL_SWAP_TOPICS:
            continue
        key = event_id(log)
        meta = receipt_meta.get(payload(log))
        rec = receipt_map.get(key[0])
        exact_identity = bool(meta and rec and key[0] not in conflict_hashes and
            number(rec.get('blockNumber')) == key[1] and number(rec.get('transactionIndex')) == key[2] and
            str(rec.get('blockHash','')).lower() == str(log.get('blockHash','')).lower())
        negatives.append({'classification': 'NORMAL_SWAP_NEGATIVE_NOT_TARGET',
                          'receipt_status': 'SUCCESS' if exact_identity and meta['status'] in ('0x1',1,'1') else 'FAILED' if exact_identity and meta['status'] in ('0x0',0,'0') else 'OBSERVATION_ONLY',
                          'topic0': str(topics[0]).lower(), 'transaction_hash': key[0],
                          'block_number': key[1], 'transaction_index': key[2], 'log_index': key[3],
                          'source_path': src, 'source_line': line, 'source_line_sha256': line_sha,
                          'raw_topics': json.dumps(topics, separators=(',',':')), 'raw_data': log.get('data')})
        if len(negatives) >= 3: break
    return summary, negatives


def write_artifacts(out, paths=(REVENUE, TACTICS), registry=REGISTRY, check_sha=True):
    out = Path(out); out.mkdir(parents=True, exist_ok=True)
    summary, negatives = run(paths, registry, check_sha)
    (out/'summary.json').write_text(json.dumps({k:v for k,v in summary.items() if k != 'events'}, indent=2, sort_keys=True)+'\n')
    (out/'events.json').write_text(json.dumps(summary['events'], indent=2, sort_keys=True)+'\n')
    fields = ['classification','verification','kind','signature','topic0','emitter','buyer','coin_i','coin_j','amount_i_raw','amount_j_raw','coin_i_token','coin_j_token','coin_mapping_status','cross_swap_path_status','transaction_hash','block_number','block_hash','transaction_index','log_index','removed','receipt_backed','receipt_status','tx_from','tx_to','gas_used_raw','native_gas_price_raw','cashflow_status','primary_pool_identity','source_path','source_line','source_line_sha256','raw_topics','raw_data','raw_payload_sha256','receipt_source_path','receipt_source_line','receipt_source_line_sha256']
    for name, rows, keys in [('events.csv', summary['events'], fields), ('raw3.csv', summary['events']+negatives, fields+['negative_classification'])]:
        with (out/name).open('w', newline='') as f:
            w=csv.DictWriter(f, fieldnames=keys, extrasaction='ignore'); w.writeheader()
            for row in rows:
                w.writerow(row)
    missing = [
        {'evidence': 'official Curve/Saddle ABI/source binding', 'status': 'MISSING_LOCAL_EVIDENCE', 'effect': 'event rows remain EVENT_SHAPE_ONLY'},
        {'evidence': 'local TokenExchange signature catalogue', 'status': 'LOCAL_LAYOUT_ONLY', 'effect': 'signature strings found; indexed flags and emitter binding absent'},
        {'evidence': 'RH primary deployment identity and chainId proof', 'status': 'MISSING_LOCAL_EVIDENCE', 'effect': 'pool identity PRIMARY_UNKNOWN'},
        {'evidence': 'coins(i) trusted token mapping', 'status': 'MISSING_LOCAL_EVIDENCE', 'effect': 'coin tokens UNKNOWN; cross-swap bridge disabled'},
        {'evidence': 'balance/trace/decimals/prices for execution address', 'status': 'MISSING_LOCAL_EVIDENCE', 'effect': 'cashflow UNKNOWN'},
        {'evidence': 'full-chain contiguous receipt coverage', 'status': 'MISSING_LOCAL_EVIDENCE', 'effect': 'cache observation is not venue absence or chain-wide coverage'},
    ]
    with (out/'missing_evidence.csv').open('w', newline='') as f:
        w=csv.DictWriter(f, fieldnames=['evidence','status','effect']); w.writeheader(); w.writerows(missing)
    (out/'coverage.json').write_text(json.dumps(summary['coverage'], indent=2, sort_keys=True)+'\n')
    manifest = {str(p.resolve()): sha256(p) for p in [Path(__file__), TEST_PATH, KECCAK_PATH, RECEIPT_PATH, COVERAGE_SOURCE, *map(Path, paths), Path(registry)] if p.exists()}
    for f in sorted(out.iterdir()):
        if f.is_file() and f.name != 'artifact_sha256.json': manifest[str(f.resolve())] = sha256(f)
    (out/'artifact_sha256.json').write_text(json.dumps(manifest, indent=2, sort_keys=True)+'\n')
    print(json.dumps({'conclusion': summary['conclusion'], 'counts': summary['counts'], 'rejections': summary['rejections'], 'artifacts': str(out.resolve())}, sort_keys=True))
    return summary


if __name__ == '__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--out', default=str(ROOT/'out/r045q/data'))
    p.add_argument('--cache', action='append', default=[])
    p.add_argument('--registry', default=str(REGISTRY))
    a=p.parse_args()
    write_artifacts(a.out, a.cache or (REVENUE, TACTICS), a.registry)
