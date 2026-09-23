use crate::{AtsError, Result, request::Anchor};
use ruint::{Uint, aliases::U256};
use serde::{Deserialize, Deserializer, Serialize, Serializer};
use std::collections::BTreeMap;

pub type U512 = Uint<512, 8>;

#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct Amount(pub U256);

impl Amount {
    pub fn parse(raw: &str) -> Result<Self> {
        if raw.is_empty()
            || raw.len() > 78
            || !raw.bytes().all(|b| b.is_ascii_digit())
            || (raw.len() > 1 && raw.starts_with('0'))
        {
            return Err(AtsError::Config("RAW_AMOUNT"));
        }
        U256::from_str_radix(raw, 10)
            .map(Self)
            .map_err(|_| AtsError::Config("AMOUNT_EXCEEDS_U256"))
    }

    pub fn new(v: U256) -> Result<Self> {
        Ok(Self(v))
    }

    pub fn from_u64(v: u64) -> Self {
        Self(U256::from(v))
    }

    pub fn zero() -> Self {
        Self(U256::ZERO)
    }
}

impl Serialize for Amount {
    fn serialize<S: Serializer>(&self, s: S) -> std::result::Result<S::Ok, S::Error> {
        s.serialize_str(&self.0.to_string())
    }
}

impl<'de> Deserialize<'de> for Amount {
    fn deserialize<D: Deserializer<'de>>(d: D) -> std::result::Result<Self, D::Error> {
        let s = String::deserialize(d)?;
        Self::parse(&s).map_err(serde::de::Error::custom)
    }
}

pub fn u512_to_u256(v: U512) -> Result<U256> {
    let limbs = v.into_limbs();
    if limbs[4] != 0 || limbs[5] != 0 || limbs[6] != 0 || limbs[7] != 0 {
        return Err(AtsError::Config("MATH_OVERFLOW"));
    }
    Ok(U256::from_limbs([limbs[0], limbs[1], limbs[2], limbs[3]]))
}

#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
pub struct TokenId(pub String);

impl TokenId {
    pub fn new(chain_id: u64, address: &str) -> Result<Self> {
        let addr = address.to_lowercase();
        if chain_id != 4663 {
            return Err(AtsError::Config("INVALID_CHAIN_ID"));
        }
        if (!addr.starts_with("0x")
            || addr.len() != 42
            || !addr[2..].bytes().all(|b| b.is_ascii_hexdigit()))
            && addr != "native_eth"
        {
            return Err(AtsError::Config("INVALID_TOKEN_ADDRESS"));
        }
        Ok(Self(format!("{chain_id}:{addr}")))
    }

