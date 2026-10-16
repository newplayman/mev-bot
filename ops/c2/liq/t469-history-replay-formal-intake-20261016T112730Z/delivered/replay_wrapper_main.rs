use std::fs::OpenOptions;
use std::io::Write;
use std::path::Path;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use anyhow::{anyhow, Context, Result};
use reqwest::blocking::Client;
use ruint::aliases::U256;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};

use rh_core::types::PoolId;
use rh_discovery::{quote_multi_leg_with_mode, DirectedEdge, PoolGraph, VenueKind};
use rh_preexec::g2_calldata::{self, LegSpec};
use rh_preexec::g2_universe::{self as uv, Addr, ReadCfg, StateSource, UniState, Universe};
use rh_core::v2_math::V2FeeTable;

const RPC_URL: &str = "http://127.0.0.1:8547";
const MAX_RESPONSE_BYTES: usize = 16 * 1024 * 1024; // 16 MiB
const MAX_TOTAL_BYTES: usize = 128 * 1024 * 1024;    // 128 MiB
const MAX_LOGICAL_RPC: usize = 2000;
const RATE_LIMIT_SLEEP_MS: u64 = 350; // <= 2.85 rps < 3 rps

const LEG_MIN_OUT_HAIRCUT_BPS: u64 = 10;
const MIN_SQRT_RATIO_U64: u64 = 4295128740;
const MAX_SQRT_RATIO_STR: &str = "1461446703485210103287273052203988822378723970341";

struct AuditedRpc {
    client: Client,
    seq: AtomicUsize,
    cum_bytes: AtomicUsize,
    raw_dir: String,
    accounting_path: String,
}

impl AuditedRpc {
    fn new(raw_dir: &str, accounting_path: &str) -> Self {
        Self {
            client: Client::builder().timeout(Duration::from_secs(10)).build().unwrap(),
            seq: AtomicUsize::new(1),
            cum_bytes: AtomicUsize::new(0),
            raw_dir: raw_dir.to_string(),
            accounting_path: accounting_path.to_string(),
        }
    }

    fn call(&self, method: &str, params: Value, target_block: &str) -> Result<Value> {
        let seq = self.seq.fetch_add(1, Ordering::SeqCst);
        if seq > MAX_LOGICAL_RPC {
            return Err(anyhow!("RPC budget exceeded: seq {} > {}", seq, MAX_LOGICAL_RPC));
        }

        std::thread::sleep(Duration::from_millis(RATE_LIMIT_SLEEP_MS));

        let req_body = json!({
            "jsonrpc": "2.0",
            "id": seq,
            "method": method,
            "params": params,
        });
        let req_bytes = serde_json::to_vec(&req_body)?;
        let req_sha = format!("{:x}", Sha256::digest(&req_bytes));

        let req_file = format!("{}/req_{:04}_{}.json", self.raw_dir, seq, method);
        std::fs::write(&req_file, &req_bytes)?;

        let t0 = Instant::now();
        let resp = self.client.post(RPC_URL)
            .header("Content-Type", "application/json")
            .body(req_bytes.clone())
            .send()
            .with_context(|| format!("HTTP POST failed for {}", method))?;

        let resp_bytes = resp.bytes()?.to_vec();
        let elapsed_ms = t0.elapsed().as_millis() as u64;

        if resp_bytes.len() > MAX_RESPONSE_BYTES {
            return Err(anyhow!("Response size {} exceeded max {}", resp_bytes.len(), MAX_RESPONSE_BYTES));
        }

        let total = self.cum_bytes.fetch_add(req_bytes.len() + resp_bytes.len(), Ordering::SeqCst) + req_bytes.len() + resp_bytes.len();
        if total > MAX_TOTAL_BYTES {
            return Err(anyhow!("Total bytes {} exceeded cap {}", total, MAX_TOTAL_BYTES));
        }

        let resp_sha = format!("{:x}", Sha256::digest(&resp_bytes));
        let resp_file = format!("{}/resp_{:04}_{}.json", self.raw_dir, seq, method);
        std::fs::write(&resp_file, &resp_bytes)?;

        let resp_val: Value = serde_json::from_slice(&resp_bytes)
            .with_context(|| format!("JSON parse failed for {}", resp_file))?;

        let record = json!({
            "seq": seq,
            "method": method,
            "id": seq,
            "target_block": target_block,
            "req_sha": req_sha,
            "resp_sha": resp_sha,
            "req_bytes": req_bytes.len(),
            "resp_bytes": resp_bytes.len(),
            "elapsed_ms": elapsed_ms,
            "cumulative_bytes": total,
            "cumulative_rpc": seq,
        });
        let mut f = OpenOptions::new().create(true).append(true).open(&self.accounting_path)?;
        writeln!(f, "{}", serde_json::to_string(&record)?)?;

        if let Some(err) = resp_val.get("error") {
            return Err(anyhow!("RPC error returned: {:?}", err));
        }

        Ok(resp_val.get("result").cloned().unwrap_or(Value::Null))
    }

