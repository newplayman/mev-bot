use std::os::unix::fs::PermissionsExt;
use std::process::Command;
use tempfile::tempdir;

use rh_journal_bench::{
    mode_file_path, run_benchmark, BenchMode, BenchOptions, BenchmarkReport,
};

#[test]
fn test_bench_all_modes_durability_and_permissions() {
    let dir = tempdir().expect("create tempdir");
    let base_path = dir.path().join("intent_journal");

    let opts = BenchOptions {
        base_path: base_path.clone(),
        records: 50,
        record_bytes: 256,
        slot_bytes: 4096,
        prealloc_mb: 1, // 1 MB for fast offline test
        interval_ms: 0,
        bg_writer_mbps: 0,
        bg_file_mb: 2048,
        min_free_gb: 0,
        keep_files: true,
        modes: vec![
            BenchMode::Fdatasync,
            BenchMode::Fsync,
            BenchMode::Odsync,
            BenchMode::None,
        ],
    };

    let report = run_benchmark(&opts).expect("benchmark run succeeds");

    // 1. Assert metadata fields
    assert_eq!(report.metadata.path, base_path.to_string_lossy());
    assert_eq!(report.metadata.record_bytes, 256);
    assert_eq!(report.metadata.slot_bytes, 4096);
    assert_eq!(report.metadata.interval_ms, 0);
    assert_eq!(report.metadata.prealloc_mb, 1);
    assert_eq!(report.metadata.bg_writer_mbps, 0);
    assert!(!report.metadata.filesystem_type.is_empty());
    assert!(!report.metadata.device.is_empty());
    assert!(!report.metadata.host_uname.is_empty());

    // 2. Assert each mode results and physical file properties
    let expected_modes = ["fdatasync", "fsync", "odsync", "none"];
    assert_eq!(report.modes.len(), 4);

    for mode_str in &expected_modes {
        let mode: BenchMode = mode_str.parse().unwrap();
        let res = report.modes.get(*mode_str).expect("mode result present");

        assert_eq!(res.mode, *mode_str);
        assert_eq!(res.slot_bytes, 4096);
        assert_eq!(res.interval_ms, 0);
        assert_eq!(res.bg_writer_mbps, 0);
        assert_eq!(res.n, 50);
        assert!(!res.degenerate);
        assert!(res.p50 > 0.0);
        assert!(res.p90 >= res.p50);
        assert!(res.p99 >= res.p90);
        assert!(res.p999 >= res.p99);
        assert!(res.max >= res.p999);
        assert!(res.mean > 0.0);

        // Alias parity check
        assert_eq!(res.p50, res.p50_us);
        assert_eq!(res.p90, res.p90_us);
        assert_eq!(res.p99, res.p99_us);
        assert_eq!(res.p999, res.p999_us);
        assert_eq!(res.max, res.max_us);
        assert_eq!(res.mean, res.mean_us);

        // Verify physical file
        let path = mode_file_path(&base_path, mode);
        assert!(path.exists(), "File {} must exist", path.display());

        let meta = std::fs::metadata(&path).expect("file metadata");
        let mode_bits = meta.permissions().mode() & 0o777;
        assert_eq!(
            mode_bits, 0o600,
            "File {} permissions must be 0600, got {:o}",
            path.display(),
            mode_bits
        );

        let min_expected_size = 1024 * 1024;
        assert!(
            meta.len() >= min_expected_size,
            "File size {} must be >= preallocated {}",
            meta.len(),
            min_expected_size
        );
    }

    // 3. Assert JSON serialization
    let json_str = serde_json::to_string(&report).expect("serialize report");
    let deserialized: BenchmarkReport =
        serde_json::from_str(&json_str).expect("deserialize report");
    assert_eq!(deserialized.metadata.record_bytes, 256);
    assert_eq!(deserialized.modes.len(), 4);
}

