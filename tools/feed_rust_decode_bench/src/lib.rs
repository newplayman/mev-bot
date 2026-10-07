use alloy_consensus::transaction::SignerRecoverable;
use alloy_consensus::{Transaction, TxEnvelope};
use alloy_eips::eip2718::Decodable2718;
use alloy_primitives::{Address, Bytes, B256, U256};
use base64::engine::general_purpose::STANDARD;
use base64::Engine;
use std::fmt;
use tiny_keccak::{Hasher, Keccak};

#[derive(Debug, PartialEq, Eq, Clone)]
pub enum DecodeError {
    EmptyTx,
    InvalidJson(String),
    Base64Error(String),
    InvalidHeaderKind(u8),
    BatchNestingExceeded(usize),
    BatchLengthOverflow { declared: usize, available: usize },
    UnsupportedL2Kind(u8),
    InternalDeposit0x6a,
    RlpError(String),
    Eip2718Error(String),
    TrailingBytes { remaining_len: usize },
    RecoveryError(String),
    UnsupportedTxType(u8),
}

impl fmt::Display for DecodeError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            DecodeError::EmptyTx => write!(f, "Empty transaction raw data"),
            DecodeError::InvalidJson(e) => write!(f, "Invalid feed JSON: {}", e),
            DecodeError::Base64Error(e) => write!(f, "Invalid base64 payload: {}", e),
            DecodeError::InvalidHeaderKind(k) => write!(f, "Invalid L1 header kind: {}, expected 3", k),
            DecodeError::BatchNestingExceeded(d) => write!(f, "Batch nesting depth exceeded: {}", d),
            DecodeError::BatchLengthOverflow { declared, available } => {
                write!(f, "Batch length overflow: declared {} > available {}", declared, available)
            }
            DecodeError::UnsupportedL2Kind(k) => write!(f, "Unsupported L2 message kind: {}", k),
            DecodeError::InternalDeposit0x6a => write!(f, "Internal deposit 0x6a must not be recovered as standard tx"),
            DecodeError::RlpError(e) => write!(f, "RLP decode error: {}", e),
            DecodeError::Eip2718Error(e) => write!(f, "EIP-2718 decode error: {}", e),
            DecodeError::TrailingBytes { remaining_len } => {
                write!(f, "Trailing bytes detected after transaction: {} bytes", remaining_len)
            }
            DecodeError::RecoveryError(e) => write!(f, "Signer recovery error: {}", e),
            DecodeError::UnsupportedTxType(t) => write!(f, "Unsupported tx type: {}", t),
        }
    }
}

impl std::error::Error for DecodeError {}

#[inline]
pub fn keccak256(data: &[u8]) -> B256 {
    let mut keccak = Keccak::v256();
    let mut out = [0u8; 32];
    keccak.update(data);
    keccak.finalize(&mut out);
    B256::from(out)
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
}

#[derive(Clone, Debug, Default)]
pub struct DecodedBlockResult {
    pub seq: u64,
    pub signed_txs: Vec<DecodedTx>,
    pub internal_0x6a_count: usize,
    pub unsupported_count: usize,
    pub checksum_hash: B256,
}

pub fn decode_and_recover_single_tx(raw: &[u8]) -> Result<DecodedTx, DecodeError> {
    if raw.is_empty() {
        return Err(DecodeError::EmptyTx);
    }

    let first_byte = raw[0];
    if first_byte == 0x6a {
        return Err(DecodeError::InternalDeposit0x6a);
    }

    let tx_hash = keccak256(raw);
    let mut slice = raw;
    let envelope = TxEnvelope::decode_2718(&mut slice)
        .map_err(|e| DecodeError::Eip2718Error(format!("{:?}", e)))?;

    if !slice.is_empty() {
        return Err(DecodeError::TrailingBytes {
            remaining_len: slice.len(),
        });
    }

    let caller = envelope
        .recover_signer()
        .map_err(|e| DecodeError::RecoveryError(format!("{:?}", e)))?;

    let tx_type = envelope.tx_type() as u8;
    let to = envelope.to();
    let value = envelope.value();
    let gas_limit = envelope.gas_limit();
    let gas_price = envelope.max_fee_per_gas();
    let nonce = envelope.nonce();
    let input = envelope.input().clone();
    let chain_id = envelope.chain_id();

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
    })
}

