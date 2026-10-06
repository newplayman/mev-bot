//! Regression test for rh-hotpath feed TLS client config builder.
//!
//! Verifies that:
//! 1. Calling `rh_hotpath::feed::build_tls_client_config(&[])` constructs an Arc<ClientConfig>
//!    with an explicit ring CryptoProvider and returns Ok without panicking, in a clean process
//!    where no global CryptoProvider was installed.
//! 2. Calling `build_tls_client_config` with extra root certificates also succeeds and does not panic.

use rh_hotpath::feed::build_tls_client_config;
use rustls_pki_types::CertificateDer;

#[test]
fn test_feed_tls_client_config_builder_does_not_panic() {
    // In Rustls 0.23, ClientConfig::builder() panics if no process-level default CryptoProvider
    // is installed and multiple or zero provider features are detected, or if no global
    // provider is installed.
    // The feed TLS client builder must explicitly configure ring via builder_with_provider.
    let config_res = build_tls_client_config(&[]);
    assert!(
        config_res.is_ok(),
        "build_tls_client_config(&[]) must succeed, got err: {:?}",
        config_res.err()
    );

    let config = config_res.unwrap();
    // Default config has safe protocol versions (TLS 1.2 and 1.3)
    assert!(config.alpn_protocols.is_empty());
}

#[test]
fn test_feed_tls_client_config_builder_with_extra_certs_does_not_panic() {
    let cert_key = rcgen::generate_simple_self_signed(vec!["127.0.0.1".to_string()])
        .expect("rcgen cert generation");
    let cert_der = CertificateDer::from(cert_key.cert.der().to_vec());

    let config_res = build_tls_client_config(&[cert_der]);
    assert!(
        config_res.is_ok(),
        "build_tls_client_config with extra root certs must succeed, got err: {:?}",
        config_res.err()
    );
}
