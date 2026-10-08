use rh_replay::types::{
    current_utc_timestamp_seconds, parse_timestamp_value, validate_tax_entry, PoolMeta, TaxCache,
    DEFAULT_MAX_TAX_CACHE_AGE_SECONDS,
};
use rh_plan::tax::{classify_base_tax, BaseTaxVerdict};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::fs::File;
use std::io::Read;
use std::path::Path;

const EXPECTED_INPUT_SHA: &str =
    "817363d0ef468637afdb851c3664a1be7f28b0bcc58aa0d813c660c139c0b538";
const DEFAULT_INPUT_PATH: &str =
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/node/T026-logs/missing-e-agy40/rh_tax_probe_cache.engine.20261008e.json";

// Third round planned evaluation time: 2026-10-09T01:00:00Z (UNIX timestamp = 1791507600)
const PLAN_TIMESTAMP_S: u64 = 1_791_507_600;
const HARDCODED_RULE_VERSION: u64 = 1;

#[derive(Debug, Serialize, Deserialize)]
struct EntryEvaluation {
    key: String,
    token: String,
    kind: String,
    recipient: String,
    status_raw: Option<String>,
    rule_version_raw: Option<u64>,
    probed_at_raw: Option<String>,
    probed_ts_s: Option<u64>,
    deficit_bps_raw: Option<f64>,
    // Eval timestamp evaluation
    eval_now_s: u64,
    eval_age_s: Option<i64>,
    eval_valid: bool,
    eval_deficit_bps: Option<f64>,
    eval_classification: String, // "fresh_zero", "valid_nonzero", or "reject"
    eval_reject_reason: Option<String>,
    // Plan timestamp evaluation
    plan_now_s: u64,
    plan_age_s: Option<i64>,
    plan_valid: bool,
    plan_deficit_bps: Option<f64>,
    plan_classification: String,
    plan_reject_reason: Option<String>,
}

#[derive(Debug, Serialize, Deserialize, Default)]
struct KindStatistics {
    total_count: usize,
    eval_fresh_zero_count: usize,
    eval_valid_nonzero_count: usize,
    eval_reject_count: usize,
    plan_fresh_zero_count: usize,
    plan_valid_nonzero_count: usize,
    plan_reject_count: usize,
    is_degenerate: bool,
    degenerate_reason: Option<String>,
}

#[derive(Debug, Serialize, Deserialize)]
struct TwoLegTestResult {
    path_name: String,
    description: String,
    token_address: String,
    pool_address: String,
    kind: String,
    cache_lookup_status: String,
    deficit_bps_cheap: Option<f64>,
    deficit_bps_expensive: Option<f64>,
    verdict: String,
    passed_expected_verdict: bool,
}

#[derive(Debug, Serialize, Deserialize)]
struct SummaryReport {
    input_file_path: String,
    input_sha256_verified: bool,
    input_sha256: String,
    eval_timestamp_utc_s: u64,
    plan_timestamp_utc_s: u64,
    plan_timestamp_utc_str: String,
    ttl_seconds: u64,
    expected_rule_version: u64,
    total_entries_count: usize,
    // Aggregation for eval
    eval_valid_total: usize,
    eval_fresh_zero_total: usize,
    eval_valid_nonzero_total: usize,
    eval_reject_total: usize,
    // Aggregation for plan
    plan_valid_total: usize,
    plan_fresh_zero_total: usize,
    plan_valid_nonzero_total: usize,
    plan_reject_total: usize,
    // Minimum and maximum age
    min_probed_ts_s: u64,
    max_probed_ts_s: u64,
    eval_max_age_s: i64,
    eval_min_age_s: i64,
    plan_max_age_s: i64,
    plan_min_age_s: i64,
    ttl_margin_min_s: i64,
    // Classification breakdown
    kind_breakdown: BTreeMap<String, KindStatistics>,
    // Two-leg path verification
    two_leg_tests: Vec<TwoLegTestResult>,
    // Degeneracy status
    has_degenerate_cohort: bool,
    degenerate_notes: Vec<String>,
    // Final programmatic verdict
    overall_compat_pass: bool,
    verdict_statement: String,
    escalation_needed: bool,
    escalation_reason: Option<String>,
}

fn compute_sha256(path: &Path) -> Result<String, std::io::Error> {
    let mut file = File::open(path)?;
    let mut hasher = Sha256::new();
    let mut buffer = [0u8; 65536];
    loop {
        let n = file.read(&mut buffer)?;
        if n == 0 {
            break;
        }
        hasher.update(&buffer[..n]);
    }
    Ok(format!("{:x}", hasher.finalize()))
}

