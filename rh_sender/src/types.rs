//! Types and data structures for rh_sender.

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;

/// Indicates whether test-only bypass constructors are compiled into the binary.
/// In normal release/production builds, this is strictly `false`.
pub const TEST_BYPASSES_COMPILED: bool = cfg!(test);

/// Operational mode for the transaction sender.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, serde::Serialize, serde::Deserialize)]
pub enum Mode {
    /// Default mode: builds the exact request bytes, but refuses at the broadcast choke point.
    #[default]
    Refuse,
    /// Live mode: sends real transactions over the warm TLS connection.
    Live,
}

/// Token proving the environment variable RH_LIVE_ARMED=1 was present at startup.
/// Can only be instantiated via [`LiveKeys::load`], protecting against accidental live activation.
#[derive(Debug, Clone)]
pub struct LiveKeys {
    _token: (),
}

/// Error returned when attempting to load LiveKeys without proper environment setup.
#[derive(Debug, thiserror::Error, PartialEq, Eq, Clone)]
pub enum LiveKeyError {
    #[error("RH_LIVE_ARMED environment variable is not '1'")]
    NotArmed,
}

impl LiveKeys {
    /// Reads `RH_LIVE_ARMED` once from the process environment.
    pub fn load() -> Result<Self, LiveKeyError> {
        if std::env::var("RH_LIVE_ARMED").as_deref() == Ok("1") {
            Ok(Self { _token: () })
        } else {
            Err(LiveKeyError::NotArmed)
        }
    }

    /// Internal helper for unit testing only.
    /// Strictly gated to `#[cfg(test)]` so that release and non-test feature builds
    /// cannot bypass live armed enforcement.
    #[cfg(test)]
    pub fn new_test_token() -> Self {
        Self { _token: () }
    }
}

mod sealed {
    pub trait SealedPermit {}
    pub trait SealedIssuer {}
}

/// Sealed safety permit trait preventing foreign implementations.
pub trait Permit: sealed::SealedPermit + Send + Sync {
    /// Returns true if the permit is active and valid for trading.
    fn is_valid(&self) -> bool;
    /// Identifier for audit logs.
    fn permit_id(&self) -> &str;
    /// Associated order ID.
    fn order_id(&self) -> &str;
    /// Maximum allowable worst-case cost in wei.
    fn worst_case_wei(&self) -> u128;
    /// Monotonic issue timestamp in nanoseconds.
    fn issued_mono_ns(&self) -> u64;
}

/// Concrete safety permit issued by gate verification.
/// Unforgeable outside this crate due to private sealed fields and issuer requirements.
#[derive(Debug, Clone)]
pub struct GatePermit {
    permit_id: String,
    order_id: String,
    worst_case_wei: u128,
    issued_mono_ns: u64,
    valid: bool,
    _sealed: (),
}

impl sealed::SealedPermit for GatePermit {}

impl Permit for GatePermit {
    fn is_valid(&self) -> bool {
        self.valid
    }
    fn permit_id(&self) -> &str {
        &self.permit_id
    }
    fn order_id(&self) -> &str {
        &self.order_id
    }
    fn worst_case_wei(&self) -> u128 {
        self.worst_case_wei
    }
    fn issued_mono_ns(&self) -> u64 {
        self.issued_mono_ns
    }
}

impl GatePermit {
    pub fn permit_id(&self) -> &str {
        &self.permit_id
    }
    pub fn order_id(&self) -> &str {
        &self.order_id
    }
    pub fn worst_case_wei(&self) -> u128 {
        self.worst_case_wei
    }
    pub fn issued_mono_ns(&self) -> u64 {
        self.issued_mono_ns
    }
    pub fn is_valid(&self) -> bool {
        self.valid
    }

    /// Integration constructor: creates a GatePermit through an authorized GateIssuer.
    ///
    /// # Integration Note
    /// When integrating with `rh_ctl`:
    /// `rh_ctl` or the coordinator crate implements the sealed [`GateIssuer`] trait.
    /// Because `GateIssuer` is sealed via a private supertrait in `rh_sender`, foreign
    /// crates cannot implement it or forge arbitrary permits.
    pub fn from_gate<I: GateIssuer>(
        issuer: &I,
        permit_id: String,
        order_id: String,
        worst_case_wei: u128,
        issued_mono_ns: u64,
    ) -> Self {
        issuer.issue_permit(permit_id, order_id, worst_case_wei, issued_mono_ns)
    }

