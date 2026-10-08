//! Bounded, nonblocking sender observation runner for `rh_engine`.
//!
//! Provides an opt-in consumer thread that drains `SendObservationHandle` and
//! writes sanitized, structured JSONL records to a bounded local disk file.
//!
//! # Safety Invariants
//! 1. Producer non-blocking: The sender hot path only uses `try_send` into a bounded channel.
//!    Writer I/O and locks never block transaction dispatch or reading.
//! 2. Zero-overhead when disabled: Default construction (`None`) allocates no handles,
//!    spawns no background threads, creates no files, and issues no OS clock syscalls.
//! 3. Strict privacy / Anti-reflection: Never logs raw transactions, request/response bodies,
//!    authorization headers, URLs, private keys, or untrusted free-form strings.
//!    `order_id` is output as the first 8 bytes of a SHA-256 digest (`ord_sha256:<hex16>`).
//!    This is a 64-bit correlation value and can collide; it is not a one-to-one identifier.
//!    `tx_hash` strictly enforces standard 66-character (0x + 64 hex) representation.
//!    `peer` strictly requires `SocketAddr` parse; `result` maps to a closed whitelist.
//! 4. Bounded storage: File creation requires `create_new` (never overwrites), and disk
//!    consumption is strictly capped by `max_bytes` and `max_records`.
//! 5. Bounded lifecycle: Thread join and queue draining are bounded by a configurable timeout.
//!    If timeout expires during stop, the thread is detached and flagged `timed_out: true, is_complete: false`,
//!    ensuring trading shutdown is never blocked.
//! 6. `is_complete` describes only the observation queue at consumer termination. Unless the
//!    producer channel disconnected, the sender may emit later events that this stopped consumer
//!    cannot see; this summary does not claim whole-session finality.
//! 7. Fanout limitation notice: Parallel broadcast workers (fanout) currently do not emit
//!    per-stage observation events. Observations cover only the primary sequencer connection.

use rh_sender::{SendObservation, SendObservationHandle, SendObserver, SendStage};
use serde::Serialize;
use sha2::{Digest, Sha256};
use std::fs::OpenOptions;
use std::io::{BufWriter, Write};
use std::net::SocketAddr;
use std::path::{Component, Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::TryRecvError;
use std::sync::Arc;
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

/// Default maximum file size: 20 MiB.
pub const DEFAULT_MAX_BYTES: u64 = 20 * 1024 * 1024;
/// Default maximum record count: 200,000.
pub const DEFAULT_MAX_RECORDS: u64 = 200_000;
/// Default in-memory observation queue capacity.
pub const DEFAULT_QUEUE_CAPACITY: usize = 4096;
/// Default join/drain timeout in milliseconds.
pub const DEFAULT_SHUTDOWN_TIMEOUT_MS: u64 = 1_000;
/// Maximum records to drain after stop_flag is asserted to guarantee bounded shutdown.
pub const MAX_DRAIN_AFTER_STOP: usize = 4096;

#[derive(Debug, Clone)]
pub struct ObservationConfig {
    pub queue_capacity: usize,
    pub max_bytes: u64,
    pub max_records: u64,
    pub allowed_directories: Option<Vec<PathBuf>>,
}

impl Default for ObservationConfig {
    fn default() -> Self {
        Self {
            queue_capacity: DEFAULT_QUEUE_CAPACITY,
            max_bytes: DEFAULT_MAX_BYTES,
            max_records: DEFAULT_MAX_RECORDS,
            allowed_directories: None,
        }
    }
}

#[derive(Debug, Clone, Serialize, Default, PartialEq, Eq)]
pub struct ObservationSummary {
    pub total_received: u64,
    pub total_written: u64,
    pub bytes_written: u64,
    pub queue_dropped: u64,
    pub cap_dropped: u64,
    pub write_errors: u64,
    pub cap_exceeded: bool,
    pub timed_out: bool,
    /// True only when the observation channel disconnected before consumer termination.
    pub producer_quiesced: bool,
    /// Count of residual events directly observed at termination; timeout makes this unknown.
    pub residual_events_observed: u64,
    /// True when residual events may remain but were not fully counted.
    pub residual_count_unknown: bool,
    /// True when a detached/panicked worker did not return its final counters.
    pub worker_counters_unknown: bool,
    /// Complete means all events in the consumer's closed observation window were written.
    /// It does not imply producer quiescence unless `producer_quiesced` is true.
    pub is_complete: bool,
}

impl ObservationSummary {
    /// Finalize completeness indicator based on error counters, timeout, and queue status.
    pub fn finalize_completeness(&mut self, timed_out: bool, has_residual: bool) {
        if timed_out {
            self.timed_out = true;
        }
        if self.timed_out
            || self.cap_exceeded
            || self.cap_dropped > 0
            || self.write_errors > 0
            || self.queue_dropped > 0
            || has_residual
            || self.residual_count_unknown
        {
            self.is_complete = false;
        }
    }

    /// Format diagnostic summary line for runner output.
    /// Preserves existing prefix and field compatibility while appending
    /// quiescence and residual uncertainty diagnostic indicators.
    pub fn format_runner_summary(&self) -> String {
        format!(
            "SENDER_OBSERVATION_RUNNER_SUMMARY received={} written={} bytes={} queue_dropped={} cap_dropped={} write_errors={} cap_exceeded={} timed_out={} complete={} producer_quiesced={} residual_events_observed={} residual_count_unknown={} worker_counters_unknown={} scope=consumer_window",
            self.total_received,
            self.total_written,
            self.bytes_written,
            self.queue_dropped,
            self.cap_dropped,
            self.write_errors,
            self.cap_exceeded,
            self.timed_out,
            self.is_complete,
            self.producer_quiesced,
            self.residual_events_observed,
            self.residual_count_unknown,
            self.worker_counters_unknown,
        )
    }
}

/// Helper function to format an observation summary for runner diagnostics.
pub fn format_observation_summary(summary: &ObservationSummary) -> String {
    summary.format_runner_summary()
}

#[derive(Debug)]
pub enum ObservationError {
    ZeroCapacity,
    FileAlreadyExists,
    DisallowedPath,
    Io(std::io::Error),
}

impl std::fmt::Display for ObservationError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::ZeroCapacity => write!(f, "observation queue capacity must be positive"),
            Self::FileAlreadyExists => write!(f, "file already exists: refuse to overwrite"),
            Self::DisallowedPath => write!(f, "disallowed output path"),
            Self::Io(e) => write!(f, "io error: {}", e),
        }
    }
}

