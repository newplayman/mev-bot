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

/// Verify that divergence.json is written on first mismatch and contains the expected fields.
/// Uses the run3 data and --effective-fee-hurdle off to trigger the known divergence at log 187.
#[test]
fn test_divergence_json_written_on_mismatch() {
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

    let output = Command::new(bin_path)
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
        .expect("Failed to execute rh-engine");

    assert!(!output.status.success(), "Expected failure with effective-fee-hurdle off");

    // divergence.json must be written
    let div_path = out_dir.path().join("divergence.json");
    assert!(
        div_path.exists(),
        "divergence.json must exist after mismatch, not found at {}",
        div_path.display()
    );

    let div_bytes = std::fs::read(&div_path).expect("Failed to read divergence.json");
    let div: serde_json::Value = serde_json::from_slice(&div_bytes)
        .expect("divergence.json must be valid JSON");

    // Verify required top-level fields
    assert!(div.get("mismatch_reason").and_then(|v| v.as_str()).is_some(),
        "divergence.json must have mismatch_reason field");
    assert!(div.get("log_idx").and_then(|v| v.as_u64()).is_some(),
        "divergence.json must have log_idx field");
    assert!(div.get("block").and_then(|v| v.as_u64()).is_some(),
        "divergence.json must have block field");
    assert!(div.get("recorded_decision").is_some(),
        "divergence.json must have recorded_decision field");
    assert!(div.get("replayed_decision").is_some(),
        "divergence.json must have replayed_decision field");
    assert!(div.get("replayed_signal_traces").is_some(),
        "divergence.json must have replayed_signal_traces field");
    assert!(div.get("pool_states_at_mismatch").is_some(),
        "divergence.json must have pool_states_at_mismatch field");
    assert!(div.get("window_states_at_mismatch").is_some(),
        "divergence.json must have window_states_at_mismatch field");
    assert!(div.get("last_200_recorded_applied_jobs").is_some(),
        "divergence.json must have last_200_recorded_applied_jobs field");
    assert!(div.get("last_200_replay_applied_jobs").is_some(),
        "divergence.json must have last_200_replay_applied_jobs field");

    let log_idx = div["log_idx"].as_u64().unwrap();
    assert_eq!(log_idx, 187, "Divergence must occur at log 187 (known divergence point), got {log_idx}");

    let mismatch_reason = div["mismatch_reason"].as_str().unwrap();
    assert!(
        mismatch_reason.contains("Signals count mismatch"),
        "mismatch_reason must contain 'Signals count mismatch', got: {mismatch_reason}"
    );

    println!("[Divergence JSON Test] PASSED: divergence.json written at log {log_idx} with reason: {mismatch_reason}");
}

