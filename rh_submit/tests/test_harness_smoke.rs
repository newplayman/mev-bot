use serde_json::Value;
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
    let golden_record_str = first_golden_line.expect("no ok golden record found");
    let golden_record: Value = serde_json::from_str(&golden_record_str).unwrap();
    let initial_nonce = golden_record["inputs"]["nonce"].as_u64().expect("nonce");

    let synth_file_path = test_dir.join("synthetic_orders.jsonl");
    {
        let mut f = File::create(&synth_file_path).expect("create synth file");
        writeln!(f, "{}", golden_record_str).expect("write synth file");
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
        if sock_path.exists() {
            if let Ok(s) = UnixStream::connect(&sock_path) {
                stream = Some(s);
                break;
            }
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
    assert_eq!(hello_val["version"], "0.3.0");
    assert_eq!(hello_val["local_nonce"], initial_nonce);

    // 4. Send `grant_lease`
    let lease_id = "harness-smoke-lease-01";
    let grant_msg = serde_json::json!({
        "type": "grant_lease",
        "seq": 1,
        "ts_ms": 1_700_000_000_000u64,
        "lease_id": lease_id,
        "max_orders": 5,
        "max_spend_wei": 10_000_000_000_000_000_000u128,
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
        "ts_ms": 1_700_000_000_010u64,
        "governor_ok": true,
        "daily_remaining_wei": 10_000_000_000_000_000_000u128,
        "lease_id": lease_id,
        "lease_ttl_refreshed": true
    });
    writeln!(writer, "{}", hb_msg).unwrap();
    writer.flush().unwrap();

    // 7. Receive `order_sent`
    let sent_line = read_line_timeout(&mut reader, 10000);
    let sent_val: Value = serde_json::from_str(&sent_line).expect("parse order_sent");
    assert_eq!(sent_val["type"], "order_sent");
    let order_id = sent_val["order_id"].as_str().expect("order_id").to_string();
    let tx_hash = sent_val["tx_hash"].as_str().expect("tx_hash").to_string();
    assert!(tx_hash.starts_with("0x"), "tx_hash must start with 0x: {}", tx_hash);

    // 8. Receive `order_outcome` and verify v0.3 deltas:
    //    - tx_hash present and matching order_sent
    //    - token_deltas schema: [{"token": "0x...", "holder": "0x...", "amount": "<signed decimal string>"}]
    let outcome_line = read_line_timeout(&mut reader, 10000);
    let outcome_val: Value = serde_json::from_str(&outcome_line).expect("parse order_outcome");
    assert_eq!(outcome_val["type"], "order_outcome");
    assert_eq!(outcome_val["order_id"], order_id);
    assert_eq!(outcome_val["tx_hash"], tx_hash);
    assert_eq!(outcome_val["result"], "success");

    let deltas = outcome_val["token_deltas"].as_array().expect("token_deltas array");
    assert!(!deltas.is_empty(), "token_deltas must not be empty");
    for d in deltas {
        assert!(d["token"].as_str().unwrap().starts_with("0x"));
        assert!(d["holder"].as_str().unwrap().starts_with("0x"));
        let amt_str = d["amount"].as_str().expect("amount must be string");
        amt_str.parse::<i128>().expect("amount must parse as signed decimal integer");
    }

    // 9. Send `outcome_ack`
    let outcome_ack = serde_json::json!({
        "type": "outcome_ack",
        "seq": 3,
        "ts_ms": 1_700_000_000_100u64,
        "order_id": order_id,
        "governor_ok": true,
        "lease_remaining_orders": 4,
        "lease_remaining_wei": 9_999_000_000_000_000_000u128
    });
    writeln!(writer, "{}", outcome_ack).unwrap();
    writer.flush().unwrap();

    // 10. Wait for harness child process to exit cleanly (0)
    let exit_status = child.wait().expect("child wait");
    assert!(
        exit_status.success(),
        "rh-ctl-harness should exit with 0 after --exit-after-orders, got: {:?}",
        exit_status.code()
    );

    // 11. Verify <state-dir>/ctl_trace.jsonl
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
        lines.len() >= 7,
        "trace should have at least 7 entries (hello, grant, ack, hb, sent, outcome, ack), got {}",
        lines.len()
    );

    // Verify ordering and structure
    let expected_types = ["hello", "grant_lease", "lease_ack", "heartbeat", "order_sent", "order_outcome", "outcome_ack"];
    for (i, &expected_type) in expected_types.iter().enumerate() {
        let entry: Value = serde_json::from_str(lines[i]).unwrap();
        assert!(entry.get("timestamp_ms").is_some());
        assert!(entry.get("direction").is_some());
        assert_eq!(
            entry["msg"]["type"],
            expected_type,
            "trace line {} type mismatch",
            i
        );
    }

    println!("VERIFIED: rh-ctl-harness smoke test completed successfully with full protocol flow and trace logging!");
}
