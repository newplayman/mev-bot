use crate::error::SignRefused;
use crate::types::{ArbPlan, PoolGuard};
use tiny_keccak::{Hasher, Keccak};

pub const EXECUTE_ARB_SELECTOR: [u8; 4] = [0x5e, 0x24, 0xf2, 0x39];
pub const EXECUTE_ARB_GUARDED_SELECTOR: [u8; 4] = [0x38, 0xc7, 0x3b, 0x70];
pub const POOL_MANAGER: &str = "0x8366a39cc670b4001a1121b8f6a443a643e40951";

pub fn keccak256(data: &[u8]) -> [u8; 32] {
    let mut hasher = Keccak::v256();
    let mut out = [0u8; 32];
    hasher.update(data);
    hasher.finalize(&mut out);
    out
}

fn encode_dynamic_bytes(bytes: &[u8], out: &mut Vec<u8>) {
    let mut len_word = [0u8; 32];
    len_word[24..32].copy_from_slice(&(bytes.len() as u64).to_be_bytes());
    out.extend_from_slice(&len_word);
    out.extend_from_slice(bytes);
    let rem = bytes.len() % 32;
    if rem != 0 {
        let pad = 32 - rem;
        out.resize(out.len() + pad, 0u8);
    }
}

fn encode_address(addr: &[u8; 20], out: &mut Vec<u8>) {
    out.extend_from_slice(&[0u8; 12]);
    out.extend_from_slice(addr);
}

fn encode_uint(val: u128, out: &mut Vec<u8>) {
    out.extend_from_slice(&[0u8; 16]);
    out.extend_from_slice(&val.to_be_bytes());
}

pub fn encode_execute_arb(plan: &ArbPlan) -> Vec<u8> {
    let mut out = Vec::new();
    out.extend_from_slice(&EXECUTE_ARB_SELECTOR);
    encode_uint(32, &mut out); // offset to ArbPlan tuple

    let head_size = 9 * 32;
    let mut leg_a_encoded = Vec::new();
    encode_dynamic_bytes(&plan.leg_a, &mut leg_a_encoded);

    let mut leg_b_encoded = Vec::new();
    encode_dynamic_bytes(&plan.leg_b, &mut leg_b_encoded);

    let offset_leg_a = head_size;
    let offset_leg_b = head_size + leg_a_encoded.len();

    encode_uint(offset_leg_a as u128, &mut out);
    encode_uint(offset_leg_b as u128, &mut out);
    encode_address(&plan.token_quote, &mut out);
    encode_address(&plan.token_base, &mut out);
    encode_uint(plan.direction as u128, &mut out);
    encode_uint(plan.amount_in, &mut out);
    encode_uint(plan.min_profit, &mut out);
    encode_uint(plan.deadline as u128, &mut out);
    encode_uint(plan.max_block_number as u128, &mut out);

    out.extend_from_slice(&leg_a_encoded);
    out.extend_from_slice(&leg_b_encoded);

    out
}

pub fn encode_execute_arb_guarded(plan: &ArbPlan, guards: &[PoolGuard]) -> Vec<u8> {
    let mut out = Vec::new();
    out.extend_from_slice(&EXECUTE_ARB_GUARDED_SELECTOR);

    let mut plan_encoded = Vec::new();
    let head_size = 9 * 32;
    let mut leg_a_encoded = Vec::new();
    encode_dynamic_bytes(&plan.leg_a, &mut leg_a_encoded);

    let mut leg_b_encoded = Vec::new();
    encode_dynamic_bytes(&plan.leg_b, &mut leg_b_encoded);

    let offset_leg_a = head_size;
    let offset_leg_b = head_size + leg_a_encoded.len();

    encode_uint(offset_leg_a as u128, &mut plan_encoded);
    encode_uint(offset_leg_b as u128, &mut plan_encoded);
    encode_address(&plan.token_quote, &mut plan_encoded);
    encode_address(&plan.token_base, &mut plan_encoded);
    encode_uint(plan.direction as u128, &mut plan_encoded);
    encode_uint(plan.amount_in, &mut plan_encoded);
    encode_uint(plan.min_profit, &mut plan_encoded);
    encode_uint(plan.deadline as u128, &mut plan_encoded);
    encode_uint(plan.max_block_number as u128, &mut plan_encoded);

    plan_encoded.extend_from_slice(&leg_a_encoded);
    plan_encoded.extend_from_slice(&leg_b_encoded);

    let mut guards_encoded = Vec::new();
    encode_uint(guards.len() as u128, &mut guards_encoded);
    for g in guards {
        encode_uint(g.kind as u128, &mut guards_encoded);
        encode_address(&g.target, &mut guards_encoded);
        guards_encoded.extend_from_slice(&g.pool_id);
        guards_encoded.extend_from_slice(&g.lo);
        guards_encoded.extend_from_slice(&g.hi);
        encode_uint(g.which as u128, &mut guards_encoded);
    }

    let offset_arg0 = 64;
    let offset_arg1 = 64 + plan_encoded.len();

    encode_uint(offset_arg0 as u128, &mut out);
    encode_uint(offset_arg1 as u128, &mut out);
    out.extend_from_slice(&plan_encoded);
    out.extend_from_slice(&guards_encoded);

    out
}

