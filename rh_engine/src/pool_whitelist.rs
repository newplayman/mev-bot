//! Pool whitelist loading and enforcement.
//! Matches live Python `load_pool_whitelist` from `tools/live/live_runner.py`
//! and `ExecutorSigner._assert_plan` from `tools/live/executor_signer.py`.

use rh_signer::abi::parse_leg_pool_id_str;
use std::collections::HashSet;
use std::fs;
use std::path::Path;

#[derive(Debug, Clone)]
pub struct PoolWhitelist {
    allowed: HashSet<String>,
    allowed_list: Vec<String>,
}

impl PoolWhitelist {
    /// Loads a pool whitelist from a file path.
    /// Supports JSON array of strings (`["0x...", ...]`) or one entry per line (# comments allowed).
    pub fn load_from_file(path: &Path) -> Result<Self, String> {
        let content = fs::read_to_string(path)
            .map_err(|e| format!("failed to read pool whitelist from {}: {}", path.display(), e))?;
        Self::parse_str(&content)
    }

    /// Parses pool whitelist from string content.
    pub fn parse_str(content: &str) -> Result<Self, String> {
        let trimmed = content.trim();
        let raw_entries: Vec<String> = if trimmed.starts_with('[') {
            let val: serde_json::Value = serde_json::from_str(trimmed)
                .map_err(|e| format!("pool whitelist JSON parse error: {}", e))?;
            match val {
                serde_json::Value::Array(arr) => {
                    let mut list = Vec::new();
                    for item in arr {
                        match item {
                            serde_json::Value::String(s) => list.push(s.trim().to_string()),
                            _ => return Err("pool whitelist JSON must be an array of strings".to_string()),
                        }
                    }
                    list
                }
                _ => return Err("pool whitelist JSON must be an array of strings".to_string()),
            }
        } else {
            trimmed
                .lines()
                .filter_map(|line| {
                    let s = line.split('#').next()?.trim();
                    if s.is_empty() {
                        None
                    } else {
                        Some(s.to_string())
                    }
                })
                .collect()
        };

        if raw_entries.is_empty() {
            return Err("pool whitelist must be non-empty (fail closed)".to_string());
        }

        let mut allowed = HashSet::new();
        let mut allowed_list = Vec::new();

        for entry in raw_entries {
            let lower = entry.to_lowercase();
            // Validate 0x+40 hex (address) or 0x+64 hex (V4 pool id)
            if !lower.starts_with("0x") {
                return Err(format!(
                    "pool whitelist entry '{}' must start with 0x",
                    entry
                ));
            }
            let hex_part = &lower[2..];
            if hex_part.len() != 40 && hex_part.len() != 64 {
                return Err(format!(
                    "pool whitelist entry '{}' must be 0x+40 hex (V2/V3 pool) or 0x+64 hex (V4 pool id)",
                    entry
                ));
            }
            if !hex_part.chars().all(|c| c.is_ascii_hexdigit()) {
                return Err(format!("pool whitelist entry '{}' contains non-hex characters", entry));
            }
            if hex_part.chars().all(|c| c == '0') {
                return Err("pool whitelist must not contain the zero address / id".to_string());
            }

            if allowed.insert(lower.clone()) {
                allowed_list.push(lower);
            }
        }

        Ok(Self {
            allowed,
            allowed_list,
        })
    }

    /// Checks if a leg pool ID is whitelisted.
    #[inline]
    pub fn contains(&self, pool_id_or_addr: &str) -> bool {
        self.allowed.contains(&pool_id_or_addr.to_lowercase())
    }

    /// Checks whether legs are whitelisted.
    /// Returns exact reason string if not whitelisted:
    /// - "legA pool is not whitelisted"
    /// - "legB pool is not whitelisted"
    pub fn check_legs(&self, leg_a: &str, leg_b: &str) -> Result<(), &'static str> {
        let pool_a = parse_leg_pool_id_str(leg_a).map_err(|_| "legA pool is not whitelisted")?;
        if !self.contains(&pool_a) {
            return Err("legA pool is not whitelisted");
        }
        let pool_b = parse_leg_pool_id_str(leg_b).map_err(|_| "legB pool is not whitelisted")?;
        if !self.contains(&pool_b) {
            return Err("legB pool is not whitelisted");
        }
        Ok(())
    }

    /// Returns the list of allowed pools for ExecutorSigner.
    pub fn allowed_pools(&self) -> &[String] {
        &self.allowed_list
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_pool_whitelist_json_and_comments() {
        let json_data = r#"["0x1111111111111111111111111111111111111111", "0x2222222222222222222222222222222222222222"]"#;
        let wl = PoolWhitelist::parse_str(json_data).unwrap();
        assert!(wl.contains("0x1111111111111111111111111111111111111111"));
        assert!(wl.contains("0x2222222222222222222222222222222222222222"));
        assert!(!wl.contains("0x3333333333333333333333333333333333333333"));

        let lines_data = "
# Comment line
0x1111111111111111111111111111111111111111 # inline comment
0x2222222222222222222222222222222222222222
";
        let wl2 = PoolWhitelist::parse_str(lines_data).unwrap();
        assert_eq!(wl.allowed_list, wl2.allowed_list);
    }

    #[test]
    fn test_pool_whitelist_rejects_zero() {
        let zero_addr = "0x0000000000000000000000000000000000000000";
        assert!(PoolWhitelist::parse_str(&format!("[\"{}\"]", zero_addr)).is_err());
    }

    #[test]
    fn test_pool_whitelist_check_legs() {
        let json_data = r#"["0x1111111111111111111111111111111111111111", "0x2222222222222222222222222222222222222222"]"#;
        let wl = PoolWhitelist::parse_str(json_data).unwrap();

        let leg_a_ok = "0x1111111111111111111111111111111111111111";
        let leg_b_ok = "0x2222222222222222222222222222222222222222";
        let leg_not_wl = "0x9999999999999999999999999999999999999999";

        assert_eq!(wl.check_legs(leg_a_ok, leg_b_ok), Ok(()));
        assert_eq!(wl.check_legs(leg_not_wl, leg_b_ok), Err("legA pool is not whitelisted"));
        assert_eq!(wl.check_legs(leg_a_ok, leg_not_wl), Err("legB pool is not whitelisted"));
    }
}
