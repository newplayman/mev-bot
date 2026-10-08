//! Bounded, nonblocking transport for background snapshot calculations.
//!
//! This module never admits orders. The owner must recheck all mutable dependencies,
//! freshness, canonicality, Gate, Best1 and shared B-prime dedup before admission.
//! Generic snapshot/result destructors remain caller-controlled; they must be cheap.
//! Dropping detaches an in-progress calculation; it does not interrupt arbitrary code.
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::sync::atomic::{AtomicBool, AtomicU64, AtomicU8, Ordering};
use std::sync::{mpsc, Arc};
use std::thread;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct WorkerFence {
    pub epoch: u64,
    pub block: u64,
    pub block_hash: [u8; 32],
}
impl WorkerFence {
    /// Exact equality is necessary, not sufficient: dependency versions and current
    /// freshness still belong to the owner. Equal epoch alone accepts stale blocks.
    pub fn matches(&self, current: &Self) -> bool {
        self == current
    }
}

pub struct WorkerResult<R> {
    pub fence: WorkerFence,
    pub value: R,
    pub submitted_ns: u64,
    pub started_ns: u64,
    pub finished_ns: u64,
}
#[derive(Debug)]
pub enum SubmitError<S> {
    Full(S),
    Closed(S),
    Failed(S),
}
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum WorkerFailure {
    Panic,
    Priority,
    Disconnected,
}
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PriorityStatus {
    Starting,
    Lowered,
    Unavailable,
    Failed,
}
struct Task<S> {
    fence: WorkerFence,
    snapshot: S,
    submitted_ns: u64,
}
struct State {
    failure: AtomicU8,
    priority: AtomicU8,
    stop: AtomicBool,
    dropped_results: AtomicU64,
}

