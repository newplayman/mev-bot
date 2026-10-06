use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

/// Clock trait supporting injected deterministic time.
pub trait Clock: Send + Sync {
    /// Monotonically increasing time in nanoseconds.
    fn monotonic_now_ns(&self) -> u64;

    /// Wall clock epoch time in milliseconds.
    fn wall_now_ms(&self) -> u64;
}

/// Production system clock.
#[derive(Debug, Clone)]
pub struct SystemClock {
    epoch_instant: Instant,
}

impl SystemClock {
    pub fn new() -> Self {
        Self {
            epoch_instant: Instant::now(),
        }
    }
}

impl Default for SystemClock {
    fn default() -> Self {
        Self::new()
    }
}

impl Clock for SystemClock {
    fn monotonic_now_ns(&self) -> u64 {
        self.epoch_instant.elapsed().as_nanos() as u64
    }

    fn wall_now_ms(&self) -> u64 {
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or(Duration::ZERO)
            .as_millis() as u64
    }
}

/// Injected deterministic mock clock for offline tests.
#[derive(Debug, Default)]
pub struct MockClock {
    monotonic_ns: AtomicU64,
    wall_ms: AtomicU64,
}

impl MockClock {
    pub fn new(initial_wall_ms: u64) -> Self {
        Self {
            monotonic_ns: AtomicU64::new(initial_wall_ms.saturating_mul(1_000_000).max(1_000_000_000)),
            wall_ms: AtomicU64::new(initial_wall_ms),
        }
    }

    pub fn advance_ms(&self, ms: u64) {
        self.monotonic_ns
            .fetch_add(ms.saturating_mul(1_000_000), Ordering::SeqCst);
        self.wall_ms.fetch_add(ms, Ordering::SeqCst);
    }

    pub fn advance_ns(&self, ns: u64) {
        self.monotonic_ns.fetch_add(ns, Ordering::SeqCst);
        self.wall_ms.fetch_add(ns / 1_000_000, Ordering::SeqCst);
    }

    pub fn set_monotonic_ns(&self, ns: u64) {
        self.monotonic_ns.store(ns, Ordering::SeqCst);
    }

    pub fn set_wall_ms(&self, ms: u64) {
        self.wall_ms.store(ms, Ordering::SeqCst);
    }
}

impl Clock for MockClock {
    fn monotonic_now_ns(&self) -> u64 {
        self.monotonic_ns.load(Ordering::SeqCst)
    }

    fn wall_now_ms(&self) -> u64 {
        self.wall_ms.load(Ordering::SeqCst)
    }
}

pub type DynClock = Arc<dyn Clock>;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct HeadStatus { pub age_ms: Option<u64>, pub ws_up: bool }

impl HeadStatus {
    pub fn is_fresh(self, max_head_age_ms: u64) -> bool {
        self.ws_up && self.age_ms.is_some_and(|age| age <= max_head_age_ms)
    }
}

/// Independent block clock source trait.
pub trait BlockClock: Send + Sync {
    /// Returns the current known head block number.
    fn head_block(&self) -> u64;

    fn head_status(&self) -> HeadStatus { HeadStatus { age_ms: None, ws_up: false } }

    fn head_is_fresh(&self, max_head_age_ms: u64) -> bool {
        self.head_status().is_fresh(max_head_age_ms)
    }
}

#[cfg(test)]
mod head_freshness_tests {
    use super::HeadStatus;

    #[test]
    fn head_freshness_fails_closed_and_allows_exact_boundary() {
        let statuses = [
            HeadStatus { age_ms: Some(0), ws_up: false },
            HeadStatus { age_ms: None, ws_up: true },
            HeadStatus { age_ms: Some(301), ws_up: true },
        ];
        for status in statuses { assert!(!status.is_fresh(300)); }
        assert!(HeadStatus { age_ms: Some(300), ws_up: true }.is_fresh(300));
        assert!(!HeadStatus { age_ms: Some(301), ws_up: true }.is_fresh(300));
        assert!(!HeadStatus { age_ms: None, ws_up: false }.is_fresh(300));
    }
}

pub type DynBlockClock = Arc<dyn BlockClock>;

/// Injected deterministic mock block clock for testing.
#[derive(Debug, Default)]
pub struct MockBlockClock {
    head: AtomicU64,
    head_age_ms: AtomicU64,
    ws_up: AtomicBool,
}

impl MockBlockClock {
    pub fn new(initial_head: u64) -> Self {
        Self {
            head: AtomicU64::new(initial_head),
            head_age_ms: AtomicU64::new(0),
            ws_up: AtomicBool::new(true),
        }
    }

    pub fn set_head_status(&self, age_ms: Option<u64>, ws_up: bool) {
        self.head_age_ms.store(age_ms.unwrap_or(u64::MAX), Ordering::SeqCst);
        self.ws_up.store(ws_up, Ordering::SeqCst);
    }

    pub fn set_head(&self, head: u64) {
        self.head.store(head, Ordering::SeqCst);
    }

    pub fn set_head_block(&self, head: u64) {
        self.set_head(head);
    }

    pub fn head_block(&self) -> u64 {
        self.head.load(Ordering::SeqCst)
    }

    pub fn advance(&self, blocks: u64) {
        self.head.fetch_add(blocks, Ordering::SeqCst);
    }
}

impl BlockClock for MockBlockClock {
    fn head_block(&self) -> u64 {
        self.head.load(Ordering::SeqCst)
    }

    fn head_status(&self) -> HeadStatus {
        let age_ms = self.head_age_ms.load(Ordering::SeqCst);
        HeadStatus { age_ms: (age_ms != u64::MAX).then_some(age_ms), ws_up: self.ws_up.load(Ordering::SeqCst) }
    }
}
