use rh_engine::corpus_writer::CorpusWriter;
use rh_engine::live_rpc::{LiveRpc, LiveRpcConfig};
use rh_engine::recording_rpc::RecordingRpc;
use rh_hotpath::event::NodeFullLog;
use rh_replay::loader::{open_reader, CorpusReader};
use rh_replay::rpc::{FixtureRpc, RpcClient, TapeRpc};
use serde_json::json;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::Duration;
use tempfile::tempdir;

#[test]
fn test_corpus_round_trip() {
    let dir = tempdir().unwrap();
    let corpus_path = dir.path().join("test_corpus.jsonl.gz");

    let log1 = NodeFullLog {
        recv_wall_bits: None,
        recv_ns: 100_000,
        parsed_ns: 200_000,
        block: 100,
        tx_hash: [0x11; 32],
        tx_index: 0,
        log_index: 1,
        address: [0xaa; 20],
        topic0: [0x01; 32],
        removed: false,
        data_len: 4,
        topics: vec![[0x01; 32]],
        data: vec![0x12, 0x34, 0x56, 0x78],
        block_hash: Some([0x99; 32]),
    };

    let log2 = NodeFullLog {
        recv_wall_bits: None,
        recv_ns: 300_000,
        parsed_ns: 400_000,
        block: 101,
        tx_hash: [0x22; 32],
        tx_index: 1,
        log_index: 2,
        address: [0xbb; 20],
        topic0: [0x02; 32],
        removed: false,
        data_len: 0,
        topics: vec![[0x02; 32], [0x03; 32], [0x04; 32]],
        data: Vec::new(),
        block_hash: None,
    };

    let log3 = NodeFullLog {
        recv_wall_bits: None,
        recv_ns: 500_000,
        parsed_ns: 600_000,
        block: 102,
        tx_hash: [0x33; 32],
        tx_index: 2,
        log_index: 3,
        address: [0xcc; 20],
        topic0: [0x05; 32],
        removed: true,
        data_len: 2,
        topics: vec![[0x05; 32]],
        data: vec![0xde, 0xad],
        block_hash: Some([0x88; 32]),
    };

    let original_logs = vec![log1, log2, log3];

    // 1. Write corpus
    {
        let mut writer = CorpusWriter::from_path(&corpus_path, Some("127.0.0.1:8547")).unwrap();
        for log in &original_logs {
            writer.write_log(log).unwrap();
        }
        let count = writer.finish().unwrap();
        assert_eq!(count, 3);
    }

    // 2. Verify raw JSON lines contain _recv_ns and _parsed_ns as u64
    {
        let raw_reader = open_reader(&corpus_path).unwrap();
        let mut lines = raw_reader.lines();
        let meta_line = lines.next().unwrap().unwrap();
        assert!(meta_line.contains("\"_corpus_meta\""));

        for (i, orig) in original_logs.iter().enumerate() {
            let line = lines.next().unwrap().unwrap();
            let parsed_json: serde_json::Value = serde_json::from_str(&line).unwrap();
            let recv_ns = parsed_json.get("_recv_ns").and_then(|v| v.as_u64());
            let parsed_ns = parsed_json.get("_parsed_ns").and_then(|v| v.as_u64());
            assert_eq!(recv_ns, Some(orig.recv_ns), "log {} must have _recv_ns as u64", i);
            assert_eq!(parsed_ns, Some(orig.parsed_ns), "log {} must have _parsed_ns as u64", i);
        }
    }

    // 3. Read using rh_replay::loader
    let reader = open_reader(&corpus_path).expect("open_reader must succeed on generated gz corpus");
    let mut corpus_reader = CorpusReader::new(reader);

    let mut decoded_logs = Vec::new();
    while let Some(raw_log) = corpus_reader.next_log().expect("next_log must succeed") {
        let decoded = raw_log.decode().expect("raw log decode must succeed");
        decoded_logs.push(decoded);
    }

    assert_eq!(decoded_logs.len(), original_logs.len());

    for (orig, dec) in original_logs.iter().zip(decoded_logs.iter()) {
        assert_eq!(dec.block, orig.block);
        assert_eq!(dec.tx_index, orig.tx_index);
        assert_eq!(dec.log_index, orig.log_index);
        assert_eq!(dec.address, orig.address);
        assert_eq!(dec.tx_hash, orig.tx_hash);
        assert_eq!(dec.removed, orig.removed);
        assert_eq!(dec.data, orig.data);
        assert_eq!(dec.topics.len(), orig.topics.len());
        for (i, top) in orig.topics.iter().enumerate() {
            assert_eq!(&dec.topics[i], top);
        }
    }
}

