use revm::{
    context_interface::ContextTr,
    inspector::Inspector,
    interpreter::{interpreter_types::Jumps, CallInputs, CallOutcome, Interpreter, InterpreterTypes},
};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SubcallInfo {
    pub caller: String,
    pub target: String,
    pub selector: String,
    pub gas_limit: u64,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ReachabilityInspector {
    pub step_count: usize,
    pub last_pc: usize,
    pub last_opcode: u8,
    pub sload_count: usize,
    pub sstore_count: usize,
    pub subcalls: Vec<SubcallInfo>,
    pub arb_precompiles_hit: Vec<String>,
}

impl ReachabilityInspector {
    pub fn new() -> Self {
        Self::default()
    }
}

impl<CTX: ContextTr, INTR: InterpreterTypes> Inspector<CTX, INTR> for ReachabilityInspector {
    fn step(&mut self, interp: &mut Interpreter<INTR>, _context: &mut CTX) {
        self.step_count += 1;
        self.last_pc = interp.bytecode.pc();
        let op = interp.bytecode.opcode();
        self.last_opcode = op;
        if op == 0x54 {
            self.sload_count += 1;
        } else if op == 0x55 {
            self.sstore_count += 1;
        }
    }

    fn call(&mut self, context: &mut CTX, inputs: &mut CallInputs) -> Option<CallOutcome> {
        let target = inputs.bytecode_address;
        let calldata_ref = inputs.input.as_bytes(context);
        let calldata: &[u8] = &calldata_ref;
        let sel_hex = if calldata.len() >= 4 {
            format!("0x{}", alloy_primitives::hex::encode(&calldata[..4]))
        } else {
            "0x".to_string()
        };

        if target >= alloy_primitives::address!("0000000000000000000000000000000000000064")
            && target <= alloy_primitives::address!("00000000000000000000000000000000000000ff")
        {
            self.arb_precompiles_hit.push(format!("{target:?}"));
        }

        self.subcalls.push(SubcallInfo {
            caller: format!("{:?}", inputs.caller),
            target: format!("{target:?}"),
            selector: sel_hex,
            gas_limit: inputs.gas_limit,
        });

        None
    }
}
