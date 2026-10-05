use std::fs;
use std::path::Path;

const FORBIDDEN_STRINGS: &[&str] = &[
    "\"eth_sendRawTransaction\"",
    "\"eth_sendTransaction\"",
    "\"eth_sign\"",
    "\"eth_signTransaction\"",
    "\"personal_",
    "\"wallet_",
    "\"admin_",
    "\"debug_setHead\"",
];

fn scan_dir(dir: &Path) {
    for entry in fs::read_dir(dir).expect("read_dir failed") {
        let entry = entry.expect("dir entry failed");
        let path = entry.path();
        if path.is_dir() {
            scan_dir(&path);
        } else if path.extension().and_then(|s| s.to_str()) == Some("rs") {
            let content = fs::read_to_string(&path).expect("failed to read file");
            for forbidden in FORBIDDEN_STRINGS {
                assert!(
                    !content.contains(forbidden),
                    "FORBIDDEN SHADOW-VIOLATING RPC METHOD {} found in {}",
                    forbidden,
                    path.display()
                );
            }
        }
    }
}

#[test]
fn test_source_scan_shadow_only_enforced() {
    let src_dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("src");
    scan_dir(&src_dir);
}
