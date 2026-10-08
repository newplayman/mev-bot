//! rh_sender: Low-latency transaction send path and receipt tracker for rh-hotpath.

#[cfg(all(feature = "live", any(feature = "test-mock", feature = "perf")))]
compile_error!("feature 'live' is mutually exclusive with test-mock / perf");

#[cfg(any(feature = "live", feature = "test-mock"))]
pub(crate) mod broadcast;
pub mod classify;
pub(crate) mod connection;
pub mod observation;
pub mod sender;
pub mod tracker;
pub mod types;

#[cfg(feature = "test-mock")]
pub mod mock_server;

#[cfg(any(feature = "live", feature = "test-mock"))]
pub use broadcast::{
    ApiKeyHeader, BroadcastConfig, BroadcastConfigError, BroadcastEndpointConfig,
    BroadcastPreparedConfig, EndpointObservation, EndpointResultKind,
};
pub use classify::{
    ARB_SKIPPED_TOPIC0, EXPECTED_CHAIN_ID_HEX, EXPECTED_CHAIN_ID_NUM, classify_chain_id_response,
    classify_keep_alive_response, classify_receipt, classify_response,
};
pub use observation::{SendObservation, SendObservationHandle, SendObserver, SendStage};
#[cfg(any(test, feature = "test-mock"))]
pub use sender::refuse_mode_host_accepted_in_test_build;
pub use sender::{
    ALLOWED_HOST, ALLOWED_PORT, Sender, SenderConfig, SenderConfigError,
    build_production_tls_config,
};
pub use tracker::{
    DEFAULT_LOCAL_NODE_URL, RECEIPT_POLL_INTERVAL, RECEIPT_TIMEOUT, ReceiptCallback, ReceiptTracker,
};
pub use types::{
    ConnectionSnapshot, HaltedLatch, KeepAliveClassification, KeepAliveStatsReport, LiveKeyError,
    LiveKeys, Mode, Permit, ReceiptOutcome, ResponseClassification, SendError, SendOutcome,
    SignedRawTx, TEST_BYPASSES_COMPILED,
};

#[cfg(test)]
mod tests;
