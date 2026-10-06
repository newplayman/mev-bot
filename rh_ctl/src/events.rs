use crossbeam_queue::ArrayQueue;
use serde::Serialize;
use std::fs::OpenOptions;
use std::io::Write;
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::JoinHandle;
use std::time::Duration;

pub const DEFAULT_RING_CAPACITY: usize = 4096;

/// Event structure logged to `events.jsonl` (mode 0600).
#[derive(Debug, Clone, Serialize)]
pub struct Event {
    pub ts_ms: u64,
    pub event_type: String,
    #[serde(flatten)]
    pub details: serde_json::Value,
}

thread_local! {
    static IS_HOT_PATH_THREAD: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}

/// Marks current thread as hot-path or cold-path for debug assertions.
pub fn set_hot_path_thread(is_hot: bool) {
    IS_HOT_PATH_THREAD.with(|c| c.set(is_hot));
}

pub fn is_hot_path_thread() -> bool {
    IS_HOT_PATH_THREAD.with(|c| c.get())
}

/// Bounded Multi-Producer Multi-Consumer lock-free ring buffer backed by
/// `crossbeam_queue::ArrayQueue`.
///
/// B1 (v0.4 review): the former hand-rolled SPSC ring (with a manual `unsafe impl Sync`)
/// was used by several producer threads (hot thread, aux worker, halt watcher, server
/// connection threads) and lost/duplicated events (data race, UB). This wrapper contains
/// NO `unsafe` code of its own: all push/pop synchronization lives in crossbeam, and
/// `Send`/`Sync` are derived automatically (`T: Send`). Per-producer FIFO is preserved.
pub struct MpmcRing<T> {
    queue: ArrayQueue<T>,
}

impl<T> MpmcRing<T> {
    pub fn new(capacity: usize) -> Self {
        Self {
            queue: ArrayQueue::new(capacity),
        }
    }

    #[inline]
    pub fn try_push(&self, item: T) -> Result<(), T> {
        self.queue.push(item)
    }

    #[inline]
    pub fn pop(&self) -> Option<T> {
        self.queue.pop()
    }

    #[inline]
    pub fn capacity(&self) -> usize {
        self.queue.capacity()
    }

    #[inline]
    pub fn len(&self) -> usize {
        self.queue.len()
    }

    #[inline]
    pub fn is_empty(&self) -> bool {
        self.queue.is_empty()
    }

    #[inline]
    pub fn is_full(&self) -> bool {
        self.queue.is_full()
    }
}

#[repr(u8)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FundsKind {
    OrderSent = 1,
    Refused = 2,
    Halted = 3,
    OrderOutcome = 4,
    SettlementCorrection = 5,
    Alert = 6,
}

/// Fixed-size binary funds event record (< 256 bytes) on hot path. Zero heap allocation!
#[derive(Debug, Clone, Copy)]
pub struct FundsEvent {
    pub kind: FundsKind,
    pub ts_ms: u64,
    pub seq: u64,
    pub nonce: u64,
    pub quote_block: u64,
    pub head_block: u64,
    pub worst_case_wei: u128,
    pub gas_spent_wei: u128,
    pub journal_seq: u64,
    pub t_int_ns: u64,
    pub block: u64,
    pub receipt_status: u64, // u64::MAX if None
    pub result: u8, // 1: success, 2: revert, 3: not_included, 4: expired_unknown, 5: skipped_onchain
    pub order_id: [u8; 64],
    pub order_id_len: u8,
    pub lease_id: [u8; 64],
    pub lease_id_len: u8,
    pub tx_hash: [u8; 66],
    pub tx_hash_len: u8,
    pub reason: [u8; 64],
    pub reason_len: u8,
}

impl Default for FundsEvent {
    fn default() -> Self {
        Self {
            kind: FundsKind::Halted,
            ts_ms: 0,
            seq: 0,
            nonce: 0,
            quote_block: 0,
            head_block: 0,
            worst_case_wei: 0,
            gas_spent_wei: 0,
            journal_seq: 0,
            t_int_ns: 0,
            block: 0,
            receipt_status: u64::MAX,
            result: 0,
            order_id: [0; 64],
            order_id_len: 0,
            lease_id: [0; 64],
            lease_id_len: 0,
            tx_hash: [0; 66],
            tx_hash_len: 0,
            reason: [0; 64],
            reason_len: 0,
        }
    }
}

