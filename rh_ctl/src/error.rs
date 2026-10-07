use serde::{Deserialize, Serialize};
use std::fmt;

/// Refusal reasons matching §4 items 1-8 of RUST_HOTPATH_SPEC_CN.md & CTL_INTERFACE_DRAFT_CN.md.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum RefusalReason {
    /// Item 1: No active lease is granted.
    NoValidLease,
    /// Item 1: Lease has expired according to monotonic clock.
    LeaseExpired,
    /// Item 1: Lease remaining orders count is 0.
    OrdersLeftZero,
    /// Item 1: Lease remaining spend (wei) is less than worst-case wei.
    SpendInsufficient,
    /// Item 2: Heartbeat age exceeds 3.0 s (or disconnected).
    HeartbeatTimeout,
    /// Item 2: Governor reported governor_ok = false (treated as revoke).
    GovernorNotOk,
    /// Item 3: Outcome ack for previous order has not been received yet.
    PreviousOutcomeAckPending,
    /// Item 4: Synchronous stat() found LIVE_STOP kill file present.
    KillFilePresent,
    /// Item 5: Required Rust-side keys missing (mode!=live, RH_LIVE_ARMED!=1, CLI confirmation missing).
    KeysNotMet,
    /// Item 5: Submitter state flock (<state_file>.lock) not held.
    StateFlockNotHeld,
    /// Item 6: An order is already in-flight (limit <= 1) or permit uncommitted.
    InFlightFull,
    /// Item 6: Quote block is older than head - max_quote_lag_blocks.
    StaleQuoteBlock,
    /// Item 8: Nonce mismatch (expected nonce != order nonce).
    NonceMismatch,
    /// Item 8: Permanent halt latched due to critical error or operator intervention.
    Halted,
    /// M2: Wall time drift exceeds threshold (|Δnow| > 2 s).
    WallTimeDrift,
    /// M2: Head block does not match independent block clock.
    HeadBlockMismatch,
    /// M2: Independent head block is non-monotonic.
    HeadNonMonotonic,
    /// The observed node head is missing, disconnected, or older than the configured bound.
    HeadStale,
    /// Recommended: Gate refuses when executor address is empty or zero.
    InvalidExecutor,
    /// M5: Execution safely stopped before commit due to Refuse/Shadow mode.
    #[serde(rename = "refuse_mode")]
    RefuseMode,
    /// D3: Journal preallocated capacity exhausted; hot path never grows file.
    #[serde(rename = "JOURNAL_FULL")]
    JournalFull,
    /// m1: order_id (or lease_id) longer than the 64-byte journal slot would be truncated and could
    /// never be matched by its outcome (permanent open order) -> refused at check time.
    #[serde(rename = "ORDER_ID_TOO_LONG")]
    OrderIdTooLong,
    /// Item 1: Worst-case gas wei for this order exceeds the per-order gas cap set by the lease.
    /// Python 8eef5af tools/live/live_submitter.py:1133: `if worst > gc.max_gas_wei_per_trade:`.
    GasPerOrderExceeded,
    /// Item 2: Pre-send nonce check: on-chain pending count does not match order nonce (chain moved ahead).
    #[serde(rename = "NONCE_MISMATCH_PRESEND")]
    NonceMismatchPreSend,
    /// Item 4: Pre-send nonce check: local nonce is ahead of on-chain pending count.
    #[serde(rename = "NONCE_AHEAD_OF_CHAIN")]
    NonceAheadOfChain,
    /// Local nonce is ahead while the post-send grace window is still open.
    #[serde(rename = "NONCE_AHEAD_WITHIN_GRACE")]
    NonceAheadWithinGrace,
    /// Item 2: Pre-send nonce check: nonce poller snapshot is stale (> 2s old) or poller is dead/panicked.
    #[serde(rename = "NONCE_POLLER_STALE")]
    NoncePollerStale,
    /// SignerLimits (max_gas_limit, max_fee_per_gas, etc.) exceeded prior to signing.
    SignerLimitExceeded,
}

impl RefusalReason {
    pub const ALL: [Self; 28] = [
        Self::NoValidLease,
        Self::LeaseExpired,
        Self::OrdersLeftZero,
        Self::SpendInsufficient,
        Self::HeartbeatTimeout,
        Self::GovernorNotOk,
        Self::PreviousOutcomeAckPending,
        Self::KillFilePresent,
        Self::KeysNotMet,
        Self::StateFlockNotHeld,
        Self::InFlightFull,
        Self::StaleQuoteBlock,
        Self::NonceMismatch,
        Self::Halted,
        Self::WallTimeDrift,
        Self::HeadBlockMismatch,
        Self::HeadNonMonotonic,
        Self::HeadStale,
        Self::InvalidExecutor,
        Self::RefuseMode,
        Self::JournalFull,
        Self::OrderIdTooLong,
        Self::GasPerOrderExceeded,
        Self::NonceMismatchPreSend,
        Self::NonceAheadOfChain,
        Self::NonceAheadWithinGrace,
        Self::NoncePollerStale,
        Self::SignerLimitExceeded,
    ];