pub struct BackgroundScan<S, R> {
    tasks: Option<mpsc::SyncSender<Task<S>>>,
    results: mpsc::Receiver<WorkerResult<R>>,
    state: Arc<State>,
}
impl<S: Send + 'static, R: Send + 'static> BackgroundScan<S, R> {
    pub fn spawn<F: FnMut(S) -> R + Send + 'static>(mut compute: F) -> std::io::Result<Self> {
        let (tx, rx) = mpsc::sync_channel::<Task<S>>(1);
        let (result_tx, results) = mpsc::sync_channel(1);
        let state = Arc::new(State {
            failure: AtomicU8::new(0),
            priority: AtomicU8::new(0),
            stop: AtomicBool::new(false),
            dropped_results: AtomicU64::new(0),
        });
        let worker_state = Arc::clone(&state);
        // JoinHandle is intentionally detached. Owner Drop must never wait for compute.
        thread::Builder::new()
            .name("background-scan".into())
            .spawn(move || {
                let priority = lower_thread_priority();
                worker_state.priority.store(priority, Ordering::Release);
                if priority == 3 {
                    worker_state.failure.store(2, Ordering::Release);
                    return;
                }
                while let Ok(task) = rx.recv() {
                    if worker_state.stop.load(Ordering::Acquire) {
                        break;
                    }
                    let started_ns = rh_hotpath::clock::mono_ns();
                    let calculated = catch_unwind(AssertUnwindSafe(|| compute(task.snapshot)));
                    match calculated {
                        Ok(value) => {
                            if worker_state.stop.load(Ordering::Acquire) {
                                break;
                            }
                            // Results are bounded and never block compute or the owner. A full
                            // channel retains its existing result and drops this newer result.
                            match result_tx.try_send(WorkerResult {
                                fence: task.fence,
                                value,
                                submitted_ns: task.submitted_ns,
                                started_ns,
                                finished_ns: rh_hotpath::clock::mono_ns(),
                            }) {
                                Ok(()) => {}
                                Err(mpsc::TrySendError::Full(_)) => {
                                    worker_state.dropped_results.fetch_add(1, Ordering::Relaxed);
                                }
                                Err(mpsc::TrySendError::Disconnected(_)) => break,
                            }
                        }
                        Err(_) => {
                            worker_state.failure.store(1, Ordering::Release);
                            break;
                        }
                    }
                }
            })?;
        Ok(Self {
            tasks: Some(tx),
            results,
            state,
        })
    }
    pub fn try_submit(&self, fence: WorkerFence, snapshot: S) -> Result<(), SubmitError<S>> {
        if self.state.failure.load(Ordering::Acquire) != 0 {
            return Err(SubmitError::Failed(snapshot));
        }
        let Some(tx) = &self.tasks else {
            return Err(SubmitError::Closed(snapshot));
        };
        match tx.try_send(Task { fence, snapshot, submitted_ns: rh_hotpath::clock::mono_ns() }) {
            Ok(()) => Ok(()),
            Err(mpsc::TrySendError::Full(task)) => Err(SubmitError::Full(task.snapshot)),
            Err(mpsc::TrySendError::Disconnected(task)) => Err(SubmitError::Closed(task.snapshot)),
        }
    }
    pub fn try_take(&self) -> Result<Option<WorkerResult<R>>, WorkerFailure> {
        match self.state.failure.load(Ordering::Acquire) {
            1 => return Err(WorkerFailure::Panic),
            2 => return Err(WorkerFailure::Priority),
            _ => {}
        }
        match self.results.try_recv() {
            Ok(result) => {
                // A concurrent failure invalidates even a previously queued result.
                match self.state.failure.load(Ordering::Acquire) {
                    1 => Err(WorkerFailure::Panic),
                    2 => Err(WorkerFailure::Priority),
                    _ => Ok(Some(result)),
                }
            }
            Err(mpsc::TryRecvError::Empty) => Ok(None),
            Err(mpsc::TryRecvError::Disconnected) => {
                Err(match self.state.failure.load(Ordering::Acquire) {
                    1 => WorkerFailure::Panic,
                    2 => WorkerFailure::Priority,
                    _ => WorkerFailure::Disconnected,
                })
            }
        }
    }
    pub fn dropped_results(&self) -> u64 {
        self.state.dropped_results.load(Ordering::Relaxed)
    }
    pub fn priority_status(&self) -> PriorityStatus {
        match self.state.priority.load(Ordering::Acquire) {
            0 => PriorityStatus::Starting,
            1 => PriorityStatus::Lowered,
            2 => PriorityStatus::Unavailable,
            _ => PriorityStatus::Failed,
        }
    }
}
impl<S, R> Drop for BackgroundScan<S, R> {
    fn drop(&mut self) {
        self.state.stop.store(true, Ordering::Release);
        self.tasks.take(); // Disconnect after any queued task; worker checks stop first.
    }
}