#[allow(clippy::field_reassign_with_default)]
#[allow(clippy::too_many_arguments)]
impl FundsEvent {
    pub fn new_alert(ts_ms: u64, message: &str, value_u64: u64) -> Self {
        let mut ev = Self::default();
        ev.kind = FundsKind::Alert;
        ev.ts_ms = ts_ms;
        ev.gas_spent_wei = value_u64 as u128;
        let bytes = message.as_bytes();
        let len = bytes.len().min(64);
        ev.reason[..len].copy_from_slice(&bytes[..len]);
        ev.reason_len = len as u8;
        ev
    }

    pub fn new_halted(ts_ms: u64, seq: u64, reason: &str) -> Self {
        let mut ev = Self::default();
        ev.kind = FundsKind::Halted;
        ev.ts_ms = ts_ms;
        ev.seq = seq;
        let r_bytes = reason.as_bytes();
        let r_len = r_bytes.len().min(64);
        ev.reason[..r_len].copy_from_slice(&r_bytes[..r_len]);
        ev.reason_len = r_len as u8;
        ev
    }

    pub fn new_refused(
        ts_ms: u64,
        seq: u64,
        order_id: &str,
        reason: &str,
        quote_block: u64,
        head_block: u64,
    ) -> Self {
        let mut ev = Self::default();
        ev.kind = FundsKind::Refused;
        ev.ts_ms = ts_ms;
        ev.seq = seq;
        ev.quote_block = quote_block;
        ev.head_block = head_block;

        let id_bytes = order_id.as_bytes();
        let id_len = id_bytes.len().min(64);
        ev.order_id[..id_len].copy_from_slice(&id_bytes[..id_len]);
        ev.order_id_len = id_len as u8;

        let r_bytes = reason.as_bytes();
        let r_len = r_bytes.len().min(64);
        ev.reason[..r_len].copy_from_slice(&r_bytes[..r_len]);
        ev.reason_len = r_len as u8;
        ev
    }

    pub fn new_order_sent(
        ts_ms: u64,
        seq: u64,
        order_id: &str,
        lease_id: &str,
        nonce: u64,
        tx_hash: &str,
        worst_case_wei: u128,
        quote_block: u64,
        head_block: u64,
        journal_seq: u64,
        t_int_ns: u64,
    ) -> Self {
        let mut ev = Self::default();
        ev.kind = FundsKind::OrderSent;
        ev.ts_ms = ts_ms;
        ev.seq = seq;
        ev.nonce = nonce;
        ev.worst_case_wei = worst_case_wei;
        ev.quote_block = quote_block;
        ev.head_block = head_block;
        ev.journal_seq = journal_seq;
        ev.t_int_ns = t_int_ns;

        let id_bytes = order_id.as_bytes();
        let id_len = id_bytes.len().min(64);
        ev.order_id[..id_len].copy_from_slice(&id_bytes[..id_len]);
        ev.order_id_len = id_len as u8;

        let lease_bytes = lease_id.as_bytes();
        let lease_len = lease_bytes.len().min(64);
        ev.lease_id[..lease_len].copy_from_slice(&lease_bytes[..lease_len]);
        ev.lease_id_len = lease_len as u8;

        let tx_bytes = tx_hash.as_bytes();
        let tx_len = tx_bytes.len().min(66);
        ev.tx_hash[..tx_len].copy_from_slice(&tx_bytes[..tx_len]);
        ev.tx_hash_len = tx_len as u8;
        ev
    }

    pub fn new_outcome(
        ts_ms: u64,
        seq: u64,
        order_id: &str,
        tx_hash: &str,
        result_code: u8,
        gas_spent_wei: u128,
        block: Option<u64>,
        receipt_status: Option<u64>,
    ) -> Self {
        let mut ev = Self::default();
        ev.kind = FundsKind::OrderOutcome;
        ev.ts_ms = ts_ms;
        ev.seq = seq;
        ev.result = result_code;
        ev.gas_spent_wei = gas_spent_wei;
        ev.block = block.unwrap_or(0);
        ev.receipt_status = receipt_status.unwrap_or(u64::MAX);

        let id_bytes = order_id.as_bytes();
        let id_len = id_bytes.len().min(64);
        ev.order_id[..id_len].copy_from_slice(&id_bytes[..id_len]);
        ev.order_id_len = id_len as u8;

        let tx_bytes = tx_hash.as_bytes();
        let tx_len = tx_bytes.len().min(66);
        ev.tx_hash[..tx_len].copy_from_slice(&tx_bytes[..tx_len]);
        ev.tx_hash_len = tx_len as u8;
        ev
    }

