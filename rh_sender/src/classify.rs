//! Response and receipt classification logic matching live_submitter and ArbExecutorV2.

use crate::types::{KeepAliveClassification, ReceiptOutcome, ResponseClassification};
use serde_json::Value;

/// Topic0 for event ArbSkipped(uint8 guardIndex, uint256 observed) from ArbExecutorV2.
/// keccak256("ArbSkipped(uint8,uint256)") = 0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad
pub const ARB_SKIPPED_TOPIC0: &str =
    "0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad";

/// Codes for conditional rejection from Robinhood / Arbitrum sequencer.
const COND_REJECT_CODES: [i64; 2] = [-32000, -32003];

fn is_nonce_too_low(lower: &str) -> bool {
    lower.contains("nonce too low")
        || lower.contains("nonce too high")
        || lower.contains("transaction nonce too high")
        || lower.contains("nonce has reached maximum")
        || lower.contains("nonce max")
}

fn is_already_known(lower: &str) -> bool {
    lower.contains("already known")
        || lower.contains("replacement transaction")
        || lower.contains("replacement transaction underpriced")
        || lower.contains("known transaction")
        || lower.contains("transaction already in pool")
}

fn is_insufficient_funds(lower: &str) -> bool {
    lower.contains("insufficient funds")
        || lower.contains("exceeds balance")
        || lower.contains("not enough balance")
        || lower.contains("gas required exceeds allowance")
        || lower.contains("insufficient balance")
}

fn is_conditional_exclude(lower: &str) -> bool {
    lower.contains("insufficient")
        || lower.contains("underpriced")
        || lower.contains("rate")
        || lower.contains("limit")
        || lower.contains("gas")
        || lower.contains("fee")
        || lower.contains("balance")
        || lower.contains("nonce")
        || lower.contains("compliance")
        || lower.contains("sanction")
}

fn is_conditional_phrase(lower: &str) -> bool {
    lower.contains("condition not met")
        || lower.contains("conditions not met")
        || lower.contains("condition not satisfied")
        || lower.contains("conditions not satisfied")
        || lower.contains("condition check failed")
        || lower.contains("options check failed")
        || lower.contains("block number out of range")
        || lower.contains("block number is out of range")
}

/// Classifies an HTTP/JSON-RPC sequencer response.
pub fn classify_response(
    http_status: u16,
    body: &str,
    expected_tx_hash: &str,
) -> ResponseClassification {
    if http_status != 200 {
        return ResponseClassification::Garbage {
            reason: format!("unexpected HTTP status {http_status}"),
        };
    }

    let parsed: Value = match serde_json::from_str(body) {
        Ok(v) => v,
        Err(e) => {
            return ResponseClassification::Garbage {
                reason: format!("invalid JSON body: {e}"),
            };
        }
    };

    if let Some(err) = parsed.get("error") {
        let code = err.get("code").and_then(|c| c.as_i64()).unwrap_or(-1);
        let msg = err
            .get("message")
            .and_then(|m| m.as_str())
            .unwrap_or("")
            .to_string();
        let lower = msg.to_ascii_lowercase();

        // 1. Check free conditional rejection first
        if COND_REJECT_CODES.contains(&code)
            && !is_conditional_exclude(&lower)
            && is_conditional_phrase(&lower)
        {
            return ResponseClassification::ConditionalRejected { code, message: msg };
        }

        // 2. Check nonce conflicts
        if is_nonce_too_low(&lower) {
            return ResponseClassification::NonceTooLow { message: msg };
        }
        if is_already_known(&lower) {
            return ResponseClassification::AlreadyKnown { message: msg };
        }

        // 3. Check balance / fee exhaustion
        if is_insufficient_funds(&lower) {
            return ResponseClassification::InsufficientFunds { message: msg };
        }

        // 4. Other unexpected RPC errors
        return ResponseClassification::UnexpectedRpcError { code, message: msg };
    }

    if let Some(result) = parsed.get("result") {
        if let Some(res_str) = result.as_str() {
            if res_str.eq_ignore_ascii_case(expected_tx_hash) {
                return ResponseClassification::Ok {
                    tx_hash: res_str.to_string(),
                };
            } else {
                return ResponseClassification::Garbage {
                    reason: format!("tx hash mismatch: expected {expected_tx_hash}, got {res_str}"),
                };
            }
        } else {
            return ResponseClassification::Garbage {
                reason: "result is not a string".to_string(),
            };
        }
    }

    ResponseClassification::Garbage {
        reason: "missing both result and error in JSON-RPC payload".to_string(),
    }
}

