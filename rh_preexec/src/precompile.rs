use alloy_primitives::{address, Address, Bytes, U256};
use revm::{
    context_interface::ContextTr,
    inspector::Inspector,
    interpreter::{
        CallInputs, CallOutcome, Gas, InstructionResult, InterpreterResult, InterpreterTypes,
    },
};

pub const ARB_SYS_ADDRESS: Address = address!("0000000000000000000000000000000000000064");
pub const ARB_GAS_INFO_ADDRESS: Address = address!("000000000000000000000000000000000000006c");

// ArbSys function selectors
pub const SEL_ARB_BLOCK_NUMBER: [u8; 4] = [0xa3, 0xb1, 0xb3, 0x1d]; // arbBlockNumber()
pub const SEL_ARB_CHAIN_ID: [u8; 4] = [0xd1, 0x27, 0xf5, 0x4a]; // arbChainID()
pub const SEL_ARB_OS_VERSION: [u8; 4] = [0x05, 0x10, 0x38, 0xf2]; // arbOSVersion()
pub const SEL_ARB_BLOCK_HASH: [u8; 4] = [0x2b, 0x40, 0x7a, 0x82]; // arbBlockHash(uint256)

// ArbGasInfo function selectors
pub const SEL_GET_PRICES_IN_WEI: [u8; 4] = [0x41, 0xb2, 0x47, 0xa8]; // getPricesInWei()
pub const SEL_GET_PRICES_IN_WEI_ALT: [u8; 4] = [0x5d, 0x9e, 0xc8, 0xec];
pub const SEL_GET_PRICES_IN_ARB_GAS: [u8; 4] = [0x02, 0x19, 0x9f, 0x34]; // getPricesInArbGas()
pub const SEL_GET_PRICES_IN_ARB_GAS_ALT: [u8; 4] = [0x32, 0x13, 0x03, 0x10];
pub const SEL_GET_GAS_ACCOUNTING_PARAMS: [u8; 4] = [0x61, 0x2a, 0xf1, 0x78]; // getGasAccountingParams()
pub const SEL_GET_GAS_ACCOUNTING_PARAMS_FAST: [u8; 4] = [0xd1, 0x28, 0x13, 0x1c]; // getGasAccountingParamsFast()
pub const SEL_GET_GAS_ACCOUNTING_PARAMS_ALT: [u8; 4] = [0x6b, 0xc4, 0x3d, 0xfd];
pub const SEL_GET_L1_BASE_FEE_ESTIMATE: [u8; 4] = [0xf5, 0xd6, 0xde, 0xd7]; // getL1BaseFeeEstimate()
pub const SEL_GET_L1_BASE_FEE_ESTIMATE_ALT: [u8; 4] = [0xf5, 0xd9, 0x00, 0xdc];
pub const SEL_GET_MINIMUM_GAS_PRICE: [u8; 4] = [0xf9, 0x18, 0x37, 0x9a]; // getMinimumGasPrice()
pub const SEL_GET_CURRENT_TX_L1_GAS_FEES: [u8; 4] = [0xc6, 0xf7, 0xde, 0x0e]; // getCurrentTxL1GasFees()

#[derive(Clone, Debug)]
pub struct ArbPrecompileInspector {
    pub l2_block_number: u64,
    pub chain_id: u64,
    pub basefee: u64,
    pub has_unsupported_precompile: bool,
    pub unsupported_calls: Vec<(Address, [u8; 4])>,
    pub has_unsupported_opcode: bool,
    pub unsupported_opcodes: Vec<u8>,
}

impl ArbPrecompileInspector {
    pub fn new(l2_block_number: u64, chain_id: u64, basefee: u64) -> Self {
        Self {
            l2_block_number,
            chain_id,
            basefee,
            has_unsupported_precompile: false,
            unsupported_calls: Vec::new(),
            has_unsupported_opcode: false,
            unsupported_opcodes: Vec::new(),
        }
    }

