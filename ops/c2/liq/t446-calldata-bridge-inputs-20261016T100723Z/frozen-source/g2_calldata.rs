//! ArbExecutorV3.executeArbN calldata encoder (verified against the REAL contract bytecode in REVM, see tests) + executor-sim helpers.
//! Contract ABI (ArbExecutorV3.sol L17-18):
//!   struct Leg { uint8 venue; address pool; bytes poolKey; address tokenIn; address tokenOut; bool zeroForOne; uint160 sqrtPriceLimitX96; uint256 minOut; }
//!   struct ArbPlanN { Leg[] legs; address tokenQuote; uint256 amountIn; uint256 minProfit; uint256 deadline; uint256 maxBlockNumber; }
//! V2 legs REQUIRE `poolKey = abi.encode(uint24 feeBps)` (L211-213: `abi.decode(l.poolKey,(uint24))`); an empty poolKey makes the second leg revert with an ABI underflow (the T326 4/4 rollback).
//! V3 legs ignore poolKey (empty); V4 legs carry `abi.encode(PoolKey)` (not produced by this builder).
use crate::blockpack::keccak256;
use ruint::aliases::U256;

pub const VENUE_V2: u8 = 2;
pub const VENUE_V3: u8 = 3;
pub const VENUE_V4: u8 = 4;
pub const EXEC_SELECTOR_SIG: &str = "executeArbN(((uint8,address,bytes,address,address,bool,uint160,uint256)[],address,uint256,uint256,uint256,uint256))";

#[derive(Clone, Debug)]
pub struct LegSpec { pub venue: u8, pub pool: [u8; 20], pub pool_key: Vec<u8>, pub token_in: [u8; 20], pub token_out: [u8; 20], pub zero_for_one: bool, pub sqrt_limit: U256, pub min_out: U256 }

fn word(v: U256) -> [u8; 32] { v.to_be_bytes::<32>() }
fn word_addr(a: &[u8; 20]) -> [u8; 32] { let mut w = [0u8; 32]; w[12..].copy_from_slice(a); w }
fn push(out: &mut Vec<u8>, w: [u8; 32]) { out.extend_from_slice(&w); }
/// abi.encode(uint24 feeBps) == one 32-byte word. feeBps is the V2 pool swap fee in basis points of 10000 (0.3% => 30).
pub fn v2_pool_key(fee_bps: u32) -> Vec<u8> { word(U256::from(fee_bps)).to_vec() }

fn encode_leg(l: &LegSpec) -> Vec<u8> {
    let mut v = Vec::new();
    push(&mut v, word(U256::from(l.venue as u64))); push(&mut v, word_addr(&l.pool)); push(&mut v, word(U256::from(256u64)));
    push(&mut v, word_addr(&l.token_in)); push(&mut v, word_addr(&l.token_out)); push(&mut v, word(U256::from(l.zero_for_one as u64)));
    push(&mut v, word(l.sqrt_limit)); push(&mut v, word(l.min_out));
    push(&mut v, word(U256::from(l.pool_key.len() as u64)));
    v.extend_from_slice(&l.pool_key); let pad = (32 - l.pool_key.len() % 32) % 32; v.extend(std::iter::repeat(0u8).take(pad));
    v
}

pub fn selector() -> [u8; 4] { let h = keccak256(EXEC_SELECTOR_SIG.as_bytes()); [h[0], h[1], h[2], h[3]] }

/// Full calldata of `executeArbN(plan)`.
pub fn encode_exec_arb_n(legs: &[LegSpec], token_quote: [u8; 20], amount_in: U256, min_profit: U256, deadline: u64, max_block: u64) -> Vec<u8> {
    let enc: Vec<Vec<u8>> = legs.iter().map(encode_leg).collect();
    let mut array = Vec::new(); push(&mut array, word(U256::from(legs.len() as u64)));
    let mut off = 32 * legs.len() as u64; for e in &enc { push(&mut array, word(U256::from(off))); off += e.len() as u64; }
    for e in &enc { array.extend_from_slice(e); }
    let mut plan = Vec::new();
    push(&mut plan, word(U256::from(192u64))); push(&mut plan, word_addr(&token_quote)); push(&mut plan, word(amount_in)); push(&mut plan, word(min_profit)); push(&mut plan, word(U256::from(deadline))); push(&mut plan, word(U256::from(max_block)));
    plan.extend_from_slice(&array);
    let mut data = selector().to_vec(); push(&mut data, word(U256::from(32u64))); data.extend_from_slice(&plan); data
}

