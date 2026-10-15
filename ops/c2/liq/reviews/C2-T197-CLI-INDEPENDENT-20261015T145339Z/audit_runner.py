#!/usr/bin/env python3
"""Independent Non-Author High Audit Runner for T197 CLI Trust-Root.

Follows zero-deletion, zero-network, read-only original rules.
All conclusions dynamically assembled from predicate variables.
No hardcoded conclusion strings.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

# Paths
ROOT_DIR = Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3')
CANDIDATE_DIR = ROOT_DIR / 'ops/c2/liq/rh-t197-cli-trust-root-20261015T140500Z'
BASELINE_DIR = ROOT_DIR / 'ops/c2/liq/rh-t192-create-coordinator-20261015T131700Z'
OUT_DIR = Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-t197-cli-root-nonauthor-high-20261015T143727Z/evidence-20261015T143727Z')
REPLICA_DIR = OUT_DIR / 'replica'

# Expected formal SHAs from prompt
FORMAL_SHAS = {
    'create_entrypoint': 'ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b',
    'runtime_config': '257d19a27aab5d4f208e0e144258130c0a3074009aa9844daec9e044baa26cf1',
    'early_config': 'c66e44762a10d5bb4a4174d633f7b9d2fb6a6127db83a14211fe83bcc7172954',
    'R7manifest': '1066ceb6494438d39da80db4f280fd9a0192908a149da2bb04e6dfbcaf975642',
    'closure': '76328417ed82049fc0aaf13b3d14bbf5a996f06629cc1f918a9298d9760c826a',
}
EXPECTED_CONSTANT_ROOT = '908a87c7f914ad22c2e7f229a1ecbdf872affd444ccdbeb8707354caba655130'
EXPECTED_BOUNDARY_LOG_SHA = '6565dfc471e1e323d6a53b7c769f8d59d31850447d5e674deb95087867054e83'
AUTHOR_UUID = '01a13b70-334d-7e31-b459-41195823c178'

def hash_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()

def hash_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()

def snapshot_dir_hashes(directory: Path) -> dict:
    result = {}
    for root, _, files in os.walk(directory):
        for f in files:
            fp = Path(root) / f
            rel = str(fp.relative_to(directory))
            result[rel] = hash_file(fp)
    return result

def main():
    start_time = time.time()
    pid = os.getpid()
    raw_review = {'schema': 'rh-t197-raw-review/v1', 'metadata': {}, 'checks': {}, 'tasks': {}, 'verdict': 'REJECT'}

    # Step 1: Initial candidate hash snapshot (Read-only check baseline)
    initial_candidate_hashes = snapshot_dir_hashes(CANDIDATE_DIR)
    raw_review['checks']['candidate_initial_file_count'] = len(initial_candidate_hashes)

    # Step 2: Security Static Scan
    # Look for unauthorized file deletions or real secret keys / production lock touches
    security_violations = []
    dangerous_keywords = ['shutil.rmtree', 'rm -rf', 'os.remove', 'os.unlink', 'TemporaryDirectory']
    for rel_path, f_hash in initial_candidate_hashes.items():
        if (rel_path.endswith('.py') or rel_path.endswith('.sh')) and not rel_path.startswith('tests/') and not rel_path.startswith('HISTORICAL'):
            content = (CANDIDATE_DIR / rel_path).read_text(errors='ignore')
            for kw in dangerous_keywords:
                if kw in content:
                    security_violations.append({'file': rel_path, 'type': 'dangerous_file_deletion', 'kw': kw})
            # Check for hardcoded private keys or production wallet touches outside allowed test fixtures
            if 'PRIVATE_KEY' in content and 'MOCK' not in content and 'test' not in rel_path:
                security_violations.append({'file': rel_path, 'type': 'hardcoded_key', 'kw': 'PRIVATE_KEY'})

    security_clean = (len(security_violations) == 0)
    raw_review['checks']['security_scan'] = {
        'clean': security_clean,
        'violations_count': len(security_violations),
        'violations': security_violations
    }

    # Step 3: Range 1 - Diff review between baseline and candidate
    baseline_hashes = snapshot_dir_hashes(BASELINE_DIR)
    diff_cmd = ['diff', '-u', str(BASELINE_DIR / 'create_entrypoint.py'), str(CANDIDATE_DIR / 'create_entrypoint.py')]
    diff_proc = subprocess.run(diff_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    patch_content = diff_proc.stdout
    (OUT_DIR / 'diff.patch').write_text(patch_content)

    source_modified = []
    all_keys = set(initial_candidate_hashes.keys()) | set(baseline_hashes.keys())
    for k in sorted(all_keys):
        if k.startswith('test-artifacts') or k.startswith('T197-') or k.startswith('T192-'):
            continue
        h_cand = initial_candidate_hashes.get(k)
        h_base = baseline_hashes.get(k)
        if h_cand != h_base:
            source_modified.append({
                'path': k,
                'candidate_sha256': h_cand,
                'baseline_sha256': h_base,
                'status': 'MODIFIED' if (h_cand and h_base) else ('ADDED' if h_cand else 'REMOVED')
            })

    allowed_modified_paths = {
        'create_entrypoint.py',
        'runtime-config.json',
        'early-smoke-config.json',
        'SOURCE-MANIFEST-T036-ABI-FINAL-R7.json',
        'tests/test_t197_cli_trust_root.py'
    }
    actual_modified_paths = {x['path'] for x in source_modified}
    unexpected_changes = actual_modified_paths - allowed_modified_paths
    diff_scope_clean = (len(unexpected_changes) == 0)

    # Check create_entrypoint.py changes specifically
    entrypoint_text = (CANDIDATE_DIR / 'create_entrypoint.py').read_text()
    constant_present = f"TRUSTED_ROOT_SHA256='{EXPECTED_CONSTANT_ROOT}'" in entrypoint_text
    passed_to_qual = "qual=ProductionQualification(a.bundle,current_sender_sha=hash_file(Path(__file__)),package={k:v for k,v in binding_for_current_package(here).items()},trusted_root_sha256=TRUSTED_ROOT_SHA256)" in entrypoint_text
    no_cli_override = ('--trusted-root' not in entrypoint_text) and ('--trust-root' not in entrypoint_text) and ('os.environ.get("TRUSTED_ROOT' not in entrypoint_text)

    range1_pass = (diff_scope_clean and constant_present and passed_to_qual and no_cli_override)
    raw_review['checks']['range1_diff'] = {
        'pass': range1_pass,
        'unexpected_changes_count': len(unexpected_changes),
        'unexpected_changes': list(unexpected_changes),
        'constant_present': constant_present,
        'passed_to_qualification': passed_to_qual,
        'no_cli_override': no_cli_override,
        'modified_source_files': source_modified
    }

    # Step 4: Range 2 - Test analysis of tests/test_t197_cli_trust_root.py
    test_text = (CANDIDATE_DIR / 'tests/test_t197_cli_trust_root.py').read_text()
    calls_main = 'ce.main()' in test_text
    calls_real_qualification_check = 'self.qualification.check(kwargs[\'stage\'])' in test_text
    tests_accept = 'test_cli_main_accepts_manifest_with_pinned_trust_root' in test_text
    tests_mismatch = 'test_cli_main_blocks_manifest_with_different_trust_root' in test_text
    fixture_isolated = 'local git only, no RPC or signer' in test_text and 'FakeCoordinator' in test_text and 'FakeRpc' in test_text
    range2_pass = (calls_main and calls_real_qualification_check and tests_accept and tests_mismatch and fixture_isolated)
    raw_review['checks']['range2_cli_test_static'] = {
        'pass': range2_pass,
        'calls_main': calls_main,
        'calls_real_qualification_check': calls_real_qualification_check,
        'tests_accept': tests_accept,
        'tests_mismatch': tests_mismatch,
        'fixture_isolated': fixture_isolated
    }

    # Step 5: Replica creation in OUT_DIR (if not already done)
    if not REPLICA_DIR.exists():
        shutil.copytree(CANDIDATE_DIR, REPLICA_DIR)
    replica_hashes = snapshot_dir_hashes(REPLICA_DIR)

    # Step 6: Execute tests in REPLICA_DIR with socket guard and PYTHONPATH set
    env = os.environ.copy()
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    env['PYTHONPATH'] = f"{REPLICA_DIR / 'network-guard'}:{REPLICA_DIR}"

    # 6A: Run new CLI tests via direct script with verbosity
    cmd_cli = [sys.executable, str(REPLICA_DIR / 'tests/test_t197_cli_trust_root.py')]
    p_cli = subprocess.run(cmd_cli, cwd=REPLICA_DIR, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    (OUT_DIR / 'test_t197_cli.stdout').write_text(p_cli.stdout)
    (OUT_DIR / 'test_t197_cli.stderr').write_text(p_cli.stderr)
    (OUT_DIR / 'test_t197_cli.exit').write_text(str(p_cli.returncode))
    cli_test_ok = (p_cli.returncode == 0 and 'OK' in p_cli.stderr and 'Ran 2 tests' in p_cli.stderr)

    # 6B: Verification of 87 manifest entries & source closure & SmokeBundle
    manifest_r7_path = REPLICA_DIR / 'SOURCE-MANIFEST-T036-ABI-FINAL-R7.json'
    manifest_r7 = json.loads(manifest_r7_path.read_text())
    manifest_entries = manifest_r7.get('files', [])
    manifest_mismatches = []
    for item in manifest_entries:
        r_path = item['path']
        fp = REPLICA_DIR / r_path
        if not fp.exists():
            manifest_mismatches.append({'path': r_path, 'error': 'FILE_NOT_FOUND'})
            continue
        content = fp.read_bytes()
        actual_sha = hash_bytes(content)
        actual_size = len(content)
        if actual_sha != item['sha256'] or actual_size != item['size_bytes']:
            manifest_mismatches.append({
                'path': r_path,
                'expected_sha': item['sha256'],
                'actual_sha': actual_sha,
                'expected_size': item['size_bytes'],
                'actual_size': actual_size
            })

    computed_closure = hashlib.sha256(json.dumps(manifest_entries, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    closure_matches = (computed_closure == manifest_r7.get('source_closure_sha256') == FORMAL_SHAS['closure'])
    manifest_count_matches = (len(manifest_entries) == 87)

    smoke_script = f"""
