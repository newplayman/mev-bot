//! P4j item 5: hello.unacked_outcomes (protocol v0.3.1, additive). ACK journal record.
use rh_ctl::clock::MockClock;
use rh_ctl::events::EventsLogger;
use rh_ctl::flock::StateFlock;
use rh_ctl::gate::{CheckOrder, Gate, GateConfig};
use rh_ctl::journal::{JournalOptions, PresendJournal};
use rh_ctl::kill_file::KillFileChecker;
use rh_ctl::server::{ControlPlaneServer, ServerConfig};
use rh_ctl::tracker::OutcomeTracker;
use rh_ctl::types::*;
use rh_ctl::Clock;
use std::io::{BufRead, BufReader, Write};
use std::os::unix::fs::PermissionsExt;
use std::os::unix::net::UnixStream;
use std::path::PathBuf;
use std::sync::Arc;
use std::time::{Duration, Instant};

struct Env {
    _td: tempfile::TempDir,
    sock: PathBuf,
    state: PathBuf,
    kill: PathBuf,
    journal: PathBuf,
    events: PathBuf,
}

impl Env {
    fn new() -> Self {
        let td = tempfile::tempdir().unwrap();
        std::fs::set_permissions(td.path(), std::fs::Permissions::from_mode(0o700)).unwrap();
        Self {
            sock: td.path().join("ctl.sock"),
            state: td.path().join("state.json"),
            kill: td.path().join("LIVE_STOP"),
            journal: td.path().join("presend_intent.bin"),
            events: td.path().join("events.jsonl"),
            _td: td,
        }
    }
}

struct Sys {
    journal: Arc<PresendJournal>,
    gate: Arc<Gate>,
    server: ControlPlaneServer,
    clock: Arc<MockClock>,
}

fn start(env: &Env) -> Sys {
    let clock = Arc::new(MockClock::new(1_700_000_000_000));
    let flock = StateFlock::acquire(&env.state);
    assert!(flock.is_held());
    let journal = Arc::new(
        PresendJournal::open_with_options(
            &env.journal,
            JournalOptions { capacity: 1024 * 1024, use_odsync: false, enable_bg_extender: false, low_water_mark_slots: 0 },
        )
        .unwrap(),
    );
    let events = Arc::new(EventsLogger::open(&env.events).unwrap());
    let gate = Arc::new(Gate::new(
        clock.clone(),
        GateConfig {
            mode: "live".into(),
            armed: true,
            cli_confirmed: true,
            max_quote_lag_blocks: 2,
            max_head_age_ms: 300,
            initial_nonce: 100,
            executor: "0xdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef".into(),
            require_nonce_snapshot: false,
            nonce_ahead_grace_ns: 0,
            poller_stale_bound_ns: 0,
            poller_continuous_stale_halt_ns: 0,
        },
        flock,
        KillFileChecker::new(env.kill.clone()),
        journal.clone(),
        events,
        Arc::new(OutcomeTracker::new()),
    ));
    gate.set_nonce_snapshot(Arc::new(rh_ctl::nonce::AtomicNonceSnapshot::new(
        100,
        0,
        clock.monotonic_now_ns(),
    )));
    let server = ControlPlaneServer::start(
        ServerConfig {
            socket_path: env.sock.clone(),
            instance_id: "rh-test".into(),
            version: "0.3".into(),
            mode: "live".into(),
            address: "0x1234567890abcdef1234567890abcdef12345678".into(),
            executor: "0xdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef".into(),
            armed: true,
            trace_path: None,
        },
        gate.clone(),
        clock.clone(),
    )
    .unwrap();
    std::thread::sleep(Duration::from_millis(30));
    Sys { journal, gate, server, clock }
}

fn stop(sys: Sys) {
    sys.server.shutdown();
    drop(sys.gate);
    drop(sys.journal);
    std::thread::sleep(Duration::from_millis(150));
}

