import tempfile, subprocess, json, os

TEST_FILE = "reports/rhinc_t1r_20261019/D/RhSyncRedemptionDForkTest.t.sol"

tests = [
    "test_fork_freezeBlock_1000_reverts",
    "test_fork_freezeBlock_2000_reverts",
    "test_fork_freezeBlock_4000_reverts",
    "test_fork_historicalDump_1000_reverts",
    "test_fork_historicalDump_2000_reverts",
    "test_fork_historicalDump_4000_reverts",
    "test_stakingArchitectureIdentities",
    "test_wwsnetIsNotErc4626"
]

def main():
    print("=== Running Each Test in a Separate Independent Process with Temp Dirs ===")
    records = []
    
    for t in tests:
        tmp_out = tempfile.mkdtemp(prefix=f"forge_out_{t}_")
        tmp_cache = tempfile.mkdtemp(prefix=f"forge_cache_{t}_")
        
        cmd = [
            "forge", "test",
            "--contracts", TEST_FILE,
            "--match-test", t,
            "--out", tmp_out,
            "--cache-path", tmp_cache,
            "-vvv"
        ]
        cmd_str = " ".join(cmd)
        print(f"\nRunning {t}...")
        res = subprocess.run(cmd, capture_output=True, text=True)
        print(f"  Exit code: {res.returncode}")
        
        records.append({
            "test_name": t,
            "command": cmd_str,
            "tmp_out": tmp_out,
            "tmp_cache": tmp_cache,
            "exit_code": res.returncode,
            "stdout": res.stdout,
            "stderr": res.stderr
        })
        
    out_file = "reports/rhinc_t1r_20261019/D/fork_execution_records.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump({"tests": records}, f, indent=2)
    print(f"\nSaved all execution records to {out_file}")

if __name__ == "__main__":
    main()