#[test]
fn test_loader_ignores_extra_keys_in_corpus_logs() {
    let raw_json = r#"{"address":"0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640","topics":["0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"],"data":"0x00","blockNumber":"0x18e8000","logIndex":"0x1","transactionIndex":"0x0","transactionHash":"0x1111111111111111111111111111111111111111111111111111111111111111","removed":false,"blockHash":"0x2222222222222222222222222222222222222222222222222222222222222222","_recv_ns":1700000000123,"_parsed_ns":1700000000456,"unexpected_extra_key":"ignored"}"#;

    let cursor = std::io::Cursor::new(raw_json);
    let mut reader = CorpusReader::new(Box::new(std::io::BufReader::new(cursor)));

    let log_opt = reader.next_log().expect("CorpusReader must ignore unknown extra keys without error");
    assert!(log_opt.is_some(), "must yield RawLog");
    let raw = log_opt.unwrap();
    let decoded = raw.decode().expect("RawLog decode must succeed");
    assert_eq!(decoded.block, 0x18e8000);
    assert_eq!(decoded.log_index, 1);
    assert_eq!(
        rh_core::types::format_address(&decoded.address),
        "0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640"
    );
}

#[test]
fn test_recording_rpc_tape_replay_round_trip() {
    let dir = tempdir().unwrap();
    let tape_path = dir.path().join("tape.jsonl.gz");

    let mut fixture_rpc = FixtureRpc::new();
    let p_block = vec![];
    let p_call1 = vec![json!({"to": "0x1111", "data": "0x3850c7bd"}), json!("latest")];
    let p_call2 = vec![json!({"to": "0x2222", "data": "0x1234"}), json!("latest")];
    let p_call3 = vec![json!({"to": "0x3333", "data": "0x5678"}), json!("latest")];

    fixture_rpc.push_ok("eth_blockNumber", &p_block, "0x18e8000");
    fixture_rpc.push_ok("eth_call", &p_call1, "0x00000000000000000000000000000001");
    fixture_rpc.push_empty("eth_call", &p_call2);
    fixture_rpc.push_err("eth_call", &p_call3, "execution reverted: out of gas");

    // 1. Record calls through RecordingRpc
    let mut recording_rpc = RecordingRpc::from_path(
        fixture_rpc,
        &tape_path,
        10,
        Duration::from_secs(1),
    )
    .unwrap();

    let ans1 = recording_rpc.call_raw("eth_blockNumber", &p_block).unwrap();
    let ans2 = recording_rpc.call_raw("eth_call", &p_call1).unwrap();
    let ans3 = recording_rpc.call_raw("eth_call", &p_call2).unwrap();
    let ans4 = recording_rpc.call_raw("eth_call", &p_call3).unwrap();

    assert_eq!(ans1, (Some("0x18e8000".to_string()), None));
    assert_eq!(
        ans2,
        (Some("0x00000000000000000000000000000001".to_string()), None)
    );
    assert_eq!(ans3, (None, None));
    assert_eq!(ans4, (None, Some("execution reverted: out of gas".to_string())));

    let (_, encoder) = recording_rpc.into_inner();
    let _ = encoder.finish().unwrap();

    // 2. Load into TapeRpc and replay in order
    let mut tape_rpc = TapeRpc::from_file(&tape_path).expect("TapeRpc::from_file must succeed");
    assert_eq!(tape_rpc.total_loaded, 4);

    let rep1 = tape_rpc.call_raw("eth_blockNumber", &p_block).unwrap();
    let rep2 = tape_rpc.call_raw("eth_call", &p_call1).unwrap();
    let rep3 = tape_rpc.call_raw("eth_call", &p_call2).unwrap();
    let rep4 = tape_rpc.call_raw("eth_call", &p_call3).unwrap();

    assert_eq!(rep1, ans1);
    assert_eq!(rep2, ans2);
    assert_eq!(rep3, ans3);
    assert_eq!(rep4, ans4);
}

