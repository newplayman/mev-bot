use rh_ctl::clock::SystemClock;
use rh_ctl::events::{DiagEvent, EventsLogger, FundsEvent};
use rh_ctl::flock::StateFlock;
use rh_ctl::gate::{Gate, GateConfig};
use rh_ctl::journal::{JournalOptions, PresendJournal};
use rh_ctl::kill_file::KillFileChecker;
use rh_ctl::tracker::OutcomeTracker;
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::os::unix::fs::PermissionsExt;
use std::path::PathBuf;
use std::sync::Arc;

struct SecureTestDir {
    _dir: tempfile::TempDir,
    path: PathBuf,
}

impl SecureTestDir {
    fn new() -> Self {
        let dir = tempfile::tempdir().expect("tempdir");
        let path = dir.path().join("secure_events");
        std::fs::create_dir_all(&path).expect("create secure");
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o700))
            .expect("set 0700");
        Self { _dir: dir, path }
    }

    fn file_path(&self, name: &str) -> PathBuf {
        self.path.join(name)
    }
}

#[test]
fn test_diag_ring_drop_count() {
    let td = SecureTestDir::new();
    let events_path = td.file_path("diag_drop_events.jsonl");

    // Open EventsLogger with tiny DIAG capacity = 4
    let logger = EventsLogger::open_with_capacities(&events_path, 4096, 4).expect("open logger");

    assert_eq!(logger.diag_ring_capacity(), 4);
    assert_eq!(logger.diag_dropped(), 0);

    // Push 30 diagnostic events quickly
    for i in 0..30 {
        let diag = DiagEvent::new(1000 + i, "BENCH", "latency measurement sample", i);
        logger.emit_diag(diag);
    }

    let dropped = logger.diag_dropped();
    assert!(
        dropped > 0,
        "ANTI-FABRICATION: DIAG ring overflow must drop events! Dropped count: {}",
        dropped
    );
    assert!(
        dropped >= 20,
        "Expected at least 20 drops out of 30 pushes with capacity 4, measured: {}",
        dropped
    );
}

#[test]
fn test_funds_ring_tiny_capacity_halts_gate() {
    let td = SecureTestDir::new();
    let events_path = td.file_path("funds_halt_events.jsonl");
    let state_file = td.file_path("state.json");
    let kill_file = td.file_path("LIVE_STOP");
    let journal_path = td.file_path("journal.bin");

    // Open EventsLogger with tiny FUNDS capacity = 2 (minimum power of two)
    let events = Arc::new(EventsLogger::open_with_capacities(&events_path, 2, 4096).expect("open logger"));
    assert_eq!(events.funds_ring_capacity(), 2);

    let journal = Arc::new(
        PresendJournal::open_with_options(
            &journal_path,
            JournalOptions {
                capacity: 64 * 1024,
                use_odsync: false,
                enable_bg_extender: false,
                low_water_mark_slots: 0,
            },
        )
        .expect("open journal"),
    );
    let clock = Arc::new(SystemClock::new());
    let state_flock = StateFlock::acquire(&state_file);
    let kill_checker = KillFileChecker::new(kill_file);
    let tracker = Arc::new(OutcomeTracker::new());

    let gate_cfg = GateConfig {
        mode: "live".to_string(),
        armed: true,
        cli_confirmed: true,
        max_quote_lag_blocks: 10,
        initial_nonce: 100,
        executor: "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D".to_string(),
    };

    let gate = Gate::new(
        clock,
        gate_cfg,
        state_flock,
        kill_checker,
        journal,
        events.clone(),
        tracker,
    );

    // Initial state: not halted
    assert!(!gate.is_halted());

    // Push 2 events to fill the funds ring of capacity 2
    let ev1 = FundsEvent::new_halted(1001, 1, "TEST_HALT_1");
    let ev2 = FundsEvent::new_halted(1002, 2, "TEST_HALT_2");
    events.emit_funds(ev1).expect("ev1");
    events.emit_funds(ev2).expect("ev2");

    // Attempt an operation through Gate that emits a funds event (e.g. check_and_reserve refusal)
    let order = rh_ctl::gate::CheckOrder {
        order_id: "order_overflow".to_string(),
        worst_case_wei: 1000,
        quote_block: 100,
        head_block: 100,
        now_unix: 1700000000.0,
        nonce: 100,
    };
    let refusal = gate.check_and_reserve(&order);
    assert!(refusal.is_err(), "Must be refused due to uninitialized state");

    // Gate MUST have automatically tripped halt("FUNDS_RING_FULL") inside emit_funds_event!
    assert!(gate.is_halted(), "Gate MUST automatically halt when FUNDS ring is full");
    assert_eq!(gate.halt_reason(), Some("FUNDS_RING_FULL".to_string()));
}

