use crate::clock::{mono_ns, spin_until};
use crate::config::{Cli, COMPILED_MAX_FEE_PER_GAS_WEI, HARD_MAX_TXS_CAP};
use crate::feed::{FeedError, FeedReceiver};
use crate::offset::calibrate_feed_offset;
use crate::rpc::LocalRpcClient;
use crate::summary::{generate_summary, ProbeRecord};
use crate::tx::build_and_sign_probe_tx;
use crossbeam_channel::Receiver;
use rh_sender::{Mode, ProbeSendOutcome, ResponseClassification, Sender, SenderConfig};
use rh_signer::key::load_key_file_with_expected_address;
use std::collections::{BTreeMap, VecDeque};
use std::fs::{File, OpenOptions};
use std::io::Write;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

const FOLLOWUP_FEED_WAIT: Duration = Duration::from_millis(750);

#[derive(Default)]
struct FeedArrivalState {
    by_sequence: BTreeMap<u64, u64>,
    terminal: bool,
}

#[derive(Clone, Default)]
struct FeedArrivalTracker {
    shared: Arc<(std::sync::Mutex<FeedArrivalState>, std::sync::Condvar)>,
}

impl FeedArrivalTracker {
    fn record_messages(&self, messages: &[crate::feed::FeedBlockMessage]) {
        let (state_lock, ready) = &*self.shared;
        let mut state = state_lock.lock().unwrap();
        for message in messages {
            state
                .by_sequence
                .entry(message.sequence_number)
                .or_insert(message.recv_mono_ns);
        }
        ready.notify_all();
    }

    fn finish(&self) {
        let (state_lock, ready) = &*self.shared;
        state_lock.lock().unwrap().terminal = true;
        ready.notify_all();
    }

    fn wait_for_followups(&self, sequence_number: u64) -> (Option<u64>, Option<u64>) {
        let next_sequence = sequence_number.saturating_add(1);
        let next_next_sequence = sequence_number.saturating_add(2);
        let deadline = Instant::now() + FOLLOWUP_FEED_WAIT;
        let (state_lock, ready) = &*self.shared;
        let mut state = state_lock.lock().unwrap();

        while !state.terminal
            && (!state.by_sequence.contains_key(&next_sequence)
                || !state.by_sequence.contains_key(&next_next_sequence))
        {
            let remaining = deadline.saturating_duration_since(Instant::now());
            if remaining.is_zero() {
                break;
            }
            let (new_state, timeout) = ready.wait_timeout(state, remaining).unwrap();
            state = new_state;
            if timeout.timed_out() {
                break;
            }
        }

        let result = (
            state.by_sequence.get(&next_sequence).copied(),
            state.by_sequence.get(&next_next_sequence).copied(),
        );
        state
            .by_sequence
            .retain(|sequence, _| *sequence >= sequence_number.saturating_sub(1));
        result
    }
}

enum FeedEvent {
    Messages(Vec<crate::feed::FeedBlockMessage>),
    Error(FeedError),
}

struct FeedMessageQueue {
    rx: Receiver<FeedEvent>,
    pending: VecDeque<crate::feed::FeedBlockMessage>,
    tracker: FeedArrivalTracker,
}

impl FeedMessageQueue {
    fn spawn(mut feed: FeedReceiver, stop_flag: Arc<AtomicBool>) -> Self {
        let (tx, rx) = crossbeam_channel::unbounded();
        let tracker = FeedArrivalTracker::default();
        let reader_tracker = tracker.clone();
        std::thread::spawn(move || loop {
            match feed.next_messages(&stop_flag) {
                Ok(messages) => {
                    reader_tracker.record_messages(&messages);
                    if tx.send(FeedEvent::Messages(messages)).is_err() {
                        reader_tracker.finish();
                        break;
                    }
                }
                Err(FeedError::Stopped) => {
                    reader_tracker.finish();
                    break;
                }
                Err(error) => {
                    reader_tracker.finish();
                    let _ = tx.send(FeedEvent::Error(error));
                    break;
                }
            }
        });
        Self::from_receiver_with_tracker(rx, tracker)
    }

    fn from_receiver_with_tracker(rx: Receiver<FeedEvent>, tracker: FeedArrivalTracker) -> Self {
        Self {
            rx,
            pending: VecDeque::new(),
            tracker,
        }
    }

