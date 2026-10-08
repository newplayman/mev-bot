use serde_json::Value;
use std::collections::BTreeSet;
use std::process::Command;

/// Runs the non-cfg(test) CLI against the configured real HTTPS endpoints.
/// Set T016_TLS_SMOKE_CONFIG to the ordinary live endpoint config.
#[test]
#[ignore = "requires live endpoint configuration and is intended for the Node production binary"]
fn production_binary_tls_smoke_against_real_endpoints() {
    let config = std::env::var_os("T016_TLS_SMOKE_CONFIG")
        .expect("T016_TLS_SMOKE_CONFIG must name the live endpoint config");
    let output = Command::new(env!("CARGO_BIN_EXE_rh-lprobe-ab"))
        .arg("--config")
        .arg(config)
        .arg("--tls-smoke")
        .output()
        .expect("production TLS smoke CLI must start");
    assert!(output.status.success(), "production TLS smoke must succeed");
    let stdout = String::from_utf8(output.stdout).expect("TLS smoke output must be UTF-8");
    let mut names = BTreeSet::new();
    for line in stdout.lines() {
        let row: Value = serde_json::from_str(line).expect("each smoke row must be JSON");
        assert_eq!(row["mode"], "TLS_SMOKE");
        assert_eq!(row["ok"], true);
        assert_eq!(row["key_read"], false);
        assert_eq!(row["transactions_sent"], 0);
        let name = row["endpoint"].as_str().expect("endpoint name is required");
        assert!(names.insert(name.to_owned()), "duplicate endpoint row");
        assert!(row["http_status"].as_u64().is_some());
        assert!(row["elapsed_ms"].as_u64().is_some());
        if name == "EIRA" {
            assert_eq!(row["chain_id"], 4663);
            assert_eq!(row["send_probe_ok"], true);
            assert_ne!(row["send_probe_error_code"], -32601);
        } else if name == "SEQUENCER" {
            assert_eq!(row["send_probe_ok"], true);
            assert_ne!(row["send_probe_error_code"], -32601);
        } else {
            assert_eq!(row["http_status"], 200);
            assert!(row["send_probe_ok"].is_null());
        }
    }
    assert_eq!(
        names,
        ["BLOCKRAZOR", "EIRA", "SEQUENCER"]
            .into_iter()
            .map(str::to_owned)
            .collect()
    );
}
