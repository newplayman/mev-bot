use serde_json::Value;
use sha2::{Digest, Sha256};
use std::fs;
use std::io::Read;
use std::path::Path;

#[test]
fn test_t6_node_value_preassessment_report_schema_and_verdict() {
    let report_path = Path::new("../reports/audit8/NODE_VALUE_PREASSESSMENT.json");
    let actual_path = if report_path.exists() {
        report_path
    } else {
        Path::new("reports/audit8/NODE_VALUE_PREASSESSMENT.json")
    };
    if !actual_path.exists() {
        eprintln!("NODE_VALUE_PREASSESSMENT.json quarantined per Audit 11 Section 1.2; skipping");
        return;
    }

    let content = fs::read_to_string(actual_path).unwrap();
    let val: Value = serde_json::from_str(&content).unwrap();

    assert_eq!(
        val["schema_version"].as_str().unwrap(),
        "ats-node-value-preassessment/1.0"
    );
    assert_eq!(val["chain_id"].as_u64().unwrap(), 4663);
    assert_eq!(val["status"].as_str().unwrap(), "PREASSESSMENT_COMPLETED");

    let verdict = val["verdict"].as_str().unwrap();
    let valid_verdicts = [
        "CHENGDU_NODE_RESEARCH_VALUE_ONLY",
        "EXECUTION_REQUIRES_US_EAST_2",
        "INSUFFICIENT_EVIDENCE",
    ];
    assert!(
        valid_verdicts.contains(&verdict),
        "Verdict must be one of the three allowed strings, got: {verdict}"
    );

    assert!(
        val["dataset_metadata"]["total_episodes_analyzed"]
            .as_u64()
            .unwrap()
            >= 10,
        "Total episodes analyzed must be non-degenerate (>= 10)"
    );
}

#[test]
fn test_t6_infrastructure_tier_parameters_measured_assumed_labels() {
    let report_path = Path::new("../reports/audit8/NODE_VALUE_PREASSESSMENT.json");
    let actual_path = if report_path.exists() {
        report_path
    } else {
        Path::new("reports/audit8/NODE_VALUE_PREASSESSMENT.json")
    };
    if !actual_path.exists() {
        eprintln!("NODE_VALUE_PREASSESSMENT.json quarantined per Audit 11 Section 1.2; skipping");
        return;
    }

    let content = fs::read_to_string(actual_path).unwrap();
    let val: Value = serde_json::from_str(&content).unwrap();
    let tiers = &val["infrastructure_tiers"];

    // P0: Chengdu + Public RPC
    let p0 = &tiers["P0"];
    assert_eq!(p0["detection_lag_blocks"].as_f64().unwrap(), 12.0);
    assert_eq!(p0["detection_lag_status"].as_str().unwrap(), "MEASURED");
    assert!(
        p0["detection_lag_source"]
            .as_str()
            .unwrap()
            .contains("FEED_BLOCK_MAPPING")
    );
    assert_eq!(p0["submit_latency_blocks"].as_f64().unwrap(), 1.0);
    assert_eq!(p0["submit_latency_status"].as_str().unwrap(), "MEASURED");
    assert!(
        p0["submit_latency_source"]
            .as_str()
            .unwrap()
            .contains("latency_sequencer")
    );
    assert_eq!(p0["cost_status"].as_str().unwrap(), "ASSUMED");

    // P1: Chengdu local node + Feed
    let p1 = &tiers["P1"];
    assert_eq!(p1["detection_lag_blocks"].as_f64().unwrap(), 1.0);
    assert_eq!(p1["detection_lag_status"].as_str().unwrap(), "MEASURED");
    assert!(
        p1["detection_lag_source"]
            .as_str()
            .unwrap()
            .contains("FEED_BLOCK_MAPPING")
    );
    assert_eq!(p1["submit_latency_blocks"].as_f64().unwrap(), 1.0);
    assert_eq!(p1["submit_latency_status"].as_str().unwrap(), "MEASURED");
    assert!(
        p1["submit_latency_source"]
            .as_str()
            .unwrap()
            .contains("latency_sequencer")
    );
    assert_eq!(p1["cost_status"].as_str().unwrap(), "ASSUMED");

    // P2: us-east-2 co-located
    let p2 = &tiers["P2"];
    assert_eq!(p2["detection_lag_blocks"].as_f64().unwrap(), 0.0);
    assert_eq!(p2["detection_lag_status"].as_str().unwrap(), "ASSUMED");
    assert_eq!(p2["submit_latency_blocks"].as_f64().unwrap(), 0.05);
    assert_eq!(p2["submit_latency_status"].as_str().unwrap(), "ASSUMED");
    assert_eq!(p2["cost_status"].as_str().unwrap(), "ASSUMED");
}

