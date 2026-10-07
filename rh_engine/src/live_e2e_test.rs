//! L6 Mock-live end-to-end integration and P4d stop drills under `feature = "live"`.
//! Covers:
//! 1. Order flow: Build -> Sign -> Send -> Receipt polling -> order_outcome -> bridge outcome_ack.
//! 2. No receipt timeout path: expired_unknown outcome with worst-case accounting.
//! 3. P4d stop drills:
//!    - LIVE_STOP file halt and refusal
//!    - Revoke lease pauses sending
//!    - Clean termination upon stop signal

#![cfg(feature = "live")]

use crate::runner::{run_engine, RunArgs};
use clap::Parser;
use rcgen::CertificateParams;
use rh_ctl::journal::PresendJournal;
use rustls::pki_types::{CertificateDer, PrivateKeyDer};
use rustls::{ServerConfig, ServerConnection};
use serde_json::{json, Value};
use std::fs::File;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::os::unix::fs::PermissionsExt;
use std::os::unix::net::UnixStream;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime};
use tempfile::tempdir;
use tiny_keccak::{Hasher, Keccak};

const TEST_RAW_KEY_HEX: &str = "0102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f20";
const EXPECTED_SIGNER_ADDR: &str = "0x6370ef2f4db3611d657b90667de398a2cc2a370c";
const EXECUTOR_ADDR: &str = "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D";
const WETH_ADDR: &str = "0x0bd7d308f8e1639fab988df18a8011f41eacad73";
const POOL_ADDR: &str = "0x1111111111111111111111111111111111111111";

const VALID_LIMITS_JSON: &str = r#"{
    "executor_address": "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D",
    "allowed_tokens": ["0x0bd7d308f8e1639fab988df18a8011f41eacad73", "0x5fc5360d0400a0fd4f2af552add042d716f1d168"],
    "allowed_pools": ["0x1111111111111111111111111111111111111111", "0x2222222222222222222222222222222222222222"],
    "max_amount_in": {
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73": "1000000000000000000",
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168": "1000000000000000000"
    },
    "max_gas_limit": 3000000,
    "max_fee_per_gas": "2000000000",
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

fn keccak256_hex(bytes: &[u8]) -> String {
    let mut k = Keccak::v256();
    k.update(bytes);
    let mut out = [0u8; 32];
    k.finalize(&mut out);
    format!("0x{}", hex::encode(out))
}

#[derive(Debug, PartialEq, Eq)]
struct DecodedEip1559Tx {
    chain_id: u64,
    nonce: u64,
    max_priority_fee_per_gas: u128,
    max_fee_per_gas: u128,
    gas_limit: u64,
    to: [u8; 20],
    value: u128,
    data: Vec<u8>,
}

fn decode_rlp_item(input: &[u8]) -> Result<(Vec<u8>, &[u8]), String> {
    if input.is_empty() {
        return Err("unexpected end of input".into());
    }
    let b0 = input[0];
    if b0 < 0x80 {
        Ok((vec![b0], &input[1..]))
    } else if b0 <= 0xb7 {
        let len = (b0 - 0x80) as usize;
        if input.len() < 1 + len {
            return Err("rlp item truncated".into());
        }
        Ok((input[1..1 + len].to_vec(), &input[1 + len..]))
    } else if b0 < 0xc0 {
        let len_of_len = (b0 - 0xb7) as usize;
        if input.len() < 1 + len_of_len {
            return Err("rlp length header truncated".into());
        }
        let mut len = 0usize;
        for &b in &input[1..1 + len_of_len] {
            len = (len << 8) | (b as usize);
        }
        let start = 1 + len_of_len;
        if input.len() < start + len {
            return Err("rlp long item truncated".into());
        }
        Ok((input[start..start + len].to_vec(), &input[start + len..]))
    } else if b0 <= 0xf7 {
        let len = (b0 - 0xc0) as usize;
        if input.len() < 1 + len {
            return Err("rlp list truncated".into());
        }
        Ok((input[1..1 + len].to_vec(), &input[1 + len..]))
    } else {
        let len_of_len = (b0 - 0xf7) as usize;
        if input.len() < 1 + len_of_len {
            return Err("rlp list length header truncated".into());
        }
        let mut len = 0usize;
        for &b in &input[1..1 + len_of_len] {
            len = (len << 8) | (b as usize);
        }
        let start = 1 + len_of_len;
        if input.len() < start + len {
            return Err("rlp long list truncated".into());
        }
        Ok((input[start..start + len].to_vec(), &input[start + len..]))
    }
}

fn decode_rlp_list(input: &[u8]) -> Result<(Vec<Vec<u8>>, &[u8]), String> {
    if input.is_empty() {
        return Err("unexpected end of input for list".into());
    }
    let b0 = input[0];
    if b0 < 0xc0 {
        return Err(format!("expected list prefix >= 0xc0, got 0x{:02x}", b0));
    }
    let (list_payload, rest) = decode_rlp_item(input)?;
    let mut items = Vec::new();
    let mut cursor = &list_payload[..];
    while !cursor.is_empty() {
        let (item, next_cursor) = decode_rlp_item(cursor)?;
        items.push(item);
        cursor = next_cursor;
    }
    Ok((items, rest))
}

fn rlp_bytes_to_u128(bytes: &[u8]) -> Result<u128, String> {
    if bytes.len() > 16 {
        return Err(format!("integer overflow: {} bytes > 16", bytes.len()));
    }
    let mut val = 0u128;
    for &b in bytes {
        val = (val << 8) | (b as u128);
    }
    Ok(val)
}

fn rlp_bytes_to_u64(bytes: &[u8]) -> Result<u64, String> {
    let v = rlp_bytes_to_u128(bytes)?;
    u64::try_from(v).map_err(|e| e.to_string())
}

fn decode_raw_eip1559_tx(raw: &[u8]) -> Result<DecodedEip1559Tx, String> {
    if raw.is_empty() {
        return Err("empty raw tx".into());
    }
    if raw[0] != 0x02 {
        return Err(format!(
            "expected EIP-1559 type prefix 0x02, got 0x{:02x}",
            raw[0]
        ));
    }
    let (items, _) = decode_rlp_list(&raw[1..])?;
    if items.len() < 8 {
        return Err(format!(
            "expected at least 8 items in EIP-1559 payload, got {}",
            items.len()
        ));
    }
    let chain_id = rlp_bytes_to_u64(&items[0])?;
    let nonce = rlp_bytes_to_u64(&items[1])?;
    let max_priority_fee_per_gas = rlp_bytes_to_u128(&items[2])?;
    let max_fee_per_gas = rlp_bytes_to_u128(&items[3])?;
    let gas_limit = rlp_bytes_to_u64(&items[4])?;
    if items[5].len() != 20 {
        return Err(format!(
            "expected 20-byte 'to' address, got {}",
            items[5].len()
        ));
    }
    let mut to = [0u8; 20];
    to.copy_from_slice(&items[5]);
    let value = rlp_bytes_to_u128(&items[6])?;
    let data = items[7].clone();

    Ok(DecodedEip1559Tx {
        chain_id,
        nonce,
        max_priority_fee_per_gas,
        max_fee_per_gas,
        gas_limit,
        to,
        value,
        data,
    })
}

#[test]
fn test_decode_raw_eip1559_round_trip() {
    let to_bytes = [0x11u8; 20];
    let data_bytes = vec![0x22u8; 100];
    let r = [0x33u8; 32];
    let s = [0x44u8; 32];
    let encoded = rh_signer::rlp::encode_eip1559_signed_payload(
        4663, 7, 10, 20, 300_000, &to_bytes, 0, &data_bytes, 1, &r, &s,
    );
    let decoded = decode_raw_eip1559_tx(&encoded).expect("decode");
    assert_eq!(decoded.chain_id, 4663);
    assert_eq!(decoded.nonce, 7);
    assert_eq!(decoded.max_priority_fee_per_gas, 10);
    assert_eq!(decoded.max_fee_per_gas, 20);
    assert_eq!(decoded.gas_limit, 300_000);
    assert_eq!(decoded.to, to_bytes);
    assert_eq!(decoded.value, 0);
    assert_eq!(decoded.data, data_bytes);
}

