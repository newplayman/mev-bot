//! Source-pinned Nitro poster calldata fee model for ordinary signed Ethereum
//! envelopes. This computes the pre-EVM poster units/cost/gas and write intent;
//! it does not perform balances, L2 backlog settlement, or canonical commits.

use alloy_consensus::{transaction::SignerRecoverable, Transaction, TxEnvelope};
use alloy_eips::eip2718::Decodable2718;
use alloy_primitives::{keccak256, Address, B256, U256, U512};
use serde::{Deserialize, Serialize};

pub const SCHEMA: &str = "nitro_v3_12_1_arbos61_poster_fee.v1";
pub const TARGET_CHAIN_ID: u64 = 4663;
pub const TARGET_ARBOS_VERSION: u64 = 61;
pub const TARGET_NITRO_CLIENT_VERSION: &str =
    "nitro/v3.12.1+70fa99a-20260929T140226Z/linux-amd64/go1.25.12";
pub const TARGET_BROTLI_COMMIT: &str = "f4153a09f87cbb9c826d8fc12c74642bb2d879ea";
pub const BROTLI_WINDOW_SIZE: u32 = 22;
pub const TX_DATA_NONZERO_GAS: u64 = 16;
pub const BATCH_POSTER_ADDRESS: &str = "0xa4b000000000000000000073657175656e636572";
pub const L1_PRICER_FUNDS_POOL_ADDRESS: &str = "0xa4b00000000000000000000000000000000000f6";

const NITRO_L1PRICING_SHA256: &str =
    "73dc5dc56215d3617c816884e76491bffce93bd93f1626fe2e886cea0e140dd6";
const NITRO_TX_PROCESSOR_SHA256: &str =
    "f639d682351430d0ce751d0774f890dcf2fd9e292836e60538e0e3c2593c3c54";
const NITRO_ARBOS_STATE_SHA256: &str =
    "d784755e8b24c799e374206f613f606f7a184d60df4040885ec2175dfd706faf";
const BROTLI_ARCHIVE_SHA256: &str =
    "6d6cacce05086b7debe75127415ff9c3661849f564fe2f5f3b0383d48aa4ed77";
