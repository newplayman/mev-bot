//! Triangular cycle representation and cycle enumeration.

use crate::graph::TokenGraph;
use rh_core::types::PoolId;
use rh_quote::types::PoolQuoteMeta;
use std::collections::BTreeSet;

/// An ordered triangular arbitrage cycle.
///
/// Order:
/// - Leg 0: tokens[0] -> tokens[1] via pools[0]
/// - Leg 1: tokens[1] -> tokens[2] via pools[1]
/// - Leg 2: tokens[2] -> tokens[3] via pools[2]
/// tokens[0] == tokens[3] is the base token.
#[derive(Clone, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct Cycle {
    pub pools: [PoolId; 3],
    pub tokens: [[u8; 20]; 4],
    pub zero_for_one: [bool; 3],
}

impl Cycle {
    /// Constructs a cycle given three pools and ordered tokens [B, X, Y, B].
    /// Verifies 3-pool and 3-token disjointness, and computes zero_for_one per leg.
    pub fn try_new(
        pools: [PoolQuoteMeta; 3],
        tokens: [[u8; 20]; 4],
    ) -> Option<Self> {
        let b = tokens[0];
        let x = tokens[1];
        let y = tokens[2];
        let b_end = tokens[3];

        if b != b_end {
            return None;
        }
        // 3 tokens must be distinct
        if b == x || b == y || x == y {
            return None;
        }

        // 3 pools must be distinct
        let p0 = pools[0].pool;
        let p1 = pools[1].pool;
        let p2 = pools[2].pool;
        if p0 == p1 || p0 == p2 || p1 == p2 {
            return None;
        }

        let mut zfo = [false; 3];
        let legs = [
            (&pools[0], tokens[0], tokens[1]),
            (&pools[1], tokens[1], tokens[2]),
            (&pools[2], tokens[2], tokens[3]),
        ];

        for (i, (pm, in_tok, out_tok)) in legs.iter().enumerate() {
            if pm.token0 == *in_tok && pm.token1 == *out_tok {
                zfo[i] = true;
            } else if pm.token1 == *in_tok && pm.token0 == *out_tok {
                zfo[i] = false;
            } else {
                return None;
            }
        }

        Some(Cycle {
            pools: [p0, p1, p2],
            tokens,
            zero_for_one: zfo,
        })
    }
}

/// Enumerates triangular cycles triggered by `touched_pool`.
///
/// Parameters:
/// - `graph`: Pre-built TokenGraph.
/// - `touched_pool`: Triggering pool metadata.
/// - `bases`: List of base tokens (e.g., USDG, WETH).
/// - `max_z`: Maximum number of intermediate tokens considered per base-candidate pair.
/// - `max_cycles`: Maximum cycles to return after deterministic sorting.
///
/// Both cases are evaluated:
/// 1. Touched pool acts as middle leg (X -> Y).
/// 2. Touched pool contains base token (acts as B -> X or Y -> B leg).
/// Both directions (B -> X -> Y -> B and B -> Y -> X -> B) are generated.
pub fn enumerate_cycles(
    graph: &TokenGraph,
    touched_pool: &PoolQuoteMeta,
    bases: &[[u8; 20]],
    max_z: usize,
    max_cycles: usize,
) -> Vec<Cycle> {
    let mut collected = BTreeSet::new();

    let u = touched_pool.token0;
    let v = touched_pool.token1;

    // Case 1: Touched pool as middle leg connecting (u, v)
    for &b in bases {
        if b == u || b == v {
            continue;
        }

        let pools_bu = graph.get_pools_between(b, u);
        let pools_bv = graph.get_pools_between(b, v);

        if let (Some(list_bu), Some(list_bv)) = (pools_bu, pools_bv) {
            for p_bu in list_bu {
                for p_bv in list_bv {
                    // Direction 1: B -> u -> v -> B
                    if let Some(c) = Cycle::try_new(
                        [p_bu.clone(), touched_pool.clone(), p_bv.clone()],
                        [b, u, v, b],
                    ) {
                        collected.insert(c);
                    }
                    // Direction 2: B -> v -> u -> B
                    if let Some(c) = Cycle::try_new(
                        [p_bv.clone(), touched_pool.clone(), p_bu.clone()],
                        [b, v, u, b],
                    ) {
                        collected.insert(c);
                    }
                }
            }
        }
    }

    // Case 2: Touched pool contains a base token
    for &b in bases {
        let (is_base_u, is_base_v) = (u == b, v == b);
        if !is_base_u && !is_base_v {
            continue;
        }

        let x = if is_base_u { v } else { u };

        // Find candidate intermediate tokens Y connected to both x and b
        let neighbors_x = graph.get_neighbors(x);
        let mut candidates_y = Vec::new();

        for y in neighbors_x {
            if y == b || y == x {
                continue;
            }
            if let (Some(pools_xy), Some(pools_yb)) = (
                graph.get_pools_between(x, y),
                graph.get_pools_between(y, b),
            ) {
                if !pools_xy.is_empty() && !pools_yb.is_empty() {
                    // Score candidate y by maximum volume on both connecting edges
                    let vol_xy = pools_xy
                        .iter()
                        .map(|p| p.usd_volume.unwrap_or(0.0))
                        .fold(0.0, f64::max);
                    let vol_yb = pools_yb
                        .iter()
                        .map(|p| p.usd_volume.unwrap_or(0.0))
                        .fold(0.0, f64::max);
                    let score = vol_xy + vol_yb;
                    candidates_y.push((score, y));
                }
            }
        }

        // Sort candidates by volume descending, tie-break by token address
        candidates_y.sort_by(|a, b_cand| {
            b_cand
                .0
                .partial_cmp(&a.0)
                .unwrap_or(std::cmp::Ordering::Equal)
                .then_with(|| a.1.cmp(&b_cand.1))
        });

        if candidates_y.len() > max_z {
            candidates_y.truncate(max_z);
        }

        for (_, y) in candidates_y {
            let pools_xy = match graph.get_pools_between(x, y) {
                Some(p) => p,
                None => continue,
            };
            let pools_yb = match graph.get_pools_between(y, b) {
                Some(p) => p,
                None => continue,
            };

            for p_xy in pools_xy {
                for p_yb in pools_yb {
                    // Direction 1: B -> x -> y -> B (touched_pool is Leg 0)
                    if let Some(c) = Cycle::try_new(
                        [touched_pool.clone(), p_xy.clone(), p_yb.clone()],
                        [b, x, y, b],
                    ) {
                        collected.insert(c);
                    }
                    // Direction 2: B -> y -> x -> B (touched_pool is Leg 2)
                    if let Some(c) = Cycle::try_new(
                        [p_yb.clone(), p_xy.clone(), touched_pool.clone()],
                        [b, y, x, b],
                    ) {
                        collected.insert(c);
                    }
                }
            }
        }
    }

    // Deterministic sorting (already in BTreeSet which sorts by (pools, tokens, zero_for_one))
    // We strictly limit to max_cycles
    collected.into_iter().take(max_cycles).collect()
}