fn read_uint_u64(word: &[u8]) -> Result<u64, ()> {
    if word.len() != 32 {
        return Err(());
    }
    if word[0..24] != [0u8; 24] {
        return Err(());
    }
    Ok(u64::from_be_bytes(word[24..32].try_into().unwrap()))
}

fn read_uint_u128(word: &[u8]) -> Result<u128, ()> {
    if word.len() != 32 {
        return Err(());
    }
    if word[0..16] != [0u8; 16] {
        return Err(());
    }
    Ok(u128::from_be_bytes(word[16..32].try_into().unwrap()))
}

fn read_address(word: &[u8]) -> Result<[u8; 20], ()> {
    if word.len() != 32 {
        return Err(());
    }
    if word[0..12] != [0u8; 12] {
        return Err(());
    }
    Ok(word[12..32].try_into().unwrap())
}

fn decode_dynamic_bytes_slice(body: &[u8], abs_offset: usize) -> Result<&[u8], ()> {
    if body.len() < abs_offset + 32 {
        return Err(());
    }
    let length = read_uint_u64(&body[abs_offset..abs_offset + 32])? as usize;
    let start = abs_offset + 32;
    if body.len() < start + length {
        return Err(());
    }
    Ok(&body[start..start + length])
}

pub fn decode_execute_arb(data: &[u8]) -> Result<ArbPlan, SignRefused> {
    if data.len() < 4 || data[0..4] != EXECUTE_ARB_SELECTOR {
        return Err(SignRefused("sim_calldata does not decode as an executeArb ArbPlan".into()));
    }
    let body = &data[4..];
    if body.len() < 32 {
        return Err(SignRefused("sim_calldata does not decode as an executeArb ArbPlan".into()));
    }
    let tuple_start = read_uint_u64(&body[0..32])
        .map_err(|_| SignRefused("sim_calldata does not decode as an executeArb ArbPlan".into()))? as usize;
    let head_size = 9 * 32;
    if body.len() < tuple_start + head_size {
        return Err(SignRefused("sim_calldata does not decode as an executeArb ArbPlan".into()));
    }
    let head = &body[tuple_start..tuple_start + head_size];

    let offset_leg_a = read_uint_u64(&head[0..32])
        .map_err(|_| SignRefused("sim_calldata does not decode as an executeArb ArbPlan".into()))? as usize;
    let offset_leg_b = read_uint_u64(&head[32..64])
        .map_err(|_| SignRefused("sim_calldata does not decode as an executeArb ArbPlan".into()))? as usize;
    let token_quote = read_address(&head[64..96])
        .map_err(|_| SignRefused("sim_calldata does not decode as an executeArb ArbPlan".into()))?;
    let token_base = read_address(&head[96..128])
        .map_err(|_| SignRefused("sim_calldata does not decode as an executeArb ArbPlan".into()))?;
    let direction = read_uint_u64(&head[128..160])
        .map_err(|_| SignRefused("sim_calldata does not decode as an executeArb ArbPlan".into()))? as u8;
    let amount_in = read_uint_u128(&head[160..192])
        .map_err(|_| SignRefused("sim_calldata does not decode as an executeArb ArbPlan".into()))?;
    let min_profit = read_uint_u128(&head[192..224])
        .map_err(|_| SignRefused("sim_calldata does not decode as an executeArb ArbPlan".into()))?;
    let deadline = read_uint_u64(&head[224..256])
        .map_err(|_| SignRefused("sim_calldata does not decode as an executeArb ArbPlan".into()))?;
    let max_block_number = read_uint_u64(&head[256..288])
        .map_err(|_| SignRefused("sim_calldata does not decode as an executeArb ArbPlan".into()))?;

    let leg_a_bytes = decode_dynamic_bytes_slice(body, tuple_start + offset_leg_a)
        .map_err(|_| SignRefused("sim_calldata does not decode as an executeArb ArbPlan".into()))?;
    let leg_b_bytes = decode_dynamic_bytes_slice(body, tuple_start + offset_leg_b)
        .map_err(|_| SignRefused("sim_calldata does not decode as an executeArb ArbPlan".into()))?;

    Ok(ArbPlan {
        leg_a: leg_a_bytes.to_vec(),
        leg_b: leg_b_bytes.to_vec(),
        token_quote,
        token_base,
        direction,
        amount_in,
        min_profit,
        deadline,
        max_block_number,
    })
}

