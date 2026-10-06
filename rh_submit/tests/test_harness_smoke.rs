use serde_json::{json, Value};
use std::fs::File;
use std::io::{BufRead, BufReader, Write};
use std::os::unix::fs::PermissionsExt;
use std::os::unix::net::UnixStream;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

fn get_harness_bin() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_rh-ctl-harness"))
}

fn get_golden_path() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .expect("parent dir")
        .join("tools/live/golden/p2_golden_15dbb6e.jsonl")
}

fn read_line_timeout(reader: &mut BufReader<UnixStream>, timeout_ms: u64) -> String {
    let start = Instant::now();
    let mut line = String::new();
    while start.elapsed() < Duration::from_millis(timeout_ms) {
        match reader.read_line(&mut line) {
            Ok(0) => {
                std::thread::sleep(Duration::from_millis(10));
            }
            Ok(_) => {
                let trimmed = line.trim().to_string();
                if !trimmed.is_empty() {
                    return trimmed;
                }
            }
            Err(ref e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                std::thread::sleep(Duration::from_millis(10));
            }
            Err(e) => panic!("read_line error: {:?}", e),
        }
    }
    panic!("read_line_timeout timed out after {}ms", timeout_ms);
}

#[test]
fn test_harness_full_chain_smoke() {
    let tmp = tempfile::tempdir().expect("tempdir");
    let test_dir = tmp.path();
    std::fs::set_permissions(test_dir, std::fs::Permissions::from_mode(0o700))
        .expect("chmod 0700 test_dir");

    let sock_path = test_dir.join("ctl.sock");
    let state_dir = test_dir.join("state");
    std::fs::create_dir_all(&state_dir).expect("create state_dir");
    std::fs::set_permissions(&state_dir, std::fs::Permissions::from_mode(0o700))
        .expect("chmod 0700 state_dir");

    // 1. Prepare synthetic orders file from golden p2 file
    let golden_path = get_golden_path();
    let golden_file = File::open(&golden_path).expect("open golden file");
    let golden_reader = BufReader::new(golden_file);

    let mut first_golden_line = None;
    for line_res in golden_reader.lines() {
        let line = line_res.expect("read line");
        if line.trim().is_empty() {
            continue;
        }
        let record: Value = serde_json::from_str(&line).expect("parse json");
        if record.get("expected").and_then(|v| v.as_str()) == Some("ok") {
            first_golden_line = Some(line);
            break;
        }
    }
    let mut golden_record: Value = serde_json::from_str(
        &first_golden_line.expect("no ok golden record found"),
    )
    .unwrap();
    let current_now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .expect("time")
        .as_secs_f64();
    let current_now_ms = (current_now * 1000.0) as u64;
    golden_record["inputs"]["now_unix"] = serde_json::json!(current_now);
    // golden orders predate the N1 tax gate; provide known-zero tax
    golden_record["inputs"]["order"]["tax_status"] = serde_json::json!("KNOWN");
    golden_record["inputs"]["order"]["tax_deficit_bps_cheap"] = serde_json::json!(0.0);
    golden_record["inputs"]["order"]["tax_deficit_bps_expensive"] = serde_json::json!(0.0);
    golden_record["inputs"]["config"] = json!({
        "executor_version": "v2",
        "v2_guard_band": "profit_band",
        "v2_guard_residual_cap": "on",
        "v2_guard_residual_gas": "once",
        "max_amount_in_by_asset": {
            "0x5fc5360d0400a0fd4f2af552add042d716f1d168": 500000000,
            "0x0bd7d308f8e1639fab988df18a8011f41eacad73": "10000000000000000000"
        }
    });
    let initial_nonce = golden_record["inputs"]["nonce"].as_u64().expect("nonce");

    let synth_file_path = test_dir.join("synthetic_orders.jsonl");
    {
        let mut f = File::create(&synth_file_path).expect("create synth file");
        writeln!(f, "{}", serde_json::to_string(&golden_record).unwrap()).expect("write synth file");
    }

    // 2. Launch rh-ctl-harness
    let bin = get_harness_bin();
    let mut child = Command::new(&bin)
        .arg("--ctl-sock")
        .arg(&sock_path)
        .arg("--state-dir")
        .arg(&state_dir)
        .arg("--mode")
        .arg("refuse")
        .arg("--synthetic-orders")
        .arg(&synth_file_path)
        .arg("--synthetic-outcome")
        .arg("success")
        .arg("--exit-after-orders")
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .spawn()
        .expect("spawn rh-ctl-harness");

    // Wait for socket to become ready
    let mut stream = None;
    let start_wait = Instant::now();
    while start_wait.elapsed() < Duration::from_secs(5) {
        if sock_path.exists()
            && let Ok(s) = UnixStream::connect(&sock_path)
        {
            stream = Some(s);
            break;
        }
        std::thread::sleep(Duration::from_millis(20));
    }
    let stream = stream.expect("failed to connect to harness UDS socket within 5s");
    stream
        .set_read_timeout(Some(Duration::from_millis(200)))
        .unwrap();
    let mut reader = BufReader::new(stream.try_clone().unwrap());
    let mut writer = stream;

    // 3. Receive `hello`
    let hello_line = read_line_timeout(&mut reader, 5000);
    let hello_val: Value = serde_json::from_str(&hello_line).expect("parse hello");
    assert_eq!(hello_val["type"], "hello");
    assert_eq!(hello_val["mode"], "refuse");
    assert_eq!(hello_val["version"], "0.3");
    assert_eq!(hello_val["local_nonce"], initial_nonce);

    // 4. Send `grant_lease` (max_orders <= 3 as per v0.3 spec)
    let lease_id = "harness-smoke-lease-01";
    let grant_msg = serde_json::json!({
        "type": "grant_lease",
        "seq": 1,
        "ts_ms": current_now_ms,
        "lease_id": lease_id,
        "max_orders": 3,
        "max_spend_wei": 10_000_000_000_000_000u128,
        "max_gas_wei_per_order": 50_000_000_000_000u64,
        "ttl_s": 3600,
        "nonce_expected": initial_nonce
    });
    writeln!(writer, "{}", grant_msg).unwrap();
    writer.flush().unwrap();

    // 5. Receive `lease_ack` (may receive an idle heartbeat first if unleased timer fired)
    loop {
        let ack_line = read_line_timeout(&mut reader, 5000);
        let ack_val: Value = serde_json::from_str(&ack_line).expect("parse lease_ack");
        assert_eq!(ack_val["type"], "lease_ack");
        if ack_val["lease_id"] == lease_id {
            break;
        }
        if ack_val["lease_id"].is_null() {
            println!("Received unleased idle heartbeat, continuing to wait for grant lease_ack...");
            continue;
        }
        panic!("unexpected lease_id in lease_ack: {:?}", ack_val["lease_id"]);
    }

    // 6. Send `heartbeat` with governor_ok=true to enable execution
    let hb_msg = serde_json::json!({
        "type": "heartbeat",
        "seq": 2,
        "ts_ms": current_now_ms + 10,
        "governor_ok": true,
        "daily_remaining_wei": 10_000_000_000_000_000_000u128,
        "lease_id": lease_id,
        "lease_ttl_refreshed": true
    });
    writeln!(writer, "{}", hb_msg).unwrap();
    writer.flush().unwrap();

    // 7. Receive `refused` (M5: Refuse mode stops BEFORE commit and notifies Python bridge with refused)
    let refused_line = read_line_timeout(&mut reader, 10000);
    let refused_val: Value = serde_json::from_str(&refused_line).expect("parse refused");
    assert_eq!(refused_val["type"], "refused");
    assert_eq!(refused_val["reason"], "refuse_mode");
    println!("VERIFIED: Received M5 refused message with reason=refuse_mode: {:?}", refused_val);

    // 8. Wait for harness child process to exit cleanly (0)
    let exit_status = child.wait().expect("child wait");
    assert!(
        exit_status.success(),
        "rh-ctl-harness should exit with 0 after --exit-after-orders, got: {:?}",
        exit_status.code()
    );

    // 9. M5 Zero Commit Pollution Invariants:
    // Assert journal has 0 entries (no append before commit, prezeroed file remains unwritten)
    let journal_path = state_dir.join("presend_intent.bin");
    if journal_path.exists() {
        use std::io::Read;
        let mut f = std::fs::File::open(&journal_path).expect("open journal file");
        let mut first_bytes = [0u8; 16];
        f.read_exact(&mut first_bytes).expect("read first bytes");
        assert_eq!(
            first_bytes, [0u8; 16],
            "presend journal must have 0 committed entries (all zeros) in refuse mode"
        );
        let journal = rh_ctl::journal::PresendJournal::open(&journal_path).expect("open journal");
        assert_eq!(journal.current_seq(), 0, "journal seq must be 0 in refuse mode");
        let open_orders = journal.recover_open_orders().expect("recover open orders");
        assert!(open_orders.is_empty(), "presend journal must have 0 open orders in refuse mode");
    }

    // 10. Verify <state-dir>/ctl_trace.jsonl
    let trace_path = state_dir.join("ctl_trace.jsonl");
    assert!(trace_path.exists(), "ctl_trace.jsonl must exist");

    // Check permissions: 0600
    let meta = std::fs::metadata(&trace_path).expect("trace metadata");
    let mode = meta.permissions().mode() & 0o777;
    assert_eq!(mode, 0o600, "ctl_trace.jsonl permissions 0{:o} != 0600", mode);

    // Check trace contents
    let content = std::fs::read_to_string(&trace_path).expect("read trace");
    let lines: Vec<&str> = content.lines().filter(|l| !l.trim().is_empty()).collect();
    assert!(
        lines.len() >= 5,
        "trace should have at least 5 entries (hello, grant, ack, hb, refused), got {}",
        lines.len()
    );

    println!("VERIFIED: rh-ctl-harness smoke test completed successfully with full M5 protocol flow and trace logging!");

}