fn pad_addr(addr: &str) -> String {
    let clean = addr.trim().strip_prefix("0x").unwrap_or(addr.trim());
    format!("0x{:0>64}", clean.to_ascii_lowercase())
}

fn create_key_file(dir: &Path) -> PathBuf {
    std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700)).unwrap();
    let p = dir.join("signer.key");
    let mut f = File::create(&p).unwrap();
    f.write_all(TEST_RAW_KEY_HEX.as_bytes()).unwrap();
    let mut perms = f.metadata().unwrap().permissions();
    perms.set_mode(0o600);
    std::fs::set_permissions(&p, perms).unwrap();
    p
}

fn create_limits_file(dir: &Path) -> PathBuf {
    let p = dir.join("signer_limits.json");
    let mut f = File::create(&p).unwrap();
    f.write_all(VALID_LIMITS_JSON.as_bytes()).unwrap();
    p
}

// ------------------------------------------------------------------ Loopback Mock Sequencer
struct MockSequencer {
    port: u16,
    received_txs: Arc<Mutex<Vec<String>>>,
    stop: Arc<AtomicBool>,
}

impl MockSequencer {
    fn spawn() -> Self {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        let stop = Arc::new(AtomicBool::new(false));
        let received_txs = Arc::new(Mutex::new(Vec::new()));

        let params =
            CertificateParams::new(vec!["127.0.0.1".to_string(), "localhost".to_string()]).unwrap();
        let key_pair = rcgen::KeyPair::generate().unwrap();
        let cert = params.self_signed(&key_pair).unwrap();
        let cert_der = CertificateDer::from(cert.der().to_vec());
        let key_der = PrivateKeyDer::Pkcs8(key_pair.serialize_der().into());

        let server_config = Arc::new(
            ServerConfig::builder_with_provider(Arc::new(rustls::crypto::ring::default_provider()))
                .with_safe_default_protocol_versions()
                .unwrap()
                .with_no_client_auth()
                .with_single_cert(vec![cert_der], key_der)
                .unwrap(),
        );

        let stop_clone = stop.clone();
        let txs_clone = received_txs.clone();

        std::thread::spawn(move || {
            listener.set_nonblocking(true).unwrap();
            while !stop_clone.load(Ordering::Relaxed) {
                match listener.accept() {
                    Ok((stream, _)) => {
                        let sc = server_config.clone();
                        let stop2 = stop_clone.clone();
                        let txs2 = txs_clone.clone();
                        std::thread::spawn(move || {
                            Self::handle_conn(stream, sc, stop2, txs2);
                        });
                    }
                    Err(_) => std::thread::sleep(Duration::from_millis(5)),
                }
            }
        });

        Self {
            port,
            received_txs,
            stop,
        }
    }

    fn handle_conn(
        mut stream: TcpStream,
        sc: Arc<ServerConfig>,
        stop: Arc<AtomicBool>,
        txs: Arc<Mutex<Vec<String>>>,
    ) {
        let _ = stream.set_nonblocking(false);
        let _ = stream.set_read_timeout(Some(Duration::from_millis(300)));
        let Ok(mut conn) = ServerConnection::new(sc) else {
            return;
        };

        let mut buf = vec![0u8; 4096];
        while !stop.load(Ordering::Relaxed) {
            match stream.read(&mut buf) {
                Ok(0) => return,
                Ok(n) => {
                    let mut reader = std::io::Cursor::new(&buf[..n]);
                    let _ = conn.read_tls(&mut reader);
                    if let Ok(io_state) = conn.process_new_packets() {
                        if io_state.plaintext_bytes_to_read() > 0 {
                            let mut plain = vec![0u8; io_state.plaintext_bytes_to_read()];
                            if conn.reader().read_exact(&mut plain).is_ok() {
                                let body = String::from_utf8_lossy(&plain);
                                if let Some(json_start) = body.find('{') {
                                    if let Ok(v) =
                                        serde_json::from_str::<Value>(&body[json_start..])
                                    {
                                        let raw_hex =
                                            v["params"][0].as_str().unwrap_or("").to_string();
                                        if !raw_hex.is_empty() {
                                            txs.lock().unwrap().push(raw_hex.clone());
                                            let raw_bytes = hex::decode(
                                                raw_hex.strip_prefix("0x").unwrap_or(&raw_hex),
                                            )
                                            .unwrap_or_default();
                                            let hash = keccak256_hex(&raw_bytes);
                                            let resp_body =
                                                json!({"jsonrpc":"2.0","id":1,"result":hash})
                                                    .to_string();
                                            let resp = format!(
                                                "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: keep-alive\r\n\r\n{}",
                                                resp_body.len(),
                                                resp_body
                                            );
                                            let write_plain = resp.as_bytes();
                                            let _ = conn.writer().write_all(write_plain);
                                        }
                                    }
                                }
                            }
                        }
                        let mut write_tls = Vec::new();
                        let _ = conn.write_tls(&mut write_tls);
                        if !write_tls.is_empty() {
                            let _ = stream.write_all(&write_tls);
                        }
                    }
                }
                Err(_) => {}
            }
        }
    }
}

impl Drop for MockSequencer {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::SeqCst);
    }
}

// ------------------------------------------------------------------ Mock RPC Server
#[derive(Clone, Copy, PartialEq, Eq)]
enum ReceiptScenario {
    Success,
    Timeout,
}

fn spawn_mock_rpc(stop: Arc<AtomicBool>, scenario: ReceiptScenario) -> String {
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = l.local_addr().unwrap().port();
    l.set_nonblocking(true).unwrap();

    std::thread::spawn(move || {
        while !stop.load(Ordering::Relaxed) {
            match l.accept() {
                Ok((s, _)) => {
                    let stop2 = stop.clone();
                    std::thread::spawn(move || serve_mock_rpc_conn(s, stop2, scenario));
                }
                Err(_) => std::thread::sleep(Duration::from_millis(5)),
            }
        }
    });

    format!("http://127.0.0.1:{}", port)
}

fn serve_mock_rpc_conn(mut s: TcpStream, stop: Arc<AtomicBool>, scenario: ReceiptScenario) {
    let _ = s.set_nonblocking(false);
    let _ = s.set_read_timeout(Some(Duration::from_millis(300)));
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
        let id = req.get("id").cloned().unwrap_or(json!(1));
        let method = req.get("method").and_then(|m| m.as_str()).unwrap_or("");

        let result = match method {
            "eth_blockNumber" => json!("0x4cc7082"), // 80,507,010, matching the golden quote block
            "eth_gasPrice" => json!("0x1"), // low synthetic gas price keeps the golden order admissible
            "eth_getTransactionCount" => json!("0x0"), // synthetic account nonce 0
            "eth_getTransactionReceipt" => {
                match scenario {
                    ReceiptScenario::Success => {
                        let tx_hash = req["params"][0].as_str().unwrap_or("0x0");
                        json!({
                            "transactionHash": tx_hash,
                            "blockNumber": "0x4cc7083",
                            "status": "0x1",
                            "gasUsed": "0x186a0", // 100,000
                            "effectiveGasPrice": "0x1", // synthetic gas price; gas_spent = 100,000 wei
                            "logs": [
                                {
                                    "address": WETH_ADDR,
                                    "topics": [
                                        "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef",
                                        pad_addr(POOL_ADDR),
                                        pad_addr(EXECUTOR_ADDR),
                                    ],
                                    "data": "0x00000000000000000000000000000000000000000000000000000000000003e8" // 1000 wei
                                }
                            ]
                        })
                    }
                    ReceiptScenario::Timeout => Value::Null,
                }
            }
            _ => Value::Null,
        };

        let out = json!({"jsonrpc":"2.0","id":id,"result":result}).to_string();
        let resp = format!(
            "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: keep-alive\r\n\r\n{}",
            out.len(),
            out
        );
        let _ = s.write_all(resp.as_bytes());
    }
}

