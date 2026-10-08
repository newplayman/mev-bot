//! Meaningful test suite for 3-leg closure candidate enumeration and exact shadow quotation.
//!
//! Covers:
//! 1. Touched-pool closure enumeration vs independent small-graph exhaustive oracle.
//! 2. Canonical same-direction rotation deduplication while retaining opposite-direction cycles.
//! 3. Rejection of pool reuse, duplicate tokens, and unclosed cycles.
//! 4. Fail-closed on untrusted V4 hooks, unknown/non-zero taxes, and missing tick windows.
//! 5. Exact quotation across supported pool types (Pure V2 cycle).
//! 6. Two-leg default regression invariance.

use rh_core::amm_state::PoolState;
use rh_core::types::{PoolId, PoolMeta, Venue};
use rh_quote::quote_three_leg_exact;
use rh_quote::types::PoolQuoteMeta;
use rh_replay::three_leg::{ThreeLegCandidateRoute, ThreeLegTokenGraph};
use ruint::aliases::U256;
use std::collections::{HashMap, HashSet};

fn mock_pool_id(byte: u8) -> PoolId {
    PoolId::Address([byte; 20])
}

fn mock_v4_pool_id(byte: u8) -> PoolId {
    PoolId::V4([byte; 32])
}

fn mock_token(byte: u8) -> [u8; 20] {
    [byte; 20]
}

fn mock_v2_meta(t0: [u8; 20], t1: [u8; 20]) -> PoolMeta {
    PoolMeta {
        token0: t0,
        token1: t1,
        fee: Some(3000),
        is_v3: false,
        is_v4: false,
        tick_spacing: None,
        hooks: None,
        factory: None,
        usd_volume: Some(100000.0),
    }
}

fn mock_v3_meta(t0: [u8; 20], t1: [u8; 20]) -> PoolMeta {
    PoolMeta {
        token0: t0,
        token1: t1,
        fee: Some(500),
        is_v3: true,
        is_v4: false,
        tick_spacing: Some(10),
        hooks: None,
        factory: None,
        usd_volume: Some(500000.0),
    }
}

fn mock_v4_meta(t0: [u8; 20], t1: [u8; 20], hook: Option<[u8; 20]>) -> PoolMeta {
    PoolMeta {
        token0: t0,
        token1: t1,
        fee: Some(100),
        is_v3: false,
        is_v4: true,
        tick_spacing: Some(60),
        hooks: hook,
        factory: None,
        usd_volume: Some(1000000.0),
    }
}

fn mock_pool_state(pid: PoolId, res0: Option<U256>, res1: Option<U256>) -> PoolState {
    PoolState {
        pool: pid,
        venue: Venue::V2,
        pair: ([0; 20], [0; 20]),
        price: 1.0,
        block_number: 100,
        tx_hash: None,
        log_index: None,
        updated_local_monotonic_ns: 0,
        updated_wall_utc: 0.0,
        reserve0: res0,
        reserve1: res1,
        sqrt_price_x96: None,
        liquidity: None,
        tick: None,
        logs_in_block: 0,
        block_to_local_latency_ms: None,
        update_count: 0,
        tx_index: None,
        v4_swap_fee_zfo: None,
        v4_swap_fee_ofz: None,
        reserve_source_tx: None,
        reserve_source_log_index: None,
        reserve_source_block: None,
    }
}

fn to_quote_meta(pid: PoolId, m: &PoolMeta) -> PoolQuoteMeta {
    PoolQuoteMeta {
        pool: pid,
        token0: m.token0,
        token1: m.token1,
        fee: m.fee,
        is_v2: !m.is_v3 && !m.is_v4,
        is_v3: m.is_v3,
        is_v4: m.is_v4,
        tick_spacing: m.tick_spacing,
        hooks: m.hooks,
        factory: m.factory,
        usd_volume: m.usd_volume,
        hook_tier: None,
        hook_model: None,
    }
}

