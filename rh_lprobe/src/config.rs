use clap::Parser;
use std::path::PathBuf;

/// Compile-time hard upper bound for max fee per gas: 1 gwei (1_000_000_000 wei).
/// Under no circumstances will any transaction exceed this fee rate.
pub const COMPILED_MAX_FEE_PER_GAS_WEI: u128 = 1_000_000_000;

/// Hard compile-time maximum number of transactions permitted: 60.
pub const HARD_MAX_TXS_CAP: usize = 60;

/// Hard compile-time gas limit ceiling for probe self-transfers.
pub const HARD_MAX_GAS_LIMIT: u64 = 50_000;

/// Fixed Robinhood L2 Chain ID: 4663.
pub const FIXED_CHAIN_ID: u64 = 4663;

#[derive(Parser, Debug, Clone)]
#[command(
    name = "rh-lprobe",
    about = "Low-latency landing probe for Robinhood L2: sends 0-value self-transfers at fixed delays after feed arrival."
)]
pub struct Cli {
    /// Delays in milliseconds, comma-separated (e.g. 0,2,5,10,20,40,60).
    #[arg(long, default_value = "0,2,5,10,20,40,60")]
    pub delays_ms: String,

    /// Number of transactions to send per delay step (round-robin ordered).
    #[arg(long, default_value_t = 1)]
    pub per_delay: usize,

    /// Block stride: minimum block difference before firing the next probe.
    #[arg(long, default_value_t = 20)]
    pub block_stride: u64,

    /// Maximum total transactions to send across the entire run (hard capped at 60).
    #[arg(long, default_value_t = 10)]
    pub max_txs: usize,

    /// CLI ceiling for max_fee_per_gas in wei (further bounded by node_base_fee * 2 and compile-time cap of 1 gwei).
    #[arg(long, default_value_t = 1_000_000_000)]
    pub max_fee_wei: u128,

    /// Priority fee (tip) in wei (default 0).
    #[arg(long, default_value_t = 0)]
    pub tip_wei: u128,

    /// Maximum cumulative worst-case gas cost in wei before the run stops.
    #[arg(long, default_value_t = 1_000_000_000_000_000)] // 0.001 ETH
    pub max_total_fee_wei: u128,

    /// Receipt timeout in seconds before aborting on stuck nonce.
    #[arg(long, default_value_t = 30)]
    pub receipt_timeout_s: u64,

    /// Read-only RPC endpoint (must be local node, e.g. http://127.0.0.1:8547).
    #[arg(long, default_value = "http://127.0.0.1:8547")]
    pub read_rpc: String,

    /// Sequencer HTTP broadcast endpoint.
    #[arg(long, default_value = "https://sequencer.mainnet.chain.robinhood.com/")]
    pub sequencer_url: String,

    /// Official feed WebSocket URL.
    #[arg(long, default_value = "wss://feed.mainnet.chain.robinhood.com")]
    pub feed_url: String,

    /// Output JSONL path for individual probe lines.
    #[arg(long, default_value = "probe_results.jsonl")]
    pub out: PathBuf,

    /// Summary JSON path for aggregated statistics.
    #[arg(long, default_value = "probe_summary.json")]
    pub summary: PathBuf,

    /// Key file containing 64-hex private key (mode 0600 owned by current user).
    #[arg(long)]
    pub key_file: Option<PathBuf>,

    /// Expected 20-byte address corresponding to the key file.
    #[arg(long)]
    pub expected_address: Option<String>,

    /// Arming flag: enable live transaction transmission.
    #[arg(long)]
    pub live: bool,

    /// Arming flag: explicit safety acknowledgement.
    #[arg(long)]
    pub i_understand_this_sends_real_transactions: bool,

    /// Live stop file path. If this file exists at any point, sends cease immediately.
    #[arg(long)]
    pub live_stop_file: Option<PathBuf>,
}