/// Revert output -> text (Error(string) decoded; otherwise hex; empty => "EMPTY_REVERT").
pub fn decode_revert(out: &[u8]) -> String {
    if out.is_empty() { return "EMPTY_REVERT".into(); }
    if out.len() >= 68 && out[..4] == [0x08, 0xc3, 0x79, 0xa0] {
        let len = U256::from_be_slice(&out[36..68]).to::<usize>().min(out.len().saturating_sub(68));
        return String::from_utf8_lossy(&out[68..68 + len]).to_string();
    }
    format!("0x{}", hex::encode(&out[..out.len().min(36)]))
}
/// topic0 of `ArbExecutedN(uint256 legCount, uint256 amountIn, uint256 profit)`
pub fn arb_executed_topic() -> [u8; 32] { keccak256(b"ArbExecutedN(uint256,uint256,uint256)") }
/// profit (quote-token wei) from the ArbExecutedN log data, if present.
pub fn parse_arb_executed(topic0: &[u8; 32], data: &[u8]) -> Option<U256> { if *topic0 == arb_executed_topic() && data.len() >= 96 { Some(U256::from_be_slice(&data[64..96])) } else { None } }

/// executeArbN.maxBlockNumber = event block + slack. The slack is bounded (1..=16, default 8): startup refuses anything else; the addition is checked (overflow => None => the candidate is UNKNOWN).
pub const MAX_BLOCK_SLACK_MIN: u64 = 1;
pub const MAX_BLOCK_SLACK_MAX: u64 = 16;
pub fn slack_valid(slack: u64) -> bool { (MAX_BLOCK_SLACK_MIN..=MAX_BLOCK_SLACK_MAX).contains(&slack) }
pub fn max_block_number(block: u64, slack: u64) -> Option<u64> { if !slack_valid(slack) { return None; } block.checked_add(slack) }
/// executeArbN deadline = header timestamp + 60 s (checked)
pub fn deadline_from_ts(ts: u64) -> Option<u64> { ts.checked_add(60) }
/// gas estimate used by the profit gate: measured gasUsed (REVM on the real contract, state of the event) x 1.3 headroom (never a constant)
pub fn gas_limit_from_used(gas_used: u64) -> u64 { gas_used.saturating_mul(13).div_ceil(10) }