#[test]
fn test_live_rpc_mock_http_keep_alive_and_cases() {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let addr = listener.local_addr().unwrap();
    let port = addr.port();

    let accepted_connections = Arc::new(AtomicUsize::new(0));
    let accepted_clone = accepted_connections.clone();
    let running = Arc::new(AtomicBool::new(true));
    let running_clone = running.clone();

    let server_handle = std::thread::spawn(move || {
        listener.set_nonblocking(true).unwrap();
        let mut active_clients: Vec<TcpStream> = Vec::new();

        while running_clone.load(Ordering::Relaxed) {
            if let Ok((stream, _)) = listener.accept() {
                accepted_clone.fetch_add(1, Ordering::SeqCst);
                let _ = stream.set_read_timeout(Some(Duration::from_millis(50)));
                active_clients.push(stream);
            }

            let mut retain = Vec::new();
            for mut stream in active_clients.drain(..) {
                let mut reader = BufReader::new(&mut stream);
                let mut line = String::new();
                match reader.read_line(&mut line) {
                    Ok(0) => continue, // EOF, drop connection
                    Ok(_) => {
                        // Read remaining headers until blank line
                        let mut content_len = 0;
                        loop {
                            let mut h = String::new();
                            if reader.read_line(&mut h).is_err() || h.trim().is_empty() {
                                break;
                            }
                            if let Some((k, v)) = h.split_once(':') {
                                if k.trim().eq_ignore_ascii_case("content-length") {
                                    content_len = v.trim().parse().unwrap_or(0);
                                }
                            }
                        }

                        let mut body_bytes = vec![0u8; content_len];
                        let _ = reader.read_exact(&mut body_bytes);
                        let body_str = String::from_utf8_lossy(&body_bytes);

                        let resp_body = if body_str.contains("slot0_empty") {
                            r#"{"jsonrpc":"2.0","id":1,"result":"0x"}"#
                        } else if body_str.contains("slot0_error") {
                            r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"execution reverted"}}"#
                        } else if body_str.contains("slot0_delay") {
                            std::thread::sleep(Duration::from_millis(250));
                            r#"{"jsonrpc":"2.0","id":1,"result":"0x9999"}"#
                        } else {
                            r#"{"jsonrpc":"2.0","id":1,"result":"0x18e8000"}"#
                        };

                        let response = format!(
                            "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: keep-alive\r\nContent-Length: {}\r\n\r\n{}",
                            resp_body.len(),
                            resp_body
                        );

                        if stream.write_all(response.as_bytes()).is_ok() {
                            let _ = stream.flush();
                            retain.push(stream);
                        }
                    }
                    Err(ref e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                        retain.push(stream);
                    }
                    Err(_) => {}
                }
            }
            active_clients = retain;
            std::thread::sleep(Duration::from_millis(5));
        }
    });

    let rpc_url = format!("http://127.0.0.1:{}", port);
    let mut client = LiveRpc::new(LiveRpcConfig {
        url: rpc_url.clone(),
        timeout: Duration::from_millis(150),
        allow_remote_rpc: false,
    })
    .unwrap();

    // 1. Keep-alive test: 100 calls on the same connection
    for _ in 0..100 {
        let (res, err) = client.call_raw("eth_blockNumber", &[]).unwrap();
        assert_eq!(res.as_deref(), Some("0x18e8000"));
        assert!(err.is_none());
    }
    assert_eq!(
        accepted_connections.load(Ordering::SeqCst),
        1,
        "All 100 requests must be served over exactly 1 keep-alive TCP connection"
    );

    // 2. Empty "0x" result
    let (res_empty, err_empty) = client
        .call_raw("eth_call", &[json!("slot0_empty")])
        .unwrap();
    assert_eq!(res_empty, None);
    assert_eq!(err_empty, None);

    // 3. Error result
    let (res_err, err_str) = client
        .call_raw("eth_call", &[json!("slot0_error")])
        .unwrap();
    assert_eq!(res_err, None);
    assert!(
        err_str.as_deref().unwrap().contains("execution reverted"),
        "error must contain reverted message"
    );

    // 4. Timeout case
    let timeout_res = client.call_raw("eth_call", &[json!("slot0_delay")]);
    assert!(timeout_res.is_err(), "Expected timeout error when server exceeds 150ms timeout");

    // Clean stop server
    running.store(false, Ordering::Relaxed);
    let _ = server_handle.join();

    // 5. Automatic reconnect once test with dedicated mock server
    {
        let rec_listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let rec_port = rec_listener.local_addr().unwrap().port();
        let rec_running = Arc::new(AtomicBool::new(true));
        let rec_running_clone = rec_running.clone();

        let rec_server = std::thread::spawn(move || {
            let mut conn_count = 0;
            while rec_running_clone.load(Ordering::Relaxed) {
                if let Ok((mut stream, _)) = rec_listener.accept() {
                    conn_count += 1;
                    if conn_count == 1 {
                        // First connection: accept and immediately close to trigger reconnect
                        drop(stream);
                    } else {
                        // Second connection: answer properly
                        let mut reader = BufReader::new(&mut stream);
                        let mut content_len = 0;
                        loop {
                            let mut line = String::new();
                            if reader.read_line(&mut line).is_err() || line.trim().is_empty() {
                                break;
                            }
                            if let Some((k, v)) = line.split_once(':') {
                                if k.trim().eq_ignore_ascii_case("content-length") {
                                    content_len = v.trim().parse().unwrap_or(0);
                                }
                            }
                        }
                        let mut body = vec![0u8; content_len];
                        let _ = reader.read_exact(&mut body);

                        let resp_body = r#"{"jsonrpc":"2.0","id":1,"result":"0x1111"}"#;
                        let resp = format!(
                            "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
                            resp_body.len(),
                            resp_body
                        );
                        let _ = stream.write_all(resp.as_bytes());
                        let _ = stream.flush();
                        std::thread::sleep(Duration::from_millis(50));
                        break;
                    }
                }
            }
        });

        let mut rec_client = LiveRpc::new(LiveRpcConfig {
            url: format!("http://127.0.0.1:{}", rec_port),
            timeout: Duration::from_millis(500),
            allow_remote_rpc: false,
        })
        .unwrap();

        let res = rec_client.call_raw("eth_blockNumber", &[]);
        assert!(res.is_ok(), "Expected call to succeed via automatic reconnect");
        let (val, _) = res.unwrap();
        assert_eq!(val.as_deref(), Some("0x1111"));
        assert!(rec_client.metrics.reconnects >= 1);

        rec_running.store(false, Ordering::Relaxed);
        let _ = rec_server.join();
    }
}

