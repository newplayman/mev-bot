//! Bounded, non-blocking observation channel for shadow-only candidate simulation.
//!
//! The sink does not perform I/O. The engine owns the receiving thread and output file.
//! Queue saturation is counted explicitly so consumers can reject incomplete runs.

use serde_json::Value;
use std::sync::Arc;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::mpsc::{SyncSender, TrySendError};

#[derive(Clone)]
pub struct ShadowCandidateObserver {
    sender: SyncSender<Value>,
    next_sequence: Arc<AtomicU64>,
    dropped: Arc<AtomicU64>,
    run_context: Value,
}

impl ShadowCandidateObserver {
    pub fn new(sender: SyncSender<Value>) -> Self {
        Self {
            sender,
            next_sequence: Arc::new(AtomicU64::new(1)),
            dropped: Arc::new(AtomicU64::new(0)),
            run_context: Value::Null,
        }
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
        if let Some(object) = record.as_object_mut() {
            if !self.run_context.is_null() {
                object.insert("run_context".to_string(), self.run_context.clone());
            }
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
}
