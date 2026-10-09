//! End-to-end mock-live tests for `rh-engine run` (P3-C3c), `--features test-mock` (debug profile only).
//!
//! The REAL `run_engine` is started in-process against loopback fixtures:
//!   * a fake Nitro node WebSocket (eth_blockNumber / eth_subscribe acks, no logs),
//!   * a fake JSON-RPC HTTP node (FixtureRpc role: eth_blockNumber, eth_gasPrice),
//!   * a real UDS ctl.sock driven by the accepted bridge in `joint_bridge_e2e.rs` or, for
//!     refusal paths, a Rust client speaking the same ctl v0.3 lines,
//!   * the internal loopback MockTlsServer sequencer (its received bytes are compared with what was signed).
//!
//! HONEST SCOPE: most tests inject Pipeline-shaped orders through the test-mock-only
//! `--test-inject-orders` hook. The two `review_same_pipeline_*` exceptions inject a sealed local
//! canonical fixture batch into the same runner Pipeline, then exercise the real OrderPath/Gate/
//! mock sequencer and outcome ACK. Fixture acquisition is not a live canonical RPC proof test.
#![cfg(feature = "test-mock")]
#![recursion_limit = "256"]

use clap::Parser;
use rh_ctl::journal::PresendJournal;
use rh_engine::runner::run_engine;
use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Write};
use std::net::TcpListener;
use std::os::unix::net::UnixStream;
use std::path::Path;
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant, SystemTime};
use tempfile::tempdir;
use rh_replay::block_batch::{BlockBatchBuffer, BufferedLog, CanonicalLogsSeal, VerifiedBlockBatch};

mod common;
#[path = "common/joint_support.rs"]
mod joint_support;

const HEAD: u64 = 80_507_010;

fn sealed_runner_candidate_batch(block: u64) -> VerifiedBlockBatch {
    let mono = rh_hotpath::clock::mono_ns();
    let wall = SystemTime::now().duration_since(SystemTime::UNIX_EPOCH).unwrap().as_secs_f64();
    let block_hash = [0x77; 32];
    let mut raw_logs = vec![
        common::sync_log(common::POOL_A, block, 1, 10_000_000_000_000_000_000, 30_000_000_000, 0x11),
        common::sync_log(common::POOL_B, block, 2, 10_000_000_000_000_000_000, 30_450_000_000, 0x11),
    ];
    let mut logs = Vec::new();
    for raw in &mut raw_logs {
        raw.recv_ns = Some(mono);
        raw.recv_wall = Some(wall);
        let decoded = raw.decode().expect("fixture Sync decode");
        logs.push(BufferedLog { log: decoded, block_hash, epoch: 1, applied_jobs: vec![] });
    }
    let filter = "offline-checked-e2e-fixture-filter".to_string();
    let mut buffer = BlockBatchBuffer::new(block, block_hash, 1, filter.clone(), 8, mono + 10_000_000_000);
    for entry in &logs { buffer.push(entry.clone()).expect("fixture log admitted"); }
    buffer.seal_canonical(CanonicalLogsSeal {
        epoch: 1, block, canonical_hash_before: block_hash, canonical_hash_after: block_hash,
        filter_fingerprint: filter, response_complete: true, started_ns: mono,
        completed_ns: mono + 2, completed_wall: wall + 0.001,
    }, logs).expect("checked local canonical seal")
}

fn sealed_runner_no_candidate_batch(block: u64) -> VerifiedBlockBatch {
    let mono = rh_hotpath::clock::mono_ns();
    let wall = SystemTime::now().duration_since(SystemTime::UNIX_EPOCH).unwrap().as_secs_f64();
    let block_hash = [0x78; 32];
    let mut raw = common::sync_log("0x9999999999999999999999999999999999999999", block, 1,
        10_000_000_000_000_000_000, 30_000_000_000, 0x33);
    raw.recv_ns = Some(mono);
    raw.recv_wall = Some(wall);
    let decoded = raw.decode().expect("fixture anchor decode");
    let logs = vec![BufferedLog { log: decoded, block_hash, epoch: 1, applied_jobs: vec![] }];
    let filter = "offline-checked-e2e-fixture-filter".to_string();
    let mut buffer = BlockBatchBuffer::new(block, block_hash, 1, filter.clone(), 8, mono + 10_000_000_000);
    for entry in &logs { buffer.push(entry.clone()).expect("fixture log admitted"); }
    buffer.seal_canonical(CanonicalLogsSeal {
        epoch: 1, block, canonical_hash_before: block_hash, canonical_hash_after: block_hash,
        filter_fingerprint: filter, response_complete: true, started_ns: mono,
        completed_ns: mono + 2, completed_wall: wall + 0.001,
    }, logs).expect("checked local canonical seal")
}

#[cfg(debug_assertions)]
fn configure_block_final_fixture(env: &mut Env) {
    let wl = env.tmp.path().join("same-runner-pipeline-watchlist.json");
    std::fs::write(&wl, common::watchlist_json().to_string()).unwrap();
    let tax = env.tmp.path().join("same-runner-pipeline-tax.json");
    std::fs::write(&tax, common::tax_known_zero_json()).unwrap();
    env.set_arg("--watchlist", &wl.display().to_string());
    env.set_arg("--tax-cache", &tax.display().to_string());
    env.set_arg("--quote-mode", "block-final");
    env.set_arg("--orders-per-log", "best1");
    env.set_arg("--eth-price-usd", "3000");
    // Keep the genuine quote/order path inside its existing 1500 ms staleness bound while
    // still allowing the test to observe and ACK the outcome between candidate evaluation/send.
    env.set_arg("--synthetic-outcome-delay-ms", "200");
}

#[cfg(debug_assertions)]
#[cfg(debug_assertions)]
fn ack_outcome(client: &mut Client, outcome: &Value, seq: u64) {
    client.send(json!({"type":"outcome_ack", "seq":seq,
        "ts_ms":SystemTime::now().duration_since(SystemTime::UNIX_EPOCH).unwrap().as_millis() as u64,
        "order_id":outcome["order_id"], "governor_ok":true,
        "lease_remaining_orders":2, "lease_remaining_wei":9_990_000_000_000_000u64}));
}


// ------------------------------------------------------------------ fixtures

use joint_support::{hexf, keccak_hex, pipeline_shaped_order, Env, W};

fn spawn_fake_feed(stop: Arc<AtomicBool>) -> String {
    let frame = std::fs::read_to_string(
        Path::new(env!("CARGO_MANIFEST_DIR")).parent().unwrap().join("rh_hotpath/tests/fixtures/feed_frames.jsonl"),
    )
    .unwrap()
    .lines()
    .next()
    .unwrap()
    .to_string();
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    l.set_nonblocking(true).unwrap();
    let url = format!("ws://127.0.0.1:{}", l.local_addr().unwrap().port());
    std::thread::spawn(move || {
        while !stop.load(Ordering::Relaxed) {
            match l.accept() {
                Ok((s, _)) => {
                    let _ = s.set_nonblocking(false);
                    let _ = s.set_read_timeout(Some(Duration::from_millis(100)));
                    let stop2 = stop.clone();
                    let frame = frame.clone();
                    std::thread::spawn(move || {
                        let Ok(mut ws) = tungstenite::accept(s) else { return };
                        let _ = ws.send(tungstenite::Message::Text(frame));
                        while !stop2.load(Ordering::Relaxed) {
                            match ws.read() {
                                Ok(_) => {}
                                Err(tungstenite::Error::Io(e))
                                    if e.kind() == std::io::ErrorKind::WouldBlock
                                        || e.kind() == std::io::ErrorKind::TimedOut => {}
                                Err(_) => return,
                            }
                        }
                    });
                }
                Err(_) => std::thread::sleep(Duration::from_millis(5)),
            }
        }
    });
    url
}

