//! Tests for L4 receipt parser and polling state machine.

use rh_ctl::types::OutcomeResult;
use rh_engine::live_rpc::{LiveRpc, LiveRpcConfig};
use rh_engine::receipt_poll::*;
use serde_json::json;
use std::sync::atomic::AtomicBool;
use std::time::Duration;

const EXECUTOR: &str = "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D";
const WETH: &str = "0x0bd7d308f8e1639fab988df18a8011f41eacad73";
const POOL: &str = "0xc31e54c7a869b9fcbecc14363cf510d1c41fa443";

fn pad_address(addr: &str) -> String {
    let clean = addr.strip_prefix("0x").unwrap_or(addr);
    format!("0x{:0>64}", clean.to_ascii_lowercase())
}

fn word_hex(val: u128) -> String {
    format!("0x{}", word_body(val))
}

fn word_body(val: u128) -> String {
    format!("{:0>64x}", val)
}

#[test]
fn test_parse_receipt_revert_status_0() {
    let rcpt = json!({
        "transactionHash": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "status": "0x0",
        "gasUsed": "0x5208", // 21000
        "effectiveGasPrice": "0x3b9aca00", // 1 Gwei (1_000_000_000)
        "blockNumber": "0x1234",
        "logs": []
    });

    let parsed = ReceiptParser::parse_receipt(&rcpt, EXECUTOR).unwrap();
    assert_eq!(parsed.result, OutcomeResult::Revert);
    assert_eq!(parsed.gas_spent_wei, 21_000 * 1_000_000_000);
    assert_eq!(parsed.block, Some(0x1234));
    assert_eq!(parsed.receipt_status, Some(0));
    assert!(parsed.token_deltas.is_empty());
}

#[test]
fn test_parse_receipt_success_with_transfer_logs() {
    let rcpt = json!({
        "transactionHash": "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        "status": "0x1",
        "gasUsed": "0xc350", // 50000
        "effectiveGasPrice": "0x77359400", // 2 Gwei (2_000_000_000)
        "blockNumber": "0x2000",
        "logs": [
            // ArbExecuted log
            {
                "address": EXECUTOR,
                "topics": [
                    ARB_EXECUTED_TOPIC0,
                    pad_address(WETH),
                    pad_address(POOL)
                ],
                "data": format!(
                    "0x{}{}{}{}",
                    word_body(0),
                    word_body(1000),
                    word_body(50),
                    word_body(700)
                )
            },
            // Transfer 1: pool -> executor +1000
            {
                "address": WETH,
                "topics": [
                    ERC20_TRANSFER_TOPIC0,
                    pad_address(POOL),
                    pad_address(EXECUTOR)
                ],
                "data": word_hex(1000)
            },
            // Transfer 2: executor -> pool -300
            {
                "address": WETH,
                "topics": [
                    ERC20_TRANSFER_TOPIC0,
                    pad_address(EXECUTOR),
                    pad_address(POOL)
                ],
                "data": word_hex(300)
            }
        ]
    });

    let parsed = ReceiptParser::parse_receipt(&rcpt, EXECUTOR).unwrap();
    assert_eq!(parsed.result, OutcomeResult::Success);
    assert_eq!(parsed.gas_spent_wei, 50_000 * 2_000_000_000);
    assert_eq!(parsed.block, Some(0x2000));
    assert_eq!(parsed.receipt_status, Some(1));

    // Net delta for WETH: 1000 - 300 = +700
    assert_eq!(parsed.token_deltas.len(), 1);
    assert_eq!(parsed.token_deltas[0].token, WETH.to_ascii_lowercase());
    assert_eq!(parsed.token_deltas[0].holder, EXECUTOR.to_ascii_lowercase());
    assert_eq!(parsed.token_deltas[0].amount, "700");
}

#[test]
fn test_token_deltas_preserve_full_uint256_and_signed_decimal() {
    let rcpt = json!({
        "transactionHash": "0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee",
        "status": "0x1",
        "gasUsed": "0x1",
        "effectiveGasPrice": "0x1",
        "blockNumber": "0x2001",
        "logs": [
            {
                "address": WETH,
                "topics": [ERC20_TRANSFER_TOPIC0, pad_address(POOL), pad_address(EXECUTOR)],
                "data": format!("0x{}", "f".repeat(64))
            },
            {
                "address": WETH,
                "topics": [ERC20_TRANSFER_TOPIC0, pad_address(EXECUTOR), pad_address(POOL)],
                "data": word_hex(1)
            }
        ]
    });

    let parsed = ReceiptParser::parse_receipt(&rcpt, EXECUTOR).unwrap();
    assert_eq!(parsed.token_deltas.len(), 1);
    assert_eq!(
        parsed.token_deltas[0].amount,
        "115792089237316195423570985008687907853269984665640564039457584007913129639934"
    );
}

