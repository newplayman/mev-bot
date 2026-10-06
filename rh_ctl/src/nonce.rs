use crate::seqlock::SeqLock;
use std::sync::atomic::{AtomicBool, Ordering};

/// Snapshot of the account nonce on chain published by the background poller.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct NonceSnapshot {
    pub pending_count: u64,
    pub observed_block: u64,
    pub monotonic_ns: u64,
}

/// Lock-free, tear-free snapshot published by the nonce poller, built on the word-wise atomic
/// [`SeqLock`] (no `unsafe`, no data race under the Rust abstract machine). The three fields are
/// read together as ONE consistent snapshot.
pub struct AtomicNonceSnapshot {
    cell: SeqLock<3>,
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
            cell: SeqLock::new([pending_count, observed_block, monotonic_ns]),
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
    #[inline(always)]
    pub fn read(&self) -> NonceSnapshot {
        let w = self.cell.read();
        NonceSnapshot {
            pending_count: w[0],
            observed_block: w[1],
            monotonic_ns: w[2],
        }
    }

    /// Background writer update.
    pub fn update(&self, pending_count: u64, observed_block: u64, monotonic_ns: u64) {
        self.cell.write([pending_count, observed_block, monotonic_ns]);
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
        // Barrier ensures writer does not race ahead of reader thread startup.
        let barrier = Arc::new(std::sync::Barrier::new(2));

        let s_writer = snapshot.clone();
        let d_writer = done.clone();
        let b_writer = barrier.clone();
        let writer = std::thread::spawn(move || {
            b_writer.wait(); // ensure reader is already spinning before writer begins
            for i in 1..=1_000_000u64 {
                // Writer writes all three fields equal to i
                s_writer.update(i, i, i);
            }
            d_writer.store(true, Ordering::Release);
        });

        let s_reader = snapshot.clone();
        let d_reader = done.clone();
        let b_reader = barrier.clone();
        let reader = std::thread::spawn(move || {
            let mut read_count = 0u64;
            b_reader.wait(); // synchronise with writer start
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
            // One final read after writer finishes; value must still be consistent.
            let snap = s_reader.read();
            assert_eq!(
                snap.pending_count, snap.observed_block,
                "torn read detected on final read"
            );
            assert_eq!(
                snap.pending_count, snap.monotonic_ns,
                "torn read detected on final read"
            );
            read_count += 1; // count the final read
            read_count
        });

        writer.join().expect("writer joined");
        let reads = reader.join().expect("reader joined");
        assert!(reads > 0, "reader must have completed iterations");
    }
}