fn diagnose_reject_reason(
    entry: &Value,
    expected_rule_version: u64,
    now_s: u64,
    max_age_s: u64,
) -> String {
    let status = match entry.get("status").and_then(|s| s.as_str()) {
        Some(s) => s,
        None => return "rh_replay/src/types.rs:578 status field missing".to_string(),
    };
    if status != "OK" {
        return format!("rh_replay/src/types.rs:579 status is '{}' (expected 'OK')", status);
    }

    let rule_version = match entry.get("rule_version").and_then(|r| r.as_u64()) {
        Some(r) => r,
        None => return "rh_replay/src/types.rs:584 rule_version field missing or invalid".to_string(),
    };
    if rule_version != expected_rule_version {
        return format!(
            "rh_replay/src/types.rs:585 rule_version {} != expected {}",
            rule_version, expected_rule_version
        );
    }

    let ts = match entry
        .get("probed_at_utc")
        .or_else(|| entry.get("probed_at"))
        .and_then(parse_timestamp_value)
    {
        Some(t) => t,
        None => return "rh_replay/src/types.rs:593 timestamp missing or unparseable".to_string(),
    };

    if ts > now_s {
        return format!(
            "rh_replay/src/types.rs:597 probed timestamp {} is in future relative to now_s {} (diff +{}s)",
            ts, now_s, ts - now_s
        );
    }

    let age_s = now_s - ts;
    if age_s > max_age_s {
        return format!(
            "rh_replay/src/types.rs:602 age {}s exceeds TTL {}s (overflow +{}s)",
            age_s, max_age_s, age_s - max_age_s
        );
    }

    let deficit = match entry.get("deficit_bps").and_then(|d| d.as_f64()) {
        Some(d) => d,
        None => return "rh_replay/src/types.rs:607 deficit_bps field missing or not float".to_string(),
    };
    if !deficit.is_finite() {
        return format!("rh_replay/src/types.rs:608 deficit_bps is not finite ({})", deficit);
    }

    "rh_replay/src/types.rs:571 unknown reject reason".to_string()
}

fn dummy_pool_meta(is_v3: bool, is_v4: bool) -> PoolMeta {
    PoolMeta {
        token0: [0u8; 20],
        token1: [0u8; 20],
        fee: None,
        is_v3,
        is_v4,
        tick_spacing: None,
        hooks: None,
        usd_volume: None,
        factory: None,
    }
}

fn parse_addr_20(hex_str: &str) -> Option<[u8; 20]> {
    let clean = hex_str.trim().trim_start_matches("0x");
    let bytes = hex::decode(clean).ok()?;
    if bytes.len() == 20 {
        let mut arr = [0u8; 20];
        arr.copy_from_slice(&bytes);
        Some(arr)
    } else {
        None
    }
}

