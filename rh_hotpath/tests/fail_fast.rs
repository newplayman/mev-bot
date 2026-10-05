use std::fs;
use std::net::TcpListener;
use std::process::Command;
use std::thread;
use tempfile::tempdir;

#[test]
fn test_watchdog_node_ack_timeout_fails_fast_with_fatal_marker() {
    let node_listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let node_port = node_listener.local_addr().unwrap().port();

    let feed_listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let feed_port = feed_listener.local_addr().unwrap().port();

    // Node server accepts connection but NEVER sends eth_subscribe ack
    let _node_server = thread::spawn(move || {
        if let Ok((stream, _)) = node_listener.accept() {
            if let Ok(mut ws) = tungstenite::accept(stream) {
                // Read messages but do not send subscribe ack
                while ws.read().is_ok() {}
            }
        }
    });

    let _feed_server = thread::spawn(move || {
        if let Ok((stream, _)) = feed_listener.accept() {
            if let Ok(mut ws) = tungstenite::accept(stream) {
                while ws.read().is_ok() {}
            }
        }
    });

    let temp_dir = tempdir().unwrap();
    let out_dir = temp_dir.path().join("watchdog_node_out");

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
        .arg("1.0")
        .arg("--node-ack-timeout-s")
        .arg("1") // 1s timeout
        .arg("--feed-first-msg-timeout-s")
        .arg("20")
        .status()
        .expect("rh-hotpath binary must execute");

    assert!(!status.success(), "Process must fail fast on node ack timeout");
    #[cfg(unix)]
    assert_eq!(
        status.code(),
        Some(70),
        "Process exit code must be 70 on fatal failure"
    );

    // Assert FATAL marker exists and contains explanation
    let fatal_path = out_dir.join("FATAL");
    assert!(fatal_path.exists(), "FATAL marker file must be written in --out");
    let fatal_content = fs::read_to_string(&fatal_path).unwrap();
    assert!(
        fatal_content.contains("Startup watchdog timeout: node subscription ack not received"),
        "FATAL file must state node subscription ack timeout: {}",
        fatal_content
    );
}

#[test]
fn test_watchdog_feed_first_msg_timeout_fails_fast_with_fatal_marker() {
    let node_listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let node_port = node_listener.local_addr().unwrap().port();

    let feed_listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let feed_port = feed_listener.local_addr().unwrap().port();

    // Node server responds to blockNumber and subscribe immediately
    let _node_server = thread::spawn(move || {
        if let Ok((stream, _)) = node_listener.accept() {
            if let Ok(mut ws) = tungstenite::accept(stream) {
                // 1. Respond to eth_blockNumber (id: 1)
                if let Ok(tungstenite::Message::Text(_)) = ws.read() {
                    let resp = r#"{"jsonrpc":"2.0","id":1,"result":"0x18ca4a0"}"#;
                    let _ = ws.write(tungstenite::Message::Text(resp.into()));
                    let _ = ws.flush();
                }
                // 2. Respond to eth_subscribe (id: 2)
                if let Ok(tungstenite::Message::Text(_)) = ws.read() {
                    let resp = r#"{"jsonrpc":"2.0","id":2,"result":"0x4a8b1234"}"#;
                    let _ = ws.write(tungstenite::Message::Text(resp.into()));
                    let _ = ws.flush();
                }
                while ws.read().is_ok() {}
            }
        }
    });

    // Feed server accepts connection but sends 0 messages
    let _feed_server = thread::spawn(move || {
        if let Ok((stream, _)) = feed_listener.accept() {
            if let Ok(mut ws) = tungstenite::accept(stream) {
                while ws.read().is_ok() {}
            }
        }
    });

    let temp_dir = tempdir().unwrap();
    let out_dir = temp_dir.path().join("watchdog_feed_out");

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
        .arg("1.0")
        .arg("--node-ack-timeout-s")
        .arg("10")
        .arg("--feed-first-msg-timeout-s")
        .arg("1") // 1s timeout
        .status()
        .expect("rh-hotpath binary must execute");

    assert!(!status.success(), "Process must fail fast on feed first message timeout");
    #[cfg(unix)]
    assert_eq!(
        status.code(),
        Some(70),
        "Process exit code must be 70 on fatal failure"
    );

    // Assert FATAL marker exists and contains explanation
    let fatal_path = out_dir.join("FATAL");
    assert!(fatal_path.exists(), "FATAL marker file must be written in --out");
    let fatal_content = fs::read_to_string(&fatal_path).unwrap();
    assert!(
        fatal_content.contains("Startup watchdog timeout: no feed message received"),
        "FATAL file must state feed message timeout: {}",
        fatal_content
    );
}

#[test]
fn test_worker_panic_invokes_hook_and_writes_fatal_marker() {
    let temp_dir = tempdir().unwrap();
    let out_dir = temp_dir.path().join("panic_worker_out");

    let bin_path = env!("CARGO_BIN_EXE_rh-hotpath");
    let status = Command::new(bin_path)
        .arg("ingest")
        .arg("--node-ws")
        .arg("ws://127.0.0.1:1") // won't connect, but panic happens immediately
        .arg("--feed-url")
        .arg("ws://127.0.0.1:1")
        .arg("--out")
        .arg(&out_dir)
        .arg("--test-panic-worker")
        .status()
        .expect("rh-hotpath binary must execute");

    assert!(!status.success(), "Process must fail fast on worker panic");
    #[cfg(unix)]
    assert_eq!(
        status.code(),
        Some(70),
        "Process exit code must be 70 on thread panic"
    );

    let fatal_path = out_dir.join("FATAL");
    assert!(
        fatal_path.exists(),
        "FATAL marker file must be written in --out upon thread panic"
    );
    let fatal_content = fs::read_to_string(&fatal_path).unwrap();
    assert!(
        fatal_content.contains("simulated worker panic for fail-fast test"),
        "FATAL file must contain panic message: {}",
        fatal_content
    );
}