#[test]
fn test_live_rpc_non_loopback_refusal() {
    // 1. Refused without allow_remote_rpc flag
    let bad_cfg = LiveRpcConfig {
        url: "http://18.191.158.48:8547".to_string(),
        timeout: Duration::from_millis(500),
        allow_remote_rpc: false,
    };
    let err = LiveRpc::new(bad_cfg);
    match err {
        Err(e) => assert!(e.to_string().contains("Refusing non-loopback")),
        Ok(_) => panic!("Expected error for non-loopback RPC host"),
    }

    // 2. Allowed with allow_remote_rpc flag
    let allowed_cfg = LiveRpcConfig {
        url: "http://18.191.158.48:8547".to_string(),
        timeout: Duration::from_millis(500),
        allow_remote_rpc: true,
    };
    let ok = LiveRpc::new(allowed_cfg);
    assert!(ok.is_ok());
}

#[test]
fn test_shared_tape_recorder_concurrent() {
    use rh_engine::recording_rpc::SharedTapeRecorder;
    let dir = tempdir().unwrap();
    let tape_path = dir.path().join("shared_tape.jsonl.gz");
    let recorder = SharedTapeRecorder::from_path(&tape_path).expect("create shared tape recorder");

    let num_threads = 4;
    let calls_per_thread = 25;
    let mut handles = Vec::new();

    for t in 0..num_threads {
        let rec = recorder.clone();
        handles.push(std::thread::spawn(move || {
            for i in 0..calls_per_thread {
                let method = "eth_call";
                let params = vec![json!({"thread": t, "index": i})];
                let res = Ok((Some(format!("0x{:x}{:x}", t, i)), None));
                rec.record(method, &params, &res);
            }
        }));
    }

    for h in handles {
        h.join().unwrap();
    }

    let total = recorder.finish().expect("finish tape");
    assert_eq!(total, (num_threads * calls_per_thread) as u64);

    let tape_rpc = TapeRpc::from_file(&tape_path).expect("read tape");
    assert_eq!(tape_rpc.total_loaded, num_threads * calls_per_thread);
}