impl std::error::Error for ObservationError {}

impl From<std::io::Error> for ObservationError {
    fn from(err: std::io::Error) -> Self {
        Self::Io(err)
    }
}

/// Sanitized, privacy-preserving observation record written to JSONL.
#[derive(Debug, Serialize, PartialEq, Eq)]
pub struct SafeObservationRecord {
    pub stage: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub order_id: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub tx_hash: Option<String>,
    pub request_id: u64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub connection_slot: Option<usize>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub connection_generation: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub peer: Option<String>,
    pub payload_len: usize,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub rpc_response_id: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub response_tx_hash: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub monotonic_ns: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub clock_error_kind: Option<&'static str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub result_class: Option<String>,
}

pub struct ObservationRunner {
    stop_flag: Arc<AtomicBool>,
    handle: Arc<SendObservationHandle>,
    worker_handle: Option<JoinHandle<ObservationSummary>>,
    last_summary: Option<ObservationSummary>,
}

impl std::fmt::Debug for ObservationRunner {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("ObservationRunner")
            .field("stopped", &self.stop_flag.load(Ordering::Relaxed))
            .field("has_worker", &self.worker_handle.is_some())
            .field("last_summary", &self.last_summary)
            .finish()
    }
}

impl ObservationRunner {
    /// Start an observation consumer with an existing handle and destination file.
    pub fn start_with_handle(
        handle: Arc<SendObservationHandle>,
        path: &Path,
        config: ObservationConfig,
    ) -> Result<Self, ObservationError> {
        validate_output_path(path, config.allowed_directories.as_deref())?;

        let file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(path)
            .map_err(|e| {
                if e.kind() == std::io::ErrorKind::AlreadyExists {
                    ObservationError::FileAlreadyExists
                } else {
                    ObservationError::Io(e)
                }
            })?;

        let writer = BufWriter::new(file);
        Ok(Self::start_with_writer(handle, writer, config))
    }

