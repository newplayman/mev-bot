use rh_engine::corpus_writer::CorpusWriter;
use rh_engine::live_rpc::LiveRpcConfig;
use rh_engine::recording_rpc::SharedTapeRecorder;
use rh_engine::worker_pool::RpcWorkerPool;
use rh_hotpath::event::NodeFullLog;
use rh_replay::clock::ClockMode;
use rh_replay::config::Config;
use rh_replay::loader::{load_watchlist, open_reader, read_corpus_meta, CorpusReader};
use rh_replay::pipeline::{LogOutcome, Pipeline};
use rh_replay::replay::run_check_decisions;
use rh_replay::rpc::{RpcClient, RpcError, TapeRpc};
use rh_replay::types::{PairPersistenceTable, TaxCache};
use serde::Serialize;
use serde_json::json;
use std::fs::File;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpListener;
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::sync::Mutex;
use std::time::{Duration, Instant, SystemTime};
use tempfile::tempdir;

#[derive(Serialize)]
struct DecisionSignalJson {
    pool_cheap: String,
    pool_expensive: String,
    gate_outcome: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    estimate: Option<serde_json::Value>,
    #[serde(skip_serializing_if = "Option::is_none")]
    order: Option<serde_json::Value>,
}

#[derive(Serialize)]
struct DecisionLogJson {
    block: u64,
    #[serde(rename = "logIndex")]
    log_index: u64,
    recv_ns: u64,
    applied: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    skip_reason: Option<String>,
    signals: Vec<DecisionSignalJson>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    applied_jobs: Vec<rh_replay::pipeline::AppliedJob>,
}

fn spawn_fixture_rpc_server(
    tape_rpc: Arc<Mutex<TapeRpc>>,
) -> (String, Arc<AtomicBool>, std::thread::JoinHandle<()>) {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let url = format!("http://127.0.0.1:{}", port);
    let running = Arc::new(AtomicBool::new(true));
    let running_clone = running.clone();

    let handle = std::thread::spawn(move || {
        listener.set_nonblocking(true).unwrap();
        while running_clone.load(Ordering::Relaxed) {
            let (mut stream, _) = match listener.accept() {
                Ok(conn) => conn,
                Err(ref e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                    std::thread::sleep(Duration::from_millis(1));
                    continue;
                }
                Err(_) => break,
            };

            let tape_rpc_inner = tape_rpc.clone();
            let running_inner = running_clone.clone();

            std::thread::spawn(move || {
                let _ = stream.set_read_timeout(Some(Duration::from_millis(60000)));
                let mut reader = BufReader::new(match stream.try_clone() {
                    Ok(s) => s,
                    Err(_) => return,
                });

                while running_inner.load(Ordering::Relaxed) {
                    let mut line = String::new();
                    let mut content_length = 0usize;
                    loop {
                        line.clear();
                        match reader.read_line(&mut line) {
                            Ok(0) => return,
                            Ok(_) => {
                                let trimmed = line.trim();
                                if trimmed.is_empty() {
                                    break;
                                }
                                if let Some((k, v)) = trimmed.split_once(':') {
                                    if k.trim().eq_ignore_ascii_case("content-length") {
                                        content_length = v.trim().parse().unwrap_or(0);
                                    }
                                }
                            }
                            Err(e) if e.kind() == std::io::ErrorKind::WouldBlock || e.kind() == std::io::ErrorKind::TimedOut => {
                                if running_inner.load(Ordering::Relaxed) {
                                    continue;
                                } else {
                                    return;
                                }
                            }
                            Err(_) => return,
                        }
                    }
                    if content_length == 0 {
                        return;
                    }

                    let mut body = vec![0u8; content_length];
                    if reader.read_exact(&mut body).is_err() {
                        return;
                    }

                    let req_json: serde_json::Value = match serde_json::from_slice(&body) {
                        Ok(v) => v,
                        Err(_) => return,
                    };

                    let id = req_json.get("id").cloned().unwrap_or(json!(1));
                    let method = req_json.get("method").and_then(|m| m.as_str()).unwrap_or("");
                    let params = req_json
                        .get("params")
                        .and_then(|p| p.as_array())
                        .cloned()
                        .unwrap_or_default();

                    let resp_body = {
                        let mut lock = tape_rpc_inner.lock().unwrap();
                        let res = lock.call_raw(method, &params);
                        match res {
                            Ok((Some(res_str), _)) => {
                                json!({
                                    "jsonrpc": "2.0",
                                    "id": id,
                                    "result": res_str,
                                })
                            }
                            Ok((None, Some(err_str))) => {
                                json!({
                                    "jsonrpc": "2.0",
                                    "id": id,
                                    "error": { "code": -32000, "message": err_str },
                                })
                            }
                            Ok((None, None)) => {
                                json!({
                                    "jsonrpc": "2.0",
                                    "id": id,
                                    "result": "0x",
                                })
                            }
                            Err(e) => {
                                let err_msg: String = match e {
                                    RpcError::TapeMiss(m) => format!("TAPE_MISS: {m}"),
                                    RpcError::RpcFailed(m) => m,
                                    other => other.to_string(),
                                };
                                json!({
                                    "jsonrpc": "2.0",
                                    "id": id,
                                    "error": { "code": -32000, "message": err_msg },
                                })
                            }
                        }
                    };

                    let resp_bytes = serde_json::to_vec(&resp_body).unwrap();
                    let http_response = format!(
                        "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: keep-alive\r\n\r\n",
                        resp_bytes.len()
                    );

                    if stream.write_all(http_response.as_bytes()).is_err() {
                        return;
                    }
                    if stream.write_all(&resp_bytes).is_err() {
                        return;
                    }
                    let _ = stream.flush();
                }
            });
        }
    });

    (url, running, handle)
}