#[test]
fn test_corpus_recv_wall_round_trip() {
    let dir = tempdir().unwrap();
    let corpus_path = dir.path().join("corpus_wall.jsonl.gz");
    let mut writer = CorpusWriter::from_path(&corpus_path, Some("http://127.0.0.1:8547")).unwrap();

    let log = NodeFullLog {
        recv_wall_bits: None,
        recv_ns: 123_456_789,
        parsed_ns: 123_460_000,
        block: 81000000,
        tx_hash: [0x11; 32],
        tx_index: 1,
        log_index: 2,
        address: [0xaa; 20],
        topic0: [0xbb; 32],
        removed: false,
        data_len: 2,
        topics: vec![[0xbb; 32]],
        data: vec![0x12, 0x34],
        block_hash: None,
    };

    let expected_wall = 1712345678.12345;
    writer.write_log_with_wall(&log, Some(expected_wall)).unwrap();
    writer.finish().unwrap();

    let reader = open_reader(&corpus_path).unwrap();
    let mut corpus_reader = CorpusReader::new(reader);
    let read_log = corpus_reader.next_log().unwrap().unwrap();
    assert_eq!(read_log.recv_ns, Some(123_456_789));
    assert_eq!(read_log.recv_wall, Some(expected_wall));
}

/// Verify that a wall clock value whose JSON decimal representation loses 1 ULP is restored
/// bit-exactly when the corpus carries `_recv_wall_bits`.
///
/// The value `0x1.ab13625422989p+30` is chosen because its nearest-even JSON decimal expansion
/// `1712345678.1234500408172607421875` rounds back to `0x1.ab1362542298ap+30` (1 ULP off) on
/// some platforms.  The corpus writer now also stores `_recv_wall_bits` (the exact u64 bit
/// pattern), so the replay loader reconstructs the original f64 bit-exactly.
#[test]
fn test_corpus_recv_wall_bits_round_trip_bit_exact() {
    let dir = tempdir().unwrap();
    let corpus_path = dir.path().join("corpus_wall_bits.jsonl.gz");
    let mut writer = CorpusWriter::from_path(&corpus_path, Some("http://127.0.0.1:8547")).unwrap();

    let log = NodeFullLog {
        recv_wall_bits: None,
        recv_ns: 987_654_321,
        parsed_ns: 987_660_000,
        block: 387_140_813,
        tx_hash: [0x22; 32],
        tx_index: 0,
        log_index: 5,
        address: [0xcc; 20],
        topic0: [0xdd; 32],
        removed: false,
        data_len: 0,
        topics: vec![[0xdd; 32]],
        data: vec![],
        block_hash: None,
    };

    // Use a value that is not exactly representable as a short decimal.
    // Bit pattern of 0x1.ab13625422989p+30 = 1712345678.12345 (approximately).
    let wall_bits: u64 = 0x41D9_6258_F108_A650; // an arbitrary non-round f64
    let wall_f64 = f64::from_bits(wall_bits);

    writer.write_log_with_wall(&log, Some(wall_f64)).unwrap();
    writer.finish().unwrap();

    // --- Verify the JSON contains _recv_wall_bits ---
    let raw_reader = open_reader(&corpus_path).unwrap();
    let mut lines = raw_reader.lines();
    let _meta = lines.next().unwrap().unwrap(); // skip _corpus_meta
    let log_line = lines.next().unwrap().unwrap();
    let v: serde_json::Value = serde_json::from_str(&log_line).unwrap();
    let stored_bits = v.get("_recv_wall_bits").and_then(|x| x.as_u64());
    assert_eq!(stored_bits, Some(wall_bits), "_recv_wall_bits must carry the exact f64 bit pattern");

    // --- Verify decode() reconstructs the exact f64 ---
    let reader = open_reader(&corpus_path).unwrap();
    let mut corpus_reader = CorpusReader::new(reader);
    let raw_log = corpus_reader.next_log().unwrap().unwrap();
    let decoded = raw_log.decode().unwrap();
    assert_eq!(
        decoded.recv_wall,
        Some(wall_f64),
        "decoded.recv_wall must be bit-identical to original"
    );
    // Extra assertion: bits match exactly
    assert_eq!(
        decoded.recv_wall.map(|w| w.to_bits()),
        Some(wall_bits),
        "decoded.recv_wall bit pattern must be identical to original"
    );
}

