//! Drives the real `handle_node_log` (the function `rh-engine shadow` uses) over the tiny
//! checked-in replay fixture: decisions.jsonl stays well-formed, per-log accounting is
//! consistent, and the metrics JSON carries every B2 section.
use rh_engine::corpus_writer::CorpusWriter;
use rh_engine::shadow_instr::{handle_node_log, recount_decisions, LatHists, ShadowInstr};
use rh_engine::timing::SanityParams;
use rh_hotpath::event::NodeFullLog;
use rh_replay::clock::ClockMode;
use rh_replay::config::Config;
use rh_replay::loader::{load_watchlist, open_reader, CorpusReader};
use rh_replay::pipeline::Pipeline;
use rh_replay::types::{PairPersistenceTable, TaxCache};
use std::fs::File;
use std::path::PathBuf;

#[test]
fn handle_node_log_smoke_on_fixture() {
    let fx = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../rh_replay/tests/fixtures");
    let wl = load_watchlist(&fx.join("test_watchlist.json")).unwrap();
    let tmp = tempfile::tempdir().unwrap();
    let cfg = Config {
        watchlist: fx.join("test_watchlist.json"),
        out: tmp.path().to_path_buf(),
        clock: ClockMode::Live,
        ..Default::default()
    };
    let mut pl = Pipeline::new(&cfg, &wl, None, TaxCache::default(), PairPersistenceTable::default(), None);

    let dec_path = tmp.path().join("decisions.jsonl");
    let mut dec_w = std::io::BufWriter::new(File::create(&dec_path).unwrap());
    let mut corpus = CorpusWriter::new_with_writer(Vec::<u8>::new(), None).unwrap();
    let mut instr = ShadowInstr::new(
        Vec::<u8>::new(),
        false,
        0,
        SanityParams { max_gross_over_notional: 0.05, min_swaps_per_pool: 5 },
    );
    let mut lat = LatHists::new();

    let mut reader = CorpusReader::new(open_reader(&fx.join("test_corpus.jsonl")).unwrap());
    let mut n = 0u64;
    while let Ok(Some(raw)) = reader.next_log() {
        let d = raw.decode().unwrap();
        let t = rh_hotpath::clock::mono_ns();
        let log = NodeFullLog {
            recv_wall_bits: None,
            recv_ns: t,
            parsed_ns: t + 500,
            block: d.block,
            tx_hash: d.tx_hash,
            tx_index: d.tx_index,
            log_index: d.log_index,
            address: d.address,
            topic0: d.topics.first().copied().unwrap_or([0u8; 32]),
            removed: d.removed,
            data_len: d.data.len(),
            topics: d.topics.to_vec(),
            data: d.data.clone(),
            block_hash: None,
        };
        handle_node_log(&mut pl, &mut corpus, &mut dec_w, &mut instr, &mut lat, &log, t + 1000).unwrap();
        n += 1;
    }
    use std::io::Write;
    dec_w.flush().unwrap();
    assert_eq!(n, 4);
    let lines = std::fs::read_to_string(&dec_path).unwrap().lines().count();
    assert_eq!(lines as u64, n, "one decisions.jsonl line per decodable log");
    let rc = recount_decisions(&dec_path).unwrap();
    let j = instr.to_json(pl.scheduler_stats.local2_orders_emitted, Some(rc));
    for k in ["feed_timing", "gate_breakdown_us", "order_accounting", "sanity"] {
        assert!(j.get(k).is_some(), "missing {k}");
    }
    let acct = &j["order_accounting"];
    assert_eq!(acct["identity_outcome_eq_payload_plus_nopayload"], true);
    assert_eq!(acct["decisions_jsonl_recount"]["matches_in_memory_outcome_order"], true);
    assert_eq!(acct["local2_orders_emitted"], 0);
    assert_eq!(j["feed_timing"]["status"], "NO_FEED_URL");
}
