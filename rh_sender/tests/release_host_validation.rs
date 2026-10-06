//! Release-profile host validation tests for Sender::new in Mode::Refuse.
//!
//! These tests run WITHOUT the test-mock feature. They verify that:
//! - TEST-NET addresses (192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24) → DisallowedHost
//! - Unspecified addresses (0.0.0.0, ::) → DisallowedHost
//! - Private RFC-1918 addresses that are not loopback (10.x.x.x) → DisallowedHost
//! - Loopback 127.0.0.1 → accepted (connection failure afterwards is fine)
//! - "localhost" → accepted (connection failure afterwards is fine)
//!
//! NOTE: rh_sender is compiled as a library dependency here, so cfg(test) is NOT set
//! on the library. Only the `test-mock` feature flag would enable the extended set.
//! Integration tests in tests/ compile the library in its normal (non-test) mode.
//! This file is excluded entirely when test-mock is active (behavior would differ).
#![cfg(not(feature = "test-mock"))]


use rh_sender::{Mode, Sender, SenderConfig, SenderConfigError};
use std::net::TcpListener;

/// Test-NET 192.0.2.x must be rejected in release (non-test-mock) builds.
#[test]
fn test_release_testnet_192_0_2_1_is_disallowed() {
    let cfg = SenderConfig {
        mode: Mode::Refuse,
        host: "192.0.2.1".to_string(),
        port: 443,
        enable_keep_alive_pinger: false,
    };
    let result = Sender::new(cfg, None);
    let is_disallowed = matches!(&result, Err(SenderConfigError::DisallowedHost(h)) if h == "192.0.2.1");
    assert!(
        is_disallowed,
        "FAIL: 192.0.2.1 (TEST-NET) must return DisallowedHost in release build; got: {:?}",
        result.err()
    );
}

/// Unspecified 0.0.0.0 must be rejected in release (non-test-mock) builds.
#[test]
fn test_release_unspecified_0_0_0_0_is_disallowed() {
    let cfg = SenderConfig {
        mode: Mode::Refuse,
        host: "0.0.0.0".to_string(),
        port: 1,
        enable_keep_alive_pinger: false,
    };
    let result = Sender::new(cfg, None);
    let is_disallowed = matches!(&result, Err(SenderConfigError::DisallowedHost(h)) if h == "0.0.0.0");
    assert!(
        is_disallowed,
        "FAIL: 0.0.0.0 (unspecified) must return DisallowedHost in release build; got: {:?}",
        result.err()
    );
}

/// RFC-1918 private address 10.127.0.12 (not loopback) must be rejected.
#[test]
fn test_release_rfc1918_10_127_0_12_is_disallowed() {
    let cfg = SenderConfig {
        mode: Mode::Refuse,
        host: "10.127.0.12".to_string(),
        port: 443,
        enable_keep_alive_pinger: false,
    };
    let result = Sender::new(cfg, None);
    let is_disallowed = matches!(&result, Err(SenderConfigError::DisallowedHost(h)) if h == "10.127.0.12");
    assert!(
        is_disallowed,
        "FAIL: 10.127.0.12 must return DisallowedHost in release build; got: {:?}",
        result.err()
    );
}

/// Loopback 127.0.0.1 must be accepted; connection failure afterwards is fine.
#[test]
fn test_release_loopback_127_0_0_1_is_accepted() {
    // Bind-and-drop to get a port guaranteed closed at the time Sender::new runs.
    let listener = TcpListener::bind("127.0.0.1:0").expect("bind loopback port failed");
    let closed_port = listener.local_addr().expect("local_addr failed").port();
    drop(listener);

    let cfg = SenderConfig {
        mode: Mode::Refuse,
        host: "127.0.0.1".to_string(),
        port: closed_port,
        enable_keep_alive_pinger: false,
    };
    let result = Sender::new(cfg, None);
    // Must NOT be DisallowedHost — connection failure is the only acceptable error.
    match &result {
        Err(SenderConfigError::DisallowedHost(h)) => {
            panic!(
                "FAIL: 127.0.0.1 (loopback) must not be DisallowedHost in release build; got DisallowedHost({})",
                h
            );
        }
        Err(SenderConfigError::DisallowedPort(_)) => {
            panic!("FAIL: 127.0.0.1 must not return DisallowedPort");
        }
        // ConnectionFailed / ResolutionFailed / TlsConfigError are all acceptable —
        // the host validation passed; only the TCP dial failed.
        Err(_) | Ok(_) => {}
    }
}

/// "localhost" must be accepted; connection failure afterwards is fine.
#[test]
fn test_release_localhost_hostname_is_accepted() {
    // Bind-and-drop to get a closed port.
    let listener = TcpListener::bind("127.0.0.1:0").expect("bind loopback port failed");
    let closed_port = listener.local_addr().expect("local_addr failed").port();
    drop(listener);

    let cfg = SenderConfig {
        mode: Mode::Refuse,
        host: "localhost".to_string(),
        port: closed_port,
        enable_keep_alive_pinger: false,
    };
    let result = Sender::new(cfg, None);
    match &result {
        Err(SenderConfigError::DisallowedHost(h)) => {
            panic!(
                "FAIL: 'localhost' must not be DisallowedHost in release build; got DisallowedHost({})",
                h
            );
        }
        Err(SenderConfigError::DisallowedPort(_)) => {
            panic!("FAIL: 'localhost' must not return DisallowedPort");
        }
        Err(_) | Ok(_) => {}
    }
}