pub fn extract_l2_slices<'a>(
    raw: &'a [u8],
    depth: usize,
    out_signed: &mut Vec<&'a [u8]>,
    internal_0x6a: &mut usize,
    unsupported: &mut usize,
) -> Result<(), DecodeError> {
    if raw.is_empty() {
        return Ok(());
    }
    if depth > 16 {
        return Err(DecodeError::BatchNestingExceeded(depth));
    }

    let kind = raw[0];
    match kind {
        3 => {
            // Batch
            let body = &raw[1..];
            let mut offset = 0;
            while offset < body.len() {
                if offset + 8 > body.len() {
                    return Err(DecodeError::BatchLengthOverflow {
                        declared: 8,
                        available: body.len() - offset,
                    });
                }
                let length = u64::from_be_bytes(body[offset..offset + 8].try_into().unwrap()) as usize;
                offset += 8;
                if length > body.len() - offset {
                    return Err(DecodeError::BatchLengthOverflow {
                        declared: length,
                        available: body.len() - offset,
                    });
                }
                let segment = &body[offset..offset + length];
                offset += length;
                extract_l2_slices(segment, depth + 1, out_signed, internal_0x6a, unsupported)?;
            }
            Ok(())
        }
        4 => {
            // Signed tx
            let raw_tx = &raw[1..];
            if !raw_tx.is_empty() {
                if raw_tx[0] == 0x6a {
                    *internal_0x6a += 1;
                } else {
                    out_signed.push(raw_tx);
                }
            }
            Ok(())
        }
        0x6a => {
            *internal_0x6a += 1;
            Ok(())
        }
        _ => {
            *unsupported += 1;
            Ok(())
        }
    }
}

pub fn decode_raw_feed_frame(raw_json: &str) -> Result<DecodedBlockResult, DecodeError> {
    let parsed: serde_json::Value =
        serde_json::from_str(raw_json).map_err(|e| DecodeError::InvalidJson(e.to_string()))?;

    let messages = parsed
        .get("messages")
        .and_then(|m| m.as_array())
        .ok_or_else(|| DecodeError::InvalidJson("Missing messages array".to_string()))?;

    let mut result = DecodedBlockResult::default();
    let mut hasher = Keccak::v256();

    for msg in messages {
        let seq = msg.get("sequenceNumber").and_then(|s| s.as_u64()).unwrap_or(0);
        if result.seq == 0 {
            result.seq = seq;
        }

        let inner = msg.get("message").and_then(|m| m.get("message"));
        if inner.is_none() {
            continue;
        }
        let inner_val = inner.unwrap();

        // 检查 L1 header kind == 3 (L2Message)
        if let Some(hdr) = inner_val.get("header") {
            if let Some(kind_val) = hdr.get("kind").and_then(|k| k.as_u64()) {
                if kind_val != 3 {
                    // Parent: known L1 deposit/batch report frames carry no ordinary signed tx.
                    if matches!(kind_val, 12 | 13) {
                        let b64=inner_val.get("l2Msg").and_then(|v|v.as_str()).ok_or_else(||DecodeError::InvalidJson("missing control payload".into()))?;
                        let payload=STANDARD.decode(b64).map_err(|e|DecodeError::Base64Error(e.to_string()))?;
                        std::hint::black_box(payload);
                        result.unsupported_count += 1;
                        continue;
                    }
                    return Err(DecodeError::InvalidHeaderKind(kind_val as u8));
                }
            }
        }

        let l2_msg_b64 = inner_val
            .get("l2Msg")
            .and_then(|s| s.as_str())
            .ok_or_else(|| DecodeError::InvalidJson("Missing l2Msg in message".to_string()))?;

        let raw_bytes = STANDARD
            .decode(l2_msg_b64)
            .map_err(|e| DecodeError::Base64Error(e.to_string()))?;

        let mut tx_slices = Vec::new();
        let mut internal_0x6a = 0;
        let mut unsupported = 0;

        extract_l2_slices(
            &raw_bytes,
            0,
            &mut tx_slices,
            &mut internal_0x6a,
            &mut unsupported,
        )?;

        result.internal_0x6a_count += internal_0x6a;
        result.unsupported_count += unsupported;

        for slice in tx_slices {
            let decoded = decode_and_recover_single_tx(slice)?;
            hasher.update(decoded.tx_hash.as_slice());
            hasher.update(decoded.caller.as_slice());
            result.signed_txs.push(decoded);
        }
    }

    let mut out_checksum = [0u8; 32];
    hasher.finalize(&mut out_checksum);
    result.checksum_hash = B256::from(out_checksum);

    Ok(result)
}
