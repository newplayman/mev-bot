use alloy_consensus::transaction::SignerRecoverable;
use alloy_consensus::{Transaction, TxEnvelope};
use alloy_eips::eip2718::{Decodable2718, Eip2718Error};
use alloy_primitives::{Address, Bytes, TxKind, B256, U256};
use revm::context::TxEnv;
use thiserror::Error;
use tiny_keccak::{Hasher, Keccak};

#[derive(Error, Debug)]
pub enum DecodeError {
    #[error("RLP decode error: {0}")]
    Rlp(#[from] alloy_rlp::Error),
    #[error("EIP-2718 decode error: {0}")]
    Eip2718(#[from] Eip2718Error),
    #[error("Signer recovery error: {0}")]
    Recovery(String),
    #[error("Empty tx data")]
    EmptyTx,
    #[error("Unsupported transaction type: {0}")]
    UnsupportedType(u8),
}

#[derive(Clone, Debug)]
pub struct DecodedTx {
    pub tx_hash: B256,
    pub tx_type: u8,
    pub caller: Address,
    pub to: Option<Address>,
    pub value: U256,
    pub gas_limit: u64,
    pub gas_price: u128,
    pub nonce: u64,
    pub input: Bytes,
    pub chain_id: Option<u64>,
    pub access_list: alloy_eips::eip2930::AccessList,
    pub authorization_list: Vec<alloy_eips::eip7702::SignedAuthorization>,
}

#[inline]
pub fn keccak256(data: &[u8]) -> B256 {
    let mut keccak = Keccak::v256();
    let mut out = [0u8; 32];
    keccak.update(data);
    keccak.finalize(&mut out);
    B256::from(out)
}

pub fn decode_and_recover_tx(raw: &[u8]) -> Result<DecodedTx, DecodeError> {
    if raw.is_empty() {
        return Err(DecodeError::EmptyTx);
    }

    let tx_hash = keccak256(raw);
    let mut slice = raw;
    let envelope = TxEnvelope::decode_2718(&mut slice)?;

    let caller = envelope
        .recover_signer()
        .map_err(|e| DecodeError::Recovery(format!("{:?}", e)))?;

    let tx_type = envelope.tx_type() as u8;
    let to = envelope.to();
    let value = envelope.value();
    let gas_limit = envelope.gas_limit();
    let gas_price = envelope.max_fee_per_gas();
    let nonce = envelope.nonce();
    let input = envelope.input().clone();
    let chain_id = envelope.chain_id();
    let access_list = envelope.access_list().cloned().unwrap_or_default();

    let authorization_list = match &envelope {
        TxEnvelope::Eip7702(signed_tx) => signed_tx.tx().authorization_list.clone(),
        _ => Vec::new(),
    };

    Ok(DecodedTx {
        tx_hash,
        tx_type,
        caller,
        to,
        value,
        gas_limit,
        gas_price,
        nonce,
        input,
        chain_id,
        access_list,
        authorization_list,
    })
}

impl DecodedTx {
    pub fn to_revm_tx_env(&self) -> TxEnv {
        TxEnv {
            tx_type: self.tx_type,
            caller: self.caller,
            gas_limit: self.gas_limit,
            gas_price: self.gas_price,
            kind: match self.to {
                Some(addr) => TxKind::Call(addr),
                None => TxKind::Create,
            },
            value: self.value,
            data: self.input.clone(),
            nonce: self.nonce,
            chain_id: self.chain_id,
            access_list: self.access_list.clone(),
            gas_priority_fee: None,
            blob_hashes: Vec::new(),
            max_fee_per_blob_gas: 0,
            authorization_list: self
                .authorization_list
                .iter()
                .cloned()
                .map(alloy_consensus::transaction::Either::Left)
                .collect(),
        }
    }
}


#[cfg(test)]
mod tests {
    use super::*;
    use base64::engine::general_purpose::STANDARD;
    use base64::Engine;
    use serde_json::Value;
    use std::fs::File;
    use std::io::{BufRead, BufReader};

    fn extract_tx_slices<'a>(raw: &'a [u8], depth: usize, out: &mut Vec<&'a [u8]>) {
        if raw.is_empty() || depth > 16 {
            return;
        }
        let kind = raw[0];
        if kind == 3 {
            // batch
            let body = &raw[1..];
            let mut offset = 0;
            while offset + 8 <= body.len() {
                let length =
                    u64::from_be_bytes(body[offset..offset + 8].try_into().unwrap()) as usize;
                offset += 8;
                if offset + length > body.len() {
                    break;
                }
                let segment = &body[offset..offset + length];
                offset += length;
                extract_tx_slices(segment, depth + 1, out);
            }
        } else if kind == 4 {
            // signed tx
            let raw_tx = &raw[1..];
            if !raw_tx.is_empty() {
                out.push(raw_tx);
            }
        }
    }

    #[test]
    fn test_decode_fixture_feed_frames() {
        let fixture_path = "../rh_hotpath/tests/fixtures/feed_frames.jsonl";
        let file = File::open(fixture_path).expect("failed to open fixture feed_frames.jsonl");
        let reader = BufReader::new(file);

        let mut total_txs = 0;
        for (line_idx, line) in reader.lines().enumerate() {
            let line = line.unwrap();
            let v: Value = serde_json::from_str(&line).unwrap();
            let messages = v.get("messages").and_then(|m| m.as_array()).unwrap();
            for msg in messages {
                let inner = msg.get("message").and_then(|m| m.get("message")).unwrap();
                let l2_msg_b64 = inner.get("l2Msg").and_then(|s| s.as_str()).unwrap();
                let raw_bytes = STANDARD.decode(l2_msg_b64).unwrap();

                let mut tx_slices = Vec::new();
                extract_tx_slices(&raw_bytes, 0, &mut tx_slices);

                for (tx_idx, raw_tx) in tx_slices.iter().enumerate() {
                    let decoded = decode_and_recover_tx(raw_tx);
                    assert!(
                        decoded.is_ok(),
                        "Failed to decode tx {} on line {}: {:?}",
                        tx_idx,
                        line_idx,
                        decoded.err()
                    );
                    let tx = decoded.unwrap();
                    assert_ne!(tx.caller, Address::ZERO, "Caller must not be zero");
                    total_txs += 1;
                }
            }
        }

        assert_eq!(total_txs, 15, "Expected exactly 15 txs decoded from fixture");
    }
}