#[test]
fn test_offline_tax_cache_compat_evaluation() {
    let input_path_buf = std::env::var("T026_COMPAT_INPUT_PATH")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|_| std::path::PathBuf::from(DEFAULT_INPUT_PATH));
    let input_path = input_path_buf.as_path();
    assert!(
        input_path.exists(),
        "BLOCKED: Input file not found at {:?}",
        input_path
    );

    // 1. SHA256 Verification before processing
    let actual_sha = compute_sha256(input_path).expect("Failed to compute SHA256 of input file");
    println!("INPUT FILE SHA256: {}", actual_sha);
    assert_eq!(
        actual_sha, EXPECTED_INPUT_SHA,
        "BLOCKED: Input file SHA mismatch. Expected: {}, Got: {}",
        EXPECTED_INPUT_SHA, actual_sha
    );

    // 2. Load JSON
    let file = File::open(input_path).expect("Failed to open input file");
    let root_val: Value = serde_json::from_reader(file).expect("Failed to parse JSON");
    let tax_results = root_val
        .get("tax_results")
        .and_then(|v| v.as_object())
        .expect("Missing tax_results object");

    let total_entries = tax_results.len();
    assert!(
        total_entries > 0,
        "BLOCKED: tax_results is empty in input file"
    );
    println!("Total tax_results entries loaded: {}", total_entries);

    let t_eval = current_utc_timestamp_seconds();
    let t_plan = PLAN_TIMESTAMP_S;
    println!("Evaluation UTC timestamp: {}s", t_eval);
    println!(
        "Plan UTC timestamp: {}s (2026-10-09T01:00:00Z)",
        t_plan
    );

    let mut entry_evaluations: Vec<EntryEvaluation> = Vec::with_capacity(total_entries);
    let mut kind_stats: BTreeMap<String, KindStatistics> = BTreeMap::new();

    let mut eval_valid_total = 0usize;
    let mut eval_fresh_zero_total = 0usize;
    let mut eval_valid_nonzero_total = 0usize;
    let mut eval_reject_total = 0usize;

    let mut plan_valid_total = 0usize;
    let mut plan_fresh_zero_total = 0usize;
    let mut plan_valid_nonzero_total = 0usize;
    let mut plan_reject_total = 0usize;

    let mut min_probed_ts = u64::MAX;
    let mut max_probed_ts = 0u64;

    // 3. Evaluate each entry using production validate_tax_entry
    for (key, val) in tax_results.iter() {
        let parts: Vec<&str> = key.split('|').collect();
        let (token, kind, recipient) = if parts.len() == 3 {
            (parts[0].to_string(), parts[1].to_string(), parts[2].to_string())
        } else {
            (key.clone(), "UNKNOWN".to_string(), "".to_string())
        };

        let status_raw = val.get("status").and_then(|s| s.as_str()).map(|s| s.to_string());
        let rule_version_raw = val.get("rule_version").and_then(|r| r.as_u64());
        let probed_at_raw = val
            .get("probed_at_utc")
            .or_else(|| val.get("probed_at"))
            .map(|v| v.to_string());
        let probed_ts_s = val
            .get("probed_at_utc")
            .or_else(|| val.get("probed_at"))
            .and_then(parse_timestamp_value);
        let deficit_bps_raw = val.get("deficit_bps").and_then(|d| d.as_f64());

        if let Some(ts) = probed_ts_s {
            if ts < min_probed_ts {
                min_probed_ts = ts;
            }
            if ts > max_probed_ts {
                max_probed_ts = ts;
            }
        }

        // Eval moment evaluation
        let res_eval = validate_tax_entry(val, HARDCODED_RULE_VERSION, t_eval, DEFAULT_MAX_TAX_CACHE_AGE_SECONDS);
        let eval_age_s = probed_ts_s.map(|ts| (t_eval as i64) - (ts as i64));
        let (eval_valid, eval_deficit_bps, eval_classification, eval_reject_reason) = match res_eval {
            Some(d) => {
                let classification = if d.abs() == 0.0 {
                    eval_fresh_zero_total += 1;
                    "fresh_zero".to_string()
                } else {
                    eval_valid_nonzero_total += 1;
                    "valid_nonzero".to_string()
                };
                eval_valid_total += 1;
                (true, Some(d), classification, None)
            }
            None => {
                eval_reject_total += 1;
                let reason = diagnose_reject_reason(val, HARDCODED_RULE_VERSION, t_eval, DEFAULT_MAX_TAX_CACHE_AGE_SECONDS);
                (false, None, "reject".to_string(), Some(reason))
            }
        };

        // Plan moment evaluation (2026-10-09T01:00:00Z)
        let res_plan = validate_tax_entry(val, HARDCODED_RULE_VERSION, t_plan, DEFAULT_MAX_TAX_CACHE_AGE_SECONDS);
        let plan_age_s = probed_ts_s.map(|ts| (t_plan as i64) - (ts as i64));
        let (plan_valid, plan_deficit_bps, plan_classification, plan_reject_reason) = match res_plan {
            Some(d) => {
                let classification = if d.abs() == 0.0 {
                    plan_fresh_zero_total += 1;
                    "fresh_zero".to_string()
                } else {
                    plan_valid_nonzero_total += 1;
                    "valid_nonzero".to_string()
                };
                plan_valid_total += 1;
                (true, Some(d), classification, None)
            }
            None => {
                plan_reject_total += 1;
                let reason = diagnose_reject_reason(val, HARDCODED_RULE_VERSION, t_plan, DEFAULT_MAX_TAX_CACHE_AGE_SECONDS);
                (false, None, "reject".to_string(), Some(reason))
            }
        };

        // Kind statistics update
        let ks = kind_stats.entry(kind.clone()).or_default();
        ks.total_count += 1;
        if eval_valid {
            if eval_classification == "fresh_zero" {
                ks.eval_fresh_zero_count += 1;
            } else {
                ks.eval_valid_nonzero_count += 1;
            }
        } else {
            ks.eval_reject_count += 1;
        }

        if plan_valid {
            if plan_classification == "fresh_zero" {
                ks.plan_fresh_zero_count += 1;
            } else {
                ks.plan_valid_nonzero_count += 1;
            }
        } else {
            ks.plan_reject_count += 1;
        }

        entry_evaluations.push(EntryEvaluation {
            key: key.clone(),
            token,
            kind,
            recipient,
            status_raw,
            rule_version_raw,
            probed_at_raw,
            probed_ts_s,
            deficit_bps_raw,
            eval_now_s: t_eval,
            eval_age_s,
            eval_valid,
            eval_deficit_bps,
            eval_classification,
            eval_reject_reason,
            plan_now_s: t_plan,
            plan_age_s,
            plan_valid,
            plan_deficit_bps,
            plan_classification,
            plan_reject_reason,
        });
    }

    // 4. Mark degeneracy for cohorts where n is too small (< 5)
    let mut has_degenerate_cohort = false;
    let mut degenerate_notes = Vec::new();
    for (k, ks) in kind_stats.iter_mut() {
        if ks.total_count < 5 {
            ks.is_degenerate = true;
            let note = format!(
                "Kind '{}' sample size n={} < 5 (DEGENERATE: small sample cohort)",
                k, ks.total_count
            );
            ks.degenerate_reason = Some(note.clone());
            degenerate_notes.push(note);
            has_degenerate_cohort = true;
        } else {
            ks.is_degenerate = false;
            ks.degenerate_reason = None;
        }
    }

    // 5. Two-leg Path Verification using production TaxCache load & lookup_at & classify_base_tax
    let cache = TaxCache::load_from_file(input_path).expect("Failed to load TaxCache from input file");
    let mut two_leg_tests: Vec<TwoLegTestResult> = Vec::new();

    // 5.1 Fresh zero example (from actual cache)
    // Find an actual fresh-zero entry
    let fresh_zero_sample = entry_evaluations
        .iter()
        .find(|e| e.plan_valid && e.plan_classification == "fresh_zero" && (e.kind == "V3_POOL" || e.kind == "V2_PAIR"))
        .expect("No fresh zero entry found in cache");
    let tok_fz = parse_addr_20(&fresh_zero_sample.token).expect("Valid token address");
    let is_v3_fz = fresh_zero_sample.kind == "V3_POOL";
    let meta_fz = dummy_pool_meta(is_v3_fz, false);

    let cached_fz = cache.lookup_at(
        &tok_fz,
        &meta_fz,
        &meta_fz,
        &fresh_zero_sample.recipient,
        &fresh_zero_sample.recipient,
        t_plan,
        DEFAULT_MAX_TAX_CACHE_AGE_SECONDS,
    );
    let order_fz = json!({
        "tax_deficit_bps_cheap": cached_fz.deficit_bps_cheap,
        "tax_deficit_bps_expensive": cached_fz.deficit_bps_expensive,
    });
    let verdict_fz = classify_base_tax(Some(&cached_fz.status), &order_fz);
    let passed_fz = cached_fz.status == "KNOWN"
        && cached_fz.deficit_bps_cheap == Some(0.0)
        && cached_fz.deficit_bps_expensive == Some(0.0)
        && verdict_fz == BaseTaxVerdict::Clear;

    two_leg_tests.push(TwoLegTestResult {
        path_name: "path_fresh_zero".to_string(),
        description: "Real fresh zero tax entry two-leg path verification (same pool both legs)".to_string(),
        token_address: fresh_zero_sample.token.clone(),
        pool_address: fresh_zero_sample.recipient.clone(),
        kind: fresh_zero_sample.kind.clone(),
        cache_lookup_status: cached_fz.status.clone(),
        deficit_bps_cheap: cached_fz.deficit_bps_cheap,
        deficit_bps_expensive: cached_fz.deficit_bps_expensive,
        verdict: format!("{:?}", verdict_fz),
        passed_expected_verdict: passed_fz,
    });

    // 5.2 Real valid non-zero tax example (must exist in cache)
    let nonzero_sample = entry_evaluations
        .iter()
        .find(|e| e.plan_valid && e.plan_classification == "valid_nonzero")
        .expect("No real non-zero entry found in cache");
    let tok_nz = parse_addr_20(&nonzero_sample.token).expect("Valid token address");
    let is_v3_nz = nonzero_sample.kind == "V3_POOL";
    let meta_nz = dummy_pool_meta(is_v3_nz, false);

    let cached_nz = cache.lookup_at(
        &tok_nz,
        &meta_nz,
        &meta_nz,
        &nonzero_sample.recipient,
        &nonzero_sample.recipient,
        t_plan,
        DEFAULT_MAX_TAX_CACHE_AGE_SECONDS,
    );
    let order_nz = json!({
        "tax_deficit_bps_cheap": cached_nz.deficit_bps_cheap,
        "tax_deficit_bps_expensive": cached_nz.deficit_bps_expensive,
    });
    let verdict_nz = classify_base_tax(Some(&cached_nz.status), &order_nz);
    let passed_nz = cached_nz.status == "KNOWN"
        && cached_nz.deficit_bps_cheap.is_some()
        && cached_nz.deficit_bps_cheap.unwrap() > 0.0
        && verdict_nz == BaseTaxVerdict::Nonzero;

    two_leg_tests.push(TwoLegTestResult {
        path_name: "path_valid_nonzero".to_string(),
        description: "Real valid non-zero tax entry two-leg path verification (assert downstream refusal Nonzero)".to_string(),
        token_address: nonzero_sample.token.clone(),
        pool_address: nonzero_sample.recipient.clone(),
        kind: nonzero_sample.kind.clone(),
        cache_lookup_status: cached_nz.status.clone(),
        deficit_bps_cheap: cached_nz.deficit_bps_cheap,
        deficit_bps_expensive: cached_nz.deficit_bps_expensive,
        verdict: format!("{:?}", verdict_nz),
        passed_expected_verdict: passed_nz,
    });

    // 5.3 Missing key counterexample (not in cache)
    let tok_missing = [0x99u8; 20];
    let pool_missing = "0x9999999999999999999999999999999999999999";
    let meta_missing = dummy_pool_meta(true, false);
    let cached_missing = cache.lookup_at(
        &tok_missing,
        &meta_missing,
        &meta_missing,
        pool_missing,
        pool_missing,
        t_plan,
        DEFAULT_MAX_TAX_CACHE_AGE_SECONDS,
    );
    let order_missing = json!({
        "tax_deficit_bps_cheap": cached_missing.deficit_bps_cheap,
        "tax_deficit_bps_expensive": cached_missing.deficit_bps_expensive,
    });
    let verdict_missing = classify_base_tax(Some(&cached_missing.status), &order_missing);
    let passed_missing = cached_missing.status == "UNKNOWN"
        && cached_missing.deficit_bps_cheap.is_none()
        && cached_missing.deficit_bps_expensive.is_none()
        && verdict_missing == BaseTaxVerdict::Unknown;

    two_leg_tests.push(TwoLegTestResult {
        path_name: "path_missing_key_counterexample".to_string(),
        description: "Missing key counterexample two-leg path verification (assert downstream refusal Unknown)".to_string(),
        token_address: "0x9999999999999999999999999999999999999999".to_string(),
        pool_address: pool_missing.to_string(),
        kind: "V3_POOL".to_string(),
        cache_lookup_status: cached_missing.status.clone(),
        deficit_bps_cheap: cached_missing.deficit_bps_cheap,
        deficit_bps_expensive: cached_missing.deficit_bps_expensive,
        verdict: format!("{:?}", verdict_missing),
        passed_expected_verdict: passed_missing,
    });

    // 6. Summary metrics and Programmatic Verdict Assembly
    let eval_max_age_s = (t_eval as i64) - (min_probed_ts as i64);
    let eval_min_age_s = (t_eval as i64) - (max_probed_ts as i64);
    let plan_max_age_s = (t_plan as i64) - (min_probed_ts as i64);
    let plan_min_age_s = (t_plan as i64) - (max_probed_ts as i64);
    let ttl_margin_min_s = (DEFAULT_MAX_TAX_CACHE_AGE_SECONDS as i64) - plan_max_age_s;

    // Check if all planned entries pass validation
    let all_two_leg_passed = two_leg_tests.iter().all(|t| t.passed_expected_verdict);
    let plan_all_valid = plan_reject_total == 0 && plan_valid_total == total_entries;
    let overall_compat_pass = plan_all_valid && all_two_leg_passed;

    // Build programmatic verdict string without hardcoding positive/negative phrases
    let verdict_statement = if overall_compat_pass {
        format!(
            "COMPAT_PASS: 全部 {} 条条目在计划时刻 2026-10-09T01:00:00Z 校验有效 (有效率 100.0%, 差值 0 条被拒; 包含 {} 条 fresh-zero, {} 条 valid-nonzero; 最小 TTL 余量 {}s); 两腿路径测试全部通过 (通过 {}/{})",
            total_entries, plan_fresh_zero_total, plan_valid_nonzero_total, ttl_margin_min_s, two_leg_tests.len(), two_leg_tests.len()
        )
    } else {
        format!(
            "COMPAT_FAIL: 计划时刻存在 {} 条条目被拒绝 (总数 {}, 通过数 {}, 拒绝数 {}); 两腿测试通过 {}/{}",
            plan_reject_total, total_entries, plan_valid_total, plan_reject_total,
            two_leg_tests.iter().filter(|t| t.passed_expected_verdict).count(), two_leg_tests.len()
        )
    };

    let (escalation_needed, escalation_reason) = if plan_reject_total > 0 {
        (
            true,
            Some(format!(
                "ESCALATE: 生产校验器拒绝了计划时刻的 {} 条条目，需要主脑复审是否存在规则缺陷或过期异常",
                plan_reject_total
            )),
        )
    } else {
        (false, None)
    };

    let summary = SummaryReport {
        input_file_path: input_path.to_string_lossy().to_string(),
        input_sha256_verified: true,
        input_sha256: actual_sha.clone(),
        eval_timestamp_utc_s: t_eval,
        plan_timestamp_utc_s: t_plan,
        plan_timestamp_utc_str: "2026-10-09T01:00:00Z".to_string(),
        ttl_seconds: DEFAULT_MAX_TAX_CACHE_AGE_SECONDS,
        expected_rule_version: HARDCODED_RULE_VERSION,
        total_entries_count: total_entries,
        eval_valid_total,
        eval_fresh_zero_total,
        eval_valid_nonzero_total,
        eval_reject_total,
        plan_valid_total,
        plan_fresh_zero_total,
        plan_valid_nonzero_total,
        plan_reject_total,
        min_probed_ts_s: min_probed_ts,
        max_probed_ts_s: max_probed_ts,
        eval_max_age_s,
        eval_min_age_s,
        plan_max_age_s,
        plan_min_age_s,
        ttl_margin_min_s,
        kind_breakdown: kind_stats,
        two_leg_tests,
        has_degenerate_cohort,
        degenerate_notes,
        overall_compat_pass,
        verdict_statement: verdict_statement.clone(),
        escalation_needed,
        escalation_reason,
    };

    // 7. Write outputs to target directory
    // If T026_COMPAT_OUTPUT_DIR is explicitly provided, use it and retain outputs.
    // Otherwise, default to creating an exclusive temp dir in TMPDIR and clean it up after test completion.
    let (output_dir_path, is_temp_dir) = match std::env::var("T026_COMPAT_OUTPUT_DIR") {
        Ok(dir) if !dir.trim().is_empty() => (std::path::PathBuf::from(dir), false),
        _ => {
            let tmp_base = std::env::var("TMPDIR").unwrap_or_else(|_| "/tmp".to_string());
            let unique_name = format!(
                "tax_cache_compat_run_{}_{}_{}",
                current_utc_timestamp_seconds(),
                std::process::id(),
                std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .unwrap_or_default()
                    .as_nanos()
            );
            let dir = std::path::PathBuf::from(tmp_base).join(unique_name);
            (dir, true)
        }
    };
    std::fs::create_dir_all(&output_dir_path).expect("Failed to create output dir");

    let per_entry_path = output_dir_path.join("per_entry.json");
    let mut pe_file = File::create(&per_entry_path).expect("Failed to create per_entry.json");
    serde_json::to_writer_pretty(&mut pe_file, &entry_evaluations)
        .expect("Failed to serialize per_entry.json");
    println!("Wrote per_entry.json to {:?}", per_entry_path);

    let summary_path = output_dir_path.join("summary.json");
    let mut sum_file = File::create(&summary_path).expect("Failed to create summary.json");
    serde_json::to_writer_pretty(&mut sum_file, &summary)
        .expect("Failed to serialize summary.json");
    println!("Wrote summary.json to {:?}", summary_path);

    println!("--------------------------------------------------");
    println!("VERDICT: {}", verdict_statement);
    println!("--------------------------------------------------");

    // 8. Assertions for test outcome
    assert!(
        all_two_leg_passed,
        "Two-leg path verification failed for some paths"
    );
    assert_eq!(
        plan_reject_total, 0,
        "Entries were unexpectedly rejected at plan time 2026-10-09T01:00:00Z"
    );

    if is_temp_dir && output_dir_path.exists() {
        let _ = std::fs::remove_dir_all(&output_dir_path);
        println!("Cleaned temporary output dir {:?}", output_dir_path);
    }
}
