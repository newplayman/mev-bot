use rh_hotpath::event::{encode_hex_prefixed, TOPIC_V2_SYNC, TOPIC_V3_SWAP, TOPIC_V4_SWAP};
use rh_hotpath::feed::{parse_feed_frame, FeedParseResult};
use rh_hotpath::node::{parse_node_frame, NodeParsedFrame};
use std::fs;
use std::path::PathBuf;

#[test]
fn test_fixture_seqfeed_extraction() {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let fixture_path = manifest_dir.join("tests/fixtures/feed_frames.jsonl");
    let content = fs::read_to_string(&fixture_path).expect("fixture file exists");
    let lines: Vec<&str> = content.lines().filter(|l| !l.trim().is_empty()).collect();

    assert_eq!(lines.len(), 3, "expected 3 fixture lines");

    let expected_seqs = [72896474, 72896475, 72896476];
    for (i, line) in lines.iter().enumerate() {
        let res = parse_feed_frame(line, 1000 + i as u64, 2000 + i as u64).expect("must parse");
        match res {
            FeedParseResult::Messages(msgs) => {
                assert!(!msgs.is_empty());
                assert_eq!(msgs[0].seq, expected_seqs[i]);
                assert_eq!(msgs[0].n_msgs_in_frame, 1);
            }
            FeedParseResult::Other => panic!("expected Messages for line {}", i),
        }
    }
}

#[test]
fn test_fixture_node_log_v2_sync() {
    let raw = r#"{
        "jsonrpc": "2.0",
        "method": "eth_subscription",
        "params": {
            "subscription": "0x4a8b1234567890ab",
            "result": {
                "address": "0xb4e16d0168e52d35cacd2c6185b44281ec28c9dc",
                "blockHash": "0x4386927f04130ab45241c3774dc8a0c7c64a0ff40eaa1a56470d03ea1f23a41b",
                "blockNumber": "0x18e8001",
                "data": "0x0000000000000000000000000000000000000000000000000de0b6b3a7640000000000000000000000000000000000000000000000000000016345785d8a0000",
                "logIndex": "0x12",
                "removed": false,
                "topics": [
                    "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
                ],
                "transactionHash": "0x5c504ed432cb51138b309dd5acb1fe5476a56cb2f2ff1149f79881fb1126e75a",
                "transactionIndex": "0x3"
            }
        }
    }"#;

    let res = parse_node_frame(raw, 100, 200).expect("must parse V2 Sync");
    match res {
        NodeParsedFrame::Log(log) => {
            assert_eq!(log.block, 0x18e8001);
            assert_eq!(log.tx_index, 3);
            assert_eq!(log.log_index, 0x12);
            assert_eq!(log.data_len, 64);
            assert!(!log.removed);
            assert_eq!(
                encode_hex_prefixed(&log.address),
                "0xb4e16d0168e52d35cacd2c6185b44281ec28c9dc"
            );
            assert_eq!(encode_hex_prefixed(&log.topic0), TOPIC_V2_SYNC);
            assert_eq!(
                encode_hex_prefixed(&log.tx_hash),
                "0x5c504ed432cb51138b309dd5acb1fe5476a56cb2f2ff1149f79881fb1126e75a"
            );
        }
        _ => panic!("expected NodeParsedFrame::Log"),
    }
}