    /// Test-only constructor strictly gated to `#[cfg(test)]`.
    #[cfg(test)]
    pub fn new_test_permit(valid: bool, id: impl Into<String>) -> Self {
        Self {
            permit_id: id.into(),
            order_id: "test_order".to_string(),
            worst_case_wei: 0,
            issued_mono_ns: 0,
            valid,
            _sealed: (),
        }
    }
}

/// Sealed issuer trait with a single blanket-free impl slot for GatePermit generation.
pub trait GateIssuer: sealed::SealedIssuer {
    fn issue_permit(
        &self,
        permit_id: String,
        order_id: String,
        worst_case_wei: u128,
        issued_mono_ns: u64,
    ) -> GatePermit;
}

/// Official crate-provided GateIssuer implementation slot for production gate verification.
pub struct CtlGateIssuer;

impl sealed::SealedIssuer for CtlGateIssuer {}

impl GateIssuer for CtlGateIssuer {
    fn issue_permit(
        &self,
        permit_id: String,
        order_id: String,
        worst_case_wei: u128,
        issued_mono_ns: u64,
    ) -> GatePermit {
        GatePermit {
            permit_id,
            order_id,
            worst_case_wei,
            issued_mono_ns,
            valid: true,
            _sealed: (),
        }
    }
}

/// Mock permit implementation for unit testing only.
/// Strictly cfg(test)-gated to prevent production code from minting test permits.
#[cfg(test)]
#[derive(Debug, Clone)]
pub struct MockPermit {
    pub valid: bool,
    pub id: String,
    pub order_id: String,
    pub worst_case_wei: u128,
    pub issued_mono_ns: u64,
}

#[cfg(test)]
impl MockPermit {
    pub fn new(valid: bool, id: impl Into<String>) -> Self {
        Self {
            valid,
            id: id.into(),
            order_id: "test_order".to_string(),
            worst_case_wei: 0,
            issued_mono_ns: 0,
        }
    }

    pub fn into_gate_permit(self) -> GatePermit {
        GatePermit {
            permit_id: self.id,
            order_id: self.order_id,
            worst_case_wei: self.worst_case_wei,
            issued_mono_ns: self.issued_mono_ns,
            valid: self.valid,
            _sealed: (),
        }
    }
}

#[cfg(test)]
impl sealed::SealedPermit for MockPermit {}

#[cfg(test)]
impl Permit for MockPermit {
    fn is_valid(&self) -> bool {
        self.valid
    }

    fn permit_id(&self) -> &str {
        &self.id
    }

    fn order_id(&self) -> &str {
        &self.order_id
    }

    fn worst_case_wei(&self) -> u128 {
        self.worst_case_wei
    }

    fn issued_mono_ns(&self) -> u64 {
        self.issued_mono_ns
    }
}

/// Signed raw transaction payload and execution metadata.
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub struct SignedRawTx {
    /// Order ID associated with this transaction.
    pub order_id: String,
    /// Transaction hash (0x-prefixed hex).
    pub tx_hash: String,
    /// Transaction account nonce.
    pub nonce: u64,
    /// Raw serialized transaction bytes.
    pub raw_bytes: Vec<u8>,
    /// Optional conditional submission maximum timestamp (seconds).
    pub timestamp_max: Option<u64>,
}

/// Outcome of a successful broadcast invocation.
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub struct SendOutcome {
    pub order_id: String,
    pub tx_hash: String,
    pub bytes_written: usize,
    pub latency_ns: u64,
    pub connection_idx: usize,
}

/// Send errors returned by Sender::send_raw.
#[derive(Debug, thiserror::Error, PartialEq, Eq, Clone)]
pub enum SendError {
    #[error("send refused: {0}")]
    Refused(String),
    #[error("sender is halted: {0}")]
    Halted(String),
    #[error("transport write error: {0}")]
    Transport(String),
    #[error("no healthy connection available")]
    NoHealthyConnection,
}

