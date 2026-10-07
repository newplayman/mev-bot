//! Joint mock-live check against the accepted fix7 Python bridge checkout.
//! Run with `RH_BRIDGE_DIR=... cargo test --features test-mock --test joint_bridge_e2e -- --ignored --test-threads=1`.
#![cfg(feature = "test-mock")]
#![allow(dead_code, unused_imports, unused_attributes)]

#[path = "common/joint_support.rs"]
mod joint_support;

use joint_support::{keccak_hex, pipeline_shaped_order, Env};
use serde_json::Value;
use std::fs::{self, File};
use std::io::{BufRead, BufReader, Write};
use std::os::unix::net::{UnixListener, UnixStream};
use std::sync::mpsc;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::Ordering;
use std::thread;
use std::time::{Duration, Instant};

const EXECUTOR: &str = "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D";

fn bridge_dir() -> PathBuf {
    PathBuf::from(std::env::var_os("RH_BRIDGE_DIR").unwrap_or_else(|| {
        std::ffi::OsString::from("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-bridge-355bf05")
    }))
}

fn python() -> String {
    std::env::var("RH_BRIDGE_PYTHON").unwrap_or_else(|_| "python3".to_string())
}

fn write_test_limits(path: &Path) {
    fs::write(path, "[meta]\napproved_by_user = true\n\n[governor]\nmax_borrow_wei_per_trade = { WETH = 10000000000000000000, USDG = 10000000000, USDC = 10000000000 }\nmax_gas_wei_per_trade = 50000000000000000\nmax_gas_wei_per_day = 100000000000000000\nmax_loss_usd_per_day = 100.0\nmax_consecutive_failures = 3\ntotal_stop_loss_usd = 100.0\nstop_loss_baseline_usd = 100.0\nmin_eoa_balance_wei = 1\nday_boundary_tz = \"UTC\"\nreservation_ttl_seconds = 120.0\ninflight_worst_loss_usd_default = 0.0\n\n[plan]\ngas_limit_est = 700000\ngas_buffer = 1.5\ntarget_net_usd = 0.03\nslack_blocks = 25\nslack_seconds = 3\nallow_hooked_v4 = false\nallow_algebra = false\n").unwrap();
}

fn assert_bridge_isolated(root: &Path, ctl: &Path, state: &Path, limits: &Path, rpc: &str, out: &Path) {
    for path in [ctl, state, limits, out] {
        assert!(path.starts_with(root), "bridge path escaped test tempdir: {}", path.display());
    }
    assert!(rpc.starts_with("http://127.0.0.1:") || rpc.starts_with("http://localhost:"), "non-loopback bridge RPC: {rpc}");
}

#[allow(clippy::too_many_arguments)]
fn spawn_mock_bridge(root: &Path, bridge: &Path, ctl: &Path, state: &Path, limits: &Path, rpc: &str, out: &Path, log: &Path) -> ChildGuard {
    assert_bridge_isolated(root, ctl, state, limits, rpc, out);
    fs::create_dir_all(state.join("governor")).unwrap();
    let file = File::create(log).unwrap();
    ChildGuard(Command::new(python())
        .current_dir(bridge)
        .arg(bridge.join("tools/live/hotpath_bridge.py"))
        .args(["--ctl-sock", ctl.to_str().unwrap(), "--state-dir", state.to_str().unwrap(),
            "--limits-file", limits.to_str().unwrap(), "--read-rpc-url", rpc, "--out-dir", out.to_str().unwrap(),
            "--executor-address", EXECUTOR, "--max-spend-wei", "100000000000000000", "--max-gas-wei-per-order", "50000000000000000",
            "--governor-live-trading-config-flag",
            "--grant-leases", "--accept-mock-live"])
        .env("LIVE_TRADING", "1")
        .stdout(Stdio::from(file.try_clone().unwrap()))
        .stderr(Stdio::from(file))
        .spawn().expect("spawn isolated mock-live bridge"))
}

fn wait_for(path: &Path, needle: &str, timeout: Duration, child: &mut ChildGuard) -> String {
    let until = Instant::now() + timeout;
    while Instant::now() < until {
        let text = fs::read_to_string(path).unwrap_or_default();
        if text.contains(needle) {
            return text;
        }
        if let Some(status) = child.0.try_wait().expect("poll bridge child") {
            let details = [path.parent().map(|p| p.join("bridge.log")), path.parent().and_then(Path::parent).map(|p| p.join("bridge.log"))]
                .into_iter().flatten().find_map(|p| fs::read_to_string(p).ok()).unwrap_or_default();
            panic!("FAILED bridge exited before {needle}: {status}; log: {}", details.replace('\n', " | "));
        }
        thread::sleep(Duration::from_millis(20));
    }
    let text = fs::read_to_string(path).unwrap_or_default();
    let details = [path.parent().map(|p| p.join("bridge.log")), path.parent().and_then(Path::parent).map(|p| p.join("bridge.log"))]
        .into_iter().flatten().find_map(|p| fs::read_to_string(p).ok()).unwrap_or_default();
    let event_summary: Vec<String> = text.lines().filter_map(|line| serde_json::from_str::<Value>(line).ok()).map(|event| {
        let msg = &event["msg"];
        format!("{}:{}:{}", event["kind"].as_str().unwrap_or("?"), event["reason"].as_str().or_else(|| event["alert"].as_str()).unwrap_or(""), msg["type"].as_str().unwrap_or(""))
    }).collect();
    let engine_events = path.parent().and_then(Path::parent).map(|p| p.join("state/events.jsonl"));
    let engine_summary = engine_events.map(|p| json_lines(&p)).unwrap_or_default();
    let ctl_trace = path.parent().and_then(Path::parent).map(|p| p.join("state/ctl_trace.jsonl"));
    let trace_summary = ctl_trace.map(|p| json_lines(&p)).unwrap_or_default();
    panic!("timed out waiting for {needle} in {}; bridge_events={event_summary:?}; engine_events={engine_summary:?}; ctl_trace={trace_summary:?}; bridge log: {}", path.display(), details.replace('\n', " | ").chars().rev().take(3000).collect::<String>().chars().rev().collect::<String>());
}

