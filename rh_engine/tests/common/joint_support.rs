//! Reusable mock-live engine fixtures shared by the legacy and real-bridge integration tests.
use clap::Parser;
use rh_engine::runner::{run_engine, RunArgs};
use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, AtomicU8, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tempfile::{tempdir, TempDir};
use tiny_keccak::{Hasher, Keccak};

const HEAD: u64 = 80_507_010;
const GAS_PRICE: u64 = 20_126_000;

#[derive(Parser)]
pub(crate) struct W {
    #[command(flatten)]
    pub(crate) a: RunArgs,
}

fn spawn_fake_rpc(stop: Arc<AtomicBool>, balance_mode: Arc<AtomicU8>) -> String {
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    l.set_nonblocking(true).unwrap();
    let url = format!("http://127.0.0.1:{}", l.local_addr().unwrap().port());
    std::thread::spawn(move || {
        while !stop.load(Ordering::Relaxed) {
            match l.accept() {
                Ok((s, _)) => {
                    let stop2 = stop.clone();
                    let balance_mode2 = balance_mode.clone();
                    std::thread::spawn(move || serve_rpc_conn(s, stop2, balance_mode2));
                }
                Err(_) => std::thread::sleep(Duration::from_millis(5)),
            }
        }
    });
    url
}

fn serve_rpc_conn(mut s: TcpStream, stop: Arc<AtomicBool>, balance_mode: Arc<AtomicU8>) {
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
            if req.get("method").and_then(|m| m.as_str()) == Some("eth_getBalance") {
                return match balance_mode.load(Ordering::Relaxed) {
                    1 => json!({"jsonrpc":"2.0","id":id,"error":{"code":-32000,"message":"mock balance RPC failure"}}),
                    2 => json!({"jsonrpc":"2.0","id":id,"result":"0x0"}),
                    _ => json!({"jsonrpc":"2.0","id":id,"result":"0x100000000000000000"}),
                };
            }
            let result = match req.get("method").and_then(|m| m.as_str()) {
                Some("eth_blockNumber") => json!(format!("0x{:x}", HEAD)),
                Some("eth_gasPrice") => json!(format!("0x{:x}", GAS_PRICE)),
                Some("eth_getTransactionCount") => json!("0x0"),
                Some("eth_getTransactionReceipt") => json!({
                    "transactionHash": req["params"][0],
                    "status": "0x1",
                    "gasUsed": "0x186a0",
                    "effectiveGasPrice": "0x1",
                    "blockNumber": format!("0x{:x}", HEAD),
                    "logs": []
                }),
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

fn spawn_fake_node_ws(stop: Arc<AtomicBool>, outage: Arc<AtomicBool>, head_updates: Arc<AtomicU64>) -> String {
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
                    let outage2 = outage.clone();
                    let head_updates2 = head_updates.clone();
                    std::thread::spawn(move || {
                        let Ok(mut ws) = tungstenite::accept(s) else { return };
                        while !stop2.load(Ordering::Relaxed) {
                            match ws.read() {
                                Ok(tungstenite::Message::Text(t)) => {
                                    if outage2.load(Ordering::Relaxed) {
                                        std::thread::sleep(Duration::from_millis(50));
                                        continue;
                                    }
                                    let v: Value = serde_json::from_str(&t).unwrap_or(Value::Null);
                                    let id = v.get("id").cloned().unwrap_or(json!(0));
                                    let res = if v["method"] == "eth_blockNumber" {
                                        head_updates2.fetch_add(1, Ordering::SeqCst);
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
pub(crate) fn hexf(f: f64) -> String {
    rh_replay::types::format_hex_float(f)
}

/// Golden-derived order in the Pipeline's oracle form (hex-float strings, js-safe ints, Pipeline-only fields).
pub(crate) fn pipeline_shaped_order(pool_b: &str) -> Value {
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
    m.insert("tax_deficit_bps_cheap".into(), json!(0.0));
    m.insert("tax_deficit_bps_expensive".into(), json!(0.0));
    o
}

pub(crate) struct Env {
    pub(crate) tmp: TempDir,
    pub(crate) state_dir: PathBuf,
    pub(crate) diag_dir: PathBuf,
    pub(crate) sock: PathBuf,
    pub(crate) stop: Arc<AtomicBool>,
    pub(crate) fixture_stop: Arc<AtomicBool>,
    pub(crate) node_outage: Arc<AtomicBool>,
    #[allow(dead_code)]
    pub(crate) node_head_updates: Arc<AtomicU64>,
    #[allow(dead_code)]
    rpc_balance_mode: Arc<AtomicU8>,
    pub(crate) args: Vec<String>,
}

impl Env {
    pub(crate) fn new(mode: &str, extra: &[(&str, String)]) -> Self {
        let tmp = tempdir().unwrap();
        std::fs::set_permissions(tmp.path(), std::fs::Permissions::from_mode(0o700)).unwrap();
        let d = tmp.path();
        let state_dir = d.join("state");
        let diag_dir = d.join("diag");
        let sock = d.join("ctl.sock");
        let fixture_stop = Arc::new(AtomicBool::new(false));
        let node_outage = Arc::new(AtomicBool::new(false));
        let node_head_updates = Arc::new(AtomicU64::new(0));
        let rpc_balance_mode = Arc::new(AtomicU8::new(0));
        let rpc = spawn_fake_rpc(fixture_stop.clone(), rpc_balance_mode.clone());
        let ws = spawn_fake_node_ws(fixture_stop.clone(), node_outage.clone(), node_head_updates.clone());

        // empty watchlist (no pools => no bootstrap RPC), empty tax cache / pair persistence
        let wl = d.join("watchlist.json");
        std::fs::write(&wl, r#"{"_meta":{"total_pools":0,"total_pairs":0},"v3_onchain_fee_venues":[],"pools":{},"pair_index":[]}"#).unwrap();
        let tax = d.join("tax.json");
        std::fs::write(&tax, r#"{"tax_results":{}}"#).unwrap();
        let pp = d.join("pp.json");
        std::fs::write(&pp, "{}").unwrap();
        let plan = d.join("plan.json");
        std::fs::write(&plan, r#"{"executor_version":"v2","min_effective_excess_bps":3.0,"v2_guard_band":"profit_band","v2_guard_residual_cap":"on","v2_guard_residual_gas":"once","max_amount_in_by_asset":{"0x5fc5360d0400a0fd4f2af552add042d716f1d168":500000000,"0x0bd7d308f8e1639fab988df18a8011f41eacad73":"10000000000000000000"}}"#).unwrap();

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
            "--max-head-age-ms".into(),
            "300".into(),
            "--head-stale-halt-ms".into(),
            "600000".into(),
            "--nonce-ahead-grace-ns".into(),
            "500000000".into(),
            "--poller-stale-bound-ns".into(),
            "2000000000".into(),
            "--poller-continuous-stale-halt-ns".into(),
            "10000000000".into(),
            "--num-workers".into(),
            "1".into(),
            "--synthetic-outcome-delay-ms".into(),
            "100".into(),
        ];
        if mode == "mock-live" || mode == "mock_live" {
            args.push("--eth-usd-start".into());
            args.push("2705.0".into());
        }
        // Item 5 / D9: `--pool-whitelist` is mandatory (missing => start refused). Default fixture whitelist.
        if !extra.iter().any(|(k, _)| *k == "--pool-whitelist") {
            let wlp = d.join("wl_default.json");
            std::fs::write(
                &wlp,
                r#"["0x1111111111111111111111111111111111111111","0x2222222222222222222222222222222222222222","0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"]"#,
            )
            .unwrap();
            args.push("--pool-whitelist".into());
            args.push(wlp.display().to_string());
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
            node_outage,
            node_head_updates,
            rpc_balance_mode,
            args,
        }
    }

    #[allow(dead_code)]
    pub(crate) fn set_node_outage(&self, outage: bool) {
        self.node_outage.store(outage, Ordering::SeqCst);
    }

    #[allow(dead_code)]
    pub(crate) fn set_rpc_balance_mode(&self, mode: u8) {
        self.rpc_balance_mode.store(mode, Ordering::Relaxed);
    }

    #[allow(dead_code)]
    pub(crate) fn set_arg(&mut self, flag: &str, val: &str) {
        if let Some(pos) = self.args.iter().position(|a| a == flag) {
            if pos + 1 < self.args.len() {
                self.args[pos + 1] = val.to_string();
                return;
            }
        }
        self.args.push(flag.to_string());
        self.args.push(val.to_string());
    }

    pub(crate) fn write_orders(&self, orders: &[Value]) -> String {
        let p = self.tmp.path().join("inject.jsonl");
        let body: Vec<String> = orders.iter().map(|o| o.to_string()).collect();
        std::fs::write(&p, body.join("\n")).unwrap();
        p.display().to_string()
    }

    #[cfg(debug_assertions)]
    pub(crate) fn start_with_test_batch_channels(
        &mut self,
        batch_rx: crossbeam_channel::Receiver<rh_replay::block_batch::VerifiedBlockBatch>,
        event_tx: crossbeam_channel::Sender<rh_engine::runner::TestBatchDispatchEvent>,
        control_rx: crossbeam_channel::Receiver<rh_engine::runner::TestBatchDispatchControl>,
    ) -> std::thread::JoinHandle<anyhow::Result<Value>> {
        self.start_with_args(Some((batch_rx, event_tx, control_rx)))
    }

    pub(crate) fn start(&mut self) -> std::thread::JoinHandle<anyhow::Result<Value>> {
        self.start_with_args(None)
    }

    fn start_with_args(
        &mut self,
        #[cfg(debug_assertions)] channels: Option<(
            crossbeam_channel::Receiver<rh_replay::block_batch::VerifiedBlockBatch>,
            crossbeam_channel::Sender<rh_engine::runner::TestBatchDispatchEvent>,
            crossbeam_channel::Receiver<rh_engine::runner::TestBatchDispatchControl>,
        )>,
        #[cfg(not(debug_assertions))] _channels: Option<()>,
    ) -> std::thread::JoinHandle<anyhow::Result<Value>> {
        let mut clean_args: Vec<String> = Vec::new();
        let mut i = 0;
        while i < self.args.len() {
            let arg = &self.args[i];
            if arg.starts_with("--") && i + 1 < self.args.len() && !self.args[i + 1].starts_with("--") {
                let flag = arg.as_str();
                let has_later = self.args[i + 2..]
                    .windows(2)
                    .any(|w| w[0] == flag);
                if !has_later {
                    clean_args.push(self.args[i].clone());
                    clean_args.push(self.args[i + 1].clone());
                }
                i += 2;
            } else {
                clean_args.push(self.args[i].clone());
                i += 1;
            }
        }
        let mut w = W::try_parse_from(clean_args).expect("parse RunArgs");
        #[cfg(debug_assertions)]
        if let Some((batch_rx, event_tx, control_rx)) = channels {
            w.a.test_verified_batch_rx = Some(batch_rx);
            w.a.test_batch_event_tx = Some(event_tx);
            w.a.test_batch_control_rx = Some(control_rx);
        }
        let stop = self.stop.clone();
        std::thread::spawn(move || {
            let result = run_engine(w.a, stop);
            if let Err(error) = &result {
                eprintln!("mock-live e2e runner exited before ready: {error:#}");
            }
            result
        })
    }

    pub(crate) fn wait_sock(&self) {
        let t0 = Instant::now();
        while !self.sock.exists() {
            assert!(t0.elapsed() < Duration::from_secs(20), "ctl.sock never appeared");
            std::thread::sleep(Duration::from_millis(20));
        }
        std::thread::sleep(Duration::from_millis(100));
    }

    pub(crate) fn finish(&self, h: std::thread::JoinHandle<anyhow::Result<Value>>) -> Value {
        self.stop.store(true, Ordering::SeqCst);
        let v = h.join().expect("engine thread").expect("run_engine ok");
        self.fixture_stop.store(true, Ordering::SeqCst);
        v
    }
}

pub(crate) fn keccak_hex(bytes: &[u8]) -> String {
    let mut k = Keccak::v256();
    k.update(bytes);
    let mut out = [0u8; 32];
    k.finalize(&mut out);
    format!("0x{}", hex::encode(out))
}
