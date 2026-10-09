//! `rh-engine run` coordinator connecting Pipeline to the send chain (P3-C3c).
//!
//! SAFETY GUARANTEES:
//! 1. Live mode exists only with the `live` feature and requires every runtime arming check.
//!    Without that feature only refuse, shadow, and test-mock modes are available.
//! 2. H1 path safety: strictly rejects ANY path under /home/ubuntu/rh.
//! 3. H2 loopback network safety: verifies loopback endpoint when TEST_BYPASSES_COMPILED.
//! 4. T2b + D8: Hot thread NEVER performs file IO (`hot_thread_file_writes == 0`) or blocking RPC (`hot_thread_rpc == 0`).
//!    Diagnostics go through lock-free SPSC ring to AuxDiagWriter.
//! 5. Rate limits AuxDiagWriter to `--diag-max-mbps` when diag-dir and state-dir reside on the same device.
//! 6. Full control plane v0.3 protocol support over UDS (`ctl.sock`).

use crate::canonical_batch::{CanonicalBatchWorker, WorkerConfig};
use crate::converter::node_full_log_to_raw_log_with_wall;
use crate::diag_writer::{AuxDiagWriter, DiagWriterConfig, assert_funds_paths_outside_diag};
use crate::live_rpc::{LiveRpc, LiveRpcConfig};
use crate::order_adapter::OrderAdapterConfig;
use crate::order_flow::{
    AuxOutcomeJob, FeedArrivals, GAS_PRICE_TTL_MS, GasPriceCache, NonceCache, OrderPath,
    OrderStamps, spawn_gas_price_refresher, spawn_nonce_poller,
};
use crate::pool_whitelist::PoolWhitelist;
use crate::safety::assert_backdoor_build_is_offline;
use crate::worker_pool::RpcWorkerPool;

use clap::Args;
use hdrhistogram::Histogram;
#[cfg(feature = "live")]
use rh_ctl::clock::Clock;
use rh_ctl::clock::{BlockClock, HeadStatus, SystemClock};
use rh_ctl::events::EventsLogger;
use rh_ctl::flock::StateFlock;
use rh_ctl::gate::{Gate, GateConfig};
use rh_ctl::journal::PresendJournal;
use rh_ctl::kill_file::KillFileChecker;
use rh_ctl::server::{ControlPlaneServer, ServerConfig, verify_parent_dir};
use rh_ctl::tracker::OutcomeTracker;

use rh_sender::Sender;
#[cfg(feature = "test-mock")]
use rh_sender::mock_server::MockTlsServer;
#[cfg(feature = "test-mock")]
use rh_sender::{LiveKeys, SenderConfig};
#[cfg(feature = "test-mock")]
use rh_signer::key::load_key_file_with_expected_address;
use rh_signer::signer::ExecutorSigner;
use rh_submit::path_safety::verify_paths_safe;
use rh_submit::{SubmitMode, Submitter};

use rh_hotpath::event::HotpathEvent;
use rh_hotpath::node::{NodeIngestConfig, run_node_ingest};
use rh_hotpath::stats::LiveCounters;
#[cfg(all(feature = "test-mock", debug_assertions))]
use rh_replay::block_batch::VerifiedBlockBatch;
use rh_replay::clock::ClockMode;
use rh_replay::compare::Local2DedupTicket;
use rh_replay::loader::load_watchlist;
use rh_replay::pipeline::{LogOutcome, Pipeline};
use rh_replay::replay::V4_POOL_MANAGER_ADDRESS;
use rh_replay::rpc::RpcClient;
use rh_replay::types::{PairPersistenceTable, PoolId, TaxCache, format_address};

use serde_json::json;
use sha2::{Digest, Sha256};
#[cfg(feature = "test-mock")]
use std::collections::HashMap;
use std::collections::HashSet;
use std::fs::File;
use std::io::{BufWriter, Write};
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::mpsc::{Receiver, Sender as StdSender, SyncSender, channel, sync_channel};
use std::time::{Duration, Instant, SystemTime};

#[cfg(feature = "test-mock")]
const TEST_SEED: &[u8] = b"p2_golden_deterministic_test_seed_15dbb6e_offline_only";
const EXECUTOR_ADDRESS: &str = "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D";

fn canonical_batch_identity_sha256(batch: &rh_replay::block_batch::VerifiedBlockBatch) -> String {
    let mut digest = Sha256::new();
    for entry in batch.logs() {
        digest.update(batch.block().to_be_bytes());
        digest.update(entry.block_hash);
        digest.update(entry.log.tx_hash);
        digest.update(entry.log.log_index.to_be_bytes());
    }
    hex::encode(digest.finalize())
}

fn startup_anchor_is_still_current(
    startup_ready: bool,
    catchup_inflight: bool,
    current_head: u64,
    producer_head: u64,
    initial_head: u64,
) -> bool {
    !startup_ready
        && !catchup_inflight
        && current_head <= initial_head
        && producer_head <= initial_head
}

struct BlockFinalTimingWriter {
    attempted: AtomicU64,
    tx: Option<SyncSender<serde_json::Value>>,
    dropped: Arc<AtomicU64>,
    worker: Option<std::thread::JoinHandle<std::io::Result<u64>>>,
}

impl BlockFinalTimingWriter {
    fn start(path: &std::path::Path) -> std::io::Result<Self> {
        use std::fs::OpenOptions;
        let file = OpenOptions::new().write(true).create_new(true).open(path)?;
        let (tx, rx) = sync_channel::<serde_json::Value>(16_384);
        let dropped = Arc::new(AtomicU64::new(0));
        let worker_dropped = dropped.clone();
        let worker = std::thread::Builder::new().name("block-final-timing-jsonl".into()).spawn(move || {
            let mut out = BufWriter::new(file);
            let mut written = 0u64;
            for row in rx {
                serde_json::to_writer(&mut out, &row)?;
                out.write_all(b"\n")?;
                out.flush()?;
                written += 1;
            }
            let count = worker_dropped.load(Ordering::Acquire);
            serde_json::to_writer(&mut out, &json!({"record":"writer_footer","records_written":written,"records_dropped":count,"coverage_complete":count==0}))?;
            out.write_all(b"\n")?;
            out.flush()?;
            Ok(written)
        })?;
        Ok(Self {
            attempted: AtomicU64::new(0),
            tx: Some(tx),
            dropped,
            worker: Some(worker),
        })
    }

    fn record(&self, mut row: serde_json::Value) {
        let sequence=self.attempted.fetch_add(1,Ordering::Relaxed);
        if let Some(object)=row.as_object_mut(){
            object.insert("timing_record_sequence".into(),json!(sequence));
            object.insert("diagnostic_records_dropped".into(),json!(self.dropped.load(Ordering::Acquire)));
        }
        let Some(tx) = &self.tx else {
            return;
        };
        if tx.try_send(row).is_err() {
            self.dropped.fetch_add(1, Ordering::Relaxed);
        }
    }

    fn finish(mut self) -> std::io::Result<(u64, u64)> {
        self.tx.take();
        let written = self
            .worker
            .take()
            .expect("timing writer joined once")
            .join()
            .map_err(|_| std::io::Error::other("timing writer panicked"))??;
        Ok((written, self.dropped.load(Ordering::Acquire)))
    }
}

#[cfg(test)]
mod timing_observation_tests {
    use super::*;
    #[test]
    fn bounded_writer_exposes_missing_record_without_requiring_footer() {
        let (tx,rx)=sync_channel(1);
        let writer=BlockFinalTimingWriter{attempted:AtomicU64::new(0),tx:Some(tx),
            dropped:Arc::new(AtomicU64::new(0)),worker:None};
        writer.record(json!({"record":"t023c_hot_complete","canonical_log_count":0}));
        writer.record(json!({"record":"t023c_background_result","job_id":7}));
        let first=rx.try_recv().unwrap();
        assert_eq!(first["canonical_log_count"],0);
        assert_eq!(first["timing_record_sequence"],0);
        assert_eq!(first["diagnostic_records_dropped"],0);
        writer.record(json!({"record":"t023c_hot_complete","canonical_log_count":0}));
        let third=rx.try_recv().unwrap();
        assert_eq!(third["timing_record_sequence"],2);
        assert_eq!(third["diagnostic_records_dropped"],1);
        assert_eq!(writer.dropped.load(Ordering::Acquire),1);
        // No file or footer is needed to see this gap; the trailing in-flight job is
        // still censored, so this is not a claim of complete experiment coverage.
    }
}

#[cfg(all(test, feature = "test-mock"))]
trait Local2DedupCommit {
    fn record_local2_order_sent(&mut self, ticket: Local2DedupTicket);
    fn advance_sent_generation(&mut self);
}

#[cfg(all(test, feature = "test-mock"))]
impl Local2DedupCommit for Pipeline<'_> {
    fn record_local2_order_sent(&mut self, ticket: Local2DedupTicket) {
        Pipeline::record_local2_order_sent(self, ticket);
    }
    fn advance_sent_generation(&mut self) {
        Pipeline::advance_sent_generation(self);
    }
}

#[cfg(all(test, feature = "test-mock"))]
fn commit_local2_ticket_if_sent<P: Local2DedupCommit>(
    pipeline: &mut P,
    ticket: Option<Local2DedupTicket>,
    result: &crate::order_flow::OrderResult,
) {
    if matches!(result, crate::order_flow::OrderResult::Sent { .. }) {
        if let Some(ticket) = ticket {
            pipeline.record_local2_order_sent(ticket);
        } else {
            pipeline.advance_sent_generation();
        }
    }
}

fn handle_order_and_commit_sent(
    order_path: &mut OrderPath,
    pipeline: &mut Pipeline<'_>,
    order: &serde_json::Value,
    stamps: &OrderStamps,
    head: u64,
    ticket: Option<Local2DedupTicket>,
) -> crate::order_flow::OrderResult {
    let order_id = order
        .get("order_id")
        .and_then(|v| v.as_str())
        .unwrap_or("unknown")
        .to_string();

    // 1. Pre-send Durable Intent: persist conservative dedup ticket to PresendJournal BEFORE send.
    // If append fails, refuse order and fail-closed (NEVER send to network).
    if let Some(ref t) = ticket {
        let record = rh_ctl::types::DedupTicketRecord {
            order_id: order_id.clone(),
            pool_a: t.dk.0.clone(),
            pool_b: t.dk.1.clone(),
            fee: t.dk.2,
            fingerprint: t.fingerprint.clone(),
            block: t.block,
        };
        if let Err(e) = order_path.gate.append_dedup_ticket(&record) {
            return crate::order_flow::OrderResult::Error(format!(
                "FATAL: presend dedup ticket journal write failure: {}", e
            ));
        }
        // The durable ticket is deliberately conservative: once an attempt is durably recorded,
        // this process must reject the same opportunity even when later Gate/adapter checks refuse it.
        pipeline.record_local2_order_attempt(t.clone());
    }

    // 2. Submit order to network
    let result = order_path.handle_order(order, stamps, head);

    // 3. Commit to memory pipeline if Sent; advance generation
    if matches!(result, crate::order_flow::OrderResult::Sent { .. }) {
        if let Some(ticket) = ticket {
            pipeline.record_local2_order_sent(ticket);
        } else {
            pipeline.advance_sent_generation();
        }
    }
    result
}

#[cfg(all(test, feature = "test-mock"))]
mod local2_sent_ticket_tests {
    use super::commit_local2_ticket_if_sent;
    use crate::order_flow::OrderResult;
    use rh_replay::compare::Local2DedupTicket;
    use rh_replay::pipeline::Pipeline;
    use std::cell::RefCell;

    #[test]
    fn only_exact_sent_result_commits_candidate_ticket() {
        #[derive(Default)]
        struct CommitLog(RefCell<Vec<Local2DedupTicket>>);
        impl super::Local2DedupCommit for CommitLog {
            fn record_local2_order_sent(&mut self, ticket: Local2DedupTicket) {
                self.0.borrow_mut().push(ticket);
            }
            fn advance_sent_generation(&mut self) {}
        }
        let mut pipeline = CommitLog::default();
        let ticket = Local2DedupTicket {
            dk: ("a".into(), "b".into(), 900),
            fingerprint: "fp-ticket".into(),
            block: 900,
        };

        for result in [
            OrderResult::RefusedByMode {
                order_id: "x".into(),
            },
            OrderResult::Refused {
                code: "gate_in_flight".into(),
                detail: "held".into(),
            },
            OrderResult::Error("submit failure".into()),
        ] {
            commit_local2_ticket_if_sent(&mut pipeline, Some(ticket.clone()), &result);
            assert!(pipeline.0.borrow().is_empty());
        }
        commit_local2_ticket_if_sent(
            &mut pipeline,
            Some(ticket.clone()),
            &OrderResult::Sent {
                order_id: "x".into(),
                tx_hash: "0xabc".into(),
            },
        );
        assert_eq!(&*pipeline.0.borrow(), &[ticket]);
        println!("ORDER_RESULT_TICKET_BRANCH refused_by_mode/refused/error=unmarked sent=marked");
    }

    #[test]
    fn test_presend_dedup_ticket_fail_closed_and_crash_recovery() {
        use rh_ctl::types::DedupTicketRecord;
        use rh_ctl::journal::PresendJournal;
        use std::os::unix::fs::PermissionsExt;
        let temp_dir = tempfile::tempdir().unwrap();
        let _ = std::fs::set_permissions(temp_dir.path(), std::fs::Permissions::from_mode(0o700));
        let journal_path = temp_dir.path().join("presend_intent.bin");

        // 1. Open PresendJournal
        let journal = PresendJournal::open(&journal_path).expect("open journal");
        let ticket_rec = DedupTicketRecord {
            order_id: "lr-test-1".into(),
            pool_a: "tokenA".into(),
            pool_b: "tokenB".into(),
            fee: 300,
            fingerprint: "fp_test_100".into(),
            block: 100,
        };

        // 2. Pre-send append succeeds
        journal.append_dedup_ticket(&ticket_rec).expect("append ticket");

        // 3. Inject fault into sync (fail-closed)
        journal.sync_fault_hook().fail_sync.store(true, std::sync::atomic::Ordering::SeqCst);
        let ticket_fail = DedupTicketRecord {
            order_id: "lr-test-2".into(),
            pool_a: "tokenC".into(),
            pool_b: "tokenD".into(),
            fee: 300,
            fingerprint: "fp_test_101".into(),
            block: 101,
        };
        assert!(journal.append_dedup_ticket(&ticket_fail).is_err(), "must fail-closed on sync failure");
        journal.sync_fault_hook().fail_sync.store(false, std::sync::atomic::Ordering::SeqCst);

        // 4. Simulate crash and recovery from durable journal
        drop(journal);
        let reopened_journal = PresendJournal::open(&journal_path).expect("reopen");
        let recovered = reopened_journal.recover_dedup_tickets().expect("recover");
        assert_eq!(recovered.len(), 1, "only durable ticket must be recovered");
        assert_eq!(recovered[0].order_id, "lr-test-1");
        assert_eq!(recovered[0].fingerprint, "fp_test_100");

        // Restore through the same Pipeline API used at engine startup and prove the exact
        // opportunity is rejected by the production dedup predicate after journal reopen.
        let cfg = rh_replay::config::Config::default();
        let wl = rh_replay::types::RuntimeWatchlist {
            pool_meta: Default::default(),
            pool_props: Default::default(),
            pair_index: Vec::new(),
            pair_to_pools: Default::default(),
            v3_onchain_venues: Default::default(),
        };
        let mut pipeline = Pipeline::new(
            &cfg,
            &wl,
            None,
            rh_replay::types::TaxCache::default(),
            rh_replay::types::PairPersistenceTable::default(),
            None,
        );
        let recovered_ticket = rh_replay::compare::Local2DedupTicket {
            dk: (recovered[0].pool_a.clone(), recovered[0].pool_b.clone(), recovered[0].fee),
            fingerprint: recovered[0].fingerprint.clone(),
            block: recovered[0].block,
        };
        pipeline.record_local2_order_attempt(recovered_ticket.clone());
        assert!(pipeline.local2_ticket_blocks_candidate(&recovered_ticket),
            "journal-recovered ticket must block the same opportunity in the restarted Pipeline");
    }
}

#[cfg(feature = "live")]
struct ShutdownCompletion(Arc<AtomicBool>);

#[cfg(feature = "live")]
impl Drop for ShutdownCompletion {
    fn drop(&mut self) {
        self.0.store(true, Ordering::Release);
    }
}

#[derive(Args, Debug, Clone)]
pub struct RunArgs {
    /// Operational mode: refuse | shadow | mock-live; live is available only with feature `live`.
    #[arg(long)]
    pub mode: String,

    /// Optional JSON file with public HTTPS broadcast endpoint URLs and API-key file references.
    /// Absent by default; enabled only in a production live build.
    #[arg(long)]
    pub broadcast_config: Option<PathBuf>,

    /// Optional JSONL output file path for bounded, nonblocking sender observations.
    /// Absent by default (None): no handle, thread, or file is created; zero hotpath overhead.
    #[arg(long)]
    pub sender_observations_out: Option<PathBuf>,

    /// Quote only after a complete canonical block batch has been verified.
    /// Defaults to the existing per-log path for compatibility.
    #[arg(long, value_enum, default_value = "legacy")]
    pub quote_mode: rh_replay::config::QuoteMode,

    /// Experimental canonical-log hot lane plus detached cold scan; shadow only.
    #[arg(long)]
    pub t023c_split_scan: bool,

    /// Optional unsigned shadow candidate JSONL output. Refused outside shadow mode.
    #[arg(long)]
    pub shadow_candidates_out: Option<PathBuf>,

    /// Public owner address recorded with shadow candidate evidence.
    #[arg(long)]
    pub shadow_owner_address: Option<String>,

    /// Control plane UDS socket path (parent directory must be 0700)
    #[arg(long)]
    pub ctl_sock: PathBuf,

    /// State directory for presend journal, state flock, events, trace
    #[arg(long)]
    pub state_dir: PathBuf,

    /// Path to pool whitelist file
    #[arg(long)]
    pub pool_whitelist: Option<PathBuf>,

    /// Diagnostic directory for engine_diag.jsonl and metrics.json
    #[arg(long)]
    pub diag_dir: Option<PathBuf>,

    /// Maximum disk throughput for diag writer in MB/s when on same device as state_dir
    #[arg(long, default_value_t = 2)]
    pub diag_max_mbps: u64,

