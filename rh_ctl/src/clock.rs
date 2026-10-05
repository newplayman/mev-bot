use std::sync::atomic::{AtomicU64, Ordering};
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