fn wait_for_event(
    path: &Path,
    timeout: Duration,
    child: &mut ChildGuard,
    predicate: impl Fn(&Value) -> bool,
) -> Vec<Value> {
    let until = Instant::now() + timeout;
    while Instant::now() < until {
        let text = fs::read_to_string(path).unwrap_or_default();
        let events: Vec<Value> = text.lines().filter_map(|line| serde_json::from_str(line).ok()).collect();
        if events.iter().any(&predicate) {
            return events;
        }
        if let Some(status) = child.0.try_wait().expect("poll bridge child") {
            panic!("bridge exited before structured event in {}: {status}; events={events:?}", path.display());
        }
        thread::sleep(Duration::from_millis(20));
    }
    let text = fs::read_to_string(path).unwrap_or_default();
    panic!("timed out waiting for structured event in {}; complete events={:?}", path.display(), text.lines().filter_map(|line| serde_json::from_str::<Value>(line).ok()).collect::<Vec<_>>());
}

fn wait_for_json(path: &Path, timeout: Duration) -> Value {
    let until = Instant::now() + timeout;
    while Instant::now() < until {
        if let Ok(text) = fs::read_to_string(path) {
            if let Ok(value) = serde_json::from_str::<Value>(text.trim()) {
                return value;
            }
        }
        thread::sleep(Duration::from_millis(10));
    }
    panic!("timed out waiting for structured test observation at {}", path.display());
}

struct ChildGuard(std::process::Child);

