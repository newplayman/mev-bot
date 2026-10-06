//! Pure gas / spend-cap rules enforced by the Gate and the OutcomeTracker.
//!
//! These functions are the single implementation of the rules below; `rh_submit::gas_model`
//! re-exports them (`order_exceeds_gas_cap`, `settle_order_gas`, `validate_lease_limits`, the spend
//! constants). NOTE: `rh_submit::gas_model::{SpendCapTracker, settle_spend, check_spend_cap}` are a
//! separate Python-parity port that production code does not call; production enforcement is this module.
//!
//! Python reference: commit 8eef5af (`git show 8eef5af:<path>`):
//! - `tools/live/live_submitter.py:118`   `ABSOLUTE_MAX_SPEND_WEI = 10**16  # 0.01 ETH: the config refuses anything larger`
//! - `tools/live/live_submitter.py:420-421` `if type(m) is not int or not (0 < m <= ABSOLUTE_MAX_SPEND_WEI):`
//!   `raise SendRefused(f"max_spend_wei must be an int in (0, {ABSOLUTE_MAX_SPEND_WEI}]")`
//! - `tools/live/live_submitter.py:1133`  `if worst > gc.max_gas_wei_per_trade:` (per-order gas cap)
//! - `tools/live/live_submitter.py:1535-1547` receipt settlement: `if gas_u <= 0 or eff_p <= 0:` and
//!   `diff = worst - actual_fee` / `if diff < 0:` both `self._halt("malformed_receipt")`; `self.in_flight = None`
//!   only happens afterwards at :1559.
//! - `tools/live/receipt_ledger.py:694-707` `settle_not_included` (see `settle_order_gas` for the
//!   documented, deliberate divergence).

use crate::types::OutcomeResult;

/// Hard ceiling for a lease's `max_spend_wei` (1e16 wei = 0.01 ETH).
/// Python: `ABSOLUTE_MAX_SPEND_WEI = 10**16` (live_submitter.py:118).
pub const ABSOLUTE_MAX_SPEND_WEI: u128 = 10_000_000_000_000_000;

/// Python: `DEFAULT_MAX_SPEND_WEI = 5 * 10**15` (live_submitter.py:117).
pub const DEFAULT_MAX_SPEND_WEI: u128 = 5_000_000_000_000_000;

/// True when the order's worst-case gas wei exceeds the per-order cap.
/// Strict `>` (equal passes), no "0 = disabled" escape: cap 0 refuses every order with worst > 0.
/// Python: `if worst > gc.max_gas_wei_per_trade:` (live_submitter.py:1133).
#[inline]
pub fn order_exceeds_gas_cap(worst_case_wei: u128, max_gas_wei_per_order: u128) -> bool {
    worst_case_wei > max_gas_wei_per_order
}

/// Why a lease grant was refused.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum LeaseLimitError {
    /// `max_spend_wei == 0`.
    SpendNotPositive,
    /// `max_spend_wei > ABSOLUTE_MAX_SPEND_WEI`.
    SpendAboveAbsoluteCap { requested: u128, cap: u128 },
    /// `max_gas_wei_per_order == 0` (would refuse every order; reject the grant instead).
    GasCapNotPositive,
}

impl std::fmt::Display for LeaseLimitError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::SpendNotPositive => write!(f, "max_spend_wei must be > 0"),
            Self::SpendAboveAbsoluteCap { requested, cap } => {
                write!(f, "max_spend_wei {requested} exceeds ABSOLUTE_MAX_SPEND_WEI {cap}")
            }
            Self::GasCapNotPositive => write!(f, "max_gas_wei_per_order must be > 0"),
        }
    }
}

/// Validates the spend limits of a lease grant.
/// Python: `not (0 < m <= ABSOLUTE_MAX_SPEND_WEI)` -> refuse (live_submitter.py:420-421).
pub fn validate_lease_limits(
    max_spend_wei: u128,
    max_gas_wei_per_order: u128,
) -> Result<(), LeaseLimitError> {
    if max_spend_wei == 0 {
        return Err(LeaseLimitError::SpendNotPositive);
    }
    if max_spend_wei > ABSOLUTE_MAX_SPEND_WEI {
        return Err(LeaseLimitError::SpendAboveAbsoluteCap {
            requested: max_spend_wei,
            cap: ABSOLUTE_MAX_SPEND_WEI,
        });
    }
    if max_gas_wei_per_order == 0 {
        return Err(LeaseLimitError::GasCapNotPositive);
    }
    Ok(())
}

/// Receipt settlement violation. The caller MUST halt the gate (fail-closed) and leave the order
/// in flight; Python does `self._halt("malformed_receipt")` and raises before clearing `in_flight`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SettleError {
    /// Receipt-bearing outcome with zero gas metrics (Python: `gas_u <= 0 or eff_p <= 0`).
    NonPositiveGas,
    /// Actual cost above the reserved worst case (Python: `diff < 0`).
    ActualExceedsWorst { actual: u128, worst: u128 },
}

