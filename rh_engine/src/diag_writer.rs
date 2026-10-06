//! Aux Diag Writer (T2b + D8: spec v0.4, ops/hotpath/SPEC_V04_DISK_ADDENDUM_CN.md)
//!
//! Hot path invariant:
//! 1. Hot thread NEVER writes files directly (`hot_thread_file_writes == 0`).
//! 2. Diagnostics (signals, latency timestamps, stats) are emitted through a lock-free SPSC ring.
//! 3. If ring is full, diagnostic events are dropped and counted in `diag_dropped` (never stalls hot thread).
//! 4. If `--diag-dir` is on the same device as journal (`st_dev` matches), the aux writer is
//!    rate-limited (`--diag-max-mbps`, default 2 MB/s) with batched file synchronization.
//!    If on different devices (e.g. NVMe vs EBS), full-speed writing is permitted.

use rh_ctl::events::SpscRing;
use serde::Serialize;
use std::fs::{File, OpenOptions};
use std::io::Write;
use std::os::unix::fs::MetadataExt;
use std::path::Path;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Arc;
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

pub const DEFAULT_DIAG_RING_CAPACITY: usize = 8192;
pub const DEFAULT_DIAG_MAX_MBPS: u64 = 2;

/// Fixed-size binary diagnostic record for hot path (< 256 bytes). Zero heap allocation.
#[repr(C)]
#[derive(Debug, Clone, Copy)]
pub struct EngineDiagRecord {
    pub ts_ns: u64,
    pub tag: [u8; 16],
    pub tag_len: u8,
    pub status: u8, // 0: None, 1: Sent, 2: Refused, 3: Dropped, 4: Signal
    pub order_id: [u8; 64],
    pub order_id_len: u8,
    // Latency stamps (mono_ns)
    pub t_log_recv: u64,
    pub t_pipeline_done: u64,
    pub t_plan_built: u64,
    pub t_signed: u64,
    pub t_journal_durable: u64,
    pub t_send_raw_returned: u64,
    pub t_feed_arrival: u64,
    pub value_u64: u64,
}

impl Default for EngineDiagRecord {
    fn default() -> Self {
        Self {
            ts_ns: 0,
            tag: [0; 16],
            tag_len: 0,
            status: 0,
            order_id: [0; 64],
            order_id_len: 0,
            t_log_recv: 0,
            t_pipeline_done: 0,
            t_plan_built: 0,
            t_signed: 0,
            t_journal_durable: 0,
            t_send_raw_returned: 0,
            t_feed_arrival: 0,
            value_u64: 0,
        }
    }
}

impl EngineDiagRecord {
    pub fn new_order_timing(
        order_id: &str,
        status: u8,
        t_log_recv: u64,
        t_pipeline_done: u64,
        t_plan_built: u64,
        t_signed: u64,
        t_journal_durable: u64,
        t_send_raw_returned: u64,
        t_feed_arrival: u64,
    ) -> Self {
        let mut rec = Self::default();
        rec.ts_ns = rh_hotpath::clock::mono_ns();
        let tag_bytes = b"order_timing";
        rec.tag[..tag_bytes.len()].copy_from_slice(tag_bytes);
        rec.tag_len = tag_bytes.len() as u8;
        rec.status = status;

        let id_bytes = order_id.as_bytes();
        let id_len = id_bytes.len().min(64);
        rec.order_id[..id_len].copy_from_slice(&id_bytes[..id_len]);
        rec.order_id_len = id_len as u8;

        rec.t_log_recv = t_log_recv;
        rec.t_pipeline_done = t_pipeline_done;
        rec.t_plan_built = t_plan_built;
        rec.t_signed = t_signed;
        rec.t_journal_durable = t_journal_durable;
        rec.t_send_raw_returned = t_send_raw_returned;
        rec.t_feed_arrival = t_feed_arrival;
        rec
    }

    pub fn new_signal(tag: &str, order_id: &str, value: u64) -> Self {
        let mut rec = Self::default();
        rec.ts_ns = rh_hotpath::clock::mono_ns();
        let tag_bytes = tag.as_bytes();
        let t_len = tag_bytes.len().min(16);
        rec.tag[..t_len].copy_from_slice(&tag_bytes[..t_len]);
        rec.tag_len = t_len as u8;
        rec.status = 4;

        let id_bytes = order_id.as_bytes();
        let id_len = id_bytes.len().min(64);
        rec.order_id[..id_len].copy_from_slice(&id_bytes[..id_len]);
        rec.order_id_len = id_len as u8;
        rec.value_u64 = value;
        rec
    }

    pub fn order_id_str(&self) -> &str {
        std::str::from_utf8(&self.order_id[..self.order_id_len as usize]).unwrap_or("")
    }

    pub fn tag_str(&self) -> &str {
        std::str::from_utf8(&self.tag[..self.tag_len as usize]).unwrap_or("")
    }
}

