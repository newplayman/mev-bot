use crate::types::{LegInfo, POOL_MANAGER, WETH_ADDR, ZERO_ADDRESS};
use alloy_primitives::U256;
use tiny_keccak::{Hasher, Keccak};

pub fn keccak256(data: &[u8]) -> [u8; 32] {
    let mut hasher = Keccak::v256();
    let mut output = [0u8; 32];
    hasher.update(data);
    hasher.finalize(&mut output);
    output
}

pub fn addr_word(slice: &[u8]) -> String {
    format!("0x{}", hex::encode(&slice[12..32])).to_lowercase()
}

pub fn currency_token(addr: &str) -> String {
    let s = addr.to_lowercase();
    if s == ZERO_ADDRESS {
        WETH_ADDR.to_lowercase()
    } else {
        s
    }
}

pub fn classify_leg(leg: &[u8]) -> LegInfo {
    let n = leg.len();
    if n == 20 {
        return LegInfo {
            kind: "v3".to_string(),
            pool: format!("0x{}", hex::encode(leg)).to_lowercase(),
            pool_id: String::new(),
            hooks: String::new(),
            tokens: vec![],
            fee: 0,
            detail: String::new(),
        };
    }
    if n == 32 && leg[..12] == [0u8; 12] {
        return LegInfo {
            kind: "v3".to_string(),
            pool: format!("0x{}", hex::encode(&leg[12..32])).to_lowercase(),
            pool_id: String::new(),
            hooks: String::new(),
            tokens: vec![],
            fee: 0,
            detail: String::new(),
        };
    }
    if n == 96 {
        let kind = U256::from_be_slice(&leg[0..32]);
        if kind == U256::from(2) {
            return LegInfo {
                kind: "v2".to_string(),
                pool: addr_word(&leg[32..64]),
                pool_id: String::new(),
                hooks: String::new(),
                tokens: vec![],
                fee: U256::from_be_slice(&leg[64..96]).to::<u32>(),
                detail: String::new(),
            };
        }
    }
    if n == 160 {
        let pool_id_bytes = keccak256(leg);
        let pool_id = format!("0x{}", hex::encode(pool_id_bytes));
        let token0 = addr_word(&leg[0..32]);
        let token1 = addr_word(&leg[32..64]);
        let fee = U256::from_be_slice(&leg[64..96]).to::<u32>();
        let hooks = addr_word(&leg[128..160]);

        return LegInfo {
            kind: "v4".to_string(),
            pool: String::new(),
            pool_id,
            hooks,
            tokens: vec![token0, token1],
            fee,
            detail: String::new(),
        };
    }

    LegInfo {
        kind: "unknown".to_string(),
        pool: String::new(),
        pool_id: String::new(),
        hooks: String::new(),
        tokens: vec![],
        fee: 0,
        detail: format!("leg length {} matches no ArbExecutorV1 leg encoding", n),
    }
}

pub fn extract_leg_target_info(leg: &[u8]) -> (String, String, [u8; 32]) {
    let n = leg.len();
    if n == 96 {
        let kind = U256::from_be_slice(&leg[0..32]);
        if kind == U256::from(2) {
            let pair = format!("0x{}", hex::encode(&leg[44..64])).to_lowercase();
            return ("v2".to_string(), pair, [0u8; 32]);
        }
    } else if n == 20 {
        return ("v3".to_string(), format!("0x{}", hex::encode(leg)).to_lowercase(), [0u8; 32]);
    } else if n == 32 && leg[..12] == [0u8; 12] {
        return ("v3".to_string(), format!("0x{}", hex::encode(&leg[12..32])).to_lowercase(), [0u8; 32]);
    } else if n >= 160 {
        let pid = keccak256(&leg[0..160]);
        return ("v4".to_string(), POOL_MANAGER.to_lowercase(), pid);
    }

    ("unknown".to_string(), String::new(), [0u8; 32])
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_classify_v2() {
        let mut leg = vec![0u8; 96];
        leg[31] = 2; // kind = 2
        leg[63] = 0x11; // pool ends in 0x11
        leg[95] = 30; // fee = 30
        let info = classify_leg(&leg);
        assert_eq!(info.kind, "v2");
        assert_eq!(info.fee, 30);
    }
}
