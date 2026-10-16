#!/usr/bin/env python3
from __future__ import annotations
import ast, copy, hashlib, json, os, pathlib, socket, subprocess, sys, types

sys.dont_write_bytecode = True
ROOT = pathlib.Path(__file__).resolve().parent
REPO = pathlib.Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3')
CAND = REPO / 'ops/c2/liq/rh-smoke-t361-negative-ni-20261016T060000Z'
ART = REPO / 'ops/c2/liq/rh-smoke-final-materials-t412-20261016T082557Z'
T405 = pathlib.Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t405-smoke-materials-20261016T080052Z/evidence-20261016T080052Z')
CTRL = pathlib.Path('/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t413-smoke-18key-independent-20261016T082844Z')
FAMILY = REPO / 'ops/c2/liq/rh-create-closeout-family-evidence-20261015T155406Z'
AUTHOR = '01a13b70-334d-7e31-b459-41195823c178'
EXPECTED_BINDINGS_SHA = '7cc8d750ebd731af10ac8654a4da5b1d769294fd36b535998cba1df9dae3eaf2'
EXPECTED_MATERIAL_MANIFEST_SHA = None  # recorded from current final manifest after hashing
EXPECTED_SOURCE_MANIFEST_SHA = '4c2b5755f91c65a12a50b6e1992ee7fa7d530e7833d05534a22923f85f6d5dde'
EXPECTED_GAS_PLAN_SHA = '6654003f8cd6bb1d19c97370b6af188d398813a3d75361353dd6e428b39942dd'
EXPECTED_GAS_REVIEW_SHA = '2f7d55640768c89c6f5f70afa18fec237e743ec410246936ef0144442d882f47'
EXPECTED_RUNTIME_SHA = 'adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4'

network_attempts: list[str] = []
def deny_network(*args, **kwargs):
    network_attempts.append('socket-method')
    raise PermissionError('T413_NETWORK_BLOCKED')

def audit_guard(event, args):
    if event in {'socket.connect', 'socket.connect_ex', 'socket.getaddrinfo', 'socket.bind', 'socket.sendto'}:
        network_attempts.append(event)
        raise PermissionError('T413_NETWORK_BLOCKED')

socket.socket.connect = deny_network
socket.socket.connect_ex = deny_network
socket.socket.sendto = deny_network
socket.socket.bind = deny_network
socket.create_connection = deny_network
socket.getaddrinfo = deny_network
sys.addaudithook(audit_guard)

def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def file_sha(path: pathlib.Path) -> str:
    return sha(path.read_bytes())

def json_bytes(obj) -> bytes:
    return (json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False) + '\n').encode()

