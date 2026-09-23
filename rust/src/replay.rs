use crate::{
    AtsError, Result,
    config::Config,
    evidence::{
        BoundaryProof, HORIZONS_MS, HorizonStateObservation, HorizonStateSelector, Knowledge,
        build_dual_curves,
    },
    feed::{NitroFeedDecoder, SequenceTracker},
    models::{
        Amount, CycleRoute, SIZE_GRID, SwapHop, TokenId, UniswapV3Pool, get_sqrt_ratio_at_tick,
    },
    request::Anchor,
    scheduler::{CapitalScenarioRecord, CapitalScheduler},
    store::{OpportunityObservationEvidence, Store},
};
use ruint::aliases::U256;
use serde_json::{Value, json};
use std::path::Path;

/// Candidate for constructing curve representative points. Strictly for dual curve plotting,
/// NEVER used for capital scheduling (which is driven strictly online per block by quote_sample_id).
pub struct WindowCurveCandidate {
    pub sample_id: String,
    pub amount_in: Amount,
    pub amount_in_raw: String,
    pub amount_out_raw: String,
    pub net_profit: i128,
    pub cost_micro: u128,
    pub received_at_ms: u64,
    pub anchor: Anchor,
    pub gap: bool,
}

pub async fn run_replay(config_path: &Path, run_id: &str) -> Result<Value> {
    let c = Config::load(config_path)?;
    if c.profile == "DEMO" {
        run_demo_replay(&c, run_id).await
    } else if c.profile == "READONLY_CAPTURE" {
        run_readonly_capture_replay(&c, run_id).await
    } else {
        Err(AtsError::Unsupported(
            "Only DEMO and READONLY_CAPTURE profiles are supported in offline replay",
        ))
    }
}