impl Drop for ChildGuard {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

fn json_lines(path: &Path) -> Vec<Value> {
    fs::read_to_string(path)
        .unwrap_or_default()
        .lines()
        .filter_map(|line| serde_json::from_str(line).ok())
        .collect()
}

fn spawn_version_proxy(proxy_path: PathBuf, engine_path: PathBuf) -> thread::JoinHandle<()> {
    let listener = UnixListener::bind(proxy_path).expect("bind version proxy UDS");
    thread::spawn(move || {
        let (mut bridge_side, _) = listener.accept().expect("accept bridge proxy connection");
        let engine_side = UnixStream::connect(engine_path).expect("connect proxy to engine UDS");
        let mut bridge_reader = bridge_side.try_clone().unwrap();
        let mut engine_writer = engine_side.try_clone().unwrap();
        thread::spawn(move || { let _ = std::io::copy(&mut bridge_reader, &mut engine_writer); });
        let mut reader = BufReader::new(engine_side);
        let mut line = String::new();
        while reader.read_line(&mut line).unwrap_or(0) > 0 {
            if let Ok(mut value) = serde_json::from_str::<Value>(line.trim()) {
                if value["type"] == "hello" { value["version"] = Value::String("0.4".to_string()); }
                if writeln!(bridge_side, "{value}").and_then(|_| bridge_side.flush()).is_err() {
                    break;
                }
            }
            line.clear();
        }
    })
}

fn spawn_drop_ack_proxy(proxy_path: PathBuf, engine_path: PathBuf) -> (mpsc::Receiver<()>, thread::JoinHandle<()>) {
    let listener = UnixListener::bind(proxy_path).expect("bind drop-ack proxy UDS");
    let (tx, rx) = mpsc::channel();
    let join = thread::spawn(move || {
        let (bridge_side, _) = listener.accept().expect("accept bridge proxy connection");
        let mut engine_side = UnixStream::connect(engine_path).expect("connect proxy to engine UDS");
        let mut engine_reader = BufReader::new(engine_side.try_clone().unwrap());
        let mut bridge_writer = bridge_side.try_clone().unwrap();
        let forward = thread::spawn(move || {
            let mut line = String::new();
            while engine_reader.read_line(&mut line).unwrap_or(0) > 0 {
                if bridge_writer.write_all(line.as_bytes()).is_err() { break; }
                line.clear();
            }
        });
        let mut bridge_reader = BufReader::new(bridge_side.try_clone().unwrap());
        let mut line = String::new();
        while bridge_reader.read_line(&mut line).unwrap_or(0) > 0 {
            if serde_json::from_str::<Value>(line.trim()).map(|v| v["type"] == "outcome_ack").unwrap_or(false) {
                let _ = tx.send(());
                break;
            }
            if engine_side.write_all(line.as_bytes()).is_err() { break; }
            line.clear();
        }
        drop(bridge_reader);
        drop(bridge_side);
        drop(engine_side);
        let _ = forward.join();
    });
    (rx, join)
}

fn spawn_recovery_proxy(
    proxy_path: PathBuf,
    engine_path: PathBuf,
    drop_ack: bool,
) -> (mpsc::Receiver<(String, String)>, thread::JoinHandle<()>) {
    let listener = UnixListener::bind(proxy_path).expect("bind recovery proxy UDS");
    let (tx, rx) = mpsc::channel();
    let join = thread::spawn(move || {
        let (bridge, _) = listener.accept().expect("accept bridge recovery connection");
        let mut engine = UnixStream::connect(engine_path).expect("connect recovery proxy to engine");
        let mut engine_reader = BufReader::new(engine.try_clone().unwrap());
        let mut bridge_writer = bridge.try_clone().unwrap();
        let tx_engine = tx.clone();
        let forward = thread::spawn(move || {
            let mut line = String::new();
            while engine_reader.read_line(&mut line).unwrap_or(0) > 0 {
                if let Ok(v) = serde_json::from_str::<Value>(line.trim()) {
                    if v["type"] == "hello" || v["type"] == "order_outcome" {
                        let _ = tx_engine.send((v["type"].as_str().unwrap_or("").to_string(), line.clone()));
                    }
                }
                if bridge_writer.write_all(line.as_bytes()).is_err() { break; }
                line.clear();
            }
        });
        let mut bridge_reader = BufReader::new(bridge.try_clone().unwrap());
        let mut line = String::new();
        while bridge_reader.read_line(&mut line).unwrap_or(0) > 0 {
            let ty = serde_json::from_str::<Value>(line.trim()).ok().and_then(|v| v["type"].as_str().map(str::to_string));
            if ty.as_deref() == Some("outcome_ack") {
                let _ = tx.send(("outcome_ack".to_string(), line.clone()));
                if drop_ack { break; }
            }
            if engine.write_all(line.as_bytes()).is_err() { break; }
            line.clear();
        }
        drop(bridge_reader);
        drop(bridge);
        drop(engine);
        let _ = forward.join();
    });
    (rx, join)
}

fn recv_proxy_type(rx: &mpsc::Receiver<(String, String)>, expected: &str) -> String {
    let until = Instant::now() + Duration::from_secs(20);
    loop {
        let left = until.saturating_duration_since(Instant::now());
        assert!(!left.is_zero(), "timed out waiting for proxy frame {expected}");
        let (kind, line) = rx.recv_timeout(left).expect("proxy frame channel");
        if kind == expected { return line; }
    }
}

fn first_unacked_raw(hello: &str) -> String {
    let key = "\"unacked_outcomes\":";
    let array = hello.find(key).expect("hello has unacked_outcomes") + key.len();
    let bytes = hello.as_bytes();
    let mut i = array;
    while bytes.get(i).is_some_and(u8::is_ascii_whitespace) { i += 1; }
    assert_eq!(bytes.get(i), Some(&b'['), "unacked_outcomes is not an array: {hello}");
    i += 1;
    while bytes.get(i).is_some_and(u8::is_ascii_whitespace) { i += 1; }
    let start = i;
    assert_eq!(bytes.get(start), Some(&b'{'), "no unacked outcome in hello: {hello}");
    let mut depth = 0i32;
    let mut quoted = false;
    let mut escaped = false;
    for (offset, &b) in bytes[start..].iter().enumerate() {
        if quoted {
            if escaped { escaped = false; }
            else if b == b'\\' { escaped = true; }
            else if b == b'"' { quoted = false; }
            continue;
        }
        match b {
            b'"' => quoted = true,
            b'{' => depth += 1,
            b'}' => { depth -= 1; if depth == 0 { return hello[start..start + offset + 1].to_string(); } }
            _ => {}
        }
    }
    panic!("unterminated unacked outcome in hello: {hello}");
}

fn wait_for_ack_count(path: &Path, expected: usize) -> String {
    let until = Instant::now() + Duration::from_secs(20);
    loop {
        let text = fs::read_to_string(path).unwrap_or_default();
        let count = text.matches("\"kind\":\"OUTCOME_ACK_SENT\"").count();
        if count >= expected { return text; }
        assert!(Instant::now() < until, "expected {expected} bridge ack logs, got {count}: {text}");
        thread::sleep(Duration::from_millis(20));
    }
}

fn assert_balance_rejected(mode: u8, expected_event: &str, expected_reason: &str, name: &str) {
    let bridge = bridge_dir();
    let mut env = Env::new("mock-live", &[]);
    env.set_rpc_balance_mode(mode);
    let root = env.tmp.path().to_path_buf();
    let state = root.join(format!("{name}-state"));
    let out = root.join(format!("{name}-out"));
    let limits = root.join(format!("{name}-limits.toml"));
    let log = out.join("bridge.log");
    fs::create_dir_all(state.join("governor")).unwrap();
    fs::create_dir_all(&out).unwrap();
    write_test_limits(&limits);
    let rpc = env.args.windows(2).find(|pair| pair[0] == "--rpc-url").unwrap()[1].clone();
    assert_bridge_isolated(&root, &env.sock, &state, &limits, &rpc, &out);
    let order = env.write_orders(&[pipeline_shaped_order("0x2222222222222222222222222222222222222222")]);
    env.args.extend(["--test-inject-orders".into(), order]);
    let engine = env.start();
    env.wait_sock();
    let file = File::create(&log).unwrap();
    let mut child = ChildGuard(Command::new(python()).current_dir(&bridge)
        .arg(bridge.join("tools/live/hotpath_bridge.py"))
        .args(["--ctl-sock", env.sock.to_str().unwrap(), "--state-dir", state.to_str().unwrap(),
            "--limits-file", limits.to_str().unwrap(), "--read-rpc-url", &rpc, "--out-dir", out.to_str().unwrap(),
            "--executor-address", EXECUTOR, "--governor-live-trading-config-flag",
            "--grant-leases", "--accept-mock-live"])
        .env("LIVE_TRADING", "1")
        .stdout(Stdio::from(file.try_clone().unwrap())).stderr(Stdio::from(file))
        .spawn().expect("spawn isolated balance-negative bridge"));
    let events = wait_for(&out.join("bridge_events.jsonl"), expected_reason, Duration::from_secs(12), &mut child);
    assert!(events.contains(expected_event), "missing refusal event {expected_event}: {events}");
    assert!(events.contains(expected_reason), "missing refusal reason {expected_reason}: {events}");
    drop(child);
    let summary = env.finish(engine);
    assert_eq!(summary["orders_sent"], 0, "balance refusal must block engine sends: {summary}");
    assert_eq!(summary["mock_sequencer_received_hex"].as_array().unwrap().len(), 0,
        "balance refusal reached mock sequencer: {summary}");
}

/// EOA balance below the file-configured floor refuses the lease and sends nothing.
#[test]
#[ignore = "requires RH_BRIDGE_DIR pointing at accepted bridge fix7; mock only"]
fn jg_balance_below_floor_refuses_lease() {
    assert_balance_rejected(2, "LEASE_EVALUATE_REJECTED", "EOA_BALANCE_BELOW_FLOOR", "jg-low-balance");
}

/// An eth_getBalance RPC error fails closed before the engine can send.
#[test]
#[ignore = "requires RH_BRIDGE_DIR pointing at accepted bridge fix7; mock only"]
fn jh_balance_rpc_error_refuses_lease() {
    assert_balance_rejected(1, "LEASE_NOT_GRANTED", "EOA_BALANCE_RPC_ERROR", "jh-balance-rpc-error");
}

/// JA: the accepted bridge grants a lease, receives one engine-signed mock tx,
/// settles the loopback receipt, and acknowledges the durable engine outcome.
#[test]
#[ignore = "requires RH_BRIDGE_DIR pointing at accepted bridge fix7; mock only"]
fn ja_real_bridge_full_chain() {
    let bridge = bridge_dir();
    let script = bridge.join("tools/live/hotpath_bridge.py");
    assert!(script.is_file(), "missing accepted bridge entry: {}", script.display());

    let mut env = Env::new("mock-live", &[]);
    let root = env.tmp.path().to_path_buf();
    let state = root.join("bridge-state");
    let out = root.join("bridge-out");
    let limits = root.join("TEST-live-limits.toml");
    let log = root.join("bridge.log");
    // The file-backed governor paths are rooted in the bridge's isolated state/governor directory.
    fs::create_dir_all(state.join("governor")).unwrap();
    fs::write(
        &limits,
        "[meta]\napproved_by_user = true\n\n[governor]\nmax_borrow_wei_per_trade = { WETH = 10000000000000000000, USDG = 10000000000, USDC = 10000000000 }\nmax_gas_wei_per_trade = 50000000000000000\nmax_gas_wei_per_day = 100000000000000000\nmax_loss_usd_per_day = 100.0\nmax_consecutive_failures = 3\ntotal_stop_loss_usd = 100.0\nstop_loss_baseline_usd = 100.0\nmin_eoa_balance_wei = 1\nday_boundary_tz = \"UTC\"\nreservation_ttl_seconds = 120.0\ninflight_worst_loss_usd_default = 0.0\n\n[plan]\ngas_limit_est = 700000\ngas_buffer = 1.5\ntarget_net_usd = 0.03\nslack_blocks = 25\nslack_seconds = 3\nallow_hooked_v4 = false\nallow_algebra = false\n",
    )
    .unwrap();
    let rpc = env
        .args
        .windows(2)
        .find(|pair| pair[0] == "--rpc-url")
        .expect("engine loopback RPC argument")[1]
        .clone();
    assert_bridge_isolated(&root, &env.sock, &state, &limits, &rpc, &out);

    let order = env.write_orders(&[pipeline_shaped_order(
        "0x2222222222222222222222222222222222222222",
    )]);
    // The separate Python process adds cold-path handshake latency; use the runner's documented hard maximum.
    env.args.extend(["--max-head-age-ms".into(), "1000".into()]);
    env.args.extend(["--test-inject-orders".into(), order]);
    let engine = env.start();
    env.wait_sock();

    let log_file = File::create(&log).unwrap();
    let bridge_args = vec![
        "--ctl-sock".to_string(), env.sock.display().to_string(),
        "--state-dir".to_string(), state.display().to_string(),
        "--limits-file".to_string(), limits.display().to_string(),
        "--read-rpc-url".to_string(), rpc.clone(),
        "--out-dir".to_string(), out.display().to_string(),
        "--executor-address".to_string(), EXECUTOR.to_string(),
        "--max-spend-wei".to_string(), "100000000000000000".to_string(),
        "--max-gas-wei-per-order".to_string(), "50000000000000000".to_string(),
        "--governor-live-trading-config-flag".to_string(),
        "--grant-leases".to_string(), "--accept-mock-live".to_string(),
    ];
    for pair in bridge_args.chunks_exact(2) {
        if matches!(pair[0].as_str(), "--ctl-sock" | "--state-dir" | "--limits-file" | "--out-dir") {
            assert!(Path::new(&pair[1]).starts_with(&root), "bridge argument escaped tempdir: {pair:?}");
        }
    }
    let rpc_arg = bridge_args.iter().position(|arg| arg == "--read-rpc-url").unwrap();
    assert_eq!(bridge_args[rpc_arg + 1], rpc);
    assert!(rpc.starts_with("http://127.0.0.1:") || rpc.starts_with("http://localhost:"));
    let mut bridge_child = ChildGuard(Command::new(python())
        .arg(script)
        .args(&bridge_args)
        .env("LIVE_TRADING", "1")
        .stdout(Stdio::from(log_file.try_clone().unwrap()))
        .stderr(Stdio::from(log_file))
        .spawn()
        .expect("spawn accepted hotpath bridge"));

    // Explicitly enforce the allowed path/network surface before accepting bridge activity.

    let events_path = out.join("bridge_events.jsonl");
    let bridge_events = wait_for(&events_path, "OUTCOME_ACK_SENT", Duration::from_secs(12), &mut bridge_child);
    let sum = env.finish(engine);
    drop(bridge_child);

    assert_eq!(sum["orders_sent"], 1, "engine summary: {sum}");
    let received = sum["mock_sequencer_received_hex"].as_array().unwrap();
    assert_eq!(received.len(), 1, "exactly one request must reach the mock sequencer: {sum}");
    let record = &sum["sent_records"][0];
    assert_eq!(received[0], record["request_hex"], "sequencer bytes differ from engine request: {sum}");
    let tx_hash = record["tx_hash"].as_str().unwrap();
    let raw_tx = hex::decode(record["raw_tx_hex"].as_str().unwrap()).unwrap();
    assert_eq!(keccak_hex(&raw_tx), tx_hash, "signed raw transaction hash mismatch");
    let request = hex::decode(received[0].as_str().unwrap()).unwrap();
    assert!(String::from_utf8_lossy(&request).contains(&hex::encode(&raw_tx)), "sequencer request omitted signed raw transaction");
    assert!(bridge_events.contains("LEASE_GRANTED"), "{bridge_events}");
    let lease_log = bridge_events.lines().find(|line| line.contains("LEASE_GRANTED")).expect("lease grant log");
    assert!(lease_log.contains("295147905179352825856"), "lease grant did not report expected EOA balance: {lease_log}");
    println!("LEASE_FILE_LIMITS {lease_log}");
    assert!(bridge_events.contains("OUTCOME_ACK_SENT"), "{bridge_events}");
    let gov: Value = serde_json::from_slice(
        &fs::read(state.join("governor/governor_state.json")).expect("isolated governor state"),
    )
    .unwrap();
    assert!(state.join("governor/governor_audit.jsonl").is_file(), "file-backed governor audit missing under state dir");
    assert!(state.join("governor").starts_with(&state), "kill-switch parent escaped state dir");
    assert!(!state.join("governor/TRADING_KILL_SWITCH").exists(), "kill switch unexpectedly active");
    assert_eq!(gov["daily_gas_wei_used"], 100000, "bridge accounting: {gov}");
    assert_eq!(bridge_events.matches("\"kind\":\"OUTCOME_ACK_SENT\"").count(), 1, "duplicate bridge ack: {bridge_events}");
    assert!(!bridge_events.contains("OUTCOME_GAS_MISMATCH") && !bridge_events.contains("OUTCOME_DELTAS_MISMATCH"), "receipt mismatch: {bridge_events}");
    let order_id = sum["sent_records"][0]["order_id"].as_str().unwrap();
    let settled: Vec<_> = json_lines(&out.join("runner_orders.jsonl"))
        .into_iter()
        .filter(|row| row["order_id"] == order_id && row["outcome"] == "settled")
        .collect();
    assert_eq!(settled.len(), 1, "bridge must settle this order once: {settled:?}");
    let engine_events = json_lines(&env.state_dir.join("events.jsonl"));
    assert!(engine_events.iter().any(|e| e["tag"] == "outcome_ack"), "no engine ack event: {engine_events:?}");
}

/// JC: lease-less bridge heartbeat must continue without either endpoint timing out.
#[test]
#[ignore = "requires RH_BRIDGE_DIR pointing at accepted bridge fix7; mock only"]
fn jc_lease_less_heartbeat_survives_three_timeouts() {
    let bridge = bridge_dir();
    let mut env = Env::new("mock-live", &[]);
    let root = env.tmp.path().to_path_buf();
    let state = root.join("jc-state");
    let out = root.join("jc-out");
    let limits = root.join("jc-limits.toml");
    let log = root.join("jc-bridge.log");
    fs::create_dir_all(&state).unwrap();
    fs::create_dir_all(&out).unwrap();
    fs::write(&limits, "[meta]\napproved_by_user = true\n\n[governor]\nmax_borrow_wei_per_trade = { WETH = 10000000000000000000, USDG = 10000000000, USDC = 10000000000 }\nmax_gas_wei_per_trade = 50000000000000000\nmax_gas_wei_per_day = 100000000000000000\nmax_loss_usd_per_day = 100.0\nmax_consecutive_failures = 3\ntotal_stop_loss_usd = 100.0\nstop_loss_baseline_usd = 100.0\nmin_eoa_balance_wei = 1\n\n[plan]\ngas_limit_est = 700000\ngas_buffer = 1.5\n").unwrap();
    let rpc = env.args.windows(2).find(|pair| pair[0] == "--rpc-url").unwrap()[1].clone();
    assert!(rpc.starts_with("http://127.0.0.1:"));
    assert_bridge_isolated(&root, &env.sock, &state, &limits, &rpc, &out);
    let engine = env.start();
    env.wait_sock();
    let file = File::create(log).unwrap();
    let mut child = ChildGuard(Command::new(python())
        .current_dir(&bridge)
        .arg(bridge.join("tools/live/hotpath_bridge.py"))
        .args(["--ctl-sock", env.sock.to_str().unwrap(), "--state-dir", state.to_str().unwrap(),
            "--limits-file", limits.to_str().unwrap(), "--read-rpc-url", &rpc, "--out-dir", out.to_str().unwrap(),
            "--accept-mock-live"])
        .env_remove("LIVE_TRADING")
        .stdout(Stdio::from(file.try_clone().unwrap()))
        .stderr(Stdio::from(file))
        .spawn().expect("spawn isolated bridge without grant-leases"));
    let events_path = out.join("bridge_events.jsonl");
    let _ = wait_for(&events_path, "HELLO_RECEIVED", Duration::from_secs(10), &mut child);
    thread::sleep(Duration::from_secs(10));
    let events = json_lines(&events_path);
    let tx_heartbeats: Vec<_> = events.iter().filter(|e| e["kind"] == "MSG_TX" && e["msg_type"] == "heartbeat").collect();
    let rx_idle_acks: Vec<_> = events.iter().filter(|e| e["kind"] == "MSG_RX" && e["msg_type"] == "lease_ack" && e["msg"]["lease_id"].is_null()).collect();
    assert!(tx_heartbeats.len() >= 6, "expected lease-less heartbeat frames over >=3x timeout, got {}: {events:?}", tx_heartbeats.len());
    assert!(rx_idle_acks.len() >= 6, "expected matching null-lease acknowledgements, got {}: {events:?}", rx_idle_acks.len());
    assert!(!events.iter().any(|e| e.to_string().contains("HEARTBEAT_TIMEOUT") || e.to_string().contains("RUST_SILENT")), "heartbeat timeout surfaced: {events:?}");
    let summary = env.finish(engine);
    drop(child);
    assert_eq!(summary["orders_sent"], 0, "heartbeat-only case must remain order-free: {summary}");
}

/// JD: a local proxy mutates hello.version and the accepted bridge must fail closed before sending.
#[test]
#[ignore = "requires RH_BRIDGE_DIR pointing at accepted bridge fix7; mock only"]
fn jd_wrong_hello_version_fails_closed() {
    let bridge = bridge_dir();
    let mut env = Env::new("mock-live", &[]);
    let root = env.tmp.path().to_path_buf();
    let state = root.join("jd-state");
    let out = root.join("jd-out");
    let limits = root.join("jd-limits.toml");
    let log = root.join("jd-bridge.log");
    let proxy = root.join("proxy.sock");
    fs::create_dir_all(&state).unwrap();
    fs::create_dir_all(state.join("governor")).unwrap();
    fs::create_dir_all(&out).unwrap();
    fs::write(&limits, "[meta]\napproved_by_user = true\n\n[governor]\nmax_borrow_wei_per_trade = { WETH = 10000000000000000000, USDG = 10000000000, USDC = 10000000000 }\nmax_gas_wei_per_trade = 50000000000000000\nmax_gas_wei_per_day = 100000000000000000\nmax_loss_usd_per_day = 100.0\nmax_consecutive_failures = 3\ntotal_stop_loss_usd = 100.0\nstop_loss_baseline_usd = 100.0\nmin_eoa_balance_wei = 1\n\n[plan]\ngas_limit_est = 700000\ngas_buffer = 1.5\n").unwrap();
    let rpc = env.args.windows(2).find(|pair| pair[0] == "--rpc-url").unwrap()[1].clone();
    assert!(rpc.starts_with("http://127.0.0.1:"));
    assert_bridge_isolated(&root, &proxy, &state, &limits, &rpc, &out);
    let inject = env.write_orders(&[pipeline_shaped_order("0x2222222222222222222222222222222222222222")]);
    env.args.extend(["--test-inject-orders".into(), inject]);
    let engine = env.start();
    env.wait_sock();
    let proxy_thread = spawn_version_proxy(proxy.clone(), env.sock.clone());
    let file = File::create(log).unwrap();
    let mut child = ChildGuard(Command::new(python())
        .current_dir(&bridge)
        .arg(bridge.join("tools/live/hotpath_bridge.py"))
        .args(["--ctl-sock", proxy.to_str().unwrap(), "--state-dir", state.to_str().unwrap(),
            "--limits-file", limits.to_str().unwrap(), "--read-rpc-url", &rpc, "--out-dir", out.to_str().unwrap(),
            "--accept-mock-live"])
        .env_remove("LIVE_TRADING")
        .stdout(Stdio::from(file.try_clone().unwrap()))
        .stderr(Stdio::from(file))
        .spawn().expect("spawn bridge behind local version proxy"));
    let events_path = out.join("bridge_events.jsonl");
    let events_text = wait_for(&events_path, "HELLO_UNSUPPORTED_VERSION", Duration::from_secs(10), &mut child);
    let summary = env.finish(engine);
    drop(child);
    proxy_thread.join().expect("version proxy thread");
    assert!(events_text.contains("HELLO_REJECTED_VERSION"), "bridge did not reject injected v0.4 hello: {events_text}");
    assert_eq!(summary["orders_sent"], 0, "wrong-version bridge must never permit send: {summary}");
    assert_eq!(summary["mock_sequencer_received_hex"].as_array().unwrap().len(), 0, "mock sequencer received tx despite bad hello");
}

/// JE: disconnect after first outcome_ack is withheld; the queued second order must not reach the sequencer.
#[test]
#[ignore = "requires RH_BRIDGE_DIR pointing at accepted bridge fix7; mock only"]
fn je_bridge_disconnect_stops_queued_sends() {
    let bridge = bridge_dir();
    let mut env = Env::new("mock-live", &[]);
    let root = env.tmp.path().to_path_buf();
    let state = root.join("je-state");
    let out = root.join("je-out");
    let limits = root.join("je-limits.toml");
    let log = root.join("je-bridge.log");
    let proxy = root.join("proxy.sock");
    fs::create_dir_all(state.join("governor")).unwrap();
    fs::create_dir_all(&out).unwrap();
    fs::write(&limits, "[meta]\napproved_by_user = true\n\n[governor]\nmax_borrow_wei_per_trade = { WETH = 10000000000000000000, USDG = 10000000000, USDC = 10000000000 }\nmax_gas_wei_per_trade = 50000000000000000\nmax_gas_wei_per_day = 100000000000000000\nmax_loss_usd_per_day = 100.0\nmax_consecutive_failures = 3\ntotal_stop_loss_usd = 100.0\nstop_loss_baseline_usd = 100.0\nmin_eoa_balance_wei = 1\n\n[plan]\ngas_limit_est = 700000\ngas_buffer = 1.5\n").unwrap();
    let rpc = env.args.windows(2).find(|pair| pair[0] == "--rpc-url").unwrap()[1].clone();
    assert!(rpc.starts_with("http://127.0.0.1:"));
    assert_bridge_isolated(&root, &proxy, &state, &limits, &rpc, &out);
    let mut second = pipeline_shaped_order("0x2222222222222222222222222222222222222222");
    second["signal_log_index"] = serde_json::json!(8);
    let orders = env.write_orders(&[pipeline_shaped_order("0x2222222222222222222222222222222222222222"), second]);
    env.args.extend(["--max-head-age-ms".into(), "1000".into()]);
    env.args.extend(["--test-inject-orders".into(), orders]);
    let engine = env.start();
    env.wait_sock();
    let (ack_rx, proxy_thread) = spawn_drop_ack_proxy(proxy.clone(), env.sock.clone());
    let file = File::create(log).unwrap();
    let mut child = ChildGuard(Command::new(python())
        .current_dir(&bridge)
        .arg(bridge.join("tools/live/hotpath_bridge.py"))
        .args(["--ctl-sock", proxy.to_str().unwrap(), "--state-dir", state.to_str().unwrap(),
            "--limits-file", limits.to_str().unwrap(), "--read-rpc-url", &rpc, "--out-dir", out.to_str().unwrap(),
            "--executor-address", EXECUTOR, "--max-spend-wei", "100000000000000000", "--max-gas-wei-per-order", "50000000000000000",
            "--governor-live-trading-config-flag",
            "--grant-leases", "--accept-mock-live"])
        .env("LIVE_TRADING", "1")
        .stdout(Stdio::from(file.try_clone().unwrap()))
        .stderr(Stdio::from(file))
        .spawn().expect("spawn bridge behind drop-ack proxy"));
    if ack_rx.recv_timeout(Duration::from_secs(20)).is_err() {
        panic!("no outcome_ack observed; bridge status={:?}; bridge events={}; bridge log={}", child.0.try_wait().ok().flatten(),
            fs::read_to_string(out.join("bridge_events.jsonl")).unwrap_or_default(),
            fs::read_to_string(root.join("je-bridge.log")).unwrap_or_default());
    }
    let events_path = out.join("bridge_events.jsonl");
    let bridge_events = wait_for(&events_path, "OUTCOME_ACK_SENT", Duration::from_secs(5), &mut child);
    child.0.kill().unwrap();
    let _ = child.0.wait();
    let until = Instant::now() + Duration::from_secs(5);
    while !fs::read_to_string(env.state_dir.join("events.jsonl")).unwrap_or_default().contains("connection_lost") && Instant::now() < until {
        thread::sleep(Duration::from_millis(20));
    }
    let summary = env.finish(engine);
    proxy_thread.join().expect("drop-ack proxy thread");
    assert_eq!(summary["orders_sent"], 1, "after bridge disconnect only first queued order may be sent: {summary}");
    assert_eq!(summary["mock_sequencer_received_hex"].as_array().unwrap().len(), 1, "second order reached mock sequencer after disconnect: {summary}");
    assert!(fs::read_to_string(env.state_dir.join("events.jsonl")).unwrap_or_default().contains("connection_lost"), "engine did not record disconnect reason");
    assert!(bridge_events.contains("OUTCOME_ACK_SENT"), "bridge did not process first outcome: {bridge_events}");
}

fn recovery_case(restart_engine: bool) {
    let bridge = bridge_dir();
    let mut env = Env::new("mock-live", &[]);
    let root = env.tmp.path().to_path_buf();
    let state = root.join("recovery-state");
    let out = root.join("recovery-out");
    let limits = root.join("recovery-limits.toml");
    let log1 = root.join("bridge-first.log");
    let log2 = root.join("bridge-second.log");
    let proxy = root.join("recovery-proxy.sock");
    fs::create_dir_all(&state).unwrap();
    fs::create_dir_all(&out).unwrap();
    write_test_limits(&limits);
    let rpc = env.args.windows(2).find(|pair| pair[0] == "--rpc-url").unwrap()[1].clone();
    assert!(rpc.starts_with("http://127.0.0.1:") || rpc.starts_with("http://localhost:"));
    assert_bridge_isolated(&root, &proxy, &state, &limits, &rpc, &out);
    let order = env.write_orders(&[pipeline_shaped_order("0x2222222222222222222222222222222222222222")]);
    env.args.extend(["--max-head-age-ms".into(), "1000".into(), "--test-inject-orders".into(), order]);
    let engine1 = env.start();
    env.wait_sock();

    let (rx1, proxy1) = spawn_recovery_proxy(proxy.clone(), env.sock.clone(), true);
    let mut child1 = spawn_mock_bridge(&root, &bridge, &proxy, &state, &limits, &rpc, &out, &log1);
    let outcome1 = recv_proxy_type(&rx1, "order_outcome");
    let _withheld_ack1 = recv_proxy_type(&rx1, "outcome_ack");
    assert!(wait_for_ack_count(&out.join("bridge_events.jsonl"), 1).contains("OUTCOME_ACK_SENT"));
    let _ = child1.0.kill();
    let _ = child1.0.wait();
    proxy1.join().expect("first recovery proxy exit");

    let engine = if restart_engine {
        env.stop.store(true, Ordering::SeqCst);
        let first_summary = engine1.join().expect("first engine process thread").expect("first engine summary");
        assert_eq!(first_summary["orders_sent"], 1, "first engine did not send exactly one tx: {first_summary}");
        // run_engine requests worker shutdown cooperatively; let their Arc-held state-flock owners drain.
        thread::sleep(Duration::from_millis(500));
        let ix = env.args.iter().position(|arg| arg == "--test-inject-orders").expect("inject hook arg");
        env.args.drain(ix..=ix + 1);
        env.stop.store(false, Ordering::SeqCst);
        let engine2 = env.start();
        env.wait_sock();
        engine2
    } else {
        engine1
    };

    let _ = fs::remove_file(&proxy);
    let (rx2, proxy2) = spawn_recovery_proxy(proxy.clone(), env.sock.clone(), false);
    let mut child2 = spawn_mock_bridge(&root, &bridge, &proxy, &state, &limits, &rpc, &out, &log2);
    let hello2 = recv_proxy_type(&rx2, "hello");
    let original = outcome1.trim();
    let resent = first_unacked_raw(&hello2);
    assert_eq!(resent, original, "recovery hello did not resend the original outcome frame byte-identically");
    let _ack2 = recv_proxy_type(&rx2, "outcome_ack");
    let events = wait_for_ack_count(&out.join("bridge_events.jsonl"), 2);
    let second_summary = env.finish(engine);
    let _ = child2.0.kill();
    let _ = child2.0.wait();
    proxy2.join().expect("second recovery proxy exit");

    assert_eq!(second_summary["mock_sequencer_received_hex"].as_array().unwrap().len(), usize::from(!restart_engine), "unexpected additional tx after recovery: {second_summary}");
    let governor: Value = serde_json::from_slice(&fs::read(state.join("governor/governor_state.json")).unwrap()).unwrap();
    assert_eq!(governor["daily_gas_wei_used"], 100000, "duplicate accounting after bridge recovery: {governor}");
    assert_eq!(events.matches("\"kind\":\"OUTCOME_ACK_SENT\"").count(), 2, "expected one initial and one idempotent recovery ack");
    let recovery_logs: Vec<_> = json_lines(&out.join("bridge_events.jsonl")).into_iter()
        .filter(|event| event["kind"] == "UNACKED_OUTCOME_ACKED" || event["kind"] == "OUTCOME_ACK_SENT")
        .collect();
    assert_eq!(recovery_logs.iter().filter(|event| event["kind"] == "UNACKED_OUTCOME_ACKED").count(), 1, "recovery ack must be idempotent: {recovery_logs:?}");
    println!("RECOVERY_BRIDGE_LOGS={recovery_logs:?}");
    println!("RECOVERY_GOVERNOR_ACCOUNTING={{daily_gas_wei_used:{}, orders_total:{}}}", governor["daily_gas_wei_used"], governor["orders_total"]);
    let order_id = serde_json::from_str::<Value>(&outcome1).unwrap()["order_id"].as_str().unwrap().to_string();
    let settled = json_lines(&out.join("runner_orders.jsonl")).into_iter()
        .filter(|row| row["order_id"] == order_id && row["outcome"] == "settled").count();
    assert_eq!(settled, 1, "bridge journal recorded duplicate settlement for {order_id}");
    let engine_events = json_lines(&env.state_dir.join("events.jsonl"));
    assert!(engine_events.iter().any(|event| event["tag"] == "outcome_ack"), "recovered engine did not journal ack: {engine_events:?}");
}

/// JB: keep Rust alive, restart the bridge, replay the exact unacked frame and account once.
#[test]
#[ignore = "requires RH_BRIDGE_DIR pointing at accepted bridge e21edb65; mock only"]
fn jb_bridge_restart_replays_unacked_outcome_once() { recovery_case(false); }

/// JB2: restart Rust from the journal and restart the bridge; hello must replay and settle idempotently.
#[test]
#[ignore = "requires RH_BRIDGE_DIR pointing at accepted bridge e21edb65; mock only"]
fn jb2_engine_restart_replays_unacked_outcome_once() { recovery_case(true); }

/// JF: feed/head outage 10 min (simulated via short threshold) -> engine halts,
/// bridge sees the halt/alert, heads resume -> still halted, nothing sent until operator resume.
/// Notice: #[ignore] removed per C1/MAJOR-1 review requirement.
#[test]
fn jf_feed_outage_halts_and_refuses_after_recovery() {
    let bridge = bridge_dir();
    assert!(bridge.exists(), "accepted bridge checkout required at {}", bridge.display());

    let mut env = Env::new("mock-live", &[]);
    let root = env.tmp.path().to_path_buf();
    let state = root.join("jf-state");
    let out = root.join("jf-out");
    let limits = root.join("jf-limits.toml");
    let log = root.join("jf-bridge.log");
    let trigger = root.join("jf-release-injection");
    let observation_path = root.join("jf-injection-observation.json");
    fs::create_dir_all(state.join("governor")).unwrap();
    fs::create_dir_all(&out).unwrap();
    write_test_limits(&limits);
    let rpc = env.args.windows(2).find(|pair| pair[0] == "--rpc-url").unwrap()[1].clone();
    assert_bridge_isolated(&root, &env.sock, &state, &limits, &rpc, &out);

    let order = env.write_orders(&[pipeline_shaped_order(
        "0x2222222222222222222222222222222222222222",
    )]);
    // Set short threshold to simulate prolonged outage in test:
    // max_head_age_ms = 200, head_stale_halt_ms = 500 (> 200 per K3).
    // Injection is held until the test has observed both a structured halt and recovered head updates.
    env.args.extend([
        "--max-head-age-ms".into(), "200".into(),
        "--head-stale-halt-ms".into(), "500".into(),
        "--test-inject-orders".into(), order,
        "--test-inject-trigger-file".into(), trigger.display().to_string(),
        "--test-inject-observation-file".into(), observation_path.display().to_string(),
    ]);

    let engine = env.start();
    env.wait_sock();

    let file = File::create(&log).unwrap();
    let mut child = ChildGuard(Command::new(python())
        .current_dir(&bridge)
        .arg(bridge.join("tools/live/hotpath_bridge.py"))
        .args([
            "--ctl-sock", env.sock.to_str().unwrap(),
            "--state-dir", state.to_str().unwrap(),
            "--limits-file", limits.to_str().unwrap(),
            "--read-rpc-url", &rpc,
            "--out-dir", out.to_str().unwrap(),
            "--executor-address", EXECUTOR,
            "--max-spend-wei", "100000000000000000",
            "--max-gas-wei-per-order", "50000000000000000",
            "--governor-live-trading-config-flag",
            "--grant-leases",
            "--accept-mock-live",
        ])
        .env("LIVE_TRADING", "1")
        .stdout(Stdio::from(file.try_clone().unwrap()))
        .stderr(Stdio::from(file))
        .spawn().expect("spawn isolated bridge"));

    let events_path = out.join("bridge_events.jsonl");
    // 1. Wait for bridge to connect and establish session
    let _ = wait_for(&events_path, "HELLO_RECEIVED", Duration::from_secs(10), &mut child);
    let baseline_head_updates = env.node_head_updates.load(Ordering::SeqCst);
    assert!(baseline_head_updates > 0, "engine must receive real loopback head updates before outage");

    // 2. Trigger node outage (simulate prolonged feed/head outage)
    env.set_node_outage(true);

    // 3. Engine observes head age > head_stale_halt_ms (500ms) and halts with alert NODE_HEAD_STALE_PROLONGED
    // Bridge receives halted message from engine and transitions to halted state
    let bridge_events = wait_for_event(
        &events_path,
        Duration::from_secs(10),
        &mut child,
        |event| event["kind"] == "BRIDGE_HALTED" && event["reason"] == "RUST_HALTED: NODE_HEAD_STALE_PROLONGED",
    );
    assert!(bridge_events.iter().any(|event| {
        event["kind"] == "MSG_RX"
            && event["msg_type"] == "halted"
            && event["msg"]["reason"] == "NODE_HEAD_STALE_PROLONGED"
    }), "bridge must record the complete structured Rust halted message: {bridge_events:?}");

    // 4. Heads resume (outage cleared)
    let outage_head_updates = env.node_head_updates.load(Ordering::SeqCst);
    env.set_node_outage(false);
    let recovery_deadline = Instant::now() + Duration::from_secs(10);
    while env.node_head_updates.load(Ordering::SeqCst) <= outage_head_updates {
        assert!(Instant::now() < recovery_deadline, "loopback node did not resume head updates");
        thread::sleep(Duration::from_millis(10));
    }
    fs::write(&trigger, b"release\n").unwrap();
    let injection_observation = wait_for_json(&observation_path, Duration::from_secs(10));
    let halted_event_ts = bridge_events.iter().find(|event| event["kind"] == "BRIDGE_HALTED").unwrap()["ts"].as_f64().unwrap();
    assert!(injection_observation["wall_ts"].as_f64().unwrap() >= halted_event_ts, "post-recovery injection timestamp must follow bridge halt: {injection_observation}");
    assert_eq!(injection_observation["head_fresh"], true, "injection must reach OrderPath after head recovery: {injection_observation}");
    assert_eq!(injection_observation["halt_latched"], true, "halt latch must remain set after recovery: {injection_observation}");
    assert_eq!(injection_observation["halt_reason"], "NODE_HEAD_STALE_PROLONGED");
    assert_eq!(injection_observation["order_result"]["kind"], "error", "halted gate must reject the post-recovery submission: {injection_observation}");
    assert!(injection_observation["order_result"]["error"].as_str().is_some_and(|error| error.contains("Halted")), "injection must be rejected by Submitter's halted gate: {injection_observation}");

    // 5. Engine must remain latched halted; the post-recovery injection is refused and never sent.
    let summary = env.finish(engine);
    drop(child);
    eprintln!("JF_EVIDENCE bridge_halted_ts={halted_event_ts} post_recovery_order={injection_observation} summary_orders_processed={} summary_orders_sent={} refusal_counts={}", summary["orders_processed"], summary["orders_sent"], summary["refusal_counts"]);

    assert_eq!(summary["orders_sent"], 0, "halted engine must send 0 orders even after head recovery: {summary}");
    assert_eq!(summary["orders_processed"], 1, "injected post-recovery opportunity must reach OrderPath: {summary}");
    assert_eq!(summary["orders_refused"], 1, "the post-recovery opportunity must be counted as refused: {summary}");
    assert_eq!(summary["refusal_counts"]["submit_halted_Submitter is halted due to previous failure or gate latch"], 1, "the latched halted gate must account for the refusal: {summary}");
    let seq_received = summary["mock_sequencer_received_hex"].as_array().unwrap();
    assert_eq!(seq_received.len(), 0, "no order may reach mock sequencer after prolonged outage: {summary}");

    // Confirm engine durable event log contains alert
    let engine_events = json_lines(&env.state_dir.join("events.jsonl"));
    assert!(
        engine_events.iter().any(|e| {
            e["event_type"] == "alert" && e["message"] == "NODE_HEAD_STALE_PROLONGED"
        }),
        "engine durable event log must contain NODE_HEAD_STALE_PROLONGED alert: {engine_events:?}"
    );
}
