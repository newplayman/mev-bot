//! Post-halt settlement correction and evidence collection (P4j Item 4 / P4c-2 Item 5).
//!
//! When an order failed broadcast or was booked at worst-case gas (e.g. NotIncluded / ExpiredUnknown),
//! the aux thread or offline reconcile checks chain evidence:
//! 1. Receipt found -> settle by receipt actual gas (receipt_success or receipt_revert).
//! 2. Proven NOT included via nonce-slot evidence -> correct booked gas to 0.
//!    (send_raw failure is NOT proof of non-inclusion; only nonce-slot consumption by
//!    another tx hash, or chain count <= order.nonce past deadline + margin proves non-inclusion).
//! 3. Unproven -> stays at worst-case (no correction record).
//! 4. Decrease-only: a correction may NEVER increase the booked amount.

use crate::error::CtlError;
use crate::events::{EventsLogger, FundsEvent};
use crate::journal::{PresendJournal, SettlementCorrection};
use serde::{Deserialize, Serialize};

/// Transaction receipt representation for post-halt settlement reconciliation.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct TxReceipt {
    /// 1 for success, 0 for revert.
    pub status: u64,
    /// Gas units consumed by the execution.
    pub gas_used: u128,
    /// Effective gas price (wei per gas unit).
    pub effective_gas_price: u128,
}

impl TxReceipt {
    pub fn new(status: u64, gas_used: u128, effective_gas_price: u128) -> Self {
        Self {
            status,
            gas_used,
            effective_gas_price,
        }
    }

    /// Computes total gas cost in wei: `gas_used * effective_gas_price`.
    #[inline]
    pub fn gas_cost_wei(&self) -> u128 {
        self.gas_used.saturating_mul(self.effective_gas_price)
    }
}

/// Pluggable RPC client trait for settlement evidence collection.
/// Can be wired to Mock RPC, live node JSON-RPC, or P4c-2 nonce poller.
pub trait SettlementRpcClient: Send + Sync {
    /// Queries the transaction receipt for `tx_hash`.
    /// Returns Ok(Some(receipt)) if mined, Ok(None) if not yet mined.
    fn get_transaction_receipt(&self, tx_hash: &str) -> Result<Option<TxReceipt>, String>;

    /// Queries the pending transaction count (nonce) for `address`, including mempool txs.
    fn get_pending_transaction_count(&self, address: &str) -> Result<u64, String>;

    /// Queries the transaction hash that consumed `nonce` for `address`.
    /// Returns Ok(Some(consumed_tx_hash)) if recorded, Ok(None) if unknown or unconsumed.
    fn get_nonce_slot_tx_hash(&self, address: &str, nonce: u64) -> Result<Option<String>, String>;

    /// Queries the latest block number.
    fn get_latest_block_number(&self) -> Result<u64, String>;
}

