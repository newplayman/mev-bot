#!/usr/bin/env python3
import argparse, collections, hashlib, json, os, pathlib, resource, sys
from Crypto.Hash import keccak

BASE = pathlib.Path('/data2/c2-nevm-hook-m2-20261016T0455Z/S3')
R2 = BASE / 'r2'
OUT = BASE / 'luna1'
FRESH_ROOT = R2
LEGACY_ROOT = BASE
ANCHOR_S3 = '0x559c385'
EIP_SLOTS = {
    'eip1967_impl': '0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc',
    'eip1967_admin': '0xb53127684a568b3173ae13b9f8a6016e243e63b6e8ee1178d6a717850b5d6103',
    'eip1967_beacon': '0xa3f0ad635547744275e82c50f37e6ee23e80f330bae371286da341450070913f',
}
EXTRA_FILES = {
    'evidence.jsonl', 'legacy_request_ledger.jsonl', 'fresh_request_ledger.jsonl',
    'raw_sha_manifest.jsonl', 'event_crosschecks.jsonl', 'entries.jsonl',
    'universe.json', 'layout_verification.json', 'hook_code_current.json',
    'historical_hook_code_current.json', 'manager_identity.json', 'code_identity.json',
    'layout_semantic_check.json', 'schema_validation.json', 'exit_audit.json',
    'fixtures.json', 'RESULT.json', 'REPORT.md', 'offline_checker_output.json',
    'manifest.json', 'source_index.json'
}


def sha(b):
    return hashlib.sha256(b).hexdigest()


def sha_file(p):
    h = hashlib.sha256()
    with pathlib.Path(p).open('rb') as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def k256(b):
    h = keccak.new(digest_bits=256)
    h.update(b)
    return h.digest()


def jloads(p):
    return json.loads(pathlib.Path(p).read_text())


def jl(p):
    return [json.loads(x) for x in pathlib.Path(p).read_text().splitlines() if x.strip()]


def canonical_req_sha(req_id, method, params):
    raw = json.dumps({'jsonrpc': '2.0', 'id': req_id, 'method': method, 'params': params}, separators=(',', ':')).encode()
    return sha(raw)


def canonical_record_sha(record):
    body = {k: v for k, v in record.items() if k != 'record_sha256'}
    raw = json.dumps(body, sort_keys=True, separators=(',', ':')).encode()
    return sha(raw)


def write_bytes_new(path, data):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('wb') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def write_json_new(path, obj):
    write_bytes_new(path, (json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + '\n').encode())


def write_jsonl_new(path, rows):
    body = ''.join(json.dumps(x, sort_keys=True, separators=(',', ':'), ensure_ascii=False) + '\n' for x in rows)
    write_bytes_new(path, body.encode())


def read_request_groups(path):
    rows = jl(path)
    groups = collections.defaultdict(list)
    for row in rows:
        groups[int(row['seq'])].append(row)
    return rows, groups


def completed_index(groups):
    out = {}
    for seq, rows in groups.items():
        pending = [x for x in rows if x.get('status') == 'PENDING']
        complete = [x for x in rows if x.get('status') == 'COMPLETED']
        errors = [x for x in rows if x.get('status') == 'ERROR']
        if len(pending) != 1 or len(complete) > 1 or errors:
            raise ValueError(f'ledger shape mismatch seq={seq} pending={len(pending)} complete={len(complete)} error={len(errors)}')
        p = pending[0]
        c = complete[0] if complete else None
        if c and (p.get('method') != c.get('method') or p.get('req_sha256') != c.get('req_sha256') or int(p.get('req_id', -1)) != int(c.get('req_id', -2))):
            raise ValueError(f'pending/completed ledger mismatch seq={seq}')
        out[seq] = (p, c)
    return out


def response_payload(root, comp):
    if not comp:
        return None, None, None
    path = pathlib.Path(root) / comp['resp_file']
    raw = path.read_bytes()
    if sha(raw) != comp.get('resp_sha256'):
        raise ValueError(f'response SHA mismatch source={root} seq={comp["seq"]}')
    obj = json.loads(raw)
    if int(obj.get('id', -1)) != int(comp['req_id']):
        raise ValueError(f'JSON-RPC id mismatch seq={comp["seq"]}')
    return raw, obj, path


def old_params_for(e, layout_by_pool):
    field = e['field']
    target = e['target']
    block = e['block_number']
    if field == 'code':
        return 'eth_getCode', [target, block], 'historical_code'
    if field in EIP_SLOTS:
        return 'eth_getStorageAt', [target, EIP_SLOTS[field], block], field
    if field == 'decimals':
        return 'eth_call', [{'to': target, 'data': '0x313ce567'}, block], field
    if field == 'symbol':
        return 'eth_call', [{'to': target, 'data': '0x95d89b41'}, block], field
    if '#' not in field:
        raise ValueError(f'no reconstruction rule for legacy field={field}')
    pool_id, suffix = field.split('#', 1)
    layout = layout_by_pool[pool_id.lower()]
    slot_key, method = {
        'slot0_storage': ('slot0', 'eth_getStorageAt'),
        'slot0_extsload': ('slot0', 'eth_call'),
        'liq_storage': ('liquidity', 'eth_getStorageAt'),
        'liq_extsload': ('liquidity', 'eth_call'),
        'bitmap_storage': ('tickBitmap', 'eth_getStorageAt'),
        'bitmap_extsload': ('tickBitmap', 'eth_call'),
        'tick_storage': ('ticks', 'eth_getStorageAt'),
        'tick_extsload': ('ticks', 'eth_call'),
    }.get(suffix, (None, None))
    if not slot_key:
        raise ValueError(f'unknown legacy layout field={suffix}')
    slot = layout[slot_key].get('slot', layout['base_slot'] if slot_key == "slot0" else None)
    if slot is None:
        raise ValueError(f"missing reconstructed slot for {slot_key}")
    if method == 'eth_getStorageAt':
        params = [target, slot, block]
    else:
        params = [{'to': target, 'data': '0x1e2eaeaf' + slot[2:]}, block]
    return method, params, field


def make_record(source_id, source_root, ledger_path, raw_path, seq, req_id, method, params, tag, target, field, block_tag, block_hash, reqsha, rawsha, raw_result, original=None, output_raw_path=None):
    rec = {
        'schema': 'rh-evidence-record.v2',
        'source_id': source_id,
        'source_root': str(source_root),
        'ledger_path': str(ledger_path),
        'raw_path': str(raw_path),
        'output_raw_path': output_raw_path,
        'record_id': f'{source_id}#{int(seq)}#{field}',
        'seq': int(seq), 'req_id': int(req_id),
        'method': method, 'params': params, 'tag': tag, 'target': target,
        'field': field, 'block_tag': block_tag, 'block_hash': block_hash,
        'req_sha256': reqsha, 'raw_sha256': rawsha, 'raw_result': raw_result,
        'origin': 'legacy_evidence_rewrapped' if original else 'fresh_response_bound',
        'original_record_sha256': original.get('record_sha256') if original else None,
    }
    if original:
        rec['original_evidence'] = original
    rec['record_sha256'] = canonical_record_sha(rec)
    return rec


def update_refs(obj, mapping):
    if isinstance(obj, dict):
        for key, value in list(obj.items()):
            if key == 'evidence_refs' and isinstance(value, dict):
                obj[key] = {k: mapping.get(v, v) for k, v in value.items()}
            elif key == 'evidence_ref' and isinstance(value, str):
                obj[key] = mapping.get(value, value)
            else:
                update_refs(value, mapping)
    elif isinstance(obj, list):
        for item in obj:
            update_refs(item, mapping)


def collect_refs(obj, loc='$'):
    found = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key == 'evidence_refs' and isinstance(value, dict):
                for subkey, ref in value.items():
                    found.append((f'{loc}.evidence_refs.{subkey}', ref))
            elif key == 'evidence_ref' and isinstance(value, str):
                found.append((f'{loc}.evidence_ref', value))
            else:
                found.extend(collect_refs(value, f'{loc}.{key}'))
    elif isinstance(obj, list):
        for i, value in enumerate(obj):
            found.extend(collect_refs(value, f'{loc}[{i}]'))
    return found


def pack_word(v):
    return (int(v) % (1 << 256)).to_bytes(32, 'big')


def pool_id_from_key(key):
    # ABI PoolKey order: currency0, currency1, fee, tickSpacing, hooks.
    vals = [key['currency0'], key['currency1'], key['fee'], key['tickSpacing'], key['hooks']]
    words = []
    for idx, val in enumerate(vals):
        if idx in (0, 1, 4):
            words.append(int(str(val), 16).to_bytes(32, 'big'))
        else:
            words.append(pack_word(int(val)))
    return '0x' + k256(b''.join(words)).hex()


def slot0_decode(raw):
    word = int(raw, 16)
    sqrt = word & ((1 << 160) - 1)
    tick = (word >> 160) & ((1 << 24) - 1)
    if tick & (1 << 23):
        tick -= (1 << 24)
    proto = (word >> 184) & ((1 << 24) - 1)
    lp = (word >> 208) & ((1 << 24) - 1)
    return {'sqrt_price_x96': sqrt, 'tick': tick, 'protocol_fee': proto, 'lp_fee': lp}


