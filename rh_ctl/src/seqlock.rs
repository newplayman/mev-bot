//! Word-wise atomic sequence lock (SeqLock) for hot-path reads.
//!
//! FIX5 review round 2 (a): the previous implementation stored the payload in an
//! `UnsafeCell<T>` and read/wrote it non-atomically. Under the Rust abstract machine that is a
//! data race (UB) even though the sequence counter detects torn values, it was generic over any
//! `T: Copy` (unsound for `bool` / enums: a torn read materialises an invalid bit pattern), and a
//! panic inside `modify` left the sequence odd + the writer flag set forever, wedging every
//! reader.
//!
//! This implementation:
//! * contains NO `unsafe`: the payload is `[AtomicU64; N]`, every access is an atomic word
//!   load/store, so there is no data race and no invalid bit pattern is ever formed;
//! * is NOT generic over the payload type: it carries `N` raw `u64` words; typed wrappers pack
//!   integer fields into words and validate on unpack;
//! * is panic-safe: `modify` runs the user closure on a LOCAL copy while the sequence is still
//!   even (readers are never blocked and never see partial state), then publishes the copy. A
//!   panic in the closure drops an RAII guard that releases the writer flag and leaves the
//!   published words and the sequence untouched.
//!
//! Memory ordering (Boehm, "Can seqlocks get along with programming language memory models?"):
//! writer: `seq := odd (Relaxed); fence(Release); words (Relaxed); seq := even (Release)`;
//! reader: `s1 := seq (Acquire); words (Relaxed); fence(Acquire); s2 := seq (Relaxed)`, accept iff
//! `s1 == s2 && s1` is even.
//!
//! Loom: a `loom` model test is NOT included. `loom` is not vendored in this offline workspace
//! (no network access during the build), so the interleavings are instead exercised by the
//! stress tests below (2 threads x 10^6 iterations, several writers, panic injection). The
//! absence of `unsafe` removes the class of bugs loom would be needed for (data races on
//! non-atomic memory); only ordering of atomics remains, which follows the reference pattern
//! above.
#![forbid(unsafe_code)]

use std::sync::atomic::{fence, AtomicBool, AtomicU64, Ordering};

pub struct SeqLock<const N: usize> {
    sequence: AtomicU64,
    writing: AtomicBool,
    words: [AtomicU64; N],
}

/// Releases the writer flag on drop (normal exit AND unwinding).
struct WriterGuard<'a>(&'a AtomicBool);

impl Drop for WriterGuard<'_> {
    fn drop(&mut self) {
        self.0.store(false, Ordering::Release);
    }
}

impl<const N: usize> SeqLock<N> {
    pub fn new(words: [u64; N]) -> Self {
        Self {
            sequence: AtomicU64::new(0),
            writing: AtomicBool::new(false),
            words: std::array::from_fn(|i| AtomicU64::new(words[i])),
        }
    }

    /// Lock-free read: never blocks on a writer that is merely computing (only during the few
    /// word stores of a publish), never allocates, never observes a torn snapshot.
    #[inline(always)]
    pub fn read(&self) -> [u64; N] {
        loop {
            let s1 = self.sequence.load(Ordering::Acquire);
            if s1 & 1 != 0 {
                std::hint::spin_loop();
                continue;
            }
            let mut out = [0u64; N];
            for (o, w) in out.iter_mut().zip(self.words.iter()) {
                *o = w.load(Ordering::Relaxed);
            }
            fence(Ordering::Acquire);
            let s2 = self.sequence.load(Ordering::Relaxed);
            if s1 == s2 {
                return out;
            }
            std::hint::spin_loop();
        }
    }

