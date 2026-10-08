//! Three-leg cycle enumeration and touched-closure module (`rh_replay::three_leg`).
//!
//! Provides bounded touched-closure enumeration for triangular arbitrage cycles (A -> B -> C -> A):
//! - Constrained to current whitelist token/pool graph.
//! - Closed 3 legs each with real pool identity (V4 topic-derived PoolId, V2/V3 address) and direction.
//! - Rejects pool reuse, duplicate tokens, missing metadata.
//! - Canonical same-direction rotation deduplication while strictly retaining opposite-direction cycles.
//! - At least one leg must belong to actual touched closure.
//! - Explicit budget and overflow count (no silent truncation).

use rh_core::types::{PoolId, PoolMeta};
use rh_quote::types::norm_token;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeSet, HashMap, HashSet};

/// A candidate triangular route consisting of 3 distinct pools and 3 distinct tokens.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
pub struct ThreeLegCandidateRoute {
    /// Ordered pools for leg 0, leg 1, leg 2.
    pub pools: [PoolId; 3],
    /// Ordered token addresses: [T0, T1, T2, T0].
    pub tokens: [[u8; 20]; 4],
    /// Swap direction (zero_for_one) per leg.
    pub zero_for_one: [bool; 3],
    /// Deterministic canonical rotation key: min(P0, P1, P2) rotation.
    pub canonical_key: String,
    /// Whether this cycle runs counter-clockwise relative to its canonical representation.
    pub is_reverse: bool,
}

impl ThreeLegCandidateRoute {
    /// Attempts to construct a valid 3-leg candidate route given three pools and token path.
    /// Validates pool distinctness, token distinctness, closed cycle, and direction consistency.
    pub fn try_new(
        pools: [&PoolMeta; 3],
        pool_ids: [PoolId; 3],
        tokens: [[u8; 20]; 4],
    ) -> Option<Self> {
        let t0 = norm_token(tokens[0]);
        let t1 = norm_token(tokens[1]);
        let t2 = norm_token(tokens[2]);
        let t_end = norm_token(tokens[3]);

        if t0 != t_end {
            return None;
        }
        if t0 == t1 || t1 == t2 || t0 == t2 {
            return None;
        }

        let p0 = pool_ids[0];
        let p1 = pool_ids[1];
        let p2 = pool_ids[2];
        if p0 == p1 || p1 == p2 || p0 == p2 {
            return None;
        }

        let mut zfo = [false; 3];
        let legs = [
            (pools[0], t0, t1),
            (pools[1], t1, t2),
            (pools[2], t2, t0),
        ];

        for (i, (meta, in_tok, out_tok)) in legs.iter().enumerate() {
            let m_t0 = norm_token(meta.token0);
            let m_t1 = norm_token(meta.token1);
            if m_t0 == *in_tok && m_t1 == *out_tok {
                zfo[i] = true;
            } else if m_t1 == *in_tok && m_t0 == *out_tok {
                zfo[i] = false;
            } else {
                return None;
            }
        }

        // Canonical same-direction rotation:
        // Find the rotation that starts with the lexicographically smallest PoolId.
        let p_list = [p0, p1, p2];
        let mut min_idx = 0;
        for i in 1..3 {
            if p_list[i].to_hex() < p_list[min_idx].to_hex() {
                min_idx = i;
            }
        }

        let canon_p0 = p_list[min_idx];
        let canon_p1 = p_list[(min_idx + 1) % 3];
        let canon_p2 = p_list[(min_idx + 2) % 3];

        let canonical_key = format!(
            "{}->{}->{}",
            canon_p0.to_hex(),
            canon_p1.to_hex(),
            canon_p2.to_hex()
        );

        Some(Self {
            pools: [p0, p1, p2],
            tokens: [t0, t1, t2, t0],
            zero_for_one: zfo,
            canonical_key,
            is_reverse: false,
        })
    }

