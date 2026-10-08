//! rh_quote: Bit-exact Rust port of the live local2 quote path from tools/shadow/local_quote.py.
#![allow(clippy::too_many_arguments, clippy::type_complexity)]

pub mod leg_quote;
pub mod prescreen;
pub mod three_leg;
pub mod tick_window;
pub mod two_leg;
pub mod types;
pub mod unsupported;

pub use leg_quote::{
    model_family, quote_leg_v2, quote_leg_v3_v4, quote_one_leg, resolve_v2_fee_quote,
    v4_calculate_swap_fee, v4_effective_fee_pips, v4_hooks_nonzero,
    v4_protocol_fee_for_direction,
};
pub use prescreen::{
    compute_net_profit_usd, is_partial_grid_interior, local_prescreen_estimate,
    partial_grid_reason, prescreen_decide, prescreen_drop_bucket, prescreen_margin_usd,
    quote_units_to_usd_signed, quote_units_to_usd_unsigned, NetProfitResult,
};
pub use three_leg::{quote_three_leg_exact, ThreeLegHopQuote, ThreeLegQuoteResult};
pub use tick_window::{clamp_tick_window, LocalTickWindow};
pub use two_leg::{
    leg_fee_fraction, local_quote_two_leg, mid_out_per_in, promising_directions,
    search_optimal_size,
};
pub use types::*;
pub use unsupported::UnsupportedV3Variants;
