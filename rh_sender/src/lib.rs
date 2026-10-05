//! rh_sender: Low-latency transaction send path and receipt tracker for rh-hotpath.

pub mod classify;
pub mod connection;
pub mod sender;
pub mod tracker;
pub mod types;

#[cfg(any(test, feature = "test-mock"))]
pub mod mock_server;

pub use classify::{classify_receipt, classify_response, ARB_SKIPPED_TOPIC0};
pub use connection::PreWarmedConnection;
pub use sender::{Sender, SenderConfig, SenderConfigError, ALLOWED_HOST, ALLOWED_PORT};
pub use tracker::{
    ReceiptCallback, ReceiptTracker, DEFAULT_LOCAL_NODE_URL, RECEIPT_POLL_INTERVAL,
    RECEIPT_TIMEOUT,
};
pub use types::{
    CtlGateIssuer, GateIssuer, GatePermit, HaltedLatch, LiveKeyError, LiveKeys, Mode, Permit,
    ReceiptOutcome, ResponseClassification, SendError, SendOutcome, SignedRawTx,
    TEST_BYPASSES_COMPILED,
};

#[cfg(test)]
pub use types::MockPermit;

#[cfg(test)]
mod tests;

