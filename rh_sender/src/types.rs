//! Types and data structures for rh_sender.

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Instant;

/// Indicates whether test-only bypass constructors are compiled into the binary.
/// In normal release/production builds, this is strictly `false`.
pub const TEST_BYPASSES_COMPILED: bool = cfg!(any(test, feature = "test-mock"));

/// Operational mode for the transaction sender.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, serde::Serialize, serde::Deserialize)]
pub enum Mode {
    /// Default mode: builds the exact request bytes, but refuses at the broadcast choke point.
    #[default]
    Refuse,
    /// Live mode: sends real transactions over the warm TLS connection.
    #[cfg(any(feature = "live", feature = "test-mock", test))]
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
    #[cfg(any(feature = "live", feature = "test-mock", test))]
    pub fn load() -> Result<Self, LiveKeyError> {
        if std::env::var("RH_LIVE_ARMED").as_deref() == Ok("1") {
            Ok(Self { _token: () })
        } else {
            Err(LiveKeyError::NotArmed)
        }
    }

    /// Internal helper for unit testing only.
    /// Strictly gated to `#[cfg(any(test, feature = "test-mock"))]` so that release and non-test feature builds
    /// cannot bypass live armed enforcement.
    #[cfg(feature = "test-mock")]
    pub fn new_test_token() -> Self {
        Self { _token: () }
    }
}

pub use rh_ctl::Permit;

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
    /// Present only when the explicitly enabled multi-endpoint route was used.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub broadcast_endpoint_idx: Option<usize>,
    /// JSON-RPC payload bytes when the HTTP broadcaster is used. That client
    /// does not expose exact socket bytes, so `bytes_written` is zero there.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub payload_bytes: Option<usize>,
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
    #[error("broadcast outcome is ambiguous: {0}")]
    BroadcastAmbiguous(String),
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
    NotIncluded { tx_hash: String, reason: String },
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

/// Atomic latch for halt state across threads with monotonic timestamp and reason.
#[derive(Debug, Clone)]
pub struct HaltedLatch {
    inner: Arc<HaltedLatchInner>,
}

#[derive(Debug)]
struct HaltedLatchInner {
    halted: AtomicBool,
    state: Mutex<Option<(String, Instant)>>,
}

impl HaltedLatch {
    pub fn new() -> Self {
        Self {
            inner: Arc::new(HaltedLatchInner {
                halted: AtomicBool::new(false),
                state: Mutex::new(None),
            }),
        }
    }

    pub fn is_halted(&self) -> bool {
        self.inner.halted.load(Ordering::SeqCst)
    }

    pub fn trip(&self, reason: &str) {
        let mut guard = match self.inner.state.lock() {
            Ok(g) => g,
            Err(poisoned) => poisoned.into_inner(),
        };
        if guard.is_none() {
            *guard = Some((reason.to_string(), Instant::now()));
        }
        self.inner.halted.store(true, Ordering::SeqCst);
    }

    pub fn reason(&self) -> Option<String> {
        let guard = match self.inner.state.lock() {
            Ok(g) => g,
            Err(poisoned) => poisoned.into_inner(),
        };
        guard.as_ref().map(|(r, _)| r.clone())
    }

    pub fn trip_timestamp(&self) -> Option<Instant> {
        let guard = match self.inner.state.lock() {
            Ok(g) => g,
            Err(poisoned) => poisoned.into_inner(),
        };
        guard.as_ref().map(|(_, t)| *t)
    }
}

impl Default for HaltedLatch {
    fn default() -> Self {
        Self::new()
    }
}

/// Detailed snapshot of a pre-warmed connection's current status and network endpoints.
#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct ConnectionSnapshot {
    pub connection_idx: usize,
    pub peer_addr: Option<String>,
    pub local_addr: Option<String>,
    pub tls_handshake_ms: f64,
    pub is_healthy: bool,
}

/// Classification of a keep-alive response from the sequencer.
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub enum KeepAliveClassification {
    Ok(String),
    MethodNotFound,
    OtherJsonRpcError(i64),
    HttpError(u16),
    Garbage,
}

impl KeepAliveClassification {
    pub fn is_success(&self) -> bool {
        matches!(self, Self::Ok(_) | Self::MethodNotFound)
    }
}