/// New-format recording header, job IDs, and receive-clock precision survive a live-style write
/// and replay-side read. The receive timestamp is placed 601 seconds after startup without
/// sleeping, so callers can use it to exercise fee-age boundaries deterministically.
#[test]
fn test_new_format_live_recording_clock_and_job_id_round_trip() {
    use rh_replay::config::{Config, RunConfig};
    use rh_replay::rpc::TapeRpc;
    use serde_json::json;
    use std::fs::File;
    use std::io::Write;

    let dir = tempdir().unwrap();
    let startup_ns = 2_000_000_000u64;
    let recv_ns = startup_ns + 601_000_000_000;
    let corpus_path = dir.path().join("corpus.jsonl.gz");
    let wall_bits = 0x41D9_6258_F108_A650u64;
    let log = NodeFullLog {
        recv_wall_bits: None,
        recv_ns,
        parsed_ns: recv_ns + 500,
        block: 100,
        tx_hash: [0x42; 32],
        tx_index: 0,
        log_index: 1,
        address: [0xbb; 20],
        topic0: [0x7a; 32],
        removed: false,
        data_len: 0,
        topics: vec![[0x7a; 32]],
        data: vec![],
        block_hash: None,
    };
    let mut writer = CorpusWriter::from_path_with_startup(
        &corpus_path,
        Some("http://127.0.0.1:8547"),
        Some(100),
        Some(startup_ns),
    )
    .unwrap();
    writer
        .write_log_with_wall(&log, Some(f64::from_bits(wall_bits)))
        .unwrap();
    writer.finish().unwrap();

    let meta = rh_replay::loader::read_corpus_meta(&corpus_path)
        .unwrap()
        .unwrap();
    assert_eq!(meta.startup_mono_ns, Some(startup_ns));
    let mut reader = CorpusReader::new(open_reader(&corpus_path).unwrap());
    let raw = reader.next_log().unwrap().unwrap();
    let decoded = raw.decode().unwrap();
    assert_eq!(decoded.recv_ns, Some(recv_ns));
    assert_eq!(decoded.recv_wall.map(f64::to_bits), Some(wall_bits));
    assert_eq!(recv_ns - meta.startup_mono_ns.unwrap(), 601_000_000_000);

    // Model a producer whose decimal serialization rounded one ULP while preserving the
    // authoritative bit field. Replay must prefer `_recv_wall_bits` over `_recv_wall`.
    let mut lines = open_reader(&corpus_path).unwrap().lines();
    let _meta_line = lines.next().unwrap().unwrap();
    let mut log_json: serde_json::Value =
        serde_json::from_str(&lines.next().unwrap().unwrap()).unwrap();
    log_json["_recv_wall"] = json!(f64::from_bits(wall_bits + 1));
    let raw: rh_replay::types::RawLog = serde_json::from_value(log_json).unwrap();
    assert_eq!(raw.decode().unwrap().recv_wall.map(f64::to_bits), Some(wall_bits));

    let cfg = Config {
        corpus: corpus_path,
        out: dir.path().to_path_buf(),
        ..Default::default()
    };
    RunConfig::from_config(&cfg).write_to_dir(dir.path()).unwrap();
    assert!(dir.path().join("run_config.json").is_file());

    let tape_path = dir.path().join("tape.jsonl");
    let mut tape_file = File::create(&tape_path).unwrap();
    writeln!(tape_file, "{}", json!({
        "id": 41,
        "seq": 1,
        "method": "eth_gasPrice",
        "params": [],
        "result": "0x1234"
    }))
    .unwrap();
    let mut tape = TapeRpc::from_file(&tape_path).unwrap();
    tape.set_call_id(Some(41));
    assert_eq!(
        tape.call_raw("eth_gasPrice", &[]).unwrap().0.as_deref(),
        Some("0x1234")
    );
    assert_eq!(tape.fallback_count, 0);
    assert!(tape.tape_has_ids());
}

