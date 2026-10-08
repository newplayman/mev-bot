use rh_replay::types::{
    format_address, parse_timestamp_value, validate_tax_entry, PoolMeta, TaxCache,
    DEFAULT_MAX_TAX_CACHE_AGE_SECONDS,
};
use serde_json::json;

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

fn test_setup() -> ([u8; 20], String, String, PoolMeta, PoolMeta, String, String) {
    let tok_base = [0x11u8; 20];
    let pool_cheap = "0x2222222222222222222222222222222222222222".to_string();
    let pool_expensive = "0x3333333333333333333333333333333333333333".to_string();
    let meta_c = dummy_v2_meta();
    let meta_e = dummy_v2_meta();

    let base_hex = format_address(&tok_base).to_lowercase();
    let key_c = format!("{}|V2_PAIR|{}", base_hex, pool_cheap.to_lowercase());
    let key_e = format!("{}|V2_PAIR|{}", base_hex, pool_expensive.to_lowercase());

    (tok_base, pool_cheap, pool_expensive, meta_c, meta_e, key_c, key_e)
}

#[test]
fn test_matrix_fresh_both_legs_zero_known_and_clear() {
    let (tok_base, pool_c, pool_e, meta_c, meta_e, key_c, key_e) = test_setup();
    let now_s = 1_790_000_000u64;

    let mut cache = TaxCache::default();
    cache.tax_results.insert(
        key_c.clone(),
        json!({
            "status": "OK",
            "rule_version": 1,
            "probed_at": now_s - 100,
            "deficit_bps": 0.0
        }),
    );
    cache.tax_results.insert(
        key_e.clone(),
        json!({
            "status": "OK",
            "rule_version": 1,
            "probed_at_utc": "2026-09-28T01:53:27.000000+00:00",
            "deficit_bps": 0.0
        }),
    );

    let e_ts = parse_timestamp_value(&cache.tax_results[&key_e]["probed_at_utc"]).unwrap();
    let custom_now = e_ts + 3600;

    cache.tax_results.get_mut(&key_c).unwrap()["probed_at"] = json!(custom_now - 100);

    let res = cache.lookup_at(&tok_base, &meta_c, &meta_e, &pool_c, &pool_e, custom_now, DEFAULT_MAX_TAX_CACHE_AGE_SECONDS);
    assert_eq!(res.status, "KNOWN");
    assert_eq!(res.deficit_bps_cheap, Some(0.0));
    assert_eq!(res.deficit_bps_expensive, Some(0.0));
}

#[test]
fn test_matrix_only_cheap_expired_rejects() {
    let (tok_base, pool_c, pool_e, meta_c, meta_e, key_c, key_e) = test_setup();
    let now_s = 1_790_000_000u64;

    let mut cache = TaxCache::default();
    // Cheap is expired: age = 86401s > 86400s
    cache.tax_results.insert(
        key_c,
        json!({
            "status": "OK",
            "rule_version": 1,
            "probed_at": now_s - 86401,
            "deficit_bps": 0.0
        }),
    );
    // Expensive is fresh
    cache.tax_results.insert(
        key_e,
        json!({
            "status": "OK",
            "rule_version": 1,
            "probed_at": now_s - 100,
            "deficit_bps": 0.0
        }),
    );

    let res = cache.lookup_at(&tok_base, &meta_c, &meta_e, &pool_c, &pool_e, now_s, DEFAULT_MAX_TAX_CACHE_AGE_SECONDS);
    assert_eq!(res.status, "UNKNOWN", "cheap leg expiration must fail closed to UNKNOWN");
    assert_eq!(res.deficit_bps_cheap, None);
    assert_eq!(res.deficit_bps_expensive, Some(0.0));
}

