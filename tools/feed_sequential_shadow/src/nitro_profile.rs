//! Source-bound, fail-closed Nitro execution profile selection.
//!
//! The EVM fork selector is source-backed. A selected fork alone never means
//! the ordinary transaction has Nitro-equivalent fees or system state.

use alloy_primitives::{Address, B256, U256};
use feed_state_mirror::BlockAnchor;
use revm::interpreter::{
    interpreter::Interpreter,
    interpreter_types::{InterpreterTypes, Jumps, LegacyBytecode, RuntimeFlag},
    CallInputs, CallOutcome,
};
use revm::primitives::hardfork::SpecId;
use revm::Inspector;
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;

use crate::arbos::{NITRO_V3_12_1_INTERNAL_TX_SHA256, TARGET_NITRO_CLIENT_VERSION};

pub const NITRO_COMMIT: &str = "70fa99a6e711f09eedd96a907290c3df0f3bcf7d";
pub const GETH_COMMIT: &str = "5eee8f546e7602b7deeef7909f291bbebc77e233";
pub const BLOCK_PROCESSOR_SHA256: &str =
    "1a847ed646a64f8df933d44dcce75f7dd062890363927739395f077cd906ac34";
pub const RULES_CONFIG_SHA256: &str =
    "a8dee8f8ef54db8f3c95230aa0ad99df4166c39c6ccce761808f6894427efece";
pub const STATE_TRANSITION_SHA256: &str =
    "0ed0ddd5728b8c4c1246eeedbdaabcf90a749774202c39f451b5208cef377c9a";
pub const CHAIN_CONFIG_BYTES_SHA256: &str =
    "dfa6de28a2dcf9fa3079d97c73401af7c7df0bc7222a6a3fe1e927d98104ffe0";

#[derive(Clone, Debug, Deserialize)]
pub struct Input {
    pub client_version: String,
    pub nitro_commit: String,
    pub geth_commit: String,
    pub internal_tx_source_sha256: String,
    pub block_processor_sha256: String,
    pub rules_config_sha256: String,
    pub state_transition_sha256: String,
    pub chain_id: u64,
    pub arbos_version: u64,
    pub parent_anchor: BlockAnchor,
    pub arbos_version_anchor: BlockAnchor,
    pub runtime_chain_config: RuntimeChainConfigEvidence,
    pub transactions: Vec<TransactionEvidence>,
}

#[derive(Clone, Debug, Deserialize)]
pub struct RuntimeChainConfigEvidence {
    pub serialized_bytes_sha256: String,
    pub parent_anchor: BlockAnchor,
    pub canonical_recheck: bool,
    pub mpt_verified: bool,
    pub semantic_equal_official: bool,
    pub config_chain_id: u64,
    pub enable_ar_bos: bool,
    pub allow_debug_precompiles: bool,
    pub data_availability_committee: bool,
    pub initial_arbos_version: u64,
    pub max_code_size: u64,
    pub max_init_code_size: u64,
}

#[derive(Clone, Debug, Deserialize)]
pub struct TransactionEvidence {
    pub tx_hash: B256,
    pub tx_type: u8,
    pub poster_gas: Option<u64>,
    pub poster_fee_wei: Option<U256>,
    pub priority_fee_wei: Option<U256>,
    pub evidence_source: String,
}

#[derive(Default)]
pub struct CompatibilityInspector {
    unsupported_low_targets: BTreeSet<Address>,
    blob_base_fee_opcodes: u64,
    blockhash_opcodes: u64,
    selfdestruct_opcodes: u64,
    contract_creation_opcodes: u64,
    stylus_code_frames: u64,
    static_mutation_candidates: u64,
}

impl CompatibilityInspector {
    pub fn unsupported_targets(&self) -> &BTreeSet<Address> {
        &self.unsupported_low_targets
    }

    pub fn blob_base_fee_opcodes(&self) -> u64 {
        self.blob_base_fee_opcodes
    }

    pub fn blockhash_opcodes(&self) -> u64 {
        self.blockhash_opcodes
    }

    pub fn selfdestruct_opcodes(&self) -> u64 {
        self.selfdestruct_opcodes
    }

    pub fn contract_creation_opcodes(&self) -> u64 {
        self.contract_creation_opcodes
    }

    pub fn stylus_code_frames(&self) -> u64 {
        self.stylus_code_frames
    }

    pub fn static_mutation_candidates(&self) -> u64 {
        self.static_mutation_candidates
    }
}

impl<CTX, WIRE: InterpreterTypes> Inspector<CTX, WIRE> for CompatibilityInspector {
    fn call(&mut self, _context: &mut CTX, inputs: &mut CallInputs) -> Option<CallOutcome> {
        if is_precompile_address_candidate(inputs.target_address) {
            self.unsupported_low_targets.insert(inputs.target_address);
        }
        None
    }