#[test]
fn test_tape_fallback_threshold_failure_and_idless_allowance() {
    let run3_dir_str = std::env::var("RH_DET_RUN3_DIR").unwrap_or_else(|_| {
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/detdata_run3".to_string()
    });
    let run3_dir = Path::new(&run3_dir_str);
    let corpus = run3_dir.join("out/corpus.jsonl.gz");
    let orig_tape = run3_dir.join("out/tape.0.jsonl.gz");
    let decisions = run3_dir.join("out/decisions.jsonl");
    let watchlist = run3_dir.join("live_watchlist.json");
    let tax_cache = run3_dir.join("rh_tax_probe_cache.engine.20261006a.json");
    let pair_persistence = run3_dir.join("pair_persistence_all3_f7976d5.json");

    if !corpus.exists() || !orig_tape.exists() || !decisions.exists() || !watchlist.exists() {
        if std::env::var("RH_DET_REQUIRE").as_deref() == Ok("1") {
            panic!("Required run3 real data missing at {}", run3_dir.display());
        } else {
            eprintln!("[SKIP] run3 data not found at {}", run3_dir.display());
            return;
        }
    }

    let bin_path = env!("CARGO_BIN_EXE_rh-engine");
    let tmp = tempfile::tempdir().expect("create temp dir");

    // 1. Create a tape where entries have mismatched IDs (change the first record's id to 999999)
    // This tape HAS job IDs, so any fallback when threshold is 0.0 MUST fail.
    let bad_id_tape_path = tmp.path().join("tape_bad_id.jsonl.gz");
    {
        use flate2::read::GzDecoder;
        use flate2::write::GzEncoder;
        use flate2::Compression;
        use std::io::{BufRead, BufReader, Write};

        let file = std::fs::File::open(&orig_tape).unwrap();
        let gz = GzDecoder::new(file);
        let reader = BufReader::new(gz);

        let out_file = std::fs::File::create(&bad_id_tape_path).unwrap();
        let mut encoder = GzEncoder::new(out_file, Compression::default());

        let mut replaced = false;
        for line_res in reader.lines() {
            let line = line_res.unwrap();
            let mut val: serde_json::Value = serde_json::from_str(&line).unwrap();
            if !replaced && val.get("id").is_some() {
                val["id"] = serde_json::json!(999999);
                replaced = true;
            }
            let s = serde_json::to_string(&val).unwrap();
            encoder.write_all(s.as_bytes()).unwrap();
            encoder.write_all(b"\n").unwrap();
        }
        encoder.finish().unwrap();
    }

    // Run with default threshold 0.0 -> MUST FAIL with distinct message
    let output_bad_id = Command::new(bin_path)
        .arg("check-determinism")
        .arg("--corpus").arg(&corpus)
        .arg("--tape").arg(&bad_id_tape_path)
        .arg("--decisions").arg(&decisions)
        .arg("--watchlist").arg(&watchlist)
        .arg("--tax-cache").arg(&tax_cache)
        .arg("--pair-persistence").arg(&pair_persistence)
        .arg("--stop-after-log").arg("10")
        .arg("--out").arg(tmp.path().join("out1"))
        .output()
        .expect("Failed to execute rh-engine");

    assert!(!output_bad_id.status.success(), "Expected failure due to fallback rate exceeding threshold");
    let stderr_bad_id = String::from_utf8_lossy(&output_bad_id.stderr);
    assert!(
        stderr_bad_id.contains("tape lookup fallback rate") && stderr_bad_id.contains("exceeds threshold"),
        "Expected fallback rate failure message in stderr, got:\n{}",
        stderr_bad_id
    );

    // Run with configured threshold 1.0 -> MUST PASS
    let output_bad_id_allowed = Command::new(bin_path)
        .arg("check-determinism")
        .arg("--corpus").arg(&corpus)
        .arg("--tape").arg(&bad_id_tape_path)
        .arg("--decisions").arg(&decisions)
        .arg("--watchlist").arg(&watchlist)
        .arg("--tax-cache").arg(&tax_cache)
        .arg("--pair-persistence").arg(&pair_persistence)
        .arg("--stop-after-log").arg("10")
        .arg("--max-tape-fallback-rate").arg("1.0")
        .arg("--out").arg(tmp.path().join("out2"))
        .output()
        .expect("Failed to execute rh-engine");

    let stdout_bad_id_allowed = String::from_utf8_lossy(&output_bad_id_allowed.stdout);
    let stderr_bad_id_allowed = String::from_utf8_lossy(&output_bad_id_allowed.stderr);
    assert!(
        output_bad_id_allowed.status.success(),
        "Expected success with --max-tape-fallback-rate 1.0, got stderr:\n{}\nstdout:\n{}",
        stderr_bad_id_allowed, stdout_bad_id_allowed
    );

    // 2. Create an ID-less tape (strip all "id" fields from entries)
    // For id-less tapes, check-determinism MUST NOT fail even with default threshold 0.0.
    let no_id_tape_path = tmp.path().join("tape_no_id.jsonl.gz");
    {
        use flate2::read::GzDecoder;
        use flate2::write::GzEncoder;
        use flate2::Compression;
        use std::io::{BufRead, BufReader, Write};

        let file = std::fs::File::open(&orig_tape).unwrap();
        let gz = GzDecoder::new(file);
        let reader = BufReader::new(gz);

        let out_file = std::fs::File::create(&no_id_tape_path).unwrap();
        let mut encoder = GzEncoder::new(out_file, Compression::default());

        for line_res in reader.lines() {
            let line = line_res.unwrap();
            let mut val: serde_json::Value = serde_json::from_str(&line).unwrap();
            if let Some(obj) = val.as_object_mut() {
                obj.remove("id");
            }
            let s = serde_json::to_string(&val).unwrap();
            encoder.write_all(s.as_bytes()).unwrap();
            encoder.write_all(b"\n").unwrap();
        }
        encoder.finish().unwrap();
    }

    let output_no_id = Command::new(bin_path)
        .arg("check-determinism")
        .arg("--corpus").arg(&corpus)
        .arg("--tape").arg(&no_id_tape_path)
        .arg("--decisions").arg(&decisions)
        .arg("--watchlist").arg(&watchlist)
        .arg("--tax-cache").arg(&tax_cache)
        .arg("--pair-persistence").arg(&pair_persistence)
        .arg("--stop-after-log").arg("10")
        .arg("--out").arg(tmp.path().join("out3"))
        .output()
        .expect("Failed to execute rh-engine");

    let stdout_no_id = String::from_utf8_lossy(&output_no_id.stdout);
    let stderr_no_id = String::from_utf8_lossy(&output_no_id.stderr);
    assert!(
        output_no_id.status.success(),
        "Expected success for old id-less tape even with fallbacks. stderr:\n{}\nstdout:\n{}",
        stderr_no_id, stdout_no_id
    );
    assert!(
        stdout_no_id.contains("Tape fallbacks:") && stdout_no_id.contains("id-less tape"),
        "Expected id-less tape note in stdout, got:\n{}",
        stdout_no_id
    );
}
