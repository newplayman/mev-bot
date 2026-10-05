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
    ) -> Option<InFlightSettlement> {
        let mut slot = self.in_flight.lock().unwrap();
        let in_flight = slot.as_ref()?;
        if in_flight.order_id != order_id {
            return None;
        }

        let in_flight = slot.take().unwrap();
        let refund_wei = in_flight.worst_case_wei.saturating_sub(gas_spent_wei);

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

        Some(InFlightSettlement {
            order_id: in_flight.order_id,
            lease_id: in_flight.lease_id,
            worst_case_wei: in_flight.worst_case_wei,
            gas_spent_wei,
            refund_wei,
            outcome,
        })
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