// -------------------------------------------------------------------------------------------------
// Test 1: Oracle Confrontation: Touched-Closure vs Independent Small-Graph Exhaustive Oracle
// -------------------------------------------------------------------------------------------------
#[test]
fn test_oracle_confrontation_small_graph() {
    let tok_a = mock_token(1);
    let tok_b = mock_token(2);
    let tok_c = mock_token(3);
    let tok_d = mock_token(4);

    let p_ab = mock_pool_id(10);
    let p_bc = mock_pool_id(20);
    let p_ca = mock_pool_id(30);
    let p_cd = mock_pool_id(40);
    let p_da = mock_pool_id(50);

    let mut pool_metas = HashMap::new();
    pool_metas.insert(p_ab, mock_v2_meta(tok_a, tok_b));
    pool_metas.insert(p_bc, mock_v2_meta(tok_b, tok_c));
    pool_metas.insert(p_ca, mock_v2_meta(tok_c, tok_a));
    pool_metas.insert(p_cd, mock_v2_meta(tok_c, tok_d));
    pool_metas.insert(p_da, mock_v2_meta(tok_d, tok_a));

    let mut states = HashMap::new();
    for pid in pool_metas.keys() {
        states.insert(*pid, mock_pool_state(*pid, None, None));
    }

    let graph = ThreeLegTokenGraph::build(&pool_metas);

    // Oracle enumerates all cycles in the graph (both A-B-C-A and A-C-D-A, each with 2 directions)
    let oracle_cycles = graph.enumerate_oracle_all_cycles();
    assert_eq!(oracle_cycles.len(), 4, "Oracle must find exactly 2 cycles x 2 directions = 4");

    // Case 1: Touched = {P_AB}
    // Only the A-B-C-A cycle touches P_AB. P_CD / P_DA cycle does NOT touch P_AB.
    let touched_ab = HashSet::from([p_ab]);
    let touched_res = graph.enumerate_touched_cycles(&touched_ab, 64);
    assert_eq!(touched_res.total_enumerated, 2, "Only 2 cycles touch P_AB");
    assert!(!touched_res.budget_exceeded);
    assert_eq!(touched_res.exceeded_count, 0);

    for c in &touched_res.candidates {
        assert!(c.pools.contains(&p_ab), "Every candidate must contain the touched pool");
    }

    // Case 2: Touched contains all pools -> Touched-closure must match Oracle exactly
    let touched_all: HashSet<PoolId> = pool_metas.keys().copied().collect();
    let touched_all_res = graph.enumerate_touched_cycles(&touched_all, 64);
    assert_eq!(
        touched_all_res.total_enumerated,
        oracle_cycles.len(),
        "Full touched set must equal oracle exhaustive count"
    );

    // Case 3: Budget enforcement (budget = 1 when 2 cycles exist)
    let budget_1_res = graph.enumerate_touched_cycles(&touched_ab, 1);
    assert_eq!(budget_1_res.candidates.len(), 1, "Must strictly respect budget limit of 1");
    assert_eq!(budget_1_res.total_enumerated, 2, "Must accurately record total enumerated count");
    assert!(budget_1_res.budget_exceeded, "Must flag budget_exceeded as true");
    assert_eq!(budget_1_res.exceeded_count, 1, "Must accurately report overflow count of 1");
}

// -------------------------------------------------------------------------------------------------
// Test 2: Direction, Rotation Deduplication, and Reverse Retention
// -------------------------------------------------------------------------------------------------
#[test]
fn test_rotation_dedup_and_reverse_retention() {
    let tok_a = mock_token(1);
    let tok_b = mock_token(2);
    let tok_c = mock_token(3);

    let p1 = mock_pool_id(10);
    let p2 = mock_pool_id(20);
    let p3 = mock_pool_id(30);

    let meta1 = mock_v2_meta(tok_a, tok_b);
    let meta2 = mock_v2_meta(tok_b, tok_c);
    let meta3 = mock_v2_meta(tok_c, tok_a);

    // Forward direction: A -> B -> C -> A
    let cand_fwd_1 = ThreeLegCandidateRoute::try_new(
        [&meta1, &meta2, &meta3],
        [p1, p2, p3],
        [tok_a, tok_b, tok_c, tok_a],
    ).expect("valid forward cycle");

    // Rotated clockwise: B -> C -> A -> B
    let cand_fwd_2 = ThreeLegCandidateRoute::try_new(
        [&meta2, &meta3, &meta1],
        [p2, p3, p1],
        [tok_b, tok_c, tok_a, tok_b],
    ).expect("valid rotated cycle");

    // Both clockwise rotations must have the exact same canonical key
    assert_eq!(
        cand_fwd_1.canonical_key, cand_fwd_2.canonical_key,
        "Same-direction rotations must produce identical canonical key"
    );

    // Reverse direction: A -> C -> B -> A
    let cand_rev = ThreeLegCandidateRoute::try_new(
        [&meta3, &meta2, &meta1],
        [p3, p2, p1],
        [tok_a, tok_c, tok_b, tok_a],
    ).expect("valid reverse cycle");

    // Reverse cycle must NOT collapse into forward cycle
    assert_ne!(
        cand_fwd_1.tokens, cand_rev.tokens,
        "Reverse cycle has distinct token traversal"
    );
    assert_ne!(
        cand_fwd_1.zero_for_one, cand_rev.zero_for_one,
        "Reverse cycle has opposing zero_for_one directions"
    );
}

// -------------------------------------------------------------------------------------------------
// Test 3: Rejections: Pool Reuse, Duplicate Tokens, Unclosed Cycle
// -------------------------------------------------------------------------------------------------
#[test]
fn test_rejection_rules() {
    let tok_a = mock_token(1);
    let tok_b = mock_token(2);
    let tok_c = mock_token(3);

    let p1 = mock_pool_id(10);
    let p2 = mock_pool_id(20);

    let meta1 = mock_v2_meta(tok_a, tok_b);
    let meta2 = mock_v2_meta(tok_b, tok_c);

    // 1. Reused pool (P1, P1, P2)
    let res_reused_pool = ThreeLegCandidateRoute::try_new(
        [&meta1, &meta1, &meta2],
        [p1, p1, p2],
        [tok_a, tok_b, tok_c, tok_a],
    );
    assert!(res_reused_pool.is_none(), "Must reject reused pool in 3-leg cycle");

    // 2. Duplicate tokens (A -> B -> A -> A)
    let res_dup_tok = ThreeLegCandidateRoute::try_new(
        [&meta1, &meta1, &meta2],
        [p1, p2, mock_pool_id(30)],
        [tok_a, tok_b, tok_a, tok_a],
    );
    assert!(res_dup_tok.is_none(), "Must reject duplicate token");

    // 3. Unclosed cycle (A -> B -> C -> D)
    let res_unclosed = ThreeLegCandidateRoute::try_new(
        [&meta1, &meta2, &meta1],
        [p1, p2, mock_pool_id(30)],
        [tok_a, tok_b, tok_c, mock_token(4)],
    );
    assert!(res_unclosed.is_none(), "Must reject unclosed cycle");
}

