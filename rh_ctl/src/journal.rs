use crate::error::CtlError;
use crate::types::{DedupTicketRecord, OrderSent};
use crc32fast::Hasher as Crc32FastHasher;
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet};
use std::fs::{File, OpenOptions};
use std::io::{Seek, SeekFrom, Write};
use std::os::unix::fs::{FileExt, MetadataExt, OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::sync::mpsc::{sync_channel, SyncSender};
use std::sync::atomic::{AtomicU64, Ordering as AtomicOrdering};
#[cfg(any(test, feature = "test-helpers"))]
use std::sync::atomic::AtomicBool;
use std::sync::{Arc, Mutex};
#[cfg(test)]
use std::sync::Barrier;
use std::thread::JoinHandle;

pub const MAGIC: [u8; 4] = *b"RHPJ";
pub const VERSION_V1: u8 = 1;
pub const VERSION_V2: u8 = 2;
pub const V1_HEADER_LEN: usize = 24;
pub const INTENT_V2_SLOT_SIZE: usize = 512;
/// Maximum order_id / lease_id length (bytes) that fits the fixed intent slot.
pub const MAX_ORDER_ID_LEN: usize = 64;
/// Records are padded so that every record starts on this boundary (m10).
pub const RECORD_ALIGN: u64 = 512;
pub const DEFAULT_JOURNAL_CAPACITY: u64 = 64 * 1024 * 1024; // 64 MiB
pub const DEFAULT_LOW_WATER_MARK_SLOTS: u64 = 1024;
pub const EXTENSION_CHUNK_BYTES: u64 = 16 * 1024 * 1024; // 16 MiB per background extension

#[repr(u8)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RecordType {
    Intent = 1,
    Outcome = 2,
    Aborted = 3,
    Audit = 4,
    /// P4j: settlement correction (0x20; chosen away from small ids to avoid collision with parallel P4c-2 record types).
    Correction = 0x20,
    /// P4j: outcome ACK (0x21).
    OutcomeAck = 0x21,
    /// P4c/T032: durable pre-send dedup ticket (0x22).
    DedupTicket = 0x22,
}

impl RecordType {
    pub fn from_u8(val: u8) -> Option<Self> {
        match val {
            1 => Some(RecordType::Intent),
            2 => Some(RecordType::Outcome),
            3 => Some(RecordType::Aborted),
            4 => Some(RecordType::Audit),
            0x20 => Some(RecordType::Correction),
            0x21 => Some(RecordType::OutcomeAck),
            0x22 => Some(RecordType::DedupTicket),
            _ => None,
        }
    }

    pub fn is_payload_record(&self) -> bool {
        match self {
            RecordType::Intent => false,
            RecordType::Outcome
            | RecordType::Aborted
            | RecordType::Audit
            | RecordType::Correction
            | RecordType::OutcomeAck
            | RecordType::DedupTicket => true,
        }
    }
}

impl TryFrom<u8> for RecordType {
    type Error = u8;