    pub fn new_settlement_correction(
        ts_ms: u64,
        order_id: &str,
        tx_hash: &str,
        original_gas_wei: u128,
        corrected_gas_wei: u128,
        reason: &str,
    ) -> Self {
        let mut ev = Self::default();
        ev.kind = FundsKind::SettlementCorrection;
        ev.ts_ms = ts_ms;
        ev.worst_case_wei = original_gas_wei;
        ev.gas_spent_wei = corrected_gas_wei;

        let id_bytes = order_id.as_bytes();
        let id_len = id_bytes.len().min(64);
        ev.order_id[..id_len].copy_from_slice(&id_bytes[..id_len]);
        ev.order_id_len = id_len as u8;

        let tx_bytes = tx_hash.as_bytes();
        let tx_len = tx_bytes.len().min(66);
        ev.tx_hash[..tx_len].copy_from_slice(&tx_bytes[..tx_len]);
        ev.tx_hash_len = tx_len as u8;

        let r_bytes = reason.as_bytes();
        let r_len = r_bytes.len().min(64);
        ev.reason[..r_len].copy_from_slice(&r_bytes[..r_len]);
        ev.reason_len = r_len as u8;
        ev
    }
}

/// Fixed-size binary diagnostic event record.
#[derive(Debug, Clone, Copy)]
pub struct DiagEvent {
    pub ts_ms: u64,
    pub tag: [u8; 32],
    pub tag_len: u8,
    pub message: [u8; 128],
    pub message_len: u8,
    pub value_u64: u64,
}

impl Default for DiagEvent {
    fn default() -> Self {
        Self {
            ts_ms: 0,
            tag: [0; 32],
            tag_len: 0,
            message: [0; 128],
            message_len: 0,
            value_u64: 0,
        }
    }
}

#[allow(clippy::field_reassign_with_default)]
impl DiagEvent {
    pub fn new(ts_ms: u64, tag: &str, message: &str, value_u64: u64) -> Self {
        let mut ev = Self::default();
        ev.ts_ms = ts_ms;
        ev.value_u64 = value_u64;

        let tag_bytes = tag.as_bytes();
        let tag_len = tag_bytes.len().min(32);
        ev.tag[..tag_len].copy_from_slice(&tag_bytes[..tag_len]);
        ev.tag_len = tag_len as u8;

        let msg_bytes = message.as_bytes();
        let msg_len = msg_bytes.len().min(128);
        ev.message[..msg_len].copy_from_slice(&msg_bytes[..msg_len]);
        ev.message_len = msg_len as u8;
        ev
    }
}

/// Error indicating that the FUNDS ring is full.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FundsRingFull;

/// Test-only hooks for the aux writer (compiled under cfg(test) / feature `test-helpers` only).
#[cfg(any(test, feature = "test-helpers"))]
#[derive(Debug, Default)]
pub struct EventsTestHooks {
    /// While true the writer thread does not pop any event (deterministic "ring full").
    pub pause_writer: AtomicBool,
    /// While true every event write fails with an injected error.
    pub fail_writes: AtomicBool,
    /// Milliseconds the writer sleeps after popping an event and before writing it.
    pub write_delay_ms: AtomicU64,
}

/// Durable events logger writing state transitions to a 0600 file via preallocated bounded MPMC rings and an aux thread.
pub struct EventsLogger {
    path: PathBuf,
    funds_ring: Arc<MpmcRing<FundsEvent>>,
    diag_ring: Arc<MpmcRing<DiagEvent>>,
    diag_dropped: Arc<AtomicU64>,
    stop_signal: Arc<AtomicBool>,
    writer_handle: Mutex<Option<JoinHandle<()>>>,
    /// m6: successfully pushed events (funds + diag); `flush_queue` waits until the writer has
    /// WRITTEN AND FLUSHED that many (`processed`), not merely popped them.
    pushed: Arc<AtomicU64>,
    processed: Arc<AtomicU64>,
    /// m5: write errors observed by the aux writer.
    funds_write_errors: Arc<AtomicU64>,
    diag_write_errors: Arc<AtomicU64>,
    #[cfg(any(test, feature = "test-helpers"))]
    hooks: Arc<EventsTestHooks>,
}

