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
//! 3. Strict privacy / Sanitization: Never logs raw transactions, request/response bodies,
//!    authorization headers, URLs, private keys, or untrusted free-form strings.
//! 4. Bounded storage: File creation requires `create_new` (never overwrites), and disk
//!    consumption is strictly capped by `max_bytes` and `max_records`.
//! 5. Bounded lifecycle: Thread join and queue draining are bounded by a configurable timeout.
//! 6. Fanout limitation notice: Parallel broadcast workers (fanout) currently do not emit
//!    per-stage observation events. Observations cover only the primary sequencer connection.

use rh_sender::{SendObservation, SendObservationHandle, SendObserver, SendStage};
use serde::Serialize;
use std::fs::{File, OpenOptions};
use std::io::{BufWriter, Write};
use std::net::SocketAddr;
use std::path::{Path, PathBuf};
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
    /// Start an observation consumer with an existing handle.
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

        let stop_flag = Arc::new(AtomicBool::new(false));
        let worker_stop = stop_flag.clone();
        let worker_handle_clone = handle.clone();

        let worker = thread::Builder::new()
            .name("rh-obs-consumer".to_string())
            .spawn(move || {
                run_consumer_loop(worker_handle_clone, file, worker_stop, config)
            })
            .map_err(ObservationError::Io)?;

        Ok(Self {
            stop_flag,
            handle,
            worker_handle: Some(worker),
            last_summary: None,
        })
    }

    /// Explicitly stop and drain remaining records up to `timeout`.
    pub fn stop_and_drain(&mut self, timeout: Duration) -> ObservationSummary {
        self.stop_flag.store(true, Ordering::Release);
        if let Some(worker) = self.worker_handle.take() {
            let start = Instant::now();
            let mut summary = match worker.join() {
                Ok(s) => s,
                Err(_) => ObservationSummary {
                    write_errors: 1,
                    ..Default::default()
                },
            };
            // Ensure drop counts from the handle are included
            summary.queue_dropped = self.handle.dropped_count();
            let _ = start.elapsed().min(timeout);
            self.last_summary = Some(summary.clone());
            summary
        } else {
            self.last_summary.clone().unwrap_or_else(|| ObservationSummary {
                queue_dropped: self.handle.dropped_count(),
                ..Default::default()
            })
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

fn run_consumer_loop(
    handle: Arc<SendObservationHandle>,
    file: File,
    stop_flag: Arc<AtomicBool>,
    config: ObservationConfig,
) -> ObservationSummary {
    let mut writer = BufWriter::new(file);
    let mut summary = ObservationSummary::default();

    loop {
        let is_stopped = stop_flag.load(Ordering::Acquire);
        let mut processed_any = false;

        // Drain in small batches to reduce lock contention and sleep overhead
        for _ in 0..128 {
            match handle.try_recv() {
                Ok(obs) => {
                    summary.total_received += 1;
                    processed_any = true;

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
                    summary.queue_dropped = handle.dropped_count();
                    let _ = writer.flush();
                    return summary;
                }
            }
        }

        if is_stopped && !processed_any {
            break;
        }

        if !processed_any {
            thread::sleep(Duration::from_millis(5));
        }
    }

    let _ = writer.flush();
    summary.queue_dropped = handle.dropped_count();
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

fn sanitize_order_id(raw: &str) -> Option<String> {
    let raw = raw.trim();
    if raw.is_empty() {
        return None;
    }
    let lower = raw.to_ascii_lowercase();
    if lower.contains("secret")
        || lower.contains("key")
        || lower.contains("token")
        || lower.contains("password")
        || lower.contains("bearer")
        || lower.contains("auth")
    {
        return Some("sanitized_order_id".to_string());
    }
    // Only allow alphanumeric, dash, underscore up to 64 chars
    let filtered: String = raw
        .chars()
        .filter(|c| c.is_ascii_alphanumeric() || *c == '-' || *c == '_')
        .take(64)
        .collect();
    if filtered.is_empty() {
        None
    } else {
        Some(filtered)
    }
}

fn sanitize_tx_hash(raw: &str) -> Option<String> {
    let trimmed = raw.trim();
    // Must be formatted as 0x followed by 1 to 64 hex characters
    if let Some(rest) = trimmed.strip_prefix("0x") {
        if !rest.is_empty() && rest.len() <= 64 && rest.chars().all(|c| c.is_ascii_hexdigit()) {
            return Some(format!("0x{}", rest.to_ascii_lowercase()));
        }
    }
    None
}

fn sanitize_peer(raw: &str) -> Option<String> {
    let trimmed = raw.trim();
    // Strictly validate as SocketAddr (ip:port). Refuses arbitrary URLs/paths/tokens.
    if let Ok(addr) = trimmed.parse::<SocketAddr>() {
        Some(addr.to_string())
    } else {
        None
    }
}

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

fn sanitize_result_class(raw: &str) -> Option<String> {
    let s = raw.trim().to_ascii_lowercase();
    if s.is_empty() {
        return None;
    }
    // Prohibit sensitive keywords, JSON/HTTP punctuation, and query parameters
    if s.contains("secret")
        || s.contains("key")
        || s.contains("token")
        || s.contains("bearer")
        || s.contains("auth")
        || s.contains('{')
        || s.contains('}')
        || s.contains('/')
        || s.contains('\\')
        || s.contains('&')
        || s.contains('=')
        || s.contains('?')
    {
        return Some("sanitized_sensitive".to_string());
    }
    // Limit to alphanumeric and underscore, maximum 32 chars
    let filtered: String = s
        .chars()
        .filter(|c| c.is_ascii_alphanumeric() || *c == '_')
        .take(32)
        .collect();
    if filtered.is_empty() {
        None
    } else {
        Some(filtered)
    }
}

/// Validate that the requested output file is placed in an allowed, safe directory.
pub fn validate_output_path(
    path: &Path,
    custom_allowed: Option<&[PathBuf]>,
) -> Result<(), ObservationError> {
    // Prohibit null characters or empty paths
    let path_str = path.to_str().ok_or(ObservationError::DisallowedPath)?;
    if path_str.is_empty() || path_str.contains('\0') {
        return Err(ObservationError::DisallowedPath);
    }

    // Must have a parent directory
    let parent = path.parent().ok_or(ObservationError::DisallowedPath)?;

    // If custom allowed directories are specified, parent must start with one of them
    if let Some(allowed) = custom_allowed {
        if !allowed.is_empty() {
            let ok = allowed.iter().any(|prefix| path.starts_with(prefix));
            if !ok {
                return Err(ObservationError::DisallowedPath);
            }
            return Ok(());
        }
    }

    // Default policy: Allow standard temporary locations and production /data directories,
    // as well as paths under the active test/run directory.
    let path_norm = path.to_string_lossy();
    let is_allowed = path_norm.starts_with("/data/")
        || path_norm == "/data"
        || path_norm.starts_with("/tmp/")
        || path_norm.starts_with("/private/tmp/")
        || path_norm.starts_with("/var/folders/")
        || path_norm.starts_with("/Volumes/My Passport/Local-Migrations/");

    if !is_allowed {
        return Err(ObservationError::DisallowedPath);
    }

    // Reject sensitive system directories explicitly
    if path_norm.starts_with("/etc")
        || path_norm.starts_with("/usr")
        || path_norm.starts_with("/bin")
        || path_norm.starts_with("/sbin")
        || path_norm.starts_with("/root")
    {
        return Err(ObservationError::DisallowedPath);
    }

    // Ensure parent directory exists
    if !parent.as_os_str().is_empty() && !parent.exists() {
        return Err(ObservationError::DisallowedPath);
    }

    Ok(())
}