/// Statistics and timing percentiles for keep-alive eth_chainId ping requests.
#[derive(Debug, Clone, Default, serde::Serialize, serde::Deserialize)]
pub struct KeepAliveStatsReport {
    pub pings_sent: u64,
    pub pings_received: u64,
    pub ok_result: u64,
    pub method_not_found: u64,
    pub other_error: u64,
    pub http_error: u64,
    pub garbage: u64,
    pub pings_expected: u64,
    pub pings_unexpected: u64,
    pub rtt_p50_us: Option<u64>,
    pub rtt_p90_us: Option<u64>,
    pub rtt_max_us: Option<u64>,
    pub rtt_samples_count: usize,
}

/// Thread-safe tracker for keep-alive ping requests and latencies.
#[derive(Debug, Default)]
pub struct KeepAliveStatsTracker {
    sent: std::sync::atomic::AtomicU64,
    received: std::sync::atomic::AtomicU64,
    ok_result: std::sync::atomic::AtomicU64,
    method_not_found: std::sync::atomic::AtomicU64,
    other_error: std::sync::atomic::AtomicU64,
    http_error: std::sync::atomic::AtomicU64,
    garbage: std::sync::atomic::AtomicU64,
    rtt_samples: Mutex<Vec<u64>>,
}

impl KeepAliveStatsTracker {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn record_sent(&self) {
        self.sent.fetch_add(1, Ordering::SeqCst);
    }

    pub fn record_response(&self, rtt_us: u64, classification: KeepAliveClassification) {
        self.received.fetch_add(1, Ordering::SeqCst);
        match classification {
            KeepAliveClassification::Ok(_) => {
                self.ok_result.fetch_add(1, Ordering::SeqCst);
            }
            KeepAliveClassification::MethodNotFound => {
                self.method_not_found.fetch_add(1, Ordering::SeqCst);
            }
            KeepAliveClassification::OtherJsonRpcError(_) => {
                self.other_error.fetch_add(1, Ordering::SeqCst);
            }
            KeepAliveClassification::HttpError(_) => {
                self.http_error.fetch_add(1, Ordering::SeqCst);
            }
            KeepAliveClassification::Garbage => {
                self.garbage.fetch_add(1, Ordering::SeqCst);
            }
        }
        if let Ok(mut guard) = self.rtt_samples.lock() {
            guard.push(rtt_us);
        }
    }

    pub fn record_failed(&self) {
        self.garbage.fetch_add(1, Ordering::SeqCst);
    }

    pub fn report(&self) -> KeepAliveStatsReport {
        let sent = self.sent.load(Ordering::SeqCst);
        let received = self.received.load(Ordering::SeqCst);
        let ok_result = self.ok_result.load(Ordering::SeqCst);
        let method_not_found = self.method_not_found.load(Ordering::SeqCst);
        let other_error = self.other_error.load(Ordering::SeqCst);
        let http_error = self.http_error.load(Ordering::SeqCst);
        let garbage = self.garbage.load(Ordering::SeqCst);
        let expected = ok_result + method_not_found;
        let unexpected = other_error + http_error + garbage;
        let mut samples = match self.rtt_samples.lock() {
            Ok(g) => g.clone(),
            Err(p) => p.into_inner().clone(),
        };
        let rtt_samples_count = samples.len();
        if samples.is_empty() {
            KeepAliveStatsReport {
                pings_sent: sent,
                pings_received: received,
                ok_result,
                method_not_found,
                other_error,
                http_error,
                garbage,
                pings_expected: expected,
                pings_unexpected: unexpected,
                rtt_p50_us: None,
                rtt_p90_us: None,
                rtt_max_us: None,
                rtt_samples_count: 0,
            }
        } else {
            samples.sort_unstable();
            let len = samples.len();
            let p50_us = samples[(len * 50 / 100).min(len - 1)];
            let p90_us = samples[(len * 90 / 100).min(len - 1)];
            let max_us = *samples.last().unwrap();
            KeepAliveStatsReport {
                pings_sent: sent,
                pings_received: received,
                ok_result,
                method_not_found,
                other_error,
                http_error,
                garbage,
                pings_expected: expected,
                pings_unexpected: unexpected,
                rtt_p50_us: Some(p50_us),
                rtt_p90_us: Some(p90_us),
                rtt_max_us: Some(max_us),
                rtt_samples_count,
            }
        }
    }
}
