//! Aux Diag Writer (T2b + D8: spec v0.4, ops/hotpath/SPEC_V04_DISK_ADDENDUM_CN.md)
//!
//! Invariants:
//! 1. The hot thread NEVER writes files (`hot_thread_file_writes == 0`) and never blocks: `emit` is a
//!    bounded lock-free push; when full the record is dropped and counted (`diag_dropped`).
//! 2. The ring is a bounded MPMC queue (`crossbeam_queue::ArrayQueue`): safe for any number of
//!    producer threads, no `unsafe impl` in this module (B1 lesson: an SPSC ring behind `&self` + `Sync`
//!    is a data race as soon as a second producer exists).
//! 3. D8 placement: if `--diag-dir` shares a device (`st_dev`) with the journal dir the aux writer is
//!    rate-limited (`--diag-max-mbps`, default 2) with `sync_file_range` batching; on a different device
//!    (production: diag on NVMe instance store, journal on EBS) it runs unthrottled.
//! 4. ONLY diagnostics are written here (`engine_diag*.jsonl`; `metrics.json` by the runner).
//!    FUNDS events / intent journal / state are never derived from `--diag-dir`
//!    (see [`assert_funds_paths_outside_diag`]).
//! 5. Rotation: when the active file passes `rotate_bytes` / `rotate_secs` it is closed (renamed to
//!    `engine_diag.NNNNNN.jsonl`) and, if `--diag-archive-dir` (EBS) is set, copied there by THIS aux
//!    thread under the same `--diag-max-mbps` budget.

use crossbeam_queue::ArrayQueue;
use serde::Serialize;
use std::collections::VecDeque;
use std::fs::{File, OpenOptions};
use std::io::{Read, Write};
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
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
    // Plan refusal observation fields (< 256 bytes total)
    pub has_plan_obs: u8,
    pub reject_code_id: u8,
    pub missing_reason_id: u8,
    pub has_min_profit: u8,
    pub has_expected_net: u8,
    pub has_gas_cost: u8,
    pub has_excess_bps: u8,
    pub _pad: u8,
    pub expected_net_usd: f64,
    pub gas_cost_usd: f64,
    pub excess_bps: f64,
    pub min_profit_raw: u128,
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
            has_plan_obs: 0,
            reject_code_id: 0,
            missing_reason_id: 0,
            has_min_profit: 0,
            has_expected_net: 0,
            has_gas_cost: 0,
            has_excess_bps: 0,
            _pad: 0,
            expected_net_usd: 0.0,
            gas_cost_usd: 0.0,
            excess_bps: 0.0,
            min_profit_raw: 0,
        }
    }
}

pub fn plan_reject_code_to_id(code: &rh_plan::PlanRejectCode) -> u8 {
    match code {
        rh_plan::PlanRejectCode::PlanNoArbPlan => 1,
        rh_plan::PlanRejectCode::PlanBadInput => 2,
        rh_plan::PlanRejectCode::PlanL2BlockImplausible => 3,
        rh_plan::PlanRejectCode::PlanNotTwoLegLoop => 4,
        rh_plan::PlanRejectCode::PlanTokenNotWhitelisted => 5,
        rh_plan::PlanRejectCode::PlanBadAmount => 6,
        rh_plan::PlanRejectCode::PlanAmountExceedsCap => 7,
        rh_plan::PlanRejectCode::PlanPoolTypeHookedV4 => 8,
        rh_plan::PlanRejectCode::PlanPoolTypeHookedV4DynamicFee => 9,
        rh_plan::PlanRejectCode::PlanPoolHookDenied => 10,
        rh_plan::PlanRejectCode::PlanPoolTypeAlgebra => 11,
        rh_plan::PlanRejectCode::PlanPoolTypeUnknown => 12,
        rh_plan::PlanRejectCode::PlanMinProfitUnreachable => 13,
        rh_plan::PlanRejectCode::PlanBuildError => 14,
        rh_plan::PlanRejectCode::PlanSelfCheckFailed => 15,
        rh_plan::PlanRejectCode::V2GuardUnavailable => 16,
        rh_plan::PlanRejectCode::GuardResidualNonpositive => 17,
        rh_plan::PlanRejectCode::MinEffectiveExcess => 18,
        rh_plan::PlanRejectCode::PlanTaxUnknown => 19,
        rh_plan::PlanRejectCode::PlanTaxNonzero => 20,
        rh_plan::PlanRejectCode::PlanTaxStale => 21,
    }
}

pub fn plan_reject_id_to_str(id: u8) -> Option<&'static str> {
    match id {
        1 => Some(rh_plan::PlanRejectCode::PlanNoArbPlan.as_str()),
        2 => Some(rh_plan::PlanRejectCode::PlanBadInput.as_str()),
        3 => Some(rh_plan::PlanRejectCode::PlanL2BlockImplausible.as_str()),
        4 => Some(rh_plan::PlanRejectCode::PlanNotTwoLegLoop.as_str()),
        5 => Some(rh_plan::PlanRejectCode::PlanTokenNotWhitelisted.as_str()),
        6 => Some(rh_plan::PlanRejectCode::PlanBadAmount.as_str()),
        7 => Some(rh_plan::PlanRejectCode::PlanAmountExceedsCap.as_str()),
        8 => Some(rh_plan::PlanRejectCode::PlanPoolTypeHookedV4.as_str()),
        9 => Some(rh_plan::PlanRejectCode::PlanPoolTypeHookedV4DynamicFee.as_str()),
        10 => Some(rh_plan::PlanRejectCode::PlanPoolHookDenied.as_str()),
        11 => Some(rh_plan::PlanRejectCode::PlanPoolTypeAlgebra.as_str()),
        12 => Some(rh_plan::PlanRejectCode::PlanPoolTypeUnknown.as_str()),
        13 => Some(rh_plan::PlanRejectCode::PlanMinProfitUnreachable.as_str()),
        14 => Some(rh_plan::PlanRejectCode::PlanBuildError.as_str()),
        15 => Some(rh_plan::PlanRejectCode::PlanSelfCheckFailed.as_str()),
        16 => Some(rh_plan::PlanRejectCode::V2GuardUnavailable.as_str()),
        17 => Some(rh_plan::PlanRejectCode::GuardResidualNonpositive.as_str()),
        18 => Some(rh_plan::PlanRejectCode::MinEffectiveExcess.as_str()),
        19 => Some(rh_plan::PlanRejectCode::PlanTaxUnknown.as_str()),
        20 => Some(rh_plan::PlanRejectCode::PlanTaxNonzero.as_str()),
        21 => Some(rh_plan::PlanRejectCode::PlanTaxStale.as_str()),
        _ => None,
    }
}

pub fn missing_reason_id_to_str(id: u8) -> Option<&'static str> {
    match id {
        1 => Some("missing_arb_plan_or_inputs"),
        2 => Some("token_quote_not_whitelisted_or_unknown"),
        3 => Some("math_computation_failed"),
        4 => Some("order_estimate_fields_missing"),
        5 => Some("partial_data_early_rejection"),
        _ => None,
    }
}

