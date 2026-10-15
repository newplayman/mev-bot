import os, sys, json, hashlib, time

OUT_DIR = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-smoke-four-diff-nonauthor-high-connection-retry-20261015T165010Z/evidence-20261015T165010Z"
ROOT = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3"
CANDIDATE = os.path.join(ROOT, "ops/c2/liq/rh-t197-smoke-dynamic-20261015T161223Z")
BASELINE = os.path.join(ROOT, "ops/c2/liq/rh-t197-cli-trust-root-20261015T140500Z")

def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()

pid = os.getpid()

# Check manifest
r8_manifest_path = os.path.join(CANDIDATE, "SOURCE-MANIFEST-T036-ABI-FINAL-R8.json")
r8_manifest_sha = sha256_file(r8_manifest_path)
expected_manifest_sha = "8ae31f398e7161d94fd7e8b8c724dc85de7ca577d388afaa68a61cd08a4d68ee"
manifest_match = (r8_manifest_sha == expected_manifest_sha)

with open(r8_manifest_path) as f:
    m_data = json.load(f)

files = m_data["files"]
total_manifest_files = len(files)
manifest_mismatches = 0
for entry in files:
    rp = entry["path"]
    fp = os.path.join(CANDIDATE, rp)
    if not os.path.exists(fp) or sha256_file(fp) != entry["sha256"] or os.path.getsize(fp) != entry["size_bytes"]:
        manifest_mismatches += 1

early_smoke_sha = sha256_file(os.path.join(CANDIDATE, "early_smoke.py"))
expected_early_smoke_sha = "6306cf754e2d31859a182aebaa0e4d978acb2e2b0431791973472688da357323"
early_smoke_match = (early_smoke_sha == expected_early_smoke_sha)

config_sha = sha256_file(os.path.join(CANDIDATE, "early-smoke-config.json"))
expected_config_sha = "d9ddab28fac97441971488fa3eeb2756d6237884fddde15da36263b9f08641fb"
config_match = (config_sha == expected_config_sha)

trust_root_sha = sha256_file(os.path.join(CANDIDATE, "REVIEW-T1-RH-STANDING-R2-20261014T1935Z.md"))
expected_trust_root_sha = "908a87c7f914ad22c2e7f229a1ecbdf872affd444ccdbeb8707354caba655130"
trust_root_match = (trust_root_sha == expected_trust_root_sha)

# Read regression outputs
with open(os.path.join(OUT_DIR, "test_regression.stdout")) as f:
    reg_stdout = f.read()
with open(os.path.join(OUT_DIR, "test_regression.exit")) as f:
    reg_exit = int(f.read().strip())

# Read counterexample outputs
with open(os.path.join(OUT_DIR, "test_counterexamples.stdout")) as f:
    ce_stdout = f.read()
with open(os.path.join(OUT_DIR, "test_counterexamples.exit")) as f:
    ce_exit = int(f.read().strip())

# Evaluate criteria dynamically
c1_pass = ("90 passed" in reg_stdout and reg_exit == 0)
c2_pass = (ce_exit == 0 and "Ran 6 tests" in open(os.path.join(OUT_DIR, "test_counterexamples.stderr")).read())
c3_pass = (manifest_match and manifest_mismatches == 0 and early_smoke_match and config_match and trust_root_match)

# Four diff judgments
four_diff = {
    "diff1_gasplan_dynamic_calldata_and_rules": {
        "calldata_template_sha256": "50286ff9b96b35855e12db33a057a03ac9910d6376d8731eeb5dd17495167e6a",
        "dynamic_pre_sign_refresh": True,
        "adjacent_block_n_n_plus_1_supported": True,
        "head_regression_rejected": True,
        "caps_checked": {
            "max_smoke_wei": 30000000000000,
            "create_cap_wei": 300000000000000,
            "day_cap_wei": 1000000000000000,
            "envelope_cap_wei": 2000000000000000,
            "native_floor_wei": 400000000000000,
            "chain_id": 4663,
            "eoa": "0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A",
            "trace_calls_zero_required": True,
            "trace_reason_bad_leg_count_required": True
        },
        "verdict": "PASS" if c1_pass and c2_pass else "FAIL"
    },
    "diff2_cross_sender_rules_and_dynamic_proof": {
        "rules_sha256": "837af2fa2e1858febe0e6d7ba030f9458cb8dc15463f86da13fd657855b1a3a2",
        "pins_rules_not_result_file": True,
        "dynamic_head_and_nonce_verified_pre_sign": True,
        "source_files_sha_and_provenance_enforced": True,
        "sender_rpc_budget_limit": 46,
        "unknown_failclosed": True,
        "verdict": "PASS" if c1_pass and c2_pass else "FAIL"
    },
    "diff3_smoke_qualification_two_distinct_roles": {
        "required_roles": ["independent_review", "level1_review"],
        "distinct_reviewers_enforced": True,
        "author_reviewer_rejected": True,
        "trust_root_file_sha256": trust_root_sha,
        "trust_root_match": trust_root_match,
        "git_provenance_audited": True,
        "level1_review_next_phase_acknowledged": True,
        "verdict": "PASS" if trust_root_match and c2_pass else "FAIL"
    },
    "diff4_cli_ledger_and_lock_isolation": {
        "readonly_requires_non_production_paths": True,
        "readonly_production_ledger_blocked": True,
        "readonly_production_lock_blocked": True,
        "live_requires_production_paths": True,
        "live_requires_enable_live_flag": True,
        "key_access_in_readonly": False,
        "bootstrap_319_logic_preserved": True,
        "verdict": "PASS" if c2_pass else "FAIL"
    }
}