fn read_line(r: &mut BufReader<UnixStream>, ms: u64) -> String {
    let t = Instant::now();
    let mut line = String::new();
    loop {
        line.clear();
        match r.read_line(&mut line) {
            Ok(0) => panic!("EOF"),
            Ok(_) => return line,
            Err(ref e) if e.kind() == std::io::ErrorKind::WouldBlock || e.kind() == std::io::ErrorKind::TimedOut => {
                if t.elapsed().as_millis() > ms as u128 {
                    panic!("read timeout");
                }
                std::thread::sleep(Duration::from_millis(5));
            }
            Err(e) => panic!("{}", e),
        }
    }
}

fn connect(env: &Env) -> (BufReader<UnixStream>, UnixStream) {
    let s = UnixStream::connect(&env.sock).unwrap();
    s.set_read_timeout(Some(Duration::from_millis(100))).unwrap();
    (BufReader::new(s.try_clone().unwrap()), s)
}

/// Produce one outcome (order `ord_id`) and return the exact `order_outcome` line the client saw.
fn produce_outcome(env: &Env, sys: &Sys, ord_id: &str, nonce: u64) -> (String, BufReader<UnixStream>, UnixStream) {
    let (mut r, mut w) = connect(env);
    let hello = read_line(&mut r, 2000);
    assert!(hello.contains("\"type\":\"hello\""));
    let grant = serde_json::json!({"type":"grant_lease","seq":1,"ts_ms":1_700_000_000_010u64,"lease_id":"L1","max_orders":3,
        "max_spend_wei":6_000_000_000_000_000u64,"max_gas_wei_per_order":2_000_000_000_000_000u64,"ttl_s":600,"nonce_expected":nonce});
    writeln!(w, "{}", grant).unwrap();
    let _ack = read_line(&mut r, 2000);
    let hb = serde_json::json!({"type":"heartbeat","seq":2,"ts_ms":1_700_000_000_020u64,"governor_ok":true,
        "daily_remaining_wei":5_000_000_000_000_000u64,"lease_id":"L1","lease_ttl_refreshed":false});
    writeln!(w, "{}", hb).unwrap();
    std::thread::sleep(Duration::from_millis(30));
    let order = CheckOrder {
        order_id: ord_id.to_string(),
        quote_block: 500,
        head_block: 500,
        now_unix: sys.clock.wall_now_ms() as f64 / 1000.0,
        nonce,
        worst_case_wei: 2_000_000_000_000_000,
    };
    let mut permit = sys.gate.check_and_reserve(&order).expect("reserve");
    sys.gate.commit_sent(&mut permit, format!("0x{:0>64}", ord_id.replace('-', "")), 1500).expect("commit");
    let _sent = read_line(&mut r, 2000);
    sys.gate
        .report_outcome(
            ord_id,
            OutcomeResult::Success,
            1_200_000_000_000_000,
            Some(501),
            Some(1),
            vec![TokenDelta::new(
                "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
                "0xdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef",
                "-50",
            )],
        )
        .expect("outcome");
    let line = read_line(&mut r, 2000);
    assert!(line.contains("\"type\":\"order_outcome\""), "got {}", line);
    (line.trim_end_matches('\n').to_string(), r, w)
}

fn ack_line(order_id: &str, governor_ok: bool) -> String {
    serde_json::json!({"type":"outcome_ack","seq":3,"ts_ms":1_700_000_000_050u64,"order_id":order_id,
        "governor_ok":governor_ok,"lease_remaining_orders":2,"lease_remaining_wei":4_800_000_000_000_000u64})
    .to_string()
}

fn hello_after_restart(env: &Env) -> (String, serde_json::Value) {
    let (mut r, _w) = connect(env);
    let h = read_line(&mut r, 2000);
    let v: serde_json::Value = serde_json::from_str(&h).unwrap();
    assert_eq!(v["type"], "hello");
    (h.trim_end_matches('\n').to_string(), v)
}

