#![cfg(feature = "tri3")]

use rh_core::amm_state::PoolState;
use rh_core::types::{parse_address, PoolId, Venue};
use rh_engine::tri_runner::{TriConfig, TriContext, TriDecisionRecord};
use rh_replay::config::Config;
use rh_replay::pipeline::{pid_key, Pipeline};
use rh_replay::types::{PairPersistenceTable, RuntimeWatchlist, TaxCache, USDG_ADDRESS};
use ruint::aliases::U256;
use sha2::{Digest, Sha256};
use std::collections::{BTreeSet, HashMap};
use std::fs::File;
use std::io::{BufRead, BufReader};
use tempfile::tempdir;

fn addr(hex_str: &str) -> [u8; 20] {
    parse_address(hex_str).unwrap()
}

fn make_pool_state(
    pool: PoolId,
    venue: Venue,
    pair: ([u8; 20], [u8; 20]),
    reserve0: Option<U256>,
    reserve1: Option<U256>,
) -> PoolState {
    PoolState {
        pool,
        venue,
        pair,
        price: 1.0,
        block_number: 100,
        tx_hash: None,
        log_index: None,
        updated_local_monotonic_ns: 0,
        updated_wall_utc: 0.0,
        reserve0,
        reserve1,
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

fn build_mock_v2_pool(
    pool_hex: &str,
    tok0: [u8; 20],
    tok1: [u8; 20],
    r0: U256,
    r1: U256,
) -> (PoolId, rh_core::types::PoolMeta, PoolState) {
    let pid = PoolId::Address(addr(pool_hex));
    let meta = rh_core::types::PoolMeta {
        token0: tok0,
        token1: tok1,
        fee: Some(30),
        is_v3: false,
        is_v4: false,
        tick_spacing: None,
        hooks: None,
        factory: Some(addr("0x0000000000000000000000000000000000000001")),
        usd_volume: Some(100_000.0),
    };
    let state = make_pool_state(pid, Venue::V2, (tok0, tok1), Some(r0), Some(r1));
    (pid, meta, state)
}

fn make_watchlist(pool_meta: HashMap<PoolId, rh_core::types::PoolMeta>) -> RuntimeWatchlist {
    RuntimeWatchlist {
        pool_meta,
        pool_props: HashMap::new(),
        pair_index: Vec::new(),
        pair_to_pools: HashMap::new(),
        v3_onchain_venues: std::collections::HashSet::new(),
    }
}

fn create_tri_pipeline<'a>(
    cfg: &'a Config,
    wl: &'a RuntimeWatchlist,
) -> Pipeline<'a> {
    Pipeline::new(
        cfg,
        wl,
        None,
        TaxCache::default(),
        PairPersistenceTable::default(),
        Some(2500.0),
    )
}

#[test]
fn test_tri_disabled_zero_output() {
    let dir = tempdir().unwrap();
    let out_dir = dir.path();
    let cfg = Config::default();

    let b = USDG_ADDRESS;
    let x = addr("0x2222222222222222222222222222222222222222");
    let y = addr("0x3333333333333333333333333333333333333333");

    let (p0_id, p0_meta, s0) = build_mock_v2_pool(
        "0x1111111111111111111111111111111111111111",
        b,
        x,
        U256::from(10_000_000_000_000u64),
        U256::from(20_000_000_000_000u64),
    );
    let (p1_id, p1_meta, s1) = build_mock_v2_pool(
        "0x4444444444444444444444444444444444444444",
        x,
        y,
        U256::from(10_000_000_000_000u64),
        U256::from(30_000_000_000_000u64),
    );
    let (p2_id, p2_meta, s2) = build_mock_v2_pool(
        "0x5555555555555555555555555555555555555555",
        y,
        b,
        U256::from(100_000_000_000_000u64),
        U256::from(25_000_000_000_000u64),
    );

    let mut pool_meta = HashMap::new();
    pool_meta.insert(p0_id, p0_meta);
    pool_meta.insert(p1_id, p1_meta);
    pool_meta.insert(p2_id, p2_meta);

    let wl = make_watchlist(pool_meta);

    let mut pl = create_tri_pipeline(&cfg, &wl);
    pl.store.states.insert(p0_id, s0);
    pl.store.states.insert(p1_id, s1);
    pl.store.states.insert(p2_id, s2);

    let tri_cfg = TriConfig {
        enable_tri: false,
        ..Default::default()
    };
    let mut tri_ctx = TriContext::new(&wl, Some(&pl.v2_fee_table), out_dir, tri_cfg).unwrap();

    let mut touched = BTreeSet::new();
    touched.insert(pid_key(&p0_id));

    tri_ctx.on_block_end(100, 12345.0, &touched, &pl).unwrap();

    assert!(!out_dir.join("tri_decisions.jsonl").exists());
    let metrics = tri_ctx.to_metrics_json();
    assert_eq!(metrics["blocks"], 0);
    assert_eq!(metrics["total_decisions_produced"], 0);
}

