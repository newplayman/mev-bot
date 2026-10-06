use std::sync::atomic::{fence, AtomicBool, AtomicU64, Ordering};

/// Snapshot of the account nonce on chain published by the background poller.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct NonceSnapshot {
    pub pending_count: u64,
    pub observed_block: u64,
    pub monotonic_ns: u64,
}

/// Word-wise atomic snapshot for lock-free, tear-free reads on the hot path.
/// Guaranteed sound under the Rust abstract machine: all fields are AtomicU64,
/// preventing any data races or invalid bit pattern reads.
pub struct AtomicNonceSnapshot {
    sequence: AtomicU64,
    writing: AtomicBool,
    pending_count: AtomicU64,
    observed_block: AtomicU64,
    monotonic_ns: AtomicU64,
    alive: AtomicBool,
}

impl Default for AtomicNonceSnapshot {
    fn default() -> Self {
        Self::new(0, 0, 0)
    }
}

impl AtomicNonceSnapshot {
    pub fn new(pending_count: u64, observed_block: u64, monotonic_ns: u64) -> Self {
        Self {
            sequence: AtomicU64::new(0),
            writing: AtomicBool::new(false),
            pending_count: AtomicU64::new(pending_count),
            observed_block: AtomicU64::new(observed_block),
            monotonic_ns: AtomicU64::new(monotonic_ns),
            alive: AtomicBool::new(true),
        }
    }

    #[inline]
    pub fn set_alive(&self, alive: bool) {
        self.alive.store(alive, Ordering::Release);
    }

    #[inline]
    pub fn is_alive(&self) -> bool {
        self.alive.load(Ordering::Acquire)
    }

    /// Lock-free, zero-allocation read on the hot thread.
    /// Retries if writer is concurrently modifying the fields.
    #[inline(always)]
    pub fn read(&self) -> NonceSnapshot {
        loop {
            let seq1 = self.sequence.load(Ordering::Acquire);
            if seq1 & 1 != 0 {
                std::hint::spin_loop();
                continue;
            }

            let pending = self.pending_count.load(Ordering::Relaxed);
            let block = self.observed_block.load(Ordering::Relaxed);
            let mono = self.monotonic_ns.load(Ordering::Relaxed);

            fence(Ordering::Acquire);
            let seq2 = self.sequence.load(Ordering::Acquire);
            if seq1 == seq2 {
                return NonceSnapshot {
                    pending_count: pending,
                    observed_block: block,
                    monotonic_ns: mono,
                };
            }
            std::hint::spin_loop();
        }
    }

    /// Background writer update.
    pub fn update(&self, pending_count: u64, observed_block: u64, monotonic_ns: u64) {
        while self
            .writing
            .compare_exchange_weak(false, true, Ordering::Acquire, Ordering::Relaxed)
            .is_err()
        {
            std::hint::spin_loop();
        }

        let seq = self.sequence.load(Ordering::Relaxed);
        self.sequence.store(seq.wrapping_add(1), Ordering::Release);
        fence(Ordering::Release);

        self.pending_count.store(pending_count, Ordering::Relaxed);
        self.observed_block.store(observed_block, Ordering::Relaxed);
        self.monotonic_ns.store(monotonic_ns, Ordering::Relaxed);

        fence(Ordering::Release);
        self.sequence.store(seq.wrapping_add(2), Ordering::Release);
        self.writing.store(false, Ordering::Release);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::Arc;

    #[test]
    fn test_concurrent_writer_reader_stress_no_torn_reads() {
        let snapshot = Arc::new(AtomicNonceSnapshot::new(0, 0, 0));
        let done = Arc::new(AtomicBool::new(false));

        let s_writer = snapshot.clone();
        let d_writer = done.clone();
        let writer = std::thread::spawn(move || {
            for i in 1..=1_000_000u64 {
                // Writer writes all three fields equal to i
                s_writer.update(i, i, i);
            }
            d_writer.store(true, Ordering::Release);
        });

        let s_reader = snapshot.clone();
        let d_reader = done.clone();
        let reader = std::thread::spawn(move || {
            let mut read_count = 0u64;
            while !d_reader.load(Ordering::Acquire) {
                let snap = s_reader.read();
                // Check for torn reads: all 3 fields MUST be identical
                assert_eq!(
                    snap.pending_count, snap.observed_block,
                    "torn read detected between pending_count and observed_block"
                );
                assert_eq!(
                    snap.pending_count, snap.monotonic_ns,
                    "torn read detected between pending_count and monotonic_ns"
                );
                read_count += 1;
            }
            read_count
        });

        writer.join().expect("writer joined");
        let reads = reader.join().expect("reader joined");
        assert!(reads > 0, "reader must have completed iterations");
    }
}
