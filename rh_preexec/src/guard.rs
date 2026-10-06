use std::sync::atomic::{AtomicU64, Ordering};

#[derive(Debug, Clone, Copy)]
pub struct BacklogGuardConfig {
    /// Maximum simulation backlog (head - next_block) before skipping ahead (default 8)
    pub max_backlog_blocks: u64,
    /// Maximum historical age (head - next_block) beyond which state reads are never allowed (default 100)
    pub max_history_blocks: u64,
}

impl Default for BacklogGuardConfig {
    fn default() -> Self {
        Self {
            max_backlog_blocks: 8,
            max_history_blocks: 100,
        }
    }
}

#[derive(Debug, PartialEq, Eq, Clone, Copy)]
pub enum BacklogDecision {
    /// Normal simulation within acceptable latency bound
    Simulate,
    /// Backlog exceeded max_backlog_blocks; skip ahead to head - 1
    SkipBacklog { backlog: u64, target_head: u64 },
    /// Block is older than head - 100; refuse historical state read to avoid node errors
    SkipStale { age: u64 },
}

#[derive(Debug, Default)]
pub struct BacklogGuard {
    pub config: BacklogGuardConfig,
    pub skipped_backlog_blocks: AtomicU64,
    pub skipped_stale_blocks: AtomicU64,
}

impl BacklogGuard {
    pub fn new(config: BacklogGuardConfig) -> Self {
        Self {
            config,
            skipped_backlog_blocks: AtomicU64::new(0),
            skipped_stale_blocks: AtomicU64::new(0),
        }
    }

    /// Evaluates whether the next block should be simulated or skipped.
    /// In run mode, if simulation backlog (head - next_seq) exceeds max_backlog_blocks (default 8),
    /// skip ahead to head - 1 and count skipped_backlog_blocks.
    /// Never read state for a block older than head - 100.
    pub fn evaluate(&self, current_head: u64, next_block_to_simulate: u64) -> BacklogDecision {
        if current_head > next_block_to_simulate {
            let age = current_head - next_block_to_simulate;
            if age > self.config.max_history_blocks {
                self.skipped_stale_blocks.fetch_add(1, Ordering::Relaxed);
                return BacklogDecision::SkipStale { age };
            }
            if age > self.config.max_backlog_blocks {
                self.skipped_backlog_blocks.fetch_add(1, Ordering::Relaxed);
                let target_head = current_head.saturating_sub(1);
                return BacklogDecision::SkipBacklog {
                    backlog: age,
                    target_head,
                };
            }
        }
        BacklogDecision::Simulate
    }

    pub fn skipped_backlog_count(&self) -> u64 {
        self.skipped_backlog_blocks.load(Ordering::Relaxed)
    }

    pub fn skipped_stale_count(&self) -> u64 {
        self.skipped_stale_blocks.load(Ordering::Relaxed)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Fake clock and head tracker for unit testing backlog skipping under simulated time
    struct FakeClockHead {
        current_time_ms: u64,
        head_block: u64,
    }

    impl FakeClockHead {
        fn new(start_time_ms: u64, start_head: u64) -> Self {
            Self {
                current_time_ms: start_time_ms,
                head_block: start_head,
            }
        }

        fn advance_time_and_blocks(&mut self, elapsed_ms: u64, new_blocks: u64) {
            self.current_time_ms += elapsed_ms;
            self.head_block += new_blocks;
        }

        fn head(&self) -> u64 {
            self.head_block
        }
    }

    #[test]
    fn test_backlog_guard_with_fake_clock_and_head() {
        let guard = BacklogGuard::new(BacklogGuardConfig {
            max_backlog_blocks: 8,
            max_history_blocks: 100,
        });

        let mut fake_clock = FakeClockHead::new(1_000_000, 1000);

        // Scenario 1: Pre-execution keeps up with node head (lag <= 8 blocks)
        // Clock advances 250ms, 1 block produced
        fake_clock.advance_time_and_blocks(250, 1); // head is 1001
        assert_eq!(guard.evaluate(fake_clock.head(), 1000), BacklogDecision::Simulate);
        assert_eq!(guard.evaluate(fake_clock.head(), 1001), BacklogDecision::Simulate);
        assert_eq!(guard.skipped_backlog_count(), 0);

        // Scenario 2: Simulation worker stalls or slow network causes queue lag
        // 10 new blocks arrive (Arbitrum ~10 blocks/s, 1000ms elapsed)
        fake_clock.advance_time_and_blocks(1000, 10); // head is 1011
        // Next block in queue is 1002 -> backlog is 1011 - 1002 = 9 > 8 blocks!
        let dec = guard.evaluate(fake_clock.head(), 1002);
        assert_eq!(
            dec,
            BacklogDecision::SkipBacklog {
                backlog: 9,
                target_head: 1010,
            }
        );
        assert_eq!(guard.skipped_backlog_count(), 1);

        // Queue skips ahead to target_head = 1010
        assert_eq!(guard.evaluate(fake_clock.head(), 1010), BacklogDecision::Simulate);

        // Scenario 3: Massive lag or historical replay packet arrives older than head - 100
        fake_clock.advance_time_and_blocks(15_000, 150); // head is 1161
        // Sim receives block 1050 -> age is 1161 - 1050 = 111 > 100
        let stale_dec = guard.evaluate(fake_clock.head(), 1050);
        assert_eq!(stale_dec, BacklogDecision::SkipStale { age: 111 });
        assert_eq!(guard.skipped_stale_count(), 1);
        // Ensure state read would never be initiated
        assert!(guard.skipped_stale_count() > 0);
    }

    #[test]
    fn test_backlog_guard_boundary_conditions() {
        let guard = BacklogGuard::new(BacklogGuardConfig {
            max_backlog_blocks: 8,
            max_history_blocks: 100,
        });

        // Exactly 8 blocks lag: within threshold -> simulate
        assert_eq!(guard.evaluate(100, 92), BacklogDecision::Simulate);

        // Exactly 9 blocks lag: exceeds 8 -> skip ahead to head - 1 (99)
        assert_eq!(
            guard.evaluate(100, 91),
            BacklogDecision::SkipBacklog {
                backlog: 9,
                target_head: 99,
            }
        );

        // Exactly 100 blocks lag: still handled by backlog skip (skip ahead to 99)
        assert_eq!(
            guard.evaluate(200, 100),
            BacklogDecision::SkipBacklog {
                backlog: 100,
                target_head: 199,
            }
        );

        // 101 blocks lag: older than head - 100 -> refuse state read
        assert_eq!(guard.evaluate(200, 99), BacklogDecision::SkipStale { age: 101 });
    }
}