#[test]
fn test_refusal_when_base_path_exists() {
    let dir = tempdir().expect("create tempdir");
    let base_path = dir.path().join("already_exists");
    std::fs::write(&base_path, b"dummy data").expect("create collision file");

    let opts = BenchOptions {
        base_path,
        records: 50,
        record_bytes: 256,
        slot_bytes: 4096,
        prealloc_mb: 1,
        interval_ms: 0,
        bg_writer_mbps: 0,
        bg_file_mb: 2048,
        min_free_gb: 0,
        keep_files: false,
        modes: vec![BenchMode::None],
    };

    let err = run_benchmark(&opts).expect_err("must refuse existing base path");
    let err_msg = err.to_string();
    assert!(
        err_msg.contains("already exists"),
        "Unexpected error message: {}",
        err_msg
    );
}

#[test]
fn test_refusal_when_mode_file_exists() {
    let dir = tempdir().expect("create tempdir");
    let base_path = dir.path().join("journal");
    let collision_mode_file = dir.path().join("journal.fdatasync");
    std::fs::write(&collision_mode_file, b"collision").expect("create collision mode file");

    let opts = BenchOptions {
        base_path,
        records: 50,
        record_bytes: 256,
        slot_bytes: 4096,
        prealloc_mb: 1,
        interval_ms: 0,
        bg_writer_mbps: 0,
        bg_file_mb: 2048,
        min_free_gb: 0,
        keep_files: false,
        modes: vec![BenchMode::Fdatasync],
    };

    let err = run_benchmark(&opts).expect_err("must refuse existing mode file");
    let err_msg = err.to_string();
    assert!(
        err_msg.contains("already exists"),
        "Unexpected error message: {}",
        err_msg
    );
}

#[test]
fn test_refusal_when_parent_missing() {
    let dir = tempdir().expect("create tempdir");
    let base_path = dir.path().join("missing_sub_dir").join("journal");

    let opts = BenchOptions {
        base_path,
        records: 50,
        record_bytes: 256,
        slot_bytes: 4096,
        prealloc_mb: 1,
        interval_ms: 0,
        bg_writer_mbps: 0,
        bg_file_mb: 2048,
        min_free_gb: 0,
        keep_files: false,
        modes: vec![BenchMode::None],
    };

    let err = run_benchmark(&opts).expect_err("must refuse missing parent");
    let err_msg = err.to_string();
    assert!(
        err_msg.contains("Parent directory does not exist"),
        "Unexpected error message: {}",
        err_msg
    );
}

#[test]
fn test_degenerate_flag_when_n_less_than_30() {
    let dir = tempdir().expect("create tempdir");
    let base_path = dir.path().join("sparse_journal");

    let opts = BenchOptions {
        base_path,
        records: 10, // < 30
        record_bytes: 256,
        slot_bytes: 4096,
        prealloc_mb: 1,
        interval_ms: 0,
        bg_writer_mbps: 0,
        bg_file_mb: 2048,
        min_free_gb: 0,
        keep_files: false,
        modes: vec![BenchMode::None],
    };

    let report = run_benchmark(&opts).expect("benchmark run succeeds");
    let res = report.modes.get("none").expect("none mode present");
    assert_eq!(res.n, 10);
    assert!(
        res.degenerate,
        "n < 30 must trigger DEGENERATE flag"
    );
}

