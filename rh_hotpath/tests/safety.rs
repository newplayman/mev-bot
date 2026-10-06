use std::fs;
use std::path::{Path, PathBuf};

fn get_src_files(dir: &Path) -> Vec<PathBuf> {
    let mut files = Vec::new();
    if dir.is_dir() {
        for entry in fs::read_dir(dir).unwrap() {
            let entry = entry.unwrap();
            let path = entry.path();
            if path.is_dir() {
                files.extend(get_src_files(&path));
            } else if path.extension().and_then(|s| s.to_str()) == Some("rs") {
                files.push(path);
            }
        }
    }
    files
}

#[test]
fn test_safety_constraint_1_no_signing_or_private_keys_in_src() {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let src_dir = manifest_dir.join("src");
    let src_files = get_src_files(&src_dir);
    assert!(!src_files.is_empty(), "src directory must contain .rs files");

    let forbidden_substrings = [
        "eth_sendRawTransaction",
        "eth_sendTransaction",
        "eth_sign",
        "sign_transaction",
        "signTransaction",
        "private_key",
        "privateKey",
        "PRIVATE_KEY",
        "k256",
        "secp256k1",
        "alloy-signer",
        "alloy_signer",
    ];

    for file in &src_files {
        let content = fs::read_to_string(file).unwrap();
        for &forbidden in &forbidden_substrings {
            assert!(
                !content.contains(forbidden),
                "Safety Violation in {}: forbidden token '{}' found",
                file.display(),
                forbidden
            );
        }
    }

    // Also assert Cargo.toml has no forbidden dependencies
    let cargo_toml = fs::read_to_string(manifest_dir.join("Cargo.toml")).unwrap();
    for &forbidden_dep in &["k256", "secp256k1", "alloy-signer"] {
        assert!(
            !cargo_toml.contains(forbidden_dep),
            "Safety Violation in Cargo.toml: forbidden dependency '{}' found",
            forbidden_dep
        );
    }
}

#[test]
fn test_safety_constraint_2_only_allowed_outbound_rpc_methods() {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let src_dir = manifest_dir.join("src");
    let src_files = get_src_files(&src_dir);

    // The only allowed outbound JSON-RPC methods in src/
    let allowed_outbound_methods = ["eth_subscribe", "eth_unsubscribe", "eth_blockNumber"];

    for file in &src_files {
        let content = fs::read_to_string(file).unwrap();
        // Look for outbound JSON-RPC method values e.g. "method": "...", method: "..."
        for line in content.lines() {
            if line.contains("method") && line.contains('"') {
                // Find all quoted strings in the line
                let parts: Vec<&str> = line.split('"').collect();
                // A quoted string will be at odd indices 1, 3, 5...
                for (i, val) in parts.iter().enumerate() {
                    if i % 2 == 1 && val.starts_with("eth_") {
                        // Incoming notification method is eth_subscription
                        if *val == "eth_subscription" {
                            continue;
                        }
                        assert!(
                            allowed_outbound_methods.contains(val),
                            "Safety Violation in {}: unexpected RPC method '{}' found on line: {}",
                            file.display(),
                            val,
                            line
                        );
                    }
                }
            }
        }
    }
}