/// Classifies a canned or polled transaction receipt from local node.
pub fn classify_receipt(receipt: &Value) -> Result<ReceiptOutcome, String> {
    let tx_hash = receipt
        .get("transactionHash")
        .and_then(|h| h.as_str())
        .ok_or_else(|| "missing transactionHash in receipt".to_string())?
        .to_string();

    let block_number = receipt
        .get("blockNumber")
        .and_then(|b| {
            if let Some(s) = b.as_str() {
                u64::from_str_radix(s.trim_start_matches("0x"), 16).ok()
            } else {
                b.as_u64()
            }
        })
        .unwrap_or(0);

    let gas_used = receipt
        .get("gasUsed")
        .and_then(|g| {
            if let Some(s) = g.as_str() {
                u64::from_str_radix(s.trim_start_matches("0x"), 16).ok()
            } else {
                g.as_u64()
            }
        })
        .unwrap_or(0);

    let status_raw = receipt
        .get("status")
        .ok_or_else(|| "missing status in receipt".to_string())?;

    let is_success = if let Some(s) = status_raw.as_str() {
        s == "0x1" || s == "1"
    } else if let Some(n) = status_raw.as_u64() {
        n == 1
    } else {
        return Err("unknown status format".to_string());
    };

    if !is_success {
        let revert_reason = receipt
            .get("revertReason")
            .and_then(|r| r.as_str())
            .map(|s| s.to_string());
        return Ok(ReceiptOutcome::Revert {
            tx_hash,
            block_number,
            gas_used,
            reason: revert_reason,
        });
    }

    // Status is 1, inspect logs for ArbSkipped topic
    if let Some(logs) = receipt.get("logs").and_then(|l| l.as_array()) {
        for log in logs {
            let topic0 = log
                .get("topics")
                .and_then(|t| t.as_array())
                .and_then(|t| t.first())
                .and_then(|t| t.as_str());

            let is_arb_skipped = topic0
                .map(|t| t.eq_ignore_ascii_case(ARB_SKIPPED_TOPIC0))
                .unwrap_or(false);

            if is_arb_skipped {
                // Extract guardIndex and observed if data present
                let (guard_index, observed) =
                    if let Some(data) = log.get("data").and_then(|d| d.as_str()) {
                        let clean = data.trim_start_matches("0x");
                        if clean.len() >= 128 {
                            let g_idx = u8::from_str_radix(&clean[62..64], 16).ok();
                            let obs = format!("0x{}", &clean[64..128]);
                            (g_idx, Some(obs))
                        } else {
                            (None, None)
                        }
                    } else {
                        (None, None)
                    };

                return Ok(ReceiptOutcome::SkippedOnchain {
                    tx_hash,
                    block_number,
                    guard_index,
                    observed,
                });
            }
        }
    }

    Ok(ReceiptOutcome::Success {
        tx_hash,
        block_number,
        gas_used,
    })
}

/// Expected Robinhood Chain chainId in hex format.
pub const EXPECTED_CHAIN_ID_HEX: &str = "0x1237";
/// Expected Robinhood Chain chainId in decimal format (4663).
pub const EXPECTED_CHAIN_ID_NUM: u64 = 4663;