    fn acquire_writer(&self) -> WriterGuard<'_> {
        let mut spins = 0u32;
        while self
            .writing
            .compare_exchange_weak(false, true, Ordering::Acquire, Ordering::Relaxed)
            .is_err()
        {
            spins = spins.wrapping_add(1);
            if spins % 128 == 0 {
                // the holder may be inside a long closure (e.g. fdatasync): do not burn the core
                std::thread::yield_now();
            } else {
                std::hint::spin_loop();
            }
        }
        WriterGuard(&self.writing)
    }

    /// Caller must hold the writer flag.
    fn publish(&self, new_words: &[u64; N]) {
        let s = self.sequence.load(Ordering::Relaxed);
        self.sequence.store(s.wrapping_add(1), Ordering::Relaxed);
        fence(Ordering::Release);
        for (w, v) in self.words.iter().zip(new_words.iter()) {
            w.store(*v, Ordering::Relaxed);
        }
        self.sequence.store(s.wrapping_add(2), Ordering::Release);
    }

    pub fn write(&self, new_words: [u64; N]) {
        let _g = self.acquire_writer();
        self.publish(&new_words);
    }

    /// Read-modify-write under the writer lock. `f` runs on a private copy; if it panics nothing
    /// is published and the lock is released. Returns whatever `f` returns, so a caller can make
    /// an atomic check-then-update decision (e.g. refuse when a precondition no longer holds by
    /// leaving the words unchanged).
    pub fn modify<R>(&self, f: impl FnOnce(&mut [u64; N]) -> R) -> R {
        let _g = self.acquire_writer();
        let mut local = [0u64; N];
        for (l, w) in local.iter_mut().zip(self.words.iter()) {
            // we hold the writer lock: no concurrent writer, Relaxed is sufficient
            *l = w.load(Ordering::Relaxed);
        }
        let r = f(&mut local);
        self.publish(&local);
        r
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::panic::{catch_unwind, AssertUnwindSafe};
    use std::sync::Arc;

    #[test]
    fn read_returns_initial_and_written_words() {
        let l = SeqLock::<3>::new([1, 2, 3]);
        assert_eq!(l.read(), [1, 2, 3]);
        l.write([4, 5, 6]);
        assert_eq!(l.read(), [4, 5, 6]);
        let r = l.modify(|w| {
            w[0] += 10;
            w[0]
        });
        assert_eq!(r, 14);
        assert_eq!(l.read(), [14, 5, 6]);
    }

    /// 2 threads, 10^6 iterations: every word of every snapshot is the same value.
    #[test]
    fn concurrent_writer_reader_stress_no_torn_reads() {
        let l = Arc::new(SeqLock::<8>::new([0; 8]));
        let done = Arc::new(AtomicBool::new(false));
        let (lw, dw) = (l.clone(), done.clone());
        let writer = std::thread::spawn(move || {
            for i in 1..=1_000_000u64 {
                lw.write([i; 8]);
            }
            dw.store(true, Ordering::Release);
        });
        let (lr, dr) = (l.clone(), done.clone());
        let reader = std::thread::spawn(move || {
            let (mut reads, mut torn) = (0u64, 0u64);
            while !dr.load(Ordering::Acquire) {
                let s = lr.read();
                if s.iter().any(|&w| w != s[0]) {
                    torn += 1;
                }
                reads += 1;
            }
            (reads, torn)
        });
        writer.join().unwrap();
        let (reads, torn) = reader.join().unwrap();
        assert!(reads > 0, "DEGENERATE: reader performed no reads");
        assert_eq!(torn, 0, "torn snapshots observed out of {reads} reads");
    }

    /// Several writers using modify (increment all words) plus a reader: final value exact and no tear.
    #[test]
    fn multi_writer_modify_is_exclusive_and_untorn() {
        let l = Arc::new(SeqLock::<4>::new([0; 4]));
        let per = 100_000u64;
        let writers: Vec<_> = (0..3)
            .map(|_| {
                let l = l.clone();
                std::thread::spawn(move || {
                    for _ in 0..per {
                        l.modify(|w| w.iter_mut().for_each(|x| *x += 1));
                    }
                })
            })
            .collect();
        let lr = l.clone();
        let stop = Arc::new(AtomicBool::new(false));
        let sr = stop.clone();
        let reader = std::thread::spawn(move || {
            let mut torn = 0u64;
            while !sr.load(Ordering::Acquire) {
                let s = lr.read();
                if s.iter().any(|&w| w != s[0]) {
                    torn += 1;
                }
            }
            torn
        });
        for w in writers {
            w.join().unwrap();
        }
        stop.store(true, Ordering::Release);
        assert_eq!(reader.join().unwrap(), 0);
        assert_eq!(l.read(), [3 * per; 4]);
    }

    /// A panic inside modify must not wedge the lock nor publish partial state.
    #[test]
    fn panic_inside_modify_does_not_wedge_or_publish() {
        let l = SeqLock::<2>::new([7, 7]);
        let r = catch_unwind(AssertUnwindSafe(|| {
            l.modify(|w| {
                w[0] = 99; // partial change on the private copy
                panic!("boom");
            })
        }));
        assert!(r.is_err());
        assert_eq!(l.read(), [7, 7], "partial state from the panicking closure must not be visible");
        // lock still usable by both writer and reader
        l.modify(|w| w[1] = 8);
        assert_eq!(l.read(), [7, 8]);
        l.write([1, 1]);
        assert_eq!(l.read(), [1, 1]);
    }

    /// Readers are not blocked while a writer is inside its closure (sequence stays even).
    #[test]
    fn reader_not_blocked_while_writer_closure_runs() {
        let l = Arc::new(SeqLock::<2>::new([5, 5]));
        let (tx, rx) = std::sync::mpsc::channel::<()>();
        let (tx2, rx2) = std::sync::mpsc::channel::<()>();
        let lw = l.clone();
        let w = std::thread::spawn(move || {
            lw.modify(|words| {
                tx.send(()).unwrap();
                rx2.recv().unwrap(); // hold the writer lock until the reader has read
                words[0] = 6;
                words[1] = 6;
            });
        });
        rx.recv().unwrap();
        assert_eq!(l.read(), [5, 5]);
        tx2.send(()).unwrap();
        w.join().unwrap();
        assert_eq!(l.read(), [6, 6]);
    }
}