    /// Rotates the route so that `preferred_base` becomes the entry token tokens[0], if present.
    pub fn rotate_to_base_token(&self, preferred_base: [u8; 20]) -> Self {
        let pb = norm_token(preferred_base);
        let idx = if self.tokens[0] == pb {
            0
        } else if self.tokens[1] == pb {
            1
        } else if self.tokens[2] == pb {
            2
        } else {
            return self.clone();
        };

        if idx == 0 {
            return self.clone();
        }

        let mut new_pools = [self.pools[0]; 3];
        let mut new_tokens = [self.tokens[0]; 4];
        let mut new_zfo = [self.zero_for_one[0]; 3];

        for i in 0..3 {
            new_pools[i] = self.pools[(idx + i) % 3];
            new_tokens[i] = self.tokens[(idx + i) % 3];
            new_zfo[i] = self.zero_for_one[(idx + i) % 3];
        }
        new_tokens[3] = new_tokens[0];

        Self {
            pools: new_pools,
            tokens: new_tokens,
            zero_for_one: new_zfo,
            canonical_key: self.canonical_key.clone(),
            is_reverse: self.is_reverse,
        }
    }
}

/// Result of touched-closure 3-leg enumeration with separated candidate and work budgets.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct ThreeLegEnumerationResult {
    pub candidates: Vec<ThreeLegCandidateRoute>,
    /// Total cycles enumerated within explored work boundary.
    /// If work budget is exceeded, this represents count up to truncation and is_exact_total_count will be false.
    pub total_enumerated: usize,
    /// Candidate output budget limit (alias for candidate_budget).
    pub budget: usize,
    /// Candidate output budget limit.
    pub candidate_budget: usize,
    pub budget_exceeded: bool,
    pub candidate_budget_exceeded: bool,
    pub exceeded_count: usize,
    /// Bounded work budget guard (e.g. maximum edges/paths explored).
    pub work_budget: usize,
    /// Actual work steps explored during traversal.
    pub work_steps_explored: usize,
    /// Whether work budget was exceeded causing an early break.
    pub work_budget_exceeded: bool,
    /// Flag indicating that enumeration was truncated by the bounded work limit.
    pub enumeration_truncated_by_work_limit: bool,
    /// True only if full graph traversal completed without hitting work_budget.
    pub is_exact_total_count: bool,
    /// Measured CPU execution time for enumeration (microseconds).
    pub cpu_micros: u64,
    /// Measured CPU execution time for enumeration (nanoseconds).
    pub enum_nanos: u64,
}

/// Edge in the token adjacency graph.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct DirectedPoolEdge {
    pub pool: PoolId,
    pub to_token: [u8; 20],
}

/// Token-to-pools adjacency graph constrained to ready whitelist pools.
#[derive(Clone, Debug)]
pub struct ThreeLegTokenGraph {
    /// Token -> list of outgoing edges (pool, to_token).
    pub adj: HashMap<[u8; 20], Vec<DirectedPoolEdge>>,
    /// Available pool metadata lookup.
    pub pool_metas: HashMap<PoolId, PoolMeta>,
}

impl ThreeLegTokenGraph {
    /// Builds the token graph from watchlist pool metadata.
    pub fn build(
        pool_metas: &HashMap<PoolId, PoolMeta>,
    ) -> Self {
        let mut adj: HashMap<[u8; 20], Vec<DirectedPoolEdge>> = HashMap::new();
        let mut ready_metas = HashMap::new();

        for (pid, meta) in pool_metas {
            let t0 = norm_token(meta.token0);
            let t1 = norm_token(meta.token1);
            if t0 == t1 {
                continue;
            }

            ready_metas.insert(*pid, meta.clone());

            adj.entry(t0).or_default().push(DirectedPoolEdge {
                pool: *pid,
                to_token: t1,
            });
            adj.entry(t1).or_default().push(DirectedPoolEdge {
                pool: *pid,
                to_token: t0,
            });
        }

        // Strict deterministic sorting of edge lists by pool ID hex and target token
        for edges in adj.values_mut() {
            edges.sort_by(|a, b| {
                a.pool.to_hex().cmp(&b.pool.to_hex()).then_with(|| a.to_token.cmp(&b.to_token))
            });
        }

        Self {
            adj,
            pool_metas: ready_metas,
        }
    }

    /// Enumerates 3-leg cycles using default work budget of 4096 steps.
    pub fn enumerate_touched_cycles(
        &self,
        touched: &HashSet<PoolId>,
        budget: usize,
    ) -> ThreeLegEnumerationResult {
        self.enumerate_touched_cycles_with_work_budget(touched, budget, 4096)
    }