#[test]
fn test_slot_bytes_validation() {
    let dir = tempdir().expect("create tempdir");
    let base_path = dir.path().join("slot_validation");

    // Invalid slot-bytes (not 512 or 4096)
    let opts = BenchOptions {
        base_path: base_path.clone(),
        records: 50,
        record_bytes: 256,
        slot_bytes: 1024,
        prealloc_mb: 1,
        interval_ms: 0,
        bg_writer_mbps: 0,
        bg_file_mb: 2048,
        min_free_gb: 0,
        keep_files: false,
        modes: vec![BenchMode::None],
    };
    let err = run_benchmark(&opts).expect_err("must reject slot_bytes = 1024");
    assert!(err.to_string().contains("slot-bytes must be 512 or 4096"));

    // record_bytes exceeds slot_bytes
    let opts_overflow = BenchOptions {
        base_path: base_path.clone(),
        records: 50,
        record_bytes: 1000,
        slot_bytes: 512,
        prealloc_mb: 1,
        interval_ms: 0,
        bg_writer_mbps: 0,
        bg_file_mb: 2048,
        min_free_gb: 0,
        keep_files: false,
        modes: vec![BenchMode::None],
    };
    let err_overflow = run_benchmark(&opts_overflow).expect_err("must reject record_bytes > slot_bytes");
    assert!(err_overflow.to_string().contains("record-bytes (1000) cannot exceed slot-bytes (512)"));

    // odirect_dsync requires slot_bytes = 4096
    let opts_odirect = BenchOptions {
        base_path,
        records: 50,
        record_bytes: 256,
        slot_bytes: 512,
        prealloc_mb: 1,
        interval_ms: 0,
        bg_writer_mbps: 0,
        bg_file_mb: 2048,
        min_free_gb: 0,
        keep_files: false,
        modes: vec![BenchMode::OdirectDsync],
    };
    let err_odirect = run_benchmark(&opts_odirect).expect_err("must reject odirect with 512");
    assert!(err_odirect.to_string().contains("odirect requires slot-bytes to be 4096"));
}

#[test]
fn test_background_writer_portable() {
    let dir = tempdir().expect("create tempdir");
    let base_path = dir.path().join("bg_journal");

    let opts = BenchOptions {
        base_path,
        records: 100,
        record_bytes: 256,
        slot_bytes: 4096,
        prealloc_mb: 1,
        interval_ms: 2, // run for ~200ms so background writer achieves throughput
        bg_writer_mbps: 50,
        bg_file_mb: 2048,
        min_free_gb: 0,
        keep_files: false,
        modes: vec![BenchMode::None],
    };

    let report = run_benchmark(&opts).expect("benchmark run succeeds");
    let res = report.modes.get("none").expect("none mode present");
    assert_eq!(res.bg_writer_mbps, 50);
    assert!(
        res.bg_writer_achieved_mbps > 0.0,
        "Background writer achieved MB/s must be > 0, got {}",
        res.bg_writer_achieved_mbps
    );
}

#[test]
fn test_cli_end_to_end() {
    let dir = tempdir().expect("create tempdir");
    let base_path = dir.path().join("cli_bench");
    let out_json = dir.path().join("report.json");
    let out_jsonl = dir.path().join("report.jsonl");

    let bin_path = env!("CARGO_BIN_EXE_rh-journal-bench");

    let status = Command::new(bin_path)
        .arg("--path")
        .arg(&base_path)
        .arg("--records")
        .arg("50")
        .arg("--record-bytes")
        .arg("256")
        .arg("--slot-bytes")
        .arg("4096")
        .arg("--prealloc-mb")
        .arg("1")
        .arg("--interval-ms")
        .arg("0")
        .arg("--bg-writer-mbps")
        .arg("20")
        .arg("--modes")
        .arg("none,fsync")
        .arg("--keep-files")
        .arg("--out")
        .arg(&out_json)
        .arg("--append-jsonl")
        .arg(&out_jsonl)
        .status()
        .expect("execute cli");

    assert!(status.success(), "CLI invocation must succeed");
    assert!(out_json.exists(), "CLI output JSON must exist");
    assert!(out_jsonl.exists(), "CLI output JSONL must exist");

    let json_bytes = std::fs::read(&out_json).expect("read json");
    let parsed: serde_json::Value = serde_json::from_slice(&json_bytes).expect("parse json");
    assert_eq!(parsed["metadata"]["record_bytes"], 256);
    assert_eq!(parsed["metadata"]["slot_bytes"], 4096);
    assert_eq!(parsed["metadata"]["bg_writer_mbps"], 20);
    assert_eq!(parsed["modes"]["none"]["n"], 50);
    assert_eq!(parsed["modes"]["fsync"]["n"], 50);

    // Verify JSONL has 2 lines (none, fsync) and all required fields
    let jsonl_content = std::fs::read_to_string(&out_jsonl).expect("read jsonl");
    let lines: Vec<&str> = jsonl_content.lines().collect();
    assert_eq!(lines.len(), 2, "Must have exactly 2 lines for 2 modes");
    for line in lines {
        let obj: serde_json::Value = serde_json::from_str(line).expect("parse json line");
        assert!(obj.get("mode").is_some());
        assert_eq!(obj["slot_bytes"], 4096);
        assert_eq!(obj["interval_ms"], 0);
        assert_eq!(obj["bg_writer_mbps"], 20);
        assert_eq!(obj["n"], 50);
        assert_eq!(obj["degenerate"], false);
        assert!(obj.get("p50").is_some());
        assert!(obj.get("p90").is_some());
        assert!(obj.get("p99").is_some());
        assert!(obj.get("p999").is_some());
        assert!(obj.get("max").is_some());
        assert!(obj.get("filesystem_type").is_some());
        assert!(obj.get("device").is_some());
    }

    // Re-running with same path must fail because mode files now exist
    let fail_status = Command::new(bin_path)
        .arg("--path")
        .arg(&base_path)
        .arg("--records")
        .arg("50")
        .status()
        .expect("execute cli second time");

    assert!(!fail_status.success(), "CLI must fail when mode files already exist");
}

