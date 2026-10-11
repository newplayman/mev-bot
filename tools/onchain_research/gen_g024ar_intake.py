#!/usr/bin/env python3
"""Re-runnable offline evidence reconciliation for frozen G024AE inputs."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

SOURCE = Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ae')
OUT = Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ar/out')
CHAINS = ('worldchain', 'hashkey', 'hela')
HEX32 = re.compile(r'^0x[0-9a-fA-F]{64}$')
ADDRESS = re.compile(r'^0x[0-9a-fA-F]{40}$')


def keccak(data: bytes) -> bytes:
    from Crypto.Hash import keccak as _keccak
    h = _keccak.new(digest_bits=256)
    h.update(data)
    return h.digest()


V2 = '0x' + keccak(b'Swap(address,uint256,uint256,uint256,uint256,address)').hex()
V3 = '0x' + keccak(b'Swap(address,address,int256,int256,uint160,uint128,int24)').hex()
TRANSFER = '0x' + keccak(b'Transfer(address,address,uint256)').hex()
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(',', ':'))


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def read_jsonl(path: Path) -> list[dict]:
    try:
        return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]
    except (OSError, ValueError):
        return []


def q(value: Any) -> int | None:
    try:
        if isinstance(value, int): return value
        if isinstance(value, str) and value.startswith('0x'): return int(value, 16)
        if isinstance(value, str): return int(value)
    except ValueError:
        pass
    return None


def valid_swap(log: Any) -> bool:
    if not isinstance(log, dict): return False
    topics, data = log.get('topics'), log.get('data')
    if not ADDRESS.fullmatch(str(log.get('address', ''))): return False
    if not isinstance(topics, list) or not topics or any(not HEX32.fullmatch(str(t)) for t in topics): return False
    if not isinstance(data, str) or not re.fullmatch(r'0x[0-9a-fA-F]*', data): return False
    if len(data[2:]) % 64: return False
    sig = topics[0].lower()
    return (sig == V2 and len(topics) == 3 and len(data[2:]) == 4 * 64) or (sig == V3 and len(topics) == 3 and len(data[2:]) == 5 * 64)


def event_key(log: dict) -> str:
    return canonical({k: log.get(k) for k in ('address', 'topics', 'data', 'transactionHash', 'blockNumber', 'logIndex')})


def original_results(chain_dir: Path, suffix: str, hash_field: str) -> dict[str, list[dict]]:
    found: dict[str, list[dict]] = {}
    for path in sorted(chain_dir.glob(f'*.{suffix}.json')):
        raw = read_json(path)
        result = raw.get('result') if isinstance(raw, dict) and 'result' in raw else raw
        if isinstance(result, dict) and isinstance(result.get(hash_field), str):
            found.setdefault(result[hash_field].lower(), []).append(result)
    return found


def ledger_audit(root: Path, chain: str) -> dict:
    ledger_path = root / 'ledger' / f'{chain}.jsonl'
    rows = read_jsonl(ledger_path)
    by_id: dict[str, list[dict]] = {}
    for row in rows:
        if row.get('request_id'):
            by_id.setdefault(str(row['request_id']), []).append(row)
    attempt_rows = []
    integrity = []
    method_counts = Counter()
    totals = Counter()
    for rid, group in sorted(by_id.items()):
        dispatches = [x for x in group if x.get('state') == 'dispatched']
        terminals = [x for x in group if x.get('state') in ('complete', 'error', 'recovered_error', 'timeout')]
        method = next((x.get('method') for x in dispatches), group[0].get('method'))
        for _ in dispatches: method_counts[str(method)] += 1
        status = terminals[-1] if len(terminals) == 1 else None
        row = {'request_id': rid, 'method': method, 'dispatch_count': len(dispatches),
               'terminal_count': len(terminals), 'record_count': len(group), 'pre': dispatches[0] if dispatches else None,
               'post': status, 'completion': 'UNKNOWN'}
        if len(dispatches) != 1 or len(terminals) != 1 or len(group) != 2:
            integrity.append({'request_id': rid, 'problem': 'duplicate/colliding ID or missing/unexpected pre/post row', 'states': [x.get('state') for x in group]})
            # Inspect every complete row even when the identifier itself is ambiguous.
            for post_row in [x for x in terminals if x.get('state') == 'complete' and x.get('raw_path')]:
                raw_path = (root / post_row['raw_path']).resolve()
                try: raw_path.relative_to(root.resolve())
                except ValueError: raw_path = Path('/')
                if not raw_path.is_file():
                    integrity.append({'request_id': rid, 'problem': 'missing raw body', 'locator': post_row.get('raw_path')})
                else:
                    observed = hashlib.sha256(raw_path.read_bytes()).hexdigest()
                    if str(post_row.get('raw_sha256', '')).lower() != observed:
                        integrity.append({'request_id': rid, 'problem': 'body SHA absent or mismatch', 'locator': post_row.get('raw_path'), 'claimed_sha256': post_row.get('raw_sha256'), 'observed_sha256': observed})
        elif status:
            state = status.get('state')
            err = str(status.get('error') or '').lower()
            sc = status.get('status_code')
            row['completion'] = 'body' if state == 'complete' and status.get('raw_path') else ('nobody' if state == 'complete' else state)
            row['rate_limited'] = sc == 429 or '429' in err or 'too many requests' in err
            if state == 'complete' and status.get('raw_path'):
                rel = Path(status['raw_path'])
                body_path = (root / rel).resolve()
                try: body_path.relative_to(root.resolve())
                except ValueError: body_path = Path('/')
                if not body_path.is_file():
                    row['body_integrity'] = 'MISSING'; integrity.append({'request_id': rid, 'problem': 'missing raw body', 'locator': str(rel)})
                else:
                    body_bytes = body_path.read_bytes()
                    sha = hashlib.sha256(body_bytes).hexdigest()
                    row['observed_sha256'] = sha
                    row['body_integrity'] = 'MATCH' if str(status.get('raw_sha256', '')).lower() == sha else 'BAD_SHA'
                    if row['body_integrity'] != 'MATCH': integrity.append({'request_id': rid, 'problem': 'body SHA absent or mismatch', 'locator': str(rel), 'claimed_sha256': status.get('raw_sha256'), 'observed_sha256': sha})
                    try:
                        body_obj = json.loads(body_bytes)
                        rpc_error = body_obj.get('error') if isinstance(body_obj, dict) else None
                        rpc_error_text = canonical(rpc_error).lower() if rpc_error else ''
                        if isinstance(rpc_error, dict) and (rpc_error.get('code') == 429 or '429' in rpc_error_text or 'too many requests' in rpc_error_text): row['rate_limited'] = True
                    except (ValueError, UnicodeDecodeError):
                        pass
            if sc == 429: row['completion'] = '429'
            elif 'timeout' in err or 'timed out' in err: row['completion'] = 'timeout'
        attempt_rows.append(row)
        totals[str(row['completion'])] += 1
    # Never infer an attempt for rows that have no unique pre/post pairing.
    return {'path': str(ledger_path), 'raw_rows': len(rows), 'attempts': attempt_rows,
            'dispatch_by_method': dict(method_counts), 'attempt_outcomes': dict(totals),
            'integrity_issues': integrity, 'request_id_collision_or_pairing_issues': [x for x in integrity if 'ID' in x['problem'] or 'pre/post' in x['problem']]}


def verified_bodies(root: Path, chain: str, audit: dict) -> tuple[list[dict], list[dict]]:
    base = root / chain
    good, bad = [], []
    for attempt in audit['attempts']:
        post = attempt.get('post')
        if attempt.get('record_count') != 2 or attempt.get('dispatch_count') != 1 or attempt.get('terminal_count') != 1:
            bad.append({'request_id': attempt['request_id'], 'problem': 'ambiguous dispatch/post collision; raw excluded'})
            continue
        if attempt['completion'] == 'UNKNOWN' and attempt.get('terminal_count') != 1:
            bad.append({'request_id': attempt['request_id'], 'problem': 'missing/ambiguous post; raw excluded'})
            continue
        if attempt['completion'] != 'body' or not post: continue
        pre = attempt.get('pre')
        if not isinstance(pre, dict) or not isinstance(post, dict):
            bad.append({'request_id': attempt['request_id'], 'problem': 'missing dispatch/post record; raw excluded'}); continue
        if (pre.get('request_id') != post.get('request_id') or pre.get('method') != post.get('method')
                or pre.get('chain') != post.get('chain')):
            bad.append({'request_id': attempt['request_id'], 'problem': 'dispatch/post identity conflict; raw excluded'}); continue
        # The ledger key is not assumed to be the JSON-RPC id. Accept only an id
        # explicitly preserved in the dispatch record (directly or as request.id).
        request_obj = pre.get('request')
        expected_id = None
        if isinstance(request_obj, dict) and 'id' in request_obj:
            expected_id = request_obj['id']
        else:
            for key in ('request_jsonrpc_id', 'jsonrpc_id'):
                if key in pre:
                    expected_id = pre[key]
                    break
        if expected_id is None or isinstance(expected_id, bool) or not isinstance(expected_id, (str, int)):
            bad.append({'request_id': attempt['request_id'], 'problem': 'request JSON-RPC id absent/unproven; raw excluded as UNKNOWN'}); continue
        rel = post.get('raw_path')
        path = (root / rel).resolve() if rel else Path('/missing')
        try: path.relative_to(root.resolve())
        except ValueError: path = Path('/missing')
        raw = path.read_bytes() if path.is_file() else None
        sha = hashlib.sha256(raw).hexdigest() if raw is not None else None
        if raw is None or sha != str(post.get('raw_sha256', '')).lower():
            bad.append({'request_id': attempt['request_id'], 'problem': 'missing body or SHA mismatch', 'raw_path': rel, 'observed_sha256': sha}); continue
        try: obj = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            bad.append({'request_id': attempt['request_id'], 'problem': 'body is not JSON', 'raw_path': rel}); continue
        if not isinstance(obj, dict):
            bad.append({'request_id': attempt['request_id'], 'problem': 'JSON-RPC response is not an object', 'raw_path': rel}); continue
        has_result, has_error = 'result' in obj, 'error' in obj
        if (obj.get('jsonrpc') != '2.0' or obj.get('id') != expected_id or has_result == has_error
                or (has_error and not isinstance(obj.get('error'), dict))):
            bad.append({'request_id': attempt['request_id'], 'problem': 'JSON-RPC response shape/id mismatch; raw excluded as UNKNOWN',
                        'expected_jsonrpc_id': expected_id, 'observed_jsonrpc_id': obj.get('id'), 'raw_path': rel}); continue
        # Query params are recorded only when the original dispatch captured them.
        request_params = request_obj.get('params') if isinstance(request_obj, dict) else pre.get('request_params', 'UNKNOWN')
        good.append({'row': post, 'request_id': attempt['request_id'], 'sha256': sha, 'path': str(path), 'json': obj,
                     'request_jsonrpc_id': expected_id,
                     'scope_params_alignment': 'UNKNOWN' if request_params == 'UNKNOWN' else 'RECORDED'})
    return good, bad


def source_claims(root: Path, chain: str, evidence: dict) -> list[dict]:
    """Match numerical claims in frozen source docs; never silently omit a claim."""
    claims = []
    docs = list(root.rglob('*.md'))
    patterns = [r'\b\d+(?:\.\d+)?%?', r'\b0x[0-9a-fA-F]{8,}\b']
    for path in docs:
        text = path.read_text(errors='replace')
        if chain not in path.name.lower() and chain not in text.lower(): continue
        for n, line in enumerate(text.splitlines(), 1):
            if not any(re.search(p, line) for p in patterns): continue
            claims.append({'source': str(path), 'line': n, 'claim': line.strip(), 'reconciliation': 'EXPLICITLY_EXCLUDED: documentation text is not raw ledger/RPC evidence; compare referenced quantities manually against indexed totals'})
    # Source-tree numbers enter via this explicit pointer even when docs do not reside in frozen data.
    claims.append({'source': str(evidence['source_document_locator']), 'line': 'UNLOCATED', 'claim': 'G024AE narrative figures', 'reconciliation': 'EXPLICITLY_EXCLUDED: no source narrative document found inside frozen input root; do not treat manifest claims as independently matched'})
    return claims


def analyze_chain(root: Path, chain: str) -> dict:
    base = root / chain
    manifest = read_json(base / 'manifest.json') or {}
    audit = ledger_audit(root, chain)
    good, bad = verified_bodies(root, chain, audit)
    claims = []
    floor = manifest.get('requests_start_cumulative')
    window = manifest.get('window') if isinstance(manifest.get('window'), dict) else {}
    lo, hi = window.get('from_block'), window.get('to_block')
    final_logs = []
    methods = {}
    for item in good:
        m = item['row'].get('method')
        methods.setdefault(m, []).append(item)
        span = item['row'].get('block_span')
        try: serial = int(item['request_id'].rsplit('-', 1)[1])
        except (ValueError, IndexError): serial = None
        if m == 'eth_getLogs' and isinstance(span, list) and len(span) == 2 and isinstance(lo, int) and isinstance(hi, int) and lo <= span[0] <= span[1] <= hi and isinstance(floor, int) and serial is not None and serial > floor:
            final_logs.append(item)
    final_logs.sort(key=lambda x: x['request_id'])
    event_seen, by_tx = set(), {}
    raw_event_count = 0
    malformed = []
    for item in final_logs:
        result = item['json'].get('result') if isinstance(item['json'], dict) else None
        if not isinstance(result, list):
            bad.append({'request_id': item['request_id'], 'problem': 'getLogs result not array'}); continue
        for log in result:
            if not isinstance(log, dict): continue
            raw_event_count += 1
            key = event_key(log)
            if key in event_seen: continue
            event_seen.add(key)
            topics = log.get('topics')
            if isinstance(topics, list) and topics and str(topics[0]).lower() in (V2, V3) and not valid_swap(log):
                malformed.append({'request_id': item['request_id'], 'tx_hash': log.get('transactionHash'), 'problem': 'runtime Swap topic, invalid strict shape'}); continue
            txh = log.get('transactionHash')
            if valid_swap(log) and isinstance(txh, str) and HEX32.fullmatch(txh): by_tx.setdefault(txh.lower(), []).append(log)
    all_candidates = sorted(h for h, evs in by_tx.items() if len({event_key(x) for x in evs}) >= 2)
    selected = all_candidates[:50]
    orig_r = original_results(base, 'receipt', 'transactionHash')
    orig_t = original_results(base, 'tx', 'hash')
    responses = {'eth_getTransactionReceipt': {}, 'eth_getTransactionByHash': {}}
    for method, target in responses.items():
        for item in methods.get(method, []):
            obj = item['json'].get('result') if isinstance(item['json'], dict) else None
            if isinstance(obj, dict):
                key = obj.get('transactionHash') or obj.get('hash')
                if isinstance(key, str): target.setdefault(key.lower(), []).append((item, obj))
    samples = []
    source_result_comparisons = []
    for item in bad:
        rid = item.get('request_id')
        attempt = next((a for a in audit['attempts'] if a['request_id'] == rid), None)
        post = (attempt or {}).get('post') or {}
        if post.get('method') not in ('eth_getTransactionReceipt', 'eth_getTransactionByHash'):
            continue
        rel = post.get('raw_path')
        raw_path = (root / rel).resolve() if rel else Path('/missing')
        try: raw_path.relative_to(root.resolve())
        except ValueError: raw_path = Path('/missing')
        raw = raw_path.read_bytes() if raw_path.is_file() else None
        if raw is None or hashlib.sha256(raw).hexdigest() != str(post.get('raw_sha256', '')).lower():
            continue
        try: response = json.loads(raw)
        except (ValueError, UnicodeDecodeError): continue
        result = response.get('result') if isinstance(response, dict) else None
        key_field = 'transactionHash' if post.get('method') == 'eth_getTransactionReceipt' else 'hash'
        txh = result.get(key_field) if isinstance(result, dict) else None
        originals = orig_r if key_field == 'transactionHash' else orig_t
        if isinstance(txh, str) and len(originals.get(txh.lower(), [])) == 1:
            source_result_comparisons.append({'request_id': rid, 'method': post.get('method'), 'tx_hash': txh.lower(),
                                               'response_binding': 'UNKNOWN',
                                               'source_result_deep_equal': result == originals[txh.lower()][0],
                                               'comparison_scope': 'result object only; response/request binding unproven'})
    diagnostic_error = None
    try:
        from tools.onchain_research.cycle_closure import analyze as public_analyze
    except Exception as exc:
        public_analyze = None; diagnostic_error = f'{type(exc).__name__}: {exc}'
    for txh in selected:
        rlist = responses['eth_getTransactionReceipt'].get(txh, [])
        tlist = responses['eth_getTransactionByHash'].get(txh, [])
        # Duplicated identical RPC results collapse; conflicting results remain UNKNOWN.
        runiq = {canonical(x[1]): x for x in rlist}; tuniq = {canonical(x[1]): x for x in tlist}
        rpair = next(iter(runiq.values())) if len(runiq) == 1 else None
        tpair = next(iter(tuniq.values())) if len(tuniq) == 1 else None
        receipt = rpair[1] if rpair else None; tx = tpair[1] if tpair else None
        rmatch = bool(receipt is not None and len(orig_r.get(txh, [])) == 1 and receipt == orig_r[txh][0])
        tmatch = bool(tx is not None and len(orig_t.get(txh, [])) == 1 and tx == orig_t[txh][0])
        diag = public_analyze(tx, receipt) if public_analyze and rmatch and tmatch else 'UNKNOWN'
        getlogs = Counter(event_key(x) for x in by_tx.get(txh, []))
        rc_logs = Counter(event_key(x) for x in receipt.get('logs', []) if isinstance(x, dict) and valid_swap(x)) if rmatch else None
        parity = 'UNKNOWN' if not rmatch or not tmatch else ('MATCH' if getlogs == rc_logs else 'MISMATCH')
        samples.append({'tx_hash': txh, 'receipt_binding': binding(rpair, rmatch), 'transaction_binding': binding(tpair, tmatch),
                        'getLogs_receipt_swap_multiset': parity, 'public_cycle_closure_diagnostic': diag,
                        'status': receipt.get('status') if rmatch else 'UNKNOWN', 'gasUsed': receipt.get('gasUsed') if rmatch else 'UNKNOWN',
                        'effectiveGasPrice': receipt.get('effectiveGasPrice') if rmatch else 'UNKNOWN', 'tx_to': tx.get('to') if tmatch else 'UNKNOWN',
                        'blockNumber': receipt.get('blockNumber') if rmatch else 'UNKNOWN', 'transactionIndex': receipt.get('transactionIndex') if rmatch else 'UNKNOWN',
                        'execution_fee_wei': hexint_mul(receipt.get('gasUsed'), receipt.get('effectiveGasPrice')) if rmatch else 'UNKNOWN'})
    # Actual block timestamps come only from verified raw eth_getBlockByNumber results.
    block_index = {}
    for item in methods.get('eth_getBlockByNumber', []):
        result = item['json'].get('result') if isinstance(item['json'], dict) else None
        if isinstance(result, dict):
            bn, ts = q(result.get('number')), q(result.get('timestamp'))
            if bn is not None and ts is not None: block_index[bn] = {'timestamp': ts, 'request_id': item['request_id'], 'raw_path': item['row'].get('raw_path'), 'sha256': item['sha256']}
    time_windows = {'initial_failure_window': {'manifest_claim': manifest.get('initial_failure_window', 'no explicit named window in manifest'),
                                                'ledger_failure_attempts': timing_and_claims(audit, manifest)['failure_events']},
                    'recovery_success_window': {'manifest_window': window or 'UNKNOWN', 'from_timestamp_actual': block_index.get(lo), 'to_timestamp_actual': block_index.get(hi),
                                                'actual_seconds_from_headers': block_index[hi]['timestamp'] - block_index[lo]['timestamp'] if lo in block_index and hi in block_index else 'UNKNOWN',
                                                'manifest_seconds': window.get('actual_seconds', 'UNKNOWN')}}
    fee_result = fee_audit(root, chain, manifest, methods, samples)
    ledger_summary = {'dispatch_total': len([x for x in audit['attempts'] for _ in range(x['dispatch_count'])]),
                      'body_verified': sum(1 for x in audit['attempts'] if x.get('body_integrity') == 'MATCH'),
                      'no_body': sum(1 for x in audit['attempts'] if x['completion'] in ('nobody', 'error', 'timeout', '429', 'recovered_error')),
                      'timeouts': sum(x['completion'] == 'timeout' for x in audit['attempts']),
                      '429': sum(bool((x.get('post') or {}).get('rate_limited')) or x['completion'] == '429' for x in audit['attempts']),
                      'missing_post_or_collision': len(audit['request_id_collision_or_pairing_issues']),
                      'body_sha_fail_or_missing': len([x for x in audit['integrity_issues'] if 'SHA' in x['problem'] or 'body' in x['problem']])}
    ledger_summary['timing_and_claims'] = timing_and_claims(audit, manifest)
    result = {'chain': chain, 'expected_chainId': manifest.get('expected_chainId', 'UNKNOWN'), 'manifest_status': manifest.get('status', 'UNKNOWN'),
              'manifest_locator': str(base / 'manifest.json'), 'manifest_sha256': sha_file(base / 'manifest.json'),
              'ledger': audit, 'ledger_summary': ledger_summary, 'verified_raw_bodies': len(good), 'excluded_raw_bodies': bad,
              'initial_vs_recovery_windows': time_windows, 'final_window_verified_getLogs_count': len(final_logs),
              'candidate_denominator_recomputed': len(all_candidates), 'manifest_candidate_count': manifest.get('candidate_count_total', 'UNKNOWN'),
              'candidate_hashes_sampled': selected, 'samples': samples, 'source_result_comparisons': source_result_comparisons,
              'scope_params_completeness': 'UNKNOWN: dispatch ledger does not preserve request params',
              'malformed_swap_shapes': malformed,
              'duplicate_getlogs_events_collapsed': raw_event_count - len(event_seen),
              'duplicate_receipt_responses': sum(max(0, len(responses['eth_getTransactionReceipt'].get(h, [])) - len({canonical(x[1]) for x in responses['eth_getTransactionReceipt'].get(h, [])})) for h in selected),
              'duplicate_transaction_responses': sum(max(0, len(responses['eth_getTransactionByHash'].get(h, [])) - len({canonical(x[1]) for x in responses['eth_getTransactionByHash'].get(h, [])})) for h in selected),
              'fee_sample': fee_result, 'source_document_claim_reconciliation': source_claims(root, chain, {'source_document_locator': str(base / 'manifest.json')}),
              'unknowns': {'unsupported_topics_shapes': 'UNKNOWN', 'pool/protocol/bot/route': 'UNKNOWN', 'native/L1/USD/net/infra': 'UNKNOWN', 'G015': 'NOT_RATED'},
              'diagnostic': {'module': 'tools.onchain_research.cycle_closure.analyze(tx, receipt)', 'module_mutated': False, 'import_error': diagnostic_error}}
    return result


def binding(pair: Any, matched: bool) -> dict:
    if not pair: return {'status': 'UNKNOWN', 'reason': 'no unique SHA-verified ledger RPC result'}
    item, result = pair
    return {'status': 'VERIFIED' if matched else 'UNKNOWN', 'request_id': item['request_id'], 'raw_path': item['row'].get('raw_path'),
            'raw_sha256': item['sha256'], 'source_result_deep_equal': matched, 'result_fields': sorted(result)}


def hexint_mul(a: Any, b: Any) -> str:
    x, y = q(a), q(b)
    return str(x * y) if x is not None and y is not None else 'UNKNOWN'


def sha_file(path: Path) -> str:
    try: return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError: return 'MISSING'


def parse_utc(value: Any) -> datetime | None:
    try: return datetime.fromisoformat(value.replace('Z', '+00:00')) if isinstance(value, str) else None
    except ValueError: return None


def timing_and_claims(audit: dict, manifest: dict) -> dict:
    attempts = audit['attempts']
    failures = [x for x in attempts if x['completion'] in ('timeout', '429', 'error', 'recovered_error', 'nobody')]
    successes = [x for x in attempts if x['completion'] == 'body' and x.get('body_integrity') == 'MATCH']
    def span(rows: list[dict]) -> dict:
        times = []
        for a in rows:
            pre, post = a.get('pre') or {}, a.get('post') or {}
            dt = parse_utc(pre.get('request_utc')) or parse_utc(post.get('request_utc'))
            if dt: times.append((dt, a['request_id']))
        times.sort()
        if not times: return {'first_request_utc': 'UNKNOWN', 'last_request_utc': 'UNKNOWN', 'elapsed_seconds': 'UNKNOWN', 'request_ids': []}
        return {'first_request_utc': times[0][0].isoformat(), 'last_request_utc': times[-1][0].isoformat(),
                'elapsed_seconds': (times[-1][0] - times[0][0]).total_seconds(), 'request_ids': [x[1] for x in times]}
    times = [parse_utc((x.get('pre') or {}).get('request_utc')) for x in attempts]
    times = sorted(x for x in times if x is not None)
    gaps = [(b - a).total_seconds() for a, b in zip(times, times[1:])]
    claimed_end = manifest.get('requests_end_cumulative')
    claimed_start = manifest.get('requests_start_cumulative')
    run_claim = manifest.get('requests_this_run')
    computed = len([x for x in attempts for _ in range(x['dispatch_count'])])
    return {'failure_attempt_window': span(failures), 'sha_verified_success_attempt_window': span(successes),
            'failure_events': [{'request_id': x['request_id'], 'method': x.get('method'),
                                'request_utc': ((x.get('pre') or {}).get('request_utc') or (x.get('post') or {}).get('request_utc') or 'UNKNOWN'),
                                'post_utc': (x.get('post') or {}).get('response_utc', 'UNKNOWN'),
                                'ledger_state': (x.get('post') or {}).get('state', 'UNKNOWN'),
                                'recorded_error': (x.get('post') or {}).get('error', 'UNKNOWN'),
                                'request_to_post_seconds': ((parse_utc((x.get('post') or {}).get('response_utc')) - parse_utc((x.get('pre') or {}).get('request_utc'))).total_seconds()
                                                            if parse_utc((x.get('post') or {}).get('response_utc')) and parse_utc((x.get('pre') or {}).get('request_utc')) else 'UNKNOWN'),
                                'elapsed_interpretation': 'dispatch-to-post recording interval; not RPC execution latency'} for x in failures],
            'failure_and_success_overlap': bool(set(x['request_id'] for x in failures) & set(x['request_id'] for x in successes)),
            'dispatch_interval_seconds_min': min(gaps) if gaps else 'UNKNOWN',
            'max_observed_single_chain_dispatch_rate_rps': round(1 / min(gaps), 6) if gaps and min(gaps) > 0 else 'UNKNOWN',
            'manifest_requests_start_cumulative': claimed_start, 'manifest_requests_end_cumulative': claimed_end,
            'manifest_requests_this_run': run_claim, 'ledger_dispatches': computed,
            'manifest_total_delta': (claimed_end - claimed_start) if isinstance(claimed_end, int) and isinstance(claimed_start, int) else 'UNKNOWN',
            'run_count_reconciliation': 'MATCH' if isinstance(run_claim, int) and run_claim == (claimed_end - claimed_start if isinstance(claimed_end, int) and isinstance(claimed_start, int) else -1) else 'MISMATCH_OR_UNKNOWN',
            'cumulative_end_reconciliation': 'MATCH' if isinstance(claimed_end, int) and claimed_end == computed else 'MISMATCH_OR_UNKNOWN',
            'budget_claim_max_1500_per_chain': 'WITHIN' if computed <= 1500 else 'EXCEEDED',
            'claim_rate_limit_1_rps': 'WITHIN' if gaps and min(gaps) >= 1 else 'UNKNOWN_OR_EXCEEDED',
            'rate_claim_limitations': 'ledger timestamps are checked as recorded; no inferred missing attempts'}


def fee_audit(root: Path, chain: str, manifest: dict, methods: dict, samples: list[dict]) -> dict:
    fee = manifest.get('fee_sampling') if isinstance(manifest.get('fee_sampling'), dict) else {}
    window = manifest.get('window') if isinstance(manifest.get('window'), dict) else {}
    top_to = [str(x).lower() for x in fee.get('candidate_top3_to', []) if isinstance(x, str)]
    declared_blocks = {int(x) for x in fee.get('sampled_blocks', []) if isinstance(x, int)}
    blocks = []
    for item in methods.get('eth_getBlockByNumber', []):
        obj = item['json'].get('result') if isinstance(item['json'], dict) else None
        if isinstance(obj, dict) and isinstance(obj.get('transactions'), list) and q(obj.get('number')) in declared_blocks:
            blocks.append((obj, item))
    found_blocks = {q(obj.get('number')) for obj, _ in blocks}
    tx_sample = []
    for obj, item in blocks:
        block_num = q(obj.get('number'))
        for tx in obj.get('transactions', []):
            if isinstance(tx, dict) and isinstance(tx.get('to'), str) and tx['to'].lower() in top_to:
                tx_sample.append({'hash': tx.get('hash'), 'to': tx.get('to'), 'blockNumber': tx.get('blockNumber') or obj.get('number'), 'fullblock_request_id': item['request_id'], 'fullblock_raw_path': item['row'].get('raw_path'), 'fullblock_sha256': item['sha256']})
    # Join only exact-hash receipt bindings already present in original collection; no new calls.
    rmap = original_results(root / chain, 'receipt', 'transactionHash')
    receipts_by_hash = {}
    for item in methods.get('eth_getTransactionReceipt', []):
        r = item['json'].get('result') if isinstance(item['json'], dict) else None
        if isinstance(r, dict) and isinstance(r.get('transactionHash'), str): receipts_by_hash.setdefault(r['transactionHash'].lower(), []).append((item, r))
    failed, unknown = [], []
    for tx in tx_sample:
        h = str(tx.get('hash') or '').lower(); matches = receipts_by_hash.get(h, [])
        uniq = {canonical(x[1]): x for x in matches}
        if len(uniq) != 1 or len(rmap.get(h, [])) != 1 or next(iter(uniq.values()))[1] != rmap[h][0]:
            unknown.append({'tx_hash': tx.get('hash'), 'reason': 'receipt missing/ambiguous/not deep-equal to source copy'}); continue
        item, receipt = next(iter(uniq.values()))
        status = q(receipt.get('status'))
        execution_fee = hexint_mul(receipt.get('gasUsed'), receipt.get('effectiveGasPrice'))
        if status not in (0, 1) or execution_fee == 'UNKNOWN':
            unknown.append({'tx_hash': tx.get('hash'), 'reason': 'receipt status or fee fields missing/invalid'}); continue
        if status == 0:
            failed.append({'tx_hash': tx.get('hash'), 'to': tx.get('to'), 'blockNumber': tx.get('blockNumber'), 'status': 0,
                           'gasUsed': receipt.get('gasUsed'), 'effectiveGasPrice': receipt.get('effectiveGasPrice'),
                           'execution_fee_wei': execution_fee,
                           'receipt_binding': binding((item, receipt), True), 'fullblock': tx})
    scope_ok = bool(top_to) and bool(samples) and all(
        str(x.get('tx_to', '')).lower() in top_to for x in samples if x.get('tx_to') not in (None, 'UNKNOWN'))
    known_fee_sum = sum(int(x['execution_fee_wei']) for x in failed if x['execution_fee_wei'] != 'UNKNOWN')
    fee_complete = not unknown and all(x.get('execution_fee_wei') != 'UNKNOWN' for x in failed) and len(found_blocks) == len(declared_blocks)
    sample_total = str(known_fee_sum) if scope_ok and fee_complete else 'UNKNOWN'
    return {'manifest_sampled_blocks': fee.get('sampled_blocks', []), 'verified_fullblock_count': len(blocks),
            'manifest_sample_blocks_missing_fullblock': sorted(declared_blocks - found_blocks),
            'candidate_top3_to': top_to, 'fullblock_top3to_transaction_count': len(tx_sample), 'failure_execution_fees': failed,
            'receipt_unknowns': unknown, 'receipt_unknown_count': len(unknown) if tx_sample else 'UNKNOWN',
            'scope_alignment': 'MATCH' if scope_ok else 'UNKNOWN',
            'known_failure_execution_fee_partial_sum_wei': str(known_fee_sum) if tx_sample or (fee_complete and scope_ok) else 'UNKNOWN',
            'scope_params_alignment': 'UNKNOWN: request params absent from dispatch ledger',
            'sample_total_complete': fee_complete and scope_ok,
            'sampled_failure_execution_fee_sum_wei': sample_total,
            'sample_coverage_fraction': fee.get('coverage_fraction', 'UNKNOWN'), 'unsampled_window_fees': 'UNKNOWN',
            'L1_fee': 'UNKNOWN', 'native/USD/net/infrastructure': 'UNKNOWN'}


def run(input_root: Path = SOURCE, output_root: Path = OUT) -> dict:
    reports = {chain: analyze_chain(input_root, chain) for chain in CHAINS}
    output_root.mkdir(parents=True, exist_ok=True)
    all_dispatches = []
    for chain, report in reports.items():
        for attempt in report['ledger']['attempts']:
            for _ in range(attempt['dispatch_count']):
                dt = parse_utc((attempt.get('pre') or {}).get('request_utc'))
                if dt: all_dispatches.append((dt.timestamp(), chain, attempt['request_id']))
    all_dispatches.sort()
    left = 0; max_in_one_second = 0
    for right, item in enumerate(all_dispatches):
        while item[0] - all_dispatches[left][0] > 1: left += 1
        max_in_one_second = max(max_in_one_second, right - left + 1)
    all_count = sum(x['ledger_summary']['dispatch_total'] for x in reports.values())
    aggregate = {'dispatch_total': all_count, 'chain_budget_4500': 'WITHIN' if all_count <= 4500 else 'EXCEEDED',
                 'max_dispatches_in_rolling_1s': max_in_one_second,
                 'global_rate_3rps': 'WITHIN' if max_in_one_second <= 3 else 'EXCEEDED',
                 'ledger_utc_only': True}
    payload = {'input_root': str(input_root), 'aggregate_ledger_claims': aggregate, 'chains': reports,
               'evidence_boundary': 'source-bound offline reconciliation only; no new acquisition; not bot/route/G015 approval'}
    out_json = output_root / 'intake.json'
    out_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n')
    with (output_root / 'ledger.csv').open('w', newline='') as f:
        fields = ('chain', 'request_id', 'method', 'dispatch_count', 'terminal_count', 'completion', 'body_integrity', 'raw_path', 'raw_sha256')
        writer = csv.DictWriter(f, fieldnames=fields); writer.writeheader()
        for chain, report in reports.items():
            for a in report['ledger']['attempts']:
                post = a.get('post') or {}
                writer.writerow({'chain': chain, 'request_id': a['request_id'], 'method': a['method'], 'dispatch_count': a['dispatch_count'], 'terminal_count': a['terminal_count'], 'completion': a['completion'], 'body_integrity': a.get('body_integrity', 'UNKNOWN'), 'raw_path': post.get('raw_path'), 'raw_sha256': a.get('observed_sha256', post.get('raw_sha256'))})
    with (output_root / 'candidates.csv').open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=('chain', 'tx_hash', 'receipt_status', 'receipt_request_id', 'receipt_raw_path', 'receipt_sha256', 'transaction_status', 'transaction_request_id', 'transaction_raw_path', 'transaction_sha256', 'getLogs_receipt_swap_multiset', 'to', 'blockNumber', 'transactionIndex'))
        writer.writeheader()
        for chain, report in reports.items():
            for sample in report['samples']:
                r, t = sample['receipt_binding'], sample['transaction_binding']
                writer.writerow({'chain': chain, 'tx_hash': sample['tx_hash'], 'receipt_status': r['status'], 'receipt_request_id': r.get('request_id'), 'receipt_raw_path': r.get('raw_path'), 'receipt_sha256': r.get('raw_sha256'), 'transaction_status': t['status'], 'transaction_request_id': t.get('request_id'), 'transaction_raw_path': t.get('raw_path'), 'transaction_sha256': t.get('raw_sha256'), 'getLogs_receipt_swap_multiset': sample['getLogs_receipt_swap_multiset'], 'to': sample['tx_to'], 'blockNumber': sample['blockNumber'], 'transactionIndex': sample['transactionIndex']})
    inventory = []
    for path in sorted(input_root.rglob('*')):
        if path.is_file(): inventory.append({'path': str(path), 'sha256': sha_file(path), 'size': path.stat().st_size})
    outs = {name: sha_file(output_root / name) for name in ('intake.json', 'ledger.csv', 'candidates.csv')}
    (output_root / 'sha256.json').write_text(json.dumps({'inputs': inventory, 'outputs': outs}, indent=2) + '\n')
    return {'chains': {c: {'dispatch_total': x['ledger_summary']['dispatch_total'], 'verified_bodies': x['verified_raw_bodies'], 'candidate_denominator': x['candidate_denominator_recomputed'], 'samples': len(x['samples'])} for c, x in reports.items()}, 'output': str(output_root)}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument('--input-root', type=Path, default=SOURCE)
    p.add_argument('--output-root', type=Path, default=OUT)
    args = p.parse_args()
    print(json.dumps(run(args.input_root, args.output_root), ensure_ascii=False, sort_keys=True))


if __name__ == '__main__': main()