    fn call_batch(&self, calls: &[(&str, Value)], target_block: &str) -> Result<Vec<Value>> {
        let seq = self.seq.fetch_add(1, Ordering::SeqCst);
        if seq > MAX_LOGICAL_RPC {
            return Err(anyhow!("RPC budget exceeded: seq {} > {}", seq, MAX_LOGICAL_RPC));
        }

        std::thread::sleep(Duration::from_millis(RATE_LIMIT_SLEEP_MS));

        let batch_req: Vec<Value> = calls.iter().enumerate().map(|(i, (method, params))| {
            json!({
                "jsonrpc": "2.0",
                "id": i + 1,
                "method": method,
                "params": params,
            })
        }).collect();

        let req_bytes = serde_json::to_vec(&batch_req)?;
        let req_sha = format!("{:x}", Sha256::digest(&req_bytes));
        let req_file = format!("{}/req_{:04}_batch_{}.json", self.raw_dir, seq, calls[0].0);
        std::fs::write(&req_file, &req_bytes)?;

        let t0 = Instant::now();
        let resp = self.client.post(RPC_URL)
            .header("Content-Type", "application/json")
            .body(req_bytes.clone())
            .send()
            .with_context(|| "HTTP POST batch failed")?;

        let resp_bytes = resp.bytes()?.to_vec();
        let elapsed_ms = t0.elapsed().as_millis() as u64;

        if resp_bytes.len() > MAX_RESPONSE_BYTES {
            return Err(anyhow!("Response size {} exceeded max {}", resp_bytes.len(), MAX_RESPONSE_BYTES));
        }

        let total = self.cum_bytes.fetch_add(req_bytes.len() + resp_bytes.len(), Ordering::SeqCst) + req_bytes.len() + resp_bytes.len();
        if total > MAX_TOTAL_BYTES {
            return Err(anyhow!("Total bytes {} exceeded cap {}", total, MAX_TOTAL_BYTES));
        }

        let resp_sha = format!("{:x}", Sha256::digest(&resp_bytes));
        let resp_file = format!("{}/resp_{:04}_batch_{}.json", self.raw_dir, seq, calls[0].0);
        std::fs::write(&resp_file, &resp_bytes)?;

        let record = json!({
            "seq": seq,
            "method": format!("batch:{}", calls[0].0),
            "batch_items": calls.len(),
            "id": seq,
            "target_block": target_block,
            "req_sha": req_sha,
            "resp_sha": resp_sha,
            "req_bytes": req_bytes.len(),
            "resp_bytes": resp_bytes.len(),
            "elapsed_ms": elapsed_ms,
            "cumulative_bytes": total,
            "cumulative_rpc": seq,
        });
        let mut f = OpenOptions::new().create(true).append(true).open(&self.accounting_path)?;
        writeln!(f, "{}", serde_json::to_string(&record)?)?;

        let resp_vals: Vec<Value> = serde_json::from_slice(&resp_bytes)
            .with_context(|| format!("JSON parse failed for batch {}", resp_file))?;

        let mut out = vec![Value::Null; calls.len()];
        for item in resp_vals {
            let id = item.get("id").and_then(Value::as_u64).ok_or_else(|| anyhow!("batch response item missing id"))? as usize;
            if id >= 1 && id <= calls.len() {
                if let Some(err) = item.get("error") {
                    return Err(anyhow!("Batch item {} returned error: {:?}", id, err));
                }
                out[id - 1] = item.get("result").cloned().unwrap_or(Value::Null);
            }
        }

        Ok(out)
    }
}