#[test]
fn test_funds_events_ordering_preserved() {
    let td = SecureTestDir::new();
    let events_path = td.file_path("ordered_events.jsonl");

    let logger = EventsLogger::open_with_capacities(&events_path, 4096, 4096).expect("open logger");

    // Emit 4 distinct events in strict sequence
    let ev1 = FundsEvent::new_order_sent(
        1001, 1, "order_seq_1", "L1", 10, "0x111", 1_000, 100, 100, 1, 500,
    );
    let ev2 = FundsEvent::new_refused(
        1002, 2, "order_seq_2", "STALE_QUOTE_BLOCK", 90, 100,
    );
    let ev3 = FundsEvent::new_outcome(
        1003, 3, "order_seq_1", "0x111", 1, 800, Some(101), Some(1),
    );
    let ev4 = FundsEvent::new_halted(1004, 4, "GOVERNOR_STOP");

    logger.emit_funds(ev1).expect("emit 1");
    logger.emit_funds(ev2).expect("emit 2");
    logger.emit_funds(ev3).expect("emit 3");
    logger.emit_funds(ev4).expect("emit 4");

    // Flush aux writer
    logger.flush_queue();
    // Drop logger to ensure writer thread finishes
    drop(logger);

    // Read events.jsonl and assert strict ordering
    let file = File::open(&events_path).expect("open events file");
    let reader = BufReader::new(file);
    let mut event_types = Vec::new();

    for line in reader.lines() {
        let l = line.expect("read line");
        let v: serde_json::Value = serde_json::from_str(&l).expect("parse json");
        if let Some(t) = v.get("event_type").and_then(|s| s.as_str()) {
            event_types.push(t.to_string());
        }
    }

    assert_eq!(
        event_types,
        vec!["order_sent", "refused", "order_outcome", "halted"],
        "ANTI-FABRICATION: funds events ordering in events.jsonl MUST strictly match emission order"
    );
}

// ---------------------------------------------------------------------------
// B1 (v0.4 review BLOCKER): the events rings are written by SEVERAL threads
// (hot thread, aux worker, halt watcher, server threads). These tests drive
// the real production types from 3 producer threads x 200,000 events each.
// ---------------------------------------------------------------------------

const B1_PRODUCERS: usize = 3;
const B1_PER_PRODUCER: u64 = 200_000;

/// Ring level: 3 producers + 1 consumer on the exact type EventsLogger uses.
/// FUNDS semantics: nothing may be lost. Exact counts + per-producer FIFO.
#[test]
fn test_b1_ring_3_producers_200k_exact_count_and_per_producer_fifo() {
    use rh_ctl::events::MpmcRing;
    use std::sync::atomic::{AtomicBool, Ordering};

    let total: usize = B1_PRODUCERS * B1_PER_PRODUCER as usize;
    let ring = Arc::new(MpmcRing::<FundsEvent>::new(4096));
    let producers_done = Arc::new(AtomicBool::new(false));

    let r = ring.clone();
    let done = producers_done.clone();
    let consumer = std::thread::spawn(move || {
        let mut next_seq = [0u64; B1_PRODUCERS];
        let mut counts = [0u64; B1_PRODUCERS];
        let mut got = 0usize;
        loop {
            match r.pop() {
                Some(ev) => {
                    let p = ev.nonce as usize;
                    assert!(p < B1_PRODUCERS, "corrupt producer id {}", p);
                    assert_eq!(ev.seq, next_seq[p], "FIFO violated for producer {}", p);
                    // payload integrity: ts_ms was derived from seq
                    assert_eq!(ev.ts_ms, 1000 + ev.seq, "payload torn for producer {}", p);
                    next_seq[p] += 1;
                    counts[p] += 1;
                    got += 1;
                }
                None => {
                    if done.load(Ordering::Acquire) && r.is_empty() {
                        break;
                    }
                    std::hint::spin_loop();
                }
            }
        }
        (got, counts)
    });

    let handles: Vec<_> = (0..B1_PRODUCERS)
        .map(|p| {
            let r = ring.clone();
            std::thread::spawn(move || {
                for i in 0..B1_PER_PRODUCER {
                    let mut ev = FundsEvent::new_halted(1000 + i, i, "STRESS");
                    ev.nonce = p as u64;
                    // Full ring => caller retries (production code would halt instead).
                    while let Err(back) = r.try_push(ev) {
                        ev = back;
                        std::hint::spin_loop();
                    }
                }
            })
        })
        .collect();
    for h in handles {
        h.join().expect("producer join");
    }
    producers_done.store(true, Ordering::Release);
    let (got, counts) = consumer.join().expect("consumer join");

    assert_eq!(got, total, "popped {} of {} pushed", got, total);
    for (p, c) in counts.iter().enumerate() {
        assert_eq!(*c, B1_PER_PRODUCER, "producer {} count {} != {}", p, c, B1_PER_PRODUCER);
    }
    println!(
        "B1 RING STRESS: producers={} per_producer={} pushed={} popped={} per_producer_counts={:?}",
        B1_PRODUCERS, B1_PER_PRODUCER, total, got, counts
    );
}