#[test]
fn test_parse_receipt_skipped_onchain() {
    let rcpt = json!({
        "transactionHash": "0xcccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc",
        "status": "0x1",
        "gasUsed": "0x7530", // 30000
        "effectiveGasPrice": "0x3b9aca00", // 1 Gwei
        "blockNumber": "0x3000",
        "logs": [
            {
                "address": EXECUTOR,
                "topics": [ARB_SKIPPED_TOPIC0],
                "data": format!("0x{}{}", word_body(1), word_body(100))
            }
        ]
    });

    let parsed = ReceiptParser::parse_receipt(&rcpt, EXECUTOR).unwrap();
    assert_eq!(parsed.result, OutcomeResult::SkippedOnchain);
    assert_eq!(parsed.gas_spent_wei, 30_000 * 1_000_000_000);
    assert_eq!(parsed.block, Some(0x3000));
    assert_eq!(parsed.receipt_status, Some(1));
    assert!(parsed.token_deltas.is_empty());
}

#[test]
fn test_parse_receipt_conflicting_skipped_and_executed_is_revert() {
    let rcpt = json!({
        "transactionHash": "0xdddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
        "status": "0x1",
        "gasUsed": "0x7530",
        "effectiveGasPrice": "0x3b9aca00",
        "blockNumber": "0x3000",
        "logs": [
            {
                "address": EXECUTOR,
                "topics": [ARB_SKIPPED_TOPIC0],
                "data": format!("0x{}{}", word_body(1), word_body(100))
            },
            {
                "address": EXECUTOR,
                "topics": [
                    ARB_EXECUTED_TOPIC0,
                    pad_address(WETH),
                    pad_address(POOL)
                ],
                "data": format!(
                    "0x{}{}{}{}",
                    word_body(0),
                    word_body(10),
                    word_body(1),
                    word_body(5)
                )
            }
        ]
    });

    let parsed = ReceiptParser::parse_receipt(&rcpt, EXECUTOR).unwrap();
    assert_eq!(parsed.result, OutcomeResult::Revert);
    assert!(parsed.token_deltas.is_empty());
}

#[test]
fn test_parse_receipt_rejects_missing_hash_and_unknown_status() {
    let missing_hash = json!({
        "status": "0x1",
        "gasUsed": "0x5208",
        "effectiveGasPrice": "0x1",
        "logs": []
    });
    assert!(ReceiptParser::parse_receipt(&missing_hash, EXECUTOR)
        .unwrap_err()
        .contains("transactionHash"));

    let invalid_status = json!({
        "transactionHash": "0xeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee",
        "status": "0x2",
        "gasUsed": "0x5208",
        "effectiveGasPrice": "0x1",
        "logs": []
    });
    assert!(ReceiptParser::parse_receipt(&invalid_status, EXECUTOR)
        .unwrap_err()
        .contains("status must be 0 or 1"));

    let malformed_event = json!({
        "transactionHash": "0xffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",
        "status": "0x1",
        "gasUsed": "0x5208",
        "effectiveGasPrice": "0x1",
        "logs": [{
            "address": EXECUTOR,
            "topics": [ARB_SKIPPED_TOPIC0],
            "data": "0x01"
        }]
    });
    assert!(ReceiptParser::parse_receipt(&malformed_event, EXECUTOR)
        .unwrap_err()
        .contains("exactly 64 bytes"));
}

#[test]
fn test_poll_receipt_timeout_returns_expired_unknown() {
    // Start loopback HTTP server that always returns null receipt
    let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();

    std::thread::spawn(move || {
        while let Ok((mut stream, _)) = listener.accept() {
            use std::io::{Read, Write};
            let mut buf = [0u8; 1024];
            let _ = stream.read(&mut buf);
            let body = r#"{"jsonrpc":"2.0","id":1,"result":null}"#;
            let resp = format!(
                "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{}",
                body.len(),
                body
            );
            let _ = stream.write_all(resp.as_bytes());
        }
    });

    let rpc_cfg = LiveRpcConfig {
        url: format!("http://127.0.0.1:{}", port),
        timeout: Duration::from_millis(50),
        allow_remote_rpc: false,
    };
    let mut rpc = LiveRpc::new(rpc_cfg.clone()).unwrap();

    let mut cfg = ReceiptPollConfig::new(rpc_cfg, EXECUTOR.to_string());
    cfg.poll_interval = Duration::from_millis(10);
    cfg.timeout = Duration::from_millis(50); // fast timeout for test

    let stop = AtomicBool::new(false);
    let outcome = poll_receipt_loop(
        &mut rpc,
        "0xabcdef123456",
        100,
        999_999_999,
        &cfg,
        &stop,
    );

    assert_eq!(outcome.result, OutcomeResult::ExpiredUnknown);
    assert_eq!(outcome.gas_spent_wei, 999_999_999); // charged at worst case!
    assert_eq!(outcome.receipt_status, None);
    assert_eq!(outcome.block, None);
    assert!(outcome.token_deltas.is_empty());
}