// ------------------------------------------------------------------ Mock Node WS Server
fn spawn_mock_ws(stop: Arc<AtomicBool>, connected: Arc<AtomicBool>) -> String {
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = l.local_addr().unwrap().port();
    l.set_nonblocking(true).unwrap();

    std::thread::spawn(move || {
        while !stop.load(Ordering::Relaxed) {
            match l.accept() {
                Ok((s, _)) => {
                    let _ = s.set_nonblocking(false);
                    let _ = s.set_read_timeout(Some(Duration::from_millis(200)));
                    let stop2 = stop.clone();
                    let connected2 = connected.clone();
                    std::thread::spawn(move || {
                        let Ok(mut ws) = tungstenite::accept(s) else {
                            return;
                        };
                        connected2.store(true, Ordering::Release);
                        while !stop2.load(Ordering::Relaxed) {
                            match ws.read() {
                                Ok(tungstenite::Message::Text(t)) => {
                                    let v: Value = serde_json::from_str(&t).unwrap_or(Value::Null);
                                    let id = v.get("id").cloned().unwrap_or(json!(0));
                                    let res = if v["method"] == "eth_blockNumber" {
                                        json!("0x4cc7082")
                                    } else {
                                        json!("0x1")
                                    };
                                    let _ = ws.send(tungstenite::Message::Text(
                                        json!({"jsonrpc":"2.0","id":id,"result":res}).to_string(),
                                    ));
                                }
                                Ok(_) => {}
                                Err(tungstenite::Error::Io(e))
                                    if e.kind() == std::io::ErrorKind::WouldBlock
                                        || e.kind() == std::io::ErrorKind::TimedOut => {}
                                Err(_) => return,
                            }
                        }
                    });
                }
                Err(_) => std::thread::sleep(Duration::from_millis(5)),
            }
        }
    });

    format!("ws://127.0.0.1:{}", port)
}

// ------------------------------------------------------------------ Bridge Test Double (UDS Client)
struct BridgeClient {
    r: BufReader<UnixStream>,
    w: UnixStream,
}

impl BridgeClient {
    fn connect(sock: &Path) -> Self {
        let deadline = Instant::now() + Duration::from_secs(10);
        loop {
            if let Ok(s) = UnixStream::connect(sock) {
                s.set_read_timeout(Some(Duration::from_millis(200)))
                    .unwrap();
                return BridgeClient {
                    r: BufReader::new(s.try_clone().unwrap()),
                    w: s,
                };
            }
            if Instant::now() > deadline {
                panic!("BridgeClient timed out connecting to UDS at {:?}", sock);
            }
            std::thread::sleep(Duration::from_millis(20));
        }
    }

    fn expect_msg(&mut self, expected_type: &str, timeout: Duration) -> Value {
        let dl = Instant::now() + timeout;
        let mut buf = String::new();
        let mut seen = Vec::new();
        loop {
            if Instant::now() > dl {
                panic!(
                    "timed out waiting for message '{}'; saw {:?}",
                    expected_type, seen
                );
            }
            match self.r.read_line(&mut buf) {
                Ok(0) => std::thread::sleep(Duration::from_millis(5)),
                Ok(_) => {
                    let line = std::mem::take(&mut buf);
                    if let Ok(v) = serde_json::from_str::<Value>(line.trim()) {
                        if v["type"] == expected_type {
                            return v;
                        }
                        if v["type"] == "refused" && expected_type != "refused" {
                            panic!(
                                "unexpected bridge refusal while waiting for {expected_type}: {v}"
                            );
                        }
                        seen.push(v);
                    }
                }
                Err(_) => {}
            }
        }
    }

    fn send(&mut self, v: Value) {
        writeln!(self.w, "{v}").unwrap();
        self.w.flush().unwrap();
    }

    fn handshake(&mut self) -> u64 {
        let hello = self.expect_msg("hello", Duration::from_secs(5));
        let nonce = hello["local_nonce"].as_u64().unwrap();
        let now_ms = SystemTime::now()
            .duration_since(SystemTime::UNIX_EPOCH)
            .unwrap()
            .as_millis() as u64;

        self.send(json!({
            "type": "grant_lease",
            "seq": 1,
            "ts_ms": now_ms,
            "lease_id": "test-lease-p4",
            "max_orders": 3,
            "max_spend_wei": 10_000_000_000_000_000u64,
            "max_gas_wei_per_order": 5_000_000_000_000_000u64,
            "ttl_s": 60,
            "nonce_expected": nonce
        }));

        let lease_ack = self.expect_msg("lease_ack", Duration::from_secs(5));
        assert_eq!(
            lease_ack["lease_id"], "test-lease-p4",
            "bridge test double must observe the lease grant before sending orders: {lease_ack}"
        );

        self.send(json!({
            "type": "heartbeat",
            "seq": 2,
            "ts_ms": now_ms + 10,
            "governor_ok": true,
            "daily_remaining_wei": 10_000_000_000_000_000u64,
            "lease_id": "test-lease-p4",
            "lease_ttl_refreshed": true
        }));

        nonce
    }

    fn revoke_lease(&mut self) {
        let now_ms = SystemTime::now()
            .duration_since(SystemTime::UNIX_EPOCH)
            .unwrap()
            .as_millis() as u64;
        self.send(json!({
            "type": "revoke_lease",
            "seq": 3,
            "ts_ms": now_ms,
            "lease_id": "test-lease-p4",
            "reason": "drill_test_revoke"
        }));
    }

    fn ack_outcome(&mut self, order_id: &str) {
        let now_ms = SystemTime::now()
            .duration_since(SystemTime::UNIX_EPOCH)
            .unwrap()
            .as_millis() as u64;
        self.send(json!({
            "type": "outcome_ack",
            "seq": 4,
            "ts_ms": now_ms,
            "order_id": order_id,
            "governor_ok": true,
            "lease_remaining_orders": 2,
            "lease_remaining_wei": 8_000_000_000_000_000u64
        }));
    }
}

// ------------------------------------------------------------------ Test Harness Env
struct TestEnv {
    _tmp: tempfile::TempDir,
    state_dir: PathBuf,
    diag_dir: PathBuf,
    ctl_sock: PathBuf,
    stop: Arc<AtomicBool>,
    node_ws_connected: Arc<AtomicBool>,
    #[allow(dead_code)]
    fixture_stop: Arc<AtomicBool>,
    args: Vec<String>,
}

impl TestEnv {
    fn new(scenario: ReceiptScenario, mock_seq_port: u16) -> Self {
        let tmp = tempdir().unwrap();
        let d = tmp.path();
        let state_dir = d.join("state");
        let diag_dir = d.join("diag");
        let sock = d.join("ctl.sock");

        std::fs::create_dir_all(&state_dir).unwrap();
        std::fs::create_dir_all(&diag_dir).unwrap();
        std::fs::set_permissions(d, std::fs::Permissions::from_mode(0o700)).unwrap();

        let key_file = create_key_file(d);
        let limits_file = create_limits_file(d);

        let fixture_stop = Arc::new(AtomicBool::new(false));
        let rpc_url = spawn_mock_rpc(fixture_stop.clone(), scenario);
        let node_ws_connected = Arc::new(AtomicBool::new(false));
        let node_ws = spawn_mock_ws(fixture_stop.clone(), node_ws_connected.clone());

        let wl_path = d.join("pool_whitelist.json");
        std::fs::write(
            &wl_path,
            format!(
                r#"["{}", "0x2222222222222222222222222222222222222222"]"#,
                POOL_ADDR
            ),
        )
        .unwrap();

        let plan_path = d.join("plan_config.json");
        std::fs::write(
            &plan_path,
            r#"{"executor_version":"v2","min_effective_excess_bps":3.0,"v2_guard_band":"profit_band","v2_guard_residual_cap":"on","v2_guard_residual_gas":"once","max_amount_in_by_asset":{"0x5fc5360d0400a0fd4f2af552add042d716f1d168":500000000,"0x0bd7d308f8e1639fab988df18a8011f41eacad73":"10000000000000000000"}}"#,
        )
        .unwrap();

        let tax_path = d.join("tax.json");
        let tax_probed_at = SystemTime::now()
            .duration_since(SystemTime::UNIX_EPOCH)
            .unwrap_or_default()
            .as_secs();
        let tax_data = json!({
            "tax_results": {
                (WETH_ADDR): {
                    "probed_at": tax_probed_at,
                    "buy_tax_bps": 0,
                    "sell_tax_bps": 0,
                    "status": "KNOWN"
                },
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168": {
                    "probed_at": tax_probed_at,
                    "buy_tax_bps": 0,
                    "sell_tax_bps": 0,
                    "status": "KNOWN"
                }
            }
        });
        std::fs::write(&tax_path, tax_data.to_string()).unwrap();
        let wl_export = d.join("watchlist.json");
        std::fs::write(
            &wl_export,
            r#"{"_meta":{"total_pools":0,"total_pairs":0},"v3_onchain_fee_venues":[],"pools":{},"pair_index":[]}"#,
        )
        .unwrap();
        let pp_path = d.join("pp.json");
        std::fs::write(&pp_path, "{}").unwrap();

