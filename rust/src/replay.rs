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

pub async fn run_readonly_capture_replay(c: &Config, run_id: &str) -> Result<Value> {
    use sha2::{Digest, Sha256};
    use std::fs::File;
    use std::io::{BufRead, BufReader};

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
    ];
    let manifest_path = manifest_paths
        .iter()
        .find(|p| p.exists())
        .ok_or(AtsError::Config("MANIFEST_NOT_FOUND"))?;

    let manifest_data = std::fs::read_to_string(manifest_path)?;
    let segments: Vec<crate::capture::SegmentInfo> = serde_json::from_str(&manifest_data)?;

    if segments.is_empty() {
        return Err(AtsError::Config("NO_SEGMENTS_IN_MANIFEST"));
    }

    let mut sealed_segments = Vec::new();
    for seg in &segments {
        if !seg.sealed {
            continue;
        }
        let p = Path::new(&seg.file_path);
        if !p.exists() {
            return Err(AtsError::Config("SEGMENT_FILE_MISSING"));
        }
        let bytes = std::fs::read(p)?;
        let expected_hash = seg.sha256.to_lowercase();
        let actual_hash = format!("0x{}", hex::encode(Sha256::digest(&bytes))).to_lowercase();
        if expected_hash != actual_hash {
            return Err(AtsError::Safety("CORRUPTED_SEGMENT_HASH"));
        }
        sealed_segments.push(seg.clone());
    }

    if sealed_segments.is_empty() {
        return Err(AtsError::Config("NO_SEALED_SEGMENTS_FOUND"));
    }

    struct DecodedSwap {
        block_number: u64,
        tx_index: u64,
        log_index: u64,
        pool: String,
        amount0: i128,
        amount1: i128,
        sqrt_price_x96: U256,
        liquidity: u128,
        tick: i32,
    }

    let mut decoded_swaps: Vec<DecodedSwap> = Vec::new();

    let p1_addr = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca"; // UniV3 0.01%
    let p2_addr = "0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a"; // UniV3 0.05%
    let p3_addr = "0xd4eb21209c4d6093f80b5b84f5c45cc093ea14a3"; // UniV3 USDG/NVDA 0.05%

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
            if rec.method == "eth_getLogs" && rec.http_status == 200 {
                if let Some(payload) = rec.payload_json {
                    if let Some(logs) = payload.get("result").and_then(|r| r.as_array()) {
                        for log_val in logs {
                            let addr = log_val
                                .get("address")
                                .and_then(|a| a.as_str())
                                .unwrap_or("")
                                .to_lowercase();
                            if addr != p1_addr && addr != p2_addr && addr != p3_addr {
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

                                let block_num = u64::from_str_radix(
                                    block_hex.trim_start_matches("0x"),
                                    16,
                                )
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

                                    let sqrt_price =
                                        U256::from_str_radix(sqrt_price_hex, 16).unwrap_or(U256::ZERO);
                                    let liq =
                                        u128::from_str_radix(liq_hex, 16).unwrap_or(0);

                                    let tick_raw = u32::from_str_radix(&tick_hex[tick_hex.len().saturating_sub(6)..], 16).unwrap_or(0);
                                    let tick = if tick_raw >= 0x800000 {
                                        (tick_raw as i32) - 0x1000000
                                    } else {
                                        tick_raw as i32
                                    };

                                    decoded_swaps.push(DecodedSwap {
                                        block_number: block_num,
                                        tx_index: tx_idx,
                                        log_index: log_idx,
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
        U256::from(1) << 96,
        0,
        1,
        -887272,
        887272,
    )?;

    let mut pool2 = UniswapV3Pool::new(
        p2_addr,
        weth.clone(),
        usdg.clone(),
        500,
        10,
        U256::from(1) << 96,
        0,
        1,
        -887272,
        887272,
    )?;

    let mut q0_dislocations_bps: Vec<f64> = Vec::new();
    let mut q_quotes_evaluated = 0usize;
    let mut q_range_incomplete_count = 0usize;

    let grid_sizes = [25u64, 50, 100, 200, 300, 500, 1000];

    for s in &decoded_swaps {
        if s.pool == p1_addr {
            let _ = pool1.apply_swap(s.amount0, s.amount1, s.sqrt_price_x96, s.liquidity, s.tick);
        } else if s.pool == p2_addr {
            let _ = pool2.apply_swap(s.amount0, s.amount1, s.sqrt_price_x96, s.liquidity, s.tick);
        }

        if pool1.sqrt_price_x96.0 > U256::ZERO && pool2.sqrt_price_x96.0 > U256::ZERO {
            let p1_sq = pool1.sqrt_price_x96.0;
            let p2_sq = pool2.sqrt_price_x96.0;
            let diff = if p1_sq > p2_sq { p1_sq - p2_sq } else { p2_sq - p1_sq };
            let ratio_bps = (diff * U256::from(10000)) / p1_sq;
            let bps_f = ratio_bps.to::<u64>() as f64;
            q0_dislocations_bps.push(bps_f);

            for &cap in &grid_sizes {
                q_quotes_evaluated += 1;
                let amt_raw = (cap * 1_000_000).to_string();
                if let Ok(amt) = Amount::parse(&amt_raw) {
                    match pool1.quote(&usdg, &amt) {
                        Ok(weth_out) => {
                            match pool2.quote(&weth, &weth_out) {
                                Ok(_) => {}
                                Err(_) => {
                                    q_range_incomplete_count += 1;
                                }
                            }
                        }
                        Err(_) => {
                            q_range_incomplete_count += 1;
                        }
                    }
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

    let evaluation = json!({
        "schema_version": "ats-replay-evaluation/1.0",
        "chain_id": 4663,
        "run_id": run_id,
        "profile": "READONLY_CAPTURE",
        "evidence_grade": "Q_ACCURATE_REPLAY",
        "sealed_segments_processed": sealed_segments.len(),
        "total_swaps_decoded": decoded_swaps.len(),
        "pools_tracked": [p1_addr, p2_addr, p3_addr],
        "q0_midprice_dislocation": q0_dist,
        "q_grid_quotes": {
            "grid_sizes_usdg": grid_sizes,
            "total_evaluations": q_quotes_evaluated,
            "state_range_incomplete_count": q_range_incomplete_count,
            "gas_cost_scenario": "COST_UNKNOWN"
        },
        "status": "REPLAY_COMPLETE_READONLY_CAPTURE"
    });

    let out_dir = Path::new("reports/audit8/wp3");
    let _ = std::fs::create_dir_all(out_dir);
    let _ = std::fs::write(out_dir.join("REPLAY_EVALUATION.json"), serde_json::to_string_pretty(&evaluation)?);
    let _ = std::fs::write(Path::new("reports/audit8/REPLAY_EVALUATION.json"), serde_json::to_string_pretty(&evaluation)?);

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
        "message": format!("READONLY_CAPTURE replay complete: {} sealed segments, {} swaps decoded, {} Q0 evaluations, {} Q quotes.", sealed_segments.len(), decoded_swaps.len(), n_q0, q_quotes_evaluated),
        "q0_midprice_dislocation": q0_dist,
        "q_grid_quotes_evaluated": q_quotes_evaluated
    });

    store.set_dashboard(&dashboard_snapshot).await?;

    println!(
        "READONLY_CAPTURE replay finished successfully: {} segments, {} swaps, {} Q0 evals.",
        sealed_segments.len(), decoded_swaps.len(), n_q0
    );

    Ok(dashboard_snapshot)
}

