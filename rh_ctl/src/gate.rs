use crate::clock::DynClock;
use crate::error::{CtlError, Refusal, RefusalReason};
use crate::events::{EventsLogger, FundsEvent};
use crate::flock::StateFlock;
use crate::gas_settle;
use crate::journal::PresendJournal;
use crate::kill_file::KillFileChecker;
use crate::seqlock::SeqLock;
use crate::tracker::{InFlightOrder, OutcomeTracker};
use crate::types::{
    GrantLease, Halted, Heartbeat, LeaseAck, OrderOutcome, OrderSent, OutboundMessage,
    OutboundRefused, OutcomeAck, OutcomeResult, TokenDelta,
};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::mpsc::Sender;
use std::sync::{Arc, Mutex};

const _: () = {
    assert!(crate::error::RefusalReason::VARIANT_COUNT <= 32);
};

/// Snapshot of the lease state stored in a lock-free SeqLock.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LeaseSnapshot {
    pub active: bool,
    pub lease_id_bytes: [u8; 64],
    pub lease_id_len: usize,
    pub orders_left: u32,
    pub spend_left_wei: u128,
    pub max_gas_wei_per_order: u128,
    pub ttl_s: u64,
    pub expiry_monotonic_ns: u64,
    pub nonce_expected: u64,
}

impl Default for LeaseSnapshot {
    fn default() -> Self {
        Self {
            active: false,
            lease_id_bytes: [0u8; 64],
            lease_id_len: 0,
            orders_left: 0,
            spend_left_wei: 0,
            max_gas_wei_per_order: 0,
            ttl_s: 0,
            expiry_monotonic_ns: 0,
            nonce_expected: 0,
        }
    }
}

impl LeaseSnapshot {
    pub fn lease_id_str(&self) -> &str {
        std::str::from_utf8(&self.lease_id_bytes[..self.lease_id_len]).unwrap_or("")
    }
}

/// Maximum lease_id length in bytes that the lease slot can hold without truncation.
pub const MAX_LEASE_ID_BYTES: usize = 64;

/// Number of u64 words a [`LeaseSnapshot`] packs into.
pub const LEASE_WORDS: usize = 16;

impl LeaseSnapshot {
    /// Packs into plain integer words (no padding / no invalid bit patterns possible).
    /// w0: bit0 = active, bits 8..16 = lease_id_len, bits 32..64 = orders_left;
    /// w1..=8: lease_id bytes (LE); w9/w10 spend_left (lo/hi); w11/w12 max_gas (lo/hi);
    /// w13 ttl_s; w14 expiry_monotonic_ns; w15 nonce_expected.
    pub fn to_words(&self) -> [u64; LEASE_WORDS] {
        let mut w = [0u64; LEASE_WORDS];
        w[0] = (self.active as u64)
            | ((self.lease_id_len.min(64) as u64) << 8)
            | ((self.orders_left as u64) << 32);
        for i in 0..8 {
            let mut b = [0u8; 8];
            b.copy_from_slice(&self.lease_id_bytes[i * 8..i * 8 + 8]);
            w[1 + i] = u64::from_le_bytes(b);
        }
        w[9] = self.spend_left_wei as u64;
        w[10] = (self.spend_left_wei >> 64) as u64;
        w[11] = self.max_gas_wei_per_order as u64;
        w[12] = (self.max_gas_wei_per_order >> 64) as u64;
        w[13] = self.ttl_s;
        w[14] = self.expiry_monotonic_ns;
        w[15] = self.nonce_expected;
        w
    }

    pub fn from_words(w: &[u64; LEASE_WORDS]) -> Self {
        let mut id = [0u8; 64];
        for i in 0..8 {
            id[i * 8..i * 8 + 8].copy_from_slice(&w[1 + i].to_le_bytes());
        }
        Self {
            active: w[0] & 1 != 0,
            lease_id_bytes: id,
            lease_id_len: (((w[0] >> 8) & 0xff) as usize).min(64),
            orders_left: (w[0] >> 32) as u32,
            spend_left_wei: (w[9] as u128) | ((w[10] as u128) << 64),
            max_gas_wei_per_order: (w[11] as u128) | ((w[12] as u128) << 64),
            ttl_s: w[13],
            expiry_monotonic_ns: w[14],
            nonce_expected: w[15],
        }
    }
}

/// Typed view of the lease over the word-wise atomic [`SeqLock`].
pub struct LeaseCell(SeqLock<LEASE_WORDS>);

impl LeaseCell {
    pub fn new(l: LeaseSnapshot) -> Self {
        Self(SeqLock::new(l.to_words()))
    }

    #[inline(always)]
    pub fn read(&self) -> LeaseSnapshot {
        LeaseSnapshot::from_words(&self.0.read())
    }

    pub fn write(&self, l: LeaseSnapshot) {
        self.0.write(l.to_words());
    }

    /// Atomic read-modify-write; `f` may return a value (e.g. a refusal decision) and may leave the
    /// snapshot unchanged. A panic in `f` publishes nothing and does not wedge the lease.
    pub fn modify<R>(&self, f: impl FnOnce(&mut LeaseSnapshot) -> R) -> R {
        self.0.modify(|words| {
            let mut snap = LeaseSnapshot::from_words(words);
            let r = f(&mut snap);
            *words = snap.to_words();
            r
        })
    }
}

/// Parameters for checking an order on the hot path.
#[derive(Debug, Clone)]
pub struct CheckOrder {
    pub order_id: String,
    pub quote_block: u64,
    pub head_block: u64,
    pub now_unix: f64,
    pub nonce: u64,
    pub worst_case_wei: u128,
}

pub struct Permit<'a> {
    order: &'a CheckOrder,
    lease_id_bytes: [u8; 64],
    lease_id_len: usize,
    committed: bool,
    committed_tx_hash: Option<String>,
    in_flight_ref: &'a AtomicBool,
    shutdown_ref: Option<&'a AtomicBool>,
    _private: (),
}

impl<'a> Permit<'a> {
    #[inline]
    pub fn order(&self) -> &'a CheckOrder {
        self.order
    }

    #[inline]
    pub fn order_id(&self) -> &str {
        &self.order.order_id
    }

    #[inline]
    pub fn lease_id(&self) -> &str {
        std::str::from_utf8(&self.lease_id_bytes[..self.lease_id_len]).unwrap_or("")
    }

    #[inline]
    pub fn is_committed(&self) -> bool {
        self.committed
    }

    #[inline]
    pub fn committed_tx_hash(&self) -> Option<&str> {
        self.committed_tx_hash.as_deref()
    }

    #[inline]
    pub fn nonce(&self) -> u64 {
        self.order.nonce
    }

    #[inline]
    pub fn worst_case_wei(&self) -> u128 {
        self.order.worst_case_wei
    }

    /// Whether process shutdown was requested after this permit was reserved.
    #[inline]
    pub fn shutdown_requested(&self) -> bool {
        self.shutdown_ref
            .is_some_and(|flag| flag.load(Ordering::Acquire))
    }
}

impl<'a> std::fmt::Debug for Permit<'a> {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("Permit")
            .field("order", &self.order)
            .field("lease_id", &self.lease_id())
            .field("committed", &self.committed)
            .field("committed_tx_hash", &self.committed_tx_hash)
            .finish()
    }
}

impl<'a> Drop for Permit<'a> {
    fn drop(&mut self) {
        if !self.committed {
            self.in_flight_ref.store(false, Ordering::Release);
        }
    }
}

/// Gate configuration parameters.
#[derive(Debug, Clone)]
pub struct GateConfig {
    pub mode: String,
    pub armed: bool,
    pub cli_confirmed: bool,
    pub max_quote_lag_blocks: u64,
    pub max_head_age_ms: u64,
    pub initial_nonce: u64,
    pub executor: String,
    pub require_nonce_snapshot: bool,
    pub nonce_ahead_grace_ns: u64,
    pub poller_stale_bound_ns: u64,
    pub poller_continuous_stale_halt_ns: u64,
}

impl GateConfig {
    pub fn can_send(&self) -> bool {
        self.armed && self.mode != "shadow" && self.mode != "refuse"
    }
}