    pub fn is_equivalent_to(&self, other: &TokenId) -> bool {
        // Strict token identity (STA-02): USDG and USDC are never equivalent. Native ETH and WETH are distinct.
        self == other
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ExactQuote {
    pub input: Amount,
    pub output: Amount,
    pub anchor: Anchor,
}

pub trait PoolAdapter: Send + Sync {
    fn fingerprint(&self) -> &str;
    fn quote_exact_input(&self, amount: &Amount, anchor: &Anchor) -> Result<ExactQuote>;
}

// Preserve contract check: UnimplementedPoolAdapter must return EXACT_AMM_AND_HOOK_ADAPTER_REQUIRED
pub struct UnimplementedPoolAdapter;
impl PoolAdapter for UnimplementedPoolAdapter {
    fn fingerprint(&self) -> &str {
        "UNSUPPORTED_NO_ECONOMIC_EVIDENCE"
    }
    fn quote_exact_input(&self, _: &Amount, _: &Anchor) -> Result<ExactQuote> {
        Err(AtsError::Unsupported("EXACT_AMM_AND_HOOK_ADAPTER_REQUIRED"))
    }
}

// --- Uniswap V3 Exact Integer Math and Pool Model ---

pub const MIN_TICK: i32 = -887272;
pub const MAX_TICK: i32 = 887272;
pub const MIN_SQRT_RATIO: u128 = 4295128739;
pub const MAX_SQRT_RATIO: &str = "1461446703485210103287273052203988822378723970342";

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct TickInfo {
    pub liquidity_gross: u128,
    pub liquidity_net: i128,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct UniswapV3Pool {
    pub address: String,
    pub token0: TokenId,
    pub token1: TokenId,
    pub fee: u32, // e.g. 500 = 0.05%, 3000 = 0.3%, 10000 = 1%
    pub tick_spacing: i32,
    pub sqrt_price_x96: Amount,
    pub tick: i32,
    pub liquidity: u128,
    pub ticks: BTreeMap<i32, TickInfo>,
    pub min_tick: i32,
    pub max_tick: i32,
}

impl UniswapV3Pool {
    #[allow(clippy::too_many_arguments)]
    pub fn new(
        address: &str,
        token0: TokenId,
        token1: TokenId,
        fee: u32,
        tick_spacing: i32,
        sqrt_price_x96: U256,
        tick: i32,
        liquidity: u128,
        min_tick: i32,
        max_tick: i32,
    ) -> Result<Self> {
        if token0 >= token1 {
            return Err(AtsError::Config("TOKEN0_MUST_BE_LESS_THAN_TOKEN1"));
        }
        if fee == 0 || fee >= 1_000_000 || tick_spacing <= 0 {
            return Err(AtsError::Config("INVALID_POOL_PARAMS"));
        }
        Ok(Self {
            address: address.to_lowercase(),
            token0,
            token1,
            fee,
            tick_spacing,
            sqrt_price_x96: Amount(sqrt_price_x96),
            tick,
            liquidity,
            ticks: BTreeMap::new(),
            min_tick,
            max_tick,
        })
    }

    pub fn apply_mint_burn(
        &mut self,
        tick_lower: i32,
        tick_upper: i32,
        amount: i128,
    ) -> Result<()> {
        if tick_lower >= tick_upper || tick_lower < MIN_TICK || tick_upper > MAX_TICK {
            return Err(AtsError::Config("INVALID_TICK_RANGE"));
        }
        let lower = self.ticks.entry(tick_lower).or_default();
        if amount >= 0 {
            lower.liquidity_gross = lower
                .liquidity_gross
                .checked_add(amount as u128)
                .ok_or(AtsError::Budget)?;
            lower.liquidity_net = lower
                .liquidity_net
                .checked_add(amount)
                .ok_or(AtsError::Budget)?;
        } else {
            let sub = (-amount) as u128;
            lower.liquidity_gross = lower
                .liquidity_gross
                .checked_sub(sub)
                .ok_or(AtsError::Budget)?;
            lower.liquidity_net = lower
                .liquidity_net
                .checked_sub(sub as i128)
                .ok_or(AtsError::Budget)?;
        }

        let upper = self.ticks.entry(tick_upper).or_default();
        if amount >= 0 {
            upper.liquidity_gross = upper
                .liquidity_gross
                .checked_add(amount as u128)
                .ok_or(AtsError::Budget)?;
            upper.liquidity_net = upper
                .liquidity_net
                .checked_sub(amount)
                .ok_or(AtsError::Budget)?;
        } else {
            let sub = (-amount) as u128;
            upper.liquidity_gross = upper
                .liquidity_gross
                .checked_sub(sub)
                .ok_or(AtsError::Budget)?;
            upper.liquidity_net = upper
                .liquidity_net
                .checked_add(sub as i128)
                .ok_or(AtsError::Budget)?;
        }

        if self.tick >= tick_lower && self.tick < tick_upper {
            if amount >= 0 {
                self.liquidity = self
                    .liquidity
                    .checked_add(amount as u128)
                    .ok_or(AtsError::Budget)?;
            } else {
                self.liquidity = self
                    .liquidity
                    .checked_sub((-amount) as u128)
                    .ok_or(AtsError::Budget)?;
            }
        }
        Ok(())
    }

    pub fn apply_swap(
        &mut self,
        _amount0: i128,
        _amount1: i128,
        sqrt_price_x96: U256,
        liquidity: u128,
        tick: i32,
    ) -> Result<()> {
        if tick < self.min_tick || tick > self.max_tick {
            return Err(AtsError::Unsupported("STATE_RANGE_INCOMPLETE"));
        }
        self.sqrt_price_x96 = Amount(sqrt_price_x96);
        self.liquidity = liquidity;
        self.tick = tick;
        Ok(())
    }

    /// Updates pool state from an on-chain event and narrows the verified loaded tick range
    /// to the single active tick interval [lower, upper] where active liquidity is guaranteed constant.
    pub fn update_state_active_tick(&mut self, sqrt_price_x96: U256, liquidity: u128, tick: i32) {
        self.sqrt_price_x96 = Amount(sqrt_price_x96);
        self.liquidity = liquidity;
        self.tick = tick;
        let ts = self.tick_spacing;
        let lower = tick.div_euclid(ts) * ts;
        let upper = lower + ts;
        self.min_tick = lower;
        self.max_tick = upper;
    }

    pub fn quote(&self, token_in: &TokenId, amount_in: &Amount) -> Result<Amount> {
        let zero_for_one = if token_in == &self.token0 {
            true
        } else if token_in == &self.token1 {
            false
        } else {
            return Err(AtsError::Config("TOKEN_NOT_IN_POOL"));
        };

        if amount_in.0 == U256::ZERO {
            return Ok(Amount(U256::ZERO));
        }

        let mut current_sqrt_price = self.sqrt_price_x96.0;
        let mut current_tick = self.tick;
        let mut current_liquidity = self.liquidity;
        let mut amount_remaining = amount_in.0;
        let mut amount_out_total = U256::ZERO;

        let q96 = U256::from(1) << 96;

        while amount_remaining > U256::ZERO {
            if current_tick < self.min_tick || current_tick > self.max_tick {
                return Err(AtsError::Unsupported("STATE_RANGE_INCOMPLETE"));
            }

            // Find next initialized tick in direction of swap
            let next_tick = if zero_for_one {
                // Moving down: find highest tick <= current_tick
                self.ticks
                    .range(..=current_tick)
                    .next_back()
                    .map(|(t, _)| *t)
                    .unwrap_or(self.min_tick)
            } else {
                // Moving up: find lowest tick > current_tick
                self.ticks
                    .range((current_tick + 1)..)
                    .next()
                    .map(|(t, _)| *t)
                    .unwrap_or(self.max_tick)
            };

            // If next tick is outside loaded range, fail with STATE_RANGE_INCOMPLETE
            if next_tick < self.min_tick || next_tick > self.max_tick {
                return Err(AtsError::Unsupported("STATE_RANGE_INCOMPLETE"));
            }

            let next_sqrt_price = get_sqrt_ratio_at_tick(next_tick)?;

            // If current_sqrt_price equals next_sqrt_price and we haven't crossed yet, cross it
            if current_sqrt_price == next_sqrt_price {
                if (zero_for_one && next_tick <= self.min_tick)
                    || (!zero_for_one && next_tick >= self.max_tick)
                {
                    return Err(AtsError::Unsupported("STATE_RANGE_INCOMPLETE"));
                }
                if let Some(tick_info) = self.ticks.get(&next_tick) {
                    if zero_for_one {
                        current_liquidity = if tick_info.liquidity_net < 0 {
                            current_liquidity
                                .checked_add((-tick_info.liquidity_net) as u128)
                                .ok_or(AtsError::Budget)?
                        } else {
                            current_liquidity
                                .checked_sub(tick_info.liquidity_net as u128)
                                .ok_or(AtsError::Budget)?
                        };
                    } else {
                        current_liquidity = if tick_info.liquidity_net >= 0 {
                            current_liquidity
                                .checked_add(tick_info.liquidity_net as u128)
                                .ok_or(AtsError::Budget)?
                        } else {
                            current_liquidity
                                .checked_sub((-tick_info.liquidity_net) as u128)
                                .ok_or(AtsError::Budget)?
                        };
                    }
                }
                current_tick = if zero_for_one {
                    next_tick - 1
                } else {
                    next_tick
                };
                continue;
            }

            if current_liquidity == 0 {
                // Zero-liquidity crossing: advance price to next_sqrt_price and cross the tick
                current_sqrt_price = next_sqrt_price;
                if (zero_for_one && next_tick <= self.min_tick)
                    || (!zero_for_one && next_tick >= self.max_tick)
                {
                    return Err(AtsError::Unsupported("STATE_RANGE_INCOMPLETE"));
                }
                if let Some(tick_info) = self.ticks.get(&next_tick) {
                    if zero_for_one {
                        current_liquidity = if tick_info.liquidity_net < 0 {
                            current_liquidity
                                .checked_add((-tick_info.liquidity_net) as u128)
                                .ok_or(AtsError::Budget)?
                        } else {
                            current_liquidity
                                .checked_sub(tick_info.liquidity_net as u128)
                                .ok_or(AtsError::Budget)?
                        };
                        current_tick = next_tick - 1;
                    } else {
                        current_liquidity = if tick_info.liquidity_net >= 0 {
                            current_liquidity
                                .checked_add(tick_info.liquidity_net as u128)
                                .ok_or(AtsError::Budget)?
                        } else {
                            current_liquidity
                                .checked_sub((-tick_info.liquidity_net) as u128)
                                .ok_or(AtsError::Budget)?
                        };
                        current_tick = next_tick;
                    }
                } else {
                    return Err(AtsError::Unsupported("STATE_RANGE_INCOMPLETE"));
                }
                continue;
            }

            // Step swap with current liquidity
            let (next_price, step_in, step_out) = compute_swap_step(
                current_sqrt_price,
                next_sqrt_price,
                current_liquidity,
                amount_remaining,
                self.fee,
                zero_for_one,
                q96,
            )?;

            amount_remaining = amount_remaining
                .checked_sub(step_in)
                .ok_or(AtsError::Budget)?;
            amount_out_total = amount_out_total
                .checked_add(step_out)
                .ok_or(AtsError::Budget)?;
            current_sqrt_price = next_price;

            if current_sqrt_price == next_sqrt_price {
                // Crossed tick
                if ((zero_for_one && next_tick <= self.min_tick)
                    || (!zero_for_one && next_tick >= self.max_tick))
                    && amount_remaining > U256::ZERO
                {
                    return Err(AtsError::Unsupported("STATE_RANGE_INCOMPLETE"));
                }
                if let Some(tick_info) = self.ticks.get(&next_tick) {
                    if zero_for_one {
                        current_liquidity = if tick_info.liquidity_net < 0 {
                            current_liquidity
                                .checked_add((-tick_info.liquidity_net) as u128)
                                .ok_or(AtsError::Budget)?
                        } else {
                            current_liquidity
                                .checked_sub(tick_info.liquidity_net as u128)
                                .ok_or(AtsError::Budget)?
                        };
                        current_tick = next_tick - 1;
                    } else {
                        current_liquidity = if tick_info.liquidity_net >= 0 {
                            current_liquidity
                                .checked_add(tick_info.liquidity_net as u128)
                                .ok_or(AtsError::Budget)?
                        } else {
                            current_liquidity
                                .checked_sub((-tick_info.liquidity_net) as u128)
                                .ok_or(AtsError::Budget)?
                        };
                        current_tick = next_tick;
                    }
                } else {
                    current_tick = if zero_for_one {
                        next_tick - 1
                    } else {
                        next_tick
                    };
                }
            } else {
                current_tick = get_tick_at_sqrt_ratio(current_sqrt_price)?;
            }
        }

        Ok(Amount(amount_out_total))
    }
}

// --- Uniswap V4 Pool Key and Model ---

#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub struct PoolKey {
    pub currency0: TokenId,
    pub currency1: TokenId,
    pub fee: u32,
    pub tick_spacing: i32,
    pub hooks: String, // 20-byte hex address
}

impl PoolKey {
    pub fn compute_pool_id(&self) -> String {
        use sha2::{Digest, Sha256};
        let material = format!(
            "{}:{}:{}:{}:{}",
            self.currency0.0.to_lowercase(),
            self.currency1.0.to_lowercase(),
            self.fee,
            self.tick_spacing,
            self.hooks.to_lowercase()
        );
        format!("0x{}", hex::encode(Sha256::digest(material.as_bytes())))
    }

    pub fn is_plain(&self) -> bool {
        self.hooks.to_lowercase() == "0x0000000000000000000000000000000000000000"
            || self.hooks == "0x"
            || self.hooks.is_empty()
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct UniswapV4Pool {
    pub manager: String,
    pub pool_id: String,
    pub key: PoolKey,
    pub pool: UniswapV3Pool,
}

impl UniswapV4Pool {
    pub fn new(manager: &str, key: PoolKey, pool: UniswapV3Pool) -> Result<Self> {
        // Strongly validate PoolKey token/fee/tick_spacing against the inner model
        if key.currency0 != pool.token0
            || key.currency1 != pool.token1
            || key.fee != pool.fee
            || key.tick_spacing != pool.tick_spacing
        {
            return Err(AtsError::Config("POOL_KEY_MODEL_MISMATCH"));
        }
        let pool_id = key.compute_pool_id();
        Ok(Self {
            manager: manager.to_string(),
            pool_id,
            key,
            pool,
        })
    }

    pub fn is_plain(&self) -> bool {
        self.key.is_plain()
    }

    pub fn conflict_identity(&self) -> String {
        format!(
            "{}:{}",
            self.manager.to_lowercase(),
            self.pool_id.to_lowercase()
        )
    }

    pub fn quote(&self, token_in: &TokenId, amount_in: &Amount) -> Result<Amount> {
        let is_plain =
            self.key.hooks.to_lowercase() == "0x0000000000000000000000000000000000000000";
        if !is_plain {
            // Strictly reject all nonzero hooks: no authorization bypass boolean exists
            return Err(AtsError::Unsupported("HOOK_UNMODELED"));
        }
        self.pool.quote(token_in, amount_in)
    }
}

// --- Venue and Ramses/Fables Adapters ---

pub struct RamsesAdapter {
    pub verified_codehash: String,
}

impl RamsesAdapter {
    pub fn new(codehash: &str) -> Self {
        Self {
            verified_codehash: codehash.to_lowercase(),
        }
    }

    pub fn verify(&self, actual_codehash: &str) -> Result<()> {
        if actual_codehash.to_lowercase() != self.verified_codehash {
            return Err(AtsError::Unsupported("RAMSES_UNVERIFIED_FINGERPRINT"));
        }
        Ok(())
    }
}

// --- Cycle Definition and Execution ---

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct SwapHop {
    pub pool_address: String,
    pub venue: String,
    pub token_in: TokenId,
    pub token_out: TokenId,
    pub fee: u32,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub conflict_id: Option<String>,
}

impl SwapHop {
    pub fn new(
        pool_address: impl Into<String>,
        venue: impl Into<String>,
        token_in: TokenId,
        token_out: TokenId,
        fee: u32,
    ) -> Self {
        Self {
            pool_address: pool_address.into(),
            venue: venue.into(),
            token_in,
            token_out,
            fee,
            conflict_id: None,
        }
    }

    pub fn with_conflict_id(mut self, conflict_id: impl Into<String>) -> Self {
        self.conflict_id = Some(conflict_id.into());
        self
    }

    /// Returns the liquidity conflict identity for this hop.
    ///
    /// # Liquidity Domain Contract:
    /// - If `conflict_id` is explicitly set, it overrides `pool_address`. Hops, proxies, or aliases
    ///   that share the same underlying liquidity domain MUST explicitly provide the same `conflict_id`
    ///   so that cycle route validation detects duplicate pool collisions (`CYCLE_CONTAINS_DUPLICATE_POOL`)
    ///   and canonical route hashing identifies domain equivalence.
    /// - If `conflict_id` is `None`, this defaults to `&self.pool_address`. Distinct pool addresses are
    ///   strictly treated as separate liquidity domains; the system never pretends different pool addresses
    ///   are the same domain without an explicit `conflict_id`.
    pub fn conflict_identity(&self) -> &str {
        self.conflict_id.as_deref().unwrap_or(&self.pool_address)
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct CycleRoute {
    pub hops: Vec<SwapHop>,
    pub base_token: TokenId,
}

impl CycleRoute {
    pub fn validate(&self) -> Result<()> {
        if self.hops.len() != 2 && self.hops.len() != 3 {
            return Err(AtsError::Config("CYCLE_MUST_BE_2_OR_3_HOPS"));
        }
        if self.hops[0].token_in != self.base_token {
            return Err(AtsError::Config("CYCLE_START_TOKEN_MISMATCH"));
        }
        if self.hops.last().unwrap().token_out != self.base_token {
            return Err(AtsError::Config("CYCLE_END_TOKEN_MISMATCH"));
        }
        for i in 0..self.hops.len() - 1 {
            if self.hops[i].token_out != self.hops[i + 1].token_in {
                return Err(AtsError::Config("CYCLE_TOKEN_CONTINUITY_BROKEN"));
            }
        }
        // Liquidity domain collision check: no repeated conflict identity
        let mut pools = std::collections::BTreeSet::new();
        for hop in &self.hops {
            if !pools.insert(hop.conflict_identity().to_lowercase()) {
                return Err(AtsError::Config("CYCLE_CONTAINS_DUPLICATE_POOL"));
            }
        }
        Ok(())
    }

    pub fn route_hash(&self) -> String {
        use sha2::{Digest, Sha256};
        let mut hasher = Sha256::new();
        hasher.update(b"ats-canonical-route/v2");
        for hop in &self.hops {
            hasher.update(hop.conflict_identity().to_ascii_lowercase().as_bytes());
            hasher.update(hop.token_in.0.to_ascii_lowercase().as_bytes());
            hasher.update(hop.token_out.0.to_ascii_lowercase().as_bytes());
            hasher.update(hop.fee.to_be_bytes());
        }
        hex::encode(hasher.finalize())
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct CycleQuote {
    pub route_hash: String,
    pub base_token: TokenId,
    pub amount_in: Amount,
    pub amount_out: Amount,
    pub is_profitable: bool,
    pub gross_profit_raw: String,
    pub gas_cost_raw: String,
    pub net_profit_raw: String,
    pub evidence_grade: &'static str,
}

pub const SIZE_GRID: [u64; 7] = [25, 50, 100, 200, 300, 500, 1000];

// --- Exact Math Functions ---

pub fn get_sqrt_ratio_at_tick(tick: i32) -> Result<U256> {
    if !(MIN_TICK..=MAX_TICK).contains(&tick) {
        return Err(AtsError::Config("TICK_OUT_OF_BOUNDS"));
    }
    let abs_tick = tick.unsigned_abs();
    let mut ratio = if (abs_tick & 0x1) != 0 {
        U256::from_str_radix("fffcb933bd6fad37aa2d162d1a594001", 16).unwrap()
    } else {
        U256::from(1) << 128
    };

    if (abs_tick & 0x2) != 0 {
        ratio = mul_shift(
            ratio,
            U256::from_str_radix("fff97272373d413259a46990580e213a", 16).unwrap(),
        )?;
    }
    if (abs_tick & 0x4) != 0 {
        ratio = mul_shift(
            ratio,
            U256::from_str_radix("fff2e50f5f656932ef12357cf3c7fdcc", 16).unwrap(),
        )?;
    }
    if (abs_tick & 0x8) != 0 {
        ratio = mul_shift(
            ratio,
            U256::from_str_radix("ffe5caca7e10e4e61c3624eaa0941cd0", 16).unwrap(),
        )?;
    }
    if (abs_tick & 0x10) != 0 {
        ratio = mul_shift(
            ratio,
            U256::from_str_radix("ffcb9843d60f6159c9db58835c926644", 16).unwrap(),
        )?;
    }
    if (abs_tick & 0x20) != 0 {
        ratio = mul_shift(
            ratio,
            U256::from_str_radix("ff973b41fa98c081472e6896dfb254c0", 16).unwrap(),
        )?;
    }
    if (abs_tick & 0x40) != 0 {
        ratio = mul_shift(
            ratio,
            U256::from_str_radix("ff2ea16466c96a3843ec78b326b52861", 16).unwrap(),
        )?;
    }
    if (abs_tick & 0x80) != 0 {
        ratio = mul_shift(
            ratio,
            U256::from_str_radix("fe5dee046a99a2a811c461f1969c3053", 16).unwrap(),
        )?;
    }
    if (abs_tick & 0x100) != 0 {
        ratio = mul_shift(
            ratio,
            U256::from_str_radix("fcbe86c7900a88aedcffc83b479aa3a4", 16).unwrap(),
        )?;
    }
    if (abs_tick & 0x200) != 0 {
        ratio = mul_shift(
            ratio,
            U256::from_str_radix("f987a7253ac413176f2b074cf7815e54", 16).unwrap(),
        )?;
    }
    if (abs_tick & 0x400) != 0 {
        ratio = mul_shift(
            ratio,
            U256::from_str_radix("f3392b0822b70005940c7a398e4b70f3", 16).unwrap(),
        )?;
    }
    if (abs_tick & 0x800) != 0 {
        ratio = mul_shift(
            ratio,
            U256::from_str_radix("e7159475a2c29b7443b29c7fa6e889d9", 16).unwrap(),
        )?;
    }
    if (abs_tick & 0x1000) != 0 {
        ratio = mul_shift(
            ratio,
            U256::from_str_radix("d097f3bdfd2022b8845ad8f792aa5825", 16).unwrap(),
        )?;
    }
    if (abs_tick & 0x2000) != 0 {
        ratio = mul_shift(
            ratio,
            U256::from_str_radix("a9f746462d870fdf8a65dc1f90e061e5", 16).unwrap(),
        )?;
    }
    if (abs_tick & 0x4000) != 0 {
        ratio = mul_shift(
            ratio,
            U256::from_str_radix("70d869a156d2a1b890bb3df62baf32f7", 16).unwrap(),
        )?;
    }
    if (abs_tick & 0x8000) != 0 {
        ratio = mul_shift(
            ratio,
            U256::from_str_radix("31be135f97d08fd981231505542fcfa6", 16).unwrap(),
        )?;
    }
    if (abs_tick & 0x10000) != 0 {
        ratio = mul_shift(
            ratio,
            U256::from_str_radix("9aa508b5b7a84e1c677de54f3e99bc9", 16).unwrap(),
        )?;
    }
    if (abs_tick & 0x20000) != 0 {
        ratio = mul_shift(
            ratio,
            U256::from_str_radix("5d6af8dedb81196699c329225ee604", 16).unwrap(),
        )?;
    }
    if (abs_tick & 0x40000) != 0 {
        ratio = mul_shift(
            ratio,
            U256::from_str_radix("2216e584f5fa1ea926041bedfe98", 16).unwrap(),
        )?;
    }
    if (abs_tick & 0x80000) != 0 {
        ratio = mul_shift(
            ratio,
            U256::from_str_radix("48a170391f7dc42444e8fa2", 16).unwrap(),
        )?;
    }

    if tick > 0 {
        let max_u256 = U512::from(U256::MAX);
        let ratio_512 = U512::from(ratio);
        let inverted = max_u256 / ratio_512;
        ratio = u512_to_u256(inverted)?;
    }

    // Shift to 96-bit precision: ratio is currently 128-bit.
    // Canonical Uniswap V3 rounding: sqrtRatioX96 = (ratio >> 32) + (ratio % (1 << 32) == 0 ? 0 : 1)
    let round_up = if (ratio & ((U256::from(1) << 32) - U256::from(1))) > U256::ZERO {
        U256::from(1)
    } else {
        U256::ZERO
    };
    let sqrt_price_x96 = (ratio >> 32) + round_up;
    Ok(sqrt_price_x96)
}

fn mul_shift(a: U256, b: U256) -> Result<U256> {
    let a512 = U512::from(a);
    let b512 = U512::from(b);
    let prod = (a512 * b512) >> 128;
    u512_to_u256(prod)
}

pub fn get_tick_at_sqrt_ratio(sqrt_price_x96: U256) -> Result<i32> {
    if sqrt_price_x96 < U256::from(MIN_SQRT_RATIO) {
        return Err(AtsError::Config("SQRT_PRICE_TOO_LOW"));
    }
    // Binary search over [MIN_TICK, MAX_TICK]
    let mut low = MIN_TICK;
    let mut high = MAX_TICK;
    while low <= high {
        let mid = (low + high) / 2;
        let mid_ratio = get_sqrt_ratio_at_tick(mid)?;
        if mid_ratio <= sqrt_price_x96 {
            let next_ratio = get_sqrt_ratio_at_tick(mid + 1)?;
            if sqrt_price_x96 < next_ratio {
                return Ok(mid);
            }
            low = mid + 1;
        } else {
            high = mid - 1;
        }
    }
    Ok(low)
}

/// Compute Q0 relative price difference in basis points between two pool sqrt prices.
/// Uses exact squared price arithmetic: |P1 - P2| / P1 = |s1^2 - s2^2| / s1^2.
/// Returns floating-point bps with micro-bps precision, avoiding premature truncation to integer bps.
pub fn compute_q0_dislocation_bps(s1: U256, s2: U256) -> f64 {
    if s1 == U256::ZERO {
        return 0.0;
    }
    let s1_512 = U512::from(s1);
    let s2_512 = U512::from(s2);
    let p1 = s1_512 * s1_512;
    let p2 = s2_512 * s2_512;
    let diff = if p1 > p2 { p1 - p2 } else { p2 - p1 };
    let micro_bps = (diff * U512::from(10_000_000_000u64)) / p1;
    micro_bps.to::<u128>() as f64 / 1_000_000.0
}

pub fn compute_swap_step(
    sqrt_price_current_x96: U256,
    sqrt_price_target_x96: U256,
    liquidity: u128,
    amount_remaining: U256,
    fee_pips: u32,
    zero_for_one: bool,
    q96: U256,
) -> Result<(U256, U256, U256)> {
    let remaining_less_fee_512 =
        (U512::from(amount_remaining) * U512::from(1_000_000 - fee_pips)) / U512::from(1_000_000);
    let amount_remaining_less_fee = u512_to_u256(remaining_less_fee_512)?;

    let amount_in_to_target = if zero_for_one {
        get_amount0_delta(
            sqrt_price_target_x96,
            sqrt_price_current_x96,
            liquidity,
            true,
            q96,
        )?
    } else {
        get_amount1_delta(
            sqrt_price_current_x96,
            sqrt_price_target_x96,
            liquidity,
            true,
            q96,
        )?
    };

    if amount_remaining_less_fee >= amount_in_to_target {
        let amount_out = if zero_for_one {
            get_amount1_delta(
                sqrt_price_target_x96,
                sqrt_price_current_x96,
                liquidity,
                false,
                q96,
            )?
        } else {
            get_amount0_delta(
                sqrt_price_current_x96,
                sqrt_price_target_x96,
                liquidity,
                false,
                q96,
            )?
        };
        // Fee on amount_in_to_target with ceiling division
        let num = U512::from(amount_in_to_target) * U512::from(fee_pips);
        let den = U512::from(1_000_000 - fee_pips);
        let fee_512 = if num == U512::ZERO {
            U512::ZERO
        } else {
            (num + den - U512::from(1)) / den
        };
        let fee_amount = u512_to_u256(fee_512)?;
        let amount_in_used = amount_in_to_target
            .checked_add(fee_amount)
            .ok_or(AtsError::Budget)?;
        Ok((
            sqrt_price_target_x96,
            amount_in_used.min(amount_remaining),
            amount_out,
        ))
    } else {
        let next_price = get_next_sqrt_price_from_input(
            sqrt_price_current_x96,
            liquidity,
            amount_remaining_less_fee,
            zero_for_one,
            q96,
        )?;
        let amount_out = if zero_for_one {
            get_amount1_delta(next_price, sqrt_price_current_x96, liquidity, false, q96)?
        } else {
            get_amount0_delta(sqrt_price_current_x96, next_price, liquidity, false, q96)?
        };
        Ok((next_price, amount_remaining, amount_out))
    }
}

pub fn get_amount0_delta(
    sqrt_ratio_a_x96: U256,
    sqrt_ratio_b_x96: U256,
    liquidity: u128,
    round_up: bool,
    _q96: U256,
) -> Result<U256> {
    let (sqrt_lower, sqrt_upper) = if sqrt_ratio_a_x96 < sqrt_ratio_b_x96 {
        (sqrt_ratio_a_x96, sqrt_ratio_b_x96)
    } else {
        (sqrt_ratio_b_x96, sqrt_ratio_a_x96)
    };
    if sqrt_lower == U256::ZERO {
        return Err(AtsError::Config("PRICE_ZERO"));
    }

    let diff = sqrt_upper.checked_sub(sqrt_lower).ok_or(AtsError::Budget)?;
    let num = (U512::from(liquidity) * U512::from(diff)) << 96;
    let den = U512::from(sqrt_lower) * U512::from(sqrt_upper);

    let res = if round_up {
        (num + den - U512::from(1)) / den
    } else {
        num / den
    };
    u512_to_u256(res)
}

pub fn get_amount1_delta(
    sqrt_ratio_a_x96: U256,
    sqrt_ratio_b_x96: U256,
    liquidity: u128,
    round_up: bool,
    q96: U256,
) -> Result<U256> {
    let (sqrt_lower, sqrt_upper) = if sqrt_ratio_a_x96 < sqrt_ratio_b_x96 {
        (sqrt_ratio_a_x96, sqrt_ratio_b_x96)
    } else {
        (sqrt_ratio_b_x96, sqrt_ratio_a_x96)
    };
    let diff = sqrt_upper.checked_sub(sqrt_lower).ok_or(AtsError::Budget)?;
    let prod = U512::from(liquidity) * U512::from(diff);
    let den = U512::from(q96);

    let res = if round_up {
        (prod + den - U512::from(1)) / den
    } else {
        prod / den
    };
    u512_to_u256(res)
}

pub fn get_next_sqrt_price_from_input(
    sqrt_p_x96: U256,
    liquidity: u128,
    amount_in: U256,
    zero_for_one: bool,
    q96: U256,
) -> Result<U256> {
    if zero_for_one {
        // Price decreases: sqrt_next = (L * sqrt_p * 2^96) / (L * 2^96 + amount_in * sqrt_p)
        let num = (U512::from(liquidity) * U512::from(sqrt_p_x96)) << 96;
        let den = (U512::from(liquidity) << 96) + (U512::from(amount_in) * U512::from(sqrt_p_x96));
        let res = (num + den - U512::from(1)) / den; // round up
        u512_to_u256(res)
    } else {
        // Price increases: sqrt_next = sqrt_p + (amount_in * 2^96 / L)
        let quot = (U512::from(amount_in) * U512::from(q96)) / U512::from(liquidity);
        let quot_256 = u512_to_u256(quot)?;
        sqrt_p_x96.checked_add(quot_256).ok_or(AtsError::Budget)
    }
}