def source_file_index():
    src = OUT / 'source'
    candidate = R2 / 'v4_layout_abi.json'
    candidate_dest = src / 'v4_layout_abi.candidate.json'
    if not candidate_dest.exists():
        write_bytes_new(candidate_dest, candidate.read_bytes())
    files = {
        'PoolManager.sol': {
            'path': str(src / 'PoolManager.sol'),
            'local_source_path': '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/RH_HOOKS_V4_PLAN_20261003_files/v4src/PoolManager.sol',
            'sha256': sha_file(src / 'PoolManager.sol'),
            'source_identity_scope': 'parent-pinned PoolManager source; source package incomplete; runtime rebuild linkage UNKNOWN',
            'locations': {'contract': 80, '_pools_mapping': 93}
        },
        'StateLibrary.sol': {
            'path': str(src / 'StateLibrary.sol'),
            'local_source_path': '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006_verified_sources/0x06a889870c8f83640d6816319f72e2aa579b6080/lib/v4-core/src/libraries/StateLibrary.sol',
            'sha256': sha_file(src / 'StateLibrary.sol'),
            'duplicate_local_copy_sha256': 'eebdbc1b6e431072ce5521b9e1b603d43831e3b6e062743e6665e070d5cf8a1a',
            'source_identity_scope': 'verified hook-project library snapshots; not proven linked into this PoolManager runtime',
            'locations': {'tick_offset': [21, 25], 'slot0_decode': [40, 63], 'tick_gross_decode': [108, 120], 'bitmap_slot': [201, 215], 'ticks_slot': [328, 337]}
        },
        'TickMath.sol': {
            'path': str(src / 'TickMath.sol'),
            'local_source_path': '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006_verified_sources/0x4e3468951d49f2eea976ed0d6e75ffcb44a9a544/lib/v4-periphery/lib/v4-core/src/libraries/TickMath.sol',
            'sha256': sha_file(src / 'TickMath.sol'),
            'duplicate_local_copy_sha256': '272d4f6d3ff9ae33596ebcdb84a71a3c2d4542ae8fb5c88ddf1aca8043f5d06b',
            'source_identity_scope': 'verified project library snapshot; integer boundary implementation cross-check only',
            'locations': {'tick_constants': [20, 33], 'getSqrtPriceAtTick': [57, 113], 'getTickAtSqrtPrice': [121, 165]}
        },
        'tickmath.py': {
            'path': str(src / 'tickmath.py'),
            'local_source_path': '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/tools/shadow/amm_math/tickmath.py',
            'sha256': sha_file(src / 'tickmath.py'),
            'source_identity_scope': 'local exact-integer Python TickMath implementation used by offline checker',
            'locations': {'get_sqrt_ratio_at_tick': [32, 62], 'get_tick_at_sqrt_ratio': [77, 126]}
        },
        'rh-pool-universe.v1.schema.json': {
            'path': str(src / 'rh-pool-universe.v1.schema.json'),
            'local_source_path': '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t358-universe-r2-intake-20261016T042432Z/SCHEMA.json',
            'sha256': sha_file(src / 'rh-pool-universe.v1.schema.json'),
            'source_identity_scope': 'local JSON Schema v1 intake artifact, applied offline'
        },
        'v4_layout_abi.candidate.json': {
            'path': str(candidate_dest), 'sha256': sha_file(candidate_dest),
            'source_path': str(candidate), 'source_identity_scope': 'hand-authored candidate description; not compiler storage-layout output'
        }
    }
    return {
        'files': files,
        'missing_or_unlinked': [
            {'item': 'Pool.State source (Pool.sol)', 'status': 'UNKNOWN_NOT_PRESENT_IN_SCANNED_LOCAL_SOURCE_SET', 'effect': 'cannot bind struct field order to exact deployed source'},
            {'item': 'Slot0 type source', 'status': 'UNKNOWN_NOT_PRESENT_IN_SCANNED_LOCAL_SOURCE_SET', 'effect': 'packed representation cross-check uses StateLibrary decoder, not linked PM source'},
            {'item': 'StateLibrary to PoolManager compiler source closure', 'status': 'UNKNOWN', 'effect': 'local StateLibrary copies are identical but compiler input/path/runtime linkage absent'},
            {'item': 'PoolManager exact compiler settings to runtime hash', 'status': 'UNKNOWN_EXACT_SETTINGS_GAP', 'effect': 'no compiler output is claimed from hand-authored candidate JSON'}
        ],
        'pool_manager_runtime_at_current_head': 'NOT_READ_IN_THIS_32_RESPONSE_SET',
        'schema_consumer_search': {'scope': 'ART/**/*.{py,rs,json,toml}', 'dedicated_rh_pool_universe_consumer_validator': False, 'schema_artifact_found': True}
    }


def validate_refs(evidence_rows, named_objects):
    by_hash = collections.defaultdict(list)
    source_seq = collections.Counter()
    record_ids = collections.Counter()
    for row in evidence_rows:
        if row.get('record_sha256') != canonical_record_sha(row):
            raise ValueError(f'normalized evidence record SHA mismatch {row.get("record_id")}')
        by_hash[row['record_sha256']].append(row)
        source_seq[(row['source_id'], int(row['seq']))] += 1
        record_ids[row['record_id']] += 1
    if any(len(v) != 1 for v in by_hash.values()):
        raise ValueError('duplicate record_sha256')
    if any(v != 1 for v in source_seq.values()):
        raise ValueError('duplicate source_id+seq namespace')
    if any(v != 1 for v in record_ids.values()):
        raise ValueError('duplicate record_id')
    refs = []
    for name, obj in named_objects.items():
        refs.extend((name + ':' + loc, ref) for loc, ref in collect_refs(obj))
    unresolved = [(loc, ref) for loc, ref in refs if not isinstance(ref, str) or len(by_hash.get(ref, [])) != 1]
    if unresolved:
        raise ValueError(f'unresolved evidence refs {unresolved[:5]} count={len(unresolved)}')
    return {'reference_occurrences': len(refs), 'unique_reference_hashes': len(set(ref for _, ref in refs)), 'resolved_reference_occurrences': len(refs), 'unresolved_reference_occurrences': len(unresolved), 'unique_source_seq': len(source_seq)}


def fixture_checks():
    def pseudo(source, seq, raw_sha):
        rec = {'source_id': source, 'seq': seq, 'record_id': f'{source}#{seq}#fixture', 'raw_sha256': raw_sha}
        rec['record_sha256'] = canonical_record_sha(rec)
        return rec
    old = pseudo('S3', 33, 'a' * 64)
    new = pseudo('S3/r2', 33, 'b' * 64)
    if old['raw_sha256'] == new['raw_sha256'] or old['record_sha256'] == new['record_sha256']:
        raise ValueError('collision fixture did not distinguish old/new raw')
    validate_refs([old, new], {'same_seq_fixture': {'evidence_refs': {'old': old['record_sha256'], 'new': new['record_sha256']}}})
    namespace_collision_rejected = False
    try:
        validate_refs([pseudo('unqualified', 33, 'a' * 64), pseudo('unqualified', 33, 'b' * 64)], {})
    except ValueError:
        namespace_collision_rejected = True
    missing_ref_rejected = False
    try:
        validate_refs([old], {'missing_ref_fixture': {'evidence_refs': {'missing': 'f' * 64}}})
    except ValueError:
        missing_ref_rejected = True
    if not namespace_collision_rejected or not missing_ref_rejected:
        raise ValueError('fail-closed fixture did not reject collision/missing reference')
    return {
        'fixture_type': 'synthetic_metadata_only_no_rpc_payloads',
        'same_seq_different_source_raw_sha': {'seq': int(old['seq']), 'old_source': old['source_id'], 'old_raw_sha256': old['raw_sha256'], 'new_source': new['source_id'], 'new_raw_sha256': new['raw_sha256'], 'namespaced_refs_resolve': True},
        'unqualified_source_seq_collision': {'expected': 'REJECT', 'observed_reject': namespace_collision_rejected},
        'missing_ref': {'expected': 'REJECT', 'observed_reject': missing_ref_rejected},
        'no_fixture_files_deleted': True
    }