#[test]
fn test_synthetic_shadow_determinism_offline() {
    let realdata_dir = Path::new("/private/tmp/claude-501/-Volumes-My-Passport-Local-Migrations-mev-bot-work-20261004-mev-bot--claude-worktrees-nitro-node-deploy-plan-8d1928/ab44fd4d-077c-4217-a3be-e324e5a2f8b3/scratchpad/realdata");
    let f2_corpus = realdata_dir.join("f2.corpus.jsonl.gz");
    let f2_tape = realdata_dir.join("f2.tape.jsonl.gz");
    let watchlist_path = Path::new("/tmp/f2_watchlist.json");
    let tax_cache_path = realdata_dir.join("rh_tax_probe_cache.engine.20261005a.json");
    let pair_persistence_path = realdata_dir.join("pair_persistence_all3_f7976d5.json");

    if !f2_corpus.exists() || !f2_tape.exists() || !watchlist_path.exists() {
        eprintln!("[Determinism Test] Realdata files missing, skipping test.");
        return;
    }

    println!("[Determinism Test] Loading f2 tape fixture...");
    let tape_rpc_fixture = TapeRpc::from_file(&f2_tape).expect("Failed to load f2 tape");
    let tape_rpc_shared = Arc::new(Mutex::new(tape_rpc_fixture));

    let (fake_rpc_url, server_running, server_handle) =
        spawn_fixture_rpc_server(tape_rpc_shared.clone());
    println!("[Determinism Test] Spawned fake live RPC server at {fake_rpc_url}");

    let out_dir = tempdir().expect("Failed to create tempdir");
    let corpus_out_path = out_dir.path().join("corpus.jsonl.gz");
    let tape_out_path = out_dir.path().join("tape.jsonl.gz");
    let decisions_out_path = out_dir.path().join("decisions.jsonl");

    let tape_recorder =
        SharedTapeRecorder::from_path(&tape_out_path).expect("Failed to create SharedTapeRecorder");

    let rpc_cfg = LiveRpcConfig {
        url: fake_rpc_url.clone(),
        timeout: Duration::from_millis(500),
        allow_remote_rpc: false,
    };
    let worker_pool = RpcWorkerPool::spawn_live(4, rpc_cfg, Some(tape_recorder.clone()))
        .expect("Failed to spawn worker pool");

    let watchlist = load_watchlist(watchlist_path).expect("Failed to load watchlist");
    let tax_cache = TaxCache::load_from_file(&tax_cache_path).expect("Failed to load tax cache");
    let pair_persistence = PairPersistenceTable::load_from_file(&pair_persistence_path)
        .expect("Failed to load pair persistence");
    let corpus_meta = read_corpus_meta(&f2_corpus).expect("Failed to read corpus meta");

    let first_block = corpus_meta
        .as_ref()
        .and_then(|m| m.bootstrap_pinned_block.or(m.from_block))
        .unwrap_or(387140813);

    let shadow_cfg = Config {
        corpus: f2_corpus.clone(),
        oracle: None,
        decisions: None,
        watchlist: watchlist_path.to_path_buf(),
        out: out_dir.path().to_path_buf(),
        min_pool_usd_volume: 1000.0,
        max_mismatches: 200,
        tape: None,
        tax_cache: Some(tax_cache_path.clone()),
        pair_persistence: Some(pair_persistence_path.clone()),
        max_pair_close_le1_frac: 0.10,
        pair_persist_unknown: "allow".to_string(),
        min_pair_persist_p50_blocks: 0.0,
        min_net_profit_usd: 0.03,
        min_effective_excess_bps: 3.0,
        effective_fee_hurdle: "on".to_string(),
        skip_hooked_signals: true,
        max_quote_lag_blocks: 2,
        market_refs_interval: 60.0,
        bootstrap_concurrency: 16,
        dump_orders: None,
        eth_price_usd: corpus_meta.as_ref().and_then(|m| m.eth_price_usd),
        base_fee_gwei: 0.1,
        clock: ClockMode::Live,
    };

    let mut pl = Pipeline::new(
        &shadow_cfg,
        &watchlist,
        None,
        tax_cache,
        pair_persistence,
        shadow_cfg.eth_price_usd,
    );
    pl.set_worker_channels(worker_pool.job_sender(), worker_pool.result_receiver());
    pl.startup_eager_bootstrap_live(first_block);

    println!("[Determinism Test] Draining eager bootstrap across workers...");
    let drain_start = Instant::now();
    while !pl.eager_bootstrap_done && pl.in_flight_count() > 0 {
        pl.pump_bootstrap_results();
        if pl.in_flight_count() > 0 {
            std::thread::sleep(Duration::from_millis(2));
        }
    }
    println!(
        "[Determinism Test] Eager bootstrap complete in {:.2?}: initialized {} windows",
        drain_start.elapsed(),
        pl.lss.windows.values().filter(|w| w.window.initialized).count()
    );
    let _ = pl.take_applied_jobs();

    let mut corpus_writer = CorpusWriter::from_path_with_pinned_block(
        &corpus_out_path,
        Some(&fake_rpc_url),
        Some(first_block),
    )
    .expect("Failed to create CorpusWriter");
    let decisions_file = File::create(&decisions_out_path).expect("Failed to create decisions file");
    let mut decisions_writer = std::io::BufWriter::new(decisions_file);

    let corpus_file = open_reader(&f2_corpus).expect("Failed to open f2 corpus");
    let mut corpus_reader = CorpusReader::new(corpus_file);

    println!("[Determinism Test] Running synthetic shadow ingest over logs...");
    let mut total_logs = 0u64;
    let mut total_signals = 0u64;
    let mut applied_count = 0u64;

    while let Ok(Some(raw_log)) = corpus_reader.next_log() {
        let decoded = match raw_log.decode() {
            Ok(d) => d,
            Err(_) => continue,
        };

        let now_wall = SystemTime::now()
            .duration_since(SystemTime::UNIX_EPOCH)
            .map(|d| d.as_secs_f64())
            .unwrap_or(0.0);
        let now_ns = rh_hotpath::clock::mono_ns();

        let node_log = NodeFullLog {
            recv_ns: now_ns,
            parsed_ns: now_ns + 500,
            block: decoded.block,
            tx_hash: decoded.tx_hash,
            tx_index: decoded.tx_index,
            log_index: decoded.log_index,
            address: decoded.address,
            topic0: decoded.topics.first().copied().unwrap_or([0u8; 32]),
            removed: decoded.removed,
            data_len: decoded.data.len(),
            topics: decoded.topics.to_vec(),
            data: decoded.data.clone(),
            block_hash: None,
        };

        corpus_writer
            .write_log_with_wall(&node_log, Some(now_wall))
            .expect("Failed to write log to corpus");

        let mut live_decoded = decoded;
        live_decoded.recv_ns = Some(now_ns);
        live_decoded.recv_wall = Some(now_wall);

        let blk = live_decoded.block;
        let idx = live_decoded.log_index;
        let outcome = pl.handle_log(&live_decoded);
        let applied_jobs = pl.take_applied_jobs();

        let (applied, skip_reason, mapped_signals) = match outcome {
            LogOutcome::Applied { signals, .. } => {
                applied_count += 1;
                total_signals += signals.len() as u64;
                let mapped = signals
                    .into_iter()
                    .map(|s| DecisionSignalJson {
                        pool_cheap: s.signal.pool_cheap.to_hex(),
                        pool_expensive: s.signal.pool_expensive.to_hex(),
                        gate_outcome: s.gate_outcome,
                        estimate: s.estimate,
                        order: s.order,
                    })
                    .collect();
                (true, None, mapped)
            }
            LogOutcome::NotApplied { reason } => (false, Some(reason.to_string()), Vec::new()),
            LogOutcome::FeeAdjustment => (true, None, Vec::new()),
            LogOutcome::Liquidity => (true, None, Vec::new()),
        };

        let dec = DecisionLogJson {
            block: blk,
            log_index: idx,
            recv_ns: now_ns,
            applied,
            skip_reason,
            signals: mapped_signals,
            applied_jobs,
        };
        let line = serde_json::to_string(&dec).expect("Failed to serialize decision line");
        decisions_writer
            .write_all(line.as_bytes())
            .expect("Failed to write decision line");
        decisions_writer.write_all(b"\n").unwrap();

        total_logs += 1;
    }

    corpus_writer.finish().expect("Failed to finish corpus");
    decisions_writer.flush().expect("Failed to flush decisions");
    drop(decisions_writer);
    let _ = worker_pool.shutdown();
    let tape_records = tape_recorder.finish().expect("Failed to finish tape");

    // Hot thread must have issued 0 direct RPC calls
    assert_eq!(
        pl.hot_thread_rpc_calls,
        0,
        "Hot thread issued RPC calls directly in live mode!"
    );

    println!(
        "[Determinism Test] Synthetic shadow run completed: logs={total_logs}, applied={applied_count}, signals={total_signals}, tape_records={tape_records}"
    );

    // Stop mock server
    server_running.store(false, Ordering::Relaxed);
    let _ = server_handle.join();

    // -------------------------------------------------------------
    // Determinism check: replay with `--clock recorded` against generated corpus + tape + decisions
    // -------------------------------------------------------------
    println!("[Determinism Test] Starting determinism check with ClockMode::Recorded...");

    let check_cfg = Config {
        corpus: corpus_out_path,
        oracle: None,
        decisions: Some(decisions_out_path),
        watchlist: watchlist_path.to_path_buf(),
        out: out_dir.path().to_path_buf(),
        min_pool_usd_volume: 1000.0,
        max_mismatches: 200,
        tape: Some(tape_out_path),
        tax_cache: Some(tax_cache_path),
        pair_persistence: Some(pair_persistence_path),
        max_pair_close_le1_frac: 0.10,
        pair_persist_unknown: "allow".to_string(),
        min_pair_persist_p50_blocks: 0.0,
        min_net_profit_usd: 0.03,
        min_effective_excess_bps: 3.0,
        effective_fee_hurdle: "on".to_string(),
        skip_hooked_signals: true,
        max_quote_lag_blocks: 2,
        market_refs_interval: 60.0,
        bootstrap_concurrency: 16,
        dump_orders: None,
        eth_price_usd: corpus_meta.as_ref().and_then(|m| m.eth_price_usd),
        base_fee_gwei: 0.1,
        clock: ClockMode::Recorded,
    };

    let sockets_before = rh_engine::live_rpc::total_sockets_opened();
    let check_stats = run_check_decisions(&check_cfg).expect("Determinism check failed!");
    let sockets_after = rh_engine::live_rpc::total_sockets_opened();

    assert_eq!(
        sockets_before, sockets_after,
        "Replay must open zero sockets (assert)! sockets_before={}, sockets_after={}",
        sockets_before, sockets_after
    );
    assert_eq!(
        rh_engine::live_rpc::active_sockets(),
        0,
        "No active sockets should remain open after mock server and workers shut down"
    );

    assert_eq!(check_stats.tape_miss_count, 0, "Encountered tape misses!");
    assert_eq!(
        check_stats.logs_matched, total_logs,
        "Mismatch in total logs verified"
    );
    assert_eq!(
        check_stats.signals_matched, total_signals,
        "Mismatch in total signals verified"
    );
    assert!(check_stats.logs_matched > 0, "No logs were checked!");
    println!("[Determinism Test] PASSED 100% exact reproduction!");
}