/// Fail-closed Gate enforcing all items of §4 of RUST_HOTPATH_SPEC_CN.md & CTL_INTERFACE_DRAFT_CN.md.
pub struct Gate {
    clock: DynClock,
    block_clock: Option<crate::clock::DynBlockClock>,
    nonce_snapshot: std::sync::RwLock<Option<Arc<crate::nonce::AtomicNonceSnapshot>>>,
    last_seen_head: AtomicU64,
    config: GateConfig,
    state_flock: StateFlock,
    kill_checker: KillFileChecker,
    lease: LeaseCell,

    halted: AtomicBool,
    halted_notified: AtomicBool,
    halt_reason: Mutex<Option<String>>,
    shutdown_flag: Option<Arc<AtomicBool>>,

    governor_ok: AtomicBool,
    has_heartbeat: AtomicBool,
    last_heartbeat_monotonic_ns: AtomicU64,
    connection_lost: AtomicBool,

    in_flight: AtomicBool,
    outcome_ack_pending: AtomicBool,
    last_sent_order_id: Mutex<Option<String>>,
    /// Monotonic ns of the last successful commit_sent (0 = none yet). Used by the pre-send nonce check
    /// to tell "chain is behind our local nonce" (halt) from "the poller snapshot predates our own last
    /// send and cannot reflect it yet" (transient refusal).
    last_commit_monotonic_ns: AtomicU64,
    local_nonce: AtomicU64,
    reconciled_open_orders: Mutex<Option<Vec<OrderSent>>>,

    seq_counter: AtomicU64,
    journal: Arc<PresendJournal>,
    events: Arc<EventsLogger>,
    tracker: Arc<OutcomeTracker>,
    outbound_tx: Mutex<Option<Sender<OutboundMessage>>>,

    // Observability counters per RefusalReason
    refusal_counters: [AtomicU64; 32],

    // M2: Nonce-ahead grace and poller staleness escalation tracking
    poller_stale_since_monotonic_ns: AtomicU64,
    last_ahead_snapshot_monotonic_ns: AtomicU64,
    stale_alert_emitted: AtomicBool,
    nonce_ahead_grace_ns: AtomicU64,
    poller_stale_bound_ns: AtomicU64,
    poller_continuous_stale_halt_ns: AtomicU64,
    #[cfg(any(test, feature = "test-helpers"))]
    commit_recheck_barrier: Mutex<Option<Arc<(std::sync::Barrier, std::sync::Barrier)>>>,
    // Session-level limits & counters (P4 / L3)
    session_orders_count: AtomicU64,
    session_worst_gas_wei: Mutex<u128>,
    max_orders_session: AtomicU64, // 0 = unlimited
    max_worst_gas_wei_session: Mutex<Option<u128>>,
    signer_limits_max_gas: AtomicU64, // 0 = not configured
    signer_limits_max_fee: Mutex<Option<u128>>,
}

impl Gate {
    pub fn new(
        clock: DynClock,
        config: GateConfig,
        state_flock: StateFlock,
        kill_checker: KillFileChecker,
        journal: Arc<PresendJournal>,
        events: Arc<EventsLogger>,
        tracker: Arc<OutcomeTracker>,
    ) -> Self {
        let initial_nonce = config.initial_nonce;
        let grace = config.nonce_ahead_grace_ns;
        let stale_bound = config.poller_stale_bound_ns;
        let continuous_halt = config.poller_continuous_stale_halt_ns;

        Self {
            clock,
            block_clock: None,
            nonce_snapshot: std::sync::RwLock::new(None),
            last_seen_head: AtomicU64::new(0),
            config,
            state_flock,
            kill_checker,
            lease: LeaseCell::new(LeaseSnapshot::default()),
            halted: AtomicBool::new(false),
            halted_notified: AtomicBool::new(false),
            halt_reason: Mutex::new(None),
            shutdown_flag: None,
            governor_ok: AtomicBool::new(false),
            has_heartbeat: AtomicBool::new(false),
            last_heartbeat_monotonic_ns: AtomicU64::new(0),
            connection_lost: AtomicBool::new(false),
            in_flight: AtomicBool::new(false),
            outcome_ack_pending: AtomicBool::new(false),
            last_sent_order_id: Mutex::new(None),
            last_commit_monotonic_ns: AtomicU64::new(0),
            local_nonce: AtomicU64::new(initial_nonce),
            reconciled_open_orders: Mutex::new(None),
            seq_counter: AtomicU64::new(1),
            journal,
            events,
            tracker,
            outbound_tx: Mutex::new(None),
            refusal_counters: Default::default(),
            poller_stale_since_monotonic_ns: AtomicU64::new(0),
            last_ahead_snapshot_monotonic_ns: AtomicU64::new(0),
            stale_alert_emitted: AtomicBool::new(false),
            nonce_ahead_grace_ns: AtomicU64::new(grace),
            poller_stale_bound_ns: AtomicU64::new(stale_bound),
            poller_continuous_stale_halt_ns: AtomicU64::new(continuous_halt),
            #[cfg(any(test, feature = "test-helpers"))]
            commit_recheck_barrier: Mutex::new(None),
            session_orders_count: AtomicU64::new(0),
            session_worst_gas_wei: Mutex::new(0),
            max_orders_session: AtomicU64::new(0),
            max_worst_gas_wei_session: Mutex::new(None),
            signer_limits_max_gas: AtomicU64::new(0),
            signer_limits_max_fee: Mutex::new(None),
        }
    }

    pub fn with_block_clock(mut self, block_clock: crate::clock::DynBlockClock) -> Self {
        self.block_clock = Some(block_clock);
        self
    }

    /// Shares the process stop token so reserve, commit, and sender checks see SIGTERM promptly.
    pub fn with_shutdown_flag(mut self, shutdown_flag: Arc<AtomicBool>) -> Self {
        self.shutdown_flag = Some(shutdown_flag);
        self
    }

    pub fn with_nonce_snapshot(self, snapshot: Arc<crate::nonce::AtomicNonceSnapshot>) -> Self {
        *self.nonce_snapshot.write().unwrap() = Some(snapshot);
        self
    }

    pub fn set_nonce_snapshot(&self, snapshot: Arc<crate::nonce::AtomicNonceSnapshot>) {
        *self.nonce_snapshot.write().unwrap() = Some(snapshot);
    }

    pub fn has_nonce_snapshot(&self) -> bool {
        self.nonce_snapshot.read().unwrap().is_some()
    }

    /// Periodic cold-path health check. The server calls this independently of order traffic.
    pub fn poller_health_tick(&self) {
        let now_ns = self.clock.monotonic_now_ns();
        let poller = self.nonce_snapshot.read().unwrap().clone();
        if let Some(poller) = poller {
            self.check_poller_staleness(&poller, now_ns);
        }
    }

    fn check_poller_staleness(
        &self,
        poller: &crate::nonce::AtomicNonceSnapshot,
        now_ns: u64,
    ) -> bool {
        let snap = poller.read();
        let stale_bound = self.poller_stale_bound_ns.load(Ordering::Relaxed);
        let continuous_halt_bound = self.poller_continuous_stale_halt_ns.load(Ordering::Relaxed);
        let is_stale = !poller.is_alive()
            || snap.monotonic_ns == 0
            || now_ns.saturating_sub(snap.monotonic_ns) > stale_bound;
        if is_stale {
            let prev_stale = self.poller_stale_since_monotonic_ns.load(Ordering::Acquire);
            let stale_start = if prev_stale == 0 {
                self.poller_stale_since_monotonic_ns
                    .store(now_ns, Ordering::Release);
                now_ns
            } else {
                prev_stale
            };
            if now_ns.saturating_sub(stale_start) >= continuous_halt_bound {
                if !self.stale_alert_emitted.swap(true, Ordering::AcqRel)
                    && self
                        .events
                        .emit_alert(
                            now_ns / 1_000_000,
                            "NONCE_POLLER_STALE_CONTINUOUS",
                            now_ns.saturating_sub(stale_start),
                        )
                        .is_err()
                {
                    self.halt("FUNDS_RING_FULL");
                }
                // halt() writes the durable FUNDS event and sends `halted` to the bridge.
                self.halt("NONCE_POLLER_STALE_CONTINUOUS");
            }
        } else {
            self.poller_stale_since_monotonic_ns
                .store(0, Ordering::Release);
            self.stale_alert_emitted.store(false, Ordering::Release);
        }
        is_stale
    }

    pub fn clear_nonce_snapshot_for_test(&self) {
        *self.nonce_snapshot.write().unwrap() = None;
    }

