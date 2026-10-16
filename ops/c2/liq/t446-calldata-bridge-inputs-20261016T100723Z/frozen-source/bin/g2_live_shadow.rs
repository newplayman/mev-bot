#![recursion_limit = "256"]
//! g2-live-shadow: RECORD-ONLY live shadow of the G2 Rust hot path (stage C live). Built from m4_g1_stagec.rs helper code (copied verbatim where marked)
//! plus new live code. No TcpListener, no submit path, no intent file, no production key. See REPORT-CN.md.
/// v3.1d: global allocator (see Cargo.toml): bounded RSS on the static-musl live build
#[global_allocator]
static GLOBAL_ALLOC: mimalloc::MiMalloc = mimalloc::MiMalloc;
use clap::Parser;
use rh_preexec::blockpack::{encode_eip1559_signed_benchmark_payload, encode_eip1559_unsigned_benchmark_payload, keccak256, recovered_address, INERT_TO};
use serde_json::{json, Value};
use rh_core::{types::PoolId, v2_math::V2FeeTable};
use rh_quote::{LocalTickWindow, PoolQuoteMeta};
use ruint::aliases::U256;
use sha2::{Digest, Sha256};
use std::{fs, io::{Read, Write}, os::unix::{fs::{MetadataExt, OpenOptionsExt, PermissionsExt, DirBuilderExt}, net::UnixStream}, path::{Path, PathBuf}, time::Instant};
use k256::ecdsa::{RecoveryId, Signature, SigningKey, VerifyingKey};
use rh_preexec::g2_stage_a_runtime as stage_a;
// ---- copied verbatim from m4_g1_stagec.rs (lines 17-24) ----
const V3: &str = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca";
const V2: &str = "0x8803c117ccae7b5146297876c2a25df135141c4d";
const SLOT0: &str = "0x0000000000000000000000000000000000000000000000000000000000000000";
const SLOT4: &str = "0x0000000000000000000000000000000000000000000000000000000000000004";
const SLOT8: &str = "0x0000000000000000000000000000000000000000000000000000000000000008";
const T0: &str = "0x0bd7d308f8e1639fab988df18a8011f41eacad73";
const T1: &str = "0x5fc5360d0400a0fd4f2af552add042d716f1d168";
const FACTORY: &str = "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f";
// ---- copied verbatim from m4_g1_stagec.rs (81-84, 154-167) ----
fn u256_hex(s: &str) -> anyhow::Result<U256> { Ok(U256::from_str_radix(s.trim_start_matches("0x"),16)?) }
fn signed_tick(slot0:U256)->i32 { let raw=((slot0 >> U256::from(160u32)) & U256::from(0x00ff_ffffu32)).to::<u32>(); if raw & 0x0080_0000 != 0 {(raw | 0xff00_0000) as i32} else {raw as i32} }
fn packed_reserves(x:U256)->(U256,U256){let b=x.to_be_bytes::<32>();(U256::from_be_slice(&b[18..32]),U256::from_be_slice(&b[4..18]))}
fn address(s:&str)->[u8;20]{ let b=hex::decode(s.trim_start_matches("0x")).expect("fixed address hex"); let mut a=[0;20]; a.copy_from_slice(&b); a }
fn push_word(out:&mut Vec<u8>, value:U256){out.extend_from_slice(&value.to_be_bytes::<32>());}
fn push_u64(out:&mut Vec<u8>, value:u64){push_word(out,U256::from(value));}
fn push_address(out:&mut Vec<u8>, value:&str)->anyhow::Result<()> {let raw=hex::decode(value.trim_start_matches("0x"))?; if raw.len()!=20 {anyhow::bail!("abi_address_len:{}",raw.len());} out.extend_from_slice(&[0u8;12]);out.extend_from_slice(&raw);Ok(())}
fn encode_leg(venue:u8,pool:&str,token_in:&str,token_out:&str,zero_for_one:bool,sqrt_limit:U256,min_out:U256)->anyhow::Result<Vec<u8>>{
 let mut v=Vec::new();push_u64(&mut v,venue as u64);push_address(&mut v,pool)?;push_u64(&mut v,256);push_address(&mut v,token_in)?;push_address(&mut v,token_out)?;push_u64(&mut v,u64::from(zero_for_one));push_word(&mut v,sqrt_limit);push_word(&mut v,min_out);push_u64(&mut v,0);Ok(v)
}
fn execute_arb_n_calldata(borrow_token:&str,amount:U256,gross:U256,v3_out:U256,v2_out:U256,v3_first:bool,timestamp:u64,block:u64)->anyhow::Result<Vec<u8>>{
 let min_sqrt=U256::from(4295128740u64);let max_sqrt=U256::from_str_radix("1461446703485210103287273052203988822378723970341",10)?;
 let (a, b) = if v3_first { (encode_leg(3,V3,T0,T1,true,min_sqrt,v3_out)?, encode_leg(2,V2,T1,T0,false,U256::ZERO,v2_out)?) } else { (encode_leg(2,V2,T1,T0,false,U256::ZERO,v2_out)?, encode_leg(3,V3,T0,T1,true,min_sqrt,v3_out)?) };
 let _ = max_sqrt;
 let mut array=Vec::new();push_u64(&mut array,2);push_u64(&mut array,64);push_u64(&mut array,64+a.len() as u64);array.extend_from_slice(&a);array.extend_from_slice(&b);
 let mut plan=Vec::new();push_u64(&mut plan,192);push_address(&mut plan,borrow_token)?;push_word(&mut plan,amount);push_word(&mut plan,gross);push_u64(&mut plan,timestamp.saturating_add(60));push_u64(&mut plan,block);plan.extend_from_slice(&array);
 let selector=keccak256(b"executeArbN(((uint8,address,bytes,address,address,bool,uint160,uint256)[],address,uint256,uint256,uint256,uint256))");let mut data=selector[..4].to_vec();push_u64(&mut data,32);data.extend_from_slice(&plan);Ok(data)
}
// ---- copied verbatim (222-225, 228-242) ----
struct EphemeralTx(Vec<u8>);
impl Drop for EphemeralTx { fn drop(&mut self) { for b in &mut self.0 { unsafe { std::ptr::write_volatile(b,0); } } std::sync::atomic::compiler_fence(std::sync::atomic::Ordering::SeqCst); } }
fn zeroize_local(bytes:&mut [u8]) { for b in bytes { unsafe { std::ptr::write_volatile(b,0); } } std::sync::atomic::compiler_fence(std::sync::atomic::Ordering::SeqCst); }
fn make_private_dir(path:&Path)->anyhow::Result<()> { let mut b=std::fs::DirBuilder::new(); b.mode(0o700); b.create(path)?; Ok(()) }
fn create_synthetic_key_file(path:&Path)->anyhow::Result<String> {
    let mut seed=[0u8;32]; fs::File::open("/dev/urandom")?.read_exact(&mut seed)?;
    let key=SigningKey::from_slice(&seed).map_err(|e|anyhow::anyhow!(e.to_string()))?;
    let eoa=format!("0x{}",hex::encode(recovered_address(key.verifying_key())));
    let mut f=std::fs::OpenOptions::new().write(true).create_new(true).mode(0o600).open(path)?;
    f.write_all(&seed)?; f.sync_all()?; drop(f); zeroize_local(&mut seed); drop(key); Ok(eoa)
}
fn read_synthetic_key(path:&Path)->anyhow::Result<SigningKey> {
    let md=fs::symlink_metadata(path)?;
    if !md.file_type().is_file() || md.permissions().mode()&0o777!=0o600 || md.uid()!=stage_a::current_uid() || md.len()!=32 { anyhow::bail!("synthetic_key_file_mode_owner_or_length"); }
    let mut options=std::fs::OpenOptions::new(); options.read(true); #[cfg(target_os="linux")] options.custom_flags(0o400000);
    let mut raw=Vec::new(); options.open(path)?.read_to_end(&mut raw)?;
    if raw.len()!=32 { zeroize_local(&mut raw); anyhow::bail!("synthetic_key_length"); }
    let key=SigningKey::from_slice(&raw).map_err(|e|anyhow::anyhow!(e.to_string()))?; zeroize_local(&mut raw); Ok(key)
}
// ---- copied verbatim: Disc/mk_state/DiscOut (255-283) ----
// ===================== Stage B: CycleSearch integration (new code) =====================
use rh_core::amm_state::PoolState;
use rh_core::types::Venue;
use rh_discovery::{quote_multi_leg_with_mode, DirectedEdge, DiscoveryEngine, DiscoveryService, PoolGraph, SearchInput, SearchLimits, SearchStatus};

#[derive(Clone, Copy)]
struct SearchCfg { max_cycles: usize, max_quote_points: usize, max_cpu_us: u64 }
struct Disc { svc: DiscoveryService, input: SearchInput, limits: SearchLimits, epoch: u64, uni: Arc<uv::Universe>, idx: HashMap<PoolId, usize> }
impl Disc {
    fn new(uni: &Arc<uv::Universe>, fee_path: &Path, epoch: u64, sc: SearchCfg) -> anyhow::Result<Self> {
        let ft = V2FeeTable::load_from_file(fee_path).map_err(anyhow::Error::msg)?; let ft = uni.fee_table(ft);
        let g = uni.build_graph(epoch).map_err(anyhow::Error::msg)?;
        let mut input = SearchInput::default(); input.v2_fee_table = Some(ft); input.word_boundary_steps = true;   // v3.1: full word-boundary stepping over multi-tick windows (single-tick domain is gone)
        let mut limits = SearchLimits::default(); limits.max_quote_points = sc.max_quote_points; limits.max_cycles_enumerated = sc.max_cycles; limits.max_cpu_micros = sc.max_cpu_us; limits.max_touched_pools = uni.pools.len().max(64);
        input.blocked_pools = uni.tax_blocked_ids();
        Ok(Self { svc: DiscoveryService::new(g), input, limits, epoch, idx: uni.index_of(), uni: uni.clone() })
    }
}
fn mk_state(pool: PoolId, venue: Venue, block: u64, r0: Option<U256>, r1: Option<U256>, sqrt: Option<U256>, liq: Option<U256>, tick: Option<i32>) -> PoolState {
    PoolState { pool, venue, pair: (address(T0), address(T1)), price: 0.0, block_number: block, tx_hash: None, log_index: None, updated_local_monotonic_ns: 0, updated_wall_utc: 0.0, reserve0: r0, reserve1: r1, sqrt_price_x96: sqrt, liquidity: liq, tick, logs_in_block: 0, block_to_local_latency_ms: None, update_count: 0, tx_index: None, v4_swap_fee_zfo: None, v4_swap_fee_ofz: None, reserve_source_tx: None, reserve_source_log_index: None, reserve_source_block: None }
}
struct DiscOut { status: String, reason: String, build_ns: u64, search_ns: u64, stats: Value, best: Option<(Vec<rh_discovery::CycleLeg>, U256, U256, U256)>, all_candidates: usize, /// no-candidate + status Unknown: histogram of WHY the quotes failed (see g2_universe::diagnose_quotes)
    diag: Option<std::collections::BTreeMap<String, u64>> }
// ---- copied verbatim: legs_json/edges_of (314-319) ----
fn legs_json(legs: &[rh_discovery::CycleLeg]) -> Value {
    Value::Array(legs.iter().map(|l| json!({"venue": format!("{:?}", l.venue), "pool": l.pool_id.to_hex(), "token_in": format!("0x{}", hex::encode(l.token_in)), "token_out": format!("0x{}", hex::encode(l.token_out)), "zero_for_one": l.zero_for_one, "fee_pips": l.fee_pips})).collect())
}
fn edges_of(legs: &[rh_discovery::CycleLeg]) -> Vec<DirectedEdge> {
    legs.iter().map(|l| DirectedEdge::new(l.pool_id, l.venue, l.token_in, l.token_out, l.zero_for_one, l.fee_pips, None, None)).collect()
}
fn ns(i: Instant) -> u64 { i.elapsed().as_nanos() as u64 }
// ---- copied verbatim: refuse_production_key (742-751) ----
/// Code-level refusal: this build has no code path that loads an externally supplied key; any attempt to hand it one aborts startup.
fn refuse_production_key(args: &Args) -> anyhow::Result<()> {
    if args.key_file.is_some() { anyhow::bail!("REFUSED: this binary cannot load an external or production key (--key-file)"); }
    for (k, _) in std::env::vars_os() {
        let n = k.to_string_lossy().to_uppercase();
        for bad in ["PRIVATE_KEY", "MNEMONIC", "SECRET_KEY", "WALLET_KEY", "KEYSTORE", "SEED_PHRASE", "PRIV_KEY"] { if n.contains(bad) { anyhow::bail!("REFUSED: key-like environment variable name present ({}); values are never read", bad); } }
    }
    Ok(())
}


// =====================================================================================================================
// G2 LIVE SHADOW (record-only). Everything below is new code for stage C live. Safety properties (also asserted by tests/strace):
//   * no TcpListener, no submit path, no intent file, no eth_send*; the only sockets are: relay WS (allowlisted), node RPC (allowlisted, read-only
//     whitelist), loopback UDS to ourselves (token), plus files in the work dir.
//   * production keys are refused at startup (see refuse_production_key); the only key is a per-process random synthetic 0600 file.
// =====================================================================================================================
use alloy_primitives::{Address, U256 as AU256};
use revm::{
    context::{BlockEnv, Context}, database::CacheDB, database_interface::Database as RevmDatabase,
    handler::{MainBuilder, MainContext}, inspector::InspectEvm, primitives::hardfork::SpecId,
};
use rh_preexec::decoder::decode_and_recover_tx;
use rh_preexec::decoder::DecodedTx;
use rh_preexec::g2_calldata::{self, LegSpec};
use rh_quote::resolve_v2_fee_quote;
use rh_preexec::g2_live::{self, CodeCache, ProbeDb, addr_allowed, dist_json, mono_ns, utc_iso, wall_ns, ColdSnap, ColdStats, LiveDb, LiveMsg, LiveRaw, Purpose, ReadOutcome, RpcClient, SharedQueue, WsSource, RELAY_HOST_PORT};
use rh_preexec::g2_relay::{RelayAdapter, RelayDeny, SourceError};
use rh_preexec::g2_stage_a_runtime::LedgerDeny;
use rh_preexec::precompile::ArbPrecompileInspector;
use rh_preexec::g2_stage_c::{ChainState, DirtyTracker, HeadAction};
use rh_preexec::g2_nodestate as ns;
use rh_preexec::g2_universe as uv;
use std::collections::{BTreeMap, HashMap, HashSet, VecDeque};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering as AO};
use std::sync::mpsc::{channel, Receiver, Sender};
use std::sync::{Arc, Mutex};
use std::time::Duration;

/// slippage haircut applied to each leg's minOut (bps): exact local-quote minOut would revert on a 1-wei rounding difference
const LEG_MIN_OUT_HAIRCUT_BPS: u128 = 10;

#[derive(Parser)]
struct Args {
    #[arg(long)] work_dir: PathBuf,
    /// Explicit authorized root for work dirs (no hard-coded path in the binary). Must exist, be a real directory owned by us and not group/world writable; work_dir must be strictly inside and not exist yet. Missing/invalid => exit before creating anything.
    #[arg(long)] allowed_root: PathBuf,
    /// Blocks whose candidates are quarantined (listed separately, excluded from would-send counts), e.g. 88770401.
    #[arg(long, default_values_t = vec![88770401u64])] quarantine_blocks: Vec<u64>,
    /// Host-shared connection ledger directory (0700). MUST be the same directory for every process on the host that connects to the relay.
    #[arg(long)] ledger_dir: PathBuf,
    #[arg(long)] v2_fees: PathBuf,
    #[arg(long, default_value = "ws://172.31.20.134:9642")] relay_url: String,
    #[arg(long, default_value = "http://172.31.20.134:8547")] rpc_url: String,
    /// L2 block number = feed sequenceNumber + offset. Verified against the node (block hash == feed blockHash) before use; if absent it is calibrated.
    #[arg(long)] l2_block_offset: Option<u64>,
    #[arg(long, default_value_t = 1_000_000_000_000)] min_profit_wei: u128,
    #[arg(long)] duration_secs: Option<u64>,
    #[arg(long, default_value_t = 3600)] rollup_secs: u64,
    #[arg(long, default_value_t = 256)] queue_cap: usize,
    #[arg(long, default_value_t = 3000)] cold_wait_ms: u64,
    #[arg(long, default_value_t = 1_500_000)] max_cache_entries: u64,
    #[arg(long, default_value_t = 3584)] max_rss_mb: u64,
    #[arg(long, default_value_t = 2048)] events_max_mb: u64,
    #[arg(long, default_value_t = 1)] audit_every: u64,
    #[arg(long, default_value_t = 30)] node_lag_pause_secs: u64,
    #[arg(long, default_value_t = 120)] idle_reconnect_secs: u64,
    /// TEST ONLY: sleep per event to emulate a slow consumer (default 0).
    #[arg(long, default_value_t = 0)] test_engine_delay_ms: u64,
    /// deployed ArbExecutorV3 (calldata target of the would-send; used for the REVM execution estimate)
    #[arg(long, default_value = "0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe")] executor: String,
    /// executeArbN.maxBlockNumber = event block + this slack (a tx lands in a LATER block; the old encoder used the event block itself => BLOCK_TOO_HIGH)
    #[arg(long, default_value_t = 8, value_parser = clap::value_parser!(u64).range(1..=16))] max_block_slack: u64,
    /// safety margin deducted from the profit, bps of the (min of local quote / REVM) gross
    #[arg(long, default_value_t = 1000)] safety_margin_bps: u128,
    /// max DIFF forensic single-block replays per run
    #[arg(long, default_value_t = 40)] forensics_max: u32,
    /// v3.1 REQUIRED universe registry (JSON, schema g2-universe-v1; see g2_universe.rs). Missing / unparsable / empty / zero loadable pools => refuse to start. Its sha256 and loaded/skipped counts are written to the start record.
    #[arg(long)] universe: PathBuf,
    /// evidence.jsonl for a `rh-pool-universe.v1` registry (default: evidence.jsonl next to the universe file; REQUIRED for that schema and verified record by record)
    #[arg(long)] universe_evidence: Option<PathBuf>,
    /// per-implementation V3 storage layout table (`g2-v3-layouts-v1`), REQUIRED for a `rh-pool-universe.v1` registry; bound to that registry + evidence by sha256. Pools of unknown layout are not loaded.
    #[arg(long)] universe_layouts: Option<PathBuf>,
    /// per-token transfer-tax table (`g2-token-tax-v1`), REQUIRED for a `rh-pool-universe.v1` registry: pools with a TAXED / UNKNOWN-tax token never enter a candidate (shadow and production)
    #[arg(long)] universe_token_tax: Option<PathBuf>,
    /// production gate: load ONLY pools with registry `production_eligible=true`. Default off = shadow mode loads every supported pool and merely RECORDS eligibility on each candidate leg.
    #[arg(long, default_value_t = false, value_parser = clap::builder::BoolishValueParser::new(), action = clap::ArgAction::Set, num_args = 0..=1, default_missing_value = "true")] require_eligible: bool,
    /// +-N tick-bitmap words around the current tick's word are read for every V3/V4 pool (word = 256 compressed ticks); a swap leaving the window is NOT quoted (STATE_RANGE_INCOMPLETE)
    #[arg(long, default_value_t = 2, value_parser = clap::value_parser!(i64).range(0..=8))] word_radius: i64,
    /// a pool with more initialized ticks than this inside its window is UNKNOWN (no state)
    #[arg(long, default_value_t = 1024)] max_ticks_per_pool: usize,
    #[arg(long, default_value_t = 1024)] search_max_cycles: usize,
    #[arg(long, default_value_t = 1600)] search_max_quote_points: usize,
    #[arg(long, default_value_t = 3200)] search_max_cpu_us: u64,
    /// v3 nodestate fast path: the own node's newHeads WebSocket (live: ws://172.31.20.134:8548, loopback in tests). ABSENT => the nodestate path and the head-lag measurement are disabled.
    #[arg(long)] node_ws_url: Option<String>,
    /// nodestate read mode: `all` = read every universe pool on every head; `receipts` = eth_getBlockReceipts first (timed separately), read only pools that emitted a log
    #[arg(long, default_value = "receipts")] nodestate_read_mode: String,
    /// feed/node-head entries without a counterpart for this long become UNKNOWN pairing rows
    #[arg(long, default_value_t = 10_000)] pair_wait_ms: u64,
    /// TEST ONLY (loopback mocks have no deployed executor): replace the REVM execution estimate by a fixed gasUsed=260000 / profit=local quote, labelled TEST_FAKE_NOT_REAL in every record. Never set live.
    #[arg(long, default_value_t = false)] test_fake_exec_sim: bool,
    /// v3.1: the full-execution path (REVM over every feed tx). `--fullexec=0` runs ONLY the nodestate path (requires --node-ws-url); the relay feed is still read for the feed->node-head lag measurement, its frames are not executed.
    #[arg(long, default_value_t = true, value_parser = clap::builder::BoolishValueParser::new(), action = clap::ArgAction::Set, num_args = 0..=1, default_missing_value = "true")] fullexec: bool,
    /// v3.1: after this many CONSECUTIVE audit DIFFs the FULL-EXECUTION path quarantines itself (its events become UNKNOWN fullexec_quarantined_after_audit_diff until restart). The nodestate path is NOT affected. 0 = never.
    #[arg(long, default_value_t = 3)] fullexec_diff_quarantine: u64,
    /// Always refused: this build cannot load any externally supplied key.
    #[arg(long)] key_file: Option<PathBuf>,
    #[arg(long, default_value = "shadow")] mode: String,
}

