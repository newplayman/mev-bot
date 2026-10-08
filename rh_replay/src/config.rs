use clap::Parser;
use std::path::PathBuf;

#[derive(Parser, Debug, Clone)]
#[command(
    name = "rh-replay",
    about = "Replay real EVM logs through rh_core and verify against Python oracle dump"
)]
pub struct Config {
    #[arg(long, value_enum, default_value = "legacy", help = "Quote evaluation mode: legacy or block-final (offline only)")]
    pub quote_mode: QuoteMode,
    #[arg(long, help = "Path to input corpus (.jsonl or .jsonl.gz)")]
    pub corpus: PathBuf,

    #[arg(long, help = "Path to Python oracle dump (.jsonl or .jsonl.gz)")]
    pub oracle: Option<PathBuf>,

    #[arg(long, help = "Path to recorded decisions.jsonl for exact determinism check")]
    pub decisions: Option<PathBuf>,

    #[arg(long, help = "Path to exported watchlist JSON")]
    pub watchlist: PathBuf,

    #[arg(long, default_value = "", help = "Output directory for comparison reports")]
    pub out: PathBuf,

    #[arg(long, default_value_t = 1000.0, help = "Minimum pool USD volume for judge_pair")]
    pub min_pool_usd_volume: f64,

    #[arg(long, default_value_t = 200, help = "Maximum detailed mismatches to record")]
    pub max_mismatches: usize,

    #[arg(long, help = "Path to recorded RPC tape (.jsonl or .jsonl.gz)")]
    pub tape: Option<PathBuf>,

    #[arg(long, help = "Path to tax probe cache JSON")]
    pub tax_cache: Option<PathBuf>,

    #[arg(long, help = "Path to pair persistence table JSON")]
    pub pair_persistence: Option<PathBuf>,

    #[arg(long, default_value_t = 0.10, help = "Maximum pair close LE1 fraction")]
    pub max_pair_close_le1_frac: f64,

    #[arg(long, default_value = "allow", help = "Pair persistence unknown policy: allow or drop")]
    pub pair_persist_unknown: String,

    #[arg(long, default_value_t = 0.0, help = "Minimum pair persistence duration p50 blocks")]
    pub min_pair_persist_p50_blocks: f64,

    #[arg(long, default_value_t = 0.03, help = "Minimum net profit in USD")]
    pub min_net_profit_usd: f64,

    #[arg(long, default_value_t = 3.0, help = "Minimum effective excess in bps")]
    pub min_effective_excess_bps: f64,

    #[arg(long, default_value = "on", help = "Effective fee hurdle mode: on or off")]
    pub effective_fee_hurdle: String,

    #[arg(long, default_value_t = true, help = "Skip signals involving hooked V4 pools")]
    pub skip_hooked_signals: bool,

    #[arg(long, default_value_t = 2, help = "Maximum quote lag in blocks")]
    pub max_quote_lag_blocks: u64,

    #[arg(long, default_value_t = 60.0, help = "Market refs refresh interval in seconds")]
    pub market_refs_interval: f64,

    #[arg(long, default_value_t = 16, help = "Bootstrap concurrency")]
    pub bootstrap_concurrency: usize,

    #[arg(long, help = "Path to dump emitted orders and estimates (.jsonl)")]
    pub dump_orders: Option<PathBuf>,

    #[arg(long, help = "Explicit initial ETH/USD seed (oracle `--eth-price-usd`); default: corpus meta")]
    pub eth_price_usd: Option<f64>,

    #[arg(long, default_value_t = 0.1, help = "Initial base fee in gwei (oracle `--base-fee-gwei`)")]
    pub base_fee_gwei: f64,

    #[arg(long, value_enum, default_value = "synthetic", help = "Clock mode: synthetic, live, recorded")]
    pub clock: crate::clock::ClockMode,

    /// Stop replaying after this many logs (None = no limit). Only used by check-determinism.
    #[arg(skip)]
    pub stop_after_log: Option<u64>,

    /// Dump pipeline state snapshot at this log index. Only used by check-determinism.
    #[arg(skip)]
    pub dump_state_at_log: Option<u64>,

    /// Maximum allowed tape lookup fallback rate before determinism check fails (default 0.0)
    #[arg(long, default_value_t = 0.0)]
    pub max_tape_fallback_rate: f64,
    /// Orders built per log: best1 or all (rh-replay default: all)
    #[arg(long, value_enum, default_value = "all", help = "Orders built per log: best1 or all (rh-replay default: all)")]
    pub orders_per_log: OrdersPerLog,

    #[arg(long, help = "Path to all-mode decisions.jsonl for best1 subset check")]
    pub check_subset_all: Option<PathBuf>,