const ARBOS_ACCOUNT: &str = "0xa4b05fffffffffffffffffffffffffffffffffff";

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct AnchoredWord {
    pub owner: Address,
    pub slot: B256,
    pub value: B256,
    pub anchor_number: u64,
    pub anchor_hash: B256,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct ParentFeeState {
    pub schema: String,
    pub chain_id: u64,
    pub client_version: String,
    pub arbos_version: u64,
    pub anchor_number: u64,
    pub anchor_hash: B256,
    pub price_per_unit: AnchoredWord,
    pub units_since_update: AnchoredWord,
    pub fees_available: AnchoredWord,
    pub network_fee_account: AnchoredWord,
    pub infra_fee_account: AnchoredWord,
    pub brotli_compression_level: AnchoredWord,
    pub collect_tips: AnchoredWord,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct FeeReadRequest {
    pub field: &'static str,
    pub owner: Address,
    pub slot: B256,
    pub anchor_number: u64,
    pub anchor_hash: B256,
    pub source_ref: &'static str,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct PosterFeeReadPlan {
    pub schema: &'static str,
    pub chain_id: u64,
    pub parent_anchor_number: u64,
    pub parent_anchor_hash: B256,
    pub method: &'static str,
    pub require_canonical: bool,
    pub reads: Vec<FeeReadRequest>,
    pub no_rpc_performed: bool,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct PosterFeeInput {
    pub schema: String,
    /// Full signed EIP-2718 transaction bytes, as included in the canonical block.
    pub signed_raw_tx: Vec<u8>,
    pub expected_sender: Address,
    pub child_number: u64,
    pub child_parent_hash: B256,
    pub child_base_fee: U256,
    pub coinbase: Address,
    pub executed_on_chain: bool,
    pub skip_l1_charging: bool,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct PosterFeeOutput {
    pub schema: &'static str,
    pub status: &'static str,
    pub raw_tx_hash: B256,
    pub sender: Address,
    pub tx_type: u8,
    pub poster: Address,
    pub l1_charging_applied: bool,
    pub brotli_level: u32,
    pub brotli_window_size: u32,
    pub brotli_commit: &'static str,
    pub brotli_archive_sha256: &'static str,
    pub compressed_len_bytes: u64,
    pub compressed_keccak256: B256,
    pub calldata_units: u64,
    pub price_per_unit: U256,
    pub poster_cost_wei: U512,
    pub paid_gas_price_wei: U256,
    pub poster_gas: u64,
    pub poster_fee_wei: U512,
    pub units_since_before: u64,
    pub units_since_after: u64,
    pub units_since_write: Option<FeeStateWrite>,
    /// `None` means the source setter would reject a >uint256 sum; EndTxHook logs
    /// that error and leaves this slot unchanged while the transaction continues.
    pub fees_available_after: Option<U256>,
    pub fees_available_write: Option<FeeStateWrite>,
    pub poster_fee_destination: Address,
    pub network_fee_account: Address,
    pub infra_fee_account: Address,
    pub source_sha256: SourceHashes,
    pub qualified: bool,
    pub limitations: Vec<&'static str>,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct FeeStateWrite {
    pub owner: Address,
    pub slot: B256,
    pub before: B256,
    pub after: B256,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub struct SourceHashes {
    pub l1pricing_go: &'static str,
    pub tx_processor_go: &'static str,
    pub arbos_state_go: &'static str,
}

unsafe extern "C" {
    fn nitro_pinned_brotli_compress(
        input: *const u8,
        input_len: usize,
        quality: u32,
        output: *mut u8,
        output_len: *mut usize,
    ) -> i32;
}

fn arbos_account() -> Address {
    ARBOS_ACCOUNT.parse().expect("source-locked address")
}

fn batch_poster() -> Address {
    BATCH_POSTER_ADDRESS.parse().expect("source-locked address")
}

fn l1_pricing_slot(offset: u64) -> B256 {
    // Nitro opens subspace byte 0 first. mapAddress hashes its 32-byte storage
    // key with the first 31 bytes of uint256(offset), then restores the last byte.
    let storage_key = keccak256([0u8]);
    let key = U256::from(offset).to_be_bytes::<32>();
    let mut preimage = [0u8; 63];
    preimage[..32].copy_from_slice(storage_key.as_slice());
    preimage[32..].copy_from_slice(&key[..31]);
    let mapped = keccak256(preimage);
    let mut slot = [0u8; 32];
    slot[..31].copy_from_slice(&mapped.as_slice()[..31]);
    slot[31] = key[31];
    B256::from(slot)
}

fn root_storage_slot(offset: u64) -> B256 {
    // Root storageKey is empty, so only key[0..31] is Keccak-hashed.
    let key = U256::from(offset).to_be_bytes::<32>();
    let mapped = keccak256(&key[..31]);
    let mut slot = [0u8; 32];
    slot[..31].copy_from_slice(&mapped.as_slice()[..31]);
    slot[31] = key[31];
    B256::from(slot)
}

/// A bounded same-parent proof request set for all fee inputs this model reads
/// or whose write intent it emits. Every slot is on the ArbOS state account.
pub fn poster_fee_read_plan(parent_number: u64, parent_hash: B256) -> PosterFeeReadPlan {
    let owner = arbos_account();
    let push = |field, slot, source_ref| FeeReadRequest {
        field,
        owner,
        slot,
        anchor_number: parent_number,
        anchor_hash: parent_hash,
        source_ref,
    };
    PosterFeeReadPlan {
        schema: "nitro_poster_fee_parent_read_plan.v1",
        chain_id: TARGET_CHAIN_ID,
        parent_anchor_number: parent_number,
        parent_anchor_hash: parent_hash,
        method: "eth_getProof",
        require_canonical: true,
        reads: vec![
            push(
                "arbos_version",
                root_storage_slot(0),
                "arbosState.go:versionOffset",
            ),
            push(
                "network_fee_account",
                root_storage_slot(3),
                "arbosState.go:networkFeeAccountOffset",
            ),
            push(
                "infra_fee_account",
                root_storage_slot(6),
                "arbosState.go:infraFeeAccountOffset",
            ),
            push(
                "brotli_compression_level",
                root_storage_slot(7),
                "arbosState.go:brotliCompressionLevelOffset",
            ),
            push(
                "collect_tips",
                root_storage_slot(11),
                "arbosState.go:collectTipsOffset",
            ),
            push(
                "units_since_update",
                l1_pricing_slot(6),
                "l1pricing.go:unitsSinceOffset",
            ),
            push(
                "price_per_unit",
                l1_pricing_slot(7),
                "l1pricing.go:pricePerUnitOffset",
            ),
            push(
                "l1_fees_available",
                l1_pricing_slot(11),
                "l1pricing.go:l1FeesAvailableOffset",
            ),
        ],
        no_rpc_performed: true,
    }
}

fn read_u64(word: &AnchoredWord, field: &str) -> Result<u64, String> {
    let value = U256::from_be_slice(word.value.as_slice());
    if value > U256::from(u64::MAX) {
        return Err(format!("{field} parent word does not fit uint64"));
    }
    Ok(value.to::<u64>())
}

fn validate_word(
    word: &AnchoredWord,
    field: &str,
    expected_owner: Address,
    expected_slot: B256,
    state: &ParentFeeState,
) -> Result<(), String> {
    if word.owner != expected_owner || word.slot != expected_slot {
        return Err(format!(
            "{field} owner/slot differs from Nitro source layout"
        ));
    }
    if word.anchor_number != state.anchor_number || word.anchor_hash != state.anchor_hash {
        return Err(format!("{field} is not bound to the same parent anchor"));
    }
    Ok(())
}

fn compress_like_nitro(input: &[u8], quality: u32) -> Result<Vec<u8>, String> {
    if quality > 11 {
        return Err("Nitro Brotli quality must be in [0,11]".into());
    }
    // Match Nitro arbcompress.compressedBufferSizeFor exactly; this also gives
    // the documented safe bound for quality 0..2.
    let capacity = input
        .len()
        .checked_add((input.len() >> 10) * 8)
        .and_then(|n| n.checked_add(64))
        .ok_or("Brotli output capacity overflow")?;
    let mut output = vec![0u8; capacity];
    let mut output_len = output.len();
    let input_ptr = if input.is_empty() {
        // Brotli's API tolerates a non-null pointer with zero available bytes.
        output.as_ptr()
    } else {
        input.as_ptr()
    };
    // SAFETY: pointers refer to live slices for the duration of the call; the C
    // shim bounds output by `output_len`, sets the exact encoded length, and uses
    // the pinned upstream C encoder with empty dictionary and finish-once mode.
    let ok = unsafe {
        nitro_pinned_brotli_compress(
            input_ptr,
            input.len(),
            quality,
            output.as_mut_ptr(),
            &mut output_len,
        )
    };
    if ok != 1 || output_len > output.len() {
        return Err("pinned Nitro Brotli compression failed".into());
    }
    output.truncate(output_len);
    Ok(output)
}

/// Compute the source-defined GasChargingHook poster calculation from a signed
/// canonical Ethereum envelope and parent-anchored ArbOS state. All returned
/// writes are intents for the runner's transaction overlay; this function is pure.
pub fn compute_poster_fee(
    parent: &ParentFeeState,
    input: &PosterFeeInput,
) -> Result<PosterFeeOutput, String> {
    if input.schema != SCHEMA || parent.schema != "nitro_poster_fee_parent_state.v1" {
        return Err("poster-fee input schema mismatch".into());
    }
    if parent.chain_id != TARGET_CHAIN_ID
        || parent.client_version != TARGET_NITRO_CLIENT_VERSION
        || parent.arbos_version != TARGET_ARBOS_VERSION
    {
        return Err("runtime profile does not match pinned Nitro v3.12.1 / ArbOS 61".into());
    }
    if input.child_number != parent.anchor_number.saturating_add(1)
        || input.child_parent_hash != parent.anchor_hash
    {
        return Err("child transaction does not descend from the fee-state parent anchor".into());
    }

    let owner = arbos_account();
    let word_specs = [
        (&parent.price_per_unit, l1_pricing_slot(7), "price_per_unit"),
        (
            &parent.units_since_update,
            l1_pricing_slot(6),
            "units_since_update",
        ),
        (
            &parent.fees_available,
            l1_pricing_slot(11),
            "fees_available",
        ),
        (
            &parent.network_fee_account,
            root_storage_slot(3),
            "network_fee_account",
        ),
        (
            &parent.infra_fee_account,
            root_storage_slot(6),
            "infra_fee_account",
        ),
        (
            &parent.brotli_compression_level,
            root_storage_slot(7),
            "brotli_compression_level",
        ),
        (&parent.collect_tips, root_storage_slot(11), "collect_tips"),
    ];
    for (word, slot, field) in word_specs {
        validate_word(word, field, owner, slot, parent)?;
    }
    let brotli_level = read_u64(&parent.brotli_compression_level, "brotli_compression_level")?;
    if brotli_level > 11 {
        return Err("observed Brotli quality is outside Nitro's supported 0..11 range".into());
    }
    let collect_tips_word = read_u64(&parent.collect_tips, "collect_tips")?;
    if collect_tips_word > 1 {
        return Err("collect_tips parent word is not a canonical boolean".into());
    }
    let collect_tips = collect_tips_word == 1;
    let price_per_unit = U256::from_be_slice(parent.price_per_unit.value.as_slice());
    let units_since_before = read_u64(&parent.units_since_update, "units_since_update")?;
    let network_fee_account =
        Address::from_slice(&parent.network_fee_account.value.as_slice()[12..]);
    let infra_fee_account = Address::from_slice(&parent.infra_fee_account.value.as_slice()[12..]);

    let mut raw_remaining = input.signed_raw_tx.as_slice();
    let envelope = TxEnvelope::decode_2718(&mut raw_remaining)
        .map_err(|e| format!("signed EIP-2718 decode failed: {e:?}"))?;
    if !raw_remaining.is_empty() {
        return Err("signed transaction has trailing bytes".into());
    }
    let tx_type = envelope.tx_type() as u8;
    if !matches!(tx_type, 0 | 1 | 2 | 3 | 4) {
        return Err(format!(
            "transaction type 0x{tx_type:02x} is not in the supported Ethereum fee model"
        ));
    }
    if envelope.chain_id() != Some(TARGET_CHAIN_ID) {
        return Err("signed transaction chain id differs from source-bound target chain".into());
    }
    let sender = envelope
        .recover_signer()
        .map_err(|e| format!("signed transaction sender recovery failed: {e:?}"))?;
    if sender != input.expected_sender {
        return Err("signed raw transaction sender differs from supplied sender identity".into());
    }
    let raw_tx_hash = keccak256(&input.signed_raw_tx);

    let poster = if input.executed_on_chain {
        input.coinbase
    } else {
        batch_poster()
    };
    // Nitro's source path charges only when basefee > 0, except on-chain
    // execution forces SkipL1Charging=false.
    let l1_charging_applied =
        !input.child_base_fee.is_zero() && (input.executed_on_chain || !input.skip_l1_charging);
    let mut compressed_len_bytes = 0u64;
    let mut compressed_keccak256 = B256::ZERO;
    let mut calldata_units = 0u64;
    let mut poster_cost_wei = U512::ZERO;
    let mut paid_gas_price_wei = U256::ZERO;
    let mut poster_gas = 0u64;
    let mut poster_fee_wei = U512::ZERO;
    let mut units_since_after = units_since_before;
    let mut units_since_write = None;
    let mut fees_available_after = None;
    let mut fees_available_write = None;

    if l1_charging_applied && poster == batch_poster() {
        let compressed = compress_like_nitro(&input.signed_raw_tx, brotli_level as u32)?;
        compressed_len_bytes =
            u64::try_from(compressed.len()).map_err(|_| "compressed length exceeds uint64")?;
        compressed_keccak256 = keccak256(&compressed);
        calldata_units = compressed_len_bytes.saturating_mul(TX_DATA_NONZERO_GAS);
        let actual_gas_price = if collect_tips {
            U256::from(envelope.effective_gas_price(Some(
                u64::try_from(input.child_base_fee).map_err(|_| "child base fee exceeds uint64")?,
            )))
        } else {
            input.child_base_fee
        };
        paid_gas_price_wei = if actual_gas_price.is_zero() {
            input.child_base_fee
        } else {
            actual_gas_price
        };
        poster_cost_wei = U512::from(price_per_unit) * U512::from(calldata_units);
        if !paid_gas_price_wei.is_zero() {
            let gas = poster_cost_wei / U512::from(paid_gas_price_wei);
            poster_gas = if gas > U512::from(u64::MAX) {
                u64::MAX
            } else {
                gas.to::<u64>()
            };
        }
        poster_fee_wei = U512::from(paid_gas_price_wei) * U512::from(poster_gas);

        if calldata_units > 0 {
            // Go's uint64 addition wraps; reproduce that source behavior exactly.
            units_since_after = units_since_before.wrapping_add(calldata_units);
            units_since_write = Some(FeeStateWrite {
                owner,
                slot: parent.units_since_update.slot,
                before: parent.units_since_update.value,
                after: B256::from(U256::from(units_since_after)),
            });
        }
        if parent.arbos_version >= 10 {
            let sum = U512::from_be_slice(parent.fees_available.value.as_slice()) + poster_fee_wei;
            if sum <= U512::from(U256::MAX) {
                let after = U256::from_be_slice(&sum.to_be_bytes::<64>()[32..]);
                fees_available_after = Some(after);
                if after != U256::from_be_slice(parent.fees_available.value.as_slice()) {
                    fees_available_write = Some(FeeStateWrite {
                        owner,
                        slot: parent.fees_available.slot,
                        before: parent.fees_available.value,
                        after: B256::from(after),
                    });
                }
            }
        }
    }

    Ok(PosterFeeOutput {
        schema: "nitro_poster_fee_result.v1",
        status: "SOURCE_BOUND_FEE_MODELLED",
        raw_tx_hash,
        sender,
        tx_type,
        poster,
        l1_charging_applied,
        brotli_level: brotli_level as u32,
        brotli_window_size: BROTLI_WINDOW_SIZE,
        brotli_commit: TARGET_BROTLI_COMMIT,
        brotli_archive_sha256: BROTLI_ARCHIVE_SHA256,
        compressed_len_bytes,
        compressed_keccak256,
        calldata_units,
        price_per_unit,
        poster_cost_wei,
        paid_gas_price_wei,
        poster_gas,
        poster_fee_wei,
        units_since_before,
        units_since_after,
        units_since_write,
        fees_available_after,
        fees_available_write,
        poster_fee_destination: L1_PRICER_FUNDS_POOL_ADDRESS.parse().expect("source address"),
        network_fee_account,
        infra_fee_account,
        source_sha256: SourceHashes {
            l1pricing_go: NITRO_L1PRICING_SHA256,
            tx_processor_go: NITRO_TX_PROCESSOR_SHA256,
            arbos_state_go: NITRO_ARBOS_STATE_SHA256,
        },
        qualified: false,
        limitations: vec![
            "poster fee is modeled before EVM execution; the runner must apply its write intents only to the candidate overlay",
            "sender/network/infra/poster balance changes, refunds, and L2 backlog remain in the separate transaction-settlement model",
            "RPC parent words are caller-provided anchored evidence; this API does not verify MPT proofs or canonical commit",
        ],
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn parse_b256(s: &str) -> B256 {
        s.parse::<B256>().unwrap()
    }

    fn anchored(slot: B256, value: B256, anchor_number: u64, anchor_hash: B256) -> AnchoredWord {
        AnchoredWord {
            owner: arbos_account(),
            slot,
            value,
            anchor_number,
            anchor_hash,
        }
    }

    fn actual_vector_parent(anchor_number: u64, anchor_hash: B256) -> ParentFeeState {
        let plan = poster_fee_read_plan(anchor_number, anchor_hash);
        let slot = |field: &str| plan.reads.iter().find(|r| r.field == field).unwrap().slot;
        ParentFeeState {
            schema: "nitro_poster_fee_parent_state.v1".into(),
            chain_id: TARGET_CHAIN_ID,
            client_version: TARGET_NITRO_CLIENT_VERSION.into(),
            arbos_version: TARGET_ARBOS_VERSION,
            anchor_number,
            anchor_hash,
            price_per_unit: anchored(
                slot("price_per_unit"),
                B256::from(U256::from(1_467_124)),
                anchor_number,
                anchor_hash,
            ),
            units_since_update: anchored(
                slot("units_since_update"),
                B256::ZERO,
                anchor_number,
                anchor_hash,
            ),
            fees_available: anchored(
                slot("l1_fees_available"),
                B256::ZERO,
                anchor_number,
                anchor_hash,
            ),
            network_fee_account: anchored(
                slot("network_fee_account"),
                "0x000000000000000000000000bc5c3a7adecf54d34169fd90dbd1b7d3142df067"
                    .parse()
                    .unwrap(),
                anchor_number,
                anchor_hash,
            ),
            infra_fee_account: anchored(
                slot("infra_fee_account"),
                "0x0000000000000000000000005a2b80a9b7effc06129bd5462d77bc20a8a59be7"
                    .parse()
                    .unwrap(),
                anchor_number,
                anchor_hash,
            ),
            brotli_compression_level: anchored(
                slot("brotli_compression_level"),
                B256::with_last_byte(1),
                anchor_number,
                anchor_hash,
            ),
            collect_tips: anchored(slot("collect_tips"), B256::ZERO, anchor_number, anchor_hash),
        }
    }

    #[test]
    fn three_rpc_trusted_signed_vectors_match_receipt_l1_gas_exactly() {
        #[derive(Deserialize)]
        struct Fixture {
            parent_number: String,
            parent_hash: String,
            child_number: String,
            child_base_fee: String,
            samples: Vec<Sample>,
        }
        #[derive(Deserialize)]
        struct Sample {
            tx_hash: String,
            sender: String,
            signed_raw: String,
            receipt_gas_used_for_l1: u64,
        }
        let fixture: Fixture =
            serde_json::from_str(include_str!("../fixtures/nitro-fee-actual-vectors.json"))
                .unwrap();
        let parent_number =
            u64::from_str_radix(fixture.parent_number.trim_start_matches("0x"), 16).unwrap();
        let child_number =
            u64::from_str_radix(fixture.child_number.trim_start_matches("0x"), 16).unwrap();
        let parent_hash = parse_b256(&fixture.parent_hash);
        let base_fee =
            U256::from_str_radix(fixture.child_base_fee.trim_start_matches("0x"), 16).unwrap();
        let parent = actual_vector_parent(parent_number, parent_hash);
        for sample in fixture.samples {
            let raw =
                alloy_primitives::hex::decode(sample.signed_raw.trim_start_matches("0x")).unwrap();
            let input = PosterFeeInput {
                schema: SCHEMA.into(),
                signed_raw_tx: raw,
                expected_sender: sample.sender.parse().unwrap(),
                child_number,
                child_parent_hash: parent_hash,
                child_base_fee: base_fee,
                coinbase: "0xa4b000000000000000000073657175656e636572"
                    .parse()
                    .unwrap(),
                executed_on_chain: false,
                skip_l1_charging: false,
            };
            let result = compute_poster_fee(&parent, &input).unwrap();
            assert_eq!(format!("{:#x}", result.raw_tx_hash), sample.tx_hash);
            assert_eq!(result.poster_gas, sample.receipt_gas_used_for_l1);
            assert!(!result.qualified);
        }
    }

    #[test]
    fn read_plan_has_exact_observed_actual_fee_proof_slots() {
        let plan = poster_fee_read_plan(0x4f6164b, B256::repeat_byte(0x5a));
        let slots = plan
            .reads
            .iter()
            .map(|r| (r.field, r.slot))
            .collect::<std::collections::HashMap<_, _>>();
        assert_eq!(
            slots["price_per_unit"],
            "0xa9f6f085d78d1d37c5819e5c16c9e03198bd14e08cd1f6f8191bc6207b9e9707"
                .parse::<B256>()
                .unwrap()
        );
        assert_eq!(
            slots["units_since_update"],
            "0xa9f6f085d78d1d37c5819e5c16c9e03198bd14e08cd1f6f8191bc6207b9e9706"
                .parse::<B256>()
                .unwrap()
        );
        assert_eq!(
            slots["l1_fees_available"],
            "0xa9f6f085d78d1d37c5819e5c16c9e03198bd14e08cd1f6f8191bc6207b9e970b"
                .parse::<B256>()
                .unwrap()
        );
        assert_eq!(
            slots["network_fee_account"],
            "0x15fed0451499512d95f3ec5a41c878b9de55f21878b5b4e190d4667ec709b403"
                .parse::<B256>()
                .unwrap()
        );
        assert_eq!(
            slots["infra_fee_account"],
            "0x15fed0451499512d95f3ec5a41c878b9de55f21878b5b4e190d4667ec709b406"
                .parse::<B256>()
                .unwrap()
        );
        assert_eq!(
            slots["brotli_compression_level"],
            "0x15fed0451499512d95f3ec5a41c878b9de55f21878b5b4e190d4667ec709b407"
                .parse::<B256>()
                .unwrap()
        );
        assert_eq!(
            slots["collect_tips"],
            "0x15fed0451499512d95f3ec5a41c878b9de55f21878b5b4e190d4667ec709b40b"
                .parse::<B256>()
                .unwrap()
        );
    }

    #[test]
    fn nitro_brotli_uses_pinned_quality_window_and_finish_stream() {
        let input = b"Nitro canonical poster bytes\0with deterministic suffix";
        let out = compress_like_nitro(input, 1).unwrap();
        assert!(!out.is_empty());
        assert_eq!(
            keccak256(&out),
            keccak256(&compress_like_nitro(input, 1).unwrap())
        );
        assert!(compress_like_nitro(input, 12).is_err());
    }
}
