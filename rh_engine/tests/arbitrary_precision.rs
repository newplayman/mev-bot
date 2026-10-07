use flate2::read::GzDecoder;
use rh_engine::corpus_writer::CorpusWriter;
use rh_hotpath::event::NodeFullLog;
use rh_replay::config::Config;
use serde_json::Value;
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};
use tempfile::tempdir;

fn collect_numbers(value: &Value, path: &str, out: &mut Vec<(String, String)>) {
    match value {
        Value::Number(number) => out.push((path.to_string(), number.to_string())),
        Value::Array(values) => values
            .iter()
            .enumerate()
            .for_each(|(i, v)| collect_numbers(v, &format!("{path}[{i}]"), out)),
        Value::Object(values) => values
            .iter()
            .for_each(|(key, v)| collect_numbers(v, &format!("{path}.{key}"), out)),
        _ => {}
    }
}

fn collect_line_numbers(
    path: &Path,
    label: &str,
    gzip: bool,
    out: &mut Vec<(String, String)>,
    limit: usize,
) {
    let reader: Box<dyn BufRead> = if gzip {
        Box::new(BufReader::new(GzDecoder::new(File::open(path).unwrap())))
    } else {
        Box::new(BufReader::new(File::open(path).unwrap()))
    };
    for (line_idx, line) in reader.lines().enumerate() {
        let line = line.unwrap();
        if let Ok(value) = serde_json::from_str::<Value>(&line) {
            collect_numbers(&value, &format!("{label}:{}", line_idx + 1), out);
        }
        if out.len() >= limit {
            break;
        }
    }
}

fn run3_dir() -> PathBuf {
    std::env::var_os("RH_DET_RUN3_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            PathBuf::from(
                "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/detdata_run3",
            )
        })
}

#[test]
fn arbitrary_precision_float_bits_match_std_parser_for_run3_corpus() {
    let out_dir = run3_dir().join("out");
    let mut samples = Vec::new();
    collect_line_numbers(
        &out_dir.join("decisions.jsonl"),
        "decisions",
        false,
        &mut samples,
        300,
    );
    collect_line_numbers(
        &out_dir.join("tape.0.jsonl.gz"),
        "tape",
        true,
        &mut samples,
        600,
    );
    collect_line_numbers(
        &out_dir.join("corpus.jsonl.gz"),
        "corpus",
        true,
        &mut samples,
        900,
    );
    assert_eq!(samples.len(), 902, "run3 numeric sample set changed");

    let mut mismatches = Vec::new();
    for (path, token) in &samples {
        let serde_value = serde_json::from_str::<f64>(token).expect("serde_json f64");
        let std_value = token.parse::<f64>().expect("std f64");
        if serde_value.to_bits() != std_value.to_bits() {
            mismatches.push((
                path.clone(),
                token.clone(),
                serde_value.to_bits(),
                std_value.to_bits(),
            ));
        }
    }
    for token in [
        "0.1",
        "1.0000000000000002",
        "1712345678.1234500408172607421875",
        "2.2250738585072014e-308",
        "1.7976931348623157e308",
        "-0.0",
    ] {
        let serde_value = serde_json::from_str::<f64>(token).unwrap();
        let std_value = token.parse::<f64>().unwrap();
        assert_eq!(
            serde_value.to_bits(),
            std_value.to_bits(),
            "edge token {token}"
        );
    }
    assert!(mismatches.is_empty(), "serde_json/std float mismatches: {mismatches:?}");
    eprintln!(
        "float bit comparison: {} run3 numeric samples, {} mismatches",
        samples.len(),
        mismatches.len()
    );
}

