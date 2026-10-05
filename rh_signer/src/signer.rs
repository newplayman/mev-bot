use crate::abi::{
    decode_execute_arb, decode_execute_arb_guarded, encode_execute_arb, encode_execute_arb_guarded,
    extract_leg_target_info, is_checksum_address, keccak256, parse_leg_pool_id, POOL_MANAGER,
};
use crate::error::SignRefused;
use crate::key::RedactedKey;
use crate::rlp::{encode_eip1559_signed_payload, encode_eip1559_unsigned_payload};
use crate::types::{ArbPlan, SignedExecArb};
use std::collections::{HashMap, HashSet};
use std::fmt;

pub const CHAIN_ID: u64 = 4663;
pub const DEFAULT_MAX_GAS_LIMIT: u64 = 3_000_000;
pub const DEFAULT_MAX_FEE_PER_GAS_WEI: u128 = 1_000_000_000; // 1 gwei
pub const DEFAULT_MAX_DEADLINE_HORIZON_S: u64 = 120;
pub const DEFAULT_MAX_BLOCK_HORIZON: u64 = 600;

pub const ABSOLUTE_MAX_GAS_LIMIT: u64 = 10_000_000;
pub const ABSOLUTE_MAX_FEE_PER_GAS_WEI: u128 = 5_000_000_000;
pub const ABSOLUTE_MAX_DEADLINE_HORIZON_S: u64 = 600;
pub const ABSOLUTE_MAX_BLOCK_HORIZON: u64 = 4_000;

pub const L2_BLOCK_SANITY_MIN: u64 = 50_000_000;

pub struct ExecutorSigner {
    key: RedactedKey,
    address: String,
    executor: [u8; 20],
    executor_hex: String,
    allowed_tokens: HashSet<[u8; 20]>,
    allowed_pools: HashSet<String>,
    max_amount_in_by_token: HashMap<[u8; 20], u128>,
    max_gas_limit: u64,
    max_fee_per_gas: u128,
    max_deadline_horizon_s: u64,
    max_block_horizon: u64,
}

impl fmt::Debug for ExecutorSigner {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "ExecutorSigner(****)")
    }
}

impl fmt::Display for ExecutorSigner {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "ExecutorSigner(****)")
    }
}

