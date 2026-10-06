//! rh_core: Bit-exact Rust port of AMM state tracking, pair mispricing detection,
//! and Uniswap V2 math from the live trading engine.

pub mod amm_state;
pub mod detect;
pub mod types;
pub mod v2_math;

pub use amm_state::{
    classify_log_venue, PoolState, PoolStateStore, V2_SWAP_TOPIC, V2_SYNC_TOPIC, V3_SWAP_TOPICS,
    V4_SWAP_TOPIC,
};
pub use detect::{
    judge_pair, MispriceSignal, MAX_EXCESS_BPS_DEFAULT, MIN_POOL_USD_VOLUME_DEFAULT,
};
pub use types::{
    c_pow, format_address, format_b256, normalize_token_addr, parse_address, parse_b256,
    parse_hex_float, u256_div_to_f64, u256_to_f64, LogRef, PoolId, PoolMeta, Venue, VenueKind,
    ETH_ZERO_ADDR, WETH_ADDR,
};
pub use v2_math::{
    compute_v2_amount_out, get_v2_amount_out, resolve_v2_fee, V2FeeResolution, V2FeeTable,
    V2FeeTableEntry,
};