    /// Internal and test constructor driving any writer implementing `Write + Send + 'static`.
    pub fn start_with_writer<W: Write + Send + 'static>(
        handle: Arc<SendObservationHandle>,
        writer: W,
        config: ObservationConfig,
    ) -> Self {
        let stop_flag = Arc::new(AtomicBool::new(false));
        let worker_stop = stop_flag.clone();
        let worker_handle_clone = handle.clone();

        let worker = thread::Builder::new()
            .name("rh-obs-consumer".to_string())
            .spawn(move || run_consumer_loop(worker_handle_clone, writer, worker_stop, config))
            .expect("spawn observation consumer thread");

        Self {
            stop_flag,
            handle,
            worker_handle: Some(worker),
            last_summary: None,
        }
    }

    /// Explicitly stop and drain remaining records strictly bounded by `timeout`.
    /// If worker is blocked or fails to finish before deadline, worker is detached,
    /// and summary reports `timed_out: true, is_complete: false`.
    pub fn stop_and_drain(&mut self, timeout: Duration) -> ObservationSummary {
        self.stop_flag.store(true, Ordering::Release);
        if let Some(worker) = self.worker_handle.take() {
            let start = Instant::now();
            let poll_interval = Duration::from_millis(2);
            let mut finished = false;

            while start.elapsed() < timeout {
                if worker.is_finished() {
                    finished = true;
                    break;
                }
                thread::sleep(poll_interval);
            }

            let mut summary = if finished {
                match worker.join() {
                    Ok(s) => s,
                    Err(_) => {
                        let mut s = ObservationSummary {
                            worker_counters_unknown: true,
                            ..Default::default()
                        };
                        s.finalize_completeness(false, true);
                        s
                    }
                }
            } else {
                // Deadline exceeded! Never call worker.join() which would block indefinitely.
                // Dropping worker JoinHandle detaches the thread.
                ObservationSummary {
                    timed_out: true,
                    is_complete: false,
                    residual_count_unknown: true,
                    worker_counters_unknown: true,
                    ..Default::default()
                }
            };

            summary.queue_dropped = self.handle.dropped_count();
            if !finished {
                summary.timed_out = true;
                summary.is_complete = false;
            } else if summary.queue_dropped > 0 {
                summary.is_complete = false;
            }
            self.last_summary = Some(summary.clone());
            summary
        } else {
            let mut s = self
                .last_summary
                .clone()
                .unwrap_or_else(|| ObservationSummary {
                    queue_dropped: self.handle.dropped_count(),
                    timed_out: true,
                    residual_count_unknown: true,
                    worker_counters_unknown: true,
                    ..Default::default()
                });
            let current_drops = self.handle.dropped_count();
            if current_drops > s.queue_dropped {
                s.queue_dropped = current_drops;
                s.is_complete = false;
            }
            s
        }
    }

    /// Non-blocking query of the observation handle's current dropped count.
    pub fn dropped_count(&self) -> u64 {
        self.handle.dropped_count()
    }
}

impl Drop for ObservationRunner {
    fn drop(&mut self) {
        if self.worker_handle.is_some() {
            self.stop_and_drain(Duration::from_millis(DEFAULT_SHUTDOWN_TIMEOUT_MS));
        }
    }
}

/// Convenience entry point: constructs a bounded observer and runner pair.
pub fn start_observation_runner(
    path: &Path,
    config: ObservationConfig,
) -> Result<(Arc<SendObserver>, ObservationRunner), ObservationError> {
    if config.queue_capacity == 0 {
        return Err(ObservationError::ZeroCapacity);
    }
    let (observer, handle) = SendObservationHandle::new(config.queue_capacity);
    let runner = ObservationRunner::start_with_handle(handle, path, config)?;
    Ok((observer, runner))
}