#[test]
fn test_matrix_only_expensive_expired_rejects() {
    let (tok_base, pool_c, pool_e, meta_c, meta_e, key_c, key_e) = test_setup();
    let now_s = 1_790_000_000u64;

    let mut cache = TaxCache::default();
    // Cheap is fresh
    cache.tax_results.insert(
        key_c,
        json!({
            "status": "OK",
            "rule_version": 1,
            "probed_at": now_s - 100,
            "deficit_bps": 0.0
        }),
    );
    // Expensive is expired: age = 90000s > 86400s
    cache.tax_results.insert(
        key_e,
        json!({
            "status": "OK",
            "rule_version": 1,
            "probed_at": now_s - 90000,
            "deficit_bps": 0.0
        }),
    );

    let res = cache.lookup_at(&tok_base, &meta_c, &meta_e, &pool_c, &pool_e, now_s, DEFAULT_MAX_TAX_CACHE_AGE_SECONDS);
    assert_eq!(res.status, "UNKNOWN", "expensive leg expiration must fail closed to UNKNOWN");
}

#[test]
fn test_matrix_non_ok_status_rejects() {
    let (tok_base, pool_c, pool_e, meta_c, meta_e, key_c, key_e) = test_setup();
    let now_s = 1_790_000_000u64;

    for bad_status in ["UNKNOWN", "FAIL", "TAX_PROBE_FAILED", "ERROR", "ok", "OK_UNVERIFIED", ""] {
        let mut cache = TaxCache::default();
        cache.tax_results.insert(
            key_c.clone(),
            json!({
                "status": bad_status,
                "rule_version": 1,
                "probed_at": now_s - 10,
                "deficit_bps": 0.0
            }),
        );
        cache.tax_results.insert(
            key_e.clone(),
            json!({
                "status": "OK",
                "rule_version": 1,
                "probed_at": now_s - 10,
                "deficit_bps": 0.0
            }),
        );

        let res = cache.lookup_at(&tok_base, &meta_c, &meta_e, &pool_c, &pool_e, now_s, DEFAULT_MAX_TAX_CACHE_AGE_SECONDS);
        assert_eq!(res.status, "UNKNOWN", "status '{}' must not pass", bad_status);
    }
}

#[test]
fn test_matrix_missing_status_rejects() {
    let (tok_base, pool_c, pool_e, meta_c, meta_e, key_c, key_e) = test_setup();
    let now_s = 1_790_000_000u64;

    let mut cache = TaxCache::default();
    cache.tax_results.insert(
        key_c,
        json!({
            "rule_version": 1,
            "probed_at": now_s - 10,
            "deficit_bps": 0.0
        }),
    );
    cache.tax_results.insert(
        key_e,
        json!({
            "status": "OK",
            "rule_version": 1,
            "probed_at": now_s - 10,
            "deficit_bps": 0.0
        }),
    );

    let res = cache.lookup_at(&tok_base, &meta_c, &meta_e, &pool_c, &pool_e, now_s, DEFAULT_MAX_TAX_CACHE_AGE_SECONDS);
    assert_eq!(res.status, "UNKNOWN");
}

