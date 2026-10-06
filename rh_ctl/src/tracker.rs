use crate::gas_settle::{self, SettleError};
use crate::types::{OrderOutcome, OutcomeResult, TokenDelta};
use std::sync::Mutex;

const TIMEOUT_NANOS: u64 = 30_000_000_000; // 30 seconds

#[derive(Debug, Clone)]
pub struct InFlightOrder {
    pub order_id: String,
    pub lease_id: String,
    pub nonce: u64,
    pub worst_case_wei: u128,
    pub sent_at_monotonic_ns: u64,
    pub tx_hash: String,
}

#[derive(Debug, Clone)]
pub struct InFlightSettlement {
    pub order_id: String,
    pub lease_id: String,
    pub worst_case_wei: u128,
    pub gas_spent_wei: u128,
    pub refund_wei: u128,
    pub outcome: OrderOutcome,
}

/// In-flight order tracker enforcing the 30-second receipt timeout and lease refund settlement.
#[derive(Debug, Default)]
pub struct OutcomeTracker {
    in_flight: Mutex<Option<InFlightOrder>>,
}

impl OutcomeTracker {
    pub fn new() -> Self {
        Self {
            in_flight: Mutex::new(None),
        }
    }

    /// Registers a newly sent order as in-flight.
    pub fn track_sent(&self, order: InFlightOrder) {
        let mut slot = self.in_flight.lock().unwrap();
        *slot = Some(order);
    }

    /// Clears and settles an in-flight order on outcome receipt.
    ///
    /// The booked gas is decided by `gas_settle::settle_order_gas` (the settlement model), not by
    /// the caller: `gas_spent_wei` is only the receipt-reported value and is ignored for
    /// `NotIncluded` / `ExpiredUnknown`. A receipt-bearing outcome with gas == 0 or gas > worst
    /// returns `Err(SettleError)` (fail-closed: the order STAYS in flight and the caller halts),
    /// mirroring Python's `_halt("malformed_receipt")` which raises before clearing `in_flight`
    /// (8eef5af tools/live/live_submitter.py:1540-1547; `self.in_flight = None` only at :1559).
    #[allow(clippy::too_many_arguments)]
    pub fn report_outcome(
        &self,
        seq: u64,
        ts_ms: u64,
        order_id: &str,
        result: OutcomeResult,
        gas_spent_wei: u128,
        block: Option<u64>,
        receipt_status: Option<u64>,
        token_deltas: Vec<TokenDelta>,
    ) -> Result<Option<InFlightSettlement>, SettleError> {
        let mut slot = self.in_flight.lock().unwrap();
        let Some(in_flight) = slot.as_ref() else {
            return Ok(None);
        };
        if in_flight.order_id != order_id {
            return Ok(None);
        }

        // Settlement model decides the gas; on violation the slot is left untouched.
        let booked = gas_settle::settle_order_gas(&result, in_flight.worst_case_wei, gas_spent_wei)?;
        let gas_spent_wei = booked.gas_spent_wei;
        let refund_wei = booked.refund_wei;

        let in_flight = slot.take().unwrap();

        let outcome = OrderOutcome {
            msg_type: "order_outcome".to_string(),
            seq,
            ts_ms,
            order_id: in_flight.order_id.clone(),
            tx_hash: in_flight.tx_hash.clone(),
            result,
            gas_spent_wei,
            block,
            receipt_status,
            token_deltas,
        };

        Ok(Some(InFlightSettlement {
            order_id: in_flight.order_id,
            lease_id: in_flight.lease_id,
            worst_case_wei: in_flight.worst_case_wei,
            gas_spent_wei,
            refund_wei,
            outcome,
        }))
    }

    /// Checks if the in-flight order has exceeded the 30-second timeout.
    /// If so, expires it with `expired_unknown`.
    pub fn check_timeouts(&self, seq: u64, ts_ms: u64, now_monotonic_ns: u64) -> Option<InFlightSettlement> {
        let mut slot = self.in_flight.lock().unwrap();
        let in_flight = slot.as_ref()?;
        let elapsed = now_monotonic_ns.saturating_sub(in_flight.sent_at_monotonic_ns);

        if elapsed >= TIMEOUT_NANOS {
            let in_flight = slot.take().unwrap();
            let outcome = OrderOutcome {
                msg_type: "order_outcome".to_string(),
                seq,
                ts_ms,
                order_id: in_flight.order_id.clone(),
                tx_hash: in_flight.tx_hash.clone(),
                result: OutcomeResult::ExpiredUnknown,
                gas_spent_wei: in_flight.worst_case_wei,
                block: None,
                receipt_status: None,
                token_deltas: Vec::new(),
            };

            Some(InFlightSettlement {
                order_id: in_flight.order_id,
                lease_id: in_flight.lease_id,
                worst_case_wei: in_flight.worst_case_wei,
                gas_spent_wei: in_flight.worst_case_wei,
                refund_wei: 0,
                outcome,
            })
        } else {
            None
        }
    }

    pub fn is_in_flight(&self) -> bool {
        let slot = self.in_flight.lock().unwrap();
        slot.is_some()
    }
}