#[cfg(test)]
mod tests {
    use super::*;
    use revm::{context::{BlockEnv, Context, TxEnv}, context_interface::result::{ExecutionResult, Output}, database::{CacheDB, EmptyDB}, handler::{MainBuilder, MainContext}, inspector::{InspectEvm, NoOpInspector}, primitives::{hardfork::SpecId, Address, Bytes, TxKind}, state::{AccountInfo, Bytecode}};
    type Db = CacheDB<EmptyDB>;
    fn fx(name: &str) -> Vec<u8> { let p = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/g2_exec").join(name); hex::decode(std::fs::read_to_string(p).unwrap().trim()).unwrap() }
    fn a(s: &str) -> [u8; 20] { let b = hex::decode(s.trim_start_matches("0x")).unwrap(); let mut o = [0u8; 20]; o.copy_from_slice(&b); o }
    const WETH: &str = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"; const T1: &str = "0x5fc5360d0400a0fd4f2af552add042d716f1d168";
    const MORPHO: &str = "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010"; const ARBSYS: &str = "0x0000000000000000000000000000000000000064";
    const V3POOL: &str = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca"; const V2PAIR: &str = "0x8803c117ccae7b5146297876c2a25df135141c4d"; const OWNER: &str = "0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a";
    fn run(db: &mut Db, caller: [u8; 20], kind: TxKind, data: Vec<u8>) -> ExecutionResult {
        let mut ctx = Context::mainnet(); ctx.cfg.spec = SpecId::OSAKA; ctx.cfg.chain_id = 4663; ctx.cfg.tx_gas_limit_cap = Some(u64::MAX);
        ctx.cfg.disable_nonce_check = true; ctx.cfg.disable_balance_check = true; ctx.cfg.disable_base_fee = true; ctx.cfg.disable_block_gas_limit = true; ctx.cfg.disable_priority_fee_check = true; ctx.cfg.disable_fee_charge = true; ctx.cfg.disable_eip7623 = true;
        let benv = BlockEnv { number: revm::primitives::U256::from(1000u64), timestamp: revm::primitives::U256::from(1_000_000u64), gas_limit: 1_000_000_000, basefee: 21_700_000, ..Default::default() };
        let tx = TxEnv { caller: Address::from(caller), kind, data: Bytes::from(data), gas_limit: 5_000_000, gas_price: 21_700_000, chain_id: Some(4663), ..Default::default() };
        let rs = { let mut evm = ctx.with_block(benv).with_db(&mut *db).build_mainnet_with_inspector(NoOpInspector {}); evm.inspect_tx(tx).expect("tx executes") };
        revm::DatabaseCommit::commit(db, rs.state); rs.result
    }
    fn install(db: &mut Db, addr: [u8; 20], runtime: Vec<u8>) { let bc = Bytecode::new_raw(Bytes::from(runtime)); db.insert_account_info(Address::from(addr), AccountInfo { balance: revm::primitives::U256::ZERO, nonce: 1, code_hash: bc.hash_slow(), code: Some(bc), account_id: None }); }
    fn sel(sig: &str) -> Vec<u8> { keccak256(sig.as_bytes())[..4].to_vec() }
    fn cd(sig: &str, words: &[U256]) -> Vec<u8> { let mut d = sel(sig); for w in words { d.extend_from_slice(&w.to_be_bytes::<32>()); } d }
    fn addr_w(x: &[u8; 20]) -> U256 { let mut w = [0u8; 32]; w[12..].copy_from_slice(x); U256::from_be_bytes(w) }
    fn ok(r: &ExecutionResult) { assert!(r.is_success(), "call failed: {:?}", match r { ExecutionResult::Revert { output, .. } => decode_revert(output), o => format!("{:?}", o) }); }
    fn e18(n: u128) -> U256 { U256::from(n) * U256::from(1_000_000_000_000_000_000u128) }

    /// world: real ArbExecutorV3 creation code run in REVM + mocks at the fixed addresses the contract hard-codes (Morpho, WETH, ArbSys)
    fn world() -> (Db, [u8; 20]) {
        let mut db: Db = CacheDB::new(EmptyDB::default());
        for (addr, f) in [(WETH, "MockToken.runtime.hex"), (T1, "MockToken.runtime.hex"), (MORPHO, "MockMorpho.runtime.hex"), (ARBSYS, "MockArbSys.runtime.hex"), (V3POOL, "MockV3Pool.runtime.hex"), (V2PAIR, "MockV2Pair.runtime.hex")] { install(&mut db, a(addr), fx(f)); }
        let mut creation = fx("ArbExecutorV3.creation.hex"); creation.extend_from_slice(&addr_w(&a("0x000000000000000000000000000000000000beef")).to_be_bytes::<32>());
        let r = run(&mut db, a(OWNER), TxKind::Create, creation);
        let exec = match &r { ExecutionResult::Success { output: Output::Create(_, Some(addr)), .. } => addr.0 .0, o => panic!("executor deploy failed: {:?}", o) };
        let mint = |db: &mut Db, tok: &str, to: &[u8; 20], v: U256| ok(&run(db, a(OWNER), TxKind::Call(Address::from(a(tok))), cd("mint(address,uint256)", &[addr_w(to), v])));
        mint(&mut db, WETH, &a(MORPHO), e18(1000)); mint(&mut db, T1, &a(MORPHO), e18(10_000_000));           // flash-loan liquidity
        mint(&mut db, T1, &a(V3POOL), e18(10_000_000)); mint(&mut db, WETH, &a(V3POOL), e18(1000));            // V3 mock pays out of its balance
        mint(&mut db, WETH, &a(V2PAIR), e18(100)); mint(&mut db, T1, &a(V2PAIR), e18(290_000));                  // V2: 100 WETH / 290000 T1 (2900 T1 per WETH)
        ok(&run(&mut db, a(OWNER), TxKind::Call(Address::from(a(V3POOL))), cd("init(address,address,uint256,uint256)", &[addr_w(&a(WETH)), addr_w(&a(T1)), U256::from(3000u64), U256::from(1u64)]))); // 3000 T1 per WETH
        ok(&run(&mut db, a(OWNER), TxKind::Call(Address::from(a(V2PAIR))), cd("init(address,address)", &[addr_w(&a(WETH)), addr_w(&a(T1))])));
        ok(&run(&mut db, a(OWNER), TxKind::Call(Address::from(a(V2PAIR))), cd("sync()", &[])));
        (db, exec)
    }
    fn v2_out(amount: U256, rin: U256, rout: U256, fee_bps: u32) -> U256 { let wf = amount * U256::from(10000 - fee_bps); wf * rout / (rin * U256::from(10000u32) + wf) }
    fn legs_v3_first(fee: u32, with_pool_key: bool, min_outs: (U256, U256)) -> Vec<LegSpec> {
        vec![LegSpec { venue: VENUE_V3, pool: a(V3POOL), pool_key: vec![], token_in: a(WETH), token_out: a(T1), zero_for_one: true, sqrt_limit: U256::from(4295128740u64), min_out: min_outs.0 },
             LegSpec { venue: VENUE_V2, pool: a(V2PAIR), pool_key: if with_pool_key { v2_pool_key(fee) } else { vec![] }, token_in: a(T1), token_out: a(WETH), zero_for_one: false, sqrt_limit: U256::ZERO, min_out: min_outs.1 }]
    }
    fn logs_profit(r: &ExecutionResult, exec: [u8; 20]) -> Option<U256> {
        r.logs().iter().find(|l| l.address == Address::from(exec) && l.topics().first().map(|t| t.0 == arb_executed_topic()).unwrap_or(false)).and_then(|l| parse_arb_executed(&arb_executed_topic(), &l.data.data))
    }

    #[test] fn max_block_slack_is_bounded_and_addition_is_checked() {
        for ok in [1u64, 8, 16] { assert!(slack_valid(ok)); assert_eq!(max_block_number(1000, ok), Some(1000 + ok)); }                       // positive: lower bound, default, upper bound
        for bad in [0u64, 17, 100, u64::MAX] { assert!(!slack_valid(bad), "{}", bad); assert_eq!(max_block_number(1000, bad), None, "{}", bad); } // negative: out of range
        assert_eq!(max_block_number(u64::MAX - 8, 8), Some(u64::MAX)); assert_eq!(max_block_number(u64::MAX - 7, 8), None, "overflow => None"); assert_eq!(max_block_number(u64::MAX, 1), None);
        assert_eq!(deadline_from_ts(100), Some(160)); assert_eq!(deadline_from_ts(u64::MAX - 59), None);
    }
    #[test] fn selector_matches_contract_abi() { assert_eq!(hex::encode(selector()), "ac832dd5"); }
    #[test] fn pool_key_is_one_abi_word() { let k = v2_pool_key(30); assert_eq!(k.len(), 32); assert_eq!(U256::from_be_slice(&k), U256::from(30u64)); }