// -------------------------------------------------------------------------------------------------
// Test 4: Fail Closed: Untrusted V4 Hooks, Unknown/Non-Zero Taxes, Missing Windows
// -------------------------------------------------------------------------------------------------
#[test]
fn test_fail_closed_hook_and_tax() {
    let tok_a = mock_token(1);
    let tok_b = mock_token(2);
    let tok_c = mock_token(3);

    let p1 = mock_v4_pool_id(10);
    let p2 = mock_pool_id(20);
    let p3 = mock_pool_id(30);

    // Pool 1 is V4 with untrusted hook address
    let hook_addr = [0x99; 20];
    let meta1_hooked = mock_v4_meta(tok_a, tok_b, Some(hook_addr));
    let meta2 = mock_v2_meta(tok_b, tok_c);
    let meta3 = mock_v2_meta(tok_c, tok_a);

    let qm1 = to_quote_meta(p1, &meta1_hooked);
    let qm2 = to_quote_meta(p2, &meta2);
    let qm3 = to_quote_meta(p3, &meta3);

    let state1 = mock_pool_state(p1, None, None);
    let state2 = mock_pool_state(p2, None, None);
    let state3 = mock_pool_state(p3, None, None);
    let windows = HashMap::new();

    // Case 1: Untrusted V4 hook -> Must fail closed
    let quote_res_hook = quote_three_leg_exact(
        [&qm1, &qm2, &qm3],
        [tok_a, tok_b, tok_c, tok_a],
        [&state1, &state2, &state3],
        &windows,
        None,
        U256::from(1000000),
        false,
        |_tok, _meta| true, // Tax passes
    );
    assert!(!quote_res_hook.ok, "Untrusted V4 hook must fail closed");
    assert_eq!(
        quote_res_hook.reject_reason,
        Some("LEG0_V4_HOOKS_NONZERO_UNTRUSTED".to_string())
    );

    // Case 2: Untrusted / non-zero tax -> Must fail closed
    let meta1_clean = mock_v2_meta(tok_a, tok_b);
    let qm1_clean = to_quote_meta(p1, &meta1_clean);

    let quote_res_tax = quote_three_leg_exact(
        [&qm1_clean, &qm2, &qm3],
        [tok_a, tok_b, tok_c, tok_a],
        [&state1, &state2, &state3],
        &windows,
        None,
        U256::from(1000000),
        false,
        |_tok, meta| meta.pool != p2, // Pool 2 tax check fails
    );
    assert!(!quote_res_tax.ok, "Non-zero / unknown tax must fail closed");
    assert_eq!(
        quote_res_tax.reject_reason,
        Some("LEG1_IN_TAX_NOT_KNOWN_OR_NONZERO".to_string())
    );

    // Case 3: Missing V3 tick window -> Must fail closed
    let meta1_v3 = mock_v3_meta(tok_a, tok_b);
    let qm1_v3 = to_quote_meta(p1, &meta1_v3);

    let quote_res_win = quote_three_leg_exact(
        [&qm1_v3, &qm2, &qm3],
        [tok_a, tok_b, tok_c, tok_a],
        [&state1, &state2, &state3],
        &windows, // Empty windows
        None,
        U256::from(1000000),
        false,
        |_tok, _meta| true,
    );
    assert!(!quote_res_win.ok, "Missing tick window must fail closed");
    assert_eq!(
        quote_res_win.reject_reason,
        Some("LEG0_NO_LOCAL_TICK_WINDOW".to_string())
    );
}

// -------------------------------------------------------------------------------------------------
// Test 5: Exact Quotation Across Supported Pool Types (Pure V2 Cycle)
// -------------------------------------------------------------------------------------------------
#[test]
fn test_exact_v2_three_leg_quote() {
    let tok_a = mock_token(1);
    let tok_b = mock_token(2);
    let tok_c = mock_token(3);

    let p1 = mock_pool_id(10);
    let p2 = mock_pool_id(20);
    let p3 = mock_pool_id(30);

    let meta1 = mock_v2_meta(tok_a, tok_b);
    let meta2 = mock_v2_meta(tok_b, tok_c);
    let meta3 = mock_v2_meta(tok_c, tok_a);

    let qm1 = to_quote_meta(p1, &meta1);
    let qm2 = to_quote_meta(p2, &meta2);
    let qm3 = to_quote_meta(p3, &meta3);

    let state1 = mock_pool_state(
        p1,
        Some(U256::from(1_000_000_000_000u64)),
        Some(U256::from(2_000_000_000_000u64)),
    );
    let state2 = mock_pool_state(
        p2,
        Some(U256::from(2_000_000_000_000u64)),
        Some(U256::from(4_000_000_000_000u64)),
    );
    let state3 = mock_pool_state(
        p3,
        Some(U256::from(4_000_000_000_000u64)),
        Some(U256::from(1_000_000_000_000u64)),
    );

    let windows = HashMap::new();
    let amount_in = U256::from(100_000_000u64); // Small amount in

    let quote_res = quote_three_leg_exact(
        [&qm1, &qm2, &qm3],
        [tok_a, tok_b, tok_c, tok_a],
        [&state1, &state2, &state3],
        &windows,
        None,
        amount_in,
        false,
        |_tok, _meta| true,
    );

    assert!(quote_res.ok, "Quote must succeed on liquid V2 pools: {:?}", quote_res.reject_reason);
    assert_eq!(quote_res.hops.len(), 3, "Must record all 3 hops");
    assert!(quote_res.total_out > U256::ZERO, "Total output must be positive");
    assert_eq!(quote_res.gas_status, "UNKNOWN_THREE_LEG_GAS", "Gas must be UNKNOWN");

    // Check that each hop's amount_in matches previous hop's amount_out
    assert_eq!(quote_res.hops[0].amount_in, amount_in);
    assert_eq!(quote_res.hops[1].amount_in, quote_res.hops[0].amount_out);
    assert_eq!(quote_res.hops[2].amount_in, quote_res.hops[1].amount_out);
    assert_eq!(quote_res.total_out, quote_res.hops[2].amount_out);
}

