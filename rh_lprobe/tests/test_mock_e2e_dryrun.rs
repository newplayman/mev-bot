use clap::Parser;
use rh_lprobe::config::Cli;
use rh_lprobe::feed::{FeedError, FeedReceiver};
use rh_lprobe::probe::LandingProbeRunner;
use std::fs::File;
use std::io::{Read, Write};
use std::net::TcpListener;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread;
use std::time::Duration;

#[cfg(unix)]
use std::os::unix::fs::PermissionsExt;

fn create_temp_key_file() -> (tempfile::TempDir, PathBuf, String) {
    let dir = tempfile::tempdir().unwrap();
    #[cfg(unix)]
    {
        let mut dir_perms = std::fs::metadata(dir.path()).unwrap().permissions();
        dir_perms.set_mode(0o700);
        std::fs::set_permissions(dir.path(), dir_perms).unwrap();
    }

    let key_hex = "4c0883a69102937d6231471b5dbb6204fe5129617082792ae468d01a07472314";
    let expected_addr_str = "0xd1ebb375c7a860d866ed9d8061f95ccbd525d510";
    let key_path = dir.path().join("fixture.key");
    {
        let mut f = File::create(&key_path).unwrap();
        f.write_all(key_hex.as_bytes()).unwrap();
        #[cfg(unix)]
        {
            let mut perms = std::fs::metadata(&key_path).unwrap().permissions();
            perms.set_mode(0o600);
            std::fs::set_permissions(&key_path, perms).unwrap();
        }
    }

    (dir, key_path, expected_addr_str.to_string())
}