    pub fn handle_arbsys(&mut self, calldata: &[u8], _gas_limit: u64) -> Option<(InstructionResult, Bytes)> {
        if calldata.len() < 4 {
            return Some((InstructionResult::Revert, Bytes::new()));
        }
        let sel: [u8; 4] = calldata[..4].try_into().unwrap();
        match sel {
            SEL_ARB_BLOCK_NUMBER => {
                let val = U256::from(self.l2_block_number);
                let out = val.to_be_bytes::<32>();
                Some((InstructionResult::Return, Bytes::copy_from_slice(&out)))
            }
            SEL_ARB_CHAIN_ID => {
                let val = U256::from(self.chain_id);
                let out = val.to_be_bytes::<32>();
                Some((InstructionResult::Return, Bytes::copy_from_slice(&out)))
            }
            SEL_ARB_OS_VERSION => {
                let val = U256::from(30);
                let out = val.to_be_bytes::<32>();
                Some((InstructionResult::Return, Bytes::copy_from_slice(&out)))
            }
            SEL_ARB_BLOCK_HASH => {
                let out = [0u8; 32];
                Some((InstructionResult::Return, Bytes::copy_from_slice(&out)))
            }
            _ => {
                self.has_unsupported_precompile = true;
                self.unsupported_calls.push((ARB_SYS_ADDRESS, sel));
                Some((InstructionResult::Revert, Bytes::new()))
            }
        }
    }

    pub fn handle_arbgasinfo(&mut self, calldata: &[u8], _gas_limit: u64) -> Option<(InstructionResult, Bytes)> {
        if calldata.len() < 4 {
            return Some((InstructionResult::Revert, Bytes::new()));
        }
        let sel: [u8; 4] = calldata[..4].try_into().unwrap();
        match sel {
            SEL_GET_CURRENT_TX_L1_GAS_FEES => {
                // Returns uint256: current tx's L1 gas fee in wei (0 for prediction)
                let out = [0u8; 32];
                Some((InstructionResult::Return, Bytes::copy_from_slice(&out)))
            }
            SEL_GET_PRICES_IN_WEI | SEL_GET_PRICES_IN_WEI_ALT => {
                // Returns 6 uint256: (perL2Tx, l1Gas, l2Gas, perL1CalldataByte, perStorageAllocation, perArbGasBase)
                let mut out = [0u8; 32 * 6];
                let l2_gas = U256::from(self.basefee);
                let l2_gas_bytes = l2_gas.to_be_bytes::<32>();
                out[32 * 2..32 * 3].copy_from_slice(&l2_gas_bytes);
                let l1_calldata = U256::from(16);
                out[32 * 3..32 * 4].copy_from_slice(&l1_calldata.to_be_bytes::<32>());
                Some((InstructionResult::Return, Bytes::copy_from_slice(&out)))
            }
            SEL_GET_PRICES_IN_ARB_GAS | SEL_GET_PRICES_IN_ARB_GAS_ALT => {
                let out = [0u8; 32 * 3];
                Some((InstructionResult::Return, Bytes::copy_from_slice(&out)))
            }
            SEL_GET_GAS_ACCOUNTING_PARAMS
            | SEL_GET_GAS_ACCOUNTING_PARAMS_FAST
            | SEL_GET_GAS_ACCOUNTING_PARAMS_ALT => {
                let out = [0u8; 32 * 3];
                Some((InstructionResult::Return, Bytes::copy_from_slice(&out)))
            }
            SEL_GET_L1_BASE_FEE_ESTIMATE | SEL_GET_L1_BASE_FEE_ESTIMATE_ALT => {
                let out = [0u8; 32];
                Some((InstructionResult::Return, Bytes::copy_from_slice(&out)))
            }
            SEL_GET_MINIMUM_GAS_PRICE => {
                let val = U256::from(self.basefee);
                let out = val.to_be_bytes::<32>();
                Some((InstructionResult::Return, Bytes::copy_from_slice(&out)))
            }
            _ => {
                self.has_unsupported_precompile = true;
                self.unsupported_calls.push((ARB_GAS_INFO_ADDRESS, sel));
                Some((InstructionResult::Revert, Bytes::new()))
            }
        }
    }
}