#[test]
fn test_tri_positive_profit_output() {
    let dir = tempdir().unwrap();
    let out_dir = dir.path();
    let cfg = Config::default();

    let b = USDG_ADDRESS;
    let x = addr("0x2222222222222222222222222222222222222222");
    let y = addr("0x3333333333333333333333333333333333333333");

    // Cycle math:
    // Leg 0 (b -> x): r0 = 100k USDG, r1 = 200k X (rate ~ 2)
    // Leg 1 (x -> y): r0 = 100k X, r1 = 300k Y (rate ~ 3)
    // Leg 2 (y -> b): r0 = 1M Y, r1 = 250k USDG (rate ~ 0.25)
    // Product of rates = 2 * 3 * 0.25 = 1.5 => huge profit!
    let (p0_id, p0_meta, s0) = build_mock_v2_pool(
        "0x1111111111111111111111111111111111111111",
        b,
        x,
        U256::from(100_000_000_000u64), // 100k * 10^6
        U256::from(200_000_000_000u64),
    );
    let (p1_id, p1_meta, s1) = build_mock_v2_pool(
        "0x4444444444444444444444444444444444444444",
        x,
        y,
        U256::from(100_000_000_000u64),
        U256::from(300_000_000_000u64),
    );
    let (p2_id, p2_meta, s2) = build_mock_v2_pool(
        "0x5555555555555555555555555555555555555555",
        y,
        b,
        U256::from(1_000_000_000_000u64),
        U256::from(250_000_000_000u64),
    );

    let mut pool_meta = HashMap::new();
    pool_meta.insert(p0_id, p0_meta);
    pool_meta.insert(p1_id, p1_meta);
    pool_meta.insert(p2_id, p2_meta);

    let wl = make_watchlist(pool_meta);

    let mut pl = create_tri_pipeline(&cfg, &wl);
    pl.store.states.insert(p0_id, s0);
    pl.store.states.insert(p1_id, s1);
    pl.store.states.insert(p2_id, s2);

    let tri_cfg = TriConfig {
        enable_tri: true,
        ..Default::default()
    };
    let mut tri_ctx = TriContext::new(&wl, Some(&pl.v2_fee_table), out_dir, tri_cfg).unwrap();

    let mut touched = BTreeSet::new();
    touched.insert(pid_key(&p0_id));

    tri_ctx.on_block_end(123456, 1728300000.5, &touched, &pl).unwrap();

    let tri_file = out_dir.join("tri_decisions.jsonl");
    assert!(tri_file.exists());
    assert!(
        !out_dir.join("decisions.jsonl").exists(),
        "tri output must stay isolated from the two-leg decisions file"
    );

    let f = File::open(&tri_file).unwrap();
    let reader = BufReader::new(f);
    let lines: Vec<String> = reader.lines().map(|l| l.unwrap()).collect();

    assert!(!lines.is_empty(), "Should produce at least 1 tri decision record");
    let rec: TriDecisionRecord = serde_json::from_str(&lines[0]).unwrap();

    assert_eq!(rec.block, 123456);
    assert_eq!(rec.block_ts, 1728300000.5);
    assert_eq!(rec.trigger_pool, pid_key(&p0_id));
    assert!(rec.state_complete);
    assert!(rec.state_incomplete_reason.is_none());
    assert_eq!(rec.gas_estimate, "ESTIMATE");
    assert!(rec.gross_usd.is_some() && rec.gross_usd.unwrap() > 0.0);
    assert!(rec.net_usd.is_some() && rec.net_usd.unwrap() > 0.0);
    assert_ne!(rec.best_in, "0");
    assert_ne!(rec.legs_out[0], "0");
    assert_ne!(rec.legs_out[1], "0");
    assert_ne!(rec.legs_out[2], "0");
}