impl std::fmt::Debug for EventsLogger {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("EventsLogger")
            .field("path", &self.path)
            .field("funds_capacity", &self.funds_ring.capacity())
            .field("diag_capacity", &self.diag_ring.capacity())
            .field("diag_dropped", &self.diag_dropped.load(Ordering::Relaxed))
            .finish()
    }
}

/// Shared state handed to the aux writer thread.
struct WriterCtx {
    f_ring: Arc<MpmcRing<FundsEvent>>,
    d_ring: Arc<MpmcRing<DiagEvent>>,
    processed: Arc<AtomicU64>,
    funds_write_errors: Arc<AtomicU64>,
    diag_write_errors: Arc<AtomicU64>,
    #[cfg(any(test, feature = "test-helpers"))]
    hooks: Arc<EventsTestHooks>,
}

impl WriterCtx {
    #[inline]
    fn write_line(&self, f: &mut std::fs::File, line: &str) -> std::io::Result<()> {
        #[cfg(any(test, feature = "test-helpers"))]
        {
            let d = self.hooks.write_delay_ms.load(Ordering::Relaxed);
            if d > 0 {
                std::thread::sleep(Duration::from_millis(d));
            }
            if self.hooks.fail_writes.load(Ordering::SeqCst) {
                return Err(std::io::Error::other("injected events write failure"));
            }
        }
        writeln!(f, "{}", line)
    }

    /// Drains both rings once. Returns the number of events handled (written or failed).
    fn drain_once(&self, f: &mut std::fs::File) -> u64 {
        let mut handled = 0u64;
        // FUNDS first (strict ordering, never dropped)
        while let Some(ev) = self.f_ring.pop() {
            let line = format_funds_json(&ev);
            if let Err(e) = self.write_line(f, &line) {
                // m5: a lost funds event is a safety event: count, make it visible to the gate.
                self.funds_write_errors.fetch_add(1, Ordering::SeqCst);
                eprintln!("events-aux-writer: FUNDS event write failed: {}", e);
            }
            handled += 1;
        }
        while let Some(ev) = self.d_ring.pop() {
            let line = format_diag_json(&ev);
            if let Err(e) = self.write_line(f, &line) {
                self.diag_write_errors.fetch_add(1, Ordering::SeqCst);
                eprintln!("events-aux-writer: diag event write failed: {}", e);
            }
            handled += 1;
        }
        if handled > 0 {
            if let Err(e) = f.flush() {
                self.funds_write_errors.fetch_add(1, Ordering::SeqCst);
                eprintln!("events-aux-writer: flush failed: {}", e);
            }
            // m6: counted only AFTER the lines are written + flushed.
            self.processed.fetch_add(handled, Ordering::SeqCst);
        }
        handled
    }
}

impl EventsLogger {
    pub fn open(path: &Path) -> std::io::Result<Self> {
        Self::open_with_capacities(path, DEFAULT_RING_CAPACITY, DEFAULT_RING_CAPACITY)
    }