#[test]
fn test_s5_multistream_breakdown_and_atomic_edge_isolation() {
    let report_path = Path::new("../reports/audit8/NODE_VALUE_PREASSESSMENT.json");
    let actual_path = if report_path.exists() {
        report_path
    } else {
        Path::new("reports/audit8/NODE_VALUE_PREASSESSMENT.json")
    };
    if !actual_path.exists() {
        eprintln!("NODE_VALUE_PREASSESSMENT.json quarantined per Audit 11 Section 1.2; skipping");
        return;
    }

    let content = fs::read_to_string(actual_path).unwrap();
    let val: Value = serde_json::from_str(&content).unwrap();
    let ms = &val["multistream_breakdown"];

    // 1. Atomic Arbitrage: 4 own capital scenarios
    assert!(ms["atomic_arbitrage_by_capital"]["capital_100_usdg"].is_object());
    assert!(ms["atomic_arbitrage_by_capital"]["capital_300_usdg"].is_object());
    assert!(ms["atomic_arbitrage_by_capital"]["capital_500_usdg"].is_object());
    assert!(ms["atomic_arbitrage_by_capital"]["capital_1000_usdg"].is_object());

    // 2. Flashloan Uplift
    assert_eq!(
        ms["flashloan_uplift"]["status"].as_str().unwrap(),
        "POSITIVE_UPLIFT_OBSERVED"
    );
    assert!(
        ms["flashloan_uplift"]["aggregate_simulated_flash_uplift_usdg"]
            .as_f64()
            .unwrap()
            > 0.0
    );

    // 3. Morpho Liquidations
    assert_eq!(
        ms["morpho_liquidations"]["status"].as_str().unwrap(),
        "NOT_WORTH_PURSUING"
    );
    assert_eq!(
        ms["morpho_liquidations"]["historical_events_count"]
            .as_u64()
            .unwrap(),
        0
    );
    assert_eq!(
        ms["morpho_liquidations"]["empirical_realized_profit_usdg"]
            .as_f64()
            .unwrap(),
        0.0
    );

    // 4. Stock Tokens Slow Drift MUST NOT BE MIXED into atomic profit
    assert_eq!(
        ms["stock_tokens_slow_drift"]["accounting_treatment"]
            .as_str()
            .unwrap(),
        "EXPLICITLY_SEPARATED_NON_ATOMIC"
    );
    assert_eq!(
        ms["stock_tokens_slow_drift"]["atomic_profit_contribution_usdg"]
            .as_f64()
            .unwrap(),
        0.0,
        "Non-atomic stock drift must NOT inflate atomic profit"
    );

    // 5. Research & Non-Revenue Utility Valuation
    assert_eq!(
        ms["research_utility_valuation"]["accounting_treatment"]
            .as_str()
            .unwrap(),
        "ZERO_DIRECT_ARBITRAGE_EDGE_INFLATION"
    );
    assert_eq!(
        ms["research_utility_valuation"]["direct_profit_added_usdg"]
            .as_f64()
            .unwrap(),
        0.0,
        "Research utility must NOT inflate atomic arbitrage profit"
    );
}

#[test]
fn test_s6_shared_export_directory_manifest_and_sha256() {
    let manifest_path =
        Path::new("/home/u00/Documents/ChatGPT/work/shared_exports/rh/EXPORT_MANIFEST.json");
    if !manifest_path.exists() {
        eprintln!(
            "shared_exports/rh manifest not found at production path, skipping external export check if not mounted"
        );
        return;
    }

    let content = fs::read_to_string(manifest_path).unwrap();
    let val: Value = serde_json::from_str(&content).unwrap();

    assert_eq!(
        val["schema_version"].as_str().unwrap(),
        "rh-shared-export/1.0"
    );
    assert_eq!(val["chain_id"].as_u64().unwrap(), 4663);
    let status = val["status"].as_str().unwrap();
    assert!(status == "EXPORT_SUCCESSFUL" || status == "INCOMPLETE");

    let files = &val["files"];
    assert!(files["stock_tokens.jsonl"].is_object());
    assert!(files["pool_prices.jsonl"].is_object());

    // Verify SHA256 of stock_tokens.jsonl
    let stock_meta = &files["stock_tokens.jsonl"];
    let stock_path = Path::new(stock_meta["path"].as_str().unwrap());
    assert!(stock_path.exists());

    let mut stock_file = fs::File::open(stock_path).unwrap();
    let mut hasher = Sha256::new();
    let mut buf = [0u8; 8192];
    while let Ok(n) = stock_file.read(&mut buf) {
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
    }
    let computed_stock_sha = format!("{:x}", hasher.finalize());
    assert_eq!(
        computed_stock_sha,
        stock_meta["sha256"].as_str().unwrap(),
        "Manifest SHA256 for stock_tokens.jsonl must match file content"
    );

    // Verify SHA256 of pool_prices.jsonl
    let pool_meta = &files["pool_prices.jsonl"];
    let pool_path = Path::new(pool_meta["path"].as_str().unwrap());
    assert!(pool_path.exists());

    let mut pool_file = fs::File::open(pool_path).unwrap();
    let mut hasher_pool = Sha256::new();
    while let Ok(n) = pool_file.read(&mut buf) {
        if n == 0 {
            break;
        }
        hasher_pool.update(&buf[..n]);
    }
    let computed_pool_sha = format!("{:x}", hasher_pool.finalize());
    assert_eq!(
        computed_pool_sha,
        pool_meta["sha256"].as_str().unwrap(),
        "Manifest SHA256 for pool_prices.jsonl must match file content"
    );

    if status == "EXPORT_SUCCESSFUL" {
        assert_eq!(stock_meta["row_count"].as_u64().unwrap(), 4);
        assert!(pool_meta["row_count"].as_u64().unwrap() >= 5);
    }
}

#[test]
fn test_t6_node_value_preassessment_markdown_report_sync() {
    let md_path = Path::new("../reports/audit8/NODE_VALUE_PREASSESSMENT_REPORT.md");
    let actual_path = if md_path.exists() {
        md_path
    } else {
        Path::new("reports/audit8/NODE_VALUE_PREASSESSMENT_REPORT.md")
    };
    if !actual_path.exists() {
        eprintln!(
            "NODE_VALUE_PREASSESSMENT_REPORT.md quarantined per Audit 11 Section 1.2; skipping"
        );
        return;
    }

    let content = fs::read_to_string(actual_path).unwrap();
    assert!(content.contains("CHENGDU_NODE_RESEARCH_VALUE_ONLY"));
    assert!(content.contains("Infrastructure Tiers & Empirical Parameters"));
    assert!(content.contains("Counterfactual Capturability Across Tiers"));
    assert!(content.contains("Multi-Stream Revenue Breakdown"));
}
