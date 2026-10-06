use crate::clock::{mono_ns, spin_until};
use crate::config::{Cli, COMPILED_MAX_FEE_PER_GAS_WEI, FIXED_GAS_LIMIT, HARD_MAX_TXS_CAP};
use crate::feed::{FeedError, FeedReceiver};
use crate::offset::calibrate_feed_offset;
use crate::rpc::LocalRpcClient;
use crate::summary::{generate_summary, ProbeRecord};
use crate::tx::build_and_sign_probe_tx;
use rh_sender::{Mode, Sender, SenderConfig};
use rh_signer::key::load_key_file_with_expected_address;
use std::fs::{File, OpenOptions};
use std::io::Write;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

#[derive(Debug, thiserror::Error)]
pub enum ProbeRunError {
    #[error("configuration error: {0}")]
    Config(#[from] crate::config::ConfigValidationError),
    #[error("key file load error: {0}")]
    KeyLoad(String),
    #[error("rpc error: {0}")]
    Rpc(#[from] crate::rpc::RpcError),
    #[error("feed error: {0}")]
    Feed(#[from] FeedError),
    #[error("offset calibration error: {0}")]
    Offset(#[from] crate::offset::OffsetCalibrationError),
    #[error("tx construction error: {0}")]
    Tx(#[from] crate::tx::TxBuildError),
    #[error("sender error: {0}")]
    Sender(String),
    #[error("stopped by LIVE_STOP file: {0}")]
    StoppedByFile(String),
    #[error("budget exceeded: cumulative fee would exceed max_total_fee_wei {0}")]
    BudgetExceeded(u128),
    #[error("receipt timeout: nonce {0} tx {1} did not receive receipt within {2}s")]
    ReceiptTimeout(u64, String, u64),
    #[error("run halted by user or signal")]
    Halted,
}

pub struct LandingProbeRunner {
    cli: Cli,
    stop_flag: Arc<AtomicBool>,
}

impl LandingProbeRunner {
    pub fn new(cli: Cli, stop_flag: Arc<AtomicBool>) -> Self {
        Self { cli, stop_flag }
    }

    pub fn run(&mut self) -> Result<(), ProbeRunError> {
        // 1. Validate configuration
        self.cli.validate()?;

        let delays = self.cli.parse_delays()?;
        let mut scheduled_delays = Vec::new();
        for _ in 0..self.cli.per_delay {
            for &d in &delays {
                scheduled_delays.push(d);
            }
        }
        if scheduled_delays.len() > self.cli.max_txs {
            scheduled_delays.truncate(self.cli.max_txs);
        }
        if scheduled_delays.len() > HARD_MAX_TXS_CAP {
            scheduled_delays.truncate(HARD_MAX_TXS_CAP);
        }

        let is_armed = self.cli.is_armed();
        println!(
            "[rh-lprobe] ARMING STATUS: {} (live={}, acknowledge={}, RH_LPROBE_ARMED={}, key_file={:?}, stop_file_ok={})",
            if is_armed { "ARMED (LIVE SENDING)" } else { "DRY-RUN (NO NETWORK WRITES)" },
            self.cli.live,
            self.cli.i_understand_this_sends_real_transactions,
            std::env::var("RH_LPROBE_ARMED").unwrap_or_default(),
            self.cli.key_file,
            !self.cli.is_stopped_by_file()
        );

        // 2. Load private key & expected address
        let (key, expected_addr_bytes) = if let (Some(ref key_path), Some(ref expected_addr)) =
            (&self.cli.key_file, &self.cli.expected_address)
        {
            let k = load_key_file_with_expected_address(key_path, expected_addr)
                .map_err(|e| ProbeRunError::KeyLoad(e.to_string()))?;
            let mut addr = [0u8; 20];
            let clean = expected_addr.strip_prefix("0x").unwrap_or(expected_addr);
            hex::decode_to_slice(clean, &mut addr)
                .map_err(|e| ProbeRunError::KeyLoad(format!("invalid hex address: {}", e)))?;
            (k, addr)
        } else {
            return Err(ProbeRunError::KeyLoad(
                "--key-file and --expected-address are mandatory".into(),
            ));
        };

        // 3. Setup read-only local RPC client
        let rpc = LocalRpcClient::new(&self.cli.read_rpc);

        // Hard Rule 3: Verify pending == latest nonce
        let expected_addr_str = format!("0x{}", hex::encode(expected_addr_bytes));
        let mut current_nonce = rpc.verify_and_get_nonce(&expected_addr_str)?;
        println!(
            "[rh-lprobe] Verified nonce consistency for {}: starting nonce = {}",
            expected_addr_str, current_nonce
        );

        // Rule 4: Query base fee and compute runtime max fee
        let node_base_fee = rpc.get_base_fee()?;
        let runtime_max_fee = self.cli.compute_runtime_max_fee(node_base_fee);
        println!(
            "[rh-lprobe] Local node base fee: {} wei, CLI max fee: {} wei, Effective runtime max fee: {} wei (compile cap: {} wei)",
            node_base_fee, self.cli.max_fee_wei, runtime_max_fee, COMPILED_MAX_FEE_PER_GAS_WEI
        );

        // 4. Setup feed & calibrate sequence_to_block_offset (Rule 1 & Rule 5)
        let mut feed = FeedReceiver::connect(&self.cli.feed_url)?;
        let offset = calibrate_feed_offset(&mut feed, &rpc, &self.stop_flag)?;

        // 5. Setup Sender if armed
        let mut sender_opt = if is_armed {
            let sender_config = SenderConfig {
                mode: Mode::Live,
                host: rh_sender::ALLOWED_HOST.to_string(),
                port: rh_sender::ALLOWED_PORT,
                enable_keep_alive_pinger: true,
            };
            let s = Sender::new(sender_config, None)
                .map_err(|e| ProbeRunError::Sender(format!("failed to initialize sender: {}", e)))?;
            Some(s)
        } else {
            None
        };

        // Output file
        let mut out_file = OpenOptions::new()
            .create(true)
            .append(true)
            .open(&self.cli.out)
            .map_err(|e| ProbeRunError::Sender(format!("cannot open out file: {}", e)))?;

        let mut probe_records = Vec::new();
        let mut accumulated_worst_fee = 0u128;
        let mut last_probe_block = 0u64;

        // 6. Execute probe schedule round-robin
        for (idx, &target_delay_ms) in scheduled_delays.iter().enumerate() {
            if self.stop_flag.load(Ordering::Relaxed) {
                return Err(ProbeRunError::Halted);
            }

            // Check LIVE_STOP file
            if self.cli.is_stopped_by_file() {
                let stop_path = self.cli.live_stop_file.as_ref().unwrap().display().to_string();
                return Err(ProbeRunError::StoppedByFile(stop_path));
            }

            // Check budget: worst case cost = 21000 * runtime_max_fee
            let worst_case_cost = (FIXED_GAS_LIMIT as u128) * runtime_max_fee;
            if accumulated_worst_fee + worst_case_cost > self.cli.max_total_fee_wei {
                return Err(ProbeRunError::BudgetExceeded(self.cli.max_total_fee_wei));
            }

            // Pre-sign next transaction (Rule 1: immutable shape)
            let signed_tx = build_and_sign_probe_tx(
                &key,
                &expected_addr_bytes,
                current_nonce,
                runtime_max_fee,
                self.cli.tip_wei,
            )?;

            println!(
                "\n[rh-lprobe] [{}/{}] Pre-signed tx for nonce {}: hash={} target_delay={}ms",
                idx + 1,
                scheduled_delays.len(),
                current_nonce,
                signed_tx.tx_hash,
                target_delay_ms
            );

            // Wait for trigger block from feed with stride constraint
            let mut trigger_msg_opt = None;
            while !self.stop_flag.load(Ordering::Relaxed) {
                if self.cli.is_stopped_by_file() {
                    return Err(ProbeRunError::StoppedByFile(
                        self.cli.live_stop_file.as_ref().unwrap().display().to_string(),
                    ));
                }

                let msgs = feed.next_messages(&self.stop_flag)?;
                for m in msgs {
                    let cand_block = ((m.sequence_number as i64) + offset) as u64;
                    if last_probe_block == 0 || cand_block >= last_probe_block + self.cli.block_stride {
                        trigger_msg_opt = Some((m, cand_block));
                        break;
                    }
                }
                if trigger_msg_opt.is_some() {
                    break;
                }
            }

            let (trigger_msg, trigger_block) = match trigger_msg_opt {
                Some(pair) => pair,
                None => return Err(ProbeRunError::Halted),
            };

            let feed_arrival_ns = trigger_msg.recv_mono_ns;
            let feed_arrival_utc = trigger_msg.recv_utc.clone();
            let target_send_mono_ns = feed_arrival_ns + (target_delay_ms * 1_000_000);

            // Wait with ~200 µs busy-spin at the end
            spin_until(target_send_mono_ns);
            let send_start_mono_ns = mono_ns();
            let actual_delay_ns = (send_start_mono_ns as i64) - (feed_arrival_ns as i64);

            // Network transmission
            let (bytes_written_ns, http_response_ns, http_status, classification, raw_hex_opt) =
                if is_armed {
                    let sender = sender_opt.as_mut().unwrap();
                    let outcome = sender
                        .send_probe_raw(&signed_tx.raw_bytes, &signed_tx.tx_hash)
                        .map_err(|e| ProbeRunError::Sender(e.to_string()))?;
                    (
                        outcome.write_latency_ns,
                        outcome.response_latency_ns,
                        outcome.http_status,
                        outcome.classification.as_str().to_string(),
                        None,
                    )
                } else {
                    println!("[rh-lprobe] [DRY-RUN] Simulated send (bytes not transmitted to sequencer)");
                    (0, 0, 200, "DRY_RUN".to_string(), Some(signed_tx.raw_hex.clone()))
                };

            // Wait for receipt & gather landed details (Rule 3)
            let (landed_block, k, tx_index, block_tx_count, gas_used, eff_gas_price, actual_fee) =
                if is_armed {
                    println!("[rh-lprobe] Waiting for receipt on {}...", signed_tx.tx_hash);
                    let receipt_start = Instant::now();
                    let mut receipt_opt = None;
                    let timeout = Duration::from_secs(self.cli.receipt_timeout_s);

                    while receipt_start.elapsed() < timeout {
                        if self.stop_flag.load(Ordering::Relaxed) {
                            return Err(ProbeRunError::Halted);
                        }
                        if let Some(r) = rpc.get_receipt(&signed_tx.tx_hash)? {
                            receipt_opt = Some(r);
                            break;
                        }
                        std::thread::sleep(Duration::from_millis(100));
                    }

                    let receipt = match receipt_opt {
                        Some(r) => r,
                        None => {
                            eprintln!(
                                "[rh-lprobe FATAL] Receipt timeout exceeded ({}s) on nonce {} (tx {})",
                                self.cli.receipt_timeout_s, current_nonce, signed_tx.tx_hash
                            );
                            return Err(ProbeRunError::ReceiptTimeout(
                                current_nonce,
                                signed_tx.tx_hash.clone(),
                                self.cli.receipt_timeout_s,
                            ));
                        }
                    };

                    let k_val = (receipt.block_number as i64) - (trigger_block as i64);
                    let block_info = rpc.get_block_summary(receipt.block_number)?;
                    let fee = (receipt.gas_used as u128) * receipt.effective_gas_price;
                    accumulated_worst_fee += worst_case_cost;

                    println!(
                        "[rh-lprobe] LANDED: block={} (trigger={}), k={}, tx_idx={}/{}, gas_used={}, fee={} wei",
                        receipt.block_number, trigger_block, k_val, receipt.transaction_index, block_info.tx_count, receipt.gas_used, fee
                    );

                    last_probe_block = receipt.block_number;
                    current_nonce += 1;

                    (
                        Some(receipt.block_number),
                        Some(k_val),
                        Some(receipt.transaction_index),
                        Some(block_info.tx_count),
                        Some(receipt.gas_used),
                        Some(receipt.effective_gas_price),
                        Some(fee),
                    )
                } else {
                    current_nonce += 1;
                    last_probe_block = trigger_block;
                    (None, None, None, None, None, None, None)
                };

            let record = ProbeRecord {
                sequence_number: trigger_msg.sequence_number,
                sequence_offset: offset,
                trigger_block,
                feed_arrival_ns,
                feed_arrival_utc,
                target_delay_ms,
                actual_delay_ns,
                send_start_mono_ns,
                bytes_written_ns,
                http_response_ns,
                http_status,
                response_classification: classification,
                tx_hash: signed_tx.tx_hash,
                nonce: signed_tx.nonce,
                max_fee_per_gas: signed_tx.max_fee_per_gas,
                max_priority_fee_per_gas: signed_tx.max_priority_fee_per_gas,
                dry_run: !is_armed,
                raw_tx_hex: raw_hex_opt,
                landed_block,
                k,
                transaction_index: tx_index,
                block_tx_count,
                gas_used,
                effective_gas_price: eff_gas_price,
                actual_fee_wei: actual_fee,
                next_block_feed_arrival_ns: None,
                next_next_block_feed_arrival_ns: None,
            };

            // Write line to JSONL immediately
            let line = serde_json::to_string(&record).unwrap();
            writeln!(out_file, "{}", line).map_err(|e| ProbeRunError::Sender(e.to_string()))?;
            out_file.flush().map_err(|e| ProbeRunError::Sender(e.to_string()))?;

            probe_records.push(record);
        }

        // 7. Write summary JSON
        let summary = generate_summary(&probe_records);
        let summary_json = serde_json::to_string_pretty(&summary).unwrap();
        let mut sum_file = File::create(&self.cli.summary)
            .map_err(|e| ProbeRunError::Sender(format!("cannot create summary file: {}", e)))?;
        sum_file
            .write_all(summary_json.as_bytes())
            .map_err(|e| ProbeRunError::Sender(e.to_string()))?;

        println!("\n=======================================================");
        println!("[rh-lprobe] RUN COMPLETED: {}", summary.conclusion);
        println!("Records written to: {}", self.cli.out.display());
        println!("Summary written to: {}", self.cli.summary.display());
        println!("=======================================================\n");

        Ok(())
    }
}
