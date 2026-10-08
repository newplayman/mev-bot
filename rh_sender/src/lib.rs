//! rh_sender: Low-latency transaction send path and receipt tracker for rh-hotpath.

#[cfg(all(feature = "live", any(feature = "test-mock", feature = "perf")))]
compile_error!("feature 'live' is mutually exclusive with test-mock / perf");

pub mod classify;
pub mod observation;
pub(crate) mod connection;
pub mod sender;
pub mod tracker;
pub mod types;

#[cfg(feature = "test-mock")]
pub mod mock_server;

pub use classify::{
    classify_chain_id_response, classify_keep_alive_response, classify_receipt, classify_response,
    ARB_SKIPPED_TOPIC0, EXPECTED_CHAIN_ID_HEX, EXPECTED_CHAIN_ID_NUM,
};
pub use sender::{
    build_production_tls_config, Sender, SenderConfig, SenderConfigError, ALLOWED_HOST, ALLOWED_PORT,
};
#[cfg(any(test, feature = "test-mock"))]
pub use sender::refuse_mode_host_accepted_in_test_build;
pub use tracker::{
    ReceiptCallback, ReceiptTracker, DEFAULT_LOCAL_NODE_URL, RECEIPT_POLL_INTERVAL,
    RECEIPT_TIMEOUT,
};
pub use types::{
    ConnectionSnapshot, HaltedLatch, KeepAliveClassification, KeepAliveStatsReport, LiveKeyError,
    LiveKeys, Mode, Permit, ReceiptOutcome, ResponseClassification, SendError, SendOutcome,
    SignedRawTx, TEST_BYPASSES_COMPILED,
};

#[cfg(test)]
mod tests;

