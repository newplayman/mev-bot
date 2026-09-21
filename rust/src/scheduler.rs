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
pub struct OpportunityWindowKey {
    pub run_id: String,
    pub route_hash: String,
    pub start_block: u64,
    pub end_block: u64,
}

impl PartialEq for OpportunityWindowKey {
    fn eq(&self, other: &Self) -> bool {
        self.run_id == other.run_id && self.route_hash == other.route_hash
    }
}

impl Eq for OpportunityWindowKey {}

impl std::hash::Hash for OpportunityWindowKey {
    fn hash<H: std::hash::Hasher>(&self, state: &mut H) {
        self.run_id.hash(state);
        self.route_hash.hash(state);
    }
}

impl PartialOrd for OpportunityWindowKey {
    fn partial_cmp(&self, other: &Self) -> Option<std::cmp::Ordering> {
        Some(self.cmp(other))
    }
}

impl Ord for OpportunityWindowKey {
    fn cmp(&self, other: &Self) -> std::cmp::Ordering {
        self.run_id
            .cmp(&other.run_id)
            .then_with(|| self.route_hash.cmp(&other.route_hash))
    }
}

impl OpportunityWindowKey {
    pub fn new(run_id: &str, route_hash: &str, start_block: u64, end_block: u64) -> Self {
        Self {
            run_id: run_id.to_string(),
            route_hash: route_hash.to_string(),
            start_block,
            end_block,
        }
    }

    pub fn to_key_string(&self) -> String {
        format!("{}:{}", self.run_id, self.route_hash)
    }
}

pub fn compute_locked_duration_union(intervals: &[(u64, u64)]) -> u64 {
    if intervals.is_empty() {
        return 0;
    }
    let mut sorted: Vec<(u64, u64)> = intervals.to_vec();
    sorted.sort_by_key(|(s, _)| *s);
    let mut total_locked: u64 = 0;
    let mut cur_start = sorted[0].0;
    let mut cur_end = sorted[0].1;

    for (s, e) in sorted.into_iter().skip(1) {
        if s <= cur_end {
            cur_end = cur_end.max(e);
        } else {
            total_locked = total_locked.saturating_add(cur_end.saturating_sub(cur_start));
            cur_start = s;
            cur_end = e;
        }
    }
    total_locked.saturating_add(cur_end.saturating_sub(cur_start))
}