    pub fn config(&self) -> &GateConfig {
        &self.config
    }

    pub fn head_is_fresh(&self) -> bool {
        self.block_clock
            .as_ref()
            .is_some_and(|clock| clock.head_is_fresh(self.config.max_head_age_ms))
    }

    pub fn set_nonce_ahead_grace_ns_for_test(&self, grace_ns: u64) {
        self.nonce_ahead_grace_ns.store(grace_ns, Ordering::Release);
    }

    #[cfg(any(test, feature = "test-helpers"))]
    pub fn set_poller_health_bounds_for_test(&self, stale_bound_ns: u64, halt_bound_ns: u64) {
        self.poller_stale_bound_ns
            .store(stale_bound_ns, Ordering::Release);
        self.poller_continuous_stale_halt_ns
            .store(halt_bound_ns, Ordering::Release);
    }

    pub fn set_poller_bounds_for_test(&self, stale_bound_ns: u64, continuous_halt_bound_ns: u64) {
        self.poller_stale_bound_ns
            .store(stale_bound_ns, Ordering::Release);
        self.poller_continuous_stale_halt_ns
            .store(continuous_halt_bound_ns, Ordering::Release);
    }

    #[cfg(any(test, feature = "test-helpers"))]
    pub fn set_commit_recheck_barrier_for_test(
        &self,
        barrier: Arc<(std::sync::Barrier, std::sync::Barrier)>,
    ) {
        *self.commit_recheck_barrier.lock().unwrap() = Some(barrier);
    }

    pub fn with_session_limits(
        self,
        max_orders: Option<u64>,
        max_worst_gas_wei: Option<u128>,
    ) -> Self {
        if let Some(m) = max_orders {
            self.max_orders_session.store(m, Ordering::Release);
        }
        {
            let mut slot = self.max_worst_gas_wei_session.lock().unwrap();
            *slot = max_worst_gas_wei;
        }
        self
    }

    pub fn with_signer_limits(self, max_gas_limit: u64, max_fee_per_gas: u128) -> Self {
        self.signer_limits_max_gas.store(max_gas_limit, Ordering::Release);
        {
            let mut slot = self.signer_limits_max_fee.lock().unwrap();
            *slot = Some(max_fee_per_gas);
        }
        self
    }

    pub fn set_session_limits(&self, max_orders: Option<u64>, max_worst_gas_wei: Option<u128>) {
        if let Some(m) = max_orders {
            self.max_orders_session.store(m, Ordering::Release);
        }
        let mut slot = self.max_worst_gas_wei_session.lock().unwrap();
        *slot = max_worst_gas_wei;
    }

    pub fn set_signer_limits(&self, max_gas_limit: u64, max_fee_per_gas: u128) {
        self.signer_limits_max_gas.store(max_gas_limit, Ordering::Release);
        let mut slot = self.signer_limits_max_fee.lock().unwrap();
        *slot = Some(max_fee_per_gas);
    }

    pub fn session_orders_count(&self) -> u64 {
        self.session_orders_count.load(Ordering::Acquire)
    }

    pub fn session_worst_gas_wei(&self) -> u128 {
        *self.session_worst_gas_wei.lock().unwrap()
    }

    /// Pre-signing gate check against configured SignerLimits caps.
    pub fn check_signer_limits(&self, gas_limit: u64, max_fee_per_gas: u128) -> Result<(), RefusalReason> {
        let max_gas = self.signer_limits_max_gas.load(Ordering::Acquire);
        if max_gas > 0 && gas_limit > max_gas {
            return Err(RefusalReason::SignerLimitExceeded);
        }
        let max_fee_slot = self.signer_limits_max_fee.lock().unwrap();
        if let Some(max_fee) = *max_fee_slot {
            if max_fee_per_gas > max_fee {
                return Err(RefusalReason::SignerLimitExceeded);
            }
        }
        Ok(())
    }

    pub fn set_outbound_sender(&self, tx: Sender<OutboundMessage>) {
        let mut slot = self.outbound_tx.lock().unwrap();
        *slot = Some(tx);
    }

    pub fn next_seq(&self) -> u64 {
        self.seq_counter.fetch_add(1, Ordering::SeqCst)
    }

    #[inline]
    pub fn wall_now_ms(&self) -> u64 {
        self.clock.wall_now_ms()
    }

    #[inline]
    pub fn monotonic_now_ns(&self) -> u64 {
        self.clock.monotonic_now_ns()
    }

    pub fn local_nonce(&self) -> u64 {
        self.local_nonce.load(Ordering::Acquire)
    }

    pub fn set_local_nonce(&self, nonce: u64) {
        self.local_nonce.store(nonce, Ordering::Release);
        self.lease.modify(|l| l.nonce_expected = nonce);
    }

    #[cfg(any(test, feature = "test-helpers"))]
    pub fn set_local_nonce_for_test(&self, nonce: u64) {
        self.local_nonce.store(nonce, Ordering::Release);
        self.lease.modify(|l| l.nonce_expected = nonce);
    }

    #[cfg(any(test, feature = "test-helpers"))]
    pub fn set_last_seen_head_for_test(&self, head: u64) {
        self.last_seen_head.store(head, Ordering::Release);
    }

    /// M4: open orders for `hello.open_orders`, served from reconciled orders if set,
    /// or from the journal's epoch cache.
    /// FAIL-CLOSED: if the journal cannot be recovered (corrupt, I/O error) the gate latches
    /// `halt("JOURNAL_RECOVERY_FAILED: ...")` and this returns `Err`; callers must refuse the
    /// handshake. An empty list is returned ONLY when recovery succeeded and nothing is open.
    pub fn open_orders_for_hello(&self) -> Result<Vec<OrderSent>, CtlError> {
        let guard = self.reconciled_open_orders.lock().unwrap();
        if let Some(orders) = guard.as_ref() {
            return Ok(orders.clone());
        }
        match self.journal.open_orders_cached() {
            Ok(v) => Ok(v),
            Err(e) => {
                self.halt(&format!("JOURNAL_RECOVERY_FAILED: {}", e));
                Err(e)
            }
        }
    }

    /// P4j item 5: (open_orders, unacked_outcome_lines) for `hello`; same fail-closed contract as
    /// `open_orders_for_hello` (a journal rescan failure halts and refuses the handshake).
    /// With reconciled open orders set, the unacked outcomes still come from the journal.
    pub fn hello_state_for_hello(&self) -> Result<(Vec<OrderSent>, Vec<String>), CtlError> {
        let reconciled = self.reconciled_open_orders.lock().unwrap().clone();
        match self.journal.hello_state_cached() {
            Ok(scan) => {
                let unacked = scan.unacked_outcomes.into_iter().map(|(_, m)| m).collect();
                Ok((reconciled.unwrap_or(scan.open_orders), unacked))
            }
            Err(e) => {
                self.halt(&format!("JOURNAL_RECOVERY_FAILED: {}", e));
                Err(e)
            }
        }
    }

    /// Test-only access to the gate's journal (fault injection / on-disk inspection).
    #[cfg(any(test, feature = "test-helpers"))]
    pub fn journal_for_test(&self) -> &Arc<PresendJournal> {
        &self.journal
    }

    /// Test-only: whether the single in-flight slot is currently held.
    #[cfg(any(test, feature = "test-helpers"))]
    pub fn in_flight_for_test(&self) -> bool {
        self.in_flight.load(Ordering::Acquire)
    }

    /// Test-only access to the gate's events logger (fault injection / flush).
    #[cfg(any(test, feature = "test-helpers"))]
    pub fn events_for_test(&self) -> &Arc<EventsLogger> {
        &self.events
    }

    pub fn set_reconciled_open_orders(&self, orders: Vec<OrderSent>) {
        let mut guard = self.reconciled_open_orders.lock().unwrap();
        *guard = Some(orders);
    }

    pub fn open_orders(&self) -> Vec<OrderSent> {
        self.open_orders_for_hello().unwrap_or_default()
    }

    pub fn recover_open_orders_from_journal(&self) -> Result<Vec<OrderSent>, CtlError> {
        self.journal.recover_open_orders()
    }

    pub fn append_dedup_ticket(&self, ticket: &crate::types::DedupTicketRecord) -> Result<u64, CtlError> {
        self.journal.append_dedup_ticket(ticket)
    }

