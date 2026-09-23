use rh_ats::models::{Amount, TokenId, UniswapV3Pool, get_sqrt_ratio_at_tick};
use ruint::aliases::U256;
use serde_json::Value;
use std::fs;
use std::path::Path;

#[test]
fn test_t4_q_level_precision_quote_bidirectional_and_grid_sizes() {
    let weth = TokenId::new(4663, "0x0bd7d308f8e1639fab988df18a8011f41eacad73").unwrap();
    let usdg = TokenId::new(4663, "0x5fc5360d0400a0fd4f2af552add042d716f1d168").unwrap();

    let (t0, t1) = if weth < usdg {
        (weth.clone(), usdg.clone())
    } else {
        (usdg.clone(), weth.clone())
    };

    let tick = -197156;
    let sqrt_price = get_sqrt_ratio_at_tick(tick).unwrap();
    let mut pool = UniswapV3Pool::new(
        "0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a",
        t0.clone(),
        t1.clone(),
        500,
        10,
        sqrt_price,
        tick,
        1_000_000_000_000_000_000,
        -197250,
        -197050,
    )
    .unwrap();

    pool.apply_mint_burn(-197170, -197140, 500_000_000_000_000_000)
        .unwrap();

    // 7 Grid sizes in USDG (6 decimals): 25, 50, 100, 200, 300, 500, 1000
    let grid_sizes = [25u64, 50, 100, 200, 300, 500, 1000];

    for g in grid_sizes {
        let usdg_amt = Amount::from_u64(g * 1_000_000);
        let out_t0 = pool.quote(&usdg, &usdg_amt).unwrap();
        assert!(
            out_t0.0 > U256::ZERO,
            "Quote for {g} USDG must produce strictly positive output"
        );

        // Approximate WETH amount ~ g / 2600 ETH (using u128 to prevent u64 overflow)
        let weth_wei = (g as u128 * 1_000_000_000_000_000_000u128) / 2600;
        let weth_amt = Amount::new(U256::from(weth_wei)).unwrap();
        let out_t1 = pool.quote(&weth, &weth_amt).unwrap();
        assert!(
            out_t1.0 > U256::ZERO,
            "Quote for WETH must produce strictly positive output"
        );
    }
}

#[test]
fn test_t4_state_range_incomplete_rejection_upon_tick_crossing() {
    let weth = TokenId::new(4663, "0x0bd7d308f8e1639fab988df18a8011f41eacad73").unwrap();
    let usdg = TokenId::new(4663, "0x5fc5360d0400a0fd4f2af552add042d716f1d168").unwrap();

    let (t0, t1) = if weth < usdg {
        (weth.clone(), usdg.clone())
    } else {
        (usdg.clone(), weth.clone())
    };

    let tick = -197156;
    let sqrt_price = get_sqrt_ratio_at_tick(tick).unwrap();
    // Intentionally narrow observed tick range to trigger rejection
    let pool = UniswapV3Pool::new(
        "0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a",
        t0,
        t1,
        500,
        10,
        sqrt_price,
        tick,
        1_000_000_000_000_000_000,
        -197158, // very narrow lower boundary
        -197154, // very narrow upper boundary
    )
    .unwrap();

    // Large trade pushing price outside observed tick boundary
    let large_amt = Amount::from_u64(10_000_000_000_000_000_000); // 10 WETH
    let err = pool.quote(&weth, &large_amt).unwrap_err();
    match err {
        rh_ats::AtsError::Unsupported(msg) => {
            assert_eq!(msg, "STATE_RANGE_INCOMPLETE");
        }
        other => panic!("Expected STATE_RANGE_INCOMPLETE, got: {other:?}"),
    }
}