pub fn decode_execute_arb_guarded(data: &[u8]) -> Result<(ArbPlan, Vec<PoolGuard>), SignRefused> {
    if data.len() < 4 || data[0..4] != EXECUTE_ARB_GUARDED_SELECTOR {
        return Err(SignRefused("calldata does not decode as an executeArbGuarded plan".into()));
    }
    let body = &data[4..];
    if body.len() < 64 {
        return Err(SignRefused("calldata does not decode as an executeArbGuarded plan".into()));
    }
    let plan_offset = read_uint_u64(&body[0..32])
        .map_err(|_| SignRefused("calldata does not decode as an executeArbGuarded plan".into()))? as usize;
    let guards_offset = read_uint_u64(&body[32..64])
        .map_err(|_| SignRefused("calldata does not decode as an executeArbGuarded plan".into()))? as usize;

    let head_size = 9 * 32;
    if body.len() < plan_offset + head_size {
        return Err(SignRefused("calldata does not decode as an executeArbGuarded plan".into()));
    }
    let plan_head = &body[plan_offset..plan_offset + head_size];

    let offset_leg_a = read_uint_u64(&plan_head[0..32])
        .map_err(|_| SignRefused("calldata does not decode as an executeArbGuarded plan".into()))? as usize;
    let offset_leg_b = read_uint_u64(&plan_head[32..64])
        .map_err(|_| SignRefused("calldata does not decode as an executeArbGuarded plan".into()))? as usize;
    let token_quote = read_address(&plan_head[64..96])
        .map_err(|_| SignRefused("calldata does not decode as an executeArbGuarded plan".into()))?;
    let token_base = read_address(&plan_head[96..128])
        .map_err(|_| SignRefused("calldata does not decode as an executeArbGuarded plan".into()))?;
    let direction = read_uint_u64(&plan_head[128..160])
        .map_err(|_| SignRefused("calldata does not decode as an executeArbGuarded plan".into()))? as u8;
    let amount_in = read_uint_u128(&plan_head[160..192])
        .map_err(|_| SignRefused("calldata does not decode as an executeArbGuarded plan".into()))?;
    let min_profit = read_uint_u128(&plan_head[192..224])
        .map_err(|_| SignRefused("calldata does not decode as an executeArbGuarded plan".into()))?;
    let deadline = read_uint_u64(&plan_head[224..256])
        .map_err(|_| SignRefused("calldata does not decode as an executeArbGuarded plan".into()))?;
    let max_block_number = read_uint_u64(&plan_head[256..288])
        .map_err(|_| SignRefused("calldata does not decode as an executeArbGuarded plan".into()))?;

    let leg_a_bytes = decode_dynamic_bytes_slice(body, plan_offset + offset_leg_a)
        .map_err(|_| SignRefused("calldata does not decode as an executeArbGuarded plan".into()))?;
    let leg_b_bytes = decode_dynamic_bytes_slice(body, plan_offset + offset_leg_b)
        .map_err(|_| SignRefused("calldata does not decode as an executeArbGuarded plan".into()))?;

    let plan = ArbPlan {
        leg_a: leg_a_bytes.to_vec(),
        leg_b: leg_b_bytes.to_vec(),
        token_quote,
        token_base,
        direction,
        amount_in,
        min_profit,
        deadline,
        max_block_number,
    };

    if body.len() < guards_offset + 32 {
        return Err(SignRefused("calldata does not decode as an executeArbGuarded plan".into()));
    }
    let guard_count = read_uint_u64(&body[guards_offset..guards_offset + 32])
        .map_err(|_| SignRefused("calldata does not decode as an executeArbGuarded plan".into()))? as usize;
    let guards_payload_start = guards_offset + 32;
    let guard_size = 6 * 32; // 192 bytes
    let expected_end = guards_payload_start + guard_count * guard_size;
    if body.len() != expected_end {
        return Err(SignRefused("calldata does not decode as an executeArbGuarded plan".into()));
    }

    let mut guards = Vec::with_capacity(guard_count);
    for i in 0..guard_count {
        let g_off = guards_payload_start + i * guard_size;
        let g_data = &body[g_off..g_off + guard_size];
        let kind = read_uint_u64(&g_data[0..32])
            .map_err(|_| SignRefused("calldata does not decode as an executeArbGuarded plan".into()))? as u8;
        let target = read_address(&g_data[32..64])
            .map_err(|_| SignRefused("calldata does not decode as an executeArbGuarded plan".into()))?;
        let pool_id: [u8; 32] = g_data[64..96].try_into().unwrap();
        let lo: [u8; 32] = g_data[96..128].try_into().unwrap();
        let hi: [u8; 32] = g_data[128..160].try_into().unwrap();
        let which = read_uint_u64(&g_data[160..192])
            .map_err(|_| SignRefused("calldata does not decode as an executeArbGuarded plan".into()))? as u8;

        guards.push(PoolGuard {
            kind,
            target,
            pool_id,
            lo,
            hi,
            which,
        });
    }

    Ok((plan, guards))
}