    pub fn recover_dedup_tickets_from_journal(&self) -> Result<Vec<crate::types::DedupTicketRecord>, CtlError> {
        self.journal.recover_dedup_tickets()
    }

    pub fn is_state_flock_held(&self) -> bool {
        self.state_flock.is_held()
    }

    /// True for a latched halt, an unpersisted funds event, or a process shutdown request.
    pub fn is_halted(&self) -> bool {
        if self.halted.load(Ordering::Acquire) {
            return true;
        }
        // m5: a FUNDS event that could not be persisted latches the gate halted.
        if self.events.funds_write_failed() {
            self.halt("FUNDS_EVENT_WRITE_FAILED");
            return true;
        }
        self.shutdown_requested()
    }

    /// True only after a halt reason has been recorded, excluding a pending shutdown request.
    pub fn is_halt_latched(&self) -> bool {
        self.halted.load(Ordering::Acquire)
    }

    fn shutdown_requested(&self) -> bool {
        self.shutdown_flag
            .as_ref()
            .is_some_and(|flag| flag.load(Ordering::Acquire))
    }

    pub fn is_governor_ok(&self) -> bool {
        self.governor_ok.load(Ordering::Acquire)
    }

    pub fn current_lease_id(&self) -> String {
        self.lease.read().lease_id_str().to_string()
    }

    pub fn lease_is_active(&self) -> bool {
        self.lease.read().active
    }

    pub fn current_lease_expiry_ns(&self) -> u64 {
        self.lease.read().expiry_monotonic_ns
    }

    pub fn current_lease_nonce_expected(&self) -> u64 {
        self.lease.read().nonce_expected
    }

    pub fn is_outcome_ack_pending(&self) -> bool {
        self.outcome_ack_pending.load(Ordering::Acquire)
    }

    pub fn is_kill_file_present(&self) -> bool {
        self.kill_checker.check_present().0
    }

    pub fn kill_file_path(&self) -> &std::path::Path {
        self.kill_checker.path()
    }

    pub fn has_in_flight(&self) -> bool {
        self.in_flight.load(Ordering::Acquire)
    }

    pub fn is_heartbeat_timed_out(&self) -> bool {
        if !self.has_heartbeat.load(Ordering::Acquire) {
            return false;
        }
        let now_ns = self.clock.monotonic_now_ns();
        let last_hb = self.last_heartbeat_monotonic_ns.load(Ordering::Acquire);
        now_ns.saturating_sub(last_hb) > 3_000_000_000
    }

    pub fn is_connection_lost(&self) -> bool {
        self.connection_lost.load(Ordering::Acquire)
    }

    pub fn halt_reason(&self) -> Option<String> {
        let slot = self.halt_reason.lock().unwrap();
        slot.clone()
    }

    fn latch_halt(&self, reason: &str) {
        let mut slot = self.halt_reason.lock().unwrap();
        if self.halted.load(Ordering::Acquire) {
            return;
        }
        *slot = Some(reason.to_string());
        self.halted.store(true, Ordering::Release);
        drop(slot);

        let seq = self.next_seq();
        let ts_ms = self.clock.wall_now_ms();
        let ev = FundsEvent::new_halted(ts_ms, seq, reason);
        let _ = self.events.emit_funds(ev);
    }

    /// Latches the halt immediately but lets the caller defer the bridge message until any committed
    /// in-flight outcome has been journaled and acknowledged.
    pub fn halt_deferred(&self, reason: &str) {
        self.latch_halt(reason);
    }

    /// Flushes the first latched halt reason to the bridge. Repeated calls are idempotent.
    pub fn flush_halted(&self) {
        if !self.halted.load(Ordering::Acquire)
            || self.halted_notified.swap(true, Ordering::AcqRel)
        {
            return;
        }
        let reason = self
            .halt_reason()
            .unwrap_or_else(|| "HALTED".to_string());
        let seq = self.next_seq();
        let msg = Halted {
            msg_type: "halted".to_string(),
            seq,
            ts_ms: self.clock.wall_now_ms(),
            reason,
        };
        self.send_outbound(OutboundMessage::Halted(msg));
    }

    pub fn halt(&self, reason: &str) {
        self.latch_halt(reason);
        self.flush_halted();
    }

    /// Persist an alert before latching a halt for a prolonged upstream outage.
    pub fn halt_with_alert(&self, reason: &str, value_u64: u64) {
        if self
            .events
            .emit_alert(self.clock.wall_now_ms(), reason, value_u64)
            .is_err()
        {
            self.halt("FUNDS_RING_FULL");
            return;
        }
        self.halt(reason);
    }

    #[inline]
    fn emit_funds_event(&self, event: FundsEvent) {
        if self.events.emit_funds(event).is_err() {
            // D4: FUNDS ring full -> gate.halt("FUNDS_RING_FULL"), never block, never drop!
            self.halt("FUNDS_RING_FULL");
        }
    }

    /// Validates whether the executor address matches ^0x[0-9a-fA-F]{40}$ and is not all-zero.
    ///
    /// NOTE: whitespace is NOT trimmed. Leading/trailing spaces are rejected (m2).
    /// A caller passing " 0x..." or "0x... " will be refused with InvalidExecutor.
    pub fn is_valid_executor_address(exec: &str) -> bool {
        if exec.len() != 42 || !exec.starts_with("0x") {
            return false;
        }
        let hex_part = &exec[2..];
        if !hex_part.chars().all(|c| c.is_ascii_hexdigit()) {
            return false;
        }
        !hex_part.chars().all(|c| c == '0')
    }