async fn run_demo_replay(c: &Config, run_id: &str) -> Result<Value> {
    let store = Store::open_with_mode(&c.database, false, Some("DEMO_SYNTHETIC")).await?;
    let _ = store.recover_in_flight_attempts().await?;

    let replay_start_time = 1_700_000_000_000u64;

    store
        .record_run(
            run_id,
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

    // Upfront: record all 4 capital scenarios as INCOMPLETE so foreign keys are satisfied
    for (cap, scenario_id, _) in &schedulers {
        let init_sc = CapitalScenarioRecord {
            scenario_id: scenario_id.clone(),
            run_id: run_id.to_string(),
            base_token_address: usdc.0.clone(),
            initial_capital_raw: (cap * 1_000_000).to_string(),
            lock_model: "FIXED_1000MS".to_string(),
            turnover_total: None,
            turnover_per_day: None,
            capital_utilization_amount_time: None,
            time_idle_no_position_ms: None,
            scheduled_count: 0,
            completed_count: 0,
            unfinished_count: 0,
            right_censored_count: 0,
            unfinished_amount_raw: "0".to_string(),
            completed_input_raw: "0".to_string(),
            conflict_count: 0,
            observed_ms: 0,
            status: "INCOMPLETE".to_string(),
        };
        store.save_capital_scenario(&init_sc).await?;
    }

    let mut quote_samples_count = 0;
    let mut points_count = 0;
    let mut curve_candidates_by_window: std::collections::BTreeMap<String, WindowCurveCandidate> =
        std::collections::BTreeMap::new();
    let mut ordered_window_ids: Vec<String> = Vec::new();
    let mut saved_episodes: std::collections::BTreeSet<String> = std::collections::BTreeSet::new();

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

        let mut block_quotes: Vec<BlockQuote> = Vec::new();
        for &size_units in &SIZE_GRID {
            let amount_in_raw = (size_units * 1_000_000).to_string();
            let amount_in = Amount::parse(&amount_in_raw)?;

            let q1 = pool1.quote(&cycle.hops[0].token_in, &amount_in)?;
            let q2 = pool2.quote(&cycle.hops[1].token_in, &q1)?;
            let q3 = pool3.quote(&cycle.hops[2].token_in, &q2)?;

            let input_micro: u128 = (size_units as u128) * 1_000_000;
            let output_micro: u128 = q3.0.to_string().parse::<u128>().unwrap_or(0);
            let explicit_demo_cost_micro: u128 = 50_000;
            let net_profit: i128 =
                (output_micro as i128) - (input_micro as i128) - (explicit_demo_cost_micro as i128);

            block_quotes.push(BlockQuote {
                size_units,
                amount_in,
                amount_in_raw,
                output_raw: q3.0.to_string(),
                cost_micro: explicit_demo_cost_micro,
                net_profit,
            });
        }

        // Build observation evidence from evaluated quotes
        let anchor_id = step_anchor.anchor_id();
        let profit_strings: Vec<String> = block_quotes
            .iter()
            .map(|q| q.net_profit.to_string())
            .collect();
        let mut observation_evidences = Vec::new();
        for (idx, _q) in block_quotes.iter().enumerate() {
            observation_evidences.push(OpportunityObservationEvidence::with_provenance(
                Some(&profit_strings[idx]),
                true,
                true,
                Some(&anchor_id),
                Some(&step_anchor.block_hash),
                Some(step_anchor.block_number),
                Some(step_anchor.complete_prefix),
                Some("DEMO_SYNTHETIC_REPLAY"),
            ));
        }

        let active_window_id = store
            .process_opportunity_observation(
                run_id,
                &route_hash,
                feed_block_number,
                batch.received_at_ms,
                &observation_evidences,
            )
            .await?;

        if let Some(ref win_id) = active_window_id {
            if !ordered_window_ids.contains(win_id) {
                ordered_window_ids.push(win_id.clone());
            }
        }

        let block_knowledge_ready_ms = batch.received_at_ms + 10;

        // Save quote samples for all 7 sizes
        for q in &block_quotes {
            let sample_id = format!(
                "{}:{}:{}:{}",
                run_id, route_hash, feed_block_number, q.size_units
            );
            let net_profit_raw = q.net_profit.to_string();

            store
                .save_quote_sample(
                    &sample_id,
                    active_window_id.as_deref(),
                    run_id,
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
                    batch.received_at_ms,
                    block_knowledge_ready_ms,
                    "DEMO_SYNTHETIC_REPLAY",
                    "12ms_BLOCK_TICK",
                    Some(0),
                )
                .await?;
            quote_samples_count += 1;

            // Track best positive candidate strictly for post-replay dual curve construction
            if q.net_profit > 0 {
                if let Some(ref win_id) = active_window_id {
                    let should_update = match curve_candidates_by_window.get(win_id) {
                        None => true,
                        Some(best) => q.net_profit > best.net_profit,
                    };

                    if should_update {
                        curve_candidates_by_window.insert(
                            win_id.clone(),
                            WindowCurveCandidate {
                                sample_id: sample_id.clone(),
                                amount_in: q.amount_in.clone(),
                                amount_in_raw: q.amount_in_raw.clone(),
                                amount_out_raw: q.output_raw.clone(),
                                net_profit: q.net_profit,
                                cost_micro: q.cost_micro,
                                received_at_ms: batch.received_at_ms,
                                anchor: step_anchor.clone(),
                                gap: tracker.gap,
                            },
                        );
                    }
                }
            }
        }

        // Causal online full grid scheduling for this block across all 4 capital scenarios
        let pool_addrs = vec![
            pool1.address.clone(),
            pool2.address.clone(),
            pool3_address.clone(),
        ];
        let window_episode_id = if let Some(ref win_id) = active_window_id {
            let ep_id = format!("ep-{}-rep", win_id);
            if !saved_episodes.contains(&ep_id) {
                if let Some(candidate) = curve_candidates_by_window.get(win_id) {
                    store
                        .save_episode(
                            &ep_id,
                            run_id,
                            &route_hash,
                            &usdc.0,
                            &candidate.amount_in_raw,
                            "UNSUPPORTED",
                            Some(&candidate.amount_out_raw),
                            Some("DEMO_REPRESENTATIVE_POSITIVE"),
                        )
                        .await?;
                    saved_episodes.insert(ep_id.clone());
                }
            }
            ep_id
        } else {
            format!("ep-{}-none", run_id)
        };

        // Sort candidates within block: positive profit descending, then non-positive
        let mut sched_candidates: Vec<&BlockQuote> = block_quotes.iter().collect();
        sched_candidates.sort_by(|a, b| match (a.net_profit > 0, b.net_profit > 0) {
            (true, true) => b.net_profit.cmp(&a.net_profit),
            (true, false) => std::cmp::Ordering::Less,
            (false, true) => std::cmp::Ordering::Greater,
            (false, false) => a.size_units.cmp(&b.size_units),
        });

        for (_cap, _scenario_id, sched) in &mut schedulers {
            for cand in &sched_candidates {
                let cand_sample_id = format!(
                    "{}:{}:{}:{}",
                    run_id, route_hash, feed_block_number, cand.size_units
                );
                let dec = sched.evaluate_candidate(
                    run_id,
                    &cand_sample_id,
                    &window_episode_id,
                    feed_block_number,
                    &cand.amount_in,
                    true,
                    Some(cand.net_profit),
                    block_knowledge_ready_ms,
                    block_knowledge_ready_ms,
                    1000,
                    &pool_addrs,
                );

                let event_param = if dec.decision == "SELECTED" {
                    dec.event_id
                        .as_ref()
                        .map(|event_id| crate::store::CapitalEventRecord {
                            event_id,
                            run_id,
                            episode_id: &window_episode_id,
                            amount_in_raw: &cand.amount_in_raw,
                            selected_at_ms: block_knowledge_ready_ms,
                            release_at_ms: block_knowledge_ready_ms + 1000,
                            base_token_address: &usdc.0,
                            scenario_id: &dec.scenario_id,
                            quote_sample_id: &cand_sample_id,
                            knowledge_ready_at_ms: Some(block_knowledge_ready_ms),
                        })
                } else {
                    None
                };

                // Persist decision ledger and capital event atomically per block for prefix durability
                store
                    .save_capital_decision_with_event(&dec, event_param.as_ref())
                    .await?;
            }
        }
    }

    // Persist representative episode and dual curves for each distinct positive window
    for win_id in &ordered_window_ids {
        if let Some(candidate) = curve_candidates_by_window.get(win_id) {
            let window_episode_id = format!("ep-{}-rep", win_id);

            store
                .save_episode(
                    &window_episode_id,
                    run_id,
                    &route_hash,
                    &usdc.0,
                    &candidate.amount_in_raw,
                    "UNSUPPORTED",
                    Some(&candidate.amount_out_raw),
                    Some("DEMO_REPRESENTATIVE_POSITIVE"),
                )
                .await?;

            let base_knowledge = Knowledge {
                anchor: candidate.anchor.clone(),
                received_at_ms: candidate.received_at_ms,
                validated_at_ms: candidate.received_at_ms + 15,
                computed_at_ms: candidate.received_at_ms + 35,
                boot_id: "replay-boot-1".into(),
                gap: candidate.gap,
            };

            let mut selector = HorizonStateSelector::new();

            for &h in &HORIZONS_MS {
                let Some(h_time) = candidate.received_at_ms.checked_add(h) else {
                    selector.add_observation(HorizonStateObservation {
                        anchor: candidate.anchor.clone(),
                        state_time_ms: candidate.received_at_ms,
                        received_at_ms: candidate.received_at_ms,
                        validated_at_ms: candidate.received_at_ms,
                        computed_at_ms: candidate.received_at_ms,
                        reconstructed_at_ms: None,
                        boot_id: "replay-boot-1".into(),
                        gap: false,
                        boundary_proof: None,
                        net_profit: None,
                        explicit_reason: Some("CLOCK_OVERFLOW".into()),
                        source_provenance: Some("DEMO_SYNTHETIC_REPLAY".into()),
                        source_resolution: Some("12ms_BLOCK_TICK".into()),
                        timing_uncertainty_ms: Some(0),
                    });
                    continue;
                };

                if h == 500 {
                    // Unproven / gap state at 500ms
                    selector.add_observation(HorizonStateObservation {
                        anchor: candidate.anchor.clone(),
                        state_time_ms: h_time,
                        received_at_ms: h_time,
                        validated_at_ms: h_time,
                        computed_at_ms: h_time,
                        reconstructed_at_ms: None,
                        boot_id: "replay-boot-1".into(),
                        gap: true,
                        boundary_proof: None,
                        net_profit: None,
                        explicit_reason: Some("STATE_GAP".into()),
                        source_provenance: Some("DEMO_SYNTHETIC_REPLAY".into()),
                        source_resolution: Some("12ms_BLOCK_TICK".into()),
                        timing_uncertainty_ms: Some(0),
                    });
                } else {
                    let pool3_tick = match h {
                        0 | 50 | 100 => -100,
                        250 | 1000 => -60,
                        _ => -100,
                    };
                    let (_output_raw, net_profit) = quote_cycle_for_horizon(
                        &cycle,
                        &pool1,
                        &pool2,
                        &pool3_address,
                        &p3_t0,
                        &p3_t1,
                        pool3_tick,
                        &candidate.amount_in,
                        candidate.cost_micro,
                    )?;

                    if h == 1000 {
                        // Late reconstruction horizon: reconstructed_at > target_time
                        // R view can see it, but C view cannot!
                        let boundary_proof = BoundaryProof {
                            feed_block_number: candidate.anchor.block_number,
                            feed_block_hash: candidate.anchor.block_hash.clone(),
                            complete_prefix: true,
                            covered_through_ms: h_time + 100,
                            source_agreement: "DEMO_SYNTHETIC_REPLAY".into(),
                        };
                        selector.add_observation(HorizonStateObservation {
                            anchor: candidate.anchor.clone(),
                            state_time_ms: h_time,
                            received_at_ms: h_time,
                            validated_at_ms: h_time.checked_add(15).unwrap_or(h_time),
                            computed_at_ms: h_time.checked_add(35).unwrap_or(h_time),
                            reconstructed_at_ms: Some(h_time.checked_add(100).unwrap_or(h_time)),
                            boot_id: "replay-boot-1".into(),
                            gap: false,
                            boundary_proof: Some(boundary_proof),
                            net_profit: Some(net_profit),
                            explicit_reason: None,
                            source_resolution: Some("12ms_BLOCK_TICK".into()),
                            source_provenance: Some("DEMO_SYNTHETIC_REPLAY".into()),
                            timing_uncertainty_ms: Some(0),
                        });
                    } else {
                        let boundary_proof = BoundaryProof {
                            feed_block_number: candidate.anchor.block_number,
                            feed_block_hash: candidate.anchor.block_hash.clone(),
                            complete_prefix: true,
                            covered_through_ms: h_time + 50,
                            source_agreement: "DEMO_SYNTHETIC_REPLAY".into(),
                        };

                        selector.add_observation(HorizonStateObservation {
                            anchor: candidate.anchor.clone(),
                            state_time_ms: h_time,
                            received_at_ms: h_time,
                            validated_at_ms: h_time.checked_add(15).unwrap_or(h_time),
                            computed_at_ms: h_time.checked_add(35).unwrap_or(h_time),
                            reconstructed_at_ms: Some(h_time.checked_add(35).unwrap_or(h_time)),
                            boot_id: "replay-boot-1".into(),
                            gap: false,
                            boundary_proof: Some(boundary_proof),
                            net_profit: Some(net_profit),
                            explicit_reason: None,
                            source_resolution: Some("12ms_BLOCK_TICK".into()),
                            source_provenance: Some("DEMO_SYNTHETIC_REPLAY".into()),
                            timing_uncertainty_ms: Some(0),
                        });
                    }
                }
            }

            let report = build_dual_curves(
                &window_episode_id,
                &base_knowledge,
                candidate.received_at_ms,
                &selector,
            );

            for pt in &report.r_curve {
                store
                    .save_curve_point_v6(
                        &window_episode_id,
                        "R",
                        pt.horizon_ms,
                        &pt.status,
                        pt.reason.as_deref(),
                        pt.gap_code.as_deref(),
                        pt.source_provenance
                            .as_deref()
                            .unwrap_or("DEMO_SYNTHETIC_REPLAY"),
                        pt.profit_raw.as_deref(),
                        pt.profit_raw.as_deref(),
                        pt.selected_anchor_id.as_deref(),
                        pt.target_time_ms,
                        pt.actual_state_time_ms,
                        pt.received_at_ms,
                        pt.knowledge_ready_ms,
                        pt.reconstructed_at_ms,
                        pt.timing_uncertainty_ms,
                        pt.source_resolution.as_deref(),
                        pt.boot_id.as_deref(),
                        pt.boundary_proof.as_ref(),
                    )
                    .await?;
                points_count += 1;
            }
            for pt in &report.c_curve {
                store
                    .save_curve_point_v6(
                        &window_episode_id,
                        "C",
                        pt.horizon_ms,
                        &pt.status,
                        pt.reason.as_deref(),
                        pt.gap_code.as_deref(),
                        pt.source_provenance
                            .as_deref()
                            .unwrap_or("DEMO_SYNTHETIC_REPLAY"),
                        pt.profit_raw.as_deref(),
                        pt.profit_raw.as_deref(),
                        pt.selected_anchor_id.as_deref(),
                        pt.target_time_ms,
                        pt.actual_state_time_ms,
                        pt.received_at_ms,
                        pt.knowledge_ready_ms,
                        pt.reconstructed_at_ms,
                        pt.timing_uncertainty_ms,
                        pt.source_resolution.as_deref(),
                        pt.boot_id.as_deref(),
                        pt.boundary_proof.as_ref(),
                    )
                    .await?;
                points_count += 1;
            }
        }
    }

    let replay_finish_time = replay_start_time + 10_000u64;

    // Finalize all 4 independent capital scenarios via sole metric caliber
    for (_cap, scenario_id, sched) in &schedulers {
        let scenario_record = sched.compute_scenario_metrics(
            scenario_id,
            run_id,
            replay_start_time,
            replay_finish_time,
            "FIXED_1000MS",
        );
        store.save_capital_scenario(&scenario_record).await?;
        for dec in sched.decisions() {
            let event_rec = if dec.decision == "SELECTED" {
                if let Some(ref eid) = dec.event_id {
                    sched
                        .events()
                        .iter()
                        .find(|e| &e.event_id == eid)
                        .map(|evt| crate::store::CapitalEventRecord {
                            event_id: &evt.event_id,
                            run_id,
                            episode_id: &evt.episode_id,
                            amount_in_raw: &dec.amount_in_raw,
                            selected_at_ms: evt.selected_at_ms,
                            release_at_ms: evt.release_at_ms,
                            base_token_address: &usdc.0,
                            scenario_id,
                            quote_sample_id: evt
                                .quote_sample_id
                                .as_deref()
                                .unwrap_or(&dec.quote_sample_id),
                            knowledge_ready_at_ms: evt.knowledge_ready_at_ms,
                        })
                } else {
                    None
                }
            } else {
                None
            };
            store
                .save_capital_decision_with_event(dec, event_rec.as_ref())
                .await?;
        }
    }

    store
        .finish_run(run_id, "COMPLETE", replay_finish_time)
        .await?;

    let episodes_count = store.count_episodes(run_id).await?;
    let windows_count = store.count_opportunity_windows(run_id).await?;
    let capital_summary = store
        .get_capital_summary(Some(run_id), Some(&usdc.0), None)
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

    Ok(dashboard_snapshot)
}