#[test]
fn test_matrix_missing_or_malformed_timestamp_rejects() {
    let (tok_base, pool_c, pool_e, meta_c, meta_e, key_c, key_e) = test_setup();
    let now_s = 1_790_000_000u64;

    // 1. Missing timestamp entirely
    let mut c1 = TaxCache::default();
    c1.tax_results.insert(
        key_c.clone(),
        json!({
            "status": "OK",
            "rule_version": 1,
            "deficit_bps": 0.0
        }),
    );
    c1.tax_results.insert(
        key_e.clone(),
        json!({
            "status": "OK",
            "rule_version": 1,
            "probed_at": now_s - 10,
            "deficit_bps": 0.0
        }),
    );
    assert_eq!(c1.lookup_at(&tok_base, &meta_c, &meta_e, &pool_c, &pool_e, now_s, DEFAULT_MAX_TAX_CACHE_AGE_SECONDS).status, "UNKNOWN");

    // 2. Generic timestamp field is NOT accepted (must be probed_at or probed_at_utc)
    let mut c2 = TaxCache::default();
    c2.tax_results.insert(
        key_c.clone(),
        json!({
            "status": "OK",
            "rule_version": 1,
            "timestamp": now_s - 10,
            "deficit_bps": 0.0
        }),
    );
    c2.tax_results.insert(
        key_e.clone(),
        json!({
            "status": "OK",
            "rule_version": 1,
            "probed_at": now_s - 10,
            "deficit_bps": 0.0
        }),
    );
    assert_eq!(c2.lookup_at(&tok_base, &meta_c, &meta_e, &pool_c, &pool_e, now_s, DEFAULT_MAX_TAX_CACHE_AGE_SECONDS).status, "UNKNOWN");

    // 3. Malformed string and invalid date / missing timezone cases (e.g. Feb 31, non-leap Feb 29, no timezone)
    for bad_ts in [
        "not-a-time",
        "2026-99-99",
        "12345xyz",
        "",
        "2026-02-31T00:00:00Z",       // Invalid calendar day: Feb 31
        "2026-02-29T00:00:00Z",       // 2026 is non-leap: Feb 29 invalid
        "2026-09-28T01:53:27",        // Missing RFC3339 timezone (e.g. Z or +00:00)
        "2026-04-31T12:00:00Z",       // April only has 30 days
    ] {
        let mut c3 = TaxCache::default();
        c3.tax_results.insert(
            key_c.clone(),
            json!({
                "status": "OK",
                "rule_version": 1,
                "probed_at_utc": bad_ts,
                "deficit_bps": 0.0
            }),
        );
        c3.tax_results.insert(
            key_e.clone(),
            json!({
                "status": "OK",
                "rule_version": 1,
                "probed_at": now_s - 10,
                "deficit_bps": 0.0
            }),
        );
        assert_eq!(
            c3.lookup_at(&tok_base, &meta_c, &meta_e, &pool_c, &pool_e, now_s, DEFAULT_MAX_TAX_CACHE_AGE_SECONDS).status,
            "UNKNOWN",
            "Timestamp '{}' must be rejected as invalid/malformed",
            bad_ts
        );
    }
}

#[test]
fn test_matrix_future_timestamp_prevent_immortal_bypass() {
    let (tok_base, pool_c, pool_e, meta_c, meta_e, key_c, key_e) = test_setup();
    let now_s = 1_790_000_000u64;

    let mut cache = TaxCache::default();
    // In the future: now_s + 3600
    cache.tax_results.insert(
        key_c,
        json!({
            "status": "OK",
            "rule_version": 1,
            "probed_at": now_s + 3600,
            "deficit_bps": 0.0
        }),
    );
    cache.tax_results.insert(
        key_e,
        json!({
            "status": "OK",
            "rule_version": 1,
            "probed_at": now_s - 10,
            "deficit_bps": 0.0
        }),
    );

    let res = cache.lookup_at(&tok_base, &meta_c, &meta_e, &pool_c, &pool_e, now_s, DEFAULT_MAX_TAX_CACHE_AGE_SECONDS);
    assert_eq!(res.status, "UNKNOWN", "future timestamp must be rejected");
}

#[test]
fn test_matrix_missing_key_rejects() {
    let (tok_base, pool_c, pool_e, meta_c, meta_e, key_c, _key_e) = test_setup();
    let now_s = 1_790_000_000u64;

    let mut cache = TaxCache::default();
    // Only cheap present, expensive missing
    cache.tax_results.insert(
        key_c,
        json!({
            "status": "OK",
            "rule_version": 1,
            "probed_at": now_s - 10,
            "deficit_bps": 0.0
        }),
    );

    let res = cache.lookup_at(&tok_base, &meta_c, &meta_e, &pool_c, &pool_e, now_s, DEFAULT_MAX_TAX_CACHE_AGE_SECONDS);
    assert_eq!(res.status, "UNKNOWN");
}