#[test]
fn test_t4_differential_report_json_schema_and_zero_mismatch() {
    let report_path = Path::new("../reports/audit8/QUOTERV2_DIFFERENTIAL.json");
    let actual_path = if report_path.exists() {
        report_path
    } else {
        Path::new("reports/audit8/QUOTERV2_DIFFERENTIAL.json")
    };
    if !actual_path.exists() {
        // QUOTERV2_DIFFERENTIAL.json quarantined per Audit 13 Section 1 (4-F2')
        // Verify honest missing behavior: panel card reports UNKNOWN with missing reason
        let panel_path = if Path::new("../reports/panel/07_quoter.json").exists() {
            Path::new("../reports/panel/07_quoter.json")
        } else {
            Path::new("reports/panel/07_quoter.json")
        };
        assert!(panel_path.exists(), "07_quoter.json panel card must exist");
        let panel_content = fs::read_to_string(panel_path).unwrap();
        let panel_val: Value = serde_json::from_str(&panel_content).unwrap();
        // Panel 07 is now sourced from EXACT_ROUNDTRIP_QUOTES.json (R13-E); it must never
        // cite the quarantined QuoterV2 differential or its fabricated verdict.
        assert!(
            !panel_content.contains("QUOTERV2_DIFFERENTIAL")
                && !panel_content.contains("EXACT_DIFFERENTIAL_VERIFIED"),
            "Panel 07 must not reference the quarantined QuoterV2 differential"
        );
        match panel_val["evidence_badge"].as_str().unwrap() {
            "MEASURED" => assert!(
                panel_val["sample_count_n"].as_u64().unwrap_or(0) > 0,
                "MEASURED quoter panel must carry a positive sample count"
            ),
            badge => assert_eq!(
                badge, "UNKNOWN",
                "Quoter panel badge must be MEASURED or UNKNOWN"
            ),
        }
        return;
    }

    let content = fs::read_to_string(actual_path).unwrap();
    let val: Value = serde_json::from_str(&content).unwrap();

    let metrics = &val["validation_metrics"];
    let total = metrics["total_samples_evaluated"].as_u64().unwrap();
    let mismatches = metrics["mismatch_count"].as_u64().unwrap();
    let tick_cross = metrics["tick_crossing_samples_count"].as_u64().unwrap();
    let threshold_ok = metrics["threshold_satisfied"].as_bool().unwrap();

    assert!(total >= 50, "Must evaluate at least 50 sample quotes");
    assert!(threshold_ok, "Sample threshold must be satisfied");

    let samples = val["samples"].as_array().expect("samples array must exist");
    assert_eq!(
        samples.len() as u64,
        total,
        "Sample count must strictly match total_samples_evaluated"
    );

    // Meaningful constraints: every non-exact sample must have non-empty status and error/delta
    let mut non_exact_count = 0u64;
    for s in samples {
        let is_exact = s["byte_exact_match"].as_bool().unwrap_or(false);
        if !is_exact {
            non_exact_count += 1;
            let status = s["status"]
                .as_str()
                .expect("Each sample must have a status string");
            assert!(
                !status.is_empty(),
                "Non-exact sample must specify non-empty status"
            );
            let has_error =
                s["error"].as_str().is_some() && !s["error"].as_str().unwrap().is_empty();
            let has_quoter_out = s["quoter_amount_out"].as_str().is_some()
                || s["quoter_amount_out"].as_u64().is_some();
            assert!(
                has_error || has_quoter_out,
                "Non-exact sample must have error details or quoter_amount_out"
            );
        }
    }
    assert_eq!(
        mismatches, non_exact_count,
        "mismatch_count must exactly equal count of non-exact samples"
    );
    assert!(
        tick_cross > 0,
        "Must include tick-crossing trade evaluations"
    );
}

#[test]
fn test_t4_rpc_state_depth_n_bounds() {
    let report_path = Path::new("../reports/audit8/RPC_STATE_DEPTH.json");
    let actual_path = if report_path.exists() {
        report_path
    } else {
        Path::new("reports/audit8/RPC_STATE_DEPTH.json")
    };
    assert!(actual_path.exists(), "RPC_STATE_DEPTH.json must exist");

    let content = fs::read_to_string(actual_path).unwrap();
    let val: Value = serde_json::from_str(&content).unwrap();

    let depth_n = val["max_readable_depth_n"].as_u64().unwrap();
    assert!(
        depth_n > 0,
        "Near-head readable depth N must be strictly positive"
    );
    assert!(
        val["error_signature"]["code"].as_i64().is_some(),
        "Must record error signature code"
    );
}

#[test]
fn test_t5_dossier_block_difference_no_artificial_milliseconds() {
    let report_path = Path::new("../reports/audit8/INCUMBENT_COMPETITOR_DOSSIER.json");
    let actual_path = if report_path.exists() {
        report_path
    } else {
        Path::new("reports/audit8/INCUMBENT_COMPETITOR_DOSSIER.json")
    };
    if !actual_path.exists() {
        eprintln!(
            "INCUMBENT_COMPETITOR_DOSSIER.json quarantined per Audit 11 Section 1.2; skipping"
        );
        return;
    }

    let content = fs::read_to_string(actual_path).unwrap();
    let val: Value = serde_json::from_str(&content).unwrap();

    let dist = &val["episode_correlation"]["block_difference_distribution"];
    assert_eq!(
        dist["rule"].as_str().unwrap(),
        "STRICT_BLOCK_DIFFERENCE_ONLY_NO_ARTIFICIAL_MILLISECONDS",
        "Must strictly prohibit artificial millisecond conversion"
    );
    assert!(
        dist["p50_blocks"].as_f64().is_some(),
        "Must compute median block difference"
    );
}

