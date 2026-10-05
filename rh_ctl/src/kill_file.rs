use std::ffi::CString;
use std::os::unix::ffi::OsStrExt;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::time::Instant;

/// Synchronous kill-file checker enforcing the `LIVE_STOP` gate (§4 item 4).
#[derive(Debug)]
pub struct KillFileChecker {
    path: PathBuf,
    path_c: Option<CString>,
    early_signal: AtomicBool,
    stat_count: AtomicU64,
    total_duration_ns: AtomicU64,
    last_duration_ns: AtomicU64,
}

impl KillFileChecker {
    pub fn new(path: PathBuf) -> Self {
        let path_c = CString::new(path.as_os_str().as_bytes()).ok();
        Self {
            path,
            path_c,
            early_signal: AtomicBool::new(false),
            stat_count: AtomicU64::new(0),
            total_duration_ns: AtomicU64::new(0),
            last_duration_ns: AtomicU64::new(0),
        }
    }

    /// Synchronous stat() inside check_and_reserve, measuring and accumulating its latency.
    /// Returns `(is_present, duration_ns)`.
    #[inline(always)]
    pub fn check_present(&self) -> (bool, u64) {
        let start = Instant::now();

        let exists = if let Some(ref c_path) = self.path_c {
            let mut stat_buf: libc::stat = unsafe { std::mem::zeroed() };
            let ret = unsafe { libc::stat(c_path.as_ptr(), &mut stat_buf) };
            ret == 0
        } else {
            self.path.exists()
        };

        let duration_ns = start.elapsed().as_nanos() as u64;

        self.stat_count.fetch_add(1, Ordering::Relaxed);
        self.total_duration_ns
            .fetch_add(duration_ns, Ordering::Relaxed);
        self.last_duration_ns.store(duration_ns, Ordering::Relaxed);

        if exists {
            self.early_signal.store(true, Ordering::Relaxed);
        }

        (exists, duration_ns)
    }

    pub fn path(&self) -> &Path {
        &self.path
    }

    pub fn stat_count(&self) -> u64 {
        self.stat_count.load(Ordering::Relaxed)
    }

    pub fn total_duration_ns(&self) -> u64 {
        self.total_duration_ns.load(Ordering::Relaxed)
    }

    pub fn average_duration_ns(&self) -> f64 {
        let count = self.stat_count();
        if count == 0 {
            0.0
        } else {
            self.total_duration_ns() as f64 / count as f64
        }
    }

    pub fn last_duration_ns(&self) -> u64 {
        self.last_duration_ns.load(Ordering::Relaxed)
    }

    pub fn trigger_early_signal(&self) {
        self.early_signal.store(true, Ordering::SeqCst);
    }
}