#[test]
fn test_mock_offline_dryrun_end_to_end() {
    let (_key_dir, key_path, expected_addr) = create_temp_key_file();
    let temp_dir = tempfile::tempdir().unwrap();
    let out_jsonl = temp_dir.path().join("out.jsonl");
    let summary_json = temp_dir.path().join("summary.json");

    // 1. Mock Local RPC Server (HTTP)
    let rpc_listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let rpc_port = rpc_listener.local_addr().unwrap().port();
    let rpc_stop = Arc::new(AtomicBool::new(false));
    let rpc_stop_clone = rpc_stop.clone();

    let _rpc_server = thread::spawn(move || {
        while !rpc_stop_clone.load(Ordering::Relaxed) {
            rpc_listener.set_nonblocking(true).unwrap();
            let (mut stream, _) = match rpc_listener.accept() {
                Ok(pair) => pair,
                Err(_) => {
                    thread::sleep(Duration::from_millis(10));
                    continue;
                }
            };
            stream.set_nonblocking(false).unwrap();

            let mut buf = [0u8; 4096];
            let n = match stream.read(&mut buf) {
                Ok(n) if n > 0 => n,
                _ => continue,
            };
            let req = String::from_utf8_lossy(&buf[..n]);

            let resp_json = if req.contains("eth_estimateGas") {
                r#"{"jsonrpc":"2.0","id":1,"result":"0x5a8a"}"#.to_string()
            } else if req.contains("eth_getTransactionCount") {
                r#"{"jsonrpc":"2.0","id":1,"result":"0xa"}"#.to_string()
            } else if req.contains("eth_gasPrice") {
                r#"{"jsonrpc":"2.0","id":1,"result":"0x5f5e100"}"#.to_string()
            } else if req.contains(r#""latest",false"#) {
                r#"{"jsonrpc":"2.0","id":1,"result":{"number":"0x42","baseFeePerGas":"0x100000","transactions":[]}}"#.to_string()
            } else if req.contains("eth_getBlockByNumber") {
                let blk_hex = if let Some(body_pos) = req.find("\r\n\r\n") {
                    let body = &req[body_pos + 4..];
                    let v: serde_json::Value = serde_json::from_str(body).unwrap_or_default();
                    v.get("params")
                        .and_then(|p| p.get(0))
                        .and_then(|h| h.as_str())
                        .unwrap_or("0x42")
                        .to_string()
                } else {
                    "0x42".to_string()
                };

                let query_num =
                    u64::from_str_radix(blk_hex.strip_prefix("0x").unwrap_or(&blk_hex), 16)
                        .unwrap_or(0);
                let mut raw_tx = [0u8; 32];
                raw_tx[0..8].copy_from_slice(&query_num.to_be_bytes());
                let block_tx_hash =
                    format!("0x{}", hex::encode(rh_lprobe::tx::keccak256(&raw_tx))).to_lowercase();
                let txs = vec![block_tx_hash];

                serde_json::json!({
                    "jsonrpc": "2.0",
                    "id": 1,
                    "result": {
                        "number": blk_hex,
                        "timestamp": "0x60000000",
                        "transactions": txs
                    }
                })
                .to_string()
            } else {
                r#"{"jsonrpc":"2.0","id":1,"result":null}"#.to_string()
            };

            let http_resp = format!(
                "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n{}",
                resp_json.len(),
                resp_json
            );
            let _ = stream.write_all(http_resp.as_bytes());
        }
    });

    // 2. Mock Feed Server (WebSocket)
    let feed_listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let feed_port = feed_listener.local_addr().unwrap().port();
    let feed_stop = Arc::new(AtomicBool::new(false));
    let feed_stop_clone = feed_stop.clone();

    let _feed_server = thread::spawn(move || {
        use base64::Engine;
        feed_listener.set_nonblocking(false).unwrap();
        let (stream, _) = feed_listener.accept().unwrap();
        let mut ws = tungstenite::accept(stream).unwrap();

        // Push frames continuously with sequential blocks: 0x42 = 66
        let mut i = 0u64;
        while !feed_stop_clone.load(Ordering::Relaxed) {
            let seq = 66 + i;
            i += 1;

            let mut raw_tx = [0u8; 32];
            raw_tx[0..8].copy_from_slice(&seq.to_be_bytes());
            let mut raw_l2 = vec![4u8];
            raw_l2.extend_from_slice(&raw_tx);
            let l2_b64 = base64::engine::general_purpose::STANDARD.encode(&raw_l2);

            let frame = serde_json::json!({
                "version": 1,
                "messages": [
                    {
                        "sequenceNumber": seq,
                        "message": {
                            "message": {
                                "header": {
                                    "blockNumber": seq
                                },
                                "l2Msg": l2_b64
                            }
                        }
                    }
                ]
            });
            let frame_json = frame.to_string();
            if ws.write(tungstenite::Message::Text(frame_json)).is_err() {
                break;
            }
            let _ = ws.flush();
            thread::sleep(Duration::from_millis(20));
        }
    });

    let read_rpc_url = format!("http://127.0.0.1:{}", rpc_port);
    let feed_url = format!("ws://127.0.0.1:{}", feed_port);

    let cli = Cli::parse_from([
        "rh-lprobe",
        "--delays-ms",
        "0,2",
        "--per-delay",
        "1",
        "--block-stride",
        "1",
        "--max-txs",
        "2",
        "--max-fee-wei",
        "50000000",
        "--read-rpc",
        &read_rpc_url,
        "--feed-url",
        &feed_url,
        "--key-file",
        key_path.to_str().unwrap(),
        "--expected-address",
        &expected_addr,
        "--out",
        out_jsonl.to_str().unwrap(),
        "--summary",
        summary_json.to_str().unwrap(),
    ]);

    let stop_flag = Arc::new(AtomicBool::new(false));
    let mut runner = LandingProbeRunner::new(cli, stop_flag);

    let run_res = runner.run();
    assert!(run_res.is_ok(), "Runner failed: {:?}", run_res);

    // Verify output files exist and are populated
    assert!(out_jsonl.exists(), "out.jsonl must exist");
    assert!(summary_json.exists(), "summary.json must exist");

    let out_content = std::fs::read_to_string(&out_jsonl).unwrap();
    let lines: Vec<&str> = out_content.lines().collect();
    assert_eq!(lines.len(), 2, "Expected 2 probe lines");

    for line in lines {
        assert!(line.contains(r#""dry_run":true"#));
        assert!(line.contains(r#""bytes_written_ns":0"#));
        assert!(line.contains(r#""raw_tx_hex":"0x"#));
        let record: serde_json::Value = serde_json::from_str(line).unwrap();
        assert_eq!(record["gas_limit"].as_u64(), Some(27_814));
        let trigger_arrival = record["feed_arrival_ns"].as_u64().unwrap();
        assert!(record["next_block_feed_arrival_ns"].as_u64().unwrap() >= trigger_arrival);
        assert!(record["next_next_block_feed_arrival_ns"].as_u64().unwrap() >= trigger_arrival);
    }

    let summary_content = std::fs::read_to_string(&summary_json).unwrap();
    assert!(summary_content.contains(r#""total_probes_sent": 2"#));

    rpc_stop.store(true, Ordering::Relaxed);
    feed_stop.store(true, Ordering::Relaxed);
}

#[test]
fn feed_close_frame_is_a_fatal_disconnect() {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let feed_url = format!("ws://127.0.0.1:{}", listener.local_addr().unwrap().port());
    let server = thread::spawn(move || {
        let (stream, _) = listener.accept().unwrap();
        let mut ws = tungstenite::accept(stream).unwrap();
        ws.write(tungstenite::Message::Close(None)).unwrap();
        ws.flush().unwrap();
    });

    let mut feed = FeedReceiver::connect(&feed_url).unwrap();
    let result = feed.next_messages(&AtomicBool::new(false));

    assert!(matches!(result, Err(FeedError::Disconnected)));
    server.join().unwrap();
}
