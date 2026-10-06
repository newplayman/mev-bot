//! L4 receipt parser and polling state machine for live hotpath transactions.
//!
//! Conforms strictly to:
//! - CTL_INTERFACE_DRAFT_CN.md §2 (order_outcome schema v0.3)
//! - tools/live/receipt_ledger.py (settle_from_receipt & normalize_receipt)
//! - tools/live/hotpath_bridge.py (compute_receipt_token_deltas)

use crate::live_rpc::{LiveRpc, LiveRpcConfig};
use num_bigint::{BigInt, BigUint, Sign};
use rh_ctl::types::{OutcomeResult, TokenDelta};
use rh_replay::rpc::RpcClient;
use serde_json::Value;
use std::collections::BTreeMap;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

/// Keccak-256 topic0 signatures matching Python definitions
pub const ARB_EXECUTED_TOPIC0: &str =
    "0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1";
pub const ARB_SKIPPED_TOPIC0: &str =
    "0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad";
pub const ERC20_TRANSFER_TOPIC0: &str =
    "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef";

#[derive(Debug, Clone)]
pub struct ParsedReceiptOutcome {
    pub result: OutcomeResult,
    pub gas_spent_wei: u128,
    pub block: Option<u64>,
    pub receipt_status: Option<u64>,
    pub token_deltas: Vec<TokenDelta>,
}

#[derive(Debug, Clone)]
pub struct ReceiptPollConfig {
    pub rpc_cfg: LiveRpcConfig,
    pub executor_address: String,
    pub poll_interval: Duration,
    pub timeout: Duration,
    pub max_block_margin: u64,
}

impl ReceiptPollConfig {
    pub fn new(rpc_cfg: LiveRpcConfig, executor_address: String) -> Self {
        Self {
            rpc_cfg,
            executor_address,
            poll_interval: Duration::from_millis(200),
            timeout: Duration::from_secs(30),
            max_block_margin: 15,
        }
    }
}

pub struct ReceiptParser;

impl ReceiptParser {
    fn parse_hex_or_dec_u128(val: &Value) -> Option<u128> {
        if let Some(n) = val.as_u64() {
            return Some(n as u128);
        }
        if let Some(s) = val.as_str() {
            let clean = s.trim();
            if let Some(hex) = clean.strip_prefix("0x").or_else(|| clean.strip_prefix("0X")) {
                u128::from_str_radix(hex, 16).ok()
            } else {
                clean.parse::<u128>().ok()
            }
        } else {
            None
        }
    }

    fn parse_hex_or_dec_u64(val: &Value) -> Option<u64> {
        Self::parse_hex_or_dec_u128(val).and_then(|v| u64::try_from(v).ok())
    }

    fn parse_hex_or_dec_biguint(val: &Value) -> Option<BigUint> {
        if let Some(n) = val.as_u64() {
            return Some(BigUint::from(n));
        }
        let s = val.as_str()?.trim();
        let (digits, radix) =
            if let Some(hex) = s.strip_prefix("0x").or_else(|| s.strip_prefix("0X")) {
                (hex, 16)
            } else {
                (s, 10)
            };
        BigUint::parse_bytes(digits.as_bytes(), radix)
    }

    fn validate_event_data(log: &Value, bytes: usize) -> Result<&str, String> {
        let data = log
            .get("data")
            .and_then(Value::as_str)
            .ok_or_else(|| "event log is missing hex data".to_string())?;
        let clean = data.strip_prefix("0x").unwrap_or(data);
        if clean.len() != bytes.saturating_mul(2)
            || !clean.bytes().all(|b| b.is_ascii_hexdigit())
        {
            return Err(format!(
                "event log data must be exactly {} bytes of hex",
                bytes
            ));
        }
        Ok(clean)
    }

    /// Parses address from topic string (rightmost 20 bytes).
    fn topic_to_address(topic: &str) -> String {
        let clean = topic.trim().strip_prefix("0x").unwrap_or(topic.trim());
        if clean.len() >= 40 {
            format!("0x{}", &clean[clean.len() - 40..].to_ascii_lowercase())
        } else {
            format!("0x{:0>40}", clean.to_ascii_lowercase())
        }
    }