/// Classifies a keep-alive JSON-RPC response from the sequencer.
///
/// Categorizes responses into:
/// - `KeepAliveClassification::Ok(result)`: HTTP 200 with matching Robinhood chain ID (0x1237 / 4663)
/// - `KeepAliveClassification::MethodNotFound`: HTTP 200 with JSON-RPC error code -32601
/// - `KeepAliveClassification::OtherJsonRpcError(code)`: HTTP 200 with other JSON-RPC error codes
/// - `KeepAliveClassification::HttpError(status)`: HTTP status code != 200
/// - `KeepAliveClassification::Garbage`: malformed JSON, missing required fields, or chainId mismatch
pub fn classify_keep_alive_response(http_status: u16, body: &str) -> KeepAliveClassification {
    if http_status != 200 {
        return KeepAliveClassification::HttpError(http_status);
    }
    let parsed: Value = match serde_json::from_str(body) {
        Ok(v) => v,
        Err(_) => return KeepAliveClassification::Garbage,
    };
    let map = match parsed.as_object() {
        Some(m) => m,
        None => return KeepAliveClassification::Garbage,
    };

    if let Some(err_val) = map.get("error")
        && !err_val.is_null()
    {
        if let Some(err_obj) = err_val.as_object()
            && let Some(code_val) = err_obj.get("code").and_then(|c| c.as_i64())
        {
            return match code_val {
                -32601 => KeepAliveClassification::MethodNotFound,
                other => KeepAliveClassification::OtherJsonRpcError(other),
            };
        }
        return KeepAliveClassification::Garbage;
    }

    if let Some(res_val) = map.get("result") {
        let chain_id_valid = match res_val {
            Value::String(s) => {
                let clean = s.trim();
                clean.eq_ignore_ascii_case(EXPECTED_CHAIN_ID_HEX)
                    || clean.eq_ignore_ascii_case("1237")
            }
            Value::Number(num) => {
                num.as_u64() == Some(EXPECTED_CHAIN_ID_NUM) || num.as_u64() == Some(0x1237)
            }
            _ => false,
        };

        if chain_id_valid {
            let res_str = match res_val {
                Value::String(s) => s.clone(),
                other => other.to_string(),
            };
            return KeepAliveClassification::Ok(res_str);
        } else {
            // A result was returned, but did not match expected chainId 0x1237
            return KeepAliveClassification::Garbage;
        }
    }

    KeepAliveClassification::Garbage
}