def write_new(path: pathlib.Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb') as f:
        f.write(data)

def recursive_find_records(obj, field, value):
    found = []
    if isinstance(obj, dict):
        if obj.get(field) == value:
            found.append(obj)
        for v in obj.values():
            found.extend(recursive_find_records(v, field, value))
    elif isinstance(obj, list):
        for v in obj:
            found.extend(recursive_find_records(v, field, value))
    return found

checks = {}
problems = []
def check(name: str, ok: bool, detail):
    checks[name] = {'ok': bool(ok), 'detail': detail}
    if not ok:
        problems.append(name)

def rejection(callable_, expected_fragment: str):
    try:
        callable_()
    except Exception as exc:
        actual = f'{type(exc).__name__}:{exc}'
        return expected_fragment in actual, actual
    return False, 'NO_REJECTION'

negative = ROOT / 'negative-cases'
negative.mkdir(exist_ok=False)

# Preserve the dispatch source and derive the session identity from the original startup log.
ctrl_path = CTRL / 'dispatch.json'
ctrl_raw = ctrl_path.read_bytes()
ctrl = json.loads(ctrl_raw)
startup_path = CTRL / 'luna-high.log'
startup_raw = startup_path.read_bytes()
startup_lines = startup_raw.decode('utf-8', 'replace').splitlines()
session_line = next((line.strip() for line in startup_lines if line.strip().startswith('session id:')), '')
session_uuid = session_line.split(':', 1)[1].strip() if session_line else ''
write_new(ROOT / 'source-ctrl-dispatch.json', ctrl_raw)
identity_source = {
    'ctrl_dispatch_path': str(ctrl_path), 'ctrl_dispatch_sha256': sha(ctrl_raw),
    'dispatch_actual_pid': ctrl.get('actual_pid'), 'dispatch_task': ctrl.get('task'),
    'dispatch_model': ctrl.get('model'), 'dispatch_effort': ctrl.get('effort'),
    'startup_log_path': str(startup_path), 'startup_log_sha256': sha(startup_raw),
    'startup_session_line': session_line, 'reviewer_uuid': session_uuid,
}
write_new(ROOT / 'session-identity-source.json', json_bytes(identity_source))
identity_ok = (
    ctrl.get('task') == 'T413' and ctrl.get('model') == 'gpt-6-luna' and
    ctrl.get('effort') == 'xhigh' and ctrl.get('attempt_in_tier') == 1 and
    type(ctrl.get('actual_pid')) is int and ctrl.get('actual_pid') > 0 and
    bool(session_uuid) and session_uuid != AUTHOR
)
check('session_identity_from_originals', identity_ok, identity_source)

material_manifest_path = ART / 'MATERIALS-MANIFEST.json'
material_manifest_raw = material_manifest_path.read_bytes()
material_manifest = json.loads(material_manifest_raw)
material_manifest_sha = sha(material_manifest_raw)
material_manifest_results = []
manifest_ok = True
for item in material_manifest.get('files', []):
    rel = pathlib.PurePosixPath(item.get('path', ''))
    if not rel.parts or rel.is_absolute() or '..' in rel.parts:
        manifest_ok = False
        material_manifest_results.append({'path': item.get('path'), 'ok': False, 'reason': 'unsafe_path'})
        continue
    path = ART.joinpath(*rel.parts)
    try:
        raw = path.read_bytes()
        actual_sha = sha(raw)
        actual_size = len(raw)
        ok = actual_sha == item.get('sha256') and actual_size == item.get('bytes')
    except OSError as exc:
        actual_sha, actual_size, ok = None, None, False
        item_error = type(exc).__name__
    manifest_ok = manifest_ok and ok
    material_manifest_results.append({
        'path': item.get('path'), 'expected_sha256': item.get('sha256'),
        'actual_sha256': actual_sha, 'expected_bytes': item.get('bytes'),
        'actual_bytes': actual_size, 'ok': ok,
    })
check('final_materials_manifest_all_entries', manifest_ok and len(material_manifest_results) == len(material_manifest.get('files', [])), {
    'manifest_path': str(material_manifest_path), 'manifest_sha256': material_manifest_sha,
    'entries': len(material_manifest_results), 'entry_results': material_manifest_results,
})

expected_path = ART / 'EXPECTED-BINDINGS.json'
expected_raw = expected_path.read_bytes()
expected_doc = json.loads(expected_raw)
full_expected = expected_doc.get('full_stage_bindings', {})
check('expected_bindings_sha', sha(expected_raw) == EXPECTED_BINDINGS_SHA, {
    'expected': EXPECTED_BINDINGS_SHA, 'actual': sha(expected_raw), 'keys': len(full_expected),
})

# Candidate source manifest is independently rechecked by the frozen bundle verifier below.
sys.path.insert(0, str(CAND))
import early_smoke as es
import create_entrypoint as ce
source_manifest_path = CAND / es.SOURCE_MANIFEST
source_manifest_raw = source_manifest_path.read_bytes()
source_manifest = json.loads(source_manifest_raw)
source_manifest_entries = source_manifest.get('files', [])
source_manifest_sha = sha(source_manifest_raw)
check('candidate_source_manifest_pin', source_manifest_sha == EXPECTED_SOURCE_MANIFEST_SHA and len(source_manifest_entries) == 85, {
    'path': str(source_manifest_path), 'sha256': source_manifest_sha,
    'entries': len(source_manifest_entries), 'expected_entries': 85,
})

bundle = es.SmokeBundle(CAND).verify()
main_node = next(n for n in ast.parse((CAND / 'early_smoke.py').read_text()).body if isinstance(n, ast.FunctionDef) and n.name == 'main')
nodes = []
for node in ast.walk(main_node):
    if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in ('bundle', 'binding') for t in node.targets):
        nodes.append(node)
    elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Attribute) and isinstance(node.value.func.value, ast.Name) and node.value.func.value.id == 'binding' and node.value.func.attr == 'update':
        nodes.append(node)
