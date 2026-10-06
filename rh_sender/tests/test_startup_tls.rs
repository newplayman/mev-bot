//! Regression test for production startup TLS config builder.
//!
//! Verifies that:
//! 1. Calling the production TLS-config builder (used by Sender::new) constructs an Arc<ClientConfig>
//!    with an explicit ring CryptoProvider and returns Ok without panicking, in a clean process
//!    where no global CryptoProvider was installed.
//! 2. Sender::new in Mode::Refuse with an unroutable / loopback-refused address does not panic
//!    during TLS config construction (TCP connection failure is expected and fine).

use rh_sender::{build_production_tls_config, Mode, Sender, SenderConfig, SenderConfigError};
use std::net::TcpListener;

#[test]
fn test_production_tls_config_builder_does_not_panic() {
    // In Rustls 0.23, ClientConfig::builder() panics if no process-level default CryptoProvider
    // is installed and multiple or zero provider features are detected.
    // Production code must explicitly configure ring via builder_with_provider.
    let config_res = build_production_tls_config();
    assert!(
        config_res.is_ok(),
        "build_production_tls_config() must succeed, got err: {:?}",
        config_res.err()
    );

    let config = config_res.unwrap();
    assert!(config.alpn_protocols.is_empty());

    // Also verify Sender::build_production_tls_config() produces Ok
    let sender_config_res = Sender::build_production_tls_config();
    assert!(
        sender_config_res.is_ok(),
        "Sender::build_production_tls_config() must succeed, got err: {:?}",
        sender_config_res.err()
    );
}

#[test]
fn test_sender_new_refuse_mode_loopback_refused_address_does_not_panic() {
    // Pick an unused loopback port by binding and immediately closing a listener.
    let listener = TcpListener::bind("127.0.0.1:0").expect("bind loopback port failed");
    let closed_port = listener.local_addr().expect("local_addr failed").port();
    drop(listener);

    let cfg = SenderConfig {
        mode: Mode::Refuse,
        host: "127.0.0.1".to_string(),
        port: closed_port,
        enable_keep_alive_pinger: false,
    };

    // Sender::new must execute TLS config construction without panicking.
    // It will proceed to connect to 127.0.0.1:closed_port and fail with ConnectionFailed.
    let res = Sender::new(cfg, None);
    match res {
        Err(SenderConfigError::ConnectionFailed(msg)) => {
            assert!(
                !msg.is_empty(),
                "connection failure message must be non-empty"
            );
        }
        Err(other) => {
            panic!("Expected ConnectionFailed on refused loopback port, got: {:?}", other);
        }
        Ok(_) => {
            panic!("Expected connection failure on closed port, but connection succeeded");
        }
    }
}

#[cfg(not(feature = "test-mock"))]
#[test]
fn test_sender_new_refuse_mode_unspecified_address_is_disallowed_host() {
    // 0.0.0.0 is unspecified. In production (non-test-mock) builds, it must be rejected.
    // Under cfg(any(test, feature = "test-mock")) the library is compiled without test-mock
    // for integration tests, but cfg(test) is NOT set on the library dependency.
    // Therefore Sender::new must return DisallowedHost for unspecified addresses.
    // (Under test-mock feature, 0.0.0.0 is accepted — tested in testmock_host_validation.rs.)
    let cfg = SenderConfig {
        mode: Mode::Refuse,
        host: "0.0.0.0".to_string(),
        port: 1,
        enable_keep_alive_pinger: false,
    };

    let res = Sender::new(cfg, None);
    match res {
        Err(SenderConfigError::DisallowedHost(h)) => {
            assert_eq!(h, "0.0.0.0", "DisallowedHost must carry the rejected host string");
        }
        Err(other) => {
            panic!("Expected DisallowedHost for 0.0.0.0 in production build, got: {:?}", other);
        }
        Ok(_) => {
            panic!("Expected DisallowedHost for 0.0.0.0, but Sender::new succeeded");
        }
    }
}