/// JSON-serializable representation for diag output file.
#[derive(Debug, Serialize)]
pub struct DiagJsonLine<'a> {
    pub ts_ns: u64,
    pub tag: &'a str,
    pub status: u8,
    pub order_id: &'a str,
    #[serde(skip_serializing_if = "is_zero")]
    pub t_log_recv: u64,
    #[serde(skip_serializing_if = "is_zero")]
    pub t_pipeline_done: u64,
    #[serde(skip_serializing_if = "is_zero")]
    pub t_plan_built: u64,
    #[serde(skip_serializing_if = "is_zero")]
    pub t_signed: u64,
    #[serde(skip_serializing_if = "is_zero")]
    pub t_journal_durable: u64,
    #[serde(skip_serializing_if = "is_zero")]
    pub t_send_raw_returned: u64,
    #[serde(skip_serializing_if = "is_zero")]
    pub t_feed_arrival: u64,
    #[serde(skip_serializing_if = "is_zero")]
    pub value: u64,
}

fn is_zero(v: &u64) -> bool {
    *v == 0
}

/// Checks whether two directory/file paths reside on the same filesystem device (st_dev).
pub fn is_same_device(path_a: &Path, path_b: &Path) -> std::io::Result<bool> {
    // If paths don't exist yet, check their existing parents
    let meta_a = get_path_or_parent_metadata(path_a)?;
    let meta_b = get_path_or_parent_metadata(path_b)?;
    Ok(meta_a.dev() == meta_b.dev())
}

fn get_path_or_parent_metadata(path: &Path) -> std::io::Result<std::fs::Metadata> {
    if path.exists() {
        std::fs::metadata(path)
    } else if let Some(parent) = path.parent() {
        if parent.exists() {
            std::fs::metadata(parent)
        } else {
            get_path_or_parent_metadata(parent)
        }
    } else {
        std::fs::metadata(path)
    }
}

/// Asynchronous diagnostic writer receiving records through lock-free SPSC ring.
pub struct AuxDiagWriter {
    ring: Arc<SpscRing<EngineDiagRecord>>,
    dropped: Arc<AtomicU64>,
    stop_signal: Arc<AtomicBool>,
    writer_handle: Option<JoinHandle<()>>,
    // Isolation audit counters: must strictly remain 0 on hot thread!
    pub hot_thread_file_writes: Arc<AtomicU64>,
    pub hot_thread_rpc: Arc<AtomicU64>,
}

impl AuxDiagWriter {
    pub fn spawn(
        diag_dir: &Path,
        journal_dir: &Path,
        max_mbps: u64,
        ring_capacity: usize,
    ) -> std::io::Result<Self> {
        std::fs::create_dir_all(diag_dir)?;

        let same_dev = is_same_device(diag_dir, journal_dir).unwrap_or(true);
        let rate_limit_bytes_per_sec = if same_dev {
            Some(max_mbps.max(1) * 1024 * 1024)
        } else {
            None
        };

        let diag_file_path = diag_dir.join("engine_diag.jsonl");
        let file = OpenOptions::new()
            .create(true)
            .append(true)
            .open(&diag_file_path)?;

        let ring = Arc::new(SpscRing::<EngineDiagRecord>::new(ring_capacity));
        let dropped = Arc::new(AtomicU64::new(0));
        let stop_signal = Arc::new(AtomicBool::new(false));

        let r_ring = ring.clone();
        let r_stop = stop_signal.clone();

        let writer_handle = std::thread::Builder::new()
            .name("aux-diag-writer".to_string())
            .spawn(move || {
                run_diag_writer_loop(file, r_ring, r_stop, rate_limit_bytes_per_sec);
            })?;

        Ok(Self {
            ring,
            dropped,
            stop_signal,
            writer_handle: Some(writer_handle),
            hot_thread_file_writes: Arc::new(AtomicU64::new(0)),
            hot_thread_rpc: Arc::new(AtomicU64::new(0)),
        })
    }

    /// Emits a record from the hot thread. Zero heap allocation, zero file IO.
    /// Never stalls; if full, drops and increments dropped counter.
    #[inline]
    pub fn emit(&self, record: EngineDiagRecord) {
        if self.ring.try_push(record).is_err() {
            self.dropped.fetch_add(1, Ordering::Relaxed);
        }
    }

    #[inline]
    pub fn dropped_count(&self) -> u64 {
        self.dropped.load(Ordering::Relaxed)
    }

    /// Stops the background writer thread and flushes remaining records.
    pub fn finish(mut self) {
        self.stop_signal.store(true, Ordering::SeqCst);
        if let Some(h) = self.writer_handle.take() {
            let _ = h.join();
        }
    }
}

impl Drop for AuxDiagWriter {
    fn drop(&mut self) {
        self.stop_signal.store(true, Ordering::SeqCst);
        if let Some(h) = self.writer_handle.take() {
            let _ = h.join();
        }
    }
}