#[test]
fn test_hello_has_ext_and_version_unchanged_when_nothing_unacked() {
    let env = Env::new();
    let sys = start(&env);
    let (_h, v) = hello_after_restart(&env);
    assert_eq!(v["version"], "0.3");
    assert_eq!(v["ext"], serde_json::json!(["unacked_outcomes"]));
    assert_eq!(v["unacked_outcomes"], serde_json::json!([]));
    stop(sys);
}

/// Capacity evidence: an outcome record now stores the original message, so a 1-token-delta outcome
/// would outgrow one 512-byte slot if result/gas were duplicated. Measured size must stay 512 B.
#[test]
fn test_outcome_record_size_with_stored_message() {
    use std::os::unix::fs::FileExt;
    let env = Env::new();
    let sys = start(&env);
    let (line, r, w) = produce_outcome(&env, &sys, "ord-sz1", 100);
    drop(r);
    drop(w);
    let f = std::fs::File::open(&env.journal).unwrap();
    // intent slot = 512 B at offset 0; outcome record starts at 512
    let mut hdr = [0u8; 24];
    f.read_exact_at(&mut hdr, 512).unwrap();
    assert_eq!(&hdr[0..4], b"RHPJ");
    assert_eq!(hdr[5], 2, "record at 512 must be an Outcome");
    let pad = u16::from_le_bytes([hdr[6], hdr[7]]) as usize;
    let plen = u32::from_le_bytes([hdr[8], hdr[9], hdr[10], hdr[11]]) as usize;
    let total = 24 + plen + pad;
    println!("[SIZE] order_outcome line={} B, journal payload={} B, record total (aligned)={} B", line.len(), plen, total);
    assert_eq!(total % 512, 0, "record must be 512-aligned (m10)");
    assert_eq!(total, 512, "full-size-hash 1-delta outcome must stay inside ONE 512 B slot (capacity profile unchanged), got {}", total);
    stop(sys);
}

#[test]
fn test_unacked_outcome_resent_byte_identical_after_disconnect_and_restart() {
    let env = Env::new();
    let sys = start(&env);
    let (orig_line, r, w) = produce_outcome(&env, &sys, "ord-u1", 100);
    // bridge disconnects BEFORE acking
    drop(r);
    drop(w);
    std::thread::sleep(Duration::from_millis(50));
    stop(sys);

    let sys2 = start(&env);
    let (hello_raw, v) = hello_after_restart(&env);
    assert_eq!(v["version"], "0.3");
    assert_eq!(v["ext"], serde_json::json!(["unacked_outcomes"]));
    let arr = v["unacked_outcomes"].as_array().unwrap();
    assert_eq!(arr.len(), 1, "hello: {}", hello_raw);
    assert_eq!(arr[0]["order_id"], "ord-u1");
    // byte-identical: the exact original line occurs verbatim inside the hello bytes
    let needle = format!("\"unacked_outcomes\":[{}]", orig_line);
    assert!(hello_raw.contains(&needle), "not byte-identical.\noriginal: {}\nhello:    {}", orig_line, hello_raw);
    // a second restart (still no ack) resends the same bytes again
    stop(sys2);
    let sys3 = start(&env);
    let (hello_raw3, _) = hello_after_restart(&env);
    assert!(hello_raw3.contains(&needle));
    stop(sys3);
}