/// Classifies an eth_chainId response from the sequencer (legacy helper).
/// Returns true if HTTP status is 200 and result is 0x1237 == 4663; false otherwise.
pub fn classify_chain_id_response(http_status: u16, body: &str) -> bool {
    matches!(
        classify_keep_alive_response(http_status, body),
        KeepAliveClassification::Ok(_)
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn test_classify_response_ok() {
        let body = r#"{"jsonrpc":"2.0","id":1,"result":"0x1234567890abcdef"}"#;
        let res = classify_response(200, body, "0x1234567890abcdef");
        assert_eq!(
            res,
            ResponseClassification::Ok {
                tx_hash: "0x1234567890abcdef".to_string()
            }
        );
        assert!(!res.should_halt());
    }

    #[test]
    fn test_classify_response_conditional_rejected() {
        let body = r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"execution conditions not satisfied"}}"#;
        let res = classify_response(200, body, "0x1234");
        assert!(matches!(
            res,
            ResponseClassification::ConditionalRejected { .. }
        ));
        assert!(!res.should_halt());
    }

    #[test]
    fn test_classify_response_nonce_too_low() {
        let body = r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"nonce too low"}}"#;
        let res = classify_response(200, body, "0x1234");
        assert!(matches!(res, ResponseClassification::NonceTooLow { .. }));
        assert!(res.should_halt());
    }

    #[test]
    fn test_classify_response_already_known() {
        let body = r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"already known"}}"#;
        let res = classify_response(200, body, "0x1234");
        assert!(matches!(res, ResponseClassification::AlreadyKnown { .. }));
        assert!(res.should_halt());
    }

    #[test]
    fn test_classify_response_insufficient_funds() {
        let body = r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"insufficient funds for gas * price + value"}}"#;
        let res = classify_response(200, body, "0x1234");
        assert!(matches!(
            res,
            ResponseClassification::InsufficientFunds { .. }
        ));
        assert!(res.should_halt());
    }

    #[test]
    fn test_classify_response_garbage_http_error() {
        let res = classify_response(502, "Bad Gateway", "0x1234");
        assert!(matches!(res, ResponseClassification::Garbage { .. }));
        assert!(res.should_halt());
    }

    #[test]
    fn test_classify_response_garbage_hash_mismatch() {
        let body = r#"{"jsonrpc":"2.0","id":1,"result":"0xdeadbeef"}"#;
        let res = classify_response(200, body, "0x1234");
        assert!(matches!(res, ResponseClassification::Garbage { .. }));
        assert!(res.should_halt());
    }

    #[test]
    fn test_classify_receipt_success() {
        let rcpt = json!({
            "transactionHash": "0xabc",
            "blockNumber": "0x10",
            "gasUsed": "0x5208",
            "status": "0x1",
            "logs": []
        });
        let outcome = classify_receipt(&rcpt).unwrap();
        assert_eq!(
            outcome,
            ReceiptOutcome::Success {
                tx_hash: "0xabc".to_string(),
                block_number: 16,
                gas_used: 21000,
            }
        );
    }

    #[test]
    fn test_classify_receipt_revert() {
        let rcpt = json!({
            "transactionHash": "0xabc",
            "blockNumber": "0x10",
            "gasUsed": "0x5208",
            "status": "0x0",
            "revertReason": "EXEC_FAIL"
        });
        let outcome = classify_receipt(&rcpt).unwrap();
        assert_eq!(
            outcome,
            ReceiptOutcome::Revert {
                tx_hash: "0xabc".to_string(),
                block_number: 16,
                gas_used: 21000,
                reason: Some("EXEC_FAIL".to_string()),
            }
        );
    }

    #[test]
    fn test_classify_receipt_arb_skipped() {
        let data = format!(
            "{:0>64x}{:0>64x}",
            1u64,                              // guardIndex 1
            79228162514264337593543950336u128  // observed
        );
        let rcpt = json!({
            "transactionHash": "0xabc",
            "blockNumber": "0x10",
            "gasUsed": "0x3000",
            "status": "0x1",
            "logs": [{
                "topics": [ARB_SKIPPED_TOPIC0],
                "data": format!("0x{data}")
            }]
        });
        let outcome = classify_receipt(&rcpt).unwrap();
        assert!(matches!(
            outcome,
            ReceiptOutcome::SkippedOnchain {
                guard_index: Some(1),
                ..
            }
        ));
    }

    #[test]
    fn test_classify_chain_id_response() {
        // Expected cases (0x1237 == 4663)
        assert!(classify_chain_id_response(
            200,
            r#"{"jsonrpc":"2.0","id":0,"result":"0x1237"}"#
        ));
        assert!(classify_chain_id_response(
            200,
            r#"{"jsonrpc":"2.0","id":0,"result":"0X1237"}"#
        ));
        assert!(classify_chain_id_response(
            200,
            r#"{"jsonrpc":"2.0","id":0,"result":4663}"#
        ));
        assert!(classify_chain_id_response(
            200,
            r#"{"jsonrpc":"2.0","id":1,"result":"1237"}"#
        ));

        // Unexpected cases
        assert!(!classify_chain_id_response(
            500,
            r#"{"jsonrpc":"2.0","id":0,"result":"0x1237"}"#
        ));
        assert!(!classify_chain_id_response(
            200,
            r#"{"jsonrpc":"2.0","id":0,"result":"0x1"}"#
        ));
        assert!(!classify_chain_id_response(
            200,
            r#"{"jsonrpc":"2.0","id":0,"error":{"code":-32000,"message":"err"}}"#
        ));
        assert!(!classify_chain_id_response(200, "not json"));
    }

    #[test]
    fn test_classify_keep_alive_response() {
        // 1. Ok(result) with valid chainId (0x1237 == 4663)
        let res_ok_hex =
            classify_keep_alive_response(200, r#"{"jsonrpc":"2.0","id":0,"result":"0x1237"}"#);
        assert_eq!(
            res_ok_hex,
            KeepAliveClassification::Ok("0x1237".to_string())
        );
        assert!(res_ok_hex.is_success());

        let res_ok_num =
            classify_keep_alive_response(200, r#"{"jsonrpc":"2.0","id":0,"result":4663}"#);
        assert_eq!(res_ok_num, KeepAliveClassification::Ok("4663".to_string()));
        assert!(res_ok_num.is_success());

        // 2. MethodNotFound (-32601) - matches real sequencer response shape
        let res_mnf = classify_keep_alive_response(
            200,
            r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32601,"message":"the method eth_chainId does not exist/is not available"}}"#,
        );
        assert_eq!(res_mnf, KeepAliveClassification::MethodNotFound);
        assert!(res_mnf.is_success());

        // 3. OtherJsonRpcError(code)
        let res_other_rpc = classify_keep_alive_response(
            200,
            r#"{"jsonrpc":"2.0","id":0,"error":{"code":-32000,"message":"internal error"}}"#,
        );
        assert_eq!(
            res_other_rpc,
            KeepAliveClassification::OtherJsonRpcError(-32000)
        );
        assert!(!res_other_rpc.is_success());

        // 4. HttpError(status)
        let res_http_500 = classify_keep_alive_response(500, "Internal Server Error");
        assert_eq!(res_http_500, KeepAliveClassification::HttpError(500));
        assert!(!res_http_500.is_success());

        let res_http_404 = classify_keep_alive_response(404, "Not Found");
        assert_eq!(res_http_404, KeepAliveClassification::HttpError(404));
        assert!(!res_http_404.is_success());

        // 5. Garbage: malformed JSON, missing fields, or chainId mismatch
        let res_garbage_json = classify_keep_alive_response(200, "not json");
        assert_eq!(res_garbage_json, KeepAliveClassification::Garbage);
        assert!(!res_garbage_json.is_success());

        let res_garbage_empty = classify_keep_alive_response(200, "{}");
        assert_eq!(res_garbage_empty, KeepAliveClassification::Garbage);
        assert!(!res_garbage_empty.is_success());

        let res_garbage_err_no_code =
            classify_keep_alive_response(200, r#"{"jsonrpc":"2.0","id":0,"error":"no code"}"#);
        assert_eq!(res_garbage_err_no_code, KeepAliveClassification::Garbage);
        assert!(!res_garbage_err_no_code.is_success());

        // Chain ID mismatch (e.g. 0x1) must be classified as Garbage
        let res_chain_mismatch =
            classify_keep_alive_response(200, r#"{"jsonrpc":"2.0","id":0,"result":"0x1"}"#);
        assert_eq!(res_chain_mismatch, KeepAliveClassification::Garbage);
        assert!(!res_chain_mismatch.is_success());
    }

    #[test]
    fn test_rule_nonce_too_low() {
        let body = r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"nonce too low"}}"#;
        let c = classify_response(200, body, "0xabc");
        assert!(matches!(c, ResponseClassification::NonceTooLow { .. }));
        assert!(c.should_halt(), "nonce too low must halt");
    }

    #[test]
    fn test_rule_nonce_too_high() {
        let body = r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"nonce too high"}}"#;
        let c = classify_response(200, body, "0xabc");
        assert!(matches!(c, ResponseClassification::NonceTooLow { .. }));
        assert!(c.should_halt(), "nonce too high must halt");
    }

    #[test]
    fn test_rule_nonce_has_reached_maximum() {
        let body = r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"nonce has reached maximum"}}"#;
        let c = classify_response(200, body, "0xabc");
        assert!(matches!(c, ResponseClassification::NonceTooLow { .. }));
        assert!(c.should_halt(), "nonce max must halt");
    }

    #[test]
    fn test_rule_already_known() {
        let body = r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"already known"}}"#;
        let c = classify_response(200, body, "0xabc");
        assert!(matches!(c, ResponseClassification::AlreadyKnown { .. }));
        assert!(c.should_halt(), "already known must halt");
    }

    #[test]
    fn test_rule_replacement_transaction_underpriced() {
        let body = r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"replacement transaction underpriced"}}"#;
        let c = classify_response(200, body, "0xabc");
        assert!(matches!(c, ResponseClassification::AlreadyKnown { .. }));
        assert!(
            c.should_halt(),
            "replacement transaction underpriced must halt"
        );
    }

    #[test]
    fn test_rule_known_transaction() {
        let body =
            r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"known transaction"}}"#;
        let c = classify_response(200, body, "0xabc");
        assert!(matches!(c, ResponseClassification::AlreadyKnown { .. }));
        assert!(c.should_halt(), "known transaction must halt");
    }

    #[test]
    fn test_rule_transaction_already_in_pool() {
        let body = r#"{"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"transaction already in pool"}}"#;
        let c = classify_response(200, body, "0xabc");
        assert!(matches!(c, ResponseClassification::AlreadyKnown { .. }));
        assert!(c.should_halt(), "transaction already in pool must halt");
    }
}
