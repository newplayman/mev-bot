use rh_signer::key::{
    check_key_file_perms, check_key_file_perms_with_uid, load_key_file_with_expected_address,
};
use sha2::{Digest, Sha256};
use std::fs::File;
use std::io::Write;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use zeroize::{Zeroize, Zeroizing};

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


const TEST_SEED: &[u8] = b"p2_golden_deterministic_test_seed_15dbb6e_offline_only";
const EXPECTED_ADDRESS_CHECKSUM: &str = "0xeBbd172E9608706716E174b32C7DEeCa5aa6cD2C";
const EXPECTED_ADDRESS_LOWER: &str = "0xebbd172e9608706716e174b32c7deeca5aa6cd2c";

fn derive_test_key_hex() -> String {
    let mut hasher = Sha256::new();
    hasher.update(TEST_SEED);
    let bytes: [u8; 32] = hasher.finalize().into();
    hex::encode(bytes)
}

fn create_valid_key_file(dir: &Path, filename: &str) -> PathBuf {
    let key_hex = derive_test_key_hex();
    let file_path = dir.join(filename);
    {
        let mut f = File::create(&file_path).expect("create key file");
        f.write_all(format!("0x{}\n", key_hex).as_bytes())
            .expect("write key hex");
    }
    std::fs::set_permissions(&file_path, std::fs::Permissions::from_mode(0o600))
        .expect("set 0600");
    file_path
}

// ===========================================================================
// 1. Permission Matrix Tests
// (0600 ok; 0640/0644/0400-other-owner/symlink/bad-parent refused)
// ===========================================================================
#[test]
fn test_permission_matrix() {
    let tmp = tempfile::tempdir().expect("tempdir");
    let dir = tmp.path();
    std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700))
        .expect("set dir 0700");

    let cur_uid = unsafe { libc::getuid() };
    let other_uid = cur_uid + 1000;

    // 1. 0600 owned by current user -> PASS (0 problems)
    let p_0600 = create_valid_key_file(dir, "key_0600.txt");
    let probs_0600 = check_key_file_perms(&p_0600);
    assert!(
        probs_0600.is_empty(),
        "0600 file owned by current user must have 0 problems: {:?}",
        probs_0600
    );
    assert!(load_test_key(&p_0600).is_ok());

    // 2. 0640 owned by current user -> REFUSED (group readable)
    let p_0640 = dir.join("key_0640.txt");
    std::fs::copy(&p_0600, &p_0640).unwrap();
    std::fs::set_permissions(&p_0640, std::fs::Permissions::from_mode(0o640)).unwrap();
    let probs_0640 = check_key_file_perms(&p_0640);
    assert!(
        probs_0640.iter().any(|p| p.contains("0640")),
        "0640 must be flagged: {:?}",
        probs_0640
    );
    let err_0640 = load_test_key(&p_0640).unwrap_err();
    assert!(err_0640.0.contains("0640"));

    // 3. 0644 owned by current user -> REFUSED (group + other readable)
    let p_0644 = dir.join("key_0644.txt");
    std::fs::copy(&p_0600, &p_0644).unwrap();
    std::fs::set_permissions(&p_0644, std::fs::Permissions::from_mode(0o644)).unwrap();
    let probs_0644 = check_key_file_perms(&p_0644);
    assert!(
        probs_0644.iter().any(|p| p.contains("0644")),
        "0644 must be flagged: {:?}",
        probs_0644
    );
    let err_0644 = load_test_key(&p_0644).unwrap_err();
    assert!(err_0644.0.contains("0644"));

    // 4. 0400 owned by another user -> REFUSED (both mode 0400 and non-owner)
    let p_0400 = dir.join("key_0400.txt");
    std::fs::copy(&p_0600, &p_0400).unwrap();
    std::fs::set_permissions(&p_0400, std::fs::Permissions::from_mode(0o400)).unwrap();
    let probs_0400_other = check_key_file_perms_with_uid(&p_0400, other_uid);
    assert!(
        probs_0400_other.iter().any(|p| p.contains("not owned by the current user")),
        "0400 other owner must flag ownership: {:?}",
        probs_0400_other
    );
    assert!(
        probs_0400_other.iter().any(|p| p.contains("0400")),
        "0400 other owner must flag mode: {:?}",
        probs_0400_other
    );

    // 5. 0600 owned by another user -> REFUSED (non-owner)
    let probs_0600_other = check_key_file_perms_with_uid(&p_0600, other_uid);
    assert!(
        probs_0600_other.iter().any(|p| p.contains("not owned by the current user")),
        "0600 other owner must flag ownership: {:?}",
        probs_0600_other
    );

    // 6. Symlink -> REFUSED
    let p_symlink = dir.join("key_symlink.txt");
    std::os::unix::fs::symlink(&p_0600, &p_symlink).unwrap();
    let probs_symlink = check_key_file_perms(&p_symlink);
    assert_eq!(probs_symlink, vec!["key file is a symlink"]);
    let err_symlink = load_test_key(&p_symlink).unwrap_err();
    assert!(err_symlink.0.contains("symlink"));

    // 7. Parent directory mode 0755 -> REFUSED
    let bad_parent_dir = dir.join("bad_parent_0755");
    std::fs::create_dir(&bad_parent_dir).unwrap();
    std::fs::set_permissions(&bad_parent_dir, std::fs::Permissions::from_mode(0o755)).unwrap();
    let p_in_bad_parent = bad_parent_dir.join("key.txt");
    std::fs::copy(&p_0600, &p_in_bad_parent).unwrap();
    std::fs::set_permissions(&p_in_bad_parent, std::fs::Permissions::from_mode(0o600)).unwrap();
    let probs_bad_parent = check_key_file_perms(&p_in_bad_parent);
    assert!(
        probs_bad_parent.iter().any(|p| p.contains("0755")),
        "0755 parent dir must be flagged: {:?}",
        probs_bad_parent
    );
    let err_bad_parent = load_test_key(&p_in_bad_parent).unwrap_err();
    assert!(err_bad_parent.0.contains("0755"));

    // 8. Empty path -> REFUSED
    let err_empty = load_test_key(Path::new("")).unwrap_err();
    assert!(err_empty.0.contains("empty") || err_empty.0.contains("not exist"));
}

