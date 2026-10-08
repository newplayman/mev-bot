//! Offline acceptance harness: use production pool-id decoding for recorded logs.
use rh_replay::{pipeline::Pipeline, types::RawLog};
use std::{collections::{BTreeMap, BTreeSet}, fs::File, io::{BufRead, BufReader, Write}};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<String> = std::env::args().collect();
    if args.len() != 3 { return Err("usage: t023c_export_touched corpus.jsonl.gz out.jsonl".into()); }
    let input = BufReader::new(flate2::read::GzDecoder::new(File::open(&args[1])?));
    let mut blocks: BTreeMap<u64, (String, BTreeSet<String>)> = BTreeMap::new();
    for line in input.lines() {
        let value: serde_json::Value = serde_json::from_str(&line?)?;
        if value.get("_corpus_meta").is_some() { continue; }
        let raw: RawLog = serde_json::from_value(value.clone())?;
        let decoded = raw.decode()?;
        if decoded.removed { return Err("removed row: canonical subset needs explicit reorg oracle".into()); }
        let hash = value.get("blockHash").and_then(|v| v.as_str()).ok_or("missing blockHash")?;
        let entry = blocks.entry(decoded.block).or_insert_with(|| (hash.to_string(), BTreeSet::new()));
        if entry.0 != hash { return Err("conflicting block hash".into()); }
        entry.1.insert(Pipeline::log_pool_id(&decoded).to_hex());
    }
    let mut out = std::io::BufWriter::new(File::create(&args[2])?);
    for (block, (block_hash, log_touched)) in blocks {
        writeln!(out, "{}", serde_json::json!({"block":block,"block_hash":block_hash,"log_touched":log_touched,"scope":"recorded_corpus_subset"}))?;
    }
    out.flush()?;
    Ok(())
}
