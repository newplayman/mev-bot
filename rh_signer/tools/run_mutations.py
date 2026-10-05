#!/usr/bin/env python3
"""
rh_signer/tools/run_mutations.py

Mutation testing harness for rh_signer critical rules (F7 / G2).
Replaces specific boundary/comparison expressions in src/signer.rs and src/abi.rs,
compiles the tests, runs the test suite, and verifies that each mutant is KILLED (tests fail).
Classifies mutants as:
- KILLED: tests compiled and failed
- SURVIVED: tests compiled and passed (failure)
- COMPILE_ERROR: code failed to compile (failure, NOT counted as killed)

Restores the original file after each mutant.
Strictly adheres to Anti-Fabrication:
- Conclusion sentences dynamically assembled from counter variables.
- All numbers, ratios, and outputs directly computed from execution results.
"""

import argparse
import os
import subprocess
import sys
import time

MUTANTS = [
    {
        "id": "MUT-01",
        "file": "src/signer.rs",
        "category": "gas limit upper bound",
        "target": "gas > self.max_gas_limit",
        "mutant": "gas >= self.max_gas_limit",
        "desc": "Off-by-one: rejects valid gas == max_gas_limit",
    },
    {
        "id": "MUT-02",
        "file": "src/signer.rs",
        "category": "gas limit lower bound",
        "target": "if gas == 0 ||",
        "mutant": "if false ||",
        "desc": "Allows gas == 0",
    },
    {
        "id": "MUT-03",
        "file": "src/signer.rs",
        "category": "max fee upper bound",
        "target": "max_fee > self.max_fee_per_gas",
        "mutant": "max_fee >= self.max_fee_per_gas",
        "desc": "Off-by-one: rejects valid max_fee == max_fee_per_gas",
    },
    {
        "id": "MUT-04",
        "file": "src/signer.rs",
        "category": "max fee lower bound",
        "target": "max_fee == 0",
        "mutant": "false",
        "desc": "Allows max_fee == 0",
    },
    {
        "id": "MUT-05",
        "file": "src/signer.rs",
        "category": "priority fee vs fee bound",
        "target": "max_prio > max_fee",
        "mutant": "max_prio >= max_fee",
        "desc": "Off-by-one: rejects valid max_prio == max_fee",
    },
    {
        "id": "MUT-06",
        "file": "src/signer.rs",
        "category": "priority fee vs fee check",
        "target": "if max_prio > max_fee {",
        "mutant": "if false {",
        "desc": "Allows max_prio > max_fee",
    },
    {
        "id": "MUT-07",
        "file": "src/signer.rs",
        "category": "nonce range bound",
        "target": "obj[\"nonce\"].as_u64().is_none()",
        "mutant": "false",
        "desc": "Allows negative or invalid nonce",
    },
    {
        "id": "MUT-08",
        "file": "src/signer.rs",
        "category": "deadline expired bound",
        "target": "dl <= now",
        "mutant": "dl < now",
        "desc": "Allows deadline == now",
    },
    {
        "id": "MUT-09",
        "file": "src/signer.rs",
        "category": "deadline horizon bound",
        "target": "dl > now + self.max_deadline_horizon_s as f64",
        "mutant": "dl >= now + self.max_deadline_horizon_s as f64",
        "desc": "Off-by-one: rejects deadline == now + horizon",
    },
    {
        "id": "MUT-10",
        "file": "src/signer.rs",
        "category": "current block sanity",
        "target": "current_block <= L2_BLOCK_SANITY_MIN as i64",
        "mutant": "current_block < L2_BLOCK_SANITY_MIN as i64",
        "desc": "Allows current_block == L2_BLOCK_SANITY_MIN",
    },
    {
        "id": "MUT-11",
        "file": "src/signer.rs",
        "category": "maxBlockNumber expired bound",
        "target": "mb <= current_block",
        "mutant": "mb < current_block",
        "desc": "Allows maxBlockNumber == current_block",
    },
    {
        "id": "MUT-12",
        "file": "src/signer.rs",
        "category": "maxBlockNumber horizon bound",
        "target": "mb > max_block_allowed",
        "mutant": "mb >= max_block_allowed",
        "desc": "Off-by-one: rejects maxBlockNumber == max_block_allowed",
    },
    {
        "id": "MUT-13",
        "file": "src/signer.rs",
        "category": "amountIn lower bound",
        "target": "plan.amount_in == 0",
        "mutant": "false",
        "desc": "Allows amountIn == 0",
    },
    {
        "id": "MUT-14",
        "file": "src/signer.rs",
        "category": "amountIn cap upper bound",
        "target": "plan.amount_in > cap",
        "mutant": "plan.amount_in >= cap",
        "desc": "Off-by-one: rejects amountIn == cap",
    },
    {
        "id": "MUT-15",
        "file": "src/signer.rs",
        "category": "minProfit lower bound",
        "target": "plan.min_profit == 0",
        "mutant": "false",
        "desc": "Allows minProfit == 0",
    },
    {
        "id": "MUT-16",
        "file": "src/signer.rs",
        "category": "guards count empty bound",
        "target": "guards.is_empty()",
        "mutant": "false",
        "desc": "Allows guards count == 0",
    },
    {
        "id": "MUT-17",
        "file": "src/signer.rs",
        "category": "guards count upper bound",
        "target": "guards.len() > 4",
        "mutant": "guards.len() > 5",
        "desc": "Allows 5 guards",
    },
    {
        "id": "MUT-18",
        "file": "src/signer.rs",
        "category": "guard lo/hi bound",
        "target": "g.lo > g.hi",
        "mutant": "g.lo >= g.hi",
        "desc": "Off-by-one: rejects valid lo == hi",
    },
    {
        "id": "MUT-19",
        "file": "src/signer.rs",
        "category": "guard which kind 1 bound",
        "target": "g.which != 0 && g.which != 1",
        "mutant": "g.which > 2",
        "desc": "Allows invalid which == 2 for kind 1",
    },
    {
        "id": "MUT-20",
        "file": "src/signer.rs",
        "category": "guard which kind 2 bound",
        "target": 'if g.which != 0 {\n                        return Err(SignRefused("guard which must be 0 for kind 2".into()));\n                    }',
        "mutant": "// kind 2 which check bypassed",
        "desc": "Allows invalid which != 0 for kind 2",
    },
    {
        "id": "MUT-21",
        "file": "src/signer.rs",
        "category": "direction allowed values",
        "target": "plan.direction != 1 && plan.direction != 2",
        "mutant": "false",
        "desc": "Allows direction 0 or 3",
    },
    {
        "id": "MUT-22",
        "file": "src/signer.rs",
        "category": "chainId check",
        "target": 'obj["chainId"].as_u64() != Some(CHAIN_ID)',
        "mutant": "false",
        "desc": "Allows invalid chainId",
    },
    {
        "id": "MUT-23",
        "file": "src/signer.rs",
        "category": "value == 0 check",
        "target": 'obj["value"].as_i64() != Some(0) && obj["value"].as_u64() != Some(0)',
        "mutant": "false",
        "desc": "Allows non-zero value",
    },
    {
        "id": "MUT-24",
        "file": "src/signer.rs",
        "category": "selector validation",
        "target": '!sel.eq_ignore_ascii_case("0x5e24f239") && !sel.eq_ignore_ascii_case("0x38c73b70")',
        "mutant": "false",
        "desc": "Allows invalid selector",
    },
    {
        "id": "MUT-25",
        "file": "src/signer.rs",
        "category": "token quote whitelist",
        "target": "!self.allowed_tokens.contains(&plan.token_quote)",
        "mutant": "false",
        "desc": "Allows unwhitelisted tokenQuote",
    },
    {
        "id": "MUT-26",
        "file": "src/signer.rs",
        "category": "pool whitelist",
        "target": "!self.allowed_pools.contains(&pool_a.to_lowercase())",
        "mutant": "false",
        "desc": "Allows unwhitelisted poolA",
    },
    {
        "id": "MUT-27",
        "file": "src/signer.rs",
        "category": "recovered signer address check",
        "target": "recovered_addr != self.key.ethereum_address()",
        "mutant": "recovered_addr == self.key.ethereum_address()",
        "desc": "Inverted check: rejects valid recovered signer address",
    },
    {
        "id": "MUT-28",
        "file": "src/signer.rs",
        "category": "canonical form check",
        "target": 'format!("0x{}", hex::encode(&canon_guarded)).to_lowercase()\n            != calldata_hex.to_lowercase()',
        "mutant": 'format!("0x{}", hex::encode(&canon_guarded)).to_lowercase()\n            == calldata_hex.to_lowercase()',
        "desc": "Inverted check: rejects canonical guarded calldata",
    },
    {
        "id": "MUT-29",
        "file": "src/signer.rs",
        "category": "recovered signer address check deleted",
        "target": 'if recovered_addr != self.key.ethereum_address() {\n            return Err(SignRefused("recovered signer address does not match expected address".into()));\n        }',
        "mutant": "// check deleted",
        "desc": "Deleted check: omits post-sign recovered address comparison entirely",
    },
    {
        "id": "MUT-30",
        "file": "src/signer.rs",
        "category": "recovered signer address block deleted",
        "target": 'let recovered_vk = k256::ecdsa::VerifyingKey::recover_from_prehash(&sighash, &sig, recid)\n            .map_err(|_| SignRefused("recovered signer address does not match expected address".into()))?;\n        let encoded_point = recovered_vk.to_encoded_point(false);\n        let pub_bytes = encoded_point.as_bytes().get(1..).ok_or_else(|| {\n            SignRefused("recovered signer address does not match expected address".into())\n        })?;\n        let pub_hash = keccak256(pub_bytes);\n        let recovered_addr: [u8; 20] = pub_hash.get(12..32)\n            .and_then(|s| s.try_into().ok())\n            .ok_or_else(|| SignRefused("recovered signer address does not match expected address".into()))?;\n        if recovered_addr != self.key.ethereum_address() {\n            return Err(SignRefused("recovered signer address does not match expected address".into()));\n        }',
        "mutant": "// entire recovery block deleted",
        "desc": "Deleted block: omits signature recovery and address verification entirely",
    },
    # G2 additions:
    {
        "id": "MUT-31",
        "file": "src/signer.rs",
        "category": "pool whitelist legB",
        "target": 'if !self.allowed_pools.contains(&pool_b.to_lowercase()) {\n            return Err(SignRefused("legB pool is not whitelisted".into()));\n        }',
        "mutant": "// legB pool whitelist check removed",
        "desc": "Allows unwhitelisted poolB",
    },
    {
        "id": "MUT-32",
        "file": "src/signer.rs",
        "category": "to address check",
        "target": 'if to.to_lowercase() != self.executor_hex.to_lowercase() {\n            return Err(SignRefused(\n                "to must be the pinned ArbExecutorV1 address".into(),\n            ));\n        }',
        "mutant": "// to comparison removed",
        "desc": "Allows tx.to != pinned executor address",
    },
    {
        "id": "MUT-33",
        "file": "src/signer.rs",
        "category": "tx json extra keys check",
        "target": 'if obj.len() != expected_keys.len()\n            || !expected_keys.iter().all(|k| obj.contains_key(*k))\n        {\n            return Err(SignRefused(\n                "tx has unexpected fields (accessList and extra keys are not allowed)".into(),\n            ));\n        }',
        "mutant": "// extra-keys check removed",
        "desc": "Allows unexpected fields in tx JSON",
    },
    {
        "id": "MUT-34",
        "file": "src/signer.rs",
        "category": "sim_calldata consistency legA",
        "target": 'if plan.leg_a != sim_plan.leg_a {\n            return Err(SignRefused(\n                "plan in guarded calldata does not match simulation plan: legA".into(),\n            ));\n        }',
        "mutant": "// sim_plan legA consistency check removed",
        "desc": "Allows sim_calldata legA mismatch",
    },
    {
        "id": "MUT-35",
        "file": "src/signer.rs",
        "category": "sim_calldata consistency legB",
        "target": 'if plan.leg_b != sim_plan.leg_b {\n            return Err(SignRefused(\n                "plan in guarded calldata does not match simulation plan: legB".into(),\n            ));\n        }',
        "mutant": "// sim_plan legB consistency check removed",
        "desc": "Allows sim_calldata legB mismatch",
    },
    {
        "id": "MUT-36",
        "file": "src/signer.rs",
        "category": "sim_calldata consistency tokenQuote",
        "target": 'if plan.token_quote != sim_plan.token_quote {\n            return Err(SignRefused(\n                "plan in guarded calldata does not match simulation plan: tokenQuote".into(),\n            ));\n        }',
        "mutant": "// sim_plan tokenQuote consistency check removed",
        "desc": "Allows sim_calldata tokenQuote mismatch",
    },
    {
        "id": "MUT-37",
        "file": "src/signer.rs",
        "category": "sim_calldata consistency tokenBase",
        "target": 'if plan.token_base != sim_plan.token_base {\n            return Err(SignRefused(\n                "plan in guarded calldata does not match simulation plan: tokenBase".into(),\n            ));\n        }',
        "mutant": "// sim_plan tokenBase consistency check removed",
        "desc": "Allows sim_calldata tokenBase mismatch",
    },
    {
        "id": "MUT-38",
        "file": "src/signer.rs",
        "category": "sim_calldata consistency direction",
        "target": 'if plan.direction != sim_plan.direction {\n            return Err(SignRefused(\n                "plan in guarded calldata does not match simulation plan: direction".into(),\n            ));\n        }',
        "mutant": "// sim_plan direction consistency check removed",
        "desc": "Allows sim_calldata direction mismatch",
    },
    {
        "id": "MUT-39",
        "file": "src/signer.rs",
        "category": "sim_calldata consistency amountIn",
        "target": 'if plan.amount_in != sim_plan.amount_in {\n            return Err(SignRefused(\n                "plan in guarded calldata does not match simulation plan: amountIn".into(),\n            ));\n        }',
        "mutant": "// sim_plan amountIn consistency check removed",
        "desc": "Allows sim_calldata amountIn mismatch",
    },
    {
        "id": "MUT-40",
        "file": "src/signer.rs",
        "category": "sim_calldata consistency minProfit",
        "target": 'if plan.min_profit != sim_plan.min_profit {\n            return Err(SignRefused(\n                "plan in guarded calldata does not match simulation plan: minProfit".into(),\n            ));\n        }',
        "mutant": "// sim_plan minProfit consistency check removed",
        "desc": "Allows sim_calldata minProfit mismatch",
    },
    {
        "id": "MUT-41",
        "file": "src/signer.rs",
        "category": "sim_calldata consistency deadline",
        "target": 'if plan.deadline != sim_plan.deadline {\n            return Err(SignRefused(\n                "plan in guarded calldata does not match simulation plan: deadline".into(),\n            ));\n        }',
        "mutant": "// sim_plan deadline consistency check removed",
        "desc": "Allows sim_calldata deadline mismatch",
    },
    {
        "id": "MUT-42",
        "file": "src/signer.rs",
        "category": "sim_calldata consistency maxBlockNumber",
        "target": 'if plan.max_block_number != sim_plan.max_block_number {\n            return Err(SignRefused(\n                "plan in guarded calldata does not match simulation plan: maxBlockNumber".into(),\n            ));\n        }',
        "mutant": "// sim_plan maxBlockNumber consistency check removed",
        "desc": "Allows sim_calldata maxBlockNumber mismatch",
    },
    {
        "id": "MUT-43",
        "file": "src/signer.rs",
        "category": "F1 duplicate key rejection",
        "target": 'if caps.insert(b, v).is_some() {\n                return Err("max_amount_in_by_token has duplicate keys (case variants of the same address)".to_string());\n            }',
        "mutant": "caps.insert(b, v);",
        "desc": "Allows duplicate case-variant token cap keys",
    },
    {
        "id": "MUT-44",
        "file": "src/signer.rs",
        "category": "F5 checksum requirement",
        "target": 'if !is_checksum_address(executor_address) {\n            return Err("executor_address must be a checksummed address".to_string());\n        }',
        "mutant": "// executor checksum address check removed",
        "desc": "Allows non-checksummed executor address",
    },
]