    #[test] fn real_executor_bytecode_v3_then_v2_succeeds_and_out_matches_local_quote() {
        let (mut db, exec) = world(); let amount = e18(1);
        let v3_out = amount * U256::from(3000u64);                                           // mock V3 rate (local quote of the mock)
        let v2o = v2_out(v3_out, e18(290_000), e18(100), 30);                                  // identical formula to rh_quote::quote_leg_v2 / the executor
        assert!(v2o > amount, "scenario must be profitable");
        let data = encode_exec_arb_n(&legs_v3_first(30, true, (v3_out, v2o)), a(WETH), amount, U256::from(1u64), 2_000_000, 1_100);
        let r = run(&mut db, a(OWNER), TxKind::Call(Address::from(exec)), data);
        ok(&r);
        let profit = logs_profit(&r, exec).expect("ArbExecutedN log");
        assert_eq!(profit, v2o - amount, "realized profit == local quote (V3 mock rate, V2 formula)");
        let gas = r.tx_gas_used(); assert!(gas > 50_000 && gas < 2_000_000, "gas {}", gas); println!("GAS_V3_THEN_V2={} profit={}", gas, profit);
    }
    #[test] fn real_executor_bytecode_v2_then_v3_succeeds() {
        let (mut db, exec) = world(); let amount = e18(3000);                                  // borrow T1 (quote), sell T1 into V2 for WETH, WETH->T1 on V3
        let weth_out = v2_out(amount, e18(290_000), e18(100), 30); let t1_out = weth_out * U256::from(3000u64);
        assert!(t1_out > amount);
        let legs = vec![LegSpec { venue: VENUE_V2, pool: a(V2PAIR), pool_key: v2_pool_key(30), token_in: a(T1), token_out: a(WETH), zero_for_one: false, sqrt_limit: U256::ZERO, min_out: weth_out },
                        LegSpec { venue: VENUE_V3, pool: a(V3POOL), pool_key: vec![], token_in: a(WETH), token_out: a(T1), zero_for_one: true, sqrt_limit: U256::from(4295128740u64), min_out: t1_out }];
        let r = run(&mut db, a(OWNER), TxKind::Call(Address::from(exec)), encode_exec_arb_n(&legs, a(T1), amount, U256::from(1u64), 2_000_000, 1_100));
        ok(&r); assert_eq!(logs_profit(&r, exec).unwrap(), t1_out - amount); println!("GAS_V2_THEN_V3={}", r.tx_gas_used());
    }
    #[test] fn old_encoding_with_empty_v2_pool_key_reproduces_the_t326_rollback() {
        let (mut db, exec) = world(); let amount = e18(1); let v3_out = amount * U256::from(3000u64); let v2o = v2_out(v3_out, e18(290_000), e18(100), 30);
        let r = run(&mut db, a(OWNER), TxKind::Call(Address::from(exec)), encode_exec_arb_n(&legs_v3_first(30, false, (v3_out, v2o)), a(WETH), amount, U256::from(1u64), 2_000_000, 1_100));
        match &r { ExecutionResult::Revert { output, .. } => { println!("OLD_BUG_REVERT gas={} reason={}", r.tx_gas_used(), decode_revert(output)); } o => panic!("old encoding must revert, got {:?}", o) }
    }
    #[test] fn wrong_fee_bps_is_rejected_by_the_pool_math_and_guards_trip() {
        let (mut db, exec) = world(); let amount = e18(1); let v3_out = amount * U256::from(3000u64); let v2o = v2_out(v3_out, e18(290_000), e18(100), 30);
        // fee 0 => executor asks the pair for more than K allows
        let r = run(&mut db, a(OWNER), TxKind::Call(Address::from(exec)), encode_exec_arb_n(&legs_v3_first(0, true, (v3_out, U256::from(1u64))), a(WETH), amount, U256::from(1u64), 2_000_000, 1_100));
        assert!(!r.is_success(), "fee 0 must fail the V2 K check");
        // maxBlockNumber below arbBlockNumber (mock returns 1000) => BLOCK_TOO_HIGH
        let r = run(&mut db, a(OWNER), TxKind::Call(Address::from(exec)), encode_exec_arb_n(&legs_v3_first(30, true, (v3_out, v2o)), a(WETH), amount, U256::from(1u64), 2_000_000, 999));
        match &r { ExecutionResult::Revert { output, .. } => assert_eq!(decode_revert(output), "BLOCK_TOO_HIGH"), o => panic!("{:?}", o) }
        // minProfit above realised profit => INSUFFICIENT_PROFIT
        let r = run(&mut db, a(OWNER), TxKind::Call(Address::from(exec)), encode_exec_arb_n(&legs_v3_first(30, true, (v3_out, v2o)), a(WETH), amount, e18(5), 2_000_000, 1_100));
        match &r { ExecutionResult::Revert { output, .. } => assert_eq!(decode_revert(output), "INSUFFICIENT_PROFIT"), o => panic!("{:?}", o) }
        // non-owner caller
        let r = run(&mut db, a("0x000000000000000000000000000000000000dead"), TxKind::Call(Address::from(exec)), encode_exec_arb_n(&legs_v3_first(30, true, (v3_out, v2o)), a(WETH), amount, U256::from(1u64), 2_000_000, 1_100));
        match &r { ExecutionResult::Revert { output, .. } => assert_eq!(decode_revert(output), "ONLY_OWNER"), o => panic!("{:?}", o) }
    }
    // ---------------------------------------------------------------- v3: the REAL deployed ArbExecutorV3 runtime (sha256 adc63869..., 14231 bytes, eth_getCode from the own node at state 89679510)
    const REAL_EXEC: &str = "0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe"; const DEPLOYED_SHA: &str = "adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4";
    fn deployed_runtime() -> Vec<u8> {
        use sha2::Digest;
        let p = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/g2_exec/ArbExecutorV3.DEPLOYED-adc63869.runtime.hex");
        let b = hex::decode(std::fs::read_to_string(p).unwrap().trim().trim_start_matches("0x")).unwrap();
        assert_eq!(b.len(), 14231, "deployed runtime length"); assert_eq!(format!("{:x}", sha2::Sha256::digest(&b)), DEPLOYED_SHA, "deployed runtime sha256"); b
    }
    /// same world, but the executor under test is the REAL deployed runtime loaded at its REAL address; contract storage (owner etc.) is copied from the recompiled deployment
    /// (immutable values are inside the deployed code itself). Pools/tokens/Morpho/ArbSys remain the existing test doubles.
    fn world_deployed() -> (Db, [u8; 20]) {
        let (mut db, rec) = world();
        let storage: Vec<(U256, U256)> = db.cache.accounts.get(&Address::from(rec)).expect("recompiled executor").storage.iter().map(|(k, v)| (*k, *v)).collect();
        let real = a(REAL_EXEC); install(&mut db, real, deployed_runtime());
        for (k, v) in storage { db.insert_account_storage(Address::from(real), k, v).unwrap(); }
        (db, real)
    }
    #[derive(Debug, Clone, PartialEq, Eq)] struct Obs { ok: bool, profit: Option<U256>, gas: u64, revert: String, logs: usize }
    fn obs(r: &ExecutionResult, exec: [u8; 20]) -> Obs { Obs { ok: r.is_success(), profit: logs_profit(r, exec), gas: r.tx_gas_used(), revert: match r { ExecutionResult::Revert { output, .. } => decode_revert(output), ExecutionResult::Halt { reason, .. } => format!("halt:{:?}", reason), _ => String::new() }, logs: r.logs().len() } }
    fn sc_v3_v2(db: &mut Db, exec: [u8; 20], with_key: bool, max_block: u64, min_profit: U256, caller: [u8; 20]) -> (Obs, U256) {
        let amount = e18(1); let v3_out = amount * U256::from(3000u64); let v2o = v2_out(v3_out, e18(290_000), e18(100), 30);
        let r = run(db, caller, TxKind::Call(Address::from(exec)), encode_exec_arb_n(&legs_v3_first(30, with_key, (v3_out, v2o)), a(WETH), amount, min_profit, 2_000_000, max_block)); (obs(&r, exec), v2o - amount)
    }
    fn sc_v2_v3(db: &mut Db, exec: [u8; 20]) -> (Obs, U256) {
        let amount = e18(3000); let weth_out = v2_out(amount, e18(290_000), e18(100), 30); let t1_out = weth_out * U256::from(3000u64);
        let legs = vec![LegSpec { venue: VENUE_V2, pool: a(V2PAIR), pool_key: v2_pool_key(30), token_in: a(T1), token_out: a(WETH), zero_for_one: false, sqrt_limit: U256::ZERO, min_out: weth_out },
                        LegSpec { venue: VENUE_V3, pool: a(V3POOL), pool_key: vec![], token_in: a(WETH), token_out: a(T1), zero_for_one: true, sqrt_limit: U256::from(4295128740u64), min_out: t1_out }];
        let r = run(db, a(OWNER), TxKind::Call(Address::from(exec)), encode_exec_arb_n(&legs, a(T1), amount, U256::from(1u64), 2_000_000, 1_100)); (obs(&r, exec), t1_out - amount)
    }
    #[test] fn deployed_runtime_fixture_is_the_recorded_bytes() { let b = deployed_runtime(); assert_eq!(b.len(), 14231); assert_eq!(selector(), [0xac, 0x83, 0x2d, 0xd5]);
        assert!(b.windows(4).any(|w| w == selector()), "deployed code dispatches executeArbN's selector"); }
    #[test] fn deployed_runtime_v3_then_v2_succeeds_profit_exact_and_gas_in_model() {
        let (mut rdb, rexec) = world(); let (mut ddb, dexec) = world_deployed(); assert_eq!(dexec, a(REAL_EXEC));
        let (rec, want) = sc_v3_v2(&mut rdb, rexec, true, 1_100, U256::from(1u64), a(OWNER)); let (dep, want2) = sc_v3_v2(&mut ddb, dexec, true, 1_100, U256::from(1u64), a(OWNER)); assert_eq!(want, want2);
        assert!(dep.ok, "DEPLOYED runtime V3->V2 must succeed, got {:?}", dep); assert_eq!(dep.profit, Some(want), "DEPLOYED realized profit == local quote, to the wei"); assert_eq!(rec.profit, dep.profit, "deployed vs recompiled profit");
        assert!(dep.gas > 100_000 && dep.gas < 8_000_000, "gas {}", dep.gas); let lim = gas_limit_from_used(dep.gas); assert!(lim as u128 * 10 >= dep.gas as u128 * 13 && lim > dep.gas);
        let d = dep.gas.abs_diff(rec.gas); assert!(d * 50 <= rec.gas, "deployed gas {} vs recompiled {} differ by more than 2%", dep.gas, rec.gas);
        assert_eq!(dep.logs, rec.logs); println!("DEPLOYED_GAS_V3_THEN_V2={} (recompiled {}) profit={} gas_limit_model={}", dep.gas, rec.gas, want, lim);
    }
    #[test] fn deployed_runtime_v2_then_v3_succeeds_profit_exact_and_gas_in_model() {
        let (mut rdb, rexec) = world(); let (mut ddb, dexec) = world_deployed();
        let (rec, want) = sc_v2_v3(&mut rdb, rexec); let (dep, _) = sc_v2_v3(&mut ddb, dexec);
        assert!(dep.ok, "DEPLOYED runtime V2->V3 must succeed, got {:?}", dep); assert_eq!(dep.profit, Some(want), "DEPLOYED realized profit == local quote, to the wei"); assert_eq!(rec.profit, dep.profit);
        assert!(dep.gas > 100_000 && dep.gas < 8_000_000, "gas {}", dep.gas); let lim = gas_limit_from_used(dep.gas); assert!(lim as u128 * 10 >= dep.gas as u128 * 13);
        let d = dep.gas.abs_diff(rec.gas); assert!(d * 50 <= rec.gas, "deployed gas {} vs recompiled {} differ by more than 2%", dep.gas, rec.gas);
        println!("DEPLOYED_GAS_V2_THEN_V3={} (recompiled {}) profit={} gas_limit_model={}", dep.gas, rec.gas, want, lim);
    }
    #[test] fn deployed_runtime_old_empty_pool_key_encoding_reverts_like_recompiled() {
        let (mut rdb, rexec) = world(); let (mut ddb, dexec) = world_deployed();
        let (rec, _) = sc_v3_v2(&mut rdb, rexec, false, 1_100, U256::from(1u64), a(OWNER)); let (dep, _) = sc_v3_v2(&mut ddb, dexec, false, 1_100, U256::from(1u64), a(OWNER));
        assert!(!dep.ok, "old encoding (empty V2 poolKey) must REVERT on the deployed runtime, got {:?}", dep); assert!(dep.profit.is_none());
        assert_eq!((dep.ok, &dep.revert), (rec.ok, &rec.revert), "same failure mode as the recompiled build"); println!("DEPLOYED_OLD_BUG_REVERT gas={} reason='{}' (recompiled gas={} reason='{}')", dep.gas, dep.revert, rec.gas, rec.revert);
    }
    #[test] fn deployed_runtime_guards_behave_like_recompiled() {
        let (mut rdb, rexec) = world(); let (mut ddb, dexec) = world_deployed();
        for (name, mb, mp, caller, expect) in [("max_block", 999u64, U256::from(1u64), a(OWNER), "BLOCK_TOO_HIGH"), ("min_profit", 1_100u64, e18(5), a(OWNER), "INSUFFICIENT_PROFIT"), ("non_owner", 1_100u64, U256::from(1u64), a("0x000000000000000000000000000000000000dead"), "ONLY_OWNER")] {
            let (rec, _) = sc_v3_v2(&mut rdb, rexec, true, mb, mp, caller); let (dep, _) = sc_v3_v2(&mut ddb, dexec, true, mb, mp, caller);
            assert_eq!(dep.revert, expect, "{}: deployed revert reason", name); assert_eq!(dep.revert, rec.revert, "{}: same as recompiled", name);
        }
    }
    #[test] fn gas_limit_headroom_is_30_percent_of_measured_use() { assert_eq!(gas_limit_from_used(275_663), 358_362); assert_eq!(gas_limit_from_used(0), 0); }
}
