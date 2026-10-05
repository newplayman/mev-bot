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

pub fn to_checksum_address(addr: &[u8; 20]) -> String {
    let hex_lower = hex::encode(addr);
    let hash = keccak256(hex_lower.as_bytes());
    let mut out = String::with_capacity(42);
    out.push_str("0x");
    for (i, c) in hex_lower.chars().enumerate() {
        if c.is_ascii_digit() {
            out.push(c);
        } else {
            let hash_byte = hash[i / 2];
            let nibble = if i % 2 == 0 {
                hash_byte >> 4
            } else {
                hash_byte & 0x0f
            };
            if nibble >= 8 {
                out.push(c.to_ascii_uppercase());
            } else {
                out.push(c);
            }
        }
    }
    out
}

pub fn is_checksum_address(addr: &str) -> bool {
    if !addr.starts_with("0x") || addr.len() != 42 {
        return false;
    }
    let hex_part = match addr.get(2..) {
        Some(s) => s,
        None => return false,
    };
    if !hex_part.chars().all(|c| c.is_ascii_hexdigit()) {
        return false;
    }
    let mut bytes = [0u8; 20];
    if hex::decode_to_slice(hex_part, &mut bytes).is_err() {
        return false;
    }
    let expected = to_checksum_address(&bytes);
    addr == expected
}

fn read_uint_u64(word: &[u8]) -> Result<u64, ()> {
    if word.len() != 32 {
        return Err(());
    }
    let prefix = word.get(0..24).ok_or(())?;
    if prefix != [0u8; 24] {
        return Err(());
    }
    let bytes = word.get(24..32).ok_or(())?;
    let arr: [u8; 8] = bytes.try_into().map_err(|_| ())?;
    Ok(u64::from_be_bytes(arr))
}

fn read_uint_u128(word: &[u8]) -> Result<u128, ()> {
    if word.len() != 32 {
        return Err(());
    }
    let prefix = word.get(0..16).ok_or(())?;
    if prefix != [0u8; 16] {
        return Err(());
    }
    let bytes = word.get(16..32).ok_or(())?;
    let arr: [u8; 16] = bytes.try_into().map_err(|_| ())?;
    Ok(u128::from_be_bytes(arr))
}

fn read_address(word: &[u8]) -> Result<[u8; 20], ()> {
    if word.len() != 32 {
        return Err(());
    }
    let prefix = word.get(0..12).ok_or(())?;
    if prefix != [0u8; 12] {
        return Err(());
    }
    let bytes = word.get(12..32).ok_or(())?;
    let arr: [u8; 20] = bytes.try_into().map_err(|_| ())?;
    Ok(arr)
}

fn decode_dynamic_bytes_slice(body: &[u8], abs_offset: usize) -> Result<&[u8], ()> {
    let len_end = abs_offset.checked_add(32).ok_or(())?;
    let len_word = body.get(abs_offset..len_end).ok_or(())?;
    let length = usize::try_from(read_uint_u64(len_word)?).map_err(|_| ())?;
    let start = len_end;
    let end = start.checked_add(length).ok_or(())?;
    body.get(start..end).ok_or(())
}

