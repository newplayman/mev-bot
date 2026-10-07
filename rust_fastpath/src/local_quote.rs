use crate::swapmath::compute_swap_step;
use crate::tickmath::{get_sqrt_ratio_at_tick, MAX_TICK, MIN_TICK};
use ruint::aliases::U256;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct I256 {
    pub is_neg: bool,
    pub mag: U256,
}

impl I256 {
    pub const ZERO: Self = Self {
        is_neg: false,
        mag: U256::ZERO,
    };

    pub fn from_u128(v: u128) -> Self {
        Self {
            is_neg: false,
            mag: U256::from(v),
        }
    }

    pub fn is_zero(&self) -> bool {
        self.mag == U256::ZERO
    }

    pub fn is_negative(&self) -> bool {
        self.is_neg && self.mag > U256::ZERO
    }

    pub fn add_i128(&self, delta: i128) -> Self {
        if delta >= 0 {
            self.add_u256(U256::from(delta as u128))
        } else {
            self.sub_u256(U256::from((-delta) as u128))
        }
    }

    pub fn sub_i128(&self, delta: i128) -> Self {
        if delta >= 0 {
            self.sub_u256(U256::from(delta as u128))
        } else {
            self.add_u256(U256::from((-delta) as u128))
        }
    }

    pub fn add_u256(&self, v: U256) -> Self {
        if !self.is_neg {
            Self {
                is_neg: false,
                mag: self.mag + v,
            }
        } else if v >= self.mag {
            Self {
                is_neg: false,
                mag: v - self.mag,
            }
        } else {
            Self {
                is_neg: true,
                mag: self.mag - v,
            }
        }
    }

    pub fn sub_u256(&self, v: U256) -> Self {
        if self.is_neg {
            Self {
                is_neg: true,
                mag: self.mag + v,
            }
        } else if self.mag >= v {
            Self {
                is_neg: false,
                mag: self.mag - v,
            }
        } else {
            Self {
                is_neg: true,
                mag: v - self.mag,
            }
        }
    }
}

pub struct StepLoopResult {
    pub ok: bool,
    pub reason: String,
    pub amount_out: U256,
    pub amount_out_neg: bool,
    pub ticks_crossed: usize,
    pub sqrt_price_after: U256,
}

