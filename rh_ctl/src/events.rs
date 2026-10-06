use crossbeam_queue::ArrayQueue;
use serde::Serialize;
use std::cell::UnsafeCell;
use std::fs::OpenOptions;
use std::io::Write;
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, AtomicUsize, Ordering};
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

/// Single-Producer Single-Consumer ring buffer.
///
/// NOTE: Producer and consumer operations require exclusive access (`&mut self`).
/// Sync is deliberately NOT implemented: the type system strictly prevents
/// multiple threads from sharing a reference and racing on push/pop.
pub struct SpscRing<T: Copy + Default> {
    buffer: Box<[UnsafeCell<T>]>,
    mask: usize,
    capacity: usize,
    head: AtomicUsize,
    tail: AtomicUsize,
}

unsafe impl<T: Copy + Default + Send> Send for SpscRing<T> {}
// NOTICE: Sync is deliberately NOT implemented! Cannot be shared across threads via &SpscRing.

impl<T: Copy + Default> SpscRing<T> {
    pub fn new(capacity: usize) -> Self {
        let cap = capacity.max(2).next_power_of_two();
        let mut v = Vec::with_capacity(cap);
        for _ in 0..cap {
            v.push(UnsafeCell::new(T::default()));
        }
        Self {
            buffer: v.into_boxed_slice(),
            mask: cap - 1,
            capacity: cap,
            head: AtomicUsize::new(0),
            tail: AtomicUsize::new(0),
        }
    }

    #[inline]
    pub fn try_push(&mut self, item: T) -> Result<(), T> {
        let head = self.head.load(Ordering::Relaxed);
        let tail = self.tail.load(Ordering::Acquire);
        if head.wrapping_sub(tail) >= self.capacity {
            return Err(item);
        }
        unsafe {
            *self.buffer[head & self.mask].get() = item;
        }
        self.head.store(head.wrapping_add(1), Ordering::Release);
        Ok(())
    }

    #[inline]
    pub fn pop(&mut self) -> Option<T> {
        let tail = self.tail.load(Ordering::Relaxed);
        let head = self.head.load(Ordering::Acquire);
        if tail == head {
            return None;
        }
        let item = unsafe { *self.buffer[tail & self.mask].get() };
        self.tail.store(tail.wrapping_add(1), Ordering::Release);
        Some(item)
    }

    #[inline]
    pub fn capacity(&self) -> usize {
        self.capacity
    }

    #[inline]
    pub fn len(&self) -> usize {
        let head = self.head.load(Ordering::Acquire);
        let tail = self.tail.load(Ordering::Acquire);
        head.wrapping_sub(tail)
    }

    #[inline]
    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }
}

/// Bounded Multi-Producer Multi-Consumer lock-free ring buffer backed by `crossbeam_queue::ArrayQueue`.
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
    pub result: u8,          // 1: success, 2: revert, 3: not_included, 4: expired_unknown, 5: skipped_onchain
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

/// Durable events logger writing state transitions to a 0600 file via preallocated SPSC rings and an aux thread.
pub struct EventsLogger {
    path: PathBuf,
    funds_ring: Arc<ArrayQueue<FundsEvent>>,
    diag_ring: Arc<ArrayQueue<DiagEvent>>,
    diag_dropped: Arc<AtomicU64>,
    stop_signal: Arc<AtomicBool>,
    writer_handle: Mutex<Option<JoinHandle<()>>>,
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

        let funds_ring = Arc::new(ArrayQueue::<FundsEvent>::new(funds_capacity));
        let diag_ring = Arc::new(ArrayQueue::<DiagEvent>::new(diag_capacity));
        let diag_dropped = Arc::new(AtomicU64::new(0));
        let stop_signal = Arc::new(AtomicBool::new(false));

        let f_ring = funds_ring.clone();
        let d_ring = diag_ring.clone();
        let stop_sig = stop_signal.clone();

        let writer_handle = std::thread::Builder::new()
            .name("events-aux-writer".to_string())
            .spawn(move || {
                let mut f = file;
                while !stop_sig.load(Ordering::Relaxed) {
                    let mut wrote_any = false;

                    // Drain funds ring first (strict ordering, never dropped)
                    while let Some(funds_ev) = f_ring.pop() {
                        let json_line = format_funds_json(&funds_ev);
                        let _ = writeln!(f, "{}", json_line);
                        wrote_any = true;
                    }

                    // Drain diag ring
                    while let Some(diag_ev) = d_ring.pop() {
                        let json_line = format_diag_json(&diag_ev);
                        let _ = writeln!(f, "{}", json_line);
                        wrote_any = true;
                    }

                    if wrote_any {
                        let _ = f.flush();
                    } else {
                        std::thread::sleep(Duration::from_millis(2));
                    }
                }

                // Final drain on stop
                while let Some(funds_ev) = f_ring.pop() {
                    let json_line = format_funds_json(&funds_ev);
                    let _ = writeln!(f, "{}", json_line);
                }
                while let Some(diag_ev) = d_ring.pop() {
                    let json_line = format_diag_json(&diag_ev);
                    let _ = writeln!(f, "{}", json_line);
                }
                let _ = f.flush();
            })?;

        Ok(Self {
            path: path.to_path_buf(),
            funds_ring,
            diag_ring,
            diag_dropped,
            stop_signal,
            writer_handle: Mutex::new(Some(writer_handle)),
        })
    }

    /// Emits a funds event to FUNDS ring. Returns Err if ring is full.
    /// Caller MUST gate.halt("FUNDS_RING_FULL") when full! Never blocks, never drops!
    #[inline]
    pub fn emit_funds(&self, event: FundsEvent) -> Result<(), FundsRingFull> {
        self.funds_ring.push(event).map_err(|_| FundsRingFull)
    }

    /// Emits a diag event to DIAG ring. Drops and increments `diag_dropped` if full!
    #[inline]
    pub fn emit_diag(&self, event: DiagEvent) {
        if self.diag_ring.push(event).is_err() {
            self.diag_dropped.fetch_add(1, Ordering::Relaxed);
        }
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

    /// Flushes aux writer queue by waiting until rings are drained.
    pub fn flush_queue(&self) {
        for _ in 0..100 {
            if self.funds_ring.is_empty() && self.diag_ring.is_empty() {
                break;
            }
            std::thread::sleep(Duration::from_millis(2));
        }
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
        FundsKind::OrderSent => {
            serde_json::json!({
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
            .to_string()
        }
        FundsKind::Refused => {
            serde_json::json!({
                "ts_ms": ev.ts_ms,
                "event_type": "refused",
                "type": "refused",
                "seq": ev.seq,
                "order_id": order_id,
                "reason": reason,
                "quote_block": ev.quote_block,
                "head_block": ev.head_block,
            })
            .to_string()
        }
        FundsKind::Halted => {
            serde_json::json!({
                "ts_ms": ev.ts_ms,
                "event_type": "halted",
                "type": "halted",
                "seq": ev.seq,
                "reason": reason,
            })
            .to_string()
        }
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