#[allow(clippy::too_many_arguments, clippy::field_reassign_with_default)]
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

    #[allow(clippy::too_many_arguments)]
    pub fn new_plan_refusal(
        tag: &str,
        order_id: &str,
        reject_code_id: u8,
        expected_net_usd: Option<f64>,
        min_profit_raw: Option<u128>,
        gas_cost_usd: Option<f64>,
        excess_bps: Option<f64>,
        missing_reason_id: u8,
    ) -> Self {
        let mut rec = Self::new_signal(tag, order_id, 1);
        rec.has_plan_obs = 1;
        rec.reject_code_id = reject_code_id;
        if let Some(net) = expected_net_usd {
            rec.has_expected_net = 1;
            rec.expected_net_usd = net;
        }
        if let Some(mp) = min_profit_raw {
            rec.has_min_profit = 1;
            rec.min_profit_raw = mp;
        }
        if let Some(gc) = gas_cost_usd {
            rec.has_gas_cost = 1;
            rec.gas_cost_usd = gc;
        }
        if let Some(eb) = excess_bps {
            rec.has_excess_bps = 1;
            rec.excess_bps = eb;
        }
        rec.missing_reason_id = missing_reason_id;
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
    #[serde(skip_serializing_if = "Option::is_none")]
    pub plan_reject_code: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub expected_net_usd: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub min_profit_floor_quote_units: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub gas_cost_usd: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub excess_bps: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub refusal_data_missing_reason: Option<&'a str>,
}


/// The ONLY place the diag writer touches the file. If it is ever reached from a thread flagged as the hot
/// path (`rh_ctl::events::set_hot_path_thread(true)`), `hot_thread_file_writes` is incremented, so the
/// counter is a real instrument and not a constant.
fn diag_file_write(file: &mut File, bytes: &[u8], hot_thread_file_writes: &AtomicU64) {
    if rh_ctl::events::is_hot_path_thread() {
        hot_thread_file_writes.fetch_add(1, Ordering::SeqCst);
    }
    let _ = file.write_all(bytes);
}

fn is_zero(v: &u64) -> bool {
    *v == 0
}

/// Device-id probe type. Production = `st_dev` of the path (or of its nearest existing parent).
pub type DevFn = fn(&Path) -> std::io::Result<u64>;

pub fn real_dev_id(path: &Path) -> std::io::Result<u64> {
    Ok(get_path_or_parent_metadata(path)?.dev())
}

/// Checks whether two directory/file paths reside on the same filesystem device (st_dev).
pub fn is_same_device(path_a: &Path, path_b: &Path) -> std::io::Result<bool> {
    Ok(real_dev_id(path_a)? == real_dev_id(path_b)?)
}

fn get_path_or_parent_metadata(path: &Path) -> std::io::Result<std::fs::Metadata> {
    if path.exists() {
        std::fs::metadata(path)
    } else if let Some(parent) = path.parent() {
        if parent.as_os_str().is_empty() {
            std::fs::metadata(".")
        } else {
            get_path_or_parent_metadata(parent)
        }
    } else {
        std::fs::metadata(path)
    }
}

/// Result of the D8 placement decision (also the startup log line).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DiagPlacement {
    pub diag_dir: PathBuf,
    pub journal_dir: PathBuf,
    pub diag_dev: u64,
    pub journal_dev: u64,
    pub same_device: bool,
    pub max_mbps: u64,
}

impl DiagPlacement {
    pub fn rate_limited(&self) -> bool {
        self.same_device
    }

    /// The single startup log line required by D8. Built from the measured values.
    pub fn log_line(&self) -> String {
        let rule = if self.same_device {
            format!(
                "SAME_DEVICE -> diag writer rate-limited to {} MB/s with sync_file_range batching",
                self.max_mbps.max(1)
            )
        } else {
            "DIFFERENT_DEVICE -> diag writer unthrottled".to_string()
        };
        format!(
            "[diag-placement] diag_dir={} st_dev={} journal_dir={} st_dev={} rule={}",
            self.diag_dir.display(),
            self.diag_dev,
            self.journal_dir.display(),
            self.journal_dev,
            rule
        )
    }
}

pub fn decide_placement(
    diag_dir: &Path,
    journal_dir: &Path,
    max_mbps: u64,
    dev_fn: DevFn,
) -> DiagPlacement {
    // A failing stat fails SAFE: treat unknown as the same device (=> rate limited).
    let d = dev_fn(diag_dir);
    let j = dev_fn(journal_dir);
    let (diag_dev, journal_dev, same) = match (d, j) {
        (Ok(a), Ok(b)) => (a, b, a == b),
        (a, b) => (a.unwrap_or(u64::MAX), b.unwrap_or(u64::MAX), true),
    };
    DiagPlacement {
        diag_dir: diag_dir.to_path_buf(),
        journal_dir: journal_dir.to_path_buf(),
        diag_dev,
        journal_dev,
        same_device: same,
        max_mbps,
    }
}

/// Fail-closed guard: FUNDS event log, intent journal and state files must never live under `--diag-dir`
/// (diag may be on volatile NVMe). Compares lexically after absolutizing against the cwd.
pub fn assert_funds_paths_outside_diag(
    diag_dir: &Path,
    funds_paths: &[&Path],
) -> Result<(), String> {
    // Lexical normalisation PLUS symlink resolution: canonicalise the deepest existing ancestor and re-append the
    // not-yet-existing remainder (the FUNDS files usually do not exist yet at startup).
    let norm = |p: &Path| -> PathBuf {
        let abs = if p.is_absolute() {
            p.to_path_buf()
        } else {
            std::env::current_dir().unwrap_or_default().join(p)
        };
        let mut lex = PathBuf::new();
        for c in abs.components() {
            match c {
                std::path::Component::ParentDir => {
                    lex.pop();
                }
                std::path::Component::CurDir => {}
                other => lex.push(other.as_os_str()),
            }
        }
        let mut tail: Vec<std::ffi::OsString> = Vec::new();
        let mut cur = lex.clone();
        loop {
            if let Ok(real) = std::fs::canonicalize(&cur) {
                let mut out = real;
                for t in tail.iter().rev() {
                    out.push(t);
                }
                return out;
            }
            match (cur.file_name().map(|f| f.to_owned()), cur.parent().map(|q| q.to_path_buf())) {
                (Some(f), Some(parent)) => {
                    tail.push(f);
                    cur = parent;
                }
                _ => return lex,
            }
        }
    };
    let d = norm(diag_dir);
    for p in funds_paths {
        let n = norm(p);
        if n.starts_with(&d) {
            return Err(format!(
                "FUNDS/journal path {} is under --diag-dir {}: FUNDS events must stay on the journal (EBS) side",
                n.display(),
                d.display()
            ));
        }
    }
    Ok(())
}

/// Copies one chunk of `job` (src -> dst part file). `Ok(0)` is a genuine EOF; any read or write error is `Err`.
fn copy_chunk(job: &mut CopyJob) -> std::io::Result<usize> {
    let mut buf = vec![0u8; COPY_CHUNK];
    let n = job
        .src_file
        .as_mut()
        .ok_or_else(|| std::io::Error::other("copy job has no source file"))?
        .read(&mut buf)?;
    if n > 0 {
        let dst = job
            .dst_file
            .as_mut()
            .ok_or_else(|| std::io::Error::other("copy job has no destination file"))?;
        dst.write_all(&buf[..n])?;
        let _ = rh_hotpath::diskio::sync_file_range_write(dst);
        job.copied += n as u64;
    }
    Ok(n)
}

