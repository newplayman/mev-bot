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

#[test]
fn test_b1_funds_mpmc_stress_3_producers_200k_exact_count_and_fifo() {
    use rh_ctl::events::MpmcRing;
    use std::sync::atomic::{AtomicBool, Ordering};

    const NUM_PRODUCERS: usize = 3;
    const EVENTS_PER_PRODUCER: u64 = 200_000;
    const TOTAL_EVENTS: usize = (NUM_PRODUCERS as u64 * EVENTS_PER_PRODUCER) as usize;
    const CAPACITY: usize = 4096;

    let ring = Arc::new(MpmcRing::<FundsEvent>::new(CAPACITY));
    let done_flag = Arc::new(AtomicBool::new(false));

    // Consumer thread
    let r_consumer = ring.clone();
    let done_consumer = done_flag.clone();
    let consumer_handle = std::thread::spawn(move || {
        let mut total_received = 0usize;
        let mut expected_seq = [0u64; NUM_PRODUCERS];
        let mut per_producer_count = [0usize; NUM_PRODUCERS];

        while total_received < TOTAL_EVENTS {
            if let Some(ev) = r_consumer.pop() {
                let p = ev.nonce as usize;
                assert!(p < NUM_PRODUCERS, "Invalid producer ID {}", p);
                assert_eq!(
                    ev.seq, expected_seq[p],
                    "FIFO ordering violated for producer {}: expected {}, got {}",
                    p, expected_seq[p], ev.seq
                );
                expected_seq[p] += 1;
                per_producer_count[p] += 1;
                total_received += 1;
            } else if done_consumer.load(Ordering::Relaxed) {
                // If producers signaled done, keep draining
                std::hint::spin_loop();
            } else {
                std::hint::spin_loop();
            }
        }

        (total_received, per_producer_count)
    });

    // 3 Producer threads
    let mut producer_handles = Vec::new();
    for p in 0..NUM_PRODUCERS {
        let r = ring.clone();
        let handle = std::thread::spawn(move || {
            for i in 0..EVENTS_PER_PRODUCER {
                let mut ev = FundsEvent::new_halted(1000 + i, i, "STRESS");
                ev.nonce = p as u64;
                ev.seq = i;
                while let Err(retry) = r.try_push(ev) {
                    ev = retry;
                    std::hint::spin_loop();
                }
            }
        });
        producer_handles.push(handle);
    }

    for h in producer_handles {
        h.join().expect("producer join");
    }
    done_flag.store(true, Ordering::Release);

    let (total_received, counts) = consumer_handle.join().expect("consumer join");

    assert_eq!(
        total_received, TOTAL_EVENTS,
        "ANTI-FABRICATION: exact count must match: expected {}, received {}",
        TOTAL_EVENTS, total_received
    );
    for (p, &count) in counts.iter().enumerate() {
        assert_eq!(
            count, EVENTS_PER_PRODUCER as usize,
            "Producer {} exact count mismatch: expected {}, received {}",
            p, EVENTS_PER_PRODUCER, count
        );
    }
    println!(
        "B1 STRESS TEST PASSED: {} producers x {} events = {} total events received with 0 loss and strict FIFO per producer!",
        NUM_PRODUCERS, EVENTS_PER_PRODUCER, total_received
    );
}

#[test]
fn test_spsc_type_system_isolation_and_safety() {
    use rh_ctl::events::SpscRing;

    // Compile-time check: SpscRing is Send
    fn assert_send<T: Send>() {}
    assert_send::<SpscRing<FundsEvent>>();

    // SpscRing requires &mut self for try_push and pop
    let mut ring = SpscRing::<FundsEvent>::new(4);
    let ev = FundsEvent::new_halted(1000, 1, "SAFE");
    assert!(ring.try_push(ev).is_ok());
    assert_eq!(ring.len(), 1);
    let popped = ring.pop();
    assert!(popped.is_some());
    assert_eq!(ring.len(), 0);
}
