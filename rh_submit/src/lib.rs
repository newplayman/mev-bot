//! rh_submit: Integrated send chain for rh-hotpath.
//!
//! Integrates:
//! - `rh_plan`: Arb plan, guards, and calldata generation
//! - `rh_ctl`: Fail-closed gate verification, presend journal fdatasync, and lease management
//! - `rh_signer`: Restricted zeroizing ECDSA signer with exact calldata validation
//! - `rh_sender`: Pre-warmed TLS sender with unforgeable gate permit enforcement (refuse by default)

#[cfg(all(feature = "live", any(feature = "test-mock", feature = "perf")))]
compile_error!("feature 'live' is mutually exclusive with test-mock / perf");

#[cfg(any(test, feature = "test-mock"))]
pub mod mock_rpc;
pub mod gas_model;
pub mod nonce_poller;
pub mod path_safety;
pub mod reconcile;
pub mod signer_load;
pub mod shadow_observer;
pub mod submitter;
pub mod types;

pub use nonce_poller::NoncePoller;
pub use reconcile::{verify_local_nonce, verify_local_nonce_ext, NONCE_CHECK_POLL_S, NONCE_CHECK_WINDOW_S};
pub use submitter::{pre_send_window_check, Submitter};
pub use shadow_observer::ShadowCandidateObserver;
pub use types::{SubmitError, SubmitInput, SubmitMode, SubmitOutcome, SubmitTiming};

/// Guard constant indicating whether test bypasses are compiled into ANY crate of the send chain
/// (rh_sender's `test-mock` bypasses or rh_ctl's `test-helpers`). In a production build it is `false`.
pub const TEST_BYPASSES_COMPILED: bool =
    rh_sender::TEST_BYPASSES_COMPILED || rh_ctl::build_info::TEST_BYPASSES_COMPILED;

/// Shared startup guard for any binary that links this crate (rh-ctl-harness today, rh_engine later).
///
/// Public path: `rh_submit::assert_backdoor_build_is_offline`.
///
/// If this build carries test bypasses (`TEST_BYPASSES_COMPILED == true`), the process may only run
/// in `Refuse`, `Shadow` or `MockLive` mode AND every configured network endpoint must be a literal
/// loopback IP (`127.0.0.0/8` or `::1`, with or without `:port` / `[..]:port`). Anything else
/// (Live mode, a hostname, a non-loopback / unspecified IP, an unparsable endpoint) returns `Err`
/// and the caller MUST exit non-zero BEFORE opening any socket.
/// In a normal build (no bypasses) this returns `Ok(())` and imposes no endpoint restriction.
pub fn assert_backdoor_build_is_offline<S: AsRef<str>>(
    mode: SubmitMode,
    endpoints: &[S],
) -> Result<(), SubmitError> {
    assert_backdoor_build_is_offline_with(TEST_BYPASSES_COMPILED, mode, endpoints)
}

/// Same as [`assert_backdoor_build_is_offline`] with the "bypasses compiled" flag injected, so the
/// refusal logic is testable in any build.
pub fn assert_backdoor_build_is_offline_with<S: AsRef<str>>(
    bypasses_compiled: bool,
    #[allow(unused_variables)]
    mode: SubmitMode,
    endpoints: &[S],
) -> Result<(), SubmitError> {
    if !bypasses_compiled {
        return Ok(());
    }
    #[cfg(any(feature = "live", feature = "test-mock"))]
    if mode == SubmitMode::Live {
        return Err(SubmitError::BackdoorBuildNotOffline(
            "Live mode is forbidden in a build with test bypasses compiled".to_string(),
        ));
    }
    for ep in endpoints {
        let ep = ep.as_ref().trim();
        match parse_endpoint_ip(ep) {
            Some(ip) if ip.is_loopback() => {}
            Some(ip) => {
                return Err(SubmitError::BackdoorBuildNotOffline(format!(
                    "endpoint '{}' resolves to non-loopback IP {}",
                    ep, ip
                )));
            }
            None => {
                return Err(SubmitError::BackdoorBuildNotOffline(format!(
                    "endpoint '{}' is not a literal IP address (hostnames are refused)",
                    ep
                )));
            }
        }
    }
    Ok(())
}

fn parse_endpoint_ip(mut ep: &str) -> Option<std::net::IpAddr> {
    for prefix in &["ws://", "wss://", "http://", "https://"] {
        if let Some(rest) = ep.strip_prefix(prefix) {
            ep = rest;
            break;
        }
    }
    if let Some((host_port, _)) = ep.split_once('/') {
        ep = host_port;
    }
    if let Ok(sa) = ep.parse::<std::net::SocketAddr>() {
        return Some(sa.ip());
    }
    if let Ok(ip) = ep.parse::<std::net::IpAddr>() {
        return Some(ip);
    }
    if let Some(inner) = ep.strip_prefix('[').and_then(|r| r.strip_suffix(']')) {
        return inner.parse::<std::net::IpAddr>().ok();
    }
    None
}
