//! rh-ctl-harness: Joint test harness tool for control plane v0.3 integration with Python bridge.
//!
//! SAFETY GUARANTEES:
//! 1. NEVER broadcasts transactions to the real sequencer (Live mode is compile-time absent).
//! 2. Only supports `--mode shadow` or `--mode refuse`.
//! 3. Only signs using the offline TEST ONLY golden key derived from fixed deterministic seed.
//! 4. Strictly refuses to start if any path or argument for a real key file is provided.
//! 5. Logs every inbound and outbound protocol message as JSONL to `<state-dir>/ctl_trace.jsonl` (0600).
//! 6. Exits non-zero on any fail-closed halt condition.

use rh_ctl::clock::{MockBlockClock, SystemClock};
use rh_ctl::events::EventsLogger;
use rh_ctl::flock::StateFlock;
use rh_ctl::gate::{Gate, GateConfig};
use rh_ctl::journal::PresendJournal;
use rh_ctl::kill_file::KillFileChecker;
use rh_ctl::server::{verify_parent_dir, ControlPlaneServer, ServerConfig};
use rh_ctl::tracker::OutcomeTracker;
use rh_ctl::types::{OutcomeResult, TokenDelta};
use rh_signer::key::load_key_file;
use rh_signer::signer::ExecutorSigner;
use rh_submit::{SubmitInput, SubmitMode, Submitter};
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::fs::File;
use std::io::{BufRead, BufReader, Write};
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

const TEST_SEED: &[u8] = b"p2_golden_deterministic_test_seed_15dbb6e_offline_only";
const EXECUTOR_ADDRESS: &str = "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HarnessMode {
    Shadow,
    Refuse,
}

impl HarnessMode {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Shadow => "shadow",
            Self::Refuse => "refuse",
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
    rate_per_min: Option<u64>,
    exit_after_orders: bool,
}

