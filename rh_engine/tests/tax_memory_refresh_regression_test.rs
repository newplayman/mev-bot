//! T026-M: Regression tests for int6 TaxCache "Disk Fresh / In-Memory Stale" refusal combination.
//!
//! Verifies:
//! 1. TaxCache loaded from disk retains in-memory snapshot and does NOT automatically refresh when disk file changes.
//! 2. In-memory stale entries (> 86400s TTL) strictly return `CachedTaxStatus::UNKNOWN` under `lookup_live`.
//! 3. Overwriting the disk file with fresh zero-tax entries leaves the retained in-memory object unchanged (still `UNKNOWN`).
//! 4. A newly loaded TaxCache instance from the overwritten disk file immediately returns `KNOWN` with 0.0 deficits on both legs.
//! 5. Passing the stale in-memory tax status to `order_to_submit_input` fails closed with refusal code `PLAN_TAX_UNKNOWN` prior to signing.
//! 6. Passing the refreshed tax status with identical candidate fields cleanly passes the adapter gate.

mod common;

use rh_engine::order_adapter::{order_to_submit_input, AdapterInput, AdapterRefusal, OrderAdapterConfig};
use rh_engine::PoolWhitelist;
use rh_plan::tax::{classify_base_tax, BaseTaxVerdict};
use rh_plan::LivePlanConfig;
use rh_quote::types::CachedTaxStatus;
use rh_replay::types::{parse_address, PoolMeta, TaxCache, DEFAULT_MAX_TAX_CACHE_AGE_SECONDS};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

const HEAD_BLOCK: u64 = 80_507_010;

/// Temporary test directory RAII guard ensuring dedicated scratch paths and clean teardown.
struct TestTempDir {
    path: PathBuf,
}

impl TestTempDir {
    fn new(name: &str) -> Self {
        let base_tmp = std::env::var("TMPDIR").unwrap_or_else(|_| "/tmp".to_string());
        let unique_id = format!(
            "{}_{}_{}",
            name,
            SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos(),
            std::process::id()
        );
        let path = PathBuf::from(base_tmp).join(unique_id);
        fs::create_dir_all(&path).expect("failed to create test temporary directory");
        Self { path }
    }

    fn path(&self) -> &Path {
        &self.path
    }
}

impl Drop for TestTempDir {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.path);
    }
}

fn compute_file_sha256(path: &Path) -> String {
    let bytes = fs::read(path).expect("failed to read file for sha256");
    let mut hasher = Sha256::new();
    hasher.update(&bytes);
    hex::encode(hasher.finalize())
}

fn dummy_v2_meta() -> PoolMeta {
    PoolMeta {
        token0: [0u8; 20],
        token1: [0u8; 20],
        fee: None,
        is_v3: false,
        is_v4: false,
        tick_spacing: None,
        hooks: None,
        usd_volume: None,
        factory: None,
    }
}

fn plan_cfg_json() -> Value {
    json!({
        "executor_version": "v2",
        "min_effective_excess_bps": 3.0,
        "v2_guard_band": "profit_band",
        "v2_guard_residual_cap": "on",
        "v2_guard_residual_gas": "once",
        "max_amount_in_by_asset": {
            common::WETH: "10000000000000000000",
            common::USDG: "500000000"
        },
        "quote_tokens": {
            common::WETH: 18,
            common::USDG: 6
        }
    })
}

fn plan_cfg() -> LivePlanConfig {
    LivePlanConfig::from_json_strict(&plan_cfg_json()).unwrap()
}

fn whitelist() -> PoolWhitelist {
    PoolWhitelist::parse_str(&format!(
        r#"["{}","{}"]"#,
        common::POOL_A,
        common::POOL_B
    ))
    .unwrap()
}

fn apply_tax_status_to_order(order: &mut Value, cached_tax: &CachedTaxStatus) {
    let map = order.as_object_mut().expect("order must be json object");
    map.insert("tax_status".to_string(), json!(cached_tax.status));
    match cached_tax.deficit_bps_cheap {
        Some(dc) => map.insert("tax_deficit_bps_cheap".to_string(), json!(dc)),
        None => map.remove("tax_deficit_bps_cheap"),
    };
    match cached_tax.deficit_bps_expensive {
        Some(de) => map.insert("tax_deficit_bps_expensive".to_string(), json!(de)),
        None => map.remove("tax_deficit_bps_expensive"),
    };
    if cached_tax.status == "KNOWN"
        && cached_tax.deficit_bps_cheap == Some(0.0)
        && cached_tax.deficit_bps_expensive == Some(0.0)
    {
        map.insert("tax_cost_usd".to_string(), json!("0x0.0p+0"));
    }
}

