use rh_replay::config::{Config, RunConfig};
use tempfile::tempdir;

/// RunConfig serializes / deserializes identically, and apply_to_config applies recorded values
/// for fields at their CLI default while leaving explicitly-set fields untouched.
#[test]
fn test_run_config_write_read_and_apply() {
    let dir = tempdir().unwrap();

    // Build a non-default RunConfig
    let recorded = RunConfig {
        quote_mode: rh_replay::config::QuoteMode::Legacy,
        min_pool_usd_volume: 2500.0,
        max_pair_close_le1_frac: 0.25,
        pair_persist_unknown: "drop".to_string(),
        min_pair_persist_p50_blocks: 5.0,
        min_net_profit_usd: 0.10,
        min_effective_excess_bps: 7.5,
        effective_fee_hurdle: "off".to_string(),
        skip_hooked_signals: false,
        max_quote_lag_blocks: 3,
        market_refs_interval: 120.0,
        bootstrap_concurrency: 8,
        base_fee_gwei: 0.5,
        orders_per_log: rh_replay::config::OrdersPerLog::Best1,
        quote_mode: rh_replay::config::QuoteMode::Legacy,
    };

    // Write
    recorded.write_to_dir(dir.path()).expect("write_to_dir must succeed");
    let json_path = dir.path().join("run_config.json");
    assert!(json_path.exists(), "run_config.json must be created");

    // Read back
    let read_back = RunConfig::read_from_dir(dir.path())
        .expect("read_from_dir must succeed")
        .expect("read_from_dir must find file");
    assert_eq!(recorded, read_back, "RunConfig must round-trip through JSON identically");

    // --- apply_to_config: all fields at default → all should be overridden ---
    let mut cfg = Config::default();
    let mismatches = RunConfig::apply_to_config(&recorded, &mut cfg);
    assert!(mismatches.is_empty(), "No CLI overrides: mismatches must be empty, got: {:?}", mismatches);
    assert_eq!(cfg.min_pool_usd_volume, 2500.0);
    assert_eq!(cfg.effective_fee_hurdle, "off");
    assert_eq!(cfg.max_quote_lag_blocks, 3);
    assert!(!cfg.skip_hooked_signals);
    assert_eq!(cfg.orders_per_log, rh_replay::config::OrdersPerLog::Best1);

    // --- apply_to_config: one field explicitly set on CLI → must not be overridden ---
    let mut cfg2 = Config {
        effective_fee_hurdle: "custom_override".to_string(),
        ..Default::default()
    };
    let mismatches2 = RunConfig::apply_to_config(&recorded, &mut cfg2);
    assert_eq!(mismatches2.len(), 1, "One CLI override must produce one mismatch entry");
    assert!(mismatches2[0].contains("effective_fee_hurdle"), "Mismatch must name the field");
    assert!(mismatches2[0].contains("using cli"), "Mismatch must note CLI wins");
    // The CLI value must be preserved
    assert_eq!(cfg2.effective_fee_hurdle, "custom_override");
    // But other fields at default must be applied
    assert_eq!(cfg2.min_pool_usd_volume, 2500.0);
}

/// read_from_dir returns Ok(None) when the file is absent.
#[test]
fn test_run_config_read_absent_returns_none() {
    let dir = tempdir().unwrap();
    let result = RunConfig::read_from_dir(dir.path()).expect("read_from_dir must not fail when absent");
    assert!(result.is_none(), "Must return None when run_config.json is absent");
}

/// read_from_dir returns Err when orders_per_log is missing (never silently falls back).
#[test]
fn test_run_config_missing_field_fails_deserialization() {
    let dir = tempdir().unwrap();
    let json_without_orders_per_log = r#"{
        "min_pool_usd_volume": 1000.0,
        "max_pair_close_le1_frac": 0.1,
        "pair_persist_unknown": "allow",
        "min_pair_persist_p50_blocks": 0.0,
        "min_net_profit_usd": 0.03,
        "min_effective_excess_bps": 3.0,
        "effective_fee_hurdle": "on",
        "skip_hooked_signals": true,
        "max_quote_lag_blocks": 2,
        "market_refs_interval": 60.0,
        "bootstrap_concurrency": 16,
        "base_fee_gwei": 0.1
    }"#;
    std::fs::write(dir.path().join("run_config.json"), json_without_orders_per_log).unwrap();
    let result = RunConfig::read_from_dir(dir.path());
    assert!(
        result.is_err(),
        "read_from_dir must return Err when orders_per_log is missing"
    );
}
