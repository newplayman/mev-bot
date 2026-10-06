//! Unsupported V3 variants allow/deny list (config/unsupported_v3_variants.toml).

use crate::types::PoolQuoteMeta;
use rh_core::types::{format_address, parse_address, PoolId};
use serde::Deserialize;
use std::collections::HashSet;
use std::path::Path;

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct UnsupportedV3Variants {
    pub factories: HashSet<[u8; 20]>,
    pub pools: HashSet<[u8; 20]>,
}

#[derive(Deserialize)]
struct TomlConfig {
    factories: Option<Vec<String>>,
    pools: Option<Vec<String>>,
}

impl UnsupportedV3Variants {
    pub fn new(factories: HashSet<[u8; 20]>, pools: HashSet<[u8; 20]>) -> Self {
        Self { factories, pools }
    }

    pub fn load_from_str(content: &str) -> Result<Self, String> {
        let parsed: TomlConfig = toml::from_str(content).map_err(|e| e.to_string())?;
        let mut factories = HashSet::new();
        if let Some(list) = parsed.factories {
            for s in list {
                let addr = parse_address(&s)?;
                factories.insert(addr);
            }
        }
        let mut pools = HashSet::new();
        if let Some(list) = parsed.pools {
            for s in list {
                let addr = parse_address(&s)?;
                pools.insert(addr);
            }
        }
        Ok(Self { factories, pools })
    }

    pub fn load_from_file(path: impl AsRef<Path>) -> Result<Self, String> {
        let content = std::fs::read_to_string(path).map_err(|e| e.to_string())?;
        Self::load_from_str(&content)
    }

    pub fn default_config() -> Self {
        const DEFAULT_TOML: &str = include_str!("../../config/unsupported_v3_variants.toml");
        Self::load_from_str(DEFAULT_TOML).unwrap_or_default()
    }

    pub fn match_meta(&self, meta: &PoolQuoteMeta) -> Option<String> {
        if !meta.is_v3 || meta.is_v4 {
            return None;
        }
        if let Some(factory) = meta.factory {
            if self.factories.contains(&factory) {
                return Some(format_address(&factory));
            }
        }
        if let PoolId::Address(addr) = meta.pool {
            if self.pools.contains(&addr) {
                return Some(format_address(&addr));
            }
        }
        None
    }

    pub fn has_pool(&self, addr: &[u8; 20]) -> bool {
        self.pools.contains(addr)
    }
}
