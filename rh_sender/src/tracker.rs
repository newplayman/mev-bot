//! Local node receipt tracker polling eth_getTransactionReceipt.

use crate::classify::classify_receipt;
use crate::types::ReceiptOutcome;
use reqwest::blocking::Client;
use serde_json::json;
use std::collections::HashMap;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

/// Default local node JSON-RPC endpoint.
pub const DEFAULT_LOCAL_NODE_URL: &str = "http://127.0.0.1:8547";
/// Receipt polling interval (100 ms).
pub const RECEIPT_POLL_INTERVAL: Duration = Duration::from_millis(100);
/// Maximum receipt polling timeout (30 seconds).
pub const RECEIPT_TIMEOUT: Duration = Duration::from_secs(30);

/// Callback signature for completed receipt outcomes.
pub type ReceiptCallback = Arc<dyn Fn(ReceiptOutcome) + Send + Sync + 'static>;

#[derive(Debug, Clone)]
struct InFlightTrack {
    tx_hash: String,
    started_at: Instant,
    timeout: Duration,
}

/// Transaction receipt tracker.
pub struct ReceiptTracker {
    node_url: String,
    in_flight: Arc<Mutex<HashMap<String, InFlightTrack>>>,
    callback: ReceiptCallback,
    client: Client,
    shutdown: Arc<AtomicBool>,
    _worker: Option<JoinHandle<()>>,
}

impl ReceiptTracker {
    /// Creates a new receipt tracker and starts the background 100ms polling thread.
    pub fn new(node_url: impl Into<String>, callback: ReceiptCallback) -> Self {
        let node_url = node_url.into();
        let in_flight = Arc::new(Mutex::new(HashMap::new()));
        let shutdown = Arc::new(AtomicBool::new(false));

        let client = Client::builder()
            .timeout(Duration::from_secs(2))
            .build()
            .unwrap_or_else(|_| Client::new());

        let worker = {
            let in_flight = in_flight.clone();
            let shutdown = shutdown.clone();
            let node_url = node_url.clone();
            let callback = callback.clone();
            let client = client.clone();

            thread::Builder::new()
                .name("rh-receipt-tracker".to_string())
                .spawn(move || {
                    run_receipt_poll_loop(node_url, in_flight, callback, client, shutdown);
                })
                .expect("failed to spawn receipt tracker thread")
        };

        Self {
            node_url,
            in_flight,
            callback,
            client,
            shutdown,
            _worker: Some(worker),
        }
    }

    /// Creates an offline receipt tracker without starting a polling thread.
    pub fn new_offline(node_url: impl Into<String>, callback: ReceiptCallback) -> Self {
        Self {
            node_url: node_url.into(),
            in_flight: Arc::new(Mutex::new(HashMap::new())),
            callback,
            client: Client::new(),
            shutdown: Arc::new(AtomicBool::new(false)),
            _worker: None,
        }
    }

    /// Registers a transaction hash for receipt tracking.
    pub fn track(&self, tx_hash: impl Into<String>) {
        self.track_with_timeout(tx_hash, RECEIPT_TIMEOUT);
    }

    /// Registers a transaction hash with custom timeout.
    pub fn track_with_timeout(&self, tx_hash: impl Into<String>, timeout: Duration) {
        let hash = tx_hash.into();
        let item = InFlightTrack {
            tx_hash: hash.clone(),
            started_at: Instant::now(),
            timeout,
        };
        self.in_flight.lock().unwrap().insert(hash, item);
    }

    /// Checks if a transaction is currently being tracked.
    pub fn is_tracking(&self, tx_hash: &str) -> bool {
        self.in_flight.lock().unwrap().contains_key(tx_hash)
    }

    /// Synchronous single check for a given tx hash.
    pub fn poll_single(&self, tx_hash: &str) -> Option<ReceiptOutcome> {
        query_node_receipt(&self.client, &self.node_url, tx_hash)
    }

    /// Access the registered callback.
    pub fn callback(&self) -> &ReceiptCallback {
        &self.callback
    }
}

impl Drop for ReceiptTracker {
    fn drop(&mut self) {
        self.shutdown.store(true, Ordering::SeqCst);
    }
}

fn run_receipt_poll_loop(
    node_url: String,
    in_flight: Arc<Mutex<HashMap<String, InFlightTrack>>>,
    callback: ReceiptCallback,
    client: Client,
    shutdown: Arc<AtomicBool>,
) {
    while !shutdown.load(Ordering::Relaxed) {
        thread::sleep(RECEIPT_POLL_INTERVAL);

        let active_hashes: Vec<InFlightTrack> = {
            let guard = in_flight.lock().unwrap();
            guard.values().cloned().collect()
        };

        if active_hashes.is_empty() {
            continue;
        }

        let now = Instant::now();
        for item in active_hashes {
            if shutdown.load(Ordering::Relaxed) {
                break;
            }

            // 1. Query local node for receipt
            if let Some(outcome) = query_node_receipt(&client, &node_url, &item.tx_hash) {
                in_flight.lock().unwrap().remove(&item.tx_hash);
                callback(outcome);
                continue;
            }

            // 2. Check timeout
            if now.duration_since(item.started_at) >= item.timeout {
                let outcome = ReceiptOutcome::ExpiredUnknown {
                    tx_hash: item.tx_hash.clone(),
                    timeout_seconds: item.timeout.as_secs(),
                };
                in_flight.lock().unwrap().remove(&item.tx_hash);
                callback(outcome);
            }
        }
    }
}

fn query_node_receipt(client: &Client, node_url: &str, tx_hash: &str) -> Option<ReceiptOutcome> {
    let payload = json!({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "eth_getTransactionReceipt",
        "params": [tx_hash]
    });

    let resp = client.post(node_url).json(&payload).send().ok()?;
    if !resp.status().is_success() {
        return None;
    }

    let json_val: serde_json::Value = resp.json().ok()?;
    let result = json_val.get("result")?;

    if result.is_null() {
        return None;
    }

    classify_receipt(result).ok()
}
