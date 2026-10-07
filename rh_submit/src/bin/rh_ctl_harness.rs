//! rh-ctl-harness: Joint test harness tool for control plane v0.3 integration with Python bridge.
//!
//! SAFETY GUARANTEES:
//! 1. NEVER broadcasts transactions to the real sequencer (Live mode is compile-time absent).
//! 2. Only supports `--mode shadow`, `--mode refuse`, and `--mode mock-live`.
//! 3. In `mock-live` mode, only connects to an in-process loopback TLS mock sequencer (127.0.0.1).
//! 4. Only signs using the offline TEST ONLY golden key derived from fixed deterministic seed.
//! 5. Strictly refuses to start if any path or argument for a real key file is provided.
//! 6. Strictly refuses ANY path under /home/ubuntu/rh (H1 path safety).
//! 7. Strictly refuses ANY non-loopback network endpoint (H2 network safety).
//! 8. Logs every inbound and outbound protocol message as JSONL to `<state-dir>/ctl_trace.jsonl` (0600).
//! 9. Exits non-zero on any fail-closed halt condition.

use rh_ctl::clock::{MockBlockClock, SystemClock};
use rh_ctl::events::EventsLogger;
use rh_ctl::flock::StateFlock;
use rh_ctl::gate::{Gate, GateConfig};
use rh_ctl::journal::PresendJournal;
use rh_ctl::kill_file::KillFileChecker;
use rh_ctl::server::{verify_parent_dir, ControlPlaneServer, ServerConfig};
use rh_ctl::tracker::OutcomeTracker;
use rh_ctl::types::{OutcomeResult, TokenDelta};
#[cfg(feature = "test-mock")]
use rh_sender::mock_server::MockTlsServer;
#[cfg(feature = "test-mock")]
use rh_sender::{LiveKeys, SenderConfig};
use rh_sender::Sender;
#[cfg(feature = "test-mock")]
use rh_signer::key::load_key_file_with_expected_address;
use rh_signer::signer::ExecutorSigner;
#[cfg(feature = "test-mock")]
use rh_submit::mock_rpc::{MockReadRpcServer, MockReceiptRecord};
use rh_submit::{SubmitError, SubmitInput, SubmitMode, Submitter};
#[cfg(feature = "test-mock")]
use sha2::{Digest, Sha256};
#[cfg(feature = "test-mock")]
use std::collections::HashMap;
use std::fs::File;
use std::io::{BufRead, BufReader, Write};
use std::net::SocketAddr;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};
#[cfg(feature = "test-mock")]
use std::time::{SystemTime, UNIX_EPOCH};

const DEFAULT_MOCK_RPC_ADDR: &str = "127.0.0.1:18547";
#[cfg(feature = "test-mock")]
const TEST_SIGNER_ADDRESS: &str = "0xeBbd172E9608706716E174b32C7DEeCa5aa6cD2C";
#[cfg(feature = "test-mock")]
const TEST_SEED: &[u8] = b"p2_golden_deterministic_test_seed_15dbb6e_offline_only";
const EXECUTOR_ADDRESS: &str = "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D";

#[inline]
fn halt_then_stop(halt: impl FnOnce(), stop: impl FnOnce()) {
    halt();
    stop();
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HarnessMode {
    Shadow,
    Refuse,
    #[cfg(feature = "test-mock")]
    MockLive,
}

impl HarnessMode {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Shadow => "shadow",
            Self::Refuse => "refuse",
            #[cfg(feature = "test-mock")]
            Self::MockLive => "mock-live",
        }
    }
}

#[derive(Debug, Clone)]
struct HarnessCli {
    ctl_sock: PathBuf,
    state_dir: PathBuf,
    mode: HarnessMode,
    kill_file: PathBuf,
    max_quote_lag_blocks: u64,
    synthetic_orders: Option<PathBuf>,
    synthetic_outcome: OutcomeResult,
    synthetic_outcome_delay_ms: u64,
    #[allow(dead_code)]
    mock_rpc_addr: SocketAddr,
    read_rpc_url: Option<String>,
    /// Non-test builds: address ONLY (reconcile / ctl hello). No key is ever loaded by refuse/shadow.
    signer_expected_address: Option<String>,
    rate_per_min: Option<u64>,
    exit_after_orders: bool,
    halt_on_disconnect: bool,
    halt_on_heartbeat_timeout: bool,
    #[cfg(feature = "test-mock")]
    mock_seq_wrong_hash: bool,
    #[cfg(feature = "test-mock")]
    test_drop_aux_worker: bool,
    #[cfg(feature = "test-mock")]
    test_toctou_swap_target: Option<PathBuf>,
    #[cfg(feature = "test-mock")]
    test_seq_count_file: Option<PathBuf>,
    #[cfg(feature = "test-mock")]
    test_journal_capacity: Option<u64>,
}

fn print_usage_and_exit(code: i32) -> ! {
    eprintln!(
        "Usage: rh-ctl-harness [OPTIONS]\n\
         \n\
         Required options:\n\
           --ctl-sock PATH            Path to control plane UDS socket (parent dir must be 0700)\n\
           --state-dir DIR            State directory for journal, flock, events, trace\n\
           --mode shadow|refuse|mock-live Operational mode (live mode is compile-time absent)\n\
         \n\
         Optional options:\n\
           --kill-file PATH           Path to kill file (default: <state-dir>/LIVE_STOP)\n\
           --max-quote-lag-blocks N   Max acceptable block lag for quote blocks (default: 100)\n\
           --synthetic-orders FILE    Optional jsonl file of golden orders to submit\n\
           --synthetic-outcome TYPE   Synthetic outcome: success|revert|not_included|expired (default: success)\n\
           --synthetic-outcome-delay-ms N Delay before reporting outcome & enabling receipt (default: 300)\n\
           --mock-rpc-addr ADDR       Loopback HTTP JSON-RPC endpoint for read calls (default: 127.0.0.1:18547)\n\
           --rate-per-min N           Rate limit for synthetic orders in orders per minute\n\
           --exit-after-orders        Exit cleanly after synthetic orders are drained and acked\n\
           -h, --help                 Print this help message\n"
    );
    std::process::exit(code);
}