#[test]
fn test_matrix_ttl_boundary_exact_match() {
    let (tok_base, pool_c, pool_e, meta_c, meta_e, key_c, key_e) = test_setup();
    let now_s = 1_790_000_000u64;
    let ttl = 86400u64;

    // 1. Boundary: exactly now_s - ts == TTL (86400) -> PASS
    let mut cache_bound = TaxCache::default();
    cache_bound.tax_results.insert(
        key_c.clone(),
        json!({
            "status": "OK",
            "rule_version": 1,
            "probed_at": now_s - ttl,
            "deficit_bps": 0.0
        }),
    );
    cache_bound.tax_results.insert(
        key_e.clone(),
        json!({
            "status": "OK",
            "rule_version": 1,
            "probed_at": now_s - ttl,
            "deficit_bps": 0.0
        }),
    );
    let res_bound = cache_bound.lookup_at(&tok_base, &meta_c, &meta_e, &pool_c, &pool_e, now_s, ttl);
    assert_eq!(res_bound.status, "KNOWN", "exactly at TTL boundary must pass");
    assert_eq!(res_bound.deficit_bps_cheap, Some(0.0));
    assert_eq!(res_bound.deficit_bps_expensive, Some(0.0));

    // 2. Beyond boundary by 1 second: now_s - ts == 86401 -> REJECT
    let mut cache_beyond = TaxCache::default();
    cache_beyond.tax_results.insert(
        key_c,
        json!({
            "status": "OK",
            "rule_version": 1,
            "probed_at": now_s - (ttl + 1),
            "deficit_bps": 0.0
        }),
    );
    cache_beyond.tax_results.insert(
        key_e,
        json!({
            "status": "OK",
            "rule_version": 1,
            "probed_at": now_s - ttl,
            "deficit_bps": 0.0
        }),
    );
    let res_beyond = cache_beyond.lookup_at(&tok_base, &meta_c, &meta_e, &pool_c, &pool_e, now_s, ttl);
    assert_eq!(res_beyond.status, "UNKNOWN", "1 second beyond TTL boundary must be rejected");
}

#[test]
fn test_matrix_same_memory_cache_advances_from_fresh_to_expired() {
    let (tok_base, pool_c, pool_e, meta_c, meta_e, key_c, key_e) = test_setup();
    let t0 = 1_790_000_000u64;

    let mut cache = TaxCache::default();
    cache.tax_results.insert(
        key_c,
        json!({
            "status": "OK",
            "rule_version": 1,
            "probed_at": t0,
            "deficit_bps": 0.0
        }),
    );
    cache.tax_results.insert(
        key_e,
        json!({
            "status": "OK",
            "rule_version": 1,
            "probed_at": t0,
            "deficit_bps": 0.0
        }),
    );

    // Query 1: at t0 + 10s -> fresh & passes
    let res_t0 = cache.lookup_at(&tok_base, &meta_c, &meta_e, &pool_c, &pool_e, t0 + 10, DEFAULT_MAX_TAX_CACHE_AGE_SECONDS);
    assert_eq!(res_t0.status, "KNOWN");

    // Query 2: at t0 + 86401s (without modifying cache memory) -> now it has expired!
    let res_t_exp = cache.lookup_at(&tok_base, &meta_c, &meta_e, &pool_c, &pool_e, t0 + 86401, DEFAULT_MAX_TAX_CACHE_AGE_SECONDS);
    assert_eq!(res_t_exp.status, "UNKNOWN", "memory cache must expire as time advances");
}

#[test]
fn test_matrix_nonzero_deficit_known_status() {
    let (tok_base, pool_c, pool_e, meta_c, meta_e, key_c, key_e) = test_setup();
    let now_s = 1_790_000_000u64;

    let mut cache = TaxCache::default();
    cache.tax_results.insert(
        key_c,
        json!({
            "status": "OK",
            "rule_version": 1,
            "probed_at": now_s - 100,
            "deficit_bps": 50.0 // Nonzero!
        }),
    );
    cache.tax_results.insert(
        key_e,
        json!({
            "status": "OK",
            "rule_version": 1,
            "probed_at": now_s - 100,
            "deficit_bps": 0.0
        }),
    );

    let res = cache.lookup_at(&tok_base, &meta_c, &meta_e, &pool_c, &pool_e, now_s, DEFAULT_MAX_TAX_CACHE_AGE_SECONDS);
    assert_eq!(res.status, "KNOWN", "valid probe entry with deficit is KNOWN");
    assert_eq!(res.deficit_bps_cheap, Some(50.0));
    assert_eq!(res.deficit_bps_expensive, Some(0.0));
}

