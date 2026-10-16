#!/usr/bin/env python3
"""Freeze the T273 smoke checksum and not-submitted terminal candidate."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MANIFEST = 'SOURCE-MANIFEST-T045-FINAL.json'
FIXED = [
    'ArbExecutorV3.sol', 'create_entrypoint.py', 'early-smoke-config.json',
    'early_smoke.py', 'early_smoke_entry.py', 'head_gate.py', 'append_not_submitted_once.py', 'initcode.bin',
    'native_ledger_rebuild.py', 'native_wei.py', 'node-interface-abi-evidence.json',
    'r2_sender.py', 'runtime-config.json', 'runtime.bin', 'storage-layout.json',
    'REVIEW-T1-RH-STANDING-R2-20261014T1935Z.md', 'evidence/NodeInterface.sol',
    'evidence/manifest.json', 'gas-interpretation-evidence.json', 'freeze_manifest.py',
    'gas-plan.template.json', 'GAS-REVIEW-REQUEST-T281.json',
    'inputs/deployment-evidence.json', 'inputs/deployment-evidence.original.json',
    'test-fixtures/production-ledger-readonly-copy.jsonl',
    'test-fixtures/original-failure/REPORT-T273-LIVE-001.md',
    'test-fixtures/original-failure/readonly-reconcile.stdout',
]
def sha(blob):
    return hashlib.sha256(blob).hexdigest()

config_path = ROOT/'early-smoke-config.json'
config = json.loads(config_path.read_text())
config['files']['early_smoke.py'] = sha((ROOT/'early_smoke.py').read_bytes())
config['files']['native_wei.py'] = sha((ROOT/'native_wei.py').read_bytes())
config['gas_interpretation_evidence_sha256'] = sha((ROOT/'gas-interpretation-evidence.json').read_bytes())
config_path.write_text(json.dumps(config, indent=2, sort_keys=True)+'\n')
runtime_path = ROOT/'runtime-config.json'
runtime = json.loads(runtime_path.read_text())
runtime['files']['native_wei'] = config['files']['native_wei.py']
runtime_path.write_text(json.dumps(runtime, indent=2, sort_keys=True)+'\n')
rules = {
    'trace_gas_relation_to_intrinsic': 'includes_intrinsic',
    'relation_evidence_sha256': config['gas_interpretation_evidence_sha256'],
    'all_in_upper_gas_units': 120000,
    'gas_limit_formula': 'ceil(all_in_upper_gas_units*13/10)',
    'max_fee_formula': '3*base_fee_wei',
    'smoke_cap_wei': 30000000000000,
    'create_cap_wei': 300000000000000,
    'day_cap_wei': 1000000000000000,
    'envelope_cap_wei': 2000000000000000,
    'native_floor_wei': 400000000000000,
}
rules_sha = sha(json.dumps(rules, sort_keys=True, separators=(',', ':')).encode())
static = {
    'candidate_source_sha256': {
        'early_smoke.py': sha((ROOT/'early_smoke.py').read_bytes()),
        'create_entrypoint.py': sha((ROOT/'create_entrypoint.py').read_bytes()),
    },
    'calldata_template_sha256': config['calldata_template_sha256'],
    'gas_rules_sha256': rules_sha,
    'runtime_sha256': config['runtime_sha256'],
    'gas_rules': rules,
}
plan = {'schema': 'rh-early-smoke-gas-plan/v1', **static,
        'gas_bound_review_path': 'GAS-BOUND-REVIEW.json', 'gas_bound_review_sha256': None}
(ROOT/'gas-plan.template.json').write_text(json.dumps(plan, indent=2, sort_keys=True)+'\n')
request_path = ROOT/'GAS-REVIEW-REQUEST-T281.json'
request = json.loads(request_path.read_text())
request['candidate_source_sha256'] = static['candidate_source_sha256']
request['calldata_template_sha256'] = static['calldata_template_sha256']
request['gas_rules'] = rules
request['gas_rules_sha256'] = rules_sha
request['runtime_sha256'] = static['runtime_sha256']
request_path.write_text(json.dumps(request, indent=2, sort_keys=True)+'\n')
paths = set(FIXED)
paths.update(str(p.relative_to(ROOT)) for p in (ROOT/'tests').glob('*.py'))
paths.update(str(p.relative_to(ROOT)) for p in (ROOT/'gas-evidence').rglob('*')
             if p.is_file() and 't281-test-run' not in p.parts)
entries = []
for rel in sorted(paths):
    blob = (ROOT/rel).read_bytes()
    entries.append({'path': rel, 'sha256': hashlib.sha256(blob).hexdigest(), 'size_bytes': len(blob)})
closure = hashlib.sha256(json.dumps(entries, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
manifest = {
    'baseline_manifest': 'SOURCE-MANIFEST-T045-FINAL.json',
    'baseline_manifest_sha256': '6462c8078f7eb1c8b2af2d297ffbbf85d31cebe18458bbbc431ab4730fa40788',
    'excluded_runtime_test_artifact_directories': ['.git', '.pytest_cache', '__pycache__', 'test-artifacts'],
    'files': entries,
    'schema': 'rh-early-smoke-source-manifest/v1',
    'self_sha_excluded': True,
    'source_closure_sha256': closure,
    'task_id': 'T273-NONSUBMITTED-CHECKSUM',
}
(ROOT/MANIFEST).write_text(json.dumps(manifest, indent=2, sort_keys=True)+'\n')
print(json.dumps({'manifest': MANIFEST, 'entries': len(entries), 'source_closure_sha256': closure}, sort_keys=True))
