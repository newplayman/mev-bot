use serde::Deserialize;
use std::path::Path;

pub const TRIAL_COUNT: usize = 30;
pub const ARM_NAMES: [&str; 3] = ["L", "R", "Rp"];
pub const BASELINE_DATA_BYTES: usize = 1028;
pub const BASELINE_DATA_SHA256: &str =
    "52cd4c7313a7e507d310b8010af8da7cbdf1f5d81190fe44741ecf04d0fa4ed6";

#[derive(Debug, Clone, Deserialize)]
pub struct CompareConfig {
    pub ab: crate::ab::AbConfig,
    #[serde(default = "default_baseline_path")]
    pub baseline_path: std::path::PathBuf,
    #[serde(default)]
    pub intent_manifest: Option<std::path::PathBuf>,
}

fn default_baseline_path() -> std::path::PathBuf {
    "calldata-baseline.json".into()
}

#[derive(Debug, Clone, Deserialize)]
struct BaselineFile {
    selected: BaselineSelected,
}

#[derive(Debug, Clone, Deserialize)]
struct BaselineSelected {
    data_hex: String,
    bytes: usize,
}

pub fn load_baseline(path: &Path) -> Result<Vec<u8>, String> {
    let bytes = std::fs::read(path).map_err(|_| "baseline_read".to_owned())?;
    let fixture: BaselineFile =
        serde_json::from_slice(&bytes).map_err(|_| "baseline_json".to_owned())?;
    let hex = fixture
        .selected
        .data_hex
        .strip_prefix("0x")
        .unwrap_or(&fixture.selected.data_hex);
    let data = hex::decode(hex).map_err(|_| "baseline_hex".to_owned())?;
    if data.len() != BASELINE_DATA_BYTES || fixture.selected.bytes != BASELINE_DATA_BYTES {
        return Err("baseline_length".into());
    }
    use sha2::Digest;
    let digest = sha2::Sha256::digest(&data);
    if hex::encode(digest) != BASELINE_DATA_SHA256 {
        return Err("baseline_hash".into());
    }
    Ok(data)
}

#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize)]
pub struct ScheduledTrial {
    pub trial: usize,
    pub arm: &'static str,
}

/// Deterministic Fisher-Yates shuffle of exactly ten trials per arm.
pub fn randomized_schedule(seed: u64) -> Vec<ScheduledTrial> {
    let mut arms = Vec::with_capacity(TRIAL_COUNT);
    for arm in ARM_NAMES {
        arms.extend(std::iter::repeat_n(arm, 10));
    }
    let mut state = if seed == 0 {
        0x9e37_79b9_7f4a_7c15
    } else {
        seed
    };
    for i in (1..arms.len()).rev() {
        state ^= state << 13;
        state ^= state >> 7;
        state ^= state << 17;
        arms.swap(i, (state as usize) % (i + 1));
    }
    arms.into_iter()
        .enumerate()
        .map(|(i, arm)| ScheduledTrial { trial: i + 1, arm })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn schedule_is_deterministic_and_balanced() {
        let a = randomized_schedule(1028);
        assert_eq!(a, randomized_schedule(1028));
        assert_eq!(a.len(), 30);
        for arm in ARM_NAMES {
            assert_eq!(a.iter().filter(|row| row.arm == arm).count(), 10);
        }
    }

    #[test]
    fn baseline_is_exactly_the_frozen_payload() {
        let fixture = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("tests/fixtures/T028-calldata-baseline.json");
        let data = load_baseline(&fixture);
        assert_eq!(data.unwrap().len(), 1028);
    }
}