    pub const VARIANT_COUNT: usize = Self::ALL.len();

    pub fn as_str(&self) -> &'static str {
        match self {
            Self::NoValidLease => "NO_VALID_LEASE",
            Self::LeaseExpired => "LEASE_EXPIRED",
            Self::OrdersLeftZero => "ORDERS_LEFT_ZERO",
            Self::SpendInsufficient => "SPEND_INSUFFICIENT",
            Self::HeartbeatTimeout => "HEARTBEAT_TIMEOUT",
            Self::GovernorNotOk => "GOVERNOR_NOT_OK",
            Self::PreviousOutcomeAckPending => "PREVIOUS_OUTCOME_ACK_PENDING",
            Self::KillFilePresent => "KILL_FILE_PRESENT",
            Self::KeysNotMet => "KEYS_NOT_MET",
            Self::StateFlockNotHeld => "STATE_FLOCK_NOT_HELD",
            Self::InFlightFull => "IN_FLIGHT_FULL",
            Self::StaleQuoteBlock => "STALE_QUOTE_BLOCK",
            Self::NonceMismatch => "NONCE_MISMATCH",
            Self::Halted => "HALTED",
            Self::WallTimeDrift => "WALL_TIME_DRIFT",
            Self::HeadBlockMismatch => "HEAD_BLOCK_MISMATCH",
            Self::HeadNonMonotonic => "HEAD_NON_MONOTONIC",
            Self::HeadStale => "HEAD_STALE",
            Self::InvalidExecutor => "INVALID_EXECUTOR",
            Self::RefuseMode => "refuse_mode",
            Self::JournalFull => "JOURNAL_FULL",
            Self::OrderIdTooLong => "ORDER_ID_TOO_LONG",
            Self::GasPerOrderExceeded => "GAS_PER_ORDER_EXCEEDED",
            Self::NonceMismatchPreSend => "NONCE_MISMATCH_PRESEND",
            Self::NonceAheadOfChain => "NONCE_AHEAD_OF_CHAIN",
            Self::NonceAheadWithinGrace => "NONCE_AHEAD_WITHIN_GRACE",
            Self::NoncePollerStale => "NONCE_POLLER_STALE",
            Self::SignerLimitExceeded => "SIGNER_LIMIT_EXCEEDED",
        }
    }
}

impl fmt::Display for RefusalReason {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}", self.as_str())
    }
}

/// Refusal details emitted on gate rejection.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Refusal {
    pub order_id: String,
    pub reason: RefusalReason,
    pub quote_block: u64,
    pub head_block: u64,
}

impl fmt::Display for Refusal {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "order {} refused: {} (quote_block={}, head_block={})",
            self.order_id, self.reason, self.quote_block, self.head_block
        )
    }
}

impl std::error::Error for Refusal {}

/// General control plane errors.
#[derive(Debug)]
pub enum CtlError {
    Io(std::io::Error),
    Json(serde_json::Error),
    ProtocolViolation(String),
    DirectoryPermission(String),
    StateFlockFailed(String),
    JournalCorrupt(String),
    JournalFull,
    AlreadyHalted(String),
    /// Fail-closed settlement violation (e.g. malformed receipt); the gate has been halted.
    SettlementHalt(String),
    /// Lease grant refused by the absolute spend / gas cap validation.
    LeaseRefused(String),
    /// commit_sent refused at the last moment (lease revoked / governor_ok=false / lease replaced
    /// between reserve and commit). Nothing was journaled, debited or sent.
    CommitRefused(RefusalReason),
    /// Evidence lookup or RPC query failed during settlement reconciliation.
    ReconciliationFailed(String),
}

impl fmt::Display for CtlError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Io(e) => write!(f, "IO error: {}", e),
            Self::Json(e) => write!(f, "JSON error: {}", e),
            Self::ProtocolViolation(s) => write!(f, "Protocol violation: {}", s),
            Self::DirectoryPermission(s) => write!(f, "Directory permission error: {}", s),
            Self::StateFlockFailed(s) => write!(f, "State flock error: {}", s),
            Self::JournalCorrupt(s) => write!(f, "Journal corruption: {}", s),
            Self::JournalFull => write!(f, "Journal full: preallocated capacity exhausted"),
            Self::AlreadyHalted(s) => write!(f, "Control plane halted: {}", s),
            Self::SettlementHalt(s) => write!(f, "Settlement halt: {}", s),
            Self::LeaseRefused(s) => write!(f, "Lease refused: {}", s),
            Self::CommitRefused(r) => write!(f, "Commit refused: {}", r),
            Self::ReconciliationFailed(s) => write!(f, "Reconciliation failed: {}", s),
        }
    }
}

impl std::error::Error for CtlError {}

impl From<std::io::Error> for CtlError {
    fn from(e: std::io::Error) -> Self {
        Self::Io(e)
    }
}

impl From<serde_json::Error> for CtlError {
    fn from(e: serde_json::Error) -> Self {
        Self::Json(e)
    }
}
