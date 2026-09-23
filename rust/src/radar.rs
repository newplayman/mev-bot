use crate::{AtsError, Result, models::TokenId};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashMap};

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum PoolCategory {
    Mainstream,
    LongTail,
    V4Hook,
    Ramses,
    Pancake,
    PonsGraduated,
    NewPool,
}

impl PoolCategory {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Mainstream => "MAINSTREAM",
            Self::LongTail => "LONG_TAIL",
            Self::V4Hook => "V4_HOOK",
            Self::Ramses => "RAMSES",
            Self::Pancake => "PANCAKE",
            Self::PonsGraduated => "PONS_GRADUATED",
            Self::NewPool => "NEW_POOL",
        }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct PoolMetadata {
    pub pool_address: String,
    pub token0: TokenId,
    pub token1: TokenId,
    pub fee_bps: u32,
    pub tick_spacing: i32,
    pub hooks: Option<String>,
    pub decimals0: Option<u8>,
    pub decimals1: Option<u8>,
    pub category: PoolCategory,
    pub is_complete: bool,
}

impl PoolMetadata {
    #[allow(clippy::too_many_arguments)]
    pub fn new(
        pool_address: &str,
        token0: TokenId,
        token1: TokenId,
        fee_bps: u32,
        tick_spacing: i32,
        hooks: Option<String>,
        decimals0: Option<u8>,
        decimals1: Option<u8>,
        category: PoolCategory,
    ) -> Self {
        let is_complete = decimals0.is_some() && decimals1.is_some() && tick_spacing != 0;
        Self {
            pool_address: pool_address.to_lowercase(),
            token0,
            token1,
            fee_bps,
            tick_spacing,
            hooks: hooks.map(|h| h.to_lowercase()),
            decimals0,
            decimals1,
            category,
            is_complete,
        }
    }