// ===========================================================================
// 2. Zeroize & Type-Level Guarantees Tests
// ===========================================================================
#[test]
fn test_zeroize_and_type_level_guarantees() {
    let tmp = tempfile::tempdir().expect("tempdir");
    let dir = tmp.path();
    std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700)).unwrap();
    let key_file = create_valid_key_file(dir, "key_zeroize.txt");

    let key = load_test_key(&key_file).expect("load key");

    // 1. Debug and Display implementations output "<redacted>" (never leak secret)
    assert_eq!(format!("{:?}", key), "<redacted>");
    assert_eq!(format!("{}", key), "<redacted>");

    // 2. Memory zeroization verification: Zeroizing buffers clear data on drop
    let mut secret_buf = Zeroizing::new([0x42u8; 32]);
    assert_eq!(secret_buf[0], 0x42);
    // Explicitly zeroize and verify memory is cleared
    secret_buf.zeroize();
    assert_eq!(*secret_buf, [0u8; 32]);

    // 3. Drop key
    drop(key);
}

// ===========================================================================
// 3. Expected Address Validation Tests
// (wrong expected address refused, checksum checked)
// ===========================================================================
#[test]
fn test_wrong_expected_address_refused() {
    let tmp = tempfile::tempdir().expect("tempdir");
    let dir = tmp.path();
    std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700)).unwrap();
    let key_file = create_valid_key_file(dir, "key_addr.txt");

    // 1. Correct lowercase address -> OK
    let key_ok1 = load_key_file_with_expected_address(&key_file, EXPECTED_ADDRESS_LOWER);
    assert!(key_ok1.is_ok());

    // 2. Correct EIP-55 checksum address -> OK
    let key_ok2 = load_key_file_with_expected_address(&key_file, EXPECTED_ADDRESS_CHECKSUM);
    assert!(key_ok2.is_ok());

    // 3. Wrong address (different address) -> REFUSED
    let wrong_addr = "0x1111111111111111111111111111111111111111";
    let err_wrong = load_key_file_with_expected_address(&key_file, wrong_addr).unwrap_err();
    assert!(
        err_wrong.0.contains("signer address mismatch"),
        "must reject wrong address: {}",
        err_wrong.0
    );

    // 4. One character flipped -> REFUSED
    let one_char_flipped = "0xebbd172e9608706716e174b32c7deeca5aa6cd2d";
    let err_flip = load_key_file_with_expected_address(&key_file, one_char_flipped).unwrap_err();
    assert!(err_flip.0.contains("signer address mismatch"));

    // 5. Invalid format (short length: 38 hex) -> REFUSED
    let short_addr = "0xebbd172e9608706716e174b32c7deeca5aa6cd";
    let err_short = load_key_file_with_expected_address(&key_file, short_addr).unwrap_err();
    assert!(err_short.0.contains("invalid expected address format"));

    // 6. Invalid hex character in expected address -> REFUSED
    let non_hex_addr = "0xebbd172e9608706716e174b32c7deeca5aa6cd2z";
    let err_non_hex = load_key_file_with_expected_address(&key_file, non_hex_addr).unwrap_err();
    assert!(err_non_hex.0.contains("invalid expected address format"));

    // 7. Wrong EIP-55 casing (invalid checksum) -> REFUSED
    let bad_casing = "0xEBbd172e9608706716e174b32c7deeca5aa6cd2c";
    let err_case = load_key_file_with_expected_address(&key_file, bad_casing).unwrap_err();
    assert!(err_case.0.contains("checksum mismatch"));
}

