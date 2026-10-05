use clap::Parser;
use rh_replay::config::Config;
use rh_replay::replay::run_replay;
use std::process::exit;

fn main() {
    let config = Config::parse();

    match run_replay(&config) {
        Ok(stats) => {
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