    fn receive(&mut self) -> Result<(), FeedError> {
        let event = self.rx.recv().map_err(|_| FeedError::Disconnected)?;
        match event {
            FeedEvent::Messages(messages) => {
                self.pending.extend(messages);
                Ok(())
            }
            FeedEvent::Error(error) => Err(error),
        }
    }

    fn next_message(&mut self) -> Result<crate::feed::FeedBlockMessage, FeedError> {
        loop {
            if let Some(message) = self.pending.pop_front() {
                return Ok(message);
            }
            self.receive()?;
        }
    }
}

struct AsyncProbeRecordWriter {
    tx: Option<crossbeam_channel::Sender<ProbeRecord>>,
    join: Option<std::thread::JoinHandle<Result<(), String>>>,
    error: Arc<std::sync::Mutex<Option<String>>>,
    tracker: FeedArrivalTracker,
}

impl AsyncProbeRecordWriter {
    fn new(mut output: File, tracker: FeedArrivalTracker) -> Self {
        let (tx, rx) = crossbeam_channel::unbounded::<ProbeRecord>();
        let error = Arc::new(std::sync::Mutex::new(None));
        let thread_error = error.clone();
        let thread_tracker = tracker.clone();
        let join = std::thread::spawn(move || {
            let result = (|| -> Result<(), String> {
                for mut record in rx {
                    let (next, next_next) =
                        thread_tracker.wait_for_followups(record.sequence_number);
                    record.next_block_feed_arrival_ns = next;
                    record.next_next_block_feed_arrival_ns = next_next;
                    let line = serde_json::to_string(&record).map_err(|error| error.to_string())?;
                    writeln!(output, "{line}").map_err(|error| error.to_string())?;
                    output.flush().map_err(|error| error.to_string())?;
                }
                Ok(())
            })();
            if let Err(error) = &result {
                *thread_error.lock().unwrap() = Some(error.clone());
            }
            result
        });
        Self {
            tx: Some(tx),
            join: Some(join),
            error,
            tracker,
        }
    }

    fn check_error(&self) -> Result<(), ProbeRunError> {
        if let Some(error) = self.error.lock().unwrap().clone() {
            return Err(ProbeRunError::Sender(error));
        }
        Ok(())
    }

    fn write_record(&self, record: ProbeRecord) -> Result<(), ProbeRunError> {
        self.check_error()?;
        self.tx
            .as_ref()
            .expect("record writer is still active")
            .send(record)
            .map_err(|error| ProbeRunError::Sender(error.to_string()))?;
        self.check_error()
    }

    fn finish(&mut self) -> Result<(), ProbeRunError> {
        self.tx.take();
        let result = self
            .join
            .take()
            .expect("record writer join handle is present")
            .join()
            .map_err(|_| ProbeRunError::Sender("probe record writer thread panicked".into()))?;
        result.map_err(ProbeRunError::Sender)
    }
}

impl Drop for AsyncProbeRecordWriter {
    fn drop(&mut self) {
        if self.join.is_some() {
            self.tracker.finish();
            self.tx.take();
            if let Some(join) = self.join.take() {
                let _ = join.join();
            }
        }
    }
}

trait ArmedProbeIo {
    fn send_probe_raw(&mut self, tx: &crate::tx::SignedProbeTx)
        -> Result<ProbeSendOutcome, String>;
    fn get_receipt(&mut self, tx_hash: &str) -> Result<Option<crate::rpc::ReceiptInfo>, String>;
}

trait GasEstimateRpc {
    fn estimate_self_transfer_gas(&self, address: &str) -> Result<u64, crate::rpc::RpcError>;
}

impl GasEstimateRpc for LocalRpcClient {
    fn estimate_self_transfer_gas(&self, address: &str) -> Result<u64, crate::rpc::RpcError> {
        LocalRpcClient::estimate_self_transfer_gas(self, address)
    }
}

fn estimate_probe_gas_limit<R: GasEstimateRpc>(
    rpc: &R,
    address: &str,
) -> Result<u64, ProbeRunError> {
    let estimate = rpc.estimate_self_transfer_gas(address)?;
    crate::tx::gas_limit_from_estimate(estimate).map_err(ProbeRunError::Tx)
}

