use crate::{
    AtsError, Result,
    budget::RateGate,
    config::{Config, Provider},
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
    pub evidentiary_status: String,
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
            let cap_status = if p.enabled { "NOT_RUN" } else { "DISABLED" };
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
                        if let Err(e) = validate_logs_response(&request, &provider, &value) {
                            self.store
                                .finish(&id, false, Some("EIP1898_BLOCK_HASH_MISMATCH"), bytes)
                                .await?;
                            return Err(e);
                        }
                    }
                    self.store.finish(&id, true, None, bytes).await?;
                    let _ = self
                        .store
                        .record_provider_latency(&provider.id, latency_ms)
                        .await;
                    let is_range_logs =
                        request.method() == "eth_getLogs" && request.anchor.is_none();
                    let evidentiary_status = if is_range_logs {
                        "NON_EVIDENTIARY/UNSUPPORTED_FOR_ECONOMIC_EVIDENCE".to_string()
                    } else {
                        "EVIDENTIARY".to_string()
                    };
                    let receipt = ReadReceipt {
                        value,
                        provider_id: provider.id,
                        failure_domain: provider.failure_domain,
                        observed_at_ms: crate::wall_ms(),
                        served_at_ms: crate::wall_ms(),
                        cache_hit: false,
                        evidence_id: id,
                        evidentiary_status,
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
                    let (code, wait, is_429) = match error {
                        AtsError::Transport {
                            code,
                            retry_after_ms,
                        } => {
                            if code == "ACCESS_DENIED" {
                                // MRP-07: Disable on 401/403
                                self.disabled_providers.insert(provider.id.clone());
                            }
                            let is_429 = code == "HTTP_429";
                            (code, retry_after_ms, is_429)
                        }
                        _ => ("READ_FAILED", 1000, false),
                    };
                    self.store.finish(&id, false, Some(code), 0).await?;
                    if is_429 {
                        let _ = self.store.record_provider_rate_limit(&provider.id).await;
                    }
                    let receipt_now = crate::wall_ms();
                    self.rates
                        .cooldown(&provider.rate_id, receipt_now.saturating_add(wait));
                    self.cooldowns
                        .insert(provider.quota_id, receipt_now.saturating_add(wait));
                    if count >= self.config.safety.max_attempts {
                        break;
                    }
                }
            }
        }
        Err(AtsError::NoProvider)
    }

    pub async fn read_provider(
        &mut self,
        provider_id: &str,
        request: ReadRequest,
        allow_network: bool,
    ) -> Result<ReadReceipt> {
        self.read_exact_provider(provider_id, request, allow_network)
            .await
    }

    pub async fn read_exact_provider(
        &mut self,
        provider_id: &str,
        request: ReadRequest,
        allow_network: bool,
    ) -> Result<ReadReceipt> {
        validate_read_payload(&request.payload())?;
        if allow_network && !self.config.safety.network_authorized {
            return Err(AtsError::Safety("NETWORK_NOT_AUTHORIZED"));
        }
        let provider = self
            .config
            .providers
            .iter()
            .find(|p| p.id == provider_id)
            .ok_or(AtsError::Config("PROVIDER_NOT_FOUND"))?
            .clone();

        if !provider.enabled {
            return Err(AtsError::Config("PROVIDER_DISABLED"));
        }
        if provider.paid {
            return Err(AtsError::Safety("PAID_PROVIDER_NOT_AUTHORIZED"));
        }
        if self.disabled_providers.contains(&provider.id) {
            return Err(AtsError::Transport {
                code: "ACCESS_DENIED_DISABLED",
                retry_after_ms: 86_400_000,
            });
        }
        if !provider
            .capabilities
            .iter()
            .any(|c| c == request.capability)
        {
            return Err(AtsError::Config("CAPABILITY_UNSUPPORTED"));
        }

        let now = crate::wall_ms();
        if self
            .cooldowns
            .get(&provider.quota_id)
            .is_some_and(|t| *t > now)
        {
            return Err(AtsError::Budget);
        }

        if provider.kind != "mock" && (!allow_network || request.method() != "eth_chainId") {
            return Err(AtsError::Safety("NETWORK_PREFLIGHT_IDENTITY_ONLY"));
        }

        let cost = provider
            .method_micro_units
            .get(request.method())
            .copied()
            .ok_or(AtsError::Config("METHOD_NOT_SUPPORTED_BY_PROVIDER"))?;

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

        self.rates.admit(&rate.id, now, rate.minimum_interval_ms)?;

        let id = self
            .store
            .reserve(&q, &provider.id, request.method(), cost, now)
            .await?;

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
                    if value.get("hash").and_then(Value::as_str) != Some(anchor.block_hash.as_str())
                    {
                        self.store
                            .finish(&id, false, Some("WRONG_BLOCK_HASH"), bytes)
                            .await?;
                        return Err(AtsError::StateMismatch);
                    }
                }
                if request.method() == "eth_getLogs" {
                    if let Err(e) = validate_logs_response(&request, &provider, &value) {
                        self.store
                            .finish(&id, false, Some("EIP1898_BLOCK_HASH_MISMATCH"), bytes)
                            .await?;
                        return Err(e);
                    }
                }
                self.store.finish(&id, true, None, bytes).await?;
                let _ = self
                    .store
                    .record_provider_latency(&provider.id, latency_ms)
                    .await;
                let is_range_logs = request.method() == "eth_getLogs" && request.anchor.is_none();
                let evidentiary_status = if is_range_logs {
                    "NON_EVIDENTIARY/UNSUPPORTED_FOR_ECONOMIC_EVIDENCE".to_string()
                } else {
                    "EVIDENTIARY".to_string()
                };
                Ok(ReadReceipt {
                    value,
                    provider_id: provider.id,
                    failure_domain: provider.failure_domain,
                    observed_at_ms: crate::wall_ms(),
                    served_at_ms: crate::wall_ms(),
                    cache_hit: false,
                    evidence_id: id,
                    evidentiary_status,
                })
            }
            Err(error) => {
                let (code, wait, is_429) = match error {
                    AtsError::Transport {
                        code,
                        retry_after_ms,
                    } => {
                        if code == "ACCESS_DENIED" {
                            self.disabled_providers.insert(provider.id.clone());
                        }
                        let is_429 = code == "HTTP_429";
                        (code, retry_after_ms, is_429)
                    }
                    _ => ("READ_FAILED", 1000, false),
                };
                self.store.finish(&id, false, Some(code), 0).await?;
                if is_429 {
                    let _ = self.store.record_provider_rate_limit(&provider.id).await;
                }
                let receipt_now = crate::wall_ms();
                self.rates
                    .cooldown(&provider.rate_id, receipt_now.saturating_add(wait));
                self.cooldowns
                    .insert(provider.quota_id, receipt_now.saturating_add(wait));
                Err(error)
            }
        }
    }
}