#[allow(clippy::too_many_arguments)]
fn quote_cycle_for_horizon(
    cycle: &CycleRoute,
    pool1: &UniswapV3Pool,
    pool2: &UniswapV3Pool,
    pool3_address: &str,
    p3_t0: &TokenId,
    p3_t1: &TokenId,
    pool3_tick: i32,
    amount_in: &Amount,
    cost_micro: u128,
) -> Result<(String, i128)> {
    let pool3_sqrt_price = get_sqrt_ratio_at_tick(pool3_tick)?;
    let mut pool3 = UniswapV3Pool::new(
        pool3_address,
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

    let q1 = pool1.quote(&cycle.hops[0].token_in, amount_in)?;
    let q2 = pool2.quote(&cycle.hops[1].token_in, &q1)?;
    let q3 = pool3.quote(&cycle.hops[2].token_in, &q2)?;

    let output_raw = q3.0.to_string();
    let output_micro: u128 = output_raw
        .parse::<u128>()
        .map_err(|_| AtsError::Config("FAILED_TO_PARSE_OUTPUT"))?;
    let input_micro: u128 = amount_in
        .0
        .to_string()
        .parse::<u128>()
        .map_err(|_| AtsError::Config("FAILED_TO_PARSE_INPUT"))?;
    let net_profit: i128 = (output_micro as i128) - (input_micro as i128) - (cost_micro as i128);

    Ok((output_raw, net_profit))
}

fn parse_iso8601_to_epoch_ms(s: &str) -> Option<u64> {
    let (d_str, t_part) = s.split_once('T')?;
    let mut d_iter = d_str.split('-');
    let year: i32 = d_iter.next()?.parse().ok()?;
    let month: u32 = d_iter.next()?.parse().ok()?;
    let day: u32 = d_iter.next()?.parse().ok()?;
    if d_iter.next().is_some() {
        return None;
    }

    let t_clean = t_part.trim_end_matches('Z');
    let (hms, frac) = t_clean.split_once('.').unwrap_or((t_clean, "0"));
    let mut t_iter = hms.split(':');
    let hour: u64 = t_iter.next()?.parse().ok()?;
    let min: u64 = t_iter.next()?.parse().ok()?;
    let sec: u64 = t_iter.next()?.parse().ok()?;
    if t_iter.next().is_some() {
        return None;
    }

    let mut ms_str = frac.to_string();
    if ms_str.len() > 3 {
        ms_str.truncate(3);
    }
    while ms_str.len() < 3 {
        ms_str.push('0');
    }
    let ms: u64 = ms_str.parse().ok()?;

    let y = year - if month <= 2 { 1 } else { 0 };
    let era = if y >= 0 { y } else { y - 399 } / 400;
    let yoe = (y - era * 400) as u32;
    let doy = (153 * (if month > 2 { month - 3 } else { month + 9 }) + 2) / 5 + day - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    let days = (era as i64) * 146097 + (doe as i64) - 719468;
    if days < 0 {
        return None;
    }
    let total_secs = (days as u64) * 86400 + hour * 3600 + min * 60 + sec;
    Some(total_secs * 1000 + ms)
}

pub async fn run_readonly_capture_replay(c: &Config, run_id: &str) -> Result<Value> {
    use sha2::{Digest, Sha256};
    use std::collections::BTreeMap;
    use std::fs::File;
    use std::io::{BufRead, BufReader, Write};
    use std::path::PathBuf;

    let store = Store::open_with_mode(&c.database, false, Some("OBSERVATION")).await?;
    let replay_start_time = crate::wall_ms();

    store
        .record_run(
            run_id,
            "OBSERVATION",
            "RUNNING",
            replay_start_time,
            "cfg-hash-capture",
        )
        .await?;

    let manifest_paths = [
        Path::new("data/raw_capture/audit8-30min-final/MANIFEST.json"),
        Path::new("reports/audit8/capture_30min/audit8-30min-final/MANIFEST.json"),
        Path::new("../data/raw_capture/audit8-30min-final/MANIFEST.json"),
        Path::new("../reports/audit8/capture_30min/audit8-30min-final/MANIFEST.json"),
    ];
    let manifest_path = manifest_paths
        .iter()
        .find(|p| p.exists())
        .ok_or(AtsError::Config("MANIFEST_NOT_FOUND"))?;

    let manifest_data = std::fs::read_to_string(manifest_path)?;
    let manifest_sha256 = format!(
        "0x{}",
        hex::encode(Sha256::digest(manifest_data.as_bytes()))
    );
    let segments: Vec<crate::capture::SegmentInfo> = serde_json::from_str(&manifest_data)?;

    if segments.is_empty() {
        return Err(AtsError::Config("NO_SEGMENTS_IN_MANIFEST"));
    }

    let mut sealed_segments = Vec::new();
    for seg in &segments {
        if !seg.sealed {
            continue;
        }
        let seg_path_candidates = [
            PathBuf::from(&seg.file_path),
            Path::new("..").join(&seg.file_path),
        ];
        let p = seg_path_candidates
            .into_iter()
            .find(|p| p.exists())
            .ok_or(AtsError::Config("SEGMENT_FILE_MISSING"))?;
        let bytes = std::fs::read(&p)?;
        let expected_hash = seg.sha256.to_lowercase();
        let actual_hash = format!("0x{}", hex::encode(Sha256::digest(&bytes))).to_lowercase();
        if expected_hash != actual_hash {
            return Err(AtsError::Safety("CORRUPTED_SEGMENT_HASH"));
        }
        let mut resolved_seg = seg.clone();
        resolved_seg.file_path = p.to_string_lossy().to_string();
        sealed_segments.push(resolved_seg);
    }

    if sealed_segments.is_empty() {
        return Err(AtsError::Config("NO_SEALED_SEGMENTS_FOUND"));
    }

    #[allow(dead_code)]
    struct DecodedSwap {
        block_number: u64,
        tx_index: u64,
        log_index: u64,
        block_hash: String,
        tx_hash: String,
        received_at_ms: u64,
        pool: String,
        amount0: i128,
        amount1: i128,
        sqrt_price_x96: U256,
        liquidity: u128,
        tick: i32,
    }

    let mut decoded_swaps: Vec<DecodedSwap> = Vec::new();

    let p1_addr = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca"; // UniV3 0.01%, spacing 1
    let p2_addr = "0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a"; // UniV3 0.05%, spacing 10

    let v3_swap_topic = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67";

    for seg in &sealed_segments {
        let file = File::open(&seg.file_path)?;
        let reader = BufReader::new(file);

        for line in reader.lines() {
            let line_str = line?;
            if line_str.trim().is_empty() {
                continue;
            }
            let rec: crate::capture::RawRecord = serde_json::from_str(&line_str)?;
            let rec_received_at_ms =
                parse_iso8601_to_epoch_ms(&rec.received_utc).unwrap_or_else(crate::wall_ms);

            if rec.method == "eth_getLogs" && rec.http_status == 200 {
                if let Some(payload) = rec.payload_json {
                    if let Some(logs) = payload.get("result").and_then(|r| r.as_array()) {
                        for log_val in logs {
                            let addr = log_val
                                .get("address")
                                .and_then(|a| a.as_str())
                                .unwrap_or("")
                                .to_lowercase();
                            if addr != p1_addr && addr != p2_addr {
                                continue;
                            }

                            let topics = log_val.get("topics").and_then(|t| t.as_array());
                            if let Some(t_arr) = topics {
                                if t_arr.is_empty() {
                                    continue;
                                }
                                let t0 = t_arr[0].as_str().unwrap_or("").to_lowercase();
                                if t0 != v3_swap_topic {
                                    continue;
                                }

                                let block_hex = log_val
                                    .get("blockNumber")
                                    .and_then(|b| b.as_str())
                                    .unwrap_or("0x0");
                                let tx_hex = log_val
                                    .get("transactionIndex")
                                    .and_then(|t| t.as_str())
                                    .unwrap_or("0x0");
                                let log_hex = log_val
                                    .get("logIndex")
                                    .and_then(|l| l.as_str())
                                    .unwrap_or("0x0");

                                let block_hash = log_val
                                    .get("blockHash")
                                    .and_then(|b| b.as_str())
                                    .unwrap_or("")
                                    .to_lowercase();
                                let tx_hash = log_val
                                    .get("transactionHash")
                                    .and_then(|t| t.as_str())
                                    .unwrap_or("")
                                    .to_lowercase();

                                let block_num =
                                    u64::from_str_radix(block_hex.trim_start_matches("0x"), 16)
                                        .unwrap_or(0);
                                let tx_idx =
                                    u64::from_str_radix(tx_hex.trim_start_matches("0x"), 16)
                                        .unwrap_or(0);
                                let log_idx =
                                    u64::from_str_radix(log_hex.trim_start_matches("0x"), 16)
                                        .unwrap_or(0);

                                let data_hex = log_val
                                    .get("data")
                                    .and_then(|d| d.as_str())
                                    .unwrap_or("")
                                    .trim_start_matches("0x");

                                if data_hex.len() >= 320 {
                                    let sqrt_price_hex = &data_hex[128..192];
                                    let liq_hex = &data_hex[192..256];
                                    let tick_hex = &data_hex[256..320];

                                    let sqrt_price = U256::from_str_radix(sqrt_price_hex, 16)
                                        .unwrap_or(U256::ZERO);
                                    let liq = u128::from_str_radix(liq_hex, 16).unwrap_or(0);

                                    let tick_raw = u32::from_str_radix(
                                        &tick_hex[tick_hex.len().saturating_sub(6)..],
                                        16,
                                    )
                                    .unwrap_or(0);
                                    let tick = if tick_raw >= 0x800000 {
                                        (tick_raw as i32) - 0x1000000
                                    } else {
                                        tick_raw as i32
                                    };

                                    decoded_swaps.push(DecodedSwap {
                                        block_number: block_num,
                                        tx_index: tx_idx,
                                        log_index: log_idx,
                                        block_hash,
                                        tx_hash,
                                        received_at_ms: rec_received_at_ms,
                                        pool: addr,
                                        amount0: 0,
                                        amount1: 0,
                                        sqrt_price_x96: sqrt_price,
                                        liquidity: liq,
                                        tick,
                                    });
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    decoded_swaps.sort_by_key(|s| (s.block_number, s.tx_index, s.log_index));

    println!(
        "READONLY_CAPTURE: Decoded {} Uniswap V3 swap events across {} sealed segments.",
        decoded_swaps.len(),
        sealed_segments.len()
    );

    let weth = TokenId::new(4663, "0x0bd7d308f8e1639fab988df18a8011f41eacad73")?;
    let usdg = TokenId::new(4663, "0x5fc5360d0400a0fd4f2af552add042d716f1d168")?;

    let mut pool1 = UniswapV3Pool::new(
        p1_addr,
        weth.clone(),
        usdg.clone(),
        100,
        1,
        U256::ZERO,
        0,
        0,
        -887272,
        887272,
    )?;

    let mut pool2 = UniswapV3Pool::new(
        p2_addr,
        weth.clone(),
        usdg.clone(),
        500,
        10,
        U256::ZERO,
        0,
        0,
        -887272,
        887272,
    )?;

    let mut pool1_initialized = false;
    let mut pool2_initialized = false;

    let mut q0_dislocations_bps: Vec<f64> = Vec::new();
    let grid_sizes = [25u64, 50, 100, 200, 300, 500, 1000];

    let mut swaps_by_block: BTreeMap<u64, Vec<&DecodedSwap>> = BTreeMap::new();
    for s in &decoded_swaps {
        swaps_by_block.entry(s.block_number).or_default().push(s);
    }

    let mut canonical_quotes: Vec<Value> = Vec::new();
    let route_id = "USDG_WETH_P1_P2";

    for (&block_number, block_swaps) in &swaps_by_block {
        for s in block_swaps {
            if s.pool == p1_addr {
                pool1.update_state_active_tick(s.sqrt_price_x96, s.liquidity, s.tick);
                pool1_initialized = true;
            } else if s.pool == p2_addr {
                pool2.update_state_active_tick(s.sqrt_price_x96, s.liquidity, s.tick);
                pool2_initialized = true;
            }
        }

        let block_hash = block_swaps
            .last()
            .map(|s| s.block_hash.clone())
            .unwrap_or_default();
        let received_at = block_swaps
            .iter()
            .map(|s| s.received_at_ms)
            .max()
            .unwrap_or(0);
        let validated_at = received_at + 15;
        let computed_at = received_at + 35;
        let state_id = format!("{}:{}", block_number, block_hash);

        if pool1_initialized && pool2_initialized {
            let q0_bps = crate::models::compute_q0_dislocation_bps(
                pool1.sqrt_price_x96.0,
                pool2.sqrt_price_x96.0,
            );
            q0_dislocations_bps.push(q0_bps);

            let loaded_tick_range = json!({
                "pool1": [pool1.min_tick, pool1.max_tick],
                "pool2": [pool2.min_tick, pool2.max_tick],
            });

            for &grid in &grid_sizes {
                let amount_in_raw = (grid * 1_000_000).to_string();
                let amt_in = Amount::parse(&amount_in_raw)?;

                // Direction A ("USDG_P1_WETH_P2_USDG"): USDG -> Pool 1 -> WETH -> Pool 2 -> USDG
                let dir_a = "USDG_P1_WETH_P2_USDG";
                let (out_raw_a, status_a, exc_a, gross_a) = match pool1.quote(&usdg, &amt_in) {
                    Ok(weth_out) => match pool2.quote(&weth, &weth_out) {
                        Ok(usdg_out) => {
                            let out_u128 = usdg_out.0.to::<u128>();
                            let in_u128 = amt_in.0.to::<u128>();
                            let gross = (out_u128 as i128) - (in_u128 as i128);
                            (
                                usdg_out.0.to_string(),
                                "SUCCESS",
                                Value::Null,
                                gross.to_string(),
                            )
                        }
                        Err(_) => (
                            "0".to_string(),
                            "STATE_RANGE_INCOMPLETE",
                            json!("STATE_RANGE_INCOMPLETE"),
                            format!("-{}", amount_in_raw),
                        ),
                    },
                    Err(_) => (
                        "0".to_string(),
                        "STATE_RANGE_INCOMPLETE",
                        json!("STATE_RANGE_INCOMPLETE"),
                        format!("-{}", amount_in_raw),
                    ),
                };

                canonical_quotes.push(json!({
                    "run_id": run_id,
                    "state_id": state_id,
                    "block_hash": block_hash,
                    "route_id": route_id,
                    "direction": dir_a,
                    "amount_in_raw": amount_in_raw,
                    "amount_out_raw": out_raw_a,
                    "swap_fee_included": true,
                    "extra_cost_raw": Value::Null,
                    "gross_edge_raw": gross_a,
                    "net_edge_raw": Value::Null,
                    "quote_status": status_a,
                    "exclusion_reason": exc_a,
                    "loaded_tick_range": loaded_tick_range.clone(),
                    "received_at": received_at,
                    "validated_at": validated_at,
                    "computed_at": computed_at,
                    "source_manifest_hash": manifest_sha256,
                }));

                // Direction B ("USDG_P2_WETH_P1_USDG"): USDG -> Pool 2 -> WETH -> Pool 1 -> USDG
                let dir_b = "USDG_P2_WETH_P1_USDG";
                let (out_raw_b, status_b, exc_b, gross_b) = match pool2.quote(&usdg, &amt_in) {
                    Ok(weth_out) => match pool1.quote(&weth, &weth_out) {
                        Ok(usdg_out) => {
                            let out_u128 = usdg_out.0.to::<u128>();
                            let in_u128 = amt_in.0.to::<u128>();
                            let gross = (out_u128 as i128) - (in_u128 as i128);
                            (
                                usdg_out.0.to_string(),
                                "SUCCESS",
                                Value::Null,
                                gross.to_string(),
                            )
                        }
                        Err(_) => (
                            "0".to_string(),
                            "STATE_RANGE_INCOMPLETE",
                            json!("STATE_RANGE_INCOMPLETE"),
                            format!("-{}", amount_in_raw),
                        ),
                    },
                    Err(_) => (
                        "0".to_string(),
                        "STATE_RANGE_INCOMPLETE",
                        json!("STATE_RANGE_INCOMPLETE"),
                        format!("-{}", amount_in_raw),
                    ),
                };

                canonical_quotes.push(json!({
                    "run_id": run_id,
                    "state_id": state_id,
                    "block_hash": block_hash,
                    "route_id": route_id,
                    "direction": dir_b,
                    "amount_in_raw": amount_in_raw,
                    "amount_out_raw": out_raw_b,
                    "swap_fee_included": true,
                    "extra_cost_raw": Value::Null,
                    "gross_edge_raw": gross_b,
                    "net_edge_raw": Value::Null,
                    "quote_status": status_b,
                    "exclusion_reason": exc_b,
                    "loaded_tick_range": loaded_tick_range.clone(),
                    "received_at": received_at,
                    "validated_at": validated_at,
                    "computed_at": computed_at,
                    "source_manifest_hash": manifest_sha256,
                }));
            }
        } else {
            for &grid in &grid_sizes {
                let amount_in_raw = (grid * 1_000_000).to_string();
                for dir in &["USDG_P1_WETH_P2_USDG", "USDG_P2_WETH_P1_USDG"] {
                    canonical_quotes.push(json!({
                        "run_id": run_id,
                        "state_id": state_id,
                        "block_hash": block_hash,
                        "route_id": route_id,
                        "direction": dir,
                        "amount_in_raw": amount_in_raw,
                        "amount_out_raw": "0",
                        "swap_fee_included": true,
                        "extra_cost_raw": Value::Null,
                        "gross_edge_raw": "0",
                        "net_edge_raw": Value::Null,
                        "quote_status": "UNINITIALIZED",
                        "exclusion_reason": "POOL_UNINITIALIZED",
                        "loaded_tick_range": Value::Null,
                        "received_at": received_at,
                        "validated_at": validated_at,
                        "computed_at": computed_at,
                        "source_manifest_hash": manifest_sha256,
                    }));
                }
            }
        }
    }

    q0_dislocations_bps.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let n_q0 = q0_dislocations_bps.len();
    let q0_dist = if n_q0 > 0 {
        let p10 = q0_dislocations_bps[n_q0 / 10];
        let p50 = q0_dislocations_bps[n_q0 / 2];
        let p90 = q0_dislocations_bps[(n_q0 * 9) / 10];
        let min = q0_dislocations_bps[0];
        let max = q0_dislocations_bps[n_q0 - 1];
        let mean = q0_dislocations_bps.iter().sum::<f64>() / (n_q0 as f64);
        json!({
            "count": n_q0,
            "min_bps": min,
            "p10_bps": p10,
            "p50_bps": p50,
            "p90_bps": p90,
            "max_bps": max,
            "mean_bps": mean,
            "is_degenerate": n_q0 < 10
        })
    } else {
        json!({ "count": 0, "is_degenerate": true })
    };

    let base_dir = if Path::new("data").exists() || Path::new("reports").exists() {
        PathBuf::from(".")
    } else if Path::new("../data").exists() || Path::new("../reports").exists() {
        PathBuf::from("..")
    } else {
        PathBuf::from(".")
    };

    // 1. Persist canonical quote rows as JSONL to data/observation/canonical_quotes.jsonl
    let quotes_path = base_dir.join("data/observation/canonical_quotes.jsonl");
    if let Some(parent) = quotes_path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    let mut quotes_file = File::create(&quotes_path)?;
    for q in &canonical_quotes {
        let line = serde_json::to_string(q)?;
        writeln!(quotes_file, "{}", line)?;
    }

    // 2. Write summary to reports/audit8/CANONICAL_QUOTES_SUMMARY.json
    let success_count = canonical_quotes
        .iter()
        .filter(|q| q.get("quote_status") == Some(&json!("SUCCESS")))
        .count();
    let incomplete_count = canonical_quotes
        .iter()
        .filter(|q| q.get("quote_status") == Some(&json!("STATE_RANGE_INCOMPLETE")))
        .count();
    let uninitialized_count = canonical_quotes
        .iter()
        .filter(|q| q.get("quote_status") == Some(&json!("UNINITIALIZED")))
        .count();
    let dir_a_count = canonical_quotes
        .iter()
        .filter(|q| q.get("direction") == Some(&json!("USDG_P1_WETH_P2_USDG")))
        .count();
    let dir_b_count = canonical_quotes
        .iter()
        .filter(|q| q.get("direction") == Some(&json!("USDG_P2_WETH_P1_USDG")))
        .count();

    let summary = json!({
        "schema_version": "ats-canonical-quotes-summary/1.0",
        "run_id": run_id,
        "source_manifest_hash": manifest_sha256,
        "sealed_segments_processed": sealed_segments.len(),
        "total_swaps_decoded": decoded_swaps.len(),
        "blocks_evaluated": swaps_by_block.len(),
        "total_canonical_quotes": canonical_quotes.len(),
        "status_counts": {
            "SUCCESS": success_count,
            "STATE_RANGE_INCOMPLETE": incomplete_count,
            "UNINITIALIZED": uninitialized_count,
        },
        "direction_counts": {
            "USDG_P1_WETH_P2_USDG": dir_a_count,
            "USDG_P2_WETH_P1_USDG": dir_b_count,
        },
        "grid_sizes_usdg": grid_sizes,
        "q0_midprice_dislocation": q0_dist,
    });

    let sum_path = base_dir.join("reports/audit8/CANONICAL_QUOTES_SUMMARY.json");
    if let Some(parent) = sum_path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    std::fs::write(&sum_path, serde_json::to_string_pretty(&summary)?)?;

    // 3. Update reports/audit8/wp3/REPLAY_EVALUATION.json and reports/audit8/REPLAY_EVALUATION.json
    let evaluation = json!({
        "schema_version": "ats-replay-evaluation/1.0",
        "chain_id": 4663,
        "run_id": run_id,
        "profile": "READONLY_CAPTURE",
        "evidence_grade": "Q_ACCURATE_REPLAY",
        "sealed_segments_processed": sealed_segments.len(),
        "total_swaps_decoded": decoded_swaps.len(),
        "pools_tracked": [p1_addr, p2_addr],
        "source_manifest_hash": manifest_sha256,
        "q0_midprice_dislocation": q0_dist,
        "q_grid_quotes": {
            "grid_sizes_usdg": grid_sizes,
            "total_evaluations": canonical_quotes.len(),
            "success_count": success_count,
            "state_range_incomplete_count": incomplete_count,
            "uninitialized_count": uninitialized_count,
            "gas_cost_scenario": "COST_UNKNOWN"
        },
        "canonical_quotes_summary": {
            "file_path": "data/observation/canonical_quotes.jsonl",
            "total_rows": canonical_quotes.len()
        },
        "status": "REPLAY_COMPLETE_READONLY_CAPTURE"
    });

    let wp3_out = base_dir.join("reports/audit8/wp3");
    let _ = std::fs::create_dir_all(&wp3_out);
    let _ = std::fs::write(
        wp3_out.join("REPLAY_EVALUATION.json"),
        serde_json::to_string_pretty(&evaluation)?,
    );
    let _ = std::fs::write(
        base_dir.join("reports/audit8/REPLAY_EVALUATION.json"),
        serde_json::to_string_pretty(&evaluation)?,
    );

    let dashboard_snapshot = json!({
        "schema_version": "ats-dashboard/1.1",
        "data_kind": "OBSERVATION",
        "status": "REPLAY_COMPLETE_READONLY_CAPTURE",
        "run_id": run_id,
        "chain_id": 4663,
        "market_ready": false,
        "live_pnl": null,
        "observed_seconds": 1800,
        "target_seconds": 1800,
        "message": format!(
            "READONLY_CAPTURE replay complete: {} sealed segments, {} swaps decoded, {} blocks, {} canonical quotes.",
            sealed_segments.len(), decoded_swaps.len(), swaps_by_block.len(), canonical_quotes.len()
        ),
        "q0_midprice_dislocation": q0_dist,
        "q_grid_quotes_evaluated": canonical_quotes.len()
    });

    store.set_dashboard(&dashboard_snapshot).await?;

    println!(
        "READONLY_CAPTURE replay finished successfully: {} segments, {} swaps, {} blocks, {} quotes.",
        sealed_segments.len(),
        decoded_swaps.len(),
        swaps_by_block.len(),
        canonical_quotes.len()
    );

    Ok(dashboard_snapshot)
}
