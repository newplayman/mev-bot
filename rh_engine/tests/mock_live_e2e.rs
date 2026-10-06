//! End-to-end mock-live tests for `rh-engine run` (P3-C3c), `--features test-mock` (debug profile only).
//!
//! The REAL `run_engine` is started in-process against loopback fixtures:
//!   * a fake Nitro node WebSocket (eth_blockNumber / eth_subscribe acks, no logs),
//!   * a fake JSON-RPC HTTP node (FixtureRpc role: eth_blockNumber, eth_gasPrice),
//!   * a real UDS ctl.sock driven by the fake Python client (`rh_submit/tests/fake_ctl_client.py`) or, for
//!     refusal paths, a Rust client speaking the same ctl v0.3 lines,
//!   * the internal loopback MockTlsServer sequencer (its received bytes are compared with what was signed).
//!
//! HONEST SCOPE: the corpus that makes the Pipeline emit an order is not available offline, so orders enter the
//! order path through the test-mock-only `--test-inject-orders` hook (golden-derived, Pipeline-shaped: floats as
//! hex-float strings). Everything after the Pipeline (adapter -> Gate -> sign -> journal -> send -> outcome ->
//! outcome_ack) is the production code path.
#![cfg(feature = "test-mock")]
#![recursion_limit = "256"]

use clap::Parser;
use rh_ctl::journal::PresendJournal;
use rh_engine::runner::{run_engine, RunArgs};
use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::os::unix::fs::PermissionsExt;
use std::os::unix::net::UnixStream;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant, SystemTime};
use tempfile::{tempdir, TempDir};
use tiny_keccak::{Hasher, Keccak};

const HEAD: u64 = 80_507_010;
const GAS_PRICE: u64 = 20_126_000;

#[derive(Parser)]
struct W {
    #[command(flatten)]
    a: RunArgs,
}

// ------------------------------------------------------------------ fixtures

fn spawn_fake_rpc(stop: Arc<AtomicBool>) -> String {
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    l.set_nonblocking(true).unwrap();
    let url = format!("http://127.0.0.1:{}", l.local_addr().unwrap().port());
    std::thread::spawn(move || {
        while !stop.load(Ordering::Relaxed) {
            match l.accept() {
                Ok((s, _)) => {
                    let stop2 = stop.clone();
                    std::thread::spawn(move || serve_rpc_conn(s, stop2));
                }
                Err(_) => std::thread::sleep(Duration::from_millis(5)),
            }
        }
    });
    url
}

fn serve_rpc_conn(mut s: TcpStream, stop: Arc<AtomicBool>) {
    let _ = s.set_nonblocking(false);
    let _ = s.set_read_timeout(Some(Duration::from_millis(200)));
    let mut r = BufReader::new(s.try_clone().unwrap());
    while !stop.load(Ordering::Relaxed) {
        let mut line = String::new();
        let mut clen = 0usize;
        match r.read_line(&mut line) {
            Ok(0) => return,
            Ok(_) => {}
            Err(e) if e.kind() == std::io::ErrorKind::WouldBlock || e.kind() == std::io::ErrorKind::TimedOut => continue,
            Err(_) => return,
        }
        loop {
            let mut h = String::new();
            if r.read_line(&mut h).unwrap_or(0) == 0 {
                return;
            }
            let t = h.trim();
            if t.is_empty() {
                break;
            }
            if let Some((k, v)) = t.split_once(':') {
                if k.trim().eq_ignore_ascii_case("content-length") {
                    clen = v.trim().parse().unwrap_or(0);
                }
            }
        }
        let mut body = vec![0u8; clen];
        if r.read_exact(&mut body).is_err() {
            return;
        }
        let req: Value = serde_json::from_slice(&body).unwrap_or(Value::Null);
        let reply = |req: &Value| -> Value {
            let id = req.get("id").cloned().unwrap_or(json!(1));
            let result = match req.get("method").and_then(|m| m.as_str()) {
                Some("eth_blockNumber") => json!(format!("0x{:x}", HEAD)),
                Some("eth_gasPrice") => json!(format!("0x{:x}", GAS_PRICE)),
                _ => Value::Null,
            };
            json!({"jsonrpc":"2.0","id":id,"result":result})
        };
        let out = if let Some(arr) = req.as_array() {
            Value::Array(arr.iter().map(reply).collect())
        } else {
            reply(&req)
        };
        let out = out.to_string();
        let resp = format!(
            "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: keep-alive\r\n\r\n{}",
            out.len(),
            out
        );
        if s.write_all(resp.as_bytes()).is_err() {
            return;
        }
    }
}