    fn step(&mut self, interp: &mut Interpreter<WIRE>, _context: &mut CTX) {
        match interp.bytecode.opcode() {
            0x40 => self.blockhash_opcodes = self.blockhash_opcodes.saturating_add(1),
            0x4a => self.blob_base_fee_opcodes = self.blob_base_fee_opcodes.saturating_add(1),
            0xff => self.selfdestruct_opcodes = self.selfdestruct_opcodes.saturating_add(1),
            0xf0 | 0xf5 => {
                self.contract_creation_opcodes = self.contract_creation_opcodes.saturating_add(1)
            }
            _ => {}
        }
        if interp.runtime_flag.is_static() && matches!(interp.bytecode.opcode(), 0x55 | 0xf1 | 0xf2)
        {
            self.static_mutation_candidates = self.static_mutation_candidates.saturating_add(1);
        }
    }

    fn initialize_interp(&mut self, interp: &mut Interpreter<WIRE>, _context: &mut CTX) {
        if interp
            .bytecode
            .bytecode_slice()
            .first()
            .is_some_and(|byte| *byte == 0xef)
        {
            self.stylus_code_frames = self.stylus_code_frames.saturating_add(1);
            interp.halt_fatal();
        }
    }
}

#[derive(Clone, Debug, Serialize)]
pub struct Decision {
    pub schema: &'static str,
    pub selected_spec_id: Option<String>,
    pub source_binding_match: bool,
    pub runtime_chain_config_match: bool,
    pub runtime_config_mpt_verified: bool,
    pub fork_rules_supported: bool,
    pub transaction_set_supported: bool,
    pub poster_fee_equivalent: bool,
    pub system_transition_complete: bool,
    pub retryable_execution_proven_absent: bool,
    pub unsupported_precompile_calls_proven_absent: bool,
    pub blob_base_fee_context_compatible: bool,
    pub qualified: bool,
    pub blockers: Vec<String>,
}

fn expected_hash(value: &str) -> String {
    value.to_ascii_lowercase()
}

fn spec_for_arbos_version(version: u64) -> Option<SpecId> {
    match version {
        0..=10 => Some(SpecId::MERGE),
        11..=19 => Some(SpecId::SHANGHAI),
        20..=39 => Some(SpecId::CANCUN),
        40..=49 => Some(SpecId::PRAGUE),
        50..=69 => Some(SpecId::OSAKA),
        _ => None,
    }
}

pub fn selected_spec(input: &Input, expected_parent: BlockAnchor) -> Option<SpecId> {
    let source_binding_match = input.client_version == TARGET_NITRO_CLIENT_VERSION
        && input.nitro_commit == NITRO_COMMIT
        && input.geth_commit == GETH_COMMIT
        && input.internal_tx_source_sha256 == expected_hash(NITRO_V3_12_1_INTERNAL_TX_SHA256)
        && input.block_processor_sha256 == expected_hash(BLOCK_PROCESSOR_SHA256)
        && input.rules_config_sha256 == expected_hash(RULES_CONFIG_SHA256)
        && input.state_transition_sha256 == expected_hash(STATE_TRANSITION_SHA256);
    let config = &input.runtime_chain_config;
    let config_match = input.parent_anchor == expected_parent
        && input.arbos_version_anchor == expected_parent
        && config.parent_anchor == expected_parent
        && config.serialized_bytes_sha256 == expected_hash(CHAIN_CONFIG_BYTES_SHA256)
        && config.canonical_recheck
        && config.semantic_equal_official
        && config.config_chain_id == 4663
        && config.enable_ar_bos
        && !config.allow_debug_precompiles
        && !config.data_availability_committee
        && config.initial_arbos_version == 51
        && config.max_code_size == 98_304
        && config.max_init_code_size == 196_608;
    (input.chain_id == 4663 && source_binding_match && config_match)
        .then(|| spec_for_arbos_version(input.arbos_version))
        .flatten()
}

