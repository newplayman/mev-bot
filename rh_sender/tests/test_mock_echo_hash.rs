#![cfg(feature = "test-mock")]

use rh_sender::mock_server::MockTlsServer;
use serde_json::Value;
use std::io::{BufRead, BufReader, Read, Write};
use std::path::Path;
use std::time::Duration;
use tiny_keccak::{Hasher, Keccak};

#[test]
fn test_mock_echo_hash_response_matches_keccak_for_golden_raw_txs() {
    let server = MockTlsServer::start();
    let addr = server.addr();

    let server_name = "localhost".to_string().try_into().unwrap();
    let mut tls = rustls::ClientConnection::new(server.client_config(), server_name).unwrap();
    let mut sock = std::net::TcpStream::connect(addr).unwrap();
    sock.set_read_timeout(Some(Duration::from_secs(3))).unwrap();

    let golden_path = Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap()
        .join("tools/live/golden/p2_golden_15dbb6e.jsonl");

    let file = std::fs::File::open(&golden_path).expect("open golden file");
    let reader = BufReader::new(file);

    let mut verified_count = 0;
    for line in reader.lines() {
        let line = line.expect("read line");
        let rec: Value = serde_json::from_str(&line).expect("parse json");
        if rec.get("expected").and_then(|v| v.as_str()) != Some("ok") {
            continue;
        }

        let raw_tx_hex = rec
            .get("raw_tx_hex")
            .and_then(|v| v.as_str())
            .expect("raw_tx_hex in golden ok record");
        let clean = raw_tx_hex.trim_start_matches("0x");
        let raw_bytes = hex::decode(clean).expect("valid hex");

        let mut hasher = Keccak::v256();
        let mut expected_hash_bytes = [0u8; 32];
        hasher.update(&raw_bytes);
        hasher.finalize(&mut expected_hash_bytes);
        let expected_hash = format!("0x{}", hex::encode(expected_hash_bytes));

        // Complete TLS handshake if needed and send HTTP request
        let body = format!(
            r#"{{"jsonrpc":"2.0","id":{},"method":"eth_sendRawTransaction","params":["{}"]}}"#,
            verified_count + 1,
            raw_tx_hex
        );
        let req = format!(
            "POST / HTTP/1.1\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: keep-alive\r\n\r\n{}",
            body.len(),
            body
        );

        // Write through TLS
        let mut stream = rustls::Stream::new(&mut tls, &mut sock);
        stream.write_all(req.as_bytes()).unwrap();
        stream.flush().unwrap();

        // Read response
        let mut resp = vec![0u8; 4096];
        let n = stream.read(&mut resp).unwrap();
        let resp_str = String::from_utf8_lossy(&resp[..n]);
        let json_start = resp_str.find("\r\n\r\n").unwrap() + 4;
        let resp_json: Value = serde_json::from_str(&resp_str[json_start..]).unwrap();

        let result_hash = resp_json["result"].as_str().unwrap();
        assert_eq!(result_hash.to_lowercase(), expected_hash.to_lowercase());

        verified_count += 1;
        if verified_count >= 5 {
            break;
        }
    }
    assert!(verified_count >= 3, "must verify at least 3 golden records");

    // Now test override mechanism
    let dummy_raw = vec![0x01, 0x02, 0x03];
    server.register_tx(
        &dummy_raw,
        "0xoverridden00000000000000000000000000000000000000000000000000000000",
    );
    let dummy_hex = format!("0x{}", hex::encode(&dummy_raw));
    let body = format!(
        r#"{{"jsonrpc":"2.0","id":99,"method":"eth_sendRawTransaction","params":["{}"]}}"#,
        dummy_hex
    );
    let req = format!(
        "POST / HTTP/1.1\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: keep-alive\r\n\r\n{}",
        body.len(),
        body
    );
    let mut stream = rustls::Stream::new(&mut tls, &mut sock);
    stream.write_all(req.as_bytes()).unwrap();
    stream.flush().unwrap();
    let mut resp = vec![0u8; 4096];
    let n = stream.read(&mut resp).unwrap();
    let resp_str = String::from_utf8_lossy(&resp[..n]);
    let json_start = resp_str.find("\r\n\r\n").unwrap() + 4;
    let resp_json: Value = serde_json::from_str(&resp_str[json_start..]).unwrap();
    assert_eq!(
        resp_json["result"].as_str().unwrap(),
        "0xoverridden00000000000000000000000000000000000000000000000000000000"
    );
}
