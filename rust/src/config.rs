use crate::{AtsError, Result};
use serde::{Deserialize, Serialize};
use std::{collections::BTreeSet, net::SocketAddr, path::Path};

#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Config {
    pub schema_version: String,
    pub profile: String,
    pub chain_id: u64,
    pub database: String,
    pub listen: String,
    pub safety: Safety,
    pub quotas: Vec<Quota>,
    pub rates: Vec<Rate>,
    pub providers: Vec<Provider>,
}
#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Safety {
    pub network_authorized: bool,
    pub paid_authorized: bool,
    pub signing_enabled: bool,
    pub broadcast_enabled: bool,
    pub max_response_bytes: usize,
    pub max_attempts: usize,
}
#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Quota {
    pub id: String,
    pub period_id: String,
    pub unit_label: String,
    pub hard_cap_micro_units: i64,
    pub evidence_status: String,
}
#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Rate {
    pub id: String,
    pub minimum_interval_ms: u64,
}
#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Provider {
    pub id: String,
    pub kind: String, // mock or https
    pub enabled: bool,
    pub paid: bool,
    pub endpoint_env: String, // Entire URL is provided through env, never logged.
    pub allowed_host: String,
    pub quota_id: String,
    pub rate_id: String,
    pub failure_domain: String,
    pub capabilities: Vec<String>,
    pub method_micro_units: std::collections::BTreeMap<String, i64>,
    pub max_logs_blocks: u64,
}
fn safe_id(s: &str) -> bool {
    !s.is_empty()
        && s.len() <= 96
        && s.bytes()
            .all(|x| x.is_ascii_alphanumeric() || b"-_.:".contains(&x))
}
impl Config {
    pub fn load(path: &Path) -> Result<Self> {
        let raw = std::fs::read_to_string(path)?;
        let cfg: Self = toml::from_str(&raw).map_err(|_| AtsError::Config("TOML_PARSE_FAILED"))?;
        cfg.validate()?;
        Ok(cfg)
    }
    pub fn validate(&self) -> Result<()> {
        if self.schema_version != "ats-runtime/1.1" || self.chain_id != 4663 {
            return Err(AtsError::Config("SCHEMA_OR_CHAIN"));
        }
        if ![
            "DEMO",
            "READONLY_PREFLIGHT",
            "READONLY_CAPTURE",
            "OBSERVATION",
        ]
        .contains(&self.profile.as_str())
        {
            return Err(AtsError::Unsupported("FORMAL_COLLECTOR_NOT_IMPLEMENTED"));
        }
        if self.safety.signing_enabled
            || self.safety.broadcast_enabled
            || self.safety.paid_authorized
        {
            return Err(AtsError::Safety(
                "THIS_SCAFFOLD_NEVER_SIGNS_BROADCASTS_OR_SPENDS",
            ));
        }
        if !(1..=3).contains(&self.safety.max_attempts)
            || !(1024..=16_777_216).contains(&self.safety.max_response_bytes)
        {
            return Err(AtsError::Config("RESOURCE_LIMITS"));
        }
        let listen: SocketAddr = self
            .listen
            .parse()
            .map_err(|_| AtsError::Config("LISTEN"))?;
        if !listen.ip().is_loopback() {
            return Err(AtsError::Safety("DASHBOARD_LOOPBACK_ONLY"));
        }
        if self.database == ":memory:" || self.database.contains("..") {
            return Err(AtsError::Config("DEDICATED_PERSISTENT_DATABASE_REQUIRED"));
        }
        if self.profile == "DEMO"
            && (self.safety.network_authorized || !self.database.contains("demo"))
        {
            return Err(AtsError::Safety("DEMO_MUST_BE_OFFLINE_AND_SEPARATE"));
        }
        if (self.profile == "READONLY_CAPTURE" || self.profile == "OBSERVATION")
            && self.providers.iter().any(|p| p.kind == "mock")
        {
            return Err(AtsError::Unsupported("MOCK_CAPTURE_NOT_ALLOWED"));
        }
        let mut ids = BTreeSet::new();
        for q in &self.quotas {
            if !safe_id(&q.id)
                || !safe_id(&q.period_id)
                || !ids.insert(q.id.clone())
                || q.hard_cap_micro_units <= 0
            {
                return Err(AtsError::Config("QUOTA_ID_OR_CAP"));
            }
        }
        let mut rate_ids = BTreeSet::new();
        for r in &self.rates {
            if !safe_id(&r.id) || !rate_ids.insert(r.id.clone()) {
                return Err(AtsError::Config("RATE_GROUP"));
            }
        }
        let mut provider_ids = BTreeSet::new();
        for p in &self.providers {
            if !safe_id(&p.id)
                || !safe_id(&p.failure_domain)
                || !provider_ids.insert(p.id.clone())
                || !ids.contains(&p.quota_id)
                || !rate_ids.contains(&p.rate_id)
            {
                return Err(AtsError::Config("PROVIDER_RELATIONSHIPS"));
            }
            if p.paid {
                return Err(AtsError::Safety("PAID_PROVIDER_DISABLED"));
            }
            if !["mock", "https"].contains(&p.kind.as_str()) {
                return Err(AtsError::Config("PROVIDER_KIND"));
            }
            if p.method_micro_units.values().any(|v| *v < 0) {
                return Err(AtsError::Config("NEGATIVE_COST"));
            }
            if self.profile == "DEMO" && p.kind != "mock" && p.enabled {
                return Err(AtsError::Safety("DEMO_NETWORK"));
            }
            if (self.profile == "READONLY_PREFLIGHT" || self.profile == "OBSERVATION")
                && p.kind == "mock"
                && p.enabled
            {
                return Err(AtsError::Safety("NO_SYNTHETIC_IN_OBSERVATION"));
            }
        }
        Ok(())
    }
}