    pub fn pair_key(&self) -> String {
        if self.token0.0 <= self.token1.0 {
            format!("{}/{}", self.token0.0, self.token1.0)
        } else {
            format!("{}/{}", self.token1.0, self.token0.0)
        }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct PoolSwapState {
    pub pool_address: String,
    pub block_number: u64,
    pub tx_hash: String,
    pub sender: String,
    pub recipient: String,
    pub sqrt_price_x96: crate::models::Amount,
    pub liquidity: u128,
    pub tick: i32,
    pub timestamp_ms: u64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct DislocationEpisode {
    pub episode_id: String,
    pub pair_key: String,
    pub pool_a: String,
    pub pool_b: String,
    pub category: PoolCategory,
    pub open_block: u64,
    pub open_tx_hash: String,
    pub t_open_ms: u64,
    pub peak_excess_bps: i64,
    pub close_block: Option<u64>,
    pub close_tx_hash: Option<String>,
    pub closer_address: Option<String>,
    pub duration_blocks: u64,
    pub q0_estimate_profit_usdg: f64,
    pub is_closed: bool,
}

#[derive(Default, Debug)]
pub struct OpportunityRadarTracker {
    pools: HashMap<String, PoolMetadata>,
    incomplete_pools_count: usize,
    block_last_swap: HashMap<String, PoolSwapState>,
    active_episodes: HashMap<String, DislocationEpisode>,
    completed_episodes: Vec<DislocationEpisode>,
}

impl OpportunityRadarTracker {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn register_pool(&mut self, meta: PoolMetadata) {
        if !meta.is_complete {
            self.incomplete_pools_count += 1;
            return;
        }
        self.pools.insert(meta.pool_address.clone(), meta);
    }

    pub fn pools_count(&self) -> usize {
        self.pools.len()
    }

    pub fn incomplete_count(&self) -> usize {
        self.incomplete_pools_count
    }

    pub fn observe_swap(&mut self, swap: PoolSwapState) {
        let pool = swap.pool_address.to_lowercase();
        if !self.pools.contains_key(&pool) {
            return;
        }
        // Block-end state tracking: always overwrites to keep the block's last swap state
        self.block_last_swap.insert(pool, swap);
    }

    /// Finalize all pool states at block boundary and track episodes
    pub fn finalize_block(&mut self, block_number: u64, block_wall_ms: u64) -> Result<()> {
        // Group pools by pair_key deterministically
        let mut pair_pools: BTreeMap<String, Vec<PoolSwapState>> = BTreeMap::new();
        for (pool, state) in &self.block_last_swap {
            if let Some(meta) = self.pools.get(pool) {
                pair_pools
                    .entry(meta.pair_key())
                    .or_default()
                    .push(state.clone());
            }
        }

        // Compare all pool pairs sharing same assets in deterministic order
        let mut evaluated_pair_keys = std::collections::HashSet::new();

        for (pair, mut states) in pair_pools {
            if states.len() < 2 {
                continue;
            }
            states.sort_by(|a, b| a.pool_address.cmp(&b.pool_address));

            for i in 0..states.len() {
                for j in (i + 1)..states.len() {
                    let s_a = &states[i];
                    let s_b = &states[j];

                    let meta_a = match self.pools.get(&s_a.pool_address) {
                        Some(m) => m,
                        None => continue,
                    };
                    let meta_b = match self.pools.get(&s_b.pool_address) {
                        Some(m) => m,
                        None => continue,
                    };

                    let (_dislocation_bps, excess_bps) =
                        Self::compute_dislocation(s_a, meta_a, s_b, meta_b)?;

                    let ep_key = if s_a.pool_address < s_b.pool_address {
                        format!("{}:{}", s_a.pool_address, s_b.pool_address)
                    } else {
                        format!("{}:{}", s_b.pool_address, s_a.pool_address)
                    };

                    evaluated_pair_keys.insert(ep_key.clone());

                    if excess_bps > 0 {
                        // Open or continue episode
                        if let Some(ep) = self.active_episodes.get_mut(&ep_key) {
                            ep.duration_blocks = block_number.saturating_sub(ep.open_block);
                            if excess_bps > ep.peak_excess_bps {
                                ep.peak_excess_bps = excess_bps;
                            }
                            // Update Q0 estimate
                            let active_liq = s_a.liquidity.min(s_b.liquidity);
                            let q0 = (excess_bps as f64 / 10000.0) * (active_liq as f64 / 1e18);
                            if q0 > ep.q0_estimate_profit_usdg {
                                ep.q0_estimate_profit_usdg = q0;
                            }
                        } else {
                            let active_liq = s_a.liquidity.min(s_b.liquidity);
                            let q0 = (excess_bps as f64 / 10000.0) * (active_liq as f64 / 1e18);
                            let cat = if meta_a.category == meta_b.category {
                                meta_a.category
                            } else if meta_a.category == PoolCategory::Mainstream
                                || meta_b.category == PoolCategory::Mainstream
                            {
                                PoolCategory::Mainstream
                            } else {
                                meta_a.category
                            };

                            let ep = DislocationEpisode {
                                episode_id: format!(
                                    "ep-{}-{}",
                                    block_number,
                                    &ep_key[..12.min(ep_key.len())]
                                ),
                                pair_key: pair.clone(),
                                pool_a: s_a.pool_address.clone(),
                                pool_b: s_b.pool_address.clone(),
                                category: cat,
                                open_block: block_number,
                                open_tx_hash: s_a.tx_hash.clone(),
                                t_open_ms: if s_a.timestamp_ms > 0 {
                                    s_a.timestamp_ms
                                } else {
                                    block_wall_ms
                                },
                                peak_excess_bps: excess_bps,
                                close_block: None,
                                close_tx_hash: None,
                                closer_address: None,
                                duration_blocks: 0,
                                q0_estimate_profit_usdg: q0,
                                is_closed: false,
                            };
                            self.active_episodes.insert(ep_key, ep);
                        }
                    } else if let Some(mut ep) = self.active_episodes.remove(&ep_key) {
                        // Close episode
                        ep.close_block = Some(block_number);
                        ep.close_tx_hash = Some(s_a.tx_hash.clone());
                        ep.closer_address = Some(s_a.sender.clone());
                        ep.duration_blocks = block_number.saturating_sub(ep.open_block);
                        ep.is_closed = true;
                        self.completed_episodes.push(ep);
                    }
                }
            }
        }

        Ok(())
    }

    /// Compute dislocation_bps = |P1 - P2| / min(P1, P2) * 10000
    /// and excess_bps = dislocation_bps - fee_hurdle_bps
    pub fn compute_dislocation(
        s_a: &PoolSwapState,
        meta_a: &PoolMetadata,
        s_b: &PoolSwapState,
        meta_b: &PoolMetadata,
    ) -> Result<(i64, i64)> {
        if s_a.sqrt_price_x96.0.is_zero() || s_b.sqrt_price_x96.0.is_zero() {
            return Err(AtsError::Config("ZERO_SQRT_PRICE"));
        }

        // P proportional to sqrtPriceX96^2
        // To prevent overflow in U256 multiplication, we convert to U512
        let p_a = crate::models::U512::from(s_a.sqrt_price_x96.0)
            * crate::models::U512::from(s_a.sqrt_price_x96.0);
        let p_b = crate::models::U512::from(s_b.sqrt_price_x96.0)
            * crate::models::U512::from(s_b.sqrt_price_x96.0);

        let (diff, min_p) = if p_a >= p_b {
            (p_a - p_b, p_b)
        } else {
            (p_b - p_a, p_a)
        };

        if min_p.is_zero() {
            return Err(AtsError::Config("MIN_PRICE_ZERO"));
        }

        // dislocation_bps = diff * 10000 / min_p
        let scaled_diff = diff * crate::models::U512::from(10000u64);
        let dislocation_u512 = scaled_diff / min_p;
        let limbs = dislocation_u512.into_limbs();
        let dislocation_bps = limbs[0] as i64;

        let fee_hurdle_bps = (meta_a.fee_bps + meta_b.fee_bps) as i64;
        let excess_bps = dislocation_bps - fee_hurdle_bps;

        Ok((dislocation_bps, excess_bps))
    }

    pub fn active_episodes(&self) -> &HashMap<String, DislocationEpisode> {
        &self.active_episodes
    }

    pub fn completed_episodes(&self) -> &[DislocationEpisode] {
        &self.completed_episodes
    }

    pub fn compute_percentiles(mut values: Vec<u64>) -> (f64, f64, f64) {
        if values.is_empty() {
            return (0.0, 0.0, 0.0);
        }
        values.sort_unstable();
        let p50 = Self::percentile_rank(&values, 0.50);
        let p90 = Self::percentile_rank(&values, 0.90);
        let p99 = Self::percentile_rank(&values, 0.99);
        (p50, p90, p99)
    }

    fn percentile_rank(sorted: &[u64], rank: f64) -> f64 {
        if sorted.is_empty() {
            return 0.0;
        }
        let k = (sorted.len() - 1) as f64 * rank;
        let f = k.floor() as usize;
        let c = k.ceil() as usize;
        if f == c {
            sorted[f] as f64
        } else {
            let d0 = sorted[f] as f64 * (c as f64 - k);
            let d1 = sorted[c] as f64 * (k - f as f64);
            d0 + d1
        }
    }

    pub fn summary_report(&self) -> serde_json::Value {
        let mut counts_by_cat: BTreeMap<String, usize> = BTreeMap::new();
        let mut durations_by_cat: BTreeMap<String, Vec<u64>> = BTreeMap::new();
        let mut closers_count: HashMap<String, usize> = HashMap::new();
        let mut all_durations: Vec<u64> = Vec::new();
        let mut profit_weighted_duration_sum = 0.0;
        let mut total_q0_profit = 0.0;

        for ep in &self.completed_episodes {
            let cat_str = ep.category.as_str().to_string();
            *counts_by_cat.entry(cat_str.clone()).or_insert(0) += 1;
            durations_by_cat
                .entry(cat_str)
                .or_default()
                .push(ep.duration_blocks);
            all_durations.push(ep.duration_blocks);

            if let Some(ref closer) = ep.closer_address {
                *closers_count.entry(closer.clone()).or_insert(0) += 1;
            }

            profit_weighted_duration_sum +=
                (ep.duration_blocks as f64) * ep.q0_estimate_profit_usdg;
            total_q0_profit += ep.q0_estimate_profit_usdg;
        }

        let (p50, p90, p99) = Self::compute_percentiles(all_durations);

        let mut top_closers: Vec<(String, usize)> = closers_count.into_iter().collect();
        top_closers.sort_by_key(|a| std::cmp::Reverse(a.1));
        top_closers.truncate(10);

        let q0_weighted_survival_blocks = if total_q0_profit > 0.0 {
            profit_weighted_duration_sum / total_q0_profit
        } else {
            0.0
        };

        serde_json::json!({
            "schema_version": "ats-opportunity-radar/1.0",
            "chain_id": 4663,
            "status": "EMPIRICAL_EPISODES_ANALYZED",
            "total_pools_tracked": self.pools.len(),
            "incomplete_pools_excluded": self.incomplete_pools_count,
            "completed_episodes_count": self.completed_episodes.len(),
            "active_episodes_count": self.active_episodes.len(),
            "episodes_by_category": counts_by_cat,
            "survival_blocks_percentiles": {
                "p50": p50,
                "p90": p90,
                "p99": p99
            },
            "q0_estimate": {
                "total_profit_proxy_usdg": total_q0_profit,
                "profit_weighted_mean_survival_blocks": q0_weighted_survival_blocks
            },
            "top_closer_addresses": top_closers.iter().map(|(addr, count)| {
                serde_json::json!({ "address": addr, "episodes_closed": count })
            }).collect::<Vec<_>>()
        })
    }
}
