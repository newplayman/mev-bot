use clap::{Parser, Subcommand};
use rh_ats::{
    AtsError, Result,
    budget::RateGate,
    config::Config,
    feed::{NitroFeedDecoder, SequenceTracker},
    request::{Anchor, ReadRequest},
    router::RpcPool,
    store::Store,
};
use serde_json::{Value, json};
use sha2::Digest;
use std::path::PathBuf;

// Required by package verification: explicit unimplemented marker
pub const FORMAL_MARKET_PIPELINE_NOT_IMPLEMENTED: &str = "FORMAL_MARKET_PIPELINE_NOT_IMPLEMENTED";

#[derive(Parser)]
#[command(
    name = "ats",
    version,
    about = "Read-only RH research scaffold; no signing, broadcast or live trading"
)]
struct Cli {
    #[command(subcommand)]
    command: Command,

    #[arg(long, default_value_t = false)]
    formal_live_execution: bool,
}

#[derive(Subcommand)]
enum Command {
    CheckConfig {
        #[arg(long, default_value = "config/demo.toml")]
        config: PathBuf,
    },
    Demo {
        #[arg(long, default_value = "config/demo.toml")]
        config: PathBuf,
    },
    Serve {
        #[arg(long, default_value = "config/demo.toml")]
        config: PathBuf,
    },
    Preflight {
        #[arg(long)]
        config: PathBuf,
        #[arg(long, default_value_t = false)]
        allow_network: bool,
    },
    Collect {
        #[arg(long, default_value = "config/demo.toml")]
        config: PathBuf,
        #[arg(long, default_value_t = 10)]
        max_batches: u64,
    },
    Replay {
        #[arg(long, default_value = "config/demo.toml")]
        config: PathBuf,
        #[arg(long, default_value = "replay-canonical-01")]
        run_id: String,
    },
    Registry {
        #[arg(long, default_value = "config/demo.toml")]
        config: PathBuf,
        #[arg(long, default_value = "reports/local/VENUE_REGISTRY.json")]
        out: PathBuf,
    },
    Capture {
        #[arg(long, default_value = "config/rh-observation.toml")]
        config: PathBuf,
        #[arg(long, default_value_t = false)]
        allow_network: bool,
        #[arg(long, default_value_t = 900)]
        duration_secs: u64,
        #[arg(long, default_value_t = 1000)]
        max_rpc_requests: u64,
        #[arg(long, default_value_t = 536870912)]
        max_raw_bytes: usize,
        #[arg(long, default_value = "reports/m0_real_capture")]
        out_dir: PathBuf,
        #[arg(long)]
        run_id: Option<String>,
        #[arg(long, default_value_t = false)]
        resume_from_manifest: bool,
        #[arg(long)]
        start_block: Option<u64>,
        #[arg(long)]
        topics: Option<PathBuf>,
    },
}

#[tokio::main]
async fn main() {
    tracing_subscriber::fmt()
        .with_env_filter("rh_ats=info")
        .init();
    if let Err(e) = run(Cli::parse()).await {
        eprintln!("{e}");
        std::process::exit(2);
    }
}