    /// Archive directory (EBS side) receiving closed diag segments, copied by the aux thread under --diag-max-mbps
    #[arg(long)]
    pub diag_archive_dir: Option<PathBuf>,

    /// Rotate the active diag file after this many MiB
    #[arg(long, default_value_t = 64)]
    pub diag_rotate_mb: u64,

    /// Rotate the active diag file after this many seconds
    #[arg(long, default_value_t = 3600)]
    pub diag_rotate_secs: u64,

    /// Optional path to kill file (default: <state-dir>/LIVE_STOP)
    #[arg(long)]
    pub kill_file: Option<PathBuf>,

    /// Nitro node WebSocket endpoint
    #[arg(long, default_value = "ws://127.0.0.1:8548")]
    pub node_ws: String,

    /// Nitro node RPC HTTP URL
    #[arg(long, default_value = "http://127.0.0.1:8547")]
    pub rpc_url: String,

    /// Optional feed WebSocket or HTTP URL
    #[arg(long)]
    pub feed_url: Option<String>,

    /// Path to exported watchlist JSON
    #[arg(long)]
    pub watchlist: PathBuf,

    /// Path to tax cache JSON
    #[arg(long)]
    pub tax_cache: PathBuf,

    /// Path to pair persistence table JSON
    #[arg(long)]
    pub pair_persistence: PathBuf,

    /// Run duration in seconds (optional)
    #[arg(long)]
    pub duration_s: Option<u64>,

    /// Number of worker threads for background RPC (default 4)
    #[arg(long, default_value_t = 4)]
    pub num_workers: usize,

    /// Per-call RPC timeout in milliseconds
    #[arg(long, default_value_t = 800)]
    pub rpc_timeout_ms: u64,

    /// Allow non-loopback RPC URL
    #[arg(long, default_value_t = false)]
    pub allow_remote_rpc: bool,

    /// Maximum quote lag in blocks
    #[arg(long, default_value_t = 100)]
    pub max_quote_lag_blocks: u64,

    /// Maximum node head age in milliseconds (hard upper bound 1000)
    #[arg(long)]
    pub max_head_age_ms: Option<u64>,

    /// Required prolonged head-stale threshold; halt remains latched after feed recovery.
    #[arg(long)]
    pub head_stale_halt_ms: Option<u64>,

    /// Required post-send nonce-ahead grace window in nanoseconds.
    #[arg(long)]
    pub nonce_ahead_grace_ns: Option<u64>,

    /// Required maximum nonce poller snapshot age in nanoseconds.
    #[arg(long)]
    pub poller_stale_bound_ns: Option<u64>,

    /// Required continuous poller-stale halt threshold in nanoseconds.
    #[arg(long)]
    pub poller_continuous_stale_halt_ns: Option<u64>,

    // Pipeline tuning flags
    #[arg(long, default_value_t = 1000.0)]
    pub min_pool_usd_volume: f64,

    #[arg(long, default_value_t = 0.10)]
    pub max_pair_close_le1_frac: f64,

    #[arg(long, default_value = "allow")]
    pub pair_persist_unknown: String,

    #[arg(long, default_value_t = 0.0)]
    pub min_pair_persist_p50_blocks: f64,

    #[arg(long, default_value_t = 0.03)]
    pub min_net_profit_usd: f64,

    #[arg(long, default_value_t = 3.0)]
    pub min_effective_excess_bps: f64,

    #[arg(long, default_value = "on")]
    pub effective_fee_hurdle: String,

    #[arg(long, default_value_t = true)]
    pub skip_hooked_signals: bool,

    #[arg(long, default_value_t = 60.0)]
    pub market_refs_interval: f64,

    #[arg(long, default_value_t = 16)]
    pub bootstrap_concurrency: usize,

    /// Orders built per log: best1 or all (default: best1)
    #[arg(long, value_enum, default_value = "best1")]
    pub orders_per_log: rh_replay::config::OrdersPerLog,

    #[arg(long)]
    pub eth_price_usd: Option<f64>,

    #[arg(long, default_value_t = 0.1)]
    pub base_fee_gwei: f64,

    /// Test-only loopback sequencer port.
    #[cfg(any(test, feature = "test-mock"))]
    #[arg(long)]
    pub mock_sequencer_port: Option<u16>,

    /// Test-only JSONL of Pipeline-shaped orders sent through the normal OrderPath and Gate checks.
    #[cfg(any(test, feature = "test-mock"))]
    #[arg(long, hide = true)]
    pub test_inject_orders: Option<PathBuf>,

    /// Test-only delay before injected orders become eligible for the loop.
    #[cfg(any(test, feature = "test-mock"))]
    #[arg(long, hide = true, default_value_t = 0)]
    pub test_inject_delay_ms: u64,

    /// Test-only external release file for deterministic injected-order timing.
    #[cfg(feature = "test-mock")]
    #[arg(long, hide = true)]
    pub test_inject_trigger_file: Option<PathBuf>,

    /// Test-only observation file written after the injected order reaches OrderPath.
    #[cfg(feature = "test-mock")]
    #[arg(long, hide = true)]
    pub test_inject_observation_file: Option<PathBuf>,

    /// Test-only verified canonical fixture source for same-runner Pipeline/Gate regression.
    #[cfg(all(feature = "test-mock", debug_assertions))]
    #[arg(skip)]
    pub test_verified_batch_rx: Option<crossbeam_channel::Receiver<VerifiedBlockBatch>>,
    #[cfg(all(feature = "test-mock", debug_assertions))]
    #[arg(skip)]
    pub test_batch_event_tx: Option<crossbeam_channel::Sender<TestBatchDispatchEvent>>,
    #[cfg(all(feature = "test-mock", debug_assertions))]
    #[arg(skip)]
    pub test_batch_control_rx: Option<crossbeam_channel::Receiver<TestBatchDispatchControl>>,

    /// Session id used in order ids (default rhengine<unix time>)
    #[arg(long)]
    pub run_id: Option<String>,

    /// Required, strictly validated JSON config; executor version, guard/residual settings, and caps must be explicit
    #[arg(long)]
    pub plan_config: Option<PathBuf>,

    /// Startup ETH/USD for the order drift guard (omit = guard off)
    #[arg(long)]
    pub eth_usd_start: Option<f64>,

    /// Max order age in ms (Python DEFAULT_MAX_ORDER_AGE_MS)
    #[arg(long, default_value_t = 1500.0)]
    pub max_order_age_ms: f64,

    /// Python DEFAULT_MAX_FEE_MULTIPLIER
    #[arg(long, default_value_t = 2.0)]
    pub max_fee_multiplier: f64,

    /// Python DEFAULT_GAS_LIMIT_MULTIPLIER
    #[arg(long, default_value_t = 1.3)]
    pub gas_limit_multiplier: f64,

    /// Python MIN_BLOCK_MARGIN
    #[arg(long, default_value_t = 15)]
    pub min_block_margin: u64,

    /// Python MIN_DEADLINE_MARGIN_S
    #[arg(long, default_value_t = 1.5)]
    pub min_deadline_margin_s: f64,

    /// eth_gasPrice refresh period of the aux thread (ms)
    #[arg(long, default_value_t = 1000)]
    pub gas_price_refresh_ms: u64,

    /// Receipt polling deadline in seconds (live defaults to 30).
    #[arg(long, default_value_t = 30)]
    pub receipt_timeout_seconds: u64,

    /// Receipt polling block horizon after the send head (live defaults to 15 blocks).
    #[arg(long, default_value_t = 15)]
    pub receipt_max_block_margin: u64,

    /// Expected signer address (informational for the ctl hello in refuse/shadow; mandatory in live).
    #[arg(long, alias = "expected-address")]
    pub signer_expected_address: Option<String>,

    /// Explicit confirmation flag required for --mode live
    #[arg(long, default_value_t = false)]
    pub i_understand_this_sends_real_transactions: bool,

    /// Path to signer private key file (required for --mode live, 0600 or 0400 permissions)
    #[arg(long)]
    pub key_file: Option<PathBuf>,

    /// Path to SignerLimits JSON file (required for --mode live)
    #[arg(long)]
    pub limits_file: Option<PathBuf>,

    /// Maximum allowed orders in the current session (P4 default 20 in live mode; exceeding this halts the engine)
    #[arg(long)]
    pub max_orders_session: Option<u64>,

    /// Maximum cumulative worst-case gas in wei for the current session (exceeding this halts the engine)
    #[arg(long)]
    pub max_worst_gas_wei_session: Option<String>,

    /// Synthetic outcome delay in milliseconds for mock-live receipt polling
    #[arg(long, default_value_t = 50)]
    pub synthetic_outcome_delay_ms: u64,

    /// Interval in milliseconds for the aux thread to poll eth_getTransactionCount (default 250)
    #[arg(long, default_value_t = 250)]
    pub nonce_poll_interval_ms: u64,

    /// Explicitly disable nonce poller (testing/offline control; forbidden in live mode)
    #[arg(long, default_value_t = false)]
    pub no_nonce_poller: bool,

    /// Seconds to wait for a valid bridge lease and governor heartbeat during live startup.
    #[arg(long, default_value_t = 30)]
    pub bridge_startup_timeout_seconds: u64,
}

/// Controls and observations for a fixture batch evaluated by the actual runner Pipeline.
/// This interface exists only in debug test-mock builds; it is not CLI or serialized state.
#[cfg(all(feature = "test-mock", debug_assertions))]
#[derive(Clone, Debug)]
pub enum TestBatchDispatchControl {
    Continue,
    ContinueAfterGateReleased,
    SendOrderBeforeCandidate(serde_json::Value),
}

#[cfg(all(feature = "test-mock", debug_assertions))]
#[derive(Clone, Debug)]
pub enum TestBatchDispatchEvent {
    CandidateEvaluated {
        block: u64,
        ticket: Local2DedupTicket,
        gate_snapshot: Option<bool>,
        gate_in_flight_now: bool,
        committed_before_send: bool,
    },
    GateReleased {
        gate_in_flight: bool,
        outcome_ack_pending: bool,
    },
    InterposedOrder {
        result_kind: String,
        gate_in_flight_after: bool,
    },
    CandidateDispatched {
        result_kind: String,
        gate_in_flight_after: bool,
        committed_after_send: bool,
        sent_generation_before: u64,
        sent_generation_after: u64,
    },
}

#[cfg(all(feature = "test-mock", debug_assertions))]
fn test_order_result_kind(result: &crate::order_flow::OrderResult) -> String {
    match result {
        crate::order_flow::OrderResult::Sent { .. } => "sent".to_string(),
        crate::order_flow::OrderResult::Refused { code, .. } => format!("refused:{code}"),
        crate::order_flow::OrderResult::RefusedByMode { .. } => "refused_by_mode".to_string(),
        crate::order_flow::OrderResult::Error(_) => "error".to_string(),
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum EngineMode {
    Refuse,
    Shadow,
    MockLive,
    #[cfg(feature = "live")]
    Live,
}

fn split_scan_mode_allowed(mode: EngineMode) -> bool {
    if mode == EngineMode::Shadow {
        return true;
    }
    #[cfg(feature = "live")]
    if mode == EngineMode::Live {
        return true;
    }
    #[cfg(feature = "test-mock")]
    if mode == EngineMode::MockLive {
        return true;
    }
    false
}

impl EngineMode {
    pub fn parse(s: &str) -> Result<Self, String> {
        match s.to_ascii_lowercase().as_str() {
            "refuse" => Ok(Self::Refuse),
            "shadow" => Ok(Self::Shadow),
            "mock-live" | "mock_live" => {
                #[cfg(not(feature = "test-mock"))]
                {
                    Err("mock-live mode is compile-time absent in this build (requires feature test-mock)".to_string())
                }
                #[cfg(feature = "test-mock")]
                {
                    Ok(Self::MockLive)
                }
            }
            #[cfg(feature = "live")]
            "live" => Ok(Self::Live),
            #[cfg(not(feature = "live"))]
            "live" => Err(
                "Live mode is compile-time absent in this binary (requires feature 'live')"
                    .to_string(),
            ),
            other => Err(format!(
                "invalid mode '{}': must be refuse | shadow | mock-live{}",
                other,
                if cfg!(feature = "live") {
                    " | live"
                } else {
                    ""
                }
            )),
        }
    }
}

#[cfg(feature = "test-mock")]
const TEST_SIGNER_ADDRESS: &str = "0xeBbd172E9608706716E174b32C7DEeCa5aa6cD2C";

#[cfg(feature = "test-mock")]
fn derive_test_key_bytes() -> [u8; 32] {
    let mut hasher = Sha256::new();
    hasher.update(TEST_SEED);
    hasher.finalize().into()
}

struct EngineBlockClock {
    local_head: AtomicU64,
}

impl EngineBlockClock {
    fn new(initial_head: u64) -> Self {
        Self {
            local_head: AtomicU64::new(initial_head),
        }
    }

    fn set_head(&self, head: u64) {
        self.local_head.fetch_max(head, Ordering::SeqCst);
    }
}

impl BlockClock for EngineBlockClock {
    fn head_block(&self) -> u64 {
        self.local_head
            .load(Ordering::SeqCst)
            .max(rh_hotpath::node::latest_node_head())
    }

    fn head_status(&self) -> rh_ctl::clock::HeadStatus {
        let status = rh_hotpath::node::latest_node_head_status();
        rh_ctl::clock::HeadStatus {
            age_ms: status.age_ms,
            ws_up: status.ws_up,
        }
    }
}

#[cfg(feature = "test-mock")]
fn create_test_golden_signer(whitelist_pools: Option<&[String]>) -> Result<ExecutorSigner, String> {
    let key_bytes = derive_test_key_bytes();
    let key_hex = hex::encode(key_bytes);

    let tmp = tempfile::tempdir().map_err(|e| format!("create key tempdir: {}", e))?;
    let dir = tmp.path();
    let _ = std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700));
    let key_file = dir.join("test_golden_key.txt");
    {
        let mut f = File::create(&key_file).map_err(|e| format!("create key file: {}", e))?;
        f.write_all(format!("0x{}\n", key_hex).as_bytes())
            .map_err(|e| format!("write key file: {}", e))?;
    }
    let _ = std::fs::set_permissions(&key_file, std::fs::Permissions::from_mode(0o600));

    let redacted_key = load_key_file_with_expected_address(&key_file, TEST_SIGNER_ADDRESS)
        .map_err(|e| format!("load test key file: {}", e))?;

    let allowed_tokens = vec![
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73".to_string(), // WETH
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168".to_string(), // USDC
        "0x38b2d137f8646b2b48981442c5b967d8f4bc9243".to_string(), // USDT
    ];

    let mut max_amount_in = HashMap::new();
    max_amount_in.insert(
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168".to_string(),
        500_000_000u128,
    );
    max_amount_in.insert(
        "0x38b2d137f8646b2b48981442c5b967d8f4bc9243".to_string(),
        500_000_000u128,
    );
    max_amount_in.insert(
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73".to_string(),
        200_000_000_000_000_000u128,
    );

    let mut allowed_pools = vec![
        "0xc31e54c7a869b9fcbecc14363cf510d1c41fa443".to_string(),
        "0x17c14d2c404d167802b16c450d3c99f88f2c4f4d".to_string(),
        "0x1111111111111111111111111111111111111111".to_string(),
        "0x2222222222222222222222222222222222222222".to_string(),
        "0x3333333333333333333333333333333333333333".to_string(),
        "0x4444444444444444444444444444444444444444".to_string(),
        "0x5555555555555555555555555555555555555555".to_string(),
    ];

    if let Some(wp) = whitelist_pools {
        for p in wp {
            let p_norm = p.to_lowercase();
            if !allowed_pools
                .iter()
                .any(|x| x.eq_ignore_ascii_case(&p_norm))
            {
                allowed_pools.push(p_norm);
            }
        }
    }

    ExecutorSigner::new(
        redacted_key,
        TEST_SIGNER_ADDRESS,
        EXECUTOR_ADDRESS,
        &allowed_tokens,
        &allowed_pools,
        &max_amount_in,
        3_000_000,
        1_000_000_000,
        120,
        600,
    )
    .map_err(|e| format!("create ExecutorSigner: {:?}", e))
}

