use ruint::aliases::{U256, U512};

pub fn get_amount0_delta(
    mut sqrt_ratio_a: U256,
    mut sqrt_ratio_b: U256,
    liquidity: u128,
    round_up: bool,
) -> U256 {
    if sqrt_ratio_a > sqrt_ratio_b {
        std::mem::swap(&mut sqrt_ratio_a, &mut sqrt_ratio_b);
    }
    if sqrt_ratio_a == U256::ZERO {
        return U256::ZERO;
    }
    let numerator1: U512 = U512::from(liquidity) << 96usize;
    let numerator2: U512 = U512::from(sqrt_ratio_b - sqrt_ratio_a);
    let num: U512 = numerator1 * numerator2;
    let step1: U512 = if round_up {
        (num + U512::from(sqrt_ratio_b) - U512::from(1)) / U512::from(sqrt_ratio_b)
    } else {
        num / U512::from(sqrt_ratio_b)
    };
    let res: U512 = if round_up {
        (step1 + U512::from(sqrt_ratio_a) - U512::from(1)) / U512::from(sqrt_ratio_a)
    } else {
        step1 / U512::from(sqrt_ratio_a)
    };
    U256::from(res)
}

pub fn get_amount1_delta(
    mut sqrt_ratio_a: U256,
    mut sqrt_ratio_b: U256,
    liquidity: u128,
    round_up: bool,
) -> U256 {
    if sqrt_ratio_a > sqrt_ratio_b {
        std::mem::swap(&mut sqrt_ratio_a, &mut sqrt_ratio_b);
    }
    let diff: U512 = U512::from(sqrt_ratio_b - sqrt_ratio_a);
    let num: U512 = U512::from(liquidity) * diff;
    let q96: U512 = U512::from(1) << 96usize;
    let res: U512 = if round_up {
        (num + q96 - U512::from(1)) >> 96usize
    } else {
        num >> 96usize
    };
    U256::from(res)
}

pub fn get_next_sqrt_price_from_input(
    sqrt_price: U256,
    liquidity: u128,
    amount_in: U256,
    zero_for_one: bool,
) -> U256 {
    if sqrt_price == U256::ZERO || liquidity == 0 {
        return sqrt_price;
    }
    if zero_for_one {
        let product: U512 = U512::from(amount_in) * U512::from(sqrt_price);
        let numerator: U512 = U512::from(liquidity) << 96usize;
        let denominator: U512 = numerator + product;
        let num: U512 = numerator * U512::from(sqrt_price);
        let res: U512 = (num + denominator - U512::from(1)) / denominator;
        U256::from(res)
    } else {
        let quotient: U512 = (U512::from(amount_in) << 96usize) / U512::from(liquidity);
        sqrt_price + U256::from(quotient)
    }
}

pub fn get_next_sqrt_price_from_output(
    sqrt_price: U256,
    liquidity: u128,
    amount_out: U256,
    zero_for_one: bool,
) -> Result<U256, &'static str> {
    if sqrt_price == U256::ZERO || liquidity == 0 {
        return Ok(sqrt_price);
    }
    if zero_for_one {
        let numerator: U512 = U512::from(liquidity) << 96usize;
        let product: U512 = U512::from(amount_out) * U512::from(sqrt_price);
        if product >= numerator {
            return Err("AMOUNT_OUT_EXCEEDS_AVAILABLE_LIQUIDITY");
        }
        let denominator: U512 = numerator - product;
        let num: U512 = numerator * U512::from(sqrt_price);
        let res: U512 = (num + denominator - U512::from(1)) / denominator;
        Ok(U256::from(res))
    } else {
        let quotient: U512 = (U512::from(amount_out) << 96usize) / U512::from(liquidity);
        if U512::from(sqrt_price) <= quotient {
            return Err("AMOUNT_OUT_EXCEEDS_AVAILABLE_LIQUIDITY");
        }
        let res: U512 = U512::from(sqrt_price) - quotient;
        Ok(U256::from(res))
    }
}

pub fn compute_swap_step(
    sqrt_price_current: U256,
    sqrt_price_target: U256,
    liquidity: u128,
    amount_remaining: U256,
    fee_pips: u32,
    zero_for_one: bool,
) -> (U256, U256, U256, U256) {
    let amount_remaining_less_fee: U512 = (U512::from(amount_remaining)
        * U512::from(1_000_000u64 - fee_pips as u64))
        / U512::from(1_000_000u64);
    let amount_remaining_less_fee: U256 = U256::from(amount_remaining_less_fee);

    let amount_in_to_target = if zero_for_one {
        get_amount0_delta(sqrt_price_target, sqrt_price_current, liquidity, true)
    } else {
        get_amount1_delta(sqrt_price_current, sqrt_price_target, liquidity, true)
    };

    if amount_remaining_less_fee >= amount_in_to_target {
        let sqrt_price_next = sqrt_price_target;
        let amount_out = if zero_for_one {
            get_amount1_delta(sqrt_price_target, sqrt_price_current, liquidity, false)
        } else {
            get_amount0_delta(sqrt_price_current, sqrt_price_target, liquidity, false)
        };
        let den = 1_000_000u64 - fee_pips as u64;
        let num: U512 = U512::from(amount_in_to_target) * U512::from(fee_pips);
        let fee_amount: U512 = if num > U512::ZERO {
            (num + U512::from(den - 1)) / U512::from(den)
        } else {
            U512::ZERO
        };
        let fee_amount: U256 = U256::from(fee_amount);
        let amount_in_used = (amount_in_to_target + fee_amount).min(amount_remaining);
        (sqrt_price_next, amount_in_used, amount_out, fee_amount)
    } else {
        let sqrt_price_next = get_next_sqrt_price_from_input(
            sqrt_price_current,
            liquidity,
            amount_remaining_less_fee,
            zero_for_one,
        );
        let amount_out = if zero_for_one {
            get_amount1_delta(sqrt_price_next, sqrt_price_current, liquidity, false)
        } else {
            get_amount0_delta(sqrt_price_current, sqrt_price_next, liquidity, false)
        };
        let amount_in_used = amount_remaining;
        let fee_amount = amount_remaining - amount_remaining_less_fee;
        (sqrt_price_next, amount_in_used, amount_out, fee_amount)
    }
}