pub fn decode_execute_arb(data: &[u8]) -> Result<ArbPlan, SignRefused> {
    let err = || SignRefused("sim_calldata does not decode as an executeArb ArbPlan".into());
    if data.len() < 4 || data.get(0..4) != Some(&EXECUTE_ARB_SELECTOR) {
        return Err(err());
    }
    let body = data.get(4..).ok_or_else(err)?;
    let tuple_start_word = body.get(0..32).ok_or_else(err)?;
    let tuple_start = usize::try_from(read_uint_u64(tuple_start_word).map_err(|_| err())?)
        .map_err(|_| err())?;
    let head_size = 9usize.checked_mul(32).ok_or_else(err)?;
    let head_end = tuple_start.checked_add(head_size).ok_or_else(err)?;
    let head = body.get(tuple_start..head_end).ok_or_else(err)?;

    let offset_leg_a = usize::try_from(read_uint_u64(head.get(0..32).ok_or_else(err)?).map_err(|_| err())?).map_err(|_| err())?;
    let offset_leg_b = usize::try_from(read_uint_u64(head.get(32..64).ok_or_else(err)?).map_err(|_| err())?).map_err(|_| err())?;
    let token_quote = read_address(head.get(64..96).ok_or_else(err)?).map_err(|_| err())?;
    let token_base = read_address(head.get(96..128).ok_or_else(err)?).map_err(|_| err())?;
    let direction = read_uint_u64(head.get(128..160).ok_or_else(err)?).map_err(|_| err())? as u8;
    let amount_in = read_uint_u128(head.get(160..192).ok_or_else(err)?).map_err(|_| err())?;
    let min_profit = read_uint_u128(head.get(192..224).ok_or_else(err)?).map_err(|_| err())?;
    let deadline = read_uint_u64(head.get(224..256).ok_or_else(err)?).map_err(|_| err())?;
    let max_block_number = read_uint_u64(head.get(256..288).ok_or_else(err)?).map_err(|_| err())?;

    let leg_a_abs = tuple_start.checked_add(offset_leg_a).ok_or_else(err)?;
    let leg_b_abs = tuple_start.checked_add(offset_leg_b).ok_or_else(err)?;
    let leg_a_bytes = decode_dynamic_bytes_slice(body, leg_a_abs).map_err(|_| err())?;
    let leg_b_bytes = decode_dynamic_bytes_slice(body, leg_b_abs).map_err(|_| err())?;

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
    let err = || SignRefused("calldata does not decode as an executeArbGuarded plan".into());
    if data.len() < 4 || data.get(0..4) != Some(&EXECUTE_ARB_GUARDED_SELECTOR) {
        return Err(err());
    }
    let body = data.get(4..).ok_or_else(err)?;
    let plan_offset_word = body.get(0..32).ok_or_else(err)?;
    let guards_offset_word = body.get(32..64).ok_or_else(err)?;
    let plan_offset = usize::try_from(read_uint_u64(plan_offset_word).map_err(|_| err())?).map_err(|_| err())?;
    let guards_offset = usize::try_from(read_uint_u64(guards_offset_word).map_err(|_| err())?).map_err(|_| err())?;

    let head_size = 9usize.checked_mul(32).ok_or_else(err)?;
    let plan_end = plan_offset.checked_add(head_size).ok_or_else(err)?;
    let plan_head = body.get(plan_offset..plan_end).ok_or_else(err)?;

    let offset_leg_a = usize::try_from(read_uint_u64(plan_head.get(0..32).ok_or_else(err)?).map_err(|_| err())?).map_err(|_| err())?;
    let offset_leg_b = usize::try_from(read_uint_u64(plan_head.get(32..64).ok_or_else(err)?).map_err(|_| err())?).map_err(|_| err())?;
    let token_quote = read_address(plan_head.get(64..96).ok_or_else(err)?).map_err(|_| err())?;
    let token_base = read_address(plan_head.get(96..128).ok_or_else(err)?).map_err(|_| err())?;
    let direction = read_uint_u64(plan_head.get(128..160).ok_or_else(err)?).map_err(|_| err())? as u8;
    let amount_in = read_uint_u128(plan_head.get(160..192).ok_or_else(err)?).map_err(|_| err())?;
    let min_profit = read_uint_u128(plan_head.get(192..224).ok_or_else(err)?).map_err(|_| err())?;
    let deadline = read_uint_u64(plan_head.get(224..256).ok_or_else(err)?).map_err(|_| err())?;
    let max_block_number = read_uint_u64(plan_head.get(256..288).ok_or_else(err)?).map_err(|_| err())?;

    let leg_a_abs = plan_offset.checked_add(offset_leg_a).ok_or_else(err)?;
    let leg_b_abs = plan_offset.checked_add(offset_leg_b).ok_or_else(err)?;
    let leg_a_bytes = decode_dynamic_bytes_slice(body, leg_a_abs).map_err(|_| err())?;
    let leg_b_bytes = decode_dynamic_bytes_slice(body, leg_b_abs).map_err(|_| err())?;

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

    let guards_len_end = guards_offset.checked_add(32).ok_or_else(err)?;
    let guard_count_word = body.get(guards_offset..guards_len_end).ok_or_else(err)?;
    let guard_count = usize::try_from(read_uint_u64(guard_count_word).map_err(|_| err())?).map_err(|_| err())?;
    let guards_payload_start = guards_len_end;
    let guard_size = 6usize.checked_mul(32).ok_or_else(err)?; // 192 bytes
    let total_guards_bytes = guard_count.checked_mul(guard_size).ok_or_else(err)?;
    let expected_end = guards_payload_start.checked_add(total_guards_bytes).ok_or_else(err)?;
    if body.len() != expected_end {
        return Err(err());
    }

    let mut guards = Vec::with_capacity(guard_count);
    for i in 0..guard_count {
        let i_offset = i.checked_mul(guard_size).ok_or_else(err)?;
        let g_off = guards_payload_start.checked_add(i_offset).ok_or_else(err)?;
        let g_end = g_off.checked_add(guard_size).ok_or_else(err)?;
        let g_data = body.get(g_off..g_end).ok_or_else(err)?;

        let kind = read_uint_u64(g_data.get(0..32).ok_or_else(err)?).map_err(|_| err())? as u8;
        let target = read_address(g_data.get(32..64).ok_or_else(err)?).map_err(|_| err())?;
        let pool_id: [u8; 32] = g_data.get(64..96).and_then(|s| s.try_into().ok()).ok_or_else(err)?;
        let lo: [u8; 32] = g_data.get(96..128).and_then(|s| s.try_into().ok()).ok_or_else(err)?;
        let hi: [u8; 32] = g_data.get(128..160).and_then(|s| s.try_into().ok()).ok_or_else(err)?;
        let which = read_uint_u64(g_data.get(160..192).ok_or_else(err)?).map_err(|_| err())? as u8;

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
        if leg_bytes.get(0..24) == Some(&[0u8; 24]) && leg_bytes.get(24..32) == Some(&[0, 0, 0, 0, 0, 0, 0, 2]) {
            if let Some(pair_slice) = leg_bytes.get(44..64) {
                let pair = format!("0x{}", hex::encode(pair_slice));
                return ("v2".to_string(), pair, [0u8; 32]);
            }
        }
    } else if n == 20 {
        return ("v3".to_string(), format!("0x{}", hex::encode(leg_bytes)), [0u8; 32]);
    } else if n == 32 && leg_bytes.get(0..12) == Some(&[0u8; 12]) {
        if let Some(addr_slice) = leg_bytes.get(12..) {
            return ("v3".to_string(), format!("0x{}", hex::encode(addr_slice)), [0u8; 32]);
        }
    } else if n >= 160 {
        let w0_clean = leg_bytes.get(0..12) == Some(&[0u8; 12]);
        let w1_clean = leg_bytes.get(32..44) == Some(&[0u8; 12]);
        let w2_clean = leg_bytes.get(64..93) == Some(&[0u8; 29]); // uint24
        let w3_sign = leg_bytes.get(96).copied();
        let w3_clean = if w3_sign == Some(0) {
            leg_bytes.get(96..125) == Some(&[0u8; 29])
        } else if w3_sign == Some(0xff) {
            leg_bytes.get(96..125) == Some(&[0xffu8; 29])
        } else {
            false
        };
        let w4_clean = leg_bytes.get(128..140) == Some(&[0u8; 12]);
        if w0_clean && w1_clean && w2_clean && w3_clean && w4_clean {
            if let Some(prefix_160) = leg_bytes.get(..160) {
                let pid = keccak256(prefix_160);
                return ("v4".to_string(), POOL_MANAGER.to_string(), pid);
            }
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
        if leg.get(0..12) != Some(&[0u8; 12]) {
            return Err(SignRefused("V3 leg: address word has dirty upper bits".into()));
        }
        let addr_slice = leg.get(12..).ok_or_else(|| SignRefused("V3 leg invalid".into()))?;
        return Ok(format!("0x{}", hex::encode(addr_slice)));
    }
    if n == 96 {
        if leg.get(0..24) != Some(&[0u8; 24]) || leg.get(24..32) != Some(&[0, 0, 0, 0, 0, 0, 0, 2]) {
            return Err(SignRefused("V2 leg kind must be 2".into()));
        }
        if leg.get(32..44) != Some(&[0u8; 12]) {
            return Err(SignRefused("V2 leg: address word has dirty upper bits".into()));
        }
        let pair_slice = leg.get(44..64).ok_or_else(|| SignRefused("V2 leg invalid".into()))?;
        let pair = format!("0x{}", hex::encode(pair_slice));
        if leg.get(64..88) != Some(&[0u8; 24]) {
            return Err(SignRefused("V2 leg fee bps out of range".into()));
        }
        let fee_slice = leg.get(88..96).ok_or_else(|| SignRefused("V2 leg invalid".into()))?;
        let fee_bytes: [u8; 8] = fee_slice.try_into().map_err(|_| SignRefused("V2 leg invalid".into()))?;
        let fee = u64::from_be_bytes(fee_bytes);
        if fee >= 10_000 {
            return Err(SignRefused("V2 leg fee bps out of range".into()));
        }
        return Ok(pair);
    }
    if n == 160 {
        if leg.get(0..12) != Some(&[0u8; 12]) {
            return Err(SignRefused("V4 currency0: address word has dirty upper bits".into()));
        }
        if leg.get(32..44) != Some(&[0u8; 12]) {
            return Err(SignRefused("V4 currency1: address word has dirty upper bits".into()));
        }
        if leg.get(128..140) != Some(&[0u8; 12]) {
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
    let hex_part = leg_hex.get(2..).unwrap_or("");
    let leg_bytes = hex::decode(hex_part)
        .map_err(|_| SignRefused("leg is not 0x hex".into()))?;
    parse_leg_pool_id(&leg_bytes)
}