fn first_fixture_feed_tx_hash() -> String {
    let v: Value = serde_json::from_str(
        &std::fs::read_to_string(
            Path::new(env!("CARGO_MANIFEST_DIR"))
                .parent()
                .unwrap()
                .join("rh_hotpath/tests/fixtures/expected_feed_tx_hashes.json"),
        )
        .unwrap(),
    )
    .unwrap();
    v[0]["messages"][0]["tx_hashes"][0].as_str().unwrap().to_string()
}

#[test]
fn missing_required_head_or_nonce_threshold_refuses_cli_startup() {
    for mode in ["refuse", "mock-live"] {
        let env = Env::new(mode, &[]);
        for missing in [
            "--max-head-age-ms",
            "--head-stale-halt-ms",
            "--nonce-ahead-grace-ns",
            "--poller-stale-bound-ns",
            "--poller-continuous-stale-halt-ns",
        ] {
            let mut args = env.args.clone();
            let index = args.iter().position(|arg| arg == missing).unwrap();
            args.drain(index..=index + 1);
            let parsed = W::try_parse_from(args).expect("missing field reaches runner validation");
            let error = run_engine(parsed.a, Arc::new(AtomicBool::new(false)))
                .expect_err("missing threshold must refuse startup");
            assert!(format!("{error:#}").contains(missing), "{mode} {missing}: {error:#}");
        }
    }
}

// -------- minimal Rust ctl client (for refusal paths)

struct Client {
    r: BufReader<UnixStream>,
    w: UnixStream,
}

impl Client {
    fn connect(sock: &Path) -> Self {
        let s = UnixStream::connect(sock).unwrap();
        s.set_read_timeout(Some(Duration::from_millis(200))).unwrap();
        Client {
            r: BufReader::new(s.try_clone().unwrap()),
            w: s,
        }
    }
    fn expect(&mut self, ty: &str, timeout_ms: u64) -> Value {
        let dl = Instant::now() + Duration::from_millis(timeout_ms);
        let mut buf = String::new();
        loop {
            assert!(Instant::now() < dl, "timed out waiting for '{ty}'");
            match self.r.read_line(&mut buf) {
                Ok(0) => std::thread::sleep(Duration::from_millis(5)),
                Ok(_) => {
                    let line = std::mem::take(&mut buf);
                    if let Ok(v) = serde_json::from_str::<Value>(line.trim()) {
                        if v["type"] == ty {
                            return v;
                        }
                    }
                }
                Err(_) => {}
            }
        }
    }
    fn send(&mut self, v: Value) {
        writeln!(self.w, "{v}").unwrap();
        self.w.flush().unwrap();
    }
    fn handshake(&mut self) {
        let hello = self.expect("hello", 10_000);
        let nonce = hello["local_nonce"].as_u64().unwrap();
        let now_ms = SystemTime::now().duration_since(SystemTime::UNIX_EPOCH).unwrap().as_millis() as u64;
        self.send(json!({"type":"grant_lease","seq":1,"ts_ms":now_ms,"lease_id":"e2e-lease","max_orders":3,
            "max_spend_wei":10_000_000_000_000_000u64,"max_gas_wei_per_order":50_000_000_000_000_000u64,
            "ttl_s":3600,"nonce_expected":nonce}));
        self.expect("lease_ack", 10_000);
        self.send(json!({"type":"heartbeat","seq":2,"ts_ms":now_ms+10,"governor_ok":true,
            "daily_remaining_wei":10_000_000_000_000_000u64,"lease_id":"e2e-lease","lease_ttl_refreshed":true}));
    }
    fn handshake_expecting_address(&mut self, expected_signer_address: &str) {
        let hello = self.expect("hello", 10_000);
        assert_eq!(
            hello["address"].as_str().unwrap_or("missing"),
            expected_signer_address,
            "ctl hello signer address mismatch"
        );
        let nonce = hello["local_nonce"].as_u64().unwrap();
        let now_ms = SystemTime::now().duration_since(SystemTime::UNIX_EPOCH).unwrap().as_millis() as u64;
        self.send(json!({"type":"grant_lease","seq":1,"ts_ms":now_ms,"lease_id":"e2e-lease","max_orders":3,
            "max_spend_wei":10_000_000_000_000_000u64,"max_gas_wei_per_order":50_000_000_000_000_000u64,
            "ttl_s":3600,"nonce_expected":nonce}));
        self.expect("lease_ack", 10_000);
        self.send(json!({"type":"heartbeat","seq":2,"ts_ms":now_ms+10,"governor_ok":true,
            "daily_remaining_wei":10_000_000_000_000_000u64,"lease_id":"e2e-lease","lease_ttl_refreshed":true}));
    }

}

// ------------------------------------------------------------------ watchdog

struct WatchdogHandle {
    name: &'static str,
    done: Arc<AtomicBool>,
    child_pid: Arc<AtomicU32>,
}

impl WatchdogHandle {
    fn new(name: &'static str) -> Self {
        Self {
            name,
            done: Arc::new(AtomicBool::new(false)),
            child_pid: Arc::new(AtomicU32::new(0)),
        }
    }

    fn register_child_pid(&self, pid: u32) {
        self.child_pid.store(pid, Ordering::Release);
    }

}