pub(crate) fn evaluate(
    input: &Input,
    expected_parent: BlockAnchor,
    decoded: &[(B256, u8)],
    unsupported_targets: &BTreeSet<Address>,
    blob_base_fee_opcodes: u64,
    system_transition_complete: bool,
    retryable_execution_proven_absent: bool,
) -> Decision {
    let source_binding_match = input.client_version == TARGET_NITRO_CLIENT_VERSION
        && input.nitro_commit == NITRO_COMMIT
        && input.geth_commit == GETH_COMMIT
        && input.internal_tx_source_sha256 == expected_hash(NITRO_V3_12_1_INTERNAL_TX_SHA256)
        && input.block_processor_sha256 == expected_hash(BLOCK_PROCESSOR_SHA256)
        && input.rules_config_sha256 == expected_hash(RULES_CONFIG_SHA256)
        && input.state_transition_sha256 == expected_hash(STATE_TRANSITION_SHA256);
    let runtime_chain_config_match = input.parent_anchor == expected_parent
        && input.arbos_version_anchor == expected_parent
        && input.runtime_chain_config.parent_anchor == expected_parent
        && input.runtime_chain_config.serialized_bytes_sha256
            == expected_hash(CHAIN_CONFIG_BYTES_SHA256)
        && input.runtime_chain_config.canonical_recheck
        && input.runtime_chain_config.semantic_equal_official
        && input.runtime_chain_config.config_chain_id == 4663
        && input.runtime_chain_config.enable_ar_bos
        && !input.runtime_chain_config.allow_debug_precompiles
        && !input.runtime_chain_config.data_availability_committee
        && input.runtime_chain_config.initial_arbos_version == 51
        && input.runtime_chain_config.max_code_size == 98_304
        && input.runtime_chain_config.max_init_code_size == 196_608;
    let selected_spec = selected_spec(input, expected_parent);
    let fork_rules_supported = selected_spec.is_some();
    let tx_binding = input.transactions.len() == decoded.len()
        && input
            .transactions
            .iter()
            .zip(decoded)
            .all(|(evidence, (hash, tx_type))| {
                evidence.tx_hash == *hash && evidence.tx_type == *tx_type
            });
    let transaction_set_supported = !decoded.is_empty()
        && tx_binding
        && input
            .transactions
            .iter()
            .all(|tx| matches!(tx.tx_type, 0 | 1 | 2));
    let poster_fee_equivalent = tx_binding
        && input.transactions.iter().all(|tx| {
            tx.poster_gas.is_some()
                && tx.poster_fee_wei.is_some()
                && tx.priority_fee_wei == Some(U256::ZERO)
                && tx.evidence_source == "source_bound_signed_raw_parent_state_model"
        });
    let unsupported_precompile_calls_proven_absent = tx_binding && unsupported_targets.is_empty();
    let blob_base_fee_context_compatible = blob_base_fee_opcodes == 0;
    let mut blockers = Vec::new();
    if input.chain_id != 4663 {
        blockers.push(format!(
            "chain_id={} does not match target 4663",
            input.chain_id
        ));
    }
    if !source_binding_match {
        blockers.push("Nitro/geth source lock does not match the pinned profile".into());
    }
    if !runtime_chain_config_match {
        blockers.push("runtime ChainConfig evidence is missing, mismatched, or not bound to the current parent anchor".into());
    }
    if selected_spec.is_none() {
        blockers.push(format!(
            "ArbOS version {} has no supported Revm SpecId mapping",
            input.arbos_version
        ));
    }
    if !tx_binding {
        blockers
            .push("transaction evidence hashes/types do not match the decoded feed order".into());
    } else if !transaction_set_supported {
        blockers
            .push("only signed transaction types 0, 1, and 2 are admitted by this profile".into());
    }
    if !poster_fee_equivalent {
        blockers.push("poster/dataGas, poster fee, or priority-fee equivalence is not proven zero for every transaction".into());
    }
    if !unsupported_precompile_calls_proven_absent {
        blockers.push(
            "execution inspector observed a low-address call candidate requiring Nitro precompile semantics".into(),
        );
    }
    if !blob_base_fee_context_compatible {
        blockers.push(format!("execution inspector observed {blob_base_fee_opcodes} BLOBBASEFEE opcode(s); Arbitrum nil blob-base-fee equivalence is unresolved"));
    }
    if !system_transition_complete {
        blockers.push("source-bound StartBlock system transition is incomplete".into());
    }
    if !retryable_execution_proven_absent {
        blockers.push("StartBlock retryable execution has not been proven absent".into());
    }
    let qualified = blockers.is_empty();
    Decision {
        schema: "feed_sequential_shadow.nitro_profile.v1",
        selected_spec_id: selected_spec.map(|s| format!("{s:?}").to_ascii_uppercase()),
        source_binding_match,
        runtime_chain_config_match,
        runtime_config_mpt_verified: input.runtime_chain_config.mpt_verified,
        fork_rules_supported,
        transaction_set_supported,
        poster_fee_equivalent,
        system_transition_complete,
        retryable_execution_proven_absent,
        unsupported_precompile_calls_proven_absent,
        blob_base_fee_context_compatible,
        qualified,
        blockers,
    }
}

pub fn is_precompile_address_candidate(address: Address) -> bool {
    let raw = address.as_slice();
    raw[..18].iter().all(|b| *b == 0) && raw[18] == 0 && raw[19] != 0
}

#[cfg(test)]
mod tests {
    use super::*;

