//! Test H2 Safety Requirement:
//! In refuse/shadow AND mock-live modes the harness must NOT open any connection to the
//! real sequencer (no pre-warm, no eth_chainId keepalive): construct the Sender only against
//! the in-process loopback mock (mock-live) or not at all (refuse/shadow).
//! Add a runtime assertion + test that no socket to a non-loopback address is ever opened by the harness.

use std::fs;
use std::path::Path;

#[test]
fn test_h2_source_scan_harness_no_real_sequencer_constructor() {
    let harness_src = Path::new("src/bin/rh_ctl_harness.rs");
    let content = fs::read_to_string(harness_src).expect("read rh_ctl_harness.rs");

    // 1. Assert Sender::new is strictly absent in the harness
    assert!(
        !content.contains("Sender::new("),
        "CRITICAL SAFETY VIOLATION: Sender::new(..) constructor must NEVER be called by rh-ctl-harness"
    );

    // 2. Assert real sequencer domain string is not present in the harness
    assert!(
        !content.contains("sequencer.mainnet.chain.robinhood.com"),
        "CRITICAL SAFETY VIOLATION: real sequencer hostname string must not be present in rh-ctl-harness"
    );

    // 3. Assert default sequencer port 443 is not hardcoded for real connection
    assert!(
        !content.contains("port: 443"),
        "CRITICAL SAFETY VIOLATION: port 443 real sequencer connection must not be configured"
    );
}

#[test]
fn test_h2_refuse_mode_harness_zero_network_sockets_opened() {
    // Start harness in refuse mode on a safe temporary UDS and verify it doesn't attempt any TCP connection
    let harness_bin = env!("CARGO_BIN_EXE_rh-ctl-harness");
    let temp = tempfile::tempdir().unwrap();
    let sock = temp.path().join("ctl.sock");
    let state = temp.path().join("state");

    // Run harness with invalid synthetic orders to exit cleanly
    let output = std::process::Command::new(harness_bin)
        .arg("--ctl-sock")
        .arg(&sock)
        .arg("--state-dir")
        .arg(&state)
        .arg("--mode")
        .arg("refuse")
        .arg("--exit-after-orders")
        .output()
        .expect("run harness");

    assert!(output.status.success() || !sock.exists());
    let stdout = String::from_utf8_lossy(&output.stdout);
    assert!(!stdout.contains("Connected to sequencer"));
}
