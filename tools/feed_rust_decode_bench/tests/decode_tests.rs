use alloy_primitives::Address;
use base64::engine::general_purpose::STANDARD;
use base64::Engine;
use feed_rust_decode_bench::*;
use std::collections::HashMap;
use std::fs::File;
use std::io::BufReader;

fn decode_hex(s: &str) -> Vec<u8> {
    let clean = s.strip_prefix("0x").unwrap_or(s);
    (0..clean.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&clean[i..i + 2], 16).unwrap())
        .collect()
}

#[test]
fn test_decode_causal_180_signed_transactions() {
    let path = "data/causal_180_signed.json";
    let file = File::open(path).expect("causal_180_signed.json must exist");
    let reader = BufReader::new(file);
    let map: HashMap<String, Vec<String>> = serde_json::from_reader(reader).unwrap();

    let mut verified_count = 0;
    for (blk_str, hex_list) in &map {
        for hex_str in hex_list {
            let raw_bytes = decode_hex(hex_str);
            let res = decode_and_recover_single_tx(&raw_bytes);
            assert!(
                res.is_ok(),
                "Failed to decode tx in block {}: {:?}",
                blk_str,
                res.err()
            );
            let tx = res.unwrap();
            assert_ne!(tx.caller, Address::ZERO, "Caller must not be address(0)");
            verified_count += 1;
        }
    }

    assert_eq!(verified_count, 180, "Must verify exactly 180 causal signed transactions");
}

#[test]
fn test_rejection_of_internal_0x6a() {
    // 0x6a prefixed deposit payload
    let mock_deposit = vec![0x6a, 0x01, 0x02, 0x03];
    let res = decode_and_recover_single_tx(&mock_deposit);
    assert_eq!(res.unwrap_err(), DecodeError::InternalDeposit0x6a);
}

#[test]
fn test_rejection_of_trailing_bytes() {
    // Take a valid 180-signed tx and append trailing bytes
    let path = "data/causal_180_signed.json";
    let file = File::open(path).unwrap();
    let map: HashMap<String, Vec<String>> = serde_json::from_reader(BufReader::new(file)).unwrap();
    let sample_hex = &map.values().next().unwrap()[0];
    let clean = sample_hex.strip_prefix("0x").unwrap_or(sample_hex);
    let mut raw_bytes: Vec<u8> = (0..clean.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&clean[i..i + 2], 16).unwrap())
        .collect();

    // Append 3 trailing bytes
    raw_bytes.extend_from_slice(&[0xde, 0xad, 0xbe]);

    let res = decode_and_recover_single_tx(&raw_bytes);
    match res {
        Err(DecodeError::TrailingBytes { remaining_len }) => {
            assert_eq!(remaining_len, 3);
        }
        other => panic!("Expected TrailingBytes error, got {:?}", other),
    }
}

#[test]
fn test_rejection_of_batch_length_overflow() {
    // kind = 3, declared length = 100, but only 4 bytes follow
    let mut bad_batch = vec![3u8];
    bad_batch.extend_from_slice(&100u64.to_be_bytes()); // length = 100
    bad_batch.extend_from_slice(&[1, 2, 3, 4]); // only 4 bytes

    let mut out_signed = Vec::new();
    let mut internal_0x6a = 0;
    let mut unsupported = 0;

    let res = extract_l2_slices(
        &bad_batch,
        0,
        &mut out_signed,
        &mut internal_0x6a,
        &mut unsupported,
    );
    match res {
        Err(DecodeError::BatchLengthOverflow { declared, available }) => {
            assert_eq!(declared, 100);
            assert_eq!(available, 4);
        }
        other => panic!("Expected BatchLengthOverflow, got {:?}", other),
    }
}

#[test]
fn test_rejection_of_invalid_header_kind() {
    // header kind = 6 (EndOfBlock), not 3
    let fake_json = serde_json::json!({
        "messages": [
            {
                "sequenceNumber": 12345,
                "message": {
                    "message": {
                        "header": { "kind": 6 },
                        "l2Msg": STANDARD.encode(&[4, 0x80])
                    }
                }
            }
        ]
    });

    let res = decode_raw_feed_frame(&fake_json.to_string());
    assert_eq!(res.unwrap_err(), DecodeError::InvalidHeaderKind(6));
}

#[test]
fn test_rejection_of_invalid_base64() {
    let fake_json = serde_json::json!({
        "messages": [
            {
                "sequenceNumber": 12345,
                "message": {
                    "message": {
                        "header": { "kind": 3 },
                        "l2Msg": "!!!not_valid_base64!!!"
                    }
                }
            }
        ]
    });

    let res = decode_raw_feed_frame(&fake_json.to_string());
    match res {
        Err(DecodeError::Base64Error(_)) => {}
        other => panic!("Expected Base64Error, got {:?}", other),
    }
}
