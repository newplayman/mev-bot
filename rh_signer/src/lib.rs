//! # Key loading is fail-closed
//!
//! There is no public API that loads a private key without an expected-address check:
//! the raw file loader is crate-private, and the only public loader
//! ([`load_key_file_with_expected_address`]) as well as [`ExecutorSigner::new`] require the
//! expected signer address and refuse on mismatch / missing / malformed.
//!
//! ```compile_fail,E0603
//! // the unchecked raw loader must not be reachable from outside the crate
//! use rh_signer::key::load_key_file;
//! ```
//!
//! ```compile_fail,E0425
//! // ... nor from the crate root
//! let _ = rh_signer::load_key_file("k");
//! ```

pub mod abi;
pub mod error;
pub mod key;
pub mod rlp;
pub mod signer;
pub mod types;

pub use error::{KeyFileError, SignRefused};
pub use key::{
    check_key_file_perms, check_key_file_perms_with_uid, load_key_file_with_expected_address,
    RedactedKey,
};
pub use signer::{
    ExecutorSigner, ABSOLUTE_MAX_BLOCK_HORIZON, ABSOLUTE_MAX_DEADLINE_HORIZON_S,
    ABSOLUTE_MAX_FEE_PER_GAS_WEI, ABSOLUTE_MAX_GAS_LIMIT, CHAIN_ID, DEFAULT_MAX_BLOCK_HORIZON,
    DEFAULT_MAX_DEADLINE_HORIZON_S, DEFAULT_MAX_FEE_PER_GAS_WEI, DEFAULT_MAX_GAS_LIMIT,
    L2_BLOCK_SANITY_MIN,
};
pub use types::{ArbPlan, PoolGuard, SignedExecArb};