struct RpcStateSource<'a> {
    rpc: &'a AuditedRpc,
    block_hash: String,
}

impl<'a> RpcStateSource<'a> {
    fn new(rpc: &'a AuditedRpc, block_hash: &str) -> Self {
        Self { rpc, block_hash: block_hash.to_string() }
    }
}

impl<'a> StateSource for RpcStateSource<'a> {
    fn read(&mut self, keys: &[(Addr, U256)]) -> std::result::Result<Vec<U256>, String> {
        if keys.is_empty() {
            return Ok(Vec::new());
        }
        let sel = json!({ "blockHash": self.block_hash, "requireCanonical": true });
        let calls: Vec<(&str, Value)> = keys.iter().map(|(a, k)| {
            ("eth_getStorageAt", json!([
                format!("0x{}", hex::encode(a)),
                format!("0x{:064x}", k),
                sel.clone()
            ]))
        }).collect();

        let mut results = Vec::with_capacity(keys.len());
        for chunk in calls.chunks(256) {
            let res = self.rpc.call_batch(chunk, &self.block_hash).map_err(|e| e.to_string())?;
            for v in res {
                let st = v.as_str().ok_or("slot_not_string")?;
                let t = st.strip_prefix("0x").ok_or("slot_no_0x")?;
                if t.len() > 64 || !t.bytes().all(|c| c.is_ascii_hexdigit()) {
                    return Err("slot_bad_word".into());
                }
                results.push(if t.is_empty() { U256::ZERO } else { U256::from_str_radix(t, 16).map_err(|e| e.to_string())? });
            }
        }
        Ok(results)
    }
}

fn addr(s: &str) -> [u8; 20] {
    let raw = hex::decode(s.trim_start_matches("0x")).expect("valid hex address");
    let mut a = [0u8; 20];
    a.copy_from_slice(&raw);
    a
}

fn u256(s: &str) -> U256 {
    U256::from_str_radix(s.trim_start_matches("0x"), 10).expect("valid u256 string")
}

#[derive(Clone, Debug)]
struct LegConfig {
    venue: String,
    pool_addr: String,
    token_in: String,
    token_out: String,
    zero_for_one: bool,
    fee_pips: u32,
}

#[derive(Clone, Debug)]
struct CandidateTarget {
    name: &'static str,
    block_num: u64,
    block_hash: &'static str,
    parent_hash: &'static str,
    amount_in: &'static str,
    expected_amount_out: &'static str,
    expected_gross_profit: &'static str,
    min_profit: &'static str,
    max_block: u64,
    deadline: u64,
    expected_calldata_sha256: &'static str,
    expected_calldata_bytes: usize,
    legs: Vec<LegConfig>,
}

