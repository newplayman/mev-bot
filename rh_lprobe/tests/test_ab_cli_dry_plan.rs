use std::fs;
use std::process::Command;

#[test]
fn cli_default_is_offline_keyless_dry_plan() {
    let dir = tempfile::tempdir().unwrap();
    let config_path = dir.path().join("ab-config.json");
    let output_path = dir.path().join("must-not-be-created.jsonl");
    let config = serde_json::json!({
        "endpoints": [
            {"name":"EIRA","url":"","url_env":"EIRA_URL","api_key_header_env":"EIRA_AUTH_HEADER","api_key_value_env":"EIRA_AUTH_VALUE"},
            {"name":"B","url":"https://b.example/","api_key_header":"X-Api-Key","api_key_file":"/must-not-be-opened/b-token"}
        ],
        "max_transactions":10,
        "schedule_seed":42,
        "max_fee_per_gas_wei":50000000u64,
        "gas_limit":27814,
        "max_total_gas":278140,
        "max_total_fee_wei":1000000000000000u64,
        "max_l1_fee_per_tx_wei":100000000000u64,
        "read_rpc":"https://readonly.example/",
        "feed_url":"wss://feed.example/",
        "expected_address":"0xd1ebb375c7a860d866ed9d8061f95ccbd525d510",
        "key_file":"/must-not-be-opened/keyfile",
        "stop_file":dir.path().join("LIVE_STOP"),
        "process_guard_files":["/missing/engine","/missing/bridge","/missing/account"]
    });
    fs::write(&config_path, serde_json::to_vec(&config).unwrap()).unwrap();
    let result = Command::new(env!("CARGO_BIN_EXE_rh-lprobe-ab"))
        .arg("--config")
        .arg(&config_path)
        .env_remove("EIRA_URL")
        .env_remove("EIRA_AUTH_HEADER")
        .env_remove("EIRA_AUTH_VALUE")
        .output()
        .unwrap();
    assert!(
        result.status.success(),
        "stderr={}",
        String::from_utf8_lossy(&result.stderr)
    );
    let stdout = String::from_utf8(result.stdout).unwrap();
    assert!(stdout.contains("\"mode\":\"DRY_PLAN\""));
    assert!(stdout.contains("\"key_read\":false"));
    assert!(stdout.contains("\"network\":false"));
    assert!(!output_path.exists());
}

#[test]
fn cli_tls_smoke_rejects_live_flags_before_live_preflight() {
    let dir = tempfile::tempdir().unwrap();
    let config_path = dir.path().join("ab-config.json");
    let config = serde_json::json!({
        "endpoints": [
            {"name":"EIRA","url":"https://eira.example/"},
            {"name":"SEQUENCER","url":"https://sequencer.example/"}
        ],
        "max_transactions":2,
        "schedule_seed":1,
        "max_fee_per_gas_wei":50000000u64,
        "gas_limit":27814,
        "max_total_gas":55628,
        "max_total_fee_wei":1000000000000000u64,
        "max_l1_fee_per_tx_wei":100000000000u64,
        "read_rpc":"https://readonly.example/",
        "feed_url":"wss://feed.example/",
        "expected_address":"0xd1ebb375c7a860d866ed9d8061f95ccbd525d510",
        "key_file":"/must-not-be-opened/keyfile",
        "stop_file":dir.path().join("LIVE_STOP")
    });
    fs::write(&config_path, serde_json::to_vec(&config).unwrap()).unwrap();
    let result = Command::new(env!("CARGO_BIN_EXE_rh-lprobe-ab"))
        .arg("--config")
        .arg(&config_path)
        .arg("--tls-smoke")
        .arg("--live")
        .output()
        .unwrap();
    assert!(!result.status.success());
    assert!(String::from_utf8_lossy(&result.stderr).contains("mutually exclusive"));
    assert!(!String::from_utf8_lossy(&result.stdout).contains("transactions_sent"));
}

