use rh_signer::abi::{encode_execute_arb, encode_execute_arb_guarded};
use rh_signer::key::load_key_file_with_expected_address;
use rh_signer::signer::ExecutorSigner;
use rh_signer::types::{ArbPlan, PoolGuard};
use std::collections::HashMap;
use std::fs::{File, OpenOptions};
use std::io::{BufRead, BufReader, Write};
use std::os::unix::fs::{MetadataExt, OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};

const DEFAULT_EXECUTOR: &str = "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D";

#[derive(Debug)]
struct CliArgs {
    key_file: PathBuf,
    expected_address: String,
    orders_path: PathBuf,
    out_path: PathBuf,
    executor_address: String,
}

fn print_usage_and_exit(code: i32) -> ! {
    let _ = writeln!(
        std::io::stderr(),
        "Usage: rh-signer-dryrun --key-file <F> --expected-address <A> --orders <golden.jsonl> --out <out.jsonl> [--executor-address <0x...>]"
    );
    std::process::exit(code);
}

fn parse_args() -> Result<CliArgs, String> {
    let args: Vec<String> = std::env::args().collect();
    let mut key_file = None;
    let mut expected_address = None;
    let mut orders_path = None;
    let mut out_path = None;
    let mut executor_address = DEFAULT_EXECUTOR.to_string();

    let mut i = 1;
    while i < args.len() {
        match args[i].as_str() {
            "-h" | "--help" => print_usage_and_exit(0),
            "--key-file" => {
                i += 1;
                if i >= args.len() {
                    return Err("missing value for --key-file".into());
                }
                key_file = Some(PathBuf::from(&args[i]));
            }
            "--expected-address" => {
                i += 1;
                if i >= args.len() {
                    return Err("missing value for --expected-address".into());
                }
                expected_address = Some(args[i].clone());
            }
            "--orders" => {
                i += 1;
                if i >= args.len() {
                    return Err("missing value for --orders".into());
                }
                orders_path = Some(PathBuf::from(&args[i]));
            }
            "--out" => {
                i += 1;
                if i >= args.len() {
                    return Err("missing value for --out".into());
                }
                out_path = Some(PathBuf::from(&args[i]));
            }
            "--executor-address" => {
                i += 1;
                if i >= args.len() {
                    return Err("missing value for --executor-address".into());
                }
                executor_address = args[i].clone();
            }
            other => {
                return Err(format!("unknown argument: {}", other));
            }
        }
        i += 1;
    }

    Ok(CliArgs {
        key_file: key_file.ok_or("missing required argument --key-file")?,
        expected_address: expected_address
            .ok_or("missing required argument --expected-address")?,
        orders_path: orders_path.ok_or("missing required argument --orders")?,
        out_path: out_path.ok_or("missing required argument --out")?,
        executor_address,
    })
}

fn create_signer(
    key_file: &Path,
    expected_address: &str,
    executor_address: &str,
) -> Result<ExecutorSigner, String> {
    let key = load_key_file_with_expected_address(key_file, expected_address)
        .map_err(|e| format!("key loading failed: {}", e))?;

    let allowed_tokens = vec![
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73".to_string(), // WETH
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168".to_string(), // USDC
        "0x38b2d137f8646b2b48981442c5b967d8f4bc9243".to_string(), // USDT
    ];

    let allowed_pools = vec![
        "0x1111111111111111111111111111111111111111".to_string(),
        "0x2222222222222222222222222222222222222222".to_string(),
        "0x3333333333333333333333333333333333333333".to_string(),
        "0x4444444444444444444444444444444444444444".to_string(),
        "0x5555555555555555555555555555555555555555".to_string(),
        "0x77c25b9386d47de62e0155c393696e9f43f7e6d036c6ca52f66735ccbb8808a7".to_string(),
        "0xfcfae8fa0bd6da961bcf5d990f27690932deac4f093e99bf3e871691c6586593".to_string(),
        "0x0e492ab6dafd5a263afd4449e73e89145182704728c61725e81914e4bbbfeeb6".to_string(),
    ];

    let mut max_amount_in = HashMap::new();
    max_amount_in.insert(
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168".to_string(),
        500_000_000,
    );
    max_amount_in.insert(
        "0x38b2d137f8646b2b48981442c5b967d8f4bc9243".to_string(),
        500_000_000,
    );
    max_amount_in.insert(
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73".to_string(),
        10_000_000_000_000_000_000,
    );

    ExecutorSigner::new(
        key,
        expected_address,
        executor_address,
        &allowed_tokens,
        &allowed_pools,
        &max_amount_in,
        3_000_000,
        1_000_000_000,
        120,
        600,
    )
}

