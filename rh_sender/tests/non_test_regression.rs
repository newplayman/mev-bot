//! Integration tests verifying safety constraints from external crate consumer perspective.
#![allow(clippy::assertions_on_constants)]

use rh_sender::{Mode, Sender, SenderConfig, SenderConfigError, ALLOWED_HOST, ALLOWED_PORT, TEST_BYPASSES_COMPILED};
#[cfg(any(feature = "live", feature = "test-mock"))]
use rh_sender::{LiveKeyError, LiveKeys};

#[test]
fn test_consumer_view_test_bypasses_compiled_is_false() {
    // When rh_sender is consumed as a library without test-mock,
    // TEST_BYPASSES_COMPILED MUST be false.
    #[cfg(not(feature = "test-mock"))]
    assert!(
        !TEST_BYPASSES_COMPILED,
        "CRITICAL: TEST_BYPASSES_COMPILED must be false in compiled library dependency"
    );
    #[cfg(feature = "test-mock")]
    assert!(
        TEST_BYPASSES_COMPILED,
        "TEST_BYPASSES_COMPILED is true when test-mock feature is enabled"
    );
}

#[test]
fn test_consumer_view_endpoint_allow_list() {
    // Bad host
    let cfg_bad_host = SenderConfig {
        mode: Mode::Refuse,
        host: "unauthorized.sequencer.com".to_string(),
        port: 443,
        enable_keep_alive_pinger: false,
    };
    match Sender::new(cfg_bad_host, None) {
        Err(SenderConfigError::DisallowedHost(h)) => {
            assert_eq!(h, "unauthorized.sequencer.com");
        }
        res => panic!("Expected DisallowedHost, got {:?}", res.err()),
    }

    // Bad port
    let cfg_bad_port = SenderConfig {
        mode: Mode::Refuse,
        host: ALLOWED_HOST.to_string(),
        port: 8080,
        enable_keep_alive_pinger: false,
    };
    match Sender::new(cfg_bad_port, None) {
        Err(SenderConfigError::DisallowedPort(p)) => {
            assert_eq!(p, 8080);
        }
        res => panic!("Expected DisallowedPort, got {:?}", res.err()),
    }

    assert_eq!(ALLOWED_HOST, "sequencer.mainnet.chain.robinhood.com");
    assert_eq!(ALLOWED_PORT, 443);
}

#[test]
#[cfg(any(feature = "live", feature = "test-mock"))]
fn test_consumer_view_live_keys_enforcement() {
    // Verify LiveKeys cannot be loaded without RH_LIVE_ARMED=1
    // (Ensure env var is not set in this test scope)
    // SAFETY: Single-threaded test context clearing env var for isolation
    unsafe {
        std::env::remove_var("RH_LIVE_ARMED");
    }
    match LiveKeys::load() {
        Err(LiveKeyError::NotArmed) => {}
        res => panic!("Expected LiveKeyError::NotArmed, got {:?}", res),
    }
}

struct TempDirGuard(std::path::PathBuf);

impl Drop for TempDirGuard {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

/// m10: Automated regression test verifying M4 hard failure when release build has test-mock enabled.
#[test]
#[ignore]
fn test_m4_release_build_with_test_mock_fails_hard() {
    let manifest_dir = env!("CARGO_MANIFEST_DIR");
    let temp_dir_path = std::env::temp_dir().join(format!("rh_m4_guard_{}_{}", std::process::id(), std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos()));
    std::fs::create_dir_all(&temp_dir_path).expect("create temp dir");
    let _guard = TempDirGuard(temp_dir_path.clone());

    let output = std::process::Command::new("cargo")
        .args([
            "build",
            "--release",
            "--features",
            "test-mock",
            "--target-dir",
            temp_dir_path.to_str().unwrap(),
        ])
        .current_dir(manifest_dir)
        .output()
        .expect("execute cargo build");

    assert!(
        !output.status.success(),
        "CRITICAL: cargo build --release --features test-mock must exit non-zero"
    );

    let stderr = String::from_utf8_lossy(&output.stderr);
    let stdout = String::from_utf8_lossy(&output.stdout);
    let combined = format!("{}\n{}", stdout, stderr);

    let has_guard = combined.contains("feature 'test-mock' cannot be enabled in release builds")
        || combined.contains("feature 'test-helpers' cannot be enabled in release builds")
        || combined.contains("cannot be enabled in release builds");

    assert!(
        has_guard,
        "CRITICAL: M4 guard panic message must be present in build output, got:\n{}",
        combined
    );
}