fn print_usage_and_exit(code: i32) -> ! {
    eprintln!(
        "Usage: rh-ctl-harness [OPTIONS]\n\
         \n\
         Required options:\n\
           --ctl-sock PATH            Path to control plane UDS socket (parent dir must be 0700)\n\
           --state-dir DIR            State directory for journal, flock, events, trace\n\
           --mode shadow|refuse       Operational mode (live mode is compile-time absent)\n\
         \n\
         Optional options:\n\
           --kill-file PATH           Path to kill file (default: <state-dir>/LIVE_STOP)\n\
           --max-quote-lag-blocks N   Max acceptable block lag for quote blocks (default: 100)\n\
           --synthetic-orders FILE    Optional jsonl file of golden orders to submit\n\
           --synthetic-outcome TYPE   Synthetic outcome: success|revert|not_included|expired (default: success)\n\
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
    let mut rate_per_min = None;
    let mut exit_after_orders = false;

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
                    "live" => {
                        return Err(
                            "mode 'live' is invalid: rh-ctl-harness contains no live mode code path (compile-time absent)"
                                .to_string(),
                        );
                    }
                    other => {
                        return Err(format!(
                            "invalid mode '{}': must be 'shadow' or 'refuse'",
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
        rate_per_min,
        exit_after_orders,
    })
}

fn derive_test_key_bytes() -> [u8; 32] {
    let mut hasher = Sha256::new();
    hasher.update(TEST_SEED);
    hasher.finalize().into()
}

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
        load_key_file(&key_file).map_err(|e| format!("load test key file: {}", e))?;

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
    ];

    ExecutorSigner::new(
        redacted_key,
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

fn load_synthetic_orders(file_path: &Path) -> Result<Vec<SubmitInput>, String> {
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
        let input = SubmitInput::from_json(inputs_val)
            .map_err(|e| format!("parse SubmitInput on line {}: {}", line_no + 1, e))?;
        orders.push(input);
    }

    Ok(orders)
}

fn main() {
    let _ = rustls::crypto::ring::default_provider().install_default();

    let cli = match parse_cli() {
        Ok(c) => c,
        Err(err) => {
            eprintln!("rh-ctl-harness error: {}", err);
            std::process::exit(1);
        }
    };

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

    let journal = match PresendJournal::open(&journal_path) {
        Ok(j) => Arc::new(j),
        Err(e) => {
            eprintln!("rh-ctl-harness fatal: open presend journal failed: {}", e);
            std::process::exit(1);
        }
    };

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

    let initial_nonce = synthetic_orders
        .as_ref()
        .and_then(|o| o.first().map(|first| first.nonce))
        .unwrap_or(0);

    let initial_head = synthetic_orders
        .as_ref()
        .and_then(|o| o.first().map(|first| first.l2_head_block))
        .unwrap_or(100);
    let block_clock = Arc::new(MockBlockClock::new(initial_head));

    // 6. Build Gate
    let gate_config = GateConfig {
        mode: cli.mode.as_str().to_string(),
        armed: false, // Refuse mode does not arm live execution
        cli_confirmed: false,
        max_quote_lag_blocks: cli.max_quote_lag_blocks,
        initial_nonce,
        executor: EXECUTOR_ADDRESS.to_string(),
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

    // 7. Derive test-only golden signer
    let signer = match create_test_golden_signer() {
        Ok(s) => Arc::new(s),
        Err(e) => {
            eprintln!("rh-ctl-harness fatal: create test signer failed: {}", e);
            std::process::exit(1);
        }
    };

    // 8. In Refuse/Shadow mode, no Sender is created (Safety H2: never connects to real sequencer)
    let sender: Option<rh_sender::Sender> = None;

    // 9. Build Submitter in Refuse mode (compile-time guaranteed no live broadcast)
    let mut submitter = match Submitter::new(
        gate.clone(),
        signer,
        sender,
        block_clock.clone(),
        None,
        false,
        SubmitMode::Refuse,
    ) {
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
        address: "0x1234567890abcdef1234567890abcdef12345678".to_string(),
        executor: EXECUTOR_ADDRESS.to_string(),
        armed: false,
        trace_path: Some(trace_path.clone()),
    };

    let server = match ControlPlaneServer::start(server_config, gate.clone(), clock.clone()) {
        Ok(srv) => srv,
        Err(e) => {
            eprintln!("rh-ctl-harness fatal: start ControlPlaneServer failed: {}", e);
            std::process::exit(1);
        }
    };

    // 11. Print required startup line
    let pid = std::process::id();
    println!(
        "rh-ctl-harness started: sock={} mode={} pid={}",
        cli.ctl_sock.display(),
        cli.mode.as_str(),
        pid
    );
    let _ = std::io::stdout().flush();

    // Setup termination signal handler
    let running = Arc::new(AtomicBool::new(true));
    let r_clone = running.clone();
    ctrlc_compat::setup_handler(move || {
        r_clone.store(false, Ordering::SeqCst);
    });

    // 12. Main event loop: if synthetic orders provided, execute full pipeline
    if let Some(orders) = synthetic_orders {
        let order_delay = match cli.rate_per_min {
            Some(rate) if rate > 0 => Duration::from_millis(60_000 / rate),
            _ => Duration::from_millis(20),
        };

        for (idx, order_input) in orders.into_iter().enumerate() {
            if !running.load(Ordering::Relaxed) {
                break;
            }

            // Check if fail-closed halt latch tripped
            if gate.is_halted() {
                eprintln!("rh-ctl-harness fail-closed halt: gate is halted");
                server.shutdown();
                std::process::exit(1);
            }

            // Wait for active lease and governor_ok from Python bridge
            while running.load(Ordering::Relaxed)
                && (!gate.is_governor_ok() || gate.current_lease_id().is_empty())
            {
                if gate.is_halted() {
                    eprintln!("rh-ctl-harness fail-closed halt: gate halted while waiting for lease");
                    server.shutdown();
                    std::process::exit(1);
                }
                std::thread::sleep(Duration::from_millis(50));
            }

            // Wait until previous order's outcome_ack is received
            while running.load(Ordering::Relaxed) && gate.is_outcome_ack_pending() {
                if gate.is_halted() {
                    eprintln!("rh-ctl-harness fail-closed halt: gate halted while waiting for outcome_ack");
                    server.shutdown();
                    std::process::exit(1);
                }
                std::thread::sleep(Duration::from_millis(10));
            }

            if !running.load(Ordering::Relaxed) {
                break;
            }

            if order_input.l2_head_block > block_clock.head_block() {
                block_clock.set_head_block(order_input.l2_head_block);
            }

            let t_start = Instant::now();

            // Execute full pipeline: plan -> gate (cross-check M2) -> refuse_order (M5 refuse mode)
            let submit_res = submitter.submit_order(&order_input);
            let outcome = match submit_res {
                Ok(out) => out,
                Err(err) => {
                    eprintln!(
                        "rh-ctl-harness order [{}] failed: {:?}",
                        order_input.order_id(),
                        err
                    );
                    if gate.is_halted() {
                        eprintln!(
                            "rh-ctl-harness fail-closed halt: gate tripped during submit_order"
                        );
                        server.shutdown();
                        std::process::exit(1);
                    }
                    continue;
                }
            };

            // M5: In refuse/shadow mode, submit_order stops BEFORE commit, releases in_flight,
            // and sends `refused` to the control plane. It does NOT commit, debit lease, increment nonce,
            // or wait for outcome_ack.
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

            // Synthetic outcome generation after configurable delay
            std::thread::sleep(Duration::from_millis(50));

            let token_deltas = vec![TokenDelta::new(
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
                EXECUTOR_ADDRESS,
                "100",
            )];

            let gas_spent = 21_000 * order_input.max_fee_per_gas;
            if let Err(e) = submitter.report_outcome(
                &outcome.order_id,
                cli.synthetic_outcome.clone(),
                gas_spent,
                Some(order_input.l2_head_block),
                Some(1),
                token_deltas,
            ) {
                eprintln!(
                    "rh-ctl-harness report_outcome failed for {}: {:?}",
                    outcome.order_id, e
                );
            }

            // Wait for outcome_ack from Python bridge
            let mut ack_received = false;
            let ack_timeout = Instant::now();
            while running.load(Ordering::Relaxed) && ack_timeout.elapsed() < Duration::from_secs(15) {
                if !gate.is_outcome_ack_pending() {
                    ack_received = true;
                    break;
                }
                if gate.is_halted() {
                    eprintln!("rh-ctl-harness fail-closed halt: gate halted while waiting for outcome_ack");
                    server.shutdown();
                    std::process::exit(1);
                }
                std::thread::sleep(Duration::from_millis(10));
            }

            if !ack_received && running.load(Ordering::Relaxed) {
                eprintln!(
                    "rh-ctl-harness timeout waiting for outcome_ack on order {}",
                    outcome.order_id
                );
            }

            // Rate pacing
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
            println!("rh-ctl-harness synthetic orders completed: clean exit");
            server.shutdown();
            std::process::exit(0);
        }
    }

    // Keep running server for heartbeats until termination signal or halt
    while running.load(Ordering::Relaxed) {
        if gate.is_halted() {
            eprintln!("rh-ctl-harness fail-closed halt: gate entered halted state");
            server.shutdown();
            std::process::exit(1);
        }
        std::thread::sleep(Duration::from_millis(100));
    }

    println!("rh-ctl-harness shutting down cleanly...");
    server.shutdown();
    std::process::exit(0);
}

mod ctrlc_compat {
    use std::sync::atomic::AtomicBool;

    pub fn setup_handler<F>(mut callback: F)
    where
        F: FnMut() + Send + 'static,
    {
        // On Unix, catch SIGINT and SIGTERM via simple libc signal handler or thread
        #[cfg(unix)]
        {
            static TERMINATE: AtomicBool = AtomicBool::new(false);
            extern "C" fn handle_sig(_sig: libc::c_int) {
                TERMINATE.store(true, std::sync::atomic::Ordering::SeqCst);
            }
            unsafe {
                libc::signal(libc::SIGINT, handle_sig as *const () as usize);
                libc::signal(libc::SIGTERM, handle_sig as *const () as usize);
            }

            std::thread::spawn(move || {
                while !TERMINATE.load(std::sync::atomic::Ordering::Relaxed) {
                    std::thread::sleep(std::time::Duration::from_millis(100));
                }
                callback();
            });
        }
    }
}
