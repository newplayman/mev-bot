use ruint::aliases::{U256, U512};

pub const MIN_TICK: i32 = -887272;
pub const MAX_TICK: i32 = 887272;
pub const MIN_SQRT_RATIO: U256 = U256::from_limbs([0x1000276a3, 0, 0, 0]);
pub const MAX_SQRT_RATIO: U256 =
    U256::from_limbs([0x5d951d5263988d26, 0xefd1fc6a50648849, 0xfffd8963, 0]);

const C_SUB: U256 = U256::from_limbs([0x5af012a19d003aaa, 0x28f6481ab7f045a, 0, 0]);
const C_ADD: U256 = U256::from_limbs([0x455e260799a0632f, 0xdb2df09e81959a81, 0, 0]);
const C_MUL: U256 = U256::from_limbs([0xa301d71055774c85, 0x3627, 0, 0]);

const LADDER_CONSTANTS: [U256; 20] = [
    U256::from_limbs([0xaa2d162d1a594001, 0xfffcb933bd6fad37, 0, 0]),
    U256::from_limbs([0x59a46990580e213a, 0xfff97272373d4132, 0, 0]),
    U256::from_limbs([0xef12357cf3c7fdcc, 0xfff2e50f5f656932, 0, 0]),
    U256::from_limbs([0x1c3624eaa0941cd0, 0xffe5caca7e10e4e6, 0, 0]),
    U256::from_limbs([0xc9db58835c926644, 0xffcb9843d60f6159, 0, 0]),
    U256::from_limbs([0x472e6896dfb254c0, 0xff973b41fa98c081, 0, 0]),
    U256::from_limbs([0x43ec78b326b52861, 0xff2ea16466c96a38, 0, 0]),
    U256::from_limbs([0x11c461f1969c3053, 0xfe5dee046a99a2a8, 0, 0]),
    U256::from_limbs([0xdcffc83b479aa3a4, 0xfcbe86c7900a88ae, 0, 0]),
    U256::from_limbs([0x6f2b074cf7815e54, 0xf987a7253ac41317, 0, 0]),
    U256::from_limbs([0x940c7a398e4b70f3, 0xf3392b0822b70005, 0, 0]),
    U256::from_limbs([0x43b29c7fa6e889d9, 0xe7159475a2c29b74, 0, 0]),
    U256::from_limbs([0x845ad8f792aa5825, 0xd097f3bdfd2022b8, 0, 0]),
    U256::from_limbs([0x8a65dc1f90e061e5, 0xa9f746462d870fdf, 0, 0]),
    U256::from_limbs([0x90bb3df62baf32f7, 0x70d869a156d2a1b8, 0, 0]),
    U256::from_limbs([0x81231505542fcfa6, 0x31be135f97d08fd9, 0, 0]),
    U256::from_limbs([0xc677de54f3e99bc9, 0x09aa508b5b7a84e1, 0, 0]),
    U256::from_limbs([0x6699c329225ee604, 0x005d6af8dedb8119, 0, 0]),
    U256::from_limbs([0x1ea926041bedfe98, 0x00002216e584f5fa, 0, 0]),
    U256::from_limbs([0x91f7dc42444e8fa2, 0x00000000048a1703, 0, 0]),
];

#[inline(always)]
fn mul_shift_128(a: U256, b: U256) -> U256 {
    let prod = U512::from(a) * U512::from(b);
    let shifted: U512 = prod >> 128usize;
    U256::from(shifted)
}

