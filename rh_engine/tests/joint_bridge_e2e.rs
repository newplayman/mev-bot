//! Joint mock-live check against the accepted Python bridge checkout.
//! Run with `RH_BRIDGE_DIR=... cargo test --features test-mock --test joint_bridge_e2e -- --ignored --test-threads=1`.
#![cfg(feature = "test-mock")]
#![allow(dead_code, unused_imports, unused_attributes)]

#[path = "mock_live_e2e.rs"]
mod fixtures;

use fixtures::{pipeline_shaped_order, Env};
use serde_json::Value;
use std::fs::{self, File};
use std::io::{BufRead, BufReader, Write};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};

const EXECUTOR: &str = "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D";

fn bridge_dir() -> PathBuf {
    PathBuf::from(std::env::var_os("RH_BRIDGE_DIR").expect("RH_BRIDGE_DIR must name accepted bridge checkout"))
}

fn python() -> String {
    std::env::var("RH_BRIDGE_PYTHON").unwrap_or_else(|_| "python3".to_string())
}

fn wait_for(path: &Path, needle: &str, timeout: Duration, child: &mut ChildGuard) -> String {
    let until = Instant::now() + timeout;
    while Instant::now() < until {
        let text = fs::read_to_string(path).unwrap_or_default();
        if text.contains(needle) {
            return text;
        }
        if let Some(status) = child.0.try_wait().expect("poll bridge child") {
            let log = path.parent().and_then(Path::parent).map(|p| p.join("bridge.log"));
            let details = log.and_then(|p| fs::read_to_string(p).ok()).unwrap_or_default();
            panic!("bridge exited before {needle}: {status}; log: {details}");
        }
        thread::sleep(Duration::from_millis(20));
    }
    let text = fs::read_to_string(path).unwrap_or_default();
    let bridge_log = path.parent().and_then(Path::parent).map(|p| p.join("bridge.log"));
    let details = bridge_log.and_then(|p| fs::read_to_string(p).ok()).unwrap_or_default();
    let event_summary: Vec<String> = text.lines().filter_map(|line| serde_json::from_str::<Value>(line).ok()).map(|event| {
        let msg = &event["msg"];
        format!("{}:{}:{}", event["kind"].as_str().unwrap_or("?"), event["reason"].as_str().or_else(|| event["alert"].as_str()).unwrap_or(""), msg["type"].as_str().unwrap_or(""))
    }).collect();
    panic!("timed out waiting for {needle} in {}; event_summary={event_summary:?}; bridge log: {}", path.display(), details.chars().rev().take(3000).collect::<String>().chars().rev().collect::<String>());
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
                writeln!(bridge_side, "{value}").unwrap();
                bridge_side.flush().unwrap();
            }
            line.clear();
        }
    })
}

/// JA: the accepted bridge grants a lease, receives one engine-signed mock tx,
/// settles the loopback receipt, and acknowledges the durable engine outcome.
#[test]
#[ignore = "requires RH_BRIDGE_DIR pointing at accepted bridge e21edb65; mock only"]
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
    // Governor's fail-closed kill-file check treats a missing parent as active; create its isolated parent first.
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

    let order = env.write_orders(&[pipeline_shaped_order(
        "0x2222222222222222222222222222222222222222",
    )]);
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
        "--governor-audit-log".to_string(), state.join("governor/audit.jsonl").display().to_string(),
        "--governor-state-file".to_string(), state.join("governor/state.json").display().to_string(),
        "--governor-kill-switch-file".to_string(), state.join("governor/TRADING_KILL_SWITCH").display().to_string(),
        "--governor-max-borrow-wei-per-trade-weth".to_string(), "10000000000000000000".to_string(),
        "--governor-max-borrow-wei-per-trade-usdg".to_string(), "10000000000".to_string(),
        "--governor-max-borrow-wei-per-trade-usdc".to_string(), "10000000000".to_string(),
        "--governor-max-gas-wei-per-trade".to_string(), "50000000000000000".to_string(),
        "--governor-max-gas-wei-per-day".to_string(), "100000000000000000".to_string(),
        "--governor-max-loss-usd-per-day".to_string(), "100".to_string(),
        "--governor-max-consecutive-failures".to_string(), "3".to_string(),
        "--governor-total-stop-loss-usd".to_string(), "100".to_string(),
        "--governor-stop-loss-baseline-usd".to_string(), "100".to_string(),
        "--grant-leases".to_string(), "--accept-mock-live".to_string(),
    ];
    // Accepted bridge defect workaround: approved limits require a positive EOA floor, but its dummy lease
    // evaluate() supplies no balance. Keep the TEST limits artifact, while CLI overrides select equivalent
    // bounded mock settings with the GovernorConfig default floor (zero) for this protocol-only test.
    for pair in bridge_args.chunks_exact(2) {
        if matches!(pair[0].as_str(), "--ctl-sock" | "--state-dir" | "--limits-file" | "--out-dir" | "--governor-audit-log" | "--governor-state-file" | "--governor-kill-switch-file") {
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
    assert_eq!(sum["mock_sequencer_received_hex"].as_array().unwrap().len(), 1);
    assert!(bridge_events.contains("LEASE_GRANTED"), "{bridge_events}");
    assert!(bridge_events.contains("OUTCOME_ACK_SENT"), "{bridge_events}");
    let gov: Value = serde_json::from_slice(
        &fs::read(state.join("governor/state.json")).expect("isolated governor state"),
    )
    .unwrap();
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
#[ignore = "requires RH_BRIDGE_DIR pointing at accepted bridge e21edb65; mock only"]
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
#[ignore = "requires RH_BRIDGE_DIR pointing at accepted bridge e21edb65; mock only"]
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
    fs::create_dir_all(&out).unwrap();
    fs::write(&limits, "[meta]\napproved_by_user = true\n\n[governor]\nmax_borrow_wei_per_trade = { WETH = 10000000000000000000, USDG = 10000000000, USDC = 10000000000 }\nmax_gas_wei_per_trade = 50000000000000000\nmax_gas_wei_per_day = 100000000000000000\nmax_loss_usd_per_day = 100.0\nmax_consecutive_failures = 3\ntotal_stop_loss_usd = 100.0\nstop_loss_baseline_usd = 100.0\nmin_eoa_balance_wei = 1\n\n[plan]\ngas_limit_est = 700000\ngas_buffer = 1.5\n").unwrap();
    let rpc = env.args.windows(2).find(|pair| pair[0] == "--rpc-url").unwrap()[1].clone();
    assert!(rpc.starts_with("http://127.0.0.1:"));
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