fn run_with_watchdog<F>(name: &'static str, deadline: Duration, f: F)
where
    F: FnOnce(&WatchdogHandle) + Send + 'static,
{
    let wd = Arc::new(WatchdogHandle::new(name));
    let wd_clone = wd.clone();
    let thread = std::thread::Builder::new()
        .name(format!("test-{}", name))
        .spawn(move || {
            let result = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| f(&wd_clone)));
            wd_clone.done.store(true, Ordering::Release);
            if let Err(panic) = result {
                std::panic::resume_unwind(panic);
            }
        })
        .expect("spawn test thread");

    let t0 = Instant::now();
    while !wd.done.load(Ordering::Acquire) {
        if t0.elapsed() >= deadline {
            let pid = wd.child_pid.load(Ordering::Acquire);
            if pid > 0 {
                eprintln!("[WATCHDOG] Killing child PID {} spawned by test '{}'", pid, name);
                let _ = Command::new("kill").arg("-9").arg(pid.to_string()).status();
            }
            panic!(
                "WATCHDOG TIMEOUT: test '{}' exceeded internal deadline of {:?}",
                wd.name, deadline
            );
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    thread.join().expect("test execution panicked");
}

// ------------------------------------------------------------------ tests

fn python_available() -> bool {
    Command::new("python3").arg("--version").output().map(|o| o.status.success()).unwrap_or(false)
}

/// mock-live over a real UDS with the fake PYTHON client: order_sent -> mock sequencer got the exact signed bytes
/// -> order_outcome -> outcome_ack (the Python script asserts hello/lease_ack/order_sent/order_outcome and sends outcome_ack).
#[test]
fn test_e2e_mock_live_full_chain_python_client() {
    run_with_watchdog("test_e2e_mock_live_full_chain_python_client", Duration::from_secs(20), |wd| {
        assert!(python_available(), "python3 is required for the fake Python client");
        let mut env = Env::new("mock-live", &[]);
        let inj = env.write_orders(&[pipeline_shaped_order("0x2222222222222222222222222222222222222222")]);
        env.args.push("--test-inject-orders".into());
        env.args.push(inj);
        let h = env.start();
        env.wait_sock();

        let script = Path::new(env!("CARGO_MANIFEST_DIR")).parent().unwrap().join("rh_submit/tests/fake_ctl_client.py");
        let child = Command::new("python3")
            .arg(&script)
            .arg(&env.sock)
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .expect("run fake python client");
        wd.register_child_pid(child.id());
        let out = child.wait_with_output().expect("wait fake python client");
        let stdout = String::from_utf8_lossy(&out.stdout).to_string();
        let stderr = String::from_utf8_lossy(&out.stderr).to_string();
        assert!(out.status.success(), "python client failed: {stdout}\n{stderr}");
        assert!(stdout.contains("Sent outcome_ack"), "{stdout}");

        // let the engine process the outcome_ack, then stop
        std::thread::sleep(Duration::from_millis(300));
        let sum = env.finish(h);

        assert_eq!(sum["orders_sent"], 1, "{sum}");
        assert_eq!(sum["orders_refused"], 0, "{sum}");
        assert_eq!(sum["submitter_has_signer"], true, "mock-live submitter must hold a signer");
        assert_eq!(sum["submitter_has_plan_config"], true, "runner must attach the strict typed plan config (N8)");
        assert_eq!(sum["submitter_require_explicit_identity"], true, "engine submitter must require explicit identity (M14)");
        assert_eq!(sum["submitter_pre_send_margins"], json!([15, 1.5]), "engine submitter must configure pre-send margins (M12)");
        let rec = &sum["sent_records"][0];

        let tx_hash = rec["tx_hash"].as_str().unwrap();
        // the Python client saw the same tx hash in order_sent and order_outcome
        assert!(stdout.contains(tx_hash), "python stdout lacks tx hash {tx_hash}: {stdout}");
        // the sequencer's receipt (independent socket-side capture) equals what the sender built
        let recv = sum["mock_sequencer_received_hex"].as_array().unwrap();
        assert_eq!(recv.len(), 1, "exactly one request must reach the mock sequencer: {sum}");
        assert_eq!(recv[0], rec["request_hex"], "sequencer-received bytes != built request");
        // and those bytes carry the exact signed raw tx whose keccak is the tx hash
        let raw = hex::decode(rec["raw_tx_hex"].as_str().unwrap()).unwrap();
        assert_eq!(keccak_hex(&raw), tx_hash);
        let req_bytes = hex::decode(recv[0].as_str().unwrap()).unwrap();
        let req_txt = String::from_utf8_lossy(&req_bytes).to_string();
        assert!(req_txt.contains(&hex::encode(&raw)), "request body does not contain the signed raw tx");

        assert_eq!(sum["hot_thread_file_writes"], 0);
        assert_eq!(sum["hot_thread_rpc"], 0);
        assert_eq!(sum["segments"]["stamp_reconstruction_residual"]["n"], 1);
        // placement line values are in the summary
        let pl = sum["diag_placement"].as_str().unwrap();
        assert!(pl.contains("diag_dir=") && pl.contains("st_dev=") && pl.contains("rule="), "{pl}");
        // FUNDS files live under state_dir, never under diag_dir
        assert!(env.state_dir.join("events.jsonl").exists());
        assert!(env.state_dir.join("presend_intent.bin").exists());
        for e in std::fs::read_dir(&env.diag_dir).unwrap().flatten() {
            let n = e.file_name().to_string_lossy().to_string();
            assert!(
                n.starts_with("engine_diag") || n == "metrics.json",
                "unexpected file under --diag-dir: {n} (FUNDS events must never be written there)"
            );
        }
    });
}

/// refuse mode: the order reaches the Gate, `refused{refuse_mode}` goes to the client, and the journal never commits.
#[test]
fn test_e2e_refuse_mode_never_commits() {
    run_with_watchdog("test_e2e_refuse_mode_never_commits", Duration::from_secs(15), |_wd| {
        let mut env = Env::new("refuse", &[]);
        let inj = env.write_orders(&[pipeline_shaped_order("0x2222222222222222222222222222222222222222")]);
        env.args.push("--test-inject-orders".into());
        env.args.push(inj);
        let h = env.start();
        env.wait_sock();
        let mut c = Client::connect(&env.sock);
        c.handshake_expecting_address("");
        let refused = c.expect("refused", 15_000);
        assert_eq!(refused["reason"], "refuse_mode");
        let sum = env.finish(h);
        assert_eq!(sum["orders_sent"], 0, "{sum}");
        assert_eq!(sum["orders_refused_by_mode"], 1, "{sum}");
        assert_eq!(sum["submitter_has_signer"], false, "refuse mode submitter must not hold a signer (M13)");
        assert_eq!(sum["submitter_require_explicit_identity"], true, "engine submitter must require explicit identity (M14)");
        assert_eq!(sum["submitter_pre_send_margins"], json!([15, 1.5]), "engine submitter must configure pre-send margins (M12)");
        let j = PresendJournal::open(&env.state_dir.join("presend_intent.bin")).unwrap();
        assert_eq!(j.current_seq(), 0, "refuse mode must never commit to the journal");
        assert!(j.recover_open_orders().unwrap().is_empty());
    });
}


/// whitelist refusal: an order touching a non-whitelisted pool is refused with the Python signer's reason string
/// and never reaches the Gate / journal / sequencer.
#[test]
fn test_e2e_whitelist_refusal_via_engine() {
    run_with_watchdog("test_e2e_whitelist_refusal_via_engine", Duration::from_secs(15), |_wd| {
        let wl_tmp = tempdir().unwrap();
        let wl = wl_tmp.path().join("wl.json");
        std::fs::write(&wl, r#"["0x1111111111111111111111111111111111111111", "0x3333333333333333333333333333333333333333"]"#).unwrap();
        let mut env = Env::new("mock-live", &[("--pool-whitelist", wl.display().to_string())]);
        let inj = env.write_orders(&[pipeline_shaped_order("0x2222222222222222222222222222222222222222")]);
        env.args.push("--test-inject-orders".into());
        env.args.push(inj);
        let h = env.start();
        env.wait_sock();
        let mut c = Client::connect(&env.sock);
        c.handshake();
        // wait until the engine has processed the injected order
        std::thread::sleep(Duration::from_millis(1500));
        let sum = env.finish(h);
        assert_eq!(sum["orders_processed"], 1, "{sum}");
        assert_eq!(sum["orders_sent"], 0, "{sum}");
        assert_eq!(sum["refusal_counts"]["sign_refused"], 1, "{sum}");
        assert_eq!(sum["mock_sequencer_received_hex"].as_array().map(|a| a.len()).unwrap_or(0), 0);
        let j = PresendJournal::open(&env.state_dir.join("presend_intent.bin")).unwrap();
        assert_eq!(j.current_seq(), 0);
    });
}

/// D8 / startup: same-device vs different-device is decided from st_dev and printed; here both dirs live in one
/// tempdir (same device) so the rate-limited rule must be reported with real, equal st_dev values.
#[test]
fn test_e2e_startup_metrics_and_placement_line() {
    run_with_watchdog("test_e2e_startup_metrics_and_placement_line", Duration::from_secs(15), |_wd| {
        let mut env = Env::new("refuse", &[]);
        let h = env.start();
        env.wait_sock();
        std::thread::sleep(Duration::from_millis(500));
        let sum = env.finish(h);
        let pl = sum["diag_placement"].as_str().unwrap();
        assert!(pl.contains("SAME_DEVICE"), "{pl}");
        let devs: Vec<&str> = pl.split("st_dev=").skip(1).map(|s| s.split_whitespace().next().unwrap()).collect();
        assert_eq!(devs.len(), 2, "{pl}");
        assert_eq!(devs[0], devs[1], "{pl}");
        assert_eq!(sum["hot_thread_file_writes"], 0);
        assert_eq!(sum["hot_thread_rpc"], 0);
        assert!(env.diag_dir.join("metrics.json").exists());
        assert_eq!(sum["t_int"]["status"], "DEGENERATE", "n=0 orders must be flagged DEGENERATE: {sum}");
    });
}

/// FUNDS events / journal / state must never live under --diag-dir: pointing --diag-dir at (or above) the state
/// dir is refused at startup, before any file is created there.
#[test]
fn test_e2e_funds_files_under_diag_dir_refuse_startup() {
    run_with_watchdog("test_e2e_funds_files_under_diag_dir_refuse_startup", Duration::from_secs(5), |_wd| {
        let mut env = Env::new("refuse", &[]);
        let i = env.args.iter().position(|a| a == "--diag-dir").unwrap();
        env.args[i + 1] = env.state_dir.display().to_string();
        let w = W::try_parse_from(env.args.clone()).expect("parse");
        let r = run_engine(w.a, env.stop.clone());
        env.fixture_stop.store(true, Ordering::SeqCst);
        let e = r.expect_err("must refuse when FUNDS paths are under --diag-dir");
        assert!(format!("{e}").contains("D8 placement violation"), "{e}");
        assert!(!env.state_dir.join("events.jsonl").exists(), "events.jsonl must not have been created");
        assert!(!env.state_dir.join("presend_intent.bin").exists());
        let leftovers: Vec<_> = std::fs::read_dir(&env.state_dir)
            .map(|rd| rd.flatten().map(|e| e.file_name()).collect())
            .unwrap_or_default();
        assert!(leftovers.is_empty(), "refused startup must leave no files behind, found {leftovers:?}");
    });
}

/// --feed-url: the feed's decoded tx hash is stamped on arrival; an order whose triggering tx was seen in the feed
/// gets a `feed_arrival_to_order_built` sample (real mono-clock stamps, n=1 => flagged DEGENERATE but numeric).
#[test]
fn test_e2e_feed_arrival_stamp_reaches_metrics() {
    run_with_watchdog("test_e2e_feed_arrival_stamp_reaches_metrics", Duration::from_secs(15), |_wd| {
        let feed_stop = Arc::new(AtomicBool::new(false));
        let feed_url = spawn_fake_feed(feed_stop.clone());
        let mut env = Env::new("refuse", &[("--feed-url", feed_url)]);
        let mut order = pipeline_shaped_order("0x2222222222222222222222222222222222222222");
        order["_test_tx_hash"] = json!(first_fixture_feed_tx_hash());
        let inj = env.write_orders(&[order]);
        env.args.push("--test-inject-orders".into());
        env.args.push(inj);
        let h = env.start();
        env.wait_sock();
        let mut c = Client::connect(&env.sock);
        c.handshake();
        let _ = c.expect("refused", 15_000);
        let sum = env.finish(h);
        feed_stop.store(true, Ordering::SeqCst);
        assert!(sum["feed_events"].as_u64().unwrap() >= 1, "feed tx events must arrive: {sum}");
        assert_eq!(sum["orders_with_feed_stamp"], 1, "{sum}");
        let seg = &sum["segments"]["feed_arrival_to_order_built"];
        assert_eq!(seg["n"], 1, "{sum}");
        assert_eq!(seg["status"], "DEGENERATE", "n=1 must be flagged DEGENERATE: {sum}");
        assert!(seg["p50_ns"].as_u64().unwrap() > 0, "feed->order-built must be a positive real interval: {sum}");
    });
}

/// D7 / startup: mock-live strictly requires --eth-usd-start and refuses startup if absent.
#[test]
fn test_e2e_d7_mock_live_refuses_startup_without_eth_usd_start() {
    run_with_watchdog("test_e2e_d7_mock_live_refuses_startup_without_eth_usd_start", Duration::from_secs(5), |_wd| {
        let mut env = Env::new("mock-live", &[]);
        // Remove the default --eth-usd-start inserted by Env::new
        if let Some(pos) = env.args.iter().position(|a| a == "--eth-usd-start") {
            env.args.remove(pos);
            env.args.remove(pos);
        }
        let w = W::try_parse_from(env.args.clone()).expect("parse RunArgs");
        let r = run_engine(w.a, env.stop.clone());
        env.fixture_stop.store(true, Ordering::SeqCst);
        let err = r.expect_err("mock-live must fail startup without --eth-usd-start");
        let msg = format!("{err}");
        assert!(msg.contains("D7 startup error"), "{msg}");
        assert!(msg.contains("requires positive --eth-usd-start"), "{msg}");
    });
}

/// D7 / startup: refuse mode does not require --eth-usd-start (unchanged).
#[test]
fn test_e2e_d7_refuse_mode_runs_without_eth_usd_start() {
    run_with_watchdog("test_e2e_d7_refuse_mode_runs_without_eth_usd_start", Duration::from_secs(10), |_wd| {
        let env = Env::new("refuse", &[]);
        assert!(!env.args.iter().any(|a| a == "--eth-usd-start"));
        let w = W::try_parse_from(env.args.clone()).expect("parse RunArgs");
        // Starts without startup error
        let stop_clone = env.stop.clone();
        let h = std::thread::spawn(move || run_engine(w.a, stop_clone));
        env.wait_sock();
        let sum = env.finish(h);
        assert_eq!(sum["mode"], "refuse");
    });
}

/// D7 / drift: order whose eth_price_usd_used drifts > 0.2 (cap 0.2) from start price is refused by adapter.
#[test]
fn test_e2e_d7_mock_live_drift_refusal_over_cap_0_2() {
    run_with_watchdog("test_e2e_d7_mock_live_drift_refusal_over_cap_0_2", Duration::from_secs(15), |_wd| {
        let mut env = Env::new("mock-live", &[]);
        // start is 2705.0; drift 0.2 means max acceptable is 2705 * 1.2 = 3246.0
        // supply order with eth_price_usd_used = 3500.0 (drift ~ 0.294 > 0.2)
        let mut order = pipeline_shaped_order("0x2222222222222222222222222222222222222222");
        order["eth_price_usd_used"] = json!(hexf(3500.0));
        let inj = env.write_orders(&[order]);
        env.args.push("--test-inject-orders".into());
        env.args.push(inj);
        let h = env.start();
        env.wait_sock();
        let mut c = Client::connect(&env.sock);
        c.handshake();
        std::thread::sleep(Duration::from_millis(1500));
        let sum = env.finish(h);
        assert_eq!(sum["orders_processed"], 1, "{sum}");
        assert_eq!(sum["orders_sent"], 0, "{sum}");
        assert_eq!(sum["refusal_counts"]["eth_price_drift"], 1, "{sum}");
    });
}

/// D10: keep the Rust "no queue" semantics; add counter refused_in_flight to metrics.json
/// and run summary when an order arrives while one is in flight / pending ack.
#[test]
fn test_e2e_d10_refused_in_flight_counter() {
    run_with_watchdog("test_e2e_d10_refused_in_flight_counter", Duration::from_secs(15), |_wd| {
        let mut env = Env::new("mock-live", &[]);
        let o1 = pipeline_shaped_order("0x2222222222222222222222222222222222222222");
        let mut o2 = pipeline_shaped_order("0x2222222222222222222222222222222222222222");
        o2["signal_log_index"] = json!(8);
        let inj = env.write_orders(&[o1, o2]);
        env.args.push("--test-inject-orders".into());
        env.args.push(inj);
        let h = env.start();
        env.wait_sock();
        let mut c = Client::connect(&env.sock);
        c.handshake();
        std::thread::sleep(Duration::from_millis(1500));
        let sum = env.finish(h);
        assert_eq!(sum["orders_processed"], 2, "{sum}");
        assert_eq!(sum["orders_sent"], 1, "{sum}");
        assert_eq!(sum["refused_in_flight"], 1, "{sum}");
        assert_eq!(sum["orders_refused"], 1, "{sum}");
        let metrics_file = env.diag_dir.join("metrics.json");
        let content: Value = serde_json::from_str(&std::fs::read_to_string(metrics_file).unwrap()).unwrap();
        assert_eq!(content["refused_in_flight"], 1, "{content}");
    });
}

/// N2: a REAL Pipeline order -- produced by driving `rh_replay::pipeline::Pipeline` over two V2 Sync logs, NOT derived
/// from the golden file and NOT hand-written -- carries `pool_state_*_pre_quote` but no `guard_observed` /
/// `guard_status`. It must pass the adapter (guard observation derived from local window state, zero RPC) and reach a
/// signed tx at the mock sequencer.
#[test]
fn review_snapshot_true_to_false_sent_commits_exact_pipeline_ticket() {
    run_with_watchdog("review_snapshot_true_to_false_sent_commits_exact_pipeline_ticket", Duration::from_secs(20), |_wd| {
        let mut env = Env::new("mock-live", &[]);
        // real_pipeline_orders is configured with OrdersPerLog::Best1. Its emitted winner is
        // then driven through the runner's OrderPath and Adapter into the mock-live submit chain.
        let (mut order, ticket) = common::real_pipeline_winner_with_ticket(
            env.tmp.path(),
            &common::tax_known_zero_json(),
            HEAD,
            true,
        );
        // The candidate and ticket come from the same real estimate. This private field is consumed
        // by the test-mock injection adapter, then stripped before OrderPath sees the order.
        order["_test_local2_dedup_ticket"] = json!({
            "dk": [&ticket.dk.0, &ticket.dk.1, ticket.dk.2],
            "fingerprint": &ticket.fingerprint,
            "block": ticket.block,
        });
        assert!(order.get("guard_observed").is_none(), "Pipeline order must not carry guard_observed");
        assert!(order.get("guard_status").is_none(), "Pipeline order must not carry guard_status");
        assert_eq!(order["tax_status"], "KNOWN");
        assert_eq!(order["run_id"], "oracle_replay", "order must be the Pipeline's own, not hand-built");

        let inj = env.write_orders(&[order]);
        let observation_path = env.diag_dir.join("local2-sent-ticket-observation.json");
        env.args.push("--test-inject-orders".into());
        env.args.push(inj);
        env.args.push("--test-inject-observation-file".into());
        env.args.push(observation_path.to_string_lossy().to_string());
        let h = env.start();
        env.wait_sock();
        let mut c = Client::connect(&env.sock);
        c.handshake();
        std::thread::sleep(Duration::from_millis(1500));
        let sum = env.finish(h);

        assert_eq!(sum["orders_processed"], 1, "{sum}");
        assert_eq!(sum["refusal_counts"], json!({}), "unexpected refusal: {sum}");
        assert_eq!(sum["orders_sent"], 1, "{sum}");
        assert_eq!(sum["orders_refused"], 0, "{sum}");
        let observation: Value = serde_json::from_str(&std::fs::read_to_string(observation_path).unwrap()).unwrap();
        assert_eq!(observation["order_result"]["kind"], "sent", "{observation}");
        assert_eq!(observation["local2_ticket_committed"], true, "exact real Pipeline ticket must be durably recorded before attempting OrderPath: {observation}");
        assert_eq!(observation["local2_ticket"]["fingerprint"], ticket.fingerprint);

        let recv = sum["mock_sequencer_received_hex"].as_array().unwrap();
        assert_eq!(recv.len(), 1, "exactly one tx reached mock sequencer: {sum}");
        let rec = &sum["sent_records"][0];
        let tx_hash = rec["tx_hash"].as_str().unwrap();
        let raw = hex::decode(rec["raw_tx_hex"].as_str().unwrap()).unwrap();
        assert_eq!(keccak_hex(&raw), tx_hash);
        assert_eq!(sum["hot_thread_rpc"], 0, "guard observation must cost zero hot-thread RPC");
    });
}

/// A real OrderPath Gate in-flight refusal retains the durable dedup attempt without counting it as Sent.
#[test]
fn review_false_to_true_gate_refusal_does_not_commit_pipeline_ticket() {
    run_with_watchdog("review_false_to_true_gate_refusal_does_not_commit_pipeline_ticket", Duration::from_secs(20), |_wd| {
        let mut env = Env::new("mock-live", &[]);
        let (mut candidate, ticket) = common::real_pipeline_winner_with_ticket(
            env.tmp.path(),
            &common::tax_known_zero_json(),
            HEAD,
            false,
        );
        candidate["_test_local2_dedup_ticket"] = json!({
            "dk": [&ticket.dk.0, &ticket.dk.1, ticket.dk.2],
            "fingerprint": &ticket.fingerprint,
            "block": ticket.block,
        });
        // Runner pops injected orders in reverse: the first order commits Gate in-flight, then
        // the actual Pipeline winner reaches OrderPath and is refused while its ticket is still fresh.
        let prior_sent = pipeline_shaped_order("0x2222222222222222222222222222222222222222");
        let inj = env.write_orders(&[prior_sent, candidate]);
        let observation_path = env.diag_dir.join("local2-refused-ticket-observation.json");
        env.args.push("--test-inject-orders".into());
        env.args.push(inj);
        env.args.push("--test-inject-observation-file".into());
        env.args.push(observation_path.to_string_lossy().to_string());
        let h = env.start();
        env.wait_sock();
        let mut c = Client::connect(&env.sock);
        c.handshake();
        std::thread::sleep(Duration::from_millis(1500));
        let sum = env.finish(h);
        assert_eq!(sum["orders_processed"], 2, "{sum}");
        assert_eq!(sum["orders_sent"], 1, "{sum}");
        assert_eq!(sum["refused_in_flight"], 1, "{sum}");
        let observation: Value = serde_json::from_str(&std::fs::read_to_string(observation_path).unwrap()).unwrap();
        assert_eq!(observation["order_result"]["kind"], "refused", "{observation}");
        assert_eq!(observation["local2_ticket_committed"], true, "durable ticket attempt must block duplicate attempts: {observation}");
        assert_eq!(observation["local2_ticket"]["fingerprint"], ticket.fingerprint);
    });
}

/// Same-runner canonical fixture batch captures the real Gate in flight at estimate entry.
/// After the normal delayed outcome and ACK release that Gate, the same candidate passes the
/// real OrderPath and commits its exact Pipeline ticket. Acquisition is a checked local fixture,
/// not an assertion about node RPC canonicality.
#[cfg(debug_assertions)]
#[test]
fn review_same_pipeline_gate_true_to_false_after_outcome_ack_sent_commits_ticket() {
    run_with_watchdog("review_same_pipeline_gate_true_to_false_after_outcome_ack_sent_commits_ticket", Duration::from_secs(30), |_wd| {
        let mut env = Env::new("mock-live", &[]);
        configure_block_final_fixture(&mut env);
        let blocker_path = env.write_orders(&[pipeline_shaped_order("0x2222222222222222222222222222222222222222")]);
        env.set_arg("--test-inject-orders", &blocker_path);
        let (batch_tx, batch_rx) = crossbeam_channel::bounded(1);
        let (event_tx, event_rx) = crossbeam_channel::unbounded();
        let (control_tx, control_rx) = crossbeam_channel::bounded(1);
        let h = env.start_with_test_batch_channels(batch_rx, event_tx, control_rx);
        env.wait_sock();
        let mut client = Client::connect(&env.sock);
        client.handshake();
        let blocker_sent = client.expect("order_sent", 10_000);
        batch_tx.send(sealed_runner_candidate_batch(HEAD)).unwrap();
        let evaluated = event_rx.recv_timeout(Duration::from_secs(10)).expect("same-runner candidate evaluated");
        let ticket = match evaluated {
            rh_engine::runner::TestBatchDispatchEvent::CandidateEvaluated { block, ticket, gate_snapshot, gate_in_flight_now, committed_before_send } => {
                assert_eq!(block, HEAD);
                assert_eq!(gate_snapshot, Some(true));
                assert!(gate_in_flight_now, "candidate must be estimated while blocker Gate is in flight");
                assert!(!committed_before_send);
                ticket
            }
            other => panic!("unexpected event: {other:?}"),
        };
        let blocker_outcome = client.expect("order_outcome", 10_000);
        assert_eq!(blocker_outcome["order_id"], blocker_sent["order_id"]);
        ack_outcome(&mut client, &blocker_outcome, 3);
        control_tx.send(rh_engine::runner::TestBatchDispatchControl::ContinueAfterGateReleased).unwrap();
        let released = event_rx.recv_timeout(Duration::from_secs(3)).expect("same Gate released by real outcome ACK");
        assert!(matches!(released, rh_engine::runner::TestBatchDispatchEvent::GateReleased {
            gate_in_flight: false, outcome_ack_pending: false }), "{released:?}");
        let dispatched = event_rx.recv_timeout(Duration::from_secs(10)).expect("candidate OrderPath result");
        assert!(matches!(dispatched,
            rh_engine::runner::TestBatchDispatchEvent::CandidateDispatched {
                ref result_kind, gate_in_flight_after: true, committed_after_send: true,
                sent_generation_before, sent_generation_after, ..
            } if result_kind == "sent" && sent_generation_after == sent_generation_before + 1), "{dispatched:?}");
        let candidate_sent = client.expect("order_sent", 10_000);
        let candidate_outcome = client.expect("order_outcome", 10_000);
        assert_eq!(candidate_outcome["order_id"], candidate_sent["order_id"]);
        ack_outcome(&mut client, &candidate_outcome, 4);
        let sum = env.finish(h);
        assert_eq!(sum["orders_sent"], 2, "{sum}");
        assert_eq!(sum["mock_sequencer_received_hex"].as_array().unwrap().len(), 2, "{sum}");
        assert_eq!(ticket.block, HEAD);
    });
}

/// Deterministic local integration of real Pipeline background admission with real Gate state
/// transitions. No submitter, signer or transport participates; commit_sent uses a test hash.
#[cfg(debug_assertions)]
#[test]
fn review_gate_sent_ack_invalidates_background_generation_and_fresh_result_admits() {
    use rh_ctl::gate::CheckOrder;
    use rh_ctl::test_helpers::TestGateEnv;
    use rh_ctl::Clock;
    use rh_replay::compare::Local2DedupTicket;
    use rh_replay::config::Config;
    use rh_replay::pipeline::Pipeline;
    use rh_replay::types::{PairPersistenceTable, RuntimeWatchlist, TaxCache};
    use std::sync::Arc;

    let cfg = Config::default();
    let exported = serde_json::from_value(common::watchlist_json()).unwrap();
    let wl = RuntimeWatchlist::from_exported(exported).unwrap();
    let mut tax = TaxCache::default();
    for pool in [common::POOL_A, common::POOL_B] {
        tax.tax_results.insert(format!("{}|V2_PAIR|{pool}", common::WETH), json!({"rule_version":1,"deficit_bps":0.0}));
    }
    let mut pipeline = Pipeline::new(&cfg, &wl, None, tax, PairPersistenceTable::default(), Some(3000.0));
    pipeline.enable_block_final_runtime(99);
    pipeline.set_split_scan_enabled(true);
    pipeline.set_winner_dedup_on_sent(true);
    for raw in [
        common::sync_log(common::POOL_A, 99, 1, 10_000_000_000_000_000_000, 30_000_000_000, 0x11),
        common::sync_log(common::POOL_B, 99, 2, 10_000_000_000_000_000_000, 30_450_000_000, 0x22),
    ] {
        pipeline.apply_log_state(&raw.decode().unwrap());
    }

    let verified = sealed_runner_no_candidate_batch(100);
    let anchor = verified.logs()[0].log.clone();
    let hot = pipeline.evaluate_verified_batch(verified).unwrap();
    assert_eq!(hot.candidate_count, 0);
    assert!(hot.evaluated_pairs.is_empty());
    let stale_snapshot = pipeline.prepare_background_pair(&anchor, &hot).expect("nonempty cold-group snapshot");
    assert!(stale_snapshot.pair_count() > 0);
    assert_eq!(stale_snapshot.sent_generation, 0);
    let stale_result = stale_snapshot.evaluate(&cfg, &wl);
    assert!(stale_result.pair_count() > 0);

    let gate_env = TestGateEnv::new(0);
    let gate = gate_env.gate.clone();
    pipeline.set_gate_in_flight_reader(Arc::new({ let gate = gate.clone(); move || gate.has_in_flight() }));
    pipeline.set_background_admission_reader(Arc::new({
        let gate = gate.clone();
        move || !gate.has_in_flight() && !gate.is_outcome_ack_pending() && !gate.is_halted()
    }));
    let order_id = "local-gate-bg-generation";
    let order = CheckOrder {
        order_id: order_id.to_string(), quote_block: 100, head_block: 100,
        now_unix: gate_env.clock.wall_now_ms() as f64 / 1000.0,
        nonce: 0, worst_case_wei: 1_000,
    };
    let mut permit = gate.check_and_reserve(&order).expect("real Gate reservation");
    gate.commit_sent(&mut permit, format!("0x{:064x}", 0x1234_u64), 2_000)
        .expect("real Gate durable Sent transition");
    assert!(gate.has_in_flight());
    assert!(gate.is_outcome_ack_pending());

    let sent_ticket = Local2DedupTicket {
        dk: (common::POOL_A.to_string(), common::POOL_B.to_string(), 30),
        fingerprint: "fp_gate_sent_bg".to_string(), block: 100,
    };
    pipeline.record_local2_order_sent(sent_ticket);
    assert_eq!(pipeline.current_sent_generation(), 1);

    gate_env.complete_order(order_id);
    assert!(!gate.has_in_flight());
    assert!(!gate.is_outcome_ack_pending());
    assert_eq!(pipeline.admit_background_pair(stale_result).err(),
        Some("background invalidated: order sent during compute"));

    let fresh_snapshot = pipeline.prepare_background_pair(&anchor, &hot).expect("fresh snapshot after Gate ACK");
    assert_eq!(fresh_snapshot.sent_generation, 1);
    let fresh_result = fresh_snapshot.evaluate(&cfg, &wl);
    assert!(pipeline.admit_background_pair(fresh_result).is_ok(), "fresh same-frame result should be admitted after ACK");
}

/// False-at-entry snapshot followed by a real Gate-accepted blocker must hit the Gate's
/// in-flight refusal branch and leave the same Pipeline ticket uncommitted.
#[cfg(debug_assertions)]
#[test]
fn review_same_pipeline_gate_false_to_true_refusal_does_not_commit_ticket() {
    run_with_watchdog("review_same_pipeline_gate_false_to_true_refusal_does_not_commit_ticket", Duration::from_secs(30), |_wd| {
        let mut env = Env::new("mock-live", &[]);
        configure_block_final_fixture(&mut env);
        let (batch_tx, batch_rx) = crossbeam_channel::bounded(1);
        let (event_tx, event_rx) = crossbeam_channel::unbounded();
        let (control_tx, control_rx) = crossbeam_channel::bounded(1);
        let h = env.start_with_test_batch_channels(batch_rx, event_tx, control_rx);
        env.wait_sock();
        let mut client = Client::connect(&env.sock);
        client.handshake();
        batch_tx.send(sealed_runner_candidate_batch(HEAD)).unwrap();
        let evaluated = event_rx.recv_timeout(Duration::from_secs(10)).expect("same-runner candidate evaluated");
        assert!(matches!(evaluated,
            rh_engine::runner::TestBatchDispatchEvent::CandidateEvaluated { gate_snapshot: Some(false), gate_in_flight_now: false, committed_before_send: false, .. }),
            "{evaluated:?}");
        let blocker = pipeline_shaped_order("0x2222222222222222222222222222222222222222");
        control_tx.send(rh_engine::runner::TestBatchDispatchControl::SendOrderBeforeCandidate(blocker)).unwrap();
        let interposed = event_rx.recv_timeout(Duration::from_secs(10)).expect("real blocker OrderPath result");
        assert!(matches!(interposed,
            rh_engine::runner::TestBatchDispatchEvent::InterposedOrder { ref result_kind, gate_in_flight_after: true }
                if result_kind == "sent"), "{interposed:?}");
        let dispatched = event_rx.recv_timeout(Duration::from_secs(10)).expect("candidate refusal result");
        assert!(matches!(dispatched,
            rh_engine::runner::TestBatchDispatchEvent::CandidateDispatched {
                ref result_kind, committed_after_send: true,
                sent_generation_before, sent_generation_after, ..
            } if result_kind == "refused:gate_InFlightFull" && sent_generation_before == sent_generation_after), "{dispatched:?}");
        let blocker_sent = client.expect("order_sent", 10_000);
        let outcome = client.expect("order_outcome", 10_000);
        assert_eq!(outcome["order_id"], blocker_sent["order_id"]);
        ack_outcome(&mut client, &outcome, 3);
        let sum = env.finish(h);
        assert_eq!(sum["orders_sent"], 1, "{sum}");
        assert_eq!(sum["refusal_counts"]["gate_InFlightFull"], 1, "{sum}");
        assert_eq!(sum["mock_sequencer_received_hex"].as_array().unwrap().len(), 1, "{sum}");
    });
}


// ------------------------------------------------------------------ item 5: startup strictness

fn drop_flag(env: &mut Env, flag: &str) {
    let i = env.args.iter().position(|a| a == flag).unwrap_or_else(|| panic!("{flag} not in args"));
    env.args.drain(i..i + 2);
}

fn start_err(mut env: Env) -> String {
    let h = env.start();
    let r = h.join().expect("engine thread");
    env.fixture_stop.store(true, Ordering::SeqCst);
    format!("{:#}", r.expect_err("startup must be refused"))
}

#[test]
fn test_e2e_missing_pool_whitelist_refuses_start_in_every_mode() {
    run_with_watchdog("test_e2e_missing_pool_whitelist_refuses_start_in_every_mode", Duration::from_secs(20), |_wd| {
        for mode in ["refuse", "shadow", "mock-live"] {
            let mut env = Env::new(mode, &[]);
            drop_flag(&mut env, "--pool-whitelist");
            let e = start_err(env);
            assert!(e.contains("D9") && e.contains("--pool-whitelist"), "mode {mode}: {e}");
        }
    });
}

#[test]
fn test_e2e_plan_config_is_mandatory_and_strict() {
    run_with_watchdog("test_e2e_plan_config_is_mandatory_and_strict", Duration::from_secs(30), |_wd| {
        // missing --plan-config
        let mut env = Env::new("refuse", &[]);
        drop_flag(&mut env, "--plan-config");
        let e = start_err(env);
        assert!(e.contains("N4") && e.contains("--plan-config"), "{e}");

        // each defective config is refused with a message naming the defect
        let base = r#"{"executor_version":"v2","v2_guard_band":"exact","v2_guard_residual_cap":"off","v2_guard_residual_gas":"double","max_amount_in_by_asset":{"0x5fc5360d0400a0fd4f2af552add042d716f1d168":500000000}}"#;
        let cases: Vec<(&str, String, &str)> = vec![
            ("unknown key", base.replacen('{', r#"{"bogus_key":1,"#, 1), "unknown key 'bogus_key'"),
            ("unimplemented key", base.replacen('{', r#"{"allowed_v4_hooks":{},"#, 1), "not implemented"),
            ("missing caps", r#"{"executor_version":"v2","v2_guard_band":"exact","v2_guard_residual_cap":"off","v2_guard_residual_gas":"double"}"#.to_string(), "max_amount_in_by_asset"),
            ("missing executor_version", base.replace(r#""executor_version":"v2","#, ""), "executor_version"),
        ];
        for (name, body, needle) in cases {
            let mut env = Env::new("refuse", &[]);
            let p = env.tmp.path().join("plan_bad.json");
            std::fs::write(&p, body).unwrap();
            let i = env.args.iter().position(|a| a == "--plan-config").unwrap();
            env.args[i + 1] = p.display().to_string();
            if name == "unknown key" {
                // If a lenient parser accepts this otherwise-valid config, the independent
                // mandatory-whitelist check returns promptly. This makes M4 fail by the
                // N3/N4 assertion instead of hanging until the watchdog fires.
                drop_flag(&mut env, "--pool-whitelist");
            }
            let e = start_err(env);
            assert!(e.contains("N3/N4") && e.contains(needle), "{name}: {e}");
        }
    });
}

/// B2: End-to-end runtime tests verifying that strictly-parsed plan config is enforced:
/// - A string cap "100" in plan config is enforced end-to-end (amountIn=101 refused, amountIn=100 sent)
/// - An undeclared quote token (e.g. USDT) is refused end-to-end and never reaches the sequencer
#[test]
fn test_e2e_strict_plan_config_cap_and_quote_tokens_end_to_end() {
    run_with_watchdog("test_e2e_strict_plan_config_cap_and_quote_tokens_end_to_end", Duration::from_secs(20), |_wd| {
        let mut env = Env::new("mock-live", &[]);

        // Replace plan.json with a strict config specifying USDG cap "100" as a string
        let plan_custom = env.tmp.path().join("plan_custom.json");
        std::fs::write(
            &plan_custom,
            r#"{
                "executor_version": "v2",
                "min_effective_excess_bps": 3.0,
                "v2_guard_band": "profit_band",
                "v2_guard_residual_cap": "on",
                "v2_guard_residual_gas": "once",
                "max_amount_in_by_asset": {
                    "0x5fc5360d0400a0fd4f2af552add042d716f1d168": "100",
                    "0x0bd7d308f8e1639fab988df18a8011f41eacad73": "10000000000000000000"
                },
                "quote_tokens": {
                    "0x5fc5360d0400a0fd4f2af552add042d716f1d168": 6,
                    "0x0bd7d308f8e1639fab988df18a8011f41eacad73": 18
                }
            }"#,
        ).unwrap();
        let i = env.args.iter().position(|a| a == "--plan-config").unwrap();
        env.args[i + 1] = plan_custom.display().to_string();

        // 1. Order 1: amountIn = 101 > 100 -> refused by plan
        let mut o_over = pipeline_shaped_order("0x2222222222222222222222222222222222222222");
        o_over["arb_plan"]["amountIn"] = json!(101);

        // 2. Order 2: tokenQuote = USDT (not in quote_tokens) -> refused by plan
        let mut o_usdt = pipeline_shaped_order("0x2222222222222222222222222222222222222222");
        let usdt = "0x38b2d137f8646b2b48981442c5b967d8f4bc9243";
        let old_quote = o_usdt["arb_plan"]["tokenQuote"].as_str().unwrap().to_string();
        o_usdt["arb_plan"]["tokenQuote"] = json!(usdt);
        if o_usdt.get("pair_token0").and_then(|v| v.as_str()) == Some(&old_quote) {
            o_usdt["pair_token0"] = json!(usdt);
        } else if o_usdt.get("pair_token1").and_then(|v| v.as_str()) == Some(&old_quote) {
            o_usdt["pair_token1"] = json!(usdt);
        }

        // 3. Order 3: amountIn = 100 <= 100, quote token USDG -> PASS & sent
        let mut o_exact = pipeline_shaped_order("0x2222222222222222222222222222222222222222");
        o_exact["arb_plan"]["amountIn"] = json!(100);

        let inj = env.write_orders(&[o_over, o_usdt, o_exact]);
        env.args.push("--test-inject-orders".into());
        env.args.push(inj);

        let h = env.start();
        env.wait_sock();
        let mut c = Client::connect(&env.sock);
        c.handshake();
        std::thread::sleep(Duration::from_millis(2000));
        let sum = env.finish(h);

        assert_eq!(sum["orders_processed"], 3, "{sum}");
        assert_eq!(sum["orders_sent"], 1, "{sum}");
        assert_eq!(sum["orders_refused"], 2, "{sum}");
        assert_eq!(sum["refusal_counts"]["rejected_plan"], 2, "{sum}");
        let recv = sum["mock_sequencer_received_hex"].as_array().unwrap();
        assert_eq!(recv.len(), 1, "only order 3 should reach sequencer: {sum}");
    });
}

/// M13: refuse and shadow modes must NEVER construct a signer in test-mock builds.
/// Verifies both UDS ctl hello advertises an empty address and runner submitter has no signer.
#[test]
fn test_e2e_refuse_and_shadow_modes_never_construct_signer_killing_mutant_m13() {
    run_with_watchdog("test_e2e_refuse_and_shadow_modes_never_construct_signer_killing_mutant_m13", Duration::from_secs(25), |_wd| {
        for mode in ["refuse", "shadow"] {
            let mut env = Env::new(mode, &[]);
            let h = env.start();
            env.wait_sock();
            let mut c = Client::connect(&env.sock);
            c.handshake_expecting_address("");
            let sum = env.finish(h);
            assert_eq!(sum["submitter_has_signer"], false, "mode {mode} submitter must not hold a signer (M13)");
        }
    });
}

/// M14: engine runner must configure `set_require_explicit_identity(true)`.
#[test]
fn test_e2e_engine_submitter_requires_explicit_identity_killing_mutant_m14() {
    run_with_watchdog("test_e2e_engine_submitter_requires_explicit_identity_killing_mutant_m14", Duration::from_secs(20), |_wd| {
        let mut env = Env::new("mock-live", &[]);
        let h = env.start();
        env.wait_sock();
        let mut c = Client::connect(&env.sock);
        c.handshake();
        let sum = env.finish(h);
        assert_eq!(
            sum["submitter_require_explicit_identity"], true,
            "engine runner must have configured require_explicit_identity(true) (M14)"
        );
    });
}

/// M12: engine runner must configure `set_pre_send_margins(args.min_block_margin, args.min_deadline_margin_s)`.
#[test]
fn test_e2e_engine_submitter_enforces_pre_send_margins_killing_mutant_m12() {
    run_with_watchdog("test_e2e_engine_submitter_enforces_pre_send_margins_killing_mutant_m12", Duration::from_secs(20), |_wd| {
        let mut env = Env::new("mock-live", &[]);
        let h = env.start();
        env.wait_sock();
        let mut c = Client::connect(&env.sock);
        c.handshake();
        let sum = env.finish(h);
        assert_eq!(
            sum["submitter_pre_send_margins"], json!([15, 1.5]),
            "engine runner must have configured pre-send margins (M12)"
        );
    });
}
