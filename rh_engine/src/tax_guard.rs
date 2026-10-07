use std::path::Path;
use std::time::{SystemTime, UNIX_EPOCH};

pub const DEFAULT_MAX_TAX_CACHE_AGE_SECONDS: u64 = 24 * 3600; // 24 hours

fn parse_timestamp_value(v: &serde_json::Value) -> Option<u64> {
    if let Some(n) = v.as_u64() {
        if n > 1_000_000_000_000 {
            return Some(n / 1000);
        }
        return Some(n);
    }
    if let Some(f) = v.as_f64() {
        if f > 1_000_000_000_000.0 {
            return Some((f / 1000.0) as u64);
        }
        return Some(f as u64);
    }
    if let Some(s) = v.as_str() {
        if let Ok(n) = s.parse::<u64>() {
            if n > 1_000_000_000_000 {
                return Some(n / 1000);
            }
            return Some(n);
        }
        if let Ok(dt) = chrono::DateTime::parse_from_rfc3339(s) {
            return Some(dt.timestamp().max(0) as u64);
        }
        if let Ok(dt) = chrono::NaiveDateTime::parse_from_str(s, "%Y-%m-%dT%H:%M:%SZ") {
            return Some(dt.and_utc().timestamp().max(0) as u64);
        }
    }
    None
}

/// Validates tax cache freshness.
/// F-1 rule: the oldest entry's probed_at (or probed_at_utc) >= now - max_age_seconds (24h).
/// Missing or expired files return an error.
pub fn validate_tax_cache_freshness(path: &Path, max_age_seconds: u64) -> anyhow::Result<()> {
    let now_s = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs();
    validate_tax_cache_freshness_at(path, max_age_seconds, now_s)
}

