//! Same-parent reader for Nitro's `StorageBackedBytes` ChainConfig (subspace 7).
//!
//! The length is read first. Only then are the exact byte slots requested from
//! the same canonical parent hash. This module does not decode Nitro's config
//! serializer or claim an MPT verification; it returns bytes plus provenance
//! inputs for the source-bound profile gate.

use alloy_primitives::U256;
use feed_state_mirror::{BlockAnchor, MissingField, PrefetchDone, PrefetchRequest, PrefetchValue};

/// The source-pinned Nitro chain-4663 config is exactly 624 serialized bytes.
/// Reject any other length before issuing data-slot RPCs.
pub const MAX_CHAIN_CONFIG_BYTES: u64 = 624;
const ARBOS_STATE: &str = "0xa4b05fffffffffffffffffffffffffffffffffff";

pub fn length_request(anchor: BlockAnchor) -> PrefetchRequest {
    request(anchor, 0)
}

fn request(anchor: BlockAnchor, offset: u64) -> PrefetchRequest {
    PrefetchRequest {
        anchor_number: anchor.number,
        anchor_hash: anchor.hash,
        epoch: anchor.epoch,
        address: ARBOS_STATE.parse().expect("pinned address"),
        field: MissingField::Storage(U256::from_be_bytes(
            feed_sequential_shadow::arbos::arbos_storage_slot(7, offset).0,
        )),
    }
}

/// Return byte-slot requests for a previously validated same-anchor length.
/// Reject zero, oversized and wrong-anchor lengths; zero-length cannot match
/// the pinned 624-byte official config and is never treated as absence.
pub fn data_requests(
    anchor: BlockAnchor,
    length_done: &PrefetchDone,
) -> Result<Vec<PrefetchRequest>, String> {
    validate_done(anchor, length_done)?;
    if length_done.request != length_request(anchor) {
        return Err("ChainConfig length response is not the requested subspace-7 offset 0".into());
    }
    let length = match length_done.value {
        PrefetchValue::Storage { value } if value <= U256::from(MAX_CHAIN_CONFIG_BYTES) => {
            value.to::<u64>()
        }
        PrefetchValue::Storage { value } => {
            return Err(format!(
                "ChainConfig byte length {value} exceeds {MAX_CHAIN_CONFIG_BYTES}"
            ))
        }
        _ => return Err("ChainConfig byte length response has wrong value kind".into()),
    };
    if length != MAX_CHAIN_CONFIG_BYTES {
        return Err(format!(
            "ChainConfig byte length {length} differs from pinned length {MAX_CHAIN_CONFIG_BYTES}"
        ));
    }
    let slots = length.div_ceil(32);
    Ok((1..=slots).map(|offset| request(anchor, offset)).collect())
}

/// Decode Nitro StorageBackedBytes layout: each value is stored in the low
/// (rightmost) 32 bytes; a final short chunk uses only the requested suffix.
/// The exact length is honored and trailing storage padding is discarded.
pub fn assemble_bytes(
    anchor: BlockAnchor,
    length_done: &PrefetchDone,
    data: &[PrefetchDone],
) -> Result<Vec<u8>, String> {
    let requests = data_requests(anchor, length_done)?;
    if data.len() != requests.len() {
        return Err(format!(
            "ChainConfig expected {} byte-slot responses, got {}",
            requests.len(),
            data.len()
        ));
    }
    let length = match length_done.value {
        PrefetchValue::Storage { value } => value.to::<usize>(),
        _ => unreachable!("data_requests validates the value kind"),
    };
    let mut out = Vec::with_capacity(length);
    for (expected, done) in requests.iter().zip(data) {
        validate_done(anchor, done)?;
        if &done.request != expected {
            return Err("ChainConfig byte-slot response order/request mismatch".into());
        }
        let value = match done.value {
            PrefetchValue::Storage { value } => value,
            _ => return Err("ChainConfig byte-slot response has wrong value kind".into()),
        };
        let word = value.to_be_bytes::<32>();
        let remaining = length - out.len();
        let take = remaining.min(32);
        out.extend_from_slice(&word[32 - take..]);
    }
    if out.len() != length {
        return Err("ChainConfig assembled byte length mismatch".into());
    }
    Ok(out)
}

fn validate_done(anchor: BlockAnchor, done: &PrefetchDone) -> Result<(), String> {
    if done.request.anchor_number != anchor.number
        || done.request.anchor_hash != anchor.hash
        || done.request.epoch != anchor.epoch
        || done.provenance.anchor_number != anchor.number
        || done.provenance.anchor_hash != anchor.hash
        || done.provenance.epoch != anchor.epoch
    {
        return Err("ChainConfig response is not bound to the exact parent anchor".into());
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use alloy_primitives::B256;
    use feed_state_mirror::{EvidencePhase, EvidenceSource, ParentState};

    fn anchor() -> BlockAnchor {
        BlockAnchor {
            number: 88,
            hash: B256::repeat_byte(0x88),
            epoch: 3,
        }
    }

    fn done(anchor: BlockAnchor, offset: u64, value: U256) -> PrefetchDone {
        PrefetchDone {
            request: request(anchor, offset),
            value: PrefetchValue::Storage { value },
            provenance: ParentState {
                anchor_number: anchor.number,
                anchor_hash: anchor.hash,
                epoch: anchor.epoch,
                source: EvidenceSource::RpcParentState,
                phase: EvidencePhase::BlockEnd,
            },
        }
    }

    #[test]
    fn decodes_pinned_624_byte_config_and_partial_final_word_from_same_anchor() {
        let a = anchor();
        let len = done(a, 0, U256::from(624));
        let requests = data_requests(a, &len).unwrap();
        assert_eq!(requests.len(), 20);
        let first = U256::from_be_slice(&[0x11; 32]);
        let mut final_bytes = [0u8; 32];
        final_bytes[16..].copy_from_slice(&[0xaa; 16]);
        let mut slots = vec![done(a, 1, first); 19];
        for (i, slot) in slots.iter_mut().enumerate() {
            slot.request = requests[i].clone();
        }
        slots.push(done(a, 20, U256::from_be_bytes(final_bytes)));
        let assembled = assemble_bytes(a, &len, &slots).unwrap();
        assert_eq!(assembled.len(), 624);
        assert_eq!(&assembled[..32], &[0x11; 32]);
        assert_eq!(&assembled[608..], &[0xaa; 16]);
    }

    #[test]
    fn rejects_wrong_anchor_and_unbounded_length() {
        let a = anchor();
        let mut wrong = done(a, 0, U256::from(624));
        wrong.request.anchor_hash = B256::repeat_byte(0x99);
        assert!(data_requests(a, &wrong)
            .unwrap_err()
            .contains("exact parent anchor"));
        assert!(data_requests(a, &done(a, 0, U256::from(625))).is_err());
        assert!(data_requests(a, &done(a, 0, U256::from(600))).is_err());
    }
}
