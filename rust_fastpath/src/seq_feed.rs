use std::collections::HashMap;
use tiny_keccak::{Hasher, Keccak};

pub const L2_MSG_KIND_BATCH: u8 = 3;
pub const L2_MSG_KIND_SIGNED_TX: u8 = 4;
pub const MAX_BATCH_NESTING_DEPTH: usize = 16;

#[inline]
pub fn keccak256(data: &[u8]) -> [u8; 32] {
    let mut keccak = Keccak::v256();
    let mut out = [0u8; 32];
    keccak.update(data);
    keccak.finalize(&mut out);
    out
}

pub struct L2DecodeResult {
    pub tx_hashes: Vec<String>,
    pub kind_counts: HashMap<u8, usize>,
    pub unsupported_kinds: HashMap<u8, usize>,
    pub decode_error: Option<String>,
}

pub fn decode_l2_message_bytes_top(raw: &[u8]) -> L2DecodeResult {
    let mut kind_counts = HashMap::new();
    let mut unsupported_kinds = HashMap::new();
    let mut tx_list = Vec::new();

    match decode_l2_message_bytes(
        raw,
        &mut kind_counts,
        &mut unsupported_kinds,
        0,
        &mut tx_list,
    ) {
        Ok(()) => L2DecodeResult {
            tx_hashes: tx_list,
            kind_counts,
            unsupported_kinds,
            decode_error: None,
        },
        Err(e) => L2DecodeResult {
            tx_hashes: Vec::new(),
            kind_counts,
            unsupported_kinds,
            decode_error: Some(e),
        },
    }
}

fn decode_l2_message_bytes(
    raw: &[u8],
    kind_counts: &mut HashMap<u8, usize>,
    unsupported_kinds: &mut HashMap<u8, usize>,
    depth: usize,
    tx_list: &mut Vec<String>,
) -> Result<(), String> {
    if raw.is_empty() {
        return Err("ValueError('empty L2 message (no kind byte)')".to_string());
    }
    if depth > MAX_BATCH_NESTING_DEPTH {
        return Err(format!(
            "ValueError('batch nesting exceeded max depth {}')",
            MAX_BATCH_NESTING_DEPTH
        ));
    }

    let kind = raw[0];
    *kind_counts.entry(kind).or_insert(0) += 1;

    if kind == L2_MSG_KIND_BATCH {
        let body = &raw[1..];
        let mut offset = 0;
        while offset < body.len() {
            if offset + 8 > body.len() {
                return Err("ValueError('truncated batch: dangling bytes shorter than an 8-byte length prefix')".to_string());
            }
            let length = u64::from_be_bytes(body[offset..offset + 8].try_into().unwrap()) as usize;
            offset += 8;
            if offset + length > body.len() {
                return Err(format!(
                    "ValueError('truncated batch: segment declares length {} but only {} bytes remain')",
                    length,
                    body.len() - offset
                ));
            }
            let segment = &body[offset..offset + length];
            offset += length;
            decode_l2_message_bytes(segment, kind_counts, unsupported_kinds, depth + 1, tx_list)?;
        }
        return Ok(());
    }

    if kind == L2_MSG_KIND_SIGNED_TX {
        let raw_tx_bytes = &raw[1..];
        if raw_tx_bytes.is_empty() {
            return Err("ValueError('signed-tx L2 message has no tx bytes after the kind byte')".to_string());
        }
        let hash = keccak256(raw_tx_bytes);
        let mut hex_str = String::with_capacity(66);
        hex_str.push_str("0x");
        for b in hash {
            use std::fmt::Write;
            write!(&mut hex_str, "{:02x}", b).unwrap();
        }
        tx_list.push(hex_str);
        return Ok(());
    }

    *unsupported_kinds.entry(kind).or_insert(0) += 1;
    Ok(())
}

pub fn decode_l2_msg_tx_hashes_rust(l2msg_b64: &str) -> L2DecodeResult {
    use base64::engine::general_purpose::STANDARD;
    use base64::Engine;

    let kind_counts = HashMap::new();
    let unsupported_kinds = HashMap::new();

    let clean: String = l2msg_b64
        .chars()
        .filter(|&c| c.is_ascii_alphanumeric() || c == '+' || c == '/' || c == '=')
        .collect();

    let raw = match STANDARD.decode(&clean) {
        Ok(b) => b,
        Err(e) => {
            return L2DecodeResult {
                tx_hashes: Vec::new(),
                kind_counts,
                unsupported_kinds,
                decode_error: Some(format!("binascii.Error('Incorrect padding: {e}')")),
            };
        }
    };

    decode_l2_message_bytes_top(&raw)
}
