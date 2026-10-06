use crate::live_rpc::{LiveRpc, LiveRpcConfig, LiveRpcMetrics};
use crate::recording_rpc::{RecordingClient, RotatingRecordingClient, RotatingTapeRecorder, SharedTapeRecorder};
use crossbeam_channel::{bounded, Receiver, Sender};
use rh_replay::pipeline::{execute_bootstrap_job_with_rpc, WorkerJob, WorkerResult};
use rh_replay::rpc::RpcClient;
use std::sync::{Arc, Mutex};
use std::thread::{Builder, JoinHandle};

pub struct RpcWorkerPool {
    job_tx: Sender<WorkerJob>,
    result_rx: Receiver<WorkerResult>,
    handles: Vec<JoinHandle<()>>,
    live_metrics_slots: Vec<Arc<Mutex<Option<LiveRpcMetrics>>>>,
}

impl RpcWorkerPool {
    /// Spawns `num_workers` worker threads using the provided client factory.
    pub fn spawn<F>(num_workers: usize, mut client_factory: F) -> std::io::Result<Self>
    where
        F: FnMut(usize) -> Box<dyn RpcClient + Send>,
    {
        let (job_tx, job_rx) = bounded::<WorkerJob>(65536);
        let (result_tx, result_rx) = bounded::<WorkerResult>(65536);

        let mut handles = Vec::with_capacity(num_workers);
        for i in 0..num_workers {
            let mut rpc = client_factory(i);
            let rx = job_rx.clone();
            let tx = result_tx.clone();

            let handle = Builder::new()
                .name(format!("rpc-worker-{i}"))
                .spawn(move || {
                    while let Ok(job) = rx.recv() {
                        match job {
                            WorkerJob::Shutdown => break,
                            WorkerJob::Bootstrap {
                                key,
                                pid: _,
                                meta,
                                pinned,
                                proxied,
                                head,
                                cap_remaining,
                            } => {
                                let (res, _) = execute_bootstrap_job_with_rpc(
                                    &mut *rpc,
                                    &key,
                                    &meta,
                                    pinned,
                                    proxied,
                                    head,
                                    0,
                                    cap_remaining,
                                );
                                if tx.send(WorkerResult::Bootstrap(res)).is_err() {
                                    break;
                                }
                            }
                            WorkerJob::MarketRefs => {
                                let call_res = rpc.call_raw("eth_gasPrice", &[]);
                                let base_fee_wei = match call_res {
                                    Ok((Some(hex_s), _)) => {
                                        let clean = hex_s.strip_prefix("0x").unwrap_or(&hex_s);
                                        u64::from_str_radix(clean, 16).map_err(|e| e.to_string())
                                    }
                                    Ok((None, Some(err))) => Err(err),
                                    Ok((None, None)) => Err("empty response".to_string()),
                                    Err(e) => Err(e.to_string()),
                                };
                                let wall = std::time::SystemTime::now()
                                    .duration_since(std::time::UNIX_EPOCH)
                                    .map(|d| d.as_secs_f64())
                                    .unwrap_or(0.0);
                                if tx
                                    .send(WorkerResult::MarketRefs {
                                        base_fee_wei,
                                        wall,
                                    })
                                    .is_err()
                                {
                                    break;
                                }
                            }
                        }
                    }
                })?;
            handles.push(handle);
        }

        Ok(Self {
            job_tx,
            result_rx,
            handles,
            live_metrics_slots: Vec::new(),
        })
    }