    /// Hot-path lock-free check & reserve (< 2 µs typical).
    /// Enforces §4 items 1-8.
    pub fn check_and_reserve<'a>(&'a self, order: &'a CheckOrder) -> Result<Permit<'a>, Refusal> {
        let now_ns = self.clock.monotonic_now_ns();

        // 1. Check Halted Latch (§4 item 8)
        if self.is_halted() {
            return Err(self.record_refusal(order, RefusalReason::Halted));
        }

        // m5: the aux events writer failed to persist a FUNDS event -> latch halt (fail-closed).
        if self.events.funds_write_failed() {
            self.halt("FUNDS_EVENT_WRITE_FAILED");
            return Err(self.record_refusal(order, RefusalReason::Halted));
        }

        // m1: an order_id longer than the journal slot would be truncated and never completable.
        // Checked BEFORE any state (in-flight slot, nonce) is touched.
        if order.order_id.len() > crate::journal::MAX_ORDER_ID_LEN {
            return Err(self.record_refusal(order, RefusalReason::OrderIdTooLong));
        }

        // Gate refuses when executor address does not match ^0x[0-9a-fA-F]{40}$ or is all-zero (m2)
        if !Self::is_valid_executor_address(&self.config.executor) {
            return Err(self.record_refusal(order, RefusalReason::InvalidExecutor));
        }

        // H3 & m3 check: reject non-finite now (NaN/±inf) and non-positive now (<= 0.0) before drift check
        if !order.now_unix.is_finite() || order.now_unix <= 0.0 {
            return Err(self.record_refusal(order, RefusalReason::WallTimeDrift));
        }

        // M2 check: wall time drift (|Δnow| <= 2.0 s)
        let gate_now_sec = (self.clock.wall_now_ms() as f64) / 1000.0;
        if (order.now_unix - gate_now_sec).abs() > 2.0 {
            return Err(self.record_refusal(order, RefusalReason::WallTimeDrift));
        }

        // M2 check: block clock monotonicity and head match
        if let Some(ref bc) = self.block_clock {
            if !bc.head_is_fresh(self.config.max_head_age_ms) {
                return Err(self.record_refusal(order, RefusalReason::HeadStale));
            }
            let cur_head = bc.head_block();
            let prev = self.last_seen_head.load(Ordering::Acquire);
            if cur_head < prev {
                return Err(self.record_refusal(order, RefusalReason::HeadNonMonotonic));
            }
            self.last_seen_head.fetch_max(cur_head, Ordering::AcqRel);
            if order.head_block != cur_head {
                return Err(self.record_refusal(order, RefusalReason::HeadBlockMismatch));
            }
        }

        if (self.config.mode == "live" || self.config.mode == "mock-live")
            && (!self.config.armed || !self.config.cli_confirmed)
        {
            return Err(self.record_refusal(order, RefusalReason::KeysNotMet));
        }

        // 3. Check submitter state flock held (§4 item 5)
        if !self.state_flock.is_held() {
            return Err(self.record_refusal(order, RefusalReason::StateFlockNotHeld));
        }

        // 4. Check LIVE_STOP kill file presence via synchronous stat() (§4 item 4)
        let (kill_present, _stat_cost_ns) = self.kill_checker.check_present();
        if kill_present {
            return Err(self.record_refusal(order, RefusalReason::KillFilePresent));
        }

        // 5. Check in-flight slot (in-flight <= 1) (§4 item 6)
        if self
            .in_flight
            .compare_exchange(false, true, Ordering::AcqRel, Ordering::Acquire)
            .is_err()
        {
            return Err(self.record_refusal(order, RefusalReason::InFlightFull));
        }

        // 6. Check stale quote block (§4 item 6)
        let effective_head = self
            .block_clock
            .as_ref()
            .map(|b| b.head_block())
            .unwrap_or(order.head_block);
        let min_quote_block = effective_head.saturating_sub(self.config.max_quote_lag_blocks);
        if order.quote_block < min_quote_block {
            self.in_flight.store(false, Ordering::Release);
            return Err(self.record_refusal(order, RefusalReason::StaleQuoteBlock));
        }

        // 7. Check outcome ack for previous order (§4 item 3)
        if self.outcome_ack_pending.load(Ordering::Acquire) {
            self.in_flight.store(false, Ordering::Release);
            return Err(self.record_refusal(order, RefusalReason::PreviousOutcomeAckPending));
        }

        // Session caps are checked only after the prior order has been ACKed. Otherwise a repeated
        // signal while an outcome is pending could send `halted` before that outcome is delivered.
        let max_orders = self.max_orders_session.load(Ordering::Acquire);
        if max_orders > 0
            && self.session_orders_count.load(Ordering::Acquire) >= max_orders
        {
            self.in_flight.store(false, Ordering::Release);
            self.halt("SESSION_ORDERS_LIMIT_EXCEEDED");
            return Err(self.record_refusal(order, RefusalReason::Halted));
        }
        let max_worst_wei = *self.max_worst_gas_wei_session.lock().unwrap();
        if let Some(cap) = max_worst_wei {
            let cur_wei = *self.session_worst_gas_wei.lock().unwrap();
            if cur_wei.saturating_add(order.worst_case_wei) > cap {
                self.in_flight.store(false, Ordering::Release);
                self.halt("SESSION_WORST_GAS_LIMIT_EXCEEDED");
                return Err(self.record_refusal(order, RefusalReason::Halted));
            }
        }

        // 8. Check heartbeat age <= 3.0 s and governor_ok (§4 item 2)
        if !self.governor_ok.load(Ordering::Acquire) {
            self.in_flight.store(false, Ordering::Release);
            return Err(self.record_refusal(order, RefusalReason::GovernorNotOk));
        }
        if !self.has_heartbeat.load(Ordering::Acquire) {
            self.in_flight.store(false, Ordering::Release);
            return Err(self.record_refusal(order, RefusalReason::HeartbeatTimeout));
        }
        let last_hb = self.last_heartbeat_monotonic_ns.load(Ordering::Acquire);
        if now_ns.saturating_sub(last_hb) > 3_000_000_000 {
            self.in_flight.store(false, Ordering::Release);
            return Err(self.record_refusal(order, RefusalReason::HeartbeatTimeout));
        }

        // 9. Check lease via SeqLock (§4 item 1)
        let lease = self.lease.read();
        if !lease.active {
            self.in_flight.store(false, Ordering::Release);
            return Err(self.record_refusal(order, RefusalReason::NoValidLease));
        }
        if now_ns >= lease.expiry_monotonic_ns {
            self.in_flight.store(false, Ordering::Release);
            return Err(self.record_refusal(order, RefusalReason::LeaseExpired));
        }
        if lease.orders_left == 0 {
            self.in_flight.store(false, Ordering::Release);
            return Err(self.record_refusal(order, RefusalReason::OrdersLeftZero));
        }
        if lease.spend_left_wei < order.worst_case_wei {
            self.in_flight.store(false, Ordering::Release);
            return Err(self.record_refusal(order, RefusalReason::SpendInsufficient));
        }
        // Per-order gas cap (P4e-3 item 1). Python reference (8eef5af tools/live/live_submitter.py:1133-1134):
        //   `if worst > gc.max_gas_wei_per_trade:`
        //   `    raise SpendCapExceeded("worst-case cost exceeds Governor per-trade gas cap")`
        // Fail-closed: no "0 = disabled" escape; a lease with cap 0 refuses every order with worst > 0.
        if gas_settle::order_exceeds_gas_cap(order.worst_case_wei, lease.max_gas_wei_per_order) {
            self.in_flight.store(false, Ordering::Release);
            return Err(self.record_refusal(order, RefusalReason::GasPerOrderExceeded));
        }

        // 10. Check Nonce match (§4 item 8)
        let expected_nonce = lease.nonce_expected;
        if order.nonce != expected_nonce {
            self.in_flight.store(false, Ordering::Release);
            self.halt(&format!(
                "NONCE_MISMATCH: expected {}, order has {}",
                expected_nonce, order.nonce
            ));
            return Err(self.record_refusal(order, RefusalReason::NonceMismatch));
        }

        // 10b. Pre-send nonce check against background poller snapshot (zero RPC on hot path)
        let poller_opt = self.nonce_snapshot.read().unwrap().clone();
        if let Some(ref poller) = poller_opt {
            let snap = poller.read();
            let is_stale = self.check_poller_staleness(poller, now_ns);
            if is_stale {
                self.in_flight.store(false, Ordering::Release);
                return Err(self.record_refusal(order, RefusalReason::NoncePollerStale));
            }

            if order.nonce < snap.pending_count {
                self.in_flight.store(false, Ordering::Release);
                self.halt("NONCE_MISMATCH_PRESEND");
                return Err(self.record_refusal(order, RefusalReason::NonceMismatchPreSend));
            }

            if order.nonce > snap.pending_count {
                self.in_flight.store(false, Ordering::Release);
                let last_send = self.last_commit_monotonic_ns.load(Ordering::Acquire);
                let grace_ns = self.nonce_ahead_grace_ns.load(Ordering::Relaxed);

                let prev_ahead_snap = self
                    .last_ahead_snapshot_monotonic_ns
                    .load(Ordering::Acquire);
                let grace_end = last_send.saturating_add(grace_ns);
                let never_sent = last_send == 0;
                let current_after_grace = !never_sent && snap.monotonic_ns >= grace_end;
                let prev_after_grace = !never_sent && prev_ahead_snap >= grace_end;
                let two_consecutive = prev_ahead_snap != 0
                    && prev_ahead_snap != snap.monotonic_ns
                    && prev_after_grace
                    && current_after_grace;

                // Update tracked ahead snapshot timestamp
                self.last_ahead_snapshot_monotonic_ns
                    .store(snap.monotonic_ns, Ordering::Release);

                // Live-host ruling (M2):
                // Halt only when this snapshot is past grace, or two distinct ahead snapshots
                // both started at/after the grace boundary. Pre-commit and grace-window
                // observations cannot contribute to the consecutive pair.
                let past_grace = current_after_grace;

                if never_sent || past_grace || two_consecutive {
                    self.halt("NONCE_AHEAD_OF_CHAIN");
                    return Err(self.record_refusal(order, RefusalReason::NonceAheadOfChain));
                } else {
                    return Err(self.record_refusal(order, RefusalReason::NonceAheadWithinGrace));
                }
            } else {
                // Caught up or order.nonce <= pending: reset consecutive ahead tracking
                self.last_ahead_snapshot_monotonic_ns
                    .store(0, Ordering::Release);
            }
        } else if self.config.require_nonce_snapshot || self.config.can_send() {
            self.in_flight.store(false, Ordering::Release);
            return Err(self.record_refusal(order, RefusalReason::NoncePollerStale));
        }

        // 11. Check journal remaining capacity (§D3: fail-closed, hot path never grows file)
        if self.journal.is_full() {
            self.in_flight.store(false, Ordering::Release);
            self.halt("JOURNAL_FULL");
            return Err(self.record_refusal(order, RefusalReason::JournalFull));
        }

        Ok(Permit {
            order,
            lease_id_bytes: lease.lease_id_bytes,
            lease_id_len: lease.lease_id_len,
            committed: false,
            committed_tx_hash: None,
            in_flight_ref: &self.in_flight,
            shutdown_ref: self.shutdown_flag.as_deref(),
            _private: (),
        })
    }

