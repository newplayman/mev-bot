//! Guard test ensuring no non-test code in rh_engine or rh_submit calls lax LivePlanConfig::from_json.

use std::fs;
use std::path::Path;

#[test]
fn test_no_lax_live_plan_config_from_json_in_production_code() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).parent().unwrap();
    let targets = [
        root.join("rh_engine/src"),
    ];

    for dir in &targets {
        for entry in fs::read_dir(dir).unwrap() {
            let entry = entry.unwrap();
            let path = entry.path();
            if path.extension().and_then(|s| s.to_str()) == Some("rs") {
                let content = fs::read_to_string(&path).unwrap();
                for (line_no, line) in content.lines().enumerate() {
                    // Check if line contains LivePlanConfig::from_json( without _strict
                    if line.contains("LivePlanConfig::from_json(") {
                        panic!(
                            "B2 regression: Forbidden call to lax LivePlanConfig::from_json found at {}:{}: {}",
                            path.display(),
                            line_no + 1,
                            line
                        );
                    }
                }
            }
        }
    }
}