    /// Spawns `num_workers` live worker threads connecting to `rpc_config`, optionally recording calls into `recorder`.
    pub fn spawn_live(
        num_workers: usize,
        rpc_config: LiveRpcConfig,
        recorder: Option<SharedTapeRecorder>,
    ) -> anyhow::Result<Self> {
        let (job_tx, job_rx) = bounded::<WorkerJob>(65536);
        let (result_tx, result_rx) = bounded::<WorkerResult>(65536);

        let mut handles = Vec::with_capacity(num_workers);
        let mut slots = Vec::with_capacity(num_workers);

        for i in 0..num_workers {
            let slot = Arc::new(Mutex::new(None));
            slots.push(slot.clone());

            let live_rpc = LiveRpc::new(rpc_config.clone())
                .map_err(|e| anyhow::anyhow!("Failed to connect LiveRpc worker {i}: {e}"))?;
            let mut client = RecordingClient::new(live_rpc, recorder.clone());
            let rx = job_rx.clone();
            let tx = result_tx.clone();

            let handle = Builder::new()
                .name(format!("rpc-worker-{i}"))
                .spawn(move || {
                    while let Ok(job) = rx.recv() {
                        match job {
                            WorkerJob::Shutdown => break,
                            WorkerJob::Bootstrap {
                                key,
                                pid: _,
                                meta,
                                pinned,
                                proxied,
                                head,
                                cap_remaining,
                            } => {
                                let (res, _) = execute_bootstrap_job_with_rpc(
                                    &mut client,
                                    &key,
                                    &meta,
                                    pinned,
                                    proxied,
                                    head,
                                    0,
                                    cap_remaining,
                                );
                                if tx.send(WorkerResult::Bootstrap(res)).is_err() {
                                    break;
                                }
                            }
                            WorkerJob::MarketRefs => {
                                let call_res = client.call_raw("eth_gasPrice", &[]);
                                let base_fee_wei = match call_res {
                                    Ok((Some(hex_s), _)) => {
                                        let clean = hex_s.strip_prefix("0x").unwrap_or(&hex_s);
                                        u64::from_str_radix(clean, 16).map_err(|e| e.to_string())
                                    }
                                    Ok((None, Some(err))) => Err(err),
                                    Ok((None, None)) => Err("empty response".to_string()),
                                    Err(e) => Err(e.to_string()),
                                };
                                let wall = std::time::SystemTime::now()
                                    .duration_since(std::time::UNIX_EPOCH)
                                    .map(|d| d.as_secs_f64())
                                    .unwrap_or(0.0);
                                if tx
                                    .send(WorkerResult::MarketRefs {
                                        base_fee_wei,
                                        wall,
                                    })
                                    .is_err()
                                {
                                    break;
                                }
                            }
                        }
                    }
                    if let Ok(mut g) = slot.lock() {
                        *g = Some(client.inner.metrics);
                    }
                })?;
            handles.push(handle);
        }

        Ok(Self {
            job_tx,
            result_rx,
            handles,
            live_metrics_slots: slots,
        })
    }

    pub fn job_sender(&self) -> Sender<WorkerJob> {
        self.job_tx.clone()
    }

    pub fn result_receiver(&self) -> Receiver<WorkerResult> {
        self.result_rx.clone()
    }

    pub fn shutdown(mut self) -> Option<LiveRpcMetrics> {
        for _ in 0..self.handles.len() {
            let _ = self.job_tx.send(WorkerJob::Shutdown);
        }
        for h in self.handles.drain(..) {
            let _ = h.join();
        }
        let mut total = None;
        for slot in self.live_metrics_slots.drain(..) {
            if let Ok(guard) = slot.lock() {
                if let Some(m) = guard.as_ref() {
                    if total.is_none() {
                        total = Some(LiveRpcMetrics::default());
                    }
                    if let Some(tot) = total.as_mut() {
                        tot.merge(m);
                    }
                }
            }
        }
        total
    }