#[test]
fn test_fixture_node_log_v3_swap() {
    let raw = r#"{
        "jsonrpc": "2.0",
        "method": "eth_subscription",
        "params": {
            "subscription": "0x4a8b1234567890ab",
            "result": {
                "address": "0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640",
                "blockHash": "0x4386927f04130ab45241c3774dc8a0c7c64a0ff40eaa1a56470d03ea1f23a41b",
                "blockNumber": "0x18e8002",
                "data": "0xfffffffffffffffffffffffffffffffffffffffffffffffffffaa358261691070000000000000000000000000000000000000000000003e1c5e418d634beea600000000000000000000000000000000000000d9cd8dc98ff622f554bac7284210000000000000000000000000000000000000000000006331c062631f58bec370000000000000000000000000000000000000000000000000000000000027d3b",
                "logIndex": "0x1a",
                "removed": false,
                "topics": [
                    "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
                    "0x00000000000000000000000068b3465833fb72a70ecdf485e0e4c7bd8665fc45",
                    "0x00000000000000000000000068b3465833fb72a70ecdf485e0e4c7bd8665fc45"
                ],
                "transactionHash": "0x7d6a545c929a59b9fd05a140f80bc2555bbd690a7da114d682dd40082987114b",
                "transactionIndex": "0x7"
            }
        }
    }"#;

    let res = parse_node_frame(raw, 100, 200).expect("must parse V3 Swap");
    match res {
        NodeParsedFrame::Log(log) => {
            assert_eq!(log.block, 0x18e8002);
            assert_eq!(log.tx_index, 7);
            assert_eq!(log.log_index, 0x1a);
            assert_eq!(log.data_len, 160);
            assert!(!log.removed);
            assert_eq!(
                encode_hex_prefixed(&log.address),
                "0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640"
            );
            assert_eq!(encode_hex_prefixed(&log.topic0), TOPIC_V3_SWAP);
            assert_eq!(
                encode_hex_prefixed(&log.tx_hash),
                "0x7d6a545c929a59b9fd05a140f80bc2555bbd690a7da114d682dd40082987114b"
            );
        }
        _ => panic!("expected NodeParsedFrame::Log"),
    }
}

#[test]
fn test_fixture_node_log_v4_swap_removed() {
    let raw = r#"{
        "jsonrpc": "2.0",
        "method": "eth_subscription",
        "params": {
            "subscription": "0x4a8b1234567890ab",
            "result": {
                "address": "0x8366a39cc670b4001a1121b8f6a443a643e40951",
                "blockHash": "0xf0897f3a2e1ab0f5d6b7c653ffaab6d3a22560b250a472c16a6df80341127bd9",
                "blockNumber": "0x42ac65a",
                "data": "0x00000000000000000000000000000000000000000000000000055ca7d9e96ef9ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffc09e1e000000000000000000000000000000000000000000036fedb0c9a93ae20cb9590000000000000000000000000000000000000000000000000009044a49586c37fffffffffffffffffffffffffffffffffffffffffffffffffffffffffffcfdfc0000000000000000000000000000000000000000000000000000000000000235",
                "logIndex": "0x4",
                "removed": true,
                "topics": [
                    "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f",
                    "0x6ba18d461bfe3df70a80b50a4700e330e49efdaf597901b931f210554a5035d2",
                    "0x0000000000000000000000006aa80dbbed9ae5ab45fbf61f9644fada3b29326e"
                ],
                "transactionHash": "0x10493b53edc2627e46e759a9f1350f5ca72337362e5d7d11de901bc009a58541",
                "transactionIndex": "0x1"
            }
        }
    }"#;

    let res = parse_node_frame(raw, 100, 200).expect("must parse V4 Swap with removed:true");
    match res {
        NodeParsedFrame::Log(log) => {
            assert_eq!(log.block, 0x42ac65a);
            assert_eq!(log.tx_index, 1);
            assert_eq!(log.log_index, 4);
            assert_eq!(log.data_len, 192);
            assert!(log.removed, "must extract removed == true");
            assert_eq!(
                encode_hex_prefixed(&log.address),
                "0x8366a39cc670b4001a1121b8f6a443a643e40951"
            );
            assert_eq!(encode_hex_prefixed(&log.topic0), TOPIC_V4_SWAP);
            assert_eq!(
                encode_hex_prefixed(&log.tx_hash),
                "0x10493b53edc2627e46e759a9f1350f5ca72337362e5d7d11de901bc009a58541"
            );
        }
        _ => panic!("expected NodeParsedFrame::Log"),
    }
}

#[test]
fn test_malformed_frames_no_panic() {
    let malformed_samples = [
        "",
        "not json at all",
        r#"{"jsonrpc":"2.0"}"#,
        r#"{"method":"eth_subscription","params":{"result":{"blockNumber":"invalid_hex"}}}"#,
        r#"{"method":"eth_subscription","params":{"result":{"topics":[]}}}"#,
        r#"{"version":1,"messages":[{"sequenceNumber":"not_int"}]}"#,
        r#"{"messages":[{"sequenceNumber":123,"message":"truncated...}"#,
    ];

    for s in &malformed_samples {
        let node_res = parse_node_frame(s, 10, 20);
        let _ = node_res; // should be Err or Ignored, never panic

        let feed_res = parse_feed_frame(s, 10, 20);
        let _ = feed_res; // should be Err or Other, never panic
    }
}