impl SettleError {
    /// Halt reason string, identical in wording to the Python `_halt` code.
    pub fn halt_reason(&self) -> String {
        match self {
            Self::NonPositiveGas => "malformed_receipt: non-positive gas metrics".to_string(),
            Self::ActualExceedsWorst { actual, worst } => {
                format!("malformed_receipt: actual cost exceeds worst (actual={actual}, worst={worst})")
            }
        }
    }
}

impl std::fmt::Display for SettleError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{}", self.halt_reason())
    }
}

impl std::error::Error for SettleError {}

/// Result of settling an order against its reserved worst case.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct OrderGasSettlement {
    /// Gas wei booked for the order (what the journal / order_outcome report).
    pub gas_spent_wei: u128,
    /// `worst - gas_spent_wei`, credited back to the lease.
    pub refund_wei: u128,
}

/// Settlement model: decides the booked gas for an outcome. The caller-supplied
/// `reported_gas_spent_wei` is only trusted for receipt-bearing outcomes.
///
/// - `Success` / `Revert` / `SkippedOnchain` (a receipt exists): reported gas must be > 0 and
///   <= worst, otherwise `SettleError` (halt). Refund = worst - actual.
///   Python: live_submitter.py:1535-1547.
/// - `NotIncluded` / `ExpiredUnknown` (no receipt): the caller's number is IGNORED and the full
///   worst case stays booked (refund 0). A caller passing 0 can therefore never refund the lease.
///   Python parity: with no receipt `_poll_receipt_locked` returns None at :1562-1563 and leaves
///   `spent_upper` charged; `receipt_ledger.settle_expired_unknown` charges "the reserved gas as
///   the worst case". DELIBERATE DIVERGENCE: `receipt_ledger.settle_not_included` books 0 gas
///   ("known never to have been mined"); rh_ctl's `NotIncluded` is also emitted for a post-commit
///   send failure where non-inclusion is NOT proven, so the model books the worst case.
pub fn settle_order_gas(
    result: &OutcomeResult,
    worst_case_wei: u128,
    reported_gas_spent_wei: u128,
) -> Result<OrderGasSettlement, SettleError> {
    match result {
        OutcomeResult::NotIncluded | OutcomeResult::ExpiredUnknown => Ok(OrderGasSettlement {
            gas_spent_wei: worst_case_wei,
            refund_wei: 0,
        }),
        OutcomeResult::Success | OutcomeResult::Revert | OutcomeResult::SkippedOnchain => {
            if reported_gas_spent_wei == 0 {
                return Err(SettleError::NonPositiveGas);
            }
            if reported_gas_spent_wei > worst_case_wei {
                return Err(SettleError::ActualExceedsWorst {
                    actual: reported_gas_spent_wei,
                    worst: worst_case_wei,
                });
            }
            Ok(OrderGasSettlement {
                gas_spent_wei: reported_gas_spent_wei,
                refund_wei: worst_case_wei - reported_gas_spent_wei,
            })
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn caps_and_constants() {
        assert_eq!(ABSOLUTE_MAX_SPEND_WEI, 10u128.pow(16));
        assert_eq!(DEFAULT_MAX_SPEND_WEI, 5 * 10u128.pow(15));
        assert!(!order_exceeds_gas_cap(100, 100));
        assert!(order_exceeds_gas_cap(101, 100));
        assert!(order_exceeds_gas_cap(1, 0));
    }


    #[test]
    fn lease_limits() {
        assert!(validate_lease_limits(ABSOLUTE_MAX_SPEND_WEI, 1).is_ok());
        assert_eq!(validate_lease_limits(0, 1), Err(LeaseLimitError::SpendNotPositive));
        assert!(matches!(
            validate_lease_limits(ABSOLUTE_MAX_SPEND_WEI + 1, 1),
            Err(LeaseLimitError::SpendAboveAbsoluteCap { .. })
        ));
        assert_eq!(validate_lease_limits(1, 0), Err(LeaseLimitError::GasCapNotPositive));
    }


    #[test]
    fn settle_rules() {
        let s = settle_order_gas(&OutcomeResult::Success, 1000, 400).unwrap();
        assert_eq!((s.gas_spent_wei, s.refund_wei), (400, 600));
        assert_eq!(
            settle_order_gas(&OutcomeResult::Revert, 1000, 1000).unwrap().refund_wei,
            0
        );
        assert_eq!(
            settle_order_gas(&OutcomeResult::Success, 1000, 1001),
            Err(SettleError::ActualExceedsWorst { actual: 1001, worst: 1000 })
        );
        assert_eq!(
            settle_order_gas(&OutcomeResult::Success, 1000, 0),
            Err(SettleError::NonPositiveGas)
        );
    }

    #[test]
    fn no_receipt_outcomes_book_worst_regardless_of_reported() {
        for r in [OutcomeResult::NotIncluded, OutcomeResult::ExpiredUnknown] {
            for reported in [0u128, 1, 1000, 5000] {
                let s = settle_order_gas(&r, 1000, reported).unwrap();
                assert_eq!((s.gas_spent_wei, s.refund_wei), (1000, 0), "{r:?} reported={reported}");
            }
        }
    }
}