#[test]
fn test_measurement_files_removed_by_default() {
    let dir = tempdir().expect("create tempdir");
    let base_path = dir.path().join("cleanup_journal");

    let opts = BenchOptions {
        base_path: base_path.clone(),
        records: 50,
        record_bytes: 256,
        slot_bytes: 4096,
        prealloc_mb: 1,
        interval_ms: 0,
        bg_writer_mbps: 0,
        bg_file_mb: 2048,
        min_free_gb: 0,
        keep_files: false,
        modes: vec![BenchMode::None],
    };

    let _ = run_benchmark(&opts).expect("benchmark run succeeds");
    let mode_file = mode_file_path(&base_path, BenchMode::None);
    assert!(
        !mode_file.exists(),
        "Measurement file must be removed by default when keep_files is false"
    );
}

#[test]
fn test_free_space_guard_refuses_cli() {
    let dir = tempdir().expect("create tempdir");
    let base_path = dir.path().join("guard_cli");
    let bin_path = env!("CARGO_BIN_EXE_rh-journal-bench");

    let output = Command::new(bin_path)
        .arg("--path")
        .arg(&base_path)
        .arg("--records")
        .arg("50")
        .arg("--min-free-gb")
        .arg("999999")
        .output()
        .expect("execute cli");

    assert!(!output.status.success(), "CLI must fail when min-free-gb is absurdly high");
    let stderr = String::from_utf8_lossy(&output.stderr);
    assert!(
        stderr.contains("Free-space guard refused"),
        "Expected free-space guard refusal message, got: {}",
        stderr
    );
}

#[test]
fn test_bg_file_mb_validation_cli() {
    let dir = tempdir().expect("create tempdir");
    let base_path = dir.path().join("bg_cap_cli");
    let bin_path = env!("CARGO_BIN_EXE_rh-journal-bench");

    let output = Command::new(bin_path)
        .arg("--path")
        .arg(&base_path)
        .arg("--records")
        .arg("50")
        .arg("--bg-file-mb")
        .arg("5000")
        .output()
        .expect("execute cli");

    assert!(!output.status.success(), "CLI must fail when bg-file-mb > 4096");
    let stderr = String::from_utf8_lossy(&output.stderr);
    assert!(
        stderr.contains("bg-file-mb (5000) exceeds maximum allowed 4096"),
        "Expected cap error message, got: {}",
        stderr
    );
}