#[test]
fn compare_offline_rehearsal_validates_all_arms_without_key_or_dispatch() {
    let dir = tempfile::tempdir().unwrap();
    let mut config: serde_json::Value =
        serde_json::from_str(include_str!("../config.compare.example.json")).unwrap();
    let key_sentinel = dir.path().join("fake-key-must-not-be-read");
    config["ab"]["key_file"] = serde_json::json!(key_sentinel);
    config["ab"]["stop_file"] = serde_json::json!(dir.path().join("LIVE_STOP"));
    config["ab"]["process_guard_files"] = serde_json::json!([
        dir.path().join("ACTIVE_PIDS"),
        dir.path().join("BRIDGE_ACTIVE_PIDS"),
        dir.path().join("OTHER_ACCOUNT_SENDER_ACTIVE"),
        dir.path().join("P4_WINDOW")
    ]);
    let config_path = dir.path().join("config.json");
    fs::write(&config_path, serde_json::to_vec(&config).unwrap()).unwrap();
    let fixture = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("tests/fixtures/T028-calldata-baseline.json");
    fs::copy(fixture, dir.path().join("calldata-baseline.json")).unwrap();
    let output_path = dir.path().join("rehearsal.jsonl");

    let result = Command::new(env!("CARGO_BIN_EXE_rh-lprobe-compare"))
        .arg("--config")
        .arg(&config_path)
        .arg("--rehearse-offline")
        .arg("--output")
        .arg(&output_path)
        .env_remove("RH_LPROBE_ARMED")
        .output()
        .unwrap();
    assert!(
        result.status.success(),
        "stderr={}",
        String::from_utf8_lossy(&result.stderr)
    );
    assert!(!key_sentinel.exists());
    let output = fs::read_to_string(&output_path).unwrap();
    let summary = output.lines().last().unwrap();
    assert!(summary.contains("\"mode\":\"REHEARSE_OFFLINE\""));
    assert!(summary.contains("\"complete\":true"));
    assert!(summary.contains("\"prepared\":30"));
    assert!(summary.contains("\"validated\":30"));
    assert!(summary.contains("\"intents\":30"));
    assert!(summary.contains("\"send_calls\":0"));
    assert!(summary.contains("\"R\":10"));
    assert!(summary.contains("\"Rp\":10"));
    assert!(summary.contains("\"L\":10"));
    assert!(!output.contains("raw_transaction"));
    assert!(!output.contains("private_key"));
    let intent_path = output_path.with_extension("intent.jsonl");
    let intents = fs::read_to_string(&intent_path).unwrap();
    assert_eq!(intents.lines().count(), 30);
    assert!(intents
        .lines()
        .all(|line| line.contains("\"kind\":\"intent\"")));

    let collision = Command::new(env!("CARGO_BIN_EXE_rh-lprobe-compare"))
        .arg("--config")
        .arg(&config_path)
        .arg("--rehearse-offline")
        .arg("--output")
        .arg(&output_path)
        .output()
        .unwrap();
    assert!(!collision.status.success());

    let intent_collision_output = dir.path().join("intent-collision.jsonl");
    fs::write(
        intent_collision_output.with_extension("intent.jsonl"),
        b"pre-existing sentinel",
    )
    .unwrap();
    let intent_collision = Command::new(env!("CARGO_BIN_EXE_rh-lprobe-compare"))
        .arg("--config")
        .arg(&config_path)
        .arg("--rehearse-offline")
        .arg("--output")
        .arg(&intent_collision_output)
        .output()
        .unwrap();
    assert!(!intent_collision.status.success());
    assert!(!intent_collision_output.exists());

    let conflicting = Command::new(env!("CARGO_BIN_EXE_rh-lprobe-compare"))
        .arg("--config")
        .arg(&config_path)
        .arg("--rehearse-offline")
        .arg("--live")
        .arg("--output")
        .arg(dir.path().join("must-not-exist.jsonl"))
        .output()
        .unwrap();
    assert!(!conflicting.status.success());
    assert!(!dir.path().join("must-not-exist.jsonl").exists());
}
