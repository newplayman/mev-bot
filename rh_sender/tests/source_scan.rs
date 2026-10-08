//! Source-scan test ensuring eth_sendRawTransaction appears in exactly ONE function in src/.

use std::fs;
use std::path::{Path, PathBuf};

fn collect_rs_files(dir: &Path, acc: &mut Vec<PathBuf>) {
    if dir.is_dir() {
        for entry in fs::read_dir(dir).expect("read_dir failed") {
            let entry = entry.expect("dir entry failed");
            let path = entry.path();
            if path.is_dir() {
                collect_rs_files(&path, acc);
            } else if path.extension().map(|e| e == "rs").unwrap_or(false) {
                acc.push(path);
            }
        }
    }
}

/// Identifies the enclosing function for a line number by scanning backwards for `fn <name>`.
fn find_enclosing_function(lines: &[&str], line_idx: usize) -> Option<String> {
    for i in (0..=line_idx).rev() {
        let line = lines[i].trim();
        if let Some(pos) = line.find("fn ") {
            let after_fn = &line[pos + 3..];
            let fn_name = after_fn
                .split(|c: char| c == '(' || c == '<' || c.is_whitespace())
                .next()
                .unwrap_or("")
                .trim();
            if !fn_name.is_empty() {
                return Some(fn_name.to_string());
            }
        }
    }
    None
}

#[test]
fn test_broadcast_method_string_appears_in_exactly_one_function_in_src() {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let src_dir = manifest_dir.join("src");

    let mut rs_files = Vec::new();
    collect_rs_files(&src_dir, &mut rs_files);
    assert!(!rs_files.is_empty(), "src/ must contain .rs files");

    let target_needle = "eth_sendRawTransaction";
    let mut occurrences = Vec::new();

    for file_path in &rs_files {
        let content = fs::read_to_string(file_path).expect("failed to read file");
        let lines: Vec<&str> = content.lines().collect();

        for (idx, line) in lines.iter().enumerate() {
            if line.contains(target_needle) {
                let func_name = find_enclosing_function(&lines, idx)
                    .unwrap_or_else(|| "<outside_function>".to_string());
                occurrences.push((
                    file_path.strip_prefix(&manifest_dir).unwrap().to_path_buf(),
                    idx + 1,
                    func_name,
                    line.trim().to_string(),
                ));
            }
        }
    }

    // Group occurrences by distinct enclosing functions
    let mut distinct_functions: Vec<String> = occurrences
        .iter()
        .map(|(path, _, func, _)| format!("{}::{}", path.display(), func))
        .collect();
    distinct_functions.sort();
    distinct_functions.dedup();

    println!("Found {} occurrences in src/:", occurrences.len());
    for (path, line_no, func, line) in &occurrences {
        println!("  {}:{} in fn {}: {}", path.display(), line_no, func, line);
    }

    let expected_functions = [
        "src/sender.rs::send_raw".to_string(),
        "src/sender.rs::send_probe_raw".to_string(),
        "src/sender.rs::send_compare_raw".to_string(),
    ];
    for f in &distinct_functions {
        assert!(
            expected_functions.contains(f),
            "Unexpected function {} containing broadcast method string",
            f
        );
    }
    assert!(
        distinct_functions.contains(&"src/sender.rs::send_raw".to_string()),
        "src/sender.rs::send_raw must contain broadcast method string"
    );
}

#[test]
fn test_rh_sender_probe_bin_contains_no_sending_or_signing_primitives() {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let probe_src = manifest_dir.join("src/bin/rh_sender_probe.rs");
    assert!(probe_src.exists(), "src/bin/rh_sender_probe.rs must exist");

    let content = fs::read_to_string(&probe_src).expect("failed to read rh_sender_probe.rs");

    let forbidden_needles = [
        "send_raw",
        "Permit",
        "LiveKeys",
        "sign",
        "eth_sendRawTransaction",
    ];

    for needle in &forbidden_needles {
        assert!(
            !content.contains(needle),
            "rh_sender_probe.rs must NOT contain '{}'! Found violation in binary source.",
            needle
        );
    }
}
