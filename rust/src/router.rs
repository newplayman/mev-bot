use crate::{
    AtsError, Result,
    budget::RateGate,
    config::Config,
    request::{ReadRequest, validate_read_payload},
    store::Store,
};
use serde_json::Value;
use std::collections::{BTreeMap, BTreeSet};

#[derive(Clone, Debug)]
pub struct ReadReceipt {
    pub value: Value,
    pub provider_id: String,
    pub failure_domain: String,
    pub observed_at_ms: u64,
    pub served_at_ms: u64,
    pub cache_hit: bool,
    pub evidence_id: String,
}

pub struct RpcPool {
    config: Config,
    store: Store,
    rates: RateGate,
    cooldowns: BTreeMap<String, u64>,
    cache: BTreeMap<String, ReadReceipt>,
    disabled_providers: BTreeSet<String>,
}

impl RpcPool {
    pub async fn new(config: Config, store: Store) -> Result<Self> {
        config.validate()?;
        for q in &config.quotas {
            store.register_quota(q).await?;
        }
        for p in &config.providers {
            let cap_status = if p.enabled { "HEALTHY" } else { "DISABLED" };
            store
                .register_provider(
                    &p.id,
                    &p.quota_id,
                    &p.rate_id,
                    &p.failure_domain,
                    cap_status,
                )
                .await?;
        }
        let mut rates = RateGate::default();
        // Conservative restart warm-up only for live production profiles, not DEMO or READONLY_PREFLIGHT.
        if config.profile != "DEMO" && config.profile != "READONLY_PREFLIGHT" {
            for r in &config.rates {
                rates.cooldown(&r.id, crate::wall_ms().saturating_add(10_000));
            }
        }
        Ok(Self {
            config,
            store,
            rates,
            cooldowns: BTreeMap::new(),
            cache: BTreeMap::new(),
            disabled_providers: BTreeSet::new(),
        })
    }

    pub fn is_provider_disabled(&self, provider_id: &str) -> bool {
        self.disabled_providers.contains(provider_id)
    }

