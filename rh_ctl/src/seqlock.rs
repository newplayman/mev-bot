use std::cell::UnsafeCell;
use std::sync::atomic::{fence, AtomicBool, AtomicU64, Ordering};

/// Lock-free reader sequence lock (SeqLock) for hot-path reads.
/// Readers are lock-free and never block or allocate.
/// Writer uses an internal spinlock to ensure single-writer exclusivity.
pub struct SeqLock<T: Copy> {
    sequence: AtomicU64,
    writing: AtomicBool,
    data: UnsafeCell<T>,
}

unsafe impl<T: Copy + Send> Send for SeqLock<T> {}
unsafe impl<T: Copy + Send> Sync for SeqLock<T> {}

impl<T: Copy> SeqLock<T> {
    pub fn new(val: T) -> Self {
        Self {
            sequence: AtomicU64::new(0),
            writing: AtomicBool::new(false),
            data: UnsafeCell::new(val),
        }
    }

    /// Lock-free read on the hot thread.
    /// Retries if writer is concurrently modifying the data.
    #[inline(always)]
    pub fn read(&self) -> T {
        loop {
            let seq1 = self.sequence.load(Ordering::Acquire);
            if seq1 & 1 != 0 {
                std::hint::spin_loop();
                continue;
            }

            // Safety: seq1 is even, meaning writer is not active. If writer starts,
            // sequence will become odd and seq2 check will fail, retrying.
            let val = unsafe { *self.data.get() };

            fence(Ordering::Acquire);
            let seq2 = self.sequence.load(Ordering::Acquire);
            if seq1 == seq2 {
                return val;
            }
            std::hint::spin_loop();
        }
    }

    /// Writer update. Writer acquires write lock and increments sequence.
    pub fn write(&self, val: T) {
        while self
            .writing
            .compare_exchange_weak(false, true, Ordering::Acquire, Ordering::Relaxed)
            .is_err()
        {
            std::hint::spin_loop();
        }

        let seq = self.sequence.load(Ordering::Relaxed);
        self.sequence.store(seq + 1, Ordering::Release);
        fence(Ordering::Release);

        unsafe {
            *self.data.get() = val;
        }

        fence(Ordering::Release);
        self.sequence.store(seq + 2, Ordering::Release);
        self.writing.store(false, Ordering::Release);
    }

    /// Mutates the state inside the write lock.
    pub fn modify<F>(&self, f: F)
    where
        F: FnOnce(&mut T),
    {
        while self
            .writing
            .compare_exchange_weak(false, true, Ordering::Acquire, Ordering::Relaxed)
            .is_err()
        {
            std::hint::spin_loop();
        }

        let seq = self.sequence.load(Ordering::Relaxed);
        self.sequence.store(seq + 1, Ordering::Release);
        fence(Ordering::Release);

        unsafe {
            f(&mut *self.data.get());
        }

        fence(Ordering::Release);
        self.sequence.store(seq + 2, Ordering::Release);
        self.writing.store(false, Ordering::Release);
    }
}