    /// Spawns `num_workers` live worker threads using `RotatingRecordingClient` (supports tape rotation).
    pub fn spawn_live_rotating(
        num_workers: usize,
        rpc_config: LiveRpcConfig,
        recorder: Option<Arc<RotatingTapeRecorder>>,
    ) -> anyhow::Result<Self> {
        let (job_tx, job_rx) = bounded::<WorkerJob>(65536);
        let (result_tx, result_rx) = bounded::<WorkerResult>(65536);

        let mut handles = Vec::with_capacity(num_workers);
        let mut slots = Vec::with_capacity(num_workers);

        for i in 0..num_workers {
            let slot = Arc::new(Mutex::new(None));
            slots.push(slot.clone());

            let live_rpc = LiveRpc::new(rpc_config.clone())
                .map_err(|e| anyhow::anyhow!("Failed to connect LiveRpc worker {i}: {e}"))?;
            let mut client = RotatingRecordingClient::new(live_rpc, recorder.clone());
            let rx = job_rx.clone();
            let tx = result_tx.clone();

            let handle = Builder::new()
                .name(format!("rpc-worker-{i}"))
                .spawn(move || {
                    while let Ok(job) = rx.recv() {
                        match job {
                            WorkerJob::Shutdown => break,
                            WorkerJob::Bootstrap {
                                key,
                                pid: _,
                                meta,
                                pinned,
                                proxied,
                                head,
                                cap_remaining,
                            } => {
                                let (res, _) = execute_bootstrap_job_with_rpc(
                                    &mut client,
                                    &key,
                                    &meta,
                                    pinned,
                                    proxied,
                                    head,
                                    0,
                                    cap_remaining,
                                );
                                if tx.send(WorkerResult::Bootstrap(res)).is_err() {
                                    break;
                                }
                            }
                            WorkerJob::MarketRefs => {
                                let call_res = client.call_raw("eth_gasPrice", &[]);
                                let base_fee_wei = match call_res {
                                    Ok((Some(hex_s), _)) => {
                                        let clean = hex_s.strip_prefix("0x").unwrap_or(&hex_s);
                                        u64::from_str_radix(clean, 16).map_err(|e| e.to_string())
                                    }
                                    Ok((None, Some(err))) => Err(err),
                                    Ok((None, None)) => Err("empty response".to_string()),
                                    Err(e) => Err(e.to_string()),
                                };
                                let wall = std::time::SystemTime::now()
                                    .duration_since(std::time::UNIX_EPOCH)
                                    .map(|d| d.as_secs_f64())
                                    .unwrap_or(0.0);
                                if tx
                                    .send(WorkerResult::MarketRefs {
                                        base_fee_wei,
                                        wall,
                                    })
                                    .is_err()
                                {
                                    break;
                                }
                            }
                        }
                    }
                    if let Ok(mut g) = slot.lock() {
                        *g = Some(client.inner.metrics);
                    }
                })?;
            handles.push(handle);
        }

        Ok(Self {
            job_tx,
            result_rx,
            handles,
            live_metrics_slots: slots,
        })
    }
}

impl Drop for RpcWorkerPool {
    fn drop(&mut self) {
        for _ in 0..self.handles.len() {
            let _ = self.job_tx.send(WorkerJob::Shutdown);
        }
        for h in self.handles.drain(..) {
            let _ = h.join();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use rh_core::types::PoolId;
    use rh_replay::config::Config;
    use rh_replay::pipeline::Pipeline;
    use rh_replay::rpc::FixtureRpc;
    use rh_replay::types::{PairPersistenceTable, PoolMeta, RuntimeWatchlist, TaxCache};
    use std::collections::{HashMap, HashSet};
    use std::time::Duration;

    #[test]
    fn test_worker_pool_live_off_hot_path() {
        let pool_addr: [u8; 20] = [0x11; 20];
        let pid = PoolId::Address(pool_addr);
        let mut pool_meta = HashMap::new();
        pool_meta.insert(
            pid,
            PoolMeta {
                token0: [0xaa; 20],
                token1: [0xbb; 20],
                fee: Some(3000),
                is_v3: true,
                is_v4: false,
                tick_spacing: Some(60),
                hooks: None,
                factory: None,
                usd_volume: Some(100_000.0),
            },
        );

        let wl = RuntimeWatchlist {
            pool_meta,
            pair_index: Vec::new(),
            pair_to_pools: HashMap::new(),
            v3_onchain_venues: HashSet::new(),
            pool_props: HashMap::new(),
        };

        let cfg = Config {
            market_refs_interval: 0.0,
            ..Default::default()
        };
        let mut pl = Pipeline::new(
            &cfg,
            &wl,
            None,
            TaxCache::default(),
            PairPersistenceTable::default(),
            None,
        );

        // Spawn a 4-thread worker pool with FixtureRpc
        let pool = RpcWorkerPool::spawn(4, |_idx| {
            let mut f = FixtureRpc::new();
            // Provide a canned eth_gasPrice response
            f.push_ok("eth_gasPrice", &[], "0x77359400"); // 2 gwei
            Box::new(f)
        })
        .expect("spawn pool");

        pl.set_worker_channels(pool.job_sender(), pool.result_receiver());
        assert!(pl.live_mode);
        assert_eq!(pl.hot_thread_rpc_calls, 0);

        // Request market refs via channel
        pl.worker_tx.as_ref().unwrap().send(WorkerJob::MarketRefs).unwrap();

        // Wait a few ms for worker to process
        std::thread::sleep(Duration::from_millis(50));

        // Pump results on the hot thread
        pl.pump_bootstrap_results();

        // Assert base fee was updated off the hot path
        assert_eq!(pl.market.base_fee_wei, Some(2_000_000_000));
        assert_eq!(pl.hot_thread_rpc_calls, 0, "hot thread must never issue RPC calls in live mode");

        pool.shutdown();
    }
}
