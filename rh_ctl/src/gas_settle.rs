//! Pure gas / spend-cap rules enforced by the Gate and the OutcomeTracker.
//!
//! These functions are the single implementation of the rules below; `rh_submit::gas_model`
//! re-exports them so the Python-parity vectors and the production hot path execute the same code.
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


/// True when the order's worst-case gas wei exceeds the per-order cap.
/// Strict `>` (equal passes), no "0 = disabled" escape: cap 0 refuses every order with worst > 0.
/// Python: `if worst > gc.max_gas_wei_per_trade:` (live_submitter.py:1133).
#[inline]
pub fn order_exceeds_gas_cap(worst_case_wei: u128, max_gas_wei_per_order: u128) -> bool {
    worst_case_wei > max_gas_wei_per_order
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn caps_and_constants() {
        assert!(!order_exceeds_gas_cap(100, 100));
        assert!(order_exceeds_gas_cap(101, 100));
        assert!(order_exceeds_gas_cap(1, 0));
    }

}