        let args = vec![
            "rh-engine".into(),
            "--mode".into(),
            "live".into(),
            "--i-understand-this-sends-real-transactions".into(),
            "--key-file".into(),
            key_file.display().to_string(),
            "--signer-expected-address".into(),
            EXPECTED_SIGNER_ADDR.into(),
            "--limits-file".into(),
            limits_file.display().to_string(),
            "--max-orders-session".into(),
            "20".into(),
            "--max-worst-gas-wei-session".into(),
            "1000000000000000000".into(),
            "--ctl-sock".into(),
            sock.display().to_string(),
            "--state-dir".into(),
            state_dir.display().to_string(),
            "--diag-dir".into(),
            diag_dir.display().to_string(),
            "--node-ws".into(),
            node_ws,
            "--rpc-url".into(),
            rpc_url,
            "--pool-whitelist".into(),
            wl_path.display().to_string(),
            "--plan-config".into(),
            plan_path.display().to_string(),
            "--tax-cache".into(),
            tax_path.display().to_string(),
            "--watchlist".into(),
            wl_export.display().to_string(),
            "--pair-persistence".into(),
            pp_path.display().to_string(),
            "--mock-sequencer-port".into(),
            mock_seq_port.to_string(),
            "--run-id".into(),
            "l6-test".into(),
            "--eth-usd-start".into(),
            "2705.0".into(),
            "--max-head-age-ms".into(),
            "300".into(),
            "--head-stale-halt-ms".into(),
            "600000".into(),
            "--nonce-ahead-grace-ns".into(),
            "500000000".into(),
            "--poller-stale-bound-ns".into(),
            "2000000000".into(),
            "--poller-continuous-stale-halt-ns".into(),
            "10000000000".into(),
        ];

        Self {
            _tmp: tmp,
            state_dir,
            diag_dir,
            ctl_sock: sock,
            stop: Arc::new(AtomicBool::new(false)),
            node_ws_connected,
            fixture_stop,
            args,
        }
    }

    fn write_order(&self, order: Value) -> String {
        let p = self.state_dir.join("test_order.jsonl");
        std::fs::write(&p, order.to_string()).unwrap();
        p.display().to_string()
    }

    fn metrics(&self) -> Value {
        serde_json::from_slice(&std::fs::read(self.diag_dir.join("metrics.json")).unwrap()).unwrap()
    }

    fn start(&self) -> std::thread::JoinHandle<anyhow::Result<Value>> {
        let w = CliWrapper::try_parse_from(self.args.clone()).expect("parse RunArgs");
        let stop = self.stop.clone();
        std::thread::spawn(move || {
            let res = run_engine(w.args, stop);
            if let Err(ref e) = res {
                eprintln!("[test-run-engine-error] {:#}", e);
            }
            res
        })
    }
}

fn hexf(f: f64) -> String {
    rh_replay::types::format_hex_float(f)
}

fn sample_order_json(order_id: &str) -> Value {
    let path = Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap()
        .join("tools/live/golden/p2_golden_15dbb6e.jsonl");
    let text = std::fs::read_to_string(path).expect("golden file");
    let rec: Value = text
        .lines()
        .filter(|l| !l.trim().is_empty())
        .map(|l| serde_json::from_str::<Value>(l).unwrap())
        .find(|r| r["expected"] == "ok")
        .expect("golden ok record");
    let mut o = rec["inputs"]["order"].clone();
    let m = o.as_object_mut().unwrap();
    if let Some(Value::Number(n)) = m.get("excess_bps").cloned() {
        m.insert("excess_bps".into(), json!(hexf(n.as_f64().unwrap())));
    }
    if let Some(Value::Number(n)) = m.get("quote_raw_gross_profit_quote_units").cloned() {
        m.insert(
            "quote_raw_gross_profit_quote_units".into(),
            json!(n.to_string()),
        );
    }
    m.insert("order_id".into(), json!(order_id));
    m.insert("run_id".into(), json!("l6-test"));
    m.insert("eth_price_usd_used".into(), json!(hexf(2705.0)));
    m.insert("quote_block_number_used".into(), json!(80_507_010u64));
    m.insert("detected_at_block".into(), json!(80_507_010u64));
    m.insert(
        "pool_cheap".into(),
        json!("0x1111111111111111111111111111111111111111"),
    );
    m.insert(
        "pool_expensive".into(),
        json!("0x2222222222222222222222222222222222222222"),
    );
    m.insert("tax_status".into(), json!("KNOWN"));
    m.insert("tax_cost_usd".into(), json!(hexf(0.0)));
    m.insert("tax_deficit_bps".into(), json!(hexf(0.0)));
    m.insert("tax_deficit_bps_cheap".into(), json!(hexf(0.0)));
    m.insert("tax_deficit_bps_expensive".into(), json!(hexf(0.0)));
    o
}

// ------------------------------------------------------------------ Tests