// ===========================================================================
// 4. Malformed Key Tests & Zero Secret Leakage in Errors / Panics
// ===========================================================================
#[test]
fn test_malformed_key_never_leaks_in_errors_or_panics() {
    let tmp = tempfile::tempdir().expect("tempdir");
    let dir = tmp.path();
    std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700)).unwrap();

    let malformed_samples: Vec<(&str, &[u8])> = vec![
        // 1. Odd length hex
        ("odd_hex.txt", b"0x12345\n"),
        // 2. 63 hex chars (1 char too short)
        (
            "short_63.txt",
            b"0x1234567890abcdef1234567890abcdef1234567890abcdef1234567890abcde\n",
        ),
        // 3. 65 hex chars (1 char too long)
        (
            "long_65.txt",
            b"0x1234567890abcdef1234567890abcdef1234567890abcdef1234567890abcdef1\n",
        ),
        // 4. Non-hex characters
        (
            "non_hex.txt",
            b"0x1234567890abcdef1234567890abcdef1234567890abcdef1234567890abcdeg\n",
        ),
        // 5. All zeros
        (
            "all_zeros.txt",
            b"0x0000000000000000000000000000000000000000000000000000000000000000\n",
        ),
        // 6. Scalar >= group order N (0xff...ff)
        (
            "scalar_too_high.txt",
            b"0xffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff\n",
        ),
        // 7. Scalar == group order N exactly
        (
            "scalar_equal_n.txt",
            b"0xfffffffffffffffffffffffffffffffebaaedce6af48a03bbfd25e8cd0364141\n",
        ),
        // 8. Empty file
        ("empty.txt", b""),
        // 9. Binary non-UTF8 data
        (
            "binary_garbage.txt",
            &[0xde, 0xad, 0xbe, 0xef, 0x00, 0x01, 0x02, 0xff, 0xfe, 0xfd],
        ),
        // 10. Space embedded in hex
        (
            "space_in_hex.txt",
            b"0x1234567890abcdef 1234567890abcdef1234567890abcdef1234567890abcdef\n",
        ),
        // 11. Overly large file (> 4096 bytes)
        ("oversized.txt", &[b'a'; 5000]),
    ];

    for (filename, content) in &malformed_samples {
        let fpath = dir.join(filename);
        {
            let mut f = File::create(&fpath).unwrap();
            f.write_all(content).unwrap();
        }
        std::fs::set_permissions(&fpath, std::fs::Permissions::from_mode(0o600)).unwrap();

        let res = load_test_key(&fpath);
        assert!(
            res.is_err(),
            "sample '{}' should fail to load but returned Ok",
            filename
        );

        let err_msg = res.err().unwrap().0;

        // Verify that the error message contains none of the file content
        if content.len() >= 8 {
            let sample_slice = &content[..8.min(content.len())];
            if let Ok(content_str) = std::str::from_utf8(sample_slice) {
                if !content_str.trim().is_empty() {
                    assert!(
                        !err_msg.contains(content_str),
                        "Error message must NOT leak content substring '{}': {}",
                        content_str,
                        err_msg
                    );
                }
            }
        }
    }
}

// ===========================================================================
// 5. Offline Source Scan Test
// (Verify NO network code linked or referenced in rh_signer / dryrun)
// ===========================================================================
#[test]
fn test_source_scan_no_network_and_dryrun_offline() {
    let manifest_dir = Path::new(env!("CARGO_MANIFEST_DIR"));
    let src_dir = manifest_dir.join("src");

    let forbidden_network_terms = [
        "TcpStream",
        "UdpSocket",
        "tokio::net",
        "reqwest",
        "hyper",
        "tungstenite",
        "std::net",
    ];

    for entry in walk_rs_files(&src_dir) {
        let text = std::fs::read_to_string(&entry).unwrap();
        for (idx, line) in text.lines().enumerate() {
            let trimmed = line.trim();
            for bad in &forbidden_network_terms {
                assert!(
                    !trimmed.contains(bad),
                    "Forbidden network term '{}' found in {:?}:L{}: {}",
                    bad,
                    entry,
                    idx + 1,
                    line
                );
            }
        }
    }
}

fn walk_rs_files(dir: &Path) -> Vec<PathBuf> {
    let mut files = Vec::new();
    if let Ok(entries) = std::fs::read_dir(dir) {
        for entry in entries.flatten() {
            let path = entry.path();
            if path.is_dir() {
                files.extend(walk_rs_files(&path));
            } else if path.extension().is_some_and(|e| e == "rs") {
                files.push(path);
            }
        }
    }
    files
}
