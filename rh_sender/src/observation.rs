//! Opt-in, bounded sender observations. No payload bytes or endpoint URL are retained.
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::mpsc::{sync_channel, Receiver, SyncSender, TryRecvError, TrySendError};
use std::sync::{Arc, Mutex};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SendStage {
    RequestStart,
    LockAcquired,
    WriteStart,
    WriteComplete,
    WriteError,
    Dispatch,
    ReaderDequeue,
    HttpResponseComplete,
    RpcAccepted,
    RpcError,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SendObservation {
    pub order_id: String,
    pub tx_hash: String,
    pub request_id: u64,
    pub connection_slot: Option<usize>,
    pub connection_generation: Option<u64>,
    pub peer: Option<String>,
    pub payload_len: usize,
    pub rpc_response_id: Option<u64>,
    pub response_tx_hash: Option<String>,
    pub stage: SendStage,
    /// Nanoseconds since Linux CLOCK_MONOTONIC epoch; None means clock_gettime failed.
    pub monotonic_ns: Option<u64>,
    pub clock_error: Option<String>,
    /// Stage result or classifier name, never response body text.
    pub result: Option<String>,
}

pub struct SendObservationHandle {
    rx: Mutex<Receiver<SendObservation>>,
    dropped: Arc<AtomicU64>,
}

pub struct SendObserver {
    tx: SyncSender<SendObservation>,
    dropped: Arc<AtomicU64>,
}

impl SendObservationHandle {
    /// Construct an opt-in observer with a fixed queue capacity. Capacity must be nonzero.
    pub fn new(capacity: usize) -> (Arc<SendObserver>, Arc<Self>) {
        assert!(capacity > 0, "observation queue capacity must be nonzero");
        let (tx, rx) = sync_channel(capacity);
        let dropped = Arc::new(AtomicU64::new(0));
        (
            Arc::new(SendObserver {
                tx,
                dropped: dropped.clone(),
            }),
            Arc::new(Self {
                rx: Mutex::new(rx),
                dropped,
            }),
        )
    }

    /// Drain currently queued records without waiting.
    pub fn try_recv(&self) -> Result<SendObservation, TryRecvError> {
        self.rx.lock().unwrap().try_recv()
    }

    pub fn dropped_count(&self) -> u64 {
        self.dropped.load(Ordering::Relaxed)
    }
}

impl SendObserver {
    /// Inject a synthetic event through the real bounded observation queue in mock-only tests.
    #[cfg(feature = "test-mock")]
    pub fn emit_test_observation(&self, event: SendObservation) {
        self.emit(event);
    }

    pub(crate) fn emit(&self, mut event: SendObservation) {
        if event.monotonic_ns.is_none() && event.clock_error.is_none() {
            match monotonic_ns() {
                Ok(ns) => event.monotonic_ns = Some(ns),
                Err(error) => event.clock_error = Some(error),
            }
        }
        match self.tx.try_send(event) {
            Ok(()) => {}
            Err(TrySendError::Full(_)) | Err(TrySendError::Disconnected(_)) => {
                self.dropped.fetch_add(1, Ordering::Relaxed);
            }
        }
    }
}

pub(crate) fn monotonic_timestamp() -> Result<u64, String> {
    monotonic_ns()
}

fn monotonic_ns() -> Result<u64, String> {
    // CLOCK_MONOTONIC is a process-independent OS clock, unlike an Instant origin.
    let mut ts = libc::timespec {
        tv_sec: 0,
        tv_nsec: 0,
    };
    // SAFETY: `ts` is a valid writable timespec and clock_gettime does not retain the pointer.
    let rc = unsafe { libc::clock_gettime(libc::CLOCK_MONOTONIC, &mut ts) };
    if rc != 0 {
        return Err(std::io::Error::last_os_error().to_string());
    }
    let sec = u64::try_from(ts.tv_sec).map_err(|e| e.to_string())?;
    let nsec = u64::try_from(ts.tv_nsec).map_err(|e| e.to_string())?;
    sec.checked_mul(1_000_000_000)
        .and_then(|v| v.checked_add(nsec))
        .ok_or_else(|| "CLOCK_MONOTONIC value overflow".to_string())
}