    fn anchor() -> BlockAnchor {
        BlockAnchor {
            number: 7,
            hash: B256::from([3; 32]),
            epoch: 2,
        }
    }

    fn profile() -> Input {
        let anchor = anchor();
        Input {
            client_version: TARGET_NITRO_CLIENT_VERSION.into(),
            nitro_commit: NITRO_COMMIT.into(),
            geth_commit: GETH_COMMIT.into(),
            internal_tx_source_sha256: NITRO_V3_12_1_INTERNAL_TX_SHA256.into(),
            block_processor_sha256: BLOCK_PROCESSOR_SHA256.into(),
            rules_config_sha256: RULES_CONFIG_SHA256.into(),
            state_transition_sha256: STATE_TRANSITION_SHA256.into(),
            chain_id: 4663,
            arbos_version: 61,
            parent_anchor: anchor,
            arbos_version_anchor: anchor,
            runtime_chain_config: RuntimeChainConfigEvidence {
                serialized_bytes_sha256: CHAIN_CONFIG_BYTES_SHA256.into(),
                parent_anchor: anchor,
                canonical_recheck: true,
                mpt_verified: false,
                semantic_equal_official: true,
                config_chain_id: 4663,
                enable_ar_bos: true,
                allow_debug_precompiles: false,
                data_availability_committee: false,
                initial_arbos_version: 51,
                max_code_size: 98_304,
                max_init_code_size: 196_608,
            },
            transactions: vec![TransactionEvidence {
                tx_hash: B256::from([1; 32]),
                tx_type: 2,
                poster_gas: Some(0),
                poster_fee_wei: Some(U256::ZERO),
                priority_fee_wei: Some(U256::ZERO),
                evidence_source: "source_bound_parent_fee_model".into(),
            }],
        }
    }

    #[test]
    fn arbos_61_selects_osaka_and_profile_gates_follow_facts() {
        let input = profile();
        let output = evaluate(
            &input,
            anchor(),
            &[(B256::from([1; 32]), 2)],
            &BTreeSet::new(),
            0,
            false,
            false,
        );
        assert_eq!(output.selected_spec_id.as_deref(), Some("OSAKA"));
        assert!(!output.qualified);
        assert!(output.runtime_chain_config_match);
        assert!(!output.runtime_config_mpt_verified);
        assert!(!output.system_transition_complete);
    }

    #[test]
    fn caller_fork_downgrade_does_not_enter_profile_api() {
        let mut input = profile();
        input.arbos_version = 61;
        let output = evaluate(
            &input,
            anchor(),
            &[(B256::from([1; 32]), 2)],
            &BTreeSet::new(),
            0,
            false,
            false,
        );
        assert_eq!(output.selected_spec_id.as_deref(), Some("OSAKA"));
    }

    #[test]
    fn nonzero_poster_gas_and_unknown_arbitrary_precompile_block_qualification() {
        let mut input = profile();
        input.transactions[0].poster_gas = Some(1);
        let output = evaluate(
            &input,
            anchor(),
            &[(B256::from([1; 32]), 2)],
            &BTreeSet::from([Address::with_last_byte(0x64)]),
            1,
            false,
            false,
        );
        assert!(!output.qualified);
        assert!(!output.poster_fee_equivalent);
        assert!(!output.unsupported_precompile_calls_proven_absent);
        assert!(!output.blob_base_fee_context_compatible);
    }

    #[test]
    fn version_70_is_rejected_until_amsterdam_is_supported() {
        let mut input = profile();
        input.arbos_version = 70;
        let output = evaluate(
            &input,
            anchor(),
            &[(B256::from([1; 32]), 2)],
            &BTreeSet::new(),
            0,
            false,
            false,
        );
        assert_eq!(output.selected_spec_id, None);
        assert!(!output.qualified);
    }

    #[test]
    fn mismatched_feed_hash_order_and_type_are_rejected() {
        let input = profile();
        let output = evaluate(
            &input,
            anchor(),
            &[(B256::from([2; 32]), 2)],
            &BTreeSet::new(),
            0,
            false,
            false,
        );
        assert!(!output.transaction_set_supported);
        assert!(!output.qualified);
    }

    #[test]
    fn posthoc_config_cannot_be_reused_at_a_new_parent_anchor() {
        let input = profile();
        let next_parent = BlockAnchor {
            number: 8,
            hash: B256::from([4; 32]),
            epoch: 2,
        };
        let output = evaluate(
            &input,
            next_parent,
            &[(B256::from([1; 32]), 2)],
            &BTreeSet::new(),
            0,
            false,
            false,
        );
        assert!(!output.runtime_chain_config_match);
        assert_eq!(output.selected_spec_id, None);
        assert!(!output.qualified);
    }
}
