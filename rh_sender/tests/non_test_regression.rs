//! Integration tests verifying safety constraints from external crate consumer perspective.
#![allow(clippy::assertions_on_constants)]

use rh_sender::{
    LiveKeyError, LiveKeys, Mode, Sender, SenderConfig, SenderConfigError, ALLOWED_HOST,
    ALLOWED_PORT, TEST_BYPASSES_COMPILED,
};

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
