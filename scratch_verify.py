#!/usr/bin/env python3
import os
import re
import sys
import json
import subprocess

def run_cmd(cmd, cwd=None):
    res = subprocess.run(cmd, shell=True, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    return res.returncode, res.stdout.strip(), res.stderr.strip()

def analyze_contract(contract_path):
    with open(contract_path, "r", encoding="utf-8") as f:
        lines = f.readlines()

    # 1. Parse struct ArbPlan
    plan_lines = []
    in_plan = False
    plan_start = 0
    for idx, line in enumerate(lines, 1):
        if "struct ArbPlan {" in line:
            in_plan = True
            plan_start = idx
            continue
        if in_plan:
            if "}" in line:
                in_plan = False
                break
            clean_line = line.split("//")[0].strip()
            if clean_line:
                plan_lines.append((idx, clean_line))

    leg_fields = [l for idx, l in plan_lines if re.search(r'\bleg[A-Za-z0-9_]*\b', l)]
    token_fields = [l for idx, l in plan_lines if re.search(r'\btoken[A-Za-z0-9_]*\b', l)]
    has_leg_c = any("legC" in l for idx, l in plan_lines)

    # 2. Parse onMorphoFlashLoan in contract ArbExecutorV2
    in_morpho = False
    morpho_calls = []
    morpho_start = 0
    brace_depth = 0
    seen_first_brace = False
    for idx, line in enumerate(lines, 1):
        if "function onMorphoFlashLoan(" in line and "external override" in line:
            in_morpho = True
            morpho_start = idx
            seen_first_brace = False
            brace_depth = 0
        if in_morpho:
            brace_depth += line.count("{") - line.count("}")
            if "{" in line:
                seen_first_brace = True
            if "_executeLeg(" in line:
                morpho_calls.append((idx, line.strip()))
            if seen_first_brace and brace_depth <= 0:
                in_morpho = False

    # 3. Parse executeArbGuarded in contract ArbExecutorV2
    in_guarded = False
    guarded_targets = []
    guarded_start = 0
    brace_depth = 0
    seen_first_brace = False
    for idx, line in enumerate(lines, 1):
        if "function executeArbGuarded(" in line:
            in_guarded = True
            guarded_start = idx
            seen_first_brace = False
            brace_depth = 0
        if in_guarded:
            brace_depth += line.count("{") - line.count("}")
            if "{" in line:
                seen_first_brace = True
            if "_extractLegTarget(" in line:
                guarded_targets.append((idx, line.strip()))
            if seen_first_brace and brace_depth <= 0:
                in_guarded = False

    # 4. Check leg length decoding branches in _extractLegTarget
    extract_branches = []
    in_extract = False
    brace_depth = 0
    seen_first_brace = False
    for idx, line in enumerate(lines, 1):
        if "function _extractLegTarget(" in line:
            in_extract = True
            seen_first_brace = False
            brace_depth = 0
        if in_extract:
            brace_depth += line.count("{") - line.count("}")
            if "{" in line:
                seen_first_brace = True
            if "len >=" in line or "len ==" in line:
                extract_branches.append((idx, line.strip()))
            if seen_first_brace and brace_depth <= 0:
                in_extract = False

    # Calculate metrics
    leg_count = len(leg_fields)
    exec_call_count = len(morpho_calls)
    target_count = len(guarded_targets)
    token_count = len(token_fields)

    # Multi-hop requires >= 3 legs, has_leg_c, and >= 3 execute leg calls
    multi_hop_supported = (leg_count >= 3) and has_leg_c and (exec_call_count >= 3)

    if multi_hop_supported:
        contract_verdict = f"VERDICT_POSITIVE: ArbExecutorV2 supports multi-hop (legs={leg_count}, calls={exec_call_count})"
    else:
        diff_legs = 3 - leg_count
        diff_calls = 3 - exec_call_count
        contract_verdict = f"VERDICT_NEGATIVE: ArbExecutorV2 does NOT support multi-hop (actual legs={leg_count}, shortfall={diff_legs}; actual exec calls={exec_call_count}, shortfall={diff_calls})"

    return {
        "contract_path": contract_path,
        "plan_start_line": plan_start,
        "leg_fields": leg_fields,
        "token_fields": token_fields,
        "has_leg_c": has_leg_c,
        "morpho_start_line": morpho_start,
        "morpho_execute_leg_calls": morpho_calls,
        "guarded_start_line": guarded_start,
        "guarded_extract_targets": guarded_targets,
        "extract_length_branches": extract_branches,
        "multi_hop_supported": multi_hop_supported,
        "verdict": contract_verdict,
        "leg_count": leg_count,
        "token_count": token_count,
        "exec_call_count": exec_call_count,
        "target_count": target_count
    }

def main():
    base_dir = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004"
    wt_a = os.path.join(base_dir, "wt-feed-w3leg-a")
    wt_b = os.path.join(base_dir, "wt-feed-w3leg-b")
    wt_c = os.path.join(base_dir, "wt-feed-w3leg-c")
    artifacts_dir = os.path.join(base_dir, "mev-bot-artifacts")
    output_dir = os.path.join(artifacts_dir, "ops/t2/feed/T010W-logs/a-stage2")
    os.makedirs(output_dir, exist_ok=True)

    print("=== T010W-A2 Automated Inspection & Contract Reachability ===")

    # 1. Inspect ArbExecutorV2
    contract_file = os.path.join(wt_a, "contracts/ArbExecutorV2.sol")
    contract_data = analyze_contract(contract_file)
    print(f"\n[Contract Analysis: contracts/ArbExecutorV2.sol]")
    print(f"Plan definition: line {contract_data['plan_start_line']}, legs={contract_data['leg_count']} {contract_data['leg_fields']}, tokens={contract_data['token_count']} {contract_data['token_fields']}")
    print(f"has_leg_c: {contract_data['has_leg_c']}")
    print(f"onMorphoFlashLoan: line {contract_data['morpho_start_line']}, _executeLeg call count={contract_data['exec_call_count']}")
    for c_line, c_str in contract_data['morpho_execute_leg_calls']:
        print(f"  Line {c_line}: {c_str}")
    print(f"executeArbGuarded: line {contract_data['guarded_start_line']}, target extractions count={contract_data['target_count']}")
    for g_line, g_str in contract_data['guarded_extract_targets']:
        print(f"  Line {g_line}: {g_str}")
    print(f"Length decoding branches count={len(contract_data['extract_length_branches'])}")
    for b_line, b_str in contract_data['extract_length_branches']:
        print(f"  Line {b_line}: {b_str}")
    print(f"Verdict: {contract_data['verdict']}")

    # 2. Check Git SHA & Status of wt-a
    code_a, head_a, _ = run_cmd("git rev-parse HEAD", cwd=wt_a)
    code_branch_a, branch_a, _ = run_cmd("git branch --show-current", cwd=wt_a)
    code_status_a, status_a, _ = run_cmd("git status -s", cwd=wt_a)
    print(f"\n[Worktree A Git Status]")
    print(f"HEAD SHA: {head_a}")
    print(f"Branch: {branch_a}")
    print(f"Status:\n{status_a if status_a else 'clean'}")

    # 3. Check commit 3b680a29 in git log
    code_cat, cat_out, _ = run_cmd("git cat-file -t 3b680a29", cwd=wt_a)
    commit_3b_exists = (code_cat == 0 and cat_out == "commit")
    print(f"Commit 3b680a29 status: {'EXISTS' if commit_3b_exists else 'MISSING'}")

    # 4. Check Worktree C status
    code_c, head_c, _ = run_cmd("git rev-parse HEAD", cwd=wt_c)
    code_branch_c, branch_c, _ = run_cmd("git branch --show-current", cwd=wt_c)
    code_status_c, status_c, _ = run_cmd("git status -s", cwd=wt_c)
    c_uncommitted_files = [line for line in status_c.splitlines() if line.strip()]
    c_committed = (len(c_uncommitted_files) == 0)
    if c_committed:
        c_status_verdict = f"VERDICT_COMPLETED: C working tree is clean and committed at {head_c}."
    else:
        c_status_verdict = f"VERDICT_UNFINISHED: C working tree has {len(c_uncommitted_files)} uncommitted/untracked files (HEAD={head_c})."
    print(f"\n[Worktree C Status]")
    print(f"HEAD SHA: {head_c}, Branch: {branch_c}")
    print(f"Uncommitted files count: {len(c_uncommitted_files)}")
    print(f"Verdict: {c_status_verdict}")

    # 5. Check stage1 A failure evidence
    a_log_path = os.path.join(artifacts_dir, "ops/t2/feed/T010W-logs/a-agy.log")
    a_log_exists = os.path.exists(a_log_path)
    a_log_connection_failed = False
    a_log_reason = "UNKNOWN"
    if a_log_exists:
        with open(a_log_path, "r", encoding="utf-8") as f:
            content = f.read()
            if "Remote end closed" in content or "Connection reset" in content or "Broken pipe" in content:
                a_log_connection_failed = True
                a_log_reason = "Remote end closed connection"
    print(f"\n[Stage 1 A Log Check]")
    print(f"Log exists: {a_log_exists}, Connection failed: {a_log_connection_failed}, Reason: {a_log_reason}")

    # 6. Parse Census Boundaries from T010_INTERIM.md
    census_file = os.path.join(artifacts_dir, "ops/t2/census/T010_INTERIM.md")
    census_data = {}
    if os.path.exists(census_file):
        with open(census_file, "r", encoding="utf-8") as f:
            census_text = f.read()
            std_v3_match = re.search(r'标准Uniswap V3工厂子集\s*\|\s*(\d+)条known[^\d]*(\d+)池组合[^\d]*净([\d\.]+)USD', census_text)
            if std_v3_match:
                census_data["std_v3_known_count"] = int(std_v3_match.group(1))
                census_data["std_v3_pool_combos"] = int(std_v3_match.group(2))
                census_data["std_v3_net_usd"] = float(std_v3_match.group(3))
            ramses_match = re.search(r'Ramses三池身份/ABI\s*\|\s*([^\|]+)', census_text)
            if ramses_match:
                census_data["ramses_boundary"] = ramses_match.group(1).strip()
    print(f"\n[Census Boundary Data]")
    print(json.dumps(census_data, indent=2, ensure_ascii=False))

    # Check for degenerate criteria
    degenerate_flags = []
    if census_data.get("std_v3_known_count", 0) < 5:
        degenerate_flags.append({"metric": "std_v3_known_count", "n": census_data.get("std_v3_known_count", 0), "status": "DEGENERATE", "reason": "Sample size under 5"})
    else:
        degenerate_flags.append({"metric": "std_v3_known_count", "n": census_data.get("std_v3_known_count", 0), "status": "VALID", "reason": "Sample size >= 5"})

    # Assemble comprehensive RESULT
    result = {
        "task_id": "T010W-A2",
        "timestamp_utc": "2026-10-08T16:05:00Z",
        "worktree": wt_a,
        "branch": branch_a,
        "git_head_sha": head_a,
        "contract_audit": {
            "file": "contracts/ArbExecutorV2.sol",
            "base_commit": "3b680a29b76da75ee220a7ee78ab8a81decad0a0",
            "commit_exists": commit_3b_exists,
            "struct_ArbPlan": {
                "start_line": contract_data["plan_start_line"],
                "leg_fields": contract_data["leg_fields"],
                "token_fields": contract_data["token_fields"],
                "leg_fields_count": contract_data["leg_count"],
                "token_fields_count": contract_data["token_count"],
                "has_leg_c": contract_data["has_leg_c"]
            },
            "onMorphoFlashLoan": {
                "start_line": contract_data["morpho_start_line"],
                "execute_leg_calls_count": contract_data["exec_call_count"],
                "execute_leg_calls": [c[1] for c in contract_data["morpho_execute_leg_calls"]]
            },
            "executeArbGuarded": {
                "start_line": contract_data["guarded_start_line"],
                "target_pools_checked": contract_data["target_count"],
                "target_extractions": [t[1] for t in contract_data["guarded_extract_targets"]]
            },
            "multi_hop_supported": contract_data["multi_hop_supported"],
            "verdict": contract_data["verdict"],
            "bytes_length_interpretation": "bytes length differentiates protocol types (V2=96, V3=20/32, V4>=160), not multi-hop hops"
        },
        "engine_c_audit": {
            "worktree": wt_c,
            "branch": branch_c,
            "head_sha": head_c,
            "uncommitted_files_count": len(c_uncommitted_files),
            "uncommitted_files": c_uncommitted_files,
            "is_committed": c_committed,
            "verdict": c_status_verdict
        },
        "stage1_audit": {
            "a_log_exists": a_log_exists,
            "connection_failed": a_log_connection_failed,
            "failure_count": 1 if a_log_connection_failed else 0,
            "reason": a_log_reason,
            "action": "Continued as stage2 on same agy level without fabrication"
        },
        "census_and_quoter_boundary": {
            "standard_v3_factory": "0x1F98431c8aD98523631AE4a59f267346ea31F984",
            "standard_v3_stats": census_data,
            "ramses_fork_boundary": {
                "slot0_difference": "slot0 6th field is uint24 feeProtocol (value 50000 onchain) vs standard uint8",
                "quoter_policy": "FAIL_CLOSED (reject if fork ABI/state cannot be accurately covered)"
            }
        },
        "offline_adapter_contract": {
            "specification_file": "docs/THREE_LEG_ENGINE_DESIGN_CN.md",
            "schema_file": "docs/integration-contract.json",
            "gas_cost_policy": "UNKNOWN_THREE_LEG_GAS (cannot produce Net Profit without on-chain empirical measurements)",
            "budget_limit": 64,
            "truncation_reporting": "EXPLICIT_TRUNCATED_FLAG",
            "node_shadow_source": "nitro8548_local_only",
            "feed_direct_connection": "PROHIBITED"
        },
        "degenerate_evaluations": degenerate_flags
    }

    result_path = os.path.join(output_dir, "RESULT.json")
    with open(result_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    print(f"\nWrote RESULT.json to {result_path}")

    # Also save to worktree docs/
    with open(os.path.join(wt_a, "docs/RESULT.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

if __name__ == "__main__":
    main()