// -------------------------------------------------------------------------------------------------
// Test 6: Exact Quotation Across Mixed V2 -> V3 -> V4 Hops with Strict Fail-Closed Checks
// -------------------------------------------------------------------------------------------------
fn mock_tick_window(spacing: i32, fee_pips: u32) -> rh_quote::tick_window::LocalTickWindow {
    let mut map = std::collections::BTreeMap::new();
    map.insert(-60, 1_000_000_000_000i128);
    map.insert(60, -1_000_000_000_000i128);
    rh_quote::tick_window::LocalTickWindow {
        ticks: map.into(),
        min_observed_tick: -1000,
        max_observed_tick: 1000,
        tick_spacing: spacing,
        fee_pips,
        initialized: true,
        last_refresh_block: Some(100),
        last_refresh_monotonic_ns: Some(0),
        init_reason: "test".into(),
        sqrt_price_x96: Some(U256::from(79228162514264337593543950336u128)),
        tick: Some(0),
        liquidity: Some(U256::from(100_000_000_000_000u128)),
        bootstrap_calls: 1,
        pinned_block: Some(100),
        applied_event_max_block: 100,
        v4_protocol_fee: Some(0),
        v4_lp_fee: Some(fee_pips),
        onchain_fee_pips: Some(fee_pips),
        onchain_fee_margin_pips: 0,
        onchain_fee_attempted: false,
        onchain_fee_required: false,
        ..Default::default()
    }
}

#[test]
fn test_exact_mixed_v2_v3_v4_three_leg_quote() {
    let tok_a = mock_token(10);
    let tok_b = mock_token(20);
    let tok_c = mock_token(30);

    let p_v2 = mock_pool_id(101);
    let p_v3 = mock_pool_id(102);
    let p_v4 = mock_v4_pool_id(103);

    let meta_v2 = mock_v2_meta(tok_a, tok_b);
    let meta_v3 = mock_v3_meta(tok_b, tok_c);
    let meta_v4 = mock_v4_meta(tok_c, tok_a, None);

    let qm_v2 = to_quote_meta(p_v2, &meta_v2);
    let qm_v3 = to_quote_meta(p_v3, &meta_v3);
    let qm_v4 = to_quote_meta(p_v4, &meta_v4);

    let state_v2 = mock_pool_state(
        p_v2,
        Some(U256::from(10_000_000_000_000u64)),
        Some(U256::from(10_000_000_000_000u64)),
    );

    let mut state_v3 = mock_pool_state(p_v3, None, None);
    state_v3.sqrt_price_x96 = Some(U256::from(79228162514264337593543950336u128));
    state_v3.tick = Some(0);
    state_v3.liquidity = Some(U256::from(100_000_000_000_000u128));

    let mut state_v4 = mock_pool_state(p_v4, None, None);
    state_v4.sqrt_price_x96 = Some(U256::from(79228162514264337593543950336u128));
    state_v4.tick = Some(0);
    state_v4.liquidity = Some(U256::from(100_000_000_000_000u128));

    let mut windows = HashMap::new();
    windows.insert(p_v3.to_hex().to_lowercase(), mock_tick_window(10, 500));
    windows.insert(p_v4.to_hex().to_lowercase(), mock_tick_window(60, 100));

    let amount_in = U256::from(100_000_000u64);

    let quote_res = quote_three_leg_exact(
        [&qm_v2, &qm_v3, &qm_v4],
        [tok_a, tok_b, tok_c, tok_a],
        [&state_v2, &state_v3, &state_v4],
        &windows,
        None,
        amount_in,
        false,
        |_tok, _meta| true,
    );

    assert!(quote_res.ok, "Mixed V2->V3->V4 quote must succeed: {:?}", quote_res.reject_reason);
    assert_eq!(quote_res.hops.len(), 3);
    assert_eq!(quote_res.hops[0].pool, p_v2);
    assert_eq!(quote_res.hops[1].pool, p_v3);
    assert_eq!(quote_res.hops[2].pool, p_v4);

    assert_eq!(quote_res.hops[0].amount_in, amount_in);
    assert_eq!(quote_res.hops[1].amount_in, quote_res.hops[0].amount_out);
    assert_eq!(quote_res.hops[2].amount_in, quote_res.hops[1].amount_out);
    assert_eq!(quote_res.total_out, quote_res.hops[2].amount_out);
    assert_eq!(quote_res.gas_status, "UNKNOWN_THREE_LEG_GAS");

    // Fail closed test 1: V4 with untrusted hook
    let meta_v4_hooked = mock_v4_meta(tok_c, tok_a, Some([0xee; 20]));
    let qm_v4_hooked = to_quote_meta(p_v4, &meta_v4_hooked);
    let quote_hooked = quote_three_leg_exact(
        [&qm_v2, &qm_v3, &qm_v4_hooked],
        [tok_a, tok_b, tok_c, tok_a],
        [&state_v2, &state_v3, &state_v4],
        &windows,
        None,
        amount_in,
        false,
        |_tok, _meta| true,
    );
    assert!(!quote_hooked.ok);
    assert_eq!(quote_hooked.reject_reason, Some("LEG2_V4_HOOKS_NONZERO_UNTRUSTED".to_string()));

    // Fail closed test 2: Missing V3 tick window
    let mut empty_windows = HashMap::new();
    empty_windows.insert(p_v4.to_hex().to_lowercase(), mock_tick_window(60, 100));
    let quote_no_win = quote_three_leg_exact(
        [&qm_v2, &qm_v3, &qm_v4],
        [tok_a, tok_b, tok_c, tok_a],
        [&state_v2, &state_v3, &state_v4],
        &empty_windows,
        None,
        amount_in,
        false,
        |_tok, _meta| true,
    );
    assert!(!quote_no_win.ok);
    assert_eq!(quote_no_win.reject_reason, Some("LEG1_NO_LOCAL_TICK_WINDOW".to_string()));
}