/// Reconciles an order booked at worst-case gas against chain evidence collected via RPC.
///
/// Returns:
/// - `Ok(Some(correction))` if receipt or proof of non-inclusion was found.
/// - `Ok(None)` if evidence is unproven (order must stay at worst-case).
/// - `Err(CtlError)` if RPC failed or an attempt to increase booked amount was detected.
#[allow(clippy::too_many_arguments)]
pub fn reconcile_order_settlement(
    order_id: &str,
    tx_hash: &str,
    nonce: u64,
    quote_block: u64,
    original_booked_wei: u128,
    signer_address: &str,
    deadline_margin_blocks: u64,
    rpc: &dyn SettlementRpcClient,
    now_ms: u64,
) -> Result<Option<SettlementCorrection>, CtlError> {
    // 1. Check for transaction receipt first
    let receipt_opt: Option<TxReceipt> = rpc
        .get_transaction_receipt(tx_hash)
        .map_err(|e| CtlError::ReconciliationFailed(format!("receipt lookup failed: {}", e)))?;

    if let Some(receipt) = receipt_opt {
        let actual_gas_wei = receipt.gas_cost_wei();
        if actual_gas_wei > original_booked_wei {
            return Err(CtlError::ProtocolViolation(format!(
                "settlement correction cannot increase booked amount: original={} actual={}",
                original_booked_wei, actual_gas_wei
            )));
        }
        let reason = if receipt.status == 1 {
            "receipt_success"
        } else {
            "receipt_revert"
        };
        return Ok(Some(SettlementCorrection {
            order_id: order_id.to_string(),
            tx_hash: tx_hash.to_string(),
            original_gas_wei: original_booked_wei,
            corrected_gas_wei: actual_gas_wei,
            reason: reason.to_string(),
            timestamp_ms: now_ms,
        }));
    }

    // 2. No receipt found: check proven non-inclusion.
    // Note: send_raw failure is NOT proof of non-inclusion! Must verify on-chain nonce evidence.

    // Evidence A: Nonce slot consumed by a DIFFERENT transaction hash
    let slot_tx_opt = rpc
        .get_nonce_slot_tx_hash(signer_address, nonce)
        .map_err(|e| CtlError::ReconciliationFailed(format!("nonce slot lookup failed: {}", e)))?;

    if let Some(slot_tx) = slot_tx_opt {
        if slot_tx != tx_hash {
            // Proven: the nonce slot on chain was consumed by a different tx;
            // this order can NEVER be mined!
            return Ok(Some(SettlementCorrection {
                order_id: order_id.to_string(),
                tx_hash: tx_hash.to_string(),
                original_gas_wei: original_booked_wei,
                corrected_gas_wei: 0,
                reason: "proven_not_included_nonce_slot_consumed".to_string(),
                timestamp_ms: now_ms,
            }));
        }
    }

    // Evidence B: Pending nonce count <= order.nonce past deadline + margin.
    let latest_block = rpc
        .get_latest_block_number()
        .map_err(|e| CtlError::ReconciliationFailed(format!("block number lookup failed: {}", e)))?;

    let deadline_block = quote_block.saturating_add(deadline_margin_blocks);
    if latest_block > deadline_block {
        let pending_count = rpc.get_pending_transaction_count(signer_address).map_err(|e| {
            CtlError::ReconciliationFailed(format!("pending nonce lookup failed: {}", e))
        })?;

        if pending_count <= nonce {
            // Proven: long after the deadline passed, pending state never reached or skipped this slot.
            // Transaction has expired and was not included.
            return Ok(Some(SettlementCorrection {
                order_id: order_id.to_string(),
                tx_hash: tx_hash.to_string(),
                original_gas_wei: original_booked_wei,
                corrected_gas_wei: 0,
                reason: "proven_not_included_deadline_expired".to_string(),
                timestamp_ms: now_ms,
            }));
        }
    }

    // 3. Unproven: no receipt, cannot prove non-inclusion (stays at worst!)
    Ok(None)
}

/// Durably applies a settlement correction: writes journal record (512B aligned + CRC)
/// and emits a FUNDS event to the logger.
pub fn apply_settlement_correction(
    journal: &PresendJournal,
    events: &EventsLogger,
    correction: &SettlementCorrection,
) -> Result<u64, CtlError> {
    if correction.corrected_gas_wei > correction.original_gas_wei {
        return Err(CtlError::ProtocolViolation(format!(
            "settlement correction cannot increase booked amount: original={} corrected={}",
            correction.original_gas_wei, correction.corrected_gas_wei
        )));
    }

    // 1. Write journal record (CRC + 512-byte aligned)
    let journal_seq = journal.append_settlement_correction(correction)?;

    // 2. Emit FUNDS event
    let funds_ev = FundsEvent::new_settlement_correction(
        correction.timestamp_ms,
        &correction.order_id,
        &correction.tx_hash,
        correction.original_gas_wei,
        correction.corrected_gas_wei,
        &correction.reason,
    );
    if let Err(e) = events.emit_funds(funds_ev) {
        eprintln!("apply_settlement_correction: funds ring full: {:?}", e);
    }

    Ok(journal_seq)
}