#[test]
fn test_poll_receipt_transient_rpc_error_then_success() {
    // Start loopback HTTP server that returns error first 2 times, then valid receipt
    let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();

    std::thread::spawn(move || {
        let mut count = 0;
        while let Ok((mut stream, _)) = listener.accept() {
            use std::io::{Read, Write};
            let mut buf = [0u8; 1024];
            let _ = stream.read(&mut buf);
            count += 1;
            if count <= 2 {
                let body = r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"transient Nitro busy"}}"#;
                let resp = format!(
                    "HTTP/1.1 500 Internal Server Error\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{}",
                    body.len(),
                    body
                );
                let _ = stream.write_all(resp.as_bytes());
            } else {
                let receipt_json = json!({
                    "transactionHash": "0x1234567890",
                    "status": "0x1",
                    "gasUsed": "0x5208",
                    "effectiveGasPrice": "0x3b9aca00",
                    "blockNumber": "0x5555",
                    "logs": []
                });
                let body = json!({
                    "jsonrpc": "2.0",
                    "id": 1,
                    "result": receipt_json
                })
                .to_string();
                let resp = format!(
                    "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{}",
                    body.len(),
                    body
                );
                let _ = stream.write_all(resp.as_bytes());
            }
        }
    });

    let rpc_cfg = LiveRpcConfig {
        url: format!("http://127.0.0.1:{}", port),
        timeout: Duration::from_millis(50),
        allow_remote_rpc: false,
    };
    let mut rpc = LiveRpc::new(rpc_cfg.clone()).unwrap();

    let mut cfg = ReceiptPollConfig::new(rpc_cfg, EXECUTOR.to_string());
    cfg.poll_interval = Duration::from_millis(10);
    cfg.timeout = Duration::from_secs(2);

    let stop = AtomicBool::new(false);
    let outcome = poll_receipt_loop(
        &mut rpc,
        "0x1234567890",
        100,
        500_000,
        &cfg,
        &stop,
    );

    assert_eq!(outcome.result, OutcomeResult::Success);
    assert_eq!(outcome.gas_spent_wei, 21_000 * 1_000_000_000);
    assert_eq!(outcome.receipt_status, Some(1));
    assert_eq!(outcome.block, Some(0x5555));
}

#[test]
fn test_poll_receipt_hash_mismatch_uses_worst_case_expired_unknown() {
    let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();

    std::thread::spawn(move || {
        while let Ok((mut stream, _)) = listener.accept() {
            use std::io::{Read, Write};
            let mut buf = [0u8; 2048];
            let n = stream.read(&mut buf).unwrap_or(0);
            let req = String::from_utf8_lossy(&buf[..n]);
            let result = if req.contains("eth_getTransactionReceipt") {
                json!({
                    "transactionHash": "0xffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",
                    "status": "0x1",
                    "gasUsed": "0x5208",
                    "effectiveGasPrice": "0x1",
                    "blockNumber": "0x64",
                    "logs": []
                })
            } else {
                json!("0x64")
            };
            let body = json!({ "jsonrpc": "2.0", "id": 1, "result": result }).to_string();
            let resp = format!(
                "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
                body.len(), body
            );
            let _ = stream.write_all(resp.as_bytes());
        }
    });

    let rpc_cfg = LiveRpcConfig {
        url: format!("http://127.0.0.1:{}", port),
        timeout: Duration::from_millis(30),
        allow_remote_rpc: false,
    };
    let mut rpc = LiveRpc::new(rpc_cfg.clone()).unwrap();
    let mut cfg = ReceiptPollConfig::new(rpc_cfg, EXECUTOR.to_string());
    cfg.poll_interval = Duration::from_millis(5);
    cfg.timeout = Duration::from_millis(60);

    let stop = AtomicBool::new(false);
    let outcome = poll_receipt_loop(&mut rpc, "0x1234567890", 100, 777_777, &cfg, &stop);
    assert_eq!(outcome.result, OutcomeResult::ExpiredUnknown);
    assert_eq!(outcome.gas_spent_wei, 777_777);
    assert_eq!(outcome.receipt_status, None);
}
