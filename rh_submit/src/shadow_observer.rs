//! Bounded, non-blocking observation channel for shadow-only candidate simulation.
//!
//! The sink does not perform I/O. The engine owns the receiving thread and output file.
//! Queue saturation is counted explicitly so consumers can reject incomplete runs.

use serde_json::Value;
use std::sync::Arc;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::mpsc::{SyncSender, TrySendError};

static RUN_INSTANCE_COUNTER: AtomicU64 = AtomicU64::new(1);

fn generate_unique_run_id() -> String {
    let count = RUN_INSTANCE_COUNTER.fetch_add(1, Ordering::Relaxed);
    let pid = std::process::id();
    let now_ns = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    format!("run-{:x}-{:x}-{:x}", now_ns, pid, count)
}

#[derive(Clone)]
pub struct ShadowCandidateObserver {
    sender: SyncSender<Value>,
    next_sequence: Arc<AtomicU64>,
    dropped: Arc<AtomicU64>,
    run_context: Value,
    run_id: Arc<String>,
}

impl ShadowCandidateObserver {
    pub fn new(sender: SyncSender<Value>) -> Self {
        Self::new_with_run_id(sender, generate_unique_run_id())
    }

    pub fn new_with_run_id(sender: SyncSender<Value>, run_id: impl Into<String>) -> Self {
        Self {
            sender,
            next_sequence: Arc::new(AtomicU64::new(1)),
            dropped: Arc::new(AtomicU64::new(0)),
            run_context: Value::Null,
            run_id: Arc::new(run_id.into()),
        }
    }

    /// Access the unique run ID for this observer instance.
    pub fn run_id(&self) -> &str {
        &self.run_id
    }

    /// Attach immutable per-run context (e.g. evaluation mode and config SHA) to every record.
    pub fn with_run_context(mut self, context: Value) -> Self {
        self.run_context = context;
        self
    }

    /// Assign an ID shared by all lifecycle records for this candidate.
    pub fn next_candidate_id(&self) -> u64 {
        self.next_sequence.fetch_add(1, Ordering::Relaxed)
    }

    /// Best-effort, non-blocking enqueue. On saturation or shutdown the record is dropped
    /// and the run must report the counter as incomplete rather than silently claiming coverage.
    pub fn try_record(&self, mut record: Value) -> bool {
        if let Some(object) = record.as_object_mut()
            && !self.run_context.is_null()
        {
            object.insert("run_context".to_string(), self.run_context.clone());
        }
        match self.sender.try_send(record) {
            Ok(()) => true,
            Err(TrySendError::Full(_)) | Err(TrySendError::Disconnected(_)) => {
                self.dropped.fetch_add(1, Ordering::Relaxed);
                false
            }
        }
    }

    pub fn dropped_count(&self) -> u64 {
        self.dropped.load(Ordering::Relaxed)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::mpsc::sync_channel;

    #[test]
    fn bounded_observer_never_blocks_and_counts_full_queue_drops() {
        let (tx, _rx) = sync_channel(1);
        let observer = ShadowCandidateObserver::new(tx);
        assert!(observer.try_record(serde_json::json!({"record":"first"})));
        assert!(!observer.try_record(serde_json::json!({"record":"overflow"})));
        assert_eq!(observer.dropped_count(), 1);
        assert_ne!(observer.next_candidate_id(), observer.next_candidate_id());
    }

    #[test]
    fn disconnected_observer_is_reported_as_a_drop() {
        let (tx, rx) = sync_channel(1);
        drop(rx);
        let observer = ShadowCandidateObserver::new(tx);
        assert!(!observer.try_record(serde_json::json!({"record":"candidate"})));
        assert_eq!(observer.dropped_count(), 1);
    }

    #[test]
    fn distinct_observers_have_unique_run_ids_and_distinguish_restarted_sequences() {
        let (tx1, _rx1) = sync_channel(10);
        let (tx2, _rx2) = sync_channel(10);
        let obs1 = ShadowCandidateObserver::new(tx1);
        let obs2 = ShadowCandidateObserver::new(tx2);
        assert_ne!(obs1.run_id(), obs2.run_id(), "different observer instances must have distinct run_id");

        // Both start at sequence 1 after restart
        let seq1 = obs1.next_candidate_id();
        let seq2 = obs2.next_candidate_id();
        assert_eq!(seq1, 1);
        assert_eq!(seq2, 1);
        // The composite identity (run_id, seq) is guaranteed unique
        assert_ne!((obs1.run_id(), seq1), (obs2.run_id(), seq2));
    }
}