fn parse_cli() -> Result<HarnessCli, String> {
    let args: Vec<String> = std::env::args().collect();
    let mut ctl_sock = None;
    let mut state_dir = None;
    let mut mode = None;
    let mut kill_file = None;
    let mut max_quote_lag_blocks = 100u64;
    let mut synthetic_orders = None;
    let mut synthetic_outcome = OutcomeResult::Success;
    let mut synthetic_outcome_delay_ms = 300u64;
    let mut mock_rpc_addr = DEFAULT_MOCK_RPC_ADDR.parse::<SocketAddr>().unwrap();
    let mut read_rpc_url = None;
    let mut signer_expected_address: Option<String> = None;
    let mut rate_per_min = None;
    let mut exit_after_orders = false;
    let mut halt_on_disconnect = false;
    let mut halt_on_heartbeat_timeout = false;
    #[cfg(feature = "test-mock")]
    let mut mock_seq_wrong_hash = false;
    #[cfg(feature = "test-mock")]
    let mut test_drop_aux_worker = false;
    #[cfg(feature = "test-mock")]
    let mut test_toctou_swap_target = None;
    #[cfg(feature = "test-mock")]
    let mut test_seq_count_file: Option<PathBuf> = None;
    #[cfg(feature = "test-mock")]
    let mut test_journal_capacity: Option<u64> = None;

    let mut i = 1;
    while i < args.len() {
        let arg = &args[i];
        if arg == "-h" || arg == "--help" {
            print_usage_and_exit(0);
        }

        // Anti-live safety check: strictly reject any argument attempting to configure real keys
        if arg.starts_with("--key")
            || arg.starts_with("--priv")
            || arg.contains(".key")
            || arg.contains("private_key")
        {
            return Err(
                "rh-ctl-harness is test-only: real key arguments and files are strictly forbidden"
                    .to_string(),
            );
        }

        match arg.as_str() {
            "--ctl-sock" => {
                i += 1;
                if i >= args.len() {
                    return Err("--ctl-sock requires an argument".to_string());
                }
                ctl_sock = Some(PathBuf::from(&args[i]));
            }
            "--state-dir" => {
                i += 1;
                if i >= args.len() {
                    return Err("--state-dir requires an argument".to_string());
                }
                state_dir = Some(PathBuf::from(&args[i]));
            }
            "--mode" => {
                i += 1;
                if i >= args.len() {
                    return Err("--mode requires an argument".to_string());
                }
                match args[i].as_str() {
                    "shadow" => mode = Some(HarnessMode::Shadow),
                    "refuse" => mode = Some(HarnessMode::Refuse),
                    "mock-live" => {
                        #[cfg(feature = "test-mock")]
                        {
                            mode = Some(HarnessMode::MockLive);
                        }
                        #[cfg(not(feature = "test-mock"))]
                        {
                            eprintln!("mock-live not compiled in (build with --features test-mock, debug profile)");
                            std::process::exit(1);
                        }
                    }
                    "live" => {
                        return Err(
                            "mode 'live' is invalid: rh-ctl-harness contains no live mode code path (compile-time absent)"
                                .to_string(),
                        );
                    }
                    other => {
                        return Err(format!(
                            "invalid mode '{}': must be 'shadow', 'refuse', or 'mock-live'",
                            other
                        ));
                    }
                }
            }
            "--kill-file" => {
                i += 1;
                if i >= args.len() {
                    return Err("--kill-file requires an argument".to_string());
                }
                kill_file = Some(PathBuf::from(&args[i]));
            }
            "--max-quote-lag-blocks" => {
                i += 1;
                if i >= args.len() {
                    return Err("--max-quote-lag-blocks requires an argument".to_string());
                }
                max_quote_lag_blocks = args[i]
                    .parse::<u64>()
                    .map_err(|e| format!("invalid --max-quote-lag-blocks: {}", e))?;
            }
            "--synthetic-orders" => {
                i += 1;
                if i >= args.len() {
                    return Err("--synthetic-orders requires an argument".to_string());
                }
                synthetic_orders = Some(PathBuf::from(&args[i]));
            }
            "--synthetic-outcome" => {
                i += 1;
                if i >= args.len() {
                    return Err("--synthetic-outcome requires an argument".to_string());
                }
                match args[i].as_str() {
                    "success" => synthetic_outcome = OutcomeResult::Success,
                    "revert" => synthetic_outcome = OutcomeResult::Revert,
                    "not_included" => synthetic_outcome = OutcomeResult::NotIncluded,
                    "expired" | "expired_unknown" => {
                        synthetic_outcome = OutcomeResult::ExpiredUnknown
                    }
                    other => {
                        return Err(format!(
                            "invalid --synthetic-outcome '{}': must be success|revert|not_included|expired",
                            other
                        ));
                    }
                }
            }
            "--synthetic-outcome-delay-ms" => {
                i += 1;
                if i >= args.len() {
                    return Err("--synthetic-outcome-delay-ms requires an argument".to_string());
                }
                synthetic_outcome_delay_ms = args[i]
                    .parse::<u64>()
                    .map_err(|e| format!("invalid --synthetic-outcome-delay-ms: {}", e))?;
            }
            "--mock-rpc-addr" => {
                i += 1;
                if i >= args.len() {
                    return Err("--mock-rpc-addr requires an argument".to_string());
                }
                let addr: SocketAddr = args[i]
                    .parse()
                    .map_err(|e| format!("invalid --mock-rpc-addr: {}", e))?;
                if !addr.ip().is_loopback() {
                    return Err(format!(
                        "security violation: --mock-rpc-addr must be loopback, got {}",
                        addr
                    ));
                }
                mock_rpc_addr = addr;
            }
            "--read-rpc-url" => {
                i += 1;
                if i >= args.len() {
                    return Err("--read-rpc-url requires an argument".to_string());
                }
                let url = args[i].clone();
                if !url.contains("127.0.0.1") && !url.contains("localhost") {
                    return Err(format!(
                        "security violation: --read-rpc-url must be loopback, got {}",
                        url
                    ));
                }
                read_rpc_url = Some(url);
            }
            "--signer-expected-address" => {
                i += 1;
                if i >= args.len() {
                    return Err("--signer-expected-address requires an argument".to_string());
                }
                signer_expected_address = Some(args[i].clone());
            }
            "--rate-per-min" => {
                i += 1;
                if i >= args.len() {
                    return Err("--rate-per-min requires an argument".to_string());
                }
                let rate = args[i]
                    .parse::<u64>()
                    .map_err(|e| format!("invalid --rate-per-min: {}", e))?;
                rate_per_min = Some(rate);
            }
            "--exit-after-orders" => {
                exit_after_orders = true;
            }
            "--halt-on-disconnect" => {
                halt_on_disconnect = true;
            }
            "--halt-on-heartbeat-timeout" => {
                halt_on_heartbeat_timeout = true;
            }
            #[cfg(feature = "test-mock")]
            "--mock-seq-wrong-hash" => {
                eprintln!("rh-ctl-harness: test flag --mock-seq-wrong-hash active");
                mock_seq_wrong_hash = true;
            }
            #[cfg(feature = "test-mock")]
            "--test-journal-capacity-bytes" => {
                i += 1;
                if i >= args.len() {
                    return Err("--test-journal-capacity-bytes requires an argument".to_string());
                }
                test_journal_capacity = Some(
                    args[i]
                        .parse::<u64>()
                        .map_err(|e| format!("invalid --test-journal-capacity-bytes: {}", e))?,
                );
            }
            #[cfg(feature = "test-mock")]
            "--test-drop-aux-worker" => {
                eprintln!("rh-ctl-harness: test flag --test-drop-aux-worker active");
                test_drop_aux_worker = true;
            }
            #[cfg(feature = "test-mock")]
            "--test-toctou-swap-target" => {
                i += 1;
                if i >= args.len() {
                    return Err("--test-toctou-swap-target requires an argument".to_string());
                }
                test_toctou_swap_target = Some(PathBuf::from(&args[i]));
            }
            #[cfg(feature = "test-mock")]
            "--test-seq-count-file" => {
                i += 1;
                if i >= args.len() {
                    return Err("--test-seq-count-file requires an argument".to_string());
                }
                test_seq_count_file = Some(PathBuf::from(&args[i]));
            }
            unknown => {
                return Err(format!("unrecognized option '{}'", unknown));
            }
        }
        i += 1;
    }

    let ctl_sock = ctl_sock.ok_or_else(|| "missing required argument --ctl-sock".to_string())?;
    let state_dir = state_dir.ok_or_else(|| "missing required argument --state-dir".to_string())?;
    let mode = mode.ok_or_else(|| "missing required argument --mode".to_string())?;
    let kill_file = kill_file.unwrap_or_else(|| state_dir.join("LIVE_STOP"));

    Ok(HarnessCli {
        ctl_sock,
        state_dir,
        mode,
        kill_file,
        max_quote_lag_blocks,
        synthetic_orders,
        synthetic_outcome,
        synthetic_outcome_delay_ms,
        mock_rpc_addr,
        read_rpc_url,
        signer_expected_address,
        rate_per_min,
        exit_after_orders,
        halt_on_disconnect,
        halt_on_heartbeat_timeout,
        #[cfg(feature = "test-mock")]
        mock_seq_wrong_hash,
        #[cfg(feature = "test-mock")]
        test_drop_aux_worker,
        #[cfg(feature = "test-mock")]
        test_toctou_swap_target,
        #[cfg(feature = "test-mock")]
        test_seq_count_file,
        #[cfg(feature = "test-mock")]
        test_journal_capacity,
    })
}

#[cfg(feature = "test-mock")]
fn derive_test_key_bytes() -> [u8; 32] {
    let mut hasher = Sha256::new();
    hasher.update(TEST_SEED);
    hasher.finalize().into()
}

#[cfg(feature = "test-mock")]
fn create_test_golden_signer() -> Result<ExecutorSigner, String> {
    let key_bytes = derive_test_key_bytes();
    let key_hex = hex::encode(key_bytes);

    let tmp = tempfile::tempdir().map_err(|e| format!("create key tempdir: {}", e))?;
    let dir = tmp.path();
    std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700))
        .map_err(|e| format!("chmod key dir: {}", e))?;
    let key_file = dir.join("test_golden_key.txt");
    {
        let mut f = File::create(&key_file).map_err(|e| format!("create key file: {}", e))?;
        f.write_all(format!("0x{}\n", key_hex).as_bytes())
            .map_err(|e| format!("write key file: {}", e))?;
    }
    std::fs::set_permissions(&key_file, std::fs::Permissions::from_mode(0o600))
        .map_err(|e| format!("chmod key file: {}", e))?;

    let redacted_key =
        load_key_file_with_expected_address(&key_file, TEST_SIGNER_ADDRESS)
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

    let allowed_pools = vec![
        "0xc31e54c7a869b9fcbecc14363cf510d1c41fa443".to_string(),
        "0x17c14d2c404d167802b16c450d3c99f88f2c4f4d".to_string(),
        "0x1111111111111111111111111111111111111111".to_string(),
        "0x2222222222222222222222222222222222222222".to_string(),
        "0x3333333333333333333333333333333333333333".to_string(),
        "0x4444444444444444444444444444444444444444".to_string(),
        "0x5555555555555555555555555555555555555555".to_string(),
    ];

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

