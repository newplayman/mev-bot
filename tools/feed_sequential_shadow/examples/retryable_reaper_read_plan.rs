//! Offline staged read-plan renderer. It never performs RPC.

use alloy_primitives::B256;
use feed_sequential_shadow::system_noop_gates::retryable_head_read_plan;

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<String> = std::env::args().collect();
    if args.len() < 2 || args.len() > 4 {
        return Err(
            "usage: retryable_reaper_read_plan <parent-hash> [next-get-offset] [ticket-id]".into(),
        );
    }
    let anchor: B256 = args[1].parse()?;
    let next_get = args.get(2).map(|s| parse_u64(s)).transpose()?;
    let ticket = args.get(3).map(|s| s.parse::<B256>()).transpose()?;
    let plan = retryable_head_read_plan(anchor, next_get, ticket);
    println!("{}", serde_json::to_string_pretty(&plan)?);
    Ok(())
}

fn parse_u64(value: &str) -> Result<u64, Box<dyn std::error::Error>> {
    let parsed = if let Some(hex) = value.strip_prefix("0x") {
        u64::from_str_radix(hex, 16)?
    } else {
        value.parse()?
    };
    Ok(parsed)
}