/// Directories that are never acceptable as an output location (shared, world-writable).
const FORBIDDEN_OUT_PREFIXES: &[&str] = &["/tmp", "/private/tmp", "/var/tmp", "/private/var/tmp", "/dev/shm"];

/// Validate the output path BEFORE any signing happens.
/// - the file must not exist yet (we never overwrite);
/// - the (symlink-resolved) parent directory must exist, must not be under a shared temp
///   location, and must not be world-writable.
fn validate_out_path(out: &Path) -> Result<PathBuf, String> {
    let file_name = out
        .file_name()
        .ok_or_else(|| "output path has no file name".to_string())?;
    let parent = match out.parent() {
        Some(p) if !p.as_os_str().is_empty() => p.to_path_buf(),
        _ => PathBuf::from("."),
    };
    let canon_parent = std::fs::canonicalize(&parent)
        .map_err(|e| format!("output directory {:?} is not accessible: {}", parent, e))?;
    for pre in FORBIDDEN_OUT_PREFIXES {
        if canon_parent.starts_with(pre) {
            return Err(format!(
                "output directory {:?} is under shared temp location {}; use a private (0700) directory",
                canon_parent, pre
            ));
        }
    }
    let md = std::fs::metadata(&canon_parent)
        .map_err(|e| format!("cannot stat output directory {:?}: {}", canon_parent, e))?;
    if !md.is_dir() {
        return Err(format!("output parent {:?} is not a directory", canon_parent));
    }
    let mode = md.permissions().mode() & 0o777;
    if mode & 0o002 != 0 {
        return Err(format!(
            "output directory {:?} is world-writable (mode {:04o}); use a private (0700) directory",
            canon_parent, mode
        ));
    }
    let cur_uid = unsafe { libc::getuid() };
    if md.uid() != cur_uid {
        return Err(format!(
            "output directory {:?} is not owned by the current user",
            canon_parent
        ));
    }
    Ok(canon_parent.join(file_name))
}

/// Create the output file with mode 0600, refusing to overwrite or follow an existing path.
fn create_out_file(path: &Path) -> std::io::Result<File> {
    OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(path)
}

fn parse_plan(plan_val: &serde_json::Value) -> Result<ArbPlan, String> {
    let leg_a_hex = plan_val["legA"]
        .as_str()
        .or_else(|| plan_val["leg_a"].as_str())
        .ok_or("missing legA")?
        .strip_prefix("0x")
        .unwrap_or_else(|| plan_val["legA"].as_str().unwrap_or(""));
    let leg_b_hex = plan_val["legB"]
        .as_str()
        .or_else(|| plan_val["leg_b"].as_str())
        .ok_or("missing legB")?
        .strip_prefix("0x")
        .unwrap_or_else(|| plan_val["legB"].as_str().unwrap_or(""));

    let token_quote_hex = plan_val["tokenQuote"]
        .as_str()
        .or_else(|| plan_val["token_quote"].as_str())
        .ok_or("missing tokenQuote")?
        .strip_prefix("0x")
        .unwrap_or_else(|| plan_val["tokenQuote"].as_str().unwrap_or(""));
    let token_base_hex = plan_val["tokenBase"]
        .as_str()
        .or_else(|| plan_val["token_base"].as_str())
        .ok_or("missing tokenBase")?
        .strip_prefix("0x")
        .unwrap_or_else(|| plan_val["tokenBase"].as_str().unwrap_or(""));

    let mut token_quote = [0u8; 20];
    hex::decode_to_slice(token_quote_hex, &mut token_quote)
        .map_err(|e| format!("decode tokenQuote: {}", e))?;
    let mut token_base = [0u8; 20];
    hex::decode_to_slice(token_base_hex, &mut token_base)
        .map_err(|e| format!("decode tokenBase: {}", e))?;

    let direction = plan_val["direction"].as_u64().ok_or("missing direction")? as u8;
    let amount_in = plan_val["amountIn"]
        .as_u64()
        .or_else(|| plan_val["amount_in"].as_u64())
        .ok_or("missing amountIn")? as u128;
    let min_profit = plan_val["minProfit"]
        .as_u64()
        .or_else(|| plan_val["min_profit"].as_u64())
        .ok_or("missing minProfit")? as u128;
    let deadline = plan_val["deadline"].as_u64().ok_or("missing deadline")?;
    let max_block_number = plan_val["maxBlockNumber"]
        .as_u64()
        .or_else(|| plan_val["max_block_number"].as_u64())
        .ok_or("missing maxBlockNumber")?;

    Ok(ArbPlan {
        leg_a: hex::decode(leg_a_hex).map_err(|e| format!("decode legA: {}", e))?,
        leg_b: hex::decode(leg_b_hex).map_err(|e| format!("decode legB: {}", e))?,
        token_quote,
        token_base,
        direction,
        amount_in,
        min_profit,
        deadline,
        max_block_number,
    })
}