#[test]
fn test_l6_e2e_full_chain_order_outcome_and_ack() {
    let _guard = lock_env();
    std::env::set_var("RH_LIVE_ARMED", "1");

    let seq = MockSequencer::spawn();
    let mut env = TestEnv::new(ReceiptScenario::Success, seq.port);

    let order = sample_order_json("ord-l6-success");
    let inj = env.write_order(order.clone());
    env.args.push("--test-inject-orders".into());
    env.args.push(inj);
    env.args.push("--test-inject-delay-ms".into());
    env.args.push("500".into());

    let h = env.start();
    let mut bridge = BridgeClient::connect(&env.ctl_sock);
    bridge.handshake();

    // 1. Wait for order_sent
    let sent = bridge.expect_msg("order_sent", Duration::from_secs(5));
    let sent_order_id = sent["order_id"].as_str().unwrap().to_string();
    assert!(!sent_order_id.is_empty());
    let tx_hash = sent["tx_hash"].as_str().unwrap().to_string();

    // 2. Wait for order_outcome
    let outcome = bridge.expect_msg("order_outcome", Duration::from_secs(5));
    assert_eq!(outcome["order_id"], sent_order_id);
    assert_eq!(outcome["result"], "success");
    assert_eq!(outcome["receipt_status"], 1);
    assert_eq!(outcome["gas_spent_wei"], 100_000u64); // 100k * 1
    assert_eq!(outcome["tx_hash"], tx_hash);

    // Verify token_deltas format [{token, holder, amount}]
    let deltas = outcome["token_deltas"].as_array().unwrap();
    assert_eq!(deltas.len(), 1);
    assert_eq!(deltas[0]["token"], WETH_ADDR);
    assert_eq!(deltas[0]["amount"], "1000");

    // 3. Bridge replies with outcome_ack
    bridge.ack_outcome(&sent_order_id);

    // Let the runner process the ack and finish
    std::thread::sleep(Duration::from_millis(500));
    env.stop.store(true, Ordering::SeqCst);
    let err = h.join().expect("thread join").unwrap_err().to_string();
    assert_eq!(err, "ENGINE_STOP_SIGTERM");
    let summary = env.metrics();

    assert_eq!(summary["orders_sent"], 1);
    assert_eq!(seq.received_txs.lock().unwrap().len(), 1);

    // T1: decode raw signed tx received by mock sequencer and assert fields
    let raw_hex = &seq.received_txs.lock().unwrap()[0];
    let raw_bytes = hex::decode(raw_hex.strip_prefix("0x").unwrap_or(raw_hex))
        .expect("valid raw tx hex");
    let decoded_tx = decode_raw_eip1559_tx(&raw_bytes).expect("decode eip1559 raw tx");

    let to_addr = format!("0x{}", hex::encode(decoded_tx.to));
    assert!(
        to_addr.eq_ignore_ascii_case(EXECUTOR_ADDR),
        "to address {} must match EXECUTOR_ADDR {}",
        to_addr,
        EXECUTOR_ADDR
    );
    assert_eq!(decoded_tx.chain_id, 4663, "chainId must be 4663");

    let plan_cfg_json: Value = serde_json::from_str(
        r#"{"executor_version":"v2","min_effective_excess_bps":3.0,"v2_guard_band":"profit_band","v2_guard_residual_cap":"on","v2_guard_residual_gas":"once","max_amount_in_by_asset":{"0x5fc5360d0400a0fd4f2af552add042d716f1d168":500000000,"0x0bd7d308f8e1639fab988df18a8011f41eacad73":"10000000000000000000"}}"#,
    )
    .unwrap();
    let plan_cfg = rh_plan::types::LivePlanConfig::from_json_strict(&plan_cfg_json)
        .expect("valid plan config");
    let norm_order = crate::order_adapter::normalize_pipeline_order(&order);
    let token_quote = norm_order
        .get("arb_plan")
        .and_then(|p| p.get("tokenQuote"))
        .and_then(|t| t.as_str())
        .unwrap_or("");
    let quote_token_usd = if token_quote.eq_ignore_ascii_case(WETH_ADDR) {
        2705.0
    } else {
        1.0
    };
    let decimals = *plan_cfg
        .quote_tokens
        .get(&token_quote.to_ascii_lowercase())
        .unwrap_or(&6);

    let planned = rh_plan::build_live_plan(
        &norm_order,
        80_507_010,
        1,
        1,
        2705.0,
        quote_token_usd,
        &plan_cfg,
        Some(plan_cfg.gas_limit_est),
    )
    .expect("build live plan");

    let (floor_raw, _) = rh_plan::math::compute_gross_min_profit(
        plan_cfg.gas_limit_est,
        1,
        2705.0,
        plan_cfg.gas_buffer,
        0.0,
        plan_cfg.target_net_usd,
        quote_token_usd,
        decimals,
    )
    .expect("compute gross min profit floor");

    let (decoded_plan, _guards) = rh_signer::abi::decode_execute_arb_guarded(&decoded_tx.data)
        .expect("calldata must decode as executeArbGuarded");
    assert_eq!(
        decoded_plan.min_profit, planned.min_profit_raw,
        "encoded minProfit must equal planned minProfit"
    );
    assert!(decoded_plan.min_profit > 0, "minProfit must be > 0");
    assert!(
        decoded_plan.min_profit >= floor_raw,
        "minProfit must be >= gas-inclusive floor"
    );

    // Verify presend journal wrote intent & outcome
    let j = PresendJournal::open(&env.state_dir.join("presend_intent.bin")).unwrap();
    assert_eq!(
        j.current_seq(),
        3,
        "intent, outcome, and outcome_ack must be journaled"
    );
    assert!(j.open_orders_cached().unwrap().is_empty());
    assert!(j.unacked_outcomes_cached().unwrap().is_empty());
}

#[test]
fn test_l6_e2e_receipt_timeout_expired_unknown() {
    let _guard = lock_env();
    std::env::set_var("RH_LIVE_ARMED", "1");

    let seq = MockSequencer::spawn();
    // ReceiptScenario::Timeout means mock RPC returns null for receipt
    let mut env = TestEnv::new(ReceiptScenario::Timeout, seq.port);

    let order = sample_order_json("ord-l6-timeout");
    let inj = env.write_order(order);
    env.args.push("--test-inject-orders".into());
    env.args.push(inj);
    env.args.push("--test-inject-delay-ms".into());
    env.args.push("500".into());

    let h = env.start();
    let mut bridge = BridgeClient::connect(&env.ctl_sock);
    bridge.handshake();

    // 1. Order sent
    let sent = bridge.expect_msg("order_sent", Duration::from_secs(5));
    let sent_order_id = sent["order_id"].as_str().unwrap().to_string();
    assert!(!sent_order_id.is_empty());

    // 2. Receipt times out -> outcome should be expired_unknown (worst-case accounting)
    let outcome = bridge.expect_msg("order_outcome", Duration::from_secs(35));
    assert_eq!(outcome["order_id"], sent_order_id);
    assert_eq!(outcome["result"], "expired_unknown");
    assert!(outcome["receipt_status"].is_null());
    assert_eq!(
        outcome["gas_spent_wei"], sent["worst_case_wei"],
        "expired_unknown must settle at the order_sent worst-case gas"
    );
    assert!(
        outcome["gas_spent_wei"].as_u64().unwrap() > 0,
        "Must be booked as worst case"
    );

    // 3. Bridge acks
    bridge.ack_outcome(&sent_order_id);

    std::thread::sleep(Duration::from_millis(200));
    env.stop.store(true, Ordering::SeqCst);
    let err = h.join().expect("thread join").unwrap_err().to_string();
    assert_eq!(err, "ENGINE_STOP_SIGTERM");
    let summary = env.metrics();

    assert_eq!(summary["orders_sent"], 1);
}

#[test]
fn test_l6_drill_live_stop_file_halts_and_refuses() {
    let _guard = lock_env();
    std::env::set_var("RH_LIVE_ARMED", "1");

    let seq = MockSequencer::spawn();
    let env = TestEnv::new(ReceiptScenario::Success, seq.port);

    // Create LIVE_STOP kill file in state dir before start
    let kill_file = env.state_dir.join("LIVE_STOP");
    std::fs::write(&kill_file, "stop drill").unwrap();

    // Engine must refuse startup immediately when LIVE_STOP exists
    let w = CliWrapper::try_parse_from(env.args.clone()).expect("parse RunArgs");
    let res = run_engine(w.args, env.stop.clone());

    assert!(res.is_err(), "Must refuse start when LIVE_STOP exists");
    let err_msg = res.unwrap_err().to_string();
    assert!(
        err_msg.contains("LIVE_STOP"),
        "Error message must mention LIVE_STOP: {}",
        err_msg
    );
    assert_eq!(
        seq.received_txs.lock().unwrap().len(),
        0,
        "No transactions should be sent"
    );
}

#[test]
fn test_l6_drill_live_stop_file_halts_idle_live_runner() {
    let _guard = lock_env();
    std::env::set_var("RH_LIVE_ARMED", "1");

    let seq = MockSequencer::spawn();
    let env = TestEnv::new(ReceiptScenario::Success, seq.port);
    let h = env.start();
    let mut bridge = BridgeClient::connect(&env.ctl_sock);
    bridge.handshake();

    let ws_deadline = Instant::now() + Duration::from_secs(5);
    while !env.node_ws_connected.load(Ordering::Acquire) && Instant::now() < ws_deadline {
        std::thread::sleep(Duration::from_millis(5));
    }
    assert!(
        env.node_ws_connected.load(Ordering::Acquire),
        "live runner reached node WS startup"
    );

    std::fs::write(env.state_dir.join("LIVE_STOP"), "idle stop drill").unwrap();
    let halted = bridge.expect_msg("halted", Duration::from_secs(3));
    assert_eq!(halted["reason"], "LIVE_STOP_PRESENT");

    let err = h.join().expect("thread join").unwrap_err().to_string();
    assert!(
        err.contains("LIVE_STOP_PRESENT"),
        "unexpected stop result: {err}"
    );
    let summary = env.metrics();
    assert_eq!(summary["mode"], "live");
    assert_eq!(summary["orders_sent"], 0);
    assert!(seq.received_txs.lock().unwrap().is_empty());
}

