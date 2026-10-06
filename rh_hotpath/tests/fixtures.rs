use rh_hotpath::event::{encode_hex_prefixed, TOPIC_V2_SYNC, TOPIC_V3_SWAP, TOPIC_V4_SWAP};
use rh_hotpath::feed::{parse_feed_frame, FeedParseResult};
use rh_hotpath::node::{parse_node_frame, parse_node_frame_full, NodeParsedFrame};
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
    let expected_json_path = manifest_dir.join("tests/fixtures/expected_feed_tx_hashes.json");
    let expected_raw = fs::read_to_string(&expected_json_path).expect("expected json exists");
    let expected_data: serde_json::Value = serde_json::from_str(&expected_raw).expect("valid expected json");

    for (i, line) in lines.iter().enumerate() {
        let res = parse_feed_frame(line, 1000 + i as u64, 2000 + i as u64).expect("must parse");
        match res {
            FeedParseResult::Messages(decoded) => {
                assert!(!decoded.msg_events.is_empty());
                assert_eq!(decoded.msg_events[0].seq, expected_seqs[i]);
                assert_eq!(decoded.msg_events[0].n_msgs_in_frame, 1);
                assert_eq!(decoded.decode_errors, 0, "no decode errors expected on real fixture");

                let exp_txs = expected_data[i]["messages"][0]["tx_hashes"]
                    .as_array()
                    .expect("tx_hashes array");
                assert_eq!(
                    decoded.tx_events.len(),
                    exp_txs.len(),
                    "tx count mismatch on line {}",
                    i
                );

                for (tx_idx, tx) in decoded.tx_events.iter().enumerate() {
                    assert_eq!(tx.seq, expected_seqs[i]);
                    assert_eq!(tx.idx_in_block, tx_idx);
                    assert_eq!(tx.recv_ns, 1000 + i as u64);
                    let exp_hash = exp_txs[tx_idx].as_str().unwrap();
                    let act_hash = encode_hex_prefixed(&tx.tx_hash);
                    assert_eq!(act_hash, exp_hash, "tx_hash mismatch at line {} tx {}", i, tx_idx);

                    // Verify parsed fields are sane
                    if let Some(sel) = tx.selector {
                        assert_eq!(sel.len(), 4);
                    }
                    if let Some(to) = tx.to {
                        assert_eq!(to.len(), 20);
                    }
                }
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

#[test]
fn test_decompression_microbenchmark_real_captured_feed_frame() {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let fixture_path = manifest_dir.join("tests/fixtures/feed_frames.jsonl");
    let content = fs::read_to_string(&fixture_path).expect("fixture file exists");
    let line1 = content.lines().next().expect("has first line");

    // 1. Compress using flate2 raw DEFLATE with sync flush (RFC 7692 format)
    use flate2::{Compress, Compression, FlushCompress};
    let mut compressor = Compress::new_with_window_bits(Compression::default(), false, 15);
    let mut compressed = Vec::new();
    let uncompressed_bytes = line1.as_bytes();
    let mut input = uncompressed_bytes;
    while !input.is_empty() {
        compressed.reserve(4096);
        let before = (compressor.total_in(), compressor.total_out());
        compressor.compress_vec(input, &mut compressed, FlushCompress::None).unwrap();
        let consumed = (compressor.total_in() - before.0) as usize;
        if consumed == 0 && compressor.total_out() == before.1 {
            break;
        }
        input = &input[consumed..];
    }
    loop {
        compressed.reserve(4096);
        let before = compressor.total_out();
        compressor.compress_vec(&[], &mut compressed, FlushCompress::Sync).unwrap();
        if compressor.total_out() == before {
            break;
        }
    }
    assert!(compressed.ends_with(&[0x00, 0x00, 0xff, 0xff]));
    compressed.truncate(compressed.len() - 4); // Strip RFC 7692 trailer

    let comp_len = compressed.len();
    let uncomp_len = uncompressed_bytes.len();
    let ratio = comp_len as f64 / uncomp_len as f64;

    // 2. Setup ws-pmd Decoder
    let mut request = http::HeaderMap::new();
    let offer = ws_pmd::ClientOffer::install(ws_pmd::ClientConfig::new(), &mut request).unwrap();
    let mut resp_headers = http::HeaderMap::new();
    resp_headers.append(
        http::header::SEC_WEBSOCKET_EXTENSIONS,
        http::HeaderValue::from_static("permessage-deflate"),
    );
    let agreed = offer
        .seal(&request)
        .unwrap()
        .finish(&resp_headers, ws_pmd::PmdComposition::Compatible)
        .unwrap()
        .unwrap();

    let (_enc, mut decoder) = agreed.into_codecs(ws_pmd::EncoderConfig::new());

    // Warmup
    for _ in 0..100 {
        let decomp = decoder
            .decompress(&compressed, true, ws_pmd::DecompressedLimit::bytes(1 << 20))
            .unwrap();
        assert_eq!(decomp.len(), uncomp_len);
    }

    // Benchmark 2000 iterations
    let iterations = 2000usize;
    let mut latencies_ns = Vec::with_capacity(iterations);
    for _ in 0..iterations {
        let t0 = std::time::Instant::now();
        let decomp = decoder
            .decompress(&compressed, true, ws_pmd::DecompressedLimit::bytes(1 << 20))
            .unwrap();
        let elapsed_ns = t0.elapsed().as_nanos() as u64;
        latencies_ns.push(elapsed_ns);
        assert_eq!(decomp.len(), uncomp_len);
    }

    latencies_ns.sort_unstable();
    let min_ns = latencies_ns[0];
    let p50_ns = latencies_ns[iterations / 2];
    let p90_ns = latencies_ns[(iterations as f64 * 0.90) as usize];
    let p99_ns = latencies_ns[(iterations as f64 * 0.99) as usize];
    let max_ns = latencies_ns[iterations - 1];
    let mean_ns = latencies_ns.iter().sum::<u64>() as f64 / iterations as f64;

    println!(
        "\n=== FEED FRAME DECOMPRESSION MICROBENCHMARK ===\n\
         Uncompressed: {} bytes\n\
         Compressed:   {} bytes (ratio: {:.3})\n\
         Iterations:   {}\n\
         Min:          {} ns ({:.2} us)\n\
         p50:          {} ns ({:.2} us)\n\
         p90:          {} ns ({:.2} us)\n\
         p99:          {} ns ({:.2} us)\n\
         Max:          {} ns ({:.2} us)\n\
         Mean:         {:.1} ns ({:.2} us)\n\
         ================================================",
        uncomp_len, comp_len, ratio, iterations,
        min_ns, min_ns as f64 / 1000.0,
        p50_ns, p50_ns as f64 / 1000.0,
        p90_ns, p90_ns as f64 / 1000.0,
        p99_ns, p99_ns as f64 / 1000.0,
        max_ns, max_ns as f64 / 1000.0,
        mean_ns, mean_ns / 1000.0
    );

    assert!(p50_ns > 0, "p50 must be > 0");
    assert!(
        p50_ns < 1_000_000,
        "p50 decompression should be well under 1ms (got {} ns)",
        p50_ns
    );
}

#[test]
fn test_feed_decode_microbenchmark_real_captured_feed_frame() {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let fixture_path = manifest_dir.join("tests/fixtures/feed_frames.jsonl");
    let content = fs::read_to_string(&fixture_path).expect("fixture file exists");
    let line1 = content.lines().next().expect("has first line");

    // Warmup
    for _ in 0..100 {
        let res = parse_feed_frame(line1, 1000, 2000).unwrap();
        match res {
            FeedParseResult::Messages(decoded) => {
                assert_eq!(decoded.tx_events.len(), 5);
            }
            _ => panic!("expected Messages"),
        }
    }

    // Benchmark 2000 iterations
    let iterations = 2000usize;
    let mut latencies_ns = Vec::with_capacity(iterations);
    for _ in 0..iterations {
        let t0 = std::time::Instant::now();
        let res = parse_feed_frame(line1, 1000, 2000).unwrap();
        let elapsed_ns = t0.elapsed().as_nanos() as u64;
        latencies_ns.push(elapsed_ns);
        match res {
            FeedParseResult::Messages(decoded) => {
                assert_eq!(decoded.tx_events.len(), 5);
            }
            _ => panic!("expected Messages"),
        }
    }

    latencies_ns.sort_unstable();
    let min_ns = latencies_ns[0];
    let p50_ns = latencies_ns[iterations / 2];
    let p90_ns = latencies_ns[(iterations as f64 * 0.90) as usize];
    let p99_ns = latencies_ns[(iterations as f64 * 0.99) as usize];
    let max_ns = latencies_ns[iterations - 1];
    let mean_ns = latencies_ns.iter().sum::<u64>() as f64 / iterations as f64;

    println!(
        "\n=== FEED FRAME DECODE (JSON+BASE64+NITRO+RLP) MICROBENCHMARK ===\n\
         Frame bytes:  {}\n\
         Txs decoded:  5\n\
         Iterations:   {}\n\
         Min:          {} ns ({:.2} us)\n\
         p50:          {} ns ({:.2} us)\n\
         p90:          {} ns ({:.2} us)\n\
         p99:          {} ns ({:.2} us)\n\
         Max:          {} ns ({:.2} us)\n\
         Mean:         {:.1} ns ({:.2} us)\n\
         ==================================================================",
        line1.len(), iterations,
        min_ns, min_ns as f64 / 1000.0,
        p50_ns, p50_ns as f64 / 1000.0,
        p90_ns, p90_ns as f64 / 1000.0,
        p99_ns, p99_ns as f64 / 1000.0,
        max_ns, max_ns as f64 / 1000.0,
        mean_ns, mean_ns / 1000.0
    );

    assert!(p50_ns > 0, "p50 must be > 0");
    assert!(
        p50_ns < 5_000_000,
        "p50 feed decode in debug mode should be reasonably bounded under 5ms (got {} ns)",
        p50_ns
    );
}

#[test]
fn test_fixture_node_full_logs_v2_v3_v4() {
    let raw_v2 = r#"{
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

    // Both normal and full parsers must succeed and agree on common fields
    let res_norm = parse_node_frame(raw_v2, 100, 200).expect("normal parse ok");
    let res_full = parse_node_frame_full(raw_v2, 100, 200).expect("full parse ok");
    if let (NodeParsedFrame::Log(l), NodeParsedFrame::FullLog(f)) = (res_norm, res_full) {
        assert_eq!(l.block, f.block);
        assert_eq!(l.tx_index, f.tx_index);
        assert_eq!(l.log_index, f.log_index);
        assert_eq!(l.address, f.address);
        assert_eq!(l.topic0, f.topic0);
        assert_eq!(l.tx_hash, f.tx_hash);
        assert_eq!(l.removed, f.removed);
        assert_eq!(l.data_len, f.data_len);
        assert_eq!(f.topics.len(), 1);
        assert_eq!(f.topics[0], f.topic0);
        assert_eq!(f.data.len(), 64);
        assert!(f.block_hash.is_some());
        assert_eq!(
            encode_hex_prefixed(&f.block_hash.unwrap()),
            "0x4386927f04130ab45241c3774dc8a0c7c64a0ff40eaa1a56470d03ea1f23a41b"
        );
    } else {
        panic!("unexpected variants");
    }

    let raw_v3 = r#"{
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
    let res_v3_norm = parse_node_frame(raw_v3, 100, 200).expect("normal parse ok");
    let res_v3_full = parse_node_frame_full(raw_v3, 100, 200).expect("full parse ok");
    if let (NodeParsedFrame::Log(l), NodeParsedFrame::FullLog(f)) = (res_v3_norm, res_v3_full) {
        assert_eq!(l.block, f.block);
        assert_eq!(l.data_len, f.data_len);
        assert_eq!(f.topics.len(), 3);
        assert_eq!(f.data.len(), 160);
    } else {
        panic!("unexpected variants");
    }
}