pub fn run_engine(args: RunArgs, stop_flag: Arc<AtomicBool>) -> anyhow::Result<serde_json::Value> {
    let mode = EngineMode::parse(&args.mode).map_err(|e| anyhow::anyhow!(e))?;
    if args.broadcast_config.is_some() {
        #[cfg(feature = "live")]
        {
            anyhow::ensure!(
                mode == EngineMode::Live,
                "--broadcast-config requires --mode live"
            );
            #[cfg(any(feature = "test-mock", test))]
            anyhow::bail!("--broadcast-config is disabled in test/refuse builds");
        }
        #[cfg(not(feature = "live"))]
        anyhow::bail!("--broadcast-config requires a production live build");
    }
    // Validate only public config shape before safety gates. URL/auth values
    // referenced by the environment are intentionally resolved after L2 gates.
    #[cfg(all(feature = "live", not(test)))]
    let mut parallel_broadcast_config = args
        .broadcast_config
        .as_deref()
        .map(rh_sender::BroadcastConfig::read)
        .transpose()
        .map_err(|error| anyhow::anyhow!("invalid broadcast configuration: {}", error))?;
    anyhow::ensure!(
        args.shadow_candidates_out.is_none() || mode == EngineMode::Shadow,
        "--shadow-candidates-out is allowed only with --mode shadow"
    );
    anyhow::ensure!(
        args.shadow_candidates_out.is_none() == args.shadow_owner_address.is_none(),
        "--shadow-candidates-out and --shadow-owner-address must be supplied together"
    );
    anyhow::ensure!(
        !args.t023c_split_scan
            || (split_scan_mode_allowed(mode)
                && args.quote_mode == rh_replay::config::QuoteMode::BlockFinal),
        "--t023c-split-scan requires --mode shadow|live --quote-mode block-final (mock-live only in test builds)"
    );
    let max_head_age_ms = required_gate_timing("max-head-age-ms", args.max_head_age_ms, mode)?;
    let head_stale_halt_ms = args
        .head_stale_halt_ms
        .ok_or_else(|| anyhow::anyhow!("startup error: --head-stale-halt-ms is required"))?;
    anyhow::ensure!(
        head_stale_halt_ms > max_head_age_ms,
        "head_stale_halt_ms must exceed max_head_age_ms to preserve the refuse-only interval"
    );
    let nonce_ahead_grace_ns =
        required_gate_timing("nonce-ahead-grace-ns", args.nonce_ahead_grace_ns, mode)?;
    let poller_stale_bound_ns =
        required_gate_timing("poller-stale-bound-ns", args.poller_stale_bound_ns, mode)?;
    let poller_continuous_stale_halt_ns = required_gate_timing(
        "poller-continuous-stale-halt-ns",
        args.poller_continuous_stale_halt_ns,
        mode,
    )?;
    validate_max_head_age_ms(max_head_age_ms)?;
    #[cfg(feature = "live")]
    if mode == EngineMode::Live {
        anyhow::ensure!(
            poller_stale_bound_ns <= 2_000_000_000,
            "live poller snapshot bound must be <= 2000000000 ns"
        );
    }

    #[cfg(feature = "live")]
    let shutdown_complete = Arc::new(AtomicBool::new(false));
    #[cfg(feature = "live")]
    let _shutdown_completion = ShutdownCompletion(shutdown_complete.clone());
    #[cfg(feature = "live")]
    let internal_shutdown_started = Arc::new(AtomicBool::new(false));

    // D7: modes that reach signing (mock-live now, live later) require --eth-usd-start
    #[cfg(feature = "live")]
    let reaches_signing = matches!(mode, EngineMode::MockLive | EngineMode::Live);
    #[cfg(not(feature = "live"))]
    let reaches_signing = matches!(mode, EngineMode::MockLive);
    if reaches_signing {
        match args.eth_usd_start {
            Some(v) if v.is_finite() && v > 0.0 => {}
            _ => {
                anyhow::bail!(
                    "D7 startup error: mode '{}' reaches signing and strictly requires positive --eth-usd-start",
                    args.mode
                );
            }
        }
    }

    // N3 / N4: the plan config is mandatory and strictly validated BEFORE anything is opened. A missing file, an
    // unknown / unimplemented key, a missing executor_version / band / residual or a missing cap refuses to start.
    let (plan_cfg, plan_cfg_json): (Arc<rh_plan::LivePlanConfig>, serde_json::Value) = {
        let p = args.plan_config.as_ref().ok_or_else(|| {
            anyhow::anyhow!("N4 startup error: --plan-config is required (no implicit defaults: executor_version / guard band / residual / caps must be explicit)")
        })?;
        let v: serde_json::Value = serde_json::from_str(&std::fs::read_to_string(p)?)
            .map_err(|e| anyhow::anyhow!("plan config {:?}: {}", p, e))?;
        let typed = rh_plan::LivePlanConfig::from_json_strict(&v)
            .map_err(|e| anyhow::anyhow!("N3/N4 plan config {:?} rejected: {}", p, e))?;
        (Arc::new(typed), v)
    };
    // D9: a missing --pool-whitelist refuses to start (Python: an empty whitelist is fail-closed).
    if args.pool_whitelist.is_none() {
        anyhow::bail!(
            "D9 startup error: --pool-whitelist is required in every mode (missing => refuse to start)"
        );
    }

    let kill_file = args
        .kill_file
        .clone()
        .unwrap_or_else(|| args.state_dir.join("LIVE_STOP"));

    // L2: Live mode armed guards (all must be satisfied to enter live mode)
    #[cfg(feature = "live")]
    if mode == EngineMode::Live {
        if !args.i_understand_this_sends_real_transactions {
            anyhow::bail!(
                "L2 armed check failed: --mode live requires explicit flag --i-understand-this-sends-real-transactions"
            );
        }
        if std::env::var("RH_LIVE_ARMED").as_deref() != Ok("1") {
            anyhow::bail!(
                "L2 armed check failed: --mode live requires environment variable RH_LIVE_ARMED=1"
            );
        }
        if args.key_file.is_none() {
            anyhow::bail!("L2 armed check failed: --mode live requires --key-file");
        }
        if args
            .signer_expected_address
            .as_ref()
            .map(|s| s.trim())
            .unwrap_or("")
            .is_empty()
        {
            anyhow::bail!(
                "L2 armed check failed: --mode live requires --expected-address (or --signer-expected-address)"
            );
        }
        if args.limits_file.is_none() {
            anyhow::bail!("L2 armed check failed: --mode live requires --limits-file");
        }
        let limits_file = args.limits_file.as_ref().unwrap();
        let limits_txt = std::fs::read_to_string(limits_file)
            .map_err(|e| anyhow::anyhow!("L2 read limits file {:?}: {}", limits_file, e))?;
        let parsed_limits = rh_submit::signer_load::SignerLimits::from_json_str(&limits_txt)
            .map_err(|e| anyhow::anyhow!("L2 parse limits file {:?}: {}", limits_file, e))?;
        if !parsed_limits
            .executor_address
            .trim()
            .eq_ignore_ascii_case(EXECUTOR_ADDRESS)
        {
            anyhow::bail!(
                "L2 armed check failed: limits executor_address {} does not match EXECUTOR_ADDRESS {}",
                parsed_limits.executor_address,
                EXECUTOR_ADDRESS
            );
        }
        let session_max_orders = args.max_orders_session.ok_or_else(|| {
            anyhow::anyhow!("L3 live mode requires --max-orders-session (no implicit default)")
        })?;
        if session_max_orders == 0 {
            anyhow::bail!("L3 live session limit refuses --max-orders-session 0");
        }
        let session_gas_cap = args
            .max_worst_gas_wei_session
            .as_deref()
            .ok_or_else(|| anyhow::anyhow!("L3 live mode requires --max-worst-gas-wei-session"))?
            .trim()
            .parse::<u128>()
            .map_err(|e| {
                anyhow::anyhow!("invalid --max-worst-gas-wei-session decimal u128: {}", e)
            })?;
        if session_gas_cap == 0 {
            anyhow::bail!("L3 live session limit refuses --max-worst-gas-wei-session 0");
        }
        if args.receipt_timeout_seconds == 0 || args.receipt_max_block_margin == 0 {
            anyhow::bail!(
                "L4 live receipt timeout and block horizon must both be greater than zero"
            );
        }
        if args.bridge_startup_timeout_seconds == 0 {
            anyhow::bail!("L2 bridge startup timeout must be greater than zero");
        }
        if kill_file.exists() {
            anyhow::bail!(
                "L2 armed check failed: LIVE_STOP kill file exists at {:?}, refusing to start in live mode",
                kill_file
            );
        }
        if args.no_nonce_poller {
            anyhow::bail!(
                "L2 armed check failed: --mode live forbids --no-nonce-poller (active nonce poller is mandatory)"
            );
        }
        // F-1: Arming requires tax-cache freshness: oldest entry (or file meta) >= now - 24h
        crate::tax_guard::validate_tax_cache_freshness(
            &args.tax_cache,
            crate::tax_guard::DEFAULT_MAX_TAX_CACHE_AGE_SECONDS,
        )
        .map_err(|e| anyhow::anyhow!("L2 armed check failed: {}", e))?;

        let read_url = url::Url::parse(&args.rpc_url)
            .map_err(|e| anyhow::anyhow!("L2 local read RPC URL is invalid: {}", e))?;
        let local_loopback_dev_rpc = cfg!(debug_assertions)
            && read_url.scheme() == "http"
            && read_url
                .host_str()
                .is_some_and(crate::live_rpc::is_loopback_host)
            && read_url.port().is_some();
        let local_node_rpc = read_url.scheme() == "http"
            && read_url.host_str() == Some("127.0.0.1")
            && read_url.port_or_known_default() == Some(8547);
        if args.allow_remote_rpc || (!local_node_rpc && !local_loopback_dev_rpc) {
            anyhow::bail!(
                "L2 armed check failed: live mode requires the node's local read RPC at http://127.0.0.1:8547"
            );
        }
    }

    let diag_dir = args
        .diag_dir
        .clone()
        .unwrap_or_else(|| args.state_dir.join("diag"));

    let state_file = args.state_dir.join("submitter_state.json");
    let journal_path = args.state_dir.join("presend_intent.bin");
    let events_path = args.state_dir.join("events.jsonl");

    // D8 addendum: FUNDS events / journal / state must never be derived from (or live under) --diag-dir.
    assert_funds_paths_outside_diag(
        &diag_dir,
        &[
            &journal_path,
            &events_path,
            &state_file,
            &kill_file,
            &args.ctl_sock,
        ],
    )
    .map_err(|e| anyhow::anyhow!("D8 placement violation: {}", e))?;

    // 1. H1 Path Safety: strictly reject ANY path under /home/ubuntu/rh
    verify_paths_safe(
        &args.ctl_sock,
        &args.state_dir,
        &kill_file,
        args.pool_whitelist.as_deref(),
    )
    .map_err(|e| anyhow::anyhow!("H1 path safety violation: {}", e))?;

    verify_paths_safe(
        &diag_dir,
        &args.watchlist,
        &args.tax_cache,
        Some(&args.pair_persistence),
    )
    .map_err(|e| anyhow::anyhow!("H1 path safety violation: {}", e))?;

    if let Some(ref a) = args.diag_archive_dir {
        verify_paths_safe(a, &diag_dir, &args.state_dir, None)
            .map_err(|e| anyhow::anyhow!("H1 path safety violation: {}", e))?;
    }

    if let Some(ref k) = args.key_file {
        verify_paths_safe(k, &args.state_dir, &kill_file, None)
            .map_err(|e| anyhow::anyhow!("H1 path safety violation for key_file: {}", e))?;
    }
    if let Some(ref l) = args.limits_file {
        verify_paths_safe(l, &args.state_dir, &kill_file, None)
            .map_err(|e| anyhow::anyhow!("H1 path safety violation for limits_file: {}", e))?;
    }

    // 2. H2 Loopback Endpoint Safety (shared helper from rh_submit)
    {
        let mut endpoints: Vec<&str> = vec![args.node_ws.as_str(), args.rpc_url.as_str()];
        if let Some(ref feed) = args.feed_url {
            endpoints.push(feed.as_str());
        }
        let submit_mode = match mode {
            EngineMode::Refuse => SubmitMode::Refuse,
            EngineMode::Shadow => SubmitMode::Shadow,
            EngineMode::MockLive => SubmitMode::MockLive,
            #[cfg(feature = "live")]
            EngineMode::Live => SubmitMode::Live,
        };
        assert_backdoor_build_is_offline(submit_mode, &endpoints)
            .map_err(|e| anyhow::anyhow!("H2 network safety violation: {}", e))?;
    }

    // 3. Pool whitelist loading
    let whitelist = match args.pool_whitelist {
        Some(ref wl_path) => {
            Some(PoolWhitelist::load_from_file(wl_path).map_err(|e| anyhow::anyhow!(e))?)
        }
        None => anyhow::bail!("D9 startup error: --pool-whitelist is required in every mode"),
    };

    // 4. Verify ctl_sock parent dir permissions (0700 & current uid)
    verify_parent_dir(&args.ctl_sock)
        .map_err(|e| anyhow::anyhow!("ctl_sock parent directory permission error: {:?}", e))?;

    // 5. State directory initialization (0700)
    std::fs::create_dir_all(&args.state_dir)?;
    let _ = std::fs::set_permissions(&args.state_dir, std::fs::Permissions::from_mode(0o700));

    // 6. Non-blocking state flock
    let state_flock = StateFlock::acquire(&state_file);
    if !state_flock.is_held() {
        anyhow::bail!(
            "unable to acquire exclusive state flock on {:?}.lock",
            state_file
        );
    }

    // 7. Presend journal & events logger

    let journal = Arc::new(PresendJournal::open(&journal_path)?);
    let events = Arc::new(EventsLogger::open(&events_path)?);
    let kill_checker = KillFileChecker::new(kill_file.clone());
    let tracker = Arc::new(OutcomeTracker::new());
    let clock = Arc::new(SystemClock::new());

    // 8. Aux Diag Writer (T2b + D8)
    let diag_writer = Arc::new(AuxDiagWriter::spawn_with(
        DiagWriterConfig::new(&diag_dir, &args.state_dir, args.diag_max_mbps, 8192)
            .archive_dir(args.diag_archive_dir.clone())
            .rotation(
                args.diag_rotate_mb.saturating_mul(1024 * 1024),
                args.diag_rotate_secs,
            ),
    )?);
    eprintln!("{}", diag_writer.placement().log_line());

    // Initial head block via RPC
    let rpc_cfg = LiveRpcConfig {
        url: args.rpc_url.clone(),
        timeout: Duration::from_millis(args.rpc_timeout_ms),
        allow_remote_rpc: args.allow_remote_rpc,
    };
    let mut bootstrap_rpc = LiveRpc::new(rpc_cfg.clone())
        .map_err(|e| anyhow::anyhow!("Failed to connect LiveRpc at {}: {}", args.rpc_url, e))?;
    let (head_res, _) = bootstrap_rpc
        .call_raw("eth_blockNumber", &[])
        .map_err(|e| anyhow::anyhow!("Initial eth_blockNumber failed: {}", e))?;
    let head_str = head_res.ok_or_else(|| anyhow::anyhow!("eth_blockNumber returned empty"))?;
    let clean_head = head_str.strip_prefix("0x").unwrap_or(&head_str);
    let initial_head = u64::from_str_radix(clean_head, 16)?;
    #[cfg(all(feature = "test-mock", debug_assertions))]
    let test_batch_injection = args.test_verified_batch_rx.is_some();
    #[cfg(not(all(feature = "test-mock", debug_assertions)))]
    let test_batch_injection = false;
    let initial_head_hash =
        if args.quote_mode == rh_replay::config::QuoteMode::BlockFinal && !test_batch_injection {
            let (anchor_res, anchor_err) = bootstrap_rpc
                .call_raw(
                    "eth_getBlockByNumber",
                    &[json!(format!("0x{initial_head:x}")), json!(false)],
                )
                .map_err(|e| anyhow::anyhow!("Initial canonical anchor read failed: {e}"))?;
            let anchor_value: serde_json::Value =
                serde_json::from_str(&anchor_res.ok_or_else(|| {
                    anyhow::anyhow!(
                        "Initial canonical anchor empty: {}",
                        anchor_err.unwrap_or_default()
                    )
                })?)
                .map_err(|e| anyhow::anyhow!("Initial canonical anchor JSON failed: {e}"))?;
            rh_replay::types::parse_b256(
                anchor_value
                    .get("hash")
                    .and_then(serde_json::Value::as_str)
                    .ok_or_else(|| anyhow::anyhow!("Initial canonical anchor hash missing"))?,
            )
            .map_err(|e| anyhow::anyhow!("Initial canonical anchor hash malformed: {e}"))?
        } else {
            [0; 32]
        };
    // The node ingest thread refreshes this atomic over its websocket; every BlockClock read sees that latest sample.
    rh_hotpath::node::reset_latest_node_head(initial_head);
    let block_clock = Arc::new(EngineBlockClock::new(initial_head));

    // P4c2: reconcile the durable journal against the local node before constructing a live Gate.
    #[cfg(feature = "live")]
    let (initial_nonce, reconciled_open_orders) = if mode == EngineMode::Live {
        let signer_address = args.signer_expected_address.as_deref().unwrap();
        let journal_orders = journal
            .open_orders_cached()
            .map_err(|e| anyhow::anyhow!("L2 journal recovery failed: {}", e))?;
        let read_rpc = rh_submit::reconcile::HttpReadRpcClient::new(&args.rpc_url);
        let reconciliation =
            rh_submit::reconcile::reconcile_startup(journal_orders, signer_address, &read_rpc)
                .map_err(|e| anyhow::anyhow!("L2 startup nonce reconcile failed: {}", e))?;
        if let Some(reason) = reconciliation.inconsistency.as_deref() {
            anyhow::bail!(
                "L2 startup nonce reconciliation refused live mode: {}",
                reason
            );
        }
        (reconciliation.local_nonce, Some(reconciliation.open_orders))
    } else {
        (0, None)
    };
    #[cfg(not(feature = "live"))]
    let (initial_nonce, reconciled_open_orders) = (0, None::<Vec<rh_ctl::types::OrderSent>>);

    // 9. Gate setup
    let (gate_mode_str, submit_mode, armed, cli_confirmed) = match mode {
        EngineMode::Refuse => ("refuse".to_string(), SubmitMode::Refuse, false, false),
        EngineMode::Shadow => ("shadow".to_string(), SubmitMode::Shadow, false, false),
        EngineMode::MockLive => ("mock-live".to_string(), SubmitMode::MockLive, true, true),
        #[cfg(feature = "live")]
        EngineMode::Live => ("live".to_string(), SubmitMode::Live, true, true),
    };

    let gate_config = GateConfig {
        mode: gate_mode_str.clone(),
        armed,
        cli_confirmed,
        max_quote_lag_blocks: args.max_quote_lag_blocks,
        max_head_age_ms,
        initial_nonce,
        executor: EXECUTOR_ADDRESS.to_string(),
        require_nonce_snapshot: armed,
        nonce_ahead_grace_ns,
        poller_stale_bound_ns,
        poller_continuous_stale_halt_ns,
    };

    // 10. Signer setup. refuse/shadow construct NO signer (no key material in the process). Only the test-mock
    //     mock-live mode derives the public golden test signer; there is no other signer constructor in the
    //     engine (the live loader `rh_submit::signer_load::load_signer_from_files` is not wired to any mode yet).
    let effective_max_orders = args.max_orders_session;
    let effective_max_worst_wei = args
        .max_worst_gas_wei_session
        .as_deref()
        .map(|s| {
            s.trim().parse::<u128>().map_err(|e| {
                anyhow::anyhow!("invalid --max-worst-gas-wei-session decimal u128: {}", e)
            })
        })
        .transpose()?;

    #[allow(unused_mut)]
    let mut gate = Gate::new(
        clock.clone(),
        gate_config,
        state_flock,
        kill_checker,
        journal,
        events,
        tracker,
    )
    .with_shutdown_flag(stop_flag.clone())
    .with_block_clock(block_clock.clone())
    .with_session_limits(effective_max_orders, effective_max_worst_wei);

    // mock-live has no external account poller; give its test-only sequencer a local nonce
    // snapshot and advance it after each submit attempt, matching the committed gate nonce.
    #[cfg(feature = "test-mock")]
    let mock_nonce_snapshot = if mode == EngineMode::MockLive {
        let snapshot = Arc::new(rh_ctl::nonce::AtomicNonceSnapshot::new(
            gate.local_nonce(),
            initial_head,
            rh_hotpath::clock::mono_ns(),
        ));
        gate.set_nonce_snapshot(snapshot.clone());
        Some(snapshot)
    } else {
        None
    };

    if let Some(open_orders) = reconciled_open_orders.as_ref() {
        gate.set_reconciled_open_orders(open_orders.clone());
    }

    #[cfg(feature = "live")]
    if mode == EngineMode::Live {
        let limits_file = args.limits_file.as_ref().unwrap();
        let limits_txt = std::fs::read_to_string(limits_file)
            .map_err(|e| anyhow::anyhow!("read limits file {:?}: {}", limits_file, e))?;
        let parsed_limits = rh_submit::signer_load::SignerLimits::from_json_str(&limits_txt)
            .map_err(|e| anyhow::anyhow!("parse limits file {:?}: {}", limits_file, e))?;
        let max_fee: u128 = parsed_limits
            .max_fee_per_gas
            .parse()
            .map_err(|e| anyhow::anyhow!("limits max_fee_per_gas parse error: {}", e))?;
        gate = gate.with_signer_limits(parsed_limits.max_gas_limit, max_fee);
    }

    let gate = Arc::new(gate);

    // 10. Refuse/shadow construct no signer. Test-mock uses a deterministic test key; live loads the
    //     externally protected key and SignerLimits through the checked file loader.
    #[cfg(feature = "test-mock")]
    let wl_pools_ref = whitelist.as_ref().map(|w| w.allowed_pools());
    #[cfg(feature = "test-mock")]
    let signer: Option<Arc<ExecutorSigner>> = if mode == EngineMode::MockLive {
        Some(Arc::new(
            create_test_golden_signer(wl_pools_ref).map_err(|e| anyhow::anyhow!(e))?,
        ))
    } else {
        None
    };

    #[cfg(all(feature = "live", not(feature = "test-mock")))]
    let signer: Option<Arc<ExecutorSigner>> = if mode == EngineMode::Live {
        let key_file = args.key_file.as_ref().unwrap();
        let expected_address = args.signer_expected_address.as_ref().unwrap();
        let limits_file = args.limits_file.as_ref().unwrap();
        let s =
            rh_submit::signer_load::load_signer_from_files(key_file, expected_address, limits_file)
                .map_err(|e| anyhow::anyhow!("L2 signer load failed: {}", e))?;
        Some(Arc::new(s))
    } else {
        None
    };
    #[cfg(all(not(feature = "test-mock"), not(feature = "live")))]
    let signer: Option<Arc<ExecutorSigner>> = None;
    let signer_address: String = match (&signer, &args.signer_expected_address) {
        (Some(s), _) => s.address().to_string(),
        (None, Some(a)) => a.clone(),
        (None, None) => String::new(),
    };

    // Attach the P4c2 pre-send nonce snapshot poller to the Gate that reserves orders.
    #[cfg(feature = "live")]
    let p4c_start_mono_ns = clock.monotonic_now_ns();
    #[cfg(feature = "live")]
    let _p4c_nonce_poller = if mode == EngineMode::Live {
        let snapshot = Arc::new(rh_ctl::nonce::AtomicNonceSnapshot::new(
            initial_nonce,
            initial_head,
            p4c_start_mono_ns.max(1),
        ));
        let read_rpc = Arc::new(rh_submit::reconcile::HttpReadRpcClient::new(&args.rpc_url));
        let poller = rh_submit::NoncePoller::start(
            read_rpc,
            signer_address.clone(),
            clock.clone(),
            snapshot.clone(),
            Duration::from_millis(args.nonce_poll_interval_ms),
        );
        gate.set_nonce_snapshot(snapshot);
        Some(poller)
    } else {
        None
    };

    // 11. ControlPlaneServer setup
    let server_cfg = ServerConfig {
        socket_path: args.ctl_sock.clone(),
        instance_id: "rh_engine".to_string(),
        version: "0.3".to_string(),
        mode: gate_mode_str.clone(),
        address: signer_address.clone(),
        executor: EXECUTOR_ADDRESS.to_string(),
        armed,
        trace_path: Some(args.state_dir.join("ctl_trace.jsonl")),
    };
    let _ctl_server = ControlPlaneServer::start(server_cfg, gate.clone(), clock.clone())
        .map_err(|e| anyhow::anyhow!("Failed to start ControlPlaneServer: {:?}", e))?;

    // Real freshness guard: wait for background nonce poller to produce a fresh tick.
    #[cfg(feature = "live")]
    if mode == EngineMode::Live {
        let mut fresh_tick_received = false;
        if let Some(ref poller) = _p4c_nonce_poller {
            let snap = poller.snapshot();
            let poller_wait_deadline = Instant::now() + Duration::from_millis(1500);
            while Instant::now() < poller_wait_deadline {
                if snap.is_alive() && snap.read().monotonic_ns > p4c_start_mono_ns {
                    fresh_tick_received = true;
                    break;
                }
                std::thread::sleep(Duration::from_millis(10));
            }
        }
        if !fresh_tick_received {
            anyhow::bail!(
                "L2 armed check failed: live mode nonce poller uninitialized or stale (> 10s)"
            );
        }
    }

    #[cfg(feature = "live")]
    if mode == EngineMode::Live {
        let lease_deadline =
            Instant::now() + Duration::from_secs(args.bridge_startup_timeout_seconds);
        loop {
            if stop_flag.load(Ordering::Acquire) {
                gate.halt_deferred("SIGTERM");
                gate.flush_halted();
                let _ = _ctl_server.wait_for_halted_flush(Duration::from_millis(500));
                anyhow::bail!("ENGINE_STOP_SIGTERM");
            }
            if gate.is_kill_file_present() {
                gate.halt_deferred("LIVE_STOP_PRESENT");
                gate.flush_halted();
                let _ = _ctl_server.wait_for_halted_flush(Duration::from_millis(500));
                anyhow::bail!(
                    "L2 live startup refused: LIVE_STOP appeared while waiting for bridge lease"
                );
            }
            if gate.is_halted() {
                gate.flush_halted();
                let _ = _ctl_server.wait_for_halted_flush(Duration::from_millis(500));
                anyhow::bail!(
                    "L2 live startup refused while waiting for bridge lease: {}",
                    gate.halt_reason().unwrap_or_else(|| "HALTED".to_string())
                );
            }
            let now_ns = clock.monotonic_now_ns();
            if gate.lease_is_active()
                && gate.is_governor_ok()
                && !gate.is_heartbeat_timed_out()
                && gate.current_lease_expiry_ns() > now_ns
            {
                break;
            }
            if Instant::now() >= lease_deadline {
                anyhow::bail!(
                    "L2 live startup refused: no active bridge lease and fresh governor heartbeat within {} seconds",
                    args.bridge_startup_timeout_seconds
                );
            }
            std::thread::sleep(Duration::from_millis(10));
        }
    }

    #[cfg(feature = "live")]
    let kill_watch_handle = if mode == EngineMode::Live {
        let watched_gate = gate.clone();
        let watched_stop = stop_flag.clone();
        let watched_complete = shutdown_complete.clone();
        let watched_internal_shutdown = internal_shutdown_started.clone();
        Some(
            std::thread::Builder::new()
                .name("live-stop-watch".to_string())
                .spawn(move || {
                    while !watched_complete.load(Ordering::Acquire) {
                        let stop_reason = if watched_gate.is_kill_file_present() {
                            watched_gate.halt_deferred("LIVE_STOP_PRESENT");
                            watched_stop.store(true, Ordering::SeqCst);
                            Some(("LIVE_STOP_PRESENT".to_string(), 1))
                        } else if watched_gate.is_halt_latched() {
                            Some((
                                watched_gate.halt_reason().unwrap_or_else(|| "HALTED".to_string()),
                                1,
                            ))
                        } else if watched_stop.load(Ordering::Acquire)
                            && !watched_internal_shutdown.load(Ordering::Acquire)
                        {
                            watched_gate.halt_deferred("SIGTERM");
                            Some(("SIGTERM".to_string(), 143))
                        } else {
                            None
                        };

                        if let Some((reason, exit_code)) = stop_reason {
                            let deadline = Instant::now() + Duration::from_secs(10);
                            while !watched_complete.load(Ordering::Acquire)
                                && Instant::now() < deadline
                            {
                                std::thread::sleep(Duration::from_millis(20));
                            }
                            if !watched_complete.load(Ordering::Acquire) && !cfg!(test) {
                                eprintln!(
                                    "[shutdown-backstop] run_engine did not stop within 10s after {reason}; exiting {exit_code}"
                                );
                                std::process::exit(exit_code);
                            }
                            break;
                        }
                        std::thread::sleep(Duration::from_millis(20));
                    }
                })?,
        )
    } else {
        None
    };
    #[cfg(not(feature = "live"))]
    let kill_watch_handle: Option<std::thread::JoinHandle<()>> = None;

    // 12. Sender & Mock Sequencer setup
    #[cfg(feature = "test-mock")]
    let (_mock_seq, sender) = if mode == EngineMode::MockLive {
        // Always start an internal MockTlsServer so the client TLS trusts the self-signed cert.
        // The mock_sequencer_port arg is reserved for future external-server integration; for now
        // we always start fresh.
        let mock_server =
            MockTlsServer::start_with_san(vec!["127.0.0.1".to_string(), "localhost".to_string()]);
        let port = mock_server.addr().port();
        let client_tls = mock_server.client_config();
        let addr: std::net::SocketAddr = format!("127.0.0.1:{}", port)
            .parse()
            .map_err(|e| anyhow::anyhow!("Failed to parse mock sequencer addr: {}", e))?;

        let sender_cfg = SenderConfig {
            mode: rh_sender::Mode::Live,
            host: "127.0.0.1".to_string(),
            port,
            enable_keep_alive_pinger: false,
        };

        let live_keys = LiveKeys::new_test_token();
        let s = Sender::new_test_mock(sender_cfg, addr, client_tls, Some(live_keys))
            .map_err(|e| anyhow::anyhow!("Failed to create Sender (test-mock): {:?}", e))?;
        (Some(mock_server), Some(s))
    } else {
        (None, None)
    };

    #[cfg(all(feature = "live", test))]
    let sender: Option<Sender> = if mode == EngineMode::Live {
        if let Some(port) = args.mock_sequencer_port {
            let sender_cfg = rh_sender::SenderConfig {
                mode: rh_sender::Mode::Live,
                host: "127.0.0.1".to_string(),
                port,
                enable_keep_alive_pinger: false,
            };
            let addr: std::net::SocketAddr = format!("127.0.0.1:{}", port).parse()?;
            let client_tls = build_loopback_mock_tls_config()
                .map_err(|e| anyhow::anyhow!("Mock loopback TLS config error: {}", e))?;
            Some(
                Sender::init_with_addr_loopback(sender_cfg, addr, client_tls, None)
                    .map_err(|e| anyhow::anyhow!("Failed to create loopback Sender: {:?}", e))?,
            )
        } else {
            let sender_cfg = rh_sender::SenderConfig {
                mode: rh_sender::Mode::Live,
                host: rh_sender::ALLOWED_HOST.to_string(),
                port: rh_sender::ALLOWED_PORT,
                enable_keep_alive_pinger: true,
            };
            Some(
                Sender::new(sender_cfg, None)
                    .map_err(|e| anyhow::anyhow!("Failed to create live Sender: {:?}", e))?,
            )
        }
    } else {
        None
    };

    #[cfg(feature = "live")]
    let live_keys = if mode == EngineMode::Live {
        Some(rh_sender::LiveKeys::load().map_err(|e| anyhow::anyhow!("L2 armed check: {}", e))?)
    } else {
        None
    };
    #[cfg(not(feature = "live"))]
    let live_keys = None;

    // Resolve URL/auth environment references after the complete live gate and
    // key load, but before Sender::new opens its first sequencer connection.
    #[cfg(all(feature = "live", not(test)))]
    let prepared_broadcast_config = parallel_broadcast_config
        .take()
        .map(rh_sender::BroadcastConfig::prepare)
        .transpose()
        .map_err(|error| anyhow::anyhow!("invalid broadcast configuration: {}", error))?;

    #[cfg(all(feature = "live", not(test)))]
    let sender: Option<Sender> = if mode == EngineMode::Live {
        let sender_cfg = rh_sender::SenderConfig {
            mode: rh_sender::Mode::Live,
            host: rh_sender::ALLOWED_HOST.to_string(),
            port: rh_sender::ALLOWED_PORT,
            enable_keep_alive_pinger: true,
        };
        let mut sender = Sender::new(sender_cfg, None)
            .map_err(|e| anyhow::anyhow!("Failed to create live Sender: {:?}", e))?;
        if let Some(config) = prepared_broadcast_config {
            sender
                .enable_parallel_broadcast(config)
                .map_err(|error| anyhow::anyhow!("invalid broadcast configuration: {}", error))?;
        }
        Some(sender)
    } else {
        None
    };

    #[cfg(all(not(feature = "test-mock"), not(feature = "live")))]
    let sender: Option<Sender> = None;

    // 12b. Sender observation runner setup (opt-in)
    let (sender, mut observation_runner) = if let Some(ref obs_path) = args.sender_observations_out {
        let (observer, obs_runner) = crate::sender_observation::start_observation_runner(
            obs_path,
            crate::sender_observation::ObservationConfig::default(),
        )
        .map_err(|e| anyhow::anyhow!("Failed to initialize sender observation runner: {}", e))?;
        let s = sender.map(|s| s.with_observer(observer));
        (s, Some(obs_runner))
    } else {
        (sender, None)
    };

    // 13. Submitter setup
    let mut submitter = match signer {
        Some(sg) => Submitter::new(
            gate.clone(),
            sg,
            sender,
            block_clock.clone(),
            live_keys,
            cli_confirmed,
            submit_mode,
        ),
        None => Submitter::new_unsigned(gate.clone(), sender, block_clock.clone(), submit_mode),
    }
    .map_err(|e| anyhow::anyhow!("Failed to create Submitter: {:?}", e))?;
    // N5: Python `_PreChargeGuard` re-check right before the charge, same thresholds as the adapter's window check.
    submitter.set_plan_config(plan_cfg.clone());
    submitter.set_pre_send_margins(args.min_block_margin, args.min_deadline_margin_s);
    submitter.set_require_explicit_identity(true);

    // 13b. Gas price cache: filled synchronously here (cold path), then refreshed on an aux thread.
    let gas_cache = Arc::new(GasPriceCache::default());
    if let Ok((Some(gp), _)) = bootstrap_rpc.call_raw("eth_gasPrice", &[]) {
        if let Ok(v) = u64::from_str_radix(gp.strip_prefix("0x").unwrap_or(&gp), 16) {
            gas_cache.set(v);
        }
    }
    let _gas_refresher = spawn_gas_price_refresher(
        rpc_cfg.clone(),
        gas_cache.clone(),
        stop_flag.clone(),
        Duration::from_millis(args.gas_price_refresh_ms),
    )?;

    // 13c. Nonce cache: in live mode, populated by the real background nonce poller tick.
    let nonce_cache = Arc::new(NonceCache::default());
    #[cfg(not(feature = "live"))]
    if mode != EngineMode::Refuse {
        nonce_cache.set(initial_nonce);
    }
    #[cfg(feature = "live")]
    let poller_start_mono_ns = rh_hotpath::clock::mono_ns();
    let mut nonce_poller_attached = false;
    if !args.no_nonce_poller {
        match spawn_nonce_poller(
            rpc_cfg.clone(),
            signer_address.clone(),
            nonce_cache.clone(),
            stop_flag.clone(),
            Duration::from_millis(args.nonce_poll_interval_ms),
        ) {
            Ok(_h) => {
                nonce_poller_attached = true;
            }
            Err(_e) =>
            {
                #[cfg(feature = "live")]
                if mode == EngineMode::Live {
                    anyhow::bail!("Failed to spawn nonce poller in live mode: {:?}", _e);
                }
            }
        }
    }

    #[cfg(feature = "live")]
    if mode == EngineMode::Live {
        if !nonce_poller_attached {
            anyhow::bail!("L2 armed check failed: live mode requires active nonce poller attached");
        }
        let poller_deadline = std::time::Instant::now() + Duration::from_millis(2000);
        while std::time::Instant::now() < poller_deadline {
            if nonce_cache.last_updated_mono_ns() >= poller_start_mono_ns
                && nonce_cache.get_fresh(10_000).is_some()
            {
                break;
            }
            std::thread::sleep(Duration::from_millis(20));
        }
        if nonce_cache.last_updated_mono_ns() < poller_start_mono_ns
            || nonce_cache.get_fresh(10_000).is_none()
        {
            anyhow::bail!(
                "L2 armed check failed: live mode nonce poller uninitialized or stale (> 10s)"
            );
        }
    }

    // 14. Aux Outcome Worker
    let (aux_tx, aux_rx): (StdSender<AuxOutcomeJob>, Receiver<AuxOutcomeJob>) = channel();
    let gate_aux = gate.clone();
    #[cfg(feature = "live")]
    let stop_aux = stop_flag.clone();
    #[cfg(feature = "live")]
    let poll_rpc_cfg = rpc_cfg.clone();
    #[cfg(feature = "live")]
    let poll_exec_addr = EXECUTOR_ADDRESS.to_string();
    #[cfg(feature = "live")]
    let receipt_timeout = Duration::from_secs(args.receipt_timeout_seconds);
    #[cfg(feature = "live")]
    let receipt_max_block_margin = args.receipt_max_block_margin;
    let aux_worker_handle = std::thread::Builder::new()
        .name("aux-outcome-worker".to_string())
        .spawn(move || {
            #[cfg(feature = "live")]
            let mut poll_rpc = LiveRpc::new(poll_rpc_cfg.clone()).ok();
            #[cfg(feature = "live")]
            let mut poll_cfg = crate::receipt_poll::ReceiptPollConfig::new(poll_rpc_cfg, poll_exec_addr);
            #[cfg(feature = "live")]
            {
                poll_cfg.timeout = receipt_timeout;
                poll_cfg.max_block_margin = receipt_max_block_margin;
            }
            let wait_stop = AtomicBool::new(false);
            while let Ok(job) = aux_rx.recv() {
                let (res_result, res_gas_spent, res_block, res_status, res_deltas) = if job.needs_polling {
                    #[cfg(feature = "live")]
                    {
                        let rpc_instance = match poll_rpc.as_mut() {
                            Some(r) => r,
                            None => match LiveRpc::new(poll_cfg.rpc_cfg.clone()) {
                                Ok(r) => {
                                    poll_rpc = Some(r);
                                    poll_rpc.as_mut().unwrap()
                                }
                                Err(e) => {
                                    eprintln!(
                                        "[aux-outcome] failed to init LiveRpc for receipt polling: {:?}",
                                        e
                                    );
                                    if let Err(report_err) = gate_aux.report_outcome(
                                        &job.order_id,
                                        rh_ctl::types::OutcomeResult::ExpiredUnknown,
                                        job.worst_case_wei,
                                        None,
                                        None,
                                        Vec::new(),
                                    ) {
                                        eprintln!(
                                            "[aux-outcome] expired_unknown report for {} failed: {:?}",
                                            job.order_id, report_err
                                        );
                                    }
                                    gate_aux.halt_deferred(&format!(
                                        "failed to init LiveRpc for receipt polling: {:?}",
                                        e
                                    ));
                                    continue;
                                }
                            },
                        };
                        let outcome = crate::receipt_poll::poll_receipt_loop(
                            rpc_instance,
                            &job.tx_hash,
                            job.cur_head,
                            job.worst_case_wei,
                            &poll_cfg,
                            &stop_aux,
                        );
                        (
                            outcome.result,
                            outcome.gas_spent_wei,
                            outcome.block,
                            outcome.receipt_status,
                            outcome.token_deltas,
                        )
                    }
                    #[cfg(not(feature = "live"))]
                    {
                        gate_aux.halt("receipt polling job reached a non-live build");
                        (
                            rh_ctl::types::OutcomeResult::ExpiredUnknown,
                            job.worst_case_wei,
                            None,
                            None,
                            Vec::new(),
                        )
                    }
                } else {
                    if job.outcome_delay.as_nanos() > 0 {
                        std::thread::sleep(job.outcome_delay);
                    }
                    (
                        job.outcome_result,
                        job.gas_spent,
                        Some(job.cur_head),
                        Some(job.receipt_status),
                        job.token_deltas,
                    )
                };

                // D5: Presend journal durable outcome fdatasync & Python order_outcome on aux thread!
                if let Err(e) = gate_aux.report_outcome(
                    &job.order_id,
                    res_result,
                    res_gas_spent,
                    res_block,
                    res_status,
                    res_deltas,
                ) {
                    // Fail closed: an outcome that cannot be recorded leaves an unresolved in-flight order.
                    eprintln!("[aux-outcome] report_outcome({}) failed: {:?}", job.order_id, e);
                    gate_aux.halt(&format!("report_outcome failed for {}: {:?}", job.order_id, e));
                    continue;
                }

                // Wait for outcome_ack from Python bridge
                let _ = crate::order_flow::wait_outcome_ack(
                    || gate_aux.is_outcome_ack_pending(),
                    || gate_aux.is_halt_latched(),
                    &wait_stop,
                    Duration::from_secs(5),
                    Duration::from_millis(5),
                );
            }
        })?;

    // 15. Pipeline & Ingest setup
    let watchlist = load_watchlist(&args.watchlist).map_err(|e| anyhow::anyhow!(e))?;
    let tax_cache = TaxCache::load_from_file(&args.tax_cache).map_err(|e| anyhow::anyhow!(e))?;
    let pair_persistence = PairPersistenceTable::load_from_file(&args.pair_persistence)
        .map_err(|e| anyhow::anyhow!(e))?;

    // F-1: Tax cache freshness watchdog: if cache expires while running -> halt (latched)
    #[cfg(feature = "live")]
    let _tax_cache_watchdog = if mode == EngineMode::Live {
        let gate_tax = gate.clone();
        let tax_path = args.tax_cache.clone();
        let stop_tax = stop_flag.clone();
        Some(
            std::thread::Builder::new()
                .name("tax-cache-watchdog".to_string())
                .spawn(move || {
                    while !stop_tax.load(Ordering::Relaxed) && !gate_tax.is_halted() {
                        std::thread::sleep(Duration::from_millis(100));
                        if let Err(e) = crate::tax_guard::validate_tax_cache_freshness(
                            &tax_path,
                            crate::tax_guard::DEFAULT_MAX_TAX_CACHE_AGE_SECONDS,
                        ) {
                            eprintln!(
                                "[tax-cache-watchdog] tax cache expired while running: {}",
                                e
                            );
                            gate_tax.halt_with_alert("TAX_CACHE_EXPIRED", 86400);
                            break;
                        }
                    }
                })?,
        )
    } else {
        None
    };

    let mut addresses: HashSet<String> = HashSet::new();
    for pid in watchlist.pool_meta.keys() {
        match pid {
            PoolId::Address(addr) => {
                addresses.insert(format_address(addr));
            }
            PoolId::V4(_) => {
                addresses.insert(format_address(&V4_POOL_MANAGER_ADDRESS));
            }
        }
    }
    let addresses_vec: Vec<String> = addresses.into_iter().collect();

    let worker_pool = RpcWorkerPool::spawn_live(args.num_workers, rpc_cfg, None)?;

    let canonical_head_proofs =
        if args.quote_mode == rh_replay::config::QuoteMode::BlockFinal && !test_batch_injection {
            let cache = Arc::new(rh_hotpath::node::CanonicalHeadProofCache::default());
            cache
                .set_anchor(initial_head, initial_head_hash)
                .map_err(|e| anyhow::anyhow!("initialize canonical head proof anchor: {e}"))?;
            Some(cache)
        } else {
            None
        };
    let canonical_worker = if let Some(head_proofs) = canonical_head_proofs
        .as_ref()
        .filter(|_| !test_batch_injection)
    {
        let mut rpc = LiveRpc::new(LiveRpcConfig {
            url: args.rpc_url.clone(),
            timeout: Duration::from_millis(args.rpc_timeout_ms),
            allow_remote_rpc: args.allow_remote_rpc,
        })
        .map_err(|e| anyhow::anyhow!("Failed to start canonical verification RPC worker: {e}"))?;
        rpc.set_response_body_limit(64 * 1024 * 1024);
        Some(CanonicalBatchWorker::spawn(
            Box::new(rpc),
            WorkerConfig {
                addresses: addresses_vec.clone(),
                epoch: 1,
                anchor_block: initial_head,
                expected_anchor_hash: initial_head_hash,
                timeout: Duration::from_millis(args.rpc_timeout_ms),
                stop: stop_flag.clone(),
                head_proofs: head_proofs.clone(),
            },
        ))
    } else {
        None
    };
    let mut blockfinal_timing_writer = if canonical_worker.is_some() {
        Some(
            BlockFinalTimingWriter::start(&diag_dir.join("blockfinal_timing.jsonl"))
                .map_err(|e| anyhow::anyhow!("start block-final timing writer: {e}"))?,
        )
    } else {
        None
    };

    let replay_cfg = rh_replay::config::Config {
        corpus: PathBuf::new(),
        oracle: None,
        watchlist: args.watchlist.clone(),
        out: diag_dir.clone(),
        min_pool_usd_volume: args.min_pool_usd_volume,
        max_mismatches: 200,
        tape: None,
        decisions: None,
        tax_cache: Some(args.tax_cache.clone()),
        pair_persistence: Some(args.pair_persistence.clone()),
        max_pair_close_le1_frac: args.max_pair_close_le1_frac,
        pair_persist_unknown: args.pair_persist_unknown.clone(),
        min_pair_persist_p50_blocks: args.min_pair_persist_p50_blocks,
        min_net_profit_usd: args.min_net_profit_usd,
        min_effective_excess_bps: args.min_effective_excess_bps,
        effective_fee_hurdle: args.effective_fee_hurdle.clone(),
        skip_hooked_signals: args.skip_hooked_signals,
        max_quote_lag_blocks: args.max_quote_lag_blocks,
        market_refs_interval: args.market_refs_interval,
        bootstrap_concurrency: args.bootstrap_concurrency,
        dump_orders: None,
        stop_after_log: None,
        dump_state_at_log: None,
        max_tape_fallback_rate: 0.0,
        orders_per_log: args.orders_per_log,
        check_subset_all: None,
        check_subset_best1: None,
        eth_price_usd: args.eth_price_usd,
        base_fee_gwei: args.base_fee_gwei,
        clock: ClockMode::Live,
        quote_mode: args.quote_mode,
    };
    let config_sha256 = shadow_run_config_sha256(&args, &plan_cfg_json)?;

    let mut pl = Pipeline::new(
        &replay_cfg,
        &watchlist,
        None,
        tax_cache,
        pair_persistence,
        args.eth_price_usd,
    );

    let recovered_tickets = gate.recover_dedup_tickets_from_journal()?;
    if !recovered_tickets.is_empty() {
        eprintln!(
            "Recovered {} local2 dedup tickets from presend journal {:?}",
            recovered_tickets.len(), journal_path
        );
        for r in recovered_tickets {
            pl.record_local2_order_sent(rh_replay::compare::Local2DedupTicket {
                dk: (r.pool_a, r.pool_b, r.fee),
                fingerprint: r.fingerprint,
                block: r.block,
            });
        }
    }

    if canonical_worker.is_some() || test_batch_injection {
        pl.enable_block_final_runtime(initial_head);
    }

    if mode != EngineMode::Shadow {
        let gate_probe = gate.clone();
        pl.set_gate_in_flight_reader(Arc::new(move || gate_probe.has_in_flight()));
        pl.set_winner_dedup_on_sent(true);
    }

    pl.set_worker_channels(worker_pool.job_sender(), worker_pool.result_receiver());
    pl.startup_eager_bootstrap_live(initial_head);

    while !pl.eager_bootstrap_done && pl.in_flight_count() > 0 {
        pl.pump_bootstrap_results();
        if pl.in_flight_count() > 0 {
            std::thread::sleep(Duration::from_millis(5));
        }
    }

    pl.set_split_scan_enabled(args.t023c_split_scan);
    if args.t023c_split_scan {
        if let Some(writer)=&blockfinal_timing_writer {writer.record(pl.background_group_universe());}
    }
    let background_scan=if args.t023c_split_scan {
        let gate_probe=gate.clone();
        pl.set_gate_in_flight_reader(Arc::new(move ||gate_probe.has_in_flight()));
        Some(pl.spawn_background_pair_worker()?)
    }else{None};

    // Node Ingest
    let (tx, rx) = crossbeam_channel::bounded::<HotpathEvent>(65536);
    if args.t023c_split_scan {
        let authoritative_gate=gate.clone();let pending_source=rx.clone();
        pl.set_background_admission_reader(Arc::new(move ||pending_source.is_empty()
            && !authoritative_gate.has_in_flight() && !authoritative_gate.is_outcome_ack_pending()
            && !authoritative_gate.is_halted() && authoritative_gate.head_is_fresh()));
    }
    let counters = LiveCounters::default();
    let node_config = NodeIngestConfig {
        node_ws: args.node_ws.clone(),
        addresses: addresses_vec,
        node_core: None,
        tx: tx.clone(),
        stop_flag: stop_flag.clone(),
        counters: counters.clone(),
        health: None,
        full_logs: true,
        canonical_head_subscription: canonical_worker.is_some(),
        canonical_head_proofs: canonical_head_proofs.clone(),
    };

    let node_handle = std::thread::Builder::new()
        .name("node_ingest".to_string())
        .spawn(move || run_node_ingest(node_config))?;

    // Order path (adapter -> Submitter) + T_int metrics
    let run_id = args
        .run_id
        .clone()
        .unwrap_or_else(|| format!("rhengine{}", chrono::Utc::now().timestamp()));
    let adapter_cfg = OrderAdapterConfig {
        max_fee_multiplier: args.max_fee_multiplier,
        gas_limit_multiplier: args.gas_limit_multiplier,
        min_block_margin: args.min_block_margin,
        min_deadline_margin_s: args.min_deadline_margin_s,
        max_order_age_ms: args.max_order_age_ms,
        eth_usd_start: args.eth_usd_start,
        eth_usd_drift_max: 0.2,
        run_id: run_id.clone(),
    };
    let is_live_mode = {
        #[cfg(feature = "live")]
        {
            mode == EngineMode::Live
        }
        #[cfg(not(feature = "live"))]
        {
            false
        }
    };
    let mut order_path = OrderPath::new(
        gate.clone(),
        submitter,
        whitelist,
        adapter_cfg,
        plan_cfg.clone(),
        plan_cfg_json,
        diag_writer.clone(),
        gas_cache.clone(),
        GAS_PRICE_TTL_MS,
        aux_tx,
        Duration::from_millis(args.synthetic_outcome_delay_ms),
    )
    .with_nonce_cache(
        if nonce_poller_attached {
            Some(nonce_cache.clone())
        } else {
            None
        },
        is_live_mode,
    )
    .with_source_fence_required(args.t023c_split_scan && mode != EngineMode::MockLive);
    let mut shadow_candidate_writer = if let Some(path) = &args.shadow_candidates_out {
        let owner = args
            .shadow_owner_address
            .as_deref()
            .expect("validated with output path");
        let context = serde_json::json!({
            "quote_mode": match args.quote_mode { rh_replay::config::QuoteMode::Legacy => "legacy", rh_replay::config::QuoteMode::BlockFinal => "block-final" },
            "config_sha256": config_sha256,
            "executor_address": EXECUTOR_ADDRESS,
            "owner_address": owner,
            "run_id": run_id,
        });
        let writer = crate::shadow_candidates::ShadowCandidateWriter::start(path, 8192, context)
            .map_err(|e| anyhow::anyhow!("start shadow candidate writer: {e}"))?;
        order_path
            .submitter
            .set_shadow_candidate_observer(writer.observer())
            .map_err(|e| anyhow::anyhow!("attach shadow candidate observer: {e}"))?;
        Some(writer)
    } else {
        None
    };
    let mut hist_pipeline_all = Histogram::<u64>::new(3).unwrap();
    let mut feed_arrivals = FeedArrivals::new(8192);
    let mut feed_events = 0u64;

    // Optional feed ingest (T_int feed-arrival stamps only; see D-notes: FeedTx has no L2 block number).
    let feed_handle = if let Some(ref url) = args.feed_url {
        let feed_cfg = rh_hotpath::feed::FeedIngestConfig {
            feed_url: url.clone(),
            feed_core: None,
            tx: tx.clone(),
            stop_flag: stop_flag.clone(),
            counters: counters.clone(),
            health: None,
            extra_root_certs: Vec::new(),
        };
        Some(
            std::thread::Builder::new()
                .name("feed_ingest".to_string())
                .spawn(move || rh_hotpath::feed::run_feed_ingest(feed_cfg))?,
        )
    } else {
        None
    };

    let mut current_head = initial_head;
    let mut canonical_requested_through = initial_head;
    let mut startup_catchup_ready = canonical_worker.is_none();
    let mut startup_catchup_started: Option<Instant> = None;
    let mut startup_catchup_inflight = false;
    let ingress_drop_baseline = 0;
    let ingress_parse_baseline = 0;

    #[cfg(any(test, feature = "test-mock"))]
    let mut injected: Vec<serde_json::Value> = match &args.test_inject_orders {
        Some(p) => std::fs::read_to_string(p)?
            .lines()
            .filter(|l| !l.trim().is_empty())
            .map(serde_json::from_str)
            .collect::<Result<Vec<_>, _>>()?,
        None => Vec::new(),
    };
    #[cfg(any(test, feature = "test-mock"))]
    injected.reverse();
    #[cfg(any(test, feature = "test-mock"))]
    let test_inject_not_before = Instant::now() + Duration::from_millis(args.test_inject_delay_ms);

    let start_instant = Instant::now();
    let target_duration = args.duration_s.map(Duration::from_secs);
    let mut head_outage = HeadOutageLatch::default();

    // Main Engine Hot Path Loop
    rh_ctl::events::set_hot_path_thread(true);

    while !stop_flag.load(Ordering::Relaxed) {
        if !startup_catchup_ready
            && startup_catchup_started.is_some_and(|at| at.elapsed() >= Duration::from_secs(120))
        {
            eprintln!(
                "[block-final] startup canonical catch-up exceeded 120 seconds; refusing readiness"
            );
            gate.halt("BLOCK_FINAL_STARTUP_CATCHUP_TIMEOUT");
            stop_flag.store(true, Ordering::SeqCst);
            break;
        }
        if let Some(worker) = &canonical_worker {
            if rh_hotpath::node::node_source_invalid() {
                gate.halt("BLOCK_FINAL_NODE_EPOCH_INVALID");
                stop_flag.store(true, Ordering::SeqCst);
                continue;
            }
            let drops = counters.dropped.load(Ordering::Relaxed);
            let parse_errors = counters.parse_errors_node.load(Ordering::Relaxed);
            if drops > ingress_drop_baseline || parse_errors > ingress_parse_baseline {
                gate.halt("BLOCK_FINAL_INGRESS_GAP");
                stop_flag.store(true, Ordering::SeqCst);
            }
            while let Ok(result) = worker.try_result() {
                if rh_hotpath::node::node_source_invalid() {
                    gate.halt("BLOCK_FINAL_NODE_EPOCH_INVALID");
                    stop_flag.store(true, Ordering::SeqCst);
                    break;
                }
                match result {
                    Err(reason) => {
                        eprintln!("[block-final] canonical seal failed: {reason}");
                        gate.halt("BLOCK_FINAL_CANONICAL_PROOF_FAILED");
                        stop_flag.store(true, Ordering::SeqCst);
                        break;
                    }
                    Ok(batch_result) if !gate.is_halt_latched() => {
                        let verified = batch_result.verified;
                        let receive_ns = verified
                            .first_observed_ns()
                            .or_else(|| verified.logs().first().and_then(|l| l.log.recv_ns))
                            .unwrap_or(verified.verification_started_ns());
                        let receive_wall = verified
                            .first_observed_wall()
                            .or_else(|| verified.logs().first().and_then(|l| l.log.recv_wall))
                            .unwrap_or(verified.completed_wall());
                        let receive_source = if verified.first_observed_ns().is_some() {
                            "ws-first-observed"
                        } else {
                            "rpc-acquisition"
                        };
                        let block = verified.block();
                        let quote_processing_start_ns = rh_hotpath::clock::mono_ns();
                        let source_epoch = verified.epoch();
                        let canonical_touched: Vec<_> = if args.t023c_split_scan {
                            let pools: std::collections::BTreeSet<_>=verified.logs().iter()
                                .map(|entry|rh_replay::pipeline::Pipeline::log_pool_id(&entry.log))
                                .filter(|pool|pl.wl.pool_meta.contains_key(pool)).collect();
                            pools.into_iter().collect()
                        }else{Vec::new()};
                        let hash = verified.block_hash();
                        let verification_started_ns = verified.verification_started_ns();
                        let canonical_log_count = verified.logs().len();
                        let canonical_identity_sha256 = canonical_batch_identity_sha256(&verified);
                        let filter_fp = match verified.scope() {
                            rh_replay::block_batch::CompletionScope::CanonicalFilteredLogs {
                                filter_fingerprint,
                            } => filter_fingerprint.clone(),
                            rh_replay::block_batch::CompletionScope::OfflineCorpusSubset {
                                ..
                            } => String::from("invalid-live-scope"),
                        };
                        let eval_start_ns = rh_hotpath::clock::mono_ns();
                        let catching_up = !startup_catchup_ready || batch_result.startup_catchup;
                        let background_anchor=if args.t023c_split_scan && !catching_up {
                            verified.logs().last().map(|entry|entry.log.clone())
                        }else{None};
                        let applied = if catching_up {
                            pl.apply_verified_batch_state_only(verified)
                        } else {
                            pl.evaluate_verified_batch(verified)
                        };
                        let eval_end_ns = rh_hotpath::clock::mono_ns();
                        match applied {
                            Err(reason) => {
                                if let Some(writer) = &blockfinal_timing_writer {
                                    writer.record(
                                        json!({"record":"canonical_batch_eval","block":block,
                                        "block_hash":rh_replay::types::format_b256(&hash),
                                        "canonical_log_count":canonical_log_count,
                                        "canonical_identity_sha256":canonical_identity_sha256,
                                        "eval_start_ns":eval_start_ns,"eval_end_ns":eval_end_ns,
                                        "startup_catchup":catching_up,"pipeline_error":true,
                                        "header_proof_source":batch_result.header_proof_source,
                                        "header_proof_recv_ns":batch_result.header_proof_recv_ns,
                                        "before_header_rpc_ns":batch_result.before_header_rpc_ns,
                                        "get_logs_rpc_ns":batch_result.get_logs_rpc_ns,
                                        "after_header_rpc_ns":batch_result.after_header_rpc_ns,
                                        "head_proof_wait_ns":batch_result.head_proof_wait_ns,
                                        "raw_log_count":batch_result.raw_log_count,
                                        "response_bytes":batch_result.response_bytes,
                                        "local_filter_ns":batch_result.local_filter_ns}),
                                    );
                                }
                                eprintln!(
                                    "[block-final] verified block {block} rejected: {reason}"
                                );
                                gate.halt("BLOCK_FINAL_PIPELINE_PROOF_FAILED");
                                stop_flag.store(true, Ordering::SeqCst);
                                break;
                            }
                            Ok(mut evaluation) => {
                                if let Some(writer) = &blockfinal_timing_writer {
                                    writer.record(json!({
                                        "record":"canonical_batch_eval",
                                        "block":block,
                                        "block_hash":rh_replay::types::format_b256(&hash),
                                        "canonical_log_count":canonical_log_count,
                                        "canonical_identity_sha256":canonical_identity_sha256,
                                        "eval_start_ns":eval_start_ns,
                                        "eval_end_ns":eval_end_ns,
                                        "startup_catchup":catching_up,
                                        "pipeline_error":false,
                                        "header_proof_source":batch_result.header_proof_source,
                                        "header_proof_recv_ns":batch_result.header_proof_recv_ns,
                                        "before_header_rpc_ns":batch_result.before_header_rpc_ns,
                                        "get_logs_rpc_ns":batch_result.get_logs_rpc_ns,
                                        "after_header_rpc_ns":batch_result.after_header_rpc_ns,
                                        "head_proof_wait_ns":batch_result.head_proof_wait_ns,
                                        "raw_log_count":batch_result.raw_log_count,
                                        "response_bytes":batch_result.response_bytes,
                                        "local_filter_ns":batch_result.local_filter_ns
                                    }));
                                }
                                if catching_up {
                                    let latest_head =
                                        rh_hotpath::node::latest_node_head().max(current_head);
                                    if block >= canonical_requested_through {
                                        startup_catchup_inflight = false;
                                        if !startup_catchup_ready && latest_head > block {
                                            if let Some(worker) = &canonical_worker {
                                                if let Err(reason) = worker
                                                    .request_startup_catchup_through(
                                                        latest_head,
                                                        eval_end_ns,
                                                        "startup-catchup",
                                                    )
                                                {
                                                    eprintln!(
                                                        "[block-final] startup catch-up continuation rejected: {reason}"
                                                    );
                                                    gate.halt("BLOCK_FINAL_QUEUE_OVERFLOW");
                                                    stop_flag.store(true, Ordering::SeqCst);
                                                } else {
                                                    canonical_requested_through = latest_head;
                                                    startup_catchup_inflight = true;
                                                }
                                            }
                                        }
                                    }
                                    if block >= latest_head {
                                        startup_catchup_ready = true;
                                        startup_catchup_started = None;
                                        startup_catchup_inflight = false;
                                        eprintln!(
                                            "[block-final] startup_ready block={block} latest_head={latest_head} state_only=true candidates=0"
                                        );
                                    }
                                }
                                eprintln!(
                                    "[block-final] mode=block-final seal=canonical block={block} hash={} filter={} epoch=1 source=canonical-rpc scope=canonical-filtered-logs trigger=canonical-request anchor=block-hash header_proof_source={} head_proof_recv_ns={} head_proof_wait_ns={} before_header_rpc_ns={} eth_getlogs_rpc_ns={} after_header_rpc_ns={} raw_log_count={} response_bytes={} local_filter_ns={} log_recv_source={receive_source} trigger_source={} trigger_ns={} last_merged_ws_prefix_recv_ns={} last_merged_ws_prefix_to_eval_start_ns={} request_to_fetch_ns={} result_ready_to_eval_start_ns={} canonical_verify_ns={} pipeline_call_ns={} eval_start_ns={} eval_end_ns={} startup_catchup={} logs={} touched={} pairs={} candidates={}",
                                    rh_replay::types::format_b256(&hash),
                                    filter_fp,
                                    batch_result.header_proof_source,
                                    batch_result
                                        .header_proof_recv_ns
                                        .map(|n| n.to_string())
                                        .unwrap_or_else(|| "none".into()),
                                    batch_result.head_proof_wait_ns,
                                    batch_result.before_header_rpc_ns,
                                    batch_result.get_logs_rpc_ns,
                                    batch_result.after_header_rpc_ns,
                                    batch_result.raw_log_count,
                                    batch_result.response_bytes,
                                    batch_result.local_filter_ns,
                                    batch_result.trigger_source,
                                    batch_result.trigger_ns,
                                    batch_result
                                        .last_ws_recv_ns
                                        .map(|n| n.to_string())
                                        .unwrap_or_else(|| "none".into()),
                                    batch_result
                                        .last_ws_recv_ns
                                        .map(|n| eval_start_ns.saturating_sub(n).to_string())
                                        .unwrap_or_else(|| "none".into()),
                                    batch_result
                                        .fetch_started_ns
                                        .saturating_sub(batch_result.trigger_ns),
                                    eval_start_ns.saturating_sub(batch_result.result_ready_ns),
                                    evaluation
                                        .completed_ns
                                        .saturating_sub(verification_started_ns),
                                    eval_end_ns.saturating_sub(eval_start_ns),
                                    eval_start_ns,
                                    eval_end_ns,
                                    catching_up,
                                    evaluation.applied_logs,
                                    evaluation.touched_pools.len(),
                                    evaluation.evaluated_pairs.len(),
                                    evaluation.candidate_count
                                );
                                let detected_at_utc = receive_wall;
                                for signal in std::mem::take(&mut evaluation.signals) {
                                    let ticket = signal.local2_dedup_ticket;
                                    if let Some(order_val) = signal.order {
                                        if rh_hotpath::node::node_source_invalid() {
                                            gate.halt("BLOCK_FINAL_NODE_EPOCH_INVALID");
                                            stop_flag.store(true, Ordering::SeqCst);
                                            break;
                                        }
                                        let stamps = OrderStamps {
                                            t_log_recv: receive_ns,
                                            t_pipeline_done: eval_end_ns,
                                            t_order_built: signal
                                                .order_built_ns
                                                .unwrap_or(eval_end_ns),
                                            t_feed_arrival: None,
                                            detected_at_utc,
                                            owner_source_epoch: Some(source_epoch),
                                            owner_source_hash: Some(hash),
                                        };
                                        let _result = handle_order_and_commit_sent(
                                            &mut order_path,
                                            &mut pl,
                                            &order_val,
                                            &stamps,
                                            current_head,
                                            ticket,
                                        );
                                    }
                                }
                                // Dispatch hot decisions first. Capture, serialization, failed
                                // submission destruction and queueing are all charged below.
                                if let Some(worker)=&background_scan {
                                    let capture_start=rh_hotpath::clock::mono_ns();
                                    let observation=pl.background_group_observation(&evaluation);
                                    let touched_observation=pl.canonical_touched_observation(&canonical_touched);
                                    let cold_count=observation["cold_eligible_group_count"].as_u64().unwrap_or(0);
                                    let mut selected_group=None;
                                    let mut selected_job=None;
                                    let status=if evaluation.candidate_count>0 {"hot_priority"}
                                        else if stop_flag.load(Ordering::Acquire) {"stop_requested"}
                                        else if gate.has_in_flight() || gate.is_outcome_ack_pending() || gate.is_halted(){"gate_blocked"}
                                        else if let Some(anchor)=background_anchor.as_ref() {
                                            if let Some(snapshot)=pl.prepare_background_pair(anchor,&evaluation) {
                                                selected_group=Some(snapshot.group_id);
                                                selected_job=Some(snapshot.job_id);
                                                let fence=snapshot.fence();
                                                match worker.try_submit(fence,snapshot) {
                                                    Ok(())=>"submitted",
                                                    Err(rh_replay::background_scan::SubmitError::Full(_))=>"queue_full_dropped",
                                                    Err(_)=>{pl.revoke_background_frame();"worker_failed"},
                                                }
                                            }else if cold_count==0 {"no_coverage_ready_cold_group"}
                                            else {"capture_authority_rejected"}
                                        }else{"empty_anchor_or_catchup"};
                                    let remaining_drop_started=rh_hotpath::clock::mono_ns();
                                    drop(evaluation);
                                    drop(canonical_touched);
                                    drop(background_anchor);
                                    let finished=rh_hotpath::clock::mono_ns();
                                    if let Some(writer)=&blockfinal_timing_writer {
                                        writer.record(json!({"record":"t023c_hot_complete","schema_version":2,
                                            "block":block,"epoch":source_epoch,
                                            "block_hash":rh_replay::types::format_b256(&hash),
                                            "canonical_log_count":canonical_log_count,"touched":touched_observation,
                                            "group_coverage":observation,"selected_group_id":selected_group,"selected_job_id":selected_job,
                                            "eval_start_ns":eval_start_ns,"eval_end_ns":eval_end_ns,
                                            "whole_complete_ns":finished,"capture_observe_submit_drop_ns":finished.saturating_sub(capture_start),
                                            "remaining_evaluation_drop_ns":finished.saturating_sub(remaining_drop_started),
                                            "whole_quote_processing_ns":finished.saturating_sub(quote_processing_start_ns),
                                            "quote_processing_start_ns":quote_processing_start_ns,
                                            "timing_end":"after-final-evaluation-drop-before-this-row-construction-and-enqueue",
                                            "background_status":status,"worker_dropped_results":worker.dropped_results(),
                                            "worker_priority":format!("{:?}",worker.priority_status())}));
                                    }
                                }
                            }
                        }
                    }
                    Ok(_) => {}
                }
            }
        }
        // Offline regression seam: this batch is still sealed and evaluated by the same
        // Pipeline instance used by the live runner; only acquisition is fixture-injected.
        #[cfg(all(feature = "test-mock", debug_assertions))]
        if let Some(batch_rx) = &args.test_verified_batch_rx {
            if let Ok(verified) = batch_rx.try_recv() {
                let owner_source_epoch = verified.epoch();
                let owner_source_hash = verified.block_hash();
                if args.t023c_split_scan {
                    rh_hotpath::node::publish_owner_canonical_frame(
                        owner_source_epoch,
                        verified.block(),
                        owner_source_hash,
                    );
                }
                let receive_ns = verified
                    .first_observed_ns()
                    .unwrap_or(verified.verification_started_ns());
                let receive_wall = verified
                    .first_observed_wall()
                    .unwrap_or(verified.completed_wall());
                let applied = pl.evaluate_verified_batch(verified).map_err(|reason| {
                    anyhow::anyhow!("test canonical fixture rejected: {reason}")
                })?;
                let completed_ns = rh_hotpath::clock::mono_ns();
                for signal in applied.signals {
                    let Some(order) = signal.order else { continue };
                    let Some(ticket) = signal.local2_dedup_ticket.clone() else {
                        anyhow::bail!("test canonical candidate did not carry a local2 ticket");
                    };
                    if let Some(tx) = &args.test_batch_event_tx {
                        tx.send(TestBatchDispatchEvent::CandidateEvaluated {
                            block: ticket.block,
                            gate_snapshot: signal.local2_gate_in_flight_at_estimate,
                            gate_in_flight_now: gate.has_in_flight(),
                            committed_before_send: pl.local2_ticket_is_committed(&ticket),
                            ticket: ticket.clone(),
                        })
                        .map_err(|_| anyhow::anyhow!("test event receiver dropped"))?;
                    }
                    if let Some(control) = &args.test_batch_control_rx {
                        match control.recv_timeout(Duration::from_secs(20)) {
                            Ok(TestBatchDispatchControl::Continue) => {}
                            Ok(TestBatchDispatchControl::ContinueAfterGateReleased) => {
                                let deadline = Instant::now() + Duration::from_secs(3);
                                while (gate.has_in_flight() || gate.is_outcome_ack_pending())
                                    && Instant::now() < deadline
                                {
                                    std::thread::yield_now();
                                }
                                if gate.has_in_flight() || gate.is_outcome_ack_pending() {
                                    anyhow::bail!("test Gate did not clear after real outcome ACK");
                                }
                                if let Some(tx) = &args.test_batch_event_tx {
                                    tx.send(TestBatchDispatchEvent::GateReleased {
                                        gate_in_flight: gate.has_in_flight(),
                                        outcome_ack_pending: gate.is_outcome_ack_pending(),
                                    })
                                    .map_err(|_| anyhow::anyhow!("test event receiver dropped"))?;
                                }
                            }
                            Ok(TestBatchDispatchControl::SendOrderBeforeCandidate(blocker)) => {
                                let blocker_stamps = OrderStamps {
                                    t_log_recv: receive_ns,
                                    t_pipeline_done: completed_ns,
                                    t_order_built: completed_ns,
                                    t_feed_arrival: None,
                                    detected_at_utc: receive_wall,
                                    owner_source_epoch: None,
                                    owner_source_hash: None,
                                };
                                let blocker_result = handle_order_and_commit_sent(
                                    &mut order_path,
                                    &mut pl,
                                    &blocker,
                                    &blocker_stamps,
                                    current_head,
                                    None,
                                );
                                if let Some(tx) = &args.test_batch_event_tx {
                                    tx.send(TestBatchDispatchEvent::InterposedOrder {
                                        result_kind: test_order_result_kind(&blocker_result),
                                        gate_in_flight_after: gate.has_in_flight(),
                                    })
                                    .map_err(|_| anyhow::anyhow!("test event receiver dropped"))?;
                                }
                            }
                            Err(error) => anyhow::bail!(
                                "test batch control timed out or disconnected: {error}"
                            ),
                        }
                    }
                    let stamps = OrderStamps {
                        t_log_recv: receive_ns,
                        t_pipeline_done: completed_ns,
                        t_order_built: signal.order_built_ns.unwrap_or(completed_ns),
                        t_feed_arrival: None,
                        detected_at_utc: receive_wall,
                        owner_source_epoch: Some(owner_source_epoch),
                        owner_source_hash: Some(owner_source_hash),
                    };
                    let sent_generation_before_dispatch = pl.current_sent_generation();
                    let result = handle_order_and_commit_sent(
                        &mut order_path,
                        &mut pl,
                        &order,
                        &stamps,
                        current_head,
                        Some(ticket.clone()),
                    );
                    let sent_generation_after = pl.current_sent_generation();
                    if let Some(tx) = &args.test_batch_event_tx {
                        tx.send(TestBatchDispatchEvent::CandidateDispatched {
                            result_kind: test_order_result_kind(&result),
                            gate_in_flight_after: gate.has_in_flight(),
                            committed_after_send: pl.local2_ticket_is_committed(&ticket),
                            sent_generation_before: sent_generation_before_dispatch,
                            sent_generation_after,
                        })
                        .map_err(|_| anyhow::anyhow!("test event receiver dropped"))?;
                    }
                }
            }
        }
        let now_mono_ms = rh_hotpath::clock::mono_ns() / 1_000_000;
        let node_status = rh_hotpath::node::latest_node_head_status();
        apply_head_outage_gate(
            &gate,
            &mut head_outage,
            HeadStatus {
                age_ms: node_status.age_ms,
                ws_up: node_status.ws_up,
            },
            now_mono_ms,
            max_head_age_ms,
            head_stale_halt_ms,
        );

        if let Some(target) = target_duration {
            if start_instant.elapsed() >= target {
                break;
            }
        }

        #[cfg(any(test, feature = "test-mock"))]
        if !injected.is_empty()
            && Instant::now() >= test_inject_not_before
            && {
                #[cfg(feature = "test-mock")]
                {
                    args.test_inject_trigger_file.as_ref().is_none_or(|path| path.exists())
                }
                #[cfg(not(feature = "test-mock"))]
                {
                    true
                }
            }
            && {
                #[cfg(feature = "test-mock")]
                {
                    let explicitly_released = args.test_inject_trigger_file.as_ref().is_some_and(|path| path.exists());
                    explicitly_released || (gate.is_governor_ok() && !gate.current_lease_id().is_empty())
                }
                #[cfg(all(test, not(feature = "test-mock")))]
                {
                    true
                }
            }
            // an order that names a feed tx waits until the feed delivered something
            && (feed_events > 0 || injected.last().is_some_and(|o| o.get("_test_tx_hash").is_none()))
        {
            // Unit/e2e injected orders have no feed event to carry a node head. Model the mock
            // node publishing its current head at dispatch so these tests exercise the same
            // freshness gate with a deterministic fresh sample.
            #[cfg(all(test, feature = "live"))]
            if mode == EngineMode::Live {
                rh_hotpath::node::report_latest_node_head(current_head);
            }
            let o = injected.pop().unwrap();
            let now_wall = SystemTime::now()
                .duration_since(SystemTime::UNIX_EPOCH)
                .map(|d| d.as_secs_f64())
                .unwrap_or(0.0);
            let feed_ns = o
                .get("_test_tx_hash")
                .and_then(|v| v.as_str())
                .and_then(|h| hex::decode(h.trim_start_matches("0x")).ok())
                .and_then(|b| <[u8; 32]>::try_from(b.as_slice()).ok())
                .and_then(|h| feed_arrivals.get(&h));
            let t = rh_hotpath::clock::mono_ns();
            let st = OrderStamps {
                t_log_recv: t,
                t_pipeline_done: t,
                t_order_built: t,
                t_feed_arrival: feed_ns,
                detected_at_utc: now_wall,
                owner_source_epoch: None,
                owner_source_hash: None,
            };
            // The hidden ticket field is accepted only by the test-mock injection hook. It lets the
            // offline E2E feed a real Pipeline-produced winner through the same result/commit wrapper
            // used by live signals, without adding ticket data to the serialized order schema.
            #[cfg(feature = "test-mock")]
            let injected_ticket = o.get("_test_local2_dedup_ticket").and_then(|v| {
                let dk = v.get("dk")?.as_array()?;
                Some(Local2DedupTicket {
                    dk: (
                        dk.first()?.as_str()?.to_string(),
                        dk.get(1)?.as_str()?.to_string(),
                        dk.get(2)?.as_u64()?,
                    ),
                    fingerprint: v.get("fingerprint")?.as_str()?.to_string(),
                    block: v.get("block")?.as_u64()?,
                })
            });
            #[cfg(feature = "test-mock")]
            let ticket_for_observation = injected_ticket.clone();
            #[cfg(feature = "test-mock")]
            let mut order_for_path = o.clone();
            #[cfg(feature = "test-mock")]
            if let Some(obj) = order_for_path.as_object_mut() {
                obj.remove("_test_local2_dedup_ticket");
            }
            #[cfg(feature = "test-mock")]
            let _result = handle_order_and_commit_sent(
                &mut order_path,
                &mut pl,
                &order_for_path,
                &st,
                current_head,
                injected_ticket,
            );
            #[cfg(not(feature = "test-mock"))]
            let _result =
                handle_order_and_commit_sent(&mut order_path, &mut pl, &o, &st, current_head, None);
            #[cfg(feature = "test-mock")]
            if let Some(path) = &args.test_inject_observation_file {
                #[cfg(all(feature = "test-mock", debug_assertions))]
                let ticket_commit_observation = ticket_for_observation
                    .as_ref()
                    .map(|ticket| pl.local2_ticket_is_committed(ticket));
                #[cfg(all(feature = "test-mock", not(debug_assertions)))]
                let ticket_commit_observation: Option<bool> = None;
                let observation = match &_result {
                    crate::order_flow::OrderResult::Sent { order_id, tx_hash } => {
                        json!({"kind":"sent","order_id":order_id,"tx_hash":tx_hash})
                    }
                    crate::order_flow::OrderResult::RefusedByMode { order_id } => {
                        json!({"kind":"refused_by_mode","order_id":order_id})
                    }
                    crate::order_flow::OrderResult::Refused { code, detail } => {
                        json!({"kind":"refused","code":code,"detail":detail})
                    }
                    crate::order_flow::OrderResult::Error(error) => {
                        json!({"kind":"error","error":error})
                    }
                };
                let observation = json!({
                    "order_result": observation,
                    "local2_ticket": ticket_for_observation.as_ref().map(|ticket| json!({
                        "dk": [&ticket.dk.0, &ticket.dk.1, ticket.dk.2],
                        "fingerprint": &ticket.fingerprint,
                        "block": ticket.block,
                    })),
                    "local2_ticket_committed": ticket_commit_observation,
                    "head_fresh": gate.head_is_fresh(),
                    "halt_latched": gate.is_halt_latched(),
                    "halt_reason": gate.halt_reason(),
                    "head": current_head,
                    "mono_ns": t,
                    "wall_ts": now_wall,
                });
                std::fs::write(path, format!("{observation}\n"))?;
            }
            #[cfg(feature = "test-mock")]
            if let Some(snapshot) = &mock_nonce_snapshot {
                snapshot.update(
                    gate.local_nonce(),
                    current_head,
                    rh_hotpath::clock::mono_ns(),
                );
            }
        }

        // Independent 10ms loop wake-up: do not wait for the next block to receive results.
        // Canonical and ingress work above/queued below always outrank cold admission.
        if rx.is_empty() && !stop_flag.load(Ordering::Acquire) {
            if let Some(worker)=&background_scan {
                match worker.try_take() {
                    Ok(Some(result))=> {
                        let admission_started=rh_hotpath::clock::mono_ns();
                        let source_block=result.value.fence.block;
                        let source_hash=result.value.fence.block_hash;
                        let source_ready=result.value.source_ready_ns;
                        let group_id=result.value.group_id;
                        let job_id=result.value.job_id;
                        let source_epoch=result.fence.epoch;
                        let submitted_ns=result.submitted_ns;
                        let started_ns=result.started_ns;
                        let worker_finished_ns=result.finished_ns;
                        let mut dispatched=0usize;
                        let status=if rh_hotpath::node::node_source_invalid()
                            || rh_hotpath::node::latest_node_head()>source_block {
                            pl.revoke_background_frame();
                            drop(result);
                            "source_advanced".to_string()
                        }else {
                            match pl.admit_background_pair(result.value) {
                                Err(reason)=>reason.to_string(),
                                Ok(signals)=>{
                                    let expected_calls=signals.iter().filter(|signal|signal.order.is_some()).count();
                                    for signal in signals {
                                        if let Some(order)=signal.order {
                                            if !rx.is_empty() || gate.has_in_flight() || gate.is_outcome_ack_pending() || gate.is_halted()
                                                || rh_hotpath::node::node_source_invalid()
                                                || rh_hotpath::node::latest_node_head()>source_block {break;}
                                            let stamps=OrderStamps{t_log_recv:source_ready,
                                                t_pipeline_done:rh_hotpath::clock::mono_ns(),
                                                t_order_built:signal.order_built_ns.unwrap_or(admission_started),
                                                t_feed_arrival:None,detected_at_utc:pl.now_wall,
                                                owner_source_epoch:Some(source_epoch),owner_source_hash:Some(source_hash)};
                                            if let Some(writer)=&blockfinal_timing_writer {
                                                writer.record(json!({"record":"t023c_background_plan","schema_version":2,"lane":"background",
                                                    "group_id":group_id,"job_id":job_id,"epoch":source_epoch,
                                                    "block":source_block,"block_hash":rh_replay::types::format_b256(&source_hash),
                                                    "source_ready_ns":source_ready,"emitted_ns":rh_hotpath::clock::mono_ns(),
                                                    "plan_bytes_hex":hex::encode(serde_json::to_vec(&order).expect("order JSON"))}));
                                            }
                                            let _=handle_order_and_commit_sent(&mut order_path,&mut pl,&order,&stamps,source_block,signal.local2_dedup_ticket);
                                            dispatched+=1;
                                        }
                                    }
                                    if dispatched<expected_calls{"dispatch_preempted".to_string()}
                                    else if expected_calls==0{"evaluated_no_order".to_string()}
                                    else{"shadow_order_path_invoked".to_string()}
                                }
                            }
                        };
                        if let Some(writer)=&blockfinal_timing_writer {
                            let finished=rh_hotpath::clock::mono_ns();
                            writer.record(json!({"record":"t023c_background_result","schema_version":2,"block":source_block,
                                "group_id":group_id,"job_id":job_id,"epoch":source_epoch,"submitted_ns":submitted_ns,
                                "worker_started_ns":started_ns,"worker_finished_ns":worker_finished_ns,
                                "worker_compute_ns":worker_finished_ns.saturating_sub(started_ns),
                                "queue_wait_ns":started_ns.saturating_sub(submitted_ns),
                                "result_wait_ns":admission_started.saturating_sub(worker_finished_ns),
                                "block_hash":rh_replay::types::format_b256(&source_hash),
                                "source_ready_ns":source_ready,"admit_start_ns":admission_started,"admit_done_ns":finished,
                                "admit_dispatch_drop_ns":finished.saturating_sub(admission_started),"status":status,
                                "shadow_order_path_calls":dispatched,"worker_dropped_results":worker.dropped_results()}));
                        }
                    }
                    Err(_)=>{pl.revoke_background_frame();gate.halt("T023C_BACKGROUND_FAILED");stop_flag.store(true,Ordering::SeqCst);}
                    Ok(None)=>{}
                }
            }
        }

        let event_wait = if let Some(worker) = &canonical_worker {
            let wake = worker.wake_receiver();
            crossbeam_channel::select! {
                recv(rx) -> result => match result {
                    Ok(event) => Ok(event),
                    Err(_) => Err(crossbeam_channel::RecvTimeoutError::Disconnected),
                },
                recv(wake) -> _ => continue,
                default(Duration::from_millis(10)) => Err(crossbeam_channel::RecvTimeoutError::Timeout),
            }
        } else {
            rx.recv_timeout(Duration::from_millis(10))
        };
        match event_wait {
            Ok(event) => match event {
                HotpathEvent::NodeFullLog(log) => {
                    let t_log_recv = log.recv_ns;
                    if let Some(writer) = &blockfinal_timing_writer {
                        writer.record(json!({
                            "record":"node_ws_log_arrival",
                            "block":log.block,
                            "block_hash":log.block_hash.map(|h|rh_replay::types::format_b256(&h)),
                            "tx_hash":rh_replay::types::format_b256(&log.tx_hash),
                            "log_index":log.log_index,
                            "recv_ns":log.recv_ns,
                            "source":"node-ws"
                        }));
                    }
                    if log.block > current_head {
                        current_head = log.block;
                        block_clock.set_head(current_head);
                    }

                    if let Some(worker) = &canonical_worker {
                        if log.removed || log.block_hash.is_none() {
                            gate.halt("BLOCK_FINAL_NODE_LOG_INVALID");
                            stop_flag.store(true, Ordering::SeqCst);
                            continue;
                        }
                        if let Err(reason) = worker.observe_ws_log(&log, 1) {
                            eprintln!("[block-final] WS observation rejected: {reason}");
                            gate.halt("BLOCK_FINAL_WS_OBSERVATION_INVALID");
                            stop_flag.store(true, Ordering::SeqCst);
                            continue;
                        }
                        if current_head > canonical_requested_through
                            && (startup_catchup_ready || !startup_catchup_inflight)
                        {
                            startup_catchup_started.get_or_insert_with(Instant::now);
                            let request = if startup_catchup_ready {
                                worker.request_through(current_head, t_log_recv, "ws-log")
                            } else {
                                worker.request_startup_catchup_through(
                                    current_head,
                                    t_log_recv,
                                    "ws-log",
                                )
                            };
                            if let Err(reason) = request {
                                eprintln!("[block-final] request rejected: {reason}");
                                gate.halt("BLOCK_FINAL_QUEUE_OVERFLOW");
                                stop_flag.store(true, Ordering::SeqCst);
                            } else {
                                canonical_requested_through = current_head;
                                if !startup_catchup_ready {
                                    startup_catchup_inflight = true;
                                }
                            }
                        }
                        continue;
                    }

                    let now_wall = SystemTime::now()
                        .duration_since(SystemTime::UNIX_EPOCH)
                        .map(|d| d.as_secs_f64())
                        .unwrap_or(0.0);
                    // Wall time of the log's arrival = now minus the monotonic time spent since recv.
                    let since_recv_s =
                        rh_hotpath::clock::mono_ns().saturating_sub(t_log_recv) as f64 / 1e9;
                    let detected_at_utc = now_wall - since_recv_s;

                    let raw = node_full_log_to_raw_log_with_wall(&log, Some(now_wall));
                    if let Ok(decoded) = raw.decode() {
                        let outcome = pl.handle_log(&decoded);
                        let t_pipeline_done = rh_hotpath::clock::mono_ns();
                        let _ = hist_pipeline_all
                            .record(t_pipeline_done.saturating_sub(t_log_recv).max(1));

                        if let LogOutcome::Applied { signals, .. } = outcome {
                            for s in signals {
                                let ticket = s.local2_dedup_ticket;
                                if let Some(order_val) = s.order {
                                    let st = OrderStamps {
                                        t_log_recv,
                                        t_pipeline_done,
                                        t_order_built: s.order_built_ns.unwrap_or(t_pipeline_done),
                                        t_feed_arrival: feed_arrivals.get(&log.tx_hash),
                                        detected_at_utc,
                                        owner_source_epoch: None,
                                        owner_source_hash: None,
                                    };
                                    let _ = handle_order_and_commit_sent(
                                        &mut order_path,
                                        &mut pl,
                                        &order_val,
                                        &st,
                                        current_head,
                                        ticket,
                                    );
                                    #[cfg(feature = "test-mock")]
                                    if let Some(snapshot) = &mock_nonce_snapshot {
                                        snapshot.update(
                                            gate.local_nonce(),
                                            current_head,
                                            rh_hotpath::clock::mono_ns(),
                                        );
                                    }
                                }
                            }
                        }
                    }
                }
                HotpathEvent::FeedTx(ev) => {
                    feed_events += 1;
                    feed_arrivals.note(ev.tx_hash, ev.recv_ns);
                }
                HotpathEvent::NodeHead0(head) => {
                    let head_recv_ns = head.recv_ns.unwrap_or_else(rh_hotpath::clock::mono_ns);
                    let head_source = head.source.as_deref().unwrap_or("poll-head");
                    if head.block > current_head {
                        current_head = head.block;
                        block_clock.set_head(current_head);
                    }
                    if let Some(worker) = &canonical_worker {
                        if startup_anchor_is_still_current(
                            startup_catchup_ready,
                            startup_catchup_inflight,
                            current_head,
                            rh_hotpath::node::latest_node_head(),
                            initial_head,
                        ) {
                            startup_catchup_ready = true;
                            startup_catchup_started = None;
                            eprintln!(
                                "[block-final] startup_ready block={initial_head} anchor_verified=true state_only=false candidates=0"
                            );
                        }
                        if current_head > canonical_requested_through
                            && (startup_catchup_ready || !startup_catchup_inflight)
                        {
                            startup_catchup_started.get_or_insert_with(Instant::now);
                            let request = if startup_catchup_ready {
                                worker.request_through(current_head, head_recv_ns, head_source)
                            } else {
                                worker.request_startup_catchup_through(
                                    current_head,
                                    head_recv_ns,
                                    head_source,
                                )
                            };
                            if let Err(reason) = request {
                                eprintln!("[block-final] request rejected: {reason}");
                                gate.halt("BLOCK_FINAL_QUEUE_OVERFLOW");
                                stop_flag.store(true, Ordering::SeqCst);
                            } else {
                                canonical_requested_through = current_head;
                                if !startup_catchup_ready {
                                    startup_catchup_inflight = true;
                                }
                            }
                        }
                    }
                }
                HotpathEvent::Reconnect(_) | HotpathEvent::ParseError(_)
                    if canonical_worker.is_some() =>
                {
                    gate.halt("BLOCK_FINAL_NODE_EPOCH_INVALID");
                    stop_flag.store(true, Ordering::SeqCst);
                }
                _ => {}
            },
            Err(crossbeam_channel::RecvTimeoutError::Timeout) => {}
            Err(crossbeam_channel::RecvTimeoutError::Disconnected) => {
                pl.revoke_background_frame();
                if canonical_worker.is_some() {
                    gate.halt("BLOCK_FINAL_NODE_DISCONNECTED");
                }
                break;
            }
        }
    }

    let external_stop_requested = stop_flag.load(Ordering::Acquire);
    #[cfg(feature = "live")]
    if !external_stop_requested {
        internal_shutdown_started.store(true, Ordering::Release);
    }

    rh_ctl::events::set_hot_path_thread(false);

    // Stop node ingest thread and worker pool
    stop_flag.store(true, Ordering::SeqCst);
    let _ = node_handle.join();
    if let Some(writer) = &blockfinal_timing_writer {
        while let Ok(event) = rx.try_recv() {
            if let HotpathEvent::NodeFullLog(log) = event {
                writer.record(json!({"record":"node_ws_log_arrival","block":log.block,
                    "block_hash":log.block_hash.map(|h|rh_replay::types::format_b256(&h)),
                    "tx_hash":rh_replay::types::format_b256(&log.tx_hash),"log_index":log.log_index,
                    "recv_ns":log.recv_ns,"source":"node-ws-drain"}));
            }
        }
    }
    if let Some(h) = feed_handle {
        let _ = h.join();
    }

    // Drain an already committed order through an explicit unknown/worst-case receipt outcome on stop.
    // The receipt poll loop observes stop_flag and returns expired_unknown; wait briefly for its durable
    // journal record before dropping the only aux-channel sender.
    let drain_deadline = Instant::now() + Duration::from_secs(5);
    while (gate.has_in_flight() || gate.is_outcome_ack_pending()) && Instant::now() < drain_deadline
    {
        std::thread::sleep(Duration::from_millis(5));
    }
    if gate.has_in_flight() || gate.is_outcome_ack_pending() {
        eprintln!(
            "[shutdown] in-flight outcome/ACK did not drain within 5s; journal replay remains fail-closed"
        );
    }
    #[cfg(feature = "test-mock")]
    let submitter_has_signer = order_path.submitter.has_signer();
    #[cfg(feature = "test-mock")]
    let submitter_has_plan_config = order_path.submitter.has_plan_config();
    #[cfg(feature = "test-mock")]
    let submitter_pre_send_margins = order_path.submitter.pre_send_margins();
    #[cfg(feature = "test-mock")]
    let submitter_require_explicit_identity = order_path.submitter.require_explicit_identity();
    #[cfg(feature = "test-mock")]
    let sent_records = std::mem::take(&mut order_path.sent_records);
    let metrics = std::mem::take(&mut order_path.metrics);
    drop(order_path);
    if let Some(writer) = blockfinal_timing_writer.take() {
        let (records_written, records_dropped) = writer.finish()?;
        eprintln!(
            "[block-final-timing] records_written={records_written} records_dropped={records_dropped} ws_coverage={}",
            if records_dropped == 0 {
                "joinable"
            } else {
                "unknown-due-to-drops"
            }
        );
    }
    if let Some(writer) = shadow_candidate_writer.take() {
        let stats = writer.finish()?;
        eprintln!(
            "[shadow-candidates] records_written={} records_dropped={} incomplete={}",
            stats.records_written,
            stats.records_dropped,
            stats.records_dropped > 0
        );
    }
    let aux_join_deadline = Instant::now() + Duration::from_secs(6);
    while !aux_worker_handle.is_finished() && Instant::now() < aux_join_deadline {
        std::thread::sleep(Duration::from_millis(5));
    }
    if aux_worker_handle.is_finished() {
        aux_worker_handle
            .join()
            .map_err(|_| anyhow::anyhow!("aux outcome worker panicked"))?;
    } else {
        eprintln!("[shutdown] aux outcome worker did not exit within 5s; leaving it detached");
    }

    if external_stop_requested || gate.is_halt_latched() {
        if !gate.is_halt_latched() {
            let reason = if gate.is_kill_file_present() {
                "LIVE_STOP_PRESENT"
            } else {
                "SIGTERM"
            };
            gate.halt_deferred(reason);
        }
        gate.flush_halted();
        if !_ctl_server.wait_for_halted_flush(Duration::from_millis(500)) {
            eprintln!("[shutdown] halted message did not flush within 500ms");
        }
    }
    _ctl_server.shutdown();
    #[cfg(feature = "live")]
    {
        shutdown_complete.store(true, Ordering::Release);
        if let Some(handle) = kill_watch_handle {
            handle
                .join()
                .map_err(|_| anyhow::anyhow!("live stop/watchdog thread panicked"))?;
        }
    }
    #[cfg(not(feature = "live"))]
    drop(kill_watch_handle);

    // Invariant audit: hot thread zero file writes, zero RPC (both are real instruments, see live_rpc / diag_writer)
    let hot_file_writes = diag_writer.hot_thread_file_writes.load(Ordering::SeqCst);
    let hot_rpc = pl.hot_thread_rpc_calls + crate::live_rpc::hot_thread_rpc_calls();
    assert_eq!(
        hot_file_writes, 0,
        "CRITICAL INVARIANT VIOLATION: hot thread performed file writes!"
    );
    assert_eq!(
        hot_rpc, 0,
        "CRITICAL INVARIANT VIOLATION: hot thread performed blocking RPC!"
    );

    // Generate metrics.json
    let metrics_path = diag_dir.join("metrics.json");
    let m = &metrics;
    let ds = diag_writer.stats();
    let summary = json!({
        "mode": args.mode,
        "test_bypasses_compiled": rh_submit::TEST_BYPASSES_COMPILED,
        "orders_processed": m.orders_seen,
        "orders_sent": m.orders_sent,
        "orders_refused_by_mode": m.orders_refused_by_mode,
        "orders_refused": m.orders_refused,
        "refused_in_flight": m.refused_in_flight,
        "refusal_counts": m.refusal_counts,
        "orders_with_feed_stamp": m.orders_with_feed_stamp,
        "feed_events": feed_events,
        "diag_dropped": diag_writer.dropped_count(),
        "diag_delivered": ds.delivered,
        "diag_rotations": ds.rotations,
        "diag_archived_segments": ds.archived_segments,
        "diag_placement": diag_writer.placement().log_line(),
        "hot_thread_file_writes": hot_file_writes,
        "hot_thread_rpc": hot_rpc,
        "t_int": crate::order_flow::summarize_hist(&m.t_int),
        "pipeline_all_logs": crate::order_flow::summarize_hist(&hist_pipeline_all),
        "segments": m.segments_json(),
    });

    #[cfg(feature = "test-mock")]
    let summary = {
        let mut v = summary;
        let recv: Vec<String> = _mock_seq
            .as_ref()
            .map(|m| m.received_requests().iter().map(hex::encode).collect())
            .unwrap_or_default();
        v["mock_sequencer_received_hex"] = json!(recv);
        v["submitter_has_signer"] = json!(submitter_has_signer);
        v["submitter_has_plan_config"] = json!(submitter_has_plan_config);
        v["submitter_pre_send_margins"] = json!(submitter_pre_send_margins);
        v["submitter_require_explicit_identity"] = json!(submitter_require_explicit_identity);
        v["sent_records"] = json!(sent_records);
        v
    };

    let mut metrics_file = File::create(&metrics_path)?;
    serde_json::to_writer_pretty(&mut metrics_file, &summary)?;
    metrics_file.write_all(b"\n")?;

    if let Some(mut runner) = observation_runner.take() {
        let obs_summary = runner.stop_and_drain(Duration::from_millis(1000));
        eprintln!("{}", obs_summary.format_runner_summary());
    }

    #[cfg(feature = "live")]
    if mode == EngineMode::Live && (external_stop_requested || gate.is_halt_latched()) {
        let reason = gate.halt_reason().unwrap_or_else(|| "HALTED".to_string());
        if reason == "SIGTERM" {
            anyhow::bail!("ENGINE_STOP_SIGTERM");
        }
        anyhow::bail!("live runner halted: {}", reason);
    }

    Ok(summary)
}