/// Requirement 2:
/// Tests the three-stage matrix for TaxCache "Disk Fresh / In-Memory Stale":
/// a. Initial in-memory object with expired entries returns UNKNOWN on lookup_live.
/// b. Overwriting the underlying disk file with fresh data leaves the retained in-memory object UNKNOWN.
/// c. Reloading a fresh TaxCache object from the overwritten file returns KNOWN with 0.0 deficits.
#[test]
fn test_regression_disk_fresh_memory_stale_lookup_live_three_stage_matrix() {
    let temp_dir = TestTempDir::new("t026_matrix");
    let cache_file = temp_dir.path().join("tax_cache.json");

    // 1. Stage A: write expired entries (> 86,400s TTL)
    let expired_age_s = 100_000u64;
    assert!(
        expired_age_s > DEFAULT_MAX_TAX_CACHE_AGE_SECONDS,
        "expired age {} must exceed TTL threshold {}",
        expired_age_s,
        DEFAULT_MAX_TAX_CACHE_AGE_SECONDS
    );
    let expired_diff_s = expired_age_s - DEFAULT_MAX_TAX_CACHE_AGE_SECONDS;
    assert_eq!(expired_diff_s, 13_600);

    let expired_json_str = common::tax_stale_expired_json(expired_age_s);
    fs::write(&cache_file, &expired_json_str).expect("failed to write initial expired cache");

    let sha_expired = compute_file_sha256(&cache_file);
    assert!(!sha_expired.is_empty());

    // Load initial in-memory TaxCache
    let memory_cache = TaxCache::load_from_file(&cache_file).expect("initial load failed");
    assert_eq!(memory_cache.tax_results.len(), 2);

    let tok_base = parse_address(common::WETH).unwrap();
    let meta_c = dummy_v2_meta();
    let meta_e = dummy_v2_meta();

    // Positive/Negative proof a: in-memory lookup_live returns UNKNOWN
    let status_a = memory_cache.lookup_live(&tok_base, &meta_c, &meta_e, common::POOL_A, common::POOL_B);
    assert_eq!(status_a.status, "UNKNOWN", "expired in-memory entry must be UNKNOWN");
    assert_eq!(status_a.deficit_bps_cheap, None);
    assert_eq!(status_a.deficit_bps_expensive, None);

    // 2. Stage B: overwrite the disk file with fresh, valid 2-leg entries
    let fresh_json_str = common::tax_known_zero_json();
    fs::write(&cache_file, &fresh_json_str).expect("failed to overwrite disk cache file");

    let sha_fresh = compute_file_sha256(&cache_file);
    assert_ne!(
        sha_expired, sha_fresh,
        "disk file content SHA-256 must physically change upon overwrite"
    );

    // Positive/Negative proof b: retained in-memory object lookup_live is STILL UNKNOWN
    // Crucial: we do NOT reload memory_cache here
    let status_b = memory_cache.lookup_live(&tok_base, &meta_c, &meta_e, common::POOL_A, common::POOL_B);
    assert_eq!(
        status_b.status, "UNKNOWN",
        "retained in-memory cache must remain UNKNOWN despite disk update"
    );
    assert_eq!(status_b.deficit_bps_cheap, None);
    assert_eq!(status_b.deficit_bps_expensive, None);

    // 3. Stage C: reload a fresh TaxCache object from the overwritten disk file
    let fresh_cache = TaxCache::load_from_file(&cache_file).expect("fresh load from updated disk failed");
    let status_c = fresh_cache.lookup_live(&tok_base, &meta_c, &meta_e, common::POOL_A, common::POOL_B);

    // Positive/Negative proof c: newly loaded object lookup_live is KNOWN and zero-tax on both legs
    assert_eq!(status_c.status, "KNOWN", "newly loaded TaxCache must be KNOWN");
    assert_eq!(status_c.deficit_bps_cheap, Some(0.0), "leg A deficit must be 0.0");
    assert_eq!(status_c.deficit_bps_expensive, Some(0.0), "leg B deficit must be 0.0");
}