/// EventsLogger level (production path): 3 threads call emit_funds, the aux writer
/// persists to events.jsonl. Every event must land in the file, per-producer order kept.
#[test]
fn test_b1_logger_emit_funds_3_producers_200k_persisted_exact() {
    let td = SecureTestDir::new();
    let events_path = td.file_path("b1_logger_events.jsonl");
    let logger = Arc::new(EventsLogger::open_with_capacities(&events_path, 8192, 8192).expect("open logger"));

    let total: u64 = B1_PRODUCERS as u64 * B1_PER_PRODUCER;
    let handles: Vec<_> = (0..B1_PRODUCERS)
        .map(|p| {
            let lg = logger.clone();
            std::thread::spawn(move || {
                for i in 0..B1_PER_PRODUCER {
                    let ev = FundsEvent::new_refused(1000 + i, i, &format!("p{}-{}", p, i), "B1", 1, 1);
                    // Ring full => retry (the Gate would halt; here we measure integrity).
                    while lg.emit_funds(ev).is_err() {
                        std::thread::yield_now();
                    }
                }
            })
        })
        .collect();
    for h in handles {
        h.join().expect("producer join");
    }
    let logger = Arc::try_unwrap(logger).expect("sole owner");
    drop(logger); // final drain + flush

    let file = File::open(&events_path).expect("open events file");
    let mut next = [0u64; B1_PRODUCERS];
    let mut lines = 0u64;
    for line in BufReader::new(file).lines() {
        let l = line.expect("line");
        let v: serde_json::Value = serde_json::from_str(&l).expect("valid json (no torn line)");
        assert_eq!(v["event_type"], "refused");
        let id = v["order_id"].as_str().expect("order_id");
        let (p, i) = id[1..].split_once('-').expect("id fmt");
        let (p, i): (usize, u64) = (p.parse().unwrap(), i.parse().unwrap());
        assert_eq!(i, next[p], "per-producer FIFO violated for producer {}", p);
        next[p] += 1;
        lines += 1;
    }
    assert_eq!(lines, total, "persisted {} of {} emitted", lines, total);
    for (p, n) in next.iter().enumerate() {
        assert_eq!(*n, B1_PER_PRODUCER, "producer {} persisted {} != {}", p, n, B1_PER_PRODUCER);
    }
    println!(
        "B1 LOGGER STRESS: emitted={} persisted_lines={} per_producer={:?}",
        total, lines, next
    );
}