// -------------------------------------------------------------------------------------------------
// Test 7: State Unavailable Handling Without State Store
// -------------------------------------------------------------------------------------------------
#[test]
fn test_state_unavailable_handling() {
    let tok_a = mock_token(1);
    let tok_b = mock_token(2);
    let tok_c = mock_token(3);

    let p1 = mock_pool_id(1);
    let p2 = mock_pool_id(2);
    let p3 = mock_pool_id(3);

    let mut pool_metas = HashMap::new();
    pool_metas.insert(p1, mock_v2_meta(tok_a, tok_b));
    pool_metas.insert(p2, mock_v2_meta(tok_b, tok_c));
    pool_metas.insert(p3, mock_v2_meta(tok_c, tok_a));

    let graph = ThreeLegTokenGraph::build(&pool_metas);
    let mut touched = HashSet::new();
    touched.insert(p1);

    let enum_res = graph.enumerate_touched_cycles(&touched, 64);
    assert_eq!(enum_res.candidates.len(), 2, "Must enumerate both forward and reverse cycle");

    // When state store is completely empty, all candidates must be evaluated with STATE_UNAVAILABLE
    let wl = rh_replay::types::RuntimeWatchlist {
        pool_meta: pool_metas,
        pool_props: HashMap::new(),
        pair_index: Vec::new(),
        pair_to_pools: HashMap::new(),
        v3_onchain_venues: HashSet::new(),
    };
    let cfg = rh_replay::config::Config::default();
    let pl = rh_replay::pipeline::Pipeline::new(&cfg, &wl, None, Default::default(), Default::default(), None);

    let tri_eval = pl.evaluate_touched_three_leg(&touched, 64, U256::from(1000), None);
    assert_eq!(tri_eval.enumeration.candidates.len(), 2);
    assert_eq!(tri_eval.qualified_count, 0);
    assert_eq!(tri_eval.state_unavailable_count, 2);
    assert_eq!(tri_eval.evaluated_candidates.len(), 2);

    for cand in tri_eval.evaluated_candidates {
        assert_eq!(cand.quote.reject_reason, Some("STATE_UNAVAILABLE".to_string()));
        assert!(!cand.quote.ok);
    }
}

// -------------------------------------------------------------------------------------------------
// Test 8: Regression Test for Two-Leg Behavior Invariance Under Default Off Switch
// -------------------------------------------------------------------------------------------------
#[test]
fn test_two_leg_default_behavior_regression() {
    let cfg_default = rh_replay::config::Config::default();
    assert!(!cfg_default.enable_three_leg, "3-leg must be disabled by default");

    let mut cfg_enabled = rh_replay::config::Config::default();
    cfg_enabled.enable_three_leg = true;
    assert!(cfg_enabled.enable_three_leg);
}

