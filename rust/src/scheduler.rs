use crate::{AtsError, Result, models::Amount};
use ruint::aliases::U256;
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;

pub const CAPITAL_LEVELS: [u64; 4] = [100, 300, 500, 1000];
pub const LOCK_SCENARIOS_MS: [u64; 3] = [1000, 3000, 10000];

#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
pub struct SemanticEpisodeKey {
    pub run_id: String,
    pub block_number: u64,
    pub route_hash_prefix: String,
    pub size_units: u64,
}

impl SemanticEpisodeKey {
    pub fn new(run_id: &str, block_number: u64, route_hash: &str, size_units: u64) -> Self {
        let prefix = if route_hash.len() > 10 {
            route_hash[..10].to_string()
        } else {
            route_hash.to_string()
        };
        Self {
            run_id: run_id.to_string(),
            block_number,
            route_hash_prefix: prefix,
            size_units,
        }
    }

    pub fn to_key_string(&self) -> String {
        format!(
            "{}:{}:{}:{}",
            self.run_id, self.block_number, self.route_hash_prefix, self.size_units
        )
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ScheduledEvent {
    pub event_id: String,
    pub episode_id: String,
    pub amount_in: Amount,
    pub selected_at_ms: u64,
    pub release_at_ms: u64,
    pub scenario_only: bool,
    pub pool_conflict: bool,
    pub self_impact: bool,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct CapitalReport {
    pub base_token: String,
    pub initial_capital: Amount,
    pub scheduled_turnover: Option<f64>,
    pub idle_fraction: Option<f64>,
    pub time_to_flat_ms: Option<u64>,
    pub scheduled_count: u64,
    pub conflict_count: u64,
    pub live_pnl: Option<String>,
    pub status: &'static str,
}

// A constrained capital SCENARIO, not a counterfactual market simulator or live PnL.
pub struct CapitalScheduler {
    pub base_token: String,
    capital: U256,
    locked_until_ms: u64,
    locked_pools: std::collections::BTreeMap<String, u64>,
    episodes: BTreeSet<String>,
    pub scheduled_input: U256,
    pub selected: u64,
    total_locked_ms: u64,
    events: Vec<ScheduledEvent>,
    conflict_count: u64,
    last_lock_duration_ms: u64,
}

impl CapitalScheduler {
    pub fn new(capital: Amount) -> Self {
        Self::with_token("USDC", capital)
    }

    pub fn with_token(token: &str, capital: Amount) -> Self {
        Self {
            base_token: token.to_string(),
            capital: capital.0,
            locked_until_ms: 0,
            locked_pools: std::collections::BTreeMap::new(),
            episodes: BTreeSet::new(),
            scheduled_input: U256::ZERO,
            selected: 0,
            total_locked_ms: 0,
            events: Vec::new(),
            conflict_count: 0,
            last_lock_duration_ms: 0,
        }
    }

    pub fn try_select(
        &mut self,
        episode: &str,
        amount: &Amount,
        now_ms: u64,
        release_delay_ms: u64,
    ) -> Result<bool> {
        self.try_select_with_pools(episode, amount, now_ms, release_delay_ms, &[])
    }

    pub fn try_select_with_pools(
        &mut self,
        episode: &str,
        amount: &Amount,
        now_ms: u64,
        release_delay_ms: u64,
        pools: &[String],
    ) -> Result<bool> {
        if episode.is_empty() || release_delay_ms == 0 {
            return Err(AtsError::Config("EPISODE_AND_NONZERO_LOCK_REQUIRED"));
        }
        if amount.0 == U256::ZERO || amount.0 > self.capital || self.episodes.contains(episode) {
            return Ok(false);
        }

        // Check overall capital lock
        if now_ms < self.locked_until_ms {
            self.conflict_count = self.conflict_count.saturating_add(1);
            return Ok(false);
        }

        // Check shared liquidity-domain/pool conflict
        for p in pools {
            let p_lower = p.to_lowercase();
            if let Some(&until) = self.locked_pools.get(&p_lower) {
                if now_ms < until {
                    self.conflict_count = self.conflict_count.saturating_add(1);
                    return Ok(false);
                }
            }
        }

        let total = self
            .scheduled_input
            .checked_add(amount.0)
            .ok_or(AtsError::Budget)?;
        let release = now_ms
            .checked_add(release_delay_ms)
            .ok_or(AtsError::Config("CLOCK_OVERFLOW"))?;

        self.episodes.insert(episode.into());
        self.scheduled_input = total;
        self.locked_until_ms = release;
        for p in pools {
            self.locked_pools.insert(p.to_lowercase(), release);
        }
        self.selected += 1;
        self.last_lock_duration_ms = release_delay_ms;
        self.total_locked_ms = self.total_locked_ms.saturating_add(release_delay_ms);

        self.events.push(ScheduledEvent {
            event_id: format!("cap-{}", self.events.len() + 1),
            episode_id: episode.to_string(),
            amount_in: amount.clone(),
            selected_at_ms: now_ms,
            release_at_ms: release,
            scenario_only: true,
            pool_conflict: false,
            self_impact: !pools.is_empty(),
        });

        Ok(true)
    }

    pub fn events(&self) -> &[ScheduledEvent] {
        &self.events
    }

    pub fn conflict_count(&self) -> u64 {
        self.conflict_count
    }

    pub fn scheduled_turnover(&self) -> Option<f64> {
        if self.capital == U256::ZERO {
            return None;
        }
        let input_u128: u128 = self.scheduled_input.try_into().unwrap_or(u128::MAX);
        let cap_u128: u128 = self.capital.try_into().unwrap_or(1);
        Some(input_u128 as f64 / cap_u128 as f64)
    }

    pub fn idle_fraction(&self, total_wall_ms: u64) -> Option<f64> {
        if total_wall_ms == 0 {
            return None;
        }
        let locked = self.total_locked_ms.min(total_wall_ms);
        let idle = total_wall_ms.saturating_sub(locked);
        Some(idle as f64 / total_wall_ms as f64)
    }

    pub fn report(&self, total_wall_ms: u64) -> CapitalReport {
        let turnover = self.scheduled_turnover();
        let idle = self.idle_fraction(total_wall_ms);
        let time_to_flat = if self.last_lock_duration_ms > 0 {
            Some(self.last_lock_duration_ms)
        } else {
            None
        };
        CapitalReport {
            base_token: self.base_token.clone(),
            initial_capital: Amount(self.capital),
            scheduled_turnover: turnover,
            idle_fraction: idle,
            time_to_flat_ms: time_to_flat,
            scheduled_count: self.selected,
            conflict_count: self.conflict_count,
            live_pnl: None,
            status: if self.events.is_empty() {
                "NOT_EVALUATED"
            } else {
                "EVALUATED_SCENARIO_ONLY"
            },
        }
    }
}
