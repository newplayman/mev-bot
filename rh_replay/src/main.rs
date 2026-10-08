use clap::Parser;
use rh_replay::config::{Config, QuoteMode};
use rh_replay::replay::run_replay;
use std::process::exit;

#[derive(Parser, Debug)]
struct Cli {
    #[command(flatten)]
    config: Config,
    /// Offline acceptance only: restrict evaluation to recorded-log pool closure.
    #[arg(long, default_value_t = false)]
    t023c_hot_only: bool,
    #[arg(long, default_value_t = false)]
    t023c_tick_sharing: bool,
    #[arg(long, default_value_t = false)]
    t023c_observe_leg_args: bool,
    #[arg(long, default_value_t = false)]
    t023c_stage_profile: bool,
}

fn main() {
    let cli = Cli::parse();
    let config = cli.config;
    rh_replay::acceptance_stages::set_enabled(cli.t023c_stage_profile);
    if cli.t023c_observe_leg_args && !cli.t023c_tick_sharing {eprintln!("leg args observer requires tick sharing strong source holds");exit(1);}
    rh_quote::prepared_ticks::set_observe_args(cli.t023c_observe_leg_args);
    rh_quote::prepared_ticks::set_sharing_enabled(cli.t023c_tick_sharing);
    if cli.t023c_hot_only && config.quote_mode != QuoteMode::BlockFinal {
        eprintln!("--t023c-hot-only requires --quote-mode block-final");
        exit(1);
    }

    if let (Some(all_path), Some(b1_path)) = (&config.check_subset_all, &config.check_subset_best1) {
        match rh_replay::subset_checker::check_best1_subset_decisions_files(all_path, b1_path) {
            Ok(report) => {
                report.print_summary();
                if report.is_success() {
                    exit(0);
                } else {
                    exit(1);
                }
            }
            Err(e) => {
                eprintln!("Error during subset check: {}", e);
                exit(1);
            }
        }
    }

    let result = if cli.t023c_hot_only {
        rh_replay::replay::run_block_final_offline_split(&config, true).map(|s| s.to_compare_stats())
    } else {
        run_replay(&config)
    };
    match result {
        Ok(stats) => {
            if config.quote_mode == QuoteMode::BlockFinal {
                println!("Offline block-final replay completed; see summary.json and raw_diff.jsonl in --out.");
                exit(0);
            }
            println!("Replay completed successfully.");
            println!("Logs total: {}", stats.logs_total);
            println!("Logs compared: {}", stats.logs_compared);
            println!("Applied matches: {} / {}", stats.applied_matches, stats.logs_compared);
            println!("Signal exact matches: {} / {}", stats.signal_exact_matches, stats.logs_compared);
            println!("Fee/liquidity events: {}", stats.fee_or_liquidity_events);
            println!("Mismatch categories: {:?}", stats.mismatch_categories);
            exit(0);
        }
        Err(e) => {
            eprintln!("Error during replay: {}", e);
            exit(1);
        }
    }
}