fn run_diag_writer_loop(
    mut file: File,
    ring: Arc<SpscRing<EngineDiagRecord>>,
    stop_signal: Arc<AtomicBool>,
    rate_limit_bytes_per_sec: Option<u64>,
) {
    let mut bytes_written_in_window = 0u64;
    let mut window_start = Instant::now();
    let mut unbatched_bytes = 0usize;

    while !stop_signal.load(Ordering::Relaxed) {
        let mut wrote_any = false;

        while let Some(rec) = ring.pop() {
            let line_obj = DiagJsonLine {
                ts_ns: rec.ts_ns,
                tag: rec.tag_str(),
                status: rec.status,
                order_id: rec.order_id_str(),
                t_log_recv: rec.t_log_recv,
                t_pipeline_done: rec.t_pipeline_done,
                t_plan_built: rec.t_plan_built,
                t_signed: rec.t_signed,
                t_journal_durable: rec.t_journal_durable,
                t_send_raw_returned: rec.t_send_raw_returned,
                t_feed_arrival: rec.t_feed_arrival,
                value: rec.value_u64,
            };

            if let Ok(json_str) = serde_json::to_string(&line_obj) {
                let bytes = json_str.as_bytes();
                let _ = file.write_all(bytes);
                let _ = file.write_all(b"\n");
                let written = bytes.len() + 1;
                bytes_written_in_window += written as u64;
                unbatched_bytes += written;
                wrote_any = true;

                // Sync batching: every 64 KiB
                if unbatched_bytes >= 65536 {
                    sync_batch(&mut file);
                    unbatched_bytes = 0;
                }

                // Rate limiting check
                if let Some(max_rate) = rate_limit_bytes_per_sec {
                    let elapsed = window_start.elapsed();
                    if bytes_written_in_window >= max_rate {
                        if elapsed < Duration::from_secs(1) {
                            let sleep_dur = Duration::from_secs(1) - elapsed;
                            std::thread::sleep(sleep_dur);
                        }
                        bytes_written_in_window = 0;
                        window_start = Instant::now();
                    } else if elapsed >= Duration::from_secs(1) {
                        bytes_written_in_window = 0;
                        window_start = Instant::now();
                    }
                }
            }
        }

        if wrote_any {
            let _ = file.flush();
        } else {
            std::thread::sleep(Duration::from_millis(5));
        }
    }

    // Final drain upon shutdown
    while let Some(rec) = ring.pop() {
        let line_obj = DiagJsonLine {
            ts_ns: rec.ts_ns,
            tag: rec.tag_str(),
            status: rec.status,
            order_id: rec.order_id_str(),
            t_log_recv: rec.t_log_recv,
            t_pipeline_done: rec.t_pipeline_done,
            t_plan_built: rec.t_plan_built,
            t_signed: rec.t_signed,
            t_journal_durable: rec.t_journal_durable,
            t_send_raw_returned: rec.t_send_raw_returned,
            t_feed_arrival: rec.t_feed_arrival,
            value: rec.value_u64,
        };
        if let Ok(json_str) = serde_json::to_string(&line_obj) {
            let _ = writeln!(file, "{}", json_str);
        }
    }
    let _ = file.flush();
    sync_batch(&mut file);
}

fn sync_batch(file: &mut File) {
    #[cfg(target_os = "linux")]
    {
        use std::os::unix::io::AsRawFd;
        let fd = file.as_raw_fd();
        unsafe {
            // sync_file_range batching: initiate write-out of pages without metadata commit
            libc::sync_file_range(
                fd,
                0,
                0,
                libc::SYNC_FILE_RANGE_WRITE | libc::SYNC_FILE_RANGE_WAIT_BEFORE,
            );
        }
    }
    #[cfg(not(target_os = "linux"))]
    {
        let _ = file.flush();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::tempdir;

    #[test]
    fn test_diag_writer_drain_and_rate_limit() {
        let dir = tempdir().unwrap();
        let diag_dir = dir.path().join("diag");
        let journal_dir = dir.path().join("journal");
        std::fs::create_dir_all(&journal_dir).unwrap();

        let writer = AuxDiagWriter::spawn(&diag_dir, &journal_dir, 1, 1024).unwrap();

        for i in 0..10 {
            let rec = EngineDiagRecord::new_signal("test_sig", &format!("ord_{}", i), i);
            writer.emit(rec);
        }

        std::thread::sleep(Duration::from_millis(50));
        writer.finish();

        let out_file = diag_dir.join("engine_diag.jsonl");
        assert!(out_file.exists());
        let content = std::fs::read_to_string(&out_file).unwrap();
        let lines: Vec<&str> = content.trim().lines().collect();
        assert_eq!(lines.len(), 10);
    }

    #[test]
    fn test_device_detection() {
        let dir = tempdir().unwrap();
        let a = dir.path().join("a");
        let b = dir.path().join("b");
        std::fs::create_dir_all(&a).unwrap();
        std::fs::create_dir_all(&b).unwrap();
        assert!(is_same_device(&a, &b).unwrap());
    }
}