    /// Decodes ERC20 Transfer logs to compute net token deltas for `executor_address`.
    /// Matches `compute_receipt_token_deltas` in tools/live/hotpath_bridge.py:122-170 verbatim.
    pub fn compute_token_deltas(logs: &[Value], executor_address: &str) -> Vec<TokenDelta> {
        let exec_lower = executor_address.trim().to_ascii_lowercase();
        let mut deltas: BTreeMap<String, BigInt> = BTreeMap::new();
        let mut has_transfers = false;

        for lg in logs {
            let topics = match lg.get("topics").and_then(|t| t.as_array()) {
                Some(arr) if arr.len() >= 3 => arr,
                _ => continue,
            };

            let topic0 = topics[0].as_str().unwrap_or("").to_ascii_lowercase();
            if topic0 != ERC20_TRANSFER_TOPIC0 {
                continue;
            }

            let token = lg
                .get("address")
                .and_then(|a| a.as_str())
                .unwrap_or("")
                .trim()
                .to_ascii_lowercase();
            if token.is_empty() {
                continue;
            }

            let from_acc = Self::topic_to_address(topics[1].as_str().unwrap_or(""));
            let to_acc = Self::topic_to_address(topics[2].as_str().unwrap_or(""));

            let val = lg
                .get("data")
                .and_then(Self::parse_hex_or_dec_biguint)
                .map(|v| BigInt::from_biguint(Sign::Plus, v))
                .unwrap_or_default();

            if to_acc == exec_lower {
                *deltas.entry(token.clone()).or_default() += &val;
                has_transfers = true;
            }
            if from_acc == exec_lower {
                *deltas.entry(token.clone()).or_default() -= &val;
                has_transfers = true;
            }
        }

        // If no Transfer logs were emitted, fallback to ArbExecuted realizedProfit as done in Python
        if !has_transfers {
            for lg in logs {
                let topics = match lg.get("topics").and_then(|t| t.as_array()) {
                    Some(arr) if arr.len() == 3 => arr,
                    _ => continue,
                };
                let topic0 = topics[0].as_str().unwrap_or("").to_ascii_lowercase();
                if topic0 != ARB_EXECUTED_TOPIC0 {
                    continue;
                }
                let lg_addr = lg
                    .get("address")
                    .and_then(|a| a.as_str())
                    .unwrap_or("")
                    .trim()
                    .to_ascii_lowercase();
                if lg_addr != exec_lower {
                    continue;
                }

                // tokenQuote is topics[1]
                let tok_quote = Self::topic_to_address(topics[1].as_str().unwrap_or(""));
                // data has 4 32-byte words: direction, amountIn, minProfit, realizedProfit
                if let Some(data_str) = lg.get("data").and_then(|d| d.as_str()) {
                    let clean = data_str.strip_prefix("0x").unwrap_or(data_str);
                    if clean.len() >= 256 {
                        // 4th word is offset 192..256
                        if let Some(profit) = BigUint::parse_bytes(&clean.as_bytes()[192..256], 16) {
                            if profit != BigUint::default() {
                                *deltas.entry(tok_quote).or_default() +=
                                    BigInt::from_biguint(Sign::Plus, profit);
                            }
                        }
                    }
                }
            }
        }

        deltas
            .into_iter()
            .filter(|(_, amt)| !amt.eq(&BigInt::default()))
            .map(|(tok, amt)| TokenDelta {
                token: tok,
                holder: exec_lower.clone(),
                amount: amt.to_string(),
            })
            .collect()
    }

    /// Normalizes and parses raw JSON receipt into ParsedReceiptOutcome.
    pub fn parse_receipt(
        raw: &Value,
        executor_address: &str,
    ) -> Result<ParsedReceiptOutcome, String> {
        raw.get("transactionHash")
            .and_then(Value::as_str)
            .ok_or_else(|| "receipt is missing transactionHash".to_string())?;

        let status_val = raw
            .get("status")
            .and_then(Self::parse_hex_or_dec_u64)
            .ok_or_else(|| "receipt is missing status".to_string())?;
        if status_val > 1 {
            return Err(format!("receipt status must be 0 or 1, got {}", status_val));
        }

        let gas_used = raw
            .get("gasUsed")
            .or_else(|| raw.get("gas_used"))
            .and_then(Self::parse_hex_or_dec_u128)
            .ok_or_else(|| "receipt is missing gasUsed".to_string())?;

        let egp = raw
            .get("effectiveGasPrice")
            .or_else(|| raw.get("effective_gas_price"))
            .or_else(|| raw.get("gasPrice"))
            .and_then(Self::parse_hex_or_dec_u128)
            .ok_or_else(|| "receipt is missing effectiveGasPrice".to_string())?;

        let gas_spent_wei = gas_used
            .checked_mul(egp)
            .ok_or_else(|| "receipt gasUsed * effectiveGasPrice overflows u128".to_string())?;
        let block = raw
            .get("blockNumber")
            .or_else(|| raw.get("block_number"))
            .and_then(Self::parse_hex_or_dec_u64);

        let empty_vec = Vec::new();
        let logs = raw
            .get("logs")
            .and_then(|l| l.as_array())
            .unwrap_or(&empty_vec);

        let exec_lower = executor_address.trim().to_ascii_lowercase();

        if status_val != 1 {
            return Ok(ParsedReceiptOutcome {
                result: OutcomeResult::Revert,
                gas_spent_wei,
                block,
                receipt_status: Some(status_val),
                token_deltas: Vec::new(),
            });
        }

        // status == 1: check for ArbExecuted and ArbSkipped events
        let mut executed_count = 0;
        let mut skipped_count = 0;

        for lg in logs {
            let topics = match lg.get("topics").and_then(|t| t.as_array()) {
                Some(arr) if !arr.is_empty() => arr,
                _ => continue,
            };
            let lg_addr = lg
                .get("address")
                .and_then(|a| a.as_str())
                .unwrap_or("")
                .trim()
                .to_ascii_lowercase();
            if !exec_lower.is_empty() && lg_addr != exec_lower {
                continue;
            }

            let topic0 = topics[0].as_str().unwrap_or("").to_ascii_lowercase();
            if topic0 == ARB_EXECUTED_TOPIC0 && topics.len() == 3 {
                Self::validate_event_data(lg, 128)?;
                executed_count += 1;
            } else if topic0 == ARB_SKIPPED_TOPIC0 && topics.len() == 1 {
                Self::validate_event_data(lg, 64)?;
                skipped_count += 1;
            }
        }

        let result = if (skipped_count > 0 && executed_count > 0) || executed_count > 1 {
            OutcomeResult::Revert
        } else if skipped_count > 0 {
            OutcomeResult::SkippedOnchain
        } else {
            OutcomeResult::Success
        };

        let token_deltas = if result == OutcomeResult::Success {
            Self::compute_token_deltas(logs, executor_address)
        } else {
            Vec::new()
        };

        Ok(ParsedReceiptOutcome {
            result,
            gas_spent_wei,
            block,
            receipt_status: Some(status_val),
            token_deltas,
        })
    }
}