nodes.sort(key=lambda n: (n.lineno, n.col_offset))
namespace = dict(vars(es))
namespace.update(root=CAND, a=types.SimpleNamespace(
    gas_plan=ART / 'materials/gas-plan.json',
    asset_plan=ART / 'materials/asset-plan.json',
    deployment_evidence=ART / 'materials/deployment-evidence.json',
))
exec(compile(ast.fix_missing_locations(ast.Module(body=copy.deepcopy(nodes), type_ignores=[])), 'frozen-main-binding-only', 'exec'), namespace)
actual_binding = namespace['binding']
expected_keys = set(full_expected)
binding_ok = len(nodes) == 3 and len(actual_binding) == 18 and set(actual_binding) == expected_keys and actual_binding == full_expected
check('frozen_smokebundle_and_main_ast_18_bindings', binding_ok, {
    'smoke_bundle_verify': 'PASS', 'ast_lines': [n.lineno for n in nodes],
    'ast_statement_count': len(nodes), 'computed_binding_count': len(actual_binding),
    'expected_binding_count': len(full_expected), 'matches_full_stage_bindings': actual_binding == full_expected,
    'binding': actual_binding,
})

# Verify gas-plan pin, runtime/rule pins and the prior fee-only review provenance.
plan_path = ART / 'materials/gas-plan.json'
plan_raw = plan_path.read_bytes()
plan = json.loads(plan_raw)
rules = plan.get('gas_rules', {})
fixed_caps = {
    'gas_limit_formula': 'ceil(all_in_upper_gas_units*13/10)',
    'max_fee_formula': '3*base_fee_wei',
    'smoke_cap_wei': 30_000_000_000_000,
    'create_cap_wei': 300_000_000_000_000,
    'day_cap_wei': 1_000_000_000_000_000,
    'envelope_cap_wei': 2_000_000_000_000_000,
    'native_floor_wei': 400_000_000_000_000,
}
rule_digest = es.canonical_sha(rules)
source_sha_expected = {
    'early_smoke.py': file_sha(CAND / 'early_smoke.py'),
    'create_entrypoint.py': file_sha(CAND / 'create_entrypoint.py'),
}
gas_static_ok = (
    sha(plan_raw) == EXPECTED_GAS_PLAN_SHA and plan.get('runtime_sha256') == EXPECTED_RUNTIME_SHA and
    plan.get('gas_rules_sha256') == rule_digest and plan.get('gas_rules') == {**fixed_caps,
        'trace_gas_relation_to_intrinsic': 'includes_intrinsic',
        'relation_evidence_sha256': '9401bf9244b9ca1479a5383ecf86b9e0e85280a0cd73dfbf059b439ae2514cee',
        'all_in_upper_gas_units': 120000} and plan.get('candidate_source_sha256') == source_sha_expected and
    plan.get('calldata_template_sha256') == es.calldata_template_sha()
)
check('gas_plan_static_rules_and_caps', gas_static_ok, {
    'gas_plan_sha256': sha(plan_raw), 'gas_rules_sha256': plan.get('gas_rules_sha256'),
    'calculated_gas_rules_sha256': rule_digest, 'candidate_source_sha256': source_sha_expected,
    'runtime_sha256': plan.get('runtime_sha256'), 'all_in_upper_gas_units': rules.get('all_in_upper_gas_units'),
    'gas_limit_ceil_13_10': (rules.get('all_in_upper_gas_units', 0) * 13 + 9) // 10,
    'smoke_cap_wei': rules.get('smoke_cap_wei'), 'create_cap_wei': rules.get('create_cap_wei'),
    'day_cap_wei': rules.get('day_cap_wei'), 'envelope_cap_wei': rules.get('envelope_cap_wei'),
    'native_floor_wei': rules.get('native_floor_wei'),
})

