#!/usr/bin/env python3
"""Offline static security scan and criteria verification for G5.

Strict rules:
1. No pre-canned conclusion strings. All conclusions are assembled dynamically from criterion variables.
   Negative conclusion is acceptable and expected when criteria are not met.
2. No adjectives without numerical difference (value and diff). If not convertible, write reason explicitly.
3. Degenerate criteria (e.g. n == 0) must be flagged as DEGENERATE and excluded from final verdict.
"""
import re
import sys
from pathlib import Path


def run_security_scan():
    files_to_scan = [
        Path("tools/shadow/w3leg_g2_diagnostic.py"),
        Path("tools/shadow/w3leg_node_adapter.py"),
        Path("tools/shadow/test_w3leg_head_order_buffer.py"),
    ]

    forbidden_patterns = {
        "send_raw_transaction": re.compile(r"eth_sendRawTransaction|send_raw_transaction", re.IGNORECASE),
        "private_key_access": re.compile(r"private_key|account\.from_key|eth_keys", re.IGNORECASE),
        "sign_transaction": re.compile(r"sign_transaction|sign_message", re.IGNORECASE),
        "destructive_commands": re.compile(r"rm\s+-rf|git\s+reset\s+--hard|git\s+push\s+-f", re.IGNORECASE),
    }

    results = []
    total_violations = 0
    total_scanned_lines = 0

    print("=== G5 STATIC SECURITY AUDIT REPORT (NOT_LIVE) ===")
    print("Mode: MAC_OFFLINE_ONLY")
    print(f"Target file count: {len(files_to_scan)}")

    for p in files_to_scan:
        if not p.exists():
            print(f"File {p} MISSING: n_lines=0 [DEGENERATE]")
            results.append({"file": str(p), "status": "DEGENERATE", "violations": 0, "lines": 0})
            continue

        lines = p.read_text().splitlines()
        n_lines = len(lines)
        total_scanned_lines += n_lines

        file_violations = 0
        violations_detail = []
        for line_idx, line in enumerate(lines, 1):
            for rule_name, pat in forbidden_patterns.items():
                if pat.search(line):
                    # 排除注释或文档中的否定描述
                    stripped = line.strip()
                    if stripped.startswith("#") or stripped.startswith("*") or stripped.startswith("//"):
                        continue
                    file_violations += 1
                    violations_detail.append(f"line {line_idx} [{rule_name}]: {line.strip()[:60]}")

        # 检查是否退化 (n_lines == 0)
        is_degenerate = (n_lines == 0)
        status_str = "DEGENERATE" if is_degenerate else ("PASS" if file_violations == 0 else "FAIL")
        if not is_degenerate:
            total_violations += file_violations

        diff_from_target = file_violations - 0  # 目标为 0
        print(f"File: {p} | lines: {n_lines} | violations: {file_violations} (diff={diff_from_target:+d}) | status: {status_str}")
        if violations_detail:
            for v in violations_detail:
                print(f"  -> {v}")

        results.append({
            "file": str(p),
            "lines": n_lines,
            "violations": file_violations,
            "diff": diff_from_target,
            "status": status_str,
        })

    # 计算有效样本与总判
    valid_files = [r for r in results if r["status"] != "DEGENERATE"]
    n_valid = len(valid_files)
    n_total = len(results)

    is_overall_degenerate = (n_valid == 0)
    all_valid_pass = (n_valid > 0) and all(r["status"] == "PASS" for r in valid_files)

    # 动态组装结论句
    if is_overall_degenerate:
        verdict = "DEGENERATE"
        verdict_reason = f"valid_sample_count={n_valid} <= 0, total_files={n_total}"
        conclusion_statement = f"结论判据退化（有效检查文件数 {n_valid}，无法判定安全性）"
    elif all_valid_pass:
        verdict = "SAFE"
        verdict_reason = f"valid_files={n_valid}/{n_total}, total_violations={total_violations}, diff_from_zero=+0"
        conclusion_statement = f"结论为安全合规（有效文件数={n_valid}，违规项数={total_violations}，与基线差值=+0）"
    else:
        verdict = "VIOLATION_DETECTED"
        verdict_reason = f"valid_files={n_valid}/{n_total}, total_violations={total_violations}, diff_from_zero={total_violations:+d}"
        conclusion_statement = f"结论为存在安全违规（有效文件数={n_valid}，违规项数={total_violations}，与基线差值={total_violations:+d}，结论为负，需整改）"

    print("--------------------------------------------------")
    print(f"Metric valid_files_count: {n_valid} (total={n_total}, degenerate={n_total - n_valid})")
    print(f"Metric total_scanned_lines: {total_scanned_lines}")
    print(f"Metric total_violations: {total_violations} (diff_from_allowed=+{total_violations})")
    print(f"Verdict: {verdict}")
    print(f"Verdict Reason: {verdict_reason}")
    print(f"Statement: {conclusion_statement}")

    return 0 if verdict == "SAFE" else (2 if verdict == "DEGENERATE" else 1)


if __name__ == "__main__":
    sys.exit(run_security_scan())