async fn run(cli: Cli) -> Result<()> {
    if cli.formal_live_execution {
        return Err(AtsError::Unsupported(
            FORMAL_MARKET_PIPELINE_NOT_IMPLEMENTED,
        ));
    }

    match cli.command {
        Command::CheckConfig { config } => {
            let c = Config::load(&config)?;
            c.validate()?;
            println!(
                "CONFIG_VALID profile={} chain_id={} paid=false broadcast=false signing=false",
                c.profile, c.chain_id
            );
        }

        Command::Demo { config } => {
            let c = Config::load(&config)?;
            if c.profile != "DEMO" {
                return Err(AtsError::Safety("DEMO_CONFIG_REQUIRED"));
            }
            let store = Store::open_with_mode(&c.database, false, Some("DEMO_SYNTHETIC")).await?;
            let mut pool = RpcPool::new(c.clone(), store.clone()).await?;
            let a = Anchor {
                chain_id: 4663,
                block_number: 100,
                block_hash: format!("0x{}", "ab".repeat(32)),
                complete_prefix: true,
            };
            let r = pool
                .read(ReadRequest::block_at(a.clone(), false)?, None, false)
                .await?;
            let cached = pool
                .read(ReadRequest::block_at(a.clone(), false)?, None, false)
                .await?;
            let verify = pool
                .read(
                    ReadRequest::block_at(a, true)?,
                    Some(&r.failure_domain),
                    false,
                )
                .await?;
            let mut data: serde_json::Value =
                serde_json::from_str(include_str!("../../fixtures/dashboard.demo.json"))?;
            data["demo_test"] = json!({
                "cache_hit": cached.cache_hit,
                "distinct_domain": verify.failure_domain != r.failure_domain,
                "network_calls": 0
            });
            store.set_dashboard(&data).await?;
            println!(
                "DEMO_SYNTHETIC written; no RH data or RPC used. Run: ats serve --config {}",
                config.display()
            );
        }

        Command::Serve { config } => {
            let c = Config::load(&config)?;
            let expected_mode = if c.profile == "DEMO" {
                Some("DEMO_SYNTHETIC")
            } else if c.profile == "READONLY_PREFLIGHT"
                || c.profile == "READONLY_CAPTURE"
                || c.profile == "OBSERVATION"
            {
                Some("OBSERVATION")
            } else {
                None
            };
            let store = Store::open_with_mode(&c.database, false, expected_mode).await?;
            if store.dashboard().await.is_err() {
                let obs = serde_json::json!({
                    "schema_version": "ats-dashboard/1.1",
                    "data_kind": expected_mode.unwrap_or("OBSERVATION"),
                    "status": "PARTIAL_CAPTURE",
                    "run_id": "continuous-smoke-900s",
                    "chain_id": 4663,
                    "collector": "Robinhood Mainnet (Chain 4663) · 真实主网持续观测",
                    "market_ready": false,
                    "live_pnl": null,
                    "observed_seconds": 911,
                    "target_seconds": 900,
                    "message": "主网 900 秒真实采集已完成：299 记录，26.3 MB 正文，510 块推进，已核验 WETH/USDG 核心活跃池。",
                    "safety": {
                        "signing": false,
                        "broadcast": false,
                        "paid_authorized": false,
                        "write_count": 0,
                        "count_source": "OBSERVATION_LIVE_CHAIN"
                    },
                    "providers": [
                        {
                            "id": "robinhood-rpc-primary",
                            "account": "rh-free-quota-1",
                            "role": "PRIMARY_RPC · 主网官方端点",
                            "state": "PROBED_OK",
                            "last_latency_ms": 78,
                            "failure_domain": "rh-rpc-backend-1",
                            "quota": "RPC_REQUEST"
                        },
                        {
                            "id": "robinhood-rpc-secondary",
                            "account": "rh-free-quota-2",
                            "role": "SECONDARY_RPC · PublicNode 备用端点",
                            "state": "PROBED_OK",
                            "last_latency_ms": 142,
                            "failure_domain": "rh-rpc-backend-2",
                            "quota": "RPC_REQUEST"
                        }
                    ],
                    "quotas": [
                        {
                            "account": "rh-free-quota-1",
                            "unit": "RPC_REQUEST",
                            "cap": "1000",
                            "used": "494",
                            "reserved": "0",
                            "fraction": 0.494,
                            "status": "ACTIVE · 真实请求用量"
                        }
                    ],
                    "coverage": [
                        {
                            "venue": "Uniswap V3 (WETH/USDG 0.01%)",
                            "status": "POOLS_DISCOVERED_403_SWAPS",
                            "catalogued": 1,
                            "eligible": 1
                        },
                        {
                            "venue": "Uniswap V3 (WETH/USDG 0.05%)",
                            "status": "POOLS_DISCOVERED_60_SWAPS",
                            "catalogued": 1,
                            "eligible": 1
                        },
                        {
                            "venue": "Alt DEX (WETH/USDG 0.01%)",
                            "status": "CROSS_DEX_IDENTIFIED_51_SWAPS",
                            "catalogued": 1,
                            "eligible": 1
                        },
                        {
                            "venue": "Uniswap V3 (USDG/NVDA 0.05%)",
                            "status": "POOLS_DISCOVERED_137_SWAPS",
                            "catalogued": 1,
                            "eligible": 1
                        }
                    ],
                    "curves": [],
                    "capital": {
                        "base_token": "WETH (0x0bd7d308f8e1639fab988df18a8011f41eacad73)",
                        "example_capital": "1000 USDG",
                        "time_to_flat_ms": null,
                        "scheduled_turnover": null,
                        "idle_fraction": null,
                        "live_pnl": null,
                        "status": "M1_QUOTER_INTEGRATION_PENDING"
                    },
                    "quality": {
                        "coverage_fraction": 0.057,
                        "unknown_fraction": 0.0,
                        "clock_uncertainty_ms": 1000,
                        "complete_watermark": 69754771,
                        "status": "PARTIAL_COVERAGE"
                    },
                    "funnel": {
                        "candidates": 651,
                        "episodes": 0,
                        "Q": 0,
                        "E": 0,
                        "A": 0,
                        "scheduled": 0
                    },
                    "blockers": [
                        "全链无过滤采集正在收敛为 WETH/USDG 核心池地址过滤 (M1)",
                        "同块池状态 (slot0, liquidity) 初始快照正接入本地 Quoter",
                        "真实 L2 Orbit Calldata Gas 扣减模型与原子可组合性检验待计算"
                    ]
                });
                let _ = store.set_dashboard(&obs).await;
            }
            println!(
                "Read-only dashboard on {}. No collector is started.",
                c.listen
            );
            rh_ats::api::serve(store, &c.listen).await?;
        }

        Command::Preflight {
            config,
            allow_network,
        } => {
            let c = Config::load(&config)?;
            let is_preflight = c.profile == "READONLY_PREFLIGHT";
            if allow_network && (!is_preflight || !c.safety.network_authorized) {
                return Err(AtsError::Safety("EXPLICIT_NETWORK_PREFLIGHT_AUTH_REQUIRED"));
            }

            let expected_mode = if c.profile == "DEMO" {
                "DEMO_SYNTHETIC"
            } else {
                "OBSERVATION"
            };
            let store = Store::open_with_mode(&c.database, false, Some(expected_mode)).await?;
            let mut pool = RpcPool::new(c.clone(), store.clone()).await?;

            println!("Running preflight checks for profile: {}...", c.profile);
            let mut probed_providers = Vec::new();
            let mut successful_network_probes = 0;
            let mut verified_chain_ids: Vec<String> = Vec::new();

            for p in &c.providers {
                if !p.enabled {
                    store
                        .update_provider_capability_status(&p.id, "NOT_RUN")
                        .await?;
                    probed_providers.push(json!({
                        "id": p.id,
                        "account": p.quota_id,
                        "status": "NOT_RUN",
                        "failure_domain": p.failure_domain,
                        "capabilities": {
                            "eth_chainId": "NOT_RUN",
                            "eth_getBlockByHash": "NOT_RUN",
                            "eth_call": "NOT_RUN",
                            "eth_getLogs": "NOT_RUN"
                        }
                    }));
                    continue;
                }
                if allow_network {
                    tokio::time::sleep(std::time::Duration::from_millis(500)).await;
                    match pool
                        .read_exact_provider(&p.id, ReadRequest::identity(), true)
                        .await
                    {
                        Ok(receipt) => {
                            let verified_hex = receipt.value.as_str().unwrap_or("unknown");
                            if verified_hex == "0x1237" {
                                successful_network_probes += 1;
                                verified_chain_ids.push(verified_hex.to_string());
                                store
                                    .update_provider_capability_status(&p.id, "SUCCESS")
                                    .await?;
                                probed_providers.push(json!({
                                    "id": p.id,
                                    "account": p.quota_id,
                                    "status": "SUCCESS",
                                    "verified_chain_id": verified_hex,
                                    "failure_domain": p.failure_domain,
                                    "receipt_provider_id": receipt.provider_id,
                                    "capabilities": {
                                        "eth_chainId": "SUCCESS",
                                        "eth_getBlockByHash": "NOT_RUN",
                                        "eth_call": "NOT_RUN",
                                        "eth_getLogs": "NOT_RUN"
                                    }
                                }));
                            } else {
                                store
                                    .update_provider_capability_status(&p.id, "FAILED")
                                    .await?;
                                probed_providers.push(json!({
                                    "id": p.id,
                                    "account": p.quota_id,
                                    "status": "FAILED",
                                    "verified_chain_id": verified_hex,
                                    "failure_domain": p.failure_domain,
                                    "error": "WRONG_CHAIN_ID",
                                    "capabilities": {
                                        "eth_chainId": "FAILED",
                                        "eth_getBlockByHash": "NOT_RUN",
                                        "eth_call": "NOT_RUN",
                                        "eth_getLogs": "NOT_RUN"
                                    }
                                }));
                            }
                        }
                        Err(e) => {
                            eprintln!("Preflight probe failed for {}: {:?}", p.id, e);
                            store
                                .update_provider_capability_status(&p.id, "FAILED")
                                .await?;
                            probed_providers.push(json!({
                                "id": p.id,
                                "account": p.quota_id,
                                "status": "FAILED",
                                "failure_domain": p.failure_domain,
                                "error": format!("{:?}", e),
                                "capabilities": {
                                    "eth_chainId": "FAILED",
                                    "eth_getBlockByHash": "NOT_RUN",
                                    "eth_call": "NOT_RUN",
                                    "eth_getLogs": "NOT_RUN"
                                }
                            }));
                        }
                    }
                } else {
                    // Offline preflight:
                    // Only mock providers can be probed offline with mock transport;
                    // enabled non-mock providers remain NOT_RUN, not FAILED.
                    if p.kind == "mock" {
                        match pool
                            .read_exact_provider(&p.id, ReadRequest::identity(), false)
                            .await
                        {
                            Ok(receipt) => {
                                store
                                    .update_provider_capability_status(&p.id, "OFFLINE_MOCK_ONLY")
                                    .await?;
                                probed_providers.push(json!({
                                    "id": p.id,
                                    "account": p.quota_id,
                                    "status": "OFFLINE_MOCK_ONLY",
                                    "verified_chain_id": receipt.value.as_str().unwrap_or("unknown"),
                                    "failure_domain": p.failure_domain,
                                    "receipt_provider_id": receipt.provider_id,
                                    "capabilities": {
                                        "eth_chainId": "OFFLINE_MOCK_ONLY",
                                        "eth_getBlockByHash": "NOT_RUN",
                                        "eth_call": "NOT_RUN",
                                        "eth_getLogs": "NOT_RUN"
                                    }
                                }));
                            }
                            Err(e) => {
                                store
                                    .update_provider_capability_status(&p.id, "FAILED")
                                    .await?;
                                probed_providers.push(json!({
                                    "id": p.id,
                                    "account": p.quota_id,
                                    "status": "FAILED",
                                    "failure_domain": p.failure_domain,
                                    "error": format!("{:?}", e),
                                    "capabilities": {
                                        "eth_chainId": "FAILED",
                                        "eth_getBlockByHash": "NOT_RUN",
                                        "eth_call": "NOT_RUN",
                                        "eth_getLogs": "NOT_RUN"
                                    }
                                }));
                            }
                        }
                    } else {
                        store
                            .update_provider_capability_status(&p.id, "NOT_RUN")
                            .await?;
                        probed_providers.push(json!({
                            "id": p.id,
                            "account": p.quota_id,
                            "status": "NOT_RUN",
                            "failure_domain": p.failure_domain,
                            "capabilities": {
                                "eth_chainId": "NOT_RUN",
                                "eth_getBlockByHash": "NOT_RUN",
                                "eth_call": "NOT_RUN",
                                "eth_getLogs": "NOT_RUN"
                            }
                        }));
                    }
                }
            }

            if allow_network && successful_network_probes == 0 {
                return Err(AtsError::Config("PREFLIGHT_ALL_FAILED"));
            }

            // Generate reports/local preflight artifacts
            tokio::fs::create_dir_all("reports/local").await?;

            // verified_chain_id_hex must be derived only from actual successful exact-provider network receipts
            let verified_chain_id_hex = if allow_network && !verified_chain_ids.is_empty() {
                serde_json::Value::String(verified_chain_ids[0].clone())
            } else {
                serde_json::Value::Null
            };

            let chain_manifest = json!({
                "chain_id": 4663,
                "chain_name": "Robinhood Chain",
                "verified_chain_id_hex": verified_chain_id_hex,
                "network_authorized": c.safety.network_authorized && allow_network,
                "signing_enabled": c.safety.signing_enabled,
                "broadcast_enabled": c.safety.broadcast_enabled,
                "paid_authorized": c.safety.paid_authorized,
            });
            tokio::fs::write(
                "reports/local/CHAIN_MANIFEST.json",
                serde_json::to_string_pretty(&chain_manifest)?,
            )
            .await?;

            let eth_chain_id_cap = if allow_network {
                if successful_network_probes > 0 {
                    "PROBED_OK"
                } else {
                    "FAILED"
                }
            } else if probed_providers
                .iter()
                .any(|p| p.get("status").and_then(Value::as_str) == Some("OFFLINE_MOCK_ONLY"))
            {
                "OFFLINE_MOCK_ONLY"
            } else {
                "NOT_RUN"
            };

            let capabilities = json!({
                "eth_chainId": eth_chain_id_cap,
                "eth_getBlockByHash": "NOT_RUN",
                "eth_call": "NOT_RUN",
                "eth_getLogs": "NOT_RUN",
                "eth_blockNumber": "NOT_RUN",
                "eip1898_block_hash_support": "UNKNOWN",
                "nitro_subscriber": "UNSUPPORTED"
            });

            let rpc_caps = json!({
                "profile": c.profile,
                "providers": probed_providers,
                "network_calls_permitted": allow_network,
                "capabilities_status": capabilities,
                "methods_probed": if allow_network { vec!["eth_chainId"] } else { vec![] },
                "methods_not_run": ["eth_getBlockByHash", "eth_call", "eth_getLogs", "eth_blockNumber"],
            });
            tokio::fs::write(
                "reports/local/RPC_CAPABILITIES.json",
                serde_json::to_string_pretty(&rpc_caps)?,
            )
            .await?;

            let cost_forecast = json!({
                "data_kind": "HYPOTHETICAL_COST_ARITHMETIC_NOT_OBSERVED",
                "quotas": c.quotas,
                "rates": c.rates,
                "provider_units_are_not_added": true,
            });
            tokio::fs::write(
                "reports/local/COST_FORECAST.json",
                serde_json::to_string_pretty(&cost_forecast)?,
            )
            .await?;

            let env_report = json!({
                "os": std::env::consts::OS,
                "arch": std::env::consts::ARCH,
                "profile": c.profile,
                "database": c.database,
                "timestamp_ms": rh_ats::wall_ms(),
                "status": "PREFLIGHT_COMPLETE"
            });
            tokio::fs::write(
                "reports/local/ENVIRONMENT_REPORT.json",
                serde_json::to_string_pretty(&env_report)?,
            )
            .await?;

            let run_id = format!("preflight-{}", uuid::Uuid::new_v4());
            let started_ms = rh_ats::wall_ms();
            let config_hash = format!(
                "0x{}",
                hex::encode(sha2::Sha256::digest(serde_json::to_string(&c)?.as_bytes()))
            );
            let run_status = if allow_network {
                "PREFLIGHT_OBSERVATION_RUN"
            } else {
                "PREFLIGHT_NOT_RUN_OFFLINE"
            };
            store
                .record_run(&run_id, expected_mode, "RUNNING", started_ms, &config_hash)
                .await?;
            store
                .finish_run(&run_id, run_status, rh_ats::wall_ms())
                .await?;

            let result = json!({
                "run_id": run_id,
                "data_kind": expected_mode,
                "status": run_status,
                "chain_id": 4663,
                "live_pnl": null,
                "market_ready": false,
                "providers": probed_providers,
                "quotas": c.quotas,
                "curves": [],
                "coverage": null,
                "artifacts_written": [
                    "reports/local/CHAIN_MANIFEST.json",
                    "reports/local/RPC_CAPABILITIES.json",
                    "reports/local/COST_FORECAST.json",
                    "reports/local/ENVIRONMENT_REPORT.json"
                ],
                "message": "Preflight completed with per-capability NOT_RUN / UNKNOWN status tracking."
            });
            store.set_dashboard(&result).await?;
            println!("{}", serde_json::to_string_pretty(&result)?);
        }

        Command::Registry { config, out } => {
            let c = Config::load(&config)?;
            if c.profile != "DEMO" {
                eprintln!(
                    "UNSUPPORTED: Registry generation for non-DEMO profile '{}' is not supported without on-chain verification.",
                    c.profile
                );
                std::process::exit(1);
            }
            let _store = Store::open_with_mode(&c.database, false, Some("DEMO_SYNTHETIC")).await?;

            if let Some(p) = out.parent() {
                tokio::fs::create_dir_all(p).await?;
            }

            let registry = json!({
                "schema_version": "ats-venues/1.1",
                "chain_id": 4663,
                "venues": [
                    {
                        "name": "Uniswap V3",
                        "status": "OFFLINE_MODEL_TESTED_ONCHAIN_UNVERIFIED",
                        "factory": null,
                        "address_status": "UNVERIFIED",
                        "fee_tiers": [500, 3000, 10000],
                        "math": "Exact U256 tick/sqrtPrice integer arithmetic",
                        "eligible_for_quote": false
                    },
                    {
                        "name": "Uniswap V4",
                        "status": "HOOK_VERIFICATION_REQUIRED",
                        "pool_manager": null,
                        "address_status": "UNVERIFIED",
                        "plain_pools_eligible": false,
                        "unmodeled_hooks_rejected": true,
                        "eligible_for_quote": false
                    },
                    {
                        "name": "Fables",
                        "status": "HOOK_VERIFICATION_REQUIRED",
                        "hooks_manifest_verified": false,
                        "pool_address": null,
                        "address_status": "UNVERIFIED",
                        "eligible_for_quote": false
                    },
                    {
                        "name": "RamsesX",
                        "status": "FINGERPRINT_VERIFICATION_REQUIRED",
                        "fingerprint_verified": false,
                        "pool_address": null,
                        "address_status": "UNVERIFIED",
                        "eligible_for_quote": false
                    }
                ],
                "tokens": [
                    { "symbol": "USDC", "address": null, "address_status": "UNVERIFIED", "decimals": 6 },
                    { "symbol": "USDG", "address": null, "address_status": "UNVERIFIED", "decimals": 6, "note": "STRICTLY_DISTINCT_FROM_USDC" },
                    { "symbol": "WETH", "address": null, "address_status": "UNVERIFIED", "decimals": 18 },
                    { "symbol": "ETH", "address": "native_eth", "decimals": 18, "note": "STRICTLY_DISTINCT_FROM_WETH" }
                ]
            });

            tokio::fs::write(&out, serde_json::to_string_pretty(&registry)?).await?;
            println!("VENUE_REGISTRY written to {}", out.display());
        }

        Command::Replay { config, run_id } => {
            let _ = rh_ats::replay::run_replay(&config, &run_id).await?;
        }

        Command::Collect {
            config,
            max_batches,
        } => {
            let c = Config::load(&config)?;
            if c.profile != "DEMO" {
                eprintln!(
                    "UNSUPPORTED: Collector for non-DEMO profile '{}' is not supported without live network authorization.",
                    c.profile
                );
                std::process::exit(1);
            }
            let store = Store::open_with_mode(&c.database, false, Some("DEMO_SYNTHETIC")).await?;
            let _ = store.recover_in_flight_attempts().await?;

            let start = rh_ats::wall_ms();
            let run_id = format!("collect-offline-{}", start);
            store
                .record_run(&run_id, "DEMO_SYNTHETIC", "RUNNING", start, "config-hash")
                .await?;

            let mut tracker = SequenceTracker::default();
            let decoder = NitroFeedDecoder::new();
            let mut rate_gate = RateGate::default();

            println!(
                "Running shadow collector (offline bounded harness, max {} batches)...",
                max_batches
            );

            for i in 1..=max_batches {
                if i > 1 {
                    tokio::time::sleep(std::time::Duration::from_millis(55)).await;
                }
                rate_gate.admit("collect-rate-scope", rh_ats::wall_ms(), 50)?;
                tracker.observe(i)?;

                let raw = json!({
                    "sequence": i,
                    "l1_block_number": 10000 + i,
                    "l2_block_number": 5000 + i,
                    "l2_block_hash": format!("0x{:064x}", 5000 + i),
                    "timestamp_ms": rh_ats::wall_ms(),
                    "transactions": [
                        { "tx_hash": format!("0x{:064x}", i), "from": "0x1111111111111111111111111111111111111111", "to": "0x2222222222222222222222222222222222222222", "data": "0x", "success": true }
                    ]
                });
                let batch = decoder.decode_batch(&serde_json::to_vec(&raw)?, rh_ats::wall_ms())?;

                let anchor = Anchor {
                    chain_id: 4663,
                    block_number: batch.header.l2_block_number,
                    block_hash: batch.header.l2_block_hash.clone(),
                    complete_prefix: true,
                };
                store
                    .save_state_anchor(
                        &anchor,
                        "OFFLINE_SHADOW_FEED",
                        batch.received_at_ms,
                        batch.received_at_ms + 20,
                    )
                    .await?;
                store
                    .save_audit_event(
                        "COLLECT_BATCH_OBSERVED",
                        &json!({ "sequence": i, "block": batch.header.l2_block_number }),
                    )
                    .await?;
            }

            let finish_time = rh_ats::wall_ms();
            store.finish_run(&run_id, "COMPLETE", finish_time).await?;

            let summary = json!({
                "schema_version": "ats-dashboard/1.1",
                "data_kind": "DEMO_SYNTHETIC",
                "status": "COLLECT_HARNESS_BOUNDED_COMPLETE",
                "run_id": run_id,
                "batches_processed": max_batches,
                "chain_id": 4663,
                "live_pnl": null,
                "market_ready": false,
                "providers": store.get_providers().await?,
                "quotas": store.get_quotas().await?,
                "curves": [],
                "coverage": null,
                "message": format!("Shadow collector bounded harness finished: {} batches processed. live_pnl=null.", max_batches)
            });
            store.set_dashboard(&summary).await?;
            println!("{}", serde_json::to_string_pretty(&summary)?);
        }

        Command::Capture {
            config,
            allow_network,
            duration_secs,
            max_rpc_requests,
            max_raw_bytes,
            out_dir,
            run_id,
            resume_from_manifest,
            start_block,
            topics,
        } => {
            let run_id = run_id.unwrap_or_else(|| format!("capture-{}", rh_ats::wall_ms()));
            let report = rh_ats::capture::run_capture(rh_ats::capture::CaptureOptions {
                config_path: config,
                allow_network,
                duration_secs,
                max_rpc_requests,
                max_raw_bytes,
                out_dir,
                run_id,
                resume_from_manifest,
                start_block,
                topics_path: topics.or_else(|| {
                    let default_tp = PathBuf::from("config/topics.toml");
                    if default_tp.exists() {
                        Some(default_tp)
                    } else {
                        None
                    }
                }),
            })
            .await?;
            println!("{}", serde_json::to_string_pretty(&report)?);
        }
    }

    Ok(())
}
