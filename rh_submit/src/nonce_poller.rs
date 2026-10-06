use rh_ctl::clock::DynClock;
use rh_ctl::nonce::AtomicNonceSnapshot;
use crate::reconcile::{BlockTag, ReadRpcClient};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Duration;

/// Background nonce poller that periodically polls eth_getTransactionCount(pending)
/// and publishes the snapshot into an AtomicNonceSnapshot.
pub struct NoncePoller {
    snapshot: Arc<AtomicNonceSnapshot>,
    stop: Arc<AtomicBool>,
    handle: Option<std::thread::JoinHandle<()>>,
}

impl NoncePoller {
    pub fn start(
        rpc: Arc<dyn ReadRpcClient>,
        address: String,
        clock: DynClock,
        snapshot: Arc<AtomicNonceSnapshot>,
        poll_interval: Duration,
    ) -> Self {
        let stop = Arc::new(AtomicBool::new(false));
        let stop_clone = stop.clone();
        let snap_clone = snapshot.clone();

        let handle = std::thread::Builder::new()
            .name("nonce-poller".to_string())
            .spawn(move || {
                struct LivenessGuard(Arc<AtomicNonceSnapshot>);
                impl Drop for LivenessGuard {
                    fn drop(&mut self) {
                        self.0.set_alive(false);
                    }
                }
                let _guard = LivenessGuard(snap_clone.clone());

                while !stop_clone.load(Ordering::Acquire) {
                    // Stamp the observation with the time the request was ISSUED: the node may have
                    // evaluated the call at any point up to the response, so only "issued after our
                    // last send" proves the answer can reflect that send (conservative for staleness too).
                    let issued_ns = clock.monotonic_now_ns();
                    match rpc.get_transaction_count(&address, BlockTag::Pending) {
                        Ok(count) => {
                            snap_clone.update(count, 0, issued_ns);
                        }
                        Err(e) => {
                            tracing::warn!("nonce poller read failed: {}", e);
                        }
                    }
                    std::thread::sleep(poll_interval);
                }
            })
            .expect("spawn nonce-poller thread");

        Self {
            snapshot,
            stop,
            handle: Some(handle),
        }
    }

    pub fn snapshot(&self) -> Arc<AtomicNonceSnapshot> {
        self.snapshot.clone()
    }

    pub fn stop(&mut self) {
        self.stop.store(true, Ordering::Release);
        if let Some(h) = self.handle.take() {
            let _ = h.join();
        }
        self.snapshot.set_alive(false);
    }
}

impl Drop for NoncePoller {
    fn drop(&mut self) {
        self.stop();
    }
}
