use rh_signer::key::RedactedKey;
use serde::Deserialize;
use std::path::Path;
use std::sync::atomic::{AtomicUsize, Ordering};

pub const TRIAL_COUNT: usize = 30;
pub const ARM_NAMES: [&str; 3] = ["L", "R", "Rp"];
pub const BASELINE_DATA_BYTES: usize = 1028;
pub const BASELINE_DATA_SHA256: &str =
    "52cd4c7313a7e507d310b8010af8da7cbdf1f5d81190fe44741ecf04d0fa4ed6";

#[derive(Default)]
pub struct DispatchCounter(AtomicUsize);

impl DispatchCounter {
    pub fn calls(&self) -> usize {
        self.0.load(Ordering::SeqCst)
    }

    pub fn invoke<T>(&self, dispatch: impl FnOnce() -> T) -> T {
        self.0.fetch_add(1, Ordering::SeqCst);
        dispatch()
    }
}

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

/// Signed in-memory transaction prepared for either live dispatch or offline rehearsal.
/// This type deliberately does not implement Debug because it owns raw signed bytes.
pub struct PreparedCompareTrial {
    pub trial: usize,
    pub arm: &'static str,
    pub selected_gas: u64,
    pub tx: crate::tx::SignedProbeTx,
}

#[allow(clippy::too_many_arguments)]
pub fn prepare_compare_trial(
    scheduled: &ScheduledTrial,
    key: &RedactedKey,
    address: &[u8; 20],
    nonce: u64,
    selected_gas: u64,
    max_fee: u128,
    config: &crate::ab::AbConfig,
    endpoint: &crate::ab::Endpoint,
    baseline: &[u8],
) -> Result<PreparedCompareTrial, String> {
    let tx = match scheduled.arm {
        "L" | "R" => {
            crate::tx::build_and_sign_probe_tx(key, address, nonce, selected_gas, max_fee, 0)
        }
        "Rp" => crate::tx::build_and_sign_baseline_tx(
            key,
            address,
            nonce,
            selected_gas,
            max_fee,
            0,
            baseline,
        ),
        _ => return Err("unknown_arm".into()),
    }
    .map_err(|_| "transaction_build")?;
    let prepared = PreparedCompareTrial {
        trial: scheduled.trial,
        arm: scheduled.arm,
        selected_gas,
        tx,
    };
    validate_prepared_compare_trial(&prepared, config, endpoint, baseline)
        .map_err(|_| "prepared_trial_validation")?;
    Ok(prepared)
}

