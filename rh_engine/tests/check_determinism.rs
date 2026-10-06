use std::path::Path;
use std::process::Command;

#[test]
fn test_check_determinism_realdata_run3() {
    let run3_dir_str = std::env::var("RH_DET_RUN3_DIR").unwrap_or_else(|_| {
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/detdata_run3".to_string()
    });
    let run3_dir = Path::new(&run3_dir_str);
    let corpus = run3_dir.join("out/corpus.jsonl.gz");
    let tape = run3_dir.join("out/tape.0.jsonl.gz");
    let decisions = run3_dir.join("out/decisions.jsonl");
    let watchlist = run3_dir.join("live_watchlist.json");
    let tax_cache = run3_dir.join("rh_tax_probe_cache.engine.20261006a.json");
    let pair_persistence = run3_dir.join("pair_persistence_all3_f7976d5.json");

    if !corpus.exists() || !tape.exists() || !decisions.exists() || !watchlist.exists() {
        if std::env::var("RH_DET_REQUIRE").as_deref() == Ok("1") {
            panic!("Required run3 real data missing at {}", run3_dir.display());
        } else {
            eprintln!("[SKIP] run3 data not found at {}", run3_dir.display());
            return;
        }
    }

    let out_dir = tempfile::tempdir().expect("Failed to create tempdir");
    let bin_path = env!("CARGO_BIN_EXE_rh-engine");

    // 1. Root Cause Reproduction: With old default (`--effective-fee-hurdle off`),
    // check-determinism fails deterministically at log 187 due to misprice signal count divergence.
    let output_off = Command::new(bin_path)
        .arg("check-determinism")
        .arg("--corpus").arg(&corpus)
        .arg("--tape").arg(&tape)
        .arg("--decisions").arg(&decisions)
        .arg("--watchlist").arg(&watchlist)
        .arg("--tax-cache").arg(&tax_cache)
        .arg("--pair-persistence").arg(&pair_persistence)
        .arg("--out").arg(out_dir.path())
        .arg("--effective-fee-hurdle").arg("off")
        .output()
        .expect("Failed to execute rh-engine with effective-fee-hurdle off");

    assert!(!output_off.status.success(), "Expected failure with effective-fee-hurdle off");
    let stderr_off = String::from_utf8_lossy(&output_off.stderr);
    assert!(
        stderr_off.contains("Signals count mismatch at log 187"),
        "Expected log 187 signal count mismatch with hurdle off, got stderr:\n{}",
        stderr_off
    );
    println!("[Root Cause Verified] Mismatched effective-fee-hurdle off reproduced divergence at log 187");

    // 2. Fixed Default: With new default arguments (effective-fee-hurdle on, matching ShadowArgs and rh_replay),
    // check-determinism passes with 100% exact reproduction (6759 logs, 3301 signals, 0 tape misses).
    let output_default = Command::new(bin_path)
        .arg("check-determinism")
        .arg("--corpus").arg(&corpus)
        .arg("--tape").arg(&tape)
        .arg("--decisions").arg(&decisions)
        .arg("--watchlist").arg(&watchlist)
        .arg("--tax-cache").arg(&tax_cache)
        .arg("--pair-persistence").arg(&pair_persistence)
        .arg("--out").arg(out_dir.path())
        .output()
        .expect("Failed to execute rh-engine with default arguments");

    let stdout_default = String::from_utf8_lossy(&output_default.stdout);
    let stderr_default = String::from_utf8_lossy(&output_default.stderr);
    assert!(
        output_default.status.success(),
        "Expected success with fixed default arguments. stderr:\n{}\nstdout:\n{}",
        stderr_default,
        stdout_default
    );
    assert!(
        stdout_default.contains("6759 logs, 3301 signals, 0 tape miss"),
        "Expected full match summary in stdout, got:\n{}",
        stdout_default
    );
    println!("[Fixed Verified] rh-engine check-determinism passed exact reproduction with default args");
}