fn run_consumer_loop<W: Write>(
    handle: Arc<SendObservationHandle>,
    mut writer: W,
    stop_flag: Arc<AtomicBool>,
    config: ObservationConfig,
) -> ObservationSummary {
    let mut summary = ObservationSummary {
        is_complete: true,
        ..Default::default()
    };
    let mut drained_after_stop = 0;
    let mut producer_quiesced = false;

    loop {
        let is_stopped = stop_flag.load(Ordering::Acquire);
        let mut processed_any = false;

        // Drain in small batches to reduce lock contention and sleep overhead
        for _ in 0..128 {
            if is_stopped && drained_after_stop >= MAX_DRAIN_AFTER_STOP {
                break;
            }

            match handle.try_recv() {
                Ok(obs) => {
                    summary.total_received += 1;
                    processed_any = true;
                    if is_stopped {
                        drained_after_stop += 1;
                    }

                    if summary.cap_exceeded {
                        summary.cap_dropped += 1;
                        continue;
                    }

                    if summary.total_written >= config.max_records {
                        summary.cap_exceeded = true;
                        summary.cap_dropped += 1;
                        continue;
                    }

                    let safe_rec = sanitize_observation(&obs);
                    let serialized = match serde_json::to_vec(&safe_rec) {
                        Ok(mut bytes) => {
                            bytes.push(b'\n');
                            bytes
                        }
                        Err(_) => {
                            summary.write_errors += 1;
                            continue;
                        }
                    };

                    let line_len = serialized.len() as u64;
                    if summary.bytes_written.saturating_add(line_len) > config.max_bytes {
                        summary.cap_exceeded = true;
                        summary.cap_dropped += 1;
                        continue;
                    }

                    match writer.write_all(&serialized) {
                        Ok(()) => {
                            summary.bytes_written += line_len;
                            summary.total_written += 1;
                        }
                        Err(_) => {
                            summary.write_errors += 1;
                        }
                    }
                }
                Err(TryRecvError::Empty) => {
                    break;
                }
                Err(TryRecvError::Disconnected) => {
                    producer_quiesced = true;
                    break;
                }
            }
        }

        if producer_quiesced {
            break;
        }

        if is_stopped {
            if !processed_any || drained_after_stop >= MAX_DRAIN_AFTER_STOP {
                break;
            }
        } else if !processed_any {
            thread::sleep(Duration::from_millis(5));
        }
    }

    if writer.flush().is_err() {
        summary.write_errors += 1;
    }
    summary.queue_dropped = handle.dropped_count();

    let mut has_residual = false;
    match handle.try_recv() {
        Ok(_) => {
            has_residual = true;
            summary.residual_events_observed = 1;
            summary.residual_count_unknown = true;
        }
        Err(TryRecvError::Disconnected) => producer_quiesced = true,
        Err(TryRecvError::Empty) => {}
    }
    summary.producer_quiesced = producer_quiesced;
    summary.finalize_completeness(false, has_residual);
    summary
}

/// Convert a SendStage enum into a static string.
pub fn stage_to_str(stage: SendStage) -> &'static str {
    match stage {
        SendStage::RequestStart => "request_start",
        SendStage::LockAcquired => "lock_acquired",
        SendStage::WriteStart => "write_start",
        SendStage::WriteComplete => "write_complete",
        SendStage::WriteError => "write_error",
        SendStage::Dispatch => "dispatch",
        SendStage::ReaderDequeue => "reader_dequeue",
        SendStage::HttpResponseComplete => "http_response_complete",
        SendStage::RpcAccepted => "rpc_accepted",
        SendStage::RpcError => "rpc_error",
    }
}

/// Sanitize an untrusted raw observation into a privacy-preserving record.
pub fn sanitize_observation(obs: &SendObservation) -> SafeObservationRecord {
    SafeObservationRecord {
        stage: stage_to_str(obs.stage),
        order_id: sanitize_order_id(&obs.order_id),
        tx_hash: sanitize_tx_hash(&obs.tx_hash),
        request_id: obs.request_id,
        connection_slot: obs.connection_slot,
        connection_generation: obs.connection_generation,
        peer: obs.peer.as_deref().and_then(sanitize_peer),
        payload_len: obs.payload_len,
        rpc_response_id: obs.rpc_response_id,
        response_tx_hash: obs.response_tx_hash.as_deref().and_then(sanitize_tx_hash),
        monotonic_ns: obs.monotonic_ns,
        clock_error_kind: obs.clock_error.as_deref().map(classify_clock_error),
        result_class: obs.result.as_deref().and_then(sanitize_result_class),
    }
}

/// First 8 bytes of SHA-256 for the order ID (`ord_sha256:<hex16>`), a 64-bit
/// correlation value that can collide; it is not a unique or collision-free identifier.
fn sanitize_order_id(raw: &str) -> Option<String> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return None;
    }
    let mut hasher = Sha256::new();
    hasher.update(trimmed.as_bytes());
    let digest = hasher.finalize();
    Some(format!("ord_sha256:{}", hex::encode(&digest[..8])))
}

/// Strictly validates transaction hash: must be 0x followed by exactly 64 hexadecimal characters.
/// Total length must be exactly 66 bytes. Rejects partial/malformed hashes like "0xdeadbeef".
fn sanitize_tx_hash(raw: &str) -> Option<String> {
    let trimmed = raw.trim();
    if trimmed.len() == 66 && trimmed.starts_with("0x") {
        let hex_part = &trimmed[2..];
        if hex_part.chars().all(|c| c.is_ascii_hexdigit()) {
            return Some(format!("0x{}", hex_part.to_ascii_lowercase()));
        }
    }
    None
}

