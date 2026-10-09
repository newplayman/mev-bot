//! Integration tests for L2 live mode armed guards & nonce poller gating.
//! Compiled only under `feature = "live"`.
// Release live builds hard-lock read RPC to 127.0.0.1:8547; these hermetic
// integration tests bind ephemeral mock RPC ports, so run them in debug only.
#![cfg(all(feature = "live", debug_assertions))]

use clap::Parser;
use rh_ctl::clock::{MockBlockClock, SystemClock};
use rh_ctl::events::EventsLogger;
use rh_ctl::flock::StateFlock;
use rh_ctl::gate::{Gate, GateConfig};
use rh_ctl::journal::PresendJournal;
use rh_ctl::kill_file::KillFileChecker;
use rh_ctl::tracker::OutcomeTracker;
use rh_engine::diag_writer::AuxDiagWriter;
use rh_engine::order_adapter::OrderAdapterConfig;
use rh_engine::order_flow::{GasPriceCache, NonceCache, OrderPath, OrderResult, OrderStamps};
use rh_engine::runner::{RunArgs, run_engine};
use rh_submit::{SubmitMode, Submitter};
use serde_json::{Value, json};
use std::fs::File;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::channel;
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tempfile::tempdir;

const TEST_RAW_KEY_HEX: &str = "0102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f20";
const TEST_EXPECTED_ADDR: &str = "0x6370ef2f4db3611d657b90667de398a2cc2a370c";
const EXECUTOR_ADDR: &str = "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D";

const VALID_LIMITS_JSON: &str = r#"{
    "executor_address": "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D",
    "allowed_tokens": ["0x0bd7d308f8e1639fab988df18a8011f41eacad73"],
    "allowed_pools": ["0xc31e54c7a869b9fcbecc14363cf510d1c41fa443"],
    "max_amount_in": {"0x0bd7d308f8e1639fab988df18a8011f41eacad73": "1000000000000000000"},
    "max_gas_limit": 3000000,
    "max_fee_per_gas": "1000000000",
    "max_deadline_horizon_s": 120,
    "max_block_horizon": 600
}"#;

static ENV_LOCK: std::sync::Mutex<()> = std::sync::Mutex::new(());

fn lock_env() -> std::sync::MutexGuard<'static, ()> {
    ENV_LOCK.lock().unwrap_or_else(|e| e.into_inner())
}

#[derive(Parser)]
struct CliWrapper {
    #[command(flatten)]
    args: RunArgs,
}

fn create_valid_key_file(dir: &Path) -> PathBuf {
    std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700)).unwrap();
    let p = dir.join("signer.key");
    let mut f = File::create(&p).unwrap();
    f.write_all(TEST_RAW_KEY_HEX.as_bytes()).unwrap();
    let mut perms = f.metadata().unwrap().permissions();
    perms.set_mode(0o600);
    std::fs::set_permissions(&p, perms).unwrap();
    p
}

fn create_valid_limits_file(dir: &Path) -> PathBuf {
    let p = dir.join("signer_limits.json");
    let mut f = File::create(&p).unwrap();
    f.write_all(VALID_LIMITS_JSON.as_bytes()).unwrap();
    p
}

fn spawn_fake_rpc_with_nonce(stop: Arc<AtomicBool>, nonce_hex: Option<&'static str>) -> String {
    spawn_fake_rpc_with_custom_nonce(stop, nonce_hex, nonce_hex)
}

fn spawn_fake_rpc_with_failing_poller(stop: Arc<AtomicBool>, ok_calls: usize) -> String {
    let call_count = Arc::new(std::sync::atomic::AtomicUsize::new(0));
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    l.set_nonblocking(true).unwrap();
    let url = format!("http://127.0.0.1:{}", l.local_addr().unwrap().port());
    std::thread::spawn(move || {
        while !stop.load(Ordering::Relaxed) {
            match l.accept() {
                Ok((s, _)) => {
                    let stop2 = stop.clone();
                    let count_clone = call_count.clone();
                    std::thread::spawn(move || {
                        serve_rpc_conn_counted(s, stop2, count_clone, ok_calls)
                    });
                }
                Err(_) => std::thread::sleep(Duration::from_millis(5)),
            }
        }
    });
    url
}

