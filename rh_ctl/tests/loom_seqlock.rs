//! Loom model for the word-atomic SeqLock protocol used by LeaseCell.
//! Run from the repository root:
//! `RUSTFLAGS="--cfg loom" cargo test --release --manifest-path rh_ctl/Cargo.toml --test loom_seqlock`
#![allow(unexpected_cfgs)]
#![cfg(loom)]

use loom::sync::atomic::{fence, AtomicUsize, Ordering};
use loom::sync::Arc;
use loom::thread;

struct ModelSeqLock {
    sequence: AtomicUsize,
    words: [AtomicUsize; 2],
}

impl ModelSeqLock {
    fn new() -> Self {
        Self {
            sequence: AtomicUsize::new(0),
            words: [AtomicUsize::new(0), AtomicUsize::new(0)],
        }
    }

    fn write_pair(&self, value: usize) {
        let sequence = self.sequence.load(Ordering::Relaxed);
        self.sequence.store(sequence + 1, Ordering::Relaxed);
        fence(Ordering::Release);
        self.words[0].store(value, Ordering::Relaxed);
        self.words[1].store(value, Ordering::Relaxed);
        self.sequence.store(sequence + 2, Ordering::Release);
    }

    fn read_pair(&self) -> Option<[usize; 2]> {
        let before = self.sequence.load(Ordering::Acquire);
        if before & 1 != 0 {
            return None;
        }
        let pair = [
            self.words[0].load(Ordering::Relaxed),
            self.words[1].load(Ordering::Relaxed),
        ];
        // N11: this Acquire fence is required before validating the final sequence read.
        fence(Ordering::Acquire);
        let after = self.sequence.load(Ordering::Relaxed);
        (before == after).then_some(pair)
    }
}

#[test]
fn reader_acquire_fence_rejects_torn_word_snapshot() {
    loom::model(|| {
        let cell = Arc::new(ModelSeqLock::new());
        let writer_cell = cell.clone();
        let writer = thread::spawn(move || writer_cell.write_pair(1));
        let reader_cell = cell.clone();
        let reader = thread::spawn(move || {
            if let Some(words) = reader_cell.read_pair() {
                assert_eq!(words[0], words[1], "accepted a mixed LeaseCell snapshot");
            }
        });
        writer.join().unwrap();
        reader.join().unwrap();
    });
}