/// Token bucket shared by writes and archive copies (budget = `--diag-max-mbps`).
struct Limiter {
    rate: f64,
    tokens: f64,
    last: Instant,
}

impl Limiter {
    fn new(bytes_per_sec: u64) -> Self {
        Self {
            rate: bytes_per_sec as f64,
            tokens: bytes_per_sec as f64,
            last: Instant::now(),
        }
    }
    fn refill(&mut self) {
        let now = Instant::now();
        self.tokens =
            (self.tokens + now.duration_since(self.last).as_secs_f64() * self.rate).min(self.rate);
        self.last = now;
    }
    /// Non-blocking: true if `n` bytes of budget were available (and are now consumed).
    fn try_take(&mut self, n: usize) -> bool {
        self.refill();
        if self.tokens >= n as f64 {
            self.tokens -= n as f64;
            true
        } else {
            false
        }
    }
    /// Blocking (aux thread only): consume `n`, sleeping until the budget allows (debt model).
    fn take_blocking(&mut self, n: usize, stop: &AtomicBool) {
        self.refill();
        self.tokens -= n as f64;
        if self.tokens < 0.0 {
            let wait = Duration::from_secs_f64((-self.tokens / self.rate).min(1.0));
            let t0 = Instant::now();
            while t0.elapsed() < wait && !stop.load(Ordering::Relaxed) {
                std::thread::sleep(Duration::from_millis(2));
            }
        }
    }
}

pub struct DiagWriterConfig {
    pub diag_dir: PathBuf,
    pub journal_dir: PathBuf,
    pub archive_dir: Option<PathBuf>,
    pub max_mbps: u64,
    pub ring_capacity: usize,
    pub rotate_bytes: u64,
    pub rotate_secs: u64,
    dev_fn: DevFn,
}

impl DiagWriterConfig {
    pub fn new(diag_dir: &Path, journal_dir: &Path, max_mbps: u64, ring_capacity: usize) -> Self {
        Self {
            diag_dir: diag_dir.to_path_buf(),
            journal_dir: journal_dir.to_path_buf(),
            archive_dir: None,
            max_mbps,
            ring_capacity,
            rotate_bytes: 64 * 1024 * 1024,
            rotate_secs: 3600,
            dev_fn: real_dev_id,
        }
    }
    pub fn archive_dir(mut self, d: Option<PathBuf>) -> Self {
        self.archive_dir = d;
        self
    }
    pub fn rotation(mut self, bytes: u64, secs: u64) -> Self {
        self.rotate_bytes = bytes.max(1);
        self.rotate_secs = secs.max(1);
        self
    }
    /// Test-only injection of the device-id function (simulates same / different devices).
    #[cfg(any(test, feature = "test-mock"))]
    pub fn with_dev_fn(mut self, f: DevFn) -> Self {
        self.dev_fn = f;
        self
    }
}

#[derive(Debug, Clone, Default)]
pub struct DiagStats {
    pub delivered: u64,
    pub dropped: u64,
    pub rotations: u64,
    pub archived_segments: u64,
    pub archived_bytes: u64,
    pub archive_pending: u64,
    /// Archive jobs abandoned because a read / write / open failed (the segment stays in the diag dir).
    pub archive_failed: u64,
}

#[derive(Default)]
struct SharedCounters {
    delivered: AtomicU64,
    rotations: AtomicU64,
    archived_segments: AtomicU64,
    archived_bytes: AtomicU64,
    archive_pending: AtomicU64,
    archive_failed: AtomicU64,
    sender_http_dropped: AtomicU64,
}

/// Asynchronous diagnostic writer receiving records through a bounded MPMC ring.
enum DiagEvent {
    Engine(EngineDiagRecord),
    Sender(rh_sender::observation::HttpResponseObservation),
}

pub struct AuxDiagWriter {
    ring: Arc<ArrayQueue<DiagEvent>>,
    dropped: Arc<AtomicU64>,
    counters: Arc<SharedCounters>,
    stop_signal: Arc<AtomicBool>,
    writer_handle: Option<JoinHandle<()>>,
    placement: DiagPlacement,
    // Isolation audit counters: must strictly remain 0 on hot thread!
    pub hot_thread_file_writes: Arc<AtomicU64>,
}

impl AuxDiagWriter {
    pub fn spawn(
        diag_dir: &Path,
        journal_dir: &Path,
        max_mbps: u64,
        ring_capacity: usize,
    ) -> std::io::Result<Self> {
        Self::spawn_with(DiagWriterConfig::new(
            diag_dir,
            journal_dir,
            max_mbps,
            ring_capacity,
        ))
    }

    pub fn spawn_with(cfg: DiagWriterConfig) -> std::io::Result<Self> {
        std::fs::create_dir_all(&cfg.diag_dir)?;
        if let Some(a) = &cfg.archive_dir {
            std::fs::create_dir_all(a)?;
        }
        let placement = decide_placement(&cfg.diag_dir, &cfg.journal_dir, cfg.max_mbps, cfg.dev_fn);

        let ring = Arc::new(ArrayQueue::<DiagEvent>::new(cfg.ring_capacity.max(2)));
        let dropped = Arc::new(AtomicU64::new(0));
        let counters = Arc::new(SharedCounters::default());
        let stop_signal = Arc::new(AtomicBool::new(false));
        let hot_thread_file_writes = Arc::new(AtomicU64::new(0));

        let st = WriterState::open(
            &cfg,
            placement.rate_limited(),
            ring.clone(),
            stop_signal.clone(),
            counters.clone(),
            hot_thread_file_writes.clone(),
        )?;

        let writer_handle = std::thread::Builder::new()
            .name("aux-diag-writer".to_string())
            .spawn(move || st.run())?;

        Ok(Self {
            ring,
            dropped,
            counters,
            stop_signal,
            writer_handle: Some(writer_handle),
            placement,
            hot_thread_file_writes,
        })
    }

    pub fn placement(&self) -> &DiagPlacement {
        &self.placement
    }

    /// True when the writer is rate-limited (diag-dir shares a device with the journal dir).
    pub fn is_rate_limited(&self) -> bool {
        self.placement.rate_limited()
    }

    /// Emits a record from any thread. Zero file IO, never blocks; if the ring is full the record is
    /// dropped and counted.
    #[inline]
    pub fn emit(&self, record: EngineDiagRecord) {
        if self.ring.push(DiagEvent::Engine(record)).is_err() {
            self.dropped.fetch_add(1, Ordering::Relaxed);
        }
    }

    #[inline]
    pub fn dropped_count(&self) -> u64 {
        self.dropped.load(Ordering::Relaxed)
    }

    pub fn sender_http_dropped_count(&self) -> u64 {
        self.counters.sender_http_dropped.load(Ordering::Relaxed)
    }