#[test]
fn test_ack_removes_outcome_from_next_hello_and_survives_restart() {
    let env = Env::new();
    let sys = start(&env);
    let (orig_line, r, w) = produce_outcome(&env, &sys, "ord-a1", 100);
    drop(r);
    drop(w);
    std::thread::sleep(Duration::from_millis(100));
    // Positive control: before the ack a fresh hello (second connection) carries it; ack on that connection.
    let (mut r2, mut w2) = connect(&env);
    let h2 = read_line(&mut r2, 3000);
    let v: serde_json::Value = serde_json::from_str(&h2).unwrap();
    assert_eq!(v["unacked_outcomes"].as_array().unwrap().len(), 1, "positive control: original {}", orig_line);
    writeln!(w2, "{}", ack_line("ord-a1", true)).unwrap();
    w2.flush().unwrap();
    std::thread::sleep(Duration::from_millis(150));
    drop(r2);
    drop(w2);
    std::thread::sleep(Duration::from_millis(100));
    let (_h2, v2) = hello_after_restart(&env);
    assert_eq!(v2["unacked_outcomes"], serde_json::json!([]), "acked outcome must be omitted");
    stop(sys);
    let sys2 = start(&env);
    let (_h3, v3) = hello_after_restart(&env);
    assert_eq!(v3["unacked_outcomes"], serde_json::json!([]), "ack must be durable across restart");
    stop(sys2);
}

#[test]
fn test_duplicate_and_unknown_acks_are_harmless_and_append_nothing() {
    let env = Env::new();
    let sys = start(&env);
    let (_l, r, w) = produce_outcome(&env, &sys, "ord-d1", 100);
    drop(r);
    drop(w);
    std::thread::sleep(Duration::from_millis(100));
    let ack = rh_ctl::types::OutcomeAck {
        seq: 3,
        ts_ms: 1,
        order_id: "ord-d1".into(),
        governor_ok: true,
        lease_remaining_orders: 2,
        lease_remaining_wei: 1,
    };
    let epoch0 = sys.journal.change_epoch();
    sys.gate.process_outcome_ack(&ack);
    let epoch1 = sys.journal.change_epoch();
    assert_eq!(epoch1, epoch0 + 1, "first ack appends exactly one record");
    sys.gate.process_outcome_ack(&ack);
    sys.gate.process_outcome_ack(&ack);
    assert_eq!(sys.journal.change_epoch(), epoch1, "duplicate acks append nothing");
    let mut unknown = ack.clone();
    unknown.order_id = "never-existed".into();
    sys.gate.process_outcome_ack(&unknown);
    assert_eq!(sys.journal.change_epoch(), epoch1, "unknown ack appends nothing");
    assert!(!sys.gate.is_halted());
    let (_h, v) = hello_after_restart(&env);
    assert_eq!(v["unacked_outcomes"], serde_json::json!([]));
    stop(sys);
}

#[test]
fn test_governor_not_ok_ack_is_not_a_delivery_ack() {
    let env = Env::new();
    let sys = start(&env);
    let (_l, _r, _w) = produce_outcome(&env, &sys, "ord-g1", 100);
    let ack = rh_ctl::types::OutcomeAck {
        seq: 3,
        ts_ms: 1,
        order_id: "ord-g1".into(),
        governor_ok: false,
        lease_remaining_orders: 0,
        lease_remaining_wei: 0,
    };
    sys.gate.process_outcome_ack(&ack);
    assert!(sys.gate.is_halted(), "governor_ok=false still halts");
    stop(sys);
    let sys2 = start(&env);
    let (_h, v) = hello_after_restart(&env);
    assert_eq!(v["unacked_outcomes"].as_array().unwrap().len(), 1, "no ack record -> resent");
    stop(sys2);
}