/// Requirement 3:
/// Tests feeding the actual CachedTaxStatus from (a/b) and (c) into the pre-signing
/// order_adapter tax gate (`order_to_submit_input`).
/// Ensures:
/// - Candidate order with (b) status is strictly refused with `PLAN_TAX_UNKNOWN`.
/// - Same candidate order with (c) status cleanly passes the adapter tax gate to `SubmitInput`.
/// - Classification via `rh_plan::tax::classify_base_tax` agrees across crates.
#[test]
fn test_regression_order_adapter_tax_gate_blocks_stale_memory_passes_fresh() {
    let temp_dir = TestTempDir::new("t026_adapter");
    let cache_file = temp_dir.path().join("adapter_tax_cache.json");

    // 1. Setup expired cache and load initial in-memory object
    let expired_age_s = 90_000u64; // > 86400s
    fs::write(&cache_file, common::tax_stale_expired_json(expired_age_s)).unwrap();
    let memory_cache = TaxCache::load_from_file(&cache_file).unwrap();

    let tok_base = parse_address(common::WETH).unwrap();
    let meta_c = dummy_v2_meta();
    let meta_e = dummy_v2_meta();

    // Verify in-memory lookup_live yields UNKNOWN (Stage a)
    let status_a = memory_cache.lookup_live(&tok_base, &meta_c, &meta_e, common::POOL_A, common::POOL_B);
    assert_eq!(status_a.status, "UNKNOWN");

    // 2. Overwrite disk with fresh zero-tax cache
    fs::write(&cache_file, common::tax_known_zero_json()).unwrap();

    // Verify retained in-memory object still yields UNKNOWN (Stage b)
    let status_b = memory_cache.lookup_live(&tok_base, &meta_c, &meta_e, common::POOL_A, common::POOL_B);
    assert_eq!(status_b.status, "UNKNOWN");

    // Reload fresh cache (Stage c)
    let fresh_cache = TaxCache::load_from_file(&cache_file).unwrap();
    let status_c = fresh_cache.lookup_live(&tok_base, &meta_c, &meta_e, common::POOL_A, common::POOL_B);
    assert_eq!(status_c.status, "KNOWN");
    assert_eq!(status_c.deficit_bps_cheap, Some(0.0));
    assert_eq!(status_c.deficit_bps_expensive, Some(0.0));

    // 3. Generate a real golden candidate order via common fixtures (Pipeline driven by synthetic Sync logs)
    let pipe_dir = temp_dir.path().join("pipe");
    fs::create_dir_all(&pipe_dir).unwrap();
    let mut orders = common::real_pipeline_orders(&pipe_dir, &common::tax_known_zero_json(), HEAD_BLOCK);
    assert_eq!(orders.len(), 1, "fixture must produce exactly 1 baseline order");
    let base_order = orders.remove(0);

    let wl = whitelist();
    let cfg = OrderAdapterConfig {
        eth_usd_start: Some(2705.0),
        ..Default::default()
    };
    let pc = plan_cfg();
    let pc_json = plan_cfg_json();

    let now_wall = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_secs_f64();

    // 4. Test Negative Case (b): Apply retained in-memory UNKNOWN tax status
    let mut order_neg_b = base_order.clone();
    apply_tax_status_to_order(&mut order_neg_b, &status_b);

    let inp_neg = AdapterInput {
        order: &order_neg_b,
        detected_at_utc: now_wall,
        now_wall,
        head: HEAD_BLOCK,
        gas_price_wei: 20_126_000,
        nonce: 1,
    };

    let result_neg = order_to_submit_input(&inp_neg, Some(&wl), &cfg, &pc, &pc_json);
    assert!(result_neg.is_err(), "order with UNKNOWN tax status MUST be refused");
    let refusal: AdapterRefusal = result_neg.unwrap_err();
    assert_eq!(
        refusal.code, "PLAN_TAX_UNKNOWN",
        "refusal code must strictly match PLAN_TAX_UNKNOWN"
    );
    assert!(
        refusal.detail.contains("tokenBase transfer tax is unknown"),
        "refusal detail must explain tax unknown: {}",
        refusal.detail
    );

    // Cross-crate check with rh_plan::tax::classify_base_tax
    let plan_verdict_neg = classify_base_tax(Some(&status_b.status), &order_neg_b);
    assert_eq!(
        plan_verdict_neg,
        BaseTaxVerdict::Unknown,
        "rh_plan classify_base_tax must classify UNKNOWN as Unknown"
    );

    // 5. Test Positive Case (c): Apply reloaded KNOWN zero-tax status to identical candidate fields
    let mut order_pos_c = base_order.clone();
    apply_tax_status_to_order(&mut order_pos_c, &status_c);

    let inp_pos = AdapterInput {
        order: &order_pos_c,
        detected_at_utc: now_wall,
        now_wall,
        head: HEAD_BLOCK,
        gas_price_wei: 20_126_000,
        nonce: 1,
    };

    let result_pos = order_to_submit_input(&inp_pos, Some(&wl), &cfg, &pc, &pc_json);
    assert!(
        result_pos.is_ok(),
        "order with fresh KNOWN zero tax status MUST cleanly pass adapter: {:?}",
        result_pos.err()
    );
    let submit_input = result_pos.unwrap();
    assert_eq!(submit_input.l2_head_block, HEAD_BLOCK);
    assert_eq!(submit_input.nonce, 1);

    // Cross-crate check with rh_plan::tax::classify_base_tax
    let plan_verdict_pos = classify_base_tax(Some(&status_c.status), &order_pos_c);
    assert_eq!(
        plan_verdict_pos,
        BaseTaxVerdict::Clear,
        "rh_plan classify_base_tax must classify KNOWN zero-tax as Clear"
    );
}
