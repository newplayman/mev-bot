//! Proves there is no public path that loads / accepts a private key without the
//! expected-address check (fail closed). Uses only the deterministic TEST ONLY key.
#[allow(dead_code)]
mod common;

use common::{derive_test_key_bytes, EXECUTOR_ADDRESS};
use rh_signer::key::load_key_file_with_expected_address;
use rh_signer::signer::ExecutorSigner;
use std::collections::HashMap;
use std::os::unix::fs::PermissionsExt;
use std::path::PathBuf;

const TEST_ADDR: &str = "0xeBbd172E9608706716E174b32C7DEeCa5aa6cD2C";
const OTHER_ADDR: &str = "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D";

fn write_key() -> (tempfile::TempDir, PathBuf) {
    let tmp = tempfile::tempdir().expect("tempdir");
    std::fs::set_permissions(tmp.path(), std::fs::Permissions::from_mode(0o700)).unwrap();
    let p = tmp.path().join("k.txt");
    std::fs::write(&p, format!("0x{}\n", hex::encode(derive_test_key_bytes()))).unwrap();
    std::fs::set_permissions(&p, std::fs::Permissions::from_mode(0o600)).unwrap();
    (tmp, p)
}

fn build(key: rh_signer::key::RedactedKey, expected: &str) -> Result<ExecutorSigner, String> {
    let tokens = vec!["0x5fc5360d0400a0fd4f2af552add042d716f1d168".to_string()];
    let pools = vec!["0x1111111111111111111111111111111111111111".to_string()];
    let mut caps = HashMap::new();
    caps.insert("0x5fc5360d0400a0fd4f2af552add042d716f1d168".to_string(), 500_000_000u128);
    ExecutorSigner::new(
        key, expected, EXECUTOR_ADDRESS, &tokens, &pools, &caps, 3_000_000, 1_000_000_000, 120, 600,
    )
}

#[test]
fn loader_requires_matching_address_fail_closed() {
    let (_t, p) = write_key();
    assert!(load_key_file_with_expected_address(&p, TEST_ADDR).is_ok());
    for bad in [OTHER_ADDR, "", "0x", "not-an-address", "0x1234"] {
        assert!(
            load_key_file_with_expected_address(&p, bad).is_err(),
            "expected address {:?} must be refused",
            bad
        );
    }
}

#[test]
fn signer_new_enforces_expected_address_fail_closed() {
    let (_t, p) = write_key();
    // obtain a key through the only public loader, then try to build a signer with wrong/empty addresses
    for bad in [OTHER_ADDR, "", "0x", "garbage"] {
        let key = load_key_file_with_expected_address(&p, TEST_ADDR).unwrap();
        let err = build(key, bad).err().unwrap_or_else(|| panic!("{:?} must be refused", bad));
        assert!(err.contains("signer address check failed"), "unexpected error: {}", err);
        assert!(!err.contains(&hex::encode(derive_test_key_bytes())), "error must not leak key");
    }
    let key = load_key_file_with_expected_address(&p, TEST_ADDR).unwrap();
    assert!(build(key, TEST_ADDR).is_ok());
}

/// API-surface guard: no `pub` function in the library may load a key file other than
/// `load_key_file_with_expected_address`, and the raw loader must not be `pub`.
#[test]
fn no_public_unchecked_loader_in_source() {
    let src = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("src");
    for entry in std::fs::read_dir(&src).unwrap() {
        let path = entry.unwrap().path();
        if path.extension().and_then(|e| e.to_str()) != Some("rs") {
            continue;
        }
        let text = std::fs::read_to_string(&path).unwrap();
        for (i, line) in text.lines().enumerate() {
            let t = line.trim_start();
            let is_pub = t.starts_with("pub fn ") || t.starts_with("pub use ");
            if is_pub && t.contains("load_key_file") && !t.contains("load_key_file_with_expected_address") {
                panic!("{}:{}: public unchecked key loader: {}", path.display(), i + 1, t);
            }
        }
    }
    // the raw loader must be crate-private
    let key_rs = std::fs::read_to_string(src.join("key.rs")).unwrap();
    assert!(key_rs.contains("pub(crate) fn load_key_file("));
}