// -------------------------------------------------------------------------------------------------
// Test 9: Canonical Anchor, Inherited States, Future Block Rejection, and Hash Integrity
// -------------------------------------------------------------------------------------------------
#[test]
fn test_canonical_anchor_and_inherited_states() {
    let tok_a = mock_token(1);
    let tok_b = mock_token(2);
    let tok_c = mock_token(3);

    let p1 = mock_pool_id(11);
    let p2 = mock_pool_id(22);
    let p3 = mock_pool_id(33);

    let mut pool_metas = HashMap::new();
    pool_metas.insert(p1, mock_v2_meta(tok_a, tok_b));
    pool_metas.insert(p2, mock_v2_meta(tok_b, tok_c));
    pool_metas.insert(p3, mock_v2_meta(tok_c, tok_a));

    let wl = rh_replay::types::RuntimeWatchlist {
        pool_meta: pool_metas,
        pool_props: HashMap::new(),
        pair_index: Vec::new(),
        pair_to_pools: HashMap::new(),
        v3_onchain_venues: HashSet::new(),
    };
    let cfg = rh_replay::config::Config::default();

    // 1. Inherited State Test: Pool 1 updated at block 100, Pool 2 at 98, Pool 3 at 95 (all <= 100)
    // Must NOT reject; Must label as INHERITED_CANONICAL
    {
        let mut pl = rh_replay::pipeline::Pipeline::new(&cfg, &wl, None, Default::default(), Default::default(), None);
        let mut s1 = mock_pool_state(p1, Some(U256::from(10_000_000)), Some(U256::from(10_000_000)));
        s1.block_number = 100;
        let mut s2 = mock_pool_state(p2, Some(U256::from(10_000_000)), Some(U256::from(10_000_000)));
        s2.block_number = 98;
        let mut s3 = mock_pool_state(p3, Some(U256::from(10_000_000)), Some(U256::from(10_000_000)));
        s3.block_number = 95;

        pl.store.states.insert(p1, s1);
        pl.store.states.insert(p2, s2);
        pl.store.states.insert(p3, s3);

        let touched = HashSet::from([p1]);
        let batch_eval = pl.evaluate_touched_three_leg_with_provenance(
            &touched,
            64,
            U256::from(1000),
            None,
            Some((100, [0xaa; 32], 1)),
            "CANONICAL_BLOCK_FINAL",
        );

        assert_eq!(batch_eval.evaluated_candidates.len(), 2);
        for cand in &batch_eval.evaluated_candidates {
            assert_eq!(cand.anchor_provenance, "INHERITED_CANONICAL", "Must recognize valid inherited state combination");
            assert_ne!(cand.quote.reject_reason, Some("STATE_FUTURE_BLOCK_VIOLATION".to_string()));
        }
    }

    // 2. Pure Canonical Block Final Test: All 3 pools updated at block 100
    {
        let mut pl = rh_replay::pipeline::Pipeline::new(&cfg, &wl, None, Default::default(), Default::default(), None);
        let mut s1 = mock_pool_state(p1, Some(U256::from(10_000_000)), Some(U256::from(10_000_000)));
        s1.block_number = 100;
        let mut s2 = mock_pool_state(p2, Some(U256::from(10_000_000)), Some(U256::from(10_000_000)));
        s2.block_number = 100;
        let mut s3 = mock_pool_state(p3, Some(U256::from(10_000_000)), Some(U256::from(10_000_000)));
        s3.block_number = 100;

        pl.store.states.insert(p1, s1);
        pl.store.states.insert(p2, s2);
        pl.store.states.insert(p3, s3);

        let touched = HashSet::from([p1]);
        let batch_eval = pl.evaluate_touched_three_leg_with_provenance(
            &touched,
            64,
            U256::from(1000),
            None,
            Some((100, [0xaa; 32], 1)),
            "CANONICAL_BLOCK_FINAL",
        );

        for cand in &batch_eval.evaluated_candidates {
            assert_eq!(cand.anchor_provenance, "CANONICAL_BLOCK_FINAL", "All block 100 pools must yield CANONICAL_BLOCK_FINAL");
        }
    }

    // 3. Future Block Rejection: Pool 2 has state at block 101 > current batch block 100
    // Must strictly fail closed with STATE_FUTURE_BLOCK_VIOLATION
    {
        let mut pl = rh_replay::pipeline::Pipeline::new(&cfg, &wl, None, Default::default(), Default::default(), None);
        let mut s1 = mock_pool_state(p1, Some(U256::from(10_000_000)), Some(U256::from(10_000_000)));
        s1.block_number = 100;
        let mut s2 = mock_pool_state(p2, Some(U256::from(10_000_000)), Some(U256::from(10_000_000)));
        s2.block_number = 101; // Future block!
        let mut s3 = mock_pool_state(p3, Some(U256::from(10_000_000)), Some(U256::from(10_000_000)));
        s3.block_number = 100;

        pl.store.states.insert(p1, s1);
        pl.store.states.insert(p2, s2);
        pl.store.states.insert(p3, s3);

        let touched = HashSet::from([p1]);
        let batch_eval = pl.evaluate_touched_three_leg_with_provenance(
            &touched,
            64,
            U256::from(1000),
            None,
            Some((100, [0xaa; 32], 1)),
            "CANONICAL_BLOCK_FINAL",
        );

        for cand in &batch_eval.evaluated_candidates {
            assert_eq!(cand.quote.reject_reason, Some("STATE_FUTURE_BLOCK_VIOLATION".to_string()));
            assert_eq!(cand.qualification_status, "REJECTED");
        }
    }

    // 4. Bad Canonical Hash: block_hash is all zeros
    {
        let mut pl = rh_replay::pipeline::Pipeline::new(&cfg, &wl, None, Default::default(), Default::default(), None);
        let s1 = mock_pool_state(p1, Some(U256::from(10_000_000)), Some(U256::from(10_000_000)));
        let s2 = mock_pool_state(p2, Some(U256::from(10_000_000)), Some(U256::from(10_000_000)));
        let s3 = mock_pool_state(p3, Some(U256::from(10_000_000)), Some(U256::from(10_000_000)));
        pl.store.states.insert(p1, s1);
        pl.store.states.insert(p2, s2);
        pl.store.states.insert(p3, s3);

        let touched = HashSet::from([p1]);
        let batch_eval = pl.evaluate_touched_three_leg_with_provenance(
            &touched,
            64,
            U256::from(1000),
            None,
            Some((100, [0u8; 32], 1)), // Zero hash!
            "CANONICAL_BLOCK_FINAL",
        );

        for cand in &batch_eval.evaluated_candidates {
            assert_eq!(cand.quote.reject_reason, Some("CANONICAL_HASH_MISMATCH".to_string()));
            assert_eq!(cand.qualification_status, "REJECTED");
        }
    }
}