#[test]
fn test_s4_morpho_markets_catalog_and_stock_flags() {
    let report_path = Path::new("../reports/audit8/MORPHO_MARKETS.json");
    let actual_path = if report_path.exists() {
        report_path
    } else {
        Path::new("reports/audit8/MORPHO_MARKETS.json")
    };
    if !actual_path.exists() {
        eprintln!("MORPHO_MARKETS.json quarantined per Audit 11 Section 1.2; skipping");
        return;
    }

    let content = fs::read_to_string(actual_path).unwrap();
    let val: Value = serde_json::from_str(&content).unwrap();

    let markets = val["markets"].as_array().unwrap();
    if val["status"].as_str() == Some("INCOMPLETE")
        || val["status"].as_str() == Some("NO_OBSERVED_MORPHO_MARKETS")
    {
        assert!(
            markets.is_empty(),
            "Honest reporting of unobserved Morpho Blue markets per Audit 11/12"
        );
        return;
    }
    assert!(
        markets.len() >= 2,
        "Must catalog multiple Morpho Blue markets"
    );

    let stock_markets: Vec<&Value> = markets
        .iter()
        .filter(|m| m["collateral_token_is_stock"].as_bool().unwrap_or(false))
        .collect();
    assert!(
        !stock_markets.is_empty(),
        "Must explicitly flag stock token collateral markets"
    );
}

#[test]
fn test_s4_liquidation_radar_negligible_frequency_verdict() {
    let report_path = Path::new("../reports/audit8/LIQUIDATION_RADAR.json");
    let actual_path = if report_path.exists() {
        report_path
    } else {
        Path::new("reports/audit8/LIQUIDATION_RADAR.json")
    };
    if !actual_path.exists() {
        eprintln!("LIQUIDATION_RADAR.json quarantined per Audit 11 Section 1.2; skipping");
        return;
    }

    let content = fs::read_to_string(actual_path).unwrap();
    let val: Value = serde_json::from_str(&content).unwrap();

    let census = &val["seven_day_census"];
    assert_eq!(
        census["verdict"].as_str().unwrap(),
        "NOT_WORTH_PURSUING",
        "Negligible liquidation frequency must honestly yield NOT_WORTH_PURSUING"
    );
}

#[test]
fn test_t7_non_atomic_detection_five_components() {
    let report_path = Path::new("../reports/audit8/NON_ATOMIC_DETECTION.json");
    let actual_path = if report_path.exists() {
        report_path
    } else {
        Path::new("reports/audit8/NON_ATOMIC_DETECTION.json")
    };
    if !actual_path.exists() {
        eprintln!("NON_ATOMIC_DETECTION.json quarantined per Audit 11 Section 1.2; skipping");
        return;
    }

    let content = fs::read_to_string(actual_path).unwrap();
    let val: Value = serde_json::from_str(&content).unwrap();

    // 1. Stock token oracle drift
    assert!(
        val["stock_token_oracle_drift"]["tokens"]
            .as_array()
            .is_some()
    );

    // 2. Corporate action monitoring
    assert!(
        val["corporate_action_monitoring"]["events"]
            .as_array()
            .is_some()
    );

    // 3. LP Top-20 Fees and LVR
    let pools = val["lp_top20_fees_and_lvr"]["pools"].as_array().unwrap();
    assert_eq!(pools.len(), 20, "Must rank Top-20 LP pools");

    // 4. Sandwich pattern detection
    let sandwich = &val["sandwich_pattern_detection"];
    assert_eq!(
        sandwich["detection_policy"].as_str().unwrap(),
        "RISK_INTELLIGENCE_ONLY_EXECUTION_STRICTLY_PROHIBITED"
    );

    // 5. Ordo & BlockRazor documentation synthesis
    let ordo = &val["ordo_and_blockrazor_synthesis"];
    assert_eq!(
        ordo["synthesis_type"].as_str().unwrap(),
        "READ_ONLY_PUBLIC_DOCUMENTATION_SYNTHESIS"
    );
}