pub fn get_sqrt_ratio_at_tick(tick: i32) -> Result<U256, String> {
    if !(MIN_TICK..=MAX_TICK).contains(&tick) {
        return Err(format!("TICK_OUT_OF_BOUNDS: {tick}"));
    }
    let abs_tick = tick.unsigned_abs();
    let mut ratio = if (abs_tick & 0x1) != 0 {
        LADDER_CONSTANTS[0]
    } else {
        U256::from(1) << 128usize
    };

    for (i, constant) in LADDER_CONSTANTS.iter().enumerate().skip(1) {
        if (abs_tick & (1 << i)) != 0 {
            ratio = mul_shift_128(ratio, *constant);
        }
    }

    if tick > 0 {
        ratio = U256::MAX / ratio;
    }

    let round_up = if (ratio & U256::from(0xFFFFFFFFu64)) > U256::ZERO {
        U256::from(1)
    } else {
        U256::ZERO
    };
    Ok((ratio >> 32usize) + round_up)
}

pub fn get_tick_at_sqrt_ratio(sqrt_price_x96: U256) -> Result<i32, String> {
    if sqrt_price_x96 < MIN_SQRT_RATIO || sqrt_price_x96 >= MAX_SQRT_RATIO {
        return Err(format!("SQRT_RATIO_OUT_OF_BOUNDS: {sqrt_price_x96}"));
    }

    let ratio: U256 = sqrt_price_x96 << 32usize;
    let msb = ratio.bit_len() - 1;

    let r = if msb >= 128 {
        ratio >> (msb - 127)
    } else {
        ratio << (127 - msb)
    };

    let mut log_2: i128 = ((msb as i64 - 128) as i128) << 64;
    let mut r = r;

    for shift in (50..=63).rev() {
        r = mul_shift_127(r, r);
        let f = (r >> 128usize).as_limbs()[0] as i128;
        log_2 |= f << shift;
        r >>= f as usize;
    }

    let tick_low = if log_2 >= 0 {
        let log_sqrt = U256::from(log_2 as u128) * C_MUL;
        if log_sqrt >= C_SUB {
            let diff: U256 = log_sqrt - C_SUB;
            (diff >> 128usize).as_limbs()[0] as i64
        } else {
            let diff: U256 = C_SUB - log_sqrt;
            let has_rem = (diff.as_limbs()[0] | diff.as_limbs()[1]) != 0;
            let q = (diff >> 128usize).as_limbs()[0] as i64;
            if has_rem {
                -(q + 1)
            } else {
                -q
            }
        }
    } else {
        let log_sqrt_abs = U256::from((-log_2) as u128) * C_MUL;
        let sum: U256 = log_sqrt_abs + C_SUB;
        let has_rem = (sum.as_limbs()[0] | sum.as_limbs()[1]) != 0;
        let q = (sum >> 128usize).as_limbs()[0] as i64;
        if has_rem {
            -(q + 1)
        } else {
            -q
        }
    } as i32;

    let tick_hi = if log_2 >= 0 {
        let log_sqrt = U256::from(log_2 as u128) * C_MUL;
        let sum: U256 = log_sqrt + C_ADD;
        (sum >> 128usize).as_limbs()[0] as i64
    } else {
        let log_sqrt_abs = U256::from((-log_2) as u128) * C_MUL;
        if C_ADD >= log_sqrt_abs {
            let diff: U256 = C_ADD - log_sqrt_abs;
            (diff >> 128usize).as_limbs()[0] as i64
        } else {
            let diff: U256 = log_sqrt_abs - C_ADD;
            let has_rem = (diff.as_limbs()[0] | diff.as_limbs()[1]) != 0;
            let q = (diff >> 128usize).as_limbs()[0] as i64;
            if has_rem {
                -(q + 1)
            } else {
                -q
            }
        }
    } as i32;

    if tick_low == tick_hi {
        return Ok(tick_low);
    }
    if get_sqrt_ratio_at_tick(tick_hi)? <= sqrt_price_x96 {
        return Ok(tick_hi);
    }
    Ok(tick_low)
}

#[inline(always)]
fn mul_shift_127(a: U256, b: U256) -> U256 {
    let prod = U512::from(a) * U512::from(b);
    let shifted: U512 = prod >> 127usize;
    U256::from(shifted)
}