    /// Marks the permit committed, appends to presend journal with fdatasync,
    /// debits the lease, advances nonce, and pushes order_sent.
    pub fn commit_sent(
        &self,
        permit: &mut Permit<'_>,
        tx_hash: String,
        t_int_ns: u64,
    ) -> Result<OrderSent, CtlError> {
        self.commit_sent_with_raw(permit, tx_hash, t_int_ns, 0, [0u8; 32])
    }

    /// Like `commit_sent`, additionally persisting the signed raw tx length and keccak256 in the
    /// durable intent record (m8 / D2) so recovery can match the exact transaction.
    pub fn commit_sent_with_raw(
        &self,
        permit: &mut Permit<'_>,
        tx_hash: String,
        t_int_ns: u64,
        raw_tx_len: u32,
        raw_tx_keccak: [u8; 32],
    ) -> Result<OrderSent, CtlError> {
        if permit.committed {
            return Err(CtlError::ProtocolViolation(
                "Permit already committed".to_string(),
            ));
        }

        let seq = self.next_seq();
        let ts_ms = self.clock.wall_now_ms();
        let mut order_sent = OrderSent {
            msg_type: "order_sent".to_string(),
            seq,
            ts_ms,
            order_id: permit.order.order_id.clone(),
            lease_id: permit.lease_id().to_string(),
            nonce: permit.order.nonce,
            tx_hash: tx_hash.clone(),
            worst_case_wei: permit.order.worst_case_wei,
            quote_block: permit.order.quote_block,
            head_block_at_send: permit.order.head_block,
            journal_seq: 0,
            t_int_ns,
            classification: None,
        };

        // 1+2. Presend journal durable append (fdatasync) BEFORE send can proceed, and the lease debit,
        // under ONE lease write lock together with the final `active && governor_ok` re-check
        // (P4d review item 1: a revoke / governor_ok=false racing with reserve must not let the
        // order through; the revoke takes the same lock, so it is ordered strictly before or after
        // this whole decision). The writer lock does not block readers (SeqLock publishes only at
        // the end), so hot-path reads and the heartbeat clock are unaffected during fdatasync.
        // M2: any journal failure leaves the lease untouched (nothing is debited) and returns
        // BEFORE nonce advance / tracker / funds ring / order_sent push. An I/O failure means
        // durability can no longer be trusted (fsync errors may be reported only once), so the gate
        // latches halted (fail-closed).
        enum CommitStep {
            Revoked(RefusalReason),
            Journal(CtlError),
            Done(u64),
        }
        let worst_case = permit.order.worst_case_wei;
        // Fast rejection only; the authoritative check remains under the writer lock below.
        // The second check is required because revocation may race after this snapshot.
        if !self.lease.read().active {
            return Err(CtlError::CommitRefused(RefusalReason::NoValidLease));
        }
        #[cfg(any(test, feature = "test-helpers"))]
        if let Some(barriers) = self.commit_recheck_barrier.lock().unwrap().clone() {
            barriers.0.wait();
            barriers.1.wait();
        }
        let step = self.lease.modify(|l| {
            if self.shutdown_requested() || self.halted.load(Ordering::Acquire) {
                return CommitStep::Revoked(RefusalReason::Halted);
            }
            if !l.active {
                return CommitStep::Revoked(RefusalReason::NoValidLease);
            }
            if !self.governor_ok.load(Ordering::Acquire) {
                return CommitStep::Revoked(RefusalReason::GovernorNotOk);
            }
            if l.lease_id_bytes[..l.lease_id_len] != permit.lease_id_bytes[..permit.lease_id_len] {
                // the lease the permit was reserved under has been replaced
                return CommitStep::Revoked(RefusalReason::NoValidLease);
            }
            match self
                .journal
                .append_intent_with_raw(&order_sent, raw_tx_len, raw_tx_keccak)
            {
                Err(e) => CommitStep::Journal(e),
                Ok(js) => {
                    l.orders_left = l.orders_left.saturating_sub(1);
                    l.spend_left_wei = l.spend_left_wei.saturating_sub(worst_case);
                    l.nonce_expected = l.nonce_expected.saturating_add(1);
                    CommitStep::Done(js)
                }
            }
        });
        let journal_seq = match step {
            CommitStep::Done(js) => js,
            CommitStep::Revoked(reason) => {
                // No intent was written, nothing debited, in_flight is released when the permit drops.
                let refusal = self.record_refusal(permit.order, reason);
                return Err(CtlError::CommitRefused(refusal.reason));
            }
            CommitStep::Journal(e) => {
                // P4d review item 2: ANY journal write failure (Io, full, corrupt, ...) halts; the
                // caller must never move on to the next order (a failed fdatasync cannot be retried).
                self.halt(&format!("JOURNAL_WRITE_FAILED: {}", e));
                return Err(e);
            }
        };
        order_sent.journal_seq = journal_seq;
        self.last_commit_monotonic_ns
            .store(self.clock.monotonic_now_ns().max(1), Ordering::Release);

        // Track session counters (L3)
        self.session_orders_count.fetch_add(1, Ordering::SeqCst);
        {
            let mut w = self.session_worst_gas_wei.lock().unwrap();
            *w = w.saturating_add(worst_case);
        }

        // 3. Set outcome ack pending gate and advance nonce
        self.outcome_ack_pending.store(true, Ordering::Release);
        self.local_nonce
            .store(permit.order.nonce.saturating_add(1), Ordering::Release);
        {
            let mut last_id = self.last_sent_order_id.lock().unwrap();
            *last_id = Some(permit.order.order_id.clone());
        }

        // 4. Register in tracker
        let now_monotonic = self.clock.monotonic_now_ns();
        self.tracker.track_sent(InFlightOrder {
            order_id: permit.order.order_id.clone(),
            lease_id: permit.lease_id().to_string(),
            nonce: permit.order.nonce,
            worst_case_wei: permit.order.worst_case_wei,
            sent_at_monotonic_ns: now_monotonic,
            tx_hash: tx_hash.clone(),
        });

        // 5. Log via FUNDS ring and notify
        let ev = FundsEvent::new_order_sent(
            ts_ms,
            order_sent.seq,
            &permit.order.order_id,
            permit.lease_id(),
            permit.order.nonce,
            &tx_hash,
            permit.order.worst_case_wei,
            permit.order.quote_block,
            order_sent.head_block_at_send,
            journal_seq,
            t_int_ns,
        );
        self.emit_funds_event(ev);
        self.send_outbound(OutboundMessage::OrderSent(order_sent.clone()));

        permit.committed = true;
        permit.committed_tx_hash = Some(tx_hash);
        Ok(order_sent)
    }

    /// Aborts an uncommitted permit.
    pub fn abort(&self, mut permit: Permit<'_>, reason: &str) -> Result<(), CtlError> {
        if permit.committed {
            return Err(CtlError::ProtocolViolation(
                "Cannot abort a committed permit".to_string(),
            ));
        }

        if let Err(e) = self.journal.append_aborted(&permit.order.order_id, reason) {
            // P4d review item 2: an aborted-record write failure is a journal write failure too.
            self.halt(&format!("JOURNAL_WRITE_FAILED: {}", e));
            return Err(e);
        }
        self.in_flight.store(false, Ordering::Release);

        let ts_ms = self.clock.wall_now_ms();
        let ev = FundsEvent::new_refused(
            ts_ms,
            self.next_seq(),
            &permit.order.order_id,
            reason,
            permit.order.quote_block,
            permit.order.head_block,
        );
        self.emit_funds_event(ev);

        permit.committed = true;
        Ok(())
    }