pub fn validate_prepared_compare_trial(
    prepared: &PreparedCompareTrial,
    config: &crate::ab::AbConfig,
    endpoint: &crate::ab::Endpoint,
    baseline: &[u8],
) -> Result<(), crate::ab::AbError> {
    crate::ab::validate_compare_dispatch(
        &prepared.tx,
        endpoint,
        config,
        prepared.arm,
        prepared.selected_gas,
        baseline,
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use rh_signer::key::RedactedKey;
    use std::path::PathBuf;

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

    fn prepared_fixture() -> (
        tempfile::TempDir,
        crate::ab::AbConfig,
        crate::ab::Endpoint,
        Vec<u8>,
        RedactedKey,
        [u8; 20],
    ) {
        let dir = tempfile::tempdir().unwrap();
        let mut config: CompareConfig =
            serde_json::from_str(include_str!("../config.compare.example.json")).unwrap();
        config.ab.key_file = dir.path().join("missing-key-sentinel");
        let key = RedactedKey::generate_ephemeral_for_lprobe().unwrap();
        let address = key.ethereum_address();
        config.ab.expected_address = format!("0x{}", hex::encode(address));
        let endpoint = config.ab.endpoints[0].clone();
        let baseline = load_baseline(
            &PathBuf::from(env!("CARGO_MANIFEST_DIR"))
                .join("tests/fixtures/T028-calldata-baseline.json"),
        )
        .unwrap();
        (dir, config.ab, endpoint, baseline, key, address)
    }

    #[test]
    fn all_arms_prepare_and_repeat_selected_gas_dispatch_validation() {
        let (_dir, config, endpoint, baseline, key, address) = prepared_fixture();
        let counter = DispatchCounter::default();
        for (trial, arm, gas) in [(1, "L", 27_087), (2, "R", 27_087), (3, "Rp", 39_450)] {
            assert!(gas < config.gas_limit);
            let scheduled = ScheduledTrial { trial, arm };
            let prepared = prepare_compare_trial(
                &scheduled,
                &key,
                &address,
                trial as u64,
                gas,
                20_000_000,
                &config,
                &endpoint,
                &baseline,
            )
            .unwrap();
            validate_prepared_compare_trial(&prepared, &config, &endpoint, &baseline).unwrap();
            if arm == "Rp" {
                assert!(crate::tx::verify_probe_tx_shape(
                    &prepared.tx.raw_bytes,
                    &address,
                    trial as u64,
                    gas,
                    prepared.tx.max_fee_per_gas,
                    prepared.tx.max_priority_fee_per_gas,
                )
                .is_err());
            } else {
                assert!(crate::ab::verify_probe_for_config(&prepared.tx, &config).is_err());
            }
        }
        assert_eq!(counter.calls(), 0);
    }

    #[test]
    fn dispatch_counter_counts_only_actual_boundary_invocations() {
        let counter = DispatchCounter::default();
        assert_eq!(counter.calls(), 0);
        assert_eq!(counter.invoke(|| 17), 17);
        assert_eq!(counter.calls(), 1);
    }

    #[test]
    fn selected_dispatch_validator_rejects_to_and_data_arm_mutations() {
        let (_dir, config, endpoint, baseline, key, address) = prepared_fixture();
        let r_schedule = ScheduledTrial { trial: 1, arm: "R" };
        let r_prepared = prepare_compare_trial(
            &r_schedule,
            &key,
            &address,
            1,
            27_087,
            20_000_000,
            &config,
            &endpoint,
            &baseline,
        )
        .unwrap();

        let mut wrong_to_config = config.clone();
        let mut wrong_address = address;
        wrong_address[19] ^= 1;
        wrong_to_config.expected_address = format!("0x{}", hex::encode(wrong_address));
        assert!(validate_prepared_compare_trial(
            &r_prepared,
            &wrong_to_config,
            &endpoint,
            &baseline
        )
        .is_err());

        let baseline_as_r = crate::tx::build_and_sign_baseline_tx(
            &key, &address, 2, 27_087, 20_000_000, 0, &baseline,
        )
        .unwrap();
        let mislabeled_r = PreparedCompareTrial {
            trial: 2,
            arm: "R",
            selected_gas: 27_087,
            tx: baseline_as_r,
        };
        assert!(
            validate_prepared_compare_trial(&mislabeled_r, &config, &endpoint, &baseline).is_err()
        );

        let rp_schedule = ScheduledTrial {
            trial: 3,
            arm: "Rp",
        };
        let rp_prepared = prepare_compare_trial(
            &rp_schedule,
            &key,
            &address,
            3,
            39_450,
            20_000_000,
            &config,
            &endpoint,
            &baseline,
        )
        .unwrap();
        assert!(crate::ab::validate_compare_dispatch(
            &rp_prepared.tx,
            &endpoint,
            &config,
            "Rp",
            rp_prepared.selected_gas,
            &baseline[..baseline.len() - 1],
        )
        .is_err());
    }

    #[test]
    fn selected_gas_validator_rejects_metadata_caps_and_hash_tampering() {
        let (_dir, config, endpoint, baseline, key, address) = prepared_fixture();
        let scheduled = ScheduledTrial { trial: 1, arm: "R" };
        let prepared = prepare_compare_trial(
            &scheduled, &key, &address, 9, 27_087, 20_000_000, &config, &endpoint, &baseline,
        )
        .unwrap();

        let mut bad_metadata = PreparedCompareTrial {
            trial: prepared.trial,
            arm: prepared.arm,
            selected_gas: prepared.selected_gas,
            tx: prepared.tx.clone(),
        };
        bad_metadata.tx.gas_limit += 1;
        assert!(
            validate_prepared_compare_trial(&bad_metadata, &config, &endpoint, &baseline).is_err()
        );

        let mut over_config = PreparedCompareTrial {
            trial: prepared.trial,
            arm: prepared.arm,
            selected_gas: config.gas_limit + 1,
            tx: prepared.tx.clone(),
        };
        over_config.tx.gas_limit = over_config.selected_gas;
        assert!(
            validate_prepared_compare_trial(&over_config, &config, &endpoint, &baseline).is_err()
        );

        let mut over_hard = PreparedCompareTrial {
            trial: prepared.trial,
            arm: prepared.arm,
            selected_gas: crate::config::HARD_MAX_GAS_LIMIT + 1,
            tx: prepared.tx.clone(),
        };
        over_hard.tx.gas_limit = over_hard.selected_gas;
        assert!(
            validate_prepared_compare_trial(&over_hard, &config, &endpoint, &baseline).is_err()
        );

        let mut bad_hash = PreparedCompareTrial {
            trial: prepared.trial,
            arm: prepared.arm,
            selected_gas: prepared.selected_gas,
            tx: prepared.tx.clone(),
        };
        bad_hash.tx.tx_hash_bytes[0] ^= 1;
        assert!(validate_prepared_compare_trial(&bad_hash, &config, &endpoint, &baseline).is_err());

        let mut bad_nonce = PreparedCompareTrial {
            trial: prepared.trial,
            arm: prepared.arm,
            selected_gas: prepared.selected_gas,
            tx: prepared.tx.clone(),
        };
        bad_nonce.tx.nonce += 1;
        assert!(
            validate_prepared_compare_trial(&bad_nonce, &config, &endpoint, &baseline).is_err()
        );

        let mut bad_fee = PreparedCompareTrial {
            trial: prepared.trial,
            arm: prepared.arm,
            selected_gas: prepared.selected_gas,
            tx: prepared.tx.clone(),
        };
        bad_fee.tx.max_fee_per_gas += 1;
        assert!(validate_prepared_compare_trial(&bad_fee, &config, &endpoint, &baseline).is_err());

        let mut bad_hash_string = PreparedCompareTrial {
            trial: prepared.trial,
            arm: prepared.arm,
            selected_gas: prepared.selected_gas,
            tx: prepared.tx.clone(),
        };
        bad_hash_string.tx.tx_hash = "0x00".into();
        assert!(
            validate_prepared_compare_trial(&bad_hash_string, &config, &endpoint, &baseline)
                .is_err()
        );

        let mut bad_raw = PreparedCompareTrial {
            trial: prepared.trial,
            arm: prepared.arm,
            selected_gas: prepared.selected_gas,
            tx: prepared.tx.clone(),
        };
        bad_raw.tx.raw_bytes[0] = 0x03;
        bad_raw.tx.tx_hash_bytes = crate::tx::keccak256(&bad_raw.tx.raw_bytes);
        bad_raw.tx.tx_hash = format!("0x{}", hex::encode(bad_raw.tx.tx_hash_bytes));
        bad_raw.tx.raw_hex = format!("0x{}", hex::encode(&bad_raw.tx.raw_bytes));
        assert!(validate_prepared_compare_trial(&bad_raw, &config, &endpoint, &baseline).is_err());

        let mut endpoint_with_auth = endpoint.clone();
        endpoint_with_auth.bearer_file = Some(std::path::PathBuf::from("auth-sentinel-not-read"));
        assert!(crate::ab::validate_compare_dispatch(
            &prepared.tx,
            &endpoint_with_auth,
            &config,
            "R",
            prepared.selected_gas,
            &baseline,
        )
        .is_err());
    }
}