/// Helper that validates freshness with an injected current timestamp `now_s`.
pub fn validate_tax_cache_freshness_at(
    path: &Path,
    max_age_seconds: u64,
    now_s: u64,
) -> anyhow::Result<()> {
    if !path.exists() {
        anyhow::bail!("tax cache file does not exist at {:?}", path);
    }
    let metadata = std::fs::metadata(path)
        .map_err(|e| anyhow::anyhow!("failed to read tax cache metadata at {:?}: {}", path, e))?;
    if !metadata.is_file() {
        anyhow::bail!("tax cache path {:?} is not a regular file", path);
    }

    let content = std::fs::read_to_string(path)
        .map_err(|e| anyhow::anyhow!("failed to read tax cache file at {:?}: {}", path, e))?;
    let json: serde_json::Value = serde_json::from_str(&content)
        .map_err(|e| anyhow::anyhow!("failed to parse tax cache JSON at {:?}: {}", path, e))?;

    let root = json
        .as_object()
        .ok_or_else(|| anyhow::anyhow!("tax cache root must be a JSON object at {:?}", path))?;

    let mut entry_timestamps: Vec<u64> = Vec::new();
    let mut total_entries: usize = 0;

    // Check tax_results entries
    if let Some(results_val) = root.get("tax_results") {
        if let Some(results) = results_val.as_object() {
            for (k, v) in results {
                total_entries += 1;
                let ts = v
                    .get("probed_at_utc")
                    .or_else(|| v.get("probed_at"))
                    .and_then(parse_timestamp_value);
                if let Some(ts) = ts {
                    entry_timestamps.push(ts);
                } else {
                    anyhow::bail!(
                        "tax cache entry in tax_results '{}' is missing a parseable timestamp (probed_at_utc/probed_at) at {:?}",
                        k,
                        path
                    );
                }
            }
        } else {
            anyhow::bail!("tax_results in tax cache is not an object at {:?}", path);
        }
    }

    // Check slots entries if present
    if let Some(slots_val) = root.get("slots") {
        if let Some(slots) = slots_val.as_object() {
            for (k, v) in slots {
                total_entries += 1;
                let ts = v
                    .get("probed_at_utc")
                    .or_else(|| v.get("probed_at"))
                    .and_then(parse_timestamp_value);
                if let Some(ts) = ts {
                    entry_timestamps.push(ts);
                } else {
                    anyhow::bail!(
                        "tax cache entry in slots '{}' is missing a parseable timestamp (probed_at_utc/probed_at) at {:?}",
                        k,
                        path
                    );
                }
            }
        } else {
            anyhow::bail!("slots in tax cache is not an object at {:?}", path);
        }
    }

    if total_entries == 0 {
        anyhow::bail!(
            "tax cache at {:?} contains zero entries in tax_results and slots",
            path
        );
    }

    let oldest_entry_ts = *entry_timestamps
        .iter()
        .min()
        .expect("total_entries > 0 guarantees at least one timestamp");

    let min_allowed_ts = now_s.saturating_sub(max_age_seconds);
    if oldest_entry_ts < min_allowed_ts {
        let age_s = now_s.saturating_sub(oldest_entry_ts);
        let meta_ts = root
            .get("_meta")
            .or_else(|| root.get("meta"))
            .and_then(|m| {
                m.get("generated_at")
                    .or_else(|| m.get("timestamp"))
                    .or_else(|| m.get("probed_at"))
                    .and_then(parse_timestamp_value)
            });
        let file_mtime = metadata
            .modified()
            .ok()
            .and_then(|t| t.duration_since(UNIX_EPOCH).ok().map(|d| d.as_secs()));

        anyhow::bail!(
            "tax cache at {:?} is expired: oldest timestamp {} is {}s old (max allowed {}s); entries_count={}, meta_ts={:?}, file_mtime={:?}",
            path,
            oldest_entry_ts,
            age_s,
            max_age_seconds,
            total_entries,
            meta_ts,
            file_mtime
        );
    }

    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;
    use tempfile::NamedTempFile;

    #[test]
    fn test_one_entry_missing_timestamp_err() {
        let mut file = NamedTempFile::new().unwrap();
        let json_data = serde_json::json!({
            "tax_results": {
                "0x1111111111111111111111111111111111111111": {
                    "probed_at_utc": "2026-10-06T04:48:21.492228+00:00",
                    "status": "OK"
                },
                "0x2222222222222222222222222222222222222222": {
                    "status": "UNKNOWN"
                }
            }
        });
        write!(file, "{}", json_data).unwrap();

        let err = validate_tax_cache_freshness_at(file.path(), 86400, 1791262101).unwrap_err();
        assert!(
            err.to_string().contains("missing a parseable timestamp"),
            "Expected missing timestamp error, got: {}",
            err
        );

        // Also test slot missing timestamp
        let mut file_slot = NamedTempFile::new().unwrap();
        let json_slot_data = serde_json::json!({
            "slots": {
                "0x3333333333333333333333333333333333333333": {
                    "slot": 1
                }
            }
        });
        write!(file_slot, "{}", json_slot_data).unwrap();
        let err_slot = validate_tax_cache_freshness_at(file_slot.path(), 86400, 1791262101).unwrap_err();
        assert!(
            err_slot.to_string().contains("missing a parseable timestamp"),
            "Expected missing timestamp in slot error, got: {}",
            err_slot
        );
    }

    #[test]
    fn test_empty_cache_err() {
        let mut file_empty = NamedTempFile::new().unwrap();
        write!(file_empty, "{{}}").unwrap();
        let err = validate_tax_cache_freshness_at(file_empty.path(), 86400, 1000).unwrap_err();
        assert!(
            err.to_string().contains("contains zero entries"),
            "Expected zero entries error, got: {}",
            err
        );

        let mut file_empty_obj = NamedTempFile::new().unwrap();
        let json_data = serde_json::json!({
            "tax_results": {},
            "slots": {}
        });
        write!(file_empty_obj, "{}", json_data).unwrap();
        let err_obj = validate_tax_cache_freshness_at(file_empty_obj.path(), 86400, 1000).unwrap_err();
        assert!(
            err_obj.to_string().contains("contains zero entries"),
            "Expected zero entries error, got: {}",
            err_obj
        );
    }

    #[test]
    fn test_generic_timestamp_field_is_not_accepted() {
        let mut file = NamedTempFile::new().unwrap();
        let json_data = serde_json::json!({
            "tax_results": {
                "0x1111111111111111111111111111111111111111": {
                    "timestamp": 1791262100,
                    "status": "OK"
                }
            }
        });
        write!(file, "{}", json_data).unwrap();

        let err = validate_tax_cache_freshness_at(file.path(), 86400, 1791262105).unwrap_err();
        assert!(
            err.to_string().contains("missing a parseable timestamp"),
            "Expected strict timestamp field error, got: {}",
            err
        );
    }

    #[test]
    fn test_all_fresh_ok() {
        let mut file = NamedTempFile::new().unwrap();
        let now_s = 1791262100;
        let fresh_ts = now_s - 3600; // 1h old
        let json_data = serde_json::json!({
            "tax_results": {
                "0x1111111111111111111111111111111111111111": {
                    "probed_at_utc": "2026-10-06T04:48:21.492228+00:00",
                    "status": "OK"
                }
            },
            "slots": {
                "0x2222222222222222222222222222222222222222": {
                    "probed_at": fresh_ts,
                    "slot": 0
                }
            }
        });
        write!(file, "{}", json_data).unwrap();
        // 2026-10-06T04:48:21.492228+00:00 is 1791262101
        let res = validate_tax_cache_freshness_at(file.path(), 86400, 1791262105);
        assert!(res.is_ok(), "Expected Ok, got: {:?}", res);
    }

    #[test]
    fn test_one_stale_err() {
        let mut file = NamedTempFile::new().unwrap();
        let now_s = 1_000_000;
        let fresh_ts = now_s - 100;
        let stale_ts = now_s - 100_000; // > 86400s
        let json_data = serde_json::json!({
            "tax_results": {
                "0x1111111111111111111111111111111111111111": {
                    "probed_at": fresh_ts
                },
                "0x2222222222222222222222222222222222222222": {
                    "probed_at": stale_ts
                }
            }
        });
        write!(file, "{}", json_data).unwrap();

        let err = validate_tax_cache_freshness_at(file.path(), 86400, now_s).unwrap_err();
        assert!(
            err.to_string().contains("is expired"),
            "Expected expired error, got: {}",
            err
        );
    }

    #[test]
    fn test_real_sample_file_parses() {
        let path = Path::new("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/detdata_run3/rh_tax_probe_cache.engine.20261006a.json");
        if !path.exists() {
            eprintln!("Warning: sample tax cache file not found at {:?}", path);
            return;
        }

        // The oldest entry in sample is ~1790948706
        let now_s_fresh = 1790948706 + 3600; // 1 hour after the oldest entry
        let res_fresh = validate_tax_cache_freshness_at(path, 86400, now_s_fresh);
        assert!(res_fresh.is_ok(), "Real sample cache should pass when now is close: {:?}", res_fresh);

        // When now is far in the future, it must fail as expired
        let now_s_expired = 1791264915 + 86400 * 10;
        let res_expired = validate_tax_cache_freshness_at(path, 86400, now_s_expired);
        assert!(res_expired.is_err(), "Real sample cache must fail when expired");
        let err_msg = res_expired.unwrap_err().to_string();
        assert!(err_msg.contains("is expired"), "Expected expired error, got: {}", err_msg);
    }
}