#[test]
fn test_matrix_rule_version_mismatch_rejects() {
    let (tok_base, pool_c, pool_e, meta_c, meta_e, key_c, key_e) = test_setup();
    let now_s = 1_790_000_000u64;

    let mut cache = TaxCache::default();
    cache.tax_results.insert(
        key_c,
        json!({
            "status": "OK",
            "rule_version": 999, // Mismatched rule_version!
            "probed_at": now_s - 100,
            "deficit_bps": 0.0
        }),
    );
    cache.tax_results.insert(
        key_e,
        json!({
            "status": "OK",
            "rule_version": 1,
            "probed_at": now_s - 100,
            "deficit_bps": 0.0
        }),
    );

    let res = cache.lookup_at(&tok_base, &meta_c, &meta_e, &pool_c, &pool_e, now_s, DEFAULT_MAX_TAX_CACHE_AGE_SECONDS);
    assert_eq!(res.status, "UNKNOWN");
}

#[test]
fn test_matrix_failed_lookup_preserves_original_entry_unmodified() {
    let (tok_base, pool_c, pool_e, meta_c, meta_e, key_c, key_e) = test_setup();
    let now_s = 1_790_000_000u64;

    let original_c = json!({
        "status": "OK",
        "rule_version": 1,
        "probed_at": now_s - 100_000, // Expired
        "deficit_bps": 0.0
    });
    let original_e = json!({
        "status": "OK",
        "rule_version": 1,
        "probed_at": now_s - 100,
        "deficit_bps": 0.0
    });

    let mut cache = TaxCache::default();
    cache.tax_results.insert(key_c.clone(), original_c.clone());
    cache.tax_results.insert(key_e.clone(), original_e.clone());

    let _ = cache.lookup_at(&tok_base, &meta_c, &meta_e, &pool_c, &pool_e, now_s, DEFAULT_MAX_TAX_CACHE_AGE_SECONDS);

    // Verify cache fields remain completely unmodified
    assert_eq!(cache.tax_results.get(&key_c).unwrap(), &original_c);
    assert_eq!(cache.tax_results.get(&key_e).unwrap(), &original_e);
}

#[test]
fn test_matrix_legacy_bug_reproduction_passes_old_fails_new() {
    let now_s = 1_790_000_000u64;
    // Legacy entry: missing status and missing probed_at
    let legacy_entry = json!({
        "rule_version": 1,
        "deficit_bps": 0.0
    });

    // Old behavior would extract deficit simply via:
    let old_extracted = if legacy_entry.get("rule_version").and_then(|v| v.as_u64()) == Some(1) {
        legacy_entry.get("deficit_bps").and_then(|v| v.as_f64())
    } else {
        None
    };
    assert_eq!(old_extracted, Some(0.0), "Old flawed logic allowed entries lacking status and timestamp");

    // New strict production behavior:
    let new_extracted = validate_tax_entry(&legacy_entry, 1, now_s, DEFAULT_MAX_TAX_CACHE_AGE_SECONDS);
    assert_eq!(new_extracted, None, "New strict logic firmly rejects incomplete legacy entry");
}