impl ExecutorSigner {
    #[allow(clippy::too_many_arguments)]
    pub fn new(
        key: RedactedKey,
        executor_address: &str,
        allowed_tokens: &[String],
        allowed_pools: &[String],
        max_amount_in_by_token: &HashMap<String, u128>,
        max_gas_limit: u64,
        max_fee_per_gas: u128,
        max_deadline_horizon_s: u64,
        max_block_horizon: u64,
    ) -> Result<Self, String> {
        let addr = key.ethereum_address();
        let address = format!("0x{}", hex::encode(addr));

        if !is_checksum_address(executor_address) {
            return Err("executor_address must be a checksummed address".to_string());
        }

        let exec_clean = match executor_address.strip_prefix("0x") {
            Some(s) => s,
            None => executor_address,
        };
        let exec_bytes: [u8; 20] = hex::decode(exec_clean)
            .map_err(|_| "executor_address is not valid hex".to_string())?
            .try_into()
            .map_err(|_| "executor_address must be 20 bytes".to_string())?;

        if exec_bytes == [0u8; 20] {
            return Err("executor_address must not be zero address".to_string());
        }

        let mut tokens_set = HashSet::new();
        for t in allowed_tokens {
            let t_clean = t.strip_prefix("0x").or_else(|| t.strip_prefix("0X")).unwrap_or(t);
            let b: [u8; 20] = hex::decode(t_clean)
                .map_err(|_| format!("token {} not valid hex", t))?
                .try_into()
                .map_err(|_| format!("token {} not 20 bytes", t))?;
            if b == [0u8; 20] {
                return Err("token whitelist must not contain zero address".to_string());
            }
            if !tokens_set.insert(b) {
                return Err(format!("allowed_tokens has duplicate keys: {}", t));
            }
        }

        let mut pools_set = HashSet::new();
        for p in allowed_pools {
            let p_clean = p.strip_prefix("0x").or_else(|| p.strip_prefix("0X")).unwrap_or(p);
            let b = hex::decode(p_clean).map_err(|_| format!("pool {} not valid hex", p))?;
            if b.len() != 20 && b.len() != 32 {
                return Err("pool whitelist entries must be 20 or 32 bytes".to_string());
            }
            if b.iter().all(|&x| x == 0) {
                return Err("pool whitelist must not contain zero pool".to_string());
            }
            let norm_pool = format!("0x{}", hex::encode(&b)).to_lowercase();
            if !pools_set.insert(norm_pool) {
                return Err(format!("allowed_pools has duplicate keys: {}", p));
            }
        }

        if tokens_set.is_empty() || pools_set.is_empty() {
            return Err("token and pool whitelists must be non-empty".to_string());
        }

        let mut caps = HashMap::new();
        for (k, &v) in max_amount_in_by_token {
            let k_clean = k.strip_prefix("0x").or_else(|| k.strip_prefix("0X")).unwrap_or(k);
            let b: [u8; 20] = hex::decode(k_clean)
                .map_err(|_| format!("cap token {} not valid hex", k))?
                .try_into()
                .map_err(|_| format!("cap token {} not 20 bytes", k))?;
            if b == [0u8; 20] {
                return Err("cap token must not be zero address".to_string());
            }
            if v == 0 {
                return Err("cap must be positive".to_string());
            }
            if caps.insert(b, v).is_some() {
                return Err("max_amount_in_by_token has duplicate keys (case variants of the same address)".to_string());
            }
        }

        if caps.is_empty() {
            return Err("max_amount_in_by_token must not be empty".to_string());
        }

        if max_gas_limit == 0 || max_gas_limit > ABSOLUTE_MAX_GAS_LIMIT {
            return Err("max_gas_limit out of bounds".to_string());
        }
        if max_fee_per_gas == 0 || max_fee_per_gas > ABSOLUTE_MAX_FEE_PER_GAS_WEI {
            return Err("max_fee_per_gas out of bounds".to_string());
        }
        if max_deadline_horizon_s == 0 || max_deadline_horizon_s > ABSOLUTE_MAX_DEADLINE_HORIZON_S {
            return Err("max_deadline_horizon_s out of bounds".to_string());
        }
        if max_block_horizon == 0 || max_block_horizon > ABSOLUTE_MAX_BLOCK_HORIZON {
            return Err("max_block_horizon out of bounds".to_string());
        }

        Ok(Self {
            key,
            address,
            executor: exec_bytes,
            executor_hex: executor_address.to_string(),
            allowed_tokens: tokens_set,
            allowed_pools: pools_set,
            max_amount_in_by_token: caps,
            max_gas_limit,
            max_fee_per_gas,
            max_deadline_horizon_s,
            max_block_horizon,
        })
    }

    pub fn address(&self) -> &str {
        &self.address
    }

    pub fn executor_address(&self) -> &str {
        &self.executor_hex
    }

    pub fn max_gas_limit(&self) -> u64 {
        self.max_gas_limit
    }

    pub fn max_fee_per_gas(&self) -> u128 {
        self.max_fee_per_gas
    }

    #[cfg(any(test, feature = "test-internals"))]
    pub fn validate_plan_calldata(
        &self,
        calldata_hex: &str,
        now: f64,
        current_block: i64,
        min_profit_floor: Option<u128>,
        sim_calldata: Option<&str>,
    ) -> Result<ArbPlan, SignRefused> {
        self.validate_plan_calldata_impl(calldata_hex, now, current_block, min_profit_floor, sim_calldata)
    }