#[test]
fn serde_json_float_roundtrip_matches_std_for_struct_and_value_paths() {
    #[derive(serde::Deserialize)]
    struct NumberField { value: f64 }

    let samples = [
        "1791288288.2644517", "0.1", "1.0000000000000002",
        "1.2345678901234567", "1.2345678901234565", "12345678901234567",
        "0.12345678901234567", "9.999999999999999e-20", "2.2250738585072011e-308",
        "5e-324", "1.7976931348623157e308", "-0.0", "9007199254740991",
        "9007199254740993", "1.0000000000000001", "2.2250738585072014e-308",
        "-1791288288.2644517",
    ];
    for token in samples {
        let expected = token.parse::<f64>().unwrap().to_bits();
        assert_eq!(serde_json::from_str::<f64>(token).unwrap().to_bits(), expected, "scalar {token}");
        let wrapped: NumberField = serde_json::from_str(&format!(r#"{{"value":{token}}}"#)).unwrap();
        assert_eq!(wrapped.value.to_bits(), expected, "struct {token}");
        let value: Value = serde_json::from_str(token).unwrap();
        assert_eq!(value.as_f64().unwrap().to_bits(), expected, "Value {token}");
    }
}

#[test]
fn applied_jobs_and_decision_line_round_trip_in_engine_build() {
    use rh_replay::pipeline::AppliedJob;

    let jobs = vec![
        AppliedJob::Bootstrap {
            id: Some(17),
            key: "pool-key".to_string(),
            pinned: 123,
            proxied: true,
        },
        AppliedJob::MarketRefs {
            id: Some(18),
            base_fee_wei: Some(20_000_000),
            wall: 1_791_288_288.264_69,
        },
        AppliedJob::MarketRefs {
            id: None,
            base_fee_wei: None,
            wall: 0.1,
        },
    ];
    for job in &jobs {
        let json = serde_json::to_string(job).unwrap();
        let decoded: AppliedJob = serde_json::from_str(&json).unwrap();
        assert_eq!(decoded, *job);
    }

    use rh_hotpath::event::{
        FeedMsgEvent, FeedTxEvent, HotpathEvent, NodeFullLogEvent, NodeHead0Event, NodeLogEvent,
        ParseErrorEvent, ReconnectEvent,
    };
    let events = vec![
        HotpathEvent::NodeLog(NodeLogEvent {
            recv_ns: 1_791_288_288_264_690_000,
            parsed_ns: 1_791_288_288_264_690_123,
            block: 81_616_244,
            tx_hash: [0x11; 32],
            tx_index: 4,
            log_index: 7,
            address: [0x22; 20],
            topic0: [0x33; 32],
            removed: false,
            data_len: 64,
        }),
        HotpathEvent::NodeFullLog(NodeFullLogEvent {
            recv_ns: 101,
            recv_wall_bits: Some(1700000000.0f64.to_bits()),
            parsed_ns: 102,
            block: 81_616_245,
            tx_hash: [0x44; 32],
            tx_index: 5,
            log_index: 8,
            address: [0x55; 20],
            topic0: [0x66; 32],
            removed: false,
            data_len: 2,
            topics: vec![[0x66; 32]],
            data: vec![0xaa, 0xbb],
            block_hash: Some([0x77; 32]),
        }),
        HotpathEvent::FeedMsg(FeedMsgEvent {
            recv_ns: 201,
            parsed_ns: 202,
            seq: 91,
            n_msgs_in_frame: 2,
            frame_compressed_bytes: Some(128),
        }),
        HotpathEvent::FeedTx(FeedTxEvent {
            seq: 92,
            recv_ns: 301,
            decoded_ns: 302,
            tx_hash: [0x88; 32],
            tx_type: 2,
            to: Some([0x99; 20]),
            selector: Some([0xaa; 4]),
            idx_in_block: 3,
            nonce: Some(17),
        }),
        HotpathEvent::NodeHead0(NodeHead0Event { block: 81_616_246, recv_ns: None, source: None, head_hash: None, parent_hash: None }),
        HotpathEvent::Reconnect(ReconnectEvent {
            src: "ws".to_string(),
            reason: "closed".to_string(),
        }),
        HotpathEvent::ParseError(ParseErrorEvent {
            src: "ws".to_string(),
            recv_ns: 1_791_288_288_264_690_000,
            snippet: "bad frame".to_string(),
        }),
    ];
    for event in events {
        let encoded = serde_json::to_string(&event).unwrap();
        let decoded: HotpathEvent =
            serde_json::from_str(&encoded).expect("tagged hotpath event with arbitrary precision");
        assert_eq!(decoded, event);
    }

    // Exercise the private DecisionLine deserializer through the exact public replay entry point
    // compiled in this rh_engine integration-test build.
    let dir = tempdir().unwrap();
    let corpus_path = dir.path().join("corpus.jsonl.gz");
    let log = NodeFullLog {
        recv_wall_bits: None,
        recv_ns: 1_000,
        parsed_ns: 1_100,
        block: 100,
        tx_hash: [0x11; 32],
        tx_index: 0,
        log_index: 7,
        address: [0x22; 20],
        topic0: [0x33; 32],
        removed: false,
        data_len: 0,
        topics: vec![[0x33; 32]],
        data: vec![],
        block_hash: None,
    };
    let mut writer =
        CorpusWriter::from_path_with_startup(&corpus_path, None, Some(100), Some(10)).unwrap();
    writer.write_log(&log).unwrap();
    writer.finish().unwrap();

    let watchlist = dir.path().join("watchlist.json");
    std::fs::write(
        &watchlist,
        r#"{"_meta":{"total_pools":0,"total_pairs":0},"v3_onchain_fee_venues":[],"pools":{},"pair_index":[]}"#,
    )
    .unwrap();
    let decisions = dir.path().join("decisions.jsonl");
    let line = serde_json::json!({
        "block": 100,
        "logIndex": 7,
        "recv_ns": 1000,
        "applied": false,
        "signals": [],
        "applied_jobs": jobs,
    });
    let parsed: rh_replay::replay::DecisionLine =
        serde_json::from_value(line.clone()).expect("full DecisionLine deserialize");
    let encoded = serde_json::to_string(&parsed).expect("full DecisionLine serialize");
    let decoded: rh_replay::replay::DecisionLine =
        serde_json::from_str(&encoded).expect("full DecisionLine re-deserialize");
    assert_eq!(
        decoded, parsed,
        "full DecisionLine with applied_jobs must round-trip"
    );
    std::fs::write(&decisions, format!("{line}\n")).unwrap();
    let config = Config {
        corpus: corpus_path,
        decisions: Some(decisions),
        watchlist,
        out: dir.path().join("out"),
        ..Default::default()
    };
    let result = rh_replay::replay::run_check_decisions(&config);
    assert!(
        !result
            .as_ref()
            .err()
            .is_some_and(|error| error.starts_with("Failed to parse decision line")),
        "full DecisionLine failed serde parsing in engine build: {result:?}"
    );
}