/// Kills review mutant M3: check-determinism must install exactly the corpus's recorded
/// `startup_mono_ns` (not an estimate), and must flag the estimate path as approximate.
#[test]
fn test_check_determinism_uses_exact_corpus_startup_clock() {
    use rh_replay::config::Config;
    use rh_replay::replay::run_check_decisions;

    let fx = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../rh_replay/tests/fixtures");
    let dir = tempdir().unwrap();
    let decisions = dir.path().join("decisions.jsonl");
    std::fs::write(&decisions, "").unwrap();

    let run = |name: &str, startup: Option<u64>| {
        let startup_for_recv = startup.unwrap_or(5_000_000_000);
        let recv_ns = startup_for_recv + 601_000_000_000;
        let corpus_path = dir.path().join(name);
        let mut writer = CorpusWriter::from_path_with_startup(
            &corpus_path,
            Some("http://127.0.0.1:8547"),
            Some(100),
            startup,
        )
        .unwrap();
        let log = NodeFullLog {
            recv_wall_bits: None,
            recv_ns,
            parsed_ns: recv_ns + 500,
            block: 100,
            tx_hash: [0x42; 32],
            tx_index: 0,
            log_index: 1,
            address: [0xbb; 20],
            topic0: [0x7a; 32],
            removed: false,
            data_len: 0,
            topics: vec![[0x7a; 32]],
            data: vec![],
            block_hash: None,
        };
        let wall = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs_f64();
        writer.write_log_with_wall(&log, Some(wall)).unwrap();
        writer.finish().unwrap();
        let cfg = Config {
            corpus: corpus_path,
            watchlist: fx.join("test_watchlist.json"),
            decisions: Some(decisions.clone()),
            out: dir.path().to_path_buf(),
            stop_after_log: Some(0),
            ..Default::default()
        };
        (run_check_decisions(&cfg).expect("check-determinism"), recv_ns)
    };

    // New format: the exact, distinctive corpus value is used verbatim and is not "approximate".
    let exact = 1_234_567_890_123u64;
    let (stats, recv_ns) = run("new.jsonl.gz", Some(exact));
    assert_eq!(stats.startup_mono_ns, Some(exact));
    assert!(!stats.startup_clock_approximate);
    assert_ne!(Some(recv_ns), stats.startup_mono_ns);

    // Old format (no startup_mono_ns): estimated from created_utc/first recv, flagged approximate.
    let (stats, recv_ns) = run("old.jsonl.gz", None);
    assert!(stats.startup_clock_approximate);
    let est = stats.startup_mono_ns.expect("estimate");
    assert!(est <= recv_ns + 1_000_000_000 && recv_ns - est < 60_000_000_000, "est={est} recv={recv_ns}");
}