    fn try_from(val: u8) -> Result<Self, Self::Error> {
        Self::from_u8(val).ok_or(val)
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AuditPayload {
    pub action: String,
    pub order_id: String,
    pub target_nonce: u64,
    pub timestamp_ms: u64,
    pub reason: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct SettlementCorrection {
    pub order_id: String,
    pub tx_hash: String,
    pub original_gas_wei: u128,
    pub corrected_gas_wei: u128,
    pub reason: String,
    pub timestamp_ms: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct OutcomePayload {
    order_id: String,
    /// Omitted when `msg` is stored (the message already carries result/gas): keeps a typical
    /// outcome record inside one 512 B slot (capacity profile unchanged vs pre-P4j).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    result: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    gas_spent_wei: Option<u128>,
    /// P4j item 5: the exact `order_outcome` line (without newline) that was handed to the bridge.
    /// Absent in records written by pre-P4j code (those are never resent).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    msg: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct OutcomeAckPayload {
    order_id: String,
}

/// Result of the lock-free journal scan used by `hello`.
#[derive(Debug, Clone, Default)]
pub struct JournalScan {
    /// Intents without outcome/abort, ordered by seq.
    pub open_orders: Vec<OrderSent>,
    /// Original `order_outcome` messages (journal order) with no ACK record yet.
    pub unacked_outcomes: Vec<(String, String)>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct AbortedPayload {
    order_id: String,
    reason: String,
}

/// Castagnoli CRC32C table and calculation (0x82F63B78).
const fn make_crc32c_table() -> [u32; 256] {
    let mut table = [0u32; 256];
    let mut i = 0usize;
    while i < 256 {
        let mut crc = i as u32;
        let mut j = 0;
        while j < 8 {
            if crc & 1 != 0 {
                crc = (crc >> 1) ^ 0x82F63B78;
            } else {
                crc >>= 1;
            }
            j += 1;
        }
        table[i] = crc;
        i += 1;
    }
    table
}

const CRC32C_TABLE: [u32; 256] = make_crc32c_table();

#[inline]
pub fn crc32c(data: &[u8]) -> u32 {
    let mut crc = 0xFFFF_FFFFu32;
    for &byte in data {
        crc = CRC32C_TABLE[((crc ^ (byte as u32)) & 0xFF) as usize] ^ (crc >> 8);
    }
    !crc
}

/// Configuration options for PresendJournal.
#[derive(Debug, Clone)]
pub struct JournalOptions {
    pub capacity: u64,
    pub use_odsync: bool,
    pub enable_bg_extender: bool,
    pub low_water_mark_slots: u64,
}

impl Default for JournalOptions {
    fn default() -> Self {
        Self {
            capacity: DEFAULT_JOURNAL_CAPACITY,
            use_odsync: false,
            enable_bg_extender: true,
            low_water_mark_slots: DEFAULT_LOW_WATER_MARK_SLOTS,
        }
    }
}

enum ExtenderMsg {
    TriggerExtend { target_capacity: u64 },
    Stop,
}

/// Thread-safe presend journal managing durable append-only write and recovery.
pub struct PresendJournal {
    inner: Arc<Mutex<JournalInner>>,
    read_file: File,
    extender_tx: Option<SyncSender<ExtenderMsg>>,
    _extender_handle: Option<JoinHandle<()>>,
    #[cfg(any(test, feature = "test-helpers"))]
    fault: Arc<SyncFaultHook>,
    /// M4: bumped (atomic add, no allocation) after every successful append; lets
    /// `open_orders_cached` skip the full journal rescan when nothing changed.
    change_epoch: AtomicU64,
    /// Lock serializing hello rescans; scan runs on `read_file` outside `inner` lock.
    scan_lock: Mutex<()>,
    #[cfg(test)]
    hello_scan_test_hook: Mutex<Option<Arc<(Barrier, Barrier)>>>,
    #[cfg(test)]
    hello_scan_lock_probe: Mutex<Option<Arc<dyn Fn() + Send + Sync>>>,
    /// M4: cached open-orders snapshot tagged with the `change_epoch` it was computed at.
    open_cache: Mutex<Option<(u64, JournalScan)>>,
    /// Order ids whose outcome (with stored message) has no ACK record yet; gates ACK writes so
    /// duplicate / unknown acks append nothing. Lock order: `inner` then `unacked_ids`.
    unacked_ids: Mutex<HashSet<String>>,
}

impl std::fmt::Debug for PresendJournal {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("PresendJournal")
            .field("inner", &self.inner)
            .finish()
    }
}

impl Drop for PresendJournal {
    fn drop(&mut self) {
        if let Some(tx) = self.extender_tx.take() {
            let _ = tx.send(ExtenderMsg::Stop);
        }
    }
}

/// M2 (v0.4 review): fault-injection hook for the journal's data sync.
/// Compiled ONLY under `cfg(test)` / feature `test-helpers` (never in a plain release build).
#[cfg(any(test, feature = "test-helpers"))]
#[derive(Debug, Default)]
pub struct SyncFaultHook {
    /// When true, every `sync_data` issued by an append fails with an injected io::Error.
    pub fail_sync: AtomicBool,
    /// Number of `sync_data` calls that were actually issued to the file (successful or not).
    pub sync_calls: AtomicU64,
}

#[derive(Debug)]
struct JournalInner {
    #[cfg(any(test, feature = "test-helpers"))]
    fault: Arc<SyncFaultHook>,
    path: PathBuf,
    file: File,
    write_pos: u64,
    current_capacity: u64,
    journal_seq: u64,
    use_odsync: bool,
    low_water_mark_bytes: u64,
}

impl PresendJournal {
    /// Opens or creates the presend journal with default options (64 MiB prezeroed, fdatasync).
    pub fn open(path: &Path) -> Result<Self, CtlError> {
        Self::open_with_options(path, JournalOptions::default())
    }

    /// Opens or creates the presend journal with customized JournalOptions.
    pub fn open_with_options(path: &Path, options: JournalOptions) -> Result<Self, CtlError> {
        let current_uid = unsafe { libc::geteuid() };

        if let Some(parent) = path.parent() {
            if !parent.exists() {
                std::fs::create_dir_all(parent)?;
                let _ = std::fs::set_permissions(parent, std::fs::Permissions::from_mode(0o700));
            }
            let p_meta = std::fs::metadata(parent)?;
            let p_mode = p_meta.permissions().mode() & 0o777;
            if p_mode != 0o700 {
                return Err(CtlError::DirectoryPermission(format!(
                    "Parent directory {:?} permissions 0{:o} != 0700",
                    parent, p_mode
                )));
            }
            if p_meta.uid() != current_uid {
                return Err(CtlError::DirectoryPermission(format!(
                    "Parent directory {:?} uid {} != current uid {}",
                    parent,
                    p_meta.uid(),
                    current_uid
                )));
            }
            let p_file = File::open(parent)?;
            let _ = p_file.sync_all();
        }

        let is_new = !path.exists();
        let mut open_opts = OpenOptions::new();
        open_opts.read(true).write(true).create(true).mode(0o600);

        #[cfg(target_os = "linux")]
        if options.use_odsync {
            open_opts.custom_flags(libc::O_DSYNC);
        }

        #[cfg(target_os = "macos")]
        if options.use_odsync {
            open_opts.custom_flags(libc::O_SYNC);
        }

        let file = open_opts.open(path)?;
        let read_file = file.try_clone()?;

        let meta = file.metadata()?;
        let f_mode = meta.permissions().mode() & 0o777;
        if f_mode != 0o600 {
            return Err(CtlError::DirectoryPermission(format!(
                "Journal file {:?} permissions 0{:o} != 0600",
                path, f_mode
            )));
        }
        if meta.uid() != current_uid {
            return Err(CtlError::DirectoryPermission(format!(
                "Journal file {:?} uid {} != current uid {}",
                path,
                meta.uid(),
                current_uid
            )));
        }

        if is_new {
            if let Some(parent) = path.parent() {
                let p_file = File::open(parent)?;
                let _ = p_file.sync_all();
            }
        }

        let initial_len = meta.len();
        // D3: Prezero file up to options.capacity - actually write zeros + fsync (no set_len/fallocate)
        if initial_len < options.capacity {
            prezero_file(&file, initial_len, options.capacity)?;
        }

        let current_capacity = file.metadata()?.len();
        let low_water_mark_bytes = options.low_water_mark_slots * (INTENT_V2_SLOT_SIZE as u64);

        let mut inner = JournalInner {
            path: path.to_path_buf(),
            #[cfg(any(test, feature = "test-helpers"))]
            fault: Arc::new(SyncFaultHook::default()),
            file,
            write_pos: 0,
            current_capacity,
            journal_seq: 0,
            use_odsync: options.use_odsync,
            low_water_mark_bytes,
        };
        #[cfg(any(test, feature = "test-helpers"))]
        let fault = inner.fault.clone();

        // Scan the file, establish write_pos and repair torn tails
        let _ = inner.scan_and_recover(false)?;

        // m9: a pre-existing SPARSE file (set_len / old build) is not physically allocated, so the
        // first hot-path pwrite+fdatasync into a hole would allocate blocks (latency, ENOSPC at
        // send time). Physically zero-fill the unwritten tail [write_pos, len) once at open.
        {
            let m = inner.file.metadata()?;
            let allocated = m.blocks().saturating_mul(512);
            if allocated < m.len() && inner.write_pos < m.len() {
                prezero_file(&inner.file, inner.write_pos, m.len())?;
            }
        }

        let inner_arc = Arc::new(Mutex::new(inner));

        // Background extender thread (separate fd, never holds append lock while writing zeros)
        let (extender_tx, extender_handle) = if options.enable_bg_extender {
            let (tx, rx) = sync_channel::<ExtenderMsg>(16);
            let bg_path = path.to_path_buf();
            let inner_ref = inner_arc.clone();

            let handle = std::thread::Builder::new()
                .name("journal-extender".to_string())
                .spawn(move || {
                    let mut bg_open = OpenOptions::new();
                    bg_open.read(true).write(true);
                    let bg_file = match bg_open.open(&bg_path) {
                        Ok(f) => f,
                        Err(e) => {
                            eprintln!("journal-extender: failed to open separate fd: {}", e);
                            return;
                        }
                    };

                    while let Ok(msg) = rx.recv() {
                        match msg {
                            ExtenderMsg::TriggerExtend { target_capacity } => {
                                // Get current length from disk without holding journal lock
                                if let Ok(meta) = bg_file.metadata() {
                                    let disk_len = meta.len();
                                    if disk_len < target_capacity {
                                        // Write zeros and fsync on background fd - ZERO lock held!
                                        if let Err(e) = prezero_file(&bg_file, disk_len, target_capacity) {
                                            eprintln!("journal-extender: prezero_file failed: {}", e);
                                            continue;
                                        }
                                        // Update capacity under short lock
                                        if let Ok(mut g) = inner_ref.lock() {
                                            if target_capacity > g.current_capacity {
                                                g.current_capacity = target_capacity;
                                            }
                                        }
                                    }
                                }
                            }
                            ExtenderMsg::Stop => break,
                        }
                    }
                })
                .ok();

            (Some(tx), handle)
        } else {
            (None, None)
        };

        let this = Self {
            inner: inner_arc,
            read_file,
            extender_tx,
            _extender_handle: extender_handle,
            #[cfg(any(test, feature = "test-helpers"))]
            fault,
            change_epoch: AtomicU64::new(0),
            scan_lock: Mutex::new(()),
            #[cfg(test)]
            hello_scan_test_hook: Mutex::new(None),
            #[cfg(test)]
            hello_scan_lock_probe: Mutex::new(None),
            open_cache: Mutex::new(None),
            unacked_ids: Mutex::new(HashSet::new()),
        };
        // Seed the unacked-outcome id set from the recovered journal (nobody appends yet).
        let wp = this.inner.lock().unwrap().write_pos;
        let scan = scan_journal_state(&this.read_file, wp)?;
        *this.unacked_ids.lock().unwrap() = scan.unacked_outcomes.iter().map(|(id, _)| id.clone()).collect();
        Ok(this)
    }

    /// Test-only: shared fault-injection hook for the data sync (see `SyncFaultHook`).
    #[cfg(any(test, feature = "test-helpers"))]
    pub fn sync_fault_hook(&self) -> Arc<SyncFaultHook> {
        self.fault.clone()
    }

    /// Full journal rescan under the journal lock (startup / explicit recovery only).
    /// NOT for per-hello use: see `open_orders_cached`.
    pub fn recover_open_orders(&self) -> Result<Vec<OrderSent>, CtlError> {
        let mut inner = self.inner.lock().unwrap();
        inner.scan_and_recover(true)
    }

    /// M4: open (uncompleted) orders for `hello.open_orders`, cached.
    /// Rescans run on `read_file` outside `inner` lock, ensuring hot-path append latency
    /// is completely unaffected even during long 20k-order scans.
    /// A rescan failure is returned as `Err` and is NEVER turned into an empty list.
    pub fn open_orders_cached(&self) -> Result<Vec<OrderSent>, CtlError> {
        Ok(self.hello_state_cached()?.open_orders)
    }

    /// P4j item 5: original `order_outcome` lines (journal order) that have no ACK record yet,
    /// from the same cached lock-free scan as `open_orders_cached`.
    pub fn unacked_outcomes_cached(&self) -> Result<Vec<String>, CtlError> {
        Ok(self.hello_state_cached()?.unacked_outcomes.into_iter().map(|(_, m)| m).collect())
    }

    /// Cached lock-free scan result (open orders + unacked outcomes), keyed by `change_epoch`.
    pub fn hello_state_cached(&self) -> Result<JournalScan, CtlError> {
        {
            let cache = self.open_cache.lock().unwrap();
            if let Some((epoch, ref scan)) = *cache {
                if epoch == self.change_epoch.load(AtomicOrdering::SeqCst) {
                    return Ok(scan.clone());
                }
            }
        }

        // Serialize scans among concurrent hellos
        let _scan_guard = self.scan_lock.lock().unwrap();

        // Re-check cache under scan_lock
        {
            let cache = self.open_cache.lock().unwrap();
            if let Some((epoch, ref scan)) = *cache {
                if epoch == self.change_epoch.load(AtomicOrdering::SeqCst) {
                    return Ok(scan.clone());
                }
            }
        }

        let mut intents = HashMap::new();
        let mut completed = HashSet::new();
        let mut outcome_msgs = Vec::new();
        let mut acked = HashSet::new();
        let mut scanned_wp = 0u64;

        // Perform at most 3 incremental phases OUTSIDE the inner lock.
        // Hot-path append is NEVER blocked for more than a few nanoseconds (reading write_pos).
        for _round in 0..3 {
            let (target_wp, epoch) = {
                let inner = self.inner.lock().unwrap();
                (inner.write_pos, self.change_epoch.load(AtomicOrdering::SeqCst))
            };

            if target_wp > scanned_wp {
                #[cfg(test)]
                if let Some(hook) = self.hello_scan_test_hook.lock().unwrap().clone() {
                    hook.0.wait();
                    hook.1.wait();
                }
                scan_records_range_impl(
                    &self.read_file,
                    scanned_wp,
                    target_wp,
                    &mut intents,
                    &mut completed,
                    &mut outcome_msgs,
                    &mut acked,
                    true,
                    {
                        #[cfg(test)]
                        { self.hello_scan_lock_probe.lock().unwrap().clone() }
                        #[cfg(not(test))]
                        { None }
                    },
                )?;
                scanned_wp = target_wp;
            }

            let file_len = self.read_file.metadata()?.len();
            let tail_clean = tail_is_clean(&self.read_file, scanned_wp, file_len)?;
            let curr_wp = self.inner.lock().unwrap().write_pos;
            if curr_wp == scanned_wp {
                // No concurrent append raced: tail beyond scanned_wp MUST be clean!
                if !tail_clean {
                    return Err(CtlError::JournalCorrupt(format!(
                        "Non-clean tail at offset {} (no concurrent append): fail-closed",
                        scanned_wp
                    )));
                }
                let scan = build_scan_result(intents, &completed, outcome_msgs, &acked);
                *self.open_cache.lock().unwrap() = Some((epoch, scan.clone()));
                return Ok(scan);
            }
            // A concurrent append happened; proceed to next round to incrementally scan the delta.
        }

        // Under sustained high-frequency concurrent appends:
        // Do one last incremental scan up to the latest snapshot outside the lock,
        // and return the valid point-in-time snapshot. NEVER hold inner lock across any full scan!
        let (final_wp, final_epoch) = {
            let inner = self.inner.lock().unwrap();
            (inner.write_pos, self.change_epoch.load(AtomicOrdering::SeqCst))
        };
        if final_wp > scanned_wp {
            #[cfg(test)]
            if let Some(hook) = self.hello_scan_test_hook.lock().unwrap().clone() {
                hook.0.wait();
                hook.1.wait();
            }
            scan_records_range_impl(
                &self.read_file,
                scanned_wp,
                final_wp,
                &mut intents,
                &mut completed,
                &mut outcome_msgs,
                &mut acked,
                true,
                {
                    #[cfg(test)]
                    { self.hello_scan_lock_probe.lock().unwrap().clone() }
                    #[cfg(not(test))]
                    { None }
                },
            )?;
            scanned_wp = final_wp;
        }

        let file_len = self.read_file.metadata()?.len();
        let tail_clean = tail_is_clean(&self.read_file, scanned_wp, file_len)?;
        let curr_wp = self.inner.lock().unwrap().write_pos;
        if curr_wp == scanned_wp && !tail_clean {
            return Err(CtlError::JournalCorrupt(format!(
                "Non-clean tail at offset {} (no concurrent append): fail-closed",
                scanned_wp
            )));
        }

        let scan = build_scan_result(intents, &completed, outcome_msgs, &acked);
        *self.open_cache.lock().unwrap() = Some((final_epoch, scan.clone()));
        Ok(scan)
    }

    /// Test/diagnostic: number of successful appends so far (cache invalidation epoch).
    pub fn change_epoch(&self) -> u64 {
        self.change_epoch.load(AtomicOrdering::SeqCst)
    }

    /// Appends a fixed-layout binary intent record (v2) and fdatasyncs before the permit can be committed.
    /// Invariant: Zero heap allocation on this hot path! Single pwrite + single fdatasync (or O_DSYNC).
    pub fn append_intent(&self, order: &OrderSent) -> Result<u64, CtlError> {
        self.append_intent_with_raw(order, 0, [0u8; 32])
    }

    /// Same as `append_intent`, additionally persisting the signed raw tx length (u32 at slot
    /// bytes 344..348) and its keccak256 (32 bytes at 348..380) so recovery can match the exact
    /// transaction (D2). `raw_tx_len == 0` / zero hash means "not provided" (legacy callers).
    pub fn append_intent_with_raw(
        &self,
        order: &OrderSent,
        raw_tx_len: u32,
        raw_tx_keccak: [u8; 32],
    ) -> Result<u64, CtlError> {
        let mut inner = self.inner.lock().unwrap();
        let (seq, needs_extend, next_target) =
            inner.write_intent_v2(order, raw_tx_len, raw_tx_keccak)?;
        self.change_epoch.fetch_add(1, AtomicOrdering::SeqCst);

        // Trigger background extender asynchronously if below low-water mark (non-blocking)
        if needs_extend {
            if let Some(ref tx) = self.extender_tx {
                let _ = tx.try_send(ExtenderMsg::TriggerExtend {
                    target_capacity: next_target,
                });
            }
        }

        Ok(seq)
    }

    /// Appends an outcome record and fdatasyncs (called from aux path).
    /// Legacy form: no stored bridge message (never resent in `hello.unacked_outcomes`).
    pub fn append_outcome(&self, order_id: &str, result: &str, gas_spent_wei: u128) -> Result<u64, CtlError> {
        self.append_outcome_inner(order_id, result, gas_spent_wei, None)
    }

    /// Appends an outcome record that also stores the exact `order_outcome` line sent to the bridge
    /// so it can be resent byte-identically until an ACK record exists.
    pub fn append_outcome_with_msg(
        &self,
        order_id: &str,
        result: &str,
        gas_spent_wei: u128,
        msg: &str,
    ) -> Result<u64, CtlError> {
        self.append_outcome_inner(order_id, result, gas_spent_wei, Some(msg.to_string()))
    }

    fn append_outcome_inner(
        &self,
        order_id: &str,
        result: &str,
        gas_spent_wei: u128,
        msg: Option<String>,
    ) -> Result<u64, CtlError> {
        let has_msg = msg.is_some();
        let payload = serde_json::to_vec(&OutcomePayload {
            order_id: order_id.to_string(),
            result: if has_msg { None } else { Some(result.to_string()) },
            gas_spent_wei: if has_msg { None } else { Some(gas_spent_wei) },
            msg,
        })?;
        let mut inner = self.inner.lock().unwrap();
        let r = inner.write_v2_payload_record(RecordType::Outcome, &payload)?;
        if has_msg {
            self.unacked_ids.lock().unwrap().insert(order_id.to_string());
        }
        self.change_epoch.fetch_add(1, AtomicOrdering::SeqCst);
        Ok(r)
    }

    /// Writes the durable ACK record for `order_id` (CRC + 512 alignment) iff an unacked outcome with a
    /// stored message exists for it. Duplicate / unknown acks append nothing and return `Ok(None)`.
    pub fn append_outcome_ack(&self, order_id: &str) -> Result<Option<u64>, CtlError> {
        let mut inner = self.inner.lock().unwrap();
        if !self.unacked_ids.lock().unwrap().contains(order_id) {
            return Ok(None);
        }
        let payload = serde_json::to_vec(&OutcomeAckPayload { order_id: order_id.to_string() })?;
        let r = inner.write_v2_payload_record(RecordType::OutcomeAck, &payload)?;
        self.unacked_ids.lock().unwrap().remove(order_id);
        self.change_epoch.fetch_add(1, AtomicOrdering::SeqCst);
        Ok(Some(r))
    }

    /// Appends an abort record and fdatasyncs (called from aux path).
    pub fn append_aborted(&self, order_id: &str, reason: &str) -> Result<u64, CtlError> {
        let payload = serde_json::to_vec(&AbortedPayload {
            order_id: order_id.to_string(),
            reason: reason.to_string(),
        })?;
        let mut inner = self.inner.lock().unwrap();
        let r = inner.write_v2_payload_record(RecordType::Aborted, &payload)?;
        self.change_epoch.fetch_add(1, AtomicOrdering::SeqCst);
        Ok(r)
    }

    /// Appends an audit record (CRC32C + 512-byte padded) and fdatasyncs.
    pub fn append_audit(
        &self,
        action: &str,
        order_id: &str,
        target_nonce: u64,
        timestamp_ms: u64,
        reason: &str,
    ) -> Result<u64, CtlError> {
        let payload = serde_json::to_vec(&AuditPayload {
            action: action.to_string(),
            order_id: order_id.to_string(),
            target_nonce,
            timestamp_ms,
            reason: reason.to_string(),
        })?;
        let mut inner = self.inner.lock().unwrap();
        let r = inner.write_v2_payload_record(RecordType::Audit, &payload)?;
        self.change_epoch.fetch_add(1, AtomicOrdering::SeqCst);
        Ok(r)
    }

    /// Appends a settlement correction record and fdatasyncs (called from aux path).
    /// Enforces decrease-only rule: `corrected_gas_wei <= original_gas_wei`.
    pub fn append_settlement_correction(&self, correction: &SettlementCorrection) -> Result<u64, CtlError> {
        if correction.corrected_gas_wei > correction.original_gas_wei {
            return Err(CtlError::ProtocolViolation(format!(
                "settlement correction cannot increase booked amount: original={} corrected={}",
                correction.original_gas_wei, correction.corrected_gas_wei
            )));
        }
        let payload = serde_json::to_vec(correction)?;
        let mut inner = self.inner.lock().unwrap();
        let r = inner.write_v2_payload_record(RecordType::Correction, &payload)?;
        self.change_epoch.fetch_add(1, AtomicOrdering::SeqCst);
        Ok(r)
    }

    /// Durable pre-send dedup ticket record (CRC32C + 512-byte alignment + fdatasync).
    /// Persisted BEFORE send to prevent duplicate entry even if crash occurs before/during send.
    pub fn append_dedup_ticket(&self, ticket: &DedupTicketRecord) -> Result<u64, CtlError> {
        let payload = serde_json::to_vec(ticket)?;
        let mut inner = self.inner.lock().unwrap();
        let r = inner.write_v2_payload_record(RecordType::DedupTicket, &payload)?;
        self.change_epoch.fetch_add(1, AtomicOrdering::SeqCst);
        Ok(r)
    }

    /// Recovers all durable pre-send dedup tickets from the journal.
    pub fn recover_dedup_tickets(&self) -> Result<Vec<DedupTicketRecord>, CtlError> {
        let inner = self.inner.lock().unwrap();
        let wp = inner.write_pos;
        let mut tickets = Vec::new();
        let mut offset = 0u64;
        let file = &self.read_file;
        while offset < wp {
            let remaining = wp - offset;
            if remaining < V1_HEADER_LEN as u64 {
                return Err(CtlError::JournalCorrupt(format!("Truncated journal header at offset {}", offset)));
            }
            let mut header = [0u8; V1_HEADER_LEN];
            file.read_exact_at(&mut header, offset)?;
            if header[0..4] != MAGIC {
                return Err(CtlError::JournalCorrupt(format!("Bad journal magic at offset {}", offset)));
            }
            let version = header[4];
            if version == VERSION_V2 && header[5] == RecordType::Intent as u8 {
                if remaining < INTENT_V2_SLOT_SIZE as u64 {
                    return Err(CtlError::JournalCorrupt(format!("Truncated intent slot at offset {}", offset)));
                }
                let mut slot = [0u8; INTENT_V2_SLOT_SIZE];
                file.read_exact_at(&mut slot, offset)?;
                if crc32c(&slot[0..508]) != u32::from_le_bytes(slot[508..512].try_into().unwrap()) {
                    return Err(CtlError::JournalCorrupt(format!("Intent CRC mismatch at offset {}", offset)));
                }
                offset += INTENT_V2_SLOT_SIZE as u64;
                continue;
            }

            let payload_len = u32::from_le_bytes(header[8..12].try_into().unwrap()) as u64;
            let pad_len = if version == VERSION_V2 {
                u16::from_le_bytes(header[6..8].try_into().unwrap()) as u64
            } else { 0 };
            let total = V1_HEADER_LEN as u64 + payload_len + pad_len;
            if total > remaining {
                return Err(CtlError::JournalCorrupt(format!("Truncated journal payload at offset {}", offset)));
            }
            if version == VERSION_V2 {
                if crc32c(&header[0..16]) != u32::from_le_bytes(header[16..20].try_into().unwrap()) {
                    return Err(CtlError::JournalCorrupt(format!("Payload header CRC mismatch at offset {}", offset)));
                }
            } else if version != VERSION_V1 {
                return Err(CtlError::JournalCorrupt(format!("Unsupported journal version {} at offset {}", version, offset)));
            }
            let mut payload = vec![0u8; payload_len as usize];
            file.read_exact_at(&mut payload, offset + V1_HEADER_LEN as u64)?;
            let stored_crc = u32::from_le_bytes(header[12..16].try_into().unwrap());
            if crc32c(&payload) != stored_crc {
                return Err(CtlError::JournalCorrupt(format!("Payload CRC mismatch at offset {}", offset)));
            }
            if version == VERSION_V2 && header[5] == RecordType::DedupTicket as u8 {
                let ticket: DedupTicketRecord = serde_json::from_slice(&payload).map_err(|e| {
                    CtlError::JournalCorrupt(format!("Corrupt DedupTicket at offset {}: {}", offset, e))
                })?;
                tickets.push(ticket);
            }
            offset += total;
        }
        if offset != wp {
            return Err(CtlError::JournalCorrupt(format!("Journal scan ended at {} before write_pos {}", offset, wp)));
        }
        Ok(tickets)
    }

    /// Recovers all durable settlement correction records from the journal.
    pub fn recover_corrections(&self) -> Result<Vec<SettlementCorrection>, CtlError> {
        let inner = self.inner.lock().unwrap();
        inner.scan_corrections()
    }

    pub fn current_seq(&self) -> u64 {
        let inner = self.inner.lock().unwrap();
        inner.journal_seq
    }

    pub fn path(&self) -> PathBuf {
        let inner = self.inner.lock().unwrap();
        inner.path.clone()
    }

    pub fn remaining_slots(&self) -> u64 {
        let inner = self.inner.lock().unwrap();
        if inner.current_capacity <= inner.write_pos {
            0
        } else {
            (inner.current_capacity - inner.write_pos) / (INTENT_V2_SLOT_SIZE as u64)
        }
    }

    pub fn is_full(&self) -> bool {
        self.remaining_slots() < 1
    }

    pub fn capacity(&self) -> u64 {
        let inner = self.inner.lock().unwrap();
        inner.current_capacity
    }
}

/// Helper function to prezero file from `from_len` to `target_capacity` using physical writes + fsync.
fn prezero_file(file: &File, from_len: u64, target_capacity: u64) -> Result<(), CtlError> {
    if from_len >= target_capacity {
        return Ok(());
    }
    let mut f = file.try_clone()?;
    f.seek(SeekFrom::Start(from_len))?;
    let zero_chunk = [0u8; 64 * 1024];
    let mut written = from_len;
    while written < target_capacity {
        let to_write = ((target_capacity - written).min(zero_chunk.len() as u64)) as usize;
        f.write_all(&zero_chunk[..to_write])?;
        written += to_write as u64;
    }
    f.sync_all()?;
    Ok(())
}

impl JournalInner {
    /// The single place that issues the journal `fdatasync` on the append paths.
    /// Under `cfg(test)` / `test-helpers` it consults the fault-injection hook and counts calls.
    #[inline]
    fn sync_data_checked(&self) -> std::io::Result<()> {
        #[cfg(any(test, feature = "test-helpers"))]
        {
            self.fault.sync_calls.fetch_add(1, AtomicOrdering::SeqCst);
            if self.fault.fail_sync.load(AtomicOrdering::SeqCst) {
                return Err(std::io::Error::other("injected journal sync_data failure"));
            }
        }
        self.file.sync_data()
    }

    /// Formats and writes fixed-layout binary intent record (v2) with zero heap allocation.
    /// Single pwrite at slot offset + single fdatasync (or O_DSYNC).
    /// Hot path NEVER grows file: if remaining slots < 1, returns RefusalReason::JournalFull equivalent.
    fn write_intent_v2(
        &mut self,
        order: &OrderSent,
        raw_tx_len: u32,
        raw_tx_keccak: [u8; 32],
    ) -> Result<(u64, bool, u64), CtlError> {
        // m1: never silently truncate identifiers that recovery must match exactly (a truncated
        // order_id could never be completed by its outcome -> permanently "open").
        if order.order_id.len() > MAX_ORDER_ID_LEN || order.lease_id.len() > MAX_ORDER_ID_LEN {
            return Err(CtlError::ProtocolViolation(format!(
                "order_id/lease_id longer than {} bytes cannot be journaled (order_id={} bytes, lease_id={} bytes)",
                MAX_ORDER_ID_LEN,
                order.order_id.len(),
                order.lease_id.len()
            )));
        }
        if order.tx_hash.len() > 66 {
            return Err(CtlError::ProtocolViolation(format!(
                "tx_hash longer than 66 bytes cannot be journaled ({} bytes)",
                order.tx_hash.len()
            )));
        }

        let slot_size = INTENT_V2_SLOT_SIZE as u64;

        // D3: Fail-closed check: hot path NEVER grows the file
        if self.write_pos + slot_size > self.current_capacity {
            return Err(CtlError::JournalFull);
        }

        let next_seq = self.journal_seq + 1;

        // Preallocated on stack: zero heap allocation!
        let mut slot_buf = [0u8; INTENT_V2_SLOT_SIZE];

        // Format v2 binary intent record
        slot_buf[0..4].copy_from_slice(&MAGIC);
        slot_buf[4] = VERSION_V2;
        slot_buf[5] = RecordType::Intent as u8;
        slot_buf[6..8].copy_from_slice(&0u16.to_le_bytes()); // reserved
        slot_buf[8..16].copy_from_slice(&order.seq.to_le_bytes());
        slot_buf[16..24].copy_from_slice(&next_seq.to_le_bytes());
        slot_buf[24..32].copy_from_slice(&order.ts_ms.to_le_bytes());
        slot_buf[32..40].copy_from_slice(&order.t_int_ns.to_le_bytes());
        slot_buf[40..48].copy_from_slice(&order.nonce.to_le_bytes());
        slot_buf[48..56].copy_from_slice(&order.quote_block.to_le_bytes());
        slot_buf[56..64].copy_from_slice(&order.head_block_at_send.to_le_bytes());
        slot_buf[64..80].copy_from_slice(&order.worst_case_wei.to_le_bytes());

        // order_id hash (32B) + len (2B) + bytes (up to 64B)
        let order_id_bytes = order.order_id.as_bytes();
        let order_id_len = (order_id_bytes.len().min(64)) as u16;
        let id_crc = crc32c(order_id_bytes);
        slot_buf[80..84].copy_from_slice(&id_crc.to_le_bytes());
        slot_buf[112..114].copy_from_slice(&order_id_len.to_le_bytes());
        slot_buf[114..114 + order_id_len as usize].copy_from_slice(&order_id_bytes[..order_id_len as usize]);

        // lease_id hash (32B) + len (2B) + bytes (up to 64B)
        let lease_id_bytes = order.lease_id.as_bytes();
        let lease_id_len = (lease_id_bytes.len().min(64)) as u16;
        let lease_crc = crc32c(lease_id_bytes);
        slot_buf[178..182].copy_from_slice(&lease_crc.to_le_bytes());
        slot_buf[210..212].copy_from_slice(&lease_id_len.to_le_bytes());
        slot_buf[212..212 + lease_id_len as usize].copy_from_slice(&lease_id_bytes[..lease_id_len as usize]);

        // tx_hash len (2B) + bytes (up to 66B)
        let tx_hash_bytes = order.tx_hash.as_bytes();
        let tx_hash_len = (tx_hash_bytes.len().min(66)) as u16;
        slot_buf[276..278].copy_from_slice(&tx_hash_len.to_le_bytes());
        slot_buf[278..278 + tx_hash_len as usize].copy_from_slice(&tx_hash_bytes[..tx_hash_len as usize]);

        // raw_tx len (4B) + raw_tx keccak256 (32B)  (m8 / D2)
        slot_buf[344..348].copy_from_slice(&raw_tx_len.to_le_bytes());
        slot_buf[348..380].copy_from_slice(&raw_tx_keccak);

        // CRC32C over bytes 0..508 placed at 508..512
        let record_crc = crc32c(&slot_buf[0..508]);
        slot_buf[508..512].copy_from_slice(&record_crc.to_le_bytes());

        // Single pwrite at slot offset
        self.file.write_all_at(&slot_buf, self.write_pos)?;

        // Single fdatasync (skipped if O_DSYNC mode). A failure here MUST propagate: the
        // intent is not durable, the position/seq do not advance, and the caller never sends.
        if !self.use_odsync {
            if let Err(e) = self.sync_data_checked() {
                // Best effort: do not leave a CRC-valid, non-durable intent in the slot.
                let _ = self.file.write_all_at(&[0u8; INTENT_V2_SLOT_SIZE], self.write_pos);
                return Err(e.into());
            }
        }

        self.write_pos += slot_size;
        self.journal_seq = next_seq;

        // Check if below low-water mark for background extender
        let remaining_bytes = self.current_capacity.saturating_sub(self.write_pos);
        let needs_extend = remaining_bytes < self.low_water_mark_bytes;
        let next_target = self.current_capacity + EXTENSION_CHUNK_BYTES;

        Ok((self.journal_seq, needs_extend, next_target))
    }

    /// Writes v2 outcome/abort record with 24-byte header and JSON payload (aux path).
    fn write_v2_payload_record(&mut self, record_type: RecordType, payload: &[u8]) -> Result<u64, CtlError> {
        let payload_len = payload.len() as u32;
        let payload_crc = crc32c(payload);

        // m10: pad the record so the NEXT record (an intent slot) starts on a 512-byte boundary and
        // never straddles a sector. The pad length lives in the CRC-protected reserved header
        // bytes 6..8 (legacy records have 0 there = no pad).
        let unpadded = V1_HEADER_LEN as u64 + payload_len as u64;
        let pad = (RECORD_ALIGN - ((self.write_pos + unpadded) % RECORD_ALIGN)) % RECORD_ALIGN;
        let total_bytes = unpadded + pad;

        let mut buf = vec![0u8; total_bytes as usize];
        buf[0..4].copy_from_slice(&MAGIC);
        buf[4] = VERSION_V2;
        buf[5] = record_type as u8;
        buf[6..8].copy_from_slice(&(pad as u16).to_le_bytes());
        buf[8..12].copy_from_slice(&payload_len.to_le_bytes());
        buf[12..16].copy_from_slice(&payload_crc.to_le_bytes());
        let header_crc = crc32c(&buf[0..16]);
        buf[16..20].copy_from_slice(&header_crc.to_le_bytes());
        buf[V1_HEADER_LEN..V1_HEADER_LEN + payload.len()].copy_from_slice(payload);

        if self.write_pos + total_bytes > self.current_capacity {
            return Err(CtlError::JournalFull);
        }

        // Single pwrite of header + payload + zero pad.
        self.file.write_all_at(&buf, self.write_pos)?;

        if !self.use_odsync {
            if let Err(e) = self.sync_data_checked() {
                // Best effort: do not leave a CRC-valid, non-durable payload record in the slot.
                let _ = self.file.write_all_at(&vec![0u8; total_bytes as usize], self.write_pos);
                return Err(e.into());
            }
        }

        self.write_pos += total_bytes;
        self.journal_seq += 1;

        Ok(self.journal_seq)
    }

    /// Scans the journal, checks CRC checksums, detects and repairs torn tails,
    /// and returns uncompleted intents if `return_open` is true.
    /// Dual format support: reads both v1 JSON records and v2 binary records.
    fn scan_and_recover(&mut self, return_open: bool) -> Result<Vec<OrderSent>, CtlError> {
        let file_len = self.file.metadata()?.len();
        self.current_capacity = file_len;

        let mut offset = 0u64;
        let mut intents: HashMap<String, OrderSent> = HashMap::new();
        let mut completed: HashSet<String> = HashSet::new();
        let mut seq = 0u64;

        while offset < file_len {
            let remaining = file_len - offset;
            if remaining < 4 {
                if !self.is_all_zeros_to_end(offset, file_len)? {
                    return Err(CtlError::JournalCorrupt(format!(
                        "Truncated magic at offset {} (fail-closed against non-zero tail)",
                        offset
                    )));
                }
                break;
            }

            let mut magic_buf = [0u8; 4];
            self.file.read_exact_at(&mut magic_buf, offset)?;

            // Check if this is unwritten prezeroed space
            if magic_buf == [0, 0, 0, 0] {
                // Must verify that EVERYTHING to the end of the file is zero;
                // otherwise a zeroed head or zeroed middle record would cause recovery
                // to truncate early and overwrite uncompleted orders.
                if !self.is_all_zeros_to_end(offset + 4, file_len)? {
                    return Err(CtlError::JournalCorrupt(format!(
                        "Non-zero data found after all-zero magic at offset {} (fail-closed against zeroed head/middle)",
                        offset
                    )));
                }
                // Reached end of valid written records in preallocated file
                break;
            }

            // Verify Magic
            if magic_buf != MAGIC {
                return Err(CtlError::JournalCorrupt(format!(
                    "Invalid magic {:?} at offset {}",
                    magic_buf, offset
                )));
            }

            // Read version at offset + 4
            if remaining < 5 {
                return Err(CtlError::JournalCorrupt(format!(
                    "Truncated record header (missing version) at offset {}",
                    offset
                )));
            }
            let mut ver_buf = [0u8; 1];
            self.file.read_exact_at(&mut ver_buf, offset + 4)?;
            let version = ver_buf[0];

            if version == VERSION_V1 {
                // Legacy v1 record (24 byte header + JSON payload)
                if remaining < V1_HEADER_LEN as u64 {
                    return Err(CtlError::JournalCorrupt(format!(
                        "Truncated v1 header at offset {}",
                        offset
                    )));
                }

                let mut header_buf = [0u8; V1_HEADER_LEN];
                self.file.read_exact_at(&mut header_buf, offset)?;

                let mut header_hasher = Crc32FastHasher::new();
                header_hasher.update(&header_buf[0..16]);
                let expected_header_crc = header_hasher.finalize();
                let stored_header_crc = u32::from_le_bytes(header_buf[16..20].try_into().unwrap());

                if expected_header_crc != stored_header_crc {
                    return Err(CtlError::JournalCorrupt(format!(
                        "Header CRC mismatch at offset {}",
                        offset
                    )));
                }

                let record_type_raw = header_buf[5];
                let payload_len = u32::from_le_bytes(header_buf[8..12].try_into().unwrap()) as u64;
                let stored_payload_crc = u32::from_le_bytes(header_buf[12..16].try_into().unwrap());

                if offset + V1_HEADER_LEN as u64 + payload_len > file_len {
                    return Err(CtlError::JournalCorrupt(format!(
                        "Truncated v1 payload at offset {}",
                        offset
                    )));
                }

                let mut payload = vec![0u8; payload_len as usize];
                self.file.read_exact_at(&mut payload, offset + V1_HEADER_LEN as u64)?;

                let mut payload_hasher = Crc32FastHasher::new();
                payload_hasher.update(&payload);
                let computed_payload_crc = payload_hasher.finalize();

                if computed_payload_crc != stored_payload_crc {
                    return Err(CtlError::JournalCorrupt(format!(
                        "Payload CRC mismatch at offset {}",
                        offset
                    )));
                }

                seq += 1;
                match record_type_raw {
                    1 => {
                        let order = serde_json::from_slice::<OrderSent>(&payload).map_err(|e| {
                            CtlError::JournalCorrupt(format!(
                                "Failed to parse v1 OrderSent at offset {}: {}",
                                offset, e
                            ))
                        })?;
                        intents.insert(order.order_id.clone(), order);
                    }
                    2 => {
                        let outcome = serde_json::from_slice::<OutcomePayload>(&payload).map_err(|e| {
                            CtlError::JournalCorrupt(format!(
                                "Failed to parse v1 OutcomePayload at offset {}: {}",
                                offset, e
                            ))
                        })?;
                        completed.insert(outcome.order_id);
                    }
                    3 => {
                        let aborted = serde_json::from_slice::<AbortedPayload>(&payload).map_err(|e| {
                            CtlError::JournalCorrupt(format!(
                                "Failed to parse v1 AbortedPayload at offset {}: {}",
                                offset, e
                            ))
                        })?;
                        completed.insert(aborted.order_id);
                    }
                    _ => {
                        return Err(CtlError::JournalCorrupt(format!(
                            "Unknown v1 record type {} at offset {}",
                            record_type_raw, offset
                        )));
                    }
                }

                offset += V1_HEADER_LEN as u64 + payload_len;
            } else if version == VERSION_V2 {
                // v2 record
                let mut type_buf = [0u8; 1];
                self.file.read_exact_at(&mut type_buf, offset + 5)?;
                let record_type_raw = type_buf[0];
                let record_type = RecordType::from_u8(record_type_raw).ok_or_else(|| {
                    CtlError::JournalCorrupt(format!(
                        "Unknown v2 record type {} at offset {}",
                        record_type_raw, offset
                    ))
                })?;

                match record_type {
                    RecordType::Intent => {
                        // v2 Intent record: fixed 512-byte layout!
                        if remaining < INTENT_V2_SLOT_SIZE as u64 {
                            return Err(CtlError::JournalCorrupt(format!(
                                "Truncated v2 intent slot at offset {}",
                                offset
                            )));
                        }

                        let mut slot = [0u8; INTENT_V2_SLOT_SIZE];
                        self.file.read_exact_at(&mut slot, offset)?;

                        let computed_crc = crc32c(&slot[0..508]);
                        let stored_crc = u32::from_le_bytes(slot[508..512].try_into().unwrap());

                        if computed_crc != stored_crc {
                            return Err(CtlError::JournalCorrupt(format!(
                                "V2 Intent CRC32C mismatch at offset {}",
                                offset
                            )));
                        }

                        // Decode valid v2 Intent record
                        let order_seq = u64::from_le_bytes(slot[8..16].try_into().unwrap());
                        let journal_seq_val = u64::from_le_bytes(slot[16..24].try_into().unwrap());
                        let ts_ms = u64::from_le_bytes(slot[24..32].try_into().unwrap());
                        let t_int_ns = u64::from_le_bytes(slot[32..40].try_into().unwrap());
                        let nonce = u64::from_le_bytes(slot[40..48].try_into().unwrap());
                        let quote_block = u64::from_le_bytes(slot[48..56].try_into().unwrap());
                        let head_block_at_send = u64::from_le_bytes(slot[56..64].try_into().unwrap());
                        let worst_case_wei = u128::from_le_bytes(slot[64..80].try_into().unwrap());

                        let order_id_len = (u16::from_le_bytes(slot[112..114].try_into().unwrap()) as usize).min(64);
                        let order_id = String::from_utf8_lossy(&slot[114..114 + order_id_len]).to_string();

                        let lease_id_len = (u16::from_le_bytes(slot[210..212].try_into().unwrap()) as usize).min(64);
                        let lease_id = String::from_utf8_lossy(&slot[212..212 + lease_id_len]).to_string();

                        let tx_hash_len = (u16::from_le_bytes(slot[276..278].try_into().unwrap()) as usize).min(66);
                        let tx_hash = String::from_utf8_lossy(&slot[278..278 + tx_hash_len]).to_string();

                        let order = OrderSent {
                            msg_type: "order_sent".to_string(),
                            seq: order_seq,
                            ts_ms,
                            order_id: order_id.clone(),
                            lease_id,
                            nonce,
                            tx_hash,
                            worst_case_wei,
                            quote_block,
                            head_block_at_send,
                            journal_seq: journal_seq_val,
                            t_int_ns,
                            classification: None,
                        };

                        intents.insert(order_id, order);
                        seq = journal_seq_val.max(seq + 1);
                        offset += INTENT_V2_SLOT_SIZE as u64;
                    }
                    RecordType::Outcome
                    | RecordType::Aborted
                    | RecordType::Audit
                    | RecordType::Correction
                    | RecordType::OutcomeAck
                    | RecordType::DedupTicket => {
                        // v2 payload record (Outcome, Aborted, Audit, Correction, OutcomeAck, DedupTicket)
                        if remaining < V1_HEADER_LEN as u64 {
                            return Err(CtlError::JournalCorrupt(format!(
                                "Truncated v2 payload record header at offset {}",
                                offset
                            )));
                        }

                        let mut header_buf = [0u8; V1_HEADER_LEN];
                        self.file.read_exact_at(&mut header_buf, offset)?;

                        let expected_header_crc = crc32c(&header_buf[0..16]);
                        let stored_header_crc = u32::from_le_bytes(header_buf[16..20].try_into().unwrap());

                        if expected_header_crc != stored_header_crc {
                            return Err(CtlError::JournalCorrupt(format!(
                                "V2 payload record header CRC mismatch at offset {}",
                                offset
                            )));
                        }

                        let payload_len = u32::from_le_bytes(header_buf[8..12].try_into().unwrap()) as u64;
                        let pad_len = u16::from_le_bytes(header_buf[6..8].try_into().unwrap()) as u64;
                        let stored_payload_crc = u32::from_le_bytes(header_buf[12..16].try_into().unwrap());

                        if offset + V1_HEADER_LEN as u64 + payload_len + pad_len > file_len {
                            return Err(CtlError::JournalCorrupt(format!(
                                "Truncated v2 payload record at offset {}",
                                offset
                            )));
                        }

                        let mut payload = vec![0u8; payload_len as usize];
                        self.file.read_exact_at(&mut payload, offset + V1_HEADER_LEN as u64)?;

                        let computed_payload_crc = crc32c(&payload);
                        if computed_payload_crc != stored_payload_crc {
                            return Err(CtlError::JournalCorrupt(format!(
                                "V2 payload record payload CRC mismatch at offset {}",
                                offset
                            )));
                        }

                        seq += 1;
                        match record_type {
                            RecordType::Outcome => {
                                let outcome = serde_json::from_slice::<OutcomePayload>(&payload).map_err(|e| {
                                    CtlError::JournalCorrupt(format!(
                                        "Failed to parse OutcomePayload at offset {}: {}",
                                        offset, e
                                    ))
                                })?;
                                completed.insert(outcome.order_id);
                            }
                            RecordType::Aborted => {
                                let aborted = serde_json::from_slice::<AbortedPayload>(&payload).map_err(|e| {
                                    CtlError::JournalCorrupt(format!(
                                        "Failed to parse AbortedPayload at offset {}: {}",
                                        offset, e
                                    ))
                                })?;
                                completed.insert(aborted.order_id);
                            }
                            RecordType::Audit | RecordType::DedupTicket => {
                                // Audit / DedupTicket record: does not mark order completed
                            }
                            RecordType::Correction => {
                                let correction = serde_json::from_slice::<SettlementCorrection>(&payload).map_err(|e| {
                                    CtlError::JournalCorrupt(format!(
                                        "Failed to parse SettlementCorrection at offset {}: {}",
                                        offset, e
                                    ))
                                })?;
                                if let Some(order) = intents.get_mut(&correction.order_id) {
                                    order.worst_case_wei = order.worst_case_wei.min(correction.corrected_gas_wei); // decrease-only on replay
                                }
                            }
                            RecordType::OutcomeAck => {
                                let _ack = serde_json::from_slice::<OutcomeAckPayload>(&payload).map_err(|e| {
                                    CtlError::JournalCorrupt(format!(
                                        "Failed to parse OutcomeAckPayload at offset {}: {}",
                                        offset, e
                                    ))
                                })?;
                            }
                            RecordType::Intent => unreachable!(),
                        }

                        offset += V1_HEADER_LEN as u64 + payload_len + pad_len;
                    }
                }
            } else {
                return Err(CtlError::JournalCorrupt(format!(
                    "Unknown journal record version {} at offset {}",
                    version, offset
                )));
            }
        }

        self.write_pos = offset;
        self.journal_seq = seq;

        if return_open {
            let mut open_orders: Vec<OrderSent> = intents
                .into_iter()
                .filter(|(id, _)| !completed.contains(id))
                .map(|(_, v)| v)
                .collect();
            open_orders.sort_by_key(|o| o.seq);
            Ok(open_orders)
        } else {
            Ok(Vec::new())
        }
    }

    /// Scans the journal and returns all valid SettlementCorrection records.
    fn scan_corrections(&self) -> Result<Vec<SettlementCorrection>, CtlError> {
        let file_len = self.file.metadata()?.len();
        scan_corrections_file(&self.file, file_len)
    }

    /// Verifies that all bytes from `from` up to `file_len` are zero (0u8).
    /// Used when encountering an all-zero magic to ensure no valid or corrupted records
    /// exist after a zero gap (fail-closed against zeroed head or zeroed middle records).
    fn is_all_zeros_to_end(&self, from: u64, file_len: u64) -> Result<bool, CtlError> {
        is_all_zeros_to_end_file(&self.file, from, file_len)
    }
}

/// Scans a journal file descriptor and returns all valid SettlementCorrection records.
pub fn scan_corrections_file(file: &File, file_len: u64) -> Result<Vec<SettlementCorrection>, CtlError> {
    let mut offset = 0u64;
    let mut corrections = Vec::new();

    while offset < file_len {
        let remaining = file_len - offset;
        if remaining < 4 {
            if !is_all_zeros_to_end_file(file, offset, file_len)? {
                return Err(CtlError::JournalCorrupt(format!(
                    "Truncated magic at offset {} (fail-closed against non-zero tail)",
                    offset
                )));
            }
            break;
        }

        let mut magic_buf = [0u8; 4];
        file.read_exact_at(&mut magic_buf, offset)?;

        if magic_buf == [0, 0, 0, 0] {
            if !is_all_zeros_to_end_file(file, offset + 4, file_len)? {
                return Err(CtlError::JournalCorrupt(format!(
                    "Non-zero data found after all-zero magic at offset {}",
                    offset
                )));
            }
            break;
        }

        if magic_buf != MAGIC {
            return Err(CtlError::JournalCorrupt(format!(
                "Invalid magic {:?} at offset {}",
                magic_buf, offset
            )));
        }

        if remaining < 5 {
            return Err(CtlError::JournalCorrupt(format!(
                "Truncated record header (missing version) at offset {}",
                offset
            )));
        }
        let mut ver_buf = [0u8; 1];
        file.read_exact_at(&mut ver_buf, offset + 4)?;
        let version = ver_buf[0];

        if version == VERSION_V1 {
            if remaining < V1_HEADER_LEN as u64 {
                return Err(CtlError::JournalCorrupt(format!(
                    "Truncated v1 header at offset {}",
                    offset
                )));
            }
            let mut header_buf = [0u8; V1_HEADER_LEN];
            file.read_exact_at(&mut header_buf, offset)?;

            let mut header_hasher = Crc32FastHasher::new();
            header_hasher.update(&header_buf[0..16]);
            let expected_header_crc = header_hasher.finalize();
            let stored_header_crc = u32::from_le_bytes(header_buf[16..20].try_into().unwrap());
            if expected_header_crc != stored_header_crc {
                return Err(CtlError::JournalCorrupt(format!(
                    "V1 header CRC mismatch at offset {}",
                    offset
                )));
            }

            let payload_len = u32::from_le_bytes(header_buf[8..12].try_into().unwrap()) as u64;
            let stored_payload_crc = u32::from_le_bytes(header_buf[12..16].try_into().unwrap());
            if offset + V1_HEADER_LEN as u64 + payload_len > file_len {
                return Err(CtlError::JournalCorrupt(format!(
                    "Truncated v1 payload at offset {}",
                    offset
                )));
            }

            let mut payload = vec![0u8; payload_len as usize];
            file.read_exact_at(&mut payload, offset + V1_HEADER_LEN as u64)?;
            let mut payload_hasher = Crc32FastHasher::new();
            payload_hasher.update(&payload);
            let computed_payload_crc = payload_hasher.finalize();
            if computed_payload_crc != stored_payload_crc {
                return Err(CtlError::JournalCorrupt(format!(
                    "V1 payload CRC mismatch at offset {}",
                    offset
                )));
            }

            offset += V1_HEADER_LEN as u64 + payload_len;
        } else if version == VERSION_V2 {
            let mut type_buf = [0u8; 1];
            file.read_exact_at(&mut type_buf, offset + 5)?;
            let record_type_raw = type_buf[0];
            let record_type = RecordType::from_u8(record_type_raw).ok_or_else(|| {
                CtlError::JournalCorrupt(format!(
                    "Unknown v2 record type {} at offset {}",
                    record_type_raw, offset
                ))
            })?;

            match record_type {
                RecordType::Intent => {
                    if remaining < INTENT_V2_SLOT_SIZE as u64 {
                        return Err(CtlError::JournalCorrupt(format!(
                            "Truncated v2 intent slot at offset {}",
                            offset
                        )));
                    }
                    let mut slot = [0u8; INTENT_V2_SLOT_SIZE];
                    file.read_exact_at(&mut slot, offset)?;
                    let computed_crc = crc32c(&slot[0..508]);
                    let stored_crc = u32::from_le_bytes(slot[508..512].try_into().unwrap());
                    if computed_crc != stored_crc {
                        return Err(CtlError::JournalCorrupt(format!(
                            "V2 Intent CRC32C mismatch at offset {}",
                            offset
                        )));
                    }
                    offset += INTENT_V2_SLOT_SIZE as u64;
                }
                RecordType::Outcome
                | RecordType::Aborted
                | RecordType::Audit
                | RecordType::Correction
                | RecordType::OutcomeAck
                | RecordType::DedupTicket => {
                    if remaining < V1_HEADER_LEN as u64 {
                        return Err(CtlError::JournalCorrupt(format!(
                            "Truncated v2 payload record header at offset {}",
                            offset
                        )));
                    }
                    let mut header_buf = [0u8; V1_HEADER_LEN];
                    file.read_exact_at(&mut header_buf, offset)?;

                    let expected_header_crc = crc32c(&header_buf[0..16]);
                    let stored_header_crc = u32::from_le_bytes(header_buf[16..20].try_into().unwrap());
                    if expected_header_crc != stored_header_crc {
                        return Err(CtlError::JournalCorrupt(format!(
                            "V2 header CRC mismatch at offset {}",
                            offset
                        )));
                    }

                    let payload_len = u32::from_le_bytes(header_buf[8..12].try_into().unwrap()) as u64;
                    let pad_len = u16::from_le_bytes(header_buf[6..8].try_into().unwrap()) as u64;
                    let stored_payload_crc = u32::from_le_bytes(header_buf[12..16].try_into().unwrap());

                    if offset + V1_HEADER_LEN as u64 + payload_len + pad_len > file_len {
                        return Err(CtlError::JournalCorrupt(format!(
                            "Truncated v2 payload record at offset {}",
                            offset
                        )));
                    }

                    let mut payload = vec![0u8; payload_len as usize];
                    file.read_exact_at(&mut payload, offset + V1_HEADER_LEN as u64)?;

                    let computed_payload_crc = crc32c(&payload);
                    if computed_payload_crc != stored_payload_crc {
                        return Err(CtlError::JournalCorrupt(format!(
                            "V2 payload CRC mismatch at offset {}",
                            offset
                        )));
                    }

                    if record_type == RecordType::Correction {
                        let c = serde_json::from_slice::<SettlementCorrection>(&payload).map_err(|e| {
                            CtlError::JournalCorrupt(format!(
                                "Failed to parse SettlementCorrection at offset {}: {}",
                                offset, e
                            ))
                        })?;
                        corrections.push(c);
                    }

                    offset += V1_HEADER_LEN as u64 + payload_len + pad_len;
                }
            }
        } else {
            return Err(CtlError::JournalCorrupt(format!(
                "Unknown journal version {} at offset {}",
                version, offset
            )));
        }
    }

    Ok(corrections)
}

/// Tail check mirroring the recovery scan's decision at the first byte past the last parsed record:
/// all-zero magic -> everything to EOF must be zero; non-magic bytes -> must contain no valid magic
/// (torn-tail garbage); a valid magic here means an unparsed record -> NOT clean.
pub fn tail_is_clean(file: &File, from: u64, file_len: u64) -> Result<bool, CtlError> {
    if from + 4 > file_len {
        return Ok(true);
    }
    let mut magic_buf = [0u8; 4];
    file.read_exact_at(&mut magic_buf, from)?;
    if magic_buf == [0, 0, 0, 0] {
        is_all_zeros_to_end_file(file, from + 4, file_len)
    } else if magic_buf != MAGIC {
        is_clean_tail_file(file, from + 4, file_len)
    } else {
        Ok(false)
    }
}

/// Verifies that all bytes from `from` up to `file_len` are zero (0u8).
pub fn is_all_zeros_to_end_file(file: &File, from: u64, file_len: u64) -> Result<bool, CtlError> {
    let mut offset = from;
    let mut buf = [0u8; 64 * 1024];
    static ZERO_CHUNK: [u8; 64 * 1024] = [0u8; 64 * 1024];
    while offset < file_len {
        let chunk = ((file_len - offset).min(buf.len() as u64)) as usize;
        file.read_exact_at(&mut buf[..chunk], offset)?;
        if buf[..chunk] != ZERO_CHUNK[..chunk] {
            return Ok(false);
        }
        offset += chunk as u64;
    }
    Ok(true)
}

/// Checks if trailing bytes until EOF contain no valid magic.
pub fn is_clean_tail_file(file: &File, from: u64, file_len: u64) -> Result<bool, CtlError> {
    let mut offset = from;
    let mut buf = [0u8; 64 * 1024];
    while offset < file_len {
        let chunk = ((file_len - offset).min(buf.len() as u64)) as usize;
        file.read_exact_at(&mut buf[..chunk], offset)?;
        for w in buf[..chunk].windows(4) {
            if w == MAGIC {
                return Ok(false);
            }
        }
        let advance = if offset + (chunk as u64) < file_len && chunk > 3 {
            chunk - 3
        } else {
            chunk
        };
        offset += advance as u64;
    }
    Ok(true)
}

/// Helper: scans a file descriptor up to `file_len` for open orders, verifying CRC integrity
/// and fail-closed all-zeros check. Runs completely OUTSIDE the inner journal mutex.
pub fn scan_open_orders_from_file(file: &File, file_len: u64) -> Result<Vec<OrderSent>, CtlError> {
    Ok(scan_journal_state(file, file_len)?.open_orders)
}

/// Scans journal records in the range [from, bound) from `file`, accumulating into
/// intents, completed, outcome_msgs, and acked.
pub fn scan_records_range(
    file: &File,
    offset: u64,
    bound: u64,
    intents: &mut HashMap<String, OrderSent>,
    completed: &mut HashSet<String>,
    outcome_msgs: &mut Vec<(String, String)>,
    acked: &mut HashSet<String>,
) -> Result<u64, CtlError> {
    scan_records_range_impl(file, offset, bound, intents, completed, outcome_msgs, acked, false, None)
}

#[allow(clippy::too_many_arguments)] // Retains the public scanner's accumulator shape plus one scan policy.
fn scan_records_range_impl(
    file: &File,
    mut offset: u64,
    bound: u64,
    intents: &mut HashMap<String, OrderSent>,
    completed: &mut HashSet<String>,
    outcome_msgs: &mut Vec<(String, String)>,
    acked: &mut HashSet<String>,
    zero_is_corrupt: bool,
    lock_probe: Option<Arc<dyn Fn() + Send + Sync>>,
) -> Result<u64, CtlError> {
    if let Some(probe) = lock_probe {
        probe();
    }
    while offset < bound {
        let remaining = bound - offset;
        if remaining < 4 {
            if !is_all_zeros_to_end_file(file, offset, bound)? {
                return Err(CtlError::JournalCorrupt(format!(
                    "Truncated magic at offset {} (fail-closed against non-zero tail)",
                    offset
                )));
            }
            break;
        }

        let mut magic_buf = [0u8; 4];
        file.read_exact_at(&mut magic_buf, offset)?;

        if magic_buf == [0, 0, 0, 0] {
            if zero_is_corrupt {
                return Err(CtlError::JournalCorrupt(format!(
                    "All-zero magic inside write_pos at offset {} (fail-closed against zeroed record)",
                    offset
                )));
            }
            if !is_all_zeros_to_end_file(file, offset + 4, bound)? {
                return Err(CtlError::JournalCorrupt(format!(
                    "Non-zero data found after all-zero magic at offset {} (fail-closed against zeroed head/middle)",
                    offset
                )));
            }
            break;
        }

        if magic_buf != MAGIC {
            return Err(CtlError::JournalCorrupt(format!(
                "Invalid magic {:?} at offset {}",
                magic_buf, offset
            )));
        }

        if remaining < 5 {
            return Err(CtlError::JournalCorrupt(format!(
                "Truncated record header (missing version) at offset {}",
                offset
            )));
        }
        let mut ver_buf = [0u8; 1];
        file.read_exact_at(&mut ver_buf, offset + 4)?;
        let version = ver_buf[0];

        if version == VERSION_V1 {
            if remaining < V1_HEADER_LEN as u64 {
                return Err(CtlError::JournalCorrupt(format!(
                    "Truncated v1 header at offset {}",
                    offset
                )));
            }
            let mut header_buf = [0u8; V1_HEADER_LEN];
            file.read_exact_at(&mut header_buf, offset)?;

            let mut header_hasher = Crc32FastHasher::new();
            header_hasher.update(&header_buf[0..16]);
            let expected_header_crc = header_hasher.finalize();
            let stored_header_crc = u32::from_le_bytes(header_buf[16..20].try_into().unwrap());

            if expected_header_crc != stored_header_crc {
                return Err(CtlError::JournalCorrupt(format!(
                    "Header CRC mismatch at offset {}",
                    offset
                )));
            }

            let record_type_raw = header_buf[5];
            let payload_len = u32::from_le_bytes(header_buf[8..12].try_into().unwrap()) as u64;
            let stored_payload_crc = u32::from_le_bytes(header_buf[12..16].try_into().unwrap());

            if offset + V1_HEADER_LEN as u64 + payload_len > bound {
                return Err(CtlError::JournalCorrupt(format!(
                    "Truncated v1 payload at offset {}",
                    offset
                )));
            }

            let mut payload = vec![0u8; payload_len as usize];
            file.read_exact_at(&mut payload, offset + V1_HEADER_LEN as u64)?;

            let mut payload_hasher = Crc32FastHasher::new();
            payload_hasher.update(&payload);
            let computed_payload_crc = payload_hasher.finalize();

            if computed_payload_crc != stored_payload_crc {
                return Err(CtlError::JournalCorrupt(format!(
                    "Payload CRC mismatch at offset {}",
                    offset
                )));
            }

            match record_type_raw {
                1 => {
                    let order = serde_json::from_slice::<OrderSent>(&payload).map_err(|e| {
                        CtlError::JournalCorrupt(format!(
                            "Failed to parse v1 OrderSent at offset {}: {}",
                            offset, e
                        ))
                    })?;
                    intents.insert(order.order_id.clone(), order);
                }
                2 => {
                    let outcome = serde_json::from_slice::<OutcomePayload>(&payload).map_err(|e| {
                        CtlError::JournalCorrupt(format!(
                            "Failed to parse v1 OutcomePayload at offset {}: {}",
                            offset, e
                        ))
                    })?;
                    completed.insert(outcome.order_id);
                }
                3 => {
                    let aborted = serde_json::from_slice::<AbortedPayload>(&payload).map_err(|e| {
                        CtlError::JournalCorrupt(format!(
                            "Failed to parse v1 AbortedPayload at offset {}: {}",
                            offset, e
                        ))
                    })?;
                    completed.insert(aborted.order_id);
                }
                _ => {
                    return Err(CtlError::JournalCorrupt(format!(
                        "Unknown v1 record type {} at offset {}",
                        record_type_raw, offset
                    )));
                }
            }

            offset += V1_HEADER_LEN as u64 + payload_len;
        } else if version == VERSION_V2 {
            let mut type_buf = [0u8; 1];
            file.read_exact_at(&mut type_buf, offset + 5)?;
            let record_type_raw = type_buf[0];
            let record_type = RecordType::from_u8(record_type_raw).ok_or_else(|| {
                CtlError::JournalCorrupt(format!(
                    "Unknown v2 record type {} at offset {}",
                    record_type_raw, offset
                ))
            })?;

            match record_type {
                RecordType::Intent => {
                    if remaining < INTENT_V2_SLOT_SIZE as u64 {
                        return Err(CtlError::JournalCorrupt(format!(
                            "Truncated v2 intent slot at offset {}",
                            offset
                        )));
                    }

                    let mut slot = [0u8; INTENT_V2_SLOT_SIZE];
                    file.read_exact_at(&mut slot, offset)?;

                    let computed_crc = crc32c(&slot[0..508]);
                    let stored_crc = u32::from_le_bytes(slot[508..512].try_into().unwrap());

                    if computed_crc != stored_crc {
                        return Err(CtlError::JournalCorrupt(format!(
                            "V2 Intent CRC32C mismatch at offset {}",
                            offset
                        )));
                    }

                    let order_seq = u64::from_le_bytes(slot[8..16].try_into().unwrap());
                    let journal_seq_val = u64::from_le_bytes(slot[16..24].try_into().unwrap());
                    let ts_ms = u64::from_le_bytes(slot[24..32].try_into().unwrap());
                    let t_int_ns = u64::from_le_bytes(slot[32..40].try_into().unwrap());
                    let nonce = u64::from_le_bytes(slot[40..48].try_into().unwrap());
                    let quote_block = u64::from_le_bytes(slot[48..56].try_into().unwrap());
                    let head_block_at_send = u64::from_le_bytes(slot[56..64].try_into().unwrap());
                    let worst_case_wei = u128::from_le_bytes(slot[64..80].try_into().unwrap());

                    let order_id_len = (u16::from_le_bytes(slot[112..114].try_into().unwrap()) as usize).min(64);
                    let order_id = String::from_utf8_lossy(&slot[114..114 + order_id_len]).to_string();

                    let lease_id_len = (u16::from_le_bytes(slot[210..212].try_into().unwrap()) as usize).min(64);
                    let lease_id = String::from_utf8_lossy(&slot[212..212 + lease_id_len]).to_string();

                    let tx_hash_len = (u16::from_le_bytes(slot[276..278].try_into().unwrap()) as usize).min(66);
                    let tx_hash = String::from_utf8_lossy(&slot[278..278 + tx_hash_len]).to_string();

                    let order = OrderSent {
                        msg_type: "order_sent".to_string(),
                        seq: order_seq,
                        ts_ms,
                        order_id: order_id.clone(),
                        lease_id,
                        nonce,
                        tx_hash,
                        worst_case_wei,
                        quote_block,
                        head_block_at_send,
                        journal_seq: journal_seq_val,
                        t_int_ns,
                        classification: None,
                    };

                    intents.insert(order_id, order);
                    offset += INTENT_V2_SLOT_SIZE as u64;
                }
                RecordType::Outcome
                | RecordType::Aborted
                | RecordType::Audit
                | RecordType::Correction
                | RecordType::OutcomeAck
                | RecordType::DedupTicket => {
                    if remaining < V1_HEADER_LEN as u64 {
                        return Err(CtlError::JournalCorrupt(format!(
                            "Truncated v2 payload record header at offset {}",
                            offset
                        )));
                    }

                    let mut header_buf = [0u8; V1_HEADER_LEN];
                    file.read_exact_at(&mut header_buf, offset)?;

                    let expected_header_crc = crc32c(&header_buf[0..16]);
                    let stored_header_crc = u32::from_le_bytes(header_buf[16..20].try_into().unwrap());

                    if expected_header_crc != stored_header_crc {
                        return Err(CtlError::JournalCorrupt(format!(
                            "V2 payload record header CRC mismatch at offset {}",
                            offset
                        )));
                    }

                    let payload_len = u32::from_le_bytes(header_buf[8..12].try_into().unwrap()) as u64;
                    let pad_len = u16::from_le_bytes(header_buf[6..8].try_into().unwrap()) as u64;
                    let stored_payload_crc = u32::from_le_bytes(header_buf[12..16].try_into().unwrap());

                    if offset + V1_HEADER_LEN as u64 + payload_len + pad_len > bound {
                        return Err(CtlError::JournalCorrupt(format!(
                            "Truncated v2 payload record at offset {}",
                            offset
                        )));
                    }

                    let mut payload = vec![0u8; payload_len as usize];
                    file.read_exact_at(&mut payload, offset + V1_HEADER_LEN as u64)?;

                    let computed_payload_crc = crc32c(&payload);
                    if computed_payload_crc != stored_payload_crc {
                        return Err(CtlError::JournalCorrupt(format!(
                            "V2 payload record payload CRC mismatch at offset {}",
                            offset
                        )));
                    }

                    match record_type {
                        RecordType::Outcome => {
                            let outcome = serde_json::from_slice::<OutcomePayload>(&payload).map_err(|e| {
                                CtlError::JournalCorrupt(format!(
                                    "Failed to parse OutcomePayload at offset {}: {}",
                                    offset, e
                                ))
                            })?;
                            if let Some(m) = outcome.msg {
                                outcome_msgs.push((outcome.order_id.clone(), m));
                            }
                            completed.insert(outcome.order_id);
                        }
                        RecordType::OutcomeAck => {
                            let ack = serde_json::from_slice::<OutcomeAckPayload>(&payload).map_err(|e| {
                                CtlError::JournalCorrupt(format!(
                                    "Failed to parse OutcomeAckPayload at offset {}: {}",
                                    offset, e
                                ))
                            })?;
                            acked.insert(ack.order_id);
                        }
                        RecordType::Aborted => {
                            let aborted = serde_json::from_slice::<AbortedPayload>(&payload).map_err(|e| {
                                CtlError::JournalCorrupt(format!(
                                    "Failed to parse AbortedPayload at offset {}: {}",
                                    offset, e
                                ))
                            })?;
                            completed.insert(aborted.order_id);
                        }
                        RecordType::Correction => {
                            let correction = serde_json::from_slice::<SettlementCorrection>(&payload).map_err(|e| {
                                CtlError::JournalCorrupt(format!(
                                    "Failed to parse SettlementCorrection at offset {}: {}",
                                    offset, e
                                ))
                            })?;
                            if let Some(order) = intents.get_mut(&correction.order_id) {
                                order.worst_case_wei = order.worst_case_wei.min(correction.corrected_gas_wei); // decrease-only on replay
                            }
                        }
                        RecordType::Audit | RecordType::DedupTicket => {
                            // Audit / DedupTicket record: does not mark order completed
                        }
                        RecordType::Intent => unreachable!(),
                    }

                    offset += V1_HEADER_LEN as u64 + payload_len + pad_len;
                }
            }
        } else {
            return Err(CtlError::JournalCorrupt(format!(
                "Unknown journal record version {} at offset {}",
                version, offset
            )));
        }
    }
    Ok(offset)
}

/// Builds the final JournalScan from accumulated parsed intents, completions, outcomes, and ACKs.
pub fn build_scan_result(
    intents: HashMap<String, OrderSent>,
    completed: &HashSet<String>,
    mut outcome_msgs: Vec<(String, String)>,
    acked: &HashSet<String>,
) -> JournalScan {
    let mut open_orders: Vec<OrderSent> = intents
        .into_iter()
        .filter(|(id, _)| !completed.contains(id))
        .map(|(_, v)| v)
        .collect();
    open_orders.sort_by_key(|o| o.seq);
    outcome_msgs.retain(|(id, _)| !acked.contains(id));
    JournalScan { open_orders, unacked_outcomes: outcome_msgs }
}

/// Same scan, additionally returning the unacked outcomes (original messages, journal order).
pub fn scan_journal_state(file: &File, file_len: u64) -> Result<JournalScan, CtlError> {
    let mut intents = HashMap::new();
    let mut completed = HashSet::new();
    let mut outcome_msgs = Vec::new();
    let mut acked = HashSet::new();
    scan_records_range(file, 0, file_len, &mut intents, &mut completed, &mut outcome_msgs, &mut acked)?;
    Ok(build_scan_result(intents, &completed, outcome_msgs, &acked))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_unit_m1_scan_and_recover_rejects_unknown_v2_type() {
        use std::os::unix::fs::PermissionsExt;
        let temp_dir = tempfile::tempdir().unwrap();
        let sec_dir = temp_dir.path().join("secure");
        std::fs::create_dir_all(&sec_dir).unwrap();
        std::fs::set_permissions(&sec_dir, std::fs::Permissions::from_mode(0o700)).unwrap();
        let path = sec_dir.join("unit_m1.bin");
        let options = JournalOptions {
            capacity: 64 * 1024,
            use_odsync: false,
            enable_bg_extender: false,
            low_water_mark_slots: 0,
        };
        let journal = PresendJournal::open_with_options(&path, options).unwrap();

        // Append order 1
        let order = OrderSent {
            msg_type: "order_sent".to_string(),
            seq: 1,
            ts_ms: 1000,
            order_id: "ord-1".to_string(),
            lease_id: "L1".to_string(),
            nonce: 10,
            tx_hash: "0x111".to_string(),
            worst_case_wei: 1000,
            quote_block: 10,
            head_block_at_send: 10,
            journal_seq: 1,
            t_int_ns: 500,
            classification: None,
        };
        journal.append_intent(&order).unwrap();

        // Write unknown v2 record type 0x77 at offset 512
        let mut unknown_slot = [0u8; INTENT_V2_SLOT_SIZE];
        unknown_slot[0..4].copy_from_slice(&MAGIC);
        unknown_slot[4] = VERSION_V2;
        unknown_slot[5] = 0x77; // unknown!
        let mut inner = journal.inner.lock().unwrap();
        inner.file.write_all_at(&unknown_slot, 512).unwrap();
        inner.file.sync_all().unwrap();

        // Directly test scan_and_recover to ensure M1 is killed
        let res = inner.scan_and_recover(true);
        assert!(
            matches!(res, Err(CtlError::JournalCorrupt(ref s)) if s.contains("Unknown v2 record type 119 at offset 512")),
            "scan_and_recover must fail on unknown v2 type (kills M1), got: {:?}",
            res.err()
        );
    }

    #[test]
    fn test_unit_m2_scan_and_recover_rejects_bad_payload_crc() {
        use std::os::unix::fs::PermissionsExt;
        let temp_dir = tempfile::tempdir().unwrap();
        let sec_dir = temp_dir.path().join("secure");
        std::fs::create_dir_all(&sec_dir).unwrap();
        std::fs::set_permissions(&sec_dir, std::fs::Permissions::from_mode(0o700)).unwrap();
        let path = sec_dir.join("unit_m2.bin");
        let options = JournalOptions {
            capacity: 64 * 1024,
            use_odsync: false,
            enable_bg_extender: false,
            low_water_mark_slots: 0,
        };
        let journal = PresendJournal::open_with_options(&path, options).unwrap();

        // Append order 1
        let order = OrderSent {
            msg_type: "order_sent".to_string(),
            seq: 1,
            ts_ms: 1000,
            order_id: "ord-1".to_string(),
            lease_id: "L1".to_string(),
            nonce: 10,
            tx_hash: "0x111".to_string(),
            worst_case_wei: 1000,
            quote_block: 10,
            head_block_at_send: 10,
            journal_seq: 1,
            t_int_ns: 500,
            classification: None,
        };
        journal.append_intent(&order).unwrap();
        journal.append_outcome("ord-1", "success", 500).unwrap();

        let mut inner = journal.inner.lock().unwrap();
        // Corrupt payload byte of outcome (offset 512 + 25)
        let mut b = [0u8; 1];
        inner.file.read_exact_at(&mut b, 512 + 25).unwrap();
        b[0] ^= 0xaa;
        inner.file.write_all_at(&b, 512 + 25).unwrap();
        inner.file.sync_all().unwrap();

        // Directly test scan_and_recover to ensure M2 is killed
        let res = inner.scan_and_recover(true);
        assert!(
            matches!(res, Err(CtlError::JournalCorrupt(ref s)) if s.contains("V2 payload record payload CRC mismatch at offset 512")),
            "scan_and_recover must fail on bad payload CRC (kills M2), got: {:?}",
            res.err()
        );
    }

    #[test]
    fn test_m18_hello_scan_does_not_hold_append_lock() {
        use std::os::unix::fs::PermissionsExt;

        let temp_dir = tempfile::tempdir().unwrap();
        let dir = temp_dir.path().join("secure");
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700)).unwrap();
        let journal = Arc::new(
            PresendJournal::open_with_options(
                &dir.join("m18_hello_lock.bin"),
                JournalOptions {
                    capacity: 64 * 1024,
                    use_odsync: false,
                    enable_bg_extender: false,
                    low_water_mark_slots: 0,
                },
            )
            .unwrap(),
        );
        journal
            .append_intent(&OrderSent {
                msg_type: "order_sent".to_string(),
                seq: 1,
                ts_ms: 1000,
                order_id: "m18-open".to_string(),
                lease_id: "L1".to_string(),
                nonce: 10,
                tx_hash: "0x111".to_string(),
                worst_case_wei: 1000,
                quote_block: 10,
                head_block_at_send: 10,
                journal_seq: 1,
                t_int_ns: 500,
                classification: None,
            })
            .unwrap();

        let hook = Arc::new((Barrier::new(2), Barrier::new(2)));
        *journal.hello_scan_test_hook.lock().unwrap() = Some(hook.clone());
        let scanner_journal = journal.clone();
        let scanner = std::thread::spawn(move || scanner_journal.hello_state_cached());

        // Stop the hello scan at its read phase, then inspect the append lock without timing noise.
        hook.0.wait();
        let append_lock_free = match journal.inner.try_lock() {
            Ok(guard) => {
                drop(guard);
                true
            }
            Err(_) => false,
        };
        hook.1.wait();
        scanner.join().unwrap().unwrap();

        assert!(append_lock_free, "M18 regression: hello scan held the append lock while reading");
    }

    #[test]
    fn test_hello_final_round_fallback_scans_outside_append_lock_and_accepts_racing_append() {
        use std::os::unix::fs::PermissionsExt;

        let temp_dir = tempfile::tempdir().unwrap();
        let dir = temp_dir.path().join("secure");
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700)).unwrap();
        let journal = Arc::new(
            PresendJournal::open_with_options(
                &dir.join("hello_final_round.bin"),
                JournalOptions {
                    capacity: 64 * 1024,
                    use_odsync: false,
                    enable_bg_extender: false,
                    low_water_mark_slots: 0,
                },
            )
            .unwrap(),
        );
        let make_order = |id: &str, seq| OrderSent {
            msg_type: "order_sent".to_string(),
            seq,
            ts_ms: 1000,
            order_id: id.to_string(),
            lease_id: "L1".to_string(),
            nonce: seq,
            tx_hash: "0x111".to_string(),
            worst_case_wei: 1000,
            quote_block: 10,
            head_block_at_send: 10,
            journal_seq: seq,
            t_int_ns: 500,
            classification: None,
        };
        journal.append_intent(&make_order("baseline", 1)).unwrap();

        // Three races force all incremental rounds to retry; the fourth pauses the fallback scan.
        let hook = Arc::new((Barrier::new(2), Barrier::new(2)));
        *journal.hello_scan_test_hook.lock().unwrap() = Some(hook.clone());
        let scanner_journal = journal.clone();
        let scanner = std::thread::spawn(move || scanner_journal.hello_state_cached());
        let mut append_lock_free = Vec::new();
        for round in 0..4 {
            hook.0.wait();
            let lock_free = match journal.inner.try_lock() {
                Ok(guard) => {
                    drop(guard);
                    true
                }
                Err(_) => false,
            };
            append_lock_free.push(lock_free);
            if lock_free {
                journal
                    .append_intent(&make_order(&format!("racing-{round}"), round + 2))
                    .unwrap();
            }
            hook.1.wait();
        }

        let scan = scanner.join().unwrap().expect("final-round hello scan");
        assert!(append_lock_free.into_iter().all(|free| free), "hello scan held append lock in a round or final fallback");
        assert!(scan.open_orders.iter().any(|order| order.order_id == "racing-2"));
        assert!(!scan.open_orders.iter().any(|order| order.order_id == "racing-3"));
    }

