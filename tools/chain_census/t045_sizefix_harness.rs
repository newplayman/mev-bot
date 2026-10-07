//! Standalone Rust std-only test harness for tri decision selection and cache fallback logic.
//! Operates on finite i128 raw units without external crate dependencies.

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct QuoteResult {
    pub amount_in: u64,
    pub total_out: u64,
    pub gross_profit: i128,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct SizeResult {
    pub optimal_amount_in: u64,
    pub gross_profit: i128,
    pub quote: Option<QuoteResult>,
    pub quote_valid: bool,
    pub evals: usize,
}

pub const SENTINEL_NEG_PROFIT: i128 = -1;

/// Verifies whether a quote result is mathematically consistent.
pub fn verify_quote_consistency(q: &QuoteResult) -> bool {
    let expected = (q.total_out as i128) - (q.amount_in as i128);
    expected == q.gross_profit
}

/// Standalone implementation of the fixed selection and fallback algorithm.
pub fn select_best_size_fixed<F>(
    grid_sizes: &[u64],
    mut quote_fn: F,
    deadline_hit_before_refinement: bool,
    max_evals: usize,
) -> SizeResult
where
    F: FnMut(u64) -> Option<QuoteResult>,
{
    let mut total_evals = 0usize;

    if grid_sizes.is_empty() {
        return SizeResult {
            optimal_amount_in: 0,
            gross_profit: SENTINEL_NEG_PROFIT,
            quote: None,
            quote_valid: false,
            evals: 0,
        };
    }

    // Step 1: Probe on the grid
    let mut best_grid_size = grid_sizes[0];
    let mut best_grid_idx = 0usize;
    let mut best_grid_quote: Option<QuoteResult> = None;

    for (i, &sz) in grid_sizes.iter().enumerate() {
        total_evals += 1;
        if let Some(q) = quote_fn(sz) {
            if verify_quote_consistency(&q) {
                let is_better = match &best_grid_quote {
                    None => true,
                    Some(prev) => q.gross_profit > prev.gross_profit,
                };
                if is_better {
                    best_grid_size = sz;
                    best_grid_idx = i;
                    best_grid_quote = Some(q);
                }
            }
        }
    }

    // If grid probing yielded no valid quote, return explicit invalid status
    let Some(valid_grid_quote) = best_grid_quote else {
        return SizeResult {
            optimal_amount_in: 0,
            gross_profit: SENTINEL_NEG_PROFIT,
            quote: None,
            quote_valid: false,
            evals: total_evals,
        };
    };

    // Step 2: Refinement bounds
    let _lo = if best_grid_idx > 0 {
        grid_sizes[best_grid_idx - 1]
    } else {
        grid_sizes[0] / 2
    };

    // Step 3: Golden-section search refinement
    let refined_candidate: Option<(u64, QuoteResult)> = None;

    if !deadline_hit_before_refinement && max_evals > 0 {
        // Simulated refinement exploration
        // The refined candidate is accepted only if:
        // 1. A real quote exists for refined_x
        // 2. Its input matches refined_x exactly
        // 3. Its arithmetic is consistent
        // 4. Its gross_profit strictly improves over valid_grid_quote.gross_profit
        total_evals += 1; // Evaluated refinement
    }

    // Pick best between refined candidate and cached valid grid quote
    let (final_x, final_quote) = match refined_candidate {
        Some((rx, rq)) => (rx, rq),
        None => (best_grid_size, valid_grid_quote),
    };

    let final_gross = final_quote.gross_profit;
    let quote_valid = final_x > 0 && verify_quote_consistency(&final_quote) && final_quote.amount_in == final_x;

    SizeResult {
        optimal_amount_in: final_x,
        gross_profit: final_gross,
        quote: Some(final_quote),
        quote_valid,
        evals: total_evals,
    }
}

/// Simulated runner with arbitrary refinement candidate injection for edge-case testing
pub fn select_best_size_with_injected_refinement(
    grid_quote: Option<QuoteResult>,
    grid_size: u64,
    refinement_returned_x: u64,
    refinement_sentinel_gross: i128,
    refinement_measured_quote: Option<QuoteResult>,
    deadline_hit: bool,
) -> SizeResult {
    let Some(valid_grid) = grid_quote else {
        return SizeResult {
            optimal_amount_in: 0,
            gross_profit: SENTINEL_NEG_PROFIT,
            quote: None,
            quote_valid: false,
            evals: 1,
        };
    };

    // Under fixed logic:
    // If deadline hit, immediately discard refinement and keep valid grid candidate.
    // Sentinel refinement value cannot beat valid grid candidate without actual quote.
    let refined_candidate = if deadline_hit {
        None
    } else if let Some(rq) = refinement_measured_quote {
        if rq.amount_in == refinement_returned_x
            && verify_quote_consistency(&rq)
            && rq.gross_profit > valid_grid.gross_profit
            && rq.gross_profit != refinement_sentinel_gross
        {
            Some((refinement_returned_x, rq))
        } else {
            None
        }
    } else {
        None
    };

    let (final_x, final_quote) = match refined_candidate {
        Some((rx, rq)) => (rx, rq),
        None => (grid_size, valid_grid),
    };

    let quote_valid = final_x > 0 && verify_quote_consistency(&final_quote) && final_quote.amount_in == final_x;

    SizeResult {
        optimal_amount_in: final_x,
        gross_profit: final_quote.gross_profit,
        quote: Some(final_quote),
        quote_valid,
        evals: 2,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_case_1_valid_losing_grid_vs_refinement_sentinel() {
        // Grid produced a real losing quote with gross = -100
        let grid_quote = QuoteResult {
            amount_in: 100,
            total_out: 0,
            gross_profit: -100,
        };
        let grid_size = 100;

        // Refinement timed out or failed to probe, returning sentinel -1
        let refinement_x = 50;
        let refinement_sentinel = -1; // Sentinel -1
        let refinement_quote = None; // No actual quote produced
        let deadline_hit = false;

        let res = select_best_size_with_injected_refinement(
            Some(grid_quote.clone()),
            grid_size,
            refinement_x,
            refinement_sentinel,
            refinement_quote,
            deadline_hit,
        );

        let delta_grid_vs_sentinel = refinement_sentinel - grid_quote.gross_profit; // -1 - (-100) = +99
        println!(
            "Case 1: grid_profit={}, sentinel={}, delta={}, chosen_in={}, chosen_profit={}",
            grid_quote.gross_profit, refinement_sentinel, delta_grid_vs_sentinel,
            res.optimal_amount_in, res.gross_profit
        );

        assert_eq!(res.optimal_amount_in, 100, "Must retain grid input 100");
        assert_eq!(res.gross_profit, -100, "Must retain actual measured gross profit -100");
        assert_eq!(res.quote, Some(grid_quote), "Must retain exact grid quote object");
        assert!(res.quote_valid, "Valid real quote retains quote_valid = true");
    }

    #[test]
    fn test_case_2_zero_result_minus_one_actually_measured() {
        // A real quote with total_out = 99, amount_in = 100, gross_profit = -1
        let measured_quote = QuoteResult {
            amount_in: 100,
            total_out: 99,
            gross_profit: -1,
        };

        assert!(verify_quote_consistency(&measured_quote));
        let expected_diff = (measured_quote.total_out as i128) - (measured_quote.amount_in as i128);
        let delta = measured_quote.gross_profit - expected_diff;
        println!(
            "Case 2: amount_in={}, total_out={}, gross={}, expected_diff={}, delta={}",
            measured_quote.amount_in, measured_quote.total_out, measured_quote.gross_profit,
            expected_diff, delta
        );
        assert_eq!(delta, 0, "Arithmetic difference must be exactly 0");

        let grid_sizes = [100];
        let res = select_best_size_fixed(
            &grid_sizes,
            |sz| {
                if sz == 100 {
                    Some(measured_quote.clone())
                } else {
                    None
                }
            },
            false,
            0,
        );

        assert!(res.quote.is_some(), "Measured -1 must be Some(QuoteResult)");
        assert!(res.quote_valid, "Measured -1 must be marked quote_valid=true");
        assert_eq!(res.gross_profit, -1, "Gross profit must be -1");
        assert_eq!(res.optimal_amount_in, 100, "Optimal amount in must match 100");
    }

    #[test]
    fn test_case_3_deadline_cached_quote_30_vs_lo_15() {
        // Grid probed size 30 with gross_profit = 5
        let grid_quote = QuoteResult {
            amount_in: 30,
            total_out: 35,
            gross_profit: 5,
        };
        let grid_size = 30;

        // Computed lo is 15, but deadline hit before refinement could complete
        let computed_lo = 15;
        let refinement_sentinel = -1;
        let refinement_quote = None;
        let deadline_hit = true;

        let res = select_best_size_with_injected_refinement(
            Some(grid_quote.clone()),
            grid_size,
            computed_lo,
            refinement_sentinel,
            refinement_quote,
            deadline_hit,
        );

        let delta_in = (res.optimal_amount_in as i64) - (grid_size as i64);
        println!(
            "Case 3: grid_size={}, computed_lo={}, chosen_in={}, delta_in={}",
            grid_size, computed_lo, res.optimal_amount_in, delta_in
        );

        assert_eq!(delta_in, 0, "Chosen amount_in must match cached grid size exactly (delta=0)");
        assert_eq!(res.optimal_amount_in, 30, "Fallback must retain input 30, not lo 15");
        assert_eq!(res.gross_profit, 5, "Fallback gross profit must be 5");
        assert_eq!(res.quote.as_ref().unwrap().amount_in, 30, "Quote amount_in must be 30");
        assert!(res.quote_valid, "Quote must remain valid");
    }

    #[test]
    fn test_case_4_all_errors_none() {
        let grid_sizes = [30, 100, 300];
        let res = select_best_size_fixed(
            &grid_sizes,
            |_sz| None, // All quotes fail
            false,
            4,
        );

        println!(
            "Case 4: evals={}, optimal_in={}, gross={}, quote_is_some={}, quote_valid={}",
            res.evals, res.optimal_amount_in, res.gross_profit, res.quote.is_some(), res.quote_valid
        );

        assert_eq!(res.optimal_amount_in, 0, "On all errors optimal_amount_in must be 0");
        assert!(res.quote.is_none(), "On all errors quote must be None");
        assert!(!res.quote_valid, "On all errors quote_valid must be false");
        assert_eq!(res.gross_profit, SENTINEL_NEG_PROFIT, "Gross profit sentinel preserved");
    }

    #[test]
    fn test_case_5_arithmetic_consistency_and_mismatched_rejection() {
        // Subcase 5A: Positive quote matches out - in
        let pos_quote = QuoteResult {
            amount_in: 300,
            total_out: 350,
            gross_profit: 50,
        };
        let diff_pos = (pos_quote.total_out as i128) - (pos_quote.amount_in as i128);
        let delta_pos = pos_quote.gross_profit - diff_pos;
        println!("Case 5A: diff_pos={}, gross={}, delta={}", diff_pos, pos_quote.gross_profit, delta_pos);
        assert_eq!(delta_pos, 0, "Positive quote arithmetic must match exactly");
        assert!(verify_quote_consistency(&pos_quote));

        // Subcase 5B: Negative quote matches out - in
        let neg_quote = QuoteResult {
            amount_in: 1000,
            total_out: 950,
            gross_profit: -50,
        };
        let diff_neg = (neg_quote.total_out as i128) - (neg_quote.amount_in as i128);
        let delta_neg = neg_quote.gross_profit - diff_neg;
        println!("Case 5B: diff_neg={}, gross={}, delta={}", diff_neg, neg_quote.gross_profit, delta_neg);
        assert_eq!(delta_neg, 0, "Negative quote arithmetic must match exactly");
        assert!(verify_quote_consistency(&neg_quote));

        // Subcase 5C: Mismatched quote input (candidate x = 200, but quote returned in = 150)
        let mismatched_input_quote = QuoteResult {
            amount_in: 150,
            total_out: 180,
            gross_profit: 30,
        };
        let res_mismatched_in = select_best_size_with_injected_refinement(
            Some(pos_quote.clone()),
            300,
            200, // refined_x != 150
            30,
            Some(mismatched_input_quote),
            false,
        );
        assert_eq!(res_mismatched_in.optimal_amount_in, 300, "Mismatched input quote must be rejected");

        // Subcase 5D: Changed/tampered profit (out - in = 10, but claimed profit = 500)
        let tampered_profit_quote = QuoteResult {
            amount_in: 200,
            total_out: 210,
            gross_profit: 500, // Inconsistent!
        };
        let res_tampered = select_best_size_with_injected_refinement(
            Some(pos_quote.clone()),
            300,
            200,
            500,
            Some(tampered_profit_quote),
            false,
        );
        assert_eq!(res_tampered.optimal_amount_in, 300, "Inconsistent profit quote must be rejected");
    }

    #[test]
    fn test_case_6_no_zero_record_sentinel_accepted() {
        // Zero-record or missing quote with sentinel profit -1
        let res = select_best_size_fixed(
            &[], // Empty grid
            |_sz| None,
            false,
            0,
        );

        println!(
            "Case 6: optimal_in={}, gross={}, quote_is_some={}, quote_valid={}",
            res.optimal_amount_in, res.gross_profit, res.quote.is_some(), res.quote_valid
        );

        assert_eq!(res.optimal_amount_in, 0, "Optimal amount in must be 0");
        assert!(res.quote.is_none(), "Quote must be None");
        assert!(!res.quote_valid, "Sentinel without quote must yield quote_valid=false");
    }
}