    pub fn stats(&self) -> DiagStats {
        DiagStats {
            delivered: self.counters.delivered.load(Ordering::SeqCst),
            dropped: self.dropped.load(Ordering::SeqCst),
            rotations: self.counters.rotations.load(Ordering::SeqCst),
            archived_segments: self.counters.archived_segments.load(Ordering::SeqCst),
            archived_bytes: self.counters.archived_bytes.load(Ordering::SeqCst),
            archive_pending: self.counters.archive_pending.load(Ordering::SeqCst),
            archive_failed: self.counters.archive_failed.load(Ordering::SeqCst),
        }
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

fn format_diag_line(rec: &EngineDiagRecord, out: &mut Vec<u8>) {
    let (
        plan_reject_code,
        expected_net_usd,
        min_profit_floor_quote_units,
        gas_cost_usd,
        excess_bps,
        refusal_data_missing_reason,
    ) = if rec.has_plan_obs != 0 {
        let code = plan_reject_id_to_str(rec.reject_code_id);
        let net = if rec.has_expected_net != 0 {
            Some(rec.expected_net_usd)
        } else {
            None
        };
        let mp = if rec.has_min_profit != 0 {
            Some(rec.min_profit_raw.to_string())
        } else {
            None
        };
        let gc = if rec.has_gas_cost != 0 {
            Some(rec.gas_cost_usd)
        } else {
            None
        };
        let eb = if rec.has_excess_bps != 0 {
            Some(rec.excess_bps)
        } else {
            None
        };
        let mr = missing_reason_id_to_str(rec.missing_reason_id);
        (code, net, mp, gc, eb, mr)
    } else {
        (None, None, None, None, None, None)
    };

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
        plan_reject_code,
        expected_net_usd,
        min_profit_floor_quote_units,
        gas_cost_usd,
        excess_bps,
        refusal_data_missing_reason,
    };
    if serde_json::to_writer(&mut *out, &line_obj).is_ok() {
        out.push(b'\n');
    }
}

const BATCH_BYTES: usize = 64 * 1024;
const COPY_CHUNK: usize = 64 * 1024;
const ACTIVE_NAME: &str = "engine_diag.jsonl";

struct CopyJob {
    src: PathBuf,
    dst_part: PathBuf,
    dst: PathBuf,
    src_file: Option<File>,
    dst_file: Option<File>,
    copied: u64,
}

struct WriterState {
    diag_dir: PathBuf,
    archive_dir: Option<PathBuf>,
    file: File,
    cur_bytes: u64,
    opened_at: Instant,
    seq: u64,
    rotate_bytes: u64,
    rotate_secs: u64,
    limited: bool,
    limiter: Limiter,
    ring: Arc<ArrayQueue<DiagEvent>>,
    stop: Arc<AtomicBool>,
    counters: Arc<SharedCounters>,
    hot_writes: Arc<AtomicU64>,
    jobs: VecDeque<CopyJob>,
}

impl WriterState {
    fn open(
        cfg: &DiagWriterConfig,
        limited: bool,
        ring: Arc<ArrayQueue<DiagEvent>>,
        stop: Arc<AtomicBool>,
        counters: Arc<SharedCounters>,
        hot_writes: Arc<AtomicU64>,
    ) -> std::io::Result<Self> {
        let path = cfg.diag_dir.join(ACTIVE_NAME);
        let file = OpenOptions::new().create(true).append(true).open(&path)?;
        let cur_bytes = file.metadata().map(|m| m.len()).unwrap_or(0);
        let mut seq = 0u64;
        if let Ok(rd) = std::fs::read_dir(&cfg.diag_dir) {
            for e in rd.flatten() {
                let n = e.file_name().to_string_lossy().to_string();
                if let Some(mid) = n
                    .strip_prefix("engine_diag.")
                    .and_then(|s| s.strip_suffix(".jsonl"))
                {
                    if let Ok(v) = mid.parse::<u64>() {
                        seq = seq.max(v + 1);
                    }
                }
            }
        }
        let bps = cfg.max_mbps.max(1) * 1024 * 1024;
        Ok(Self {
            diag_dir: cfg.diag_dir.clone(),
            archive_dir: cfg.archive_dir.clone(),
            file,
            cur_bytes,
            opened_at: Instant::now(),
            seq,
            rotate_bytes: cfg.rotate_bytes,
            rotate_secs: cfg.rotate_secs,
            limited,
            limiter: Limiter::new(bps),
            ring,
            stop,
            counters,
            hot_writes,
            jobs: VecDeque::new(),
        })
    }

    fn write_batch(&mut self, buf: &mut Vec<u8>, lines: &mut u64) {
        if buf.is_empty() {
            return;
        }
        if self.limited {
            self.limiter.take_blocking(buf.len(), &self.stop);
        }
        diag_file_write(&mut self.file, buf, &self.hot_writes);
        self.cur_bytes += buf.len() as u64;
        // D8: initiate write-out in small batches on this aux thread only.
        let _ = rh_hotpath::diskio::sync_file_range_write(&self.file);
        self.counters.delivered.fetch_add(*lines, Ordering::SeqCst);
        buf.clear();
        *lines = 0;
    }

    fn maybe_rotate(&mut self) {
        if self.cur_bytes == 0 {
            return;
        }
        if self.cur_bytes < self.rotate_bytes && self.opened_at.elapsed().as_secs() < self.rotate_secs
        {
            return;
        }
        self.rotate();
    }

    fn rotate(&mut self) {
        let active = self.diag_dir.join(ACTIVE_NAME);
        let closed = self
            .diag_dir
            .join(format!("engine_diag.{:06}.jsonl", self.seq));
        self.seq += 1;
        let _ = rh_hotpath::diskio::sync_file_range_write(&self.file);
        if std::fs::rename(&active, &closed).is_err() {
            return;
        }
        match OpenOptions::new().create(true).append(true).open(&active) {
            Ok(f) => self.file = f,
            Err(_) => return,
        }
        self.cur_bytes = 0;
        self.opened_at = Instant::now();
        self.counters.rotations.fetch_add(1, Ordering::SeqCst);
        if let Some(a) = &self.archive_dir {
            let name = closed.file_name().unwrap().to_owned();
            let dst = a.join(&name);
            let mut part = name.clone();
            part.push(".part");
            self.jobs.push_back(CopyJob {
                src: closed,
                dst_part: a.join(part),
                dst,
                src_file: None,
                dst_file: None,
                copied: 0,
            });
            self.counters
                .archive_pending
                .store(self.jobs.len() as u64, Ordering::SeqCst);
        }
    }

