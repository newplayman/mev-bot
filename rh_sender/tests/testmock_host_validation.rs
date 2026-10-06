//! Test-mock host validation tests: verifies that TEST-NET and unspecified addresses
//! are accepted by the host validation logic when the test-mock feature is enabled.
//!
//! This file requires the "test-mock" feature.
//! Under that feature, the library's is_loopback_or_testnet() check applies.
//! We test via refuse_mode_host_accepted_in_test_build() to avoid TCP connection timeouts.

#![cfg(feature = "test-mock")]

use rh_sender::refuse_mode_host_accepted_in_test_build;

/// Under test-mock, TEST-NET 192.0.2.1 must be accepted by host validation.
#[test]
fn test_testmock_testnet_192_0_2_1_is_accepted() {
    let accepted = refuse_mode_host_accepted_in_test_build("192.0.2.1");
    assert!(
        accepted,
        "FAIL: 192.0.2.1 (TEST-NET 192.0.2.0/24) must be accepted in test-mock build; got false"
    );
}

/// Under test-mock, TEST-NET 198.51.100.5 must be accepted by host validation.
#[test]
fn test_testmock_testnet_198_51_100_5_is_accepted() {
    let accepted = refuse_mode_host_accepted_in_test_build("198.51.100.5");
    assert!(
        accepted,
        "FAIL: 198.51.100.5 (TEST-NET 198.51.100.0/24) must be accepted in test-mock build; got false"
    );
}

/// Under test-mock, TEST-NET 203.0.113.1 must be accepted by host validation.
#[test]
fn test_testmock_testnet_203_0_113_1_is_accepted() {
    let accepted = refuse_mode_host_accepted_in_test_build("203.0.113.1");
    assert!(
        accepted,
        "FAIL: 203.0.113.1 (TEST-NET 203.0.113.0/24) must be accepted in test-mock build; got false"
    );
}

/// Under test-mock, unspecified 0.0.0.0 must be accepted by host validation.
#[test]
fn test_testmock_unspecified_0_0_0_0_is_accepted() {
    let accepted = refuse_mode_host_accepted_in_test_build("0.0.0.0");
    assert!(
        accepted,
        "FAIL: 0.0.0.0 (unspecified) must be accepted in test-mock build; got false"
    );
}

/// Loopback 127.0.0.1 must be accepted in both test-mock and production.
#[test]
fn test_testmock_loopback_127_0_0_1_is_accepted() {
    let accepted = refuse_mode_host_accepted_in_test_build("127.0.0.1");
    assert!(
        accepted,
        "FAIL: 127.0.0.1 must be accepted in test-mock build; got false"
    );
}

/// "localhost" must be accepted in both test-mock and production.
#[test]
fn test_testmock_localhost_is_accepted() {
    let accepted = refuse_mode_host_accepted_in_test_build("localhost");
    assert!(
        accepted,
        "FAIL: 'localhost' must be accepted in test-mock build; got false"
    );
}

/// An arbitrary non-test non-loopback IP (e.g. public internet) must NOT be accepted
/// even in test-mock mode.
#[test]
fn test_testmock_public_ip_is_not_accepted() {
    let accepted = refuse_mode_host_accepted_in_test_build("8.8.8.8");
    assert!(
        !accepted,
        "FAIL: 8.8.8.8 (public IP) must NOT be accepted by refuse_mode_host_accepted_in_test_build; got true"
    );
}