fn parse_guards(guards_val: &[serde_json::Value]) -> Result<Vec<PoolGuard>, String> {
    let mut guards = Vec::with_capacity(guards_val.len());
    for g in guards_val {
        let tgt_hex = g["target"]
            .as_str()
            .ok_or("missing target")?
            .strip_prefix("0x")
            .unwrap_or_else(|| g["target"].as_str().unwrap());
        let mut target = [0u8; 20];
        hex::decode_to_slice(tgt_hex, &mut target)
            .map_err(|e| format!("decode target: {}", e))?;

        let pid_hex = g["poolId"]
            .as_str()
            .or_else(|| g["pool_id"].as_str())
            .ok_or("missing poolId")?
            .strip_prefix("0x")
            .unwrap_or_else(|| g["poolId"].as_str().unwrap());
        let mut pool_id = [0u8; 32];
        hex::decode_to_slice(pid_hex, &mut pool_id)
            .map_err(|e| format!("decode poolId: {}", e))?;

        let lo_str = g["lo"]
            .as_str()
            .map(|s| s.to_string())
            .unwrap_or_else(|| g["lo"].to_string());
        let lo_val: u128 = lo_str
            .parse()
            .map_err(|e| format!("parse lo '{}': {}", lo_str, e))?;
        let mut lo = [0u8; 32];
        lo[16..32].copy_from_slice(&lo_val.to_be_bytes());

        let hi_str = g["hi"]
            .as_str()
            .map(|s| s.to_string())
            .unwrap_or_else(|| g["hi"].to_string());
        let hi_val: u128 = hi_str
            .parse()
            .map_err(|e| format!("parse hi '{}': {}", hi_str, e))?;
        let mut hi = [0u8; 32];
        hi[16..32].copy_from_slice(&hi_val.to_be_bytes());

        guards.push(PoolGuard {
            kind: g["kind"].as_u64().ok_or("missing kind")? as u8,
            target,
            pool_id,
            lo,
            hi,
            which: g["which"].as_u64().ok_or("missing which")? as u8,
        });
    }
    Ok(guards)
}

