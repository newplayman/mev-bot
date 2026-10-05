use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum WorkerId {
    NodeIngest,
    FeedIngest,
    Writer,
}

impl WorkerId {
    pub fn as_str(&self) -> &'static str {
        match self {
            WorkerId::NodeIngest => "node_ingest",
            WorkerId::FeedIngest => "feed_ingest",
            WorkerId::Writer => "writer",
        }
    }
}

#[derive(Clone, Default)]
pub struct HealthTracker {
    failed: Arc<AtomicBool>,
    node_alive: Arc<AtomicBool>,
    feed_alive: Arc<AtomicBool>,
    writer_alive: Arc<AtomicBool>,
}

impl HealthTracker {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn mark_started(&self, worker: WorkerId) {
        match worker {
            WorkerId::NodeIngest => self.node_alive.store(true, Ordering::SeqCst),
            WorkerId::FeedIngest => self.feed_alive.store(true, Ordering::SeqCst),
            WorkerId::Writer => self.writer_alive.store(true, Ordering::SeqCst),
        }
    }

    pub fn mark_exited(&self, worker: WorkerId, stop_requested: bool) {
        match worker {
            WorkerId::NodeIngest => self.node_alive.store(false, Ordering::SeqCst),
            WorkerId::FeedIngest => self.feed_alive.store(false, Ordering::SeqCst),
            WorkerId::Writer => self.writer_alive.store(false, Ordering::SeqCst),
        }
        if !stop_requested {
            self.failed.store(true, Ordering::SeqCst);
        }
    }

    pub fn is_healthy(&self, stop_requested: bool) -> Result<(), String> {
        if self.failed.load(Ordering::SeqCst) {
            return Err("Worker thread exited unexpectedly while stop was not requested".to_string());
        }
        if !stop_requested {
            if !self.node_alive.load(Ordering::SeqCst) {
                return Err("Worker node_ingest is not alive".to_string());
            }
            if !self.feed_alive.load(Ordering::SeqCst) {
                return Err("Worker feed_ingest is not alive".to_string());
            }
            if !self.writer_alive.load(Ordering::SeqCst) {
                return Err("Worker writer is not alive".to_string());
            }
        }
        Ok(())
    }

    pub fn report_failure(&self) {
        self.failed.store(true, Ordering::SeqCst);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_health_tracker_normal_lifecycle() {
        let tracker = HealthTracker::new();
        tracker.mark_started(WorkerId::NodeIngest);
        tracker.mark_started(WorkerId::FeedIngest);
        tracker.mark_started(WorkerId::Writer);

        assert!(tracker.is_healthy(false).is_ok());

        // Normal exit when stop_requested = true
        tracker.mark_exited(WorkerId::FeedIngest, true);
        tracker.mark_exited(WorkerId::NodeIngest, true);
        tracker.mark_exited(WorkerId::Writer, true);

        assert!(tracker.is_healthy(true).is_ok());
    }

    #[test]
    fn test_health_tracker_unexpected_exit() {
        let tracker = HealthTracker::new();
        tracker.mark_started(WorkerId::NodeIngest);
        tracker.mark_started(WorkerId::FeedIngest);
        tracker.mark_started(WorkerId::Writer);

        assert!(tracker.is_healthy(false).is_ok());

        // Feed thread exits when stop_requested = false
        tracker.mark_exited(WorkerId::FeedIngest, false);
        assert!(tracker.is_healthy(false).is_err());
        assert!(tracker.is_healthy(true).is_err());
    }

    #[test]
    fn test_health_tracker_manual_report_failure() {
        let tracker = HealthTracker::new();
        tracker.mark_started(WorkerId::NodeIngest);
        tracker.mark_started(WorkerId::FeedIngest);
        tracker.mark_started(WorkerId::Writer);

        tracker.report_failure();
        assert!(tracker.is_healthy(false).is_err());
    }
}