/// Gate level (exactly what the reviewer measured): several threads call
/// Gate::check_and_reserve, every refusal calls emit_funds. N calls => exactly N
/// `refused` rows, per-producer order preserved (order_id = "p<thread>-<i>").
#[test]
fn test_b1_gate_emit_funds_multi_thread_refusals_all_persisted_in_order() {
    let td = SecureTestDir::new();
    let events_path = td.file_path("b1_gate_events.jsonl");
    let state_file = td.file_path("state.json");
    let kill_file = td.file_path("LIVE_STOP");
    let journal_path = td.file_path("journal.bin");
    const PER: u64 = 20_000;

    let events = Arc::new(EventsLogger::open_with_capacities(&events_path, 1 << 17, 4096).expect("open logger"));
    let journal = Arc::new(
        PresendJournal::open_with_options(
            &journal_path,
            JournalOptions {
                capacity: 64 * 1024,
                use_odsync: false,
                enable_bg_extender: false,
                low_water_mark_slots: 0,
            },
        )
        .expect("open journal"),
    );
    let gate = Arc::new(Gate::new(
        Arc::new(SystemClock::new()),
        GateConfig {
            mode: "live".to_string(),
            armed: true,
            cli_confirmed: true,
            max_quote_lag_blocks: 10,
            initial_nonce: 100,
            executor: "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D".to_string(),
        },
        StateFlock::acquire(&state_file),
        KillFileChecker::new(kill_file),
        journal,
        events.clone(),
        Arc::new(OutcomeTracker::new()),
    ));

    let handles: Vec<_> = (0..B1_PRODUCERS)
        .map(|p| {
            let g = gate.clone();
            std::thread::spawn(move || {
                for i in 0..PER {
                    let order = rh_ctl::gate::CheckOrder {
                        order_id: format!("p{}-{}", p, i),
                        worst_case_wei: 1000,
                        quote_block: 100,
                        head_block: 100,
                        now_unix: 1700000000.0, // drift => refused (WALL_TIME_DRIFT), never a Permit
                        nonce: 100,
                    };
                    assert!(g.check_and_reserve(&order).is_err());
                }
            })
        })
        .collect();
    for h in handles {
        h.join().expect("join");
    }
    assert!(!gate.is_halted(), "ring of 131072 must not overflow for 60,000 events");
    drop(gate);
    let events = Arc::try_unwrap(events).expect("sole owner of logger");
    drop(events);

    let file = File::open(&events_path).expect("open events");
    let mut next = [0u64; B1_PRODUCERS];
    let mut rows = 0u64;
    for line in BufReader::new(file).lines() {
        let l = line.expect("line");
        let v: serde_json::Value = serde_json::from_str(&l).expect("json");
        if v["event_type"] != "refused" {
            continue;
        }
        let id = v["order_id"].as_str().expect("order_id");
        let (p, i) = id[1..].split_once('-').expect("id fmt");
        let (p, i): (usize, u64) = (p.parse().unwrap(), i.parse().unwrap());
        assert_eq!(i, next[p], "per-producer order violated for producer {}", p);
        next[p] += 1;
        rows += 1;
    }
    assert_eq!(rows, B1_PRODUCERS as u64 * PER, "persisted refused rows {} != emitted {}", rows, B1_PRODUCERS as u64 * PER);
    println!("B1 GATE STRESS: calls={} refused_rows={} per_producer={:?}", B1_PRODUCERS as u64 * PER, rows, next);
}

/// FUNDS full => emit_funds returns Err immediately (never blocks, never drops silently).
/// DIAG full => drop + count (never blocks). Exact accounting: persisted = accepted.
#[test]
fn test_b1_funds_full_errs_diag_full_drops_and_counts() {
    let td = SecureTestDir::new();
    let events_path = td.file_path("b1_full_events.jsonl");
    let logger = EventsLogger::open_with_capacities(&events_path, 2, 2).expect("open");
    let n = 5_000u64;
    let mut funds_ok = 0u64;
    let mut funds_err = 0u64;
    for i in 0..n {
        match logger.emit_funds(FundsEvent::new_halted(1000 + i, i, "FULL")) {
            Ok(()) => funds_ok += 1,
            Err(_) => funds_err += 1,
        }
        logger.emit_diag(DiagEvent::new(1000 + i, "D", "m", i));
    }
    let diag_dropped = logger.diag_dropped();
    assert!(funds_err > 0, "capacity-2 FUNDS ring must report full at least once");
    assert_eq!(funds_ok + funds_err, n);
    assert!(diag_dropped > 0, "capacity-2 DIAG ring must drop+count");
    drop(logger);
    let (mut halted_rows, mut diag_rows) = (0u64, 0u64);
    for line in BufReader::new(File::open(&events_path).unwrap()).lines() {
        let v: serde_json::Value = serde_json::from_str(&line.unwrap()).unwrap();
        match v["event_type"].as_str() {
            Some("halted") => halted_rows += 1,
            Some("diag") => diag_rows += 1,
            other => panic!("unexpected row {:?}", other),
        }
    }
    assert_eq!(halted_rows, funds_ok, "every accepted FUNDS event persisted, none extra");
    assert_eq!(diag_rows, n - diag_dropped, "persisted diag = emitted - dropped");
    println!(
        "B1 FULL SEMANTICS: funds ok={} err={} persisted={} | diag emitted={} dropped={} persisted={}",
        funds_ok, funds_err, halted_rows, n, diag_dropped, diag_rows
    );
}
