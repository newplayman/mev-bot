//! Standalone Rust std-only test harness for tri decision selection and cache fallback logic.
//! Operates on finite i128 raw units without external crate dependencies.

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct QuoteResult {
    pub amount_in: u64,
    pub leg_outs: [u64; 3],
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

/// Validates that a quote result is mathematically consistent:
/// - input matches expected request amount
/// - terminal out matches last leg (leg 2)
/// - all 3 leg outputs are nonzero
/// - total out is nonzero
/// - gross profit equals total_out - amount_in
pub fn verify_quote_consistency(q: &QuoteResult, expected_input: u64) -> bool {
    expected_input > 0
        && q.amount_in == expected_input
        && q.leg_outs[0] > 0
        && q.leg_outs[1] > 0
        && q.leg_outs[2] > 0
        && q.total_out > 0
        && q.total_out == q.leg_outs[2]
        && q.gross_profit == (q.total_out as i128) - (q.amount_in as i128)
}

/// Standalone golden-section search matching rh_quote::two_leg::search_optimal_size logic.
pub fn search_optimal_size<F>(
    mut probe: F,
    lo: u64,
    hi: u64,
    min_step: u64,
    max_evals: usize,
) -> (u64, i128, usize)
where
    F: FnMut(u64) -> Option<i128>,
{
    let mut evals = 0usize;
    let mut best_x = lo;
    let mut best_p = SENTINEL_NEG_PROFIT;

    let mut eval_probe = |x: u64, evals: &mut usize, best_x: &mut u64, best_p: &mut i128| -> Option<i128> {
        *evals += 1;
        let p = probe(x);
        if let Some(pv) = p {
            if pv > *best_p {
                *best_x = x;
                *best_p = pv;
            }
        }
        p
    };

    if hi <= lo {
        eval_probe(lo, &mut evals, &mut best_x, &mut best_p);
        return (best_x, best_p, evals);
    }

    let p_lo = eval_probe(lo, &mut evals, &mut best_x, &mut best_p);
    if p_lo.is_none() {
        return (lo, SENTINEL_NEG_PROFIT, evals);
    }

    let mut feasible_hi = lo;
    let mut a = lo;
    let mut b = hi;
    while b - a > 1 && evals < max_evals {
        let mid = (a + b) / 2;
        if eval_probe(mid, &mut evals, &mut best_x, &mut best_p).is_some() {
            a = mid;
            feasible_hi = mid;
        } else {
            b = mid;
        }
    }
    if feasible_hi < lo {
        feasible_hi = lo;
    }

    a = lo;
    b = feasible_hi;
    const GOLDEN_RATIO: f64 = 0.6180339887498949;
    while (b - a) > min_step && evals < max_evals {
        let delta = (b - a) as f64;
        let step = (delta * GOLDEN_RATIO).round() as u64;
        let mut c = b.saturating_sub(step);
        let mut d = a + step;
        if c <= a {
            c = a + 1;
        }
        if d >= b {
            d = b.saturating_sub(1);
        }
        if c >= d {
            eval_probe(c, &mut evals, &mut best_x, &mut best_p);
            break;
        }
        let fc = eval_probe(c, &mut evals, &mut best_x, &mut best_p);
        let fd = eval_probe(d, &mut evals, &mut best_x, &mut best_p);
        let c_wins = match (fc, fd) {
            (Some(c_val), Some(d_val)) => c_val > d_val,
            (Some(_), None) => true,
            _ => false,
        };
        if c_wins {
            b = d;
        } else {
            a = c;
        }
    }

    (best_x, best_p, evals)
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
    let mut best_grid_profit = SENTINEL_NEG_PROFIT;
    let mut best_grid_quote: Option<QuoteResult> = None;

    for (i, &sz) in grid_sizes.iter().enumerate() {
        total_evals += 1;
        if let Some(q) = quote_fn(sz) {
            if verify_quote_consistency(&q, sz) {
                if best_grid_quote.is_none() || q.gross_profit > best_grid_profit {
                    best_grid_profit = q.gross_profit;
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
    let lo = if best_grid_idx > 0 {
        grid_sizes[best_grid_idx - 1]
    } else {
        grid_sizes[0] / 2
    };
    let hi = if best_grid_idx + 1 < grid_sizes.len() {
        grid_sizes[best_grid_idx + 1]
    } else {
        grid_sizes[best_grid_idx] * 2
    };
    let min_step = if lo > 100 { lo / 100 } else { 1 };

    // Step 3: Golden-section search refinement
    let mut refined_quote_candidate: Option<(u64, QuoteResult)> = None;

    if !deadline_hit_before_refinement && max_evals > 0 {
        let (refined_x, _refined_gross, refine_evals) = {
            let mut probe = |x: u64| -> Option<i128> {
                quote_fn(x).map(|q| q.gross_profit)
            };
            search_optimal_size(&mut probe, lo, hi, min_step, max_evals)
        };
        total_evals += refine_evals;

        // Re-quote at refined point if different from cached grid size
        if refined_x != best_grid_size {
            total_evals += 1;
            if let Some(rq) = quote_fn(refined_x) {
                if verify_quote_consistency(&rq, refined_x) && rq.gross_profit > valid_grid_quote.gross_profit {
                    refined_quote_candidate = Some((refined_x, rq));
                }
            }
        }
    }

    // Step 4: Pick best candidate: refined candidate if valid and strictly superior, else valid cached grid quote
    let (final_x, final_quote) = match refined_quote_candidate {
        Some((rx, rq)) => (rx, rq),
        None => (best_grid_size, valid_grid_quote),
    };

    let final_gross = (final_quote.total_out as i128) - (final_x as i128);
    let quote_valid = final_x > 0 && verify_quote_consistency(&final_quote, final_x);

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
    _refinement_sentinel_gross: i128,
    refinement_measured_quote: Option<QuoteResult>,
    deadline_hit: bool,
) -> SizeResult {
    let Some(valid_grid) = grid_quote.and_then(|q| {
        if verify_quote_consistency(&q, grid_size) {
            Some(q)
        } else {
            None
        }
    }) else {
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
    // Valid actual measured quote (even if gross == -1) MUST be accepted when it strictly improves valid grid (e.g. -100).
    let refined_candidate = if deadline_hit {
        None
    } else if let Some(rq) = refinement_measured_quote {
        if verify_quote_consistency(&rq, refinement_returned_x)
            && rq.gross_profit > valid_grid.gross_profit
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

    let final_gross = (final_quote.total_out as i128) - (final_x as i128);
    let quote_valid = final_x > 0 && verify_quote_consistency(&final_quote, final_x);

    SizeResult {
        optimal_amount_in: final_x,
        gross_profit: final_gross,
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
            amount_in: 1000,
            leg_outs: [950, 920, 900],
            total_out: 900,
            gross_profit: -100,
        };
        let grid_size = 1000;

        // Refinement timed out or failed to probe, returning sentinel -1
        let refinement_x = 500;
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

        assert_eq!(res.optimal_amount_in, 1000, "Must retain grid input 1000");
        assert_eq!(res.gross_profit, -100, "Must retain actual measured gross profit -100");
        assert_eq!(res.quote, Some(grid_quote), "Must retain exact grid quote object");
        assert!(res.quote_valid, "Valid real quote retains quote_valid = true");
    }

    #[test]
    fn test_case_1b_measured_minus_one_improves_grid_minus_100() {
        // Grid produced valid quote with gross = -100
        let grid_quote = QuoteResult {
            amount_in: 1000,
            leg_outs: [950, 920, 900],
            total_out: 900,
            gross_profit: -100,
        };
        let grid_size = 1000;

        // Refinement actually measured a real quote with gross = -1 (improves over -100)
        let refinement_x = 500;
        let refinement_sentinel = -1;
        let measured_refined_quote = QuoteResult {
            amount_in: 500,
            leg_outs: [498, 499, 499],
            total_out: 499,
            gross_profit: -1,
        };

        let res = select_best_size_with_injected_refinement(
            Some(grid_quote),
            grid_size,
            refinement_x,
            refinement_sentinel,
            Some(measured_refined_quote.clone()),
            false,
        );

        let delta_improvement = measured_refined_quote.gross_profit - (-100);
        println!(
            "Case 1B: grid_profit=-100, measured_refined_gross=-1, delta_improvement={}, chosen_in={}, chosen_profit={}",
            delta_improvement, res.optimal_amount_in, res.gross_profit
        );

        assert_eq!(delta_improvement, 99, "Improvement must be 99 units");
        assert_eq!(res.optimal_amount_in, 500, "Must accept measured refined input 500");
        assert_eq!(res.gross_profit, -1, "Must accept measured refined gross -1");
        assert_eq!(res.quote, Some(measured_refined_quote), "Must retain measured refined quote object");
        assert!(res.quote_valid, "Quote must be marked quote_valid = true");
    }

    #[test]
    fn test_case_2_zero_result_minus_one_actually_measured() {
        // A real quote with total_out = 99, amount_in = 100, gross_profit = -1
        let measured_quote = QuoteResult {
            amount_in: 100,
            leg_outs: [90, 95, 99],
            total_out: 99,
            gross_profit: -1,
        };

        assert!(verify_quote_consistency(&measured_quote, 100));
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
            leg_outs: [32, 34, 35],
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
        let diff_from_lo = (res.optimal_amount_in as i64) - (computed_lo as i64);
        println!(
            "Case 3: grid_size={}, computed_lo={}, chosen_in={}, delta_in={}, diff_from_lo={}",
            grid_size, computed_lo, res.optimal_amount_in, delta_in, diff_from_lo
        );

        assert_eq!(delta_in, 0, "Chosen amount_in must match cached grid size exactly (delta=0)");
        assert_eq!(diff_from_lo, 15, "Chosen input must differ from lo 15 by exactly 15");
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
            leg_outs: [320, 340, 350],
            total_out: 350,
            gross_profit: 50,
        };
        let diff_pos = (pos_quote.total_out as i128) - (pos_quote.amount_in as i128);
        let delta_pos = pos_quote.gross_profit - diff_pos;
        println!("Case 5A: diff_pos={}, gross={}, delta={}", diff_pos, pos_quote.gross_profit, delta_pos);
        assert_eq!(delta_pos, 0, "Positive quote arithmetic must match exactly");
        assert!(verify_quote_consistency(&pos_quote, 300));

        // Subcase 5B: Negative quote matches out - in
        let neg_quote = QuoteResult {
            amount_in: 1000,
            leg_outs: [980, 960, 950],
            total_out: 950,
            gross_profit: -50,
        };
        let diff_neg = (neg_quote.total_out as i128) - (neg_quote.amount_in as i128);
        let delta_neg = neg_quote.gross_profit - diff_neg;
        println!("Case 5B: diff_neg={}, gross={}, delta={}", diff_neg, neg_quote.gross_profit, delta_neg);
        assert_eq!(delta_neg, 0, "Negative quote arithmetic must match exactly");
        assert!(verify_quote_consistency(&neg_quote, 1000));

        // Subcase 5C: Grid returns amount_in != requested sz
        let grid_mismatched_quote = QuoteResult {
            amount_in: 150, // sz is 200!
            leg_outs: [160, 170, 180],
            total_out: 180,
            gross_profit: 30,
        };
        assert!(!verify_quote_consistency(&grid_mismatched_quote, 200), "Must reject grid amount_in != sz");

        // Subcase 5D: Grid returns total_out != leg_outs[2]
        let grid_mismatched_lastleg = QuoteResult {
            amount_in: 200,
            leg_outs: [210, 220, 230],
            total_out: 250, // total_out 250 != leg_outs[2] 230!
            gross_profit: 50,
        };
        assert!(!verify_quote_consistency(&grid_mismatched_lastleg, 200), "Must reject totalout != leg_outs[2]");

        // Subcase 5E: Grid returns zero in leg output
        let grid_zero_leg = QuoteResult {
            amount_in: 200,
            leg_outs: [210, 0, 230], // leg 1 is 0!
            total_out: 230,
            gross_profit: 30,
        };
        assert!(!verify_quote_consistency(&grid_zero_leg, 200), "Must reject zero leg output");

        // Subcase 5F: Mismatched refinement input (candidate x = 200, but quote returned in = 150)
        let mismatched_input_quote = QuoteResult {
            amount_in: 150,
            leg_outs: [160, 170, 180],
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

        // Subcase 5G: Changed/tampered profit (out - in = 10, but claimed profit = 500)
        let tampered_profit_quote = QuoteResult {
            amount_in: 200,
            leg_outs: [205, 208, 210],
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

    #[test]
    fn test_case_7_positive_refined_candidate_selected() {
        // Grid sizes [10, 50, 100]
        // Grid probe gives:
        // at 10 -> profit 2
        // at 50 -> profit 20
        // at 100 -> profit 5
        // Best grid is 50 with profit 20.
        // Golden-section search bounds around 50 will probe in [10, 100].
        // Refinement candidate at 40 gives profit 35 (strictly better than grid 20).
        let grid_sizes = [10, 50, 100];
        let res = select_best_size_fixed(
            &grid_sizes,
            |sz| {
                if sz == 10 {
                    Some(QuoteResult {
                        amount_in: 10,
                        leg_outs: [11, 11, 12],
                        total_out: 12,
                        gross_profit: 2,
                    })
                } else if sz == 50 {
                    Some(QuoteResult {
                        amount_in: 50,
                        leg_outs: [60, 65, 70],
                        total_out: 70,
                        gross_profit: 20,
                    })
                } else if sz == 100 {
                    Some(QuoteResult {
                        amount_in: 100,
                        leg_outs: [102, 104, 105],
                        total_out: 105,
                        gross_profit: 5,
                    })
                } else if sz == 44 {
                    // Golden ratio probe point
                    Some(QuoteResult {
                        amount_in: 44,
                        leg_outs: [70, 75, 80],
                        total_out: 80,
                        gross_profit: 36,
                    })
                } else if (10..=100).contains(&sz) {
                    // Parabolic profit centered near 44
                    let diff = if sz >= 44 { (sz - 44) as i128 } else { (44 - sz) as i128 };
                    let profit = 36 - diff;
                    let out = (sz as i128 + profit) as u64;
                    Some(QuoteResult {
                        amount_in: sz,
                        leg_outs: [sz + 1, sz + 2, out],
                        total_out: out,
                        gross_profit: profit,
                    })
                } else {
                    None
                }
            },
            false,
            10,
        );

        let delta_profit = res.gross_profit - 20; // 20 was best grid profit
        println!(
            "Case 7: optimal_in={}, gross_profit={}, delta_vs_grid={}, evals={}, quote_valid={}",
            res.optimal_amount_in, res.gross_profit, delta_profit, res.evals, res.quote_valid
        );

        assert!(res.quote_valid, "Selected refined quote must be valid");
        assert!(res.gross_profit > 20, "Refined profit must strictly beat grid profit 20");
        assert_eq!(res.optimal_amount_in, res.quote.as_ref().unwrap().amount_in, "Input must match quote amount_in");
        assert_eq!(res.gross_profit, (res.quote.as_ref().unwrap().total_out as i128) - (res.optimal_amount_in as i128));
    }
}
