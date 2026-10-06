use rh_engine::recording_rpc::SharedTapeRecorder;
use rh_replay::rpc::{RpcClient, TapeRpc};
use serde_json::json;

#[test]
fn rotated_tape_reads_back_in_order() {
    let dir = tempfile::tempdir().unwrap();
    let rec = SharedTapeRecorder::rotating_bytes(dir.path(), "tape", 2000).unwrap();
    let n = 200usize;
    for i in 0..n {
        // same (method, params) key repeated with different results: order must be preserved
        let key = i % 3;
        let res: Result<(Option<String>, Option<String>), rh_replay::rpc::RpcError> =
            Ok((Some(format!("0x{i:04x}")), None));
        rec.record("eth_call", &[json!({"k": key})], &res);
    }
    let (count, parts) = rec.finish_with_parts().unwrap();
    assert_eq!(count as usize, n);
    assert!(parts.len() > 1, "expected rotation, got {} part(s)", parts.len());
    assert!(parts[0].to_string_lossy().ends_with("tape.0.jsonl.gz"));

    let mut tape = TapeRpc::from_file(&parts[0]).unwrap();
    assert_eq!(tape.total_loaded, n);
    for i in 0..n {
        let key = i % 3;
        let (res, _) = tape.call_raw("eth_call", &[json!({"k": key})]).unwrap();
        assert_eq!(res.unwrap(), format!("0x{i:04x}"), "record {i} out of order");
    }
    assert_eq!(tape.miss_count, 0);
}

#[test]
fn single_file_tape_unchanged() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("tape.jsonl.gz");
    let rec = SharedTapeRecorder::from_path(&path).unwrap();
    let res: Result<(Option<String>, Option<String>), rh_replay::rpc::RpcError> =
        Ok((Some("0x1".into()), None));
    rec.record("eth_call", &[json!(1)], &res);
    let (count, parts) = rec.finish_with_parts().unwrap();
    assert_eq!((count, parts.len()), (1, 1));
    assert_eq!(TapeRpc::from_file(&path).unwrap().total_loaded, 1);
}
