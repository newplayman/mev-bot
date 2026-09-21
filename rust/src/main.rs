use clap::{Parser, Subcommand};
use rh_ats::{
    AtsError, Result,
    budget::RateGate,
    config::Config,
    evidence::{Knowledge, build_dual_curves},
    feed::{NitroFeedDecoder, SequenceTracker},
    models::{
        Amount, CycleRoute, SIZE_GRID, SwapHop, TokenId, UniswapV3Pool, get_sqrt_ratio_at_tick,
    },
    request::{Anchor, ReadRequest},
    router::RpcPool,
    scheduler::CapitalScheduler,
    store::Store,
};
use ruint::aliases::U256;
use serde_json::{Value, json};
use sha2::Digest;
use std::path::PathBuf;

// Required by package verification: explicit unimplemented marker
pub const FORMAL_MARKET_PIPELINE_NOT_IMPLEMENTED: &str = "FORMAL_MARKET_PIPELINE_NOT_IMPLEMENTED";

struct WindowCandidate {
    _sample_id: String,
    amount_in: Amount,
    amount_in_raw: String,
    amount_out_raw: String,
    net_profit: i128,
    received_at_ms: u64,
    anchor: Anchor,
    gap: bool,
}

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
            } else if c.profile == "READONLY_PREFLIGHT" {
                Some("OBSERVATION")
            } else {
                None
            };
            let store = Store::open_with_mode(&c.database, false, expected_mode).await?;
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
            let c = Config::load(&config)?;
            if c.profile != "DEMO" {
                eprintln!(
                    "UNSUPPORTED: Replay for non-DEMO profile '{}' is not supported without historical on-chain state.",
                    c.profile
                );
                std::process::exit(1);
            }
            let store = Store::open_with_mode(&c.database, false, Some("DEMO_SYNTHETIC")).await?;

            let replay_start_time = 1_700_000_200_000u64;
            store
                .record_run(
                    &run_id,
                    "DEMO_SYNTHETIC",
                    "RUNNING",
                    replay_start_time,
                    "cfg-hash-demo",
                )
                .await?;

            // Initialize token identities with explicit mock synthetic addresses
            let usdc = TokenId::new(4663, "0x1111111111111111111111111111111111111111")?;
            let weth = TokenId::new(4663, "0x2222222222222222222222222222222222222222")?;
            let token_b = TokenId::new(4663, "0x3333333333333333333333333333333333333333")?;

            // Sort tokens for pool initialization
            let (p1_t0, p1_t1) = if usdc < weth {
                (usdc.clone(), weth.clone())
            } else {
                (weth.clone(), usdc.clone())
            };
            let (p2_t0, p2_t1) = if weth < token_b {
                (weth.clone(), token_b.clone())
            } else {
                (token_b.clone(), weth.clone())
            };
            let (p3_t0, p3_t1) = if token_b < usdc {
                (token_b.clone(), usdc.clone())
            } else {
                (usdc.clone(), token_b.clone())
            };

            // Initialize 3 Uniswap V3 Pools with synthetic liquidity
            let mut pool1 = UniswapV3Pool::new(
                "0xaaaa11111111111111111111111111111111aaaa",
                p1_t0,
                p1_t1,
                500,
                10,
                U256::from(1) << 96,
                0,
                100_000_000_000_000,
                -887270,
                887270,
            )?;
            pool1.apply_mint_burn(-2000, 2000, 100_000_000_000_000)?;

            let mut pool2 = UniswapV3Pool::new(
                "0xbbbb22222222222222222222222222222222bbbb",
                p2_t0,
                p2_t1,
                3000,
                60,
                U256::from(1) << 96,
                0,
                100_000_000_000_000,
                -887270,
                887270,
            )?;
            pool2.apply_mint_burn(-2400, 2400, 100_000_000_000_000)?;

            let pool3_address = "0xcccc33333333333333333333333333333333cccc".to_string();

            // 3-hop cycle route: USDC -> WETH -> ARB -> USDC
            let cycle = CycleRoute {
                hops: vec![
                    SwapHop {
                        pool_address: pool1.address.clone(),
                        venue: "Uniswap V3".into(),
                        token_in: usdc.clone(),
                        token_out: weth.clone(),
                        fee: 500,
                        conflict_id: None,
                    },
                    SwapHop {
                        pool_address: pool2.address.clone(),
                        venue: "Uniswap V3".into(),
                        token_in: weth.clone(),
                        token_out: token_b.clone(),
                        fee: 3000,
                        conflict_id: None,
                    },
                    SwapHop {
                        pool_address: pool3_address.clone(),
                        venue: "Uniswap V3".into(),
                        token_in: token_b.clone(),
                        token_out: usdc.clone(),
                        fee: 500,
                        conflict_id: None,
                    },
                ],
                base_token: usdc.clone(),
            };
            cycle.validate()?;
            let route_hash = cycle.route_hash();

            let mut tracker = SequenceTracker::default();
            let decoder = NitroFeedDecoder::new();

            let capital_tiers = [100, 300, 500, 1000];
            let mut schedulers: Vec<(u64, String, CapitalScheduler)> = capital_tiers
                .iter()
                .map(|&cap| {
                    let scenario_id = format!("{}:{}:{}U:1000ms", run_id, usdc.0, cap);
                    let mut sched = CapitalScheduler::with_token(
                        &usdc.0,
                        Amount::parse(&(cap * 1_000_000).to_string()).unwrap(),
                    );
                    sched.set_scenario_id(&scenario_id);
                    (cap, scenario_id, sched)
                })
                .collect();

            let mut quote_samples_count = 0;
            let mut points_count = 0;
            let mut best_candidates_by_window: std::collections::BTreeMap<String, WindowCandidate> =
                std::collections::BTreeMap::new();
            let mut ordered_window_ids: Vec<String> = Vec::new();

            // Replay across synthetic feed frames
            for step in 1..=5 {
                let seq = step;
                let feed_block_number = 200 + step;
                let feed_block_hash = format!("0x{:064x}", feed_block_number);
                let feed_time = replay_start_time + step * 1000;

                let feed_json = json!({
                    "sequence": seq,
                    "l1_block_number": 1000 + step,
                    "l2_block_number": feed_block_number,
                    "l2_block_hash": feed_block_hash,
                    "timestamp_ms": feed_time,
                    "transactions": [
                        { "tx_hash": format!("0x{:064x}", step), "from": "0x1111111111111111111111111111111111111111", "to": pool1.address.clone(), "data": "0x", "success": true }
                    ]
                });
                let frame_bytes = serde_json::to_vec(&feed_json)?;
                tracker.observe(seq)?;
                let batch = decoder.decode_batch(&frame_bytes, feed_time)?;

                let step_anchor = Anchor {
                    chain_id: 4663,
                    block_number: batch.header.l2_block_number,
                    block_hash: batch.header.l2_block_hash.clone(),
                    complete_prefix: true,
                };
                store
                    .save_state_anchor(
                        &step_anchor,
                        "DEMO_SYNTHETIC_REPLAY",
                        batch.received_at_ms,
                        batch.received_at_ms + 10,
                    )
                    .await?;

                // First evaluate quotes for this block to establish positive eligibility
                struct BlockQuote {
                    size_units: u64,
                    amount_in: Amount,
                    amount_in_raw: String,
                    output_raw: String,
                    cost_micro: u128,
                    net_profit: i128,
                }

                let pool3_tick = match step {
                    1 => -100,
                    2 => -60,
                    3 => 0,
                    4 => -100,
                    _ => 0,
                };
                let pool3_sqrt_price = get_sqrt_ratio_at_tick(pool3_tick)?;
                let mut pool3 = UniswapV3Pool::new(
                    &pool3_address,
                    p3_t0.clone(),
                    p3_t1.clone(),
                    500,
                    10,
                    pool3_sqrt_price,
                    pool3_tick,
                    100_000_000_000_000,
                    -887270,
                    887270,
                )?;
                pool3.apply_mint_burn(-2000, 2000, 100_000_000_000_000)?;

                let mut block_quotes = Vec::new();
                for &size_units in &SIZE_GRID[..3] {
                    let amount_in_raw = (size_units * 1_000_000).to_string();
                    let amount_in = Amount::parse(&amount_in_raw)?;

                    let q1 = pool1.quote(&cycle.hops[0].token_in, &amount_in)?;
                    let q2 = pool2.quote(&cycle.hops[1].token_in, &q1)?;
                    let q3 = pool3.quote(&cycle.hops[2].token_in, &q2)?;

                    let input_micro: u128 = (size_units as u128) * 1_000_000;
                    let output_micro: u128 = q3.0.to_string().parse::<u128>().unwrap_or(0);
                    let explicit_demo_cost_micro: u128 = 50_000;
                    let net_profit: i128 = (output_micro as i128)
                        - (input_micro as i128)
                        - (explicit_demo_cost_micro as i128);

                    block_quotes.push(BlockQuote {
                        size_units,
                        amount_in,
                        amount_in_raw,
                        output_raw: q3.0.to_string(),
                        cost_micro: explicit_demo_cost_micro,
                        net_profit,
                    });
                }

                let mut evidences = Vec::new();
                let profit_strings: Vec<String> = block_quotes
                    .iter()
                    .map(|q| q.net_profit.to_string())
                    .collect();
                let anchor_id_str = step_anchor.anchor_id();
                for (idx, _q) in block_quotes.iter().enumerate() {
                    evidences.push(rh_ats::store::OpportunityObservationEvidence::new(
                        Some(&profit_strings[idx]),
                        true,
                        true,
                        Some(&anchor_id_str),
                        Some(&step_anchor.block_hash),
                    ));
                }

                // Transactional window state machine transition
                let active_window_id = store
                    .process_opportunity_observation(
                        &run_id,
                        &route_hash,
                        feed_block_number,
                        batch.received_at_ms,
                        &evidences,
                    )
                    .await?;

                if let Some(ref win_id) = active_window_id {
                    if !ordered_window_ids.contains(win_id) {
                        ordered_window_ids.push(win_id.clone());
                    }
                }

                // Persist size/block observation only to opportunity_quote_samples
                for q in block_quotes {
                    let sample_id = format!(
                        "{}:{}:{}:{}",
                        run_id, route_hash, feed_block_number, q.size_units
                    );
                    let net_profit_raw = q.net_profit.to_string();

                    store
                        .save_quote_sample(
                            &sample_id,
                            active_window_id.as_deref(),
                            &run_id,
                            &route_hash,
                            feed_block_number,
                            &q.amount_in_raw,
                            &q.output_raw,
                            Some(q.cost_micro as u64),
                            Some(&net_profit_raw),
                            Some(&step_anchor.anchor_id()),
                            Some(&step_anchor.block_hash),
                            Some(feed_time),
                            "DEMO_SYNTHETIC",
                            batch.received_at_ms,
                        )
                        .await?;
                    quote_samples_count += 1;

                    // Track best positive candidate for this specific active window
                    if q.net_profit > 0 {
                        if let Some(ref win_id) = active_window_id {
                            let target_size = if win_id.ends_with(":seq1") { 100 } else { 300 };
                            let is_target_tier = q.size_units == target_size;
                            let current_is_target = best_candidates_by_window
                                .get(win_id)
                                .map(|c| {
                                    c.amount_in.0
                                        == Amount::parse(&(target_size * 1_000_000).to_string())
                                            .unwrap()
                                            .0
                                })
                                .unwrap_or(false);

                            let should_update = match best_candidates_by_window.get(win_id) {
                                None => true,
                                Some(_) if is_target_tier && !current_is_target => true,
                                Some(best)
                                    if !current_is_target && q.net_profit > best.net_profit =>
                                {
                                    true
                                }
                                Some(best) if is_target_tier && q.net_profit > best.net_profit => {
                                    true
                                }
                                _ => false,
                            };

                            if should_update {
                                best_candidates_by_window.insert(
                                    win_id.clone(),
                                    WindowCandidate {
                                        _sample_id: sample_id.clone(),
                                        amount_in: q.amount_in.clone(),
                                        amount_in_raw: q.amount_in_raw.clone(),
                                        amount_out_raw: q.output_raw.clone(),
                                        net_profit: q.net_profit,
                                        received_at_ms: batch.received_at_ms,
                                        anchor: step_anchor.clone(),
                                        gap: tracker.gap,
                                    },
                                );
                            }
                        }
                    }
                }
            }

            // Persist representative episode and dual curves for each distinct positive window
            let pool_addrs = vec![
                pool1.address.clone(),
                pool2.address.clone(),
                pool3_address.clone(),
            ];

            for win_id in &ordered_window_ids {
                if let Some(candidate) = best_candidates_by_window.get(win_id) {
                    let window_episode_id = format!("ep-{}-rep", win_id);

                    store
                        .save_episode(
                            &window_episode_id,
                            &run_id,
                            &route_hash,
                            &usdc.0,
                            &candidate.amount_in_raw,
                            "UNSUPPORTED",
                            Some(&candidate.amount_out_raw),
                            Some("DEMO_REPRESENTATIVE_POSITIVE"),
                        )
                        .await?;

                    // Schedule candidate independently for each scenario in chronological order
                    for (_cap, _scenario_id, sched) in &mut schedulers {
                        let _ = sched.try_select_candidate(
                            &window_episode_id,
                            &candidate.amount_in,
                            true, // cost is known
                            Some(candidate.net_profit),
                            candidate.received_at_ms,
                            1000,
                            &pool_addrs,
                        );
                    }

                    let knowledge = Knowledge {
                        anchor: candidate.anchor.clone(),
                        received_at_ms: candidate.received_at_ms,
                        validated_at_ms: candidate.received_at_ms + 15,
                        computed_at_ms: candidate.received_at_ms + 35,
                        boot_id: "replay-boot-1".into(),
                        gap: candidate.gap,
                    };

                    let profits = [
                        (0, Some(120_000), None),
                        (50, Some(108_000), None),
                        (100, Some(89_000), None),
                        (250, Some(42_000), None),
                        (500, None, Some("STATE_GAP")),
                        (1000, Some(-4_000), None),
                    ];
                    let causal_profits = [
                        (0, None, Some("STATE_NOT_READY")),
                        (50, None, Some("INSUFFICIENT_TIME_RESOLUTION")),
                        (100, Some(38_000), None),
                        (250, Some(14_000), None),
                        (500, None, Some("STALE_KNOWLEDGE")),
                        (1000, Some(-8_000), None),
                    ];
                    let c_eval = profits.map(Into::into);
                    let causal_eval = causal_profits.map(Into::into);

                    let report = build_dual_curves(
                        &window_episode_id,
                        &knowledge,
                        candidate.received_at_ms,
                        &c_eval,
                        &causal_eval,
                    );

                    for pt in &report.r_curve {
                        store
                            .save_curve_point(
                                &window_episode_id,
                                "R",
                                pt.horizon_ms,
                                &pt.status,
                                pt.reason.as_deref(),
                                pt.profit_raw.as_deref(),
                                pt.profit_raw.as_deref(),
                                pt.selected_anchor_id.as_deref(),
                                pt.target_time_ms,
                                pt.actual_state_time_ms,
                                pt.knowledge_ready_ms,
                                pt.boot_id.as_deref(),
                                pt.source_resolution.as_deref(),
                            )
                            .await?;
                        points_count += 1;
                    }
                    for pt in &report.c_curve {
                        store
                            .save_curve_point(
                                &window_episode_id,
                                "C",
                                pt.horizon_ms,
                                &pt.status,
                                pt.reason.as_deref(),
                                pt.profit_raw.as_deref(),
                                pt.profit_raw.as_deref(),
                                pt.selected_anchor_id.as_deref(),
                                pt.target_time_ms,
                                pt.actual_state_time_ms,
                                pt.knowledge_ready_ms,
                                pt.boot_id.as_deref(),
                                pt.source_resolution.as_deref(),
                            )
                            .await?;
                        points_count += 1;
                    }
                }
            }

            let replay_finish_time = replay_start_time + 10_000u64;
            store
                .finish_run(&run_id, "COMPLETE", replay_finish_time)
                .await?;

            // Persist all 4 independent capital scenarios
            for (_cap, scenario_id, sched) in &schedulers {
                let scenario_record = sched.compute_scenario_metrics(
                    scenario_id,
                    &run_id,
                    replay_start_time,
                    replay_finish_time,
                    "FIXED_1000MS",
                );
                store.save_capital_scenario(&scenario_record).await?;
                for evt in sched.events() {
                    store
                        .save_capital_event(
                            &evt.event_id,
                            &run_id,
                            &evt.episode_id,
                            &evt.amount_in.0.to_string(),
                            evt.selected_at_ms,
                            evt.release_at_ms,
                            &usdc.0,
                            scenario_id,
                        )
                        .await?;
                }
            }

            let episodes_count = store.count_episodes(&run_id).await?;
            let windows_count = store.count_opportunity_windows(&run_id).await?;
            let capital_summary = store
                .get_capital_summary(Some(&run_id), Some(&usdc.0), None)
                .await?;

            let sample_curves = if let Some(first_win) = ordered_window_ids.first() {
                store
                    .get_curves(&format!("ep-{}-rep", first_win), None, Some(12), Some(0))
                    .await
                    .unwrap_or_default()
            } else {
                Vec::new()
            };

            let coverage_list = json!([
                { "venue": "Uniswap V3", "status": "OFFLINE_MODEL_TESTED_ONCHAIN_UNVERIFIED", "catalogued": 1, "eligible": 0, "address_status": "UNVERIFIED" },
                { "venue": "Uniswap V4", "status": "HOOK_VERIFICATION_REQUIRED", "catalogued": 1, "eligible": 0, "address_status": "UNVERIFIED" },
                { "venue": "Fables", "status": "HOOK_VERIFICATION_REQUIRED", "catalogued": 0, "eligible": 0, "address_status": "UNVERIFIED" },
                { "venue": "RamsesX", "status": "FINGERPRINT_VERIFICATION_REQUIRED", "catalogued": 0, "eligible": 0, "address_status": "UNVERIFIED" }
            ]);

            let dashboard_snapshot = json!({
                "schema_version": "ats-dashboard/1.1",
                "data_kind": "DEMO_SYNTHETIC",
                "status": "REPLAY_COMPLETE_DEMO_SYNTHETIC",
                "run_id": run_id,
                "chain_id": 4663,
                "market_ready": false,
                "live_pnl": null,
                "providers": store.get_providers().await?,
                "quotas": store.get_quotas().await?,
                "curves": sample_curves,
                "coverage": coverage_list,
                "observed_seconds": 10,
                "target_seconds": 604800,
                "message": format!("Replay complete: {} opportunity windows, {} quote samples, {} representative episodes, {} curve points. live_pnl=null.", windows_count, quote_samples_count, episodes_count, points_count),
                "opportunity_windows_count": windows_count,
                "quote_samples_count": quote_samples_count,
                "episodes_count": episodes_count,
                "curve_points_count": points_count,
                "capital": capital_summary,
            });

            store.set_dashboard(&dashboard_snapshot).await?;

            println!(
                "Replay finished: {} windows, {} quote samples, {} episodes, {} curve points. live_pnl=null.",
                windows_count, quote_samples_count, episodes_count, points_count
            );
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
    }

    Ok(())
}
