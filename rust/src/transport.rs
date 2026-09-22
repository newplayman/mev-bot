use crate::{AtsError, Result, config::Provider, request::ReadRequest};
use serde_json::{Value, json};
use std::sync::OnceLock;

static SHARED_CLIENT: OnceLock<reqwest::Client> = OnceLock::new();

fn get_shared_client() -> Result<&'static reqwest::Client> {
    Ok(SHARED_CLIENT.get_or_init(|| {
        reqwest::Client::builder()
            .redirect(reqwest::redirect::Policy::none())
            .timeout(std::time::Duration::from_secs(5))
            .pool_idle_timeout(std::time::Duration::from_secs(30))
            .build()
            .unwrap_or_else(|_| reqwest::Client::new())
    }))
}

pub(crate) async fn send(
    provider: &Provider,
    request: &ReadRequest,
    max_bytes: usize,
    allow_network: bool,
) -> Result<(Value, usize)> {
    let (value, bytes) = send_raw(provider, request, max_bytes, allow_network).await?;
    Ok((value, bytes.len()))
}

pub(crate) async fn send_raw(
    provider: &Provider,
    request: &ReadRequest,
    max_bytes: usize,
    allow_network: bool,
) -> Result<(Value, Vec<u8>)> {
    if provider.kind == "mock" {
        let result = match request.method() {
            "eth_chainId" => {
                if provider.id.ends_with("-wrong-chain") || provider.id.contains("wrong_chain") {
                    json!("0x1")
                } else if provider.id.ends_with("-fail") || provider.id.contains("failure") {
                    return Err(AtsError::Transport {
                        code: "MOCK_TRANSPORT_FAILURE",
                        retry_after_ms: 5000,
                    });
                } else {
                    json!("0x1237")
                }
            }
            "eth_blockNumber" => json!("0x64"),
            "eth_getBlockByHash" => {
                let a = request.anchor.as_ref().ok_or(AtsError::StateMismatch)?;
                json!({"hash": a.block_hash, "number": format!("0x{:x}", a.block_number), "transactions": []})
            }
            "eth_getLogs" => {
                let filter = request.params.get(0).and_then(Value::as_object);
                if let Some(a) = &request.anchor {
                    if a.block_hash.starts_with("0xfa117") {
                        json!([{
                            "address": "0x1111111111111111111111111111111111111111",
                            "blockHash": "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                            "blockNumber": "0xc9",
                            "data": "0x",
                            "logIndex": "0x0",
                            "topics": [],
                            "removed": false
                        }])
                    } else {
                        json!([{
                            "address": "0x1111111111111111111111111111111111111111",
                            "blockHash": a.block_hash,
                            "blockNumber": format!("0x{:x}", a.block_number),
                            "data": "0x",
                            "logIndex": "0x0",
                            "topics": [],
                            "removed": false
                        }])
                    }
                } else if let Some(f) = filter {
                    if let (Some(from_str), Some(to_str)) = (
                        f.get("fromBlock").and_then(Value::as_str),
                        f.get("toBlock").and_then(Value::as_str),
                    ) {
                        let from_b =
                            u64::from_str_radix(from_str.trim_start_matches("0x"), 16).unwrap_or(0);
                        let to_b =
                            u64::from_str_radix(to_str.trim_start_matches("0x"), 16).unwrap_or(0);
                        let mut logs = Vec::new();
                        for b in from_b..=to_b {
                            logs.push(json!({
                                "address": "0x1111111111111111111111111111111111111111",
                                "blockHash": format!("0x{:064x}", b),
                                "blockNumber": format!("0x{:x}", b),
                                "data": "0x",
                                "logIndex": "0x0",
                                "topics": [],
                                "removed": false
                            }));
                        }
                        Value::Array(logs)
                    } else {
                        json!([])
                    }
                } else {
                    json!([])
                }
            }
            "eth_call" => {
                // Return deterministic 32-byte response for simulated quoter/ERC20
                json!("0x000000000000000000000000000000000000000000000000000000001dcd6500")
            }
            _ => return Err(AtsError::Unsupported("MOCK_METHOD_UNSUPPORTED")),
        };
        let bytes = serde_json::to_vec(&result)?;
        return Ok((result, bytes));
    }

    if !allow_network {
        return Err(AtsError::Safety("SCAFFOLD_NETWORK_PREFLIGHT_IDENTITY_ONLY"));
    }

    let raw_url = std::env::var(&provider.endpoint_env)
        .map_err(|_| AtsError::Config("ENDPOINT_ENV_MISSING"))?;
    let url = reqwest::Url::parse(&raw_url).map_err(|_| AtsError::Config("ENDPOINT_INVALID"))?;
    if url.scheme() != "https"
        || url.host_str() != Some(provider.allowed_host.as_str())
        || !url.username().is_empty()
        || url.password().is_some()
        || url.fragment().is_some()
    {
        return Err(AtsError::Safety("ENDPOINT_HOST_OR_SCHEME"));
    }

    let client = get_shared_client()?;
    let result = tokio::time::timeout(std::time::Duration::from_secs(6), async {
        let mut response = client
            .post(url)
            .json(&request.payload())
            .send()
            .await
            .map_err(|_| AtsError::Transport {
                code: "CONNECT_OR_TIMEOUT",
                retry_after_ms: 1000,
            })?;
        if response.status().as_u16() == 429 {
            let delay = response
                .headers()
                .get("retry-after")
                .and_then(|v| v.to_str().ok())
                .map(parse_retry_after)
                .unwrap_or(30_000);
            return Err(AtsError::Transport {
                code: "HTTP_429",
                retry_after_ms: delay,
            });
        }
        if matches!(response.status().as_u16(), 401 | 403) {
            return Err(AtsError::Transport {
                code: "ACCESS_DENIED",
                retry_after_ms: 86_400_000,
            });
        }
        if !response.status().is_success() {
            return Err(AtsError::Transport {
                code: "HTTP_ERROR",
                retry_after_ms: 1000,
            });
        }
        if response
            .content_length()
            .is_some_and(|n| n > max_bytes as u64)
        {
            return Err(AtsError::Safety("BODY_LIMIT"));
        }
        let mut bytes = Vec::new();
        while let Some(chunk) = response.chunk().await.map_err(|_| AtsError::Transport {
            code: "BODY_READ",
            retry_after_ms: 1000,
        })? {
            if bytes.len().saturating_add(chunk.len()) > max_bytes {
                return Err(AtsError::Safety("BODY_LIMIT"));
            }
            bytes.extend_from_slice(&chunk);
        }
        let envelope: Value = serde_json::from_slice(&bytes)?;
        if envelope.get("error").is_some() {
            return Err(AtsError::Transport {
                code: "RPC_ERROR",
                retry_after_ms: 1000,
            });
        }
        if envelope.get("jsonrpc") != Some(&json!("2.0")) || envelope.get("id") != Some(&json!(1)) {
            return Err(AtsError::Safety("RPC_RESPONSE_ENVELOPE"));
        }
        let value = envelope.get("result").cloned().ok_or(AtsError::Transport {
            code: "MISSING_RESULT",
            retry_after_ms: 1000,
        })?;
        Ok((value, bytes))
    })
    .await;
    result.map_err(|_| AtsError::Transport {
        code: "TOTAL_TIMEOUT",
        retry_after_ms: 1000,
    })?
}

fn parse_retry_after(value: &str) -> u64 {
    if let Ok(seconds) = value.parse::<u64>() {
        return seconds.saturating_mul(1000);
    }
    httpdate::parse_http_date(value)
        .ok()
        .and_then(|t| t.duration_since(std::time::SystemTime::now()).ok())
        .map(|d| d.as_millis().try_into().unwrap_or(u64::MAX))
        .unwrap_or(30_000)
}