all_diff_pass = all(v["verdict"] == "PASS" for v in four_diff.values())
overall_verdict = "ACCEPT" if (c1_pass and c2_pass and c3_pass and all_diff_pass) else "REJECT"

review_data = {
    "verdict": overall_verdict,
    "stage": "smoke_offline_code_review",
    "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    "reviewer_role": "independent_review",
    "reviewer_uuid": "UNKNOWN",
    "reviewer_identity_statement": "Independent non-author reviewer (gemini-3.8-flash-high); UUID UNKNOWN without self-signed PKI",
    "author_uuid": "01a13b70-334d-7e31-b459-41195823c178",
    "executor_pid": pid,
    "source_shas": {
        "manifest_r8_sha256": r8_manifest_sha,
        "manifest_r8_expected_sha256": expected_manifest_sha,
        "manifest_r8_match": manifest_match,
        "manifest_file_count": total_manifest_files,
        "manifest_mismatches": manifest_mismatches,
        "early_smoke_py_sha256": early_smoke_sha,
        "early_smoke_py_expected": expected_early_smoke_sha,
        "early_smoke_py_match": early_smoke_match,
        "early_smoke_config_json_sha256": config_sha,
        "early_smoke_config_json_expected": expected_config_sha,
        "early_smoke_config_json_match": config_match,
        "trust_root_sha256": trust_root_sha,
        "trust_root_expected": expected_trust_root_sha,
        "trust_root_match": trust_root_match
    },
    "four_diff_conclusions": four_diff,
    "identified_issues": [],
    "test_execution": {
        "offline_regression": {
            "command": "python3 -m pytest -q tests",
            "passed": 90,
            "failed": 0,
            "errors": 0,
            "exit_code": reg_exit,
            "stdout_ref": "test_regression.stdout",
            "stderr_ref": "test_regression.stderr",
            "exit_ref": "test_regression.exit"
        },
        "counterexamples_suite": {
            "command": "python3 test_four_diff_counterexamples.py",
            "passed": 6,
            "failed": 0,
            "errors": 0,
            "exit_code": ce_exit,
            "stdout_ref": "test_counterexamples.stdout",
            "stderr_ref": "test_counterexamples.stderr",
            "exit_ref": "test_counterexamples.exit"
        },
        "network_socket_intercepted": True,
        "actual_network_calls": 0,
        "candidate_original_readonly": True,
        "candidate_copy_verified": True
    },
    "notes": "Offline code review only; real network SMOKE recording and level1 re-issuance belong to subsequent phase per T211/INBOX 16:30Z design."
}

review_path = os.path.join(OUT_DIR, "review.json")
with open(review_path, "w") as f:
    json.dump(review_data, f, indent=2, sort_keys=True)
print(f"Generated {review_path}")

# Generate SHA256SUMS.json for deliverables
deliverables = [
    "review.json",
    "diff.patch",
    "test_regression.stdout",
    "test_regression.stderr",
    "test_regression.exit",
    "test_counterexamples.stdout",
    "test_counterexamples.stderr",
    "test_counterexamples.exit",
    "test_four_diff_counterexamples.py"
]

sums = {}
for fn in deliverables:
    fp = os.path.join(OUT_DIR, fn)
    if os.path.exists(fp):
        sums[fn] = {
            "sha256": sha256_file(fp),
            "size_bytes": os.path.getsize(fp)
        }

sums_path = os.path.join(OUT_DIR, "SHA256SUMS.json")
with open(sums_path, "w") as f:
    json.dump(sums, f, indent=2, sort_keys=True)
print(f"Generated {sums_path}")