impl<CTX: ContextTr, INTR: InterpreterTypes> Inspector<CTX, INTR> for ArbPrecompileInspector {
    fn call(&mut self, context: &mut CTX, inputs: &mut CallInputs) -> Option<CallOutcome> {
        let addr = inputs.bytecode_address;
        let is_arb_precompile = addr >= address!("0000000000000000000000000000000000000064")
            && addr <= address!("00000000000000000000000000000000000000ff");

        if !is_arb_precompile {
            return None;
        }

        let calldata = inputs.input.as_bytes(context);
        let result_opt = if addr == ARB_SYS_ADDRESS {
            self.handle_arbsys(&calldata, inputs.gas_limit)
        } else if addr == ARB_GAS_INFO_ADDRESS {
            self.handle_arbgasinfo(&calldata, inputs.gas_limit)
        } else {
            let sel = if calldata.len() >= 4 {
                calldata[..4].try_into().unwrap()
            } else {
                [0u8; 4]
            };
            self.has_unsupported_precompile = true;
            self.unsupported_calls.push((addr, sel));
            Some((InstructionResult::Revert, Bytes::new()))
        };

        if let Some((instruction_res, output_bytes)) = result_opt {
            let gas = Gas::new(inputs.gas_limit);
            let interp_res = InterpreterResult::new(instruction_res, output_bytes, gas);
            return Some(CallOutcome::new(interp_res, inputs.return_memory_offset.clone()));
        }

        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_arbsys_stub_returns() {
        let mut insp = ArbPrecompileInspector::new(72896474, 4663, 100_000_000);

        // Test arbBlockNumber()
        let res_num = insp.handle_arbsys(&SEL_ARB_BLOCK_NUMBER, 100_000).unwrap();
        assert_eq!(res_num.0, InstructionResult::Return);
        let val_num = U256::from_be_slice(&res_num.1);
        assert_eq!(val_num, U256::from(72896474));

        // Test arbChainID()
        let res_chain = insp.handle_arbsys(&SEL_ARB_CHAIN_ID, 100_000).unwrap();
        assert_eq!(res_chain.0, InstructionResult::Return);
        let val_chain = U256::from_be_slice(&res_chain.1);
        assert_eq!(val_chain, U256::from(4663));

        // Test arbOSVersion()
        let res_os = insp.handle_arbsys(&SEL_ARB_OS_VERSION, 100_000).unwrap();
        assert_eq!(res_os.0, InstructionResult::Return);
        let res_unsupported = insp.handle_arbsys(&[0xde, 0xad, 0xbe, 0xef], 100_000).unwrap();
        assert_eq!(res_unsupported.0, InstructionResult::Revert);
        assert!(insp.has_unsupported_precompile);
        assert_eq!(insp.unsupported_calls.len(), 1);
    }

    #[test]
    fn test_arbgasinfo_stubs() {
        let mut insp = ArbPrecompileInspector::new(72896474, 4663, 100_000_000);

        // Test getCurrentTxL1GasFees() - selector 0xc6f7de0e
        let res_l1_fees = insp.handle_arbgasinfo(&SEL_GET_CURRENT_TX_L1_GAS_FEES, 100_000).unwrap();
        assert_eq!(res_l1_fees.0, InstructionResult::Return);
        assert_eq!(res_l1_fees.1.len(), 32);
        assert_eq!(U256::from_be_slice(&res_l1_fees.1), U256::ZERO);

        // Test getPricesInWei() - selector 0x41b247a8
        let res_prices = insp.handle_arbgasinfo(&SEL_GET_PRICES_IN_WEI, 100_000).unwrap();
        assert_eq!(res_prices.0, InstructionResult::Return);
        assert_eq!(res_prices.1.len(), 192);

        // Test getMinimumGasPrice() - selector 0xf918379a
        let res_min = insp.handle_arbgasinfo(&SEL_GET_MINIMUM_GAS_PRICE, 100_000).unwrap();
        assert_eq!(res_min.0, InstructionResult::Return);
        assert_eq!(U256::from_be_slice(&res_min.1), U256::from(100_000_000));

        // Test unsupported selector
        let fake_sel = [0xde, 0xad, 0xbe, 0xef];
        let res_bad = insp.handle_arbgasinfo(&fake_sel, 100_000).unwrap();
        assert_eq!(res_bad.0, InstructionResult::Revert);
        assert!(insp.has_unsupported_precompile);
    }
}