#[test]
fn test_tri_state_uninitialized_marked() {
    let dir = tempdir().unwrap();
    let out_dir = dir.path();
    let cfg = Config::default();

    let b = USDG_ADDRESS;
    let x = addr("0x2222222222222222222222222222222222222222");
    let y = addr("0x3333333333333333333333333333333333333333");

    let (p0_id, p0_meta, s0) = build_mock_v2_pool(
        "0x1111111111111111111111111111111111111111",
        b,
        x,
        U256::from(100_000_000_000u64),
        U256::from(200_000_000_000u64),
    );
    let (p1_id, p1_meta, _s1) = build_mock_v2_pool(
        "0x4444444444444444444444444444444444444444",
        x,
        y,
        U256::from(100_000_000_000u64),
        U256::from(300_000_000_000u64),
    );
    let (p2_id, p2_meta, s2) = build_mock_v2_pool(
        "0x5555555555555555555555555555555555555555",
        y,
        b,
        U256::from(1_000_000_000_000u64),
        U256::from(250_000_000_000u64),
    );

    let mut pool_meta = HashMap::new();
    pool_meta.insert(p0_id, p0_meta);
    pool_meta.insert(p1_id, p1_meta);
    pool_meta.insert(p2_id, p2_meta);

    let wl = make_watchlist(pool_meta);

    let mut pl = create_tri_pipeline(&cfg, &wl);
    pl.store.states.insert(p0_id, s0);
    // Intentionally DO NOT insert s1 (missing pool state for leg 1)
    pl.store.states.insert(p2_id, s2);

    let tri_cfg = TriConfig {
        enable_tri: true,
        ..Default::default()
    };
    let mut tri_ctx = TriContext::new(&wl, Some(&pl.v2_fee_table), out_dir, tri_cfg).unwrap();

    let mut touched = BTreeSet::new();
    touched.insert(pid_key(&p0_id));

    tri_ctx.on_block_end(123457, 1728300001.0, &touched, &pl).unwrap();

    let tri_file = out_dir.join("tri_decisions.jsonl");
    assert!(tri_file.exists());

    let f = File::open(&tri_file).unwrap();
    let reader = BufReader::new(f);
    let lines: Vec<String> = reader.lines().map(|l| l.unwrap()).collect();

    assert!(!lines.is_empty());
    let rec: TriDecisionRecord = serde_json::from_str(&lines[0]).unwrap();

    assert!(!rec.state_complete, "Must mark state_complete = false");
    assert!(rec.state_incomplete_reason.is_some());
    let reason = rec.state_incomplete_reason.unwrap();
    assert!(reason.contains("MISSING_POOL_STATE"), "Reason was: {reason}");
    assert_eq!(rec.best_in, "0");
    assert_eq!(rec.gross_raw, "0");

    let metrics = tri_ctx.to_metrics_json();
    assert!(metrics["state_incomplete_count"].as_u64().unwrap() >= 1);
    assert!(metrics["state_incomplete_ratio"].as_f64().unwrap() > 0.0);
}

#[test]
fn test_tri_time_budget_truncation() {
    let dir = tempdir().unwrap();
    let out_dir = dir.path();
    let cfg = Config::default();

    let b = USDG_ADDRESS;
    let x = addr("0x2222222222222222222222222222222222222222");
    let y = addr("0x3333333333333333333333333333333333333333");

    let (p0_id, p0_meta, s0) = build_mock_v2_pool(
        "0x1111111111111111111111111111111111111111",
        b,
        x,
        U256::from(100_000_000_000u64),
        U256::from(200_000_000_000u64),
    );
    let (p1_id, p1_meta, s1) = build_mock_v2_pool(
        "0x4444444444444444444444444444444444444444",
        x,
        y,
        U256::from(100_000_000_000u64),
        U256::from(300_000_000_000u64),
    );
    let (p2_id, p2_meta, s2) = build_mock_v2_pool(
        "0x5555555555555555555555555555555555555555",
        y,
        b,
        U256::from(1_000_000_000_000u64),
        U256::from(250_000_000_000u64),
    );

    let mut pool_meta = HashMap::new();
    pool_meta.insert(p0_id, p0_meta);
    pool_meta.insert(p1_id, p1_meta);
    pool_meta.insert(p2_id, p2_meta);

    let wl = make_watchlist(pool_meta);

    let mut pl = create_tri_pipeline(&cfg, &wl);
    pl.store.states.insert(p0_id, s0);
    pl.store.states.insert(p1_id, s1);
    pl.store.states.insert(p2_id, s2);

    // Set time_budget_us to 0 to simulate instantaneous timeout
    let tri_cfg = TriConfig {
        enable_tri: true,
        time_budget_us: 0,
        ..Default::default()
    };
    let mut tri_ctx = TriContext::new(&wl, Some(&pl.v2_fee_table), out_dir, tri_cfg).unwrap();

    let mut touched = BTreeSet::new();
    touched.insert(pid_key(&p0_id));

    tri_ctx.on_block_end(123458, 1728300002.0, &touched, &pl).unwrap();

    let metrics = tri_ctx.to_metrics_json();
    assert_eq!(metrics["budget_truncated_blocks"], 1);
    assert_eq!(tri_ctx.stats.budget_truncated_blocks, 1);
    assert_eq!(metrics["total_decisions_produced"], 0);
    assert_eq!(std::fs::metadata(out_dir.join("tri_decisions.jsonl")).unwrap().len(), 0);
}