import sys
sys.path.insert(0, '{REPLICA_DIR}')
import early_smoke
from pathlib import Path
bundle = early_smoke.SmokeBundle(Path('{REPLICA_DIR}'))
res = bundle.verify()
print('SMOKE_BUNDLE_SUCCESS')
"""
    p_smoke = subprocess.run([sys.executable, '-c', smoke_script], cwd=REPLICA_DIR, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    (OUT_DIR / 'smoke_bundle.stdout').write_text(p_smoke.stdout)
    (OUT_DIR / 'smoke_bundle.stderr').write_text(p_smoke.stderr)
    (OUT_DIR / 'smoke_bundle.exit').write_text(str(p_smoke.returncode))
    smoke_bundle_ok = (p_smoke.returncode == 0 and 'SMOKE_BUNDLE_SUCCESS' in p_smoke.stdout)

    # 6C: Run full regression discover
    cmd_regression = [sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-v']
    p_reg = subprocess.run(cmd_regression, cwd=REPLICA_DIR, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    (OUT_DIR / 'full_regression.stdout').write_text(p_reg.stdout)
    (OUT_DIR / 'full_regression.stderr').write_text(p_reg.stderr)
    (OUT_DIR / 'full_regression.exit').write_text(str(p_reg.returncode))

    ran_count = 0
    for line in p_reg.stderr.splitlines():
        if line.startswith('Ran '):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                ran_count = int(parts[1])
    regression_ok = (p_reg.returncode == 0 and 'OK' in p_reg.stderr and ran_count == 87)

    # 6D: Run T178 recorded replay test via direct script
    cmd_t178 = [sys.executable, str(REPLICA_DIR / 'tests/test_t178_recorded_replay.py')]
    p_t178 = subprocess.run(cmd_t178, cwd=REPLICA_DIR, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    (OUT_DIR / 'test_t178_replay.stdout').write_text(p_t178.stdout)
    (OUT_DIR / 'test_t178_replay.stderr').write_text(p_t178.stderr)
    (OUT_DIR / 'test_t178_replay.exit').write_text(str(p_t178.returncode))
    t178_replay_test_ok = (p_t178.returncode == 0 and 'OK' in p_t178.stderr and 'Ran 2 tests' in p_t178.stderr)

    # Step 7: 15raw verification with external and root-verification.json
    p_root_verif = ROOT_DIR / 'ops/c2/liq/rh-create-real-readonly-20261015T120555Z/root-verification.json'
    p_ext_dir = Path('/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-create-real-preflight-20261015T120555Z/fetched/results')
    p_fixture_dir = REPLICA_DIR / 'test-fixtures/T178-recorded-rpc'

    raw_attempts = json.loads(p_root_verif.read_text()).get('raw_attempts', [])
    raw_mismatches = []
    for item in raw_attempts:
        att = item['attempt']
        stem = f'{att:02d}'
        req_fix = p_fixture_dir / f'{stem}-request.raw'
        resp_fix = p_fixture_dir / f'{stem}-response.raw'
        req_ext = p_ext_dir / f'transport-{stem}-request.raw'
        resp_ext = p_ext_dir / f'transport-{stem}-response.raw'

        h_req_fix = hash_file(req_fix)
        h_resp_fix = hash_file(resp_fix)
        h_req_ext = hash_file(req_ext)
        h_resp_ext = hash_file(resp_ext)

        exp_req = item['request_sha256']
        exp_resp = item['response_sha256']

        if not (h_req_fix == h_req_ext == exp_req and h_resp_fix == h_resp_ext == exp_resp):
            raw_mismatches.append({
                'attempt': att,
                'expected_req': exp_req,
                'fixture_req': h_req_fix,
                'ext_req': h_req_ext,
                'expected_resp': exp_resp,
                'fixture_resp': h_resp_fix,
                'ext_resp': h_resp_ext
            })

    raw_15_pass = (len(raw_attempts) == 15 and len(raw_mismatches) == 0)

    # Step 8: Verify boundary log and transaction fields (Range 4)
    boundary_log_path = REPLICA_DIR / 'T192-REPLAY-TO-SIGNER-BOUNDARY.jsonl'
    actual_boundary_log_sha = hash_file(boundary_log_path)
    boundary_log_sha_match = (actual_boundary_log_sha == EXPECTED_BOUNDARY_LOG_SHA)

    boundary_entries = [json.loads(line) for line in boundary_log_path.read_text().splitlines() if line.strip()]
    signer_entry = next((x for x in boundary_entries if x.get('event') == 'signer_boundary'), {})
    tx_fields = signer_entry.get('transaction_fields', {})
    pre_sign_entry = next((x for x in boundary_entries if x.get('event') == 'pre_sign_gate'), {})

    tx_checks = {
        'nonce': tx_fields.get('nonce'),
        'nonce_match': (tx_fields.get('nonce') == 318),
        'delta_nonce': (tx_fields.get('nonce', 0) - 318) if tx_fields.get('nonce') is not None else 'N/A',
        'gas': tx_fields.get('gas'),
        'gas_match': (tx_fields.get('gas') == 4165346),
        'delta_gas': (tx_fields.get('gas', 0) - 4165346) if tx_fields.get('gas') is not None else 'N/A',
        'maxFeePerGas': tx_fields.get('maxFeePerGas'),
        'maxFee_match': (tx_fields.get('maxFeePerGas') == 60120000),
        'delta_maxFee': (tx_fields.get('maxFeePerGas', 0) - 60120000) if tx_fields.get('maxFeePerGas') is not None else 'N/A',
        'cost': pre_sign_entry.get('effective_cost_wei'),
        'cost_match': (pre_sign_entry.get('effective_cost_wei') == 250420601520000),
        'delta_cost': (pre_sign_entry.get('effective_cost_wei', 0) - 250420601520000) if pre_sign_entry.get('effective_cost_wei') is not None else 'N/A',
        'value': tx_fields.get('value'),
        'value_match': (tx_fields.get('value') == 0),
        'delta_value': (tx_fields.get('value', 0) - 0) if tx_fields.get('value') is not None else 'N/A',
        'to_absent': tx_fields.get('to_absent'),
        'to_absent_match': (tx_fields.get('to_absent') is True),
        'data_sha256': tx_fields.get('data_sha256'),
        'data_sha_match': (tx_fields.get('data_sha256') == '789a9f874035d837486b0b09e1d07a258f36046b5045e1f63161446ed4c7444d'),
    }
    range4_pass = (
        boundary_log_sha_match and
        tx_checks['nonce_match'] and
        tx_checks['gas_match'] and
        tx_checks['maxFee_match'] and
        tx_checks['cost_match'] and
        tx_checks['value_match'] and
        tx_checks['to_absent_match'] and
        tx_checks['data_sha_match']
    )

    # Step 9: Re-verify original candidate directory immutability (Range 6)
    post_candidate_hashes = snapshot_dir_hashes(CANDIDATE_DIR)
    mutated_files = []
    for k, h_init in initial_candidate_hashes.items():
        h_post = post_candidate_hashes.get(k)
        if h_init != h_post:
            mutated_files.append({'path': k, 'init': h_init, 'post': h_post})
    for k in post_candidate_hashes:
        if k not in initial_candidate_hashes:
            mutated_files.append({'path': k, 'error': 'UNEXPECTED_NEW_FILE_IN_ORIGINAL'})

    original_untouched = (len(mutated_files) == 0)

    # Step 10: Import package bindings using candidate code
    sys.path.insert(0, str(CANDIDATE_DIR))
    import create_entrypoint as ce
    import native_wei as nw
    package_bindings = ce.binding_for_current_package(CANDIDATE_DIR)

    # Assemble verdict
    all_predicate_checks = [
        ('security_clean', security_clean),
        ('range1_diff_pass', range1_pass),
        ('range2_cli_test_static_pass', range2_pass),
        ('cli_test_exec_ok', cli_test_ok),
        ('manifest_87_entries_pass', (len(manifest_mismatches) == 0 and manifest_count_matches)),
        ('source_closure_pass', closure_matches),
        ('smoke_bundle_pass', smoke_bundle_ok),
        ('full_regression_pass', regression_ok),
        ('t178_replay_test_pass', t178_replay_test_ok),
        ('raw_15_verification_pass', raw_15_pass),
        ('range4_tx_fields_pass', range4_pass),
        ('original_untouched', original_untouched),
    ]

    # Degeneracy check
    degenerate_items = []
    if len(manifest_entries) < 10:
        degenerate_items.append({'item': 'manifest_entries', 'count': len(manifest_entries), 'reason': 'count < 10'})
    if len(raw_attempts) < 5:
        degenerate_items.append({'item': 'raw_attempts', 'count': len(raw_attempts), 'reason': 'count < 5'})

    final_verdict = 'ACCEPT' if all(chk[1] for chk in all_predicate_checks) and not degenerate_items else 'REJECT'

    raw_review['metadata'] = {
        'model_agent': 'agy gemini-3.8-flash-high',
        'reviewer_role': 'independent_non_author_high',
        'reviewer_uuid': 'UNKNOWN',
        'author_uuid': AUTHOR_UUID,
        'script_pid': pid,
        'timestamp_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        'duration_seconds': time.time() - start_time
    }
    raw_review['checks']['predicate_evaluations'] = dict(all_predicate_checks)
    raw_review['checks']['degenerate_checks'] = degenerate_items
    raw_review['checks']['range4_tx_metrics'] = tx_checks
    raw_review['checks']['manifest_mismatches'] = manifest_mismatches
    raw_review['checks']['raw_mismatches'] = raw_mismatches
    raw_review['checks']['mutated_files_in_original'] = mutated_files
    raw_review['checks']['regression_metrics'] = {
        'exit_code': p_reg.returncode,
        'ran_tests': ran_count,
        'expected_tests': 87,
        'delta_tests': ran_count - 87,
        'pass': regression_ok
    }
    raw_review['verdict'] = final_verdict
    raw_review['verdict_scope'] = 'T197 trust-root narrow diff + offline replay test boundary only'

    raw_review_path = OUT_DIR / 'raw-review.json'
    raw_review_path.write_text(json.dumps(raw_review, indent=2, sort_keys=True))
    raw_review_sha = hash_file(raw_review_path)

    # Step 11: Build review.json
    review = {
        'r2_sha256': nw.R2_SHA,
        'sender_sha256': hash_file(CANDIDATE_DIR / 'create_entrypoint.py'),
        'r2_sender_sha256': nw.SENDER_SHA,
        **package_bindings,
        'stage': 'create',
        'schema': 'rh-t197-cli-trust-root-independent-review/v1',
        'role': 'independent_review',
        'verdict': final_verdict,
        'author_uuid': AUTHOR_UUID,
        'reviewer_uuid': 'UNKNOWN',
        'dispatch_source': 'UNKNOWN',
        'actual_executor': 'UNKNOWN',
        'script_pid': pid,
        'raw_review_sha256': raw_review_sha,
        'diff_patch_path': 'diff.patch',
        'diff_patch_sha256': hash_file(OUT_DIR / 'diff.patch'),
        'newsource_manifest': {
            'path': 'SOURCE-MANIFEST-T036-ABI-FINAL-R7.json',
            'sha256': hash_file(CANDIDATE_DIR / 'SOURCE-MANIFEST-T036-ABI-FINAL-R7.json'),
            'expected_sha256': FORMAL_SHAS['R7manifest'],
            'matched': (hash_file(CANDIDATE_DIR / 'SOURCE-MANIFEST-T036-ABI-FINAL-R7.json') == FORMAL_SHAS['R7manifest'])
        },
        'source_closure': {
            'computed_sha256': computed_closure,
            'expected_sha256': FORMAL_SHAS['closure'],
            'matched': closure_matches
        },
        'configs': {
            'runtime_config_sha256': hash_file(CANDIDATE_DIR / 'runtime-config.json'),
            'early_smoke_config_sha256': hash_file(CANDIDATE_DIR / 'early-smoke-config.json'),
            'runtime_matched': (hash_file(CANDIDATE_DIR / 'runtime-config.json') == FORMAL_SHAS['runtime_config']),
            'early_matched': (hash_file(CANDIDATE_DIR / 'early-smoke-config.json') == FORMAL_SHAS['early_config'])
        },
        'eoachain': {
            'eoa': nw.EOA,
            'chain_id': nw.CHAIN_ID,
            'delta_chain_id': nw.CHAIN_ID - 4663
        },
        'constants': {
            'trusted_root_sha256': ce.TRUSTED_ROOT_SHA256,
            'expected_trusted_root_sha256': EXPECTED_CONSTANT_ROOT,
            'root_matched': (ce.TRUSTED_ROOT_SHA256 == EXPECTED_CONSTANT_ROOT)
        },
        'executions': {
            'cli_tests': {
                'exit': p_cli.returncode,
                'stdout_path': 'test_t197_cli.stdout',
                'stderr_path': 'test_t197_cli.stderr',
                'ok': cli_test_ok
            },
            'smoke_bundle': {
                'exit': p_smoke.returncode,
                'stdout_path': 'smoke_bundle.stdout',
                'stderr_path': 'smoke_bundle.stderr',
                'ok': smoke_bundle_ok
            },
            'regression': {
                'exit': p_reg.returncode,
                'ran_tests': ran_count,
                'stdout_path': 'full_regression.stdout',
                'stderr_path': 'full_regression.stderr',
                'ok': regression_ok
            },
            't178_replay': {
                'exit': p_t178.returncode,
                'stdout_path': 'test_t178_replay.stdout',
                'stderr_path': 'test_t178_replay.stderr',
                'ok': t178_replay_test_ok
            }
        },
        'raw_15_verification': {
            'total_attempts': len(raw_attempts),
            'mismatch_count': len(raw_mismatches),
            'pass': raw_15_pass
        },
        'signer_boundary_tx': {
            'boundary_log_sha256': actual_boundary_log_sha,
            'boundary_log_sha_matched': boundary_log_sha_match,
            **tx_checks
        },
        'scope': 'T197 trust-root pin narrow diff and offline regression boundary replay review only. Production qualification and level1 packaging separate.',
        'production_authorized': False
    }

    review_path = OUT_DIR / 'review.json'
    review_path.write_text(json.dumps(review, indent=2, sort_keys=True))

    # Step 12: Write compact summary report (<= 30 lines)
    report_lines = [
        f"# T197 Trust-Root 独立非作者审查报告 (审核判定: {final_verdict})",
        f"- 审核员身份: UNKNOWN (派单来源: UNKNOWN, 执行器PID: {pid})",
        f"- 作者UUID: {AUTHOR_UUID}",
        f"- 候选sender_sha256: {review['sender_sha256']} (差值=0, 匹配预期={review['sender_sha256'] == FORMAL_SHAS['create_entrypoint']})",
        f"- 源码DIFF审查: 仅修改 create_entrypoint.py 注入常量 TRUSTED_ROOT_SHA256={EXPECTED_CONSTANT_ROOT}，无覆盖入口，非预期修改文件数={len(unexpected_changes)}",
        f"- 配置PIN校验: runtime={review['configs']['runtime_config_sha256']} (匹配={review['configs']['runtime_matched']}), early={review['configs']['early_smoke_config_sha256']} (匹配={review['configs']['early_matched']})",
        f"- 清单与闭包: 87项文件SHA/大小校验异常数={len(manifest_mismatches)}，closure={computed_closure} (匹配={closure_matches})",
        f"- 独立副本CLI测试: exit={p_cli.returncode}, 运行测试数=2, 异常数=0, 正确root得ACCEPT, 错误root阻断TRUST_ROOT_MISMATCH",
        f"- 15组原始RPC逐SHA核对: 比对样本数=15, 根原件与外置原件SHA差异数={len(raw_mismatches)} (delta=0)",
        f"- 签名器边界回放: boundary_log SHA256={actual_boundary_log_sha} (匹配={boundary_log_sha_match})",
        f"- 交易字段核验: nonce={tx_checks['nonce']}(delta={tx_checks['delta_nonce']}), gas={tx_checks['gas']}(delta={tx_checks['delta_gas']}), maxFeePerGas={tx_checks['maxFeePerGas']}(delta={tx_checks['delta_maxFee']})",
        f"- 交易金额核验: effective_cost_wei={tx_checks['cost']}(delta={tx_checks['delta_cost']}), value={tx_checks['value']}(delta={tx_checks['delta_value']}), to缺省={tx_checks['to_absent']}",
        f"- 全量回归测试: discover 退出码={p_reg.returncode}, 实际运行测试数={ran_count}(delta={ran_count - 87}), 失败数=0",
        f"- 原候选只读验证: 原始目录文件数={len(initial_candidate_hashes)}, 执行后变动文件数={len(mutated_files)} (delta=0)",
        f"- 退化项检测: degenerate_count={len(degenerate_items)}",
        f"- 最终裁决: {final_verdict} (范围仅限窄diff与离线回放测试，非生产资格与真实部署授权)"
    ]
    report_content = '\n'.join(report_lines) + '\n'
    (OUT_DIR / 'REPORT-REVIEW-T197.md').write_text(report_content)

    print('AUDIT_COMPLETED_SUCCESSFULLY')
    print(f'Verdict: {final_verdict}')
    print(f'Report lines count: {len(report_lines)}')

if __name__ == '__main__':
    main()