    pub fn open_with_capacities(
        path: &Path,
        funds_capacity: usize,
        diag_capacity: usize,
    ) -> std::io::Result<Self> {
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent)?;
        }

        let file = OpenOptions::new()
            .create(true)
            .append(true)
            .mode(0o600)
            .open(path)?;

        let funds_ring = Arc::new(MpmcRing::<FundsEvent>::new(funds_capacity));
        let diag_ring = Arc::new(MpmcRing::<DiagEvent>::new(diag_capacity));
        let diag_dropped = Arc::new(AtomicU64::new(0));
        let stop_signal = Arc::new(AtomicBool::new(false));
        let pushed = Arc::new(AtomicU64::new(0));
        let processed = Arc::new(AtomicU64::new(0));
        let funds_write_errors = Arc::new(AtomicU64::new(0));
        let diag_write_errors = Arc::new(AtomicU64::new(0));
        #[cfg(any(test, feature = "test-helpers"))]
        let hooks = Arc::new(EventsTestHooks::default());

        let ctx = WriterCtx {
            f_ring: funds_ring.clone(),
            d_ring: diag_ring.clone(),
            processed: processed.clone(),
            funds_write_errors: funds_write_errors.clone(),
            diag_write_errors: diag_write_errors.clone(),
            #[cfg(any(test, feature = "test-helpers"))]
            hooks: hooks.clone(),
        };
        let stop_sig = stop_signal.clone();

        let writer_handle = std::thread::Builder::new()
            .name("events-aux-writer".to_string())
            .spawn(move || {
                let mut f = file;
                while !stop_sig.load(Ordering::Relaxed) {
                    #[cfg(any(test, feature = "test-helpers"))]
                    if ctx.hooks.pause_writer.load(Ordering::SeqCst) {
                        std::thread::sleep(Duration::from_millis(2));
                        continue;
                    }
                    if ctx.drain_once(&mut f) == 0 {
                        std::thread::sleep(Duration::from_millis(2));
                    }
                }
                // Final drain on stop
                ctx.drain_once(&mut f);
            })?;

        Ok(Self {
            path: path.to_path_buf(),
            funds_ring,
            diag_ring,
            diag_dropped,
            stop_signal,
            writer_handle: Mutex::new(Some(writer_handle)),
            pushed,
            processed,
            funds_write_errors,
            diag_write_errors,
            #[cfg(any(test, feature = "test-helpers"))]
            hooks,
        })
    }

    /// Test-only: aux writer fault-injection / pause hooks.
    #[cfg(any(test, feature = "test-helpers"))]
    pub fn test_hooks(&self) -> Arc<EventsTestHooks> {
        self.hooks.clone()
    }

    /// m5: number of FUNDS events (or flushes) the aux writer failed to persist.
    pub fn funds_write_errors(&self) -> u64 {
        self.funds_write_errors.load(Ordering::SeqCst)
    }

    /// m5: number of diag events the aux writer failed to persist.
    pub fn diag_write_errors(&self) -> u64 {
        self.diag_write_errors.load(Ordering::SeqCst)
    }

    /// m5: true once any funds event failed to persist (latched by the Gate into a halt).
    #[inline]
    pub fn funds_write_failed(&self) -> bool {
        self.funds_write_errors.load(Ordering::Relaxed) > 0
    }

    /// Emits a funds event to FUNDS ring. Returns Err if ring is full.
    /// Caller MUST gate.halt("FUNDS_RING_FULL") when full! Never blocks, never drops!
    #[inline]
    pub fn emit_funds(&self, event: FundsEvent) -> Result<(), FundsRingFull> {
        self.funds_ring.try_push(event).map_err(|_| FundsRingFull)?;
        self.pushed.fetch_add(1, Ordering::SeqCst);
        Ok(())
    }

    /// Emits a diag event to DIAG ring. Drops and increments `diag_dropped` if full!
    #[inline]
    pub fn emit_diag(&self, event: DiagEvent) {
        if self.diag_ring.try_push(event).is_err() {
            self.diag_dropped.fetch_add(1, Ordering::Relaxed);
        } else {
            self.pushed.fetch_add(1, Ordering::SeqCst);
        }
    }

    /// Emits an ALERT into the durable events ring and keeps a DIAG copy for local diagnostics.
    #[inline]
    pub fn emit_alert(
        &self,
        ts_ms: u64,
        message: &str,
        value_u64: u64,
    ) -> Result<(), FundsRingFull> {
        self.emit_funds(FundsEvent::new_alert(ts_ms, message, value_u64))?;
        let ev = DiagEvent::new(ts_ms, "ALERT", message, value_u64);
        self.emit_diag(ev);
        Ok(())
    }

    #[inline]
    pub fn diag_dropped(&self) -> u64 {
        self.diag_dropped.load(Ordering::Relaxed)
    }

    pub fn funds_ring_capacity(&self) -> usize {
        self.funds_ring.capacity()
    }

    pub fn diag_ring_capacity(&self) -> usize {
        self.diag_ring.capacity()
    }

    pub fn path(&self) -> &Path {
        &self.path
    }

    /// Waits until every event pushed BEFORE this call has been written AND flushed by the aux
    /// writer (m6: not merely popped from the rings). Returns false on timeout (2 s) or if the
    /// writer has failed events (they count as handled but are not on disk).
    pub fn flush_queue(&self) -> bool {
        let target = self.pushed.load(Ordering::SeqCst);
        let t0 = std::time::Instant::now();
        while self.processed.load(Ordering::SeqCst) < target {
            if t0.elapsed() > Duration::from_secs(2) {
                return false;
            }
            std::thread::sleep(Duration::from_millis(1));
        }
        self.funds_write_errors() == 0 && self.diag_write_errors() == 0
    }

    /// Legacy / cold-path method. Prohibited on hot path via debug assertion.
    pub fn log<T: Serialize>(&self, ts_ms: u64, event_type: &str, details: &T) {
        #[cfg(debug_assertions)]
        if is_hot_path_thread() {
            panic!("SECURITY VIOLATION: EventsLogger::log called from hot-path thread!");
        }

        let details_val = serde_json::to_value(details).unwrap_or(serde_json::Value::Null);
        let event = serde_json::json!({
            "ts_ms": ts_ms,
            "event_type": event_type,
            "details": details_val,
        });

        if let Ok(line) = serde_json::to_string(&event) {
            let diag_ev = DiagEvent::new(ts_ms, event_type, &line, 0);
            self.emit_diag(diag_ev);
        }
    }
}