    /// Copies at most one chunk of the front job if the shared budget allows. True if progress was made.
    fn copy_step(&mut self) -> bool {
        let Some(job) = self.jobs.front_mut() else {
            return false;
        };
        if job.src_file.is_none() {
            match (File::open(&job.src), File::create(&job.dst_part)) {
                (Ok(s), Ok(d)) => {
                    job.src_file = Some(s);
                    job.dst_file = Some(d);
                }
                _ => {
                    // Cannot copy: drop the job (segment stays in the diag dir) and COUNT it.
                    self.jobs.pop_front();
                    self.counters.archive_failed.fetch_add(1, Ordering::SeqCst);
                    self.counters
                        .archive_pending
                        .store(self.jobs.len() as u64, Ordering::SeqCst);
                    return true;
                }
            }
        }
        if !self.limiter.try_take(COPY_CHUNK) {
            return false;
        }
        let n = match copy_chunk(job) {
            Ok(n) => n,
            Err(e) => {
                // A read / write error must NOT look like EOF (that would publish a truncated segment as archived).
                eprintln!("[diag-archive] copy of {:?} failed: {}", job.src, e);
                let part = job.dst_part.clone();
                self.jobs.pop_front();
                let _ = std::fs::remove_file(&part);
                self.counters.archive_failed.fetch_add(1, Ordering::SeqCst);
                self.counters
                    .archive_pending
                    .store(self.jobs.len() as u64, Ordering::SeqCst);
                return true;
            }
        };
        if n > 0 {
            return true;
        }
        // EOF: publish atomically.
        let copied = job.copied;
        let (part, dst) = (job.dst_part.clone(), job.dst.clone());
        self.jobs.pop_front();
        if std::fs::rename(&part, &dst).is_ok() {
            self.counters
                .archived_segments
                .fetch_add(1, Ordering::SeqCst);
            self.counters
                .archived_bytes
                .fetch_add(copied, Ordering::SeqCst);
        }
        self.counters
            .archive_pending
            .store(self.jobs.len() as u64, Ordering::SeqCst);
        true
    }

    fn drain_ring(&mut self, buf: &mut Vec<u8>, lines: &mut u64) -> bool {
        let mut any = false;
        while let Some(rec) = self.ring.pop() {
            match rec {
                DiagEvent::Engine(rec) => format_diag_line(&rec, buf),
                DiagEvent::Sender(rec) => format_sender_line(&rec, buf),
            }
            *lines += 1;
            any = true;
            if buf.len() >= BATCH_BYTES {
                self.write_batch(buf, lines);
                self.maybe_rotate();
            }
        }
        self.write_batch(buf, lines);
        self.maybe_rotate();
        any
    }

