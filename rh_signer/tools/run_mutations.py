#!/usr/bin/env python3
"""
rh_signer/tools/run_mutations.py

Mutation testing harness for rh_signer critical rules (F7).
Replaces specific boundary/comparison expressions in src/signer.rs and src/abi.rs,
runs the test suite, and verifies that the mutation is KILLED (tests fail).
Restores the original file after each mutant.
"""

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
        "target": "gas == 0",
        "mutant": "false",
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
        "target": "max_prio > max_fee",
        "mutant": "false",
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
        "target": "mb > current_block + self.max_block_horizon as i64",
        "mutant": "mb >= current_block + self.max_block_horizon as i64",
        "desc": "Off-by-one: rejects maxBlockNumber == current_block + horizon",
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
        "target": "g.which != 0",
        "mutant": "false",
        "desc": "Allows invalid which != 0 for kind 2/3",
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
        "target": "obj[\"chainId\"].as_u64() != Some(CHAIN_ID)",
        "mutant": "false",
        "desc": "Allows invalid chainId",
    },
    {
        "id": "MUT-23",
        "file": "src/signer.rs",
        "category": "value == 0 check",
        "target": "obj[\"value\"].as_i64() != Some(0) && obj[\"value\"].as_u64() != Some(0)",
        "mutant": "false",
        "desc": "Allows non-zero value",
    },
    {
        "id": "MUT-24",
        "file": "src/signer.rs",
        "category": "selector validation",
        "target": "!sel.eq_ignore_ascii_case(\"0x5e24f239\") && !sel.eq_ignore_ascii_case(\"0x38c73b70\")",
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
        "target": "format!(\"0x{}\", hex::encode(&canon_guarded)).to_lowercase()\n            != calldata_hex.to_lowercase()",
        "mutant": "format!(\"0x{}\", hex::encode(&canon_guarded)).to_lowercase()\n            == calldata_hex.to_lowercase()",
        "desc": "Inverted check: rejects canonical guarded calldata",
    },
    {
        "id": "MUT-29",
        "file": "src/signer.rs",
        "category": "recovered signer address check deleted",
        "target": "if recovered_addr != self.key.ethereum_address() {\n            return Err(SignRefused(\"recovered signer address does not match expected address\".into()));\n        }",
        "mutant": "// check deleted",
        "desc": "Deleted check: omits post-sign recovered address comparison entirely",
    },
    {
        "id": "MUT-30",
        "file": "src/signer.rs",
        "category": "recovered signer address block deleted",
        "target": "let recovered_vk = k256::ecdsa::VerifyingKey::recover_from_prehash(&sighash, &sig, recid)\n            .map_err(|_| SignRefused(\"recovered signer address does not match expected address\".into()))?;\n        let encoded_point = recovered_vk.to_encoded_point(false);\n        let pub_bytes = encoded_point.as_bytes().get(1..).ok_or_else(|| {\n            SignRefused(\"recovered signer address does not match expected address\".into())\n        })?;\n        let pub_hash = keccak256(pub_bytes);\n        let recovered_addr: [u8; 20] = pub_hash.get(12..32)\n            .and_then(|s| s.try_into().ok())\n            .ok_or_else(|| SignRefused(\"recovered signer address does not match expected address\".into()))?;\n        if recovered_addr != self.key.ethereum_address() {\n            return Err(SignRefused(\"recovered signer address does not match expected address\".into()));\n        }",
        "mutant": "// entire recovery block deleted",
        "desc": "Deleted block: omits signature recovery and address verification entirely",
    },
]

def run_tests():
    # Runs the test suite against the current tree
    cmd = [
        "cargo", "test", "--release",
        "--lib",
        "--test", "test_boundaries",
        "--test", "test_regressions",
        "--test", "test_signer",
        "--", "--nocapture"
    ]
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    return p.returncode, p.stdout

def main():
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    os.chdir(base_dir)

    print(f"[*] Starting mutation run for {len(MUTANTS)} critical rules in rh_signer...")
    start_time = time.time()

    # Step 0: Ensure baseline tests pass
    ret, out = run_tests()
    if ret != 0:
        print("[!] Baseline test suite failed! Cannot run mutation testing.")
        print(out)
        sys.exit(1)
    print("[+] Baseline test suite passes (0 mutants active).")

    results = []
    total = len(MUTANTS)
    killed = 0
    survived = 0

    for m in MUTANTS:
        fpath = os.path.join(base_dir, m["file"])
        with open(fpath, "r") as f:
            content = f.read()

        if m["target"] not in content:
            print(f"[!] Target not found in {m['file']}: {m['target']}")
            sys.exit(1)

        # Apply mutation (first occurrence)
        mutated_content = content.replace(m["target"], m["mutant"], 1)
        with open(fpath, "w") as f:
            f.write(mutated_content)

        # Run test suite
        try:
            ret, test_output = run_tests()
        finally:
            # Revert mutation immediately
            with open(fpath, "w") as f:
                f.write(content)

        # A mutant is KILLED if tests fail (ret != 0)
        # If tests pass (ret == 0), the mutant SURVIVED
        if ret != 0:
            killed += 1
            # Extract first failing test name if possible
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
                "killing_test": killing_test,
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
                "killing_test": "NONE",
            })
            print(f"[{m['id']}] SURVIVED - {m['category']}: {m['desc']}")

    elapsed = time.time() - start_time
    kill_rate = (killed / total) * 100.0 if total > 0 else 0.0

    print("\n" + "=" * 80)
    print(f"MUTATION TESTING SUMMARY: {killed}/{total} KILLED ({kill_rate:.1f}%), {survived} SURVIVED, Elapsed: {elapsed:.2f}s")
    print("=" * 80)

    # Output Markdown table
    md_lines = [
        "| Mutant ID | Category | Original Rule | Mutated Code | Status | Killing Info |",
        "|:---|:---|:---|:---|:---|:---|",
    ]
    for r in results:
        orig = f"`{r['target'].replace(chr(10), ' ').strip()}`"
        mut = f"`{r['mutant'].replace(chr(10), ' ').strip()}`"
        md_lines.append(f"| {r['id']} | {r['category']} | {orig} | {mut} | **{r['status']}** | {r['killing_test']} |")

    table_md = "\n".join(md_lines)
    print("\n" + table_md)

    if survived > 0:
        print(f"\n[!] FAILURE: {survived} mutants survived.")
        sys.exit(2)
    else:
        print(f"\n[+] SUCCESS: All {killed} mutants were KILLED by the test suite.")
        sys.exit(0)

if __name__ == "__main__":
    main()
