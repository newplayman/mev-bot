use std::fmt;

#[derive(Clone, PartialEq, Eq)]
pub struct ArbPlan {
    pub leg_a: Vec<u8>,
    pub leg_b: Vec<u8>,
    pub token_quote: [u8; 20],
    pub token_base: [u8; 20],
    pub direction: u8,
    pub amount_in: u128,
    pub min_profit: u128,
    pub deadline: u64,
    pub max_block_number: u64,
}

impl fmt::Debug for ArbPlan {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("ArbPlan")
            .field("leg_a", &format!("0x{}", hex::encode(&self.leg_a)))
            .field("leg_b", &format!("0x{}", hex::encode(&self.leg_b)))
            .field("token_quote", &format!("0x{}", hex::encode(self.token_quote)))
            .field("token_base", &format!("0x{}", hex::encode(self.token_base)))
            .field("direction", &self.direction)
            .field("amount_in", &self.amount_in)
            .field("min_profit", &self.min_profit)
            .field("deadline", &self.deadline)
            .field("max_block_number", &self.max_block_number)
            .finish()
    }
}

#[derive(Clone, PartialEq, Eq)]
pub struct PoolGuard {
    pub kind: u8,
    pub target: [u8; 20],
    pub pool_id: [u8; 32],
    pub lo: [u8; 32],
    pub hi: [u8; 32],
    pub which: u8,
}

impl fmt::Debug for PoolGuard {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("PoolGuard")
            .field("kind", &self.kind)
            .field("target", &format!("0x{}", hex::encode(self.target)))
            .field("pool_id", &format!("0x{}", hex::encode(self.pool_id)))
            .field("lo", &format!("0x{}", hex::encode(self.lo)))
            .field("hi", &format!("0x{}", hex::encode(self.hi)))
            .field("which", &self.which)
            .finish()
    }
}

#[derive(Clone, PartialEq, Eq)]
pub struct SignedExecArb {
    pub raw: Vec<u8>,
    pub tx_hash: String,
    pub nonce: u64,
    pub to: String,
    pub gas_limit: u64,
    pub max_fee_per_gas: u128,
    pub max_priority_fee_per_gas: u128,
    pub plan: ArbPlan,
}

impl SignedExecArb {
    pub fn raw_hex(&self) -> String {
        format!("0x{}", hex::encode(&self.raw))
    }
}

impl fmt::Debug for SignedExecArb {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "SignedExecArb(tx_hash={}, nonce={})", self.tx_hash, self.nonce)
    }
}