#[test]
fn test_l3_live_zero_order_session_limit_refuses_before_network_io() {
    let _guard = lock_env();
    std::env::set_var("RH_LIVE_ARMED", "1");

    let seq = MockSequencer::spawn();
    let mut env = TestEnv::new(ReceiptScenario::Success, seq.port);
    let pos = env
        .args
        .iter()
        .position(|a| a == "--max-orders-session")
        .expect("session order limit argument");
    env.args[pos + 1] = "0".into();

    let w = CliWrapper::try_parse_from(env.args.clone()).expect("parse RunArgs");
    let err = run_engine(w.args, env.stop.clone())
        .unwrap_err()
        .to_string();
    assert!(
        err.contains("--max-orders-session 0"),
        "unexpected error: {err}"
    );
    assert!(seq.received_txs.lock().unwrap().is_empty());
}

#[test]
fn test_l2_live_startup_refuses_without_bridge_lease() {
    let _guard = lock_env();
    std::env::set_var("RH_LIVE_ARMED", "1");

    let seq = MockSequencer::spawn();
    let mut env = TestEnv::new(ReceiptScenario::Success, seq.port);
    env.args.push("--bridge-startup-timeout-seconds".into());
    env.args.push("1".into());

    let h = env.start();
    let mut bridge = BridgeClient::connect(&env.ctl_sock);
    let hello = bridge.expect_msg("hello", Duration::from_secs(5));
    assert_eq!(hello["mode"], "live");
    let err = h
        .join()
        .expect("runner thread join")
        .unwrap_err()
        .to_string();
    assert!(
        err.contains("no active bridge lease"),
        "unexpected error: {err}"
    );
    drop(bridge);
    assert!(seq.received_txs.lock().unwrap().is_empty());
}

#[test]
fn test_l6_drill_revoke_lease_pauses_sending() {
    let _guard = lock_env();
    std::env::set_var("RH_LIVE_ARMED", "1");

    let seq = MockSequencer::spawn();
    let mut env = TestEnv::new(ReceiptScenario::Success, seq.port);

    let order = sample_order_json("ord-l6-revoked");
    let inj = env.write_order(order);
    env.args.push("--test-inject-orders".into());
    env.args.push(inj);
    env.args.push("--test-inject-delay-ms".into());
    env.args.push("500".into());

    let h = env.start();
    let mut bridge = BridgeClient::connect(&env.ctl_sock);
    bridge.handshake();

    let ws_deadline = Instant::now() + Duration::from_secs(5);
    while !env.node_ws_connected.load(Ordering::Acquire) && Instant::now() < ws_deadline {
        std::thread::sleep(Duration::from_millis(5));
    }
    assert!(env.node_ws_connected.load(Ordering::Acquire));

    // Revoke the active lease before the test order becomes eligible.
    bridge.revoke_lease();

    // The live Gate must refuse the injected order after the lease is revoked.
    let refused = bridge.expect_msg("refused", Duration::from_secs(5));
    assert!(!refused["order_id"].as_str().unwrap_or("").is_empty());
    assert!(
        refused["reason"] == "NO_VALID_LEASE" || refused["reason"] == "LEASE_EXPIRED",
        "Reason must indicate invalid lease, got: {:?}",
        refused["reason"]
    );

    env.stop.store(true, Ordering::SeqCst);
    let err = h.join().expect("thread join").unwrap_err().to_string();
    assert_eq!(err, "ENGINE_STOP_SIGTERM");
    let summary = env.metrics();

    assert_eq!(
        summary["orders_sent"], 0,
        "No order should be sent after lease revocation"
    );
    assert_eq!(seq.received_txs.lock().unwrap().len(), 0);
}