    #[cfg(not(any(test, feature = "test-internals")))]
    pub(crate) fn validate_plan_calldata(
        &self,
        calldata_hex: &str,
        now: f64,
        current_block: i64,
        min_profit_floor: Option<u128>,
        sim_calldata: Option<&str>,
    ) -> Result<ArbPlan, SignRefused> {
        self.validate_plan_calldata_impl(calldata_hex, now, current_block, min_profit_floor, sim_calldata)
    }

    fn validate_plan_calldata_impl(
        &self,
        calldata_hex: &str,
        now: f64,
        current_block: i64,
        min_profit_floor: Option<u128>,
        sim_calldata: Option<&str>,
    ) -> Result<ArbPlan, SignRefused> {
        if !now.is_finite() {
            return Err(SignRefused("now must be a finite positive number".into()));
        }

        if !calldata_hex.starts_with("0x") {
            return Err(SignRefused("data must be a 0x hex string".into()));
        }

        let sel = calldata_hex.get(..10).unwrap_or("");

        if !sel.eq_ignore_ascii_case("0x5e24f239") && !sel.eq_ignore_ascii_case("0x38c73b70") {
            return Err(SignRefused(
                "calldata selector must be executeArb or executeArbGuarded".into(),
            ));
        }

        let calldata_bytes = hex::decode(calldata_hex.get(2..).unwrap_or("")).map_err(|_| {
            SignRefused("calldata does not decode as an executeArbGuarded plan".into())
        })?;

        let (plan, guards) = decode_execute_arb_guarded(&calldata_bytes)?;

        let sim_cd = match sim_calldata {
            Some(s) => s,
            None => {
                return Err(SignRefused(
                    "sim_calldata is required for guarded calldata in v2".into(),
                ))
            }
        };

        if !sim_cd.starts_with("0x") {
            return Err(SignRefused("sim_calldata must be a 0x hex string".into()));
        }

        let sim_sel = sim_cd.get(..10).unwrap_or("");
        if !sim_sel.eq_ignore_ascii_case("0x5e24f239") {
            return Err(SignRefused(
                "sim_calldata selector must be executeArb (0x5e24f239)".into(),
            ));
        }

        let sim_bytes = hex::decode(sim_cd.get(2..).unwrap_or("")).map_err(|_| {
            SignRefused("sim_calldata does not decode as an executeArb ArbPlan".into())
        })?;
        let sim_plan = decode_execute_arb(&sim_bytes)?;

        // Canonical check on sim_calldata
        let canon_sim = encode_execute_arb(&sim_plan);
        if format!("0x{}", hex::encode(&canon_sim)).to_lowercase() != sim_cd.to_lowercase() {
            return Err(SignRefused(
                "sim_calldata is not in canonical ABI form".into(),
            ));
        }

        // Match guarded plan with sim_plan field-by-field in declaration order
        if plan.leg_a != sim_plan.leg_a {
            return Err(SignRefused(
                "plan in guarded calldata does not match simulation plan: legA".into(),
            ));
        }
        if plan.leg_b != sim_plan.leg_b {
            return Err(SignRefused(
                "plan in guarded calldata does not match simulation plan: legB".into(),
            ));
        }
        if plan.token_quote != sim_plan.token_quote {
            return Err(SignRefused(
                "plan in guarded calldata does not match simulation plan: tokenQuote".into(),
            ));
        }
        if plan.token_base != sim_plan.token_base {
            return Err(SignRefused(
                "plan in guarded calldata does not match simulation plan: tokenBase".into(),
            ));
        }
        if plan.direction != sim_plan.direction {
            return Err(SignRefused(
                "plan in guarded calldata does not match simulation plan: direction".into(),
            ));
        }
        if plan.amount_in != sim_plan.amount_in {
            return Err(SignRefused(
                "plan in guarded calldata does not match simulation plan: amountIn".into(),
            ));
        }
        if plan.min_profit != sim_plan.min_profit {
            return Err(SignRefused(
                "plan in guarded calldata does not match simulation plan: minProfit".into(),
            ));
        }
        if plan.deadline != sim_plan.deadline {
            return Err(SignRefused(
                "plan in guarded calldata does not match simulation plan: deadline".into(),
            ));
        }
        if plan.max_block_number != sim_plan.max_block_number {
            return Err(SignRefused(
                "plan in guarded calldata does not match simulation plan: maxBlockNumber".into(),
            ));
        }

        // Guards count 1..4
        if guards.is_empty() || guards.len() > 4 {
            return Err(SignRefused("guards count must be between 1 and 4".into()));
        }

        let leg_info_a = extract_leg_target_info(&plan.leg_a);
        let leg_info_b = extract_leg_target_info(&plan.leg_b);
        if leg_info_a.0 == "unknown" || leg_info_b.0 == "unknown" {
            return Err(SignRefused("unknown leg kind in plan".into()));
        }

        let mut v2_pools = HashSet::new();
        let mut v3_pools = HashSet::new();
        let mut v4_pool_ids = HashSet::new();

        for info in [&leg_info_a, &leg_info_b] {
            match info.0.as_str() {
                "v2" => {
                    v2_pools.insert(info.1.to_lowercase());
                }
                "v3" => {
                    v3_pools.insert(info.1.to_lowercase());
                }
                "v4" => {
                    v4_pool_ids.insert(format!("0x{}", hex::encode(info.2)).to_lowercase());
                }
                _ => {}
            }
        }

        let mut seen_v2_guards = HashSet::new();
        let mut seen_v3_guards = HashSet::new();
        let mut seen_v4_guards = HashSet::new();

        for g in &guards {
            if ![1, 2, 3].contains(&g.kind) {
                return Err(SignRefused("guard kind invalid".into()));
            }
            if g.lo > g.hi {
                return Err(SignRefused("guard lo > hi".into()));
            }

            let target_hex = format!("0x{}", hex::encode(g.target)).to_lowercase();
            let pool_id_hex = format!("0x{}", hex::encode(g.pool_id)).to_lowercase();

            match g.kind {
                1 => {
                    if g.which != 0 && g.which != 1 {
                        return Err(SignRefused("guard which invalid for kind 1".into()));
                    }
                    if !v2_pools.contains(&target_hex) {
                        return Err(SignRefused(
                            "guard kind 1 target must be a V2 pair in the plan".into(),
                        ));
                    }
                    seen_v2_guards.insert((target_hex, g.which));
                }
                2 => {
                    if g.which != 0 {
                        return Err(SignRefused("guard which must be 0 for kind 2".into()));
                    }
                    if !v3_pools.contains(&target_hex) {
                        return Err(SignRefused(
                            "guard kind 2 target must be a V3 pool in the plan".into(),
                        ));
                    }
                    seen_v3_guards.insert(target_hex);
                }
                3 => {
                    if g.which != 0 {
                        return Err(SignRefused("guard which must be 0 for kind 3".into()));
                    }
                    if target_hex != POOL_MANAGER.to_lowercase() {
                        return Err(SignRefused("guard kind 3 target must be PoolManager".into()));
                    }
                    if !v4_pool_ids.contains(&pool_id_hex) {
                        return Err(SignRefused("guard kind 3 poolId not in plan".into()));
                    }
                    seen_v4_guards.insert(pool_id_hex);
                }
                _ => unreachable!(),
            }
        }

        for leg_info in [&leg_info_a, &leg_info_b] {
            match leg_info.0.as_str() {
                "v2" => {
                    let pair = leg_info.1.to_lowercase();
                    if !seen_v2_guards.contains(&(pair.clone(), 0))
                        || !seen_v2_guards.contains(&(pair.clone(), 1))
                    {
                        return Err(SignRefused(format!(
                            "V2 pool {} requires both reserve0 and reserve1 guards",
                            pair
                        )));
                    }
                }
                "v3" => {
                    let pool = leg_info.1.to_lowercase();
                    if !seen_v3_guards.contains(&pool) {
                        return Err(SignRefused(format!(
                            "V3 pool {} requires a sqrtPrice guard",
                            pool
                        )));
                    }
                }
                "v4" => {
                    let pid = format!("0x{}", hex::encode(leg_info.2)).to_lowercase();
                    if !seen_v4_guards.contains(&pid) {
                        return Err(SignRefused(format!(
                            "V4 pool {} requires a sqrtPrice guard",
                            pid
                        )));
                    }
                }
                _ => {}
            }
        }

        // Canonical check on guarded calldata
        let canon_guarded = encode_execute_arb_guarded(&plan, &guards);
        if format!("0x{}", hex::encode(&canon_guarded)).to_lowercase()
            != calldata_hex.to_lowercase()
        {
            return Err(SignRefused(
                "guarded calldata is not in canonical ABI form".into(),
            ));
        }

        // Plan fields
        if plan.min_profit == 0 {
            return Err(SignRefused("minProfit must be > 0".into()));
        }
        if let Some(floor) = min_profit_floor {
            if plan.min_profit < floor {
                return Err(SignRefused(
                    "minProfit is below the caller's gas-cost floor".into(),
                ));
            }
        }
        if plan.direction != 1 && plan.direction != 2 {
            return Err(SignRefused("direction must be 1 or 2".into()));
        }
        if current_block <= L2_BLOCK_SANITY_MIN as i64 {
            return Err(SignRefused(
                "current_block must be an L2-scale block number".into(),
            ));
        }
        let dl = plan.deadline as f64;
        if dl <= now {
            return Err(SignRefused("deadline is not in the future".into()));
        }
        if dl > now + self.max_deadline_horizon_s as f64 {
            return Err(SignRefused("deadline is too far in the future".into()));
        }

        let mb = plan.max_block_number as i64;
        if mb <= current_block {
            return Err(SignRefused(
                "maxBlockNumber is not after the current block".into(),
            ));
        }
        if mb > current_block + self.max_block_horizon as i64 {
            return Err(SignRefused("maxBlockNumber is too far ahead".into()));
        }

        if plan.token_quote == plan.token_base {
            return Err(SignRefused("tokenQuote and tokenBase must differ".into()));
        }
        if !self.allowed_tokens.contains(&plan.token_quote) {
            return Err(SignRefused("tokenQuote is not whitelisted".into()));
        }
        if !self.allowed_tokens.contains(&plan.token_base) {
            return Err(SignRefused("tokenBase is not whitelisted".into()));
        }

        let cap = self
            .max_amount_in_by_token
            .get(&plan.token_quote)
            .copied()
            .ok_or_else(|| SignRefused("no amountIn cap configured for tokenQuote".into()))?;

        if plan.amount_in == 0 || plan.amount_in > cap {
            return Err(SignRefused("amountIn out of bounds".into()));
        }

        let pool_a = parse_leg_pool_id(&plan.leg_a)?;
        if !self.allowed_pools.contains(&pool_a.to_lowercase()) {
            return Err(SignRefused("legA pool is not whitelisted".into()));
        }
        let pool_b = parse_leg_pool_id(&plan.leg_b)?;
        if !self.allowed_pools.contains(&pool_b.to_lowercase()) {
            return Err(SignRefused("legB pool is not whitelisted".into()));
        }

        Ok(plan)
    }