fn worst_case_fee(gas_limit: u64, max_fee_per_gas: u128) -> Option<u128> {
    (gas_limit as u128).checked_mul(max_fee_per_gas)
}

fn truncate_response_body(body: &str, max_bytes: usize) -> String {
    if body.len() <= max_bytes {
        return body.to_string();
    }
    let mut end = max_bytes;
    while !body.is_char_boundary(end) {
        end -= 1;
    }
    body[..end].to_string()
}

fn attach_sequencer_rejection(record: &mut ProbeRecord, outcome: &ProbeSendOutcome) -> String {
    let body = truncate_response_body(&outcome.response_body, 512);
    record.http_status = outcome.http_status;
    record.response_classification = outcome.classification.as_str().to_string();
    record.sequencer_response_body = Some(body.clone());
    format!(
        "[rh-lprobe FATAL] sequencer rejected probe: http_status={} classification={} response_body={:?}",
        outcome.http_status,
        outcome.classification.as_str(),
        body
    )
}

struct LiveProbeIo<'a> {
    sender: &'a mut Sender,
    rpc: &'a LocalRpcClient,
}

impl ArmedProbeIo for LiveProbeIo<'_> {
    fn send_probe_raw(
        &mut self,
        tx: &crate::tx::SignedProbeTx,
    ) -> Result<ProbeSendOutcome, String> {
        self.sender
            .send_probe_raw(&tx.raw_bytes, &tx.tx_hash)
            .map_err(|error| error.to_string())
    }

    fn get_receipt(&mut self, tx_hash: &str) -> Result<Option<crate::rpc::ReceiptInfo>, String> {
        self.rpc
            .get_receipt(tx_hash)
            .map_err(|error| error.to_string())
    }
}

struct ArmedExecution {
    send_start_mono_ns: u64,
    outcome: ProbeSendOutcome,
    receipt: Option<crate::rpc::ReceiptInfo>,
    rejected_by_sequencer: bool,
}

struct ArmedExecutionOptions {
    target_send_mono_ns: u64,
    receipt_timeout: Duration,
    poll_interval: Duration,
}

struct ArmedExecutionHooks<W, C, N> {
    stopped_by_file: C,
    wait_until: W,
    now: N,
}

fn execute_armed_probe<T, W, C, N>(
    io: &mut T,
    signed_tx: &crate::tx::SignedProbeTx,
    stop_flag: &AtomicBool,
    current_nonce: &mut u64,
    options: ArmedExecutionOptions,
    hooks: ArmedExecutionHooks<W, C, N>,
) -> Result<ArmedExecution, ProbeRunError>
where
    T: ArmedProbeIo,
    W: FnOnce(u64),
    C: FnOnce() -> Option<String>,
    N: FnOnce() -> u64,
{
    (hooks.wait_until)(options.target_send_mono_ns);
    if stop_flag.load(Ordering::Relaxed) {
        return Err(ProbeRunError::Halted);
    }
    if let Some(path) = (hooks.stopped_by_file)() {
        return Err(ProbeRunError::StoppedByFile(path));
    }

    let send_start_mono_ns = (hooks.now)();
    let outcome = io
        .send_probe_raw(signed_tx)
        .map_err(ProbeRunError::Sender)?;
    if !matches!(&outcome.classification, ResponseClassification::Ok { .. }) {
        return Ok(ArmedExecution {
            send_start_mono_ns,
            outcome,
            receipt: None,
            rejected_by_sequencer: true,
        });
    }

    let receipt_start = Instant::now();
    let receipt = loop {
        if stop_flag.load(Ordering::Relaxed) {
            return Err(ProbeRunError::Halted);
        }
        if receipt_start.elapsed() >= options.receipt_timeout {
            return Err(ProbeRunError::ReceiptTimeout(
                signed_tx.nonce,
                signed_tx.tx_hash.clone(),
                options.receipt_timeout.as_secs(),
            ));
        }
        if let Some(receipt) = io
            .get_receipt(&signed_tx.tx_hash)
            .map_err(ProbeRunError::Sender)?
        {
            break receipt;
        }
        std::thread::sleep(options.poll_interval);
    };

    if receipt.status != 1 {
        return Err(ProbeRunError::Sender(format!(
            "receipt status {} for nonce {} is not successful",
            receipt.status, signed_tx.nonce
        )));
    }
    *current_nonce = current_nonce
        .checked_add(1)
        .ok_or_else(|| ProbeRunError::Sender("nonce overflow".into()))?;

    Ok(ArmedExecution {
        send_start_mono_ns,
        outcome,
        receipt: Some(receipt),
        rejected_by_sequencer: false,
    })
}