fn check_node_health(rpc: &AuditedRpc) -> Result<()> {
    println!("[1/4] Checking Node Health on 127.0.0.1:8547...");
    let cid_val = rpc.call("eth_chainId", json!([]), "health")?;
    let cid_str = cid_val.as_str().ok_or_else(|| anyhow!("chainId not str"))?;
    let cid = u64::from_str_radix(cid_str.trim_start_matches("0x"), 16)?;
    if cid != 4663 {
        return Err(anyhow!("Chain ID mismatch: got {} expected 4663", cid));
    }

    let sync_val = rpc.call("eth_syncing", json!([]), "health")?;
    if sync_val != Value::Bool(false) {
        return Err(anyhow!("Node is syncing: {:?}", sync_val));
    }

    let b_val = rpc.call("eth_getBlockByNumber", json!(["latest", false]), "health")?;
    let ts_str = b_val.get("timestamp").and_then(Value::as_str).ok_or_else(|| anyhow!("no timestamp"))?;
    let b_ts = u64::from_str_radix(ts_str.trim_start_matches("0x"), 16)?;
    let now_ts = SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs();
    let age = now_ts.saturating_sub(b_ts);
    println!("      Chain ID: {}, Syncing: false, Head Age: {}s (<= 30s OK)", cid, age);
    if age > 30 {
        return Err(anyhow!("Node head age {}s > 30s", age));
    }
    Ok(())
}