pub fn extract_leg_target_info(leg_bytes: &[u8]) -> (String, String, [u8; 32]) {
    let n = leg_bytes.len();
    if n == 96 {
        if leg_bytes[0..24] == [0u8; 24] && leg_bytes[24..32] == [0, 0, 0, 0, 0, 0, 0, 2] {
            let pair = format!("0x{}", hex::encode(&leg_bytes[44..64]));
            return ("v2".to_string(), pair, [0u8; 32]);
        }
    } else if n == 20 {
        return ("v3".to_string(), format!("0x{}", hex::encode(leg_bytes)), [0u8; 32]);
    } else if n == 32 && leg_bytes[0..12] == [0u8; 12] {
        return ("v3".to_string(), format!("0x{}", hex::encode(&leg_bytes[12..])), [0u8; 32]);
    } else if n >= 160 {
        let w0_clean = leg_bytes[0..12] == [0u8; 12];
        let w1_clean = leg_bytes[32..44] == [0u8; 12];
        let w2_clean = leg_bytes[64..93] == [0u8; 29]; // uint24
        let w3_sign = leg_bytes[96];
        let w3_clean = if w3_sign == 0 {
            leg_bytes[96..125] == [0u8; 29]
        } else if w3_sign == 0xff {
            leg_bytes[96..125] == [0xffu8; 29]
        } else {
            false
        };
        let w4_clean = leg_bytes[128..140] == [0u8; 12];
        if w0_clean && w1_clean && w2_clean && w3_clean && w4_clean {
            let pid = keccak256(&leg_bytes[..160]);
            return ("v4".to_string(), POOL_MANAGER.to_string(), pid);
        }
    }
    ("unknown".to_string(), String::new(), [0u8; 32])
}

pub fn parse_leg_pool_id(leg: &[u8]) -> Result<String, SignRefused> {
    let n = leg.len();
    if n == 20 {
        return Ok(format!("0x{}", hex::encode(leg)));
    }
    if n == 32 {
        if leg[0..12] != [0u8; 12] {
            return Err(SignRefused("V3 leg: address word has dirty upper bits".into()));
        }
        return Ok(format!("0x{}", hex::encode(&leg[12..])));
    }
    if n == 96 {
        if leg[0..24] != [0u8; 24] || leg[24..32] != [0, 0, 0, 0, 0, 0, 0, 2] {
            return Err(SignRefused("V2 leg kind must be 2".into()));
        }
        if leg[32..44] != [0u8; 12] {
            return Err(SignRefused("V2 leg: address word has dirty upper bits".into()));
        }
        let pair = format!("0x{}", hex::encode(&leg[44..64]));
        if leg[64..88] != [0u8; 24] {
            return Err(SignRefused("V2 leg fee bps out of range".into()));
        }
        let fee = u64::from_be_bytes(leg[88..96].try_into().unwrap());
        if fee >= 10_000 {
            return Err(SignRefused("V2 leg fee bps out of range".into()));
        }
        return Ok(pair);
    }
    if n == 160 {
        if leg[0..12] != [0u8; 12] {
            return Err(SignRefused("V4 currency0: address word has dirty upper bits".into()));
        }
        if leg[32..44] != [0u8; 12] {
            return Err(SignRefused("V4 currency1: address word has dirty upper bits".into()));
        }
        if leg[128..140] != [0u8; 12] {
            return Err(SignRefused("V4 hooks: address word has dirty upper bits".into()));
        }
        let id = keccak256(leg);
        return Ok(format!("0x{}", hex::encode(id)));
    }
    Err(SignRefused(format!("unsupported leg length {n}")))
}

pub fn parse_leg_pool_id_str(leg_hex: &str) -> Result<String, SignRefused> {
    if !leg_hex.starts_with("0x") {
        return Err(SignRefused("leg is not 0x hex".into()));
    }
    let leg_bytes = hex::decode(&leg_hex[2..])
        .map_err(|_| SignRefused("leg is not 0x hex".into()))?;
    parse_leg_pool_id(&leg_bytes)
}