def build_package():
    if OUT.exists():
        unexpected = [p.name for p in OUT.iterdir() if p.name not in {'source', 'offline_checker.py', 'raw'} | EXTRA_FILES]
        if unexpected:
            raise FileExistsError(f'luna1 contains unrecognized outputs; refusing to touch: {unexpected}')
    # Verify copied/pinned sources before output generation.
    src_index = source_file_index()
    src_dir = OUT / 'source'
    schema_path = src_dir / 'rh-pool-universe.v1.schema.json'
    if not schema_path.exists():
        raise FileNotFoundError(schema_path)
    candidate = R2 / 'v4_layout_abi.json'
    candidate_copy = src_dir / 'v4_layout_abi.candidate.json'
    if candidate_copy.exists() and sha_file(candidate_copy) != sha_file(candidate):
        raise ValueError('candidate ABI source copy mismatch')

    legacy_evidence = jl(LEGACY_ROOT / 'evidence.jsonl')
    legacy_rows, legacy_groups = read_request_groups(LEGACY_ROOT / 'requests.jsonl')
    legacy_idx = completed_index(legacy_groups)
    fresh_rows, fresh_groups = read_request_groups(R2 / 'requests.jsonl')
    fresh_idx = completed_index(fresh_groups)
    old_layout = jloads(R2 / 'layout_verification.json')
    layout_by_pool = {x['pool_id'].lower(): x for x in old_layout}
    old_universe = jloads(R2 / 'universe.json')
    current_hook_raw = jloads(R2 / 'hook_code_current.json')
    old_hook_raw = jloads(LEGACY_ROOT / 'hook_code_current.json')
    old_health = jloads(R2 / 'health_state.json')
    r2_manifest = jloads(R2 / 'manifest.json')
    r2_result = jloads(R2 / 'RESULT.json')
    root_manifest = jloads(LEGACY_ROOT / 'manifest.json')

    # Full legacy 166-response raw SHA audit; no old response bytes are copied.
    old_raw_manifest = []
    for seq in sorted(legacy_idx):
        pend, comp = legacy_idx[seq]
        if not comp:
            raise ValueError(f'legacy raw ledger missing completion seq={seq}')
        raw, obj, rawpath = response_payload(LEGACY_ROOT, comp)
        if pend['req_sha256'] != comp['req_sha256']:
            raise ValueError(f'legacy request hash transition mismatch seq={seq}')
        old_raw_manifest.append({'source_id': 'S3', 'source_root': str(LEGACY_ROOT), 'ledger_path': 'requests.jsonl', 'seq': int(seq), 'method': comp['method'], 'req_sha256': comp['req_sha256'], 'raw_path': comp['resp_file'], 'raw_sha256': sha(raw), 'status': comp['status'], 'response_id': int(obj['id'])})

    # Fresh requests: 32 exact PENDING/COMPLETED pairs, plus one PENDING-only UNKNOWN.
    fresh_ledger = []
    fresh_payloads = {}
    for seq in sorted(fresh_idx):
        pend, comp = fresh_idx[seq]
        params = pend.get('params')
        if params is None:
            raise ValueError(f'fresh PENDING row missing params seq={seq}')
        calc_req_sha = canonical_req_sha(int(pend['req_id']), pend['method'], params)
        if calc_req_sha != pend['req_sha256']:
            raise ValueError(f'fresh canonical request SHA mismatch seq={seq}')
        if comp:
            raw, obj, rawpath = response_payload(R2, comp)
            if comp['resp_file'] != f'resp/{int(seq):06d}.json':
                raise ValueError(f'fresh response path mismatch seq={seq}')
            fresh_payloads[int(seq)] = (raw, obj, rawpath)
            status = comp['status']
            raw_sha = sha(raw)
            output_raw = f'raw/fresh/{int(seq):06d}.json'
        else:
            status = 'UNKNOWN'
            raw_sha = None
            output_raw = None
        target = None
        if params:
            first = params[0]
            target = first if isinstance(first, str) and first.startswith('0x') and len(first) == 42 else (first.get('to') if isinstance(first, dict) else None)
        if pend['method'] == 'eth_getCode':
            tag = 'hook_code'
        elif pend['method'] == 'eth_getStorageAt':
            slot = str(params[1]).lower()
            tag = next((k for k, v in EIP_SLOTS.items() if v.lower() == slot), 'storage_read')
        else:
            tag = 'health:' + pend['method'] if pend.get('is_health') else pend['method']
        entry = {
            'source_id': 'S3/r2', 'source_root': str(R2), 'ledger_path': 'requests.jsonl',
            'seq': int(seq), 'req_id': int(pend['req_id']), 'method': pend['method'],
            'params': params, 'tag': tag, 'target': target, 'utc': pend['utc'],
            'req_sha256': pend['req_sha256'], 'original_status': pend['status'],
            'status': status, 'is_health': bool(pend.get('is_health', False)),
            'raw_path': comp['resp_file'] if comp else None, 'raw_sha256': raw_sha,
            'output_raw_path': output_raw, 'block_tag': params[-1] if params and isinstance(params[-1], str) and params[-1].startswith('0x') else None
        }
        if not comp:
            entry['closure'] = 'UNKNOWN'
            entry['closure_reason'] = old_health.get('reason')
        fresh_ledger.append(entry)
    fresh_completed = [x for x in fresh_ledger if x['status'] == 'COMPLETED']
    fresh_unknown = [x for x in fresh_ledger if x['status'] == 'UNKNOWN']
    if len(fresh_completed) != 32 or len(fresh_unknown) != 1:
        raise ValueError(f'fresh ledger counts unexpected completed={len(fresh_completed)} unknown={len(fresh_unknown)}')

    head = r2_result['current_head']
    head_tag = head['tag']
    # Fresh latest header binding: seq 8 was the latest header response in the anchor group.
    head_rows = [x for x in fresh_ledger if x['method'] == 'eth_getBlockByNumber' and x['params'] == ['latest', False] and x['seq'] <= 8]
    if not head_rows:
        raise ValueError('fresh snapshot header request missing')
    header_seq = max(x['seq'] for x in head_rows)
    header = fresh_payloads[header_seq][1]['result']
    if int(header['number'], 16) != int(head['number']) or header['hash'].lower() != head['hash'].lower() or hex(int(header['number'], 16)).lower() != head_tag.lower():
        raise ValueError('fresh current head does not bind to persisted header response')

    # Rebuild the 71 historical evidence rows from original evidence + exact request SHA reconstruction.
    old_records = []
    old_ref_map = {}
    old_request_ledger = []
    old_seen_seq = set()
    for e in legacy_evidence:
        if e.get('record_sha256') != canonical_record_sha(e):
            raise ValueError(f'legacy original evidence record SHA mismatch seq={e.get("seq")}')
        seq = int(e['seq'])
        if seq in old_seen_seq:
            raise ValueError(f'multiple historical evidence rows share source+seq S3/{seq}')
        old_seen_seq.add(seq)
        pend, comp = legacy_idx[seq]
        if not comp:
            raise ValueError(f'legacy evidence references pending-only seq={seq}')
        method, params, tag = old_params_for(e, layout_by_pool)
        if method != comp['method']:
            raise ValueError(f'legacy inferred method mismatch seq={seq} field={e["field"]} inferred={method} ledger={comp["method"]}')
        calc = canonical_req_sha(int(comp['req_id']), method, params)
        if calc != comp['req_sha256'] or calc != e['req_sha256']:
            raise ValueError(f'legacy inferred method/params fail original request hash seq={seq} field={e["field"]}')
        raw, obj, rawpath = response_payload(LEGACY_ROOT, comp)
        if sha(raw) != e['resp_sha256'] or comp['resp_sha256'] != e['resp_sha256']:
            raise ValueError(f'legacy evidence raw SHA mismatch seq={seq}')
        if obj.get('result') != e.get('raw_result') or obj.get('error') != e.get('error'):
            raise ValueError(f'legacy field decode/raw binding mismatch seq={seq}')
        target = e.get('target')
        block_hash = None
        if e.get('block_number') == ANCHOR_S3:
            block_hash = None  # No persisted hash/header bound to the historical anchor in this package.
        rec = make_record('S3', LEGACY_ROOT, 'requests.jsonl', e['resp_file'], seq, int(comp['req_id']), method, params, tag, target, e['field'], e['block_number'], block_hash, calc, sha(raw), e.get('raw_result'), original=e)
        old_records.append(rec)
        old_ref_map[e['record_sha256']] = rec['record_sha256']
        old_request_ledger.append({
            'source_id': 'S3', 'source_root': str(LEGACY_ROOT), 'ledger_path': 'requests.jsonl',
            'seq': seq, 'req_id': int(comp['req_id']), 'method': method, 'params': params,
            'tag': tag, 'target': target, 'block_tag': e['block_number'],
            'req_sha256': calc, 'raw_path': e['resp_file'], 'raw_sha256': sha(raw),
            'parameter_origin': 'reconstructed from original evidence field plus archived slot/query context; exact canonical req_sha256 matched',
            'response_status': comp['status']
        })
    if len(old_records) != 71:
        raise ValueError(f'legacy evidence count mismatch observed={len(old_records)}')

    # Fresh 20 current hook code/proxy-slot evidence records, bound to original current responses.
    current_refs = {}
    fresh_records = []
    current_code_raw = {}
    hooks = list(current_hook_raw.keys())
    for hook in hooks:
        hkey = hook.lower()
        refs = {}
        requests = []
        for entry in fresh_completed:
            params = entry['params']
            if entry['target'] and entry['target'].lower() == hkey and entry['method'] in ('eth_getCode', 'eth_getStorageAt'):
                if entry['method'] == 'eth_getCode':
                    field = 'code'
                else:
                    slot = str(params[1]).lower()
                    field = next((k for k, v in EIP_SLOTS.items() if v.lower() == slot), None)
                if field:
                    requests.append((entry, field))
        if len(requests) != 4 or {f for _, f in requests} != {'code', 'eip1967_impl', 'eip1967_admin', 'eip1967_beacon'}:
            raise ValueError(f'fresh hook evidence set incomplete for {hook}')
        for entry, field in requests:
            seq = int(entry['seq'])
            payload = fresh_payloads[seq][1]
            result = payload.get('result')
            rec = make_record('S3/r2', R2, 'requests.jsonl', entry['raw_path'], seq, entry['req_id'], entry['method'], entry['params'], field, entry['target'], field, head_tag, head['hash'], entry['req_sha256'], entry['raw_sha256'], result, original=None, output_raw_path=entry['output_raw_path'])
            fresh_records.append(rec)
            refs[field] = rec['record_sha256']
            if field == 'code':
                current_code_raw[hook] = {'seq': seq, 'result': result, 'req_sha256': entry['req_sha256'], 'raw_sha256': entry['raw_sha256']}
        current_refs[hook] = refs

    # Update current code refs from 20 fresh records; preserve historical S3 code snapshot under an explicit name.
    current_hook = json.loads(json.dumps(current_hook_raw))
    for hook in hooks:
        current_hook[hook]['evidence_refs'] = current_refs[hook]
        current_hook[hook]['snapshot_source_id'] = 'S3/r2'
        current_hook[hook]['snapshot_anchor_tag'] = head_tag
        current_hook[hook]['snapshot_anchor_hash'] = head['hash']
        current_hook[hook]['snapshot_anchor_utc'] = head['utc']
    historical_hook = json.loads(json.dumps(old_hook_raw))
    update_refs(historical_hook, old_ref_map)

    universe = json.loads(json.dumps(old_universe))
    update_refs(universe, old_ref_map)
    universe['code_snapshot'] = {'source_id': 'S3/r2', 'tag': head_tag, 'number': int(head['number']), 'hash': head['hash'], 'utc': head['utc'], 'scope': 'five hook eth_getCode and three EIP-1967 slot reads each'}
    universe['anchor_scope_note'] = 'anchor_block remains historical layout anchor; new code snapshot is separately represented above.'
    layout_out = json.loads(json.dumps(old_layout))
    update_refs(layout_out, old_ref_map)
    layout_checks = []
    sys.path.insert(0, str(src_dir))
    from tickmath import get_sqrt_ratio_at_tick, get_tick_at_sqrt_ratio
    for item in layout_out:
        key = next(p['pool_key'] for p in universe['excluded_pools'] if p['pool_id'].lower() == item['pool_id'].lower())
        pool_id_calc = pool_id_from_key(key)
        if pool_id_calc.lower() != item['pool_id'].lower():
            raise ValueError(f'PoolKey PoolId mismatch {item["pool_id"]} computed={pool_id_calc}')
        base = int(item['base_slot'], 16)
        base_calc = '0x' + k256(bytes.fromhex(item['pool_id'][2:]) + pack_word(6)).hex()
        if base_calc.lower() != item['base_slot'].lower():
            raise ValueError(f'pool base slot mismatch {item["pool_id"]}')
        slot0 = item['slot0']
        decoded = slot0_decode(slot0['storage_raw'])
        if decoded != slot0['decoded']:
            raise ValueError(f'slot0 raw decode mismatch {item["pool_id"]}')
        sqrt = int(decoded['sqrt_price_x96'])
        stored_tick = int(decoded['tick'])
        tick_math = int(get_tick_at_sqrt_ratio(sqrt))
        lower = int(get_sqrt_ratio_at_tick(stored_tick))
        upper = int(get_sqrt_ratio_at_tick(stored_tick + 1))
        if tick_math != stored_tick or not (lower <= sqrt < upper):
            raise ValueError(f'integer TickMath boundary mismatch pool={item["pool_id"]} stored={stored_tick} math={tick_math}')
        spacing = int(key['tickSpacing'])
        compressed = stored_tick // spacing
        expected_word = compressed >> 8
        expected_bit = compressed & 255
        bitmap = item['tickBitmap']
        bitmap_word = int(bitmap['word_uint256'], 16)
        if expected_word != int(bitmap['word_position']) or expected_bit != int(bitmap['bit_position']):
            raise ValueError(f'bitmap current tick coordinate mismatch pool={item["pool_id"]}')
        current_tick_bit_set = bool((bitmap_word >> expected_bit) & 1)
        sample_tick = int(item['ticks']['probed_tick'])
        sample_gross = int(item['ticks']['decoded']['liquidityGross'])
        sample_compressed = sample_tick // spacing
        sample_word = sample_compressed >> 8
        sample_bit = sample_compressed & 255
        sample_bit_set = bool((bitmap_word >> sample_bit) & 1)
        if sample_word != int(bitmap['word_position']) or sample_tick % spacing != 0:
            raise ValueError(f'probed tick bitmap coordinate mismatch pool={item["pool_id"]}')
        if sample_gross > 0 and not sample_bit_set:
            raise ValueError(f'nonzero tick liquidity without bitmap bit pool={item["pool_id"]}')
        if sample_gross == 0 and sample_bit_set:
            raise ValueError(f'zero tick sample unexpectedly has bitmap bit pool={item["pool_id"]}')
        tick_word = int(item['ticks']['storage_raw'], 16)
        raw_gross = tick_word & ((1 << 128) - 1)
        raw_net = (tick_word >> 128) & ((1 << 128) - 1)
        if raw_net & (1 << 127):
            raw_net -= (1 << 128)
        if raw_gross != sample_gross or raw_net != int(item['ticks']['decoded']['liquidityNet']):
            raise ValueError(f'tick liquidity raw-word decode mismatch pool={item["pool_id"]}')
        tick_map_slot = '0x' + k256(pack_word(sample_tick) + pack_word(base + 4)).hex()
        bitmap_map_slot = '0x' + k256(pack_word(int(bitmap['word_position'])) + pack_word(base + 5)).hex()
        if tick_map_slot.lower() != item['ticks']['slot'].lower() or bitmap_map_slot.lower() != bitmap['slot'].lower():
            raise ValueError(f'mapping storage slot derivation mismatch pool={item["pool_id"]}')
        check = {
            'pool_id': item['pool_id'], 'pool_key_keccak_matches': True,
            'base_slot_from_mapping_slot_6_matches': True,
            'slot0_raw_decodes_to_integer_fields': True,
            'stored_tick': stored_tick, 'tickmath_inverse_result': tick_math,
            'sqrt_price_x96': sqrt, 'tick_lower_sqrt_x96': lower, 'tick_upper_sqrt_x96': upper,
            'slot0_tick_within_exact_integer_boundary': True,
            'bitmap_word_position': expected_word, 'bitmap_bit_position_at_slot0': expected_bit,
            'slot0_tick_bit_set': current_tick_bit_set,
            'probed_tick': sample_tick, 'probed_tick_bitmap_bit': sample_bit,
            'probed_tick_bit_set': sample_bit_set, 'liquidity_gross': sample_gross,
            'tick_storage_gross_matches_raw_low_128': True,
            'tick_mapping_slot_matches_candidate': True,
            'bitmap_mapping_slot_matches_candidate': True,
            'source_semantic_status': 'PARTIAL_SOURCE_LINKAGE_UNKNOWN'
        }
        item['offline_semantic_check'] = check
        layout_checks.append(check)

    nonzero_samples = sum(1 for x in layout_checks if int(x['liquidity_gross']) > 0)
    zero_samples = sum(1 for x in layout_checks if int(x['liquidity_gross']) == 0)
    if nonzero_samples != 3 or zero_samples != 2:
        raise ValueError(f'layout sample counts differ from source: nonzero={nonzero_samples} zero={zero_samples}')

    # Keep rh-pool-universe.v1 shape, add compatible exclusion reason and explicit partial proof scope.
    for pool in universe['excluded_pools']:
        pool['layout_verified'] = False
        pool['semantic_consistency'] = False
        pool['production_eligible'] = False
        pool['reason'] = 'hook_nonzero'
        pool['details'] = 'V4 pool uses nonzero hook; state layout semantics remain PARTIAL with source/runtime linkage UNKNOWN.'
        pool['layout_semantic_status'] = 'PARTIAL'
        pool['layout_semantic_check_ref'] = next(x['pool_id'] for x in layout_checks if x['pool_id'].lower() == pool['pool_id'].lower())
    universe['proof_status'] = {'layout': 'PARTIAL', 'semantic_consistency': 'PARTIAL', 'state_view': 'UNKNOWN_NO_DEPLOYED_CONTRACT_RECORD', 'production_eligible': False}

    # Validate each PoolKey against a retained original S1 Hook event row; copy only selected event records.
    event_path = BASE.parent / 'S1' / 'hook_events.jsonl'
    if not event_path.exists():
        event_path = pathlib.Path('/data2/c2-nevm-hook-m2-20261016T0455Z/S1/hook_events.jsonl')
    event_file_sha = sha_file(event_path)
    event_rows = []
    with event_path.open() as f:
        for line_no, line in enumerate(f, 1):
            event = json.loads(line)
            if isinstance(event.get('pool_key'), list):
                event_rows.append((line_no, line.rstrip('\n'), event))
    event_checks = []
    for pool in universe['excluded_pools']:
        k = pool['pool_key']
        expected = [k['currency0'], k['currency1'], k['fee'], k['tickSpacing'], k['hooks']]
        matches = [(n, line, ev) for n, line, ev in event_rows if [str(x).lower() for x in ev['pool_key']] == [str(x).lower() for x in expected]]
        if not matches:
            raise ValueError(f'no archived S1 log-derived PoolKey match for {pool["pool_id"]}')
        n, line, ev = matches[0]
        rec = {
            'source_file': str(event_path), 'source_file_sha256': event_file_sha,
            'source_line': n, 'source_line_sha256': sha(line.encode()),
            'source_root': ev.get('source_root'), 'seq_receipt': ev.get('seq_receipt'), 'seq_trace': ev.get('seq_trace'),
            'tx': ev.get('tx'), 'hook': ev.get('hook'), 'pool_key': ev.get('pool_key'),
            'pool_id_from_universe': pool['pool_id'], 'pool_id_recomputed_from_pool_key': pool_id_from_key(k),
            'pool_key_match': True, 'pool_id_match': pool_id_from_key(k).lower() == pool['pool_id'].lower(),
            'raw_receipt_trace_payload_independently_reopened': False
        }
        if not rec['pool_id_match'] or not pathlib.Path(str(rec['source_root'])).exists():
            raise ValueError(f'S1 PoolKey event cross-check failed pool={pool["pool_id"]}')
        event_checks.append(rec)

    # Current runtime identity from the 20 directly read hook-code/proxy-slot references.
    code_identities = []
    for hook in hooks:
        rawhex = current_code_raw[hook]['result']
        code = bytes.fromhex(rawhex[2:])
        old_identity = old_hook_raw.get(hook, {})
        keccak_hash = '0x' + k256(code).hex()
        sha_code = sha(code)
        stored = current_hook_raw[hook]
        if keccak_hash.lower() != stored['keccak_codehash'].lower() or sha_code != stored['sha256_codehash'] or len(code) != int(stored['code_size_bytes']):
            raise ValueError(f'current code identity mismatch hook={hook}')
        old_keccak = old_identity.get('keccak_codehash')
        code_identities.append({
            'hook': hook, 'source_id': 'S3/r2', 'anchor_tag': head_tag,
            'anchor_number': int(head['number']), 'anchor_hash': head['hash'], 'anchor_utc': head['utc'],
            'code_response_seq': int(current_code_raw[hook]['seq']),
            'code_response_raw_sha256': current_code_raw[hook]['raw_sha256'],
            'code_keccak256': keccak_hash, 'code_sha256': sha_code, 'code_size_bytes': len(code),
            'previous_s3_snapshot': {'tag': old_identity.get('anchor_block'), 'code_keccak256': old_keccak, 'code_sha256': old_identity.get('sha256_codehash'), 'same_keccak': bool(old_keccak and old_keccak.lower() == keccak_hash.lower())},
            'm1_historical_runtime_identity': 'UNKNOWN_NOT_PRESENT_IN_M1_HOOK_SUMMARY',
            'm1_source_summary_sha256': None
        })
    m1_summary_path = pathlib.Path('/data2/c2-nevm-hook-m1-20261015T191900Z/r2/hook_summary.json')
    m1_sha = sha_file(m1_summary_path) if m1_summary_path.exists() else None
    if m1_summary_path.exists():
        m1 = jloads(m1_summary_path)
        identity_tokens = ('code_hash', 'codehash', 'runtime_hash', 'bytecode_sha256')
        serialized_m1 = json.dumps(m1, sort_keys=True).lower()
        has_m1_identity = any(token in serialized_m1 for token in identity_tokens)
        for ci in code_identities:
            ci['m1_source_summary_sha256'] = m1_sha
            ci['m1_historical_runtime_identity_present'] = has_m1_identity
    else:
        for ci in code_identities:
            ci['m1_historical_runtime_identity_present'] = False

    # Request-bound new evidence list; references retain plain SHA256 string shape for v1 readers.
    for pool in universe['excluded_pools']:
        pool['layout_semantic_status'] = 'PARTIAL'
    legacy_hook = historical_hook
    manager = universe['pool_manager']
    manager_addr = manager.get('address') if isinstance(manager, dict) else None
    manager_old = next((e for e in legacy_evidence if e.get('field') == 'code' and str(e.get('target', '')).lower() == str(manager_addr).lower()), None)
    if not manager_old:
        raise ValueError('historical PoolManager bytecode evidence missing')
    manager_identity = {'address': manager_addr, 'historical_anchor_tag': ANCHOR_S3, 'historical_code_hash': manager.get('code_hash') if isinstance(manager, dict) else None, 'evidence_ref': old_ref_map[manager_old['record_sha256']], 'code_identity_scope': 'historical S3 anchor only; not read in the 32 fresh hook-code responses'}

    # Ref maps and entries are rebuilt only after every record has verified.
    pool_by_id = {p['pool_id'].lower(): p for p in universe['excluded_pools']}
    entries = []
    code_by_hook = {k.lower(): v for k, v in current_hook.items()}
    for pool in universe['excluded_pools']:
        k = pool['pool_key']
        ci = next(x for x in code_identities if x['hook'].lower() == str(k['hooks']).lower())
        entries.append({'pool_id': pool['pool_id'], 'pool_key': k, 'manager': pool['address'], 'hook': k['hooks'], 'tick_spacing': int(k['tickSpacing']), 'production_eligible': False, 'layout_semantic_status': 'PARTIAL', 'evidence_refs': pool['evidence_refs'], 'current_code_evidence_refs': code_by_hook[str(k['hooks']).lower()]['evidence_refs'], 'current_code_identity': {'keccak256': ci['code_keccak256'], 'sha256': ci['code_sha256'], 'source_id': ci['source_id'], 'anchor_tag': ci['anchor_tag']}})

    evidence_records = old_records + fresh_records
    ref_objects = {'universe': universe, 'layout_verification': layout_out, 'hook_code_current': current_hook, 'historical_hook_code_current': legacy_hook, 'manager_identity': manager_identity, 'entries': entries}
    ref_summary = validate_refs(evidence_records, ref_objects)
    # Assert fresh refs resolve to the new request namespace and old refs resolve to the original root.
    ev_by_sha = {x['record_sha256']: x for x in evidence_records}
    for obj_name in ('universe', 'layout_verification', 'historical_hook_code_current', 'manager_identity'):
        for _, ref in collect_refs(ref_objects[obj_name]):
            if ev_by_sha[ref]['source_id'] != 'S3':
                raise ValueError(f'historical reference incorrectly resolved to non-S3 source in {obj_name}')
    for _, ref in collect_refs(current_hook):
        if ev_by_sha[ref]['source_id'] != 'S3/r2':
            raise ValueError('current hook code reference incorrectly resolves to legacy source')

    # Confirm every referenced record binds exact source request, response SHA, and decoded result.
    if len(old_request_ledger) != len(old_records):
        raise ValueError('legacy request ledger/evidence count mismatch')
    new_ref_count = sum(1 for x in fresh_records if x['source_id'] == 'S3/r2')
    if new_ref_count != 20:
        raise ValueError(f'current evidence ref count unexpected {new_ref_count}')

    # Capture the seq 33 collision/termination without treating the stale response as fresh.
    unknown = fresh_unknown[0]
    stale = R2 / 'resp' / '000033.json'
    prior = LEGACY_ROOT / 'resp' / '000033.json'
    st_new, st_old = stale.stat(), prior.stat()
    collision = {
        'fresh_request': unknown, 'fresh_status': 'UNKNOWN',
        'r2_resp_000033_sha256': sha_file(stale), 'legacy_resp_000033_sha256': sha_file(prior),
        'r2_resp_000033_size': st_new.st_size, 'legacy_resp_000033_size': st_old.st_size,
        'r2_resp_000033_mtime_ns': st_new.st_mtime_ns, 'legacy_resp_000033_mtime_ns': st_old.st_mtime_ns,
        'samefile': os.path.samefile(stale, prior),
        'stale_raw_bound_to_fresh_request': False,
        'reason': old_health.get('reason'),
        'health_state': old_health.get('status'),
        'health_state_last_outcome': old_health.get('last_health_group', {}).get('outcome'),
        'old_seq_33_method': legacy_idx[33][1]['method'],
        'old_seq_33_req_sha256': legacy_idx[33][1]['req_sha256'],
        'old_seq_33_raw_sha256': legacy_idx[33][1]['resp_sha256'],
        'fresh_seq_33_req_sha256': unknown['req_sha256'],
        'fresh_seq_33_method': unknown['method'],
        'fresh_seq_33_response_status': 'PENDING_ONLY'
    }
    rpc_src = R2 / 'rpc_client.py'
    rpc_lines = rpc_src.read_text().splitlines()
    excl_line = next((i for i, line in enumerate(rpc_lines, 1) if 'O_EXCL' in line and 'os.open' in line), None)
    run_src = R2 / 'run_collector_r2.py'
    exit_audit = {
        'health_state_path': str(R2 / 'health_state.json'), 'health_state_sha256': sha_file(R2 / 'health_state.json'),
        'request_ledger_path': str(R2 / 'requests.jsonl'), 'request_ledger_sha256': sha_file(R2 / 'requests.jsonl'),
        'rpc_client_path': str(rpc_src), 'rpc_client_sha256': sha_file(rpc_src),
        'exclusive_create_source_line': excl_line,
        'run_collector_r2_sha256': sha_file(run_src),
        'cause': 'fresh seq33 response persistence failed closed because the pre-existing same-number raw file already occupied the exclusive-create path',
        'network_replay_performed': False, 'business_operation_continued': False,
        'side_effect_class': 'eth_syncing read only; no chain-state mutation'
    }

    # Rebuild required v1 metrics only from this five-candidate R2 universe; keep missing K1 series explicit UNKNOWN.
    metric = universe.setdefault('metrics', {})
    candidate_total = int(metric.get('top5_candidate_pools', len(universe.get('supported_pools', [])) + len(universe.get('excluded_pools', []))))
    supported = universe.get('supported_pools', [])
    excluded = universe.get('excluded_pools', [])
    metric.update({
        'total_candidates': candidate_total,
        'total_supported_pools': len(supported),
        'v4_supported_count': sum(1 for x in supported if str(x.get('version', '')).lower() == 'v4'),
        'v3_supported_count': sum(1 for x in supported if str(x.get('version', '')).lower() == 'v3'),
        'v2_supported_count': sum(1 for x in supported if str(x.get('version', '')).lower() == 'v2'),
        'excluded_count': len(excluded),
        'excluded_by_reason': dict(sorted(collections.Counter(str(x.get('reason', 'UNKNOWN')) for x in excluded).items())),
        'k1_exec_events_7d': metric.get('k1_exec_events_7d', {'status': 'UNKNOWN_NOT_IN_S3_R2_SCOPE'}),
        'scope': 'S3_R2_TOP5_CANDIDATE_SUBSET'
    })

    # Schema validation using the retained local Draft 2020-12 schema when library is available.
    schema = jloads(schema_path)
    schema_result = {'schema_path': str(schema_path), 'schema_sha256': sha_file(schema_path), 'schema_version': schema.get('version'), 'validator_library': None, 'status': None, 'errors': [], 'scope': 'JSON Schema structural validation; not an engine runtime dry-run'}
    try:
        import jsonschema
        schema_result['validator_library'] = getattr(jsonschema, '__version__', 'installed')
        errors = sorted(jsonschema.Draft202012Validator(schema).iter_errors(universe), key=lambda e: list(e.absolute_path))
        schema_result['errors'] = [{'path': list(e.absolute_path), 'message': e.message} for e in errors]
        schema_result['status'] = 'PASS' if not errors else 'FAIL'
    except ImportError:
        req_top = schema['required']
        missing_top = [k for k in req_top if k not in universe]
        missing_excluded = [(i, k) for i, p in enumerate(universe.get('excluded_pools', [])) for k in schema['properties']['excluded_pools']['items']['required'] if k not in p]
        schema_result['validator_library'] = 'unavailable; required-field/shape fallback only'
        schema_result['errors'] = ([{'path': [], 'message': 'missing top-level: ' + ','.join(missing_top)}] if missing_top else []) + [{'path': ['excluded_pools', i], 'message': 'missing ' + k} for i, k in missing_excluded]
        schema_result['status'] = 'PASS' if not schema_result['errors'] else 'FAIL'

    fixtures = fixture_checks()
    # Copy only the 32 genuinely completed fresh raw responses; never copy sequence 33 or any legacy response.
    for entry in fresh_completed:
        seq = int(entry['seq'])
        raw = fresh_payloads[seq][0]
        write_bytes_new(OUT / 'raw' / 'fresh' / f'{seq:06d}.json', raw)
    if (OUT / 'raw' / 'fresh' / '000033.json').exists():
        raise ValueError('unexpected fresh seq33 raw copy exists')

    # Package content writes.
    write_jsonl_new(OUT / 'evidence.jsonl', evidence_records)
    write_jsonl_new(OUT / 'legacy_request_ledger.jsonl', old_request_ledger)
    write_jsonl_new(OUT / 'fresh_request_ledger.jsonl', fresh_ledger)
    raw_sha_manifest = old_raw_manifest + [
        {'source_id': 'S3/r2', 'source_root': str(R2), 'ledger_path': 'requests.jsonl', 'seq': x['seq'], 'method': x['method'], 'req_sha256': x['req_sha256'], 'raw_path': x['raw_path'], 'raw_sha256': x['raw_sha256'], 'status': x['status'], 'output_raw_path': x['output_raw_path']}
        for x in fresh_completed
    ]
    write_jsonl_new(OUT / 'raw_sha_manifest.jsonl', raw_sha_manifest)
    write_jsonl_new(OUT / 'event_crosschecks.jsonl', event_checks)
    write_jsonl_new(OUT / 'entries.jsonl', entries)
    write_json_new(OUT / 'universe.json', universe)
    write_json_new(OUT / 'layout_verification.json', layout_out)
    write_json_new(OUT / 'hook_code_current.json', current_hook)
    write_json_new(OUT / 'historical_hook_code_current.json', legacy_hook)
    write_json_new(OUT / 'manager_identity.json', manager_identity)
    write_json_new(OUT / 'code_identity.json', {
        'current_source_id': 'S3/r2', 'current_head': head, 'current_hook_count': len(code_identities),
        'current_hooks': code_identities,
        'previous_s3_snapshot_source_root': str(LEGACY_ROOT),
        'm1_summary_path': str(m1_summary_path), 'm1_summary_sha256': m1_sha,
        'm1_runtime_identity_status': 'UNKNOWN_NOT_PRESENT_IN_M1_HOOK_SUMMARY',
        'identity_separation_note': 'current 0x55aa1c4 hook code identities are direct fresh reads; previous 0x559c385 is S3 historical state; M1 profitability summary is not runtime code identity.'
    })
    write_json_new(OUT / 'layout_semantic_check.json', {
        'status': 'PARTIAL', 'tickmath_checks': len(layout_checks), 'nonzero_samples': nonzero_samples, 'zero_samples': zero_samples,
        'checks': layout_checks,
        'source_gaps': ['Pool.State source missing from scanned local set', 'Slot0 type source missing from scanned local set', 'StateLibrary linkage to deployed PoolManager runtime unknown', 'StateView address/source unknown', 'exact compiler settings to runtime hash unknown'],
        'two-read-equality_used_as_independent_semantic_proof': False
    })
    write_json_new(OUT / 'schema_validation.json', schema_result)
    write_json_new(OUT / 'exit_audit.json', exit_audit | {'seq33_collision': collision})
    write_json_new(OUT / 'fixtures.json', fixtures)
    write_json_new(OUT / 'source_index.json', src_index)

    # Compute data-driven statuses and hashes after core evidence files exist.
    input_summary = {
        'legacy_requests_file_sha256': sha_file(LEGACY_ROOT / 'requests.jsonl'),
        'legacy_evidence_file_sha256': sha_file(LEGACY_ROOT / 'evidence.jsonl'),
        'legacy_manifest_sha256': sha_file(LEGACY_ROOT / 'manifest.json'),
        'r2_requests_file_sha256': sha_file(R2 / 'requests.jsonl'),
        'r2_manifest_sha256': sha_file(R2 / 'manifest.json'),
        'r2_current_head': head,
        's1_hook_events_sha256': event_file_sha,
        'legacy_raw_response_count': len(old_raw_manifest),
        'fresh_completed_response_count': len(fresh_completed),
        'fresh_unknown_request_count': len(fresh_unknown),
        'legacy_evidence_record_count': len(old_records),
        'legacy_evidence_block_hash_unknown_count': sum(1 for x in old_records if not x.get('block_hash')),
        'fresh_evidence_record_count': len(fresh_records),
        'evidence_record_count': len(evidence_records),
        'request_hash_check_count': len(evidence_records),
        'raw_payload_result_check_count': len(evidence_records),
        'block_tag_check_count': sum(1 for x in evidence_records if x['method'] in ('eth_getCode', 'eth_getStorageAt', 'eth_call')),
        'fresh_head_hash_check_count': len(fresh_records),
        'layout_raw_decode_check_count': sum(1 for x in old_records if '#' in str(x['field'])),
        'poolkey_event_crosscheck_count': len(event_checks),
        'poolkey_event_crosschecks_match': sum(1 for x in event_checks if x['pool_id_match']),
        'production_eligible_count': sum(1 for x in universe['excluded_pools'] if x.get('production_eligible') is True),
        'nontrivial_tick_sample_count': nonzero_samples,
        'zero_tick_sample_count': zero_samples,
        'reference_summary': ref_summary,
        'schema_status': schema_result['status'],
        'schema_error_count': len(schema_result['errors']),
        'k1_exec_events_7d_status': 'UNKNOWN' if isinstance(universe['metrics'].get('k1_exec_events_7d'), dict) and str(universe['metrics']['k1_exec_events_7d'].get('status', '')).startswith('UNKNOWN') else 'PRESENT',
        'fixture_checks_passed': sum(1 for v in (fixtures['same_seq_different_source_raw_sha']['namespaced_refs_resolve'], fixtures['unqualified_source_seq_collision']['observed_reject'], fixtures['missing_ref']['observed_reject']) if v),
        'fixture_checks_total': 3,
        'seq33_stale_file_samefile': collision['samefile'],
        'seq33_stale_file_hash_equal': collision['r2_resp_000033_sha256'] == collision['legacy_resp_000033_sha256'],
        'new_rpc_count': 0
    }
    partial_reasons = []
    if len(fresh_unknown): partial_reasons.append('one pending-only read remains UNKNOWN')
    if src_index['missing_or_unlinked']: partial_reasons.append('source-to-runtime linkage gaps remain')
    if input_summary['legacy_evidence_block_hash_unknown_count']: partial_reasons.append('historical S3 anchor number is retained but its block hash is UNKNOWN')
    if not all(x['pool_id_match'] for x in event_checks): partial_reasons.append('one or more event PoolKey cross-checks unresolved')
    if schema_result['status'] != 'PASS': partial_reasons.append('schema validator reports incompatibility')
    if isinstance(universe['metrics'].get('k1_exec_events_7d'), dict) and str(universe['metrics']['k1_exec_events_7d'].get('status', '')).startswith('UNKNOWN'): partial_reasons.append('K1 seven-day metric is absent from S3/R2 inputs and remains UNKNOWN')
    if any(ci['m1_historical_runtime_identity_present'] is False for ci in code_identities): partial_reasons.append('M1 runtime code identity is absent from its summary')
    status = 'PARTIAL' if partial_reasons else 'COMPLETE'
    named_objects = {'universe': universe, 'layout_verification': layout_out, 'hook_code_current': current_hook, 'historical_hook_code_current': legacy_hook, 'manager_identity': manager_identity, 'entries': entries}
    # Final reference resolution remains data-driven after all transformations.
    final_ref_summary = validate_refs(evidence_records, named_objects)
    result = {
        'task': 'HOOK-M2-S3-LUNA1-EVIDENCE-REPAIR', 'status': status,
        'schema': universe['schema'], 'production_eligible': False,
        'strategy_realized_usd_per_day': 'UNKNOWN',
        'C057_capacity_reference_usd_per_day': '254.66/day, tested partial full-win capacity reference only; not full minimum or realized profit',
        'counters': input_summary,
        'partial_reasons': partial_reasons,
        'unknown_request_count': len(fresh_unknown),
        'seq33': {'status': 'UNKNOWN', 'method': unknown['method'], 'req_sha256': unknown['req_sha256'], 'response_raw_bound': False},
        'current_code_identity_source': 'S3/r2', 'M1_runtime_identity': 'UNKNOWN',
        'files': {name: sha_file(OUT / name) for name in ('evidence.jsonl', 'universe.json', 'layout_verification.json', 'hook_code_current.json', 'layout_semantic_check.json', 'event_crosschecks.jsonl', 'raw_sha_manifest.jsonl')},
        'checker': 'offline_checker.py', 'network_or_rpc_replay': False
    }
    write_json_new(OUT / 'RESULT.json', result)
    report_lines = [
        '本单策略日收益UNKNOWN；C057已测部分全赢容量$254.66/day仅作引用，不是全量min或实得收益。',
        '# HOOK-M2-S3 Luna1 evidence repair',
        f'- Status由校验变量生成：{status}；未决读请求={len(fresh_unknown)}，原因保留为UNKNOWN。',
        f'- 当前快照：head {head_tag} / {head["hash"]} / {head["utc"]}；新完成响应={len(fresh_completed)}，其中fresh证据记录={len(fresh_records)}。',
        f'- 历史来源S3：原始响应SHA复核={len(old_raw_manifest)}；原证据记录={len(old_records)}；旧响应不复制进luna1；历史锚块hash未绑定={input_summary["legacy_evidence_block_hash_unknown_count"]}项（UNKNOWN）。',
        f'- 证据总记录={len(evidence_records)}；逐对象引用出现={final_ref_summary["reference_occurrences"]}，唯一可解析hash={final_ref_summary["unique_reference_hashes"]}，未解引用={final_ref_summary["unresolved_reference_occurrences"]}。',
        f'- Fresh health/代码请求数={len(fresh_completed)}；新证据仅覆盖5 hook代码与EIP-1967三槽各一，当前代码摘要见code_identity.json。',
        f'- seq33：eth_syncing请求为PENDING-only；r2同号文件与S3旧原件SHA相等={collision["r2_resp_000033_sha256"] == collision["legacy_resp_000033_sha256"]}，mtime相同={collision["r2_resp_000033_mtime_ns"] == collision["legacy_resp_000033_mtime_ns"]}；因O_EXCL冲突终止，不把旧响应绑定为新响应。',
        f'- 离线整数TickMath/槽位/位图检查={len(layout_checks)}池；非零tick样本={nonzero_samples}，零样本={zero_samples}；仅语义自洽检查，不宣称部署布局全证。',
        f'- PoolKey→PoolId重算并与S1存档log-derived事件抽核={len(event_checks)}；匹配={sum(1 for x in event_checks if x["pool_id_match"])}；原 receipt/trace payload未在本轮重新打开。',
        f'- 来源SHA：PoolManager={src_index["files"]["PoolManager.sol"]["sha256"]}；StateLibrary={src_index["files"]["StateLibrary.sol"]["sha256"]}；TickMath.sol={src_index["files"]["TickMath.sol"]["sha256"]}；Pool.State/Slot0源码、StateView地址/源码及compiler-to-runtime闭环缺失，布局维持PARTIAL。',
        f'- 离线链校验：请求SHA={input_summary["request_hash_check_count"]}/{len(evidence_records)}；raw/result={input_summary["raw_payload_result_check_count"]}/{len(evidence_records)}；block tag={input_summary["block_tag_check_count"]}/{input_summary["block_tag_check_count"]}；fresh head hash={input_summary["fresh_head_hash_check_count"]}/{len(fresh_records)}；layout原始字段解码={input_summary["layout_raw_decode_check_count"]}；fixture={input_summary["fixture_checks_passed"]}/{input_summary["fixture_checks_total"]}。',
        f'- schema v1离线结构验证={schema_result["status"]}（errors={len(schema_result["errors"])}）；指标限定S3/r2五候选子集，K1七日事件指标={input_summary["k1_exec_events_7d_status"]}。',
        f'- fail-closed fixture={input_summary["fixture_checks_passed"]}/{input_summary["fixture_checks_total"]}；同seq异源异raw可分离、缺ref/无source碰撞被拒。',
        f'- M1历史收益摘要SHA={m1_sha or "UNKNOWN"}；M1 runtime code identity=UNKNOWN，未与当前0x55aa1c4 hook bytes混为一项。',
        '- 网络/RPC新增读取=0；没有交易、签名、部署、资金、外部API或生产操作。',
        '- 关键文件：RESULT.json、entries.jsonl、evidence.jsonl、manifest.json、source_index.json、raw_sha_manifest.jsonl、offline_checker.py。'
    ]
    report = '\n'.join(report_lines) + '\n'
    if len(report.splitlines()) > 40:
        raise ValueError('REPORT exceeds line limit')
    write_bytes_new(OUT / 'REPORT.md', report.encode())
    checker_out = {
        'status': status, 'check_command': 'nice -n 10 python3 offline_checker.py --check',
        'resource_limits': {'nice_minimum': 10, 'address_space_mib_max': 4096, 'parallel_jobs': 1},
        'reference_validation': final_ref_summary,
        'evidence_chain_validation': {
            'request_hash_method_params_tag_target_checks': input_summary['request_hash_check_count'],
            'raw_sha_and_jsonrpc_result_checks': input_summary['raw_payload_result_check_count'],
            'block_tag_matches_exact_params': input_summary['block_tag_check_count'],
            'fresh_head_tag_hash_checks': input_summary['fresh_head_hash_check_count'],
            'historical_anchor_block_hash_unknown': input_summary['legacy_evidence_block_hash_unknown_count'],
            'layout_raw_field_decode_checks': input_summary['layout_raw_decode_check_count']
        },
        'fresh_response_validation': {'completed': len(fresh_completed), 'pending_unknown': len(fresh_unknown), 'raw_copy_count': len(list((OUT / 'raw' / 'fresh').glob('*.json')))},
        'legacy_response_validation': {'count': len(old_raw_manifest), 'all_sha_match': True},
        'legacy_evidence_validation': {'count': len(old_records), 'request_params_sha_match_count': len(old_request_ledger), 'raw_sha_match_count': len(old_records)},
        'layout_semantic_check': {'pool_count': len(layout_checks), 'nonzero_samples': nonzero_samples, 'zero_samples': zero_samples, 'status': 'PARTIAL'},
        'log_poolkey_crosscheck': {'checked': len(event_checks), 'matched': sum(1 for x in event_checks if x['pool_id_match']), 'source_file_sha256': event_file_sha},
        'fixtures': fixtures, 'schema_validation': schema_result,
        'sequence_33': collision, 'new_rpc_count': 0
    }
    write_json_new(OUT / 'offline_checker_output.json', checker_out)
    files = {}
    for path in sorted(OUT.rglob('*')):
        if path.is_file() and path.name != 'manifest.json':
            files[str(path.relative_to(OUT))] = sha_file(path)
    manifest = {
        'task': result['task'], 'status': status, 'schema': universe['schema'],
        'source_roots': {'S3': str(LEGACY_ROOT), 'S3/r2': str(R2), 'S1_log_index': str(event_path)},
        'input_sha256': input_summary,
        'files': files,
        'raw_copy_policy': {'legacy_response_copies': 0, 'fresh_response_copies': len(fresh_completed), 'fresh_seq33_copied': False},
        'source_files': {k: v['sha256'] for k, v in src_index['files'].items()},
        'generation': {'offline': True, 'new_rpc_count': 0, 'network': False, 'resource_limits': {'nice': 10, 'RLIMIT_AS_bytes': 4294967296, 'jobs': 1}}
    }
    write_json_new(OUT / 'manifest.json', manifest)
    print(json.dumps({'status': status, 'fresh_completed': len(fresh_completed), 'fresh_unknown': len(fresh_unknown), 'legacy_evidence': len(old_records), 'fresh_evidence': len(fresh_records), 'refs': final_ref_summary, 'nonzero_samples': nonzero_samples, 'zero_samples': zero_samples, 'event_crosschecks': len(event_checks), 'schema_status': schema_result['status'], 'report_lines': len(report_lines), 'output': str(OUT)}, sort_keys=True))