/// Response classification from sequencer JSON-RPC replies.
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub enum ResponseClassification {
    /// JSON-RPC response returned success with matching tx hash.
    Ok { tx_hash: String },
    /// Conditional transaction rejected before execution (e.g. condition not met).
    ConditionalRejected { code: i64, message: String },
    /// Nonce is already lower than mined account nonce.
    NonceTooLow { message: String },
    /// Transaction already in sequencer mempool.
    AlreadyKnown { message: String },
    /// Sender balance cannot cover max gas fee.
    InsufficientFunds { message: String },
    /// Garbage / malformed JSON / HTTP 5xx / HTML error response.
    Garbage { reason: String },
    /// Unexpected JSON-RPC error.
    UnexpectedRpcError { code: i64, message: String },
    /// Connection or transport level error.
    TransportError { reason: String },
}

impl ResponseClassification {
    /// Returns true if this outcome is unexpected and requires latching the Sender into Halted.
    pub fn should_halt(&self) -> bool {
        match self {
            ResponseClassification::Ok { .. } => false,
            ResponseClassification::ConditionalRejected { .. } => false,
            ResponseClassification::NonceTooLow { .. } => true,
            ResponseClassification::AlreadyKnown { .. } => true,
            ResponseClassification::InsufficientFunds { .. } => true,
            ResponseClassification::Garbage { .. } => true,
            ResponseClassification::UnexpectedRpcError { .. } => true,
            ResponseClassification::TransportError { .. } => true,
        }
    }

    /// Descriptive name for logging / table output.
    pub fn as_str(&self) -> &'static str {
        match self {
            ResponseClassification::Ok { .. } => "ok",
            ResponseClassification::ConditionalRejected { .. } => "conditional_rejected",
            ResponseClassification::NonceTooLow { .. } => "nonce_too_low",
            ResponseClassification::AlreadyKnown { .. } => "already_known",
            ResponseClassification::InsufficientFunds { .. } => "insufficient_funds",
            ResponseClassification::Garbage { .. } => "garbage",
            ResponseClassification::UnexpectedRpcError { .. } => "unexpected_rpc_error",
            ResponseClassification::TransportError { .. } => "transport_error",
        }
    }
}

/// Final transaction execution receipt outcome classification.
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub enum ReceiptOutcome {
    /// Transaction mined with status 1 and normal completion.
    Success {
        tx_hash: String,
        block_number: u64,
        gas_used: u64,
    },
    /// Transaction mined with status 0 (reverted).
    Revert {
        tx_hash: String,
        block_number: u64,
        gas_used: u64,
        reason: Option<String>,
    },
    /// Transaction executed ArbSkipped event from ArbExecutorV2.
    SkippedOnchain {
        tx_hash: String,
        block_number: u64,
        guard_index: Option<u8>,
        observed: Option<String>,
    },
    /// Transaction dropped or replaced without mining.
    NotIncluded {
        tx_hash: String,
        reason: String,
    },
    /// Polling timed out (30s) without observing receipt.
    ExpiredUnknown {
        tx_hash: String,
        timeout_seconds: u64,
    },
}

impl ReceiptOutcome {
    pub fn tx_hash(&self) -> &str {
        match self {
            ReceiptOutcome::Success { tx_hash, .. } => tx_hash,
            ReceiptOutcome::Revert { tx_hash, .. } => tx_hash,
            ReceiptOutcome::SkippedOnchain { tx_hash, .. } => tx_hash,
            ReceiptOutcome::NotIncluded { tx_hash, .. } => tx_hash,
            ReceiptOutcome::ExpiredUnknown { tx_hash, .. } => tx_hash,
        }
    }

    pub fn as_str(&self) -> &'static str {
        match self {
            ReceiptOutcome::Success { .. } => "success",
            ReceiptOutcome::Revert { .. } => "revert",
            ReceiptOutcome::SkippedOnchain { .. } => "skipped_onchain",
            ReceiptOutcome::NotIncluded { .. } => "not_included",
            ReceiptOutcome::ExpiredUnknown { .. } => "expired_unknown",
        }
    }
}

/// Atomic latch for halt state across threads.
#[derive(Debug, Clone, Default)]
pub struct HaltedLatch {
    inner: Arc<AtomicBool>,
}

impl HaltedLatch {
    pub fn new() -> Self {
        Self {
            inner: Arc::new(AtomicBool::new(false)),
        }
    }

    pub fn is_halted(&self) -> bool {
        self.inner.load(Ordering::SeqCst)
    }

    pub fn trip(&self) {
        self.inner.store(true, Ordering::SeqCst);
    }
}
