use chrono::Utc;
use clap::Parser;
use crossbeam_channel::bounded;
use rh_hotpath::cli::{load_and_validate_addresses, Cli, Commands, IngestArgs};
use rh_hotpath::clock::mono_ns;
use rh_hotpath::feed::{run_feed_ingest, FeedIngestConfig};
use rh_hotpath::health::HealthTracker;
use rh_hotpath::node::{run_node_ingest, NodeIngestConfig};
use rh_hotpath::stats::{CorePinInfo, CoresPinnedReport, LiveCounters, StatsCollector};
use rh_hotpath::writer::{init_out_dir, open_file_0600, run_writer, write_fatal_marker};
use std::io::Write;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, RwLock};
use std::time::{Duration, Instant};

#[global_allocator]
static GLOBAL: mimalloc::MiMalloc = mimalloc::MiMalloc;

static OUT_DIR_FOR_PANIC: RwLock<Option<PathBuf>> = RwLock::new(None);

fn install_panic_hook() {
    std::panic::set_hook(Box::new(move |info| {
        let msg = match info.payload().downcast_ref::<&str>() {
            Some(s) => (*s).to_string(),
            None => match info.payload().downcast_ref::<String>() {
                Some(s) => s.clone(),
                None => "Box<dyn Any>".to_string(),
            },
        };
        let location = info
            .location()
            .map(|l| format!("{}:{}:{}", l.file(), l.line(), l.column()))
            .unwrap_or_else(|| "unknown location".to_string());
        let panic_str = format!("PANIC at {}: {}", location, msg);
        eprintln!("[rh-hotpath FATAL] {}", panic_str);

        if let Ok(guard) = OUT_DIR_FOR_PANIC.read() {
            if let Some(ref out_dir) = *guard {
                let _ = write_fatal_marker(out_dir, &panic_str);
            }
        }

        let _ = std::io::stdout().flush();
        let _ = std::io::stderr().flush();

        std::process::exit(70);
    }));
}

fn main() -> anyhow::Result<()> {
    // DEFECT 1: Call rustls ring install_default exactly once at process start
    if let Err(e) = rustls::crypto::ring::default_provider().install_default() {
        eprintln!("[rh-hotpath] Notice: rustls ring provider already installed: {:?}", e);
    }

    // DEFECT 2: Install panic hook for fail-fast behavior
    install_panic_hook();

    let cli = Cli::parse();

    match cli.command {
        Commands::Ingest(args) => run_ingest(args),
    }
}