pub fn parse_eth_quantity(val: &Value) -> Result<u64> {
    let s = val.as_str().ok_or(AtsError::StateMismatch)?;
    if !s.starts_with("0x") {
        return Err(AtsError::StateMismatch);
    }
    let rest = &s[2..];
    if rest.is_empty() {
        return Err(AtsError::StateMismatch);
    }
    if rest == "0" {
        return Ok(0);
    }
    let first = rest.chars().next().unwrap();
    if first == '0' || !rest.chars().all(|c| c.is_ascii_hexdigit()) {
        return Err(AtsError::StateMismatch);
    }
    u64::from_str_radix(rest, 16).map_err(|_| AtsError::StateMismatch)
}

pub fn validate_logs_response(
    request: &ReadRequest,
    provider: &Provider,
    value: &Value,
) -> Result<()> {
    let logs = value.as_array().ok_or(AtsError::StateMismatch)?;
    let filter = request.params.get(0).and_then(Value::as_object);

    let is_single_block =
        request.anchor.is_some() || filter.and_then(|f| f.get("blockHash")).is_some();

    let expected_hash = if is_single_block {
        let h = request
            .anchor
            .as_ref()
            .map(|a| a.block_hash.to_lowercase())
            .or_else(|| {
                filter
                    .and_then(|f| f.get("blockHash"))
                    .and_then(Value::as_str)
                    .map(|s| s.to_lowercase())
            })
            .ok_or(AtsError::StateMismatch)?;
        Some(h)
    } else {
        None
    };

    let (from_block, to_block) = if !is_single_block {
        let from_str = filter
            .and_then(|f| f.get("fromBlock"))
            .and_then(Value::as_str)
            .ok_or(AtsError::Config("LOG_WINDOW_MISSING_FROM"))?;
        let to_str = filter
            .and_then(|f| f.get("toBlock"))
            .and_then(Value::as_str)
            .ok_or(AtsError::Config("LOG_WINDOW_MISSING_TO"))?;

        let from_b = u64::from_str_radix(from_str.trim_start_matches("0x"), 16)
            .map_err(|_| AtsError::Config("LOG_WINDOW_INVALID_FROM"))?;
        let to_b = u64::from_str_radix(to_str.trim_start_matches("0x"), 16)
            .map_err(|_| AtsError::Config("LOG_WINDOW_INVALID_TO"))?;

        if to_b < from_b {
            return Err(AtsError::Config("LOG_WINDOW_REVERSED"));
        }
        let span = to_b - from_b + 1;
        if span > provider.max_logs_blocks {
            return Err(AtsError::Config("LOG_WINDOW_TOO_LARGE"));
        }
        (from_b, to_b)
    } else {
        (0, u64::MAX)
    };

    let mut last_position: Option<(u64, u64)> = None;

    for log in logs {
        let log_obj = log.as_object().ok_or(AtsError::StateMismatch)?;

        // 66-char blockHash
        let bh = log_obj
            .get("blockHash")
            .and_then(Value::as_str)
            .ok_or(AtsError::StateMismatch)?;
        if bh.len() != 66
            || !bh.starts_with("0x")
            || !bh[2..].chars().all(|c| c.is_ascii_hexdigit())
        {
            return Err(AtsError::StateMismatch);
        }
        if let Some(expected) = &expected_hash {
            if bh.to_lowercase() != *expected {
                return Err(AtsError::StateMismatch);
            }
        }

        // Canonical hex quantity blockNumber (e.g. "0x0" or "0x123", no numbers, no leading zeros)
        let bn = parse_eth_quantity(log_obj.get("blockNumber").ok_or(AtsError::StateMismatch)?)?;
        if !is_single_block && (bn < from_block || bn > to_block) {
            return Err(AtsError::StateMismatch);
        }
        if is_single_block {
            if let Some(anchor) = &request.anchor {
                if bn != anchor.block_number {
                    return Err(AtsError::StateMismatch);
                }
            }
        }

        // Canonical hex quantity logIndex (e.g. "0x0" or "0x1", no numbers, no leading zeros)
        let li = parse_eth_quantity(log_obj.get("logIndex").ok_or(AtsError::StateMismatch)?)?;

        // Monotonic ordering and duplicate rejection: (bn, li) must strictly increase
        if let Some((last_bn, last_li)) = last_position {
            if bn < last_bn || (bn == last_bn && li <= last_li) {
                return Err(AtsError::StateMismatch);
            }
        }
        last_position = Some((bn, li));

        // 42-char address
        let addr = log_obj
            .get("address")
            .and_then(Value::as_str)
            .ok_or(AtsError::StateMismatch)?;
        if addr.len() != 42
            || !addr.starts_with("0x")
            || !addr[2..].chars().all(|c| c.is_ascii_hexdigit())
        {
            return Err(AtsError::StateMismatch);
        }

        // Match address against request filter if specified
        if let Some(filter_obj) = filter {
            if let Some(req_addr) = filter_obj.get("address") {
                let matches = match req_addr {
                    Value::String(s) => addr.eq_ignore_ascii_case(s),
                    Value::Array(arr) => arr.iter().any(|item| {
                        item.as_str()
                            .map(|s| addr.eq_ignore_ascii_case(s))
                            .unwrap_or(false)
                    }),
                    _ => false,
                };
                if !matches {
                    return Err(AtsError::StateMismatch);
                }
            }
        }

        // 0x hex data
        let data = log_obj
            .get("data")
            .and_then(Value::as_str)
            .ok_or(AtsError::StateMismatch)?;
        if !data.starts_with("0x") || !data[2..].chars().all(|c| c.is_ascii_hexdigit()) {
            return Err(AtsError::StateMismatch);
        }

        // topics array of 66-char hashes
        let topics = log_obj
            .get("topics")
            .and_then(Value::as_array)
            .ok_or(AtsError::StateMismatch)?;
        for t in topics {
            let ts = t.as_str().ok_or(AtsError::StateMismatch)?;
            if ts.len() != 66
                || !ts.starts_with("0x")
                || !ts[2..].chars().all(|c| c.is_ascii_hexdigit())
            {
                return Err(AtsError::StateMismatch);
            }
        }

        // Match topics against request filter if specified
        if let Some(filter_obj) = filter {
            if let Some(req_topics) = filter_obj.get("topics").and_then(Value::as_array) {
                for (i, req_t) in req_topics.iter().enumerate() {
                    if req_t.is_null() {
                        continue;
                    }
                    if i >= topics.len() {
                        return Err(AtsError::StateMismatch);
                    }
                    let log_t_str = topics[i].as_str().ok_or(AtsError::StateMismatch)?;
                    let matches_t = match req_t {
                        Value::String(s) => log_t_str.eq_ignore_ascii_case(s),
                        Value::Array(arr) => arr.iter().any(|item| {
                            item.as_str()
                                .map(|s| log_t_str.eq_ignore_ascii_case(s))
                                .unwrap_or(false)
                        }),
                        _ => false,
                    };
                    if !matches_t {
                        return Err(AtsError::StateMismatch);
                    }
                }
            }
        }

        // removed boolean false for evidentiary logs: reject absent, malformed, or true
        match log_obj.get("removed") {
            Some(Value::Bool(false)) => {}
            _ => return Err(AtsError::StateMismatch),
        }
    }

    Ok(())
}