    /// Refuses an order before commit (M5).
    /// Does NOT append to journal, does NOT debit lease, does NOT increment nonce.
    /// Emits `refused` message over control plane channel.
    pub fn refuse_order(
        &self,
        mut permit: Permit<'_>,
        reason: &str,
    ) -> Result<OutboundRefused, CtlError> {
        if permit.committed {
            return Err(CtlError::ProtocolViolation(
                "Cannot refuse an already committed permit".to_string(),
            ));
        }
        self.in_flight.store(false, Ordering::Release);
        permit.committed = true;

        let seq = self.next_seq();
        let ts_ms = self.clock.wall_now_ms();
        let outbound = OutboundRefused {
            msg_type: "refused".to_string(),
            seq,
            ts_ms,
            order_id: permit.order.order_id.clone(),
            reason: reason.to_string(),
            quote_block: permit.order.quote_block,
            head_block: permit.order.head_block,
        };

        if reason == "refuse_mode" {
            let idx = RefusalReason::RefuseMode as usize;
            if idx < self.refusal_counters.len() {
                self.refusal_counters[idx].fetch_add(1, Ordering::Relaxed);
            }
        }

        let ev = FundsEvent::new_refused(
            ts_ms,
            seq,
            &permit.order.order_id,
            reason,
            permit.order.quote_block,
            permit.order.head_block,
        );
        self.emit_funds_event(ev);
        self.send_outbound(OutboundMessage::Refused(outbound.clone()));
        Ok(outbound)
    }

    /// Reports an outcome for an order, clears in-flight, refunds lease, and pushes order_outcome.
    pub fn report_outcome(
        &self,
        order_id: &str,
        result: OutcomeResult,
        gas_spent_wei: u128,
        block: Option<u64>,
        receipt_status: Option<u64>,
        token_deltas: Vec<TokenDelta>,
    ) -> Result<Option<OrderOutcome>, CtlError> {
        // M6+ validation: token_deltas strictly [{token, holder == executor, amount signed decimal string}]
        for delta in &token_deltas {
            if let Err(e) = delta.validate() {
                return Err(CtlError::ProtocolViolation(format!(
                    "{}: {}",
                    e, delta.token
                )));
            }
            if !self.config.executor.is_empty()
                && !delta.holder.eq_ignore_ascii_case(&self.config.executor)
            {
                return Err(CtlError::ProtocolViolation(format!(
                    "holder {} does not match executor {}",
                    delta.holder, self.config.executor
                )));
            }
            if delta.amount.parse::<i128>().is_err() {
                return Err(CtlError::ProtocolViolation(format!(
                    "invalid signed decimal amount: {}",
                    delta.amount
                )));
            }
        }

        let seq = self.next_seq();
        let ts_ms = self.clock.wall_now_ms();

        let settled = match self.tracker.report_outcome(
            seq,
            ts_ms,
            order_id,
            result.clone(),
            gas_spent_wei,
            block,
            receipt_status,
            token_deltas,
        ) {
            Ok(s) => s,
            Err(e) => {
                // Fail-closed (Python: self._halt("malformed_receipt"), live_submitter.py:1546-1547):
                // the order stays in flight, no refund is booked, the gate halts.
                let reason = e.halt_reason();
                self.halt(&reason);
                return Err(CtlError::SettlementHalt(reason));
            }
        };

        if let Some(settlement) = settled {
            // The booked gas comes from the settlement model, not from the caller.
            let gas_spent_wei = settlement.gas_spent_wei;
            // Settle lease refund: worst_case - booked gas
            if settlement.refund_wei > 0 {
                self.lease.modify(|l| {
                    l.spend_left_wei = l.spend_left_wei.saturating_add(settlement.refund_wei);
                });
            }

            // Presend journal durable outcome
            // The exact line the bridge will receive is journaled with the outcome (item 5).
            let outcome_line = match serde_json::to_string(&OutboundMessage::OrderOutcome(
                settlement.outcome.clone(),
            )) {
                Ok(l) => l,
                Err(e) => {
                    let e = CtlError::from(e);
                    self.halt(&format!("JOURNAL_OUTCOME_FAILED: {}", e));
                    return Err(e);
                }
            };
            if let Err(e) = self.journal.append_outcome_with_msg(
                order_id,
                result.as_str(),
                gas_spent_wei,
                &outcome_line,
            ) {
                self.halt(&format!("JOURNAL_WRITE_FAILED: {}", e));
                return Err(e);
            }

            // In-flight cleared
            self.in_flight.store(false, Ordering::Release);

            let result_code = match settlement.outcome.result {
                OutcomeResult::Success => 1,
                OutcomeResult::Revert => 2,
                OutcomeResult::NotIncluded => 3,
                OutcomeResult::ExpiredUnknown => 4,
                OutcomeResult::SkippedOnchain => 5,
            };
            let ev = FundsEvent::new_outcome(
                ts_ms,
                seq,
                order_id,
                &settlement.outcome.tx_hash,
                result_code,
                gas_spent_wei,
                block,
                receipt_status,
            );
            self.emit_funds_event(ev);
            self.send_outbound(OutboundMessage::OrderOutcome(settlement.outcome.clone()));

            Ok(Some(settlement.outcome))
        } else {
            Ok(None)
        }
    }

    /// Polls outcome tracker for 30s timeouts. If timed out, reports expired_unknown.
    pub fn poll_timeouts(&self) -> Result<Option<OrderOutcome>, CtlError> {
        let seq = self.next_seq();
        let ts_ms = self.clock.wall_now_ms();
        let now_ns = self.clock.monotonic_now_ns();

        if let Some(settlement) = self.tracker.check_timeouts(seq, ts_ms, now_ns) {
            // m2: durable outcome FIRST, then release the in-flight slot (same order as
            // report_outcome). If the journal write fails the slot stays held and the gate halts:
            // an order whose outcome is not durable must never be followed by another send.
            let outcome_line = match serde_json::to_string(&OutboundMessage::OrderOutcome(
                settlement.outcome.clone(),
            )) {
                Ok(l) => l,
                Err(e) => {
                    let e = CtlError::from(e);
                    self.halt(&format!("JOURNAL_OUTCOME_FAILED: {}", e));
                    return Err(e);
                }
            };
            if let Err(e) = self.journal.append_outcome_with_msg(
                &settlement.order_id,
                OutcomeResult::ExpiredUnknown.as_str(),
                settlement.gas_spent_wei,
                &outcome_line,
            ) {
                self.halt(&format!("JOURNAL_WRITE_FAILED: {}", e));
                return Err(e);
            }
            self.in_flight.store(false, Ordering::Release);

            let ev = FundsEvent::new_outcome(
                ts_ms,
                seq,
                &settlement.order_id,
                &settlement.outcome.tx_hash,
                4, // expired_unknown
                settlement.gas_spent_wei,
                None,
                None,
            );
            self.emit_funds_event(ev);
            self.send_outbound(OutboundMessage::OrderOutcome(settlement.outcome.clone()));

            Ok(Some(settlement.outcome))
        } else {
            Ok(None)
        }
    }

    // ========================================================================
    // Control plane updates from Python
    // ========================================================================