#[test]
fn test_matrix_lookup_live_strictly_ignores_mock_clock_prevents_bypass() {
    let (tok_base, pool_c, pool_e, meta_c, meta_e, key_c, key_e) = test_setup();
    // Historical timestamp from years ago (e.g. 1_000_000_000 = year 2001)
    let historical_ts = 1_000_000_000u64;

    let mut cache = TaxCache::default();
    cache.tax_results.insert(
        key_c.clone(),
        json!({
            "status": "OK",
            "rule_version": 1,
            "probed_at": historical_ts,
            "deficit_bps": 0.0
        }),
    );
    cache.tax_results.insert(
        key_e.clone(),
        json!({
            "status": "OK",
            "rule_version": 1,
            "probed_at": historical_ts,
            "deficit_bps": 0.0
        }),
    );

    // Injected deterministic mock clock matching the historical timestamp + 10s:
    cache = cache.with_deterministic_clock(historical_ts + 10);

    // 1. Regular lookup with injected mock clock: age = 10s <= 86400s -> KNOWN
    let mock_res = cache.lookup(&tok_base, &meta_c, &meta_e, &pool_c, &pool_e);
    assert_eq!(
        mock_res.status, "KNOWN",
        "Deterministic mock lookup must respect injected replay clock"
    );

    // 2. lookup_live strictly enforces current system UTC and completely ignores mock clock:
    // Because current system time is > 1.7e9, age = real_now - 1e9 > 700_000_000s >> 86400s -> UNKNOWN!
    let live_res = cache.lookup_live(&tok_base, &meta_c, &meta_e, &pool_c, &pool_e);
    assert_eq!(
        live_res.status, "UNKNOWN",
        "lookup_live must ignore injected clock and strictly enforce true current UTC time, blocking historical bypass"
    );
    assert_eq!(live_res.deficit_bps_cheap, None);
    assert_eq!(live_res.deficit_bps_expensive, None);
}

#[test]
fn test_matrix_calendar_and_timezone_negative_proofs() {
    let (tok_base, pool_c, pool_e, meta_c, meta_e, key_c, key_e) = test_setup();
    let now_s = 1_790_000_000u64;

    // Comprehensive matrix of invalid calendar dates and missing/malformed timezones
    let negative_cases = [
        ("2026-02-31T00:00:00Z", "February 31 is invalid calendar date"),
        ("2026-02-29T12:00:00Z", "2026 is non-leap year: Feb 29 invalid"),
        ("2026-04-31T00:00:00Z", "April 31 is invalid: April has 30 days"),
        ("2026-06-31T00:00:00Z", "June 31 is invalid: June has 30 days"),
        ("2026-09-31T00:00:00Z", "September 31 is invalid: September has 30 days"),
        ("2026-11-31T00:00:00Z", "November 31 is invalid: November has 30 days"),
        ("2026-13-01T00:00:00Z", "Month 13 does not exist"),
        ("2026-00-10T00:00:00Z", "Month 0 does not exist"),
        ("2026-09-28T01:53:27", "Missing RFC3339 timezone (no Z or offset)"),
        ("2026-09-28 01:53:27", "Space separator with missing timezone"),
        ("2026-09-28T01:53:27+25:00", "Invalid timezone offset (+25:00 out of bounds)"),
        ("2026-09-28T25:00:00Z", "Invalid hour (25:00:00 out of bounds)"),
        ("2026-09-28T12:60:00Z", "Invalid minute (12:60:00 out of bounds)"),
        ("2026-09-28T12:00:60Z", "Invalid second (12:00:60 out of bounds)"),
    ];

    for (bad_input, reason) in negative_cases {
        let mut cache = TaxCache::default();
        cache.tax_results.insert(
            key_c.clone(),
            json!({
                "status": "OK",
                "rule_version": 1,
                "probed_at_utc": bad_input,
                "deficit_bps": 0.0
            }),
        );
        cache.tax_results.insert(
            key_e.clone(),
            json!({
                "status": "OK",
                "rule_version": 1,
                "probed_at": now_s - 10,
                "deficit_bps": 0.0
            }),
        );

        let res = cache.lookup_at(&tok_base, &meta_c, &meta_e, &pool_c, &pool_e, now_s, DEFAULT_MAX_TAX_CACHE_AGE_SECONDS);
        assert_eq!(
            res.status, "UNKNOWN",
            "Negative proof failure for '{}' (reason: {})",
            bad_input, reason
        );
    }
}