#[derive(Debug, thiserror::Error)]
pub enum ConfigValidationError {
    #[error("max-txs {0} exceeds hard compile-time limit of {HARD_MAX_TXS_CAP}")]
    MaxTxsExceeded(usize),
    #[error("planned transaction count {0} exceeds max-txs limit {1}")]
    PlannedCountExceedsMax(usize, usize),
    #[error("max-fee-wei {0} exceeds compile-time upper limit of {COMPILED_MAX_FEE_PER_GAS_WEI} wei")]
    MaxFeeExceedsCompiledCap(u128),
    #[error("tip-wei {0} exceeds max-fee-wei {1}")]
    TipExceedsMaxFee(u128, u128),
    #[error("empty delays list")]
    EmptyDelays,
    #[error("per-delay must be at least 1")]
    ZeroPerDelay,
    #[error("LIVE_STOP file detected at start: {0}")]
    LiveStopFileExists(String),
}

impl Cli {
    /// Parses delays list from comma-separated string.
    pub fn parse_delays(&self) -> Result<Vec<u64>, ConfigValidationError> {
        let mut delays = Vec::new();
        for item in self.delays_ms.split(',') {
            let trimmed = item.trim();
            if !trimmed.is_empty() {
                if let Ok(val) = trimmed.parse::<u64>() {
                    delays.push(val);
                }
            }
        }
        if delays.is_empty() {
            return Err(ConfigValidationError::EmptyDelays);
        }
        Ok(delays)
    }

    /// Validates all configuration parameters against hard safety rules.
    pub fn validate(&self) -> Result<(), ConfigValidationError> {
        if self.max_txs > HARD_MAX_TXS_CAP {
            return Err(ConfigValidationError::MaxTxsExceeded(self.max_txs));
        }
        if self.per_delay == 0 {
            return Err(ConfigValidationError::ZeroPerDelay);
        }
        let delays = self.parse_delays()?;
        let total_planned = delays.len() * self.per_delay;
        if total_planned > self.max_txs {
            return Err(ConfigValidationError::PlannedCountExceedsMax(
                total_planned,
                self.max_txs,
            ));
        }
        if self.max_fee_wei > COMPILED_MAX_FEE_PER_GAS_WEI {
            return Err(ConfigValidationError::MaxFeeExceedsCompiledCap(self.max_fee_wei));
        }
        if self.tip_wei > self.max_fee_wei {
            return Err(ConfigValidationError::TipExceedsMaxFee(self.tip_wei, self.max_fee_wei));
        }
        if let Some(ref stop_file) = self.live_stop_file {
            if stop_file.exists() {
                return Err(ConfigValidationError::LiveStopFileExists(
                    stop_file.display().to_string(),
                ));
            }
        }
        Ok(())
    }

    /// Evaluates all arming conditions.
    /// All conditions MUST be true for real broadcast:
    /// 1. `--live` flag set
    /// 2. `--i-understand-this-sends-real-transactions` flag set
    /// 3. Environment variable `RH_LPROBE_ARMED=1`
    /// 4. `--key-file` present and valid
    /// 5. `--expected-address` present
    /// 6. `--live-stop-file` specified does NOT exist
    ///
    /// If ANY condition is missing, this function returns `false` (dry-run mode).
    pub fn is_armed(&self) -> bool {
        let env_armed = std::env::var("RH_LPROBE_ARMED").map(|v| v == "1").unwrap_or(false);
        let stop_file_absent = match self.live_stop_file {
            Some(ref path) => !path.exists(),
            None => true,
        };

        self.live
            && self.i_understand_this_sends_real_transactions
            && env_armed
            && self.key_file.is_some()
            && self.expected_address.is_some()
            && stop_file_absent
    }

    /// Checks whether the live stop file currently exists.
    /// Returns true if the run should be aborted immediately.
    pub fn is_stopped_by_file(&self) -> bool {
        if let Some(ref path) = self.live_stop_file {
            path.exists()
        } else {
            false
        }
    }

    /// Calculates effective runtime max_fee_per_gas given local node base fee:
    /// min(node_base_fee * 2, cli_max_fee_wei, COMPILED_MAX_FEE_PER_GAS_WEI)
    pub fn compute_runtime_max_fee(&self, node_base_fee: u128) -> u128 {
        let base_x2 = node_base_fee.saturating_mul(2);
        let runtime_fee = std::cmp::min(base_x2, self.max_fee_wei);
        std::cmp::min(runtime_fee, COMPILED_MAX_FEE_PER_GAS_WEI)
    }
}