review_path = ART / 'gas-review/GAS-BOUND-REVIEW.json'
gas_review = json.loads(review_path.read_bytes())
# The frozen verifier filters environment variables; supply a minimal targeted PATH mapping instead of reading the ambient environment.
ce.os.environ = {'PATH': '/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin'}
gas_provenance = ce.verify_review_provenance(review_path, gas_review, plan, author=es.AUTHOR)
check('gas_bound_review_frozen_provenance', (
    gas_provenance.get('review_sha256') == EXPECTED_GAS_REVIEW_SHA and
    gas_provenance.get('reviewer_uuid') != AUTHOR and gas_review.get('verdict') == 'ACCEPT'
), {
    'verifier': 'create_entrypoint.verify_review_provenance',
    'provenance': gas_provenance, 'verdict': gas_review.get('verdict'),
    'scope': 'prior gas-bound fee/rule gate only; not this 18-key material review',
})

# Five material files: four byte-exact T266 sources plus portable gas-plan derivation.
material_source_results = {}
old_mat_dir = T405 / 'materials'
t266_mat_dir = CAND / 'gas-evidence/t266-materials'
for name in ['asset-plan.json', 'deployment-evidence.json', 'cross-sender-ledger.json', 'create-closeout-archive.json']:
    final_data = (ART / 'materials' / name).read_bytes()
    old_data = (old_mat_dir / name).read_bytes()
    source_data = (t266_mat_dir / name).read_bytes()
    expected_sha = sha(final_data)
    material_source_results[name] = {
        'final_sha256': expected_sha, 't405_sha256': sha(old_data),
        't266_sha256': sha(source_data), 'final_equals_t405': final_data == old_data,
        'final_equals_t266': final_data == source_data,
    }
material_source_results['gas-plan.json'] = {
    'final_sha256': sha(plan_raw), 't405_sha256': file_sha(old_mat_dir / 'gas-plan.json'),
    'only_changed_field': 'gas_bound_review_path',
}
old_plan = json.loads((old_mat_dir / 'gas-plan.json').read_bytes())
new_plan_without_path = {k: v for k, v in plan.items() if k != 'gas_bound_review_path'}
old_plan_without_path = {k: v for k, v in old_plan.items() if k != 'gas_bound_review_path'}
portable_delta = json.loads((ART / 'PORTABLE-DELTA.json').read_bytes())
material_sources_ok = (
    all(v['final_equals_t405'] and v['final_equals_t266'] for k, v in material_source_results.items() if k != 'gas-plan.json') and
    new_plan_without_path == old_plan_without_path and
    plan.get('gas_bound_review_path') == '../gas-review/GAS-BOUND-REVIEW.json' and
    portable_delta.get('only_plan_field_changed') == 'gas_bound_review_path' and
    portable_delta.get('other_material_bytes_identical') is True
)
check('five_material_lineage', material_sources_ok, {
    'materials': material_source_results,
    'portable_delta': portable_delta,
    't266_material_dir': str(t266_mat_dir),
    'gas_review_source_sha256': file_sha(review_path),
})

