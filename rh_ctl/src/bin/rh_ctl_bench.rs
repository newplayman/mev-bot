use rh_ctl::clock::SystemClock;
use rh_ctl::Clock;
use rh_ctl::events::EventsLogger;
use rh_ctl::flock::StateFlock;
use rh_ctl::gate::{CheckOrder, Gate, GateConfig};
use rh_ctl::journal::PresendJournal;
use rh_ctl::kill_file::KillFileChecker;
use rh_ctl::tracker::OutcomeTracker;
use rh_ctl::types::GrantLease;
use std::sync::Arc;
use std::time::Instant;

fn main() {
    rh_ctl::build_info::handle_build_info_flag(
        "rh_ctl_bench",
        env!("CARGO_PKG_VERSION"),
        env!("RH_BUILD_PROFILE"),
        env!("RH_BUILD_OPT_LEVEL"),
        rh_ctl::build_info::TEST_BYPASSES_COMPILED,
        &[
            #[cfg(feature = "test-helpers")]
            "test-helpers",
            #[cfg(feature = "live")]
            "live",
        ],
    );
    let temp_dir = tempfile::tempdir().expect("failed to create temp dir");
    use std::os::unix::fs::PermissionsExt;
    let _ = std::fs::set_permissions(temp_dir.path(), std::fs::Permissions::from_mode(0o700));
    let state_file = temp_dir.path().join("live_state.json");
    let kill_file = temp_dir.path().join("LIVE_STOP");
    let journal_path = temp_dir.path().join("presend_intent.bin");
    let events_path = temp_dir.path().join("events.jsonl");

    let clock = Arc::new(SystemClock::new());
    let state_flock = StateFlock::acquire(&state_file);
    assert!(state_flock.is_held(), "flock must be held");

    let kill_checker = KillFileChecker::new(kill_file.clone());
    let journal = Arc::new(PresendJournal::open(&journal_path).expect("open journal"));
    let events = Arc::new(EventsLogger::open(&events_path).expect("open events"));
    let tracker = Arc::new(OutcomeTracker::new());

    let config = GateConfig {
        mode: "live".to_string(),
        armed: true,
        cli_confirmed: true,
        max_quote_lag_blocks: 2,
        max_head_age_ms: 300,
        initial_nonce: 100,
        executor: String::new(),
        require_nonce_snapshot: true,
        nonce_ahead_grace_ns: 0,
        poller_stale_bound_ns: 0,
        poller_continuous_stale_halt_ns: 0,
    };

    let gate = Gate::new(
        clock.clone(),
        config,
        state_flock,
        kill_checker,
        journal,
        events,
        tracker,
    );
    let snapshot = Arc::new(rh_ctl::nonce::AtomicNonceSnapshot::new(
        100,
        0,
        clock.monotonic_now_ns(),
    ));
    gate.set_nonce_snapshot(snapshot);

    // Grant a lease with high quota for benchmark
    let grant = GrantLease {
        seq: 1,
        ts_ms: 1000,
        lease_id: "bench-lease".to_string(),
        max_orders: 3,
        max_spend_wei: 10_000_000_000_000_000, // <= ABSOLUTE_MAX_SPEND_WEI (1e16)
        max_gas_wei_per_order: 10_000_000_000_000_000,
        ttl_s: 3600,
        nonce_expected: 100,
    };
    gate.grant_lease(&grant).expect("grant lease failed");

    // Provide initial heartbeat
    let hb = rh_ctl::types::Heartbeat {
        seq: 2,
        ts_ms: 1000,
        governor_ok: true,
        daily_remaining_wei: 100_000_000_000_000_000,
        lease_id: Some("bench-lease".to_string()),
        lease_ttl_refreshed: false,
    };
    gate.process_heartbeat(&hb);

    let order = CheckOrder {
        order_id: "bench-order".to_string(),
        quote_block: 5000,
        head_block: 5000,
        now_unix: (std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_millis() as f64) / 1000.0,
        nonce: 100,
        worst_case_wei: 1_000_000_000,
    };

    // Warm-up: 5,000 iterations
    for _ in 0..5_000 {
        if let Ok(permit) = gate.check_and_reserve(&order) {
            drop(permit);
        }
    }

    // Benchmark run: N = 50,000 iterations
    const N: usize = 50_000;
    let mut latencies_ns = Vec::with_capacity(N);

    for _ in 0..N {
        let t0 = Instant::now();
        let res = gate.check_and_reserve(&order);
        let elapsed = t0.elapsed().as_nanos() as u64;
        latencies_ns.push(elapsed);

        if let Ok(permit) = res {
            drop(permit);
        }
    }

    // Standalone synchronous stat() benchmark: N_STAT = 20,000
    const N_STAT: usize = 20_000;
    let mut stat_latencies_ns = Vec::with_capacity(N_STAT);
    let standalone_kill = KillFileChecker::new(kill_file);
    for _ in 0..N_STAT {
        let (_, dur) = standalone_kill.check_present();
        stat_latencies_ns.push(dur);
    }

    // Process statistics
    latencies_ns.sort_unstable();
    stat_latencies_ns.sort_unstable();

    let n = latencies_ns.len();
    let n_stat = stat_latencies_ns.len();

    let gate_p50 = latencies_ns[n * 50 / 100];
    let gate_p90 = latencies_ns[n * 90 / 100];
    let gate_p99 = latencies_ns[n * 99 / 100];
    let gate_p999 = latencies_ns[n * 999 / 1000];
    let gate_min = latencies_ns[0];
    let gate_max = latencies_ns[n - 1];

    let stat_p50 = stat_latencies_ns[n_stat * 50 / 100];
    let stat_p90 = stat_latencies_ns[n_stat * 90 / 100];
    let stat_p99 = stat_latencies_ns[n_stat * 99 / 100];

    println!("============================================================");
    println!("rh_ctl Gate Hot-Path Latency Micro-Benchmark");
    println!("============================================================");
    println!("Iteration count (gate): n = {}", n);
    println!("  min:   {} ns", gate_min);
    println!("  p50:   {} ns", gate_p50);
    println!("  p90:   {} ns", gate_p90);
    println!("  p99:   {} ns", gate_p99);
    println!("  p99.9: {} ns", gate_p999);
    println!("  max:   {} ns", gate_max);
    println!("------------------------------------------------------------");
    println!("Synchronous stat() cost (LIVE_STOP): n = {}", n_stat);
    println!("  p50:   {} ns", stat_p50);
    println!("  p90:   {} ns", stat_p90);
    println!("  p99:   {} ns", stat_p99);
    println!("------------------------------------------------------------");

    // Dynamic anti-fabrication evaluation
    let target_p50_ns: u64 = 2_000;
    let is_degenerate = n < 30;
    let passed = !is_degenerate && (gate_p50 <= target_p50_ns);

    let status_str = if is_degenerate {
        "DEGENERATE (sample size n < 30)"
    } else if passed {
        "PASS"
    } else {
        "FAIL"
    };

    let diff_ns = target_p50_ns.abs_diff(gate_p50);

    let relation_str = if gate_p50 <= target_p50_ns {
        format!("p50 {} ns <= target {} ns (margin {} ns)", gate_p50, target_p50_ns, diff_ns)
    } else {
        format!("p50 {} ns > target {} ns (excess {} ns)", gate_p50, target_p50_ns, diff_ns)
    };

    println!("CRITERION: gate.check_and_reserve p50 <= 2000 ns");
    println!("RESULT: {} -> {}", status_str, relation_str);
    println!("============================================================");
}
