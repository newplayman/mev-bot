#!/usr/bin/env python3
import os
import pathlib
import subprocess
import tempfile
import time

def run():
    root = pathlib.Path(__file__).resolve().parents[3]
    out_dir = pathlib.Path(__file__).resolve().parent
    solc_path = "/Users/bendu/.local/bin/solc"
    rpc_url = "http://192.168.3.111:8547"

    print("=================================================================")
    print("RH_SWEEP AUTOMATED TEST RUNNER & EVIDENCE COLLECTOR")
    print("=================================================================")
    print(f"Workspace Root: {root}")
    print(f"Output Directory: {out_dir}")
    print(f"Solc Path: {solc_path}")
    print(f"RPC Endpoint: {rpc_url}")
    print("=================================================================\n")

    # 1. Synthetic Offline Tests
    print("--- Running Synthetic Offline Test Suite ---")
    synthetic_log_path = out_dir / "test_synthetic_raw.log"
    with tempfile.TemporaryDirectory(prefix="rh-synth-") as d:
        env = dict(os.environ, FOUNDRY_TEST=str(root / "tests/rh_incremental"))
        cmd = [
            "forge", "test",
            "--root", d,
            "--contracts", str(root / "contracts/RhMorphoWwsNetExecutorSweep.sol"),
            "--out", f"{d}/out",
            "--cache-path", f"{d}/cache",
            "--use", solc_path,
            "--offline",
            "--no-storage-caching",
            "--match-contract", "RhMorphoWwsNetExecutorSweepSyntheticTest|RhGasUsdQuoteOfflineTest",
            "-vvvv"
        ]
        t0 = time.time()
        p = subprocess.run(cmd, env=env, capture_output=True, text=True)
        elapsed = time.time() - t0
        print(f"Synthetic Tests: exit {p.returncode} in {elapsed:.2f}s")
        with open(synthetic_log_path, "w", encoding="utf-8") as f:
            f.write(f"=== Command ===\n{' '.join(cmd)}\n\n")
            f.write(f"=== Exit Code: {p.returncode} (elapsed {elapsed:.2f}s) ===\n\n")
            f.write(f"=== STDOUT ===\n{p.stdout}\n\n")
            f.write(f"=== STDERR ===\n{p.stderr}\n")

    # 2. Real Archive Fork Tests (Each in isolated forge process)
    print("\n--- Running Real Fork Test Suite (Individual Processes) ---")
    fork_tests = [
        "test_realZeroAssetsClosurePaysOwner",
        "test_realSweepProtectionAndZeroAssetsClosure",
        "test_realProfitMinimumOrUnderlyingFailureRollsBack",
        "test_realAlreadyLiquidatedOrHealthyFails",
        "test_realPreviousBlockReachabilityDiagnostic",
        "test_realTimeOnlyReachabilityDiagnostic"
    ]
    fork_log_path = out_dir / "test_fork_raw.log"
    fork_results = []
    with open(fork_log_path, "w", encoding="utf-8") as f_fork:
        for name in fork_tests:
            with tempfile.TemporaryDirectory(prefix="rh-fork-") as d:
                env = dict(os.environ, FOUNDRY_TEST=str(root / "tests/rh_incremental"), RH_RESEARCH_RPC=rpc_url)
                cmd = [
                    "forge", "test",
                    "--root", d,
                    "--contracts", str(root / "contracts/RhMorphoWwsNetExecutorSweep.sol"),
                    "--out", f"{d}/out",
                    "--cache-path", f"{d}/cache",
                    "--use", solc_path,
                    "--offline",
                    "--no-storage-caching",
                    "--threads", "1",
                    "--match-test", name,
                    "-vvvv"
                ]
                t0 = time.time()
                p = subprocess.run(cmd, env=env, capture_output=True, text=True)
                elapsed = time.time() - t0
                print(f"Fork Test [{name}]: exit {p.returncode} in {elapsed:.2f}s")
                fork_results.append((name, p.returncode, elapsed))
                f_fork.write(f"=================================================================\n")
                f_fork.write(f"=== Test: {name} ===\n")
                f_fork.write(f"Command: {' '.join(cmd)}\n")
                f_fork.write(f"Exit Code: {p.returncode} (elapsed {elapsed:.2f}s)\n\n")
                f_fork.write(f"--- STDOUT ---\n{p.stdout}\n\n")
                f_fork.write(f"--- STDERR ---\n{p.stderr}\n\n")

    print("\n=================================================================")
    print("ALL TESTS COMPLETE")
    print(f"Synthetic Suite: exit {p.returncode}")
    for name, code, elapsed in fork_results:
        print(f"  {name}: exit {code} ({elapsed:.2f}s)")
    print("=================================================================")

if __name__ == "__main__":
    run()