    /// Enumerates all 3-leg cycles where at least one pool belongs to `touched`.
    ///
    /// Distinguishes candidate budget (max emitted candidates) from work budget (bounded work guard).
    /// If work budget is exceeded, early breaks and records `enumeration_truncated_by_work_limit=true`
    /// without falsely reporting an exact total_count.
    pub fn enumerate_touched_cycles_with_work_budget(
        &self,
        touched: &HashSet<PoolId>,
        candidate_budget: usize,
        work_budget: usize,
    ) -> ThreeLegEnumerationResult {
        let start = std::time::Instant::now();
        let mut seen_canonical: BTreeSet<(String, bool)> = BTreeSet::new();
        let mut collected: Vec<ThreeLegCandidateRoute> = Vec::new();
        let mut total_count = 0usize;
        let mut work_steps = 0usize;
        let mut work_truncated = false;

        // Filter touched pools that exist in graph
        let mut valid_touched: Vec<PoolId> = touched
            .iter()
            .copied()
            .filter(|pid| self.pool_metas.contains_key(pid))
            .collect();
        valid_touched.sort(); // Deterministic iteration

        'outer: for p_touch in valid_touched {
            let meta0 = &self.pool_metas[&p_touch];
            let t_a = norm_token(meta0.token0);
            let t_b = norm_token(meta0.token1);

            // Explore both directions for p_touch as leg 0:
            // Direction 1: t_a -> t_b
            // Direction 2: t_b -> t_a
            let directions = [(t_a, t_b), (t_b, t_a)];

            for (start_tok, mid_tok) in directions {
                let Some(edges_from_mid) = self.adj.get(&mid_tok) else {
                    continue;
                };

                for edge1 in edges_from_mid {
                    let p1 = edge1.pool;
                    let end_tok = edge1.to_token;

                    // Reject pool reuse
                    if p1 == p_touch {
                        continue;
                    }
                    // Reject duplicate intermediate tokens
                    if end_tok == start_tok || end_tok == mid_tok {
                        continue;
                    }

                    let Some(edges_from_end) = self.adj.get(&end_tok) else {
                        continue;
                    };

                    for edge2 in edges_from_end {
                        if work_steps >= work_budget {
                            work_truncated = true;
                            break 'outer;
                        }
                        work_steps += 1;

                        let p2 = edge2.pool;
                        let close_tok = edge2.to_token;

                        // Must close back to start_tok
                        if close_tok != start_tok {
                            continue;
                        }
                        // Reject pool reuse
                        if p2 == p_touch || p2 == p1 {
                            continue;
                        }

                        let meta1 = &self.pool_metas[&p1];
                        let meta2 = &self.pool_metas[&p2];

                        if let Some(candidate) = ThreeLegCandidateRoute::try_new(
                            [meta0, meta1, meta2],
                            [p_touch, p1, p2],
                            [start_tok, mid_tok, end_tok, start_tok],
                        ) {
                            // Determine direction signature relative to canonical representation
                            let is_rev = {
                                let pools = candidate.pools;
                                let mut min_idx = 0;
                                for i in 1..3 {
                                    if pools[i].to_hex() < pools[min_idx].to_hex() {
                                        min_idx = i;
                                    }
                                }
                                let next_p = pools[(min_idx + 1) % 3];
                                let prev_p = pools[(min_idx + 2) % 3];
                                prev_p.to_hex() < next_p.to_hex()
                            };

                            let mut final_candidate = candidate;
                            final_candidate.is_reverse = is_rev;

                            let dedup_key = (final_candidate.canonical_key.clone(), is_rev);
                            if seen_canonical.insert(dedup_key) {
                                total_count += 1;
                                if collected.len() < candidate_budget {
                                    collected.push(final_candidate);
                                }
                            }
                        }
                    }
                }
            }
        }

        let enum_nanos = start.elapsed().as_nanos().max(1) as u64;
        let cpu_micros = (enum_nanos + 999) / 1000;
        let budget_exceeded = total_count > candidate_budget;
        let exceeded_count = total_count.saturating_sub(candidate_budget);

