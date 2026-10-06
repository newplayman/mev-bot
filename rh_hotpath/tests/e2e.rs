use rh_hotpath::stats::SummaryReport;
use std::fs;
use std::net::TcpListener;
use std::process::Command;
use std::thread;
use std::time::Duration;
use tempfile::tempdir;

#[cfg(unix)]
use std::os::unix::fs::PermissionsExt;

#[test]
fn test_end_to_end_ingest_reconnect_and_permissions() {
    let node_listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let node_port = node_listener.local_addr().unwrap().port();

    let feed_listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let feed_port = feed_listener.local_addr().unwrap().port();

    // Node WS Server thread
    let _node_server = thread::spawn(move || {
        let (stream, _) = node_listener.accept().unwrap();
        let mut ws = tungstenite::accept(stream).unwrap();

        // 1. Respond to eth_blockNumber (id: 1)
        if let Ok(tungstenite::Message::Text(t)) = ws.read() {
            assert!(t.contains("eth_blockNumber"));
            let resp = r#"{"jsonrpc":"2.0","id":1,"result":"0x18ca4a0"}"#; // 26000000
            ws.write(tungstenite::Message::Text(resp.into())).unwrap();
            ws.flush().unwrap();
        }

        // 2. Respond to eth_subscribe (id: 2)
        if let Ok(tungstenite::Message::Text(t)) = ws.read() {
            assert!(t.contains("eth_subscribe"));
            let resp = r#"{"jsonrpc":"2.0","id":2,"result":"0x4a8b1234"}"#;
            ws.write(tungstenite::Message::Text(resp.into())).unwrap();
            ws.flush().unwrap();
        }

        // 3. Push 50 log notifications (blocks 26000000..26000050)
        for i in 0..50 {
            let block = 26000000 + i;
            let log_json = format!(
                r#"{{"jsonrpc":"2.0","method":"eth_subscription","params":{{"subscription":"0x4a8b1234","result":{{"address":"0x8366a39cc670b4001a1121b8f6a443a643e40951","blockNumber":"0x{:x}","data":"0x1234","logIndex":"0x{:x}","removed":false,"topics":["0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"],"transactionHash":"0x5c504ed432cb51138b309dd5acb1fe5476a56cb2f2ff1149f79881fb1126e75a","transactionIndex":"0x1"}}}}}}"#,
                block, i
            );
            ws.write(tungstenite::Message::Text(log_json)).unwrap();
            ws.flush().unwrap();
            thread::sleep(Duration::from_millis(5));
        }

        while ws.read().is_ok() {}
    });

    // Feed WS Server thread (drops connection once to exercise reconnect)
    let _feed_server = thread::spawn(move || {
        // Round 1: push 25 frames, then drop connection
        {
            let (stream1, _) = feed_listener.accept().unwrap();
            let mut ws1 = tungstenite::accept(stream1).unwrap();
            for i in 0..25 {
                let seq = 26000000 + i;
                let frame_json = format!(
                    r#"{{"version":1,"messages":[{{"sequenceNumber":{},"message":{{"header":{{"blockNumber":1}}}}}}]}}"#,
                    seq
                );
                ws1.write(tungstenite::Message::Text(frame_json)).unwrap();
                ws1.flush().unwrap();
                thread::sleep(Duration::from_millis(5));
            }
            // Drop connection
            let _ = ws1.close(None);
            let _ = ws1.flush();
        }

        // Round 2: reconnected, push remaining 25 frames
        {
            let (stream2, _) = feed_listener.accept().unwrap();
            let mut ws2 = tungstenite::accept(stream2).unwrap();
            for i in 25..50 {
                let seq = 26000000 + i;
                let frame_json = format!(
                    r#"{{"version":1,"messages":[{{"sequenceNumber":{},"message":{{"header":{{"blockNumber":1}}}}}}]}}"#,
                    seq
                );
                ws2.write(tungstenite::Message::Text(frame_json)).unwrap();
                ws2.flush().unwrap();
                thread::sleep(Duration::from_millis(5));
            }

            while ws2.read().is_ok() {}
        }
    });

    let temp_dir = tempdir().unwrap();
    let out_dir = temp_dir.path().join("output_run");

    let bin_path = env!("CARGO_BIN_EXE_rh-hotpath");
    let status = Command::new(bin_path)
        .arg("ingest")
        .arg("--node-ws")
        .arg(format!("ws://127.0.0.1:{}", node_port))
        .arg("--feed-url")
        .arg(format!("ws://127.0.0.1:{}", feed_port))
        .arg("--out")
        .arg(&out_dir)
        .arg("--minutes")
        .arg("0.05") // 3.0 seconds
        .arg("--stats-every-s")
        .arg("1")
        .status()
        .expect("rh-hotpath binary must execute");

    assert!(status.success(), "rh-hotpath must exit successfully");

    // 1. Assert file modes (0700 dir, 0600 files on unix)
    #[cfg(unix)]
    {
        let dir_meta = fs::metadata(&out_dir).unwrap();
        let dir_mode = dir_meta.permissions().mode() & 0o777;
        assert_eq!(dir_mode, 0o700, "out_dir mode must be 0700");

        let events_path = out_dir.join("events.jsonl");
        let events_meta = fs::metadata(&events_path).unwrap();
        let events_mode = events_meta.permissions().mode() & 0o777;
        assert_eq!(events_mode, 0o600, "events.jsonl mode must be 0600");

        let summary_path = out_dir.join("summary.json");
        let summary_meta = fs::metadata(&summary_path).unwrap();
        let summary_mode = summary_meta.permissions().mode() & 0o777;
        assert_eq!(summary_mode, 0o600, "summary.json mode must be 0600");
    }

    // 2. Assert events.jsonl contents
    let events_path = out_dir.join("events.jsonl");
    assert!(events_path.exists());
    let events_content = fs::read_to_string(&events_path).unwrap();
    let event_lines: Vec<&str> = events_content.lines().filter(|l| !l.trim().is_empty()).collect();
    assert!(
        event_lines.len() >= 100,
        "expected >= 100 events (50 node + 50 feed + head + reconnect), got {}",
        event_lines.len()
    );

    // Verify presence of all expected event kinds
    assert!(events_content.contains(r#""kind":"node_log""#));
    assert!(events_content.contains(r#""kind":"feed_msg""#));
    assert!(events_content.contains(r#""kind":"node_head0""#));
    assert!(events_content.contains(r#""kind":"reconnect""#));

    // 3. Assert summary.json contents
    let summary_path = out_dir.join("summary.json");
    assert!(summary_path.exists());
    let summary_content = fs::read_to_string(&summary_path).unwrap();
    let summary: SummaryReport = serde_json::from_str(&summary_content).unwrap();

    assert!(summary.counts.node_logs >= 50, "node_logs >= 50");
    assert!(summary.counts.feed_msgs >= 50, "feed_msgs >= 50");
    assert!(
        summary.counts.reconnects.feed >= 1,
        "feed reconnect count must be >= 1"
    );

    // Per-block join should be computed (50 joined blocks >= 30, so not degenerate)
    assert_eq!(summary.node_first_log_minus_feed_ms.n, 50);
    assert!(!summary.node_first_log_minus_feed_ms.degenerate);
    assert!(summary.node_first_log_minus_feed_ms.p50.is_some());

    // Continuity: min_seq 26000000, max_seq 26000049
    assert_eq!(summary.block_continuity.min_seq, Some(26000000));
    assert_eq!(summary.block_continuity.max_seq, Some(26000049));
    assert_eq!(summary.block_continuity.gap_count, 0);

    // 4. Assert safety constraint: refuse to start if --out exists and is non-empty
    let status2 = Command::new(bin_path)
        .arg("ingest")
        .arg("--node-ws")
        .arg(format!("ws://127.0.0.1:{}", node_port))
        .arg("--feed-url")
        .arg(format!("ws://127.0.0.1:{}", feed_port))
        .arg("--out")
        .arg(&out_dir)
        .status()
        .expect("must execute");

    assert!(
        !status2.success(),
        "rh-hotpath must refuse to start if --out directory is non-empty"
    );
}