impl Drop for EventsLogger {
    fn drop(&mut self) {
        self.stop_signal.store(true, Ordering::Relaxed);
        if let Ok(mut lock) = self.writer_handle.lock() {
            if let Some(handle) = lock.take() {
                let _ = handle.join();
            }
        }
    }
}

fn format_funds_json(ev: &FundsEvent) -> String {
    let order_id = std::str::from_utf8(&ev.order_id[..ev.order_id_len as usize]).unwrap_or("");
    let lease_id = std::str::from_utf8(&ev.lease_id[..ev.lease_id_len as usize]).unwrap_or("");
    let tx_hash = std::str::from_utf8(&ev.tx_hash[..ev.tx_hash_len as usize]).unwrap_or("");
    let reason = std::str::from_utf8(&ev.reason[..ev.reason_len as usize]).unwrap_or("");

    match ev.kind {
        FundsKind::OrderSent => serde_json::json!({
            "ts_ms": ev.ts_ms,
            "event_type": "order_sent",
            "type": "order_sent",
            "seq": ev.seq,
            "order_id": order_id,
            "lease_id": lease_id,
            "nonce": ev.nonce,
            "tx_hash": tx_hash,
            "worst_case_wei": ev.worst_case_wei,
            "quote_block": ev.quote_block,
            "head_block_at_send": ev.head_block,
            "journal_seq": ev.journal_seq,
            "t_int_ns": ev.t_int_ns,
        })
        .to_string(),
        FundsKind::Refused => serde_json::json!({
            "ts_ms": ev.ts_ms,
            "event_type": "refused",
            "type": "refused",
            "seq": ev.seq,
            "order_id": order_id,
            "reason": reason,
            "quote_block": ev.quote_block,
            "head_block": ev.head_block,
        })
        .to_string(),
        FundsKind::Halted => serde_json::json!({
            "ts_ms": ev.ts_ms,
            "event_type": "halted",
            "type": "halted",
            "seq": ev.seq,
            "reason": reason,
        })
        .to_string(),
        FundsKind::OrderOutcome => {
            let result_str = match ev.result {
                1 => "success",
                2 => "revert",
                3 => "not_included",
                4 => "expired_unknown",
                _ => "skipped_onchain",
            };
            serde_json::json!({
                "ts_ms": ev.ts_ms,
                "event_type": "order_outcome",
                "type": "order_outcome",
                "seq": ev.seq,
                "order_id": order_id,
                "tx_hash": tx_hash,
                "result": result_str,
                "gas_spent_wei": ev.gas_spent_wei,
                "block": if ev.block > 0 { Some(ev.block) } else { None },
                "receipt_status": if ev.receipt_status != u64::MAX { Some(ev.receipt_status) } else { None },
            })
            .to_string()
        }
        FundsKind::SettlementCorrection => serde_json::json!({
            "ts_ms": ev.ts_ms,
            "event_type": "settlement_correction",
            "type": "settlement_correction",
            "order_id": order_id,
            "tx_hash": tx_hash,
            "original_gas_wei": ev.worst_case_wei,
            "corrected_gas_wei": ev.gas_spent_wei,
            "reason": reason,
        })
        .to_string(),
        FundsKind::Alert => serde_json::json!({
            "ts_ms": ev.ts_ms,
            "event_type": "alert",
            "type": "alert",
            "tag": "ALERT",
            "message": reason,
            "value": ev.gas_spent_wei,
        })
        .to_string(),
    }
}

fn format_diag_json(ev: &DiagEvent) -> String {
    let tag = std::str::from_utf8(&ev.tag[..ev.tag_len as usize]).unwrap_or("");
    let message = std::str::from_utf8(&ev.message[..ev.message_len as usize]).unwrap_or("");
    serde_json::json!({
        "ts_ms": ev.ts_ms,
        "event_type": "diag",
        "tag": tag,
        "message": message,
        "value": ev.value_u64,
    })
    .to_string()
}