fn serve_rpc_conn_counted(
    mut s: TcpStream,
    stop: Arc<AtomicBool>,
    count: Arc<std::sync::atomic::AtomicUsize>,
    ok_calls: usize,
) {
    let _ = s.set_nonblocking(false);
    let _ = s.set_read_timeout(Some(Duration::from_millis(200)));
    let mut r = BufReader::new(s.try_clone().unwrap());
    while !stop.load(Ordering::Relaxed) {
        let mut line = String::new();
        let mut clen = 0usize;
        match r.read_line(&mut line) {
            Ok(0) => return,
            Ok(_) => {}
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
            let method = req.get("method").and_then(|m| m.as_str());
            let result = match method {
                Some("eth_blockNumber") => json!("0x4cbb962"),
                Some("eth_gasPrice") => json!("0x1331700"),
                Some("eth_getTransactionCount") => {
                    let c = count.fetch_add(1, Ordering::SeqCst);
                    if c < ok_calls {
                        json!("0x1")
                    } else {
                        Value::Null
                    }
                }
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

fn spawn_fake_rpc_with_custom_nonce(
    stop: Arc<AtomicBool>,
    latest_nonce: Option<&'static str>,
    pending_nonce: Option<&'static str>,
) -> String {
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    l.set_nonblocking(true).unwrap();
    let url = format!("http://127.0.0.1:{}", l.local_addr().unwrap().port());
    std::thread::spawn(move || {
        while !stop.load(Ordering::Relaxed) {
            match l.accept() {
                Ok((s, _)) => {
                    let stop2 = stop.clone();
                    std::thread::spawn(move || {
                        serve_rpc_conn(s, stop2, latest_nonce, pending_nonce)
                    });
                }
                Err(_) => std::thread::sleep(Duration::from_millis(5)),
            }
        }
    });
    url
}

fn serve_rpc_conn(
    mut s: TcpStream,
    stop: Arc<AtomicBool>,
    latest_nonce: Option<&'static str>,
    pending_nonce: Option<&'static str>,
) {
    let _ = s.set_nonblocking(false);
    let _ = s.set_read_timeout(Some(Duration::from_millis(200)));
    let mut r = BufReader::new(s.try_clone().unwrap());
    while !stop.load(Ordering::Relaxed) {
        let mut line = String::new();
        let mut clen = 0usize;
        match r.read_line(&mut line) {
            Ok(0) => return,
            Ok(_) => {}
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
            let method = req.get("method").and_then(|m| m.as_str());
            let result = match method {
                Some("eth_blockNumber") => json!("0x4cbb962"),
                Some("eth_gasPrice") => json!("0x1331700"),
                Some("eth_getTransactionCount") => {
                    let is_pending = req
                        .get("params")
                        .and_then(|p| p.get(1))
                        .and_then(|tag| tag.as_str())
                        == Some("pending");
                    let target = if is_pending {
                        pending_nonce
                    } else {
                        latest_nonce
                    };
                    match target {
                        Some(hex) => json!(hex),
                        None => Value::Null,
                    }
                }
                _ => Value::Null,
            };
            json!({"jsonrpc":"2.0","id":id,"result":result})
        };
        let out = if let Some(arr) = req.as_array() {
            Value::Array(arr.iter().map(reply).collect())
        } else {
            reply(&req)
        };
        let out_str = out.to_string();
        let resp = format!(
            "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: keep-alive\r\n\r\n{}",
            out_str.len(),
            out_str
        );
        if s.write_all(resp.as_bytes()).is_err() {
            return;
        }
    }
}

fn make_base_run_args(
    dir: &Path,
    rpc_url: &str,
    key_file: Option<PathBuf>,
    limits_file: Option<PathBuf>,
) -> RunArgs {
    let _ = std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700));
    let state_dir = dir.join("state");
    std::fs::create_dir_all(&state_dir).unwrap();
    let _ = std::fs::set_permissions(&state_dir, std::fs::Permissions::from_mode(0o700));
    let diag_dir = dir.join("diag");
    std::fs::create_dir_all(&diag_dir).unwrap();
    let ctl_dir = dir.join("ctl_parent");
    std::fs::create_dir_all(&ctl_dir).unwrap();
    std::fs::set_permissions(&ctl_dir, std::fs::Permissions::from_mode(0o700)).unwrap();
    let ctl_sock = ctl_dir.join("ctl.sock");

    let pw = dir.join("pool_whitelist.json");
    std::fs::write(&pw, r#"["0xc31e54c7a869b9fcbecc14363cf510d1c41fa443"]"#).unwrap();
    let wl = dir.join("watchlist.json");
    std::fs::write(&wl, r#"{"tokens":{},"pools":{},"pool_meta":{}}"#).unwrap();
    let tc = dir.join("tax_cache.json");
    let probed_at = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs();
    std::fs::write(
        &tc,
        json!({"tax_results": {"fixture": {"probed_at": probed_at}}}).to_string(),
    )
    .unwrap();
    let pp = dir.join("pair_persistence.json");
    std::fs::write(&pp, "{}").unwrap();
    let plan = dir.join("plan.json");
    std::fs::write(
        &plan,
        r#"{"executor_version":"v2","min_effective_excess_bps":3.0,"v2_guard_band":"profit_band","v2_guard_residual_cap":"on","v2_guard_residual_gas":"once","max_amount_in_by_asset":{"0x5fc5360d0400a0fd4f2af552add042d716f1d168":500000000,"0x0bd7d308f8e1639fab988df18a8011f41eacad73":"10000000000000000000"}}"#,
    )
    .unwrap();

    let mut args = CliWrapper::parse_from([
        "rh-engine",
        "--mode",
        "live",
        "--state-dir",
        state_dir.to_str().unwrap(),
        "--diag-dir",
        diag_dir.to_str().unwrap(),
        "--ctl-sock",
        ctl_sock.to_str().unwrap(),
        "--pool-whitelist",
        pw.to_str().unwrap(),
        "--watchlist",
        wl.to_str().unwrap(),
        "--tax-cache",
        tc.to_str().unwrap(),
        "--pair-persistence",
        pp.to_str().unwrap(),
        "--plan-config",
        plan.to_str().unwrap(),
        "--rpc-url",
        rpc_url,
        "--eth-usd-start",
        "3000.0",
        "--max-head-age-ms",
        "300",
        "--head-stale-halt-ms",
        "600000",
        "--nonce-ahead-grace-ns",
        "500000000",
        "--poller-stale-bound-ns",
        "2000000000",
        "--poller-continuous-stale-halt-ns",
        "10000000000",
    ])
    .args;

    args.key_file = key_file;
    args.limits_file = limits_file;
    args.signer_expected_address = Some(TEST_EXPECTED_ADDR.to_string());
    args.i_understand_this_sends_real_transactions = true;
    args.max_orders_session = Some(20);
    args.max_worst_gas_wei_session = Some("1000000000000000000".to_string());
    args
}

// -----------------------------------------------------------------------------
// A. Startup armed guards tests
// -----------------------------------------------------------------------------

#[test]
fn live_gate_timing_values_are_required_and_snapshot_bound_is_capped() {
    let _lock = lock_env();
    let tmp = tempdir().unwrap();
    let rpc_stop = Arc::new(AtomicBool::new(false));
    let rpc_url = spawn_fake_rpc_with_nonce(rpc_stop.clone(), Some("0x1"));
    let key_file = create_valid_key_file(tmp.path());
    let limits_file = create_valid_limits_file(tmp.path());
    let base = make_base_run_args(tmp.path(), &rpc_url, Some(key_file), Some(limits_file));

    for missing in [
        "--max-head-age-ms",
        "--head-stale-halt-ms",
        "--nonce-ahead-grace-ns",
        "--poller-stale-bound-ns",
        "--poller-continuous-stale-halt-ns",
    ] {
        let mut args = base.clone();
        match missing {
            "--max-head-age-ms" => args.max_head_age_ms = None,
            "--head-stale-halt-ms" => args.head_stale_halt_ms = None,
            "--nonce-ahead-grace-ns" => args.nonce_ahead_grace_ns = None,
            "--poller-stale-bound-ns" => args.poller_stale_bound_ns = None,
            "--poller-continuous-stale-halt-ns" => args.poller_continuous_stale_halt_ns = None,
            _ => unreachable!(),
        }
        let error = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
        assert!(error.to_string().contains(missing), "{missing}: {error:#}");
    }

    let mut too_stale = base.clone();
    too_stale.poller_stale_bound_ns = Some(2_000_000_001);
    let error = run_engine(too_stale, Arc::new(AtomicBool::new(false))).unwrap_err();
    assert!(error.to_string().contains("<= 2000000000 ns"), "{error:#}");

    let mut no_refuse_window = base;
    no_refuse_window.head_stale_halt_ms = Some(300);
    let error = run_engine(no_refuse_window, Arc::new(AtomicBool::new(false))).unwrap_err();
    assert!(
        error.to_string().contains("must exceed max_head_age_ms"),
        "{error:#}"
    );
    rpc_stop.store(true, Ordering::Relaxed);
}

#[test]
fn broadcast_config_is_refused_before_startup_outside_live_mode() {
    let _lock = lock_env();
    let tmp = tempdir().unwrap();
    let mut args = make_base_run_args(tmp.path(), "http://127.0.0.1:1", None, None);
    args.mode = "refuse".to_string();
    args.broadcast_config = Some(tmp.path().join("must-not-be-read.json"));
    let err = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
    assert!(
        err.to_string()
            .contains("--broadcast-config requires --mode live")
    );
    assert!(!tmp.path().join("must-not-be-read.json").exists());
}

#[test]
fn live_broadcast_env_secrets_are_not_resolved_before_arming_gate() {
    let _lock = lock_env();
    let tmp = tempdir().unwrap();
    let mut args = make_base_run_args(tmp.path(), "http://127.0.0.1:1", None, None);
    let config_path = tmp.path().join("public-broadcast-config.json");
    std::fs::write(
        &config_path,
        r#"{"endpoints":[{"url_env":"T016_ABSENT_PROVIDER_URL","auth_header_env":"T016_ABSENT_HEADER","auth_value_env":"T016_ABSENT_VALUE","timeout_ms":300},{"url":"https://rpc-two.invalid/","timeout_ms":300}]}"#,
    )
    .unwrap();
    args.broadcast_config = Some(config_path);
    args.i_understand_this_sends_real_transactions = false;
    let error = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
    assert!(
        error
            .to_string()
            .contains("requires explicit flag --i-understand-this-sends-real-transactions"),
        "the L2 arming gate must fail before resolving env URL/auth values: {error:#}"
    );
}

#[test]
fn test_live_startup_refused_without_confirm_flag() {
    let _lock = lock_env();
    let tmp = tempdir().unwrap();
    let rpc_stop = Arc::new(AtomicBool::new(false));
    let rpc_url = spawn_fake_rpc_with_nonce(rpc_stop.clone(), Some("0x1"));
    let key_file = create_valid_key_file(tmp.path());
    let limits_file = create_valid_limits_file(tmp.path());

    let mut args = make_base_run_args(tmp.path(), &rpc_url, Some(key_file), Some(limits_file));
    args.i_understand_this_sends_real_transactions = false; // Missing flag!

    std::env::set_var("RH_LIVE_ARMED", "1");
    let err = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
    std::env::remove_var("RH_LIVE_ARMED");
    assert!(
        err.to_string()
            .contains("--i-understand-this-sends-real-transactions"),
        "Must require explicit confirmation flag: {}",
        err
    );
    rpc_stop.store(true, Ordering::Relaxed);
}

#[test]
fn test_live_startup_refused_without_env_armed() {
    let _lock = lock_env();
    let tmp = tempdir().unwrap();
    let rpc_stop = Arc::new(AtomicBool::new(false));
    let rpc_url = spawn_fake_rpc_with_nonce(rpc_stop.clone(), Some("0x1"));
    let key_file = create_valid_key_file(tmp.path());
    let limits_file = create_valid_limits_file(tmp.path());

    let args = make_base_run_args(tmp.path(), &rpc_url, Some(key_file), Some(limits_file));

    std::env::remove_var("RH_LIVE_ARMED");
    let err = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
    assert!(
        err.to_string().contains("RH_LIVE_ARMED=1"),
        "Must require RH_LIVE_ARMED=1 env: {}",
        err
    );
    rpc_stop.store(true, Ordering::Relaxed);
}

#[test]
fn test_live_startup_refused_without_key_file() {
    let _lock = lock_env();
    let tmp = tempdir().unwrap();
    let rpc_stop = Arc::new(AtomicBool::new(false));
    let rpc_url = spawn_fake_rpc_with_nonce(rpc_stop.clone(), Some("0x1"));
    let limits_file = create_valid_limits_file(tmp.path());

    let mut args = make_base_run_args(tmp.path(), &rpc_url, None, Some(limits_file));
    args.key_file = None; // Missing key-file!

    std::env::set_var("RH_LIVE_ARMED", "1");
    let err = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
    std::env::remove_var("RH_LIVE_ARMED");
    assert!(
        err.to_string().contains("requires --key-file"),
        "Must require --key-file: {}",
        err
    );
    rpc_stop.store(true, Ordering::Relaxed);
}

#[test]
fn test_live_startup_refused_without_expected_address() {
    let _lock = lock_env();
    let tmp = tempdir().unwrap();
    let rpc_stop = Arc::new(AtomicBool::new(false));
    let rpc_url = spawn_fake_rpc_with_nonce(rpc_stop.clone(), Some("0x1"));
    let key_file = create_valid_key_file(tmp.path());
    let limits_file = create_valid_limits_file(tmp.path());

    let mut args = make_base_run_args(tmp.path(), &rpc_url, Some(key_file), Some(limits_file));
    args.signer_expected_address = None; // Missing address!

    std::env::set_var("RH_LIVE_ARMED", "1");
    let err = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
    std::env::remove_var("RH_LIVE_ARMED");
    assert!(
        err.to_string().contains("requires --expected-address"),
        "Must require --expected-address: {}",
        err
    );
    rpc_stop.store(true, Ordering::Relaxed);
}

#[test]
fn test_live_startup_refused_without_limits_file() {
    let _lock = lock_env();
    let tmp = tempdir().unwrap();
    let rpc_stop = Arc::new(AtomicBool::new(false));
    let rpc_url = spawn_fake_rpc_with_nonce(rpc_stop.clone(), Some("0x1"));
    let key_file = create_valid_key_file(tmp.path());

    let mut args = make_base_run_args(tmp.path(), &rpc_url, Some(key_file), None);
    args.limits_file = None; // Missing limits-file!

    std::env::set_var("RH_LIVE_ARMED", "1");
    let err = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
    std::env::remove_var("RH_LIVE_ARMED");
    assert!(
        err.to_string().contains("requires --limits-file"),
        "Must require --limits-file: {}",
        err
    );
    rpc_stop.store(true, Ordering::Relaxed);
}

#[test]
fn test_live_startup_refused_when_limits_executor_address_mismatches() {
    let _lock = lock_env();
    let tmp = tempdir().unwrap();
    let rpc_stop = Arc::new(AtomicBool::new(false));
    let rpc_url = spawn_fake_rpc_with_nonce(rpc_stop.clone(), Some("0x1"));
    let key_file = create_valid_key_file(tmp.path());

    // 1. Mismatched executor address
    let bad_limits_path = tmp.path().join("limits_bad_exec.json");
    let bad_limits_json =
        VALID_LIMITS_JSON.replace(EXECUTOR_ADDR, "0x1111111111111111111111111111111111111111");
    std::fs::write(&bad_limits_path, bad_limits_json).unwrap();
    let args = make_base_run_args(
        tmp.path(),
        &rpc_url,
        Some(key_file.clone()),
        Some(bad_limits_path),
    );

    std::env::set_var("RH_LIVE_ARMED", "1");
    let err = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
    std::env::remove_var("RH_LIVE_ARMED");
    assert!(
        err.to_string().contains("does not match EXECUTOR_ADDRESS"),
        "Must refuse on executor address mismatch: {}",
        err
    );

    // 2. Case-insensitive match succeeds
    let lowercase_limits_path = tmp.path().join("limits_lower_exec.json");
    let lowercase_limits_json =
        VALID_LIMITS_JSON.replace(EXECUTOR_ADDR, &EXECUTOR_ADDR.to_ascii_lowercase());
    std::fs::write(&lowercase_limits_path, lowercase_limits_json).unwrap();
    let args = make_base_run_args(
        tmp.path(),
        &rpc_url,
        Some(key_file),
        Some(lowercase_limits_path),
    );

    std::env::set_var("RH_LIVE_ARMED", "1");
    // Should NOT fail on executor_address mismatch
    let res = run_engine(args, Arc::new(AtomicBool::new(false)));
    std::env::remove_var("RH_LIVE_ARMED");
    if let Err(e) = res {
        assert!(
            !e.to_string().contains("does not match EXECUTOR_ADDRESS"),
            "Case-insensitive executor address must match: {}",
            e
        );
    }
    rpc_stop.store(true, Ordering::Relaxed);
}

#[test]
fn test_live_startup_refused_without_max_orders_session() {
    let _lock = lock_env();
    let tmp = tempdir().unwrap();
    let rpc_stop = Arc::new(AtomicBool::new(false));
    let rpc_url = spawn_fake_rpc_with_nonce(rpc_stop.clone(), Some("0x1"));
    let key_file = create_valid_key_file(tmp.path());
    let limits_file = create_valid_limits_file(tmp.path());

    // 1. Missing max-orders-session (must refuse, no implicit default 20)
    let mut args = make_base_run_args(
        tmp.path(),
        &rpc_url,
        Some(key_file.clone()),
        Some(limits_file.clone()),
    );
    args.max_orders_session = None;
    std::env::set_var("RH_LIVE_ARMED", "1");
    let err = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
    std::env::remove_var("RH_LIVE_ARMED");
    assert!(
        err.to_string().contains("requires --max-orders-session"),
        "Must require --max-orders-session: {}",
        err
    );

    // 2. Zero max-orders-session (must refuse)
    let mut args_zero = make_base_run_args(tmp.path(), &rpc_url, Some(key_file), Some(limits_file));
    args_zero.max_orders_session = Some(0);
    std::env::set_var("RH_LIVE_ARMED", "1");
    let err_zero = run_engine(args_zero, Arc::new(AtomicBool::new(false))).unwrap_err();
    std::env::remove_var("RH_LIVE_ARMED");
    assert!(
        err_zero
            .to_string()
            .contains("refuses --max-orders-session 0"),
        "Must refuse 0 max orders: {}",
        err_zero
    );

    rpc_stop.store(true, Ordering::Relaxed);
}

#[test]
fn test_live_startup_refused_without_max_worst_gas_wei_session() {
    let _lock = lock_env();
    let tmp = tempdir().unwrap();
    let rpc_stop = Arc::new(AtomicBool::new(false));
    let rpc_url = spawn_fake_rpc_with_nonce(rpc_stop.clone(), Some("0x1"));
    let key_file = create_valid_key_file(tmp.path());
    let limits_file = create_valid_limits_file(tmp.path());

    // 1. Missing max-worst-gas-wei-session (must refuse)
    let mut args = make_base_run_args(
        tmp.path(),
        &rpc_url,
        Some(key_file.clone()),
        Some(limits_file.clone()),
    );
    args.max_worst_gas_wei_session = None;
    std::env::set_var("RH_LIVE_ARMED", "1");
    let err = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
    std::env::remove_var("RH_LIVE_ARMED");
    assert!(
        err.to_string()
            .contains("requires --max-worst-gas-wei-session"),
        "Must require --max-worst-gas-wei-session: {}",
        err
    );

    // 2. Zero max-worst-gas-wei-session (must refuse)
    let mut args_zero = make_base_run_args(tmp.path(), &rpc_url, Some(key_file), Some(limits_file));
    args_zero.max_worst_gas_wei_session = Some("0".to_string());
    std::env::set_var("RH_LIVE_ARMED", "1");
    let err_zero = run_engine(args_zero, Arc::new(AtomicBool::new(false))).unwrap_err();
    std::env::remove_var("RH_LIVE_ARMED");
    assert!(
        err_zero
            .to_string()
            .contains("refuses --max-worst-gas-wei-session 0"),
        "Must refuse 0 worst gas session cap: {}",
        err_zero
    );

    rpc_stop.store(true, Ordering::Relaxed);
}

#[test]
fn test_live_startup_refused_when_live_stop_file_present() {
    let _lock = lock_env();
    let tmp = tempdir().unwrap();
    let rpc_stop = Arc::new(AtomicBool::new(false));
    let rpc_url = spawn_fake_rpc_with_nonce(rpc_stop.clone(), Some("0x1"));
    let key_file = create_valid_key_file(tmp.path());
    let limits_file = create_valid_limits_file(tmp.path());

    let args = make_base_run_args(tmp.path(), &rpc_url, Some(key_file), Some(limits_file));
    let kill_file = args.state_dir.join("LIVE_STOP");
    std::fs::write(&kill_file, "KILL").unwrap();

    std::env::set_var("RH_LIVE_ARMED", "1");
    let err = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
    std::env::remove_var("RH_LIVE_ARMED");
    assert!(
        err.to_string().contains("LIVE_STOP kill file exists"),
        "Must refuse start when LIVE_STOP is present: {}",
        err
    );
    rpc_stop.store(true, Ordering::Relaxed);
}

#[test]
fn test_live_startup_refused_when_no_nonce_poller_specified() {
    let _lock = lock_env();
    let tmp = tempdir().unwrap();
    let rpc_stop = Arc::new(AtomicBool::new(false));
    let rpc_url = spawn_fake_rpc_with_nonce(rpc_stop.clone(), Some("0x1"));
    let key_file = create_valid_key_file(tmp.path());
    let limits_file = create_valid_limits_file(tmp.path());

    let mut args = make_base_run_args(tmp.path(), &rpc_url, Some(key_file), Some(limits_file));
    args.no_nonce_poller = true; // Forbids live mode!

    std::env::set_var("RH_LIVE_ARMED", "1");
    let err = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
    std::env::remove_var("RH_LIVE_ARMED");
    assert!(
        err.to_string().contains("forbids --no-nonce-poller")
            || err.to_string().contains("active nonce poller is mandatory"),
        "Must refuse start when no_nonce_poller is true: {}",
        err
    );
    rpc_stop.store(true, Ordering::Relaxed);
}

#[test]
fn test_live_startup_refused_when_rpc_fails_to_supply_initial_nonce() {
    let _lock = lock_env();
    let tmp = tempdir().unwrap();
    let rpc_stop = Arc::new(AtomicBool::new(false));
    // RPC returns null for eth_getTransactionCount
    let rpc_url = spawn_fake_rpc_with_nonce(rpc_stop.clone(), None);
    let key_file = create_valid_key_file(tmp.path());
    let limits_file = create_valid_limits_file(tmp.path());

    let args = make_base_run_args(tmp.path(), &rpc_url, Some(key_file), Some(limits_file));

    std::env::set_var("RH_LIVE_ARMED", "1");
    let err = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
    std::env::remove_var("RH_LIVE_ARMED");
    assert!(
        err.to_string()
            .contains("nonce poller uninitialized or stale")
            || err.to_string().contains("reconcile failed"),
        "Must refuse start when initial nonce cannot be obtained: {}",
        err
    );
    rpc_stop.store(true, Ordering::Relaxed);
}

#[test]
fn test_live_startup_refused_when_nonce_poller_stale_or_uninitialized() {
    let _lock = lock_env();
    let tmp = tempdir().unwrap();
    let rpc_stop = Arc::new(AtomicBool::new(false));
    // Reconcile needs 2 successful getTransactionCount calls (latest & pending). Poller's subsequent calls fail.
    let rpc_url = spawn_fake_rpc_with_failing_poller(rpc_stop.clone(), 2);
    let key_file = create_valid_key_file(tmp.path());
    let limits_file = create_valid_limits_file(tmp.path());

    let mut args = make_base_run_args(tmp.path(), &rpc_url, Some(key_file), Some(limits_file));
    args.nonce_poll_interval_ms = 50;

    std::env::set_var("RH_LIVE_ARMED", "1");
    let err = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
    std::env::remove_var("RH_LIVE_ARMED");
    assert!(
        err.to_string()
            .contains("nonce poller uninitialized or stale"),
        "Must refuse start when nonce poller does not produce a fresh tick: {}",
        err
    );
    rpc_stop.store(true, Ordering::Relaxed);
}

#[test]
fn test_live_startup_refused_when_key_permissions_insecure() {
    let _lock = lock_env();
    let tmp = tempdir().unwrap();
    let rpc_stop = Arc::new(AtomicBool::new(false));
    let rpc_url = spawn_fake_rpc_with_nonce(rpc_stop.clone(), Some("0x1"));
    let key_file = create_valid_key_file(tmp.path());
    let limits_file = create_valid_limits_file(tmp.path());

    // Insecure permissions 0644
    let mut perms = std::fs::metadata(&key_file).unwrap().permissions();
    perms.set_mode(0o644);
    std::fs::set_permissions(&key_file, perms).unwrap();

    let args = make_base_run_args(tmp.path(), &rpc_url, Some(key_file), Some(limits_file));

    std::env::set_var("RH_LIVE_ARMED", "1");
    let err = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
    std::env::remove_var("RH_LIVE_ARMED");
    assert!(
        err.to_string().contains("signer load failed") || err.to_string().contains("permissions"),
        "Must refuse when key permissions are insecure: {}",
        err
    );
    rpc_stop.store(true, Ordering::Relaxed);
}

#[test]
fn test_live_startup_refused_when_tax_cache_missing() {
    let _lock = lock_env();
    let tmp = tempdir().unwrap();
    let rpc_stop = Arc::new(AtomicBool::new(false));
    let rpc_url = spawn_fake_rpc_with_nonce(rpc_stop.clone(), Some("0x1"));
    let key_file = create_valid_key_file(tmp.path());
    let limits_file = create_valid_limits_file(tmp.path());

    let mut args = make_base_run_args(tmp.path(), &rpc_url, Some(key_file), Some(limits_file));
    args.tax_cache = tmp.path().join("missing_tax_cache.json");

    std::env::set_var("RH_LIVE_ARMED", "1");
    let err = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
    std::env::remove_var("RH_LIVE_ARMED");
    assert!(
        err.to_string().contains("tax cache") && err.to_string().contains("not exist"),
        "Must refuse when tax cache is missing: {}",
        err
    );
    rpc_stop.store(true, Ordering::Relaxed);
}

#[test]
fn test_live_startup_refused_when_tax_cache_expired() {
    let _lock = lock_env();
    let tmp = tempdir().unwrap();
    let rpc_stop = Arc::new(AtomicBool::new(false));
    let rpc_url = spawn_fake_rpc_with_nonce(rpc_stop.clone(), Some("0x1"));
    let key_file = create_valid_key_file(tmp.path());
    let limits_file = create_valid_limits_file(tmp.path());

    let old_ts = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_secs()
        .saturating_sub(25 * 3600); // 25 hours old (> 24h)
    let expired_tax_json = serde_json::json!({
        "tax_results": {
            "0x0bd7d308f8e1639fab988df18a8011f41eacad73": {
                "buy_tax_bps": 0,
                "sell_tax_bps": 0,
                "status": "KNOWN",
                "probed_at": old_ts
            }
        }
    });
    let expired_tax_path = tmp.path().join("expired_tax.json");
    std::fs::write(&expired_tax_path, expired_tax_json.to_string()).unwrap();

    let mut args = make_base_run_args(tmp.path(), &rpc_url, Some(key_file), Some(limits_file));
    args.tax_cache = expired_tax_path;

    std::env::set_var("RH_LIVE_ARMED", "1");
    let err = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
    std::env::remove_var("RH_LIVE_ARMED");
    assert!(
        err.to_string().contains("tax cache") && err.to_string().contains("expired"),
        "Must refuse when tax cache is expired: {}",
        err
    );
    rpc_stop.store(true, Ordering::Relaxed);
}

#[test]
fn test_live_running_tax_cache_expiry_triggers_latched_halt() {
    let tmp = tempdir().unwrap();
    let fresh_ts = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_secs();
    let fresh_tax_json = serde_json::json!({
        "tax_results": {
            "0x0bd7d308f8e1639fab988df18a8011f41eacad73": {
                "buy_tax_bps": 0,
                "sell_tax_bps": 0,
                "status": "KNOWN",
                "probed_at": fresh_ts
            }
        }
    });
    let tax_path = tmp.path().join("dynamic_tax.json");
    std::fs::write(&tax_path, fresh_tax_json.to_string()).unwrap();

    let clock = Arc::new(SystemClock::new());
    let state_dir = tmp.path().join("state");
    std::fs::create_dir_all(&state_dir).unwrap();
    std::fs::set_permissions(&state_dir, std::fs::Permissions::from_mode(0o700)).unwrap();
    let state_file = state_dir.join("state.json");
    let state_flock = StateFlock::acquire(&state_file);
    let kill_checker = KillFileChecker::new(state_dir.join("LIVE_STOP"));
    let journal = Arc::new(PresendJournal::open(&state_dir.join("journal.bin")).unwrap());
    let events = Arc::new(EventsLogger::open(&state_dir.join("events.jsonl")).unwrap());
    let tracker = Arc::new(OutcomeTracker::new());
    let gate_cfg = GateConfig {
        mode: "live".to_string(),
        armed: true,
        cli_confirmed: true,
        max_quote_lag_blocks: 10,
        max_head_age_ms: 300,
        initial_nonce: 0,
        executor: EXECUTOR_ADDR.to_string(),
        require_nonce_snapshot: false,
        nonce_ahead_grace_ns: 500_000_000,
        poller_stale_bound_ns: 2_000_000_000,
        poller_continuous_stale_halt_ns: 10_000_000_000,
    };
    let gate = Arc::new(Gate::new(
        clock,
        gate_cfg,
        state_flock,
        kill_checker,
        journal,
        events,
        tracker,
    ));

    assert!(!gate.is_halted());

    let stop_tax = Arc::new(AtomicBool::new(false));
    let gate_tax = gate.clone();
    let tax_path_clone = tax_path.clone();
    let stop_tax_clone = stop_tax.clone();

    // Spawn the exact watchdog used in runner
    let watchdog = std::thread::spawn(move || {
        while !stop_tax_clone.load(Ordering::Relaxed) && !gate_tax.is_halted() {
            std::thread::sleep(Duration::from_millis(20));
            if let Err(_e) = rh_engine::tax_guard::validate_tax_cache_freshness(
                &tax_path_clone,
                rh_engine::tax_guard::DEFAULT_MAX_TAX_CACHE_AGE_SECONDS,
            ) {
                gate_tax.halt_with_alert("TAX_CACHE_EXPIRED", 86400);
                break;
            }
        }
    });

    std::thread::sleep(Duration::from_millis(60));
    assert!(
        !gate.is_halted(),
        "Gate must remain running while tax cache is fresh"
    );

    // Overwrite with expired tax cache (25h old)
    let expired_ts = fresh_ts.saturating_sub(25 * 3600);
    let expired_tax_json = serde_json::json!({
        "tax_results": {
            "0x0bd7d308f8e1639fab988df18a8011f41eacad73": {
                "buy_tax_bps": 0,
                "sell_tax_bps": 0,
                "status": "KNOWN",
                "probed_at": expired_ts
            }
        }
    });
    std::fs::write(&tax_path, expired_tax_json.to_string()).unwrap();

    // Wait for watchdog to trigger halt
    watchdog.join().unwrap();

    assert!(
        gate.is_halted(),
        "Gate must be halted after tax cache expired while running"
    );
    assert_eq!(gate.halt_reason().as_deref(), Some("TAX_CACHE_EXPIRED"));
    assert!(gate.is_halt_latched(), "Halt must be latched");
    stop_tax.store(true, Ordering::Relaxed);
}

#[test]
fn test_live_timing_missing_parameters_refuses_startup() {
    let _lock = lock_env();
    let tmp = tempdir().unwrap();
    let rpc_stop = Arc::new(AtomicBool::new(false));
    let rpc_url = spawn_fake_rpc_with_nonce(rpc_stop.clone(), Some("0x1"));
    let key_file = create_valid_key_file(tmp.path());
    let limits_file = create_valid_limits_file(tmp.path());

    // 1. Missing max_head_age_ms
    let mut args = make_base_run_args(
        tmp.path(),
        &rpc_url,
        Some(key_file.clone()),
        Some(limits_file.clone()),
    );
    args.max_head_age_ms = None;
    std::env::set_var("RH_LIVE_ARMED", "1");
    let err = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
    std::env::remove_var("RH_LIVE_ARMED");
    assert!(
        format!("{err:#}").contains("max-head-age-ms"),
        "Must refuse missing max-head-age-ms: {err:#}"
    );

    // 2. Missing head_stale_halt_ms
    let mut args = make_base_run_args(
        tmp.path(),
        &rpc_url,
        Some(key_file.clone()),
        Some(limits_file.clone()),
    );
    args.head_stale_halt_ms = None;
    std::env::set_var("RH_LIVE_ARMED", "1");
    let err = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
    std::env::remove_var("RH_LIVE_ARMED");
    assert!(
        format!("{err:#}").contains("head-stale-halt-ms"),
        "Must refuse missing head-stale-halt-ms: {err:#}"
    );

    // 3. Missing nonce_ahead_grace_ns
    let mut args = make_base_run_args(
        tmp.path(),
        &rpc_url,
        Some(key_file.clone()),
        Some(limits_file.clone()),
    );
    args.nonce_ahead_grace_ns = None;
    std::env::set_var("RH_LIVE_ARMED", "1");
    let err = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
    std::env::remove_var("RH_LIVE_ARMED");
    assert!(
        format!("{err:#}").contains("nonce-ahead-grace-ns"),
        "Must refuse missing nonce-ahead-grace-ns: {err:#}"
    );

    // 4. Missing poller_stale_bound_ns
    let mut args = make_base_run_args(
        tmp.path(),
        &rpc_url,
        Some(key_file.clone()),
        Some(limits_file.clone()),
    );
    args.poller_stale_bound_ns = None;
    std::env::set_var("RH_LIVE_ARMED", "1");
    let err = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
    std::env::remove_var("RH_LIVE_ARMED");
    assert!(
        format!("{err:#}").contains("poller-stale-bound-ns"),
        "Must refuse missing poller-stale-bound-ns: {err:#}"
    );

    // 5. Missing poller_continuous_stale_halt_ns
    let mut args = make_base_run_args(tmp.path(), &rpc_url, Some(key_file), Some(limits_file));
    args.poller_continuous_stale_halt_ns = None;
    std::env::set_var("RH_LIVE_ARMED", "1");
    let err = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
    std::env::remove_var("RH_LIVE_ARMED");
    assert!(
        format!("{err:#}").contains("poller-continuous-stale-halt-ns"),
        "Must refuse missing poller-continuous-stale-halt-ns: {err:#}"
    );

    rpc_stop.store(true, Ordering::Relaxed);
}

#[test]
fn test_live_timing_combination_checks_refuse_startup() {
    let _lock = lock_env();
    let tmp = tempdir().unwrap();
    let rpc_stop = Arc::new(AtomicBool::new(false));
    let rpc_url = spawn_fake_rpc_with_nonce(rpc_stop.clone(), Some("0x1"));
    let key_file = create_valid_key_file(tmp.path());
    let limits_file = create_valid_limits_file(tmp.path());

    // 1. head_stale_halt_ms <= max_head_age_ms (e.g. 300 <= 300)
    let mut args = make_base_run_args(
        tmp.path(),
        &rpc_url,
        Some(key_file.clone()),
        Some(limits_file.clone()),
    );
    args.max_head_age_ms = Some(300);
    args.head_stale_halt_ms = Some(300);
    std::env::set_var("RH_LIVE_ARMED", "1");
    let err = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
    std::env::remove_var("RH_LIVE_ARMED");
    assert!(
        format!("{err:#}").contains("head_stale_halt_ms must exceed max_head_age_ms"),
        "Must refuse when head_stale_halt_ms <= max_head_age_ms: {err:#}"
    );

    // 2. max_head_age_ms > 1000 (e.g. 1001)
    let mut args = make_base_run_args(
        tmp.path(),
        &rpc_url,
        Some(key_file.clone()),
        Some(limits_file.clone()),
    );
    args.max_head_age_ms = Some(1001);
    args.head_stale_halt_ms = Some(600_000);
    std::env::set_var("RH_LIVE_ARMED", "1");
    let err = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
    std::env::remove_var("RH_LIVE_ARMED");
    assert!(
        format!("{err:#}").contains("max_head_age_ms must be <= 1000"),
        "Must refuse when max_head_age_ms > 1000: {err:#}"
    );

    // 3. live poller snapshot bound > 2s (e.g. 2_000_000_001 ns)
    let mut args = make_base_run_args(tmp.path(), &rpc_url, Some(key_file), Some(limits_file));
    args.poller_stale_bound_ns = Some(2_000_000_001);
    std::env::set_var("RH_LIVE_ARMED", "1");
    let err = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
    std::env::remove_var("RH_LIVE_ARMED");
    assert!(
        format!("{err:#}").contains("live poller snapshot bound must be <= 2000000000 ns"),
        "Must refuse when live snapshot bound > 2s: {err:#}"
    );

    rpc_stop.store(true, Ordering::Relaxed);
}

#[test]
fn test_live_startup_refused_when_address_mismatches() {
    let _lock = lock_env();
    let tmp = tempdir().unwrap();
    let rpc_stop = Arc::new(AtomicBool::new(false));
    let rpc_url = spawn_fake_rpc_with_nonce(rpc_stop.clone(), Some("0x1"));
    let key_file = create_valid_key_file(tmp.path());
    let limits_file = create_valid_limits_file(tmp.path());

    let mut args = make_base_run_args(tmp.path(), &rpc_url, Some(key_file), Some(limits_file));
    args.signer_expected_address = Some("0x1111111111111111111111111111111111111111".to_string()); // Mismatch!

    std::env::set_var("RH_LIVE_ARMED", "1");
    let err = run_engine(args, Arc::new(AtomicBool::new(false))).unwrap_err();
    std::env::remove_var("RH_LIVE_ARMED");
    assert!(
        err.to_string().contains("signer load failed") || err.to_string().contains("address"),
        "Must refuse when expected address mismatches derived address: {}",
        err
    );
    rpc_stop.store(true, Ordering::Relaxed);
}

#[test]
fn test_live_startup_refuses_without_bridge_lease() {
    let _lock = lock_env();
    let tmp = tempdir().unwrap();
    let stop = Arc::new(AtomicBool::new(false));
    let rpc_url = spawn_fake_rpc_with_nonce(stop.clone(), Some("0x1"));
    let key_file = create_valid_key_file(tmp.path());
    let limits_file = create_valid_limits_file(tmp.path());

    let mut args = make_base_run_args(tmp.path(), &rpc_url, Some(key_file), Some(limits_file));
    args.bridge_startup_timeout_seconds = 1;

    std::env::set_var("RH_LIVE_ARMED", "1");
    let res = run_engine(args, Arc::new(AtomicBool::new(false)));
    std::env::remove_var("RH_LIVE_ARMED");
    stop.store(true, Ordering::Relaxed);

    let err = res.unwrap_err();
    assert!(
        err.to_string().contains("no active bridge lease"),
        "Live startup must refuse when the bridge does not grant a valid lease: {}",
        err
    );
}

// -----------------------------------------------------------------------------
// B. OrderPath live mode order rejection tests
// -----------------------------------------------------------------------------

fn make_test_gate_and_submitter(dir: &Path) -> (Arc<Gate>, Submitter) {
    std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700)).unwrap();
    let clock = Arc::new(SystemClock::new());
    let cfg = GateConfig {
        mode: "refuse".to_string(),
        armed: true,
        cli_confirmed: true,
        max_quote_lag_blocks: 100,
        max_head_age_ms: 300,
        initial_nonce: 0,
        executor: EXECUTOR_ADDR.to_string(),
        require_nonce_snapshot: true,
        nonce_ahead_grace_ns: 500_000_000,
        poller_stale_bound_ns: 2_000_000_000,
        poller_continuous_stale_halt_ns: 10_000_000_000,
    };
    let lock_path = dir.join("test.lock");
    let flock = StateFlock::acquire(&lock_path);
    let kill_checker = KillFileChecker::new(dir.join("LIVE_STOP"));
    let journal = PresendJournal::open(&dir.join("journal.bin")).unwrap();
    let events = Arc::new(EventsLogger::open(&dir.join("events.jsonl")).unwrap());
    let tracker = Arc::new(OutcomeTracker::new());
    let gate = Arc::new(Gate::new(
        clock,
        cfg,
        flock,
        kill_checker,
        Arc::new(journal),
        events,
        tracker,
    ));
    let block_clock: rh_ctl::clock::DynBlockClock = Arc::new(MockBlockClock::new(100));
    let submitter =
        Submitter::new_unsigned(gate.clone(), None, block_clock, SubmitMode::Refuse).unwrap();
    (gate, submitter)
}

#[test]
fn test_live_order_refused_when_nonce_poller_missing() {
    let tmp = tempdir().unwrap();
    let (gate, submitter) = make_test_gate_and_submitter(tmp.path());
    let diag = Arc::new(AuxDiagWriter::spawn(tmp.path(), tmp.path(), 10, 1024).unwrap());
    let gas_cache = Arc::new(GasPriceCache::default());
    gas_cache.set(1_000_000);
    let (aux_tx, _) = channel();

    let adapter_cfg = OrderAdapterConfig {
        max_fee_multiplier: 2.0,
        gas_limit_multiplier: 1.3,
        min_block_margin: 15,
        min_deadline_margin_s: 1.5,
        max_order_age_ms: 1500.0,
        eth_usd_start: None,
        eth_usd_drift_max: 0.2,
        run_id: "test".to_string(),
    };

    // Live mode enabled, but nonce_cache is None
    let mut order_path = OrderPath::new(
        gate,
        submitter,
        None,
        adapter_cfg,
        Arc::new(rh_plan::LivePlanConfig::default()),
        json!({}),
        diag,
        gas_cache,
        2000,
        aux_tx,
        Duration::from_millis(50),
    )
    .with_nonce_cache(None, true); // is_live_mode = true

    let order = json!({"order_id": "ord-test-1"});
    let stamps = OrderStamps {
        t_log_recv: 0,
        detected_at_utc: 1000.0,
        t_feed_arrival: None,
        t_pipeline_done: 0,
        t_order_built: 0,
        owner_source_epoch: None,
        owner_source_hash: None,
    };
    let res = order_path.handle_order(&order, &stamps, 100);
    match res {
        OrderResult::Refused { code, detail } => {
            assert_eq!(code, "nonce_poller_missing");
            assert!(detail.contains("live mode requires active nonce poller"));
        }
        other => panic!("Expected Refused nonce_poller_missing, got {:?}", other),
    }
}

#[test]
fn test_live_order_refused_when_nonce_poller_stale() {
    let tmp = tempdir().unwrap();
    let (gate, submitter) = make_test_gate_and_submitter(tmp.path());
    let diag = Arc::new(AuxDiagWriter::spawn(tmp.path(), tmp.path(), 10, 1024).unwrap());
    let gas_cache = Arc::new(GasPriceCache::default());
    gas_cache.set(1_000_000);
    let (aux_tx, _) = channel();

    let adapter_cfg = OrderAdapterConfig {
        max_fee_multiplier: 2.0,
        gas_limit_multiplier: 1.3,
        min_block_margin: 15,
        min_deadline_margin_s: 1.5,
        max_order_age_ms: 1500.0,
        eth_usd_start: None,
        eth_usd_drift_max: 0.2,
        run_id: "test".to_string(),
    };

    // NonceCache is uninitialized (never updated) -> stale!
    let nonce_cache = Arc::new(NonceCache::default());

    let mut order_path = OrderPath::new(
        gate,
        submitter,
        None,
        adapter_cfg,
        Arc::new(rh_plan::LivePlanConfig::default()),
        json!({}),
        diag,
        gas_cache,
        2000,
        aux_tx,
        Duration::from_millis(50),
    )
    .with_nonce_cache(Some(nonce_cache), true); // is_live_mode = true

    let order = json!({"order_id": "ord-test-stale"});
    let stamps = OrderStamps {
        t_log_recv: 0,
        detected_at_utc: 1000.0,
        t_feed_arrival: None,
        t_pipeline_done: 0,
        t_order_built: 0,
        owner_source_epoch: None,
        owner_source_hash: None,
    };
    let res = order_path.handle_order(&order, &stamps, 100);
    match res {
        OrderResult::Refused { code, detail } => {
            assert_eq!(code, "nonce_poller_stale");
            assert!(detail.contains("stale (> 10s)"));
        }
        other => panic!("Expected Refused nonce_poller_stale, got {:?}", other),
    }
}

#[test]
fn test_live_order_not_refused_by_nonce_poller_when_fresh() {
    let tmp = tempdir().unwrap();
    let (gate, submitter) = make_test_gate_and_submitter(tmp.path());
    let diag = Arc::new(AuxDiagWriter::spawn(tmp.path(), tmp.path(), 10, 1024).unwrap());
    let gas_cache = Arc::new(GasPriceCache::default());
    gas_cache.set(1_000_000);
    let (aux_tx, _) = channel();

    let adapter_cfg = OrderAdapterConfig {
        max_fee_multiplier: 2.0,
        gas_limit_multiplier: 1.3,
        min_block_margin: 15,
        min_deadline_margin_s: 1.5,
        max_order_age_ms: 1500.0,
        eth_usd_start: None,
        eth_usd_drift_max: 0.2,
        run_id: "test".to_string(),
    };

    let nonce_cache = Arc::new(NonceCache::default());
    nonce_cache.set(42); // Fresh update!

    let mut order_path = OrderPath::new(
        gate,
        submitter,
        None,
        adapter_cfg,
        Arc::new(rh_plan::LivePlanConfig::default()),
        json!({}),
        diag,
        gas_cache,
        2000,
        aux_tx,
        Duration::from_millis(50),
    )
    .with_nonce_cache(Some(nonce_cache), true); // is_live_mode = true

    let order = json!({"order_id": "ord-test-fresh"});
    let stamps = OrderStamps {
        t_log_recv: 0,
        detected_at_utc: 1000.0,
        t_feed_arrival: None,
        t_pipeline_done: 0,
        t_order_built: 0,
        owner_source_epoch: None,
        owner_source_hash: None,
    };
    let res = order_path.handle_order(&order, &stamps, 100);
    if let OrderResult::Refused { code, .. } = res {
        assert_ne!(
            code, "nonce_poller_missing",
            "Must not be refused for missing poller"
        );
        assert_ne!(
            code, "nonce_poller_stale",
            "Must not be refused for stale poller"
        );
    }
}

#[test]
fn test_non_live_mode_ignores_missing_nonce_poller() {
    let tmp = tempdir().unwrap();
    let (gate, submitter) = make_test_gate_and_submitter(tmp.path());
    let diag = Arc::new(AuxDiagWriter::spawn(tmp.path(), tmp.path(), 10, 1024).unwrap());
    let gas_cache = Arc::new(GasPriceCache::default());
    gas_cache.set(1_000_000);
    let (aux_tx, _) = channel();

    let adapter_cfg = OrderAdapterConfig {
        max_fee_multiplier: 2.0,
        gas_limit_multiplier: 1.3,
        min_block_margin: 15,
        min_deadline_margin_s: 1.5,
        max_order_age_ms: 1500.0,
        eth_usd_start: None,
        eth_usd_drift_max: 0.2,
        run_id: "test".to_string(),
    };

    // Non-live mode: is_live_mode = false, nonce_cache = None
    let mut order_path = OrderPath::new(
        gate,
        submitter,
        None,
        adapter_cfg,
        Arc::new(rh_plan::LivePlanConfig::default()),
        json!({}),
        diag,
        gas_cache,
        2000,
        aux_tx,
        Duration::from_millis(50),
    )
    .with_nonce_cache(None, false);

    let order = json!({"order_id": "ord-test-non-live"});
    let stamps = OrderStamps {
        t_log_recv: 0,
        detected_at_utc: 1000.0,
        t_feed_arrival: None,
        t_pipeline_done: 0,
        t_order_built: 0,
        owner_source_epoch: None,
        owner_source_hash: None,
    };
    let res = order_path.handle_order(&order, &stamps, 100);
    if let OrderResult::Refused { code, .. } = res {
        assert_ne!(
            code, "nonce_poller_missing",
            "Non-live mode must not enforce live nonce poller gate"
        );
        assert_ne!(
            code, "nonce_poller_stale",
            "Non-live mode must not enforce live nonce poller gate"
        );
    }
}