#[derive(Default)]
struct Shared {
    stop: AtomicBool, perm_stop: AtomicBool, connected: AtomicBool,
    connects: AtomicU64, disconnects: AtomicU64, backoff_waits: AtomicU64, ledger_denials: AtomicU64, last_frame_mono: AtomicU64,
    reader_state: Mutex<String>, last_disconnect_reason: Mutex<String>,
    block_gas_limit: AtomicU64, node_paused: AtomicBool, node_head: AtomicU64, node_lag_s: AtomicU64, basefee: AtomicU64, health_polls: AtomicU64, health_fail: AtomicU64,
    forensics_done: AtomicU64, diverged_block: AtomicU64, offset_suspect: AtomicBool,
    audits: AtomicU64, audit_match: AtomicU64, audit_diff: AtomicU64, audit_unknown: AtomicU64, audit_hash_mismatch: AtomicU64,
    nodews_state: Mutex<String>, nodews_reason: Mutex<String>, nodews_perm_stop: AtomicBool, nodews_connected: AtomicBool, nodews_connects: AtomicU64, nodews_disconnects: AtomicU64, nodews_backoffs: AtomicU64, nodews_denials: AtomicU64, nodews_heads: AtomicU64, nodews_bad: AtomicU64, nodews_last_head_mono: AtomicU64,
    fx_diff_streak: AtomicU64, fx_quarantined: AtomicBool,
}
impl Shared { fn set_state(&self, s: impl Into<String>) { *self.reader_state.lock().unwrap_or_else(|e| e.into_inner()) = s.into(); }
    fn set_nodews_state(&self, s: impl Into<String>) { *self.nodews_state.lock().unwrap_or_else(|e| e.into_inner()) = s.into(); } }

fn sleep_checking(sh: &Shared, ms: u64) { let end = Instant::now() + Duration::from_millis(ms); while Instant::now() < end && !sh.stop.load(AO::Relaxed) { std::thread::sleep(Duration::from_millis(100.min(ms))); } }

// ------------------------------------------------------------------------------------------------ reader thread (ledger-gated)
fn reader_main(relay_url: String, ledger: stage_a::SharedHostLedger, sh: Arc<Shared>, q: Arc<SharedQueue>, idle_secs: u64, hub: Option<Arc<ns::NsHub>>) {
    let mut adapter = match RelayAdapter::new(WsSource::new(&relay_url), ledger, RELAY_HOST_PORT_FOR_ALLOW(&relay_url)) { Ok(a) => a, Err(_) => { sh.set_state("endpoint_not_allowed"); sh.perm_stop.store(true, AO::SeqCst); return; } };
    while !sh.stop.load(AO::Relaxed) {
        let now = stage_a::monotonic_ms().unwrap_or(0);
        match adapter.connect(now) {
            Err(RelayDeny::Ledger(LedgerDeny::Backoff(ms))) => { sh.backoff_waits.fetch_add(1, AO::Relaxed); sh.ledger_denials.fetch_add(1, AO::Relaxed); sh.set_state(format!("backoff_{}ms", ms)); sleep_checking(&sh, ms.min(60_000) + 250); }
            Err(RelayDeny::Ledger(LedgerDeny::Concurrent)) => { sh.ledger_denials.fetch_add(1, AO::Relaxed); sh.set_state("blocked_host_connection_lease_held_by_another_process"); sleep_checking(&sh, 30_000); }
            Err(RelayDeny::Ledger(LedgerDeny::RollingHour)) => { sh.ledger_denials.fetch_add(1, AO::Relaxed); sh.set_state("rolling_hour_cap_6"); sleep_checking(&sh, 60_000); }
            Err(RelayDeny::Ledger(LedgerDeny::Permanent)) => { sh.ledger_denials.fetch_add(1, AO::Relaxed); sh.set_state("PERMANENT_STOP_ledger"); sh.perm_stop.store(true, AO::SeqCst); break; }
            Err(RelayDeny::Ledger(LedgerDeny::Corrupt)) => { sh.set_state("PERMANENT_STOP_ledger_corrupt"); sh.perm_stop.store(true, AO::SeqCst); break; }
            Err(RelayDeny::EndpointNotAllowed) => { sh.set_state("endpoint_not_allowed"); sh.perm_stop.store(true, AO::SeqCst); break; }
            Err(RelayDeny::Source(SourceError::Http(s))) if (400..500).contains(&s) => { sh.set_state(format!("PERMANENT_STOP_http_{}", s)); sh.perm_stop.store(true, AO::SeqCst); break; }
            Err(RelayDeny::Source(SourceError::Challenge)) => { sh.set_state("PERMANENT_STOP_challenge"); sh.perm_stop.store(true, AO::SeqCst); break; }
            Err(RelayDeny::Source(e)) => { sh.set_state(format!("open_failed_{:?}", e)); *sh.last_disconnect_reason.lock().unwrap_or_else(|e| e.into_inner()) = format!("open_failed:{:?}", e); sleep_checking(&sh, 500); }
            Ok(lease) => {
                sh.connects.fetch_add(1, AO::Relaxed); sh.connected.store(true, AO::SeqCst); sh.set_state("connected"); sh.last_frame_mono.store(mono_ns(), AO::Relaxed);
                let reason: String = loop {
                    if sh.stop.load(AO::Relaxed) { break "stop_requested".into(); }
                    match adapter.source.read_timed() {
                        Ok(ReadOutcome::Frame(f)) => { sh.last_frame_mono.store(f.recv_mono_ns, AO::Relaxed); if let Some(h) = &hub { h.feed_frame(&f.text, f.recv_mono_ns, f.recv_wall_ns); } q.push(f); }
                        Ok(ReadOutcome::Idle) => { if mono_ns().saturating_sub(sh.last_frame_mono.load(AO::Relaxed)) > idle_secs * 1_000_000_000 { break format!("idle_stall_{}s", idle_secs); } }
                        Ok(ReadOutcome::Closed) => break "closed_by_peer".into(),
                        Err(e) => break format!("read_error:{:?}", e),
                    }
                };
                adapter.source.close(); sh.connected.store(false, AO::SeqCst);
                if reason != "stop_requested" {
                    // unexpected end of an established session => ledger failure row => 30s..600s backoff before any next connect
                    let _ = lease.record_failure(stage_a::monotonic_ms().unwrap_or(0), None, false);
                    sh.disconnects.fetch_add(1, AO::Relaxed);
                }
                *sh.last_disconnect_reason.lock().unwrap_or_else(|e| e.into_inner()) = reason.clone(); sh.set_state(format!("disconnected_{}", reason));
                drop(lease);
            }
        }
    }
    sh.connected.store(false, AO::SeqCst);
}
#[allow(non_snake_case)]
fn RELAY_HOST_PORT_FOR_ALLOW(url: &str) -> &'static str {
    // RelayAdapter's string allowlist wants host:port; the socket-layer allowlist (g2_live_ws) is the authoritative check on the resolved address.
    let u = url.trim_start_matches("ws://"); let hp = u.split('/').next().unwrap_or("");
    if hp == RELAY_HOST_PORT { "172.31.20.134:9642" } else if hp.starts_with("127.0.0.1:") { Box::leak(hp.to_string().into_boxed_str()) } else { "disallowed:0" }
}

// ------------------------------------------------------------------------------------------------ v3: node newHeads reader (ledger-gated, its own ledger files) + nodestate worker
enum NsEvt { Head(ns::HeadRaw, ns::FeedCheck), Bad(String, u64, u64), Disconnected }
#[allow(non_snake_case)]
fn NODE_WS_ENDPOINT_FOR_ALLOW(url: &str) -> &'static str {
    let u = url.trim_start_matches("ws://"); let hp = u.split('/').next().unwrap_or("");
    if hp == g2_live::NODE_WS_HOST_PORT { "172.31.20.134:8548" } else if hp.starts_with("127.0.0.1:") { Box::leak(hp.to_string().into_boxed_str()) } else { "disallowed:0" }
}
fn nodews_reader_main(url: String, ledger: stage_a::SharedHostLedger, sh: Arc<Shared>, hub: Arc<ns::NsHub>, tx: Sender<NsEvt>, idle_secs: u64) {
    let mut adapter = match RelayAdapter::new_node_ws(ns::NodeWsSource::new(&url), ledger, NODE_WS_ENDPOINT_FOR_ALLOW(&url)) { Ok(a) => a, Err(_) => { sh.set_nodews_state("endpoint_not_allowed"); sh.nodews_perm_stop.store(true, AO::SeqCst); return; } };
    while !sh.stop.load(AO::Relaxed) {
        let now = stage_a::monotonic_ms().unwrap_or(0);
        match adapter.connect(now) {
            Err(RelayDeny::Ledger(LedgerDeny::Backoff(ms))) => { sh.nodews_backoffs.fetch_add(1, AO::Relaxed); sh.nodews_denials.fetch_add(1, AO::Relaxed); sh.set_nodews_state(format!("backoff_{}ms", ms)); sleep_checking(&sh, ms.min(60_000) + 250); }
            Err(RelayDeny::Ledger(LedgerDeny::Concurrent)) => { sh.nodews_denials.fetch_add(1, AO::Relaxed); sh.set_nodews_state("blocked_host_connection_lease_held_by_another_process"); sleep_checking(&sh, 30_000); }
            Err(RelayDeny::Ledger(LedgerDeny::RollingHour)) => { sh.nodews_denials.fetch_add(1, AO::Relaxed); sh.set_nodews_state("rolling_hour_cap_6"); sleep_checking(&sh, 60_000); }
            Err(RelayDeny::Ledger(LedgerDeny::Permanent)) => { sh.nodews_denials.fetch_add(1, AO::Relaxed); sh.set_nodews_state("PERMANENT_STOP_ledger"); sh.nodews_perm_stop.store(true, AO::SeqCst); break; }
            Err(RelayDeny::Ledger(LedgerDeny::Corrupt)) => { sh.set_nodews_state("PERMANENT_STOP_ledger_corrupt"); sh.nodews_perm_stop.store(true, AO::SeqCst); break; }
            Err(RelayDeny::EndpointNotAllowed) => { sh.set_nodews_state("endpoint_not_allowed"); sh.nodews_perm_stop.store(true, AO::SeqCst); break; }
            Err(RelayDeny::Source(SourceError::Http(st))) if (400..500).contains(&st) => { sh.set_nodews_state(format!("PERMANENT_STOP_http_{}", st)); sh.nodews_perm_stop.store(true, AO::SeqCst); break; }
            Err(RelayDeny::Source(SourceError::Challenge)) => { sh.set_nodews_state("PERMANENT_STOP_challenge"); sh.nodews_perm_stop.store(true, AO::SeqCst); break; }
            Err(RelayDeny::Source(e)) => { sh.set_nodews_state(format!("open_failed_{:?}", e)); *sh.nodews_reason.lock().unwrap_or_else(|e| e.into_inner()) = format!("open_failed:{:?}", e); sleep_checking(&sh, 500); }
            Ok(lease) => {
                sh.nodews_connects.fetch_add(1, AO::Relaxed); sh.nodews_connected.store(true, AO::SeqCst); sh.set_nodews_state("connected"); sh.nodews_last_head_mono.store(mono_ns(), AO::Relaxed);
                let reason: String = loop {
                    if sh.stop.load(AO::Relaxed) { break "stop_requested".into(); }
                    match adapter.source.read_timed() {
                        Ok(ns::NhRead::Head(h)) => { sh.nodews_last_head_mono.store(h.recv_mono_ns, AO::Relaxed); sh.nodews_heads.fetch_add(1, AO::Relaxed); let chk = hub.head_arrived(&h); let _ = tx.send(NsEvt::Head(h, chk)); }
                        Ok(ns::NhRead::Bad(r, m, w)) => { sh.nodews_bad.fetch_add(1, AO::Relaxed); let _ = tx.send(NsEvt::Bad(r, m, w)); }
                        Ok(ns::NhRead::Idle) => { if mono_ns().saturating_sub(sh.nodews_last_head_mono.load(AO::Relaxed)) > idle_secs * 1_000_000_000 { break format!("idle_stall_{}s", idle_secs); } }
                        Ok(ns::NhRead::Closed) => break "closed_by_peer".into(),
                        Err(e) => break format!("read_error:{:?}", e),
                    }
                };
                adapter.source.close(); sh.nodews_connected.store(false, AO::SeqCst); let _ = tx.send(NsEvt::Disconnected);
                if reason != "stop_requested" { let _ = lease.record_failure(stage_a::monotonic_ms().unwrap_or(0), None, false); sh.nodews_disconnects.fetch_add(1, AO::Relaxed); }
                *sh.nodews_reason.lock().unwrap_or_else(|e| e.into_inner()) = reason.clone(); sh.set_nodews_state(format!("disconnected_{}", reason));
                drop(lease);
            }
        }
    }
    sh.nodews_connected.store(false, AO::SeqCst);
}

/// status block shared by rollup (window=true: takes + resets the window) and summary (window=false: run totals)
fn ns_status_json(sh: &Shared, hub: &ns::NsHub, window: bool) -> Value {
    let mut j = { let mut st = hub.stats.lock().unwrap_or_else(|e| e.into_inner()); if window { st.take_window().to_json() } else { st.tot.to_json() } };
    let (pairing, cmp_pending) = { let b = hub.book.lock().unwrap_or_else(|e| e.into_inner()); let c = hub.cmp.lock().unwrap_or_else(|e| e.into_inner());
        (json!({"feed_hashes_seen": b.feed_seen, "node_heads_seen": b.head_seen, "paired_total": b.paired, "unknown_total_by_reason": b.unknown, "evicted": b.evicted, "pending_feed_heads": [b.pending().0, b.pending().1]}), json!({"pending_fx_ns": [c.pending().0, c.pending().1], "unmatched_evicted": c.unmatched_evicted})) };
    j["pairing"] = pairing; j["compare_pending"] = cmp_pending;
    j["nodews"] = json!({"state": *sh.nodews_state.lock().unwrap_or_else(|e| e.into_inner()), "last_reason": *sh.nodews_reason.lock().unwrap_or_else(|e| e.into_inner()), "connected": sh.nodews_connected.load(AO::Relaxed), "connects": sh.nodews_connects.load(AO::Relaxed), "disconnects": sh.nodews_disconnects.load(AO::Relaxed),
        "backoff_waits": sh.nodews_backoffs.load(AO::Relaxed), "ledger_denials": sh.nodews_denials.load(AO::Relaxed), "heads": sh.nodews_heads.load(AO::Relaxed), "bad_heads": sh.nodews_bad.load(AO::Relaxed), "permanent_stop": sh.nodews_perm_stop.load(AO::Relaxed)});
    j
}

