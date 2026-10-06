use clap::Parser;
use rh_lprobe::config::Cli;
use rh_lprobe::probe::LandingProbeRunner;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;

fn main() {
    let cli = Cli::parse();

    let stop_flag = Arc::new(AtomicBool::new(false));
    let stop_clone = stop_flag.clone();

    // Setup signal handler
    let _ = ctrlc::set_handler(move || {
        eprintln!("\n[rh-lprobe] Signal received, stopping immediately...");
        stop_clone.store(true, Ordering::SeqCst);
    });

    let mut runner = LandingProbeRunner::new(cli, stop_flag);
    if let Err(e) = runner.run() {
        eprintln!("[rh-lprobe FATAL ERROR] {}", e);
        std::process::exit(1);
    }
}
