use chrono::Utc;
use clap::Parser;
use crossbeam_channel::bounded;
use rh_hotpath::cli::{load_and_validate_addresses, Cli, Commands, IngestArgs};
use rh_hotpath::clock::mono_ns;
use rh_hotpath::feed::{run_feed_ingest, FeedIngestConfig};
use rh_hotpath::node::{run_node_ingest, NodeIngestConfig};
use rh_hotpath::stats::{CorePinInfo, CoresPinnedReport, LiveCounters, StatsCollector};
use rh_hotpath::writer::{init_out_dir, open_file_0600, run_writer};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

#[global_allocator]
static GLOBAL: mimalloc::MiMalloc = mimalloc::MiMalloc;

fn main() -> anyhow::Result<()> {
    let cli = Cli::parse();

    match cli.command {
        Commands::Ingest(args) => run_ingest(args),
    }
}

fn run_ingest(args: IngestArgs) -> anyhow::Result<()> {
    // Safety check 3: never write outside --out; 0700 dir, 0600 files; refuse if non-empty
    init_out_dir(&args.out)?;

    let addresses = if let Some(ref addr_path) = args.addresses_file {
        load_and_validate_addresses(addr_path)?
    } else {
        Vec::new()
    };

    let stop_flag = Arc::new(AtomicBool::new(false));
    let counters = LiveCounters::default();
    let stats = Arc::new(Mutex::new(StatsCollector::new()));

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
        std::thread::Builder::new()
            .name("writer".to_string())
            .spawn(move || run_writer(&out_dir, writer_core, rx, stop_flag, stats))?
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
        };
        std::thread::Builder::new()
            .name("feed_ingest".to_string())
            .spawn(move || run_feed_ingest(config))?
    };

    // Main loop for duration and periodic stats
    let total_duration_ns = (args.minutes * 60.0 * 1_000_000_000.0) as u64;
    let stats_interval = Duration::from_secs(args.stats_every_s.max(1));

    while !stop_flag.load(Ordering::Relaxed) {
        let elapsed_ns = mono_ns().saturating_sub(start_mono);
        if elapsed_ns >= total_duration_ns {
            eprintln!("[rh-hotpath] Target duration reached ({:.1} min)", args.minutes);
            stop_flag.store(true, Ordering::Relaxed);
            break;
        }

        std::thread::sleep(stats_interval);

        let elapsed_s = mono_ns().saturating_sub(start_mono) as f64 / 1_000_000_000.0;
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
    }

    // Stop and join
    stop_flag.store(true, Ordering::Relaxed);
    let _ = node_handle.join();
    let _ = feed_handle.join();

    // Drop main thread's sender so writer can drain and terminate
    drop(tx);
    let _ = writer_handle.join();

    let end_utc = Utc::now().to_rfc3339();
    let duration_s = mono_ns().saturating_sub(start_mono) as f64 / 1_000_000_000.0;

    let cores_pinned = CoresPinnedReport {
        node: CorePinInfo {
            requested: args.node_core,
            applied: None, // On Linux it would be args.node_core if successful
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
