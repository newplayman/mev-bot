//! Regression guard: `rh_replay/src` must not contain fixture-specific block numbers.
//!
//! The replay must make every decision from replayed state and the deterministic synthetic clock;
//! a hard-coded block number (decimal >= 80_000_000 or a 7+ digit hex literal in the same range)
//! is the signature of overfitting to a recorded corpus (e.g. fixed "retry blocks" or a fixed
//! bootstrap pin block). Large non-block constants (hash constants, ns-per-second, wei amounts)
//! lie outside the block window checked here.

use std::fs;
use std::path::{Path, PathBuf};

/// Plausible block-number window: [80_000_000, 1_000_000_000). Hex literals are only checked at
/// exactly 7 digits (blocks 0x4c4b400..0xfffffff); 8-digit hex values are 4-byte selectors / hash
/// constants, not blocks.
const BLOCK_LO: u128 = 80_000_000;
const BLOCK_HI: u128 = 1_000_000_000;

fn rs_files(dir: &Path, out: &mut Vec<PathBuf>) {
    for e in fs::read_dir(dir).unwrap() {
        let p = e.unwrap().path();
        if p.is_dir() {
            rs_files(&p, out);
        } else if p.extension().is_some_and(|x| x == "rs") {
            out.push(p);
        }
    }
}

/// Returns (line, literal) for every numeric literal in code (not in comments / `#[cfg(test)]`-free
/// string literals) whose value lies in the block window.
fn scan(src: &str) -> Vec<(usize, String)> {
    let b: Vec<char> = src.chars().collect();
    let mut hits = Vec::new();
    let (mut i, mut line) = (0usize, 1usize);
    while i < b.len() {
        let c = b[i];
        if c == '\n' {
            line += 1;
            i += 1;
        } else if c == '/' && i + 1 < b.len() && b[i + 1] == '/' {
            while i < b.len() && b[i] != '\n' {
                i += 1;
            }
        } else if c == '/' && i + 1 < b.len() && b[i + 1] == '*' {
            i += 2;
            while i + 1 < b.len() && !(b[i] == '*' && b[i + 1] == '/') {
                if b[i] == '\n' {
                    line += 1;
                }
                i += 1;
            }
            i += 2;
        } else if c == '"' {
            // string literal (also covers hex strings such as "0x4d4e17f")
            let start = i;
            i += 1;
            while i < b.len() && b[i] != '"' {
                if b[i] == '\\' {
                    i += 1;
                }
                if i < b.len() && b[i] == '\n' {
                    line += 1;
                }
                i += 1;
            }
            let s: String = b[start + 1..i.min(b.len())].iter().collect();
            if let Some(h) = s.strip_prefix("0x") {
                let digits: String = h.chars().filter(|c| *c != '_').collect();
                if digits.len() == 7 && digits.chars().all(|c| c.is_ascii_hexdigit()) {
                    if let Ok(v) = u128::from_str_radix(&digits, 16) {
                        if (BLOCK_LO..BLOCK_HI).contains(&v) {
                            hits.push((line, format!("\"0x{digits}\"")));
                        }
                    }
                }
            }
            i += 1;
        } else if c.is_ascii_digit() && (i == 0 || !(b[i - 1].is_alphanumeric() || b[i - 1] == '_')) {
            let start = i;
            let is_hex = c == '0' && i + 1 < b.len() && (b[i + 1] == 'x' || b[i + 1] == 'X');
            if is_hex {
                i += 2;
                while i < b.len() && (b[i].is_ascii_hexdigit() || b[i] == '_') {
                    i += 1;
                }
                let tok: String = b[start + 2..i].iter().filter(|c| **c != '_').collect();
                // strip an integer suffix glued to the digits (e.g. 0x1234u64 -> hex digits only up to 'u')
                let digits: String = tok
                    .chars()
                    .take_while(|c| c.is_ascii_hexdigit())
                    .collect();
                if digits.len() == 7 {
                    if let Ok(v) = u128::from_str_radix(&digits, 16) {
                        if (BLOCK_LO..BLOCK_HI).contains(&v) {
                            hits.push((line, format!("0x{digits}")));
                        }
                    }
                }
            } else {
                while i < b.len() && (b[i].is_ascii_digit() || b[i] == '_') {
                    i += 1;
                }
                let tok: String = b[start..i].iter().filter(|c| **c != '_').collect();
                let is_float = i < b.len() && b[i] == '.' && i + 1 < b.len() && b[i + 1].is_ascii_digit();
                if !is_float {
                    if let Ok(v) = tok.parse::<u128>() {
                        if (BLOCK_LO..BLOCK_HI).contains(&v) {
                            hits.push((line, tok));
                        }
                    }
                }
            }
        } else {
            i += 1;
        }
    }
    hits
}

#[test]
fn scanner_flags_block_like_literals() {
    let sample = "let a = 81060223u64; let b = \"0x4d4e17f\"; let c = 0x4d4e1bd; let d = [81_060_285, 3];";
    let hits = scan(sample);
    let lits: Vec<String> = hits.into_iter().map(|(_, l)| l).collect();
    assert_eq!(lits.len(), 4, "{lits:?}");
    // legit constants outside the window / in comments / floats are not flagged
    let ok = "// 81060223\nlet ns = 1_000_000_000; let w = 1_700_000_000.0; let k = 0x9908_b0df;";
    assert!(scan(ok).is_empty());
}

#[test]
fn src_contains_no_block_number_constants() {
    let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("src");
    let mut files = Vec::new();
    rs_files(&root, &mut files);
    assert!(!files.is_empty());
    let mut violations = Vec::new();
    for f in files {
        let src = fs::read_to_string(&f).unwrap();
        for (line, lit) in scan(&src) {
            violations.push(format!("{}:{}: {}", f.display(), line, lit));
        }
    }
    assert!(
        violations.is_empty(),
        "fixture-specific block-number-like literals found in rh_replay/src:\n{}",
        violations.join("\n")
    );
}