fn check_next_probe_budget(
    accumulated_worst_fee: u128,
    next_worst_case_cost: u128,
    max_total_fee_wei: u128,
) -> Result<(), ProbeRunError> {
    let next_total = accumulated_worst_fee
        .checked_add(next_worst_case_cost)
        .ok_or(ProbeRunError::BudgetExceeded(max_total_fee_wei))?;
    if next_total > max_total_fee_wei {
        return Err(ProbeRunError::BudgetExceeded(max_total_fee_wei));
    }
    Ok(())
}

fn check_next_probe_budget_for_gas(
    accumulated_worst_fee: u128,
    gas_limit: u64,
    max_fee_per_gas: u128,
    max_total_fee_wei: u128,
) -> Result<u128, ProbeRunError> {
    let next_worst_case_cost = worst_case_fee(gas_limit, max_fee_per_gas)
        .ok_or(ProbeRunError::BudgetExceeded(max_total_fee_wei))?;
    check_next_probe_budget(
        accumulated_worst_fee,
        next_worst_case_cost,
        max_total_fee_wei,
    )?;
    Ok(next_worst_case_cost)
}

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
        let mut feed_messages = FeedMessageQueue::spawn(feed, self.stop_flag.clone());

        // 5. Setup Sender if armed
        let mut sender_opt = if is_armed {
            let sender_config = SenderConfig {
                mode: Mode::Live,
                host: rh_sender::ALLOWED_HOST.to_string(),
                port: rh_sender::ALLOWED_PORT,
                enable_keep_alive_pinger: true,
            };
            let s = Sender::new(sender_config, None).map_err(|e| {
                ProbeRunError::Sender(format!("failed to initialize sender: {}", e))
            })?;
            Some(s)
        } else {
            None
        };

        // Output file
        let out_file = OpenOptions::new()
            .create(true)
            .append(true)
            .open(&self.cli.out)
            .map_err(|e| ProbeRunError::Sender(format!("cannot open out file: {}", e)))?;
        let mut record_writer =
            AsyncProbeRecordWriter::new(out_file, feed_messages.tracker.clone());

        let mut probe_records = Vec::new();
        let mut accumulated_worst_fee = 0u128;
        let mut last_probe_block = 0u64;

        // 6. Execute probe schedule round-robin
        for (idx, &target_delay_ms) in scheduled_delays.iter().enumerate() {
            record_writer.check_error()?;
            if self.stop_flag.load(Ordering::Relaxed) {
                return Err(ProbeRunError::Halted);
            }

            // Check LIVE_STOP file
            if self.cli.is_stopped_by_file() {
                let stop_path = self
                    .cli
                    .live_stop_file
                    .as_ref()
                    .unwrap()
                    .display()
                    .to_string();
                return Err(ProbeRunError::StoppedByFile(stop_path));
            }

            let gas_limit = estimate_probe_gas_limit(&rpc, &expected_addr_str)?;
            let worst_case_cost = check_next_probe_budget_for_gas(
                accumulated_worst_fee,
                gas_limit,
                runtime_max_fee,
                self.cli.max_total_fee_wei,
            )?;

            // Pre-sign next transaction (Rule 1: immutable shape)
            let signed_tx = build_and_sign_probe_tx(
                &key,
                &expected_addr_bytes,
                current_nonce,
                gas_limit,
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
                        self.cli
                            .live_stop_file
                            .as_ref()
                            .unwrap()
                            .display()
                            .to_string(),
                    ));
                }

                let message = feed_messages.next_message()?;
                let cand_block = ((message.sequence_number as i64) + offset) as u64;
                if last_probe_block == 0 || cand_block >= last_probe_block + self.cli.block_stride {
                    trigger_msg_opt = Some((message, cand_block));
                    break;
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

            let mut armed_receipt = None;
            let mut rejected_response = None;
            let (
                send_start_mono_ns,
                bytes_written_ns,
                http_response_ns,
                http_status,
                classification,
                raw_hex_opt,
            ) = if is_armed {
                let sender = sender_opt.as_mut().unwrap();
                let mut io = LiveProbeIo { sender, rpc: &rpc };
                let execution = execute_armed_probe(
                    &mut io,
                    &signed_tx,
                    &self.stop_flag,
                    &mut current_nonce,
                    ArmedExecutionOptions {
                        target_send_mono_ns,
                        receipt_timeout: Duration::from_secs(self.cli.receipt_timeout_s),
                        poll_interval: Duration::from_millis(100),
                    },
                    ArmedExecutionHooks {
                        stopped_by_file: || {
                            self.cli
                                .live_stop_file
                                .as_ref()
                                .and_then(|path| path.exists().then(|| path.display().to_string()))
                        },
                        wait_until: spin_until,
                        now: mono_ns,
                    },
                )?;
                let outcome = execution.outcome;
                if execution.rejected_by_sequencer {
                    rejected_response = Some(outcome.clone());
                }
                armed_receipt = execution.receipt;
                (
                    execution.send_start_mono_ns,
                    outcome.write_latency_ns,
                    outcome.response_latency_ns,
                    outcome.http_status,
                    outcome.classification.as_str().to_string(),
                    None,
                )
            } else {
                spin_until(target_send_mono_ns);
                let send_start_mono_ns = mono_ns();
                println!(
                    "[rh-lprobe] [DRY-RUN] Simulated send (bytes not transmitted to sequencer)"
                );
                (
                    send_start_mono_ns,
                    0,
                    0,
                    200,
                    "DRY_RUN".to_string(),
                    Some(signed_tx.raw_hex.clone()),
                )
            };
            let actual_delay_ns = (send_start_mono_ns as i64) - (feed_arrival_ns as i64);

            // Gather landed details after the armed path has obtained its receipt.
            let (landed_block, k, tx_index, block_tx_count, gas_used, eff_gas_price, actual_fee) =
                if is_armed {
                    if let Some(receipt) = armed_receipt {
                        let k_val = (receipt.block_number as i64) - (trigger_block as i64);
                        let block_info = rpc.get_block_summary(receipt.block_number)?;
                        let fee = (receipt.gas_used as u128) * receipt.effective_gas_price;
                        accumulated_worst_fee += worst_case_cost;

                        println!(
                            "[rh-lprobe] LANDED: block={} (trigger={}), k={}, tx_idx={}/{}, gas_used={}, fee={} wei",
                            receipt.block_number, trigger_block, k_val, receipt.transaction_index, block_info.tx_count, receipt.gas_used, fee
                        );

                        last_probe_block = receipt.block_number;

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
                        (None, None, None, None, None, None, None)
                    }
                } else {
                    current_nonce += 1;
                    last_probe_block = trigger_block;
                    (None, None, None, None, None, None, None)
                };

            let mut record = ProbeRecord {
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
                gas_limit,
                max_fee_per_gas: signed_tx.max_fee_per_gas,
                max_priority_fee_per_gas: signed_tx.max_priority_fee_per_gas,
                dry_run: !is_armed,
                raw_tx_hex: raw_hex_opt,
                sequencer_response_body: None,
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

            let sequencer_rejection = rejected_response.as_ref().map(|outcome| {
                let diagnostic = attach_sequencer_rejection(&mut record, outcome);
                println!("{diagnostic}");
                diagnostic
            });

            probe_records.push(record.clone());
            record_writer.write_record(record)?;
            if let Some(diagnostic) = sequencer_rejection {
                record_writer.finish()?;
                return Err(ProbeRunError::Sender(diagnostic));
            }
        }

        record_writer.finish()?;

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

#[cfg(test)]
mod tests {
    use super::*;
    use crossbeam_channel::unbounded;
    use rh_sender::ResponseClassification;
    use std::collections::VecDeque;

    struct MockSequencer {
        sent_nonces: Vec<u64>,
        classification: ResponseClassification,
        http_status: u16,
        response_body: String,
    }

    struct MockRpc {
        receipts: VecDeque<Result<Option<crate::rpc::ReceiptInfo>, String>>,
        receipt_polls: usize,
    }

    struct MockSequencerAndRpc {
        sequencer: MockSequencer,
        rpc: MockRpc,
    }

    impl ArmedProbeIo for MockSequencerAndRpc {
        fn send_probe_raw(
            &mut self,
            tx: &crate::tx::SignedProbeTx,
        ) -> Result<ProbeSendOutcome, String> {
            self.sequencer.sent_nonces.push(tx.nonce);
            Ok(ProbeSendOutcome {
                bytes_written: tx.raw_bytes.len(),
                write_latency_ns: 10,
                response_latency_ns: 20,
                http_status: self.sequencer.http_status,
                classification: self.sequencer.classification.clone(),
                response_body: self.sequencer.response_body.clone(),
            })
        }

        fn get_receipt(
            &mut self,
            _tx_hash: &str,
        ) -> Result<Option<crate::rpc::ReceiptInfo>, String> {
            self.rpc.receipt_polls += 1;
            self.rpc.receipts.pop_front().unwrap_or(Ok(None))
        }
    }

    fn signed_tx(nonce: u64) -> crate::tx::SignedProbeTx {
        crate::tx::SignedProbeTx {
            nonce,
            gas_limit: 27_814,
            max_fee_per_gas: 20_000_000,
            max_priority_fee_per_gas: 0,
            raw_bytes: vec![0x02, nonce as u8],
            raw_hex: format!("0x{nonce:02x}"),
            tx_hash: format!("0x{nonce:064x}"),
            tx_hash_bytes: [nonce as u8; 32],
        }
    }

    fn success_receipt(block_number: u64) -> crate::rpc::ReceiptInfo {
        crate::rpc::ReceiptInfo {
            block_number,
            block_hash: None,
            transaction_index: 0,
            gas_used: 21_000,
            gas_used_for_l1: None,
            effective_gas_price: 20_000_000,
            status: 1,
        }
    }

    fn mock_io(
        receipts: impl IntoIterator<Item = Result<Option<crate::rpc::ReceiptInfo>, String>>,
    ) -> MockSequencerAndRpc {
        MockSequencerAndRpc {
            sequencer: MockSequencer {
                sent_nonces: Vec::new(),
                classification: ResponseClassification::Ok {
                    tx_hash: "0xaccepted".into(),
                },
                http_status: 200,
                response_body: String::new(),
            },
            rpc: MockRpc {
                receipts: receipts.into_iter().collect(),
                receipt_polls: 0,
            },
        }
    }

    struct MockGasRpc {
        result: Result<u64, &'static str>,
        calls: std::sync::atomic::AtomicUsize,
    }

    impl GasEstimateRpc for MockGasRpc {
        fn estimate_self_transfer_gas(&self, _address: &str) -> Result<u64, crate::rpc::RpcError> {
            self.calls.fetch_add(1, Ordering::Relaxed);
            self.result
                .map_err(|message| crate::rpc::RpcError::Rpc(message.into()))
        }
    }

    fn record_for_test(http_status: u16, body: Option<String>) -> ProbeRecord {
        ProbeRecord {
            sequence_number: 10,
            sequence_offset: 0,
            trigger_block: 10,
            feed_arrival_ns: 100,
            feed_arrival_utc: String::new(),
            target_delay_ms: 0,
            actual_delay_ns: 0,
            send_start_mono_ns: 100,
            bytes_written_ns: 0,
            http_response_ns: 0,
            http_status,
            response_classification: "unexpected_rpc_error".into(),
            tx_hash: "0xdead".into(),
            nonce: 4,
            gas_limit: 27_814,
            max_fee_per_gas: 20_000_000,
            max_priority_fee_per_gas: 0,
            dry_run: false,
            raw_tx_hex: None,
            sequencer_response_body: body,
            landed_block: None,
            k: None,
            transaction_index: None,
            block_tx_count: None,
            gas_used: None,
            effective_gas_price: None,
            actual_fee_wei: None,
            next_block_feed_arrival_ns: None,
            next_next_block_feed_arrival_ns: None,
        }
    }

    fn execute_mock(
        io: &mut MockSequencerAndRpc,
        tx: &crate::tx::SignedProbeTx,
        nonce: &mut u64,
    ) -> Result<ArmedExecution, ProbeRunError> {
        execute_armed_probe(
            io,
            tx,
            &AtomicBool::new(false),
            nonce,
            ArmedExecutionOptions {
                target_send_mono_ns: 100,
                receipt_timeout: Duration::from_millis(20),
                poll_interval: Duration::from_millis(1),
            },
            ArmedExecutionHooks {
                stopped_by_file: || None,
                wait_until: |_| {},
                now: || 200,
            },
        )
    }

    #[test]
    fn live_stop_created_during_spin_prevents_mock_send() {
        let stopped = Arc::new(AtomicBool::new(false));
        let wait_stopped = stopped.clone();
        let check_stopped = stopped.clone();
        let mut io = mock_io([]);
        let mut nonce = 8;

        let result = execute_armed_probe(
            &mut io,
            &signed_tx(nonce),
            &AtomicBool::new(false),
            &mut nonce,
            ArmedExecutionOptions {
                target_send_mono_ns: 100,
                receipt_timeout: Duration::from_millis(20),
                poll_interval: Duration::from_millis(1),
            },
            ArmedExecutionHooks {
                stopped_by_file: move || {
                    check_stopped
                        .load(Ordering::Relaxed)
                        .then(|| "/tmp/LIVE_STOP".to_string())
                },
                wait_until: move |_| wait_stopped.store(true, Ordering::Relaxed),
                now: || 200,
            },
        );

        assert!(matches!(result, Err(ProbeRunError::StoppedByFile(_))));
        assert!(io.sequencer.sent_nonces.is_empty());
        assert_eq!(nonce, 8);
    }

    #[test]
    fn mock_sequencer_and_rpc_wait_for_receipt_then_advance_nonce_once() {
        let mut io = mock_io([
            Ok(None),
            Ok(Some(success_receipt(101))),
            Ok(Some(success_receipt(102))),
        ]);
        let mut nonce = 12;

        let first = execute_mock(&mut io, &signed_tx(nonce), &mut nonce).unwrap();
        assert_eq!(first.receipt.as_ref().unwrap().block_number, 101);
        assert_eq!(nonce, 13);
        let second = execute_mock(&mut io, &signed_tx(nonce), &mut nonce).unwrap();
        assert_eq!(second.receipt.as_ref().unwrap().block_number, 102);
        assert_eq!(nonce, 14);
        assert_eq!(io.sequencer.sent_nonces, vec![12, 13]);
    }

    #[test]
    fn receipt_timeout_returns_fatal_error_without_retry_or_nonce_reuse() {
        let mut receipt_responses = vec![Ok(None); 20];
        receipt_responses.push(Err("receipt was polled after the deadline".into()));
        let mut io = mock_io(receipt_responses);
        let mut nonce = 4;

        let result = execute_armed_probe(
            &mut io,
            &signed_tx(nonce),
            &AtomicBool::new(false),
            &mut nonce,
            ArmedExecutionOptions {
                target_send_mono_ns: 100,
                receipt_timeout: Duration::from_millis(5),
                poll_interval: Duration::from_millis(1),
            },
            ArmedExecutionHooks {
                stopped_by_file: || None,
                wait_until: |_| {},
                now: || 200,
            },
        );

        assert!(matches!(
            result,
            Err(ProbeRunError::ReceiptTimeout(4, _, 0))
        ));
        assert_eq!(io.sequencer.sent_nonces, vec![4]);
        assert_eq!(nonce, 4);
    }

    #[test]
    fn sequencer_error_classification_is_returned_for_recording_without_receipt_polling() {
        let mut io = mock_io([]);
        io.sequencer.classification = ResponseClassification::NonceTooLow {
            message: "nonce too low".into(),
        };
        let mut nonce = 4;

        let result = execute_mock(&mut io, &signed_tx(nonce), &mut nonce).unwrap();

        assert!(result.rejected_by_sequencer);
        assert!(result.receipt.is_none());
        assert_eq!(io.sequencer.sent_nonces, vec![4]);
        assert_eq!(io.rpc.receipt_polls, 0);
        assert_eq!(nonce, 4);
    }

    #[test]
    fn mock_rpc_estimate_failure_stops_without_fixed_gas_fallback() {
        let rpc = MockGasRpc {
            result: Err("mock estimate failure"),
            calls: std::sync::atomic::AtomicUsize::new(0),
        };
        let result = estimate_probe_gas_limit(&rpc, "0xd1ebb375c7a860d866ed9d8061f95ccbd525d510");

        assert!(matches!(result, Err(ProbeRunError::Rpc(_))));
        assert_eq!(rpc.calls.load(Ordering::Relaxed), 1);
    }

    #[test]
    fn sequencer_error_body_is_printable_and_persisted_with_http_status() {
        let mut io = mock_io([]);
        io.sequencer.classification = ResponseClassification::UnexpectedRpcError {
            code: -32000,
            message: "intrinsic gas too low".into(),
        };
        io.sequencer.http_status = 200;
        io.sequencer.response_body = format!("intrinsic gas too low {}", "x".repeat(600));
        let mut nonce = 4;
        let execution = execute_mock(&mut io, &signed_tx(nonce), &mut nonce).unwrap();
        assert!(execution.rejected_by_sequencer);
        assert!(execution.receipt.is_none());
        assert_eq!(io.rpc.receipt_polls, 0);

        let mut record = record_for_test(0, None);
        let diagnostic = attach_sequencer_rejection(&mut record, &execution.outcome);
        let body = record.sequencer_response_body.clone().unwrap();
        assert_eq!(body.len(), 512);
        assert!(diagnostic.contains("http_status=200"));
        assert!(diagnostic.contains("intrinsic gas too low"));
        assert_eq!(record.http_status, 200);
        assert_eq!(record.response_classification, "unexpected_rpc_error");

        let dir = tempfile::tempdir().unwrap();
        let output_path = dir.path().join("probe.jsonl");
        let tracker = FeedArrivalTracker::default();
        tracker.finish();
        let mut writer =
            AsyncProbeRecordWriter::new(std::fs::File::create(&output_path).unwrap(), tracker);
        writer.write_record(record).unwrap();
        writer.finish().unwrap();

        let line = std::fs::read_to_string(output_path).unwrap();
        let record: serde_json::Value = serde_json::from_str(line.trim()).unwrap();
        assert_eq!(record["http_status"].as_u64(), Some(200));
        assert_eq!(
            record["sequencer_response_body"].as_str(),
            Some(body.as_str())
        );
        assert_eq!(
            record["sequencer_response_body"].as_str().unwrap().len(),
            512
        );
    }

    #[test]
    fn budget_gate_rejects_next_send_over_cap_and_overflow() {
        assert!(matches!(
            check_next_probe_budget(80, 21, 100),
            Err(ProbeRunError::BudgetExceeded(100))
        ));
        assert!(matches!(
            check_next_probe_budget(u128::MAX, 1, u128::MAX),
            Err(ProbeRunError::BudgetExceeded(u128::MAX))
        ));
        assert!(check_next_probe_budget(79, 21, 100).is_ok());
        assert_eq!(worst_case_fee(27_814, 2_000_000), Some(55_628_000_000));
        assert!(matches!(
            check_next_probe_budget_for_gas(0, 27_814, 2_000_000, 55_600_000_000),
            Err(ProbeRunError::BudgetExceeded(55_600_000_000))
        ));
    }

    #[test]
    fn budget_gate_uses_estimated_gas_limit_not_the_old_21000_constant() {
        let cap = 55_600_000_000;
        assert!(matches!(
            check_next_probe_budget_for_gas(0, 27_814, 2_000_000, cap),
            Err(ProbeRunError::BudgetExceeded(value)) if value == cap
        ));
        assert!(check_next_probe_budget_for_gas(0, 21_000, 2_000_000, cap).is_ok());
    }

    #[test]
    fn feed_arrival_cache_records_following_sequences_and_keeps_them_queued() {
        let (tx, rx) = unbounded();
        let tracker = FeedArrivalTracker::default();
        let mut queue = FeedMessageQueue::from_receiver_with_tracker(rx, tracker.clone());
        let messages = vec![
            crate::feed::FeedBlockMessage {
                sequence_number: 101,
                recv_mono_ns: 1_010,
                recv_utc: String::new(),
                tx_hashes: Vec::new(),
            },
            crate::feed::FeedBlockMessage {
                sequence_number: 102,
                recv_mono_ns: 1_020,
                recv_utc: String::new(),
                tx_hashes: Vec::new(),
            },
        ];
        tracker.record_messages(&messages);
        tx.send(FeedEvent::Messages(messages)).unwrap();

        assert_eq!(tracker.wait_for_followups(100), (Some(1_010), Some(1_020)));
        assert_eq!(queue.next_message().unwrap().sequence_number, 101);
        assert_eq!(queue.next_message().unwrap().sequence_number, 102);
    }
}