fn replay_target_state(
    target: &CandidateTarget,
    state_label: &str,
    target_block_hash: &str,
    uni: &Universe,
    ft: &V2FeeTable,
    graph: &PoolGraph,
    rpc: &AuditedRpc,
) -> Result<Value> {
    println!("   --- Replaying {} under State {} ({}) ---", target.name, state_label, target_block_hash);

    let min_sqrt = U256::from(MIN_SQRT_RATIO_U64);
    let max_sqrt = U256::from_str_radix(MAX_SQRT_RATIO_STR, 10).unwrap();
    let hc = |x: U256| x - x * U256::from(LEG_MIN_OUT_HAIRCUT_BPS) / U256::from(10_000u32);

    let idx_map = uni.index_of();
    let target_pool_indices: Vec<usize> = target.legs.iter().map(|l| {
        let p_id = PoolId::Address(addr(&l.pool_addr));
        idx_map.get(&p_id).copied().ok_or_else(|| anyhow!("pool {} not in universe", l.pool_addr))
    }).collect::<Result<Vec<_>>>()?;

    let mut us = UniState::new(uni.pools.len());
    let mut src = RpcStateSource::new(rpc, target_block_hash);
    let rcfg = ReadCfg::default();

    let (reads, stats) = uv::refresh(uni, &mut src, &target_pool_indices, &mut us.cache, &rcfg);
    println!("      State refresh: pools={}, rounds={}, items={}, ticks_total={}", stats.pools, stats.rounds, stats.items, stats.ticks_total);
    if !stats.failed.is_empty() {
        println!("      Refresh failures: {:?}", stats.failed);
    }
    us.apply(uni, &reads, &stats, target.block_num);

    let edges: Vec<DirectedEdge> = target.legs.iter().map(|l| {
        let p_id = PoolId::Address(addr(&l.pool_addr));
        let p = &uni.pools[*idx_map.get(&p_id).unwrap()];
        let venue_kind = match p.kind {
            uv::Kind::V2 => VenueKind::V2,
            uv::Kind::V3 => VenueKind::V3,
            uv::Kind::V4 => VenueKind::V4,
        };
        let tick_spacing = if p.kind == uv::Kind::V3 { Some(p.tick_spacing) } else { None };
        DirectedEdge::new(
            p_id,
            venue_kind,
            addr(&l.token_in),
            addr(&l.token_out),
            l.zero_for_one,
            l.fee_pips,
            tick_spacing,
            None,
        )
    }).collect();

    let amt_in = u256(target.amount_in);
    let mut outs: Vec<U256> = Vec::with_capacity(target.legs.len());
    let mut leg_details = Vec::new();

    let mut quote_ok = true;
    for i in 0..target.legs.len() - 1 {
        let q_res = quote_multi_leg_with_mode(&edges[..=i], amt_in, graph, &us.states, &us.windows, Some(ft), true);
        match q_res {
            Ok(out_val) => {
                outs.push(out_val);
                let min_out = hc(out_val);
                leg_details.push(json!({
                    "leg_index": i,
                    "pool": target.legs[i].pool_addr,
                    "venue": target.legs[i].venue,
                    "prefix_out_wei": out_val.to_string(),
                    "min_out_wei": min_out.to_string(),
                    "quote_status": "OK"
                }));
            }
            Err(e) => {
                println!("      Leg {} prefix quote failed: {}", i, e);
                quote_ok = false;
                leg_details.push(json!({
                    "leg_index": i,
                    "pool": target.legs[i].pool_addr,
                    "venue": target.legs[i].venue,
                    "error": e,
                    "quote_status": "FAILED"
                }));
                break;
            }
        }
    }

    if quote_ok {
        let final_q = quote_multi_leg_with_mode(&edges, amt_in, graph, &us.states, &us.windows, Some(ft), true);
        match final_q {
            Ok(final_out) => {
                outs.push(final_out);
                let last_idx = target.legs.len() - 1;
                let min_out = hc(final_out);
                leg_details.push(json!({
                    "leg_index": last_idx,
                    "pool": target.legs[last_idx].pool_addr,
                    "venue": target.legs[last_idx].venue,
                    "prefix_out_wei": final_out.to_string(),
                    "min_out_wei": min_out.to_string(),
                    "quote_status": "OK"
                }));
            }
            Err(e) => {
                println!("      Final leg quote failed: {}", e);
                quote_ok = false;
                leg_details.push(json!({
                    "leg_index": target.legs.len() - 1,
                    "pool": target.legs.last().unwrap().pool_addr,
                    "venue": target.legs.last().unwrap().venue,
                    "error": e,
                    "quote_status": "FAILED"
                }));
            }
        }
    }

    if !quote_ok || outs.len() != target.legs.len() {
        return Ok(json!({
            "target": target.name,
            "state_label": state_label,
            "block_hash": target_block_hash,
            "quote_success": false,
            "leg_details": leg_details,
            "bound_status": "UNBOUND_QUOTE_FAILED"
        }));
    }

    let mut specs = Vec::with_capacity(target.legs.len());
    for (l, out) in target.legs.iter().zip(&outs) {
        let p_id = PoolId::Address(addr(&l.pool_addr));
        let p = &uni.pools[*idx_map.get(&p_id).unwrap()];
        let (venue, pool, pool_key, sqrt_limit) = match p.kind {
            uv::Kind::V2 => (g2_calldata::VENUE_V2, p.addr, g2_calldata::v2_pool_key(p.fee_bps.unwrap()), U256::ZERO),
            uv::Kind::V3 => (g2_calldata::VENUE_V3, p.addr, vec![], if l.zero_for_one { min_sqrt } else { max_sqrt }),
            uv::Kind::V4 => panic!("V4 not used in candidate"),
        };
        specs.push(LegSpec {
            venue,
            pool,
            pool_key,
            token_in: addr(&l.token_in),
            token_out: addr(&l.token_out),
            zero_for_one: l.zero_for_one,
            sqrt_limit,
            min_out: hc(*out),
        });
    }

    let weth = addr("0x0bd7d308f8e1639fab988df18a8011f41eacad73");
    let min_profit = u256(target.min_profit);
    let cd = g2_calldata::encode_exec_arb_n(&specs, weth, amt_in, min_profit, target.deadline, target.max_block);
    let cd_sha = format!("{:x}", Sha256::digest(&cd));
    let cd_hex = format!("0x{}", hex::encode(&cd));
    let bytes_len = cd.len();

    let matched = (cd_sha == target.expected_calldata_sha256) && (bytes_len == target.expected_calldata_bytes);
    println!("      Result: sha256 = {} (expected {}) | bytes = {} (expected {}) | MATCH: {}",
        cd_sha, target.expected_calldata_sha256, bytes_len, target.expected_calldata_bytes, matched);

    Ok(json!({
        "target": target.name,
        "state_label": state_label,
        "block_hash": target_block_hash,
        "quote_success": true,
        "final_out_wei": outs.last().unwrap().to_string(),
        "gross_profit_wei": (outs.last().unwrap().saturating_sub(amt_in)).to_string(),
        "calldata_sha256": cd_sha,
        "calldata_bytes": bytes_len,
        "calldata_hex": cd_hex,
        "expected_sha256": target.expected_calldata_sha256,
        "expected_bytes": target.expected_calldata_bytes,
        "sha_exact_match": matched,
        "bound_status": if matched { "BOUND" } else { "SHA_MISMATCH" },
        "leg_details": leg_details
    }))
}