def check_package():
    if not OUT.exists():
        raise FileNotFoundError(OUT)
    manifest = jloads(OUT / 'manifest.json')
    missing, mismatched = [], []
    for rel, expected in manifest['files'].items():
        p = OUT / rel
        if not p.is_file():
            missing.append(rel)
        elif sha_file(p) != expected:
            mismatched.append(rel)
    if missing or mismatched:
        raise ValueError(f'manifest integrity failure missing={missing} mismatched={mismatched}')
    evidence = jl(OUT / 'evidence.jsonl')
    objects = {
        'universe': jloads(OUT / 'universe.json'),
        'layout_verification': jloads(OUT / 'layout_verification.json'),
        'hook_code_current': jloads(OUT / 'hook_code_current.json'),
        'historical_hook_code_current': jloads(OUT / 'historical_hook_code_current.json'),
        'manager_identity': jloads(OUT / 'manager_identity.json'),
        'entries': jl(OUT / 'entries.jsonl')
    }
    refs = validate_refs(evidence, objects)
    raw = jl(OUT / 'raw_sha_manifest.jsonl')
    raw_bad = 0
    for row in raw:
        if row['source_id'] == 'S3/r2':
            p = OUT / row['output_raw_path']
        else:
            p = LEGACY_ROOT / row['raw_path']
        if sha_file(p) != row['raw_sha256']:
            raw_bad += 1
    if raw_bad:
        raise ValueError(f'raw manifest mismatches {raw_bad}')
    fresh_ledger = jl(OUT / 'fresh_request_ledger.jsonl')
    legacy_ledger = jl(OUT / 'legacy_request_ledger.jsonl')
    ledger_index = {}
    for source_id, rows in (('S3/r2', fresh_ledger), ('S3', legacy_ledger)):
        for row in rows:
            key = (source_id, int(row['seq']))
            if key in ledger_index:
                raise ValueError(f'duplicate ledger source+seq {key}')
            ledger_index[key] = row
    layout_rows = jloads(OUT / 'layout_verification.json')
    layout_index = {x['pool_id'].lower(): x for x in layout_rows}
    universe = jloads(OUT / 'universe.json')
    result = jloads(OUT / 'RESULT.json')
    request_hash_checks = raw_payload_checks = same_block_checks = fresh_hash_anchor_checks = layout_decode_checks = 0
    legacy_block_hash_unknown_count = 0
    for rec in evidence:
        key = (rec['source_id'], int(rec['seq']))
        row = ledger_index.get(key)
        if row is None:
            raise ValueError(f'evidence has no unique request-ledger entry {key}')
        for field in ('req_id', 'method', 'params', 'target', 'req_sha256', 'raw_sha256', 'block_tag'):
            if row.get(field) != rec.get(field):
                raise ValueError(f'evidence/request ledger mismatch source_seq={key} field={field}')
        if rec['source_id'] == 'S3/r2':
            expected_ledger_tag = 'hook_code' if rec['method'] == 'eth_getCode' else rec['field']
            if row.get('tag') != expected_ledger_tag or rec.get('tag') != rec.get('field'):
                raise ValueError(f'fresh evidence semantic tag mismatch source_seq={key}')
        elif row.get('tag') != rec.get('tag'):
            raise ValueError(f'legacy evidence/request tag mismatch source_seq={key}')
        params_for_hash = []
        for arg in rec['params']:
            if isinstance(arg, dict) and 'to' in arg and 'data' in arg:
                ordered = {'to': arg['to'], 'data': arg['data']}
                ordered.update({k: v for k, v in arg.items() if k not in ordered})
                params_for_hash.append(ordered)
            else:
                params_for_hash.append(arg)
        req_sha = canonical_req_sha(int(rec['req_id']), rec['method'], params_for_hash)
        if req_sha != rec['req_sha256']:
            raise ValueError(f'canonical request hash mismatch source_seq={key}')
        request_hash_checks += 1
        if rec['method'] in ('eth_getCode', 'eth_getStorageAt', 'eth_call'):
            if not rec['params'] or rec['params'][-1] != rec['block_tag']:
                raise ValueError(f'block tag differs from exact request params source_seq={key}')
            same_block_checks += 1
        if rec['source_id'] == 'S3/r2':
            snapshot = universe.get('code_snapshot', {})
            if rec.get('block_tag') != snapshot.get('tag') or rec.get('block_hash', '').lower() != snapshot.get('hash', '').lower():
                raise ValueError(f'fresh code evidence not bound to pinned head source_seq={key}')
            fresh_hash_anchor_checks += 1
            raw_path = OUT / rec['output_raw_path']
        else:
            if rec.get('block_hash') is None:
                legacy_block_hash_unknown_count += 1
            raw_path = LEGACY_ROOT / rec['raw_path']
        raw_bytes = raw_path.read_bytes()
        response = json.loads(raw_bytes)
        if sha(raw_bytes) != rec['raw_sha256'] or int(response.get('id', -1)) != int(rec['req_id']) or response.get('result') != rec.get('raw_result'):
            raise ValueError(f'evidence/raw response binding mismatch source_seq={key}')
        raw_payload_checks += 1
        if '#' in str(rec.get('field', '')):
            pool_id, suffix = rec['field'].split('#', 1)
            field_map = {
                'slot0_storage': ('slot0', 'storage_raw'), 'slot0_extsload': ('slot0', 'extsload_raw'),
                'liq_storage': ('liquidity', 'storage_raw'), 'liq_extsload': ('liquidity', 'extsload_raw'),
                'bitmap_storage': ('tickBitmap', 'storage_raw'), 'bitmap_extsload': ('tickBitmap', 'extsload_raw'),
                'tick_storage': ('ticks', 'storage_raw'), 'tick_extsload': ('ticks', 'extsload_raw')
            }
            if suffix not in field_map or pool_id.lower() not in layout_index:
                raise ValueError(f'unknown layout evidence field {rec.get("field")}')
            section, raw_key = field_map[suffix]
            expected_raw = layout_index[pool_id.lower()][section][raw_key]
            if str(rec.get('raw_result')).lower() != str(expected_raw).lower():
                raise ValueError(f'field decode/source binding mismatch source_seq={key} field={rec["field"]}')
            layout_decode_checks += 1
    if request_hash_checks != len(evidence) or raw_payload_checks != len(evidence):
        raise ValueError('not every evidence row received request and raw validation')
    if fresh_hash_anchor_checks != sum(1 for x in evidence if x['source_id'] == 'S3/r2'):
        raise ValueError('not every fresh evidence row bound to the pinned head hash')
    fixtures = fixture_checks()
    fixture_checks_passed = sum(1 for v in (fixtures['same_seq_different_source_raw_sha']['namespaced_refs_resolve'], fixtures['unqualified_source_seq_collision']['observed_reject'], fixtures['missing_ref']['observed_reject']) if v)
    if fixture_checks_passed != 3:
        raise ValueError(f'fail-closed fixtures failed {fixture_checks_passed}/3')
    print(json.dumps({'status': result['status'], 'manifest_files_checked': len(manifest['files']), 'evidence_records': len(evidence), 'reference_summary': refs, 'request_hash_checks': request_hash_checks, 'raw_payload_checks': raw_payload_checks, 'same_block_checks': same_block_checks, 'fresh_hash_anchor_checks': fresh_hash_anchor_checks, 'layout_decode_checks': layout_decode_checks, 'legacy_block_hash_unknown_count': legacy_block_hash_unknown_count, 'fixture_checks_passed': fixture_checks_passed, 'raw_manifest_rows': len(raw), 'raw_mismatches': raw_bad, 'fresh_raw_copies': len(list((OUT / 'raw' / 'fresh').glob('*.json'))), 'legacy_raw_copies': 0}, sort_keys=True))


def main():
    resource.setrlimit(resource.RLIMIT_AS, (4 * 1024 * 1024 * 1024, 4 * 1024 * 1024 * 1024))
    parser = argparse.ArgumentParser()
    parser.add_argument('--build', action='store_true')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    if args.build:
        build_package()
    elif args.check:
        check_package()
    else:
        parser.error('choose --build or --check')

if __name__ == '__main__':
    main()
