use serde_json::Value;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

const POOLS: &str = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa,0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb,0xcccccccccccccccccccccccccccccccccccccccc";

fn out_root() -> PathBuf {
    PathBuf::from(
        std::env::var_os("W3LEG_C5_TEST_OUT_ROOT")
            .expect("W3LEG_C5_TEST_OUT_ROOT must point to persistent external jobs2 storage"),
    )
}

fn execute_case(label: &str, work_budget: Option<usize>) -> (Value, Vec<Value>, Value) {
    let root = out_root();
    fs::create_dir_all(&root).unwrap();
    let output_dir = root.join(label);
    fs::create_dir_all(&output_dir).unwrap();
    let fixture =
        Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/w3leg_test_watchlist.json");
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_rh-w3leg-shadow"));
    cmd.args([
        "--touched",
        POOLS,
        "--watchlist",
        fixture.to_str().unwrap(),
        "--out",
        output_dir.to_str().unwrap(),
        "--budget",
        "64",
    ]);
    if let Some(budget) = work_budget {
        cmd.args(["--work-budget", &budget.to_string()]);
    }
    let output = cmd.output().unwrap();
    fs::write(root.join(format!("{label}.stdout.log")), &output.stdout).unwrap();
    fs::write(root.join(format!("{label}.stderr.log")), &output.stderr).unwrap();
    assert!(
        output.status.success(),
        "{label} failed: {}",
        String::from_utf8_lossy(&output.stderr)
    );

    let summary: Value =
        serde_json::from_slice(&fs::read(output_dir.join("summary.json")).unwrap()).unwrap();
    let records: Vec<Value> = fs::read_to_string(output_dir.join("three_leg_records.jsonl"))
        .unwrap()
        .lines()
        .map(|line| serde_json::from_str(line).unwrap())
        .collect();
    let batches: Vec<Value> = fs::read_to_string(output_dir.join("batch_timings.jsonl"))
        .unwrap()
        .lines()
        .map(|line| serde_json::from_str(line).unwrap())
        .collect();
    assert_eq!(
        batches.len(),
        1,
        "one direct-touched request must emit one batch timing row"
    );
    (summary, records, batches[0].clone())
}

fn route_semantics(records: &[Value]) -> Vec<(String, String, String)> {
    records
        .iter()
        .map(|row| {
            (
                row["route_id"].as_str().unwrap().to_string(),
                row["qualification_status"].as_str().unwrap().to_string(),
                row["state_anchor"].as_str().unwrap().to_string(),
            )
        })
        .collect()
}

#[test]
fn cli_work_budget_is_effective_bounded_and_repeatable() {
    let (zero, zero_records, zero_batch) = execute_case("low-0", Some(0));
    let (low, low_records, low_batch) = execute_case("low-1", Some(1));
    let (low_repeat, low_repeat_records, low_repeat_batch) = execute_case("low-1-repeat", Some(1));
    let (high, _high_records, high_batch) = execute_case("high-1000", Some(1000));
    let (high_repeat, high_repeat_records, high_repeat_batch) =
        execute_case("high-1000-repeat", Some(1000));
    let (default, _, default_batch) = execute_case("default-4096", None);

    for (summary, batch, limit) in [
        (&zero, &zero_batch, 0usize),
        (&low, &low_batch, 1usize),
        (&low_repeat, &low_repeat_batch, 1),
        (&high, &high_batch, 1000),
        (&high_repeat, &high_repeat_batch, 1000),
        (&default, &default_batch, 4096),
    ] {
        assert_eq!(
            summary["effective_work_budget"].as_u64(),
            Some(limit as u64)
        );
        assert_eq!(batch["effective_work_budget"].as_u64(), Some(limit as u64));
        assert!(batch["work_steps_explored"].as_u64().unwrap() <= limit as u64);
        assert!(batch["enum_nanos"].as_u64().unwrap() > 0);
        assert!(batch["total_eval_nanos"].as_u64().is_some());
        assert!(batch["batch_total_nanos"].as_u64().unwrap() > 0);
    }

    assert_eq!(low_batch["work_budget_truncated"], true);
    assert_eq!(low_batch["is_exact_total_count"], false);
    assert_eq!(low["work_budget_truncated_blocks"], 1);
    assert_eq!(low_repeat["work_budget_truncated_blocks"], 1);
    assert_eq!(zero_batch["work_steps_explored"], 0);
    assert_eq!(zero_batch["work_budget_truncated"], true);
    assert_eq!(zero_batch["is_exact_total_count"], false);
    assert!(zero_records.is_empty());
    assert_eq!(high_batch["work_budget_truncated"], false);
    assert_eq!(high_batch["is_exact_total_count"], true);
    assert_eq!(high_repeat_batch["is_exact_total_count"], true);
    assert_eq!(route_semantics(&_high_records), route_semantics(&high_repeat_records));
    assert_eq!(
        high_batch["work_steps_explored"],
        high_repeat_batch["work_steps_explored"]
    );
    assert_eq!(
        high["total_enumerated_cycles"],
        high_repeat["total_enumerated_cycles"]
    );
    assert!(
        high["total_enumerated_cycles"].as_u64().unwrap()
            > low["total_enumerated_cycles"].as_u64().unwrap()
    );
    assert_eq!(
        route_semantics(&low_records),
        route_semantics(&low_repeat_records)
    );
    assert_eq!(
        low_batch["work_steps_explored"],
        low_repeat_batch["work_steps_explored"]
    );

    for row in &low_records {
        assert!(row["eval_duration_ns"].as_u64().unwrap() > 0);
        assert_eq!(row["quote_call_duration_ns"], Value::Null);
        assert_eq!(row["quote_call_exact_result"], false);
        assert_eq!(
            row["eval_timing_scope"],
            "state_availability_check_not_exact_quote"
        );
        assert!(row.get("enumeration_duration_ns").is_none());
    }
    assert_eq!(low["raw_timing_ns"]["quote_call"]["sample_count"], 0);
    assert_eq!(
        low["raw_timing_ns"]["enumeration_per_block"]["sample_count"],
        1
    );
    assert_eq!(
        low["raw_timing_ns"]["batch_total_per_block"]["sample_count"],
        1
    );
}

