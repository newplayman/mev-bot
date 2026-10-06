use clap::Parser;
use rh_lprobe::config::{Cli, ConfigValidationError, COMPILED_MAX_FEE_PER_GAS_WEI, HARD_MAX_TXS_CAP};
use rh_lprobe::rpc::{LocalRpcClient, RpcError};
use std::fs::File;
use std::io::{Read, Write};
use std::net::TcpListener;
use std::thread;

fn make_base_cli() -> Cli {
    Cli::parse_from([
        "rh-lprobe",
        "--delays-ms",
        "0,2,5",
        "--per-delay",
        "1",
        "--max-txs",
        "10",
        "--max-fee-wei",
        "50000000",
        "--read-rpc",
        "http://127.0.0.1:8547",
        "--sequencer-url",
        "https://sequencer.mainnet.chain.robinhood.com/",
    ])
}

#[test]
fn test_all_arming_conditions_matrix() {
    let dir = tempfile::tempdir().unwrap();
    let key_path = dir.path().join("test.key");
    File::create(&key_path).unwrap();
    let stop_file = dir.path().join("LIVE_STOP");

    // 1. Baseline: not armed because --live not passed
    let mut cli = make_base_cli();
    cli.key_file = Some(key_path.clone());
    cli.expected_address = Some("0xd1ebb375c7a860d866ed9d8061f95ccbd525d510".into());
    std::env::set_var("RH_LPROBE_ARMED", "1");
    assert!(!cli.is_armed(), "Missing --live must fail-closed to dry-run");

    // 2. Add --live, missing --i-understand-this-sends-real-transactions
    cli.live = true;
    assert!(!cli.is_armed(), "Missing explicit acknowledgement must fail-closed");

    // 3. Add acknowledgement, but unset RH_LPROBE_ARMED env
    cli.i_understand_this_sends_real_transactions = true;
    std::env::remove_var("RH_LPROBE_ARMED");
    assert!(!cli.is_armed(), "Missing RH_LPROBE_ARMED env must fail-closed");

    std::env::set_var("RH_LPROBE_ARMED", "0");
    assert!(!cli.is_armed(), "RH_LPROBE_ARMED=0 must fail-closed");

    // 4. Set RH_LPROBE_ARMED=1, but missing key_file
    std::env::set_var("RH_LPROBE_ARMED", "1");
    cli.key_file = None;
    assert!(!cli.is_armed(), "Missing key_file must fail-closed");

    // 5. Restore key_file, missing expected_address
    cli.key_file = Some(key_path.clone());
    cli.expected_address = None;
    assert!(!cli.is_armed(), "Missing expected_address must fail-closed");

    // 6. Restore expected_address: NOW ALL MET -> ARMED
    cli.expected_address = Some("0xd1ebb375c7a860d866ed9d8061f95ccbd525d510".into());
    cli.live_stop_file = Some(stop_file.clone());
    assert!(cli.is_armed(), "All conditions satisfied -> must be armed");

    // 7. Touch LIVE_STOP file -> immediately disarmed
    File::create(&stop_file).unwrap();
    assert!(!cli.is_armed(), "LIVE_STOP present -> MUST disarm immediately");
    assert!(cli.is_stopped_by_file());
}

#[test]
fn test_upper_limits_and_validation() {
    let mut cli = make_base_cli();

    // 1. max-txs exceeds HARD_MAX_TXS_CAP (60)
    cli.max_txs = HARD_MAX_TXS_CAP + 1;
    let res = cli.validate();
    assert!(matches!(res, Err(ConfigValidationError::MaxTxsExceeded(61))));

    // 2. planned count exceeds max-txs
    cli.max_txs = 5;
    cli.delays_ms = "0,2,5,10,20,40".to_string(); // 6 delays * 1 > 5
    let res_planned = cli.validate();
    assert!(matches!(res_planned, Err(ConfigValidationError::PlannedCountExceedsMax(6, 5))));

    // 3. max-fee exceeds compile-time upper limit of 1 gwei
    cli.max_txs = 10;
    cli.delays_ms = "0,2".to_string();
    cli.max_fee_wei = COMPILED_MAX_FEE_PER_GAS_WEI + 1;
    let res_fee = cli.validate();
    assert!(matches!(res_fee, Err(ConfigValidationError::MaxFeeExceedsCompiledCap(_))));

    // 4. tip exceeds max-fee
    cli.max_fee_wei = 10_000_000;
    cli.tip_wei = 10_000_001;
    let res_tip = cli.validate();
    assert!(matches!(res_tip, Err(ConfigValidationError::TipExceedsMaxFee(_, _))));
}

#[test]
fn test_nonce_pending_mismatch_refuses_run() {
    // Spin up mock RPC server returning pending=5, latest=4
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();

    let server = thread::spawn(move || {
        for _ in 0..2 {
            let (mut stream, _) = listener.accept().unwrap();
            let mut buf = [0u8; 1024];
            let n = stream.read(&mut buf).unwrap();
            let req = String::from_utf8_lossy(&buf[..n]);

            let resp = if req.contains(r#""latest""#) {
                r#"{"jsonrpc":"2.0","id":1,"result":"0x4"}"#
            } else if req.contains(r#""pending""#) {
                r#"{"jsonrpc":"2.0","id":1,"result":"0x5"}"#
            } else {
                r#"{"jsonrpc":"2.0","id":1,"result":"0x0"}"#
            };

            let http_resp = format!(
                "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nContent-Type: application/json\r\n\r\n{}",
                resp.len(),
                resp
            );
            stream.write_all(http_resp.as_bytes()).unwrap();
        }
    });

    let rpc_url = format!("http://127.0.0.1:{}", port);
    let rpc = LocalRpcClient::new(&rpc_url);

    let res = rpc.verify_and_get_nonce("0xd1ebb375c7a860d866ed9d8061f95ccbd525d510");
    assert!(
        matches!(res, Err(RpcError::NonceMismatch(5, 4))),
        "Pending != Latest MUST refuse to run! Got: {:?}",
        res
    );

    server.join().unwrap();
}