#[derive(Clone, Debug)]
pub struct ActivePosition {
    pub amount: U256,
    pub release_at_ms: u64,
    pub pools: Vec<String>,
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
    #[serde(skip_serializing_if = "Option::is_none")]
    pub scenario_id: Option<String>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct CapitalReport {
    pub base_token: String,
    pub initial_capital: Amount,
    pub scheduled_turnover: Option<f64>,
    pub turnover_per_day: Option<f64>,
    pub capital_utilization_amount_time: Option<f64>,
    pub time_idle_no_position_ms: Option<u64>,
    pub idle_fraction: Option<f64>,
    pub time_to_flat_ms: Option<u64>,
    pub scheduled_count: u64,
    pub conflict_count: u64,
    pub live_pnl: Option<String>,
    pub status: &'static str,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct CapitalScenarioRecord {
    pub scenario_id: String,
    pub run_id: String,
    pub base_token_address: String,
    pub initial_capital_raw: String,
    pub lock_model: String,
    pub turnover_total: Option<f64>,
    pub turnover_per_day: Option<f64>,
    pub capital_utilization_amount_time: Option<f64>,
    pub time_idle_no_position_ms: Option<u64>,
    pub scheduled_count: u64,
    pub completed_count: u64,
    pub unfinished_count: u64,
    pub right_censored_count: u64,
    pub unfinished_amount_raw: String,
    pub completed_input_raw: String,
    pub conflict_count: u64,
    pub observed_ms: u64,
    pub status: String,
}

// A constrained capital SCENARIO, not a counterfactual market simulator or live PnL.
pub struct CapitalScheduler {
    pub base_token: String,
    capital: U256,
    scenario_id: Option<String>,
    active_positions: Vec<ActivePosition>,
    episodes: BTreeSet<String>,
    pub scheduled_input: U256,
    pub selected: u64,
    total_locked_ms: u64,
    intervals: Vec<(u64, u64)>,
    seen_windows: BTreeSet<OpportunityWindowKey>,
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
            scenario_id: None,
            active_positions: Vec::new(),
            episodes: BTreeSet::new(),
            scheduled_input: U256::ZERO,
            selected: 0,
            total_locked_ms: 0,
            intervals: Vec::new(),
            seen_windows: BTreeSet::new(),
            events: Vec::new(),
            conflict_count: 0,
            last_lock_duration_ms: 0,
        }
    }

    pub fn set_scenario_id(&mut self, scenario_id: &str) {
        self.scenario_id = Some(scenario_id.to_string());
    }

    pub fn initial_capital(&self) -> Amount {
        Amount(self.capital)
    }

    pub fn dedupe_opportunity_window(&mut self, key: &OpportunityWindowKey) -> bool {
        self.seen_windows.insert(key.clone())
    }

    #[allow(clippy::too_many_arguments)]
    pub fn try_select_candidate(
        &mut self,
        episode: &str,
        amount: &Amount,
        cost_known: bool,
        net_profit: Option<i128>,
        now_ms: u64,
        release_delay_ms: u64,
        pools: &[String],
    ) -> Result<bool> {
        if !cost_known {
            return Err(AtsError::Unsupported("COST_UNKNOWN"));
        }
        match net_profit {
            Some(profit) if profit > 0 => {}
            Some(_) => return Err(AtsError::Unsupported("NON_POSITIVE_NET_PROFIT")),
            None => return Err(AtsError::Unsupported("PROFIT_UNKNOWN")),
        }
        if amount.0 == U256::ZERO {
            return Err(AtsError::Config("NON_POSITIVE_AMOUNT"));
        }
        self.try_select_with_pools(episode, amount, now_ms, release_delay_ms, pools)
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
        if amount.0 == U256::ZERO {
            return Err(AtsError::Config("NON_POSITIVE_AMOUNT"));
        }
        if amount.0 > self.capital || self.episodes.contains(episode) {
            return Ok(false);
        }

        // 1. Capacity check against concurrently active positions
        let active_locked: U256 = self
            .active_positions
            .iter()
            .filter(|p| p.release_at_ms > now_ms)
            .fold(U256::ZERO, |acc, p| acc.saturating_add(p.amount));

        let available = self.capital.saturating_sub(active_locked);
        if amount.0 > available {
            self.conflict_count = self.conflict_count.saturating_add(1);
            return Ok(false);
        }

        // 2. Shared liquidity-domain/pool conflict check with active positions
        for p in pools {
            let p_lower = p.to_lowercase();
            if self
                .active_positions
                .iter()
                .any(|pos| pos.release_at_ms > now_ms && pos.pools.contains(&p_lower))
            {
                self.conflict_count = self.conflict_count.saturating_add(1);
                return Ok(false);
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
        self.active_positions.push(ActivePosition {
            amount: amount.0,
            release_at_ms: release,
            pools: pools.iter().map(|s| s.to_lowercase()).collect(),
        });
        self.selected += 1;
        self.last_lock_duration_ms = release_delay_ms;
        self.total_locked_ms = self.total_locked_ms.saturating_add(release_delay_ms);
        self.intervals.push((now_ms, release));

        let event_num = self.events.len() + 1;
        let event_id = if let Some(ref sc_id) = self.scenario_id {
            format!("{}-evt-{}", sc_id, event_num)
        } else {
            format!("cap-{}", event_num)
        };

        self.events.push(ScheduledEvent {
            event_id,
            episode_id: episode.to_string(),
            amount_in: amount.clone(),
            selected_at_ms: now_ms,
            release_at_ms: release,
            scenario_only: true,
            pool_conflict: false,
            self_impact: !pools.is_empty(),
            scenario_id: self.scenario_id.clone(),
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
        let locked = compute_locked_duration_union(&self.intervals).min(total_wall_ms);
        let idle = total_wall_ms.saturating_sub(locked);
        Some(idle as f64 / total_wall_ms as f64)
    }

    pub fn compute_scenario_metrics(
        &self,
        scenario_id: &str,
        run_id: &str,
        run_start_ms: u64,
        run_stop_ms: u64,
        lock_model: &str,
    ) -> CapitalScenarioRecord {
        let observed_ms = run_stop_ms.saturating_sub(run_start_ms).max(1);
        let mut completed_count: u64 = 0;
        let mut unfinished_count: u64 = 0;
        let mut completed_input = U256::ZERO;
        let mut unfinished_amount = U256::ZERO;
        let mut integral_locked_amount_dt: u128 = 0;
        let mut position_intervals: Vec<(u64, u64)> = Vec::new();

        for e in &self.events {
            let amt_u128: u128 = e.amount_in.0.try_into().unwrap_or(u128::MAX);
            if e.release_at_ms <= run_stop_ms {
                completed_count += 1;
                completed_input = completed_input.saturating_add(e.amount_in.0);
            } else {
                unfinished_count += 1;
                unfinished_amount = unfinished_amount.saturating_add(e.amount_in.0);
            }

            let overlap_start = e.selected_at_ms.max(run_start_ms);
            let overlap_end = e.release_at_ms.min(run_stop_ms);
            if overlap_end > overlap_start {
                let dur = (overlap_end - overlap_start) as u128;
                integral_locked_amount_dt =
                    integral_locked_amount_dt.saturating_add(amt_u128.saturating_mul(dur));
                position_intervals.push((overlap_start, overlap_end));
            }
        }

        let cap_u128: u128 = self.capital.try_into().unwrap_or(1);
        let completed_u128: u128 = completed_input.try_into().unwrap_or(0);
        let turnover_total = if cap_u128 > 0 {
            Some((completed_u128 as f64) / (cap_u128 as f64))
        } else {
            None
        };

        let turnover_per_day = turnover_total.map(|tot| tot * 86_400_000.0 / (observed_ms as f64));

        let denominator = (cap_u128 as f64) * (observed_ms as f64);
        let capital_utilization_amount_time = if denominator > 0.0 {
            Some((integral_locked_amount_dt as f64) / denominator)
        } else {
            None
        };

        let any_position_locked_ms = compute_locked_duration_union(&position_intervals);
        let time_idle_no_position_ms = Some(observed_ms.saturating_sub(any_position_locked_ms));

        let status = if unfinished_count > 0 {
            "CENSORED".to_string()
        } else {
            "VALID".to_string()
        };

        CapitalScenarioRecord {
            scenario_id: scenario_id.to_string(),
            run_id: run_id.to_string(),
            base_token_address: self.base_token.clone(),
            initial_capital_raw: self.capital.to_string(),
            lock_model: lock_model.to_string(),
            turnover_total,
            turnover_per_day,
            capital_utilization_amount_time,
            time_idle_no_position_ms,
            scheduled_count: self.events.len() as u64,
            completed_count,
            unfinished_count,
            right_censored_count: unfinished_count,
            unfinished_amount_raw: unfinished_amount.to_string(),
            completed_input_raw: completed_input.to_string(),
            conflict_count: self.conflict_count,
            observed_ms,
            status,
        }
    }

    pub fn report(&self, total_wall_ms: u64) -> CapitalReport {
        let turnover = self.scheduled_turnover();
        let idle = self.idle_fraction(total_wall_ms);
        let time_to_flat = if self.last_lock_duration_ms > 0 {
            Some(self.last_lock_duration_ms)
        } else {
            None
        };
        let turnover_per_day = if total_wall_ms > 0 {
            turnover.map(|t| t * 86_400_000.0 / (total_wall_ms as f64))
        } else {
            None
        };
        CapitalReport {
            base_token: self.base_token.clone(),
            initial_capital: Amount(self.capital),
            scheduled_turnover: turnover,
            turnover_per_day,
            capital_utilization_amount_time: None,
            time_idle_no_position_ms: None,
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