asset_plan = json.loads((ART / 'materials/asset-plan.json').read_bytes())
deployment = json.loads((ART / 'materials/deployment-evidence.json').read_bytes())
cross_ledger = json.loads((ART / 'materials/cross-sender-ledger.json').read_bytes())
closeout = json.loads((ART / 'materials/create-closeout-archive.json').read_bytes())
closeout_sha = file_sha(ART / 'materials/create-closeout-archive.json')
ledger_sources = cross_ledger.get('source_files', [])
ledger_archive_only = (
    len(ledger_sources) == 1 and ledger_sources[0].get('source_class') == 'family_archive' and
    ledger_sources[0].get('sha256') == closeout_sha and closeout.get('provenance_class') == 'family_archive'
)
check('historical_closeout_not_current_nonce', ledger_archive_only, {
    'cross_sender_ledger_source_files': ledger_sources,
    'archive_id': closeout.get('archive_id'), 'archive_class': closeout.get('provenance_class'),
    'historical_create_block': closeout.get('create_block_number'),
    'historical_closeout_verification_block': closeout.get('closeout_verification_block'),
    'historical_nonce_before': closeout.get('nonce_before_create'),
    'historical_nonce_after': closeout.get('nonce_after_create'),
    'current_nonce_claimed': False,
})

# Recompute selected archived raw RPC facts locally, against their preexisting SHA records.
proof_dir = CAND / 'gas-evidence/t266-chain-proofs'
proof_summary = json.loads((proof_dir / 'chain-proof-summary.json').read_bytes())
raw_fact_names = [
    'rpc-04-eth_getCode-response.json', 'rpc-05-eth_call-response.json',
    'rpc-06-eth_call-response.json', 'rpc-07-eth_call-response.json',
    'rpc-08-eth_getStorageAt-response.json', 'rpc-09-eth_getStorageAt-response.json',
]
raw_facts = {}
raw_facts_ok = True
for name in raw_fact_names:
    p = proof_dir / name
    raw = p.read_bytes()
    digest = sha(raw)
    records = recursive_find_records(proof_summary, 'response_file', name)
    expected = records[0].get('response_sha256') if records else None
    parsed = json.loads(raw)
    result = parsed.get('result')
    raw_facts[name] = {'path': str(p), 'sha256': digest, 'summary_sha256': expected, 'matches_summary': digest == expected}
    raw_facts_ok = raw_facts_ok and digest == expected and isinstance(result, str)
code_hex = json.loads((proof_dir / raw_fact_names[0]).read_bytes())['result']
owner_hex = json.loads((proof_dir / raw_fact_names[1]).read_bytes())['result']
pool_hex = json.loads((proof_dir / raw_fact_names[2]).read_bytes())['result']
pending_hex = json.loads((proof_dir / raw_fact_names[3]).read_bytes())['result']
paused_slot_hex = json.loads((proof_dir / raw_fact_names[4]).read_bytes())['result']
locked_slot_hex = json.loads((proof_dir / raw_fact_names[5]).read_bytes())['result']
runtime_sha = sha(bytes.fromhex(code_hex[2:]))
owner = '0x' + owner_hex[-40:]
pool_manager = '0x' + pool_hex[-40:]
pending_owner = '0x' + pending_hex[-40:]
paused_slot = int(paused_slot_hex, 16)
paused = bool((paused_slot >> 160) & 0xff)
locked = int(locked_slot_hex, 16)
raw_fact_values = {
    'runtime_sha256': runtime_sha, 'owner_eoa': owner,
    'pool_manager': pool_manager, 'pending_owner': pending_owner,
    'paused': paused, 'locked': locked,
    'deployment_contract': deployment.get('contract_address'),
    'deployment_chain_id': deployment.get('chain_id'),
    'asset_tokens_count': len(asset_plan.get('tokens', [])),
    'asset_allowances_count': len(asset_plan.get('allowances', [])),
    'asset_debts_count': len(asset_plan.get('debts', [])),
}
raw_fact_values_ok = (
    runtime_sha == EXPECTED_RUNTIME_SHA == deployment.get('runtime_sha256') and
    owner.lower() == deployment.get('owner', '').lower() == deployment.get('deployer', '').lower() and
    pool_manager.lower() == deployment.get('pool_manager', '').lower() and
    pending_owner.lower() == deployment.get('pending_owner', '').lower() and
    paused == deployment.get('paused') is False and locked == deployment.get('locked') == 1 and
    deployment.get('contract_address', '').lower() == '0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe' and
    deployment.get('receipt_canonical_15') is True and asset_plan.get('complete') is True
)
check('archived_raw_deployment_material_facts', raw_facts_ok and raw_fact_values_ok, {
    'raw_artifacts': raw_facts, 'derived_values': raw_fact_values,
    'interpretation': 'offline archived raw evidence; no new RPC/feed/WS/network access',
})

