use crate::{AtsError, Result};
use std::collections::BTreeMap;

// Provider-native millionths of a billing unit, not cross-provider "equivalent CUs".
pub fn byte_charge(bytes: u64, micro_units_per_byte: u64) -> Result<u64> {
    bytes
        .checked_mul(micro_units_per_byte)
        .ok_or(AtsError::Budget)
}
pub fn inclusive_windows(from: u64, to: u64, max_blocks: u64) -> Result<Vec<(u64, u64)>> {
    if from > to || max_blocks == 0 {
        return Err(AtsError::Config("LOG_WINDOW"));
    }
    let count = (to as u128 - from as u128) / max_blocks as u128 + 1;
    if count > 100_000 {
        return Err(AtsError::Config("WINDOW_MEMORY_BOUND"));
    }
    let mut result = Vec::new();
    let mut first = from;
    loop {
        let last = first.saturating_add(max_blocks - 1).min(to);
        result.push((first, last));
        if last == to {
            break;
        }
        first = last + 1;
    }
    Ok(result)
}
#[derive(Default)]
pub struct RateGate {
    next_ms: BTreeMap<String, u64>,
}
impl RateGate {
    // Fixed pacing is intentionally conservative in the scaffold. Formal implementation
    // must add provider RPS + rolling-throughput CU windows as specified in the manual.
    pub fn admit(&mut self, scope: &str, now_ms: u64, interval_ms: u64) -> Result<()> {
        if self.next_ms.get(scope).is_some_and(|n| *n > now_ms) {
            return Err(AtsError::RateLimited);
        }
        self.next_ms
            .insert(scope.into(), now_ms.saturating_add(interval_ms));
        Ok(())
    }
    pub fn cooldown(&mut self, scope: &str, until_ms: u64) {
        let entry = self.next_ms.entry(scope.into()).or_default();
        *entry = (*entry).max(until_ms);
    }
}
