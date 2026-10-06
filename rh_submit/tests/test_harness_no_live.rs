use std::path::{Path, PathBuf};
use std::process::Command;

fn get_harness_bin() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_rh-ctl-harness"))
}

#[test]
fn test_harness_source_scan_no_live_mode() {
    let harness_src = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("src/bin/rh_ctl_harness.rs");
    let content = std::fs::read_to_string(&harness_src)
        .expect("read rh_ctl_harness.rs source");

    // 1. SubmitMode::Live must NEVER appear in the harness source
    assert!(
        !content.contains("SubmitMode::Live"),
        "CRITICAL: rh_ctl_harness.rs must not contain SubmitMode::Live"
    );

    // 2. SenderMode::Live must NEVER appear in the harness source
    assert!(
        !content.contains("SenderMode::Live"),
        "CRITICAL: rh_ctl_harness.rs must not contain SenderMode::Live"
    );

    // 3. HarnessMode enum must only have Shadow, Refuse, and MockLive (P3-C2b)
    assert!(
        content.contains("pub enum HarnessMode {\n    Shadow,\n    Refuse,\n    #[cfg(feature = \"test-mock\")]\n    MockLive,\n}")
            || content.contains("pub enum HarnessMode {\n    Shadow,\n    Refuse,\n    MockLive,\n}")
            || content.contains("pub enum HarnessMode {\n    Shadow,\n    Refuse,\n}"),
        "CRITICAL: HarnessMode must only contain Shadow, Refuse, and MockLive"
    );

    println!("VERIFIED: rh_ctl_harness.rs source scan confirmed zero live mode paths");
}

#[test]
fn test_harness_cli_rejects_live_mode() {
    let bin = get_harness_bin();
    let tmp = tempfile::tempdir().expect("tempdir");
    let sock = tmp.path().join("ctl.sock");
    let state = tmp.path().join("state");

    let output = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(&sock)
        .arg("--state-dir")
        .arg(&state)
        .arg("--mode")
        .arg("live")
        .output()
        .expect("execute harness");

    assert!(
        !output.status.success(),
        "harness must exit non-zero when --mode live is passed"
    );
    let stderr = String::from_utf8_lossy(&output.stderr);
    assert!(
        stderr.contains("mode 'live' is invalid") || stderr.contains("compile-time absent"),
        "stderr must explain why live mode is absent, got: {}",
        stderr
    );
    println!("VERIFIED: harness non-zero exit on --mode live: {}", stderr.trim());
}

#[cfg(not(feature = "test-mock"))]
#[test]
fn test_harness_cli_mock_live_not_compiled_in_release() {
    let bin = get_harness_bin();
    let tmp = tempfile::tempdir().expect("tempdir");
    let sock = tmp.path().join("ctl.sock");
    let state = tmp.path().join("state");

    let output = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(&sock)
        .arg("--state-dir")
        .arg(&state)
        .arg("--mode")
        .arg("mock-live")
        .output()
        .expect("execute harness");

    assert!(
        !output.status.success(),
        "harness without test-mock must exit non-zero on --mode mock-live"
    );
    let stderr = String::from_utf8_lossy(&output.stderr);
    assert!(
        stderr.contains("mock-live not compiled in (build with --features test-mock, debug profile)"),
        "stderr must match exact required message, got: {}",
        stderr
    );
    println!("VERIFIED: harness non-zero exit on uncompiled mock-live: {}", stderr.trim());
}

#[test]
fn test_harness_cli_rejects_real_key_arguments() {
    let bin = get_harness_bin();
    let tmp = tempfile::tempdir().expect("tempdir");
    let sock = tmp.path().join("ctl.sock");
    let state = tmp.path().join("state");

    // Test rejection of --key-file
    let output1 = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(&sock)
        .arg("--state-dir")
        .arg(&state)
        .arg("--mode")
        .arg("refuse")
        .arg("--key-file")
        .arg("/tmp/real_key.txt")
        .output()
        .expect("execute harness");

    assert!(
        !output1.status.success(),
        "harness must reject --key-file with non-zero exit"
    );
    let stderr1 = String::from_utf8_lossy(&output1.stderr);
    assert!(
        stderr1.contains("real key arguments and files are strictly forbidden"),
        "stderr must explain key refusal, got: {}",
        stderr1
    );

    // Test rejection of arguments containing .key
    let output2 = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(&sock)
        .arg("--state-dir")
        .arg(&state)
        .arg("--mode")
        .arg("refuse")
        .arg("--signer-key")
        .arg("something.key")
        .output()
        .expect("execute harness");

    assert!(
        !output2.status.success(),
        "harness must reject any key file path with non-zero exit"
    );

    println!("VERIFIED: harness strictly rejects real key arguments");
}