    #[cfg(any(test, feature = "test-internals"))]
    pub fn assert_tx_json(
        &self,
        tx: &serde_json::Value,
        now: f64,
        current_block: i64,
        min_profit_floor: Option<u128>,
        sim_calldata: Option<&str>,
    ) -> Result<ArbPlan, SignRefused> {
        self.assert_tx_json_impl(tx, now, current_block, min_profit_floor, sim_calldata)
    }

    #[allow(dead_code)]
    #[cfg(not(any(test, feature = "test-internals")))]
    pub(crate) fn assert_tx_json(
        &self,
        tx: &serde_json::Value,
        now: f64,
        current_block: i64,
        min_profit_floor: Option<u128>,
        sim_calldata: Option<&str>,
    ) -> Result<ArbPlan, SignRefused> {
        self.assert_tx_json_impl(tx, now, current_block, min_profit_floor, sim_calldata)
    }

    fn validate_gas_fee_prio(
        &self,
        gas: u64,
        max_fee: u128,
        max_prio: u128,
    ) -> Result<(), SignRefused> {
        if gas == 0 || gas > self.max_gas_limit {
            return Err(SignRefused("gas out of bounds".into()));
        }
        if max_fee == 0 || max_fee > self.max_fee_per_gas {
            return Err(SignRefused("maxFeePerGas out of bounds".into()));
        }
        if max_prio > max_fee {
            return Err(SignRefused("maxPriorityFeePerGas out of bounds".into()));
        }
        Ok(())
    }