    pub fn grant_lease(&self, grant: &GrantLease) -> Result<LeaseAck, CtlError> {
        // R2: a halted gate (startup reconciliation inconsistency, NONCE_AHEAD_OF_CHAIN, any halt) never
        // grants a lease; it waits for a human. Reconciliation always runs before the control plane
        // accepts a bridge, so a lease can only ever follow a clean reconciliation.
        if self.is_halted() {
            let reason = self.halt_reason().unwrap_or_else(|| "HALTED".to_string());
            let ts_ms = self.clock.wall_now_ms();
            self.events.log(
                ts_ms,
                "lease_grant_refused",
                &serde_json::json!({ "lease_id": grant.lease_id, "reason": format!("gate halted: {}", reason) }),
            );
            return Err(CtlError::AlreadyHalted(reason));
        }
        // 11b: the lease slot holds at most 64 bytes of lease_id. A longer id used to be silently
        // truncated, so revoke / heartbeat (which carry the full id) could never match it.
        // Refuse the grant with a distinct reason; no lease state changes.
        if grant.lease_id.len() > MAX_LEASE_ID_BYTES {
            let reason = format!(
                "LEASE_ID_TOO_LONG: lease_id is {} bytes (max {})",
                grant.lease_id.len(),
                MAX_LEASE_ID_BYTES
            );
            let ts_ms = self.clock.wall_now_ms();
            self.events.log(
                ts_ms,
                "lease_grant_refused",
                &serde_json::json!({ "lease_id": grant.lease_id, "reason": reason }),
            );
            return Err(CtlError::LeaseRefused(reason));
        }
        // Absolute spend cap (P4e-3 item 3). Python (8eef5af live_submitter.py:420-421):
        //   `if type(m) is not int or not (0 < m <= ABSOLUTE_MAX_SPEND_WEI):` -> SendRefused.
        // A refused grant changes no lease state.
        if let Err(e) =
            gas_settle::validate_lease_limits(grant.max_spend_wei, grant.max_gas_wei_per_order)
        {
            let ts_ms = self.clock.wall_now_ms();
            self.events.log(
                ts_ms,
                "lease_grant_refused",
                &serde_json::json!({ "lease_id": grant.lease_id, "reason": e.to_string() }),
            );
            return Err(CtlError::LeaseRefused(e.to_string()));
        }

        let current_nonce = self.local_nonce.load(Ordering::Acquire);
        if grant.nonce_expected != current_nonce {
            let reason = format!(
                "grant_lease nonce_expected {} does not match local_nonce {}",
                grant.nonce_expected, current_nonce
            );
            self.halt(&reason);
            return Err(CtlError::ProtocolViolation(reason));
        }

        let now_ns = self.clock.monotonic_now_ns();
        let expiry_ns = now_ns.saturating_add(grant.ttl_s.saturating_mul(1_000_000_000));

        let mut id_bytes = [0u8; 64];
        let id_bytes_slice = grant.lease_id.as_bytes();
        let id_len = id_bytes_slice.len().min(64);
        id_bytes[..id_len].copy_from_slice(&id_bytes_slice[..id_len]);

        self.lease.write(LeaseSnapshot {
            active: true,
            lease_id_bytes: id_bytes,
            lease_id_len: id_len,
            orders_left: grant.max_orders,
            spend_left_wei: grant.max_spend_wei,
            max_gas_wei_per_order: grant.max_gas_wei_per_order,
            ttl_s: grant.ttl_s,
            expiry_monotonic_ns: expiry_ns,
            nonce_expected: grant.nonce_expected,
        });

        let seq = self.next_seq();
        let ts_ms = self.clock.wall_now_ms();
        let ack = LeaseAck {
            msg_type: "lease_ack".to_string(),
            seq,
            ts_ms,
            lease_id: Some(grant.lease_id.clone()),
            orders_left: grant.max_orders,
            spend_left_wei: grant.max_spend_wei,
        };

        self.events.log(ts_ms, "lease_granted", &grant.lease_id);
        self.send_outbound(OutboundMessage::LeaseAck(ack.clone()));

        Ok(ack)
    }

    /// Generates an idle lease_ack message (heartbeat from Rust to Python).
    /// If an active lease is held and unexpired, includes current orders_left and spend_left_wei.
    /// Otherwise returns lease_id = None (null in JSON).
    pub fn create_idle_lease_ack(&self) -> LeaseAck {
        let seq = self.next_seq();
        let ts_ms = self.clock.wall_now_ms();
        let now_ns = self.clock.monotonic_now_ns();
        let lease = self.lease.read();
        if lease.active && now_ns < lease.expiry_monotonic_ns {
            LeaseAck {
                msg_type: "lease_ack".to_string(),
                seq,
                ts_ms,
                lease_id: Some(lease.lease_id_str().to_string()),
                orders_left: lease.orders_left,
                spend_left_wei: lease.spend_left_wei,
            }
        } else {
            LeaseAck {
                msg_type: "lease_ack".to_string(),
                seq,
                ts_ms,
                lease_id: None,
                orders_left: 0,
                spend_left_wei: 0,
            }
        }
    }

    pub fn revoke_lease(&self, lease_id: &str, reason: &str) {
        self.lease.modify(|l| {
            if l.lease_id_str() == lease_id {
                l.active = false;
            }
        });

        let ts_ms = self.clock.wall_now_ms();
        self.events.log(
            ts_ms,
            "lease_revoked",
            &serde_json::json!({
                "lease_id": lease_id,
                "reason": reason,
            }),
        );
    }

    pub fn process_heartbeat(&self, hb: &Heartbeat) {
        let now_ns = self.clock.monotonic_now_ns();
        self.last_heartbeat_monotonic_ns
            .store(now_ns, Ordering::Release);
        self.has_heartbeat.store(true, Ordering::Release);
        self.governor_ok.store(hb.governor_ok, Ordering::Release);

        if !hb.governor_ok {
            // governor_ok = false treated as revoke per spec
            self.lease.modify(|l| l.active = false);
        } else if hb.lease_ttl_refreshed && hb.lease_id.is_some() {
            let hb_lease = hb.lease_id.as_deref().unwrap_or("");
            self.lease.modify(|l| {
                if l.active && l.lease_id_str() == hb_lease {
                    l.expiry_monotonic_ns =
                        now_ns.saturating_add(l.ttl_s.saturating_mul(1_000_000_000));
                }
            });
        }

        let ts_ms = self.clock.wall_now_ms();
        self.events
            .log(ts_ms, "heartbeat", &hb.lease_id.as_deref().unwrap_or("-"));
    }

    pub fn process_outcome_ack(&self, ack: &OutcomeAck) {
        let last_id = self.last_sent_order_id.lock().unwrap();
        let matches_last = match *last_id {
            Some(ref expected_id) => expected_id == &ack.order_id,
            None => false,
        };

        let ts_ms = self.clock.wall_now_ms();
        if matches_last {
            if !ack.governor_ok {
                self.halt("outcome_ack governor_ok = false");
            } else {
                // Must durably append outcome_ack before releasing pending in memory.
                // If append fails, latch halted with JOURNAL_WRITE_FAILED and keep pending.
                match self.journal.append_outcome_ack(&ack.order_id) {
                    Ok(_) => {
                        self.outcome_ack_pending.store(false, Ordering::Release);
                    }
                    Err(e) => {
                        self.events.log(
                            ts_ms,
                            "outcome_ack_journal_failed",
                            &format!("{}: {}", ack.order_id, e),
                        );
                        self.halt(&format!("JOURNAL_WRITE_FAILED: outcome_ack append failed: {}", e));
                    }
                }
            }
        } else if ack.governor_ok {
            // Unmatched / out-of-order ACK does not clear memory pending for current expected order.
            if let Err(e) = self.journal.append_outcome_ack(&ack.order_id) {
                self.events.log(
                    ts_ms,
                    "outcome_ack_journal_failed",
                    &format!("{}: {}", ack.order_id, e),
                );
            }
        }
        self.events.log(ts_ms, "outcome_ack", &ack.order_id);
    }

    pub fn mark_connection_lost(&self) {
        self.connection_lost.store(true, Ordering::Release);
        self.governor_ok.store(false, Ordering::Release);
        self.has_heartbeat.store(false, Ordering::Release);
        let ts_ms = self.clock.wall_now_ms();
        self.events.log(ts_ms, "connection_lost", &"lost");
    }

    fn record_refusal(&self, order: &CheckOrder, reason: RefusalReason) -> Refusal {
        let idx = reason as usize;
        if idx < self.refusal_counters.len() {
            self.refusal_counters[idx].fetch_add(1, Ordering::Relaxed);
        }

        let seq = self.next_seq();
        let ts_ms = self.clock.wall_now_ms();
        let outbound = OutboundRefused {
            msg_type: "refused".to_string(),
            seq,
            ts_ms,
            order_id: order.order_id.clone(),
            reason: reason.as_str().to_string(),
            quote_block: order.quote_block,
            head_block: order.head_block,
        };

        let ev = FundsEvent::new_refused(
            ts_ms,
            seq,
            &order.order_id,
            reason.as_str(),
            order.quote_block,
            order.head_block,
        );
        self.emit_funds_event(ev);
        self.send_outbound(OutboundMessage::Refused(outbound));

        Refusal {
            order_id: order.order_id.clone(),
            reason,
            quote_block: order.quote_block,
            head_block: order.head_block,
        }
    }

    fn send_outbound(&self, msg: OutboundMessage) {
        if let Ok(slot) = self.outbound_tx.lock() {
            if let Some(ref tx) = *slot {
                let _ = tx.send(msg);
            }
        }
    }

    pub fn refusal_count(&self, reason: RefusalReason) -> u64 {
        let idx = reason as usize;
        if idx < self.refusal_counters.len() {
            self.refusal_counters[idx].load(Ordering::Relaxed)
        } else {
            0
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn refusal_counters_capacity_covers_all_variants() {
        const { assert!(RefusalReason::VARIANT_COUNT <= 32) };
        for variant in RefusalReason::ALL {
            assert!((variant as usize) < 32);
        }
    }
}