def compile_tests():
    cmd = [
        "cargo", "test", "--release", "--no-run",
        "--lib",
        "--test", "test_boundaries",
        "--test", "test_regressions",
        "--test", "test_signer",
    ]
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    return p.returncode, p.stdout

def run_tests(skip_patterns=None):
    cmd = [
        "cargo", "test", "--release",
        "--lib",
        "--test", "test_boundaries",
        "--test", "test_regressions",
        "--test", "test_signer",
        "--", "--nocapture"
    ]
    if skip_patterns:
        for pat in skip_patterns:
            cmd.extend(["--skip", pat])
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    return p.returncode, p.stdout

def main():
    parser = argparse.ArgumentParser(description="rh_signer mutation test runner")
    parser.add_argument("--skip", action="append", default=[], help="Skip tests matching pattern in cargo test")
    args = parser.parse_args()

    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    os.chdir(base_dir)

    print(f"[*] Starting mutation run for {len(MUTANTS)} critical rules in rh_signer...")
    if args.skip:
        print(f"[*] Skipping tests matching: {args.skip}")
    start_time = time.time()

    # Step 0: Ensure baseline tests compile and pass
    comp_ret, comp_out = compile_tests()
    if comp_ret != 0:
        print("[!] Baseline test suite failed to compile! Cannot run mutation testing.")
        print(comp_out)
        sys.exit(1)

    ret, out = run_tests(args.skip)
    if ret != 0:
        print("[!] Baseline test suite failed! Cannot run mutation testing.")
        print(out)
        sys.exit(1)
    print("[+] Baseline test suite passes (0 mutants active).")

    results = []
    total = len(MUTANTS)
    killed = 0
    survived = 0
    compile_errors = 0

    if total == 0:
        print("[!] DEGENERATE: total mutants is 0!")
        sys.exit(1)

    for m in MUTANTS:
        fpath = os.path.join(base_dir, m["file"])
        with open(fpath, "r", encoding="utf-8") as f:
            content = f.read()

        if m["target"] not in content:
            print(f"[!] Target not found in {m['file']}: {m['target']}")
            sys.exit(1)

        # Apply mutation (first occurrence)
        mutated_content = content.replace(m["target"], m["mutant"], 1)
        with open(fpath, "w", encoding="utf-8") as f:
            f.write(mutated_content)

        # Step 1: Check compilation. If it fails to compile, it is COMPILE_ERROR (not KILLED!)
        try:
            comp_ret, comp_output = compile_tests()
            if comp_ret != 0:
                compile_errors += 1
                compile_err_msg = "compile error"
                for line in comp_output.splitlines():
                    if "error[" in line or "error:" in line:
                        compile_err_msg = line.strip()
                        break
                results.append({
                    "id": m["id"],
                    "category": m["category"],
                    "desc": m["desc"],
                    "target": m["target"],
                    "mutant": m["mutant"],
                    "status": "COMPILE_ERROR",
                    "info": compile_err_msg,
                })
                print(f"[{m['id']}] COMPILE_ERROR - {m['category']}: {compile_err_msg}")
            else:
                # Step 2: Run test suite.
                test_ret, test_output = run_tests(args.skip)
                if test_ret != 0:
                    killed += 1
                    killing_test = "test_suite_failure"
                    for line in test_output.splitlines():
                        if "panicked at" in line or "FAILED" in line:
                            killing_test = line.strip()
                            break
                    results.append({
                        "id": m["id"],
                        "category": m["category"],
                        "desc": m["desc"],
                        "target": m["target"],
                        "mutant": m["mutant"],
                        "status": "KILLED",
                        "info": killing_test,
                    })
                    print(f"[{m['id']}] KILLED - {m['category']}: {m['desc']}")
                else:
                    survived += 1
                    results.append({
                        "id": m["id"],
                        "category": m["category"],
                        "desc": m["desc"],
                        "target": m["target"],
                        "mutant": m["mutant"],
                        "status": "SURVIVED",
                        "info": "NONE",
                    })
                    print(f"[{m['id']}] SURVIVED - {m['category']}: {m['desc']}")
        finally:
            # Revert mutation immediately
            with open(fpath, "w", encoding="utf-8") as f:
                f.write(content)

    elapsed = time.time() - start_time
    kill_rate = (killed / total) * 100.0 if total > 0 else 0.0

    print("\n" + "=" * 80)
    print(f"MUTATION TESTING SUMMARY: {killed}/{total} KILLED ({kill_rate:.1f}%), {survived} SURVIVED, {compile_errors} COMPILE_ERROR, Elapsed: {elapsed:.2f}s")
    print("=" * 80)

    # Output Markdown table
    md_lines = [
        "| Mutant ID | Category | Original Rule | Mutated Code | Status | Killing Info / Compile Error |",
        "|:---|:---|:---|:---|:---|:---|",
    ]
    for r in results:
        orig = f"`{r['target'].replace(chr(10), ' ').strip()}`"
        mut = f"`{r['mutant'].replace(chr(10), ' ').strip()}`"
        md_lines.append(f"| {r['id']} | {r['category']} | {orig} | {mut} | **{r['status']}** | {r['info']} |")

    table_md = "\n".join(md_lines)
    print("\n" + table_md)

    if survived > 0 or compile_errors > 0:
        print(f"\n[!] FAILURE: {survived} survived, {compile_errors} compile errors out of {total} mutants.")
        sys.exit(2)
    else:
        print(f"\n[+] SUCCESS: All {killed}/{total} mutants were KILLED by the test suite (0 SURVIVED, 0 COMPILE_ERROR).")
        sys.exit(0)

if __name__ == "__main__":
    main()
