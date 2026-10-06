//! Loom model for the production word-atomic SeqLock implementation.
//! Run from the repository root:
//! `RUSTFLAGS="--cfg loom" cargo test --release --manifest-path rh_ctl/Cargo.toml --test loom_seqlock`
#![allow(unexpected_cfgs)]
#![cfg(loom)]

use loom::sync::Arc;
use loom::thread;
use rh_ctl::seqlock::SeqLock;

#[test]
fn production_reader_rejects_torn_word_snapshot() {
    loom::model(|| {
        let cell = Arc::new(SeqLock::<2>::new([0, 0]));
        let writer_cell = cell.clone();
        let writer = thread::spawn(move || writer_cell.write([1, 1]));
        let reader_cell = cell.clone();
        let reader = thread::spawn(move || {
            let words = reader_cell.read();
            assert_eq!(words[0], words[1], "accepted a mixed production snapshot");
        });
        writer.join().unwrap();
        reader.join().unwrap();
    });
}