        ThreeLegEnumerationResult {
            candidates: collected,
            total_enumerated: total_count,
            budget: candidate_budget,
            candidate_budget,
            budget_exceeded,
            candidate_budget_exceeded: budget_exceeded,
            exceeded_count,
            work_budget,
            work_steps_explored: work_steps,
            work_budget_exceeded: work_truncated,
            enumeration_truncated_by_work_limit: work_truncated,
            is_exact_total_count: !work_truncated,
            cpu_micros,
            enum_nanos,
        }
    }

    /// Independent oracle: enumerates all possible 3-leg cycles across the graph without touched filter.
    /// Used as a reference oracle in significance tests.
    pub fn enumerate_oracle_all_cycles(&self) -> Vec<ThreeLegCandidateRoute> {
        let mut seen = BTreeSet::new();
        let mut result = Vec::new();

        let mut pools: Vec<PoolId> = self.pool_metas.keys().copied().collect();
        pools.sort();

        for p0 in pools {
            let meta0 = &self.pool_metas[&p0];
            let t_a = norm_token(meta0.token0);
            let t_b = norm_token(meta0.token1);

            for (start_tok, mid_tok) in [(t_a, t_b), (t_b, t_a)] {
                if let Some(edges1) = self.adj.get(&mid_tok) {
                    for edge1 in edges1 {
                        let p1 = edge1.pool;
                        let end_tok = edge1.to_token;
                        if p1 == p0 || end_tok == start_tok || end_tok == mid_tok {
                            continue;
                        }

                        if let Some(edges2) = self.adj.get(&end_tok) {
                            for edge2 in edges2 {
                                let p2 = edge2.pool;
                                if edge2.to_token != start_tok || p2 == p0 || p2 == p1 {
                                    continue;
                                }

                                let meta1 = &self.pool_metas[&p1];
                                let meta2 = &self.pool_metas[&p2];

                                if let Some(cand) = ThreeLegCandidateRoute::try_new(
                                    [meta0, meta1, meta2],
                                    [p0, p1, p2],
                                    [start_tok, mid_tok, end_tok, start_tok],
                                ) {
                                    let is_rev = {
                                        let mut min_idx = 0;
                                        for i in 1..3 {
                                            if cand.pools[i].to_hex() < cand.pools[min_idx].to_hex() {
                                                min_idx = i;
                                            }
                                        }
                                        cand.pools[(min_idx + 2) % 3].to_hex()
                                            < cand.pools[(min_idx + 1) % 3].to_hex()
                                    };
                                    let mut c = cand;
                                    c.is_reverse = is_rev;
                                    if seen.insert((c.canonical_key.clone(), is_rev)) {
                                        result.push(c);
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        result
    }
}

/// An evaluated three-leg candidate with exact quotation, anchor provenance, and timing.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ThreeLegEvaluatedCandidate {
    pub route: ThreeLegCandidateRoute,
    pub quote: rh_quote::ThreeLegQuoteResult,
    pub eval_micros: u64,
    pub eval_nanos: u64,
    /// Time inside the exact three-leg quote function; None if pre-quote checks rejected or lacked state.
    pub quote_call_nanos: Option<u64>,
    /// Anchor provenance evidence: CANONICAL_BLOCK_FINAL, INHERITED_CANONICAL, or DIRECT_INPUT_UNVERIFIED_ANCHOR.
    pub anchor_provenance: String,
    /// Explicit qualification status: CONDITIONAL_GROSS_POSITIVE, REJECTED, STATE_UNAVAILABLE, or UNPROFITABLE.
    pub qualification_status: String,
    /// Strictly false for 3-leg because gas cost is UNKNOWN_THREE_LEG_GAS and contract integration is pending.
    pub is_sendable_net_qualified: bool,
}

/// Batch-level three-leg evaluation container.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct ThreeLegBatchEvaluation {
    pub enumeration: ThreeLegEnumerationResult,
    pub evaluated_candidates: Vec<ThreeLegEvaluatedCandidate>,
    pub qualified_count: usize,
    pub state_unavailable_count: usize,
    pub total_eval_micros: u64,
    pub total_eval_nanos: u64,
    pub total_quote_call_nanos: u64,
    pub quote_call_count: usize,
    pub batch_total_micros: u64,
    pub batch_total_nanos: u64,
    pub anchor_provenance: String,
}
