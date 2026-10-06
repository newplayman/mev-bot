use rh_signer::key::RedactedKey;
use rh_signer::signer::ExecutorSigner;
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::fs::File;
use std::io::Write;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};

/// Address derived from the deterministic TEST ONLY key. Every key load in tests goes through
/// the expected-address check; the raw (unchecked) loader is crate-private.
#[allow(dead_code)]
const TEST_SIGNER_ADDRESS: &str = "0xeBbd172E9608706716E174b32C7DEeCa5aa6cD2C";

#[allow(dead_code)]
fn load_test_key(
    path: impl AsRef<std::path::Path>,
) -> Result<rh_signer::key::RedactedKey, rh_signer::error::KeyFileError> {
    rh_signer::key::load_key_file_with_expected_address(path, TEST_SIGNER_ADDRESS)
}


pub const TEST_SEED: &[u8] = b"p2_golden_deterministic_test_seed_15dbb6e_offline_only";
pub const EXECUTOR_ADDRESS: &str = "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D";

#[allow(dead_code)]
pub fn get_golden_path() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .expect("parent of rh_signer")
        .join("tools/live/golden/p2_golden_15dbb6e.jsonl")
}

pub fn derive_test_key_bytes() -> [u8; 32] {
    let mut hasher = Sha256::new();
    hasher.update(TEST_SEED);
    hasher.finalize().into()
}

pub fn create_test_key() -> RedactedKey {
    let key_bytes = derive_test_key_bytes();
    let key_hex = hex::encode(key_bytes);

    let tmp = tempfile::tempdir().expect("tempdir");
    let dir = tmp.path();
    std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700)).unwrap();
    let key_file = dir.join("test_key.txt");
    {
        let mut f = File::create(&key_file).unwrap();
        f.write_all(format!("0x{}\n", key_hex).as_bytes()).unwrap();
    }
    std::fs::set_permissions(&key_file, std::fs::Permissions::from_mode(0o600)).unwrap();

    load_test_key(&key_file).expect("valid test key")
}

pub fn create_test_signer() -> ExecutorSigner {
    let key = create_test_key();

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
        TEST_SIGNER_ADDRESS,
        EXECUTOR_ADDRESS,
        &allowed_tokens,
        &allowed_pools,
        &max_amount_in,
        3_000_000,
        1_000_000_000,
        120,
        600,
    )
    .expect("test signer creation")
}