fn validate_max_head_age_ms(value: u64) -> anyhow::Result<()> {
    anyhow::ensure!(value <= 1000, "max_head_age_ms must be <= 1000");
    Ok(())
}

#[cfg(all(feature = "live", test))]
fn build_loopback_mock_tls_config() -> Result<Arc<rustls::ClientConfig>, anyhow::Error> {
    #[derive(Debug)]
    struct AcceptLoopbackCert(Arc<rustls::crypto::CryptoProvider>);

    impl rustls::client::danger::ServerCertVerifier for AcceptLoopbackCert {
        fn verify_server_cert(
            &self,
            _end_entity: &rustls::pki_types::CertificateDer<'_>,
            _intermediates: &[rustls::pki_types::CertificateDer<'_>],
            _server_name: &rustls::pki_types::ServerName<'_>,
            _ocsp_response: &[u8],
            _now: rustls::pki_types::UnixTime,
        ) -> Result<rustls::client::danger::ServerCertVerified, rustls::Error> {
            Ok(rustls::client::danger::ServerCertVerified::assertion())
        }

        fn verify_tls12_signature(
            &self,
            _message: &[u8],
            _cert: &rustls::pki_types::CertificateDer<'_>,
            _dss: &rustls::DigitallySignedStruct,
        ) -> Result<rustls::client::danger::HandshakeSignatureValid, rustls::Error> {
            Ok(rustls::client::danger::HandshakeSignatureValid::assertion())
        }

        fn verify_tls13_signature(
            &self,
            _message: &[u8],
            _cert: &rustls::pki_types::CertificateDer<'_>,
            _dss: &rustls::DigitallySignedStruct,
        ) -> Result<rustls::client::danger::HandshakeSignatureValid, rustls::Error> {
            Ok(rustls::client::danger::HandshakeSignatureValid::assertion())
        }

        fn supported_verify_schemes(&self) -> Vec<rustls::SignatureScheme> {
            self.0.signature_verification_algorithms.supported_schemes()
        }
    }

    let provider = Arc::new(rustls::crypto::ring::default_provider());
    let cfg = rustls::ClientConfig::builder_with_provider(provider.clone())
        .with_safe_default_protocol_versions()?
        .dangerous()
        .with_custom_certificate_verifier(Arc::new(AcceptLoopbackCert(provider)))
        .with_no_client_auth();
    Ok(Arc::new(cfg))
}

#[derive(Default)]
pub(super) struct HeadOutageLatch {
    stale_since_ms: Option<u64>,
    latched: bool,
}

#[cfg(test)]
mod startup_catchup_readiness_tests {
    use super::startup_anchor_is_still_current;

    #[test]
    fn stale_anchor_head_cannot_cancel_an_active_catchup() {
        let initial_head = 100;
        let current_head = 400;
        let producer_head = 400;
        let catchup_inflight = true;
        // A delayed poll event at the original anchor is insufficient to claim readiness.
        assert!(!startup_anchor_is_still_current(
            false,
            catchup_inflight,
            current_head,
            producer_head,
            initial_head,
        ));
        assert!(!startup_anchor_is_still_current(
            false,
            false,
            current_head,
            producer_head,
            initial_head,
        ));
        assert!(startup_anchor_is_still_current(
            false,
            false,
            initial_head,
            initial_head,
            initial_head,
        ));
    }
}

#[cfg(test)]
mod head_outage_latch_tests {
    use super::HeadOutageLatch;
    use rh_ctl::clock::HeadStatus;

    #[test]
    fn ten_minute_outage_latches_across_head_recovery() {
        let mut latch = HeadOutageLatch::default();
        let down = HeadStatus {
            age_ms: None,
            ws_up: false,
        };
        let fresh = HeadStatus {
            age_ms: Some(0),
            ws_up: true,
        };

        assert!(!latch.observe(down, 0, 300, 600_000));
        assert!(!latch.observe(down, 599_999, 300, 600_000));
        assert!(latch.observe(down, 600_000, 300, 600_000));
        assert!(latch.is_latched());
        assert!(!latch.observe(fresh, 600_001, 300, 600_000));
        assert!(
            latch.is_latched(),
            "fresh head must not clear prolonged-outage halt"
        );
    }

    #[test]
    fn short_staleness_recovers_without_latching() {
        let mut latch = HeadOutageLatch::default();
        let stale = HeadStatus {
            age_ms: Some(301),
            ws_up: true,
        };
        let fresh = HeadStatus {
            age_ms: Some(0),
            ws_up: true,
        };
        assert!(!latch.observe(stale, 10, 300, 600_000));
        assert!(!latch.observe(fresh, 1_000, 300, 600_000));
        assert!(!latch.is_latched());
        assert_eq!(latch.stale_duration_ms(1_000), 0);
    }
}

impl HeadOutageLatch {
    /// Returns true only on the transition into the permanent halt state.
    pub(super) fn observe(
        &mut self,
        status: HeadStatus,
        now_ms: u64,
        max_head_age_ms: u64,
        halt_after_ms: u64,
    ) -> bool {
        if self.latched {
            return false;
        }
        if status.ws_up && status.age_ms.is_some_and(|age| age <= max_head_age_ms) {
            self.stale_since_ms = None;
            return false;
        }
        let stale_since = *self.stale_since_ms.get_or_insert(now_ms);
        if now_ms.saturating_sub(stale_since) >= halt_after_ms {
            self.latched = true;
            return true;
        }
        false
    }

    pub(super) fn stale_duration_ms(&self, now_ms: u64) -> u64 {
        self.stale_since_ms
            .map(|start| now_ms.saturating_sub(start))
            .unwrap_or(0)
    }

    #[cfg(test)]
    fn is_latched(&self) -> bool {
        self.latched
    }
}

pub(super) fn apply_head_outage_gate(
    gate: &Gate,
    latch: &mut HeadOutageLatch,
    status: HeadStatus,
    now_ms: u64,
    max_head_age_ms: u64,
    halt_after_ms: u64,
) -> bool {
    if latch.observe(status, now_ms, max_head_age_ms, halt_after_ms) {
        gate.halt_with_alert("NODE_HEAD_STALE_PROLONGED", latch.stale_duration_ms(now_ms));
        true
    } else {
        false
    }
}

fn required_gate_timing(name: &str, value: Option<u64>, mode: EngineMode) -> anyhow::Result<u64> {
    if let Some(value) = value {
        return Ok(value);
    }
    if mode == EngineMode::Shadow {
        return Ok(match name {
            "max-head-age-ms" => 300,
            "nonce-ahead-grace-ns" => 500_000_000,
            "poller-stale-bound-ns" => 2_000_000_000,
            "poller-continuous-stale-halt-ns" => 10_000_000_000,
            _ => anyhow::bail!("unknown timing parameter: {name}"),
        });
    }
    anyhow::bail!(
        "startup error: --{name} is required in {} mode",
        match mode {
            EngineMode::Refuse => "refuse",
            EngineMode::MockLive => "mock-live",
            EngineMode::Shadow => "shadow",
            #[cfg(feature = "live")]
            EngineMode::Live => "live",
        }
    )
}

fn shadow_run_config_sha256(
    args: &RunArgs,
    plan_config: &serde_json::Value,
) -> anyhow::Result<String> {
    let file_hash = |path: &Path| -> anyhow::Result<String> {
        let bytes = std::fs::read(path)?;
        Ok(hex::encode(Sha256::digest(bytes)))
    };
    let identity = serde_json::json!({
        "plan_config": plan_config,
        "plan_config_file_sha256": args.plan_config.as_deref().map(file_hash).transpose()?,
        "watchlist_sha256": file_hash(&args.watchlist)?,
        "tax_cache_sha256": file_hash(&args.tax_cache)?,
        "pair_persistence_sha256": file_hash(&args.pair_persistence)?,
        "pool_whitelist_sha256": args.pool_whitelist.as_deref().map(file_hash).transpose()?,
        "base_fee_gwei": args.base_fee_gwei,
        "eth_usd_start": args.eth_usd_start,
        "eth_price_usd": args.eth_price_usd,
        "min_pool_usd_volume": args.min_pool_usd_volume,
        "max_pair_close_le1_frac": args.max_pair_close_le1_frac,
        "pair_persist_unknown": args.pair_persist_unknown,
        "min_pair_persist_p50_blocks": args.min_pair_persist_p50_blocks,
        "min_net_profit_usd": args.min_net_profit_usd,
        "min_effective_excess_bps": args.min_effective_excess_bps,
        "effective_fee_hurdle": args.effective_fee_hurdle,
        "skip_hooked_signals": args.skip_hooked_signals,
        "market_refs_interval": args.market_refs_interval,
        "bootstrap_concurrency": args.bootstrap_concurrency,
        "max_quote_lag_blocks": args.max_quote_lag_blocks,
        "max_head_age_ms": args.max_head_age_ms,
        "head_stale_halt_ms": args.head_stale_halt_ms,
        "nonce_ahead_grace_ns": args.nonce_ahead_grace_ns,
        "poller_stale_bound_ns": args.poller_stale_bound_ns,
        "poller_continuous_stale_halt_ns": args.poller_continuous_stale_halt_ns,
        "duration_s": args.duration_s,
        "num_workers": args.num_workers,
        "rpc_timeout_ms": args.rpc_timeout_ms,
        "nonce_poll_interval_ms": args.nonce_poll_interval_ms,
        "no_nonce_poller": args.no_nonce_poller,
        "bridge_startup_timeout_seconds": args.bridge_startup_timeout_seconds,
        "max_orders_session": args.max_orders_session,
        "max_worst_gas_wei_session": args.max_worst_gas_wei_session,
        "max_order_age_ms": args.max_order_age_ms,
        "max_fee_multiplier": args.max_fee_multiplier,
        "gas_limit_multiplier": args.gas_limit_multiplier,
        "min_block_margin": args.min_block_margin,
        "min_deadline_margin_s": args.min_deadline_margin_s,
        "orders_per_log": format!("{:?}", args.orders_per_log),
        "gas_price_refresh_ms": args.gas_price_refresh_ms
    });
    Ok(hex::encode(Sha256::digest(serde_json::to_vec(&identity)?)))
}

#[cfg(test)]
// Uses rh_hotpath's process-global LATEST_NODE_HEAD; run this test binary with
// `--test-threads=1` so concurrent runner tests cannot reset or advance its head.
mod ingested_head_tests {
    use super::*;

    #[test]
    fn max_head_age_hard_bound_rejects_1001_ms() {
        assert!(validate_max_head_age_ms(1000).is_ok());
        assert!(validate_max_head_age_ms(1001).is_err());
    }

    #[test]
    fn pre_send_clock_reads_head_advanced_by_node_ingest_after_order_build() {
        rh_hotpath::node::reset_latest_node_head(100);
        let clock = EngineBlockClock::new(100);
        assert_eq!(clock.head_block(), 100, "head when the order is built");

        rh_hotpath::node::report_latest_node_head(126);
        assert_eq!(
            clock.head_block(),
            126,
            "N5 must read the later ingested head"
        );

        rh_hotpath::node::report_latest_node_head(124);
        assert_eq!(clock.head_block(), 126, "observed head must be monotonic");
    }

    #[test]
    fn test_t023c_split_scan_cli_flag_rules() {
        use rh_replay::config::QuoteMode;

        let check = |split_scan: bool, mode: EngineMode, qm: QuoteMode| -> bool {
            !split_scan || (split_scan_mode_allowed(mode) && qm == QuoteMode::BlockFinal)
        };

        // 1. Default OFF: always passes for any mode / quote_mode
        for mode in [
            EngineMode::Refuse,
            EngineMode::Shadow,
            EngineMode::MockLive,
            #[cfg(feature = "live")]
            EngineMode::Live,
        ] {
            for qm in [QuoteMode::Legacy, QuoteMode::BlockFinal] {
                assert!(check(false, mode, qm), "default OFF must always be valid");
            }
        }

        // 2. Explicit ON with Shadow + BlockFinal: PASS
        assert!(check(true, EngineMode::Shadow, QuoteMode::BlockFinal));

        // 3. Live can opt in only with the explicit split flag and BlockFinal; default remains off.
        #[cfg(feature = "live")]
        assert!(check(true, EngineMode::Live, QuoteMode::BlockFinal));

        // 4. Explicit ON with Refuse is rejected; MockLive is allowed only in test-mock builds.
        assert!(!check(true, EngineMode::Refuse, QuoteMode::BlockFinal));
        #[cfg(not(feature = "test-mock"))]
        assert!(!check(true, EngineMode::MockLive, QuoteMode::BlockFinal));
        #[cfg(feature = "test-mock")]
        assert!(check(true, EngineMode::MockLive, QuoteMode::BlockFinal));

        // 5. Explicit ON with wrong quote-mode (Legacy): FAIL
        assert!(!check(true, EngineMode::Shadow, QuoteMode::Legacy));
        #[cfg(feature = "live")]
        assert!(!check(true, EngineMode::Live, QuoteMode::Legacy));
    }

}

