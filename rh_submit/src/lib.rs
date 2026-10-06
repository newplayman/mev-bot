//! rh_submit: Integrated send chain for rh-hotpath.
//!
//! Integrates:
//! - `rh_plan`: Arb plan, guards, and calldata generation
//! - `rh_ctl`: Fail-closed gate verification, presend journal fdatasync, and lease management
//! - `rh_signer`: Restricted zeroizing ECDSA signer with exact calldata validation
//! - `rh_sender`: Pre-warmed TLS sender with unforgeable gate permit enforcement (refuse by default)

#[cfg(any(test, feature = "test-mock"))]
pub mod mock_rpc;
pub mod path_safety;
pub mod reconcile;
pub mod submitter;
pub mod types;

pub use submitter::Submitter;
pub use types::{SubmitError, SubmitInput, SubmitMode, SubmitOutcome, SubmitTiming};

/// Guard constant indicating whether test bypasses are compiled in rh_sender.
pub const TEST_BYPASSES_COMPILED: bool = rh_sender::TEST_BYPASSES_COMPILED;