/// Polls eth_getTransactionReceipt for `tx_hash` until inclusion or deadline.
/// Guaranteed fail-closed: RPC errors are retried and NEVER treated as "not mined".
pub fn poll_receipt_loop(
    rpc: &mut LiveRpc,
    tx_hash: &str,
    target_block: u64,
    worst_case_wei: u128,
    cfg: &ReceiptPollConfig,
    stop_flag: &AtomicBool,
) -> ParsedReceiptOutcome {
    let t_start = Instant::now();
    let clean_tx_hash = if tx_hash.starts_with("0x") {
        tx_hash.to_string()
    } else {
        format!("0x{}", tx_hash)
    };

    while !stop_flag.load(Ordering::Relaxed) {
        if t_start.elapsed() >= cfg.timeout {
            break;
        }

        // Query receipt
        match rpc.call_raw("eth_getTransactionReceipt", &[serde_json::json!(clean_tx_hash)]) {
            Ok((Some(res_str), _)) => {
                if let Ok(val) = serde_json::from_str::<Value>(&res_str) {
                    if !val.is_null() {
                        match val.get("transactionHash").and_then(Value::as_str) {
                            Some(receipt_hash) if receipt_hash.eq_ignore_ascii_case(&clean_tx_hash) => {
                                match ReceiptParser::parse_receipt(&val, &cfg.executor_address) {
                                    Ok(parsed) => return parsed,
                                    Err(e) => eprintln!(
                                        "[receipt-poll] receipt parse error for {}: {}. Retrying...",
                                        tx_hash, e
                                    ),
                                }
                            }
                            Some(receipt_hash) => eprintln!(
                                "[receipt-poll] receipt hash mismatch for {}: got {}. Retrying...",
                                tx_hash, receipt_hash
                            ),
                            None => eprintln!(
                                "[receipt-poll] receipt missing transactionHash for {}. Retrying...",
                                tx_hash
                            ),
                        }
                    }
                }
            }
            Ok((None, _)) => {
                // null receipt -> tx pending in mempool or not yet mined
            }
            Err(e) => {
                // Transient RPC error: NEVER assume dropped/not_included! Continue polling.
                eprintln!(
                    "[receipt-poll] transient RPC error checking receipt for {}: {}. Retrying...",
                    tx_hash, e
                );
            }
        }

        // Check block horizon if possible
        if let Ok((Some(block_hex), _)) = rpc.call_raw("eth_blockNumber", &[]) {
            let clean = block_hex.strip_prefix("0x").unwrap_or(&block_hex);
            if let Ok(cur_block) = u64::from_str_radix(clean, 16) {
                if cur_block > target_block.saturating_add(cfg.max_block_margin) {
                    break;
                }
            }
        }

        let sleep_deadline = Instant::now() + cfg.poll_interval;
        while Instant::now() < sleep_deadline && !stop_flag.load(Ordering::Relaxed) {
            std::thread::sleep(Duration::from_millis(20));
        }
    }

    // Timeout or max_block_margin reached without obtaining receipt: expired_unknown at worst case!
    ParsedReceiptOutcome {
        result: OutcomeResult::ExpiredUnknown,
        gas_spent_wei: worst_case_wei,
        block: None,
        receipt_status: None,
        token_deltas: Vec::new(),
    }
}