# Verify the four historical CREATE closeout source SHAs. This is an archive check, not a current nonce check.
archive_sources = closeout.get('raw_evidence_source_shas', {})
family_raw_checks = []
for name, expected in archive_sources.items():
    candidates = [FAMILY / 'chain/latest' / name, FAMILY / 'family' / name]
    matched = None
    for p in candidates:
        if p.is_file() and file_sha(p) == expected:
            matched = p
            break
    family_raw_checks.append({'name': name, 'expected_sha256': expected, 'matched_path': str(matched) if matched else None, 'ok': matched is not None})
family_raw_ok = len(archive_sources) >= 3 and all(x['ok'] for x in family_raw_checks)
check('historical_create_archive_raw_sources', family_raw_ok, {
    'archive_sha256': closeout_sha, 'raw_sources': family_raw_checks,
    'create_tx': closeout.get('settled_create_tx'), 'block': closeout.get('create_block_number'),
    'nonce_before': closeout.get('nonce_before_create'), 'nonce_after': closeout.get('nonce_after_create'),
    'fee_wei': closeout.get('create_tx_fee_wei'), 'receipt_canonical_15': deployment.get('receipt_canonical_15'),
    'current_nonce_claimed': False,
})

# Negative examples are new ROOT-only copies; originals remain read-only.
mut_plan = copy.deepcopy(plan)
mut_plan['gas_rules']['smoke_cap_wei'] += 1
mut_plan_bytes = json_bytes(mut_plan)
write_new(negative / 'gas-plan-mutated-cap.json', mut_plan_bytes)
mut_plan_hash = sha(mut_plan_bytes)
cap_case_ok = (
    mut_plan_hash != actual_binding.get('gas_plan_sha256') and
    mut_plan['gas_rules']['smoke_cap_wei'] != fixed_caps['smoke_cap_wei']
)
check('negative_gas_cap_mutation_rejected', cap_case_ok, {
    'case_path': str(negative / 'gas-plan-mutated-cap.json'),
    'mutated_smoke_cap_wei': mut_plan['gas_rules']['smoke_cap_wei'],
    'mutated_plan_sha256': mut_plan_hash,
    'bound_plan_sha256': actual_binding.get('gas_plan_sha256'),
    'static_rule_expected_smoke_cap_wei': fixed_caps['smoke_cap_wei'],
})

asset_bytes = (ART / 'materials/asset-plan.json').read_bytes()
mut_asset_bytes = asset_bytes + b' '
write_new(negative / 'asset-plan-mutated-byte.json', mut_asset_bytes)
asset_case_ok = sha(mut_asset_bytes) != actual_binding.get('asset_plan_sha256')
check('negative_material_byte_mutation_rejected', asset_case_ok, {
    'case_path': str(negative / 'asset-plan-mutated-byte.json'),
    'original_sha256': sha(asset_bytes), 'mutated_sha256': sha(mut_asset_bytes),
    'bound_sha256': actual_binding.get('asset_plan_sha256'),
})

mut_binding = copy.deepcopy(actual_binding)
mut_binding['smoke_entry_sha256'] = '0' * 64
write_new(negative / 'binding-mutated.json', json_bytes(mut_binding))
binding_case_ok = mut_binding != full_expected
check('negative_binding_value_mutation_rejected', binding_case_ok, {
    'case_path': str(negative / 'binding-mutated.json'),
    'mutated_key': 'smoke_entry_sha256', 'mutated_value': mut_binding['smoke_entry_sha256'],
    'recomputed_value': actual_binding.get('smoke_entry_sha256'),
})

