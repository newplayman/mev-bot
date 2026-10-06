//! Guard test ensuring no non-test code in rh_engine or rh_submit calls lax LivePlanConfig::from_json.

use std::fs;
use std::path::Path;

fn production_source(content: &str) -> String {
    let mut out = String::new();
    let mut skip_depth = 0i32;
    let mut skip_item = false;
    for line in content.lines() {
        let t = line.trim();
        if skip_depth > 0 {
            skip_depth += line.matches('{').count() as i32;
            skip_depth -= line.matches('}').count() as i32;
            continue;
        }
        if skip_item {
            skip_depth = line.matches('{').count() as i32 - line.matches('}').count() as i32;
            skip_item = skip_depth > 0;
            continue;
        }
        if t.starts_with("#[cfg(test)]") || t.starts_with("#[cfg(feature = \"test-mock\")]") || t.starts_with("#[cfg(any(test, feature = \"test-mock\"))]") {
            skip_item = true;
            continue;
        }
        out.push_str(line);
        out.push('\n');
    }
    out
}

fn rust_files(dir: &Path) -> Vec<std::path::PathBuf> {
    let mut files = Vec::new();
    for entry in fs::read_dir(dir).unwrap() {
        let path = entry.unwrap().path();
        if path.is_dir() { files.extend(rust_files(&path)); }
        else if path.extension().and_then(|s| s.to_str()) == Some("rs") { files.push(path); }
    }
    files
}

#[test]
fn test_no_lax_live_plan_config_from_json_in_production_code() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).parent().unwrap();
    let targets = [root.join("rh_engine/src"), root.join("rh_submit/src")];

    for dir in &targets {
        for path in rust_files(dir) {
            let content = production_source(&fs::read_to_string(&path).unwrap());
            for (line_no, line) in content.lines().enumerate() {
                if line.contains("LivePlanConfig::from_json(") {
                    panic!(
                        "B2 regression: Forbidden call to lax LivePlanConfig::from_json found at {}:{}: {}",
                        path.display(), line_no + 1, line
                    );
                }
            }
        }
    }
}