fn run_ingest(args: IngestArgs) -> anyhow::Result<()> {
    // Safety check 3: never write outside --out; 0700 dir, 0600 files; refuse if non-empty
    init_out_dir(&args.out)?;

    if let Ok(mut guard) = OUT_DIR_FOR_PANIC.write() {
        *guard = Some(args.out.clone());
    }

    let addresses = if let Some(ref addr_path) = args.addresses_file {
        load_and_validate_addresses(addr_path)?
    } else {
        Vec::new()
    };

    let stop_flag = Arc::new(AtomicBool::new(false));
    let counters = LiveCounters::default();
    let stats = Arc::new(Mutex::new(StatsCollector::new()));
    let health = HealthTracker::new();

    // Channel: bounded capacity 65536
    let (tx, rx) = bounded(65536);

    let start_utc = Utc::now().to_rfc3339();
    let start_mono = mono_ns();

    // Register Ctrl-C handler
    {
        let stop_flag_clone = stop_flag.clone();
        let _ = ctrlc::set_handler(move || {
            eprintln!("\n[rh-hotpath] Received interrupt signal, shutting down gracefully...");
            stop_flag_clone.store(true, Ordering::Relaxed);
        });
    }

    // Spawn writer thread
    let writer_handle = {
        let out_dir = args.out.clone();
        let writer_core = args.writer_core;
        let rx = rx;
        let stop_flag = stop_flag.clone();
        let stats = stats.clone();
        let health_writer = Some(health.clone());
        std::thread::Builder::new()
            .name("writer".to_string())
            .spawn(move || run_writer(&out_dir, writer_core, rx, stop_flag, stats, health_writer))?
    };

    // Spawn node ingest thread
    let node_handle = {
        let config = NodeIngestConfig {
            node_ws: args.node_ws.clone(),
            addresses,
            node_core: args.node_core,
            tx: tx.clone(),
            stop_flag: stop_flag.clone(),
            counters: counters.clone(),
            health: Some(health.clone()),
            full_logs: args.full_logs,
        };
        std::thread::Builder::new()
            .name("node_ingest".to_string())
            .spawn(move || run_node_ingest(config))?
    };

    // Spawn feed ingest thread
    let feed_handle = {
        let config = FeedIngestConfig {
            feed_url: args.feed_url.clone(),
            feed_core: args.feed_core,
            tx: tx.clone(),
            stop_flag: stop_flag.clone(),
            counters: counters.clone(),
            health: Some(health.clone()),
            extra_root_certs: Vec::new(),
        };
        std::thread::Builder::new()
            .name("feed_ingest".to_string())
            .spawn(move || run_feed_ingest(config))?
    };

    if args.test_panic_worker {
        std::thread::Builder::new()
            .name("worker_panic_test".to_string())
            .spawn(|| {
                panic!("simulated worker panic for fail-fast test");
            })?;
    }

    // Main loop for duration, health monitoring, watchdogs, and periodic stats
    let total_duration_ns = (args.minutes * 60.0 * 1_000_000_000.0) as u64;
    let stats_interval = Duration::from_secs(args.stats_every_s.max(1));
    let tick_interval = Duration::from_millis(100);
    let mut last_stats_instant = Instant::now();

    while !stop_flag.load(Ordering::Relaxed) {
        std::thread::sleep(tick_interval);

        let is_stopping = stop_flag.load(Ordering::Relaxed);
        if let Err(health_err) = health.is_healthy(is_stopping) {
            eprintln!("[rh-hotpath FATAL] Worker health check failed: {}", health_err);
            let _ = write_fatal_marker(&args.out, &health_err);
            stop_flag.store(true, Ordering::Relaxed);
            let _ = std::io::stdout().flush();
            let _ = std::io::stderr().flush();
            std::process::exit(70);
        }

        let elapsed_ns = mono_ns().saturating_sub(start_mono);
        let elapsed_s = elapsed_ns as f64 / 1_000_000_000.0;

        // Startup watchdog: node subscription ack timeout
        if args.node_ack_timeout_s > 0
            && elapsed_s >= args.node_ack_timeout_s as f64
            && !counters.node_sub_acked.load(Ordering::Relaxed)
        {
            let watchdog_err = format!(
                "Startup watchdog timeout: node subscription ack not received within {}s",
                args.node_ack_timeout_s
            );
            eprintln!("[rh-hotpath FATAL] {}", watchdog_err);
            let _ = write_fatal_marker(&args.out, &watchdog_err);
            stop_flag.store(true, Ordering::Relaxed);
            let _ = std::io::stdout().flush();
            let _ = std::io::stderr().flush();
            std::process::exit(70);
        }

        // Startup watchdog: feed first message timeout
        if args.feed_first_msg_timeout_s > 0
            && elapsed_s >= args.feed_first_msg_timeout_s as f64
            && counters.feed_msgs.load(Ordering::Relaxed) == 0
        {
            let watchdog_err = format!(
                "Startup watchdog timeout: no feed message received within {}s",
                args.feed_first_msg_timeout_s
            );
            eprintln!("[rh-hotpath FATAL] {}", watchdog_err);
            let _ = write_fatal_marker(&args.out, &watchdog_err);
            stop_flag.store(true, Ordering::Relaxed);
            let _ = std::io::stdout().flush();
            let _ = std::io::stderr().flush();
            std::process::exit(70);
        }

        if elapsed_ns >= total_duration_ns {
            eprintln!("[rh-hotpath] Target duration reached ({:.1} min)", args.minutes);
            stop_flag.store(true, Ordering::Relaxed);
            break;
        }

        if last_stats_instant.elapsed() >= stats_interval {
            last_stats_instant = Instant::now();
            let n_logs = counters.node_logs.load(Ordering::Relaxed);
            let f_msgs = counters.feed_msgs.load(Ordering::Relaxed);
            let f_other = counters.feed_other.load(Ordering::Relaxed);
            let drops = counters.dropped.load(Ordering::Relaxed);
            let n_rec = counters.reconnects_node.load(Ordering::Relaxed);
            let f_rec = counters.reconnects_feed.load(Ordering::Relaxed);
            let n_err = counters.parse_errors_node.load(Ordering::Relaxed);
            let f_err = counters.parse_errors_feed.load(Ordering::Relaxed);

            let join_n = {
                let st = stats.lock().unwrap();
                st.node_first_log
                    .keys()
                    .filter(|k| st.feed_arrivals.contains_key(k))
                    .count()
            };

            println!(
                "[stats +{:.1}s] node_logs={} feed_msgs={} feed_other={} drop={} recn(node={},feed={}) err(node={},feed={}) join_n={}",
                elapsed_s, n_logs, f_msgs, f_other, drops, n_rec, f_rec, n_err, f_err, join_n
            );
            let _ = std::io::stdout().flush();
        }
    }

    // Stop and join
    stop_flag.store(true, Ordering::Relaxed);
    let node_res = node_handle.join();
    let feed_res = feed_handle.join();

    // Drop main thread's sender so writer can drain and terminate
    drop(tx);
    let writer_res = writer_handle.join();

    if node_res.is_err() || feed_res.is_err() || writer_res.is_err() {
        let err_msg = "One or more worker threads panicked during execution".to_string();
        eprintln!("[rh-hotpath FATAL] {}", err_msg);
        let _ = write_fatal_marker(&args.out, &err_msg);
        std::process::exit(70);
    }

    if let Ok(Err(writer_err)) = writer_res {
        let err_msg = format!("Writer thread failed: {}", writer_err);
        eprintln!("[rh-hotpath FATAL] {}", err_msg);
        let _ = write_fatal_marker(&args.out, &err_msg);
        std::process::exit(70);
    }

    if let Err(health_err) = health.is_healthy(true) {
        eprintln!("[rh-hotpath FATAL] Final health check failed: {}", health_err);
        let _ = write_fatal_marker(&args.out, &health_err);
        std::process::exit(70);
    }

    let end_utc = Utc::now().to_rfc3339();
    let duration_s = mono_ns().saturating_sub(start_mono) as f64 / 1_000_000_000.0;

    let cores_pinned = CoresPinnedReport {
        node: CorePinInfo {
            requested: args.node_core,
            applied: None,
        },
        feed: CorePinInfo {
            requested: args.feed_core,
            applied: None,
        },
        writer: CorePinInfo {
            requested: args.writer_core,
            applied: None,
        },
    };

    let summary = stats.lock().unwrap().build_summary(
        &counters,
        start_utc,
        end_utc,
        duration_s,
        cores_pinned,
    );

    let summary_path = args.out.join("summary.json");
    let summary_file = open_file_0600(&summary_path)?;
    serde_json::to_writer_pretty(summary_file, &summary)?;

    eprintln!(
        "[rh-hotpath] Completed. Events written to {:?}, summary written to {:?}",
        args.out.join("events.jsonl"),
        summary_path
    );

    Ok(())
}