struct SyntheticOrder {
    input: SubmitInput,
    golden_id: String,
}

fn load_synthetic_orders(file_path: &Path) -> Result<Vec<SyntheticOrder>, String> {
    let file = File::open(file_path).map_err(|e| format!("open synthetic orders file: {}", e))?;
    let reader = BufReader::new(file);
    let mut orders = Vec::new();

    for (line_no, line_res) in reader.lines().enumerate() {
        let line = line_res.map_err(|e| format!("read line {}: {}", line_no + 1, e))?;
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }

        let record: serde_json::Value = serde_json::from_str(trimmed)
            .map_err(|e| format!("parse JSON on line {}: {}", line_no + 1, e))?;

        let inputs_val = record.get("inputs").unwrap_or(&record);
        // test-mock only: golden synthetic orders predate the N1 tax gate. Non-test builds never relax it.
        #[cfg(feature = "test-mock")]
        #[allow(unused_mut)]
        let mut input = SubmitInput::from_json_golden(inputs_val)
            .map_err(|e| format!("parse SubmitInput on line {}: {}", line_no + 1, e))?;
        #[cfg(not(feature = "test-mock"))]
        #[allow(unused_mut)]
        let mut input = SubmitInput::from_json(inputs_val)
            .map_err(|e| format!("parse SubmitInput on line {}: {}", line_no + 1, e))?;

        let line_order_id = record
            .get("order_id")
            .or_else(|| record.get("id"))
            .or_else(|| inputs_val.get("order_id"))
            .or_else(|| inputs_val.get("id"))
            .or_else(|| {
                input.order.get("order_id").or_else(|| input.order.get("id"))
            })
            .and_then(|v| v.as_str())
            .map(|s| s.to_string())
            .unwrap_or_else(|| format!("syn_{}", line_no));

        let golden_id = record
            .get("case_id")
            .or_else(|| record.get("order_id"))
            .or_else(|| record.get("id"))
            .and_then(|v| v.as_str())
            .map(|s| s.to_string())
            .unwrap_or_else(|| line_order_id.clone());

        #[cfg(feature = "test-mock")]
        input.set_order_id(&line_order_id);

        orders.push(SyntheticOrder {
            input,
            golden_id,
        });
    }

    Ok(orders)
}

pub(crate) fn flush_halted_and_shutdown(server: ControlPlaneServer, timeout: Duration) -> bool {
    let flushed = server.wait_for_halted_flush(timeout);
    server.shutdown();
    flushed
}

struct AuxOutcomeJob {
    order_id: String,
    outcome_result: OutcomeResult,
    gas_spent: u128,
    cur_head: u64,
    receipt_status: u64,
    token_deltas: Vec<TokenDelta>,
    outcome_delay: Duration,
}

/// P4d review item 3: total time budget from the moment the gate halts until the process is forced
/// to exit even if the main thread is stuck (send_raw / RPC / fdatasync).
const HALT_EXIT_BACKSTOP: Duration = Duration::from_secs(10);
/// Max time we wait for the `halted` message to be confirmed written to the bridge before the backstop
/// is allowed to fire (never exit without having tried to deliver `halted`).
const HALTED_FLUSH_WAIT: Duration = Duration::from_millis(500);
static EXIT_BACKSTOP_ARMED: AtomicBool = AtomicBool::new(false);

/// Arms (once per process) a backstop that terminates the process `HALT_EXIT_BACKSTOP` after the gate
/// halted, regardless of what the main thread is doing. Called by the signal thread / stop-path watcher
/// at halt time, NOT by the main thread (which may be the one that is blocked). The exit code is never 0:
/// 143 for SIGTERM, 1 otherwise. The thread first waits up to 500 ms for `halted_flushed` so the bridge
/// gets the `halted` message when it is reachable.
fn arm_exit_backstop(gate: Arc<Gate>, halted_flushed: Arc<AtomicBool>) {
    if EXIT_BACKSTOP_ARMED.swap(true, Ordering::SeqCst) {
        return;
    }
    let _ = std::thread::Builder::new()
        .name("halt-exit-backstop".to_string())
        .spawn(move || {
            let t0 = Instant::now();
            while !halted_flushed.load(Ordering::Acquire) && t0.elapsed() < HALTED_FLUSH_WAIT {
                std::thread::sleep(Duration::from_millis(5));
            }
            let flushed = halted_flushed.load(Ordering::Acquire);
            if let Some(rest) = HALT_EXIT_BACKSTOP.checked_sub(t0.elapsed()) {
                std::thread::sleep(rest);
            }
            let code = if gate.halt_reason().as_deref() == Some("SIGTERM") { 143 } else { 1 };
            eprintln!(
                "rh-ctl-harness halt-exit backstop fired after {:?}: halted_flushed={} reason={:?} -> exit({})",
                t0.elapsed(),
                flushed,
                gate.halt_reason(),
                code
            );
            std::process::exit(code);
        });
}

fn drain_and_exit(
    gate: &Arc<Gate>,
    server: ControlPlaneServer,
    aux_tx: Option<std::sync::mpsc::SyncSender<AuxOutcomeJob>>,
    mut aux_handle: Option<std::thread::JoinHandle<()>>,
    exit_code: i32,
) -> ! {
    // A SIGTERM-initiated halt always exits 143, whichever loop noticed the halt first.
    let exit_code = if exit_code != 0 && gate.halt_reason().as_deref() == Some("SIGTERM") { 143 } else { exit_code };
    // Absolute backstop: whatever blocks below (aux join, in-flight wait, server shutdown),
    // the process MUST terminate non-zero rather than hang.
    std::thread::Builder::new()
        .name("drain-exit-backstop".to_string())
        .spawn(move || {
            std::thread::sleep(Duration::from_secs(10));
            eprintln!("rh-ctl-harness drain backstop fired: forcing exit");
            std::process::exit(if exit_code == 0 { 1 } else { exit_code });
        })
        .ok();
    drop(aux_tx);
    // After a journal write failure the in-flight outcome can never be made durable, so waiting for it
    // is pointless (the slot stays held by design): skip straight to the flush + exit.
    let journal_dead = gate
        .halt_reason()
        .map(|r| r.starts_with("JOURNAL_WRITE_FAILED"))
        .unwrap_or(false);
    let wait_start = Instant::now();
    while !journal_dead && gate.has_in_flight() && wait_start.elapsed() < Duration::from_secs(30) {
        std::thread::sleep(Duration::from_millis(10));
    }
    if !journal_dead && gate.has_in_flight() {
        let _ = gate.poll_timeouts();
    }
    if let Some(h) = aux_handle.take() {
        let join_start = Instant::now();
        while !h.is_finished() && join_start.elapsed() < Duration::from_secs(5) {
            std::thread::sleep(Duration::from_millis(10));
        }
        if h.is_finished() {
            let _ = h.join();
        }
    }
    std::thread::sleep(Duration::from_millis(60));
    flush_halted_and_shutdown(server, Duration::from_millis(500));
    std::process::exit(exit_code);
}