    #[arg(long, help = "Path to best1-mode decisions.jsonl for best1 subset check")]
    pub check_subset_best1: Option<PathBuf>,

    #[arg(long, default_value_t = false, help = "Enable shadow 3-leg cycle evaluation")]
    pub enable_three_leg: bool,

    #[arg(long, default_value_t = 64, help = "Maximum 3-leg candidates budget per block")]
    pub max_three_leg_budget: usize,
}

/// Opt-in mode selector shared by replay frontends. The default preserves the historic path.
#[derive(clap::ValueEnum, Clone, Copy, Debug, PartialEq, Eq, serde::Serialize, serde::Deserialize, Default)]
#[serde(rename_all = "kebab-case")]
pub enum QuoteMode {
    #[default]
    #[value(name = "legacy")]
    Legacy,
    #[value(name = "block-final")]
    BlockFinal,
}

impl QuoteMode {
    pub fn is_legacy(&self) -> bool { matches!(self, Self::Legacy) }
}

/// Order building mode per decoded log:
/// - `All`: evaluate and emit orders for every valid candidate signal in the log (rh-replay default).
/// - `Best1`: rank candidates deterministically by expected net profit and emit an order only for top-1 (rh-engine shadow default).
#[derive(clap::ValueEnum, Clone, Copy, Debug, PartialEq, Eq, serde::Serialize, serde::Deserialize, Default)]
#[serde(rename_all = "lowercase")]
pub enum OrdersPerLog {
    #[default]
    #[value(name = "all")]
    All,
    #[value(name = "best1")]
    Best1,
}

impl Default for Config {
    fn default() -> Self {
        Self {
            quote_mode: QuoteMode::Legacy,
            corpus: PathBuf::new(),
            oracle: None,
            decisions: None,
            watchlist: PathBuf::new(),
            out: PathBuf::new(),
            min_pool_usd_volume: 1000.0,
            max_mismatches: 200,
            tape: None,
            tax_cache: None,
            pair_persistence: None,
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
            eth_price_usd: None,
            base_fee_gwei: 0.1,
            clock: crate::clock::ClockMode::Synthetic,
            stop_after_log: None,
            dump_state_at_log: None,
            max_tape_fallback_rate: 0.0,
            orders_per_log: OrdersPerLog::All,
            check_subset_all: None,
            check_subset_best1: None,
            enable_three_leg: false,
            max_three_leg_budget: 64,
        }
    }
}

/// Serializable gate-param snapshot written by `rh-engine shadow` to `<out>/run_config.json`
/// and read by `rh-engine check-determinism` to prevent silent config drift between runs.
///
/// Only gate params that affect decisions are included (paths excluded).
/// A missing field must never silently fall back to default (e.g. `orders_per_log` is mandatory).
#[derive(Debug, Clone, serde::Serialize, serde::Deserialize, PartialEq)]
pub struct RunConfig {
    #[serde(default, skip_serializing_if = "QuoteMode::is_legacy")]
    pub quote_mode: QuoteMode,
    pub min_pool_usd_volume: f64,
    pub max_pair_close_le1_frac: f64,
    pub pair_persist_unknown: String,
    pub min_pair_persist_p50_blocks: f64,
    pub min_net_profit_usd: f64,
    pub min_effective_excess_bps: f64,
    pub effective_fee_hurdle: String,
    pub skip_hooked_signals: bool,
    pub max_quote_lag_blocks: u64,
    pub market_refs_interval: f64,
    pub bootstrap_concurrency: usize,
    pub base_fee_gwei: f64,
    pub orders_per_log: OrdersPerLog,
}

impl RunConfig {
    /// Build a RunConfig from a Config.
    pub fn from_config(cfg: &Config) -> Self {
        Self {
            quote_mode: cfg.quote_mode,
            min_pool_usd_volume: cfg.min_pool_usd_volume,
            max_pair_close_le1_frac: cfg.max_pair_close_le1_frac,
            pair_persist_unknown: cfg.pair_persist_unknown.clone(),
            min_pair_persist_p50_blocks: cfg.min_pair_persist_p50_blocks,
            min_net_profit_usd: cfg.min_net_profit_usd,
            min_effective_excess_bps: cfg.min_effective_excess_bps,
            effective_fee_hurdle: cfg.effective_fee_hurdle.clone(),
            skip_hooked_signals: cfg.skip_hooked_signals,
            max_quote_lag_blocks: cfg.max_quote_lag_blocks,
            market_refs_interval: cfg.market_refs_interval,
            bootstrap_concurrency: cfg.bootstrap_concurrency,
            base_fee_gwei: cfg.base_fee_gwei,
            orders_per_log: cfg.orders_per_log,
        }
    }

