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

#[derive(Debug)]
pub(crate) struct RawTransportResponse {
    pub http_status: u16,
    pub bytes: Vec<u8>,
    pub parsed_result: std::result::Result<serde_json::Value, crate::AtsError>,
}

impl Clone for RawTransportResponse {
    fn clone(&self) -> Self {
        Self {
            http_status: self.http_status,
            bytes: self.bytes.clone(),
            parsed_result: match &self.parsed_result {
                Ok(v) => Ok(v.clone()),
                Err(e) => Err(match e {
                    AtsError::Safety(s) => AtsError::Safety(s),
                    AtsError::Config(s) => AtsError::Config(s),
                    AtsError::Budget => AtsError::Budget,
                    AtsError::RateLimited => AtsError::RateLimited,
                    AtsError::NoProvider => AtsError::NoProvider,
                    AtsError::StateMismatch => AtsError::StateMismatch,
                    AtsError::Unsupported(s) => AtsError::Unsupported(s),
                    AtsError::Transport {
                        code,
                        retry_after_ms,
                    } => AtsError::Transport {
                        code,
                        retry_after_ms: *retry_after_ms,
                    },
                    AtsError::Storage(_) => AtsError::Safety("STORAGE_FAILURE_CLONED"),
                    AtsError::Migration(_) => AtsError::Safety("MIGRATION_FAILURE_CLONED"),
                    AtsError::Io(err) => {
                        AtsError::Io(std::io::Error::new(err.kind(), err.to_string()))
                    }
                    AtsError::Json(_) => AtsError::Config("JSON_CLONED"),
                }),
            },
        }
    }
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
    let envelope = send_raw_envelope(provider, request, max_bytes, allow_network).await?;
    Ok((envelope.parsed_result?, envelope.bytes))
}

pub(crate) async fn send_raw_envelope(
    provider: &Provider,
    request: &ReadRequest,
    max_bytes: usize,
    allow_network: bool,
) -> Result<RawTransportResponse> {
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
        return Ok(RawTransportResponse {
            http_status: 200,
            bytes,
            parsed_result: Ok(result),
        });
    }

    if !allow_network {
        return Err(AtsError::Safety("SCAFFOLD_NETWORK_PREFLIGHT_IDENTITY_ONLY"));
    }

    let raw_url = std::env::var(&provider.endpoint_env)
        .ok()
        .or_else(|| {
            if provider.endpoint_env.starts_with("http://")
                || provider.endpoint_env.starts_with("https://")
            {
                Some(provider.endpoint_env.clone())
            } else {
                None
            }
        })
        .ok_or(AtsError::Config("ENDPOINT_ENV_MISSING"))?;
    let url = reqwest::Url::parse(&raw_url).map_err(|_| AtsError::Config("ENDPOINT_INVALID"))?;

    let is_loopback = url.scheme() == "http"
        && (url.host_str() == Some("127.0.0.1") || url.host_str() == Some("localhost"));

    let scheme_ok = if is_loopback {
        url.scheme() == "http"
    } else {
        url.scheme() == "https"
    };

    if !scheme_ok
        || url.host_str() != Some(provider.allowed_host.as_str())
        || !url.username().is_empty()
        || url.password().is_some()
        || url.fragment().is_some()
    {
        return Err(AtsError::Safety("ENDPOINT_HOST_OR_SCHEME"));
    }

    let client = get_shared_client()?;
    let result = tokio::time::timeout(std::time::Duration::from_secs(25), async {
        let mut response = client
            .post(url)
            .json(&request.payload())
            .send()
            .await
            .map_err(|_| AtsError::Transport {
                code: "CONNECT_OR_TIMEOUT",
                retry_after_ms: 1000,
            })?;

        let status = response.status().as_u16();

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

        if status == 429 {
            let delay = response
                .headers()
                .get("retry-after")
                .and_then(|v| v.to_str().ok())
                .map(parse_retry_after)
                .unwrap_or(30_000);
            return Ok(RawTransportResponse {
                http_status: status,
                bytes,
                parsed_result: Err(AtsError::Transport {
                    code: "HTTP_429",
                    retry_after_ms: delay,
                }),
            });
        }

        if matches!(status, 401 | 403) {
            return Ok(RawTransportResponse {
                http_status: status,
                bytes,
                parsed_result: Err(AtsError::Transport {
                    code: "ACCESS_DENIED",
                    retry_after_ms: 86_400_000,
                }),
            });
        }

        if !response.status().is_success() {
            return Ok(RawTransportResponse {
                http_status: status,
                bytes,
                parsed_result: Err(AtsError::Transport {
                    code: "HTTP_ERROR",
                    retry_after_ms: 1000,
                }),
            });
        }

        let envelope: Value = match serde_json::from_slice(&bytes) {
            Ok(v) => v,
            Err(e) => {
                return Ok(RawTransportResponse {
                    http_status: status,
                    bytes,
                    parsed_result: Err(AtsError::Json(e)),
                });
            }
        };

        if envelope.get("error").is_some() {
            return Ok(RawTransportResponse {
                http_status: status,
                bytes,
                parsed_result: Err(AtsError::Transport {
                    code: "RPC_ERROR",
                    retry_after_ms: 1000,
                }),
            });
        }

        if envelope.get("jsonrpc") != Some(&json!("2.0")) || envelope.get("id") != Some(&json!(1)) {
            return Ok(RawTransportResponse {
                http_status: status,
                bytes,
                parsed_result: Err(AtsError::Safety("RPC_RESPONSE_ENVELOPE")),
            });
        }

        let parsed_result = envelope.get("result").cloned().ok_or(AtsError::Transport {
            code: "MISSING_RESULT",
            retry_after_ms: 1000,
        });

        Ok(RawTransportResponse {
            http_status: status,
            bytes,
            parsed_result,
        })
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

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::Provider;

    #[tokio::test]
    async fn test_send_raw_envelope_mock() {
        let provider = Provider {
            id: "test-mock".to_string(),
            kind: "mock".to_string(),
            enabled: true,
            paid: false,
            endpoint_env: "TEST_ENV".to_string(),
            allowed_host: "127.0.0.1".to_string(),
            quota_id: "free".to_string(),
            rate_id: "rate-1".to_string(),
            failure_domain: "mock-domain".to_string(),
            capabilities: vec!["identity".to_string()],
            method_micro_units: std::collections::BTreeMap::new(),
            max_logs_blocks: 10,
        };

        let req = ReadRequest::identity();
        let env = send_raw_envelope(&provider, &req, 1024 * 1024, false)
            .await
            .expect("mock envelope should succeed");

        assert_eq!(env.http_status, 200);
        assert!(!env.bytes.is_empty());
        let val = env.parsed_result.expect("mock result should be Ok");
        assert_eq!(val.as_str().unwrap(), "0x1237");

        let (res_val, res_bytes) = send_raw(&provider, &req, 1024 * 1024, false)
            .await
            .expect("send_raw should succeed");
        assert_eq!(res_val.as_str().unwrap(), "0x1237");
        assert_eq!(res_bytes, env.bytes);
    }
}