#[test]
fn test_live_feed_head_outage_10m_recovery_does_not_resume_sending() {
    use rh_ctl::clock::{Clock, MockBlockClock, MockClock};
    use rh_ctl::events::EventsLogger;
    use rh_ctl::flock::StateFlock;
    use rh_ctl::gate::{CheckOrder, Gate, GateConfig};
    use rh_ctl::journal::PresendJournal;
    use rh_ctl::kill_file::KillFileChecker;
    use rh_ctl::tracker::OutcomeTracker;
    use rh_ctl::types::{GrantLease, Heartbeat};

    for mode in ["live", "mock-live"] {
    let tmp = tempdir().unwrap();
    std::fs::set_permissions(tmp.path(), std::fs::Permissions::from_mode(0o700)).unwrap();
    let clock = Arc::new(MockClock::new(1_000));
    let block_clock = Arc::new(MockBlockClock::new(100));
    let events_path = tmp.path().join("events.jsonl");
    let events = Arc::new(EventsLogger::open(&events_path).unwrap());
    let gate = Gate::new(
        clock.clone(),
        GateConfig {
            mode: mode.to_string(),
            armed: true,
            cli_confirmed: true,
            max_quote_lag_blocks: 2,
            max_head_age_ms: 300,
            initial_nonce: 0,
            executor: EXECUTOR_ADDR.to_string(),
            require_nonce_snapshot: true,
            nonce_ahead_grace_ns: 500_000_000,
            poller_stale_bound_ns: 2_000_000_000,
            poller_continuous_stale_halt_ns: 10_000_000_000,
        },
        StateFlock::acquire(&tmp.path().join("state.lock")),
        KillFileChecker::new(tmp.path().join("LIVE_STOP")),
        Arc::new(PresendJournal::open(&tmp.path().join("journal.bin")).unwrap()),
        events.clone(),
        Arc::new(OutcomeTracker::new()),
    )
    .with_block_clock(block_clock.clone());
    gate.set_nonce_snapshot(Arc::new(rh_ctl::nonce::AtomicNonceSnapshot::new(
        0,
        100,
        clock.monotonic_now_ns(),
    )));
    gate.grant_lease(&GrantLease {
        seq: 1,
        ts_ms: 1_000,
        lease_id: "l6-outage".to_string(),
        max_orders: 3,
        max_spend_wei: 1_000_000,
        max_gas_wei_per_order: 1_000_000,
        ttl_s: 3_600,
        nonce_expected: 0,
    })
    .unwrap();
    gate.process_heartbeat(&Heartbeat {
        seq: 1,
        ts_ms: 1_000,
        governor_ok: true,
        daily_remaining_wei: 1_000_000,
        lease_id: Some("l6-outage".to_string()),
        lease_ttl_refreshed: true,
    });

    // Advance the mock clock through a 10-minute feed/head outage and apply the same
    // runner latch transition used by live and mock-live modes.
    let mut outage_latch = crate::runner::HeadOutageLatch::default();
    assert!(!crate::runner::apply_head_outage_gate(
        &gate,
        &mut outage_latch,
        rh_ctl::clock::HeadStatus { age_ms: Some(301), ws_up: false },
        0, 300, 600_000,
    ));
    clock.advance_ms(10 * 60 * 1_000);
    block_clock.set_head_status(Some(10 * 60 * 1_000), false);
    assert!(crate::runner::apply_head_outage_gate(
        &gate,
        &mut outage_latch,
        rh_ctl::clock::HeadStatus { age_ms: Some(600_000), ws_up: false },
        600_000, 300, 600_000,
    ));
    assert!(events.flush_queue(), "alert and halt events must flush durably");
    let event_log = std::fs::read_to_string(&events_path).unwrap();
    assert!(event_log.contains("\"event_type\":\"alert\""));
    assert!(event_log.contains("NODE_HEAD_STALE_PROLONGED"));
    gate.process_heartbeat(&Heartbeat {
        seq: 2,
        ts_ms: 601_000,
        governor_ok: true,
        daily_remaining_wei: 1_000_000,
        lease_id: Some("l6-outage".to_string()),
        lease_ttl_refreshed: true,
    });
    let during = CheckOrder {
        order_id: "during-outage".to_string(),
        quote_block: 100,
        head_block: 100,
        now_unix: 601.0,
        nonce: 0,
        worst_case_wei: 100,
    };
    let during_reason = match gate.check_and_reserve(&during) {
        Err(refusal) => refusal.reason,
        Ok(_) => panic!("outage order unexpectedly reserved"),
    };
    assert!(matches!(
        during_reason,
        rh_ctl::error::RefusalReason::HeadStale | rh_ctl::error::RefusalReason::Halted
    ));
    assert!(gate.is_halt_latched(), "10-minute outage must latch halt");

    // Restoring node heads must not clear that latch or permit another order.
    clock.advance_ms(1);
    block_clock.set_head_status(Some(0), true);
    assert!(!crate::runner::apply_head_outage_gate(
        &gate,
        &mut outage_latch,
        rh_ctl::clock::HeadStatus { age_ms: Some(0), ws_up: true },
        600_001, 300, 600_000,
    ));
    let recovered = CheckOrder {
        order_id: "after-recovery".to_string(),
        quote_block: 100,
        head_block: 100,
        now_unix: 601.001,
        nonce: 0,
        worst_case_wei: 100,
    };
    let recovery_reason = match gate.check_and_reserve(&recovered) {
        Err(refusal) => refusal.reason,
        Ok(_) => panic!("recovered order unexpectedly reserved"),
    };
    assert_eq!(recovery_reason, rh_ctl::error::RefusalReason::Halted);
    assert!(gate.is_halt_latched());
    assert!(gate.recover_open_orders_from_journal().unwrap().is_empty(),
        "no order may be recorded as sent during the outage or automatic recovery");

    // Operator resume is an explicit runner restart after inspection.
    let resume_tmp = tempdir().unwrap();
    std::fs::set_permissions(resume_tmp.path(), std::fs::Permissions::from_mode(0o700)).unwrap();
    let resume_clock = Arc::new(MockClock::new(601_001));
    let resume_block = Arc::new(MockBlockClock::new(100));
    resume_block.set_head_status(Some(0), true);
    let resumed_gate = Gate::new(
        resume_clock.clone(),
        GateConfig {
            mode: mode.to_string(), armed: true, cli_confirmed: true,
            max_quote_lag_blocks: 2, max_head_age_ms: 300, initial_nonce: 0,
            executor: EXECUTOR_ADDR.to_string(), require_nonce_snapshot: true,
            nonce_ahead_grace_ns: 500_000_000, poller_stale_bound_ns: 2_000_000_000,
            poller_continuous_stale_halt_ns: 10_000_000_000,
        },
        StateFlock::acquire(&resume_tmp.path().join("state.lock")),
        KillFileChecker::new(resume_tmp.path().join("LIVE_STOP")),
        Arc::new(PresendJournal::open(&resume_tmp.path().join("journal.bin")).unwrap()),
        Arc::new(EventsLogger::open(&resume_tmp.path().join("events.jsonl")).unwrap()),
        Arc::new(OutcomeTracker::new()),
    ).with_block_clock(resume_block);
    resumed_gate.set_nonce_snapshot(Arc::new(rh_ctl::nonce::AtomicNonceSnapshot::new(
        0, 100, resume_clock.monotonic_now_ns(),
    )));
    resumed_gate.grant_lease(&GrantLease {
        seq: 1, ts_ms: 601_001, lease_id: "operator-resume".to_string(),
        max_orders: 1, max_spend_wei: 1_000, max_gas_wei_per_order: 1_000,
        ttl_s: 60, nonce_expected: 0,
    }).unwrap();
    resumed_gate.process_heartbeat(&Heartbeat {
        seq: 1, ts_ms: 601_001, governor_ok: true, daily_remaining_wei: 1_000,
        lease_id: Some("operator-resume".to_string()), lease_ttl_refreshed: true,
    });
    let resumed_order = CheckOrder {
        order_id: "operator-resumed-order".to_string(), quote_block: 100,
        head_block: 100, now_unix: 601.001, nonce: 0, worst_case_wei: 100,
    };
    let mut permit = resumed_gate.check_and_reserve(&resumed_order)
        .expect("operator restart permits sending");
    let sent = resumed_gate.commit_sent(
        &mut permit, format!("0x{}", "ab".repeat(32)), resume_clock.monotonic_now_ns(),
    ).unwrap();
    assert_eq!(sent.order_id, "operator-resumed-order");
    }
}

#[test]
fn test_l6_drill_sigterm_or_stop_signal_exits_cleanly() {
    let _guard = lock_env();
    std::env::set_var("RH_LIVE_ARMED", "1");

    let seq = MockSequencer::spawn();
    let env = TestEnv::new(ReceiptScenario::Success, seq.port);

    let h = env.start();
    let mut bridge = BridgeClient::connect(&env.ctl_sock);
    bridge.handshake();

    let ws_deadline = Instant::now() + Duration::from_secs(5);
    while !env.node_ws_connected.load(Ordering::Acquire) && Instant::now() < ws_deadline {
        std::thread::sleep(Duration::from_millis(5));
    }
    assert!(env.node_ws_connected.load(Ordering::Acquire));

    // Trigger stop signal (equivalent to SIGTERM / Ctrl+C handler setting stop token)
    env.stop.store(true, Ordering::SeqCst);

    let res = h.join().expect("thread join");
    assert_eq!(res.unwrap_err().to_string(), "ENGINE_STOP_SIGTERM");
    let summary = env.metrics();
    assert_eq!(summary["mode"], "live");
    assert!(env.diag_dir.join("metrics.json").exists());
}

#[test]
fn test_l6_drill_real_sigterm_and_sigkill_process_paths() {
    for mode in ["sigterm", "sigkill"] {
        let tmp = tempdir().unwrap();
        let ready_path = tmp.path().join("child-ready.txt");
        let mut child = Command::new(std::env::current_exe().unwrap())
            .args([
                "--exact",
                "live_e2e_test::test_l6_process_drill_child",
                "--ignored",
                "--nocapture",
            ])
            .env("RH_L6_PROCESS_MODE", mode)
            .env("RH_L6_READY_PATH", &ready_path)
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .expect("spawn isolated live drill child");

        let deadline = Instant::now() + Duration::from_secs(15);
        let mut state_dir = None;
        let mut ready = false;
        while Instant::now() < deadline {
            if let Ok(text) = std::fs::read_to_string(&ready_path) {
                let mut lines = text.lines();
                if let (Some(state), Some(path)) = (lines.next(), lines.next()) {
                    state_dir = Some(PathBuf::from(path));
                    if state == "READY" {
                        ready = true;
                        break;
                    }
                }
            }
            if let Some(status) = child.try_wait().expect("poll child process") {
                panic!("live drill child exited before readiness in {mode} mode: {status}");
            }
            std::thread::sleep(Duration::from_millis(20));
        }

        if !ready {
            let _ = child.kill();
            let _ = child.wait();
            if let Some(path) = state_dir.as_ref().and_then(|p| p.parent()) {
                let _ = std::fs::remove_dir_all(path);
            }
            panic!("live drill child did not reach readiness in {mode} mode");
        }

        let child_state_dir = state_dir.expect("READY marker contains state dir");
        if mode == "sigterm" {
            let pid = child.id().to_string();
            let signal = Command::new("/bin/kill")
                .args(["-TERM", pid.as_str()])
                .status()
                .expect("send SIGTERM to isolated local test child");
            assert!(signal.success(), "kill -TERM failed: {signal}");
            let status = child.wait().expect("wait for SIGTERM child");
            assert_eq!(
                status.code(),
                Some(143),
                "SIGTERM child exit status: {status}"
            );
        } else {
            child
                .kill()
                .expect("send SIGKILL to isolated local test child");
            let status = child.wait().expect("wait for SIGKILL child");
            assert!(
                !status.success(),
                "SIGKILL child unexpectedly exited successfully"
            );

            let journal =
                PresendJournal::open(&child_state_dir.join("presend_intent.bin")).unwrap();
            let open = journal.open_orders_cached().unwrap();
            assert_eq!(
                open.len(),
                1,
                "SIGKILL after order_sent must preserve its durable intent"
            );
            assert!(journal.unacked_outcomes_cached().unwrap().is_empty());
            drop(journal);
        }

        if let Some(parent) = child_state_dir.parent() {
            if parent.exists() {
                std::fs::remove_dir_all(parent).unwrap();
            }
        }
    }
}