fn main() {
    let args = match parse_args() {
        Ok(a) => a,
        Err(e) => {
            let _ = writeln!(std::io::stderr(), "Error: {}", e);
            print_usage_and_exit(1);
        }
    };

    let out_path = match validate_out_path(&args.out_path) {
        Ok(p) => p,
        Err(e) => {
            let _ = writeln!(std::io::stderr(), "Refusing output path: {}", e);
            std::process::exit(1);
        }
    };

    let signer = match create_signer(
        &args.key_file,
        &args.expected_address,
        &args.executor_address,
    ) {
        Ok(s) => s,
        Err(e) => {
            let _ = writeln!(std::io::stderr(), "Error initializing signer: {}", e);
            std::process::exit(1);
        }
    };

    let file = match File::open(&args.orders_path) {
        Ok(f) => f,
        Err(e) => {
            let _ = writeln!(
                std::io::stderr(),
                "Error opening orders file {:?}: {}",
                args.orders_path,
                e
            );
            std::process::exit(1);
        }
    };

    let mut out_file = match create_out_file(&out_path) {
        Ok(f) => f,
        Err(e) => {
            let _ = writeln!(
                std::io::stderr(),
                "Error creating output file {:?} (must not already exist): {}",
                out_path,
                e
            );
            std::process::exit(1);
        }
    };

    let reader = BufReader::new(file);
    let mut count = 0usize;

    for (line_no, line_res) in reader.lines().enumerate() {
        let line = match line_res {
            Ok(l) => l,
            Err(e) => {
                let _ = writeln!(
                    std::io::stderr(),
                    "Error reading line {}: {}",
                    line_no + 1,
                    e
                );
                std::process::exit(1);
            }
        };
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }

        let record: serde_json::Value = match serde_json::from_str(trimmed) {
            Ok(v) => v,
            Err(e) => {
                let _ = writeln!(
                    std::io::stderr(),
                    "Error parsing JSON at line {}: {}",
                    line_no + 1,
                    e
                );
                std::process::exit(1);
            }
        };

        // If file contains expected outcome field, only sign 'ok' records
        if let Some(exp) = record.get("expected") {
            if exp.as_str() != Some("ok") {
                continue;
            }
        }

        let case_id = record
            .get("case_id")
            .and_then(|v| v.as_str())
            .or_else(|| record.get("order_id").and_then(|v| v.as_str()))
            .unwrap_or("order")
            .to_string();

        let plan_val = record
            .get("plan")
            .or_else(|| record.get("arb_plan"))
            .ok_or_else(|| format!("line {}: missing plan/arb_plan", line_no + 1));
        let plan = match plan_val.and_then(parse_plan) {
            Ok(p) => p,
            Err(e) => {
                let _ = writeln!(
                    std::io::stderr(),
                    "Error parsing plan at line {}: {}",
                    line_no + 1,
                    e
                );
                std::process::exit(1);
            }
        };

        let guards = if let Some(arr) = record.get("guards").and_then(|g| g.as_array()) {
            match parse_guards(arr) {
                Ok(g) => g,
                Err(e) => {
                    let _ = writeln!(
                        std::io::stderr(),
                        "Error parsing guards at line {}: {}",
                        line_no + 1,
                        e
                    );
                    std::process::exit(1);
                }
            }
        } else {
            Vec::new()
        };

        let calldata_hex = if let Some(cd) = record.get("calldata_hex").and_then(|s| s.as_str()) {
            cd.to_string()
        } else {
            format!("0x{}", hex::encode(encode_execute_arb_guarded(&plan, &guards)))
        };

        let sim_calldata_bytes = encode_execute_arb(&plan);
        let sim_calldata_hex = format!("0x{}", hex::encode(&sim_calldata_bytes));

        let inputs = record.get("inputs").unwrap_or(&record);
        let nonce = inputs["nonce"].as_u64().unwrap_or(count as u64);
        let gas_limit = inputs["gas_limit"].as_u64().unwrap_or(600_000);
        let max_fee_per_gas = inputs["max_fee_per_gas"]
            .as_u64()
            .unwrap_or(50_000_000) as u128;
        let max_priority_fee_per_gas = inputs["max_priority_fee_per_gas"]
            .as_u64()
            .unwrap_or(0) as u128;
        let l2_head_block = inputs["l2_head_block"].as_u64().unwrap_or(80_507_010);
        let now_unix = inputs["now_unix"].as_f64().unwrap_or(1_791_174_746.0);

        let signed = match signer.sign_execute_arb_guarded(
            &calldata_hex,
            nonce,
            gas_limit,
            max_fee_per_gas,
            max_priority_fee_per_gas,
            l2_head_block,
            now_unix,
            None,
            Some(&sim_calldata_hex),
        ) {
            Ok(s) => s,
            Err(e) => {
                let _ = writeln!(
                    std::io::stderr(),
                    "[{}] signing failed: {:?}",
                    case_id,
                    e
                );
                std::process::exit(1);
            }
        };

        let out_obj = serde_json::json!({
            "case_id": case_id,
            "nonce": nonce,
            "raw_tx_hex": signed.raw_hex(),
            "tx_hash": signed.tx_hash,
            "signer_address": signer.address(),
        });

        if let Err(e) = writeln!(out_file, "{}", out_obj) {
            let _ = writeln!(
                std::io::stderr(),
                "Error writing output at line {}: {}",
                line_no + 1,
                e
            );
            std::process::exit(1);
        }

        count += 1;
    }

    let _ = writeln!(
        std::io::stdout(),
        "rh-signer-dryrun: successfully signed {} orders",
        count
    );
}