#[cfg(target_os = "linux")]
fn lower_thread_priority() -> u8 {
    // Linux nice is per-thread. Never renice std::process::id(), which is the hot
    // thread's process leader. /proc/thread-self resolves the calling worker TID.
    let outcome = (|| {
        let link = std::fs::read_link("/proc/thread-self")?;
        let tid = link
            .file_name()
            .and_then(|s| s.to_str())
            .and_then(|s| s.parse::<u32>().ok())
            .ok_or_else(|| std::io::Error::other("invalid worker TID"))?;
        let status = std::process::Command::new("renice")
            .args(["-n", "19", "-p", &tid.to_string()])
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null())
            .status()?;
        if !status.success() {
            return Err(std::io::Error::other("worker renice failed"));
        }
        Ok::<(), std::io::Error>(())
    })();
    if outcome.is_ok() {
        1
    } else {
        3
    }
}
#[cfg(not(target_os = "linux"))]
fn lower_thread_priority() -> u8 {
    // No unsafe or new dependency to change a macOS thread's priority. Offline
    // tests can run; production owner must reject Unavailable when required.
    2
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::mpsc;
    use std::time::{Duration, Instant};
    fn fence() -> WorkerFence {
        WorkerFence {
            epoch: 2,
            block: 10,
            block_hash: [1; 32],
        }
    }
    fn await_result<R>(w: &BackgroundScan<u32, R>) -> WorkerResult<R>
    where
        R: Send + 'static,
    {
        let start = Instant::now();
        loop {
            if let Some(result) = w.try_take().expect("healthy worker") {
                return result;
            }
            assert!(start.elapsed() < Duration::from_secs(5));
            thread::yield_now();
        }
    }
    #[test]
    fn fence_rejects_same_epoch_old_block_and_hash_conflict() {
        let f = fence();
        assert!(f.matches(&f));
        assert!(!f.matches(&WorkerFence { block: 11, ..f }));
        assert!(!f.matches(&WorkerFence {
            block_hash: [2; 32],
            ..f
        }));
        assert!(!f.matches(&WorkerFence { epoch: 3, ..f }));
    }
    #[test]
    fn real_slow_worker_queue_full_does_not_wait() {
        let (started_tx, started_rx) = mpsc::channel();
        let (release_tx, release_rx) = mpsc::channel();
        let w = BackgroundScan::spawn(move |n: u32| {
            started_tx.send(()).unwrap();
            release_rx.recv().unwrap();
            n * 2
        })
        .unwrap();
        w.try_submit(fence(), 4).unwrap();
        started_rx.recv_timeout(Duration::from_secs(5)).unwrap();
        assert!(w.try_take().unwrap().is_none());
        w.try_submit(fence(), 5).unwrap();
        let t = Instant::now();
        assert!(matches!(
            w.try_submit(fence(), 6),
            Err(SubmitError::Full(6))
        ));
        assert!(t.elapsed() < Duration::from_millis(100));
        release_tx.send(()).unwrap();
        let result = await_result(&w);
        assert_eq!(result.value, 8);
        assert_eq!(result.fence, fence());
        assert!(result.submitted_ns <= result.started_ns);
        assert!(result.started_ns <= result.finished_ns);
        assert!(result.finished_ns <= rh_hotpath::clock::mono_ns());
        release_tx.send(()).unwrap();
    }
    #[test]
    fn drop_detaches_in_progress_worker_without_join() {
        let (started_tx, started_rx) = mpsc::channel();
        let (release_tx, release_rx) = mpsc::channel();
        let (finished_tx, finished_rx) = mpsc::channel();
        let w = BackgroundScan::spawn(move |_: u32| {
            started_tx.send(()).unwrap();
            release_rx.recv().unwrap();
            finished_tx.send(()).unwrap();
        })
        .unwrap();
        w.try_submit(fence(), 1).unwrap();
        started_rx.recv_timeout(Duration::from_secs(5)).unwrap();
        let t = Instant::now();
        drop(w);
        assert!(t.elapsed() < Duration::from_millis(100));
        assert!(finished_rx.try_recv().is_err());
        release_tx.send(()).unwrap();
        finished_rx.recv_timeout(Duration::from_secs(5)).unwrap();
    }
    #[test]
    fn full_result_channel_drops_new_result_and_reports_count() {
        let (computed_tx, computed_rx) = mpsc::channel();
        let w = BackgroundScan::spawn(move |n: u32| {
            computed_tx.send(n).unwrap();
            n
        })
        .unwrap();
        w.try_submit(fence(), 1).unwrap();
        assert_eq!(computed_rx.recv_timeout(Duration::from_secs(5)).unwrap(), 1);
        // Wait for the first result to have occupied its sole slot without consuming it.
        w.try_submit(fence(), 2).unwrap();
        assert_eq!(computed_rx.recv_timeout(Duration::from_secs(5)).unwrap(), 2);
        let start = Instant::now();
        while w.dropped_results() == 0 {
            assert!(start.elapsed() < Duration::from_secs(5));
            thread::yield_now();
        }
        assert_eq!(w.dropped_results(), 1);
        assert_eq!(await_result(&w).value, 1);
    }
    #[test]
    fn worker_panic_invalidates_results_and_submission() {
        let w = BackgroundScan::spawn(|_: u32| -> u32 { panic!("intentional compute failure") })
            .unwrap();
        w.try_submit(fence(), 1).unwrap();
        let t = Instant::now();
        loop {
            match w.try_take() {
                Err(WorkerFailure::Panic) => break,
                Ok(None) => {}
                _ => panic!("panic must fail closed"),
            }
            assert!(t.elapsed() < Duration::from_secs(5));
            thread::yield_now();
        }
        assert!(matches!(
            w.try_submit(fence(), 2),
            Err(SubmitError::Failed(2))
        ));
    }
}