/// Journal-level: ordering, partial ack, epoch bump, legacy outcomes (no stored message) never resent.
#[test]
fn test_journal_unacked_set_order_partial_ack_and_legacy() {
    let env = Env::new();
    let j = PresendJournal::open_with_options(
        &env.journal,
        JournalOptions { capacity: 1024 * 1024, use_odsync: false, enable_bg_extender: false, low_water_mark_slots: 0 },
    )
    .unwrap();
    j.append_outcome("legacy-1", "success", 5).unwrap(); // no msg
    j.append_outcome_with_msg("o1", "success", 1, "{\"type\":\"order_outcome\",\"order_id\":\"o1\",\"x\":1.50}").unwrap();
    j.append_outcome_with_msg("o2", "success", 2, "{\"type\":\"order_outcome\",\"order_id\":\"o2\"}").unwrap();
    let got = j.unacked_outcomes_cached().unwrap();
    assert_eq!(got.len(), 2, "legacy outcome without stored message must not be resent");
    assert_eq!(got[0], "{\"type\":\"order_outcome\",\"order_id\":\"o1\",\"x\":1.50}", "stored bytes returned verbatim, journal order");
    let e = j.change_epoch();
    assert!(j.append_outcome_ack("o1").unwrap().is_some());
    assert_eq!(j.change_epoch(), e + 1);
    assert!(j.append_outcome_ack("legacy-1").unwrap().is_none());
    let got = j.unacked_outcomes_cached().unwrap();
    assert_eq!(got, vec!["{\"type\":\"order_outcome\",\"order_id\":\"o2\"}".to_string()]);
    drop(j);
    let j2 = PresendJournal::open_with_options(
        &env.journal,
        JournalOptions { capacity: 1024 * 1024, use_odsync: false, enable_bg_extender: false, low_water_mark_slots: 0 },
    )
    .unwrap();
    assert_eq!(j2.unacked_outcomes_cached().unwrap().len(), 1);
    assert!(j2.append_outcome_ack("o1").unwrap().is_none(), "ack for o1 is already durable after reopen");
    assert!(j2.append_outcome_ack("o2").unwrap().is_some());
}

/// Child role for the kill -9 test: write intent-less outcome + ack, signal READY, then block.
#[test]
fn kill9_child_role() {
    let Ok(path) = std::env::var("RH_P4J_KILL9_JOURNAL") else { return };
    let j = PresendJournal::open_with_options(
        std::path::Path::new(&path),
        JournalOptions { capacity: 1024 * 1024, use_odsync: false, enable_bg_extender: false, low_water_mark_slots: 0 },
    )
    .unwrap();
    j.append_outcome_with_msg("k-acked", "success", 1, "{\"type\":\"order_outcome\",\"order_id\":\"k-acked\"}").unwrap();
    j.append_outcome_with_msg("k-open", "success", 2, "{\"type\":\"order_outcome\",\"order_id\":\"k-open\"}").unwrap();
    assert!(j.append_outcome_ack("k-acked").unwrap().is_some());
    println!("P4J_READY");
    std::io::stdout().flush().unwrap();
    // Deadline: never outlive the parent's kill by more than 60 s.
    std::thread::sleep(Duration::from_secs(60));
}

#[test]
fn test_ack_record_survives_kill_9() {
    use std::process::{Command, Stdio};
    let env = Env::new();
    let exe = std::env::current_exe().unwrap();
    let mut child = Command::new(exe)
        .args(["kill9_child_role", "--exact", "--nocapture", "--test-threads=1"])
        .env("RH_P4J_KILL9_JOURNAL", &env.journal)
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let pid = child.id();
    let out = child.stdout.take().unwrap();
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        for l in BufReader::new(out).lines().map_while(Result::ok) {
            if l.contains("P4J_READY") {
                let _ = tx.send(());
                break;
            }
        }
    });
    rx.recv_timeout(Duration::from_secs(30)).expect("child did not reach READY (deadline 30 s)");
    // kill -9 exactly the child PID we started
    let rc = unsafe { libc::kill(pid as i32, libc::SIGKILL) };
    assert_eq!(rc, 0);
    let status = child.wait().unwrap();
    assert!(!status.success());
    use std::os::unix::process::ExitStatusExt;
    assert_eq!(status.signal(), Some(9), "child must have died by SIGKILL");

    let j = PresendJournal::open_with_options(
        &env.journal,
        JournalOptions { capacity: 1024 * 1024, use_odsync: false, enable_bg_extender: false, low_water_mark_slots: 0 },
    )
    .unwrap();
    let un = j.unacked_outcomes_cached().unwrap();
    assert_eq!(un, vec!["{\"type\":\"order_outcome\",\"order_id\":\"k-open\"}".to_string()], "acked survives kill -9; unacked still resent");
}
