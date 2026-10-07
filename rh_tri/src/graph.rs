//! Token graph construction, pruning, and neighbor indexing.

use rh_core::types::PoolId;
use rh_core::v2_math::V2FeeTable;
use rh_quote::leg_quote::resolve_v2_fee_quote;
use rh_quote::types::PoolQuoteMeta;
use std::collections::{BTreeMap, HashMap, HashSet};

/// Statistics collected during token graph construction.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct TokenGraphStats {
    pub total_input_pools: usize,
    pub excluded_hooked_v4: usize,
    pub excluded_v2_fee_unknown: usize,
    pub excluded_self_pair: usize,
    pub excluded_volume_cap: usize,
    pub accepted_pools: usize,
    pub unique_tokens: usize,
    pub unique_pairs: usize,
}

/// A neighbor link in the token graph.
#[derive(Clone, Debug)]
pub struct NeighborPool {
    pub other_token: [u8; 20],
    pub pool_meta: PoolQuoteMeta,
}

/// TokenGraph storing adjacency between tokens and their top-volume pools.
/// Native ETH (`[0u8; 20]`) and WETH are strictly treated as distinct nodes.
#[derive(Clone, Debug)]
pub struct TokenGraph {
    /// Mapping token -> list of neighbors (with pool metadata)
    pub adj: HashMap<[u8; 20], Vec<NeighborPool>>,
    /// Canonical pair (min_tok, max_tok) -> list of top-K pools
    pub pair_pools: HashMap<([u8; 20], [u8; 20]), Vec<PoolQuoteMeta>>,
    /// Lookup by PoolId
    pub pools_by_id: HashMap<PoolId, PoolQuoteMeta>,
    /// Build statistics
    pub stats: TokenGraphStats,
    /// Maximum pools per token pair
    pub top_k: usize,
}

impl TokenGraph {
    /// Canonical ordering for an unordered token pair.
    #[inline]
    pub fn canonical_pair(tok_a: [u8; 20], tok_b: [u8; 20]) -> ([u8; 20], [u8; 20]) {
        if tok_a <= tok_b {
            (tok_a, tok_b)
        } else {
            (tok_b, tok_a)
        }
    }

    /// Returns the candidate pools connecting token_a and token_b.
    pub fn get_pools_between(&self, tok_a: [u8; 20], tok_b: [u8; 20]) -> Option<&Vec<PoolQuoteMeta>> {
        let pair = Self::canonical_pair(tok_a, tok_b);
        self.pair_pools.get(&pair)
    }

    /// Returns all distinct neighbor tokens connected to the given token.
    pub fn get_neighbors(&self, token: [u8; 20]) -> Vec<[u8; 20]> {
        if let Some(neighbors) = self.adj.get(&token) {
            let mut set = HashSet::new();
            let mut list = Vec::new();
            for n in neighbors {
                if set.insert(n.other_token) {
                    list.push(n.other_token);
                }
            }
            list
        } else {
            Vec::new()
        }
    }
}

/// Constructs a `TokenGraph` from a list of pool metadata.
///
/// Rules:
/// - Excludes hooked V4 pools (is_v4 && hooks != Some(0x0)), unless allowed in `allowed_hooks`.
/// - Excludes V2 pools with unknown fees (resolve_v2_fee_quote is not ok).
/// - Excludes self-referencing token pools (token0 == token1).
/// - Retains top-K pools per token pair ordered by usd_volume descending (deterministic tie-break by PoolId).
/// - Preserves native ETH ([0u8; 20]) and WETH as completely distinct nodes.
pub fn build_token_graph(
    pools: &[PoolQuoteMeta],
    v2_fee_table: Option<&V2FeeTable>,
    top_k: usize,
    allowed_hooks: Option<&HashSet<[u8; 20]>>,
) -> TokenGraph {
    let mut stats = TokenGraphStats {
        total_input_pools: pools.len(),
        ..Default::default()
    };

    let mut pair_map: BTreeMap<([u8; 20], [u8; 20]), Vec<PoolQuoteMeta>> = BTreeMap::new();

    for meta in pools {
        // 1. Self-pair check
        if meta.token0 == meta.token1 {
            stats.excluded_self_pair += 1;
            continue;
        }

        // 2. Exclude hooked V4 (unless in allowed_hooks)
        if meta.is_v4 {
            if let Some(hooks) = meta.hooks {
                if hooks != [0u8; 20] {
                    let allowed = allowed_hooks.map_or(false, |set| set.contains(&hooks));
                    if !allowed {
                        stats.excluded_hooked_v4 += 1;
                        continue;
                    }
                }
            }
        }


        // 3. Exclude V2 unknown fee
        let is_v2 = !meta.is_v3 && !meta.is_v4;
        if is_v2 {
            let fee_res = resolve_v2_fee_quote(meta, v2_fee_table);
            if !fee_res.ok {
                stats.excluded_v2_fee_unknown += 1;
                continue;
            }
        }

        let pair = TokenGraph::canonical_pair(meta.token0, meta.token1);
        pair_map.entry(pair).or_default().push(meta.clone());
    }

    let mut accepted_pools = 0usize;
    let mut pair_pools = HashMap::new();
    let mut adj: HashMap<[u8; 20], Vec<NeighborPool>> = HashMap::new();
    let mut pools_by_id = HashMap::new();
    let mut unique_tokens_set = HashSet::new();

    for (pair, mut pool_list) in pair_map {
        // Sort descending by usd_volume (default 0.0), tie-break by pool id
        pool_list.sort_by(|a, b| {
            let vol_a = a.usd_volume.unwrap_or(0.0);
            let vol_b = b.usd_volume.unwrap_or(0.0);
            vol_b
                .partial_cmp(&vol_a)
                .unwrap_or(std::cmp::Ordering::Equal)
                .then_with(|| a.pool.cmp(&b.pool))
        });

        if pool_list.len() > top_k {
            stats.excluded_volume_cap += pool_list.len() - top_k;
            pool_list.truncate(top_k);
        }

        accepted_pools += pool_list.len();
        unique_tokens_set.insert(pair.0);
        unique_tokens_set.insert(pair.1);

        for p in &pool_list {
            pools_by_id.insert(p.pool, p.clone());

            adj.entry(p.token0).or_default().push(NeighborPool {
                other_token: p.token1,
                pool_meta: p.clone(),
            });
            adj.entry(p.token1).or_default().push(NeighborPool {
                other_token: p.token0,
                pool_meta: p.clone(),
            });
        }

        pair_pools.insert(pair, pool_list);
    }

    stats.accepted_pools = accepted_pools;
    stats.unique_tokens = unique_tokens_set.len();
    stats.unique_pairs = pair_pools.len();

    TokenGraph {
        adj,
        pair_pools,
        pools_by_id,
        stats,
        top_k,
    }
}