#[test]
fn test_two_leg_determinism_byte_identical_with_tri() {
    let _dir_base = tempdir().unwrap();
    let cfg = Config::default();

    let b = USDG_ADDRESS;
    let x = addr("0x2222222222222222222222222222222222222222");
    let y = addr("0x3333333333333333333333333333333333333333");

    let (p0_id, p0_meta, s0) = build_mock_v2_pool(
        "0x1111111111111111111111111111111111111111",
        b,
        x,
        U256::from(100_000_000_000u64),
        U256::from(200_000_000_000u64),
    );
    let (p1_id, p1_meta, s1) = build_mock_v2_pool(
        "0x4444444444444444444444444444444444444444",
        x,
        y,
        U256::from(100_000_000_000u64),
        U256::from(300_000_000_000u64),
    );
    let (p2_id, p2_meta, s2) = build_mock_v2_pool(
        "0x5555555555555555555555555555555555555555",
        y,
        b,
        U256::from(1_000_000_000_000u64),
        U256::from(250_000_000_000u64),
    );

    let mut pool_meta = HashMap::new();
    pool_meta.insert(p0_id, p0_meta);
    pool_meta.insert(p1_id, p1_meta);
    pool_meta.insert(p2_id, p2_meta);

    let wl = make_watchlist(pool_meta);

    let run_once = |enable_tri: bool| -> (String, Vec<u8>) {
        let dir = tempdir().unwrap();
        let out_dir = dir.path();
        let decisions_out_path = out_dir.join("decisions.jsonl");

        let mut pl = create_tri_pipeline(&cfg, &wl);
        pl.store.states.insert(p0_id, s0.clone());
        pl.store.states.insert(p1_id, s1.clone());
        pl.store.states.insert(p2_id, s2.clone());

        let decisions_file = File::create(&decisions_out_path).unwrap();
        let mut decisions_writer = std::io::BufWriter::new(decisions_file);

        let tri_cfg = TriConfig {
            enable_tri,
            ..Default::default()
        };
        let mut tri_ctx = TriContext::new(&wl, Some(&pl.v2_fee_table), out_dir, tri_cfg).unwrap();

        let mut current_block = 0u64;
        let mut block_ts = 0.0;
        let mut touched_pools = BTreeSet::new();

        // Feed logs across 2 blocks
        let logs = vec![
            (100u64, 1u64, 0u64, p0_id),
            (100u64, 2u64, 1u64, p1_id),
            (101u64, 1u64, 0u64, p2_id),
            (101u64, 2u64, 1u64, p0_id),
        ];

        for (blk, log_idx, tx_idx, pid) in logs {
            if current_block != blk {
                if current_block != 0 {
                    let _ = tri_ctx.on_block_end(current_block, block_ts, &touched_pools, &pl);
                }
                current_block = blk;
                block_ts = 1728300000.0 + blk as f64;
                touched_pools.clear();
            }

            touched_pools.insert(pid_key(&pid));

            let dec = serde_json::json!({
                "block": blk,
                "logIndex": log_idx,
                "txIndex": tx_idx,
                "pool": pid_key(&pid),
                "applied": true,
                "signals": [],
            });
            let line = serde_json::to_string(&dec).unwrap();
            use std::io::Write;
            decisions_writer.write_all(line.as_bytes()).unwrap();
            decisions_writer.write_all(b"\n").unwrap();
        }

        if current_block != 0 && !touched_pools.is_empty() {
            let _ = tri_ctx.on_block_end(current_block, block_ts, &touched_pools, &pl);
        }

        use std::io::Write;
        decisions_writer.flush().unwrap();

        let bytes = std::fs::read(&decisions_out_path).unwrap();
        let hash = format!("{:x}", Sha256::digest(&bytes));
        (hash, bytes)
    };

    let (hash_off, bytes_off) = run_once(false);
    let (hash_on, bytes_on) = run_once(true);

    println!("[Determinism Test] decisions.jsonl SHA256 (tri disabled): {}", hash_off);
    println!("[Determinism Test] decisions.jsonl SHA256 (tri enabled):  {}", hash_on);

    assert_eq!(hash_off, hash_on, "2-leg decisions.jsonl MUST be byte-identical when tri is enabled vs disabled");
    assert_eq!(bytes_off, bytes_on);
}