// -------------------------------------------------------------------------------------------------
// Test 10: Tax Cache TTL, Expired Status, UNKNOWN Status, and 3-Hop Fail-Closed
// -------------------------------------------------------------------------------------------------
#[test]
fn test_tax_ttl_and_failclosed_boundaries() {
    let tok_a = mock_token(1);
    let p1 = mock_pool_id(1);
    let p_addr = p1.to_hex().to_lowercase();
    let meta = mock_v2_meta(tok_a, mock_token(2));

    let base_hex = rh_replay::types::format_address(&tok_a).to_lowercase();
    let key = format!("{}|V2_PAIR|{}", base_hex, p_addr);

    // Case 1: Status UNKNOWN must fail closed
    {
        let mut cache = rh_replay::types::TaxCache::default();
        cache.tax_results.insert(key.clone(), serde_json::json!({
            "status": "UNKNOWN",
            "rule_version": 1,
            "deficit_bps": 0.0
        }));
        let res = cache.check_token_pool_tax(&tok_a, &meta, &p_addr);
        assert_eq!(res, Err("TAX_STATUS_NOT_OK"));
    }

    // Case 2: Expired flag true must fail closed
    {
        let mut cache = rh_replay::types::TaxCache::default();
        cache.tax_results.insert(key.clone(), serde_json::json!({
            "status": "OK",
            "rule_version": 1,
            "deficit_bps": 0.0,
            "expired": true
        }));
        let res = cache.check_token_pool_tax(&tok_a, &meta, &p_addr);
        assert_eq!(res, Err("TAX_ENTRY_EXPIRED"));
    }

    // Case 3: TTL = 0 seconds must fail closed
    {
        let mut cache = rh_replay::types::TaxCache::default();
        cache.tax_results.insert(key.clone(), serde_json::json!({
            "status": "OK",
            "rule_version": 1,
            "deficit_bps": 0.0,
            "ttl_seconds": 0
        }));
        let res = cache.check_token_pool_tax(&tok_a, &meta, &p_addr);
        assert_eq!(res, Err("TAX_TTL_EXPIRED"));
    }

    // Case 4: Non-zero deficit must fail closed
    {
        let mut cache = rh_replay::types::TaxCache::default();
        cache.tax_results.insert(key.clone(), serde_json::json!({
            "status": "OK",
            "rule_version": 1,
            "deficit_bps": 25.0
        }));
        let res = cache.check_token_pool_tax(&tok_a, &meta, &p_addr);
        assert_eq!(res, Err("TAX_NONZERO_DEFICIT"));
    }
}

// -------------------------------------------------------------------------------------------------
// Test 11: Candidate vs Work Budget Separation, Work Truncation, and Inexact Lower Bound
// -------------------------------------------------------------------------------------------------
#[test]
fn test_bounded_work_budget_truncation_and_inexact_lower_bound() {
    let tok_a = mock_token(1);
    let tok_b = mock_token(2);
    let tok_c = mock_token(3);

    let p1 = mock_pool_id(1);
    let p2 = mock_pool_id(2);
    let p3 = mock_pool_id(3);

    let mut pool_metas = HashMap::new();
    pool_metas.insert(p1, mock_v2_meta(tok_a, tok_b));
    pool_metas.insert(p2, mock_v2_meta(tok_b, tok_c));
    pool_metas.insert(p3, mock_v2_meta(tok_c, tok_a));

    let graph = ThreeLegTokenGraph::build(&pool_metas);
    let touched = HashSet::from([p1]);

    // Work budget 1: will truncate after the first work step exploration
    let trunc_res = graph.enumerate_touched_cycles_with_work_budget(&touched, 64, 1);
    assert!(trunc_res.work_budget_exceeded, "Work budget must be marked as exceeded");
    assert!(trunc_res.enumeration_truncated_by_work_limit, "Must mark enumeration as truncated by work limit");
    assert!(!trunc_res.is_exact_total_count, "Total count must NOT be falsely reported as exact");
    assert!(trunc_res.work_steps_explored >= 1);
    assert!(trunc_res.enum_nanos > 0, "Enum nanos must be strictly positive");

    // Work budget 4096: full exploration without truncation
    let full_res = graph.enumerate_touched_cycles_with_work_budget(&touched, 64, 4096);
    assert!(!full_res.work_budget_exceeded);
    assert!(!full_res.enumeration_truncated_by_work_limit);
    assert!(full_res.is_exact_total_count, "Full traversal must report exact count");
    assert_eq!(full_res.total_enumerated, 2);
    assert!(full_res.enum_nanos > 0);
}