fn main() -> Result<()> {
    println!("=== G2 History Calldata Replay Wrapper (R2) ===");
    let root = "/data2/liq-history-calldata-replay-r2-20261016T104428Z";
    let raw_dir = format!("{}/raw", root);
    let out_dir = format!("{}/out", root);
    let accounting_path = format!("{}/accounting.jsonl", root);

    let rpc = AuditedRpc::new(&raw_dir, &accounting_path);

    // 1. Check Node Health
    check_node_health(&rpc)?;

    // 2. Load Universe & Layouts & Evidence & Fee Table
    println!("[2/4] Loading Universe, Evidence, Layouts and Fee Table...");
    let uni_path = Path::new(root).join("universe.json");
    let ev_path = Path::new(root).join("evidence.jsonl");
    let lay_path = Path::new(root).join("layouts.json");
    let mut uni = Universe::load_file_full(&uni_path, Some(&ev_path), Some(&lay_path))
        .map_err(|e| anyhow!("Universe load failed: {}", e))?;
    println!("      Universe loaded: declared={}, loaded={}", uni.declared, uni.pools.len());

    let ft_path = Path::new(root).join("v2_fee_table.toml");
    let base_ft = V2FeeTable::load_from_file(&ft_path).map_err(|e| anyhow!("Failed to load v2_fee_table: {}", e))?;
    let ft = uni.fee_table(base_ft);
    println!("      Fee table constructed: factories={}", ft.factories.len());

    let graph = uni.build_graph(1).map_err(|e| anyhow!("Graph build failed: {}", e))?;
    println!("      PoolGraph built: nodes={}", graph.pools.len());

    // 3. Define Targets
    let target1 = CandidateTarget {
        name: "89990566:nodestate",
        block_num: 89990566,
        block_hash: "0x99d764aa84bfbd8421022f8c0057c19f855aff45a04ee7ad046599a302140923",
        parent_hash: "0x1c8d8c105e93ea39c040179a3de67f397a6dbe1b6569419f2261e498dcefab84",
        amount_in: "6372425715466391",
        expected_amount_out: "6413487916835130",
        expected_gross_profit: "41062201368739",
        min_profit: "21711660504873", // gas_cost 17605440368000 + margin 4106220136873
        max_block: 89990574,
        deadline: 1792144879,
        expected_calldata_sha256: "a91f03e03c7952c9c47293c9b66433863366acaffa5623b0379c72c8d1ace5b5",
        expected_calldata_bytes: 1572,
        legs: vec![
            LegConfig { venue: "V3".into(), pool_addr: "0xd78480cafef722d75519e13b9f516e5704d0d659".into(), token_in: "0x0bd7d308f8e1639fab988df18a8011f41eacad73".into(), token_out: "0x2e8c31162b855a2ffa90f6f8634643ad6f111e18".into(), zero_for_one: true, fee_pips: 3000 },
            LegConfig { venue: "V3".into(), pool_addr: "0x153cd4cdaaa208c30cffa65a8ca168c72ea3f4df".into(), token_in: "0x2e8c31162b855a2ffa90f6f8634643ad6f111e18".into(), token_out: "0x5fc5360d0400a0fd4f2af552add042d716f1d168".into(), zero_for_one: true, fee_pips: 2540 },
            LegConfig { venue: "V2".into(), pool_addr: "0xee8d21c0e5aaa31269867db4e3c66a90c3d5951d".into(), token_in: "0x5fc5360d0400a0fd4f2af552add042d716f1d168".into(), token_out: "0xc6911796042b15d7fa4f6cde69e245ddcd3d9c31".into(), zero_for_one: true, fee_pips: 30 },
            LegConfig { venue: "V3".into(), pool_addr: "0x851d1b0342d2257a4172826b68221d2366c1c6b5".into(), token_in: "0xc6911796042b15d7fa4f6cde69e245ddcd3d9c31".into(), token_out: "0x0bd7d308f8e1639fab988df18a8011f41eacad73".into(), zero_for_one: false, fee_pips: 500 },
        ],
    };

    let target2 = CandidateTarget {
        name: "89991226:nodestate",
        block_num: 89991226,
        block_hash: "0xfa20481fb0d58677bbcfb6a5cab36b03764f5d62fba658812b53f6560a84cb1d",
        parent_hash: "0x1264484a51826e7d036083adbe1194036f12d29d16afc65b41a9abe52860b298",
        amount_in: "5785646257353647",
        expected_amount_out: "5802696674650357",
        expected_gross_profit: "17050417296710",
        min_profit: "11082699999671", // gas_cost 9377658270000 + margin 1705041729671
        max_block: 89991234,
        deadline: 1792144946,
        expected_calldata_sha256: "f8032e38f599d8b9a55e4d0f50e7514d9bdb4d58376a3721370d632510533269",
        expected_calldata_bytes: 932,
        legs: vec![
            LegConfig { venue: "V2".into(), pool_addr: "0xc619dec28a6c68dd2be8aeb62499059d1a138f09".into(), token_in: "0x0bd7d308f8e1639fab988df18a8011f41eacad73".into(), token_out: "0x5fc5360d0400a0fd4f2af552add042d716f1d168".into(), zero_for_one: true, fee_pips: 0 },
            LegConfig { venue: "V3".into(), pool_addr: "0x18ab375abb1891f998fb6e342613b339e8752486".into(), token_in: "0x5fc5360d0400a0fd4f2af552add042d716f1d168".into(), token_out: "0x0bd7d308f8e1639fab988df18a8011f41eacad73".into(), zero_for_one: false, fee_pips: 100 },
        ],
    };

    println!("[3/4] Replaying Target 1 under N-1 (parent) vs N (head) states...");
    let t1_res_parent = replay_target_state(&target1, "N-1 (parent_state)", target1.parent_hash, &uni, &ft, &graph, &rpc)?;
    let t1_res_head = replay_target_state(&target1, "N (head_state)", target1.block_hash, &uni, &ft, &graph, &rpc)?;

    println!("[4/4] Replaying Target 2 under N-1 (parent) vs N (head) states...");
    let t2_res_parent = replay_target_state(&target2, "N-1 (parent_state)", target2.parent_hash, &uni, &ft, &graph, &rpc)?;
    let t2_res_head = replay_target_state(&target2, "N (head_state)", target2.block_hash, &uni, &ft, &graph, &rpc)?;

    let summary = json!({
        "timestamp_utc": chrono::Utc::now().to_rfc3339(),
        "target1": {
            "name": target1.name,
            "parent_state_result": t1_res_parent,
            "head_state_result": t1_res_head,
        },
        "target2": {
            "name": target2.name,
            "parent_state_result": t2_res_parent,
            "head_state_result": t2_res_head,
        }
    });

    let summary_path = format!("{}/replay_summary.json", out_dir);
    std::fs::write(&summary_path, serde_json::to_string_pretty(&summary)?)?;
    println!("Summary written to {}", summary_path);

    Ok(())
}
