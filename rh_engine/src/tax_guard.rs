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
/// F-1 rule: the oldest entry's probed_at (or file meta) >= now - max_age_seconds (24h).
/// Missing or expired files return an error.
pub fn validate_tax_cache_freshness(path: &Path, max_age_seconds: u64) -> anyhow::Result<()> {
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

    let now_s = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs();

    let mut entry_timestamps: Vec<u64> = Vec::new();

    // Check tax_results entries
    if let Some(results) = json.get("tax_results").and_then(|r| r.as_object()) {
        for (_k, v) in results {
            if let Some(ts) = v.get("probed_at").and_then(parse_timestamp_value) {
                entry_timestamps.push(ts);
            } else if let Some(ts) = v.get("probed_at_utc").and_then(parse_timestamp_value) {
                entry_timestamps.push(ts);
            } else if let Some(ts) = v.get("timestamp").and_then(parse_timestamp_value) {
                entry_timestamps.push(ts);
            }
        }
    }

    // Check slots entries if present
    if let Some(slots) = json.get("slots").and_then(|s| s.as_object()) {
        for (_k, v) in slots {
            if let Some(ts) = v.get("probed_at").and_then(parse_timestamp_value) {
                entry_timestamps.push(ts);
            } else if let Some(ts) = v.get("probed_at_utc").and_then(parse_timestamp_value) {
                entry_timestamps.push(ts);
            }
        }
    }

    // Check meta / _meta level timestamp
    let meta_ts = json
        .get("_meta")
        .or_else(|| json.get("meta"))
        .and_then(|m| {
            m.get("generated_at")
                .or_else(|| m.get("timestamp"))
                .or_else(|| m.get("probed_at"))
                .and_then(parse_timestamp_value)
        });

    let effective_oldest_ts = if let Some(oldest_entry) = entry_timestamps.iter().min() {
        *oldest_entry
    } else if let Some(m_ts) = meta_ts {
        m_ts
    } else if let Ok(mtime) = metadata.modified() {
        mtime.duration_since(UNIX_EPOCH).unwrap_or_default().as_secs()
    } else {
        anyhow::bail!("tax cache at {:?} has no valid timestamp in entries or file metadata", path);
    };

    let min_allowed_ts = now_s.saturating_sub(max_age_seconds);
    if effective_oldest_ts < min_allowed_ts {
        let age_s = now_s.saturating_sub(effective_oldest_ts);
        anyhow::bail!(
            "tax cache at {:?} is expired: oldest timestamp {} is {}s old (max allowed {}s = 24h)",
            path,
            effective_oldest_ts,
            age_s,
            max_age_seconds
        );
    }

    Ok(())
}