/// Strictly parses peer as SocketAddr (ip:port). Rejects URLs, query parameters, paths, or tokens.
fn sanitize_peer(raw: &str) -> Option<String> {
    let trimmed = raw.trim();
    if let Ok(addr) = trimmed.parse::<SocketAddr>() {
        Some(addr.to_string())
    } else {
        None
    }
}

/// Map clock error descriptions strictly into fixed categories.
fn classify_clock_error(raw: &str) -> &'static str {
    let s = raw.to_ascii_lowercase();
    if s.contains("overflow") {
        "overflow"
    } else if s.contains("os") || s.contains("syscall") || s.contains("gettime") {
        "os_error"
    } else {
        "unknown_error"
    }
}

/// Strictly map result text into a closed set of known category labels.
/// Never echoes raw string content, JSON bodies, or URL parameters.
fn sanitize_result_class(raw: &str) -> Option<String> {
    let s = raw.trim().to_ascii_lowercase();
    if s.is_empty() {
        return None;
    }
    let class = match s.as_str() {
        "ok" | "success" => "success",
        "error" | "err" => "error",
        "timeout" => "timeout",
        "rejected" => "rejected",
        "write_error" => "write_error",
        "network_error" | "connection_error" => "network_error",
        "rpc_accepted" => "rpc_accepted",
        "rpc_error" => "rpc_error",
        "dropped" => "dropped",
        _ => "other",
    };
    Some(class.to_string())
}

/// Validate that the requested output file is placed in an allowed, safe directory.
pub fn validate_output_path(
    path: &Path,
    custom_allowed: Option<&[PathBuf]>,
) -> Result<(), ObservationError> {
    // 1. Prohibit null characters or empty paths
    let path_str = path.to_str().ok_or(ObservationError::DisallowedPath)?;
    if path_str.is_empty() || path_str.contains('\0') {
        return Err(ObservationError::DisallowedPath);
    }

    // 2. Reject relative paths; must be an absolute path
    if !path.is_absolute() {
        return Err(ObservationError::DisallowedPath);
    }

    // 3. Reject any ParentDir ("..") components to prevent directory traversal
    for comp in path.components() {
        if comp == Component::ParentDir {
            return Err(ObservationError::DisallowedPath);
        }
    }

    // 4. Must have a parent directory
    let parent = path.parent().ok_or(ObservationError::DisallowedPath)?;
    if parent.as_os_str().is_empty() {
        return Err(ObservationError::DisallowedPath);
    }

    // 5. Parent directory must exist on disk
    if !parent.exists() {
        return Err(ObservationError::DisallowedPath);
    }

    // 6. Resolve parent directory's canonical physical path to defeat symlink escapes
    let canonical_parent = parent.canonicalize().map_err(ObservationError::Io)?;

    // 7. Check directory boundary against whitelist
    if let Some(allowed) = custom_allowed {
        if allowed.is_empty() {
            return Err(ObservationError::DisallowedPath);
        }
        let matched = allowed.iter().any(|prefix| {
            if let Ok(canonical_prefix) = prefix.canonicalize() {
                canonical_parent.starts_with(canonical_prefix)
            } else {
                canonical_parent.starts_with(prefix)
            }
        });
        if !matched {
            return Err(ObservationError::DisallowedPath);
        }
    } else {
        // Production default: strictly require /data
        let prod_root = Path::new("/data");
        let allowed = if prod_root.exists() {
            if let Ok(canonical_prod) = prod_root.canonicalize() {
                canonical_parent.starts_with(canonical_prod)
            } else {
                canonical_parent.starts_with(prod_root)
            }
        } else {
            false
        };
        if !allowed {
            return Err(ObservationError::DisallowedPath);
        }
    }

    // 8. Explicitly reject sensitive system directories
    let canonical_str = canonical_parent.to_string_lossy();
    if canonical_str.starts_with("/etc")
        || canonical_str.starts_with("/usr")
        || canonical_str.starts_with("/bin")
        || canonical_str.starts_with("/sbin")
        || canonical_str.starts_with("/root")
        || canonical_str.starts_with("/dev")
        || canonical_str.starts_with("/sys")
        || canonical_str.starts_with("/proc")
    {
        return Err(ObservationError::DisallowedPath);
    }

    // Canonicalization checks the path at validation time. A process able to change the
    // allowed parent directory between this check and OpenOptions::open may still race it.
    Ok(())
}