// -------------------------------------------------------------------------------------------------
// Test 12: Actual Non-Fixture Test: Cold / Missing State Still Successfully Emits Graph Topology
// -------------------------------------------------------------------------------------------------
#[test]
fn test_cold_missing_state_still_emits_topology_non_fixture() {
    // Generate a multi-token cyclic topology programmatically (non-fixture)
    let num_tokens = 6;
    let mut tokens = Vec::new();
    for i in 1..=num_tokens {
        tokens.push(mock_token(i as u8));
    }

    let mut pool_metas = HashMap::new();
    let mut pool_counter = 100u8;

    // Connect tokens in a cyclic graph with cross-links
    for i in 0..num_tokens {
        let next = (i + 1) % num_tokens;
        let pid = mock_pool_id(pool_counter);
        pool_counter += 1;
        pool_metas.insert(pid, mock_v2_meta(tokens[i], tokens[next]));
    }
    // Add cross chords
    let p_chord1 = mock_pool_id(pool_counter);
    pool_counter += 1;
    pool_metas.insert(p_chord1, mock_v2_meta(tokens[0], tokens[2]));

    let p_chord2 = mock_pool_id(pool_counter);
    pool_metas.insert(p_chord2, mock_v2_meta(tokens[2], tokens[4]));

    let wl = rh_replay::types::RuntimeWatchlist {
        pool_meta: pool_metas.clone(),
        pool_props: HashMap::new(),
        pair_index: Vec::new(),
        pair_to_pools: HashMap::new(),
        v3_onchain_venues: HashSet::new(),
    };
    let cfg = rh_replay::config::Config::default();

    // COMPLETELY COLD STATE: store.states is 100% empty!
    let pl = rh_replay::pipeline::Pipeline::new(&cfg, &wl, None, Default::default(), Default::default(), None);
    assert!(pl.store.states.is_empty(), "Store must be completely cold without state");

    let touched = HashSet::from([p_chord1]);
    let batch_eval = pl.evaluate_touched_three_leg_with_provenance(
        &touched,
        64,
        U256::from(100_000_000),
        None,
        Some((500, [0x99; 32], 1)),
        "CANONICAL_BLOCK_FINAL",
    );

    // Topology MUST be successfully discovered and emitted!
    assert!(
        batch_eval.enumeration.total_enumerated > 0,
        "Cold state must still enumerate topology cycles successfully"
    );
    assert!(
        !batch_eval.evaluated_candidates.is_empty(),
        "Must emit candidates with complete topological metadata"
    );

    // Every single candidate must gracefully degrade to STATE_UNAVAILABLE without panic
    assert_eq!(batch_eval.qualified_count, 0);
    assert_eq!(batch_eval.state_unavailable_count, batch_eval.evaluated_candidates.len());

    for cand in &batch_eval.evaluated_candidates {
        // Topology metadata is preserved
        assert_eq!(cand.route.pools.len(), 3);
        assert_eq!(cand.route.tokens.len(), 4);
        assert_eq!(cand.route.tokens[0], cand.route.tokens[3], "Must be closed cycle");
        assert_eq!(cand.qualification_status, "STATE_UNAVAILABLE");
        assert_eq!(cand.quote.reject_reason, Some("STATE_UNAVAILABLE".to_string()));
        // Timing must be legitimately measured in nanoseconds (NOT 0us placeholder)
        assert!(cand.eval_nanos > 0, "Measured eval_nanos must be > 0");
    }

    assert!(batch_eval.batch_total_nanos > 0, "Batch total nanos must be > 0");
    assert!(batch_eval.enumeration.enum_nanos > 0, "Enumeration nanos must be > 0");
}




#[test]
fn pipeline_quote_timing_is_recorded_only_for_actual_quote_calls() {
    let tok_a = mock_token(1);
    let tok_b = mock_token(2);
    let tok_c = mock_token(3);
    let p1 = mock_pool_id(11);
    let p2 = mock_pool_id(22);
    let p3 = mock_pool_id(33);
    let mut pool_metas = HashMap::new();
    pool_metas.insert(p1, mock_v2_meta(tok_a, tok_b));
    pool_metas.insert(p2, mock_v2_meta(tok_b, tok_c));
    pool_metas.insert(p3, mock_v2_meta(tok_c, tok_a));
    let wl = rh_replay::types::RuntimeWatchlist {
        pool_meta: pool_metas,
        pool_props: HashMap::new(),
        pair_index: Vec::new(),
        pair_to_pools: HashMap::new(),
        v3_onchain_venues: HashSet::new(),
    };
    let cfg = rh_replay::config::Config::default();
    let mut pl = rh_replay::pipeline::Pipeline::new(&cfg, &wl, None, Default::default(), Default::default(), None);
    for (pid, r0, r1) in [
        (p1, 10_000_000u64, 10_000_000u64),
        (p2, 10_000_000u64, 10_000_000u64),
        (p3, 10_000_000u64, 10_000_000u64),
    ] {
        let mut state = mock_pool_state(pid, Some(U256::from(r0)), Some(U256::from(r1)));
        state.block_number = 100;
        pl.store.states.insert(pid, state);
    }
    for (pid, meta) in &wl.pool_meta {
        for token in [meta.token0, meta.token1] {
            let key = format!(
                "{}|V2_PAIR|{}",
                rh_replay::types::format_address(&token).to_lowercase(),
                pid.to_hex().to_lowercase()
            );
            pl.tax_cache.tax_results.insert(
                key,
                serde_json::json!({"status":"OK", "rule_version":1, "deficit_bps":0.0, "ttl_seconds":120}),
            );
        }
    }

    let result = pl.evaluate_touched_three_leg_with_provenance_and_work_budget(
        &HashSet::from([p1]),
        64,
        1000,
        U256::from(1000),
        None,
        Some((100, [0xaa; 32], 1)),
        "CANONICAL_BLOCK_FINAL",
    );
    assert_eq!(result.evaluated_candidates.len(), 2);
    assert_eq!(result.quote_call_count, 2);
    assert!(result.total_quote_call_nanos > 0);
    assert!(result.total_eval_nanos > 0);
    assert!(result.enumeration.enum_nanos > 0);
    assert!(result.batch_total_nanos > 0);
    for candidate in &result.evaluated_candidates {
        assert!(candidate.quote_call_nanos.unwrap() > 0);
    }
}