fn invoke_mode_case(label: &str, mode_args: &[String], work_budget: usize) -> (Value, Vec<Value>) {
    let root = out_root();
    fs::create_dir_all(&root).unwrap();
    let output_dir = root.join(label);
    fs::create_dir_all(&output_dir).unwrap();
    let fixture_dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    let watchlist_path = fixture_dir.join("w3leg_test_watchlist.json");
    let mut args = vec![
        "--watchlist".to_string(),
        watchlist_path.to_str().unwrap().to_string(),
        "--out".to_string(),
        output_dir.to_str().unwrap().to_string(),
        "--budget".to_string(),
        "64".to_string(),
        "--work-budget".to_string(),
        work_budget.to_string(),
    ];
    args.extend_from_slice(mode_args);
    let output = Command::new(env!("CARGO_BIN_EXE_rh-w3leg-shadow"))
        .args(&args)
        .output()
        .unwrap();
    fs::write(root.join(format!("{label}.stdout.log")), &output.stdout).unwrap();
    fs::write(root.join(format!("{label}.stderr.log")), &output.stderr).unwrap();
    assert!(
        output.status.success(),
        "{label} failed: {}",
        String::from_utf8_lossy(&output.stderr)
    );
    let summary = serde_json::from_slice(&fs::read(output_dir.join("summary.json")).unwrap()).unwrap();
    let timings = fs::read_to_string(output_dir.join("batch_timings.jsonl"))
        .unwrap()
        .lines()
        .map(|line| serde_json::from_str(line).unwrap())
        .collect();
    (summary, timings)
}

#[test]
fn cli_budget_is_wired_in_corpus_and_batch_modes() {
    let root = out_root();
    fs::create_dir_all(&root).unwrap();
    let fixture_dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    let batch_input = root.join("batch-input.jsonl");
    let request = serde_json::json!({
        "id": "sample",
        "block": 100,
        "touched": [
            "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            "0xcccccccccccccccccccccccccccccccccccccccc"
        ]
    });
    fs::write(&batch_input, format!("{}\n", request)).unwrap();
    let corpus_path = fixture_dir.join("w3leg_test_corpus.jsonl");
    let (_, batch_rows) = invoke_mode_case(
        "batch-mode-low",
        &["--batch-touched-jsonl".into(), batch_input.to_str().unwrap().into()],
        2,
    );
    let (_, corpus_rows) = invoke_mode_case(
        "corpus-mode-low",
        &["--corpus".into(), corpus_path.to_str().unwrap().into()],
        2,
    );

    for (mode, rows) in [("batch_touched_jsonl", batch_rows), ("corpus", corpus_rows)] {
        assert!(!rows.is_empty(), "{mode} mode must emit per-block timing evidence");
        for row in rows {
            assert_eq!(row["mode"], mode);
            assert_eq!(row["requested_work_budget"].as_u64(), Some(2));
            assert_eq!(row["effective_work_budget"].as_u64(), Some(2));
            assert!(row["work_steps_explored"].as_u64().unwrap() <= 2);
            assert!(row["enum_nanos"].as_u64().unwrap() > 0);
            assert!(row["batch_total_nanos"].as_u64().unwrap() > 0);
        }
    }
}
