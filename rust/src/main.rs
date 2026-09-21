use clap::{Parser, Subcommand};
use rh_ats::{
    AtsError, Result,
    budget::RateGate,
    config::Config,
    evidence::{Knowledge, build_dual_curves},
    feed::{NitroFeedDecoder, SequenceTracker},
    models::{Amount, CycleRoute, SIZE_GRID, SwapHop, TokenId, UniswapV3Pool},
    request::{Anchor, ReadRequest},
    router::RpcPool,
    scheduler::{CapitalScheduler, SemanticEpisodeKey},
    store::Store,
};
use ruint::aliases::U256;
use serde_json::json;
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
            let store = Store::open(&c.database, false).await?;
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
            let store = Store::open(&c.database, false).await?;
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

            let store = Store::open(&c.database, false).await?;
            let mut pool = RpcPool::new(c.clone(), store.clone()).await?;

            println!("Running preflight checks for profile: {}...", c.profile);
            let mut probed_providers = Vec::new();
            for p in &c.providers {
                if !p.enabled {
                    probed_providers.push(json!({
                        "id": p.id,
                        "account": p.quota_id,
                        "status": "DISABLED_BY_CONFIG",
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
                    match pool.read(ReadRequest::identity(), None, true).await {
                        Ok(receipt) => {
                            probed_providers.push(json!({
                                "id": p.id,
                                "account": p.quota_id,
                                "status": "CHAIN_ID_OBSERVED_4663",
                                "failure_domain": p.failure_domain,
                                "verified_by": receipt.provider_id,
                                "capabilities": {
                                    "eth_chainId": "PROBED_OK",
                                    "eth_getBlockByHash": "NOT_RUN",
                                    "eth_call": "NOT_RUN",
                                    "eth_getLogs": "NOT_RUN"
                                }
                            }));
                        }
                        Err(e) => {
                            eprintln!("Preflight probe failed for {}: {:?}", p.id, e);
                            probed_providers.push(json!({
                                "id": p.id,
                                "account": p.quota_id,
                                "status": "PROBE_FAILED",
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
                    let receipt = pool.read(ReadRequest::identity(), None, false).await?;
                    probed_providers.push(json!({
                        "id": p.id,
                        "account": p.quota_id,
                        "status": "OFFLINE_MOCK_PROBED",
                        "failure_domain": p.failure_domain,
                        "receipt": receipt.provider_id,
                        "capabilities": {
                            "eth_chainId": "OFFLINE_MOCK_ONLY",
                            "eth_getBlockByHash": "NOT_RUN",
                            "eth_call": "NOT_RUN",
                            "eth_getLogs": "NOT_RUN"
                        }
                    }));
                }
            }

            // Generate reports/local preflight artifacts
            tokio::fs::create_dir_all("reports/local").await?;

            let chain_manifest = json!({
                "chain_id": 4663,
                "chain_name": "Robinhood Chain",
                "verified_chain_id_hex": "0x1237",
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

            let capabilities = json!({
                "eth_chainId": if allow_network { "PROBED_OK" } else { "OFFLINE_MOCK_ONLY" },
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

            let result = json!({
                "data_kind": if allow_network { "OBSERVATION" } else { "NOT_RUN" },
                "status": if allow_network { "PREFLIGHT_OBSERVATION_RUN" } else { "PREFLIGHT_NOT_RUN_OFFLINE" },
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
            let _store = Store::open(&c.database, false).await?;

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
            let store = Store::open(&c.database, false).await?;

            let start_time = rh_ats::wall_ms();
            store
                .record_run(
                    &run_id,
                    "DEMO_SYNTHETIC",
                    "RUNNING",
                    start_time,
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
                100_000_000_000,
                -887270,
                887270,
            )?;
            pool1.apply_mint_burn(-1000, 1000, 100_000_000_000)?;

            let mut pool2 = UniswapV3Pool::new(
                "0xbbbb22222222222222222222222222222222bbbb",
                p2_t0,
                p2_t1,
                3000,
                60,
                U256::from(1) << 96,
                0,
                100_000_000_000,
                -887270,
                887270,
            )?;
            pool2.apply_mint_burn(-1200, 1200, 100_000_000_000)?;

            let mut pool3 = UniswapV3Pool::new(
                "0xcccc33333333333333333333333333333333cccc",
                p3_t0,
                p3_t1,
                500,
                10,
                U256::from(1) << 96,
                0,
                100_000_000_000,
                -887270,
                887270,
            )?;
            pool3.apply_mint_burn(-1000, 1000, 100_000_000_000)?;

            // 3-hop cycle route: USDC -> WETH -> ARB -> USDC
            let cycle = CycleRoute {
                hops: vec![
                    SwapHop {
                        pool_address: pool1.address.clone(),
                        venue: "Uniswap V3".into(),
                        token_in: usdc.clone(),
                        token_out: weth.clone(),
                        fee: 500,
                    },
                    SwapHop {
                        pool_address: pool2.address.clone(),
                        venue: "Uniswap V3".into(),
                        token_in: weth.clone(),
                        token_out: token_b.clone(),
                        fee: 3000,
                    },
                    SwapHop {
                        pool_address: pool3.address.clone(),
                        venue: "Uniswap V3".into(),
                        token_in: token_b.clone(),
                        token_out: usdc.clone(),
                        fee: 500,
                    },
                ],
                base_token: usdc.clone(),
            };
            cycle.validate()?;
            let route_hash = cycle.route_hash();

            let mut tracker = SequenceTracker::default();
            let mut scheduler = CapitalScheduler::new(Amount::parse("500000000")?); // 500 USDC
            let decoder = NitroFeedDecoder::new();

            let mut episodes_count = 0;
            let mut points_count = 0;
            let mut first_episode_id = String::new();

            // Replay across synthetic feed frames
            for step in 1..=5 {
                let seq = step;
                let feed_block_number = 200 + step;
                let feed_block_hash = format!("0x{:064x}", feed_block_number);
                let feed_time = start_time + step * 200;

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

                // Evaluate size grid for the cycle
                for &size_units in &SIZE_GRID[..3] {
                    let amount_in_raw = (size_units * 1_000_000).to_string();
                    let amount_in = Amount::parse(&amount_in_raw)?;

                    // Quote hop 1
                    let q1 = pool1.quote(&cycle.hops[0].token_in, &amount_in)?;
                    // Quote hop 2
                    let q2 = pool2.quote(&cycle.hops[1].token_in, &q1)?;
                    // Quote hop 3
                    let q3 = pool3.quote(&cycle.hops[2].token_in, &q2)?;

                    let gross_profit = q3.0.to_string();
                    let sem_key = SemanticEpisodeKey::new(
                        &run_id,
                        batch.header.l2_block_number,
                        &route_hash,
                        size_units,
                    );
                    let episode_id = sem_key.to_key_string();
                    if first_episode_id.is_empty() {
                        first_episode_id = episode_id.clone();
                    }

                    store
                        .save_episode(
                            &episode_id,
                            &run_id,
                            &route_hash,
                            &usdc.0,
                            &amount_in_raw,
                            "Q",
                            Some(&gross_profit),
                            Some("DEMO_SYNTHETIC"),
                        )
                        .await?;
                    episodes_count += 1;

                    // Build 6-point dual curve with exact matching step_anchor
                    let knowledge = Knowledge {
                        anchor: step_anchor.clone(),
                        received_at_ms: batch.received_at_ms,
                        validated_at_ms: batch.received_at_ms + 15,
                        computed_at_ms: batch.received_at_ms + 35,
                        boot_id: "replay-boot-1".into(),
                        gap: tracker.gap,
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

                    let report = build_dual_curves(
                        &episode_id,
                        &knowledge,
                        batch.received_at_ms,
                        &profits,
                        &causal_profits,
                    );

                    for pt in &report.r_curve {
                        store
                            .save_curve_point(
                                &episode_id,
                                "R",
                                pt.horizon_ms,
                                &pt.status,
                                pt.reason.as_deref(),
                                pt.profit_raw.as_deref(),
                                pt.profit_raw.as_deref(),
                            )
                            .await?;
                        points_count += 1;
                    }
                    for pt in &report.c_curve {
                        store
                            .save_curve_point(
                                &episode_id,
                                "C",
                                pt.horizon_ms,
                                &pt.status,
                                pt.reason.as_deref(),
                                pt.profit_raw.as_deref(),
                                pt.profit_raw.as_deref(),
                            )
                            .await?;
                        points_count += 1;
                    }

                    // Single-capital schedule with pool conflict awareness
                    let pool_addrs = vec![
                        pool1.address.clone(),
                        pool2.address.clone(),
                        pool3.address.clone(),
                    ];
                    if scheduler.try_select_with_pools(
                        &episode_id,
                        &amount_in,
                        batch.received_at_ms,
                        1000,
                        &pool_addrs,
                    )? {
                        store
                            .save_capital_event(
                                &format!("cap-{}", episode_id),
                                &run_id,
                                &episode_id,
                                &amount_in_raw,
                                batch.received_at_ms,
                                batch.received_at_ms + 1000,
                            )
                            .await?;
                    }
                }
            }

            let cap_report = scheduler.report(10_000);
            let finish_time = rh_ats::wall_ms();
            store.finish_run(&run_id, "COMPLETE", finish_time).await?;

            let sample_curves = if !first_episode_id.is_empty() {
                store
                    .get_curves(&first_episode_id, None, Some(10), Some(0))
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
                "message": format!("Replay complete: {} episodes, {} curve points generated. live_pnl=null.", episodes_count, points_count),
                "episodes_count": episodes_count,
                "curve_points_count": points_count,
                "capital": cap_report,
            });

            store.set_dashboard(&dashboard_snapshot).await?;

            println!(
                "Replay finished: {} episodes, {} curve points. Scheduled turnover: {:?}. live_pnl=null.",
                episodes_count, points_count, cap_report.scheduled_turnover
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
            let store = Store::open(&c.database, false).await?;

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