    #[allow(dead_code)]
    fn assert_tx_json_impl(
        &self,
        tx: &serde_json::Value,
        now: f64,
        current_block: i64,
        min_profit_floor: Option<u128>,
        sim_calldata: Option<&str>,
    ) -> Result<ArbPlan, SignRefused> {
        let obj = tx.as_object().ok_or_else(|| {
            SignRefused(
                "tx has unexpected fields (accessList and extra keys are not allowed)".into(),
            )
        })?;

        let expected_keys = [
            "type",
            "chainId",
            "nonce",
            "to",
            "value",
            "gas",
            "maxFeePerGas",
            "maxPriorityFeePerGas",
            "data",
        ];
        if obj.len() != expected_keys.len()
            || !expected_keys.iter().all(|k| obj.contains_key(*k))
        {
            return Err(SignRefused(
                "tx has unexpected fields (accessList and extra keys are not allowed)".into(),
            ));
        }

        let to = obj["to"]
            .as_str()
            .ok_or_else(|| SignRefused("to must be the pinned ArbExecutorV1 address".into()))?;
        if to.to_lowercase() != self.executor_hex.to_lowercase() {
            return Err(SignRefused(
                "to must be the pinned ArbExecutorV1 address".into(),
            ));
        }

        if obj["value"].as_i64() != Some(0) && obj["value"].as_u64() != Some(0) {
            return Err(SignRefused("value must be 0".into()));
        }

        if obj["chainId"].as_u64() != Some(CHAIN_ID) {
            return Err(SignRefused("chainId must be 4663".into()));
        }

        if obj["type"].as_u64() != Some(2) {
            return Err(SignRefused("type must be 2 (EIP-1559)".into()));
        }

        let gas = if obj["gas"].is_boolean() {
            return Err(SignRefused("gas out of bounds".into()));
        } else {
            obj["gas"].as_number().and_then(|n| n.as_u64()).ok_or_else(|| SignRefused("gas out of bounds".into()))?
        };

        let mf = if obj["maxFeePerGas"].is_boolean() {
            return Err(SignRefused("maxFeePerGas out of bounds".into()));
        } else {
            obj["maxFeePerGas"].as_number().and_then(|n| n.as_u128()).ok_or_else(|| SignRefused("maxFeePerGas out of bounds".into()))?
        };

        let mp = if obj["maxPriorityFeePerGas"].is_boolean() {
            return Err(SignRefused("maxPriorityFeePerGas out of bounds".into()));
        } else {
            obj["maxPriorityFeePerGas"].as_number().and_then(|n| n.as_u128()).ok_or_else(|| SignRefused("maxPriorityFeePerGas out of bounds".into()))?
        };

        self.validate_gas_fee_prio(gas, mf, mp)?;

        if obj["nonce"].is_boolean() || !obj["nonce"].is_number() {
            return Err(SignRefused("nonce must be an int in [0, 2**64)".into()));
        }
        if obj["nonce"].as_u64().is_none() {
            return Err(SignRefused("nonce must be an int in [0, 2**64)".into()));
        }

        let data = obj["data"]
            .as_str()
            .ok_or_else(|| SignRefused("data must be a 0x hex string".into()))?;

        self.validate_plan_calldata(data, now, current_block, min_profit_floor, sim_calldata)
    }