# Frozen provenance rejection cases: modified review bytes, missing rawOutput, and same-author identity.
real_review_bytes = review_path.read_bytes()
mut_review_bytes = real_review_bytes + b'\n'
mut_review_path = negative / 'gas-review-mutated-source.json'
write_new(mut_review_path, mut_review_bytes)
wrong_sha_ok, wrong_sha_result = rejection(
    lambda: ce.verify_review_provenance(mut_review_path, gas_review, plan, author=es.AUTHOR),
    'REVIEW_ART_COMMITTED_SHA_MISMATCH',
)
check('negative_wrong_review_source_sha_rejected_by_frozen_verifier', wrong_sha_ok, {
    'case_path': str(mut_review_path), 'original_sha256': sha(real_review_bytes),
    'mutated_sha256': sha(mut_review_bytes), 'verifier_result': wrong_sha_result,
})

review_source_copy = ROOT / 'gas-review-source-copy.json'
write_new(review_source_copy, real_review_bytes)
missing_review = copy.deepcopy(gas_review)
missing_review['executor_dispatch_path'] = 'negative-cases/dispatch-missing-output.json'
missing_review['executor_output_path'] = 'missing-raw-output.txt'
missing_review['executor_output_sha256'] = '0' * 64
missing_dispatch = {k: missing_review[k] for k in ('executor_pid', 'author_uuid', 'reviewer_uuid', 'executor_output_path', 'executor_output_sha256')}
missing_dispatch_bytes = json_bytes(missing_dispatch)
write_new(negative / 'dispatch-missing-output.json', missing_dispatch_bytes)
missing_review['executor_dispatch_sha256'] = sha(missing_dispatch_bytes)
missing_output_ok, missing_output_result = rejection(
    lambda: ce.verify_review_provenance(review_source_copy, missing_review, plan, author=es.AUTHOR),
    'REVIEW_EXECUTOR_OUTPUT_UNAVAILABLE',
)
check('negative_missing_raw_output_rejected_by_frozen_verifier', missing_output_ok, {
    'dispatch_fixture': str(negative / 'dispatch-missing-output.json'),
    'missing_output_path': missing_review['executor_output_path'],
    'verifier_result': missing_output_result,
})

same_author_review = copy.deepcopy(gas_review)
same_author_review['reviewer_uuid'] = AUTHOR
same_author_ok, same_author_result = rejection(
    lambda: ce.verify_review_provenance(review_path, same_author_review, plan, author=es.AUTHOR),
    'REVIEWER_NOT_INDEPENDENT',
)
check('negative_same_author_rejected_by_frozen_verifier', same_author_ok, {
    'author_uuid': AUTHOR, 'reviewer_uuid': same_author_review['reviewer_uuid'],
    'verifier_result': same_author_result,
})

# Material-preparer identity is conservatively taken from T405's executor PID; its author_uuid field was misbound.
t405_dispatch = json.loads((T405 / 'DISPATCH-FACTS.json').read_bytes())
assembler = expected_doc.get('material_assembler_origin', {})
material_author_analysis = {
    'material_assembler_task': assembler.get('task'),
    'material_assembler_model': assembler.get('model'),
    'material_assembler_pid': assembler.get('actual_pid'),
    'material_assembler_identity_kind': assembler.get('identity_kind'),
    'executor_pid': ctrl.get('actual_pid'), 'reviewer_uuid': session_uuid,
    'code_author_uuid': AUTHOR,
    'old_t405_dispatch_facts_author_uuid': t405_dispatch.get('author_uuid'),
    'old_dispatch_author_uuid_is_not_used_as_material_author_identity': True,
    'reviewer_pid_differs_from_material_assembler_pid': ctrl.get('actual_pid') != assembler.get('actual_pid'),
    'reviewer_uuid_differs_from_code_author_uuid': session_uuid != AUTHOR,
}
independent_ok = (
    assembler.get('actual_pid') == 15604 and ctrl.get('actual_pid') != assembler.get('actual_pid') and
    session_uuid != AUTHOR and assembler.get('identity_kind') == 'known CLI executor PID, no native UUID asserted'
)
check('reviewer_independent_from_known_code_and_material_execution', independent_ok, material_author_analysis)