struct NsCtx {
    rx: Receiver<NsEvt>, hub: Arc<ns::NsHub>, sh: Arc<Shared>, rpc: Arc<RpcClient>, rpc_cold: Arc<RpcClient>, code_cache: CodeCache, cold: Arc<ColdStats>, signer: Signer, disc: Disc, chain: ChainState, events: std::io::BufWriter<std::fs::File>, review: std::fs::File,
    executor: [u8; 20], max_block_slack: u64, safety_margin_bps: u128, min_profit: u128, quarantine: Vec<u64>, fake_sim: bool, receipts_mode: bool, cold_wait_ms: u64, pair_wait_ns: u64, last_hash: Option<ns::H32>, events_bytes: u64, events_max_bytes: u64,
    uni: Arc<uv::Universe>, us: uv::UniState, rcfg: uv::ReadCfg, all_idx: Vec<usize>,
}
fn ns_write(c: &mut NsCtx, rec: &Value) { if c.events_bytes >= c.events_max_bytes && rec["outcome"] != "NODESTATE_WOULD_SEND" { return; } let t = rec.to_string(); c.events_bytes += t.len() as u64 + 1; let _ = writeln!(c.events, "{}", t); let _ = c.events.flush(); }
/// startup warm-up of the nodestate reader: read EVERY universe pool once at the node's latest block (pinned by hash), timed. The states are discarded (they are not the head being processed); the window-shape cache is kept so the first real head costs one round.
fn ns_warmup(c: &mut NsCtx) {
    let t = Instant::now();
    let get = |c: &NsCtx| -> Result<(u64, ns::H32), String> { let b = c.rpc.latest_block().map_err(|e| e.to_string())?; let n = g2_live::hex_u64(b.get("number").unwrap_or(&Value::Null)).map_err(|e| e.to_string())?; let h = b.get("hash").and_then(Value::as_str).and_then(g2_live::hex_b256).ok_or("latest_hash_missing")?; Ok((n, h)) };
    // the node may not have a head yet right after start-up (or is still syncing): retry for up to 5 s, then give up (the first real head then pays the cold read)
    let mut attempts = 0u32; let r = loop { attempts += 1; match get(c) { Ok(x) => break Ok(x), Err(e) => { if attempts >= 50 || c.sh.stop.load(AO::Relaxed) { break Err(e); } std::thread::sleep(Duration::from_millis(100)); } } };
    let mut wj = match r {
        Ok((n, h)) => { let mut src = RpcSource::new(&c.rpc, ns::eip1898_hash(&h)); let (reads, st) = uv::refresh(&c.uni, &mut src, &c.all_idx, &mut c.us.cache, &c.rcfg); let mut j = st.to_json(); j["attempts"] = json!(attempts); j["block_read"] = json!(n); j["round_ns"] = json!(src.round_ns); j["pools_read_ok"] = json!(reads.len()); j }
        Err(e) => json!({"warmup_failed": e, "attempts": attempts}),
    };
    c.us.invalidate_all(); wj["ns"] = json!(ns(t)); wj["path"] = json!("nodestate_startup"); wj["t_wall"] = json!(utc_iso(wall_ns())); wjournal(&wj);
}
fn nodestate_main(mut c: NsCtx) {
    ns_warmup(&mut c);
    let mut last_flush = Instant::now();
    while !c.sh.stop.load(AO::Relaxed) {
        match c.rx.recv_timeout(Duration::from_millis(200)) {
            Ok(NsEvt::Head(h, chk)) => ns_process_head(&mut c, h, chk),
            Ok(NsEvt::Bad(reason, mono, wall)) => {
                let rec = json!({"t_wall": utc_iso(wall), "path": "nodestate", "head_recv_mono_ns": mono, "outcome": "NODESTATE_UNKNOWN", "reason": format!("newheads_malformed:{}", reason), "submit_attempts": 0, "broadcast_count": 0});
                c.us.invalidate_all();
                c.hub.stats.lock().unwrap_or_else(|e| e.into_inner()).each(|w| { w.heads += 1; *w.unknown.entry("newheads_malformed".into()).or_insert(0) += 1; *w.outcomes.entry("NODESTATE_UNKNOWN".into()).or_insert(0) += 1; });
                ns_write(&mut c, &rec);
            }
            Ok(NsEvt::Disconnected) => { c.last_hash = None; c.us.invalidate_all(); }
            Err(std::sync::mpsc::RecvTimeoutError::Timeout) => {}
            Err(std::sync::mpsc::RecvTimeoutError::Disconnected) => break,
        }
        if last_flush.elapsed() > Duration::from_millis(200) { c.hub.flush(mono_ns(), c.pair_wait_ns); last_flush = Instant::now(); }
    }
    c.hub.flush(mono_ns(), c.pair_wait_ns);
}
fn ns_process_head(c: &mut NsCtx, h: ns::HeadRaw, chk: ns::FeedCheck) {
    let pop = mono_ns(); let hd = h.head.clone(); let hash = hd.hash;
    if c.last_hash == Some(hash) { c.hub.stats.lock().unwrap_or_else(|e| e.into_inner()).each(|w| *w.unknown.entry("duplicate_head_ignored".into()).or_insert(0) += 1); return; }
    c.last_hash = Some(hash);
    let cold0 = c.cold.snap();
    let mut rec = json!({"t_wall": utc_iso(h.recv_wall_ns), "path": "nodestate", "block": hd.number, "block_hash": ns::h32_hex(&hash), "parent_hash": ns::h32_hex(&hd.parent), "head_ts_s": hd.timestamp, "head_basefee": hd.basefee, "read_mode": if c.receipts_mode { "receipts" } else { "all" },
        "head_recv_mono_ns": h.recv_mono_ns, "head_recv_wall_ns": h.recv_wall_ns, "head_queue_wait_ns": pop.saturating_sub(h.recv_mono_ns), "submit_attempts": 0, "broadcast_count": 0, "oracle": "none_nodestate_shadow"});
    let mut po = PipeOut::default(); let mut batch_done_mono: Option<u64> = None;
    let r = ns_decide(c, &h, chk, &mut rec, &mut po, &mut batch_done_mono);
    if r.is_err() { c.us.invalidate_all(); }   // an UNKNOWN head skipped its refresh: receipts-mode carry-over (unchanged pools) is no longer valid
    let end_mono = mono_ns();
    let (outcome, reason): (String, String) = match r {
        Err((o, rs)) => (o, rs),
        Ok(Some(res)) => match res {
            Ok(mut v) => { v["search_source"] = json!(if c.receipts_mode { "nodestate_receipts_dirty" } else { "nodestate_all_universe" }); rec["would_send"] = v.clone(); rec["stage_a"] = v; ("NODESTATE_WOULD_SEND".into(), String::new()) }
            Err(e) => ("NODESTATE_FAIL_CLOSED_AT_STAGE_A".into(), e) },
        Ok(None) => { let g = po.gate_fail.clone().unwrap_or_else(|| "no_candidate".into()); (if g.starts_with("unknown_") { "NODESTATE_UNKNOWN" } else { "NODESTATE_FAIL_CLOSED_PRE_SIGN" }.into(), g) }
    };
    rec["outcome"] = json!(outcome); rec["reason"] = json!(reason); rec["end_mono_ns"] = json!(end_mono);
    let rt = c.rpc_cold.take_batch_log(); if !rt.is_empty() { rec["sim_batch_rtt_ns"] = json!(rt.iter().take(48).map(|x| x.1).collect::<Vec<_>>()); }
    rec["cold_reads"] = c.cold.snap().since(&cold0).to_json();
    // ---- timing segments (one monotonic clock, shared with the feed reader and the full-execution path)
    let mut segs: Vec<(&'static str, i64)> = vec![("head_queue_wait_ns", pop.saturating_sub(h.recv_mono_ns) as i64), ("head_recv_to_end_ns", end_mono.saturating_sub(h.recv_mono_ns) as i64)];
    if let Some(b) = batch_done_mono { segs.push(("head_recv_to_batch_done_ns", b.saturating_sub(h.recv_mono_ns) as i64)); segs.push(("batch_done_to_search_end_ns", po.search_end_mono_ns.saturating_sub(b) as i64)); rec["head_recv_to_batch_done_ns"] = json!(b.saturating_sub(h.recv_mono_ns)); rec["batch_done_to_search_end_ns"] = json!(po.search_end_mono_ns.saturating_sub(b)); }
    if let Some(cm) = po.cand_mono_ns { segs.push(("head_recv_to_candidate_ns", cm.saturating_sub(h.recv_mono_ns) as i64)); if let Some(b) = batch_done_mono { segs.push(("batch_done_to_candidate_ns", cm.saturating_sub(b) as i64)); } segs.push(("candidate_to_decision_end_ns", end_mono.saturating_sub(cm) as i64)); }
    if let Some(x) = rec["batch_rtt_ns"].as_u64() { segs.push(("batch_rtt_ns", x as i64)); } if let Some(x) = rec["receipts_ns"].as_u64() { segs.push(("receipts_ns", x as i64)); }
    if let Some(x) = rec["stage_a"]["candidate_to_shadow_end_ns"].as_u64() { segs.push(("candidate_to_shadow_end_ns", x as i64)); }
    if let Some(x) = rec["exec_sim"]["ns"].as_u64() { if x > 0 { segs.push(("exec_sim_ns", x as i64)); } }
    if let Some(fs) = rec["feed_recv_mono_ns"].as_u64() { segs.push(("feed_recv_to_nodestate_end_ns", end_mono as i64 - fs as i64)); segs.push(("feed_recv_to_node_head_at_decision_ns", h.recv_mono_ns as i64 - fs as i64)); if let Some(cm) = po.cand_mono_ns { segs.push(("feed_recv_to_nodestate_candidate_ns", cm as i64 - fs as i64)); } }
    let unknown = outcome == "NODESTATE_UNKNOWN"; let ws = outcome == "NODESTATE_WOULD_SEND"; let rv = rec["review_needed"] == json!(true);
    { let mut st = c.hub.stats.lock().unwrap_or_else(|e| e.into_inner());
      let (o2, r2) = (outcome.clone(), reason.split(':').next().unwrap_or("").to_string()); let cf = po.cycle_found;
      st.each(|w| { w.heads += 1; *w.outcomes.entry(o2.clone()).or_insert(0) += 1; if unknown { *w.unknown.entry(r2.clone()).or_insert(0) += 1; } else if !ws { *w.rejects.entry(format!("{}|{}", o2, r2)).or_insert(0) += 1; } if ws { w.would_send += 1; if rv { w.review += 1; } } if cf { w.cycle_found += 1; } });
      for (k, v) in segs { st.push(k, v); } }
    ns_write(c, &rec);
    if ws && rv { let _ = writeln!(c.review, "{}", rec); let _ = c.review.sync_data(); }
    c.hub.put_ns(hash, ns::PathSummary { block: hd.number, outcome: outcome.clone(), reason: reason.clone(), unknown, cycle_found: po.cycle_found, would_send: ws, t_cand_mono: po.cand_mono_ns, t_end_mono: end_mono,
        gross: if ws { rec["exec_sim"]["gross_basis_wei"].as_str().map(String::from) } else { None }, calldata_sha: if ws { rec["would_send"]["calldata_sha256"].as_str().map(String::from) } else { None } });
    c.hub.flush(mono_ns(), c.pair_wait_ns);
}
/// The decision for one node head. Err = UNKNOWN (no candidate); Ok(None) = no signed candidate (gate_fail in po); Ok(Some(r)) = Stage A result.
fn ns_decide(c: &mut NsCtx, h: &ns::HeadRaw, chk: ns::FeedCheck, rec: &mut Value, po: &mut PipeOut, batch_done_mono: &mut Option<u64>) -> Result<Option<Result<Value, String>>, (String, String)> {
    let unk = |r: String| Err(("NODESTATE_UNKNOWN".to_string(), r));
    let hd = &h.head; let hash = hd.hash;
    // 1) node head continuity: a missing / out-of-order / reorged head => UNKNOWN (the state read itself would be valid, but the spec says no candidate)
    let action = c.chain.on_new_head(hd.number, hash, hd.parent, None);
    let an = format!("{:?}", action).split(|ch: char| ch == '(' || ch == ' ' || ch == '{').next().unwrap_or("").to_string(); rec["chain_action"] = json!(an); c.disc.epoch = c.chain.epoch;
    if !matches!(action, HeadAction::ColdStart | HeadAction::Extend) { return unk(format!("newheads_discontinuity_{}", an.to_lowercase())); }
    // 2) feed cross-check by hash/number when the feed side is already known (if the feed has not arrived yet the pairing book settles it later; a late mismatch is a pairing UNKNOWN row)
    match chk { ns::FeedCheck::Mismatch(fh) => { rec["feed_check"] = json!("HASH_MISMATCH"); rec["feed_hash"] = json!(ns::h32_hex(&fh)); return unk("feed_hash_mismatch_same_block_number".into()); }
        ns::FeedCheck::NumberMismatch => { rec["feed_check"] = json!("NUMBER_MISMATCH"); return unk("feed_number_mismatch_same_hash".into()); }
        ns::FeedCheck::Match(fm) => { rec["feed_check"] = json!("MATCH"); rec["feed_recv_mono_ns"] = json!(fm); }
        ns::FeedCheck::Absent => { rec["feed_check"] = json!("FEED_NOT_YET_SEEN"); } }
    if c.sh.node_paused.load(AO::SeqCst) { rec["node_lag_s"] = json!(c.sh.node_lag_s.load(AO::Relaxed)); return unk("node_unhealthy_paused".into()); }
    let basefee = c.sh.basefee.load(AO::Relaxed); if basefee == 0 { return unk("basefee_unknown".into()); }
    let gl = c.sh.block_gas_limit.load(AO::Relaxed); let gas_limit = if gl > 0 { gl } else { 32_000_000 };
    // 3) which pools changed in this block: `receipts` = those with logs (eth_getBlockReceipts pinned to the hash, timed); `all` = every pool
    let dirty: Vec<usize> = if c.receipts_mode {
        let t = Instant::now();
        let rr = c.rpc.call("eth_getBlockReceipts", json!([ns::eip1898_hash(&hash)])); rec["receipts_ns"] = json!(ns(t));
        let v = match rr { Ok(v) => v, Err(e) => return unk(format!("receipts_failed:{}", e)) };
        match uv::dirty_from_receipts(&c.uni, &v) { Ok(x) => x, Err(e) => return unk(format!("receipts_malformed:{}", e)) }
    } else { c.all_idx.clone() };
    rec["dirty_pools"] = json!(dirty.len());
    // 4) read: the dirty pools + every pool that has no valid state yet (first head, after an UNKNOWN head, unreadable pools), ONE logical batch pinned to the block hash (EIP-1898)
    let mut to_read: Vec<usize> = dirty.iter().copied().filter(|i| c.us.known(*i, &c.uni) || c.us.retry_ok(*i, hd.number)).collect(); for i in &c.all_idx { if !c.us.known(*i, &c.uni) && c.us.retry_ok(*i, hd.number) { to_read.push(*i); } } to_read.sort(); to_read.dedup();
    let t_b = Instant::now();
    if !to_read.is_empty() {
        let mut src = RpcSource::new(&c.rpc, ns::eip1898_hash(&hash));
        let (reads, st) = uv::refresh(&c.uni, &mut src, &to_read, &mut c.us.cache, &c.rcfg);
        c.us.apply(&c.uni, &reads, &st, hd.number);
        let mut j = st.to_json(); j["round_ns"] = json!(src.round_ns); rec["universe_refresh"] = j;
        rec["batch_rtt_ns"] = json!(src.round_ns.iter().sum::<u64>()); rec["batch_rounds"] = json!(st.rounds); rec["batch_items"] = json!(st.items);
        // v3.1d: a POOL-specific failure (too_many_ticks, tick bit without liquidity, slot0/sqrt guard, layout) leaves only THAT pool without state (retried after RETRY_BLOCKS); it must not void the head and wipe every pool's state
        // (v3.1c live: one 579-tick pool made 88 heads UNKNOWN, each followed by a 15.7k-item cold re-read of the whole universe: RSS +390 MB, batch RTT p99 292 ms). Only a SOURCE failure (rpc error / short read / round budget) voids the batch.
        if !st.failed.is_empty() { rec["pools_unreadable"] = json!(st.failed.len()); rec["pools_unreadable_first"] = json!(st.failed.first().map(|(i, w)| format!("{}:{}", c.uni.pools[*i].addr.iter().map(|b| format!("{:02x}", b)).collect::<String>(), w))); }
        let source_failure = st.failed.iter().any(|(_, w)| w.starts_with("source_") || w.starts_with("max_rounds_exceeded"));
        if reads.is_empty() && (source_failure || st.failed.is_empty()) { return unk(format!("batch_invalid:all_pools_unreadable:{:?}", st.failed.first())); }
    }
    let bd = mono_ns(); *batch_done_mono = Some(bd); rec["batch_ns"] = json!(ns(t_b)); let _ = c.rpc.take_batch_log();
    rec["pools_with_state"] = json!(c.us.states.len());
    let touched_ids: Vec<PoolId> = dirty.iter().filter(|i| c.us.known(**i, &c.uni)).map(|i| c.uni.pools[*i].id).collect();
    if touched_ids.is_empty() && !dirty.is_empty() { po.search_end_mono_ns = mono_ns(); let why = dirty.iter().filter_map(|i| c.us.unknown.get(i)).next().map(|w| w.split(':').next().unwrap_or("").to_string()).unwrap_or_else(|| "no_state".into()); po.gate_fail = Some(format!("touched_pools_without_state:{}", why)); return Ok(None); }
    if touched_ids.is_empty() { po.search_end_mono_ns = mono_ns(); po.gate_fail = Some("no_dirty_universe_pool_in_receipts".into()); return Ok(None); }
    // 5) the same CycleSearch / quote / gate / Stage-A pipeline as the full-execution path
    let trig = "nodestate".to_string();
    let pin = PipeIn { us: &c.us, block: hd.number, ts: hd.timestamp, basefee, gas_limit, touched: &touched_ids, max_block_slack: c.max_block_slack, safety_margin_bps: c.safety_margin_bps, min_profit: c.min_profit, quarantine: &c.quarantine, fake_sim: c.fake_sim, trig: trig.clone() };
    let (number, ts) = (hd.number, hd.timestamp);
    let out = {
        let (rpc_cold, cold, cc, wait, executor) = (c.rpc_cold.clone(), c.cold.clone(), c.code_cache.clone(), c.cold_wait_ms, c.executor);
        let (signer, epoch) = (&mut c.signer, c.chain.epoch);
        run_candidate_pipeline(&mut c.disc, &pin, rec,
            &mut |cd: &[u8]| { let rb = Arc::new(AtomicU64::new(number)); let mut db = CacheDB::new(LiveDb::new(rpc_cold.clone(), rb, cold.clone(), wait, Arc::new(AtomicBool::new(false)), cc.clone())); simulate_candidate(&mut db, &cold, executor, cd, number, ts, gas_limit, basefee) },
            &mut |cd: Vec<u8>, basis: u128, gas_est: u64, margin: u128, cand: Instant| signer.shadow(epoch, number, &trig, cd, basis, basefee as u128, gas_est, margin, cand))
    };
    *po = out;
    Ok(po.stage_out.take())
}

// ------------------------------------------------------------------------------------------------ node health thread
fn health_main(rpc: Arc<RpcClient>, sh: Arc<Shared>, lag_limit_s: u64) {
    while !sh.stop.load(AO::Relaxed) {
        sh.health_polls.fetch_add(1, AO::Relaxed);
        let r = (|| -> Result<(bool, u64, u64, u64, Option<u64>), g2_live::RpcError> {
            let synced = rpc.syncing_is_false()?; let b = rpc.latest_block()?;
            let num = g2_live::hex_u64(b.get("number").unwrap_or(&Value::Null))?; let ts = g2_live::hex_u64(b.get("timestamp").unwrap_or(&Value::Null))?;
            let bf = b.get("baseFeePerGas").map(|v| g2_live::hex_u64(v)).transpose()?.unwrap_or(0);
            let gl = b.get("gasLimit").and_then(|v| g2_live::hex_u64(v).ok());
            Ok((synced, num, ts, bf, gl))
        })();
        match r {
            Ok((synced, num, ts, bf, gl)) => {
                let now_s = wall_ns() / 1_000_000_000; let lag = now_s.saturating_sub(ts);
                if let Some(gl) = gl { sh.block_gas_limit.store(gl, AO::Relaxed); }
                sh.node_head.store(num, AO::Relaxed); sh.node_lag_s.store(lag, AO::Relaxed); if bf > 0 { sh.basefee.store(bf, AO::Relaxed); }
                sh.node_paused.store(!synced || lag > lag_limit_s, AO::SeqCst);
            }
            Err(_) => { sh.health_fail.fetch_add(1, AO::Relaxed); sh.node_paused.store(true, AO::SeqCst); }
        }
        sleep_checking(&sh, 500);
    }
}

// ------------------------------------------------------------------------------------------------ audit thread (post-hoc, never gates)
type Addr20 = [u8; 20];
fn addr_of(s: &str) -> Option<Addr20> { let b = hex::decode(s.trim_start_matches("0x")).ok()?; if b.len() != 20 { return None; } let mut a = [0u8; 20]; a.copy_from_slice(&b); Some(a) }
struct AuditReq { block: u64, seq: u64, feed_hash: [u8; 32], pred: Vec<(Addr20, U256, Option<U256>)> }
fn audit_main(rpc: Arc<RpcClient>, rx: Receiver<AuditReq>, sh: Arc<Shared>, mut out: std::fs::File, quarantine_after: u64) {
    while let Ok(req) = rx.recv() {
        let deadline = Instant::now() + Duration::from_secs(30);
        let blk = loop {
            match rpc.block_by_number(req.block) { Ok(Some(b)) => break Some(b), _ => {} }
            if Instant::now() > deadline || sh.stop.load(AO::Relaxed) { break None; }
            std::thread::sleep(Duration::from_millis(20));
        };
        sh.audits.fetch_add(1, AO::Relaxed);
        let rec = match blk {
            None => { sh.audit_unknown.fetch_add(1, AO::Relaxed); json!({"block": req.block, "seq": req.seq, "audit": "UNKNOWN", "reason": "node_block_unavailable_30s"}) }
            Some(b) => {
                let node_hash = b.get("hash").and_then(Value::as_str).and_then(g2_live::hex_b256);
                let hash_ok = node_hash == Some(req.feed_hash);
                if !hash_ok { sh.audit_hash_mismatch.fetch_add(1, AO::Relaxed); sh.offset_suspect.store(true, AO::SeqCst); sh.diverged_block.store(req.block, AO::SeqCst); }
                let mut slots = Vec::new(); let mut worst = "MATCH";
                for (a, s, pred) in req.pred.iter() {
                    let actual = rpc.storage_at(Address::from(*a), *s, req.block).ok();
                    let c = g2_live::classify_slot(*pred, actual);
                    if c == "DIFF" { worst = "DIFF"; } else if c == "UNKNOWN" && worst == "MATCH" { worst = "UNKNOWN"; }
                    slots.push(json!({"slot": format!("0x{}:{:#x}", hex::encode(a), s), "pred": pred.map(|x| format!("{:#x}", x)), "node": actual.map(|x| format!("{:#x}", x)), "status": c}));
                }
                match worst { "MATCH" => { sh.fx_diff_streak.store(0, AO::SeqCst); sh.audit_match.fetch_add(1, AO::Relaxed) }, "DIFF" => { sh.diverged_block.store(req.block, AO::SeqCst); let n = sh.fx_diff_streak.fetch_add(1, AO::SeqCst) + 1; if quarantine_after > 0 && n >= quarantine_after { sh.fx_quarantined.store(true, AO::SeqCst); } sh.audit_diff.fetch_add(1, AO::Relaxed) }, _ => sh.audit_unknown.fetch_add(1, AO::Relaxed) };
                json!({"block": req.block, "seq": req.seq, "audit": worst, "feed_hash_matches_node_block_hash": hash_ok, "slots": slots})
            }
        };
        let _ = writeln!(out, "{}", rec); let _ = out.flush();
    }
}

// ------------------------------------------------------------------------------------------------ engine
struct Engine {
    args_min_profit: u128, test_delay_ms: u64, audit_every: u64, max_cache_entries: u64, cold_wait_ms: u64,
    wd: PathBuf,
    sh: Arc<Shared>, q: Arc<SharedQueue>, rpc: Arc<RpcClient>, read_block: Arc<AtomicU64>, cold: Arc<ColdStats>, audit_tx: Sender<AuditReq>,
    db: Option<CacheDB<LiveDb>>, db_base: ColdSnap, force_reset: bool, strict: Arc<AtomicBool>,
    chain: ChainState, disc: Disc,
    signer: Signer, fake_sim: bool, hub: Option<Arc<ns::NsHub>>, hub_offset: Option<u64>, pair_wait_ns: u64,
    uni: Arc<uv::Universe>, watched: Arc<HashSet<Addr20>>, us: uv::UniState, rcfg: uv::ReadCfg, all_idx: Vec<usize>, audit_cursor: usize, offset_source: &'static str,
    offset: Option<u64>, claimed_offset: Option<u64>, ring: VecDeque<(u64, [u8; 32])>, last_calib_try: Instant,
    last_hash: Option<[u8; 32]>, last_recv_mono: Option<u64>,
    events_file: std::io::BufWriter<std::fs::File>, review_file: std::fs::File, events_bytes: u64, events_max_bytes: u64,
    // counters
    n_events: u64, n_frames: u64, n_heartbeat_frames: u64, n_parse_err: u64, n_dup: u64, n_would_send: u64, submit_attempts: u64, broadcast_count: u64,
    n_review: u64, chain_actions: BTreeMap<String, u64>, overlay_resets: BTreeMap<String, u64>, kinds: BTreeMap<u8, u64>, dirty_totals: [u64; 4],
    reject_total: BTreeMap<String, u64>, win: Window, total_gross_wei: u128,
    quarantine: Vec<u64>, n_control: u64, control_gross_wei: u128, n_quarantined: u64,
    executor: [u8; 20], max_block_slack: u64, safety_margin_bps: u128, n_sim_revert: u64, n_neg_net: u64, n_exec_events: u64, n_cold_events: u64, rpc_cold: Arc<RpcClient>, code_cache: CodeCache, recent: VecDeque<RecentEv>, forensic_tx: Sender<ForensicReq>, forensics_sent: u32, forensics_max: u32,
}
#[derive(Default)]
struct Window { start_wall_ns: u64, events: u64, would_send: u64, gross_wei: u128, review: u64, control: u64, control_gross_wei: u128, quarantined: u64, rejects: BTreeMap<String, u64>, seg: BTreeMap<&'static str, Vec<u64>>, cold_events: u64, warm_events: u64, executed_events: u64 }
impl Window { fn push(&mut self, k: &'static str, v: u64) { self.seg.entry(k).or_default().push(v); } }

fn new_overlay_db(e: &Engine) -> CacheDB<LiveDb> { CacheDB::new(LiveDb::new(e.rpc_cold.clone(), e.read_block.clone(), e.cold.clone(), e.cold_wait_ms, e.strict.clone(), e.code_cache.clone())) }
const ARBOS_STATE: [u8; 20] = [0xa4, 0xb0, 0x5f, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff];
macro_rules! run_tx { ($db:expr, $tx:expr, $benv:expr, $insp:expr) => {{
    let mut ctx = Context::mainnet();
    ctx.cfg.spec = SpecId::OSAKA; ctx.cfg.chain_id = stage_a::CHAIN_ID; ctx.cfg.tx_gas_limit_cap = Some(u64::MAX);
    ctx.cfg.disable_nonce_check = true; ctx.cfg.disable_balance_check = true; ctx.cfg.disable_base_fee = true; ctx.cfg.disable_block_gas_limit = true; ctx.cfg.disable_priority_fee_check = true; ctx.cfg.disable_fee_charge = true;
    ctx.cfg.disable_eip7623 = true;   // v2: Arbitrum has no EIP-7623 calldata floor (live run rejected valid on-chain txs with GasFloorMoreThanGasLimit)
    let mut evm = ctx.with_block($benv.clone()).with_db($db).build_mainnet_with_inspector($insp);
    evm.inspect_tx($tx).map_err(|e| format!("{:?}", e))
}}; }

/// tx.gasprice must be the EFFECTIVE price min(maxFee, baseFee + maxPriorityFee) (this chain pays tips: observed gasPrice 21,439,100 vs baseFee 20,420,000), never the user max fee.
fn sim_tx_env(d: &DecodedTx, basefee: u64, l1_gas: &std::collections::HashMap<String, u64>) -> revm::context::TxEnv {
    let mut t = d.to_revm_tx_env();
    // forensics only: Arbitrum deducts the L1 poster gas (receipt gasUsedForL1) from the gas the EVM may use
    if let Some(l1) = l1_gas.get(&format!("{:#x}", d.tx_hash)) { t.gas_limit = t.gas_limit.saturating_sub(*l1); }
    let _ = basefee; t.gas_priority_fee = d.max_priority_fee; t   // revm computes effective = min(maxFee, block.basefee + maxPriorityFee); legacy/2930 keep gasPrice
}
struct TxRes { hash: String, ok: bool, gas: u64, pool_logs: u32 }
#[derive(Default)]
struct BlockExec { per_tx: Vec<TxRes>, dirty_hit: Vec<[u8; 20]>, first_writer: Option<String>, apply_err: Option<String>, probe_rounds: u32 }
fn probe_collect(db: &CacheDB<LiveDb>, txs: &[DecodedTx], block: u64, basefee: u64, benv: &BlockEnv, cold: &ColdStats, l1g: &std::collections::HashMap<String, u64>) -> (Vec<Address>, Vec<(Address, U256)>) {
    let mut scratch = CacheDB::new(ProbeDb::new(db));
    for d in txs { let mut insp = ArbPrecompileInspector::new(block, stage_a::CHAIN_ID, basefee); if let Ok(rs) = run_tx!(&mut scratch, sim_tx_env(d, basefee, l1g), benv, &mut insp) { revm::DatabaseCommit::commit(&mut scratch, rs.state); } }
    cold.probe_runs.fetch_add(1, AO::Relaxed);
    let p = scratch.db; (p.miss_accounts.into_inner().into_iter().collect(), p.miss_slots.into_inner().into_iter().collect())
}
/// Execute a whole block on the overlay. Misses are deferred (strict mode); on a miss the REMAINING txs are probed together (fixpoint rounds), everything missing is batch-fetched, then execution resumes.
fn exec_block(db: &mut CacheDB<LiveDb>, txs: &[DecodedTx], block: u64, benv: &BlockEnv, basefee: u64, tracker: &mut DirtyTracker, watched: &HashSet<Addr20>, cold: &ColdStats, l1g: &std::collections::HashMap<String, u64>) -> BlockExec {
    let mut out = BlockExec::default(); let strict = db.db.strict.clone(); strict.store(true, AO::SeqCst);
    let mut k = 0usize; let mut serial = false; let mut attempts = 0u32;
    'blk: while k < txs.len() {
        let d = &txs[k]; let mut insp = ArbPrecompileInspector::new(block, stage_a::CHAIN_ID, basefee);
        match run_tx!(&mut *db, sim_tx_env(d, basefee, l1g), benv, &mut insp) {
            Ok(rs) => {
                if insp.has_unsupported_precompile { out.apply_err = Some(format!("unsupported_arb_precompile:{:?}", insp.unsupported_calls.first())); break 'blk; }
                if insp.has_unsupported_opcode { out.apply_err = Some(format!("unsupported_opcode:{:?}", insp.unsupported_opcodes.first())); break 'blk; }
                let w = written_accounts(&rs.state);
                for a in &w { if watched.contains(a) { out.dirty_hit.push(*a); } }
                if tracker.record_tx_writes(&w) && out.first_writer.is_none() { out.first_writer = Some(format!("{:#x}", d.tx_hash)); }
                let pool_logs = rs.result.logs().iter().filter(|l| watched.contains(&l.address.0 .0)).count() as u32;
                out.per_tx.push(TxRes { hash: format!("{:#x}", d.tx_hash), ok: rs.result.is_success(), gas: rs.result.tx_gas_used(), pool_logs });
                revm::DatabaseCommit::commit(&mut *db, rs.state);
                k += 1; attempts = 0; if serial { strict.store(true, AO::SeqCst); serial = false; }
            }
            Err(er) if er.contains(g2_live::DEFER_MSG) => {
                attempts += 1; if attempts > 12 { out.apply_err = Some("miss_discovery_not_converging".into()); break 'blk; }
                let t_probe = Instant::now(); let ns_before = cold.ns.load(AO::Relaxed); let mut guard = 0u32;
                loop {
                    let (ma, ms) = probe_collect(&*db, &txs[k..], block, basefee, benv, cold, l1g);
                    if ma.is_empty() && ms.is_empty() { break; }
                    guard += 1; out.probe_rounds += 1; cold.probe_rounds.fetch_add(1, AO::Relaxed);
                    if guard > 96 { strict.store(false, AO::SeqCst); serial = true; break; }   // pathological tx: give up batching, fetch serially (correctness first)
                    if let Err(fe) = g2_live::fill_missing(db, &ma, &ms) { out.apply_err = Some(format!("cold_fetch_failed:{}", fe)); break 'blk; }
                }
                let fetched = cold.ns.load(AO::Relaxed).saturating_sub(ns_before);
                cold.ns.fetch_add((t_probe.elapsed().as_nanos() as u64).saturating_sub(fetched), AO::Relaxed);
            }
            Err(er) => { out.apply_err = Some(er.chars().take(160).collect()); break 'blk; }
        }
    }
    strict.store(false, AO::SeqCst); out
}

struct RecentEv { block: u64, seq: u64, ts: u64, basefee: u64, gas_limit: u64, l1_block: Option<u64>, raw_txs: Vec<Vec<u8>>, pred: Vec<(Addr20, U256, Option<U256>)>, sim_ok: String }
struct ForensicReq { block: u64, seq: u64, ts: u64, basefee: u64, gas_limit: u64, l1_block: Option<u64>, raw_txs: Vec<Vec<u8>>, pred: Vec<(Addr20, U256, Option<U256>)>, sim_ok: String }
fn benv_for(block_number_for_evm: u64, ts: u64, gas_limit: u64, basefee: u64) -> BlockEnv {
    BlockEnv { number: AU256::from(block_number_for_evm), timestamp: AU256::from(ts), gas_limit, basefee, prevrandao: Some(alloy_primitives::B256::from(AU256::from(1u64))), ..Default::default() }
}
/// DIFF forensics: replay ONE block on a FRESH overlay read from the node at block-1 and compare with the node's end-of-block state and receipts.
/// Distinguishes "carried overlay drift" (single-block replay matches the node) from "execution semantics" (it does not; per-tx status/gas/log comparison pinpoints the tx).
fn forensic_main(rpc: Arc<RpcClient>, rx: Receiver<ForensicReq>, sh: Arc<Shared>, wd: PathBuf, wait_ms: u64, watched: Arc<HashSet<Addr20>>) {
    let dir = wd.join("forensics"); let _ = std::fs::DirBuilder::new().mode(0o700).create(&dir);
    while let Ok(req) = rx.recv() {
        let slots: Vec<(Addr20, U256)> = req.pred.iter().map(|(a, s, _)| (*a, *s)).collect();
        let t0 = Instant::now();
        let deadline = Instant::now() + Duration::from_secs(30);
        while rpc.block_by_number(req.block).ok().flatten().is_none() { if Instant::now() > deadline || sh.stop.load(AO::Relaxed) { break; } std::thread::sleep(Duration::from_millis(50)); }
        let node = |tag: u64| -> Vec<Option<U256>> { slots.iter().map(|(a, s)| rpc.storage_at(Address::from(*a), *s, tag).ok()).collect() };
        let (node_end, node_start) = (node(req.block), node(req.block.saturating_sub(1)));
        let receipts = rpc.call("eth_getBlockReceipts", json!([format!("0x{:x}", req.block)])).ok();
        let mut chain: HashMap<String, Value> = HashMap::new();
        if let Some(Value::Array(a)) = &receipts { for r in a { if let Some(h) = r.get("transactionHash").and_then(Value::as_str) {
            let pl = r.get("logs").and_then(Value::as_array).map(|ls| ls.iter().filter(|l| l.get("address").and_then(Value::as_str).map(|x| addr_of(x).map_or(false, |a| watched.contains(&a))).unwrap_or(false)).count()).unwrap_or(0);
            chain.insert(h.to_lowercase(), json!({"status": r.get("status"), "gasUsed": r.get("gasUsed"), "gasUsedForL1": r.get("gasUsedForL1"), "pool_logs": pl, "index": r.get("transactionIndex")}));
        } } }
        let hdr = rpc.block_by_number(req.block).ok().flatten();
        let basefee_f = hdr.as_ref().and_then(|h| h.get("baseFeePerGas")).and_then(|v| g2_live::hex_u64(v).ok()).unwrap_or(req.basefee);
        let gaslim_f = hdr.as_ref().and_then(|h| h.get("gasLimit")).and_then(|v| g2_live::hex_u64(v).ok()).unwrap_or(req.gas_limit);
        let mut txs = Vec::new(); for raw in &req.raw_txs { if let Ok(d) = decode_and_recover_tx(raw) { txs.push(d); } }
        let mut variants = Vec::new(); let mut first_capture: Vec<Value> = Vec::new(); let mut matched_variant: Option<String> = None;
        let mut modes: Vec<(&str, u64, bool)> = vec![("number=L2", req.block, false)]; if let Some(l1) = req.l1_block { modes.push(("number=L1", l1, false)); }
        let mut l1map: HashMap<String, u64> = HashMap::new(); for (h, c) in &chain { if let Some(g) = c.get("gasUsedForL1").and_then(Value::as_str).and_then(|s| u64::from_str_radix(s.trim_start_matches("0x"), 16).ok()) { l1map.insert(h.clone(), g); } }
        if !l1map.is_empty() { modes.push(("gas=txgas-gasUsedForL1(receipt)", req.block, true)); }
        for (vi, (name, num, use_l1)) in modes.iter().enumerate() {
            let st = Arc::new(ColdStats::default()); st.capture_start(); let rb = Arc::new(AtomicU64::new(req.block.saturating_sub(1)));
            let mut db = CacheDB::new(LiveDb::new(rpc.clone(), rb, st.clone(), wait_ms, Arc::new(AtomicBool::new(false)), Default::default()));
            let benv = benv_for(*num, req.ts, gaslim_f, basefee_f); let mut tr = DirtyTracker::new(watched.iter().copied());
            let empty: HashMap<String, u64> = HashMap::new(); let ex = exec_block(&mut db, &txs, req.block, &benv, basefee_f, &mut tr, &watched, &st, if *use_l1 { &l1map } else { &empty });
            let sim: Vec<Option<U256>> = slots.iter().map(|(a, s)| read_slot(&mut db, *a, *s).ok()).collect();
            let all_match = sim.iter().zip(node_end.iter()).all(|(a, b)| a.is_some() && a == b);
            if all_match && matched_variant.is_none() { matched_variant = Some(name.to_string()); }
            let per_tx: Vec<Value> = ex.per_tx.iter().enumerate().map(|(i, t)| { let c = chain.get(&t.hash.to_lowercase()); json!({"i": i, "hash": t.hash, "sim_ok": t.ok, "sim_gas": t.gas, "sim_pool_logs": t.pool_logs, "chain": c,
                "status_mismatch": c.and_then(|c| c["status"].as_str()).map(|s| (s == "0x1") != t.ok), "pool_log_mismatch": c.map(|c| c["pool_logs"].as_u64().unwrap_or(0) as u32 != t.pool_logs)}) }).collect();
            let first_bad = per_tx.iter().find(|t| t["status_mismatch"] == json!(true) || t["pool_log_mismatch"] == json!(true)).map(|t| t["i"].clone());
            if vi == 0 { first_capture = st.capture_take().iter().map(|c| json!({"addr": format!("{:#x}", c.addr), "slot": c.slot.map(|s| format!("{:#x}", s)), "value": c.value})).collect(); }
            variants.push(json!({"variant": name, "single_block_slots": sim.iter().map(|x| x.map(|v| format!("{:#x}", v))).collect::<Vec<_>>(), "matches_node_end": all_match, "apply_err": ex.apply_err, "probe_rounds": ex.probe_rounds, "first_mismatching_tx": first_bad, "per_tx": per_tx}));
            if all_match { break; }
        }
        let f = |v: &Vec<Option<U256>>| v.iter().map(|x| x.map(|y| format!("{:#x}", y))).collect::<Vec<_>>();
        let single_ok = matched_variant.is_some();
        let verdict = if single_ok { if matched_variant.as_deref() == Some("number=L2") { "CARRIED_OVERLAY_DRIFT: single-block replay from node state at block-1 reproduces the node end-state; the error came from earlier blocks/cache, not this block's execution semantics" } else { if matched_variant.as_deref() == Some("number=L1") { "SEMANTICS: NUMBER opcode must be the L1 block number (replay matched only with number=L1)" } else { "SEMANTICS: tx gas available to the EVM must exclude the L1 poster gas (replay matched only with gas=txgas-gasUsedForL1)" } } } else { "EXECUTION_SEMANTICS_DIFF: even a fresh single-block replay differs from the node; see first_mismatching_tx / per-tx status, gas and pool-log comparison" };
        let rec = json!({"block": req.block, "seq": req.seq, "verdict": verdict, "matched_variant": matched_variant, "event_pred_slots_carried_overlay": req.pred.iter().map(|x| x.2.map(|v| format!("{:#x}", v))).collect::<Vec<_>>(), "event_pred_slot_keys": req.pred.iter().map(|x| format!("0x{}:{:#x}", hex::encode(x.0), x.1)).collect::<Vec<_>>(), "node_start_slots": f(&node_start), "node_end_slots": f(&node_end),
            "event_sim_tx_ok": req.sim_ok, "n_txs": req.raw_txs.len(), "receipts_available": receipts.is_some(), "variants": variants, "reads_at_block_minus_1": first_capture,
            "raw_txs": req.raw_txs.iter().map(|r| format!("0x{}", hex::encode(r))).collect::<Vec<_>>(), "env": {"ts": req.ts, "basefee_used_node_header": basefee_f, "event_basefee": req.basefee, "gas_limit_used": gaslim_f, "l1_block": req.l1_block}, "elapsed_ms": t0.elapsed().as_millis() as u64});
        let _ = g2_live::write_unique_json(&dir, req.block, &rec.to_string());   // append-only: a second DIFF of the same block gets a new file name
        sh.forensics_done.fetch_add(1, AO::Relaxed);
    }
}

struct SimOut { ok: bool, gas_used: u64, profit: Option<U256>, revert: String, rounds: u32, ns: u64 }
/// Execute the exact candidate calldata against the REAL deployed ArbExecutorV3 and live pools/tokens/Morpho state in REVM (overlay state; nothing is committed).
/// caller = the executor's owner (slot 0), so owner-gated paths behave as in production. Misses are discovered by ProbeDb rounds and batch-fetched.
fn simulate_candidate(db: &mut CacheDB<LiveDb>, cold: &ColdStats, exec: [u8; 20], calldata: &[u8], block: u64, ts: u64, gas_limit_blk: u64, basefee: u64) -> Result<SimOut, String> {
    let t0 = Instant::now(); let ea = Address::from(exec);
    RevmDatabase::basic(db, ea).map_err(|e| e.to_string())?;
    let slot0 = RevmDatabase::storage(db, ea, AU256::ZERO).map_err(|e| e.to_string())?;
    let owner = { let b = slot0.to_be_bytes::<32>(); let mut o = [0u8; 20]; o.copy_from_slice(&b[12..]); o };
    if owner == [0u8; 20] { return Err("executor_owner_unreadable_or_not_deployed".into()); }
    let benv = benv_for(block, ts, gas_limit_blk, basefee);
    let tx = revm::context::TxEnv { caller: Address::from(owner), kind: revm::primitives::TxKind::Call(ea), data: calldata.to_vec().into(), gas_limit: 8_000_000, gas_price: basefee as u128, chain_id: Some(stage_a::CHAIN_ID), ..Default::default() };
    let mut rounds = 0u32;
    loop {
        let (res, ma, ms) = {
            let mut scratch = CacheDB::new(ProbeDb::new(&*db)); let mut insp = ArbPrecompileInspector::new(block, stage_a::CHAIN_ID, basefee);
            let r = run_tx!(&mut scratch, tx.clone(), benv, &mut insp); cold.probe_runs.fetch_add(1, AO::Relaxed);
            let p = scratch.db; (r, p.miss_accounts.into_inner().into_iter().collect::<Vec<_>>(), p.miss_slots.into_inner().into_iter().collect::<Vec<_>>())
        };
        if ma.is_empty() && ms.is_empty() {
            let rs = res?;
            return Ok(match rs.result {
                revm::context_interface::result::ExecutionResult::Success { .. } => {
                    let profit = rs.result.logs().iter().find(|l| l.address == ea && l.topics().first().map(|t| t.0 == g2_calldata::arb_executed_topic()).unwrap_or(false)).and_then(|l| g2_calldata::parse_arb_executed(&g2_calldata::arb_executed_topic(), &l.data.data));
                    SimOut { ok: profit.is_some(), gas_used: rs.result.tx_gas_used(), profit, revert: if profit.is_none() { "no_ArbExecutedN_event".into() } else { String::new() }, rounds, ns: ns(t0) }
                }
                revm::context_interface::result::ExecutionResult::Revert { ref output, .. } => SimOut { ok: false, gas_used: rs.result.tx_gas_used(), profit: None, revert: g2_calldata::decode_revert(output), rounds, ns: ns(t0) },
                ref other => SimOut { ok: false, gas_used: 0, profit: None, revert: format!("halt:{:?}", other).chars().take(80).collect(), rounds, ns: ns(t0) },
            });
        }
        rounds += 1; if rounds > 96 { return Err("sim_not_converging".into()); }
        g2_live::fill_missing(db, &ma, &ms)?;
    }
}
static WJOURNAL: std::sync::OnceLock<Mutex<std::fs::File>> = std::sync::OnceLock::new();
fn wjournal(v: &Value) { if let Some(m) = WJOURNAL.get() { let mut f = m.lock().unwrap_or_else(|e| e.into_inner()); let _ = writeln!(f, "{}", v); let _ = f.flush(); } }

/// universe state source over the full-execution REVM overlay: hits come from the carried overlay (post-execution values), misses are batch-fetched from the node at the overlay's read block (parent of the executing block)
struct OverlaySource<'a> { db: &'a mut CacheDB<LiveDb> }
impl<'a> uv::StateSource for OverlaySource<'a> {
    fn read(&mut self, keys: &[(Addr20, U256)]) -> Result<Vec<U256>, String> {
        let mut ma: Vec<Address> = Vec::new(); let mut ms: Vec<(Address, U256)> = Vec::new();
        for (a, k) in keys { let ad = Address::from(*a);
            match self.db.cache.accounts.get(&ad) {
                Some(acc) => { if !acc.storage.contains_key(k) && !matches!(acc.account_state, revm::database::AccountState::StorageCleared | revm::database::AccountState::NotExisting) { ms.push((ad, *k)); } }
                None => { if !ma.contains(&ad) { ma.push(ad); } ms.push((ad, *k)); } } }
        if !ma.is_empty() || !ms.is_empty() { g2_live::fill_missing(self.db, &ma, &ms)?; }
        Ok(keys.iter().map(|(a, k)| self.db.cache.accounts.get(&Address::from(*a)).and_then(|acc| acc.storage.get(k).copied()).unwrap_or(U256::ZERO)).collect())
    }
}
/// universe state source over the node RPC pinned to ONE block (EIP-1898 hash selector): one round = one logical batch, split in chunks of <=256 sent in parallel
struct RpcSource<'a> { rpc: &'a RpcClient, sel: Value, round_ns: Vec<u64> }
impl<'a> RpcSource<'a> { fn new(rpc: &'a RpcClient, sel: Value) -> Self { Self { rpc, sel, round_ns: Vec::new() } } }
impl<'a> uv::StateSource for RpcSource<'a> {
    fn read(&mut self, keys: &[(Addr20, U256)]) -> Result<Vec<U256>, String> {
        let t = Instant::now();
        let calls: Vec<(&str, Value)> = keys.iter().map(|(a, k)| ("eth_getStorageAt", json!([format!("0x{}", hex::encode(a)), format!("0x{:064x}", k), self.sel.clone()]))).collect();
        let one = |rpc: &RpcClient, c: &[(&str, Value)]| -> Result<Vec<Value>, String> { rpc.call_batch(c).map_err(|e| e.to_string())?.into_iter().collect::<Result<Vec<_>, _>>().map_err(|e| e.to_string()) };
        let parts: Vec<Result<Vec<Value>, String>> = if calls.len() <= 256 { vec![one(self.rpc, &calls)] } else {
            let rpc = self.rpc; std::thread::scope(|sc| { let hs: Vec<_> = calls.chunks(256).map(|c| sc.spawn(move || one(rpc, c))).collect(); hs.into_iter().map(|h| h.join().unwrap_or_else(|_| Err("fetch_thread_panic".into()))).collect() }) };
        let mut out = Vec::with_capacity(keys.len());
        for p in parts { for v in p? { let st = v.as_str().ok_or("slot_not_string")?; let t = st.strip_prefix("0x").ok_or("slot_no_0x")?; if t.len() > 64 || !t.bytes().all(|c| c.is_ascii_hexdigit()) { return Err("slot_bad_word".into()); } out.push(if t.is_empty() { U256::ZERO } else { U256::from_str_radix(t, 16).map_err(|e| e.to_string())? }); } }
        if out.len() != keys.len() { return Err("short_batch".into()); }
        self.round_ns.push(ns(t)); Ok(out)
    }
}

fn read_slot(db: &mut CacheDB<LiveDb>, addr: [u8; 20], slot: U256) -> Result<U256, String> {
    let a = Address::from(addr); let k = slot;
    if let Some(acc) = db.cache.accounts.get(&a) { if let Some(v) = acc.storage.get(&k) { return Ok(*v); } }
    RevmDatabase::basic(db, a).map_err(|e| e.to_string())?;
    RevmDatabase::storage(db, a, k).map_err(|e| e.to_string())
}
fn cached_slot(db: &CacheDB<LiveDb>, addr: [u8; 20], slot: U256) -> Option<U256> { db.cache.accounts.get(&Address::from(addr)).and_then(|a| a.storage.get(&slot)).copied() }

/// run-wide tax-gate counters (summary.json `tax_gate`): spot-profitable cycles stopped by the gate, per token
static TAX_GATE: Mutex<(u64, u64, std::collections::BTreeMap<String, u64>)> = Mutex::new((0, 0, std::collections::BTreeMap::new()));
fn tax_gate_account(d: &Disc, cycles: usize, pools: &std::collections::BTreeMap<String, usize>) {
    if cycles == 0 { return; } let mut g = TAX_GATE.lock().unwrap_or_else(|e| e.into_inner()); g.0 += cycles as u64; g.1 += 1;
    for (ph, n) in pools { if let Some(p) = d.uni.pools.iter().find(|p| p.id.to_hex().eq_ignore_ascii_case(ph)) { if let Some(r) = &p.tax_block { *g.2.entry(r.clone()).or_insert(0) += *n as u64; } } }
}
fn tax_gate_json() -> Value { let g = TAX_GATE.lock().unwrap_or_else(|e| e.into_inner()); json!({"cycles_blocked": g.0, "searches_with_blocked_cycles": g.1, "blocked_cycle_pool_hits_by_gate_reason": g.2}) }
fn disc_run_universe(d: &mut Disc, us: &uv::UniState, block: u64, touched: &[PoolId]) -> DiscOut {
    let t_b = Instant::now();
    d.input.touched_pools = touched.to_vec(); d.input.pool_states = us.states.clone(); d.input.tick_windows = us.windows.clone();
    d.input.chain_head_block = block; d.input.epoch = d.epoch;
    d.svc.graph.write().unwrap().bind_epoch(d.epoch, block);
    let build_ns = ns(t_b);
    d.input.audit_only = false;
    let t_s = Instant::now();
    let res = d.svc.search(&d.input, &d.limits);
    let search_ns = ns(t_s);
    let st = &res.stats;
    let stats = json!({"touched_count": st.touched_count, "pools_with_state": us.states.len(), "pools_unknown": us.unknown.len(), "cycles_enumerated": st.cycles_enumerated, "cycles_quoted": st.cycles_quoted, "candidates_found": st.candidates_found, "quote_points_used": st.quote_points_used, "quote_failure_count": st.quote_failure_count, "unknown_state_count": st.unknown_state_count, "unsupported_quote_count": st.unsupported_quote_count, "truncated": st.truncated, "deadline_hit": st.deadline_hit, "quote_point_cap_hit": st.quote_point_cap_hit, "touched_pool_cap_hit": st.touched_pool_cap_hit, "engine_duration_micros": st.duration_micros, "cycles_tax_blocked": st.cycles_tax_blocked, "tax_blocked_pools": st.tax_blocked_pools});
    tax_gate_account(d, st.cycles_tax_blocked, &st.tax_blocked_pools);
    let status = format!("{:?}", res.status);
    let n = res.candidates.len();
    // Truncated = the enumeration/quote budget ended with partial coverage; candidates that WERE fully quoted stay valid (recorded as truncated), they are not discarded.
    let best = if matches!(res.status, SearchStatus::Success | SearchStatus::Truncated) { res.candidates.iter().max_by_key(|c| c.gross_profit_wei).map(|c| (c.legs.clone(), c.amount_in_wei, c.amount_out_wei, c.gross_profit_wei)) } else { None };
    let diag = if best.is_none() && res.status == SearchStatus::Unknown && !touched.is_empty() { let g = d.svc.graph.read().unwrap(); Some(uv::diagnose_quotes(&g, touched, &d.input.pool_states, &d.input.tick_windows, d.input.v2_fee_table.as_ref(), true)) } else { None };
    DiscOut { status, reason: res.rejection_reason.unwrap_or_default(), build_ns, search_ns, stats, best, all_candidates: n, diag }
}

// ------------------------------------------------------------------------------------------------ shared candidate pipeline (used by BOTH paths: full execution and nodestate)
// Identical code on identical state must give identical candidates: this function is the single place where universe state becomes a would-send.
struct PipeIn<'a> { us: &'a uv::UniState, block: u64, ts: u64, basefee: u64, gas_limit: u64, touched: &'a [PoolId], max_block_slack: u64, safety_margin_bps: u128, min_profit: u128, quarantine: &'a [u64], fake_sim: bool, trig: String }
#[derive(Default)]
struct PipeOut { gate_fail: Option<String>, gross_out: Option<u128>, stage_out: Option<Result<Value, String>>, cycle_found: bool, sim_reverted: bool, neg_net: bool, cand_mono_ns: Option<u64>, search_end_mono_ns: u64 }
fn leg_specs(disc: &Disc, legs: &[rh_discovery::CycleLeg], outs: &[U256]) -> Option<Vec<LegSpec>> {
    let min_sqrt = U256::from(4295128740u64); let max_sqrt = U256::from_str_radix("1461446703485210103287273052203988822378723970341", 10).ok()?;
    let hc = |x: U256| x - x * U256::from(LEG_MIN_OUT_HAIRCUT_BPS) / U256::from(10_000u32);
    let mut v = Vec::with_capacity(legs.len());
    for (l, out) in legs.iter().zip(outs) {
        let p = &disc.uni.pools[*disc.idx.get(&l.pool_id)?];
        let (venue, pool, pool_key, sqrt_limit) = match p.kind {
            uv::Kind::V2 => (g2_calldata::VENUE_V2, p.addr, g2_calldata::v2_pool_key(p.fee_bps?), U256::ZERO),
            uv::Kind::V3 => (g2_calldata::VENUE_V3, p.addr, vec![], if l.zero_for_one { min_sqrt } else { max_sqrt }),
            uv::Kind::V4 => (g2_calldata::VENUE_V4, [0u8; 20], uv::v4_pool_key_bytes(p.v4.as_ref()?), if l.zero_for_one { min_sqrt } else { max_sqrt }),
        };
        v.push(LegSpec { venue, pool, pool_key, token_in: l.token_in, token_out: l.token_out, zero_for_one: l.zero_for_one, sqrt_limit, min_out: hc(*out) });
    }
    Some(v)
}
fn run_candidate_pipeline(disc: &mut Disc, p: &PipeIn, rec: &mut Value, sim: &mut dyn FnMut(&[u8]) -> Result<SimOut, String>, stage: &mut dyn FnMut(Vec<u8>, u128, u64, u128, Instant) -> Result<Value, String>) -> PipeOut {
    let mut po = PipeOut::default();
    let (block, ts, basefee) = (p.block, p.ts, p.basefee);
    let pipeline_start = Instant::now();
    let out = disc_run_universe(disc, p.us, block, p.touched);
    po.search_end_mono_ns = mono_ns();
    let mut disc_info = json!({"status": out.status, "reason": out.reason, "build_ns": out.build_ns, "search_ns": out.search_ns, "stats": out.stats, "candidates": out.all_candidates});
    match &out.best {
        None => { po.gate_fail = Some(match &out.diag { Some(h) => { disc_info["unknown_breakdown"] = json!(h); format!("discovery_unknown:{}", uv::dominant(h)) } None => format!("discovery_{}", out.status.to_lowercase()) }); }
        Some((legs, amt_in, amt_out, profit)) => {
            po.cycle_found = true;
            let weth = rh_core::types::WETH_ADDR;
            let tax_viol = legs.iter().any(|l| disc.input.blocked_pools.contains(&l.pool_id));
            let supported = (2..=4).contains(&legs.len()) && legs[0].token_in == weth && legs[legs.len() - 1].token_out == weth && legs.iter().all(|l| disc.idx.contains_key(&l.pool_id));
            let legs_elig: Vec<bool> = legs.iter().map(|l| disc.idx.get(&l.pool_id).map_or(false, |i| disc.uni.pools[*i].eligible)).collect(); rec["legs_eligible"] = json!(legs_elig); rec["all_legs_eligible"] = json!(legs_elig.iter().all(|x| *x));
            disc_info["legs"] = legs_json(legs); disc_info["amount_in_wei"] = json!(amt_in.to_string()); disc_info["amount_out_wei"] = json!(amt_out.to_string()); disc_info["gross_profit_wei"] = json!(profit.to_string());
            if tax_viol { po.gate_fail = Some("tax_gate_violation_candidate_through_blocked_pool".into()); }
            else if !supported { po.gate_fail = Some("discovered_cycle_shape_unsupported_by_executor_calldata".into()); }
            else {
                let t_abi = Instant::now(); let edges = edges_of(legs);
                // per-leg exact outputs (prefix quotes) -> per-leg minOut
                let mut outs: Vec<U256> = Vec::with_capacity(legs.len()); let mut quote_ok = true;
                { let g = disc.svc.graph.read().unwrap();
                  for i in 0..legs.len() - 1 { match quote_multi_leg_with_mode(&edges[..=i], *amt_in, &g, &disc.input.pool_states, &disc.input.tick_windows, disc.input.v2_fee_table.as_ref(), true).ok() { Some(o) => outs.push(o), None => { quote_ok = false; break; } } } }
                outs.push(*amt_out);
                let specs = if quote_ok { leg_specs(disc, legs, &outs) } else { None };
                disc_info["abi_ns"] = json!(ns(t_abi));
                let cand_instant = Instant::now(); po.cand_mono_ns = Some(mono_ns());
                rec["candidate_ready_offset_ns"] = json!(pipeline_start.elapsed().as_nanos() as u64); rec["candidate_ready_mono_ns"] = json!(po.cand_mono_ns);
                match (specs, u128::try_from(*profit).ok()) {
                    (Some(legs_spec), Some(p_local)) => {
                        let (Some(deadline), Some(max_block)) = (g2_calldata::deadline_from_ts(ts), g2_calldata::max_block_number(block, p.max_block_slack)) else { po.gate_fail = Some("unknown_max_block_or_deadline_overflow_or_slack_out_of_range".into()); rec["cycle_found"] = json!(true); rec["discovery"] = disc_info; return po; };
                        let cd0 = g2_calldata::encode_exec_arb_n(&legs_spec, weth, *amt_in, U256::from(1u64), deadline, max_block);
                        // TEST ONLY (--test-fake-exec-sim): loopback mocks have no deployed executor; the fake sim pins gasUsed=260000 and profit=local quote and is labelled in every record.
                        let sim_r = if p.fake_sim { Ok(SimOut { ok: true, gas_used: 260_000, profit: Some(U256::from(p_local)), revert: String::new(), rounds: 0, ns: 0 }) } else { sim(&cd0) };
                        match sim_r {
                            Err(se) => po.gate_fail = Some(format!("exec_sim_error:{}", se)),
                            Ok(s) if !s.ok => { po.sim_reverted = true; rec["exec_sim"] = json!({"ok": false, "revert": s.revert, "gas_used": s.gas_used, "rounds": s.rounds, "ns": s.ns}); po.gate_fail = Some(format!("exec_sim_revert:{}", s.revert)); }
                            Ok(s) => {
                                let sim_profit = s.profit.and_then(|x| u128::try_from(x).ok()).unwrap_or(0);
                                let basis = sim_profit.min(p_local);      // conservative: the smaller of the REVM result on the real contract and the local quote
                                let gas_est = g2_calldata::gas_limit_from_used(s.gas_used);
                                let gas_cost = gas_est as u128 * basefee as u128;       // gasLimit x maxFee (maxFee = base fee, as in Stage A)
                                let margin = basis * p.safety_margin_bps / 10_000;
                                let net = basis as i128 - gas_cost as i128 - margin as i128;
                                rec["exec_sim"] = json!({"ok": true, "source": if p.fake_sim { "TEST_FAKE_NOT_REAL" } else { "REVM_on_real_executor" }, "legs": legs_spec.len(), "gas_used": s.gas_used, "gas_limit_estimate": gas_est, "gas_estimate_source": "REVM_on_real_executor_x1.3", "sim_profit_wei": sim_profit.to_string(), "local_quote_gross_wei": p_local.to_string(), "gross_basis_wei": basis.to_string(), "quote_vs_sim_abs_delta_wei": sim_profit.abs_diff(p_local).to_string(), "gas_cost_wei": gas_cost.to_string(), "safety_margin_wei": margin.to_string(), "estimated_net_profit_wei": net.to_string(), "max_block_number": max_block, "rounds": s.rounds, "ns": s.ns});
                                if net <= p.min_profit as i128 { po.neg_net = true; po.gate_fail = Some(format!("net_not_positive_after_gas_and_margin:{}", net)); }
                                else {
                                    po.gross_out = Some(basis);
                                    let amt_u = u128::try_from(*amt_in).unwrap_or(u128::MAX); let rate = if amt_u > 0 { basis as f64 / amt_u as f64 } else { f64::NAN };
                                    rec["gross_rate_pct"] = json!(rate * 100.0); if rate > 0.01 || rate.is_nan() { rec["review_needed"] = json!(true); }
                                    if p.quarantine.contains(&block) { rec["review_needed"] = json!(true); rec["quarantined_block"] = json!(true); }
                                    rec["est_gross_profit_label"] = json!("estimated gross (min of local quote and REVM on the real executor), NOT verified");
                                    let cd = g2_calldata::encode_exec_arb_n(&legs_spec, weth, *amt_in, U256::from(gas_cost + margin), deadline, max_block);   // minProfit = gas cost + margin: never lands below
                                    po.stage_out = Some(stage(cd, basis, gas_est, margin, cand_instant));
                                }
                            }
                        }
                    }
                    (None, _) => po.gate_fail = Some("leg_specs_unavailable_fee_evidence_or_prefix_quote_failed".into()),
                    _ => po.gate_fail = Some("candidate_fields_missing".into()),
                }
            }
        }
    }
    rec["cycle_found"] = json!(po.cycle_found);
    rec["discovery"] = disc_info;
    po
}
fn written_accounts(state: &revm::state::EvmState) -> Vec<[u8; 20]> {
    let mut v = Vec::new(); for (addr, acct) in state.iter() { if acct.storage.values().any(|s| s.is_changed()) { v.push(addr.0 .0); } } v
}

/// Stage A signing context (synthetic key, budget token over a private UDS, journal). One per path (full execution / nodestate): separate key, socket, lock, journal.
struct Signer {
    worker: stage_a::StageAWorker, token_socket: stage_a::TokenSocket, uds_path: PathBuf, key: SigningKey, eoa: String, boot: String, next_seq: u64, next_nonce: u64,
    journal: std::fs::File, would_send_keys: std::collections::HashSet<String>, would_send_dups: u64, min_profit: u128,
}
impl Signer {
    /// `dir` must exist (0700). Creates intents-unused-in-shadow/, uds/, the synthetic key file and the wallet lock inside it. `journal` is opened by the caller.
    fn new(dir: &Path, key_name: &str, stop_paths: [PathBuf; 3], journal: std::fs::File, min_profit: u128, boot: String) -> anyhow::Result<Self> {
        let intent_dir = dir.join("intents-unused-in-shadow"); make_private_dir(&intent_dir)?;
        let uds_dir = dir.join("uds"); make_private_dir(&uds_dir)?;
        let key_path = dir.join(key_name);
        let eoa = create_synthetic_key_file(&key_path)?;
        let key = read_synthetic_key(&key_path)?;
        let worker = stage_a::StageAWorker::new(stage_a::current_uid(), boot.clone(), 1, 0, stop_paths, intent_dir.clone(), dir.join("wallet.lifecycle.lock"), eoa.clone()).map_err(|e| anyhow::anyhow!("stage_worker_init:{:?}", e))?;
        let token_socket = stage_a::TokenSocket::bind_private(&uds_dir, "budget.sock")?;
        let uds_path = uds_dir.join("budget.sock");
        Ok(Self { worker, token_socket, uds_path, key, eoa, boot, next_seq: 1, next_nonce: 0, journal, would_send_keys: Default::default(), would_send_dups: 0, min_profit })
    }
    /// Stage A to the synthetic signature, then ONE journal line + fdatasync. No intent file, no socket, no submit.
    fn shadow(&mut self, epoch: u64, block: u64, trigger_hash: &str, calldata: Vec<u8>, gross: u128, base_fee: u128, gas_limit: u64, margin_wei: u128, cand: Instant) -> Result<Value, String> {
        let nonce = self.next_nonce; let seq = self.next_seq;
        let max_fee = base_fee; let priority = 0u128;
        let t_a = Instant::now();
        let c = stage_a::Candidate { event_id: format!("{}:{}", block, trigger_hash), route: stage_a::ROUTE_V2_V3.into(), chain_id: stage_a::CHAIN_ID, nonce, value_wei: 0, gas_limit, max_fee_per_gas_wei: max_fee, base_fee_wei: base_fee, priority_fee_per_gas_wei: priority, gross_profit_wei: gross, calldata };
        let cand_sha = c.authorized_sha256().map_err(|e| format!("candidate_auth:{:?}", e))?;
        let now = stage_a::monotonic_ms().map_err(|e| e.to_string())?;
        let token = stage_a::BudgetToken { schema: stage_a::TOKEN_SCHEMA.into(), boot_id: self.boot.clone(), sequence: seq, expires_mono_ms: now.saturating_add(30_000), eoa: self.eoa.clone(), candidate_sha256: cand_sha, chain_id: stage_a::CHAIN_ID, nonce, max_value_wei: 0, gas_limit, max_fee_per_gas_wei: max_fee, base_fee_wei: base_fee, max_priority_fee_per_gas_wei: priority, min_profit_wei: self.min_profit + margin_wei, daily_available_wei: 1_000_000_000_000_000, cumulative_available_wei: 2_000_000_000_000_000, balance_wei: 1_000_000_000_000_000_000, minimum_balance_wei: 400_000_000_000_000 };
        let token_bytes = serde_json::to_vec(&token).map_err(|e| e.to_string())?;
        if token_bytes.len() > stage_a::MAX_TOKEN_BYTES { return Err("token_size_cap".into()); }
        let token_build_ns = ns(t_a);
        let t_u = Instant::now();
        let mut uds = UnixStream::connect(&self.uds_path).map_err(|e| e.to_string())?;
        uds.write_all(&(token_bytes.len() as u32).to_be_bytes()).map_err(|e| e.to_string())?; uds.write_all(&token_bytes).map_err(|e| e.to_string())?; drop(uds);
        let uds_send_ns = ns(t_u);
        let t_acc = Instant::now();
        let accepted = self.worker.accept_token(&self.token_socket, stage_a::monotonic_ms().map_err(|e| e.to_string())?).map_err(|e| format!("token_accept:{:?}", e))?;
        let accept_ns = ns(t_acc);
        self.next_seq = seq + 1;
        let t_b = Instant::now();
        let (fee, permit) = self.worker.begin_candidate(&accepted, &c).map_err(|e| format!("candidate_gate:{:?}", e))?;
        let budget_ns = ns(t_b);
        let t_s = Instant::now();
        let unsigned = encode_eip1559_unsigned_benchmark_payload(stage_a::CHAIN_ID, c.nonce, c.priority_fee_per_gas_wei, c.max_fee_per_gas_wei, c.gas_limit, &INERT_TO, 0, &c.calldata); let digest = keccak256(&unsigned);
        let encode_unsigned_ns = ns(t_s);
        let t_ecdsa = Instant::now();
        let (sig, rid): (Signature, RecoveryId) = self.key.sign_prehash_recoverable(&digest).map_err(|e| e.to_string())?;
        let (sig, rid) = if let Some(low) = sig.normalize_s() { (low, RecoveryId::from_byte(rid.to_byte() ^ 1).ok_or_else(|| "recovery_id_normalization".to_string())?) } else { (sig, rid) };
        let ecdsa_sign_ns = ns(t_ecdsa);
        let t_rec = Instant::now();
        let recovered = VerifyingKey::recover_from_prehash(&digest, &sig, rid).map_err(|e| e.to_string())?;
        if format!("0x{}", hex::encode(recovered_address(&recovered))) != self.eoa { return Err("signed_tx_recovery_mismatch".into()); }
        let recover_ns = ns(t_rec);
        let rr: [u8; 32] = sig.r().to_bytes().into(); let ss: [u8; 32] = sig.s().to_bytes().into();
        let signed = encode_eip1559_signed_benchmark_payload(stage_a::CHAIN_ID, c.nonce, c.priority_fee_per_gas_wei, c.max_fee_per_gas_wei, c.gas_limit, &INERT_TO, 0, &c.calldata, rid.to_byte(), &rr, &ss);
        if signed.first() != Some(&0x02) { return Err("not_eip1559_type2".into()); }
        let sign_ns = ns(t_s);
        let tx = EphemeralTx(signed);
        let tx_sha = format!("{:x}", Sha256::digest(&tx.0));
        // record-only: the journal line holds hashes only (no signed bytes, no calldata bytes)
        let t_j = Instant::now();
        let jline = json!({"event_id": c.event_id, "nonce": nonce, "sequence": seq, "signed_tx_sha256": tx_sha, "calldata_sha256": format!("{:x}", Sha256::digest(&c.calldata)), "fee_wei": fee.fee_wei, "gross_profit_wei": c.gross_profit_wei.to_string(), "epoch": epoch});
        writeln!(self.journal, "{}", jline).map_err(|e| e.to_string())?; self.journal.sync_data().map_err(|e| e.to_string())?;
        let journal_ns = ns(t_j);
        self.worker.check_before_submit().map_err(|e| format!("stop_before_shadow_end:{:?}", e))?;
        let candidate_to_shadow_end_ns = Instant::now().duration_since(cand).as_nanos() as u64;
        let key = format!("{}|{}|{}", c.event_id, epoch, format!("{:x}", Sha256::digest(&c.calldata)));
        self.next_nonce += 1; if !self.would_send_keys.insert(key) { self.would_send_dups += 1; }
        drop(permit);
        Ok(json!({"shadow": true, "would_send": true, "submit_attempts": 0, "broadcast_count": 0, "nonce": nonce, "sequence": seq, "signed_tx_sha256": tx_sha, "signed_tx_bytes": tx.0.len(), "fee_wei": fee.fee_wei,
            "gross_profit_wei": gross.to_string(), "gas_limit_estimated": gas_limit, "gas_estimate_source": "REVM_real_executor_gasUsed_x1.3", "gas_cost_wei": (gas_limit as u128 * base_fee).to_string(), "safety_margin_wei": margin_wei.to_string(), "estimated_net_profit_wei": (gross as i128 - (gas_limit as u128 * base_fee) as i128 - margin_wei as i128).to_string(), "base_fee_wei": base_fee.to_string(), "calldata_sha256": format!("{:x}", Sha256::digest(&c.calldata)), "calldata_bytes": c.calldata.len(),
            "token_build_ns": token_build_ns, "uds_send_ns": uds_send_ns, "uds_accept_ns": accept_ns, "budget_admission_ns": budget_ns,
            "sign_encode_unsigned_ns": encode_unsigned_ns, "sign_ecdsa_ns": ecdsa_sign_ns, "sign_recover_ns": recover_ns, "sign_and_recover_ns": sign_ns,
            "shadow_journal_fdatasync_ns": journal_ns, "candidate_to_shadow_end_ns": candidate_to_shadow_end_ns}))
    }
}

impl Engine {
    fn bump_reset(&mut self, why: &str) { *self.overlay_resets.entry(why.to_string()).or_insert(0) += 1; self.db = None; }

    /// Hash-verified calibration of L2 block = seq + offset. Returns true when `self.offset` is usable.
    fn ensure_offset(&mut self) -> bool {
        if self.offset.is_some() { return true; }
        // 0) the pairing of feed block hashes with the own node's newHeads already proves number - seq (3 consistent hash-matched pairs): no RPC needed
        if self.claimed_offset.is_none() { if let Some(o) = self.hub.as_ref().and_then(|h| h.calibrated_offset()) { self.offset = Some(o); self.offset_source = "hub_pairing"; return true; } }
        if self.last_calib_try.elapsed() < Duration::from_secs(2) { return false; }
        self.last_calib_try = Instant::now();
        // 1) claimed offset: verify with the newest ring entries the node already has
        if let Some(off) = self.claimed_offset {
            for (seq, h) in self.ring.iter().rev().take(10) {
                if let Ok(Some(b)) = self.rpc.block_by_number(seq + off) {
                    if b.get("hash").and_then(Value::as_str).and_then(g2_live::hex_b256) == Some(*h) { self.offset = Some(off); return true; }
                    self.claimed_offset = None; return false; // node has the block but hash differs => claim is wrong
                }
            }
            return false;
        }
        // 2) calibrate from the node head: find which ring seq has the hash of node block h
        let Ok(head) = self.rpc.block_number() else { return false };
        let by_hash: HashMap<[u8; 32], u64> = self.ring.iter().map(|(s, h)| (*h, *s)).collect();
        for h in (head.saturating_sub(6)..=head).rev() {
            if let Ok(Some(b)) = self.rpc.block_by_number(h) {
                if let Some(nh) = b.get("hash").and_then(Value::as_str).and_then(g2_live::hex_b256) { if let Some(seq) = by_hash.get(&nh) { if h >= *seq { self.offset = Some(h - seq); return true; } } }
            }
        }
        false
    }

    fn process_frame(&mut self, fr: LiveRaw) -> Vec<Value> {
        self.n_frames += 1;
        let t_parse = Instant::now();
        let parsed = parse_live_frame_local(&fr.text);
        let parse_ns = ns(t_parse);
        let inter = self.last_recv_mono.map(|l| fr.recv_mono_ns.saturating_sub(l)); self.last_recv_mono = Some(fr.recv_mono_ns);
        let mut out = Vec::new();
        match parsed {
            Err(e) => { self.n_parse_err += 1; self.force_reset = true; out.push(self.finish_simple(&fr, "UNKNOWN", &format!("frame_parse_error:{}", e), json!({}))); }
            Ok(msgs) if msgs.is_empty() => { self.n_heartbeat_frames += 1; }
            Ok(msgs) => { for (i, m) in msgs.iter().enumerate() { out.push(self.process_msg(m, &fr, if i == 0 { parse_ns } else { 0 }, inter)); } }
        }
        out
    }

    fn finish_simple(&mut self, fr: &LiveRaw, outcome: &str, reason: &str, extra: Value) -> Value {
        let mut rec = json!({"t_wall": utc_iso(fr.recv_wall_ns), "outcome": outcome, "reason": reason, "submit_attempts": 0, "broadcast_count": 0, "reader_seq": fr.reader_seq});
        if let (Some(o), Some(e)) = (rec.as_object_mut(), extra.as_object()) { for (k, v) in e { o.insert(k.clone(), v.clone()); } }
        self.account(&rec, None); self.write_event(&rec); rec
    }

    fn account(&mut self, rec: &Value, gross: Option<u128>) {
        self.n_events += 1; self.win.events += 1;
        let outcome = rec["outcome"].as_str().unwrap_or("?"); let reason = rec["reason"].as_str().unwrap_or("");
        if outcome == "SHADOW_WOULD_SEND" && rec["review_needed"] == json!(true) { self.n_quarantined += 1; self.win.quarantined += 1; }   // >1% gross rate or quarantined block: listed separately, NOT in would-send
        else if outcome == "SHADOW_WOULD_SEND" { self.n_would_send += 1; self.win.would_send += 1; if let Some(g) = gross { self.win.gross_wei += g; self.total_gross_wei += g; } }
        else if outcome == "SHADOW_CONTROL_WOULD_SEND" { self.n_control += 1; self.win.control += 1; if let Some(g) = gross { self.win.control_gross_wei += g; self.control_gross_wei += g; } }   // cold/resync expansion: control only
        else { let k = format!("{}|{}", outcome, reason.split(':').next().unwrap_or("")); *self.reject_total.entry(k.clone()).or_insert(0) += 1; *self.win.rejects.entry(k).or_insert(0) += 1; }
    }

    fn write_event(&mut self, rec: &Value) {
        if self.events_bytes >= self.events_max_bytes && rec["outcome"] != "SHADOW_WOULD_SEND" { return; }
        let s = rec.to_string(); self.events_bytes += s.len() as u64 + 1;
        let _ = writeln!(self.events_file, "{}", s); let _ = self.events_file.flush();
    }

    fn process_msg(&mut self, m: &LiveMsg, fr: &LiveRaw, frame_parse_ns: u64, inter_arrival_ns: Option<u64>) -> Value {
        let t_ev = Instant::now();
        let pop_mono = mono_ns();
        let cold0 = self.cold.snap();
        if self.test_delay_ms > 0 { std::thread::sleep(Duration::from_millis(self.test_delay_ms)); }
        *self.kinds.entry(m.kind.unwrap_or(255)).or_insert(0) += 1;
        if let Some(h) = m.block_hash { self.ring.push_back((m.seq, h)); if self.ring.len() > 512 { self.ring.pop_front(); } }
        let mut rec = json!({
            "t_wall": utc_iso(fr.recv_wall_ns), "feed_seq": m.seq, "kind": m.kind, "l1_block": m.l1_block, "hdr_timestamp_s": m.timestamp_s, "block_hash": m.block_hash.map(|h| format!("0x{}", hex::encode(h))),
            "recv_mono_ns": fr.recv_mono_ns, "recv_wall_ns": fr.recv_wall_ns, "inter_arrival_ns": inter_arrival_ns, "reader_seq": fr.reader_seq, "wire_bytes": fr.wire_bytes, "wire_compressed": fr.compressed,
            "ws_recv_to_decoded_ns": fr.decode_mono_ns.saturating_sub(fr.recv_mono_ns), "queue_wait_ns": pop_mono.saturating_sub(fr.decode_mono_ns),
            "upstream_to_us_latency_ms": Value::Null, "upstream_latency_status": "UNKNOWN", "upstream_latency_reason": "frame carries only the second-granular L2 header timestamp (a block-time field, not a sequencer ingress timestamp, different clock domain); no per-frame upstream send time field",
            "frame_parse_ns": frame_parse_ns, "submit_attempts": 0, "broadcast_count": 0, "oracle": "none_live_posthoc_audit_only",
        });
        let r = self.process_msg_inner(m, fr, &mut rec);
        let (outcome, reason, gross) = match r { Ok(x) => x, Err((o, rs)) => (o, rs, None) };
        self.close_event(rec, t_ev, fr, cold0, &outcome, &reason, gross)
    }

    fn process_msg_inner(&mut self, m: &LiveMsg, fr: &LiveRaw, rec: &mut Value) -> Result<(String, String, Option<u128>), (String, String)> {
        macro_rules! done { ($outcome:expr, $reason:expr) => {{ return Err(($outcome.to_string(), $reason.to_string())); }}; }
        if self.sh.fx_quarantined.load(AO::SeqCst) { done!("UNKNOWN", "fullexec_quarantined_after_audit_diff"); }   // the full-execution path disabled itself (audit DIFF streak); nodestate is independent
        let dv = self.sh.diverged_block.swap(0, AO::SeqCst);
        if dv != 0 && self.forensics_sent < self.forensics_max {
            if let Some(r) = self.recent.iter().find(|r| r.block == dv) { self.forensics_sent += 1; rec["forensic_requested"] = json!(dv); let _ = self.forensic_tx.send(ForensicReq { block: r.block, seq: r.seq, ts: r.ts, basefee: r.basefee, gas_limit: r.gas_limit, l1_block: r.l1_block, raw_txs: r.raw_txs.clone(), pred: r.pred.clone(), sim_ok: r.sim_ok.clone() }); }
        }
        if dv != 0 { self.force_reset = true; if self.sh.offset_suspect.swap(false, AO::SeqCst) { self.offset = None; } rec["audit_divergence_reset"] = json!(true); }
        if self.q.take_continuity_lost() { self.force_reset = true; rec["queue_continuity_lost"] = json!(true); }
        if m.decode_error { self.force_reset = true; done!("UNKNOWN", "l2msg_base64_decode_error"); }
        if !m.l2_other_kinds.is_empty() { rec["l2_other_kinds"] = json!(m.l2_other_kinds); }
        if let Some(i) = &m.l2_issue { self.force_reset = true; done!("UNKNOWN", format!("l2_message_issue:{}", i)); }
        let Some(hash) = m.block_hash else { self.force_reset = true; done!("UNKNOWN", "feed_message_without_block_hash") };
        let off_ok = self.ensure_offset(); self.sync_hub_offset();
        if !off_ok { done!("UNKNOWN", "block_offset_unverified"); }
        let block = m.seq + self.offset.unwrap_or(0); rec["block"] = json!(block);
        if self.sh.node_paused.load(AO::SeqCst) { self.force_reset = true; if self.db.is_some() { self.bump_reset("node_paused"); } rec["node_lag_s"] = json!(self.sh.node_lag_s.load(AO::Relaxed)); done!("UNKNOWN", "node_unhealthy_paused"); }
        if let Some(h) = self.chain.head() { if h.number == block && h.hash == hash { self.n_dup += 1; done!("DUPLICATE_FRAME", "same_block_same_hash_ignored"); } }
        let parent = match (self.chain.head(), self.last_hash) { (Some(h), Some(l)) if h.number + 1 == block => l, _ => [0u8; 32] };
        let action = self.chain.on_new_head(block, hash, parent, None); self.last_hash = Some(hash);
        let action_name = format!("{:?}", action).split(|c: char| c == '(' || c == ' ' || c == '{').next().unwrap_or("").to_string();
        *self.chain_actions.entry(action_name.clone()).or_insert(0) += 1;
        rec["chain_action"] = json!(action_name); rec["epoch"] = json!(self.chain.epoch);
        let extend = matches!(action, HeadAction::Extend) && !self.force_reset && self.db.is_some();
        let cap_hit = self.db.as_ref().map(|d| { let s = self.cold.snap(); (s.accounts + s.slots).saturating_sub(self.db_base.accounts + self.db_base.slots) > self.max_cache_entries || d.cache.accounts.len() as u64 > self.max_cache_entries }).unwrap_or(false);
        let mut fresh = false;
        if !extend || cap_hit {
            let why = if self.force_reset { "forced_after_taint_or_divergence" } else if cap_hit { "cache_cap" } else if self.db.is_none() { "no_overlay" } else { "non_extend_head" };
            self.bump_reset(why); self.force_reset = false; fresh = true;
        }
        // read tag = parent block of the block being executed
        self.read_block.store(block.saturating_sub(1), AO::Relaxed);
        let t_resync = Instant::now();
        if self.db.is_none() { self.db = Some(new_overlay_db(self)); self.db_base = self.cold.snap(); fresh = true; }
        if fresh {
            // universe warm-up: ONE batched read (<=256 per chunk) of every universe pool at block-1 into the new overlay (cold reads, counted separately); pools become Known for the new epoch
            let t_w = Instant::now();
            self.us.invalidate_all();
            let (reads, st) = { let db = self.db.as_mut().unwrap(); let mut src = OverlaySource { db }; uv::refresh(&self.uni, &mut src, &self.all_idx, &mut self.us.cache, &self.rcfg) };
            self.us.apply(&self.uni, &reads, &st, block.saturating_sub(1));
            let mut wj = st.to_json(); wj["ns"] = json!(ns(t_w)); wj["path"] = json!("fullexec_resync"); wj["block_read"] = json!(block.saturating_sub(1)); wj["t_wall"] = json!(utc_iso(wall_ns())); wjournal(&wj);
            self.win.push("uni_warmup_ns", ns(t_w)); self.win.push("uni_warmup_rounds", st.rounds as u64);
            if reads.is_empty() { self.force_reset = true; self.db = None; done!("UNKNOWN", &format!("resync_failed:all_pools_unreadable:{:?}", st.failed.first())); }
            for a in self.watched.iter() { self.chain.resync_pool(*a); } self.disc.epoch = self.chain.epoch;
            rec["universe_warmup"] = wj; rec["resync_ns_incl_cold"] = json!(ns(t_resync));
        }
        if !fresh {
            // ArbOS state account drifts (0x6a/0x64 system txs are not executed): re-read every cached slot + balance + nonce of it from the node at block-1, every block
            let t_ar = Instant::now(); let db = self.db.as_mut().unwrap();
            match g2_live::refresh_cached_account(db, Address::from(ARBOS_STATE)) {
                Ok(n) => { rec["arbos_refresh"] = json!({"slots": n, "ns": ns(t_ar)}); }
                Err(er) => { self.force_reset = true; self.db = None; done!("UNKNOWN", &format!("arbos_refresh_failed:{}", er)); }
            }
        }
        // ---- decode txs (alloy decode + ECDSA sender recovery)
        let t_dec = Instant::now();
        let mut txs = Vec::with_capacity(m.raw_txs.len()); let mut taint: Option<String> = None;
        if matches!(m.kind, Some(7) | Some(9) | Some(12)) { taint = Some(format!("unsimulated_state_changing_l1_message_kind_{}", m.kind.unwrap_or(0))); }
        for raw in &m.raw_txs {
            match decode_and_recover_tx(raw) {
                Ok(d) if matches!(d.tx_type, 0 | 1 | 2) => txs.push(d),
                Ok(d) => { taint = Some(format!("unsupported_tx_type_{}", d.tx_type)); break; }
                Err(e) => { taint = Some(format!("tx_decode_error:{}", e)); break; }
            }
        }
        let tx_decode_ns = ns(t_dec); rec["tx_decode_ns"] = json!(tx_decode_ns); rec["n_txs"] = json!(m.raw_txs.len());
        let Some(ts) = m.timestamp_s else { self.force_reset = true; done!("UNKNOWN", "no_header_timestamp") };
        if let Some(t) = taint { self.force_reset = true; done!("UNKNOWN", &t); }
        // ---- apply: incremental REVM over the carried overlay
        let basefee = self.sh.basefee.load(AO::Relaxed);
        if basefee == 0 { self.force_reset = true; done!("UNKNOWN", "basefee_unknown"); }
        let gl = self.sh.block_gas_limit.load(AO::Relaxed); let gas_limit = if gl > 0 { gl } else { 32_000_000 };
        let block_env = benv_for(block, ts, gas_limit, basefee);
        let mut tracker = DirtyTracker::new(self.watched.iter().copied());
        if !fresh { let _ = tracker.take_for_search(); tracker.searches_taken = 0; }
        let cold_before_apply = self.cold.snap(); let t_apply = Instant::now();
        let bx = { let db = self.db.as_mut().unwrap(); exec_block(db, &txs, block, &block_env, basefee, &mut tracker, &self.watched, &self.cold, &Default::default()) };
        let first_writer = bx.first_writer.clone(); let apply_err = bx.apply_err.clone(); let dirty_hit = bx.dirty_hit.clone();
        let sim_ok: String = bx.per_tx.iter().map(|t| if t.ok { '1' } else { '0' }).collect();
        rec["sim_tx_ok"] = json!(sim_ok); rec["sim_gas_total"] = json!(bx.per_tx.iter().map(|t| t.gas).sum::<u64>()); rec["sim_pool_logs"] = json!(bx.per_tx.iter().map(|t| t.pool_logs as u64).sum::<u64>()); rec["probe_rounds"] = json!(bx.probe_rounds);
        let apply_total_ns = ns(t_apply); let cold_apply = self.cold.snap().since(&cold_before_apply);
        rec["apply_total_ns"] = json!(apply_total_ns); rec["apply_cold_ns"] = json!(cold_apply.ns); rec["apply_hot_ns"] = json!(apply_total_ns.saturating_sub(cold_apply.ns));
        if let Some(e) = apply_err { self.force_reset = true; self.db = None; done!("UNKNOWN", &format!("apply_error:{}", e)); }
        // ---- universe: re-read the pools whose storage a tx wrote (post-execution overlay values; misses at block-1), all other pools are unchanged by construction
        let dirty_idx: Vec<usize> = { let mut v: Vec<usize> = dirty_hit.iter().flat_map(|a| self.uni.pools_for_written(a)).collect(); v.sort(); v.dedup(); v };
        if !dirty_idx.is_empty() {
            let t_r = Instant::now();
            let (reads, st) = { let db = self.db.as_mut().unwrap(); let mut src = OverlaySource { db }; uv::refresh(&self.uni, &mut src, &dirty_idx, &mut self.us.cache, &self.rcfg) };
            self.us.apply(&self.uni, &reads, &st, block);
            let mut j = st.to_json(); j["ns"] = json!(ns(t_r)); rec["universe_refresh"] = j; self.win.push("uni_refresh_rounds", st.rounds as u64); self.win.push("uni_refresh_items", st.items); self.win.push("uni_refresh_ns", ns(t_r));
        }
        // ---- dirty set -> search
        let mut gate_fail: Option<String> = None; let mut gross_out: Option<u128> = None; let mut stage_out: Option<Result<Value, String>> = None;
        let tracker_touched = tracker.take_for_search();
        let (search_source, touched) = g2_live::classify_search_source(&dirty_hit, &tracker_touched);
        self.dirty_totals[0] += tracker.txs_seen; self.dirty_totals[1] += tracker.txs_unrelated; self.dirty_totals[2] += tracker.txs_hitting_universe; self.dirty_totals[3] += tracker.searches_taken;
        let touched_idx: Vec<usize> = { let mut v: Vec<usize> = touched.iter().flat_map(|a| self.uni.pools_for_written(a)).collect(); v.sort(); v.dedup(); v };
        let touched_ids: Vec<PoolId> = touched_idx.iter().map(|i| self.uni.pools[*i].id).collect();
        rec["dirty"] = json!({"touched_accounts": touched.len(), "touched_pools": touched_ids.len(), "txs_seen": tracker.txs_seen, "txs_unrelated": tracker.txs_unrelated, "txs_hitting_universe": tracker.txs_hitting_universe, "cold_resync_search": fresh, "search_source": search_source, "dirty_hit_accounts": dirty_hit.iter().map(|a| format!("0x{}", hex::encode(a))).collect::<Vec<_>>(), "first_universe_writer_tx": first_writer});
        if touched_idx.is_empty() { gate_fail = Some("no_search_no_dirty_universe_pool".into()); }
        else if !self.chain.search_eligible(&touched, self.chain.epoch) { gate_fail = Some("state_unknown_pending_resync".into()); }
        else {
            let trig = first_writer.clone().unwrap_or_else(|| "cold_resync".into());
            let pin = PipeIn { us: &self.us, block, ts, basefee, gas_limit, touched: &touched_ids, max_block_slack: self.max_block_slack, safety_margin_bps: self.safety_margin_bps, min_profit: self.args_min_profit, quarantine: &self.quarantine, fake_sim: self.fake_sim, trig: trig.clone() };
            let po = {
                let db = self.db.as_mut().unwrap(); let (cold, executor, signer, epoch) = (&self.cold, self.executor, &mut self.signer, self.chain.epoch);
                run_candidate_pipeline(&mut self.disc, &pin, rec,
                    &mut |cd: &[u8]| simulate_candidate(db, cold, executor, cd, block, ts, gas_limit, basefee),
                    &mut |cd: Vec<u8>, basis: u128, gas_est: u64, margin: u128, cand: Instant| signer.shadow(epoch, block, &trig, cd, basis, basefee as u128, gas_est, margin, cand))
            };
            if po.sim_reverted { self.n_sim_revert += 1; } if po.neg_net { self.n_neg_net += 1; }
            gate_fail = po.gate_fail; gross_out = po.gross_out; stage_out = po.stage_out;
        }
        // ---- post-hoc audit request (never gates): predicted end-of-block pool slots
        // audit keys (<=16 per event): the pools written in this block first, then a rotating cursor over the whole universe so every pool is audited over time
        let pred: Vec<(Addr20, U256, Option<U256>)> = {
            let db = self.db.as_ref().unwrap(); let mut order: Vec<usize> = dirty_idx.iter().copied().take(8).collect(); let n = self.uni.pools.len();
            let mut j = 0usize; while order.len() < 8.min(n) && j < n { let i = (self.audit_cursor + j) % n; if !order.contains(&i) { order.push(i); } j += 1; } self.audit_cursor = (self.audit_cursor + j) % n.max(1);
            order.iter().flat_map(|i| self.uni.pools[*i].state_keys()).take(16).map(|(a, k)| (a, k, cached_slot(db, a, k))).collect() };
        if self.audit_every > 0 && self.n_events % self.audit_every == 0 { let _ = self.audit_tx.send(AuditReq { block, seq: m.seq, feed_hash: hash, pred: pred.clone() }); }
        self.recent.push_back(RecentEv { block, seq: m.seq, ts, basefee, gas_limit, l1_block: m.l1_block, raw_txs: m.raw_txs.clone(), pred, sim_ok: sim_ok.clone() }); if self.recent.len() > 48 { self.recent.pop_front(); }
        match stage_out {
            Some(Ok(mut v)) => { v["search_source"] = json!(search_source); rec["would_send"] = v.clone(); rec["stage_a"] = v; let o = if search_source == "dirty_hit" { "SHADOW_WOULD_SEND" } else { "SHADOW_CONTROL_WOULD_SEND" }; Ok((o.into(), String::new(), gross_out)) }
            Some(Err(e)) => Ok(("FAIL_CLOSED_AT_STAGE_A".into(), e, None)),
            None => { let g = gate_fail.unwrap_or_else(|| "no_candidate".into()); Ok((if g.starts_with("unknown_") { "UNKNOWN" } else { "FAIL_CLOSED_PRE_SIGN" }.into(), g, None)) }
        }
    }

    fn close_event(&mut self, mut rec: Value, t_ev: Instant, fr: &LiveRaw, cold0: ColdSnap, outcome: &str, reason: &str, gross: Option<u128>) -> Value {
        let cold = self.cold.snap().since(&cold0);
        let end_mono = mono_ns();
        let total_recv_to_end = end_mono.saturating_sub(fr.recv_mono_ns);
        rec["outcome"] = json!(outcome); rec["reason"] = json!(reason);
        rec["cold_reads"] = cold.to_json();
        let rt = self.rpc_cold.take_batch_log();
        if !rt.is_empty() { rec["cold_batch_rtt_ns"] = json!(rt.iter().take(48).map(|x| x.1).collect::<Vec<_>>()); rec["cold_batch_items"] = json!(rt.iter().take(48).map(|x| x.0).collect::<Vec<_>>()); for (_, r) in &rt { self.win.push("cold_batch_rtt_ns", *r); } }
        rec["queue_dropped_total"] = json!(self.q.stats().1);
        if rec["sim_tx_ok"].is_string() && rec["n_txs"].as_u64().unwrap_or(0) > 0 { self.win.executed_events += 1; self.n_exec_events += 1; if cold.reads() == 0 { self.win.warm_events += 1; } else { self.n_cold_events += 1; } }
        rec["pop_to_end_ns"] = json!(ns(t_ev)); rec["recv_to_end_ns"] = json!(total_recv_to_end);
        rec["recv_to_end_hot_ns"] = json!(total_recv_to_end.saturating_sub(cold.ns).saturating_sub(self.test_delay_ms * 1_000_000));
        rec["node_head_seen"] = json!(self.sh.node_head.load(AO::Relaxed));
        if cold.reads() > 0 { self.win.cold_events += 1; }
        self.win.push("pop_to_end_ns", ns(t_ev)); self.win.push("recv_to_end_ns", total_recv_to_end); self.win.push("recv_to_end_hot_ns", total_recv_to_end.saturating_sub(cold.ns));
        for k in ["tx_decode_ns", "apply_hot_ns", "apply_total_ns", "frame_parse_ns", "queue_wait_ns"] { if let Some(x) = rec[k].as_u64() { self.win.push(k, x); } }
        if let Some(x) = rec["discovery"]["search_ns"].as_u64() { self.win.push("search_ns", x); }
        if let Some(x) = rec["stage_a"]["candidate_to_shadow_end_ns"].as_u64() { self.win.push("candidate_to_shadow_end_ns", x); }
        if (outcome == "SHADOW_WOULD_SEND" || outcome == "SHADOW_CONTROL_WOULD_SEND") && rec["review_needed"] == json!(true) { self.n_review += 1; self.win.review += 1; let _ = writeln!(self.review_file, "{}", rec); let _ = self.review_file.sync_data(); }
        rec["end_mono_ns"] = json!(end_mono);
        self.register_fx(&rec, outcome, reason, end_mono);
        self.account(&rec, gross);
        self.write_event(&rec);
        rec
    }
    /// v3: hand this full-execution event's decision summary to the per-block comparison (nodestate vs fullexec).
    fn register_fx(&self, rec: &Value, outcome: &str, reason: &str, end_mono: u64) {
        let Some(hub) = &self.hub else { return };
        if outcome == "DUPLICATE_FRAME" { return; }
        let (Some(bh), Some(block)) = (rec["block_hash"].as_str().and_then(g2_live::hex_b256), rec["block"].as_u64()) else { return };
        let ws = outcome == "SHADOW_WOULD_SEND" || outcome == "SHADOW_CONTROL_WOULD_SEND";
        hub.put_fx(bh, ns::PathSummary { block, outcome: outcome.to_string(), reason: reason.to_string(), unknown: outcome == "UNKNOWN", cycle_found: rec["cycle_found"] == json!(true), would_send: ws, t_cand_mono: rec["candidate_ready_mono_ns"].as_u64(), t_end_mono: end_mono,
            gross: if ws { rec["exec_sim"]["gross_basis_wei"].as_str().map(String::from) } else { None }, calldata_sha: if ws { rec["would_send"]["calldata_sha256"].as_str().map(String::from) } else { None } });
    }

    /// `--fullexec=0` never runs process_frame (which calibrates): derive the L2 block offset from the hub's own hash-matched feed<->node-head pairs (3 consistent pairs), no RPC. v3.1c live: OFFSET_UNKNOWN for 7032/7032 heads because nothing called this.
    fn hub_offset_from_pairing(&mut self) { if self.offset.is_none() { if let Some(o) = self.hub.as_ref().and_then(|h| h.calibrated_offset()) { self.offset = Some(o); self.offset_source = "hub_pairing"; } } self.sync_hub_offset(); }
    fn sync_hub_offset(&mut self) { if self.offset != self.hub_offset { if let Some(h) = &self.hub { h.set_offset(self.offset); } self.hub_offset = self.offset; } }

    fn rollup(&mut self, now_wall: u64) {
        let w = std::mem::take(&mut self.win);
        let segs: serde_json::Map<String, Value> = w.seg.iter().map(|(k, v)| (k.to_string(), dist_json(v))).collect();
        let (enq, dropped, maxd, curd) = self.q.stats();
        let row = json!({"window_start": utc_iso(w.start_wall_ns), "window_end": utc_iso(now_wall), "events": w.events, "would_send_dirty_hit_only": w.would_send, "est_gross_profit_wei_sum_local_quote": w.gross_wei.to_string(), "review_needed": w.review, "quarantined_or_over_1pct_would_send": w.quarantined, "control_would_send_cold_resync_expansion_not_counted": w.control, "control_est_gross_wei_not_counted": w.control_gross_wei.to_string(),
            "reject_reasons_denominator": w.rejects, "events_with_cold_reads": w.cold_events, "executed_events_with_txs": w.executed_events, "warm_events_no_cold_read": w.warm_events, "cold_share_pct": if w.executed_events > 0 { json!(100.0 * (w.executed_events - w.warm_events) as f64 / w.executed_events as f64) } else { Value::Null }, "forensics_done": self.sh.forensics_done.load(AO::Relaxed), "segments_ns": segs,
            "totals": {"events": self.n_events, "would_send_dirty_hit_only": self.n_would_send, "est_gross_profit_wei_sum_local_quote": self.total_gross_wei.to_string(), "review_needed": self.n_review, "quarantined": self.n_quarantined, "control_would_send": self.n_control, "submit_attempts": self.submit_attempts, "broadcast_count": self.broadcast_count},
            "queue": {"enqueued": enq, "dropped": dropped, "max_depth": maxd, "depth": curd},
            "reader": {"state": *self.sh.reader_state.lock().unwrap_or_else(|e| e.into_inner()), "connects": self.sh.connects.load(AO::Relaxed), "disconnects": self.sh.disconnects.load(AO::Relaxed), "backoff_waits": self.sh.backoff_waits.load(AO::Relaxed)},
            "node": {"paused": self.sh.node_paused.load(AO::Relaxed), "head": self.sh.node_head.load(AO::Relaxed), "lag_s": self.sh.node_lag_s.load(AO::Relaxed), "rpc_calls": self.rpc.calls.load(AO::Relaxed), "rpc_errors": self.rpc.errors.load(AO::Relaxed)},
            "fullexec_quarantined": self.sh.fx_quarantined.load(AO::Relaxed), "audit": {"total": self.sh.audits.load(AO::Relaxed), "match": self.sh.audit_match.load(AO::Relaxed), "diff": self.sh.audit_diff.load(AO::Relaxed), "unknown": self.sh.audit_unknown.load(AO::Relaxed), "hash_mismatch": self.sh.audit_hash_mismatch.load(AO::Relaxed)},
            "rss_kb": g2_live::rss_kb(), "nodestate": self.hub.as_ref().map(|h| ns_status_json(&self.sh, h, true))});
        let _ = writeln!(self.rollup_file(), "{}", row);
        self.win = Window { start_wall_ns: now_wall, ..Default::default() };
    }
    fn rollup_file(&self) -> std::fs::File { std::fs::OpenOptions::new().append(true).create(true).mode(0o600).open(self.wd.join("rollup.jsonl")).expect("rollup file") }
}

fn parse_live_frame_local(raw: &str) -> Result<Vec<LiveMsg>, String> { g2_live::parse_live_frame(raw) }

fn main() -> anyhow::Result<()> {
    let args = Args::parse();
    refuse_production_key(&args)?;
    if args.mode != "shadow" { anyhow::bail!("only --mode shadow exists in this build"); }
    let wd = args.work_dir.to_str().ok_or_else(|| anyhow::anyhow!("work_dir utf8"))?.to_owned();
    g2_live::check_allowed_root(&args.allowed_root, &args.work_dir, stage_a::current_uid()).map_err(|e| anyhow::anyhow!("REFUSED work_dir/allowed_root: {}", e))?;
    // endpoint allowlist validated before any directory is created
    let rpc = Arc::new(RpcClient::new(&args.rpc_url, Duration::from_secs(5)).map_err(|e| anyhow::anyhow!("rpc_url_refused:{}", e))?);
    { let u = url::Url::parse(&args.relay_url)?; let ip: std::net::IpAddr = u.host_str().unwrap_or("").trim_matches(|c| c == '[' || c == ']').parse().map_err(|_| anyhow::anyhow!("relay_url host must be an IP literal"))?; if u.scheme() != "ws" || !addr_allowed(ip, u.port().unwrap_or(80), Purpose::Relay) { anyhow::bail!("relay_url refused (allowlist): {}", args.relay_url); } }
    if !args.fullexec && args.node_ws_url.is_none() { anyhow::bail!("--fullexec=0 requires --node-ws-url (otherwise nothing would run)"); }
    if !g2_calldata::slack_valid(args.max_block_slack) { anyhow::bail!("--max-block-slack must be within 1..=16"); }
    if args.nodestate_read_mode != "all" && args.nodestate_read_mode != "receipts" { anyhow::bail!("--nodestate-read-mode must be all|receipts"); }
    if let Some(nu) = &args.node_ws_url { let u = url::Url::parse(nu)?; let ip: std::net::IpAddr = u.host_str().unwrap_or("").trim_matches(|c| c == '[' || c == ']').parse().map_err(|_| anyhow::anyhow!("node_ws_url host must be an IP literal"))?; if u.scheme() != "ws" || !addr_allowed(ip, u.port().unwrap_or(80), Purpose::NodeWs) { anyhow::bail!("node_ws_url refused (allowlist, only loopback or 172.31.20.134:8548): {}", nu); } }
    // v3.1: the universe registry is REQUIRED; load + validate + build the graph BEFORE any directory is created (any failure => exit, nothing created)
    let mut uni_l = uv::Universe::load_file_full(&args.universe, args.universe_evidence.as_deref(), args.universe_layouts.as_deref()).map_err(|e| anyhow::anyhow!("REFUSED universe {}: {}", args.universe.display(), e))?;
    match (uni_l.schema.as_str() == uv::SCHEMA_R2, &args.universe_token_tax) {
        (true, None) => anyhow::bail!("REFUSED universe {}: r2_token_tax_table_required(--universe-token-tax)", args.universe.display()),
        (false, Some(_)) => anyhow::bail!("REFUSED universe {}: token_tax_table_only_valid_for_rh_pool_universe_v1", args.universe.display()),
        (true, Some(tp)) => { let b = std::fs::read(tp).map_err(|e| anyhow::anyhow!("REFUSED universe: token tax table unreadable {}: {}", tp.display(), e))?; uni_l.apply_token_tax(&b, &tp.display().to_string()).map_err(|e| anyhow::anyhow!("REFUSED universe {}: {}", args.universe.display(), e))?; }
        (false, None) => {}
    }
    if args.require_eligible && uni_l.token_tax_is_observation_only() { anyhow::bail!("REFUSED universe {}: the token tax input is an OBSERVATION allowlist (TRANSFER_SCREEN, not a swap proof): it cannot back --require-eligible (production admission)", args.universe.display()); }
    if args.require_eligible { uni_l.retain_eligible().map_err(|e| anyhow::anyhow!("REFUSED universe {}: {}", args.universe.display(), e))?; }
    let uni = Arc::new(uni_l);
    let scfg = SearchCfg { max_cycles: args.search_max_cycles, max_quote_points: args.search_max_quote_points, max_cpu_us: args.search_max_cpu_us };
    Disc::new(&uni, &args.v2_fees, 1, scfg).map_err(|e| anyhow::anyhow!("REFUSED universe graph: {}", e))?;
    let rcfg = uv::ReadCfg { word_radius: args.word_radius, max_ticks_per_pool: args.max_ticks_per_pool, ..Default::default() };
    let watched: Arc<HashSet<Addr20>> = Arc::new(uni.watched_addrs().into_iter().collect()); let all_idx: Vec<usize> = (0..uni.pools.len()).collect();
    let uni_rec = uni.start_record(&args.universe.display().to_string());
    let root = args.work_dir.clone();
    make_private_dir(&root)?;
    let _fs_ev = stage_a::statfs_guard(&root)?;
    let boot = stage_a::current_boot_id()?;
    let stop_paths = [root.join("test-stop-a"), root.join("test-stop-b"), root.join("test-stop-c")];
    let fee_table_path = args.v2_fees.clone();
    let sh = Arc::new(Shared::default());
    let q = Arc::new(SharedQueue::new(args.queue_cap));
    let read_block = Arc::new(AtomicU64::new(0)); let cold = Arc::new(ColdStats::default());
    let (audit_tx, audit_rx) = channel::<AuditReq>();
    let open_priv = |name: &str, append: bool| -> std::io::Result<std::fs::File> { let mut o = std::fs::OpenOptions::new(); o.write(true).create_new(true).mode(0o600); if append { o.append(true); } o.open(root.join(name)) };
    let events_file = std::io::BufWriter::new(open_priv("events.jsonl", true)?);
    let review_file = open_priv("review-needed.jsonl", true)?;
    let journal = open_priv("shadow-would-send-journal.jsonl", true)?;
    let signer = Signer::new(&root, "synthetic-test-key-0600.bin", stop_paths.clone(), journal, args.min_profit_wei, boot.clone())?;
    let eoa = signer.eoa.clone();
    let audit_file = open_priv("audits.jsonl", true)?;
    { let mut f = open_priv("universe-loaded.json", false)?; let _ = f.write_all(uni_rec.to_string().as_bytes()); }
    let _ = WJOURNAL.set(Mutex::new(open_priv("universe-warmup.jsonl", true)?));
    let t_start = Instant::now(); let start_wall = wall_ns();
    // health thread first (basefee / pause state), then audit, then the ledger-gated reader
    { let (r, s, l) = (rpc.clone(), sh.clone(), args.node_lag_pause_secs); std::thread::spawn(move || health_main(r, s, l)); }
    let rpc_cold = Arc::new(RpcClient::new(&args.rpc_url, Duration::from_secs(5)).map_err(|e| anyhow::anyhow!("rpc_url_refused:{}", e))?);
    let rpc_forensic = Arc::new(RpcClient::new(&args.rpc_url, Duration::from_secs(10)).map_err(|e| anyhow::anyhow!("rpc_url_refused:{}", e))?);
    let (forensic_tx, forensic_rx) = channel::<ForensicReq>();
    { let (r, s, w, wait, wt) = (rpc_forensic.clone(), sh.clone(), root.clone(), args.cold_wait_ms, watched.clone()); std::thread::spawn(move || forensic_main(r, forensic_rx, s, w, wait, wt)); }
    let audit_handle = { let (r, s, qa) = (rpc.clone(), sh.clone(), args.fullexec_diff_quarantine); std::thread::spawn(move || audit_main(r, audit_rx, s, audit_file, qa)) };
    let ledger = stage_a::SharedHostLedger::new(args.ledger_dir.join("host-connect.jsonl"), args.ledger_dir.join("host-active.lock"), RELAY_HOST_PORT.into());
    let executor_bytes: [u8; 20] = { let b = hex::decode(args.executor.trim_start_matches("0x"))?; if b.len() != 20 { anyhow::bail!("--executor must be 20 bytes"); } let mut o = [0u8; 20]; o.copy_from_slice(&b); o };
    let code_cache_shared: CodeCache = Default::default();
    // ---- v3 nodestate (only when --node-ws-url is given): hub files + signer + worker thread + node newHeads reader (own ledger files; host label 172.31.20.134:8548)
    let mut ns_handles: Vec<std::thread::JoinHandle<()>> = Vec::new();
    let hub: Option<Arc<ns::NsHub>> = if args.node_ws_url.is_some() { Some(Arc::new(ns::NsHub::new(open_priv("headlag.jsonl", true)?, open_priv("compare.jsonl", true)?, 4096))) } else { None };
    let reader_handle = { let (u, s, qq, idle, hb) = (args.relay_url.clone(), sh.clone(), q.clone(), args.idle_reconnect_secs, hub.clone()); std::thread::spawn(move || reader_main(u, ledger, s, qq, idle, hb)) };
    if let (Some(nu), Some(hb)) = (args.node_ws_url.clone(), hub.clone()) {
        let nsdir = root.join("nodestate"); make_private_dir(&nsdir)?;
        let ns_journal = { let mut o = std::fs::OpenOptions::new(); o.write(true).create_new(true).mode(0o600).append(true); o.open(nsdir.join("nodestate-would-send-journal.jsonl"))? };
        let ns_signer = Signer::new(&nsdir, "synthetic-test-key-0600.bin", stop_paths.clone(), ns_journal, args.min_profit_wei, boot.clone())?;
        let ns_events = std::io::BufWriter::new(open_priv("nodestate-events.jsonl", true)?); let ns_review = open_priv("nodestate-review-needed.jsonl", true)?;
        let (tx, rx) = channel::<NsEvt>();
        let rpc_ns = Arc::new(RpcClient::new(&args.rpc_url, Duration::from_secs(5)).map_err(|e| anyhow::anyhow!("rpc_url_refused:{}", e))?);
        let rpc_ns_cold = Arc::new(RpcClient::new(&args.rpc_url, Duration::from_secs(5)).map_err(|e| anyhow::anyhow!("rpc_url_refused:{}", e))?);
        let ctx = NsCtx { rx, hub: hb.clone(), sh: sh.clone(), rpc: rpc_ns, rpc_cold: rpc_ns_cold, code_cache: code_cache_shared.clone(), cold: Arc::new(ColdStats::default()), signer: ns_signer, disc: Disc::new(&uni, &args.v2_fees, 1, scfg)?, chain: ChainState::new(1, watched.iter().copied()), events: ns_events, review: ns_review,
            executor: executor_bytes, max_block_slack: args.max_block_slack, safety_margin_bps: args.safety_margin_bps, min_profit: args.min_profit_wei, quarantine: args.quarantine_blocks.clone(), fake_sim: args.test_fake_exec_sim, receipts_mode: args.nodestate_read_mode == "receipts", cold_wait_ms: args.cold_wait_ms, pair_wait_ns: args.pair_wait_ms * 1_000_000, last_hash: None, events_bytes: 0, events_max_bytes: args.events_max_mb * 1024 * 1024, uni: uni.clone(), us: uv::UniState::new(uni.pools.len()), rcfg, all_idx: all_idx.clone() };
        ns_handles.push(std::thread::spawn(move || nodestate_main(ctx)));
        let nledger = stage_a::SharedHostLedger::new(args.ledger_dir.join("host-connect-nodews-8548.jsonl"), args.ledger_dir.join("host-active-nodews-8548.lock"), g2_live::NODE_WS_HOST_PORT.into());
        let (s2, idle) = (sh.clone(), args.idle_reconnect_secs);
        ns_handles.push(std::thread::spawn(move || nodews_reader_main(nu, nledger, s2, hb, tx, idle)));
    }
    let mut eng = Engine {
        args_min_profit: args.min_profit_wei, test_delay_ms: args.test_engine_delay_ms, audit_every: args.audit_every, max_cache_entries: args.max_cache_entries, cold_wait_ms: args.cold_wait_ms,
        wd: root.clone(), sh: sh.clone(), q: q.clone(), rpc: rpc.clone(), read_block, cold, audit_tx, db: None, db_base: ColdSnap::default(), force_reset: false, strict: Arc::new(AtomicBool::new(false)),
        chain: ChainState::new(1, watched.iter().copied()), disc: Disc::new(&uni, &fee_table_path, 1, scfg)?,
        uni: uni.clone(), watched: watched.clone(), us: uv::UniState::new(uni.pools.len()), rcfg, all_idx: all_idx.clone(), audit_cursor: 0, offset_source: "rpc_calibration_or_claimed",
        signer, fake_sim: args.test_fake_exec_sim, hub: hub.clone(), hub_offset: None, pair_wait_ns: args.pair_wait_ms * 1_000_000,
        offset: None, claimed_offset: args.l2_block_offset, ring: VecDeque::new(), last_calib_try: Instant::now() - Duration::from_secs(10),
        last_hash: None, last_recv_mono: None,
        events_file, review_file, events_bytes: 0, events_max_bytes: args.events_max_mb * 1024 * 1024,
        n_events: 0, n_frames: 0, n_heartbeat_frames: 0, n_parse_err: 0, n_dup: 0, n_would_send: 0, submit_attempts: 0, broadcast_count: 0,
        n_review: 0, chain_actions: BTreeMap::new(), overlay_resets: BTreeMap::new(), kinds: BTreeMap::new(), dirty_totals: [0; 4],
        reject_total: BTreeMap::new(), win: Window { start_wall_ns: start_wall, ..Default::default() }, total_gross_wei: 0,
        quarantine: args.quarantine_blocks.clone(), n_control: 0, control_gross_wei: 0, n_quarantined: 0,
        executor: executor_bytes, max_block_slack: args.max_block_slack, safety_margin_bps: args.safety_margin_bps, n_sim_revert: 0, n_neg_net: 0, n_exec_events: 0, n_cold_events: 0, rpc_cold, code_cache: code_cache_shared.clone(), recent: VecDeque::new(), forensic_tx, forensics_sent: 0, forensics_max: args.forensics_max,
    };
    println!("LIVE_SHADOW_START {}", json!({"work_dir": wd, "eoa_synthetic": eoa, "universe": uni_rec, "fullexec": args.fullexec, "relay_url": args.relay_url, "rpc_url": args.rpc_url, "node_ws_url": args.node_ws_url, "nodestate_read_mode": args.nodestate_read_mode, "test_fake_exec_sim": args.test_fake_exec_sim, "start": utc_iso(start_wall), "pid": std::process::id()}));
    let mut next_rollup = Instant::now() + Duration::from_secs(args.rollup_secs); let mut last_rss_check = Instant::now();
    let exit_reason: String;
    loop {
        if let Some(d) = args.duration_secs { if t_start.elapsed() >= Duration::from_secs(d) { exit_reason = "duration_elapsed".into(); break; } }
        if sh.perm_stop.load(AO::SeqCst) { exit_reason = format!("permanent_stop:{}", sh.reader_state.lock().unwrap_or_else(|e| e.into_inner())); break; }
        if let Some(fr) = q.pop_timeout(Duration::from_millis(500)) { if args.fullexec { let _ = eng.process_frame(fr); } else { eng.n_frames += 1; eng.hub_offset_from_pairing(); } }
        if let Some(h) = &hub { h.flush(mono_ns(), eng.pair_wait_ns); }
        if Instant::now() >= next_rollup { eng.rollup(wall_ns()); next_rollup += Duration::from_secs(args.rollup_secs); }
        if last_rss_check.elapsed() > Duration::from_secs(5) {
            last_rss_check = Instant::now();
            if let Some(kb) = g2_live::rss_kb() { if kb / 1024 > args.max_rss_mb { exit_reason = format!("rss_cap_exceeded_{}MB", kb / 1024); break; } }
            if root.join("STOP").exists() { exit_reason = "STOP_file".into(); break; }
        }
    }
    sh.stop.store(true, AO::SeqCst);
    for h in ns_handles { let _ = h.join(); }
    if let Some(h) = &hub { h.flush(mono_ns(), 0); }
    eng.rollup(wall_ns());
    let (enq, dropped, maxd, _) = q.stats();
    let summary = json!({"exit_reason": exit_reason, "runtime_s": t_start.elapsed().as_secs_f64(), "frames": eng.n_frames, "heartbeat_frames": eng.n_heartbeat_frames, "frame_parse_errors": eng.n_parse_err, "duplicate_frames": eng.n_dup, "events": eng.n_events, "would_send_dirty_hit_only": eng.n_would_send, "control_would_send_cold_resync_expansion": eng.n_control, "control_est_gross_wei_local_quote": eng.control_gross_wei.to_string(), "quarantined_or_over_1pct": eng.n_quarantined,
        "would_send_unique_keys": eng.signer.would_send_keys.len(), "would_send_dups": eng.signer.would_send_dups, "review_needed": eng.n_review, "est_gross_profit_wei_sum_local_quote": eng.total_gross_wei.to_string(), "submit_attempts": eng.submit_attempts, "broadcast_count": eng.broadcast_count,
        "reject_reasons_denominator": eng.reject_total, "chain_actions": eng.chain_actions, "overlay_resets": eng.overlay_resets, "message_kinds": eng.kinds, "dirty_totals_seen_unrelated_hitting_searches": eng.dirty_totals,
        "queue": {"enqueued": enq, "dropped": dropped, "max_depth": maxd}, "reader": {"connects": sh.connects.load(AO::Relaxed), "disconnects": sh.disconnects.load(AO::Relaxed), "backoff_waits": sh.backoff_waits.load(AO::Relaxed), "ledger_denials": sh.ledger_denials.load(AO::Relaxed), "state": *sh.reader_state.lock().unwrap_or_else(|e| e.into_inner()), "last_disconnect_reason": *sh.last_disconnect_reason.lock().unwrap_or_else(|e| e.into_inner())},
        "node": {"rpc_calls": rpc.calls.load(AO::Relaxed), "rpc_errors": rpc.errors.load(AO::Relaxed), "health_polls": sh.health_polls.load(AO::Relaxed), "health_fail": sh.health_fail.load(AO::Relaxed)},
        "audit": {"total": sh.audits.load(AO::Relaxed), "match": sh.audit_match.load(AO::Relaxed), "diff": sh.audit_diff.load(AO::Relaxed), "unknown": sh.audit_unknown.load(AO::Relaxed), "hash_mismatch": sh.audit_hash_mismatch.load(AO::Relaxed)},
        "tax_gate": tax_gate_json(), "cold_total": eng.cold.snap().to_json(), "executed_events_with_txs": eng.n_exec_events, "events_with_cold_reads_among_executed": eng.n_cold_events, "cold_share_pct": if eng.n_exec_events > 0 { json!(100.0 * eng.n_cold_events as f64 / eng.n_exec_events as f64) } else { Value::Null }, "exec_sim_reverts": eng.n_sim_revert, "net_not_positive_rejects": eng.n_neg_net, "forensics_requested": eng.forensics_sent, "forensics_done": sh.forensics_done.load(AO::Relaxed), "code_cache_entries": eng.code_cache.lock().map(|c| c.len()).unwrap_or(0), "offset": eng.offset, "offset_source": eng.offset_source, "fullexec_enabled": args.fullexec, "fullexec_quarantined": sh.fx_quarantined.load(AO::Relaxed), "fullexec_diff_streak": sh.fx_diff_streak.load(AO::Relaxed), "rss_kb_end": g2_live::rss_kb(), "universe": uni.start_record(&args.universe.display().to_string()), "nodestate": hub.as_ref().map(|h| ns_status_json(&sh, h, false)), "chain": {"extends": eng.chain.extends, "cold_starts": eng.chain.cold_starts, "gaps": eng.chain.gaps, "reorgs": eng.chain.reorgs, "resyncs": eng.chain.resyncs, "final_epoch": eng.chain.epoch}});
    { let mut o = std::fs::OpenOptions::new(); o.write(true).create_new(true).mode(0o600); if let Ok(mut f) = o.open(root.join("summary.json")) { let _ = f.write_all(summary.to_string().as_bytes()); } }
    println!("LIVE_SHADOW_SUMMARY {}", summary);
    drop(eng); let _ = reader_handle.join(); let _ = audit_handle.join();
    // permanent stop (4xx / challenge / ledger permanent_stop) MUST be visible to the caller: exit code 4 (start script then records a flag and refuses to start again)
    if exit_reason.starts_with("permanent_stop") { std::process::exit(4); }
    Ok(())
}