#[test]
#[ignore = "spawned by the live SIGTERM/SIGKILL process drill"]
fn test_l6_process_drill_child() {
    let mode = std::env::var("RH_L6_PROCESS_MODE").expect("parent selects drill mode");
    let ready_path =
        PathBuf::from(std::env::var("RH_L6_READY_PATH").expect("parent provides ready path"));
    std::env::set_var("RH_LIVE_ARMED", "1");

    let seq = MockSequencer::spawn();
    let mut env = TestEnv::new(ReceiptScenario::Timeout, seq.port);
    let state_dir = env.state_dir.clone();
    std::fs::write(&ready_path, format!("STARTED\n{}", state_dir.display())).unwrap();

    let inj = env.write_order(sample_order_json("ord-l6-process-stop"));
    env.args.push("--test-inject-orders".into());
    env.args.push(inj);
    env.args.push("--test-inject-delay-ms".into());
    env.args.push("500".into());

    if mode == "sigkill" {
        // Parent kills immediately after the durable order_sent message.
    } else {
        let stop = env.stop.clone();
        ctrlc::set_handler(move || stop.store(true, Ordering::SeqCst)).unwrap();
    }

    let h = env.start();
    let mut bridge = BridgeClient::connect(&env.ctl_sock);
    bridge.handshake();
    bridge.expect_msg("order_sent", Duration::from_secs(8));
    std::fs::write(&ready_path, format!("READY\n{}", state_dir.display())).unwrap();

    if mode == "sigterm" {
        let outcome = bridge.expect_msg("order_outcome", Duration::from_secs(8));
        assert_eq!(outcome["result"], "expired_unknown");
        assert!(outcome["gas_spent_wei"].as_u64().unwrap() > 0);
        bridge.ack_outcome(outcome["order_id"].as_str().unwrap());
        let halted = bridge.expect_msg("halted", Duration::from_secs(3));
        assert_eq!(halted["reason"], "SIGTERM");
        let err = h
            .join()
            .expect("runner thread join")
            .unwrap_err()
            .to_string();
        assert_eq!(err, "ENGINE_STOP_SIGTERM");
        let summary = env.metrics();
        assert_eq!(summary["mode"], "live");
        assert!(env.diag_dir.join("metrics.json").exists());
        std::process::exit(143);
    } else {
        loop {
            std::thread::sleep(Duration::from_secs(1));
        }
    }
}

/// Kills M16b through the engine live lib path:
/// Reserve a permit, set shutdown/halted, then commit -> must be refused.
#[test]
fn test_m16b_commit_recheck_shutdown_or_halt_refused() {
    let _guard = lock_env();
    let tmp = tempdir().unwrap();
    std::fs::set_permissions(tmp.path(), std::fs::Permissions::from_mode(0o700)).unwrap();

    let state_file = tmp.path().join("submitter_state.json");
    let kill_file = tmp.path().join("LIVE_STOP");
    let journal_path = tmp.path().join("presend_intent.bin");
    let events_path = tmp.path().join("events.jsonl");

    use rh_ctl::Clock;
    let clock = Arc::new(rh_ctl::clock::MockClock::new(1000));
    let state_flock = rh_ctl::flock::StateFlock::acquire(&state_file);
    let kill_checker = rh_ctl::kill_file::KillFileChecker::new(kill_file);
    let journal = Arc::new(rh_ctl::journal::PresendJournal::open(&journal_path).expect("open journal"));
    let events = Arc::new(rh_ctl::events::EventsLogger::open(&events_path).expect("open events"));
    let tracker = Arc::new(rh_ctl::OutcomeTracker::new());

    let cfg = rh_ctl::gate::GateConfig {
        mode: "live".to_string(),
        armed: true,
        cli_confirmed: true,
        max_quote_lag_blocks: 100,
        max_head_age_ms: 300,
        initial_nonce: 0,
        executor: EXECUTOR_ADDR.to_string(),
        require_nonce_snapshot: true,
        nonce_ahead_grace_ns: 0,
        poller_stale_bound_ns: 0,
        poller_continuous_stale_halt_ns: 0,
    };

    let shutdown_flag = Arc::new(AtomicBool::new(false));
    let gate = Arc::new(
        rh_ctl::gate::Gate::new(
            clock.clone(),
            cfg,
            state_flock,
            kill_checker,
            journal,
            events,
            tracker,
        )
        .with_shutdown_flag(shutdown_flag.clone()),
    );

    let snapshot = Arc::new(rh_ctl::nonce::AtomicNonceSnapshot::new(
        0,
        0,
        clock.monotonic_now_ns(),
    ));
    gate.set_nonce_snapshot(snapshot);

    gate.grant_lease(&rh_ctl::types::GrantLease {
        seq: 1,
        ts_ms: 1000,
        lease_id: "lease-m16b-01".to_string(),
        max_orders: 100_000,
        max_spend_wei: 10_000_000_000_000_000,
        max_gas_wei_per_order: 100_000_000_000_000,
        ttl_s: 3600,
        nonce_expected: 0,
    })
    .expect("grant lease");

    gate.process_heartbeat(&rh_ctl::types::Heartbeat {
        seq: 2,
        ts_ms: 1000,
        governor_ok: true,
        daily_remaining_wei: 1_000_000_000_000_000_000,
        lease_id: Some("lease-m16b-01".to_string()),
        lease_ttl_refreshed: true,
    });

    let order = rh_ctl::gate::CheckOrder {
        order_id: "ord-m16b".to_string(),
        quote_block: 100,
        head_block: 100,
        now_unix: clock.wall_now_ms() as f64 / 1000.0,
        nonce: 0,
        worst_case_wei: 1000,
    };

    // 1. Reserve permit
    let mut permit = gate.check_and_reserve(&order).expect("reserve");

    // 2. Set shutdown
    shutdown_flag.store(true, Ordering::SeqCst);

    // 3. Commit must be refused with Halted
    let res = gate.commit_sent(&mut permit, "0xabcdef".to_string(), 1);
    match res {
        Err(rh_ctl::error::CtlError::CommitRefused(rh_ctl::error::RefusalReason::Halted)) => {}
        other => panic!("expected CommitRefused(Halted), got {:?}", other),
    }

    assert!(!permit.is_committed());
    assert_eq!(gate.local_nonce(), 0, "nonce must not advance");
    drop(permit);

    // 4. Also test halt
    shutdown_flag.store(false, Ordering::SeqCst);
    let order2 = rh_ctl::gate::CheckOrder {
        order_id: "ord-m16b-halt".to_string(),
        ..order
    };
    let mut permit2 = gate.check_and_reserve(&order2).expect("reserve permit2");
    gate.halt("m16b-halt-test");
    let res2 = gate.commit_sent(&mut permit2, "0xabcdef".to_string(), 1);
    match res2 {
        Err(rh_ctl::error::CtlError::CommitRefused(rh_ctl::error::RefusalReason::Halted)) => {}
        other => panic!("expected CommitRefused(Halted), got {:?}", other),
    }
    assert!(!permit2.is_committed());
}