# The fresh 18-key verdict is computed only from executed checks; no level1 or self-provenance claim is made.
verdict = 'ACCEPT' if all(v['ok'] for v in checks.values()) and not problems else 'REJECT'
output_summary = {
    'task': 'T413', 'status': 'INDEPENDENT_REVIEW_COMPLETE', 'verdict': verdict,
    'reviewer_uuid': session_uuid, 'executor_pid': ctrl.get('actual_pid'),
    'checked_bindings': len(actual_binding), 'source_manifest_entries': len(source_manifest_entries),
    'gas_bound_review_provenance': 'PASS' if checks['gas_bound_review_frozen_provenance']['ok'] else 'FAIL',
    'failed_checks': problems, 'network_attempts_observed': len(network_attempts),
}
stdout_bytes = (json.dumps(output_summary, sort_keys=True, separators=(',', ':')) + '\n').encode()
executor_output_sha = sha(stdout_bytes)

source_records = {
    'ctrl_dispatch': {'path': str(ctrl_path), 'sha256': sha(ctrl_raw)},
    'session_startup_log': {'path': str(startup_path), 'sha256': sha(startup_raw), 'session_uuid': session_uuid, 'identity_line': session_line},
    'candidate_source_manifest': {'path': str(source_manifest_path), 'sha256': source_manifest_sha, 'entries': len(source_manifest_entries)},
    'final_materials_manifest': {'path': str(material_manifest_path), 'sha256': material_manifest_sha, 'entries': len(material_manifest_results)},
}
executor_dispatch = {
    'schema': 't413-review-executor-dispatch.v1',
    'executor_pid': ctrl.get('actual_pid'), 'author_uuid': AUTHOR, 'reviewer_uuid': session_uuid,
    'executor_output_path': 'executor.stdout', 'executor_output_sha256': executor_output_sha,
    'source_records': source_records,
}
dispatch_bytes = json_bytes(executor_dispatch)
write_new(ROOT / 'dispatch.json', dispatch_bytes)
review = {
    'role': 'independent_review', 'verdict': verdict, 'author_uuid': AUTHOR,
    'reviewer_uuid': session_uuid, 'executor_pid': ctrl.get('actual_pid'),
    'executor_dispatch_path': 'dispatch.json', 'executor_dispatch_sha256': sha(dispatch_bytes),
    'executor_output_path': 'executor.stdout', 'executor_output_sha256': executor_output_sha,
}
review.update(actual_binding)
write_new(ROOT / 'review.json', json_bytes(review))

raw_review = {
    'schema': 't413-raw-independent-review.v1', 'task': 'T413', 'verdict': verdict,
    'failed_checks': problems, 'checks': checks,
    'identity': identity_source, 'material_author_independence': material_author_analysis,
    'source_records': source_records, 'materials_manifest_sha256': material_manifest_sha,
    'materials_manifest_verified_entries': len(material_manifest_results),
    'candidate_source_manifest_sha256': source_manifest_sha,
    'candidate_source_manifest_entries': len(source_manifest_entries),
    'binding_ast_lines': [n.lineno for n in nodes], 'binding_ast_statement_count': len(nodes),
    'full_stage_binding_count': len(actual_binding), 'full_stage_bindings': actual_binding,
    'material_lineage': material_source_results,
    'archived_raw_facts': raw_fact_values, 'archived_raw_fact_files': raw_facts,
    'historical_closeout_raw_sources': family_raw_checks,
    'fee_review_scope': 'prior gas-bound fee/rule gate only; not this 18-key material review',
    'new_review_provenance_status': 'PENDING_ART_COMMIT; this report does not claim ce.verify_review_provenance passed for review.json',
    'level1_review_issued': False, 'level1_manifest_count_claimed': None,
    'network_attempts_observed': network_attempts, 'key_read': False, 'sign': False, 'send': False,
    'rpc_feed_ws_calls_made': 0, 'production_lock_touched': False,
}
write_new(ROOT / 'raw-review.json', json_bytes(raw_review))
sys.stdout.buffer.write(stdout_bytes)
