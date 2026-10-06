//! Safety validation for rh-engine (H1 paths & H2 network loopback enforcement).
//!
//! When TEST_BYPASSES_COMPILED is true (debug profile / test-mock feature enabled),
//! all network endpoints (Node WS, Node RPC, Mock Sequencer, Mock RPC, feed)
//! MUST be loopback only.

use crate::live_rpc::is_loopback_host;
use std::net::SocketAddr;
use url::Url;

/// Checks if an endpoint string (URL, host:port, or IP:port) is strictly loopback.
pub fn is_loopback_endpoint(endpoint: &str) -> bool {
    if let Ok(url) = Url::parse(endpoint) {
        if let Some(host) = url.host_str() {
            return is_loopback_host(host);
        }
    }
    if let Ok(addr) = endpoint.parse::<SocketAddr>() {
        return addr.ip().is_loopback();
    }
    if let Some((host, _port)) = endpoint.rsplit_once(':') {
        let clean_host = host.trim_start_matches('[').trim_end_matches(']');
        return is_loopback_host(clean_host);
    }
    is_loopback_host(endpoint)
}

/// Refuses non-loopback endpoints when TEST_BYPASSES_COMPILED is true.
/// (Local equivalent of the shared helper from r20/rust-p3c-submit).
pub fn verify_endpoint_loopback_if_test_bypasses(
    endpoint_name: &str,
    endpoint: &str,
) -> Result<(), String> {
    if rh_submit::TEST_BYPASSES_COMPILED && !is_loopback_endpoint(endpoint) {
        return Err(format!(
            "security violation: TEST_BYPASSES_COMPILED requires loopback endpoint for '{}', got: {}",
            endpoint_name, endpoint
        ));
    }
    Ok(())
}

/// Re-exported shared helper from `rh_submit` (FIX5).
pub use rh_submit::assert_backdoor_build_is_offline;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_loopback_endpoint_detection() {
        assert!(is_loopback_endpoint("ws://127.0.0.1:8548"));
        assert!(is_loopback_endpoint("http://127.0.0.1:8547"));
        assert!(is_loopback_endpoint("http://localhost:8547"));
        assert!(is_loopback_endpoint("127.0.0.1:18547"));
        assert!(!is_loopback_endpoint("ws://192.168.1.5:8548"));
        assert!(!is_loopback_endpoint("http://example.com:8547"));
        assert!(!is_loopback_endpoint("https://arbitrum-one.publicnode.com"));
    }

    #[test]
    fn test_assert_backdoor_build_is_offline() {
        assert!(assert_backdoor_build_is_offline(rh_submit::SubmitMode::Refuse, &["ws://127.0.0.1:1", "http://127.0.0.1:2"]).is_ok());
        if rh_submit::TEST_BYPASSES_COMPILED {
            assert!(assert_backdoor_build_is_offline(rh_submit::SubmitMode::Live, &["ws://127.0.0.1:1"]).is_err());
            assert!(assert_backdoor_build_is_offline(rh_submit::SubmitMode::Shadow, &["ws://10.1.2.3:1"]).is_err());
        } else {
            // release build without backdoors: the guard must not trigger
            assert!(assert_backdoor_build_is_offline(rh_submit::SubmitMode::Shadow, &["ws://10.1.2.3:1"]).is_ok());
        }
    }

    #[test]
    fn test_verify_endpoint_loopback() {
        assert!(verify_endpoint_loopback_if_test_bypasses("node_ws", "ws://127.0.0.1:8548").is_ok());
        if rh_submit::TEST_BYPASSES_COMPILED {
            assert!(verify_endpoint_loopback_if_test_bypasses(
                "remote_rpc",
                "https://arbitrum-one.publicnode.com"
            )
            .is_err());
        }
    }
}
