//! Response and receipt classification logic matching live_submitter and ArbExecutorV2.

use crate::types::{ReceiptOutcome, ResponseClassification};
use serde_json::Value;

/// Topic0 for event ArbSkipped(uint8 guardIndex, uint256 observed) from ArbExecutorV2.
/// keccak256("ArbSkipped(uint8,uint256)") = 0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad
pub const ARB_SKIPPED_TOPIC0: &str =
    "0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad";

/// Codes for conditional rejection from Robinhood / Arbitrum sequencer.
const COND_REJECT_CODES: [i64; 2] = [-32000, -32003];

fn is_nonce_too_low(lower: &str) -> bool {
    lower.contains("nonce too low") || lower.contains("nonce too high")
}

fn is_already_known(lower: &str) -> bool {
    lower.contains("already known")
        || lower.contains("replacement transaction")
        || lower.contains("known transaction")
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
                    reason: format!(
                        "tx hash mismatch: expected {expected_tx_hash}, got {res_str}"
                    ),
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
                let (guard_index, observed) = if let Some(data) =
                    log.get("data").and_then(|d| d.as_str())
                {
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

/// Classifies an eth_chainId response from the sequencer.
/// Returns true if HTTP status is 200 and result is 0x1237 == 4663; false otherwise.
pub fn classify_chain_id_response(http_status: u16, body: &str) -> bool {
    if http_status != 200 {
        return false;
    }
    let parsed: Value = match serde_json::from_str(body) {
        Ok(v) => v,
        Err(_) => return false,
    };
    if let Some(res) = parsed.get("result") {
        if let Some(s) = res.as_str() {
            let clean = s.trim();
            return clean.eq_ignore_ascii_case(EXPECTED_CHAIN_ID_HEX)
                || clean.eq_ignore_ascii_case("1237");
        }
        if let Some(num) = res.as_u64() {
            return num == EXPECTED_CHAIN_ID_NUM || num == 0x1237;
        }
    }
    false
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
        assert!(matches!(res, ResponseClassification::ConditionalRejected { .. }));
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
        assert!(matches!(res, ResponseClassification::InsufficientFunds { .. }));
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
            1u64, // guardIndex 1
            79228162514264337593543950336u128 // observed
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
}