// Keep the explicit inputs stable for Rust callers and the matching Python API.
#[allow(clippy::too_many_arguments)] // Grouping these arguments would break the established quote API.
pub fn quote_leg_v3_v4_step_loop(
    sqrt_price_x96: U256,
    tick: i32,
    liquidity: u128,
    fee_pips: u32,
    tick_spacing: Option<i32>,
    min_observed_tick: i32,
    max_observed_tick: i32,
    sorted_ticks: &[i32],
    sorted_liq_nets: &[i128],
    zero_for_one: bool,
    amount_in: U256,
    word_boundary_steps: bool,
) -> StepLoopResult {
    let mut curr_price = sqrt_price_x96;
    let mut curr_tick = tick;
    let mut curr_liq = I256::from_u128(liquidity);
    let mut rem = amount_in;
    let mut total_out = I256::ZERO;
    let mut ticks_crossed = 0usize;

    let max_iterations = if word_boundary_steps {
        if tick_spacing.is_none() || tick_spacing.unwrap() <= 0 {
            return StepLoopResult {
                ok: false,
                reason: "INVALID_TICK_SPACING".to_string(),
                amount_out: U256::ZERO,
                amount_out_neg: false,
                ticks_crossed: 0,
                sqrt_price_after: U256::ZERO,
            };
        }
        let ts = tick_spacing.unwrap() as i64;
        let max_words =
            1.max((max_observed_tick as i64 - min_observed_tick as i64) / (256 * ts) + 4);
        sorted_ticks.len() + max_words as usize + 8
    } else {
        sorted_ticks.len() + 4
    };

    let ts = tick_spacing.unwrap_or(1) as i64;
    let mut iterations = 0usize;

    while rem > U256::ZERO {
        iterations += 1;
        if iterations > max_iterations {
            return StepLoopResult {
                ok: false,
                reason: "ITERATION_CAP_EXCEEDED".to_string(),
                amount_out: U256::ZERO,
                amount_out_neg: false,
                ticks_crossed: 0,
                sqrt_price_after: U256::ZERO,
            };
        }
        if curr_tick < min_observed_tick || curr_tick > max_observed_tick {
            return StepLoopResult {
                ok: false,
                reason: "STATE_RANGE_INCOMPLETE".to_string(),
                amount_out: U256::ZERO,
                amount_out_neg: false,
                ticks_crossed: 0,
                sqrt_price_after: U256::ZERO,
            };
        }

        let idx = sorted_ticks.partition_point(|&x| x <= curr_tick);
        let step_initialized: bool;
        let next_tick: i32;

        if word_boundary_steps {
            if zero_for_one {
                let word_pos = (curr_tick as i64).div_euclid(ts) >> 8;
                let word_boundary_tick = ((word_pos * 256) * ts) as i32;
                let cand = if idx > 0 {
                    Some(sorted_ticks[idx - 1])
                } else {
                    None
                };
                if let Some(c) = cand {
                    if c >= word_boundary_tick {
                        next_tick = c;
                        step_initialized = true;
                    } else {
                        next_tick = MIN_TICK.max(word_boundary_tick);
                        step_initialized = false;
                    }
                } else {
                    next_tick = MIN_TICK.max(word_boundary_tick);
                    step_initialized = false;
                }
            } else {
                let next_comp = (curr_tick as i64).div_euclid(ts) + 1;
                let word_pos = next_comp >> 8;
                let word_boundary_tick = ((word_pos * 256 + 255) * ts) as i32;
                let cand = if idx < sorted_ticks.len() {
                    Some(sorted_ticks[idx])
                } else {
                    None
                };
                if let Some(c) = cand {
                    if c <= word_boundary_tick {
                        next_tick = c;
                        step_initialized = true;
                    } else {
                        next_tick = MAX_TICK.min(word_boundary_tick);
                        step_initialized = false;
                    }
                } else {
                    next_tick = MAX_TICK.min(word_boundary_tick);
                    step_initialized = false;
                }
            }
        } else {
            if zero_for_one {
                next_tick = if idx > 0 {
                    sorted_ticks[idx - 1]
                } else {
                    MIN_TICK.max(min_observed_tick)
                };
            } else {
                next_tick = if idx < sorted_ticks.len() {
                    sorted_ticks[idx]
                } else {
                    MAX_TICK.min(max_observed_tick)
                };
            }
            step_initialized = true;
        }

        if !(MIN_TICK..=MAX_TICK).contains(&next_tick) {
            return StepLoopResult {
                ok: false,
                reason: "TICK_OUT_OF_BOUNDS".to_string(),
                amount_out: U256::ZERO,
                amount_out_neg: false,
                ticks_crossed: 0,
                sqrt_price_after: U256::ZERO,
            };
        }
        if next_tick < min_observed_tick || next_tick > max_observed_tick {
            return StepLoopResult {
                ok: false,
                reason: "STATE_RANGE_INCOMPLETE".to_string(),
                amount_out: U256::ZERO,
                amount_out_neg: false,
                ticks_crossed: 0,
                sqrt_price_after: U256::ZERO,
            };
        }

        let next_price = match get_sqrt_ratio_at_tick(next_tick) {
            Ok(p) => p,
            Err(_) => {
                return StepLoopResult {
                    ok: false,
                    reason: "TICK_OUT_OF_BOUNDS".to_string(),
                    amount_out: U256::ZERO,
                    amount_out_neg: false,
                    ticks_crossed: 0,
                    sqrt_price_after: U256::ZERO,
                };
            }
        };

        if curr_liq.is_zero() {
            curr_price = next_price;
            if curr_price == sqrt_price_x96 && rem == amount_in {
                // first iteration no-op guard
            }
            if step_initialized {
                let liq_net = match sorted_ticks.binary_search(&next_tick) {
                    Ok(i) => sorted_liq_nets[i],
                    Err(_) => 0i128,
                };
                if zero_for_one {
                    curr_liq = curr_liq.sub_i128(liq_net);
                    curr_tick = next_tick - 1;
                } else {
                    curr_liq = curr_liq.add_i128(liq_net);
                    curr_tick = next_tick;
                }
                ticks_crossed += 1;
            } else if zero_for_one {
                curr_tick = next_tick - 1;
            } else {
                curr_tick = next_tick;
            }
            continue;
        }

        if curr_liq.is_negative() {
            let pos_liq = curr_liq.mag.as_limbs()[0] as u128
                | ((curr_liq.mag.as_limbs()[1] as u128) << 64);
            let (delta_in, delta_out) = if zero_for_one {
                (
                    crate::swapmath::get_amount0_delta(next_price, curr_price, pos_liq, false),
                    crate::swapmath::get_amount1_delta(next_price, curr_price, pos_liq, true),
                )
            } else {
                (
                    crate::swapmath::get_amount1_delta(curr_price, next_price, pos_liq, false),
                    crate::swapmath::get_amount0_delta(curr_price, next_price, pos_liq, true),
                )
            };
            rem += delta_in;
            total_out = total_out.sub_u256(delta_out);
            curr_price = next_price;

            if ((zero_for_one && next_tick <= min_observed_tick)
                || (!zero_for_one && next_tick >= max_observed_tick))
                && rem > U256::ZERO
            {
                return StepLoopResult {
                    ok: false,
                    reason: "STATE_RANGE_INCOMPLETE".to_string(),
                    amount_out: U256::ZERO,
                    amount_out_neg: false,
                    ticks_crossed: 0,
                    sqrt_price_after: U256::ZERO,
                };
            }
            if step_initialized {
                let liq_net = match sorted_ticks.binary_search(&next_tick) {
                    Ok(i) => sorted_liq_nets[i],
                    Err(_) => 0i128,
                };
                if zero_for_one {
                    curr_liq = curr_liq.sub_i128(liq_net);
                    curr_tick = next_tick - 1;
                } else {
                    curr_liq = curr_liq.add_i128(liq_net);
                    curr_tick = next_tick;
                }
                ticks_crossed += 1;
            } else if zero_for_one {
                curr_tick = next_tick - 1;
            } else {
                curr_tick = next_tick;
            }
            continue;
        }

        let pos_liq = curr_liq.mag.as_limbs()[0] as u128
            | ((curr_liq.mag.as_limbs()[1] as u128) << 64);
        let (sqrt_price_next, amount_in_used, amount_out, _fee_amount) = compute_swap_step(
            curr_price,
            next_price,
            pos_liq,
            rem,
            fee_pips,
            zero_for_one,
        );
        rem -= amount_in_used;
        total_out = total_out.add_u256(amount_out);
        curr_price = sqrt_price_next;

        if curr_price == next_price {
            if ((zero_for_one && next_tick <= min_observed_tick)
                || (!zero_for_one && next_tick >= max_observed_tick))
                && rem > U256::ZERO
            {
                return StepLoopResult {
                    ok: false,
                    reason: "STATE_RANGE_INCOMPLETE".to_string(),
                    amount_out: U256::ZERO,
                    amount_out_neg: false,
                    ticks_crossed: 0,
                    sqrt_price_after: U256::ZERO,
                };
            }
            if step_initialized {
                let liq_net = match sorted_ticks.binary_search(&next_tick) {
                    Ok(i) => sorted_liq_nets[i],
                    Err(_) => 0i128,
                };
                if zero_for_one {
                    curr_liq = curr_liq.sub_i128(liq_net);
                    curr_tick = next_tick - 1;
                } else {
                    curr_liq = curr_liq.add_i128(liq_net);
                    curr_tick = next_tick;
                }
                ticks_crossed += 1;
            } else if zero_for_one {
                curr_tick = next_tick - 1;
            } else {
                curr_tick = next_tick;
            }
        } else if amount_in_used == U256::ZERO && amount_out == U256::ZERO {
            return StepLoopResult {
                ok: false,
                reason: "NO_PROGRESS_INSUFFICIENT_LIQUIDITY".to_string(),
                amount_out: U256::ZERO,
                amount_out_neg: false,
                ticks_crossed: 0,
                sqrt_price_after: U256::ZERO,
            };
        }
    }

    StepLoopResult {
        ok: true,
        reason: "OK".to_string(),
        amount_out: total_out.mag,
        amount_out_neg: total_out.is_negative(),
        ticks_crossed,
        sqrt_price_after: curr_price,
    }
}