    fn run(mut self) {
        let mut buf: Vec<u8> = Vec::with_capacity(BATCH_BYTES + 1024);
        let mut lines = 0u64;
        while !self.stop.load(Ordering::Relaxed) {
            let wrote = self.drain_ring(&mut buf, &mut lines);
            if self.opened_at.elapsed().as_secs() >= self.rotate_secs {
                self.maybe_rotate();
            }
            let copied = self.copy_step();
            if !wrote && !copied {
                std::thread::sleep(Duration::from_millis(5));
            }
        }
        // Final drain, then a bounded grace period for pending archive copies.
        self.drain_ring(&mut buf, &mut lines);
        let _ = rh_hotpath::diskio::sync_file_range_write(&self.file);
        let _ = self.file.flush();
        let deadline = Instant::now() + Duration::from_secs(2);
        while !self.jobs.is_empty() && Instant::now() < deadline {
            if !self.copy_step() {
                std::thread::sleep(Duration::from_millis(5));
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::tempdir;

    #[test]
    fn funds_guard_resolves_symlinks() {
        let d = tempdir().unwrap();
        let diag = d.path().join("diag");
        std::fs::create_dir(&diag).unwrap();
        let link = d.path().join("innocent_link");
        std::os::unix::fs::symlink(&diag, &link).unwrap();
        // lexically outside diag, physically inside via the symlink => must be refused
        let funds = link.join("events.jsonl");
        assert!(assert_funds_paths_outside_diag(&diag, &[funds.as_path()]).is_err());
        // diag given through a symlink, funds given physically
        assert!(assert_funds_paths_outside_diag(&link, &[diag.join("x.bin").as_path()]).is_err());
        // a genuinely separate dir (not yet existing) is fine
        let other = d.path().join("state").join("events.jsonl");
        assert!(assert_funds_paths_outside_diag(&diag, &[other.as_path()]).is_ok());
    }

    #[test]
    fn copy_chunk_reports_read_and_write_errors_instead_of_eof() {
        let d = tempdir().unwrap();
        // read error: source is a directory (read() => EISDIR)
        let dst = d.path().join("dst.part");
        let mut job = CopyJob {
            src: d.path().to_path_buf(),
            dst_part: dst.clone(),
            dst: d.path().join("dst"),
            src_file: Some(File::open(d.path()).unwrap()),
            dst_file: Some(File::create(&dst).unwrap()),
            copied: 0,
        };
        assert!(copy_chunk(&mut job).is_err(), "read error must be an Err, not EOF");
        // write error: destination opened read-only
        let src = d.path().join("src.bin");
        std::fs::write(&src, b"payload").unwrap();
        let mut job = CopyJob {
            src: src.clone(),
            dst_part: src.clone(),
            dst: d.path().join("dst2"),
            src_file: Some(File::open(&src).unwrap()),
            dst_file: Some(File::open(&src).unwrap()),
            copied: 0,
        };
        assert!(copy_chunk(&mut job).is_err(), "write error must not be swallowed");
        // happy path + EOF
        let out = d.path().join("ok.part");
        let mut job = CopyJob {
            src: src.clone(),
            dst_part: out.clone(),
            dst: d.path().join("ok"),
            src_file: Some(File::open(&src).unwrap()),
            dst_file: Some(File::create(&out).unwrap()),
            copied: 0,
        };
        assert_eq!(copy_chunk(&mut job).unwrap(), 7);
        assert_eq!(copy_chunk(&mut job).unwrap(), 0, "genuine EOF");
        assert_eq!(std::fs::read(&out).unwrap(), b"payload");
    }

    fn dev_same(_p: &Path) -> std::io::Result<u64> {
        Ok(7)
    }
    fn dev_by_dirname(p: &Path) -> std::io::Result<u64> {
        // "nvme" anywhere in the path = device 2, otherwise device 1 (simulated EBS).
        Ok(if p.to_string_lossy().contains("nvme") { 2 } else { 1 })
    }

    #[test]
    fn test_diag_writer_drain() {
        let dir = tempdir().unwrap();
        let diag_dir = dir.path().join("diag");
        let journal_dir = dir.path().join("journal");
        std::fs::create_dir_all(&journal_dir).unwrap();
        let writer = AuxDiagWriter::spawn(&diag_dir, &journal_dir, 1, 1024).unwrap();
        for i in 0..10 {
            writer.emit(EngineDiagRecord::new_signal("test_sig", &format!("ord_{}", i), i));
        }
        writer.finish();
        let content = std::fs::read_to_string(diag_dir.join("engine_diag.jsonl")).unwrap();
        assert_eq!(content.trim().lines().count(), 10);
    }

    #[test]
    fn test_hot_thread_file_write_counter_is_a_real_instrument() {
        let dir = tempdir().unwrap();
        let mut f = File::create(dir.path().join("probe.txt")).unwrap();
        let counter = AtomicU64::new(0);
        diag_file_write(&mut f, b"a\n", &counter);
        assert_eq!(counter.load(Ordering::SeqCst), 0);
        rh_ctl::events::set_hot_path_thread(true);
        diag_file_write(&mut f, b"b\n", &counter);
        rh_ctl::events::set_hot_path_thread(false);
        assert_eq!(counter.load(Ordering::SeqCst), 1);
    }

    #[test]
    fn test_same_device_is_rate_limited() {
        let dir = tempdir().unwrap();
        let w = AuxDiagWriter::spawn(&dir.path().join("d"), &dir.path().join("j"), 2, 64).unwrap();
        assert!(w.is_rate_limited());
        assert_eq!(w.hot_thread_file_writes.load(Ordering::SeqCst), 0);
    }

    #[test]
    fn test_d8_placement_same_vs_different_device_injected() {
        let dir = tempdir().unwrap();
        // same device (injected)
        let cfg = DiagWriterConfig::new(&dir.path().join("a"), &dir.path().join("j"), 3, 64)
            .with_dev_fn(dev_same);
        let w = AuxDiagWriter::spawn_with(cfg).unwrap();
        assert!(w.is_rate_limited());
        let l = w.placement().log_line();
        assert!(l.contains("st_dev=7") && l.contains("SAME_DEVICE") && l.contains("3 MB/s"), "{l}");
        w.finish();
        // different device (injected)
        let cfg = DiagWriterConfig::new(&dir.path().join("nvme_diag"), &dir.path().join("ebs_j"), 3, 64)
            .with_dev_fn(dev_by_dirname);
        let w = AuxDiagWriter::spawn_with(cfg).unwrap();
        assert!(!w.is_rate_limited());
        let l = w.placement().log_line();
        assert!(
            l.contains("st_dev=2") && l.contains("st_dev=1") && l.contains("DIFFERENT_DEVICE"),
            "{l}"
        );
        w.finish();
    }

    #[test]
    fn test_rate_limit_actually_throttles_when_same_device_but_not_otherwise() {
        // 1 MB/s budget, ~1.5 MB of diag lines: same device must take >= ~0.4 s more than different device.
        fn run(dev: DevFn) -> (Duration, u64) {
            let dir = tempdir().unwrap();
            let cfg = DiagWriterConfig::new(&dir.path().join("nvme_d"), &dir.path().join("j"), 1, 1 << 16)
                .with_dev_fn(dev);
            let w = AuxDiagWriter::spawn_with(cfg).unwrap();
            let t0 = Instant::now();
            for i in 0..30_000u64 {
                w.emit(EngineDiagRecord::new_signal("rl", "order-rate-limit-probe", i));
            }
            while w.stats().delivered + w.dropped_count() < 30_000 {
                std::thread::sleep(Duration::from_millis(5));
                assert!(t0.elapsed() < Duration::from_secs(60));
            }
            let d = t0.elapsed();
            let delivered = w.stats().delivered;
            w.finish();
            (d, delivered)
        }
        let (t_diff, n_diff) = run(dev_by_dirname); // nvme vs j -> different
        let (t_same, n_same) = run(dev_same);
        eprintln!("throttle probe: different={:?} (n={}) same={:?} (n={})", t_diff, n_diff, t_same, n_same);
        assert_eq!(n_diff, 30_000);
        assert_eq!(n_same, 30_000);
        assert!(t_same > t_diff + Duration::from_millis(300), "same={:?} diff={:?}", t_same, t_diff);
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

    #[test]
    fn test_funds_paths_under_diag_dir_rejected() {
        let d = Path::new("/data/diag");
        assert!(assert_funds_paths_outside_diag(d, &[Path::new("/state/events.jsonl")]).is_ok());
        assert!(assert_funds_paths_outside_diag(d, &[Path::new("/data/diag/events.jsonl")]).is_err());
        assert!(assert_funds_paths_outside_diag(d, &[Path::new("/data/diag/../diag/presend_intent.bin")]).is_err());
        assert!(assert_funds_paths_outside_diag(d, &[Path::new("/data/diag2/x")]).is_ok());
    }

    #[test]
    fn test_diag_writer_creates_only_diag_files_under_diag_dir() {
        let dir = tempdir().unwrap();
        let diag = dir.path().join("diag");
        let w = AuxDiagWriter::spawn_with(
            DiagWriterConfig::new(&diag, &dir.path().join("j"), 2, 64).rotation(2000, 3600),
        )
        .unwrap();
        for i in 0..200 {
            w.emit(EngineDiagRecord::new_signal("sent", "o", i)); // even a record tagged "sent" is DIAG
        }
        w.finish();
        for e in std::fs::read_dir(&diag).unwrap().flatten() {
            let n = e.file_name().to_string_lossy().to_string();
            assert!(n.starts_with("engine_diag"), "unexpected file under diag dir: {n}");
        }
    }

    #[test]
    fn test_rotation_and_archive_copy_by_aux_thread() {
        let dir = tempdir().unwrap();
        let diag = dir.path().join("nvme_diag");
        let arch = dir.path().join("ebs_archive");
        let cfg = DiagWriterConfig::new(&diag, &dir.path().join("j"), 4, 1 << 14)
            .archive_dir(Some(arch.clone()))
            .rotation(50_000, 3600)
            .with_dev_fn(dev_by_dirname);
        let w = AuxDiagWriter::spawn_with(cfg).unwrap();
        for i in 0..2000u64 {
            w.emit(EngineDiagRecord::new_signal("rot", "order-rot", i));
        }
        let t0 = Instant::now();
        loop {
            let s = w.stats();
            if s.delivered == 2000 && s.rotations >= 1 && s.archive_pending == 0 && s.archived_segments == s.rotations {
                break;
            }
            assert!(t0.elapsed() < Duration::from_secs(20), "stats={:?}", s);
            std::thread::sleep(Duration::from_millis(10));
        }
        let s = w.stats();
        assert_eq!(w.hot_thread_file_writes.load(Ordering::SeqCst), 0);
        w.finish();
        // every closed segment byte-identical in archive; no .part left
        let mut closed = 0;
        let mut total_lines = 0;
        for e in std::fs::read_dir(&diag).unwrap().flatten() {
            let n = e.file_name().to_string_lossy().to_string();
            let bytes = std::fs::read(e.path()).unwrap();
            total_lines += bytes.iter().filter(|b| **b == b'\n').count();
            if n != ACTIVE_NAME {
                closed += 1;
                assert_eq!(std::fs::read(arch.join(&n)).unwrap(), bytes, "archive copy of {n} differs");
            }
        }
        assert_eq!(closed as u64, s.rotations);
        assert_eq!(total_lines, 2000);
        for e in std::fs::read_dir(&arch).unwrap().flatten() {
            assert!(!e.file_name().to_string_lossy().ends_with(".part"));
        }
    }

    #[test]
    fn test_archive_copy_respects_shared_budget() {
        // 1 MB/s budget (writes are unthrottled: different device; only archive copies consume it).
        let dir = tempdir().unwrap();
        let diag = dir.path().join("nvme_diag");
        let arch = dir.path().join("ebs_archive");
        let cfg = DiagWriterConfig::new(&diag, &dir.path().join("j"), 1, 1 << 16)
            .archive_dir(Some(arch.clone()))
            .rotation(500_000, 3600)
            .with_dev_fn(dev_by_dirname);
        let w = AuxDiagWriter::spawn_with(cfg).unwrap();
        let t0 = Instant::now();
        for i in 0..25_000u64 {
            w.emit(EngineDiagRecord::new_signal("bud", "order-budget-probe-xx", i));
        }
        loop {
            let s = w.stats();
            if s.delivered == 25_000 && s.rotations >= 2 && s.archive_pending == 0 && s.archived_segments == s.rotations {
                break;
            }
            assert!(t0.elapsed() < Duration::from_secs(60), "stats={:?}", s);
            std::thread::sleep(Duration::from_millis(5));
        }
        let s = w.stats();
        let el = t0.elapsed().as_secs_f64();
        // bytes archived <= budget*(elapsed) + initial burst (1 MiB) + one chunk
        let cap = (1024.0 * 1024.0) * el + 1024.0 * 1024.0 + 65536.0;
        eprintln!("archive budget probe: archived_bytes={} elapsed={:.3}s cap={:.0}", s.archived_bytes, el, cap);
        assert!((s.archived_bytes as f64) <= cap);
        w.finish();
    }

    #[test]
    fn stress_3_producers_x_200k_exact_accounting_and_fifo() {
        const P: u64 = 3;
        const N: u64 = 200_000;
        let dir = tempdir().unwrap();
        let diag = dir.path().join("nvme_diag");
        // different device (injected) -> unthrottled writer; small ring to force real drops.
        let cfg = DiagWriterConfig::new(&diag, &dir.path().join("j"), 2, 4096)
            .rotation(u64::MAX / 2, 3600)
            .with_dev_fn(dev_by_dirname);
        let w = Arc::new(AuxDiagWriter::spawn_with(cfg).unwrap());
        let mut hs = vec![];
        for p in 0..P {
            let w = w.clone();
            hs.push(std::thread::spawn(move || {
                let id = format!("p{p}");
                for i in 0..N {
                    w.emit(EngineDiagRecord::new_signal("stress", &id, i));
                }
            }));
        }
        for h in hs {
            h.join().unwrap();
        }
        let t0 = Instant::now();
        loop {
            let s = w.stats();
            if s.delivered + s.dropped == P * N {
                break;
            }
            assert!(t0.elapsed() < Duration::from_secs(120), "stats={:?}", s);
            std::thread::sleep(Duration::from_millis(10));
        }
        let s = w.stats();
        let w = Arc::try_unwrap(w).ok().expect("sole owner");
        w.finish();
        let content = std::fs::read_to_string(diag.join(ACTIVE_NAME)).unwrap();
        let mut last: [i64; 3] = [-1; 3];
        let mut per: [u64; 3] = [0; 3];
        let mut lines = 0u64;
        for l in content.lines() {
            let v: serde_json::Value = serde_json::from_str(l).unwrap();
            let p: usize = v["order_id"].as_str().unwrap()[1..].parse().unwrap();
            let seq = v["value"].as_u64().map(|x| x as i64).unwrap_or(0); // seq 0 is skipped by is_zero
            assert!(seq > last[p], "producer {p} FIFO violated: {seq} after {}", last[p]);
            last[p] = seq;
            per[p] += 1;
            lines += 1;
        }
        eprintln!("stress: pushed={} delivered={} dropped={} file_lines={} per_producer_delivered={:?}", P * N, s.delivered, s.dropped, lines, per);
        assert_eq!(s.delivered + s.dropped, P * N);
        assert_eq!(lines, s.delivered);
    }

    #[test]
    fn test_engine_diag_record_size_invariant() {
        let size = std::mem::size_of::<EngineDiagRecord>();
        assert!(size < 256, "EngineDiagRecord size must be < 256 bytes, got {}", size);
    }

    #[test]
    fn test_diag_json_line_no_null_pollution_for_normal_record() {
        let rec = EngineDiagRecord::new_order_timing("ord_test", 1, 100, 200, 300, 400, 500, 600, 700);
        let mut buf = Vec::new();
        format_diag_line(&rec, &mut buf);
        let s = String::from_utf8(buf).unwrap();
        assert!(!s.contains("null"), "Normal record must not contain null: {}", s);
        assert!(!s.contains("plan_reject_code"), "Normal record must not contain plan_reject_code");
        assert!(!s.contains("expected_net_usd"), "Normal record must not contain expected_net_usd");
        assert!(!s.contains("min_profit_floor_quote_units"), "Normal record must not contain min_profit_floor");
    }

    #[test]
    fn test_diag_json_line_plan_refusal_serialization() {
        let rec = EngineDiagRecord::new_plan_refusal(
            "rejected_plan",
            "ord_refused",
            13, // PlanMinProfitUnreachable
            Some(1.2345),
            Some(123456789012345678901234567890u128),
            Some(0.0456),
            Some(12.5),
            0,
        );
        let mut buf = Vec::new();
        format_diag_line(&rec, &mut buf);
        let s = String::from_utf8(buf).unwrap();
        let val: serde_json::Value = serde_json::from_str(&s).unwrap();
        assert_eq!(val["tag"], "rejected_plan");
        assert_eq!(val["order_id"], "ord_refused");
        assert_eq!(val["plan_reject_code"], "PLAN_MIN_PROFIT_UNREACHABLE");
        assert_eq!(val["expected_net_usd"], 1.2345);
        assert_eq!(val["min_profit_floor_quote_units"], "123456789012345678901234567890");
        assert_eq!(val["gas_cost_usd"], 0.0456);
        assert_eq!(val["excess_bps"], 12.5);
        assert!(val.get("refusal_data_missing_reason").is_none());
    }

    #[test]
    fn test_diag_json_line_plan_refusal_missing_data_honest() {
        let rec = EngineDiagRecord::new_plan_refusal(
            "rejected_plan",
            "ord_early_refused",
            5, // PlanTokenNotWhitelisted
            None,
            None,
            None,
            None,
            2, // token_quote_not_whitelisted_or_unknown
        );
        let mut buf = Vec::new();
        format_diag_line(&rec, &mut buf);
        let s = String::from_utf8(buf).unwrap();
        let val: serde_json::Value = serde_json::from_str(&s).unwrap();
        assert_eq!(val["plan_reject_code"], "PLAN_TOKEN_NOT_WHITELISTED");
        assert_eq!(val["refusal_data_missing_reason"], "token_quote_not_whitelisted_or_unknown");
        assert!(val.get("expected_net_usd").is_none(), "Must not fabricate zero for missing expected_net");
        assert!(val.get("min_profit_floor_quote_units").is_none(), "Must not fabricate zero for missing min_profit");
        assert!(val.get("gas_cost_usd").is_none(), "Must not fabricate zero for missing gas_cost");
        assert!(val.get("excess_bps").is_none(), "Must not fabricate zero for missing excess_bps");
    }

    #[test]
    fn test_all_21_plan_reject_codes_mapping() {
        let codes = [
            rh_plan::PlanRejectCode::PlanNoArbPlan,
            rh_plan::PlanRejectCode::PlanBadInput,
            rh_plan::PlanRejectCode::PlanL2BlockImplausible,
            rh_plan::PlanRejectCode::PlanNotTwoLegLoop,
            rh_plan::PlanRejectCode::PlanTokenNotWhitelisted,
            rh_plan::PlanRejectCode::PlanBadAmount,
            rh_plan::PlanRejectCode::PlanAmountExceedsCap,
            rh_plan::PlanRejectCode::PlanPoolTypeHookedV4,
            rh_plan::PlanRejectCode::PlanPoolTypeHookedV4DynamicFee,
            rh_plan::PlanRejectCode::PlanPoolHookDenied,
            rh_plan::PlanRejectCode::PlanPoolTypeAlgebra,
            rh_plan::PlanRejectCode::PlanPoolTypeUnknown,
            rh_plan::PlanRejectCode::PlanMinProfitUnreachable,
            rh_plan::PlanRejectCode::PlanBuildError,
            rh_plan::PlanRejectCode::PlanSelfCheckFailed,
            rh_plan::PlanRejectCode::V2GuardUnavailable,
            rh_plan::PlanRejectCode::GuardResidualNonpositive,
            rh_plan::PlanRejectCode::MinEffectiveExcess,
            rh_plan::PlanRejectCode::PlanTaxUnknown,
            rh_plan::PlanRejectCode::PlanTaxNonzero,
            rh_plan::PlanRejectCode::PlanTaxStale,
        ];
        assert_eq!(codes.len(), 21);
        for code in codes {
            let id = plan_reject_code_to_id(&code);

            assert!((1..=21).contains(&id));

            let s = plan_reject_id_to_str(id).expect("valid str");
            assert_eq!(s, code.as_str());
            assert!(s.len() <= 36, "unexpected PlanRejectCode length: {s}");

            let rec = EngineDiagRecord::new_plan_refusal("sig", "o", id, None, None, None, None, 0);
            let mut buf = Vec::new();
            format_diag_line(&rec, &mut buf);
            let val: serde_json::Value = serde_json::from_str(&String::from_utf8(buf).unwrap()).unwrap();
            assert_eq!(val["plan_reject_code"], code.as_str());
        }
    }
}

impl rh_sender::observation::ResponseObserver for AuxDiagWriter {
    fn try_emit(&self, observation: rh_sender::observation::HttpResponseObservation) {
        if self.ring.push(DiagEvent::Sender(observation)).is_err() {
            self.dropped.fetch_add(1, Ordering::Relaxed);
            self.counters.sender_http_dropped.fetch_add(1, Ordering::Relaxed);
        }
    }
}
fn format_sender_line(rec: &rh_sender::observation::HttpResponseObservation, out: &mut Vec<u8>) {
    let obj=serde_json::json!({
        "tag":"sender_http_response", "clock_domain":rec.clock_domain,
        "order_id":String::from_utf8_lossy(&rec.order_id[..rec.order_id_len as usize]),
        "order_id_truncated":rec.order_id_truncated,
        "tx_hash":rec.expected_hash.map(|h|format!("0x{}",hex::encode(h))),
        "result_hash":rec.result_hash.map(|h|format!("0x{}",hex::encode(h))),
        "request_id":rec.request_id,"response_id":rec.response_id,
        "connection_slot":rec.connection_slot,"sent_epoch":rec.sent_epoch,"read_epoch":rec.read_epoch,
        "reader_dispatch_ns":(rec.reader_dispatch_ns!=0).then_some(rec.reader_dispatch_ns),"reader_lock_acquired_ns":(rec.reader_lock_acquired_ns!=0).then_some(rec.reader_lock_acquired_ns),
        "reader_lock_released_ns":(rec.reader_lock_released_ns!=0).then_some(rec.reader_lock_released_ns),"observation_done_ns":(rec.observation_done_ns!=0).then_some(rec.observation_done_ns),
        "first_plaintext_seen_ns":(rec.first_plaintext_seen_ns!=0).then_some(rec.first_plaintext_seen_ns),
        "headers_complete_seen_ns":(rec.headers_complete_seen_ns!=0).then_some(rec.headers_complete_seen_ns),
        "response_complete_seen_ns":(rec.response_complete_seen_ns!=0).then_some(rec.response_complete_seen_ns),
        "classified_ns":(rec.classified_ns!=0).then_some(rec.classified_ns),
        "http_status":rec.http_status,"rpc_error_code":rec.rpc_error_code,
        "buffered_at_start":rec.buffered_at_start,"association":rec.association,"classification":rec.classification,
        "remote_acceptance":"UNKNOWN"
    });
    if serde_json::to_writer(&mut *out,&obj).is_ok() { out.push(b'\n'); }
}

#[cfg(test)]
mod sender_observation_tests {
    use super::*;
    use rh_sender::observation::{HttpResponseObservation, ResponseObserver};
    fn sample() -> HttpResponseObservation {
        let mut order_id=[0;64];order_id[..3].copy_from_slice(b"ord");
        HttpResponseObservation {
            order_id,order_id_len:3,order_id_truncated:false,expected_hash:Some([1;32]),result_hash:Some([1;32]),
            request_id:5,response_id:Some(5),connection_slot:0,sent_epoch:9,read_epoch:9,
            reader_dispatch_ns:10,reader_lock_acquired_ns:11,reader_lock_released_ns:16,observation_done_ns:17,first_plaintext_seen_ns:12,headers_complete_seen_ns:13,response_complete_seen_ns:14,classified_ns:15,
            http_status:Some(200),rpc_error_code:None,buffered_at_start:false,association:"MATCHED_RESULT",classification:"ok",clock_domain:"CLOCK_MONOTONIC",
        }
    }
    #[test]
    fn sender_observation_serialization_sanitized_and_queue_drop_counted() {
        let mut out=Vec::new();format_sender_line(&sample(),&mut out);
        let v:serde_json::Value=serde_json::from_slice(&out).unwrap();
        assert_eq!(v["tag"],"sender_http_response");assert_eq!(v["order_id"],"ord");
        assert_eq!(v["remote_acceptance"],"UNKNOWN");assert_eq!(v["request_id"],5);
        assert!(v.get("body").is_none());assert!(v.get("message").is_none());assert!(v.get("raw_tx").is_none());
        let mut zero=sample();zero.response_complete_seen_ns=0;zero.reader_dispatch_ns=0;zero.reader_lock_acquired_ns=0;zero.reader_lock_released_ns=0;zero.observation_done_ns=0;out.clear();format_sender_line(&zero,&mut out);
        let v:serde_json::Value=serde_json::from_slice(&out).unwrap();assert!(v["response_complete_seen_ns"].is_null());
        for k in ["reader_dispatch_ns","reader_lock_acquired_ns","reader_lock_released_ns","observation_done_ns"] { assert!(v[k].is_null()); }
        // No consumer: deterministic full queue, no filesystem activity or scheduling assumptions.
        let w=AuxDiagWriter {
            ring:Arc::new(ArrayQueue::new(2)),dropped:Arc::new(AtomicU64::new(0)),counters:Arc::new(SharedCounters::default()),
            stop_signal:Arc::new(AtomicBool::new(false)),writer_handle:None,
            placement:decide_placement(Path::new("/"),Path::new("/"),2,real_dev_id),hot_thread_file_writes:Arc::new(AtomicU64::new(0)),
        };
        for _ in 0..10002 { w.try_emit(sample()); }
        assert_eq!(w.ring.len(),2);assert_eq!(w.dropped_count(),10000);assert_eq!(w.sender_http_dropped_count(),10000);
        assert_eq!(w.hot_thread_file_writes.load(Ordering::Relaxed),0);
        println!("EngineDiagRecord_bytes={} HttpResponseObservation_bytes={} DiagEvent_bytes={} overflow_drops={}",std::mem::size_of::<EngineDiagRecord>(),std::mem::size_of::<HttpResponseObservation>(),std::mem::size_of::<DiagEvent>(),w.sender_http_dropped_count());
    }
}