    #[allow(clippy::too_many_arguments)]
    pub fn sign_execute_arb_guarded(
        &self,
        calldata_hex: &str,
        nonce: u64,
        gas_limit: u64,
        max_fee_per_gas: u128,
        max_priority_fee_per_gas: u128,
        current_block: u64,
        now: f64,
        min_profit_floor: Option<u128>,
        sim_calldata: Option<&str>,
    ) -> Result<SignedExecArb, SignRefused> {
        if let Some(floor) = min_profit_floor {
            if floor == 0 {
                return Err(SignRefused("min_profit_floor must be a positive int".into()));
            }
        }

        if !now.is_finite() || now <= 0.0 {
            return Err(SignRefused("now must be a finite positive number".into()));
        }

        self.validate_gas_fee_prio(gas_limit, max_fee_per_gas, max_priority_fee_per_gas)?;

        let plan = self.validate_plan_calldata(
            calldata_hex,
            now,
            current_block as i64,
            min_profit_floor,
            sim_calldata,
        )?;

        let calldata_bytes = hex::decode(calldata_hex.get(2..).unwrap_or(""))
            .map_err(|_| SignRefused("signing failed".into()))?;

        let unsigned_tx = encode_eip1559_unsigned_payload(
            CHAIN_ID,
            nonce,
            max_priority_fee_per_gas,
            max_fee_per_gas,
            gas_limit,
            &self.executor,
            0,
            &calldata_bytes,
        );

        let sighash = keccak256(&unsigned_tx);
        let (sig, recid) = self.key.sign_prehash_eip1559(&sighash)?;

        // F4: recover signer address and require it equals self.address
        let recovered_vk = k256::ecdsa::VerifyingKey::recover_from_prehash(&sighash, &sig, recid)
            .map_err(|_| SignRefused("recovered signer address does not match expected address".into()))?;
        let encoded_point = recovered_vk.to_encoded_point(false);
        let pub_bytes = encoded_point.as_bytes().get(1..).ok_or_else(|| {
            SignRefused("recovered signer address does not match expected address".into())
        })?;
        let pub_hash = keccak256(pub_bytes);
        let recovered_addr: [u8; 20] = pub_hash.get(12..32)
            .and_then(|s| s.try_into().ok())
            .ok_or_else(|| SignRefused("recovered signer address does not match expected address".into()))?;
        if recovered_addr != self.key.ethereum_address() {
            return Err(SignRefused("recovered signer address does not match expected address".into()));
        }

        let r_bytes: [u8; 32] = sig.r().to_bytes().into();
        let s_bytes: [u8; 32] = sig.s().to_bytes().into();
        let v_byte = recid.to_byte();

        let raw_tx = encode_eip1559_signed_payload(
            CHAIN_ID,
            nonce,
            max_priority_fee_per_gas,
            max_fee_per_gas,
            gas_limit,
            &self.executor,
            0,
            &calldata_bytes,
            v_byte,
            &r_bytes,
            &s_bytes,
        );

        let tx_hash_bytes = keccak256(&raw_tx);
        let tx_hash = format!("0x{}", hex::encode(tx_hash_bytes));

        Ok(SignedExecArb {
            raw: raw_tx,
            tx_hash,
            nonce,
            to: self.executor_hex.clone(),
            gas_limit,
            max_fee_per_gas,
            max_priority_fee_per_gas,
            plan,
        })
    }
}
