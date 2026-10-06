use alloy_primitives::U256;
use alloy_sol_types::{sol, SolCall};

sol! {
    #[derive(Debug, PartialEq, Eq)]
    struct ArbPlan {
        bytes legA;
        bytes legB;
        address tokenQuote;
        address tokenBase;
        uint8 direction;
        uint256 amountIn;
        uint256 minProfit;
        uint256 deadline;
        uint256 maxBlockNumber;
    }

    #[derive(Debug, PartialEq, Eq)]
    struct PoolGuard {
        uint8 kind;
        address target;
        bytes32 poolId;
        uint256 lo;
        uint256 hi;
        uint8 which;
    }

    function executeArb(ArbPlan plan) external;
    function executeArbGuarded(ArbPlan plan, PoolGuard[] guards) external;
}

pub fn encode_execute_arb(plan: &ArbPlan) -> Vec<u8> {
    executeArbCall {
        plan: plan.clone(),
    }
    .abi_encode()
}

pub fn encode_execute_arb_hex(plan: &ArbPlan) -> String {
    format!("0x{}", hex::encode(encode_execute_arb(plan)))
}

pub fn encode_execute_arb_guarded(plan: &ArbPlan, guards: &[PoolGuard]) -> Vec<u8> {
    executeArbGuardedCall {
        plan: plan.clone(),
        guards: guards.to_vec(),
    }
    .abi_encode()
}

pub fn encode_execute_arb_guarded_hex(plan: &ArbPlan, guards: &[PoolGuard]) -> String {
    format!("0x{}", hex::encode(encode_execute_arb_guarded(plan, guards)))
}

/// Hand-encoder matching tools/live/arbplan.py verbatim for bit-for-bit sanity verification
pub fn hand_encode_execute_arb_guarded(plan: &ArbPlan, guards: &[PoolGuard]) -> Vec<u8> {
    let mut out = Vec::new();
    // Selector 0x38c73b70
    out.extend_from_slice(&[0x38, 0xc7, 0x3b, 0x70]);

    // Encode plan tuple
    let num_members = 9usize;
    let tuple_head_size = num_members * 32;

    fn encode_dynamic_bytes(b: &[u8]) -> Vec<u8> {
        let mut res = Vec::new();
        let len_u256 = U256::from(b.len());
        res.extend_from_slice(&len_u256.to_be_bytes::<32>());
        res.extend_from_slice(b);
        let pad = b.len().div_ceil(32) * 32 - b.len();
        res.extend(std::iter::repeat_n(0u8, pad));
        res
    }

    let leg_a_enc = encode_dynamic_bytes(&plan.legA);
    let leg_b_enc = encode_dynamic_bytes(&plan.legB);
    let offset_leg_a = U256::from(tuple_head_size);
    let offset_leg_b = U256::from(tuple_head_size + leg_a_enc.len());

    let mut plan_encoded = Vec::new();
    plan_encoded.extend_from_slice(&offset_leg_a.to_be_bytes::<32>());
    plan_encoded.extend_from_slice(&offset_leg_b.to_be_bytes::<32>());
    // tokenQuote right-aligned in 32 bytes
    let mut tq_word = [0u8; 32];
    tq_word[12..32].copy_from_slice(plan.tokenQuote.as_slice());
    plan_encoded.extend_from_slice(&tq_word);
    // tokenBase right-aligned in 32 bytes
    let mut tb_word = [0u8; 32];
    tb_word[12..32].copy_from_slice(plan.tokenBase.as_slice());
    plan_encoded.extend_from_slice(&tb_word);

    plan_encoded.extend_from_slice(&U256::from(plan.direction).to_be_bytes::<32>());
    plan_encoded.extend_from_slice(&plan.amountIn.to_be_bytes::<32>());
    plan_encoded.extend_from_slice(&plan.minProfit.to_be_bytes::<32>());
    plan_encoded.extend_from_slice(&plan.deadline.to_be_bytes::<32>());
    plan_encoded.extend_from_slice(&plan.maxBlockNumber.to_be_bytes::<32>());
    plan_encoded.extend_from_slice(&leg_a_enc);
    plan_encoded.extend_from_slice(&leg_b_enc);

    // Encode guards
    let mut guards_encoded = Vec::new();
    guards_encoded.extend_from_slice(&U256::from(guards.len()).to_be_bytes::<32>());
    for g in guards {
        guards_encoded.extend_from_slice(&U256::from(g.kind).to_be_bytes::<32>());
        let mut target_word = [0u8; 32];
        target_word[12..32].copy_from_slice(g.target.as_slice());
        guards_encoded.extend_from_slice(&target_word);
        guards_encoded.extend_from_slice(g.poolId.as_slice());
        guards_encoded.extend_from_slice(&g.lo.to_be_bytes::<32>());
        guards_encoded.extend_from_slice(&g.hi.to_be_bytes::<32>());
        guards_encoded.extend_from_slice(&U256::from(g.which).to_be_bytes::<32>());
    }

    let offset_arg0 = U256::from(64);
    let offset_arg1 = U256::from(64 + plan_encoded.len());

    out.extend_from_slice(&offset_arg0.to_be_bytes::<32>());
    out.extend_from_slice(&offset_arg1.to_be_bytes::<32>());
    out.extend_from_slice(&plan_encoded);
    out.extend_from_slice(&guards_encoded);

    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use alloy_primitives::{Address, Bytes, FixedBytes};

    #[test]
    fn test_sol_vs_hand_encoder() {
        let plan = ArbPlan {
            legA: Bytes::from(vec![1, 2, 3]),
            legB: Bytes::from(vec![4, 5, 6, 7]),
            tokenQuote: Address::repeat_byte(0x11),
            tokenBase: Address::repeat_byte(0x22),
            direction: 1,
            amountIn: U256::from(1000),
            minProfit: U256::from(50),
            deadline: U256::from(1234567),
            maxBlockNumber: U256::from(99999999),
        };
        let guards = vec![PoolGuard {
            kind: 1,
            target: Address::repeat_byte(0x33),
            poolId: FixedBytes::ZERO,
            lo: U256::from(10),
            hi: U256::from(20),
            which: 0,
        }];

        let alloy_bytes = encode_execute_arb_guarded(&plan, &guards);
        let hand_bytes = hand_encode_execute_arb_guarded(&plan, &guards);
        assert_eq!(alloy_bytes, hand_bytes, "alloy encoding and hand encoding must match byte-for-byte");
    }
}