fn main() {
    // --build-info FIRST: no socket, no file, no state is touched.
    rh_ctl::build_info::handle_build_info_flag(
        "rh-ctl-harness",
        env!("CARGO_PKG_VERSION"),
        env!("RH_BUILD_PROFILE"),
        env!("RH_BUILD_OPT_LEVEL"),
        rh_submit::TEST_BYPASSES_COMPILED,
        &[
            #[cfg(feature = "test-mock")]
            "test-mock",
            #[cfg(feature = "live")]
            "live",
        ],
    );

    let _ = rustls::crypto::ring::default_provider().install_default();

    let cli = match parse_cli() {
        Ok(c) => c,
        Err(err) => {
            eprintln!("rh-ctl-harness error: {}", err);
            std::process::exit(1);
        }
    };

    // Defense in depth: a build carrying test bypasses may only run refuse/shadow/mock-live with
    // loopback-only endpoints; otherwise exit non-zero BEFORE any socket / file is touched.
    {
        let guard_mode = match cli.mode {
            HarnessMode::Shadow => SubmitMode::Shadow,
            HarnessMode::Refuse => SubmitMode::Refuse,
            #[cfg(feature = "test-mock")]
            HarnessMode::MockLive => SubmitMode::MockLive,
        };
        #[cfg(feature = "test-mock")]
        let endpoints: Vec<String> = vec![cli.mock_rpc_addr.to_string()];
        #[cfg(not(feature = "test-mock"))]
        let endpoints: Vec<String> = Vec::new();
        if let Err(e) = rh_submit::assert_backdoor_build_is_offline(guard_mode, &endpoints) {
            eprintln!("rh-ctl-harness fatal: {}", e);
            std::process::exit(2);
        }
    }

    // H1 Check: refuse at startup ANY path under /home/ubuntu/rh before touching filesystem
    if let Err(e) = rh_submit::path_safety::verify_paths_safe(
        &cli.ctl_sock,
        &cli.state_dir,
        &cli.kill_file,
        cli.synthetic_orders.as_deref(),
    ) {
        eprintln!("rh-ctl-harness fatal: {}", e);
        std::process::exit(1);
    }

    // 1. Verify parent directory permissions (0700 & current uid)
    if let Err(e) = verify_parent_dir(&cli.ctl_sock) {
        eprintln!(
            "rh-ctl-harness fatal: socket parent dir verification failed: {}",
            e
        );
        std::process::exit(1);
    }

    // 2. Ensure state directory exists with 0700 permissions
    if let Err(e) = std::fs::create_dir_all(&cli.state_dir) {
        eprintln!("rh-ctl-harness fatal: create state-dir failed: {}", e);
        std::process::exit(1);
    }

    #[cfg(feature = "test-mock")]
    if let Some(ref swap_target) = cli.test_toctou_swap_target {
        // TOCTOU test hook: swap directory to symlink pointing to forbidden target AFTER creation and BEFORE post-create check
        let _ = std::fs::remove_dir(&cli.state_dir);
        std::os::unix::fs::symlink(swap_target, &cli.state_dir).expect("create toctou swap symlink");
    }

    // Safety H1 post-create check: canonicalize again and re-check before chmod/flock/open
    if let Err(e) = rh_submit::path_safety::verify_paths_safe_post_create(
        &cli.ctl_sock,
        &cli.state_dir,
        &cli.kill_file,
        cli.synthetic_orders.as_deref(),
    ) {
        eprintln!("rh-ctl-harness fatal: post-create path safety check failed: {}", e);
        std::process::exit(1);
    }

    let _ = std::fs::set_permissions(&cli.state_dir, std::fs::Permissions::from_mode(0o700));

    // 3. Acquire exclusive non-blocking state flock on <DIR>/submitter_state.json.lock
    let state_file = cli.state_dir.join("submitter_state.json");
    let state_flock = StateFlock::acquire(&state_file);
    if !state_flock.is_held() {
        eprintln!(
            "rh-ctl-harness fatal: unable to acquire state flock on {:?}.lock (process conflict)",
            state_file
        );
        std::process::exit(1);
    }

    // 4. Initialize journal, events logger, kill file checker, and outcome tracker
    let journal_path = cli.state_dir.join("presend_intent.bin");
    let events_path = cli.state_dir.join("events.jsonl");
    let trace_path = cli.state_dir.join("ctl_trace.jsonl");

    #[cfg(feature = "test-mock")]
    let journal_open_res = match cli.test_journal_capacity {
        Some(cap) => PresendJournal::open_with_options(
            &journal_path,
            rh_ctl::journal::JournalOptions {
                capacity: cap,
                use_odsync: false,
                enable_bg_extender: false,
                low_water_mark_slots: 0,
            },
        ),
        None => PresendJournal::open(&journal_path),
    };
    #[cfg(not(feature = "test-mock"))]
    let journal_open_res = PresendJournal::open(&journal_path);
    let journal = match journal_open_res {
        Ok(j) => Arc::new(j),
        Err(e) => {
            eprintln!("rh-ctl-harness fatal: open presend journal failed: {}", e);
            std::process::exit(1);
        }
    };

    // Test hook (test-mock only, RH_TEST_ prefix is covered by check_no_test_symbols): inject journal
    // fdatasync failures once `sync_calls >= N` (N=0: from the start).
    #[cfg(feature = "test-mock")]
    if let Ok(v) = std::env::var("RH_TEST_JOURNAL_FAIL_SYNC_AFTER") {
        let after = v.parse::<u64>().unwrap_or(0);
        let hook = journal.sync_fault_hook();
        std::thread::Builder::new()
            .name("test-journal-fault".to_string())
            .spawn(move || {
                loop {
                    if hook.sync_calls.load(Ordering::SeqCst) >= after {
                        hook.fail_sync.store(true, Ordering::SeqCst);
                        break;
                    }
                    std::thread::sleep(Duration::from_millis(1));
                }
            })
            .expect("spawn test-journal-fault");
    }

    let events = match EventsLogger::open(&events_path) {
        Ok(ev) => Arc::new(ev),
        Err(e) => {
            eprintln!("rh-ctl-harness fatal: open events logger failed: {}", e);
            std::process::exit(1);
        }
    };

    let kill_checker = KillFileChecker::new(cli.kill_file.clone());
    let tracker = Arc::new(OutcomeTracker::new());
    let clock = Arc::new(SystemClock::new());

    // 5. Load synthetic orders if file provided
    let synthetic_orders = match cli.synthetic_orders.as_ref() {
        Some(path) => match load_synthetic_orders(path) {
            Ok(orders) => {
                if orders.is_empty() {
                    eprintln!("rh-ctl-harness warning: synthetic orders file is empty");
                }
                Some(orders)
            }
            Err(e) => {
                eprintln!("rh-ctl-harness fatal: failed to load synthetic orders: {}", e);
                std::process::exit(1);
            }
        },
        None => None,
    };

    let initial_head = synthetic_orders
        .as_ref()
        .and_then(|o| o.first().map(|first| first.input.l2_head_block))
        .unwrap_or(100);
    let block_clock = Arc::new(MockBlockClock::new(initial_head));

    // 6. Signer: test-mock builds derive the public golden test signer; non-test builds construct NO signer at
    //    all (refuse/shadow never sign). The address is only needed for reconcile / ctl hello.
    #[cfg(feature = "test-mock")]
    let signer: Option<Arc<ExecutorSigner>> = match create_test_golden_signer() {
        Ok(s) => Some(Arc::new(s)),
        Err(e) => {
            eprintln!("rh-ctl-harness fatal: create test signer failed: {}", e);
            std::process::exit(1);
        }
    };
    #[cfg(not(feature = "test-mock"))]
    let signer: Option<Arc<ExecutorSigner>> = None;
    let signer_address: String = match (&signer, &cli.signer_expected_address) {
        (Some(s), _) => s.address().to_string(),
        (None, Some(a)) => a.clone(),
        (None, None) => String::new(),
    };

    // 7. In Refuse/Shadow mode: no Sender is created (Safety H2: never connects to any sequencer)
    //    In MockLive mode: start loopback mock sequencer and loopback mock read RPC
    #[cfg(feature = "test-mock")]
    let (_mock_sequencer, sender, mock_rpc, read_rpc_url) = match cli.mode {
        HarnessMode::Shadow | HarnessMode::Refuse => (None, None, None, cli.read_rpc_url.clone()),
        HarnessMode::MockLive => {
            // Safety H2: assert mock_rpc_addr is strictly loopback
            assert!(
                cli.mock_rpc_addr.ip().is_loopback(),
                "security violation: mock_rpc_addr must be loopback: {}",
                cli.mock_rpc_addr
            );

            // Start in-process loopback mock TLS sequencer on 127.0.0.1:0
            let mock_seq = Arc::new(MockTlsServer::start_with_san(vec![
                "127.0.0.1".to_string(),
                "localhost".to_string(),
            ]));
            let seq_addr = mock_seq.addr();

            // M3 (test-mock only): publish the mock sequencer's received-request/byte counters to a
            // file (atomic rename) so a parent test process can assert "no (re)send" across kill -9.
            if let Some(ref count_path) = cli.test_seq_count_file {
                let count_path = count_path.clone();
                let (base_reqs, base_bytes) = if let Ok(content) = std::fs::read_to_string(&count_path) {
                    let mut r = 0;
                    let mut b = 0;
                    for part in content.split_whitespace() {
                        if let Some(v) = part.strip_prefix("requests=") {
                            r = v.parse().unwrap_or(0);
                        } else if let Some(v) = part.strip_prefix("bytes=") {
                            b = v.parse().unwrap_or(0);
                        }
                    }
                    (r, b)
                } else {
                    (0, 0)
                };
                let seq_for_count = Arc::clone(&mock_seq);
                std::thread::spawn(move || {
                    let tmp_path = count_path.with_extension("tmp");
                    loop {
                        let reqs = seq_for_count.received_requests();
                        let bytes: usize = reqs.iter().map(|r| r.len()).sum();
                        let line = format!(
                            "requests={} bytes={}\n",
                            base_reqs + seq_for_count.request_count(),
                            base_bytes + bytes
                        );
                        if std::fs::write(&tmp_path, line).is_ok() {
                            let _ = std::fs::rename(&tmp_path, &count_path);
                        }
                        std::thread::sleep(Duration::from_millis(5));
                    }
                });
            }

            // Track sequencer received bytes to disk for zero-bytes verification
            let bytes_file = cli.state_dir.join("mock_seq_bytes.txt");
            let _ = std::fs::write(&bytes_file, "0");
            let seq_tracker_clone = mock_seq.clone();
            let b_file = bytes_file.clone();
            std::thread::Builder::new()
                .name("mock-seq-bytes-tracker".to_string())
                .spawn(move || {
                    loop {
                        let bytes: usize = seq_tracker_clone
                            .received_requests()
                            .iter()
                            .map(|r| r.len())
                            .sum();
                        let _ = std::fs::write(&b_file, bytes.to_string());
                        std::thread::sleep(Duration::from_millis(20));
                    }
                })
                .expect("spawn mock-seq-bytes-tracker");

            if cli.mock_seq_wrong_hash {
                mock_seq.register_wildcard_tx_hash(
                    "0xbad0bad0bad0bad0bad0bad0bad0bad0bad0bad0bad0bad0bad0bad0bad0bad0",
                );
            }

            // Safety H2: runtime assertion that sequencer endpoint is loopback
            assert!(
                seq_addr.ip().is_loopback(),
                "security violation: mock sequencer bound to non-loopback address: {}",
                seq_addr
            );

            let sender_cfg = SenderConfig {
                mode: rh_sender::Mode::Live,
                host: "127.0.0.1".to_string(),
                port: seq_addr.port(),
                enable_keep_alive_pinger: false,
            };

            let live_keys = LiveKeys::new_test_token();
            let sender = match Sender::new_test_mock(
                sender_cfg,
                seq_addr,
                mock_seq.client_config(),
                Some(live_keys.clone()),
            ) {
                Ok(s) => s,
                Err(e) => {
                    eprintln!("rh-ctl-harness fatal: connect to mock sequencer failed: {:?}", e);
                    std::process::exit(1);
                }
            };

            // Start loopback HTTP JSON-RPC read endpoint or connect to existing
            let (mock_rpc_opt, rpc_url) = if let Some(ref url) = cli.read_rpc_url {
                (None, url.clone())
            } else {
                match MockReadRpcServer::start(
                    cli.mock_rpc_addr,
                    EXECUTOR_ADDRESS.to_string(),
                    signer_address.clone(),
                    initial_head,
                    0,
                ) {
                    Ok(r) => (Some(Arc::new(r)), format!("http://{}", cli.mock_rpc_addr)),
                    Err(e)
                        if e.contains("Address already in use")
                            || e.contains("address already in use") =>
                    {
                        (None, format!("http://{}", cli.mock_rpc_addr))
                    }
                    Err(e) => {
                        eprintln!("rh-ctl-harness fatal: start MockReadRpcServer failed: {}", e);
                        std::process::exit(1);
                    }
                }
            };

            (Some(mock_seq), Some(sender), mock_rpc_opt, Some(rpc_url))
        }
    };
    #[cfg(not(feature = "test-mock"))]
    let (_mock_sequencer, sender, _mock_rpc, read_rpc_url): (
        Option<()>,
        Option<Sender>,
        Option<()>,
        Option<String>,
    ) = (None, None, None, cli.read_rpc_url.clone());

    // M1 fail-closed: any mode that can SEND must refuse to start without an attached poller.
    #[cfg(feature = "test-mock")]
    let can_send = matches!(cli.mode, HarnessMode::MockLive);
    #[cfg(not(feature = "test-mock"))]
    let can_send = false;

    if can_send && read_rpc_url.is_none() {
        eprintln!(
            "rh-ctl-harness fatal: mode {:?} can send transactions and requires an attached nonce poller (--read-rpc-url)",
            cli.mode
        );
        std::process::exit(1);
    }

    // 8. Startup Reconciliation against durable presend journal and read RPC
    let open_orders = match journal.recover_open_orders() {
        Ok(orders) => orders,
        Err(e) => {
            eprintln!("rh-ctl-harness fatal: recover open orders failed: {}", e);
            std::process::exit(1);
        }
    };
    let (derived_nonce, reconciled_orders, halt_on_inconsistency) = if let Some(ref rpc_url) =
        read_rpc_url
    {
        use rh_submit::reconcile::{reconcile_startup, HttpReadRpcClient};
        if signer_address.is_empty() {
            eprintln!(
                "rh-ctl-harness fatal: --read-rpc-url needs --signer-expected-address in a build without a signer"
            );
            std::process::exit(1);
        }
        let rpc_client = HttpReadRpcClient::new(rpc_url);
        match reconcile_startup(open_orders, &signer_address, &rpc_client) {
            Ok(recon) => (recon.local_nonce, recon.open_orders, recon.inconsistency),
            Err(e) => {
                eprintln!("rh-ctl-harness fatal: startup reconciliation failed: {}", e);
                std::process::exit(1);
            }
        }
    } else {
        let initial_nonce = synthetic_orders
            .as_ref()
            .and_then(|o| o.first().map(|first| first.input.nonce))
            .unwrap_or(0);
        (initial_nonce, open_orders, None)
    };

    // 9. Build Gate
    let (gate_mode, armed, cli_confirmed) = match cli.mode {
        #[cfg(feature = "test-mock")]
        HarnessMode::MockLive => ("mock-live".to_string(), true, true),
        _ => (cli.mode.as_str().to_string(), false, false),
    };

    let require_nonce_snapshot = armed && cli.mode != HarnessMode::Shadow && cli.mode != HarnessMode::Refuse;
    let gate_config = GateConfig {
        mode: gate_mode,
        armed,
        cli_confirmed,
        max_quote_lag_blocks: cli.max_quote_lag_blocks,
        max_head_age_ms: 300,
        initial_nonce: derived_nonce,
        executor: EXECUTOR_ADDRESS.to_string(),
        require_nonce_snapshot,
        nonce_ahead_grace_ns: 500_000_000,
        poller_stale_bound_ns: 2_000_000_000,
        poller_continuous_stale_halt_ns: 10_000_000_000,
    };

    let gate = Arc::new(
        Gate::new(
            clock.clone(),
            gate_config,
            state_flock,
            kill_checker,
            journal,
            events,
            tracker,
        )
        .with_block_clock(block_clock.clone()),
    );

    let mut _nonce_poller: Option<rh_submit::NoncePoller> = None;
    if let Some(ref rpc_url) = read_rpc_url {
        use rh_submit::reconcile::HttpReadRpcClient;
        let rpc_client = Arc::new(HttpReadRpcClient::new(rpc_url));
        let snapshot = Arc::new(rh_ctl::nonce::AtomicNonceSnapshot::new(
            derived_nonce,
            0,
            0, // M1: initial timestamp 0 so unpolled RPC is treated as stale, never falsely fresh
        ));
        let poller = rh_submit::NoncePoller::start(
            rpc_client,
            signer_address.clone(),
            clock.clone(),
            snapshot.clone(),
            Duration::from_millis(50),
        );
        gate.set_nonce_snapshot(snapshot);
        _nonce_poller = Some(poller);
    }

    gate.set_reconciled_open_orders(reconciled_orders);
    if let Some(reason) = halt_on_inconsistency {
        eprintln!(
            "rh-ctl-harness: gate halted on startup reconciliation inconsistency: {}",
            reason
        );
        gate.halt(&reason);
    }

    // 9. Build Submitter
    let submit_mode = match cli.mode {
        HarnessMode::Shadow => SubmitMode::Shadow,
        HarnessMode::Refuse => SubmitMode::Refuse,
        #[cfg(feature = "test-mock")]
        HarnessMode::MockLive => SubmitMode::MockLive,
    };

    let submitter_res = match signer.clone() {
        Some(sg) => Submitter::new(
            gate.clone(),
            sg,
            sender,
            block_clock.clone(),
            None,
            cli_confirmed,
            submit_mode,
        ),
        None => Submitter::new_unsigned(gate.clone(), sender, block_clock.clone(), submit_mode),
    };
    let mut submitter = match submitter_res {
        Ok(sub) => sub,
        Err(e) => {
            eprintln!("rh-ctl-harness fatal: create Submitter failed: {}", e);
            std::process::exit(1);
        }
    };

    // 10. Start ControlPlaneServer with trace logging
    let server_config = ServerConfig {
        socket_path: cli.ctl_sock.clone(),
        instance_id: format!("rh-ctl-harness-{}", cli.mode.as_str()),
        version: "0.3".to_string(),
        mode: cli.mode.as_str().to_string(),
        address: signer_address.clone(),
        executor: EXECUTOR_ADDRESS.to_string(),
        armed,
        trace_path: Some(trace_path.clone()),
    };

    let mut server = Some(match ControlPlaneServer::start(server_config, gate.clone(), clock.clone()) {
        Ok(srv) => srv,
        Err(e) => {
            eprintln!("rh-ctl-harness fatal: start ControlPlaneServer failed: {}", e);
            std::process::exit(1);
        }
    });

    // 11. Print required startup line with executor address
    let pid = std::process::id();
    println!(
        "rh-ctl-harness started: sock={} mode={} executor={} pid={}",
        cli.ctl_sock.display(),
        cli.mode.as_str(),
        EXECUTOR_ADDRESS,
        pid
    );
    let _ = std::io::stdout().flush();

    // Setup termination signal handler
    let running = Arc::new(AtomicBool::new(true));
    let r_clone = running.clone();
    let gate_sig = gate.clone();
    let flushed_sig = server.as_ref().expect("server started").halted_flushed_flag();
    ctrlc_compat::setup_handler(move |sig| {
        // P4d review item 3: HALT FIRST, then ask the main loop to stop. The old order (running=false,
        // then halt) let the main thread observe running==false while not yet halted and exit(0)
        // without ever sending `halted`.
        let reason = if sig == libc::SIGTERM { "SIGTERM" } else { "SIGINT" };
        halt_then_stop(
            || {
                // Test hook widens the interval before halt, so stop-before-halt mutants
                // let the main loop observe shutdown and take the fallback path first.
                #[cfg(feature = "test-mock")]
                if let Ok(ms) = std::env::var("RH_TEST_SIGNAL_GAP_MS") {
                    std::thread::sleep(Duration::from_millis(ms.parse::<u64>().unwrap_or(0)));
                }
                gate_sig.halt(reason);
                arm_exit_backstop(gate_sig.clone(), flushed_sig.clone());
            },
            || {
                r_clone.store(false, Ordering::SeqCst);
            },
        );
    });

    // Stop path watcher thread (poll every 20 ms) that halts gate as soon as any stop condition trips
    let latch = submitter.sender().map(|s| s.halted_latch());
    let gate_watcher = gate.clone();
    let running_watcher = running.clone();
    let halt_on_disc = cli.halt_on_disconnect;
    let halt_on_hb_to = cli.halt_on_heartbeat_timeout;
    let flushed_watcher = server.as_ref().expect("server started").halted_flushed_flag();
    std::thread::Builder::new()
        .name("stop-path-watcher".to_string())
        .spawn(move || {
            while running_watcher.load(Ordering::Relaxed) {
                if !gate_watcher.is_halted() {
                    if let Some(ref l) = latch && l.is_halted() {
                        let reason = l.reason().unwrap_or_else(|| "unknown".to_string());
                        gate_watcher.halt(&format!("SENDER_HALTED: {}", reason));
                        break;
                    } else if gate_watcher.is_kill_file_present() {
                        gate_watcher.halt("LIVE_STOP_PRESENT");
                        break;
                    } else if halt_on_disc && gate_watcher.is_connection_lost() {
                        gate_watcher.halt("BRIDGE_DISCONNECTED");
                        break;
                    } else if halt_on_hb_to && gate_watcher.is_heartbeat_timed_out() {
                        gate_watcher.halt("HEARTBEAT_TIMEOUT");
                        break;
                    }
                } else {
                    break;
                }
                std::thread::sleep(Duration::from_millis(20));
            }
            // P4d review item 3: whoever halted the gate (this watcher, the submitter, the aux thread),
            // the exit backstop is armed from HERE, not from the possibly-blocked main thread.
            if gate_watcher.is_halted() {
                arm_exit_backstop(gate_watcher.clone(), flushed_watcher);
            }
        })
        .expect("spawn stop-path-watcher");

    // 12. D5 Aux Outcome Worker Thread (handles post-send outcome, receipt tracking, outcome fdatasync and Python order_outcome message off submitting thread)
    let (aux_tx, aux_rx) = std::sync::mpsc::sync_channel::<AuxOutcomeJob>(64);
    let gate_aux = gate.clone();
    let running_aux = running.clone();

    // Only the test-mock aux outcome worker performs the post-receipt nonce verification.
    #[cfg(feature = "test-mock")]
    let aux_rpc_client: Option<Arc<dyn rh_submit::reconcile::ReadRpcClient>> = read_rpc_url
        .as_ref()
        .map(|url| Arc::new(rh_submit::reconcile::HttpReadRpcClient::new(url)) as Arc<dyn rh_submit::reconcile::ReadRpcClient>);
    #[cfg(feature = "test-mock")]
    let signer_address_aux = signer_address.clone();
    #[cfg(feature = "test-mock")]
    let clock_aux = clock.clone();

    #[cfg(feature = "test-mock")]
    let mut aux_handle = if cli.test_drop_aux_worker {
        drop(aux_rx);
        None
    } else {
        Some(
            std::thread::Builder::new()
                .name("aux-outcome-worker".to_string())
                .spawn(move || {
                    while let Ok(job) = aux_rx.recv() {
                        if !running_aux.load(Ordering::Relaxed) {
                            break;
                        }
                        if job.outcome_delay.as_nanos() > 0 {
                            std::thread::sleep(job.outcome_delay);
                        }

                        // D5: Presend journal durable outcome fdatasync & Python order_outcome on aux thread!
                        if let Err(e) = gate_aux.report_outcome(
                            &job.order_id,
                            job.outcome_result,
                            job.gas_spent,
                            Some(job.cur_head),
                            Some(job.receipt_status),
                            job.token_deltas,
                        ) {
                            eprintln!(
                                "rh-ctl-harness aux worker report_outcome failed for {}: {:?}",
                                job.order_id, e
                            );
                        }

                        // Post-receipt nonce verification equivalent to live_runner.py:3617 _verify_local_nonce
                        if let Some(ref rpc) = aux_rpc_client {
                            let cur_local_nonce = gate_aux.local_nonce();
                            if let Err(e) = rh_submit::reconcile::verify_local_nonce(
                                &signer_address_aux,
                                cur_local_nonce,
                                &job.order_id,
                                rpc.as_ref(),
                                clock_aux.as_ref(),
                            ) {
                                eprintln!(
                                    "rh-ctl-harness post-receipt nonce mismatch halt for {}: {}",
                                    job.order_id, e
                                );
                                gate_aux.halt(&e);
                            }
                        }

                        // Wait for outcome_ack from Python bridge on aux thread
                        let mut ack_received = false;
                        let ack_timeout = Instant::now();
                        while running_aux.load(Ordering::Relaxed) && ack_timeout.elapsed() < Duration::from_secs(15) {
                            if !gate_aux.is_outcome_ack_pending() {
                                ack_received = true;
                                break;
                            }
                            if gate_aux.is_halted() {
                                break;
                            }
                            std::thread::sleep(Duration::from_millis(5));
                        }

                        if !ack_received && running_aux.load(Ordering::Relaxed) && !gate_aux.is_halted() {
                            eprintln!(
                                "rh-ctl-harness aux worker timeout waiting for outcome_ack on order {}",
                                job.order_id
                            );
                        }
                    }
                })
                .expect("spawn aux-outcome-worker"),
        )
    };

    #[cfg(not(feature = "test-mock"))]
    let mut aux_handle = Some(
        std::thread::Builder::new()
            .name("aux-outcome-worker".to_string())
            .spawn(move || {
                while let Ok(job) = aux_rx.recv() {
                    if !running_aux.load(Ordering::Relaxed) {
                        break;
                    }
                    if job.outcome_delay.as_nanos() > 0 {
                        std::thread::sleep(job.outcome_delay);
                    }

                    // D5: Presend journal durable outcome fdatasync & Python order_outcome on aux thread!
                    if let Err(e) = gate_aux.report_outcome(
                        &job.order_id,
                        job.outcome_result,
                        job.gas_spent,
                        Some(job.cur_head),
                        Some(job.receipt_status),
                        job.token_deltas,
                    ) {
                        eprintln!(
                            "rh-ctl-harness aux worker report_outcome failed for {}: {:?}",
                            job.order_id, e
                        );
                    }

                    // Wait for outcome_ack from Python bridge on aux thread
                    let mut ack_received = false;
                    let ack_timeout = Instant::now();
                    while running_aux.load(Ordering::Relaxed) && ack_timeout.elapsed() < Duration::from_secs(15) {
                        if !gate_aux.is_outcome_ack_pending() {
                            ack_received = true;
                            break;
                        }
                        if gate_aux.is_halted() {
                            break;
                        }
                        std::thread::sleep(Duration::from_millis(5));
                    }

                    if !ack_received && running_aux.load(Ordering::Relaxed) && !gate_aux.is_halted() {
                        eprintln!(
                            "rh-ctl-harness aux worker timeout waiting for outcome_ack on order {}",
                            job.order_id
                        );
                    }
                }
            })
            .expect("spawn aux-outcome-worker"),
    );

    // 13. Main event loop: if synthetic orders provided, execute full pipeline
    if let Some(orders) = synthetic_orders {
        // m4: this thread is the HOT (submitting) thread: arm the debug assertion that forbids the
        // cold-path EventsLogger::log from it.
        rh_ctl::events::set_hot_path_thread(true);
        let order_delay = match cli.rate_per_min {
            Some(rate) if rate > 0 => Duration::from_millis(60_000 / rate),
            _ => Duration::from_millis(20),
        };

        #[allow(unused_mut)]
        for (idx, syn_order) in orders.into_iter().enumerate() {
            let mut order_input = syn_order.input;
            #[allow(unused_variables)]
            let golden_id = syn_order.golden_id;

            if !running.load(Ordering::Relaxed) {
                break;
            }

            // Check if fail-closed halt latch tripped
            if gate.is_halted() {
                eprintln!(
                    "rh-ctl-harness fail-closed halt: gate is halted ({})",
                    gate.halt_reason().unwrap_or_default()
                );
                drain_and_exit(&gate, server.take().unwrap(), Some(aux_tx), aux_handle.take(), 1);
            }

            // Wait for active lease and governor_ok from Python bridge
            while running.load(Ordering::Relaxed)
                && (!gate.is_governor_ok() || gate.current_lease_id().is_empty())
            {
                if gate.is_halted() {
                    eprintln!(
                        "rh-ctl-harness fail-closed halt: gate halted while waiting for lease ({})",
                        gate.halt_reason().unwrap_or_default()
                    );
                    drain_and_exit(&gate, server.take().unwrap(), Some(aux_tx), aux_handle.take(), 1);
                }
                std::thread::sleep(Duration::from_millis(50));
            }

            // Wait until previous order's outcome_ack is received
            while running.load(Ordering::Relaxed) && gate.is_outcome_ack_pending() {
                if gate.is_halted() {
                    eprintln!(
                        "rh-ctl-harness fail-closed halt: gate halted while waiting for outcome_ack ({})",
                        gate.halt_reason().unwrap_or_default()
                    );
                    drain_and_exit(&gate, server.take().unwrap(), Some(aux_tx), aux_handle.take(), 1);
                }
                std::thread::sleep(Duration::from_millis(10));
            }

            if !running.load(Ordering::Relaxed) {
                break;
            }

            // In MockLive mode: follow lease expected nonce and restamp wall time & block clock
            let cur_head = block_clock.head_block();

            #[cfg(feature = "test-mock")]
            if cli.mode == HarnessMode::MockLive {
                let expected_nonce = gate.current_lease_nonce_expected();
                let cur_now = SystemTime::now()
                    .duration_since(UNIX_EPOCH)
                    .unwrap()
                    .as_secs_f64();
                let old_now = order_input.now_unix;
                let old_head = order_input.l2_head_block;
                let old_nonce = order_input.nonce;

                order_input.restamp(cur_now, cur_head, expected_nonce);

                println!(
                    "rh-ctl-harness synthetic order re-stamped: idx={} order_id={} golden_id={} now_unix={:.3} (was {:.3}) head={} (was {}) nonce={} (was {})",
                    idx,
                    order_input.order_id(),
                    golden_id,
                    cur_now,
                    old_now,
                    cur_head,
                    old_head,
                    expected_nonce,
                    old_nonce
                );

                if let Some(ref rpc) = mock_rpc {
                    rpc.update_head_block(cur_head);
                    rpc.update_nonce(expected_nonce);
                    // The mock chain "includes" the previous order instantly; wait (bounded) until the
                    // background nonce poller has observed it, as the real node would be observed
                    // before the next order is released by the bridge. Without this the pre-send nonce
                    // check would (correctly) refuse the order as stale.
                    if let Some(ref p) = _nonce_poller {
                        let snap = p.snapshot();
                        let t_wait = Instant::now();
                        while snap.read().pending_count != expected_nonce
                            && t_wait.elapsed() < Duration::from_secs(1)
                        {
                            std::thread::sleep(Duration::from_millis(5));
                        }
                    }
                }
            } else if order_input.l2_head_block > cur_head {
                block_clock.set_head_block(order_input.l2_head_block);
            }

            #[cfg(not(feature = "test-mock"))]
            if order_input.l2_head_block > cur_head {
                block_clock.set_head_block(order_input.l2_head_block);
            }

            let plan_cfg = match rh_plan::LivePlanConfig::from_json_strict(&order_input.config) {
                Ok(cfg) => Arc::new(cfg),
                Err(err) => {
                    eprintln!("rh-ctl-harness strict plan config rejected: {}", err);
                    continue;
                }
            };
            submitter.set_plan_config(plan_cfg);

            let t_start = Instant::now();

            // Execute submit chain
            let submit_res = submitter.submit_order(&order_input);
            let outcome = match submit_res {
                Ok(out) => out,
                Err(err) => {
                    eprintln!(
                        "rh-ctl-harness order [{}] failed: {:?}",
                        order_input.order_id(),
                        err
                    );
                    if matches!(err, SubmitError::GateCommitError(_)) {
                        // P4d review item 2: a failed commit (journal write) must never fall through
                        // to the next order; the gate already latched halted, make it explicit.
                        gate.halt("JOURNAL_WRITE_FAILED");
                    }
                    if matches!(err, SubmitError::Halted(_)) || gate.is_halted() {
                        eprintln!(
                            "rh-ctl-harness fail-closed halt: submitter or gate halted during submit_order ({})",
                            gate.halt_reason().unwrap_or_default()
                        );
                        drain_and_exit(&gate, server.take().unwrap(), Some(aux_tx), aux_handle.take(), 1);
                    }
                    continue;
                }
            };

            // M5: In refuse/shadow mode, submit_order stops BEFORE commit, releases in_flight,
            // and sends `refused` to the control plane.
            if outcome.refused_by_mode {
                tracing::info!(
                    idx = idx + 1,
                    order_id = %outcome.order_id,
                    "synthetic order safely refused before commit (M5 refuse mode)"
                );
                let elapsed = t_start.elapsed();
                if elapsed < order_delay {
                    std::thread::sleep(order_delay - elapsed);
                }
                continue;
            }

            // In MockLive mode: order was signed, journaled (fdatasync), committed sent,
            // and broadcast over TLS to the in-process loopback mock sequencer.
            let token_deltas = match cli.synthetic_outcome {
                OutcomeResult::Success => vec![TokenDelta::new(
                    "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
                    EXECUTOR_ADDRESS,
                    "100",
                )],
                _ => Vec::new(),
            };

            let receipt_status = match cli.synthetic_outcome {
                OutcomeResult::Success | OutcomeResult::SkippedOnchain => 1u64,
                _ => 0u64,
            };

            let gas_spent = 21_000 * order_input.max_fee_per_gas;
            let outcome_delay = Duration::from_millis(cli.synthetic_outcome_delay_ms);

            #[cfg(feature = "test-mock")]
            let available_at = match cli.synthetic_outcome {
                OutcomeResult::Success | OutcomeResult::Revert | OutcomeResult::SkippedOnchain => {
                    Some(Instant::now() + outcome_delay)
                }
                OutcomeResult::NotIncluded | OutcomeResult::ExpiredUnknown => None,
            };

            #[cfg(feature = "test-mock")]
            if let Some(ref rpc) = mock_rpc
                && matches!(
                    cli.synthetic_outcome,
                    OutcomeResult::Success | OutcomeResult::Revert | OutcomeResult::SkippedOnchain
                )
            {
                // A receipt exists => the mock chain included the tx and consumed the nonce.
                rpc.update_nonce(order_input.nonce + 1);
            }

            #[cfg(feature = "test-mock")]
            if let Some(ref rpc) = mock_rpc {
                rpc.register_receipt(MockReceiptRecord {
                    tx_hash: outcome.tx_hash.clone(),
                    status: receipt_status,
                    gas_used: 21_000,
                    effective_gas_price: order_input.max_fee_per_gas,
                    block_number: cur_head,
                    outcome_result: cli.synthetic_outcome.clone(),
                    token_deltas: token_deltas.clone(),
                    available_at,
                });
            }

            // D5: Submitting thread returns immediately after send!
            // Offload receipt tracking, outcome journal fdatasync and Python order_outcome to aux thread.
            let job = AuxOutcomeJob {
                order_id: outcome.order_id.clone(),
                outcome_result: cli.synthetic_outcome.clone(),
                gas_spent,
                cur_head,
                receipt_status,
                token_deltas,
                outcome_delay,
            };
            if let Err(e) = aux_tx.try_send(job) {
                eprintln!(
                    "rh-ctl-harness fail-closed halt: aux outcome handoff failed: {:?}",
                    e
                );
                gate.halt("AUX_OUTCOME_HANDOFF_FAILED");
                drain_and_exit(&gate, server.take().unwrap(), Some(aux_tx), aux_handle.take(), 1);
            }
            // Rate pacing on submitting thread
            let elapsed = t_start.elapsed();
            if elapsed < order_delay {
                std::thread::sleep(order_delay - elapsed);
            }

            tracing::info!(
                idx = idx + 1,
                order_id = %outcome.order_id,
                tx_hash = %outcome.tx_hash,
                "synthetic order completed through full pipeline"
            );
        }

        if cli.exit_after_orders {
            drop(aux_tx);
            if let Some(h) = aux_handle.take() {
                let _ = h.join();
            }
            if gate.is_halted() {
                eprintln!(
                    "rh-ctl-harness fail-closed halt: gate is halted after synthetic orders ({})",
                    gate.halt_reason().unwrap_or_default()
                );
                drain_and_exit(&gate, server.take().unwrap(), None, None, 1);
            }
            println!("rh-ctl-harness synthetic orders completed: clean exit");
            if let Some(s) = server.take() {
                s.shutdown();
            }
            std::process::exit(0);
        }
    }

    // Keep running server for heartbeats until termination signal or halt
    while running.load(Ordering::Relaxed) {
        if gate.is_halted() {
            eprintln!(
                "rh-ctl-harness fail-closed halt: gate entered halted state ({})",
                gate.halt_reason().unwrap_or_default()
            );
            let exit_code = if gate.halt_reason().as_deref() == Some("SIGTERM") { 143 } else { 1 };
            drain_and_exit(&gate, server.take().unwrap(), Some(aux_tx), aux_handle.take(), exit_code);
        }
        std::thread::sleep(Duration::from_millis(20));
    }

    if gate.is_halted() {
        let exit_code = if gate.halt_reason().as_deref() == Some("SIGTERM") { 143 } else { 1 };
        drain_and_exit(&gate, server.take().unwrap(), Some(aux_tx), aux_handle.take(), exit_code);
    }

    // Never exit(0) from a stop request that did not halt the gate: the bridge must always receive
    // `halted`. (running==false is only ever set after halt(); this guards any future path.)
    if !gate.is_halted() {
        eprintln!("rh-ctl-harness stop requested without halt: halting before exit");
        gate.halt("SHUTDOWN_WITHOUT_HALT");
        drain_and_exit(&gate, server.take().unwrap(), Some(aux_tx), aux_handle.take(), 1);
    }

    println!("rh-ctl-harness shutting down cleanly...");
    if let Some(s) = server.take() {
        s.shutdown();
    }
    std::process::exit(0);
}