fn spawn_fake_node_ws(stop: Arc<AtomicBool>) -> String {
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
                    std::thread::spawn(move || {
                        let Ok(mut ws) = tungstenite::accept(s) else { return };
                        while !stop2.load(Ordering::Relaxed) {
                            match ws.read() {
                                Ok(tungstenite::Message::Text(t)) => {
                                    let v: Value = serde_json::from_str(&t).unwrap_or(Value::Null);
                                    let id = v.get("id").cloned().unwrap_or(json!(0));
                                    let res = if v["method"] == "eth_blockNumber" {
                                        json!(format!("0x{:x}", HEAD))
                                    } else {
                                        json!("0xabc123")
                                    };
                                    let _ = ws.send(tungstenite::Message::Text(
                                        json!({"jsonrpc":"2.0","id":id,"result":res}).to_string(),
                                    ));
                                }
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

/// Fake sequencer feed: sends the first real captured feed frame (rh_hotpath fixture) once per connection.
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

fn hexf(f: f64) -> String {
    rh_replay::types::format_hex_float(f)
}

/// Golden-derived order in the Pipeline's oracle form (hex-float strings, js-safe ints, Pipeline-only fields).
fn pipeline_shaped_order(pool_b: &str) -> Value {
    let path = Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap()
        .join("tools/live/golden/p2_golden_15dbb6e.jsonl");
    let text = std::fs::read_to_string(path).expect("golden file");
    let rec: Value = text
        .lines()
        .filter(|l| !l.trim().is_empty())
        .map(|l| serde_json::from_str::<Value>(l).unwrap())
        .find(|r| r["expected"] == "ok")
        .expect("golden ok record");
    let mut o = rec["inputs"]["order"].clone();
    let m = o.as_object_mut().unwrap();
    if let Some(Value::Number(n)) = m.get("excess_bps").cloned() {
        m.insert("excess_bps".into(), json!(hexf(n.as_f64().unwrap())));
    }
    if let Some(Value::Number(n)) = m.get("quote_raw_gross_profit_quote_units").cloned() {
        m.insert("quote_raw_gross_profit_quote_units".into(), json!(n.to_string()));
    }
    m.insert("eth_price_usd_used".into(), json!(hexf(2705.0)));
    m.insert("quote_block_number_used".into(), json!(80_507_000u64));
    m.insert("detected_at_block".into(), json!(80_507_000u64));
    m.insert("pool_cheap".into(), json!("0x1111111111111111111111111111111111111111"));
    m.insert("pool_expensive".into(), json!(pool_b));
    m.insert("signal_log_index".into(), json!(7));
    m.insert("tax_status".into(), json!("KNOWN"));
    m.insert("tax_cost_usd".into(), json!("0x0p+0"));
    o
}

struct Env {
    tmp: TempDir,
    state_dir: PathBuf,
    diag_dir: PathBuf,
    sock: PathBuf,
    stop: Arc<AtomicBool>,
    fixture_stop: Arc<AtomicBool>,
    args: Vec<String>,
}

impl Env {
    fn new(mode: &str, extra: &[(&str, String)]) -> Self {
        let tmp = tempdir().unwrap();
        std::fs::set_permissions(tmp.path(), std::fs::Permissions::from_mode(0o700)).unwrap();
        let d = tmp.path();
        let state_dir = d.join("state");
        let diag_dir = d.join("diag");
        let sock = d.join("ctl.sock");
        let fixture_stop = Arc::new(AtomicBool::new(false));
        let rpc = spawn_fake_rpc(fixture_stop.clone());
        let ws = spawn_fake_node_ws(fixture_stop.clone());

        // empty watchlist (no pools => no bootstrap RPC), empty tax cache / pair persistence
        let wl = d.join("watchlist.json");
        std::fs::write(&wl, r#"{"_meta":{"total_pools":0,"total_pairs":0},"v3_onchain_fee_venues":[],"pools":{},"pair_index":[]}"#).unwrap();
        let tax = d.join("tax.json");
        std::fs::write(&tax, r#"{"tax_results":{}}"#).unwrap();
        let pp = d.join("pp.json");
        std::fs::write(&pp, "{}").unwrap();
        let plan = d.join("plan.json");
        std::fs::write(&plan, r#"{"executor_version":"v2","min_effective_excess_bps":3.0,"v2_guard_band":"profit_band","v2_guard_residual_cap":"on","v2_guard_residual_gas":"once"}"#).unwrap();

        let mut args: Vec<String> = vec![
            "rh-engine".into(),
            "--mode".into(),
            mode.into(),
            "--ctl-sock".into(),
            sock.display().to_string(),
            "--state-dir".into(),
            state_dir.display().to_string(),
            "--diag-dir".into(),
            diag_dir.display().to_string(),
            "--node-ws".into(),
            ws,
            "--rpc-url".into(),
            rpc,
            "--watchlist".into(),
            wl.display().to_string(),
            "--tax-cache".into(),
            tax.display().to_string(),
            "--pair-persistence".into(),
            pp.display().to_string(),
            "--plan-config".into(),
            plan.display().to_string(),
            "--run-id".into(),
            "e2e".into(),
            "--num-workers".into(),
            "1".into(),
            "--synthetic-outcome-delay-ms".into(),
            "100".into(),
        ];
        if mode == "mock-live" || mode == "mock_live" {
            args.push("--eth-usd-start".into());
            args.push("2705.0".into());
        }
        for (k, v) in extra {
            args.push(k.to_string());
            args.push(v.clone());
        }
        Env {
            tmp,
            state_dir,
            diag_dir,
            sock,
            stop: Arc::new(AtomicBool::new(false)),
            fixture_stop,
            args,
        }
    }

    fn write_orders(&self, orders: &[Value]) -> String {
        let p = self.tmp.path().join("inject.jsonl");
        let body: Vec<String> = orders.iter().map(|o| o.to_string()).collect();
        std::fs::write(&p, body.join("\n")).unwrap();
        p.display().to_string()
    }

    fn start(&mut self) -> std::thread::JoinHandle<anyhow::Result<Value>> {
        let w = W::try_parse_from(self.args.clone()).expect("parse RunArgs");
        let stop = self.stop.clone();
        std::thread::spawn(move || run_engine(w.a, stop))
    }

    fn wait_sock(&self) {
        let t0 = Instant::now();
        while !self.sock.exists() {
            assert!(t0.elapsed() < Duration::from_secs(20), "ctl.sock never appeared");
            std::thread::sleep(Duration::from_millis(20));
        }
        std::thread::sleep(Duration::from_millis(100));
    }

    fn finish(&self, h: std::thread::JoinHandle<anyhow::Result<Value>>) -> Value {
        self.stop.store(true, Ordering::SeqCst);
        let v = h.join().expect("engine thread").expect("run_engine ok");
        self.fixture_stop.store(true, Ordering::SeqCst);
        v
    }
}

fn keccak_hex(bytes: &[u8]) -> String {
    let mut k = Keccak::v256();
    k.update(bytes);
    let mut out = [0u8; 32];
    k.finalize(&mut out);
    format!("0x{}", hex::encode(out))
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
            f(&wd_clone);
            wd_clone.done.store(true, Ordering::Release);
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
        c.handshake();
        let refused = c.expect("refused", 15_000);
        assert_eq!(refused["reason"], "refuse_mode");
        let sum = env.finish(h);
        assert_eq!(sum["orders_sent"], 0, "{sum}");
        assert_eq!(sum["orders_refused_by_mode"], 1, "{sum}");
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
        let mut env = Env::new("mock-live", &[]);
        let wl = env.tmp.path().join("wl.json");
        std::fs::write(&wl, r#"["0x1111111111111111111111111111111111111111", "0x3333333333333333333333333333333333333333"]"#).unwrap();
        env.args.push("--pool-whitelist".into());
        env.args.push(wl.display().to_string());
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

/// N2: a REAL Pipeline order from rh_replay (carrying pool_state_cheap_pre_quote and
/// pool_state_expensive_pre_quote, but WITHOUT pre-existing guard_observed / guard_status)
/// passes through the adapter to a signed tx in mock-live.
#[test]
fn test_e2e_mock_live_real_pipeline_order_from_rh_replay() {
    run_with_watchdog("test_e2e_mock_live_real_pipeline_order_from_rh_replay", Duration::from_secs(15), |_wd| {
        let mut env = Env::new("mock-live", &[]);

        let pool_cheap = "0x1111111111111111111111111111111111111111";
        let pool_expensive = "0x2222222222222222222222222222222222222222";
        let leg_a = "0x00000000000000000000000000000000000000000000000000000000000000020000000000000000000000001111111111111111111111111111111111111111000000000000000000000000000000000000000000000000000000000000001e";
        let leg_b = "0x2222222222222222222222222222222222222222";

        let order = json!({
            "arb_executor_v1_calldata": "0x5e24f239",
            "arb_plan": {
                "amountIn": "100000000",
                "direction": 1,
                "legA": leg_a,
                "legB": leg_b,
                "tokenBase": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
                "tokenQuote": "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
            },
            "arbplan_error": "",
            "base_fee_wei_source": "eth_gasPrice",
            "coalesced_count": 0,
            "detected_at_block": HEAD,
            "detected_at_utc": hexf(SystemTime::now().duration_since(SystemTime::UNIX_EPOCH).unwrap().as_secs_f64()),
            "direction": 1,
            "est_net_profit_usd": hexf(5.0),
            "eth_price_usd_used": hexf(2705.0),
            "excess_bps": hexf(25.0),
            "exec_sim_arb_v4_calldata": "",
            "exec_sim_arb_v4_target": "",
            "fee_source_cheap": "onchain",
            "fee_source_expensive": "onchain",
            "fee_status": "VERIFIED",
            "fee_status_cheap": "VERIFIED",
            "fee_status_expensive": "VERIFIED",
            "flashloan_amount_wei": "100000000",
            "flashloan_asset": "USDG",
            "flashloan_cap_wei": "10000000000",
            "gap_bps": hexf(30.0),
            "gas_cost_usd": hexf(0.05),
            "gas_estimate_units": 474834,
            "gas_price_wei": GAS_PRICE,
            "gas_source": "incumbent",
            "gross_profit_usd": hexf(5.05),
            "hurdle_bps": hexf(5.0),
            "is_hooked_cheap": false,
            "is_hooked_expensive": false,
            "l1_fee_modeled": false,
            "l1_fee_usd": "0x0p+0",
            "lag_at_quote_raw": 0,
            "lag_at_signal_raw": 0,
            "lag_blocks_at_quote": 0,
            "lag_blocks_at_signal": 0,
            "local_window_age_blocks": 0,
            "notes": "",
            "pair_token0": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            "pair_token1": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            "pool_cheap": pool_cheap,
            "pool_expensive": pool_expensive,
            "pool_state_cheap_pre_quote": {
                "block_number": HEAD,
                "log_index": 7,
                "logs_in_block": 1,
                "pool": pool_cheap,
                "price": hexf(1.0),
                "reserve0": "10000000000000000000",
                "reserve1": "30000000000",
                "venue": "v2"
            },
            "pool_state_expensive_pre_quote": {
                "block_number": HEAD,
                "log_index": 7,
                "logs_in_block": 1,
                "pool": pool_expensive,
                "price": hexf(1.0),
                "sqrt_price_x96": "4000000000000000000000000",
                "venue": "v3"
            },
            "quote_block_number_used": HEAD,
            "quote_block_ref_mode": "hash",
            "quote_calldata": "",
            "quote_mode": "local2",
            "quote_model_cheap": 1,
            "quote_model_expensive": 2,
            "quote_raw_gross_profit_quote_units": "500000",
            "quote_raw_leg1_out": "100000000",
            "quote_raw_leg2_out": "100500000",
            "quote_scheduler": "fifo",
            "quote_source": "local2",
            "ru_degrade_level_at_detection": 0,
            "run_id": "oracle_replay",
            "run_mode": "replay",
            "schema_version": "r16-shadow0/1.0",
            "signal_log_index": 7,
            "size_asset": "USDG",
            "size_in_wei": "100000000",
            "state_block_cheap": HEAD,
            "state_block_expensive": HEAD,
            "submit_latency_ms_assumed": "0x1.8p+3",
            "target_block": HEAD,
            "tax_cost_usd": "0x0p+0",
            "tax_deficit_bps_cheap": "0x0p+0",
            "tax_deficit_bps_expensive": "0x0p+0",
            "tax_model": "CONSERVATIVE_BOTH_LEGS",
            "tax_status": "KNOWN",
            "trigger_block": HEAD,
            "venue_cheap": "v2",
            "venue_expensive": "v3",
            "verify_attempted": false,
            "verify_reason": "",
            "verify_state_basis_mismatch_possible": false,
            "warmup": false
        });

        assert!(order.get("guard_observed").is_none());
        assert!(order.get("guard_status").is_none());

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
        assert_eq!(sum["orders_sent"], 1, "{sum}");
        assert_eq!(sum["orders_refused"], 0, "{sum}");

        let recv = sum["mock_sequencer_received_hex"].as_array().unwrap();
        assert_eq!(recv.len(), 1, "exactly one tx reached mock sequencer: {sum}");
        let rec = &sum["sent_records"][0];
        let tx_hash = rec["tx_hash"].as_str().unwrap();
        let raw = hex::decode(rec["raw_tx_hex"].as_str().unwrap()).unwrap();
        assert_eq!(keccak_hex(&raw), tx_hash);
    });
}