    pub async fn read(
        &mut self,
        request: ReadRequest,
        exclude_domain: Option<&str>,
        allow_network: bool,
    ) -> Result<ReadReceipt> {
        validate_read_payload(&request.payload())?;
        if allow_network && !self.config.safety.network_authorized {
            return Err(AtsError::Safety("NETWORK_NOT_AUTHORIZED"));
        }
        let key = if request.anchor.is_some() {
            Some(request.key()?)
        } else {
            None
        };
        if !request.verification && exclude_domain.is_none() {
            if let Some(k) = &key {
                if let Some(original) = self.cache.get(k) {
                    let mut hit = original.clone();
                    hit.cache_hit = true;
                    hit.served_at_ms = crate::wall_ms();
                    // Original observed_at remains intact. A cache hit isn't an independent witness.
                    return Ok(hit);
                }
            }
        }
        let mut attempted = BTreeSet::new();
        let providers = self.config.providers.clone();
        let mut count = 0;
        for provider in providers {
            let now = crate::wall_ms();
            if !provider.enabled
                || provider.paid
                || self.disabled_providers.contains(&provider.id)
                || !provider
                    .capabilities
                    .iter()
                    .any(|c| c == request.capability)
                || exclude_domain.is_some_and(|d| d == provider.failure_domain)
                || attempted.contains(&provider.quota_id)
                || self
                    .cooldowns
                    .get(&provider.quota_id)
                    .is_some_and(|t| *t > now)
            {
                continue;
            }
            if provider.kind != "mock" && (!allow_network || request.method() != "eth_chainId") {
                continue;
            }
            let Some(cost) = provider.method_micro_units.get(request.method()).copied() else {
                continue;
            };
            let q = self
                .config
                .quotas
                .iter()
                .find(|q| q.id == provider.quota_id)
                .ok_or(AtsError::Config("QUOTA_REF"))?
                .clone();
            let rate = self
                .config
                .rates
                .iter()
                .find(|r| r.id == provider.rate_id)
                .ok_or(AtsError::Config("RATE_REF"))?;
            if self
                .rates
                .admit(&rate.id, now, rate.minimum_interval_ms)
                .is_err()
            {
                continue;
            }
            attempted.insert(provider.quota_id.clone());
            let id = match self
                .store
                .reserve(&q, &provider.id, request.method(), cost, now)
                .await
            {
                Ok(id) => id,
                Err(AtsError::Budget) => continue,
                Err(e) => return Err(e),
            };
            count += 1;
            let start_send = crate::wall_ms();
            match crate::transport::send(
                &provider,
                &request,
                self.config.safety.max_response_bytes,
                allow_network,
            )
            .await
            {
                Ok((value, bytes)) => {
                    let latency_ms = crate::wall_ms().saturating_sub(start_send);
                    if request.method() == "eth_chainId" && value.as_str() != Some("0x1237") {
                        self.store
                            .finish(&id, false, Some("WRONG_CHAIN"), bytes)
                            .await?;
                        return Err(AtsError::StateMismatch);
                    }
                    if request.method() == "eth_getBlockByHash" {
                        let anchor = request.anchor.as_ref().ok_or(AtsError::StateMismatch)?;
                        if value.get("hash").and_then(Value::as_str)
                            != Some(anchor.block_hash.as_str())
                        {
                            self.store
                                .finish(&id, false, Some("WRONG_BLOCK_HASH"), bytes)
                                .await?;
                            return Err(AtsError::StateMismatch);
                        }
                    }
                    if request.method() == "eth_getLogs" {
                        if let Some(anchor) = &request.anchor {
                            if let Some(logs) = value.as_array() {
                                for log in logs {
                                    if let Some(bh) = log.get("blockHash").and_then(Value::as_str) {
                                        if bh.to_lowercase() != anchor.block_hash.to_lowercase() {
                                            self.store
                                                .finish(
                                                    &id,
                                                    false,
                                                    Some("EIP1898_BLOCK_HASH_MISMATCH"),
                                                    bytes,
                                                )
                                                .await?;
                                            return Err(AtsError::StateMismatch);
                                        }
                                    }
                                }
                            }
                        }
                    }
                    self.store.finish(&id, true, None, bytes).await?;
                    let _ = self
                        .store
                        .record_provider_latency(&provider.id, latency_ms)
                        .await;
                    let receipt = ReadReceipt {
                        value,
                        provider_id: provider.id,
                        failure_domain: provider.failure_domain,
                        observed_at_ms: crate::wall_ms(),
                        served_at_ms: crate::wall_ms(),
                        cache_hit: false,
                        evidence_id: id,
                    };
                    if !request.verification {
                        if let Some(k) = &key {
                            if self.cache.len() >= 256 {
                                if let Some(first) = self.cache.keys().next().cloned() {
                                    self.cache.remove(&first);
                                }
                            }
                            self.cache.insert(k.clone(), receipt.clone());
                        }
                    }
                    return Ok(receipt);
                }
                Err(error) => {
                    let (code, wait) = match error {
                        AtsError::Transport {
                            code,
                            retry_after_ms,
                        } => {
                            if code == "ACCESS_DENIED" {
                                // MRP-07: Disable on 401/403
                                self.disabled_providers.insert(provider.id.clone());
                            }
                            (code, retry_after_ms)
                        }
                        _ => ("READ_FAILED", 1000),
                    };
                    self.store.finish(&id, false, Some(code), 0).await?;
                    let _ = self.store.record_provider_rate_limit(&provider.id).await;
                    self.rates
                        .cooldown(&provider.rate_id, now.saturating_add(wait));
                    self.cooldowns
                        .insert(provider.quota_id, now.saturating_add(wait));
                    if count >= self.config.safety.max_attempts {
                        break;
                    }
                }
            }
        }
        Err(AtsError::NoProvider)
    }
}