    #[test]
    fn test_hello_scan_probe_observes_append_lock_free_during_record_scan() {
        use std::os::unix::fs::PermissionsExt;
        let temp_dir = tempfile::tempdir().unwrap();
        let dir = temp_dir.path().join("secure");
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700)).unwrap();
        let journal = Arc::new(PresendJournal::open_with_options(
            &dir.join("hello_scan_lock_probe.bin"),
            JournalOptions { capacity: 64 * 1024, use_odsync: false, enable_bg_extender: false, low_water_mark_slots: 0 },
        ).unwrap());
        journal.append_intent(&OrderSent {
            msg_type: "order_sent".to_string(), seq: 1, ts_ms: 1000,
            order_id: "probe".to_string(), lease_id: "L1".to_string(), nonce: 1,
            tx_hash: "0x111".to_string(), worst_case_wei: 1000, quote_block: 10,
            head_block_at_send: 10, journal_seq: 1, t_int_ns: 500, classification: None,
        }).unwrap();

        let observed_free = Arc::new(AtomicBool::new(false));
        let weak = Arc::downgrade(&journal);
        let observed = observed_free.clone();
        *journal.hello_scan_lock_probe.lock().unwrap() = Some(Arc::new(move || {
            let journal = weak.upgrade().unwrap();
            observed.store(journal.inner.try_lock().is_ok(), AtomicOrdering::SeqCst);
        }));
        journal.hello_state_cached().unwrap();
        *journal.hello_scan_lock_probe.lock().unwrap() = None;
        assert!(observed_free.load(AtomicOrdering::SeqCst), "H1b: record scan ran while append lock was held");
    }

    #[test]
    fn test_hello_final_round_rejects_dirty_tail_without_append_race() {
        use std::io::{Seek, SeekFrom, Write};
        use std::os::unix::fs::PermissionsExt;
        let temp_dir = tempfile::tempdir().unwrap();
        let dir = temp_dir.path().join("secure");
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700)).unwrap();
        let path = dir.join("hello_dirty_final_tail.bin");
        let journal = Arc::new(PresendJournal::open_with_options(
            &path,
            JournalOptions { capacity: 64 * 1024, use_odsync: false, enable_bg_extender: false, low_water_mark_slots: 0 },
        ).unwrap());
        let make_order = |id: &str, seq| OrderSent {
            msg_type: "order_sent".to_string(), seq, ts_ms: 1000,
            order_id: id.to_string(), lease_id: "L1".to_string(), nonce: seq,
            tx_hash: "0x111".to_string(), worst_case_wei: 1000, quote_block: 10,
            head_block_at_send: 10, journal_seq: seq, t_int_ns: 500, classification: None,
        };
        journal.append_intent(&make_order("baseline", 1)).unwrap();
        let hook = Arc::new((Barrier::new(2), Barrier::new(2)));
        *journal.hello_scan_test_hook.lock().unwrap() = Some(hook.clone());
        let scanner_journal = journal.clone();
        let scanner = std::thread::spawn(move || scanner_journal.hello_state_cached());
        for round in 0..3 {
            hook.0.wait();
            journal.append_intent(&make_order(&format!("racing-{round}"), round + 2)).unwrap();
            hook.1.wait();
        }
        hook.0.wait();
        let mut file = std::fs::OpenOptions::new().write(true).open(&path).unwrap();
        file.seek(SeekFrom::End(-1)).unwrap();
        file.write_all(&[0xA5]).unwrap();
        file.sync_all().unwrap();
        hook.1.wait();
        let result = scanner.join().unwrap();
        assert!(matches!(result, Err(CtlError::JournalCorrupt(_))), "H1c: final fallback accepted a dirty tail: {result:?}");
    }
}
