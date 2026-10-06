//! rh-ctl-admin: Offline operator management and emergency administration tool.
//!
//! SAFETY SPECIFICATION (Item 4 / R2):
//! - Strict offline operation: refuses execution unless harness is completely stopped (state flock free).
//! - Explicit confirmation required: `--confirm-not-broadcast <order_id>` prevents blind nonce rewinds.
//! - Durable audit record: writes a tamper-evident, CRC32C protected, 512-byte aligned audit entry
//!   directly into the presend journal.
//! - NEVER auto-rewinds nonce.

use rh_ctl::flock::StateFlock;
use rh_ctl::journal::PresendJournal;
use std::path::PathBuf;
use std::time::SystemTime;

fn print_usage_and_exit(code: i32) -> ! {
    eprintln!(
        "Usage: rh-ctl-admin nonce-reset --state-dir <DIR> --to <NONCE> --confirm-not-broadcast <ORDER_ID>"
    );
    std::process::exit(code);
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.len() < 2 {
        print_usage_and_exit(1);
    }

    match args[1].as_str() {
        "nonce-reset" => handle_nonce_reset(&args[2..]),
        "--help" | "-h" => print_usage_and_exit(0),
        other => {
            eprintln!("rh-ctl-admin error: unknown command '{}'", other);
            print_usage_and_exit(1);
        }
    }
}

fn handle_nonce_reset(args: &[String]) {
    let mut state_dir: Option<PathBuf> = None;
    let mut to_nonce: Option<u64> = None;
    let mut confirm_order_id: Option<String> = None;

    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--state-dir" => {
                if i + 1 >= args.len() {
                    eprintln!("rh-ctl-admin error: missing value for --state-dir");
                    std::process::exit(1);
                }
                state_dir = Some(PathBuf::from(&args[i + 1]));
                i += 2;
            }
            "--to" => {
                if i + 1 >= args.len() {
                    eprintln!("rh-ctl-admin error: missing value for --to");
                    std::process::exit(1);
                }
                match args[i + 1].parse::<u64>() {
                    Ok(n) => to_nonce = Some(n),
                    Err(e) => {
                        eprintln!("rh-ctl-admin error: invalid --to nonce '{}': {}", args[i + 1], e);
                        std::process::exit(1);
                    }
                }
                i += 2;
            }
            "--confirm-not-broadcast" => {
                if i + 1 >= args.len() {
                    eprintln!("rh-ctl-admin error: missing value for --confirm-not-broadcast");
                    std::process::exit(1);
                }
                confirm_order_id = Some(args[i + 1].clone());
                i += 2;
            }
            other => {
                eprintln!("rh-ctl-admin error: unrecognized argument '{}'", other);
                std::process::exit(1);
            }
        }
    }

    let state_dir = match state_dir {
        Some(d) => d,
        None => {
            eprintln!("rh-ctl-admin error: --state-dir is required");
            std::process::exit(1);
        }
    };
    let to_nonce = match to_nonce {
        Some(n) => n,
        None => {
            eprintln!("rh-ctl-admin error: --to <NONCE> is required");
            std::process::exit(1);
        }
    };
    let confirm_order_id = match confirm_order_id {
        Some(id) => id,
        None => {
            eprintln!("rh-ctl-admin error: --confirm-not-broadcast <ORDER_ID> is required");
            std::process::exit(1);
        }
    };

    if !state_dir.exists() {
        eprintln!(
            "rh-ctl-admin error: state-dir does not exist: {}",
            state_dir.display()
        );
        std::process::exit(1);
    }

    // 1. Enforce that harness is STOPPED: try to acquire state flock
    let state_file = state_dir.join("submitter_state.json");
    let flock = StateFlock::acquire(&state_file);
    if !flock.is_held() {
        eprintln!(
            "rh-ctl-admin error: refuse: harness is currently running (state flock held at {})",
            state_file.display()
        );
        std::process::exit(1);
    }

    // 2. Open presend journal
    let journal_path = state_dir.join("presend_intent.bin");
    if !journal_path.exists() {
        eprintln!(
            "rh-ctl-admin error: presend journal not found at {}",
            journal_path.display()
        );
        std::process::exit(1);
    }

    let journal = match PresendJournal::open(&journal_path) {
        Ok(j) => j,
        Err(e) => {
            eprintln!(
                "rh-ctl-admin error: failed to open journal at {}: {:?}",
                journal_path.display(),
                e
            );
            std::process::exit(1);
        }
    };

    // 3. Verify that the order to be reset is actually an unconfirmed open order in the journal
    let open_orders = match journal.recover_open_orders() {
        Ok(o) => o,
        Err(e) => {
            eprintln!("rh-ctl-admin error: failed to scan journal open orders: {:?}", e);
            std::process::exit(1);
        }
    };

    let target_order = match open_orders.iter().find(|o| o.order_id == confirm_order_id) {
        Some(o) => o,
        None => {
            eprintln!(
                "rh-ctl-admin error: refuse: order '{}' not found among open uncompleted journal orders",
                confirm_order_id
            );
            std::process::exit(1);
        }
    };
    // The only rewind this tool can express is "forget the unbroadcast order": the new next nonce
    // must be exactly that order's nonce, and no other open order may hold a higher nonce.
    if to_nonce != target_order.nonce {
        eprintln!(
            "rh-ctl-admin error: refuse: --to {} != nonce {} of order '{}'",
            to_nonce, target_order.nonce, confirm_order_id
        );
        std::process::exit(1);
    }
    if let Some(other) = open_orders
        .iter()
        .find(|o| o.order_id != confirm_order_id && o.nonce >= to_nonce)
    {
        eprintln!(
            "rh-ctl-admin error: refuse: other open order '{}' has nonce {} >= --to {}",
            other.order_id, other.nonce, to_nonce
        );
        std::process::exit(1);
    }

    let now_ms = SystemTime::now()
        .duration_since(SystemTime::UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0);

    // 4. Mark unbroadcast order as aborted in journal so it won't linger as open
    if let Err(e) = journal.append_aborted(&confirm_order_id, "operator_nonce_reset_not_broadcast") {
        eprintln!("rh-ctl-admin error: failed to append aborted record: {:?}", e);
        std::process::exit(1);
    }

    // 5. Append durable audit entry
    let audit_reason = format!("operator reset nonce to {} for unbroadcast order {}", to_nonce, confirm_order_id);
    if let Err(e) = journal.append_audit("nonce-reset", &confirm_order_id, to_nonce, now_ms, &audit_reason) {
        eprintln!("rh-ctl-admin error: failed to append audit record: {:?}", e);
        std::process::exit(1);
    }

    println!(
        "rh-ctl-admin: successfully reset nonce to {} (order '{}' marked not broadcast, audit record written to journal)",
        to_nonce, confirm_order_id
    );
}