mod ctrlc_compat {
    use std::sync::atomic::{AtomicBool, AtomicI32};

    pub fn setup_handler<F>(mut callback: F)
    where
        F: FnMut(libc::c_int) + Send + 'static,
    {
        #[cfg(unix)]
        {
            static TERMINATE: AtomicBool = AtomicBool::new(false);
            static SIGNAL: AtomicI32 = AtomicI32::new(0);
            extern "C" fn handle_sig(sig: libc::c_int) {
                SIGNAL.store(sig, std::sync::atomic::Ordering::SeqCst);
                TERMINATE.store(true, std::sync::atomic::Ordering::SeqCst);
            }
            unsafe {
                libc::signal(libc::SIGINT, handle_sig as *const () as usize);
                libc::signal(libc::SIGTERM, handle_sig as *const () as usize);
            }

            std::thread::spawn(move || {
                while !TERMINATE.load(std::sync::atomic::Ordering::Relaxed) {
                    std::thread::sleep(std::time::Duration::from_millis(20));
                }
                let sig = SIGNAL.load(std::sync::atomic::Ordering::Relaxed);
                callback(sig);
            });
        }
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn signal_handler_halts_before_stopping_loop() {
        let calls = std::sync::Mutex::new(Vec::new());
        super::halt_then_stop(
            || calls.lock().unwrap().push("halt"),
            || calls.lock().unwrap().push("stop"),
        );
        assert_eq!(*calls.lock().unwrap(), ["halt", "stop"]);
    }

    #[test]
    fn main_loop_keeps_halt_fallback_before_nonzero_exit() {
        let source = include_str!("rh_ctl_harness.rs");
        assert!(source.contains("if !gate.is_halted()"), "missing shutdown halt fallback");
        assert!(source.contains("gate.halt(\"SHUTDOWN_WITHOUT_HALT\")"), "missing fallback halt reason");
    }

    use super::*;
    use std::io::{BufRead, BufReader};
    use std::os::unix::net::UnixStream;
    use std::sync::Arc;
    use std::time::Duration;

    use std::os::unix::fs::PermissionsExt;

    #[test]
    fn test_m4_harness_level_flush_halted_before_exit() {
        let temp_dir = tempfile::tempdir().unwrap();
        let _ = std::fs::set_permissions(temp_dir.path(), std::fs::Permissions::from_mode(0o700));
        let sock_path = temp_dir.path().join("m4_harness_flush.sock");
        let server_config = ServerConfig {
            socket_path: sock_path.clone(),
            instance_id: "test-m4".to_string(),
            version: "0.3".to_string(),
            mode: "mock-live".to_string(),
            address: "0x1111111111111111111111111111111111111111".to_string(),
            executor: "0x2222222222222222222222222222222222222222".to_string(),
            armed: true,
            trace_path: None,
        };
        let clock = Arc::new(rh_ctl::clock::MockClock::new(1_700_000_000_000));
        let state_file = temp_dir.path().join("submitter_state.json");
        let gate = Arc::new(rh_ctl::Gate::new(
            clock.clone(),
            rh_ctl::GateConfig {
                mode: "mock-live".to_string(),
                armed: true,
                cli_confirmed: true,
                max_quote_lag_blocks: 100,
                max_head_age_ms: 300,
                initial_nonce: 0,
                executor: "0x2222222222222222222222222222222222222222".to_string(),
                require_nonce_snapshot: false,
                nonce_ahead_grace_ns: 500_000_000,
                poller_stale_bound_ns: 2_000_000_000,
                poller_continuous_stale_halt_ns: 10_000_000_000,
            },
            rh_ctl::flock::StateFlock::acquire(&state_file),
            rh_ctl::KillFileChecker::new(temp_dir.path().join("LIVE_STOP")),
            Arc::new(rh_ctl::journal::PresendJournal::open(&temp_dir.path().join("j.bin")).unwrap()),
            Arc::new(rh_ctl::events::EventsLogger::open(&temp_dir.path().join("e.jsonl")).unwrap()),
            Arc::new(rh_ctl::tracker::OutcomeTracker::new()),
        ));

        let server = ControlPlaneServer::start(server_config, gate.clone(), clock.clone()).unwrap();
        let stream = UnixStream::connect(&sock_path).unwrap();
        let mut reader = BufReader::new(stream);
        let mut hello = String::new();
        reader.read_line(&mut hello).unwrap();
        assert!(hello.contains("hello"));

        // Gate halts
        gate.halt("harness fail-closed halt test");

        // Harness-level flush must flush halted before shutdown
        let flushed = flush_halted_and_shutdown(server, Duration::from_millis(500));
        assert!(flushed, "flush_halted_and_shutdown must flush halted message before shutdown (m4)");

        let mut halted = String::new();
        reader.read_line(&mut halted).unwrap();
        assert!(halted.contains("halted"));
        assert!(halted.contains("harness fail-closed halt test"));
    }
}
