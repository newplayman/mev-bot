#!/usr/bin/env python3
"""Offline Transfer flow census and counterparty screening for emitter 0x8f10b468b06c6fd214b65f87778827f7d113f996."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / 'out/r045u/data'
BASE = Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis')
DEFAULT_CACHES = [
    BASE / 'fleet_revenue_20261004/rpc_cache.jsonl',
    BASE / 'fleet_tactics_20261004/rpc_cache.jsonl',
]
DEFAULT_REGISTRY = BASE / 'fleet_revenue_20261004/tools/registry_compact.json'
DEFAULT_R045T_DATA = ROOT / 'out/r045t/data'
DEFAULT_R045S_DATA = ROOT / 'out/r045s/data'

TARGET_EMITTER = '0x8f10b468b06c6fd214b65f87778827f7d113f996'
TARGET_TOPIC = '0xa6fee24309b1d83d9ec7b9e4dbb73c6f882746efbfb26db7b7d9e9f2fb6dc95a'
TRANSFER_TOPIC = '0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef'

HEX32 = re.compile(r'^0x[0-9a-fA-F]{64}$')
ADDR = re.compile(r'^0x[0-9a-fA-F]{40}$')

# 4 Standard Swap event topics (Uniswap V2, V3, V4, Balancer V2)
SWAP_TOPICS = {
    '0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822',
    '0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67',
    '0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f',
    '0x2170c741c41531aec20e7c107c24eecfdd15e69c9bb0a8dd37b1840b9e0b207b',
}


def sha_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha_file(path: Path | str) -> str:
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def num(v) -> int | None:
    try:
        return int(v, 16) if isinstance(v, str) and v.lower().startswith('0x') else int(v)
    except (ValueError, TypeError):
        return None


def valid_log_identity(log: dict, tx: str, bn: int, bh: str, ti: int) -> bool:
    tx_hash = str(log.get('transactionHash', '')).lower()
    block_hash = str(log.get('blockHash', '')).lower()
    addr = str(log.get('address', '')).lower()
    l_bn = num(log.get('blockNumber'))
    l_ti = num(log.get('transactionIndex'))
    l_li = num(log.get('logIndex'))
    return bool(
        HEX32.fullmatch(tx_hash) and
        tx_hash == tx and
        l_bn is not None and
        l_bn == bn and
        HEX32.fullmatch(block_hash) and
        block_hash == bh and
        l_ti is not None and
        l_ti == ti and
        l_li is not None and
        l_li >= 0 and
        ADDR.fullmatch(addr) and
        isinstance(log.get('topics'), list) and
        isinstance(log.get('data'), str) and
        bool(re.fullmatch(r'0x(?:[0-9a-fA-F]{2})*', log.get('data', ''))) and
        log.get('removed') is not True
    )


def decode_canonical_transfer(log: dict) -> dict | None:
    topics = log.get('topics') or []
    if len(topics) != 3 or str(topics[0]).lower() != TRANSFER_TOPIC.lower():
        return None
    w1 = str(topics[1])
    w2 = str(topics[2])
    if not (w1.startswith('0x') and len(w1) == 66 and w2.startswith('0x') and len(w2) == 66):
        return None
    try:
        n1 = int(w1, 16)
        n2 = int(w2, 16)
    except ValueError:
        return None
    # Address padding check: upper 12 bytes must be 0
    if (n1 >> 160) != 0 or (n2 >> 160) != 0:
        return None
    data = str(log.get('data', ''))
    if not (data.startswith('0x') and len(data) == 66):
        return None
    try:
        amount = int(data, 16)
    except ValueError:
        return None
    from_addr = '0x' + w1[-40:].lower()
    to_addr = '0x' + w2[-40:].lower()
    token = str(log.get('address', '')).lower()
    return {
        'token': token,
        'from': from_addr,
        'to': to_addr,
        'amount': amount,
        'logIndex': num(log.get('logIndex')),
    }


def classify_flow(inbound_total: int, outbound_total: int, token_nets: dict[str, int]) -> str:
    if inbound_total == 0 and outbound_total == 0:
        return 'no-Transfer'
    if inbound_total > 0 and outbound_total == 0:
        return 'inbound-only'
    if outbound_total > 0 and inbound_total == 0:
        return 'outbound-only'
    if inbound_total > 0 and outbound_total > 0:
        if all(net == 0 for net in token_nets.values()):
            return 'netzero'
        return 'both'
    return 'UNKNOWN'


def verify_fixed_inputs(
    r045t_dir: Path,
    r045s_dir: Path,
    caches: list[Path],
    registry_path: Path,
    synthetic: bool = False,
    synthetic_manifest: dict | None = None,
) -> dict:
    if synthetic:
        # In synthetic mode, allow explicit synthetic manifest or skip missing real pins
        if synthetic_manifest is not None:
            for ref_str, expected in synthetic_manifest.items():
                p = Path(ref_str)
                if not p.exists():
                    raise ValueError(f'SYNTHETIC_FILE_MISSING: {p}')
                actual = sha_file(p)
                if actual != expected:
                    raise ValueError(f'SYNTHETIC_SHA_MISMATCH: {p} expected={expected} actual={actual}')
        return {
            'mode': 'synthetic',
            'r045t_groups_sha256': sha_file(r045t_dir / 'groups.json') if (r045t_dir / 'groups.json').exists() else None,
            'r045t_summary_sha256': sha_file(r045t_dir / 'summary.json') if (r045t_dir / 'summary.json').exists() else None,
            'caches_sha256': {str(c): sha_file(c) for c in caches if c.exists()},
            'registry_sha256': {str(registry_path): sha_file(registry_path)} if registry_path.exists() else {},
        }

    # Strict Real Production Mode: Required fixed inputs & pins MUST exist
    s_manifest_path = r045s_dir / 'root_manifest.json'
    if not s_manifest_path.exists():
        raise FileNotFoundError(f'REQUIRED_INPUT_MISSING: {s_manifest_path}')
    s_manifest = json.loads(s_manifest_path.read_text())
    for ref_name in ['top20.json', 'groups.json', 'summary.json', 'raw3.json']:
        ref = r045s_dir / ref_name
        if not ref.exists():
            raise FileNotFoundError(f'REQUIRED_INPUT_MISSING: {ref}')
        rel = str(ref.relative_to(ROOT)) if ref.is_relative_to(ROOT) else ref.name
        expected = s_manifest.get(rel) or s_manifest.get(ref.name)
        if not expected:
            raise ValueError(f'MANIFEST_PIN_MISSING: {ref} in {s_manifest_path}')
        actual = sha_file(ref)
        if actual != expected:
            raise ValueError(f'R045S_SHA_MISMATCH: {ref} expected={expected} actual={actual}')

    t_output_sha_path = r045t_dir / 'output_sha256.json'
    if not t_output_sha_path.exists():
        raise FileNotFoundError(f'REQUIRED_INPUT_MISSING: {t_output_sha_path}')
    t_output_sha = json.loads(t_output_sha_path.read_text())
    for fname in ['groups.json', 'summary.json', 'catalogue_source_sha.json', 'raw3.json', 'groups.csv']:
        fpath = r045t_dir / fname
        if not fpath.exists():
            raise FileNotFoundError(f'REQUIRED_INPUT_MISSING: {fpath}')
        expected = t_output_sha.get(fname)
        if not expected:
            raise ValueError(f'PIN_MISSING: {fname} in {t_output_sha_path}')
        actual = sha_file(fpath)
        if actual != expected:
            raise ValueError(f'R045T_SHA_MISMATCH: {fpath} expected={expected} actual={actual}')

    t_summary_path = r045t_dir / 'summary.json'
    if not t_summary_path.exists():
        raise FileNotFoundError(f'REQUIRED_INPUT_MISSING: {t_summary_path}')
    t_summary = json.loads(t_summary_path.read_text())

    for c in caches:
        if not c.exists():
            raise FileNotFoundError(f'REQUIRED_CACHE_MISSING: {c}')
        expected = t_summary.get('cache_sha256', {}).get(str(c))
        if not expected:
            raise ValueError(f'CACHE_PIN_MISSING: {c} in {t_summary_path}')
        actual = sha_file(c)
        if actual != expected:
            raise ValueError(f'CACHE_SHA_MISMATCH: {c} expected={expected} actual={actual}')

    if not registry_path.exists():
        raise FileNotFoundError(f'REQUIRED_REGISTRY_MISSING: {registry_path}')
    reg_expected = t_summary.get('registry_sha256', {}).get(str(registry_path))
    if not reg_expected:
        raise ValueError(f'REGISTRY_PIN_MISSING: {registry_path} in {t_summary_path}')
    actual = sha_file(registry_path)
    if actual != reg_expected:
        raise ValueError(f'REGISTRY_SHA_MISMATCH: {registry_path} expected={reg_expected} actual={actual}')

    return {
        'mode': 'real_strict',
        'r045t_groups_sha256': sha_file(r045t_dir / 'groups.json'),
        'r045t_summary_sha256': sha_file(r045t_dir / 'summary.json'),
        'r045t_catalogue_source_sha256': sha_file(r045t_dir / 'catalogue_source_sha.json'),
        'caches_sha256': {str(c): sha_file(c) for c in caches},
        'registry_sha256': {str(registry_path): sha_file(registry_path)},
    }


def load_receipts(caches: list[Path]) -> tuple[dict[str, dict], dict]:
    by_tx: dict[str, list] = defaultdict(list)
    malformed_lines = 0
    getlogs_rows = 0

    for cache_path in caches:
        if not cache_path.exists():
            continue
        with cache_path.open('rb') as f:
            for line_no, raw in enumerate(f, 1):
                try:
                    line = raw.decode('utf-8')
                    k, v = json.loads(line)
                    method = str(k).split('[', 1)[0].split('(', 1)[0]
                except Exception:
                    malformed_lines += 1
                    continue

                source_info = {
                    'path': str(cache_path),
                    'line': line_no,
                    'line_sha256': hashlib.sha256(raw).hexdigest(),
                }

                if method == 'eth_getLogs':
                    # getLogs cannot repair or substitute receipt
                    getlogs_rows += (len(v) if isinstance(v, list) else 1)
                    continue

                recs = []
                if method == 'eth_getTransactionReceipt' and isinstance(v, dict):
                    recs.append(v)
                elif method == 'eth_getBlockReceipts' and isinstance(v, list):
                    recs.extend(r for r in v if isinstance(r, dict))

                for r in recs:
                    tx = str(r.get('transactionHash', '')).lower()
                    bn = num(r.get('blockNumber'))
                    bh = str(r.get('blockHash', '')).lower()
                    ti = num(r.get('transactionIndex'))
                    if not HEX32.fullmatch(tx) or bn is None or bn < 0 or not HEX32.fullmatch(bh) or ti is None or ti < 0:
                        by_tx[tx].append({'kind': 'INVALID', 'receipt': r, 'source': source_info})
                        continue

                    raw_logs = r.get('logs')
                    if not isinstance(raw_logs, list):
                        by_tx[tx].append({'kind': 'INVALID', 'receipt': r, 'source': source_info})
                        continue

                    valid_logs = {}
                    has_error = False
                    for l in raw_logs:
                        if not isinstance(l, dict) or not valid_log_identity(l, tx, bn, bh, ti):
                            has_error = True
                            break
                        ident = (tx, bn, bh, ti, num(l.get('logIndex')))
                        payload_str = json.dumps(
                            {k: l.get(k) for k in ('address', 'topics', 'data', 'transactionHash', 'blockNumber', 'blockHash', 'transactionIndex', 'logIndex', 'removed')},
                            sort_keys=True,
                        )
                        if ident in valid_logs and valid_logs[ident] != payload_str:
                            has_error = True
                            break
                        valid_logs[ident] = payload_str

                    if has_error:
                        by_tx[tx].append({'kind': 'INVALID', 'receipt': r, 'source': source_info})
                    else:
                        by_tx[tx].append({
                            'kind': 'VALID',
                            'receipt': r,
                            'source': source_info,
                            'canonical_logs': [json.loads(p) for _, p in sorted(valid_logs.items())],
                        })

    clean_receipts: dict[str, dict] = {}
    quarantined_txs = set()

    for tx, variants in by_tx.items():
        if any(v['kind'] == 'INVALID' for v in variants):
            quarantined_txs.add(tx)
            continue

        # Check status: must be single distinct success status
        statuses = {str(v['receipt'].get('status')) for v in variants}
        if len(statuses) != 1 or next(iter(statuses)) not in ('0x1', 1, '1'):
            quarantined_txs.add(tx)
            continue

        # B2: Compare complete header, to, gas, and payload identity across variants
        header_keys = ('blockHash', 'blockNumber', 'transactionIndex', 'to', 'gasUsed', 'effectiveGasPrice', 'status')
        header_fingerprints = {
            tuple(str(v['receipt'].get(k)).lower() for k in header_keys)
            for v in variants
        }
        if len(header_fingerprints) != 1:
            quarantined_txs.add(tx)
            continue

        # Compare canonical logs across variants
        logs_fingerprints = {
            json.dumps(v['canonical_logs'], sort_keys=True, separators=(',', ':'))
            for v in variants
        }
        if len(logs_fingerprints) != 1:
            quarantined_txs.add(tx)
            continue

        chosen = variants[0]
        clean_receipts[tx] = {
            'receipt': chosen['receipt'],
            'canonical_logs': chosen['canonical_logs'],
            'source': chosen['source'],
        }

    stats = {
        'total_candidate_txs': len(by_tx),
        'quarantined_txs_count': len(quarantined_txs),
        'clean_success_txs_count': len(clean_receipts),
        'malformed_cache_lines': malformed_lines,
        'getlogs_rows_observed': getlogs_rows,
    }
    return clean_receipts, stats


def run_census(
    out_dir: Path | str = DEFAULT_OUT,
    r045t_dir: Path | str = DEFAULT_R045T_DATA,
    r045s_dir: Path | str = DEFAULT_R045S_DATA,
    caches: list[Path | str] | None = None,
    registry_path: Path | str = DEFAULT_REGISTRY,
    synthetic: bool = False,
    synthetic_manifest: dict | None = None,
    synthetic_expected: tuple[int, int] | None = None,
) -> dict:
    out_dir = Path(out_dir)
    r045t_dir = Path(r045t_dir)
    r045s_dir = Path(r045s_dir)
    cache_paths = [Path(c) for c in (caches or DEFAULT_CACHES)]
    registry_path = Path(registry_path)

    # Input SHA verification
    input_verification = verify_fixed_inputs(
        r045t_dir,
        r045s_dir,
        cache_paths,
        registry_path,
        synthetic=synthetic,
        synthetic_manifest=synthetic_manifest,
    )

    # Load registry
    registry: dict[str, list] = {}
    if registry_path.exists():
        try:
            registry = json.loads(registry_path.read_text())
        except Exception:
            registry = {}

    clean_receipts, cache_stats = load_receipts(cache_paths)

    # 1. Independent screening for target emitter & topic
    target_txs: dict[str, dict] = {}
    target_events_count = 0

    for tx, item in clean_receipts.items():
        matched_events = [
            l for l in item['canonical_logs']
            if str(l.get('address', '')).lower() == TARGET_EMITTER.lower()
            and bool(l.get('topics'))
            and str(l['topics'][0]).lower() == TARGET_TOPIC.lower()
        ]
        if matched_events:
            target_txs[tx] = {
                'receipt': item['receipt'],
                'canonical_logs': item['canonical_logs'],
                'target_events': matched_events,
                'source': item['source'],
            }
            target_events_count += len(matched_events)

    unique_target_tx_count = len(target_txs)

    # B3: Recalculation against R045t baseline dynamically read from frozen groups.json
    if synthetic and synthetic_expected is not None:
        r045t_expected_txs, r045t_expected_events = synthetic_expected
    else:
        t_groups_path = r045t_dir / 'groups.json'
        if not t_groups_path.exists():
            raise FileNotFoundError(f'REQUIRED_T_GROUPS_MISSING: {t_groups_path}')
        t_groups = json.loads(t_groups_path.read_text())
        matched_t_group = next(
            (g for g in t_groups if g.get('emitter', '').lower() == TARGET_EMITTER.lower()
             and (g.get('topic0', '').lower() == TARGET_TOPIC.lower() or
                  (isinstance(g.get('sample', {}).get('topics'), list) and
                   g['sample']['topics'] and g['sample']['topics'][0].lower() == TARGET_TOPIC.lower()))),
            None
        )
        if not matched_t_group:
            raise ValueError(f'TARGET_GROUP_NOT_FOUND_IN_R045T: emitter={TARGET_EMITTER} topic={TARGET_TOPIC}')
        r045t_expected_txs = matched_t_group.get('unique_txs') or matched_t_group.get('joined_tx_count')
        r045t_expected_events = matched_t_group.get('events') or matched_t_group.get('joined_event_count')

    delta_txs = unique_target_tx_count - r045t_expected_txs
    delta_events = target_events_count - r045t_expected_events

    # 2. Per-tx Transfer flow census
    emitter_classifications = Counter()
    tx_to_classifications = Counter()
    swap_cooccur_tx_count = 0
    emitter_counterparties = Counter()
    emitter_tokens = Counter()
    native_gas_fees = []

    csv_rows = []
    raw_samples = []

    for tx, data in sorted(target_txs.items(), key=lambda x: num(x[1]['receipt'].get('blockNumber')) or 0):
        receipt = data['receipt']
        logs = data['canonical_logs']
        bn = num(receipt.get('blockNumber'))
        raw_to = receipt.get('to')
        tx_to = str(raw_to).lower() if (raw_to is not None and ADDR.fullmatch(str(raw_to).lower())) else None

        # Swap co-occurrence check
        has_swap = any(
            bool(l.get('topics')) and str(l['topics'][0]).lower() in SWAP_TOPICS
            for l in logs
        )
        if has_swap:
            swap_cooccur_tx_count += 1

        # B4: Native gas calculation (no fallback from 0 price to anything else)
        gu = num(receipt.get('gasUsed'))
        raw_gp = receipt.get('effectiveGasPrice')
        if raw_gp is None:
            raw_gp = receipt.get('gasPrice')
        gp = num(raw_gp)
        gas_fee_wei = (gu * gp) if (gu is not None and gp is not None) else None
        if gas_fee_wei is not None:
            native_gas_fees.append(gas_fee_wei)

        # B1: Decode and check Transfer logs shape
        tx_transfers = []
        has_corrupt_transfer_in_tx = False

        for l in logs:
            topics = l.get('topics') or []
            if bool(topics) and str(topics[0]).lower() == TRANSFER_TOPIC.lower():
                tr = decode_canonical_transfer(l)
                if tr is None:
                    # B1: Any canonical Transfer topic but bad shape/padding/data/identity
                    # Marks the entire tx transfer flow as corrupt/UNKNOWN
                    has_corrupt_transfer_in_tx = True
                    break
                tx_transfers.append(tr)

        # Account flows for TARGET_EMITTER
        em_in_by_token = defaultdict(int)
        em_out_by_token = defaultdict(int)
        em_in_total = 0
        em_out_total = 0
        em_counterparties_in_tx = set()

        if has_corrupt_transfer_in_tx:
            em_class = 'UNKNOWN'
            em_token_nets = {}
            emitter_classifications[em_class] += 1
            csv_rows.append({
                'tx_hash': tx,
                'block_number': bn,
                'role': 'EMITTER',
                'address': TARGET_EMITTER.lower(),
                'token_address': 'CORRUPT_TRANSFER_UNKNOWN',
                'inbound_raw': 0,
                'outbound_raw': 0,
                'net_raw': 0,
            })
        else:
            for tr in tx_transfers:
                tok = tr['token']
                amt = tr['amount']
                is_from = (tr['from'] == TARGET_EMITTER.lower())
                is_to = (tr['to'] == TARGET_EMITTER.lower())
                if is_from and is_to:
                    # self-transfer
                    em_in_by_token[tok] += amt
                    em_out_by_token[tok] += amt
                    em_in_total += amt
                    em_out_total += amt
                    em_counterparties_in_tx.add(TARGET_EMITTER.lower())
                    emitter_tokens[tok] += 1
                elif is_from:
                    em_out_by_token[tok] += amt
                    em_out_total += amt
                    em_counterparties_in_tx.add(tr['to'])
                    emitter_tokens[tok] += 1
                elif is_to:
                    em_in_by_token[tok] += amt
                    em_in_total += amt
                    em_counterparties_in_tx.add(tr['from'])
                    emitter_tokens[tok] += 1

            for cp in em_counterparties_in_tx:
                emitter_counterparties[cp] += 1

            all_em_tokens = sorted(set(em_in_by_token.keys()) | set(em_out_by_token.keys()))
            em_token_nets = {tok: em_in_by_token[tok] - em_out_by_token[tok] for tok in all_em_tokens}
            em_class = classify_flow(em_in_total, em_out_total, em_token_nets)
            emitter_classifications[em_class] += 1

            if all_em_tokens:
                for tok in all_em_tokens:
                    csv_rows.append({
                        'tx_hash': tx,
                        'block_number': bn,
                        'role': 'EMITTER',
                        'address': TARGET_EMITTER.lower(),
                        'token_address': tok,
                        'inbound_raw': em_in_by_token[tok],
                        'outbound_raw': em_out_by_token[tok],
                        'net_raw': em_token_nets[tok],
                    })
            else:
                csv_rows.append({
                    'tx_hash': tx,
                    'block_number': bn,
                    'role': 'EMITTER',
                    'address': TARGET_EMITTER.lower(),
                    'token_address': 'NO_TRANSFER',
                    'inbound_raw': 0,
                    'outbound_raw': 0,
                    'net_raw': 0,
                })

        # Account flows for tx.to
        to_in_by_token = defaultdict(int)
        to_out_by_token = defaultdict(int)
        to_in_total = 0
        to_out_total = 0
        if not tx_to:
            # Bad or missing tx.to
            to_class = 'UNKNOWN'
            to_token_nets = {}
            tx_to_classifications[to_class] += 1
            csv_rows.append({
                'tx_hash': tx,
                'block_number': bn,
                'role': 'TX_TO',
                'address': 'UNKNOWN',
                'token_address': 'UNKNOWN',
                'inbound_raw': 0,
                'outbound_raw': 0,
                'net_raw': 0,
            })
        elif has_corrupt_transfer_in_tx:
            to_class = 'UNKNOWN'
            to_token_nets = {}
            tx_to_classifications[to_class] += 1
            csv_rows.append({
                'tx_hash': tx,
                'block_number': bn,
                'role': 'TX_TO',
                'address': tx_to,
                'token_address': 'CORRUPT_TRANSFER_UNKNOWN',
                'inbound_raw': 0,
                'outbound_raw': 0,
                'net_raw': 0,
            })
        else:
            for tr in tx_transfers:
                tok = tr['token']
                amt = tr['amount']
                is_from = (tr['from'] == tx_to)
                is_to = (tr['to'] == tx_to)
                if is_from and is_to:
                    to_in_by_token[tok] += amt
                    to_out_by_token[tok] += amt
                    to_in_total += amt
                    to_out_total += amt
                elif is_from:
                    to_out_by_token[tok] += amt
                    to_out_total += amt
                elif is_to:
                    to_in_by_token[tok] += amt
                    to_in_total += amt

            all_to_tokens = sorted(set(to_in_by_token.keys()) | set(to_out_by_token.keys()))
            to_token_nets = {tok: to_in_by_token[tok] - to_out_by_token[tok] for tok in all_to_tokens}
            to_class = classify_flow(to_in_total, to_out_total, to_token_nets)
            tx_to_classifications[to_class] += 1

            if all_to_tokens:
                for tok in all_to_tokens:
                    csv_rows.append({
                        'tx_hash': tx,
                        'block_number': bn,
                        'role': 'TX_TO',
                        'address': tx_to,
                        'token_address': tok,
                        'inbound_raw': to_in_by_token[tok],
                        'outbound_raw': to_out_by_token[tok],
                        'net_raw': to_token_nets[tok],
                    })
            else:
                csv_rows.append({
                    'tx_hash': tx,
                    'block_number': bn,
                    'role': 'TX_TO',
                    'address': tx_to,
                    'token_address': 'NO_TRANSFER',
                    'inbound_raw': 0,
                    'outbound_raw': 0,
                    'net_raw': 0,
                })

        # Collect raw samples for root recalculation
        raw_samples.append({
            'transactionHash': tx,
            'blockNumber': bn,
            'blockHash': receipt.get('blockHash'),
            'transactionIndex': num(receipt.get('transactionIndex')),
            'receipt_status': receipt.get('status'),
            'receipt_source_path': data['source']['path'],
            'receipt_source_line': data['source']['line'],
            'receipt_source_line_sha256': data['source']['line_sha256'],
            'tx_to': tx_to if tx_to else 'UNKNOWN',
            'gasUsed': gu if gu is not None else 'UNKNOWN',
            'effectiveGasPrice': gp if gp is not None else 'UNKNOWN',
            'native_gas_fee_wei': gas_fee_wei if gas_fee_wei is not None else 'UNKNOWN',
            'target_events_count': len(data['target_events']),
            'target_events': data['target_events'],
            'all_transfers_in_tx': tx_transfers,
            'emitter_observed_classification': em_class,
            'emitter_token_nets': em_token_nets,
            'emitter_tokens_inbound': dict(em_in_by_token),
            'emitter_tokens_outbound': dict(em_out_by_token),
            'tx_to_observed_classification': to_class,
            'same_tx_swap_cooccur': has_swap,
        })

    # Pick at least 3 distinct tx raw samples
    chosen_raw3 = []
    both_txs = [s for s in raw_samples if s['emitter_observed_classification'] == 'both']
    netzero_txs = [s for s in raw_samples if s['emitter_observed_classification'] == 'netzero']
    for s in both_txs[:1]:
        chosen_raw3.append(s)
    for s in netzero_txs:
        if s not in chosen_raw3:
            chosen_raw3.append(s)
        if len(chosen_raw3) >= 3:
            break
    if len(chosen_raw3) < 3:
        chosen_raw3 = raw_samples[:3]

    # Counterparty & registry pool intersection
    total_distinct_counterparties = len(emitter_counterparties)
    counterparties_in_registry_pools = {
        cp: registry.get(cp) for cp in emitter_counterparties if cp in registry
    }
    counterparties_in_registry_count = len(counterparties_in_registry_pools)
    counterparties_not_in_registry_count = total_distinct_counterparties - counterparties_in_registry_count

    # B3: Deterministic top 20 candidate pools sorted by key
    sorted_candidate_pools = {
        k: counterparties_in_registry_pools[k]
        for k in sorted(counterparties_in_registry_pools.keys())[:20]
    }

    # Token pool intersection
    total_distinct_tokens = len(emitter_tokens)
    registry_pool_tokens = set()
    for pool_val in registry.values():
        if isinstance(pool_val, list) and len(pool_val) >= 2:
            registry_pool_tokens.add(str(pool_val[0]).lower())
            registry_pool_tokens.add(str(pool_val[1]).lower())
    tokens_in_registry_count = sum(1 for tok in emitter_tokens if tok in registry_pool_tokens)
    tokens_not_in_registry_count = total_distinct_tokens - tokens_in_registry_count

    # Sample Degeneracy Check
    degenerate = (unique_target_tx_count < 3)
    if degenerate:
        verdict = 'DEGENERATE_EXCLUDED'
    else:
        verdict = 'FLOW_CENSUS_COMPLETED'

    # Build dynamic conclusion string from variables (NO hardcoded text sentences)
    conclusion_parts = [
        f'{verdict}',
        f'unique_txs={unique_target_tx_count}',
        f'target_events={target_events_count}',
        f'delta_txs_vs_r045t={delta_txs}',
        f'delta_events_vs_r045t={delta_events}',
        f'emitter_netzero_txs={emitter_classifications["netzero"]}/{unique_target_tx_count if unique_target_tx_count else 1}',
        f'emitter_both_txs={emitter_classifications["both"]}/{unique_target_tx_count if unique_target_tx_count else 1}',
        f'emitter_unknown_txs={emitter_classifications["UNKNOWN"]}/{unique_target_tx_count if unique_target_tx_count else 1}',
        f'emitter_counterparties_in_pools={counterparties_in_registry_count}/{total_distinct_counterparties}',
        f'swap_cooccurrence_txs={swap_cooccur_tx_count}/{unique_target_tx_count if unique_target_tx_count else 1}',
        f'tx_to_no_transfer={tx_to_classifications["no-Transfer"]}/{unique_target_tx_count if unique_target_tx_count else 1}',
        'primary_abi=UNKNOWN',
        'trace_native_tax_rebase=UNKNOWN',
    ]
    conclusion_str = '; '.join(conclusion_parts)

    summary = {
        'target_emitter': TARGET_EMITTER,
        'target_topic': TARGET_TOPIC,
        'synthetic': synthetic,
        'degenerate': degenerate,
        'verdict': verdict,
        'conclusion': conclusion_str,
        'negative_conclusion_acceptable_and_expected': True,
        'independent_recalculation': {
            'recalculated_unique_txs': unique_target_tx_count,
            'recalculated_events': target_events_count,
            'r045t_expected_unique_txs': r045t_expected_txs,
            'r045t_expected_events': r045t_expected_events,
            'delta_txs': delta_txs,
            'delta_events': delta_events,
        },
        'cache_stats': cache_stats,
        'emitter_classifications': dict(emitter_classifications),
        'tx_to_classifications': dict(tx_to_classifications),
        'counterparties_summary': {
            'total_distinct_counterparties': total_distinct_counterparties,
            'in_registry_pools_count': counterparties_in_registry_count,
            'not_in_registry_pools_count': counterparties_not_in_registry_count,
            'candidate_binding_pools': sorted_candidate_pools,
            'binding_nature': 'CANDIDATE_POOLS_ONLY; NOT_PRIMARY_VERIFICATION',
        },
        'tokens_summary': {
            'total_distinct_tokens': total_distinct_tokens,
            'in_registry_pool_tokens_count': tokens_in_registry_count,
            'not_in_registry_pool_tokens_count': tokens_not_in_registry_count,
        },
        'swap_cooccurrence': {
            'swap_cooccur_tx_count': swap_cooccur_tx_count,
            'swap_cooccur_tx_ratio': (swap_cooccur_tx_count / unique_target_tx_count) if unique_target_tx_count else 0.0,
            'swap_topics_checked': sorted(SWAP_TOPICS),
        },
        'gas_accounting': {
            'native_gas_fee_wei_count': len(native_gas_fees),
            'native_gas_fee_wei_min': min(native_gas_fees) if native_gas_fees else None,
            'native_gas_fee_wei_max': max(native_gas_fees) if native_gas_fees else None,
            'native_gas_fee_wei_sum': sum(native_gas_fees) if native_gas_fees else None,
            'accounting_boundary': 'NATIVE_GAS_SEPARATE; NO_DEDUCTION_FROM_TOKEN_RAW; NO_USD_OR_PROFIT_ATTRIBUTED',
        },
        'missing_evidence': [
            'primary deployed ABI/code/address proof absent for emitter 0x8f10b468b06c6fd214b65f87778827f7d113f996',
            'native/税/rebase/余额/内部原生转账/trace 缺证 UNKNOWN',
            'no USD or strategy profit calculation; economic meaning UNKNOWN',
            'registry bindings are candidate pools only; not primary contract verification',
        ],
        'input_verification': input_verification,
    }

    # Write files
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. flows.csv
    csv_file = out_dir / 'flows.csv'
    csv_fields = ['tx_hash', 'block_number', 'role', 'address', 'token_address', 'inbound_raw', 'outbound_raw', 'net_raw']
    with csv_file.open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=csv_fields)
        writer.writeheader()
        writer.writerows(csv_rows)

    # 2. raw3.json
    raw3_file = out_dir / 'raw3.json'
    raw3_file.write_text(json.dumps(chosen_raw3, indent=2, sort_keys=True) + '\n')

    # 3. summary.json
    summary_file = out_dir / 'summary.json'
    summary_file.write_text(json.dumps(summary, indent=2, sort_keys=True) + '\n')

    # 4. stdout.txt
    stdout_file = out_dir / 'stdout.txt'
    stdout_payload = {
        'conclusion': conclusion_str,
        'unique_txs': unique_target_tx_count,
        'target_events': target_events_count,
        'emitter_classifications': dict(emitter_classifications),
        'swap_cooccurrence_tx_count': swap_cooccur_tx_count,
    }
    stdout_file.write_text(json.dumps(stdout_payload, sort_keys=True) + '\n')

    # 5. output_sha256.json
    output_files = [csv_file, raw3_file, summary_file, stdout_file]
    output_sha_file = out_dir / 'output_sha256.json'
    output_sha_file.write_text(
        json.dumps({p.name: sha_file(p) for p in output_files}, indent=2, sort_keys=True) + '\n'
    )

    print(json.dumps(stdout_payload, sort_keys=True))
    return summary


def main():
    parser = argparse.ArgumentParser(description='R045u Exchange flow census.')
    parser.add_argument('--out', default=str(DEFAULT_OUT))
    parser.add_argument('--r045t-dir', default=str(DEFAULT_R045T_DATA))
    parser.add_argument('--r045s-dir', default=str(DEFAULT_R045S_DATA))
    parser.add_argument('--cache', action='append', default=[])
    parser.add_argument('--registry', default=str(DEFAULT_REGISTRY))
    args = parser.parse_args()

    run_census(
        out_dir=args.out,
        r045t_dir=args.r045t_dir,
        r045s_dir=args.r045s_dir,
        caches=args.cache or DEFAULT_CACHES,
        registry_path=args.registry,
    )


if __name__ == '__main__':
    main()
