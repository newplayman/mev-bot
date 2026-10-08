#![cfg(all(feature = "test-mock", feature = "lprobe"))]

use rh_sender::mock_server::MockTlsServer;
use rh_sender::sender::{Sender, SenderConfig};
use rh_sender::types::Mode;
use std::time::{Duration, Instant};

fn tx_hash(raw: &[u8]) -> String {
    use tiny_keccak::{Hasher, Keccak};
    let mut hasher = Keccak::v256();
    let mut hash = [0u8; 32];
    hasher.update(raw);
    hasher.finalize(&mut hash);
    format!("0x{}", hex::encode(hash))
}

#[test]
fn compare_write_returns_before_delayed_fifo_reader_ack_and_preserves_legacy_bytes() {
    let server = MockTlsServer::start();
    server.set_response_delay(Duration::from_millis(300));
    let mut sender = Sender::new_test_mock(
        SenderConfig {
            mode: Mode::Live,
            host: rh_sender::ALLOWED_HOST.to_owned(),
            port: rh_sender::ALLOWED_PORT,
            enable_keep_alive_pinger: true,
        },
        server.addr(),
        server.client_config(),
        None,
    )
    .unwrap();
    let raw = [0x01, 0x02, 0x03, 0x04];
    let started = Instant::now();
    let sent = sender.send_compare_raw(&raw, &tx_hash(&raw)).unwrap();
    let returned_ms = started.elapsed().as_millis();
    assert!(
        returned_ms < 200,
        "write call blocked {returned_ms}ms for a 300ms reader response"
    );
    let result = sent.response.recv_timeout(Duration::from_secs(2)).unwrap();
    assert_eq!(result.request_id, sent.request_id);
    assert_eq!(
        result.classification.as_deref(),
        Some("accepted_exact_hash")
    );
    assert!(result.reader_dequeue_mono_ns.is_some());
    assert!(result.recv_mono_ns.is_some());
    assert!(result.reader_dequeue_mono_ns.unwrap() <= result.recv_mono_ns.unwrap());
    assert_eq!(
        result.connection_generation, None,
        "generation is explicitly unknown in this adapter"
    );

    let body = format!(
        r#"{{"jsonrpc":"2.0","id":{},"method":"eth_sendRawTransaction","params":["0x{}"]}}"#,
        sent.request_id,
        hex::encode(raw)
    );
    let expected = format!(
        "POST / HTTP/1.1\r\nHost: {}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: keep-alive\r\n\r\n{}",
        rh_sender::ALLOWED_HOST,
        body.len(),
        body
    );
    let requests = server.received_requests();
    assert!(!requests.is_empty());
    assert_eq!(requests[0], expected.as_bytes());
}