    /// Write to `<dir>/run_config.json`.
    pub fn write_to_dir(&self, dir: &std::path::Path) -> std::io::Result<()> {
        let path = dir.join("run_config.json");
        let json = serde_json::to_string_pretty(self)
            .map_err(std::io::Error::other)?;
        std::fs::write(&path, json)
    }

    /// Read from `<dir>/run_config.json`.
    /// Returns `Ok(None)` if file is absent, or `Err` if present but malformed / missing required fields.
    pub fn read_from_dir(dir: &std::path::Path) -> std::io::Result<Option<Self>> {
        let path = dir.join("run_config.json");
        if !path.exists() {
            return Ok(None);
        }
        let bytes = std::fs::read(&path)?;
        let cfg: Self = serde_json::from_slice(&bytes).map_err(|e| {
            std::io::Error::new(
                std::io::ErrorKind::InvalidData,
                format!("Failed to parse {}: {e}", path.display()),
            )
        })?;
        Ok(Some(cfg))
    }

    /// Apply values from `recorded` that are not overridden in `cli_cfg`.
    /// A field is considered "CLI-overridden" when its value in `cli_cfg` differs from the
    /// default Config.  Returns a list of mismatches (field name, recorded, cli) that were
    /// printed as warnings; mismatched fields from the CLI take precedence.
    pub fn apply_to_config(recorded: &RunConfig, cfg: &mut Config) -> Vec<String> {
        let default = Config::default();
        let mut mismatches = Vec::new();

        macro_rules! reconcile {
            ($field:ident) => {{
                let rec_val = &recorded.$field;
                let cli_val = &cfg.$field;
                let def_val = &default.$field;
                if rec_val != cli_val {
                    if cli_val == def_val {
                        // CLI was not explicitly set; apply recorded value
                        cfg.$field = rec_val.clone();
                    } else {
                        // CLI was explicitly set to a non-default value; warn but keep CLI
                        mismatches.push(format!(
                            "  {}: run_config.json={:?} cli={:?} (using cli)",
                            stringify!($field), rec_val, cli_val
                        ));
                    }
                }
            }};
        }

        reconcile!(quote_mode);
        reconcile!(min_pool_usd_volume);
        reconcile!(max_pair_close_le1_frac);
        reconcile!(pair_persist_unknown);
        reconcile!(min_pair_persist_p50_blocks);
        reconcile!(min_net_profit_usd);
        reconcile!(min_effective_excess_bps);
        reconcile!(effective_fee_hurdle);
        reconcile!(skip_hooked_signals);
        reconcile!(max_quote_lag_blocks);
        reconcile!(market_refs_interval);
        reconcile!(bootstrap_concurrency);
        reconcile!(base_fee_gwei);
        reconcile!(orders_per_log);

        mismatches
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use clap::Parser;

    #[test]
    fn test_replay_cli_default_orders_per_log_is_all() {
        let args = ["rh-replay", "--watchlist", "w.json", "--corpus", "c.jsonl", "--out", "/tmp/out"];
        let cfg = Config::try_parse_from(args).expect("must parse minimal replay args");
        assert_eq!(
            cfg.orders_per_log,
            OrdersPerLog::All,
            "rh-replay CLI default must be OrdersPerLog::All"
        );
    }

    #[test]
    fn test_run_config_missing_orders_per_log_fails_deserialization() {
        let json_without_orders_per_log = r#"{
            "min_pool_usd_volume": 1000.0,
            "max_pair_close_le1_frac": 0.1,
            "pair_persist_unknown": "allow",
            "min_pair_persist_p50_blocks": 0.0,
            "min_net_profit_usd": 0.03,
            "min_effective_excess_bps": 3.0,
            "effective_fee_hurdle": "on",
            "skip_hooked_signals": true,
            "max_quote_lag_blocks": 2,
            "market_refs_interval": 60.0,
            "bootstrap_concurrency": 16,
            "base_fee_gwei": 0.1
        }"#;

        let res: Result<RunConfig, _> = serde_json::from_str(json_without_orders_per_log);
        assert!(
            res.is_err(),
            "A missing orders_per_log field must NOT silently succeed or fall back"
        );

        let temp = tempfile::tempdir().unwrap();
        let path = temp.path().join("run_config.json");
        std::fs::write(&path, json_without_orders_per_log).unwrap();
        let read_res = RunConfig::read_from_dir(temp.path());
        assert!(
            read_res.is_err(),
            "read_from_dir must return Err when orders_per_log is missing"
        );
    }
}
