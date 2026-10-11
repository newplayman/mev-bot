use std::fmt;

#[derive(Debug, PartialEq, Eq, Clone)]
pub enum RlpError {
    UnexpectedEof,
    InvalidLength,
    InvalidType,
}

impl fmt::Display for RlpError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            RlpError::UnexpectedEof => write!(f, "unexpected end of RLP input"),
            RlpError::InvalidLength => write!(f, "invalid length in RLP item"),
            RlpError::InvalidType => write!(f, "unexpected RLP type or structure"),
        }
    }
}

impl std::error::Error for RlpError {}

#[derive(Debug, PartialEq, Eq)]
pub enum RlpItem<'a> {
    String(&'a [u8]),
    List(&'a [u8]),
}

/// Read a single RLP item from the input slice.
/// Returns (item, remaining_bytes).
pub fn read_rlp_item(input: &[u8]) -> Result<(RlpItem<'_>, &[u8]), RlpError> {
    if input.is_empty() {
        return Err(RlpError::UnexpectedEof);
    }
    let b0 = input[0];
    if b0 <= 0x7f {
        // Single byte itself (0x00..=0x7f)
        Ok((RlpItem::String(&input[0..1]), &input[1..]))
    } else if b0 <= 0xb7 {
        // Short string (0..=55 bytes payload)
        let len = (b0 - 0x80) as usize;
        if input.len() < 1 + len {
            return Err(RlpError::UnexpectedEof);
        }
        Ok((RlpItem::String(&input[1..1 + len]), &input[1 + len..]))
    } else if b0 <= 0xbf {
        // Long string (>55 bytes)
        let len_of_len = (b0 - 0xb7) as usize;
        if input.len() < 1 + len_of_len {
            return Err(RlpError::UnexpectedEof);
        }
        let mut len = 0usize;
        for &b in &input[1..1 + len_of_len] {
            len = len.checked_shl(8).ok_or(RlpError::InvalidLength)? | (b as usize);
        }
        let start = 1 + len_of_len;
        if input.len() < start + len {
            return Err(RlpError::UnexpectedEof);
        }
        Ok((
            RlpItem::String(&input[start..start + len]),
            &input[start + len..],
        ))
    } else if b0 <= 0xf7 {
        // Short list (0..=55 bytes payload)
        let len = (b0 - 0xc0) as usize;
        if input.len() < 1 + len {
            return Err(RlpError::UnexpectedEof);
        }
        Ok((RlpItem::List(&input[1..1 + len]), &input[1 + len..]))
    } else {
        // Long list (>55 bytes)
        let len_of_len = (b0 - 0xf7) as usize;
        if input.len() < 1 + len_of_len {
            return Err(RlpError::UnexpectedEof);
        }
        let mut len = 0usize;
        for &b in &input[1..1 + len_of_len] {
            len = len.checked_shl(8).ok_or(RlpError::InvalidLength)? | (b as usize);
        }
        let start = 1 + len_of_len;
        if input.len() < start + len {
            return Err(RlpError::UnexpectedEof);
        }
        Ok((
            RlpItem::List(&input[start..start + len]),
            &input[start + len..],
        ))
    }
}

pub struct RlpListIter<'a> {
    pub remaining: &'a [u8],
}

impl<'a> Iterator for RlpListIter<'a> {
    type Item = Result<RlpItem<'a>, RlpError>;

    fn next(&mut self) -> Option<Self::Item> {
        if self.remaining.is_empty() {
            return None;
        }
        match read_rlp_item(self.remaining) {
            Ok((item, rest)) => {
                self.remaining = rest;
                Some(Ok(item))
            }
            Err(e) => {
                self.remaining = &[];
                Some(Err(e))
            }
        }
    }
}

pub fn decode_rlp_u64(bytes: &[u8]) -> Result<u64, RlpError> {
    if bytes.len() > 8 {
        return Err(RlpError::InvalidLength);
    }
    let mut val = 0u64;
    for &b in bytes {
        val = (val << 8) | (b as u64);
    }
    Ok(val)
}

pub fn decode_rlp_to(bytes: &[u8]) -> Option<[u8; 20]> {
    if bytes.len() == 20 {
        let mut out = [0u8; 20];
        out.copy_from_slice(bytes);
        Some(out)
    } else {
        None
    }
}

pub fn decode_rlp_selector(bytes: &[u8]) -> Option<[u8; 4]> {
    if bytes.len() >= 4 {
        let mut out = [0u8; 4];
        out.copy_from_slice(&bytes[..4]);
        Some(out)
    } else {
        None
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RawTxFields {
    pub tx_type: u8,
    pub nonce: Option<u64>,
    pub to: Option<[u8; 20]>,
    pub selector: Option<[u8; 4]>,
}

/// Minimal, zero-allocation RLP parser for Ethereum and Arbitrum raw signed transactions.
/// Handles:
/// - Legacy transactions: starts with RLP list prefix (0xc0..=0xff), tx_type = 0
/// - EIP-2930 (Type 1): starts with 0x01 followed by RLP list payload
/// - EIP-1559 (Type 2): starts with 0x02 followed by RLP list payload
/// - Arbitrum-specific or other typed txs (0x03..=0x7f): records tx_type, tolerates by skipping fields
pub fn parse_raw_signed_tx(raw: &[u8]) -> Result<RawTxFields, RlpError> {
    if raw.is_empty() {
        return Err(RlpError::UnexpectedEof);
    }

    let b0 = raw[0];
    if b0 >= 0xc0 {
        // Legacy Transaction
        let (item, _) = read_rlp_item(raw)?;
        let list_bytes = match item {
            RlpItem::List(b) => b,
            _ => return Err(RlpError::InvalidType),
        };
        let mut iter = RlpListIter {
            remaining: list_bytes,
        };

        // 0: nonce
        let nonce_bytes = match iter.next().ok_or(RlpError::UnexpectedEof)?? {
            RlpItem::String(b) => b,
            _ => return Err(RlpError::InvalidType),
        };
        let nonce = decode_rlp_u64(nonce_bytes).ok();

        // 1: gasPrice
        let _ = iter.next().ok_or(RlpError::UnexpectedEof)??;

        // 2: gasLimit
        let _ = iter.next().ok_or(RlpError::UnexpectedEof)??;

        // 3: to (20 bytes or empty for contract creation)
        let to_bytes = match iter.next().ok_or(RlpError::UnexpectedEof)?? {
            RlpItem::String(b) => b,
            _ => return Err(RlpError::InvalidType),
        };
        let to = decode_rlp_to(to_bytes);

        // 4: value
        let _ = iter.next().ok_or(RlpError::UnexpectedEof)??;

        // 5: data
        let data_bytes = match iter.next().ok_or(RlpError::UnexpectedEof)?? {
            RlpItem::String(b) => b,
            _ => return Err(RlpError::InvalidType),
        };
        let selector = decode_rlp_selector(data_bytes);

        Ok(RawTxFields {
            tx_type: 0,
            nonce,
            to,
            selector,
        })
    } else if b0 <= 0x7f {
        let tx_type = b0;
        let payload = &raw[1..];

        if tx_type == 1 {
            // EIP-2930 Type 1
            let (item, _) = read_rlp_item(payload)?;
            let list_bytes = match item {
                RlpItem::List(b) => b,
                _ => return Err(RlpError::InvalidType),
            };
            let mut iter = RlpListIter {
                remaining: list_bytes,
            };

            // 0: chainId
            let _ = iter.next().ok_or(RlpError::UnexpectedEof)??;

            // 1: nonce
            let nonce_bytes = match iter.next().ok_or(RlpError::UnexpectedEof)?? {
                RlpItem::String(b) => b,
                _ => return Err(RlpError::InvalidType),
            };
            let nonce = decode_rlp_u64(nonce_bytes).ok();

            // 2: gasPrice
            let _ = iter.next().ok_or(RlpError::UnexpectedEof)??;

            // 3: gasLimit
            let _ = iter.next().ok_or(RlpError::UnexpectedEof)??;

            // 4: to
            let to_bytes = match iter.next().ok_or(RlpError::UnexpectedEof)?? {
                RlpItem::String(b) => b,
                _ => return Err(RlpError::InvalidType),
            };
            let to = decode_rlp_to(to_bytes);

            // 5: value
            let _ = iter.next().ok_or(RlpError::UnexpectedEof)??;

            // 6: data
            let data_bytes = match iter.next().ok_or(RlpError::UnexpectedEof)?? {
                RlpItem::String(b) => b,
                _ => return Err(RlpError::InvalidType),
            };
            let selector = decode_rlp_selector(data_bytes);

            Ok(RawTxFields {
                tx_type: 1,
                nonce,
                to,
                selector,
            })
        } else if tx_type == 2 {
            // EIP-1559 Type 2
            let (item, _) = read_rlp_item(payload)?;
            let list_bytes = match item {
                RlpItem::List(b) => b,
                _ => return Err(RlpError::InvalidType),
            };
            let mut iter = RlpListIter {
                remaining: list_bytes,
            };

            // 0: chainId
            let _ = iter.next().ok_or(RlpError::UnexpectedEof)??;

            // 1: nonce
            let nonce_bytes = match iter.next().ok_or(RlpError::UnexpectedEof)?? {
                RlpItem::String(b) => b,
                _ => return Err(RlpError::InvalidType),
            };
            let nonce = decode_rlp_u64(nonce_bytes).ok();

            // 2: maxPriorityFeePerGas
            let _ = iter.next().ok_or(RlpError::UnexpectedEof)??;

            // 3: maxFeePerGas
            let _ = iter.next().ok_or(RlpError::UnexpectedEof)??;

            // 4: gasLimit
            let _ = iter.next().ok_or(RlpError::UnexpectedEof)??;

            // 5: to
            let to_bytes = match iter.next().ok_or(RlpError::UnexpectedEof)?? {
                RlpItem::String(b) => b,
                _ => return Err(RlpError::InvalidType),
            };
            let to = decode_rlp_to(to_bytes);

            // 6: value
            let _ = iter.next().ok_or(RlpError::UnexpectedEof)??;

            // 7: data
            let data_bytes = match iter.next().ok_or(RlpError::UnexpectedEof)?? {
                RlpItem::String(b) => b,
                _ => return Err(RlpError::InvalidType),
            };
            let selector = decode_rlp_selector(data_bytes);

            Ok(RawTxFields {
                tx_type: 2,
                nonce,
                to,
                selector,
            })
        } else if tx_type == 4 {
            // EIP-7702 authorization-list transaction. Record path separately
            // validates the exact 13-field schema and whole-payload boundary.
            let (item, remaining) = read_rlp_item(payload)?;
            if !remaining.is_empty() {
                return Err(RlpError::InvalidType);
            }
            let list_bytes = match item {
                RlpItem::List(b) => b,
                _ => return Err(RlpError::InvalidType),
            };
            let mut iter = RlpListIter {
                remaining: list_bytes,
            };
            let _ = iter.next().ok_or(RlpError::UnexpectedEof)??; // chain id
            let nonce_bytes = match iter.next().ok_or(RlpError::UnexpectedEof)?? {
                RlpItem::String(b) => b,
                _ => return Err(RlpError::InvalidType),
            };
            let nonce = decode_rlp_u64(nonce_bytes).ok();
            let _ = iter.next().ok_or(RlpError::UnexpectedEof)??; // priority fee
            let _ = iter.next().ok_or(RlpError::UnexpectedEof)??; // max fee
            let _ = iter.next().ok_or(RlpError::UnexpectedEof)??; // gas limit
            let to_bytes = match iter.next().ok_or(RlpError::UnexpectedEof)?? {
                RlpItem::String(b) => b,
                _ => return Err(RlpError::InvalidType),
            };
            let to = decode_rlp_to(to_bytes);
            let _ = iter.next().ok_or(RlpError::UnexpectedEof)??; // value
            let data_bytes = match iter.next().ok_or(RlpError::UnexpectedEof)?? {
                RlpItem::String(b) => b,
                _ => return Err(RlpError::InvalidType),
            };
            let selector = decode_rlp_selector(data_bytes);
            let _ = iter.next().ok_or(RlpError::UnexpectedEof)??; // access list
            let _ = iter.next().ok_or(RlpError::UnexpectedEof)??; // authorization list
            let _ = iter.next().ok_or(RlpError::UnexpectedEof)??; // y parity
            let _ = iter.next().ok_or(RlpError::UnexpectedEof)??; // r
            let _ = iter.next().ok_or(RlpError::UnexpectedEof)??; // s
            if iter.next().is_some() {
                return Err(RlpError::InvalidType);
            }
            Ok(RawTxFields {
                tx_type,
                nonce,
                to,
                selector,
            })
        } else {
            // Preserve the upstream permissive API; record-only processing
            // classifies and fails closed on types without proven schema.
            Ok(RawTxFields {
                tx_type,
                nonce: None,
                to: None,
                selector: None,
            })
        }
    } else {
        Err(RlpError::InvalidType)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn encode_u64(val: u64) -> Vec<u8> {
        if val == 0 {
            vec![0x80]
        } else if val < 0x80 {
            vec![val as u8]
        } else {
            let be = val.to_be_bytes();
            let start = be.iter().position(|&x| x != 0).unwrap();
            let slice = &be[start..];
            let mut out = vec![0x80 + slice.len() as u8];
            out.extend_from_slice(slice);
            out
        }
    }

    fn encode_bytes(bytes: &[u8]) -> Vec<u8> {
        if bytes.len() == 1 && bytes[0] < 0x80 {
            vec![bytes[0]]
        } else if bytes.len() <= 55 {
            let mut out = vec![0x80 + bytes.len() as u8];
            out.extend_from_slice(bytes);
            out
        } else {
            let len_bytes = bytes.len().to_be_bytes();
            let start = len_bytes.iter().position(|&x| x != 0).unwrap();
            let slice = &len_bytes[start..];
            let mut out = vec![0xb7 + slice.len() as u8];
            out.extend_from_slice(slice);
            out.extend_from_slice(bytes);
            out
        }
    }

    fn encode_list(items: &[Vec<u8>]) -> Vec<u8> {
        let total_payload: Vec<u8> = items.concat();
        if total_payload.len() <= 55 {
            let mut out = vec![0xc0 + total_payload.len() as u8];
            out.extend_from_slice(&total_payload);
            out
        } else {
            let len_bytes = total_payload.len().to_be_bytes();
            let start = len_bytes.iter().position(|&x| x != 0).unwrap();
            let slice = &len_bytes[start..];
            let mut out = vec![0xf7 + slice.len() as u8];
            out.extend_from_slice(slice);
            out.extend_from_slice(&total_payload);
            out
        }
    }

    #[test]
    fn test_parse_legacy_tx() {
        let to_addr = [0x11u8; 20];
        let data = [0xa9, 0x05, 0x9c, 0xbb, 0x00, 0x12]; // selector 0xa9059cbb
        let items = vec![
            encode_u64(42),            // 0: nonce
            encode_u64(20_000_000),    // 1: gasprice
            encode_u64(100_000),       // 2: gaslimit
            encode_bytes(&to_addr),    // 3: to
            encode_u64(1_000_000),     // 4: value
            encode_bytes(&data),       // 5: data
            encode_u64(27),            // 6: v
            encode_bytes(&[0xaa; 32]), // 7: r
            encode_bytes(&[0xbb; 32]), // 8: s
        ];
        let raw = encode_list(&items);

        let fields = parse_raw_signed_tx(&raw).expect("must parse legacy");
        assert_eq!(fields.tx_type, 0);
        assert_eq!(fields.nonce, Some(42));
        assert_eq!(fields.to, Some(to_addr));
        assert_eq!(fields.selector, Some([0xa9, 0x05, 0x9c, 0xbb]));
    }

    #[test]
    fn test_parse_legacy_contract_creation() {
        let items = vec![
            encode_u64(0),                           // 0: nonce
            encode_u64(1_000_000),                   // 1: gasprice
            encode_u64(500_000),                     // 2: gaslimit
            encode_bytes(&[]),                       // 3: to = empty string (contract creation)
            encode_u64(0),                           // 4: value
            encode_bytes(&[0x60, 0x80, 0x60, 0x40]), // 5: init code (selector = first 4 bytes)
            encode_u64(27),                          // 6: v
            encode_bytes(&[0x01; 32]),
            encode_bytes(&[0x02; 32]),
        ];
        let raw = encode_list(&items);

        let fields = parse_raw_signed_tx(&raw).expect("must parse legacy creation");
        assert_eq!(fields.tx_type, 0);
        assert_eq!(fields.nonce, Some(0));
        assert_eq!(fields.to, None, "contract creation must have to == None");
        assert_eq!(fields.selector, Some([0x60, 0x80, 0x60, 0x40]));
    }

    #[test]
    fn test_parse_type1_tx() {
        let to_addr = [0x22u8; 20];
        let data = [0x09, 0x5e, 0xa7, 0xb3]; // selector 0x095ea7b3
        let items = vec![
            encode_u64(4663),          // 0: chainId
            encode_u64(10),            // 1: nonce
            encode_u64(100),           // 2: gasPrice
            encode_u64(21000),         // 3: gasLimit
            encode_bytes(&to_addr),    // 4: to
            encode_u64(50),            // 5: value
            encode_bytes(&data),       // 6: data
            encode_list(&[]),          // 7: accessList
            encode_u64(0),             // 8: yParity
            encode_bytes(&[0x11; 32]), // 9: r
            encode_bytes(&[0x22; 32]), // 10: s
        ];
        let list_bytes = encode_list(&items);
        let mut raw = vec![0x01]; // type 1 prefix
        raw.extend_from_slice(&list_bytes);

        let fields = parse_raw_signed_tx(&raw).expect("must parse type 1");
        assert_eq!(fields.tx_type, 1);
        assert_eq!(fields.nonce, Some(10));
        assert_eq!(fields.to, Some(to_addr));
        assert_eq!(fields.selector, Some([0x09, 0x5e, 0xa7, 0xb3]));
    }

    #[test]
    fn test_parse_type2_tx() {
        let to_addr = [0x33u8; 20];
        let data = [0xab, 0xf1, 0x1c, 0xc1, 0x01, 0x02];
        let items = vec![
            encode_u64(4663),          // 0: chainId
            encode_u64(999),           // 1: nonce
            encode_u64(1),             // 2: maxPriorityFeePerGas
            encode_u64(2),             // 3: maxFeePerGas
            encode_u64(21000),         // 4: gasLimit
            encode_bytes(&to_addr),    // 5: to
            encode_u64(0),             // 6: value
            encode_bytes(&data),       // 7: data
            encode_list(&[]),          // 8: accessList
            encode_u64(1),             // 9: yParity
            encode_bytes(&[0x33; 32]), // 10: r
            encode_bytes(&[0x44; 32]), // 11: s
        ];
        let list_bytes = encode_list(&items);
        let mut raw = vec![0x02]; // type 2 prefix
        raw.extend_from_slice(&list_bytes);

        let fields = parse_raw_signed_tx(&raw).expect("must parse type 2");
        assert_eq!(fields.tx_type, 2);
        assert_eq!(fields.nonce, Some(999));
        assert_eq!(fields.to, Some(to_addr));
        assert_eq!(fields.selector, Some([0xab, 0xf1, 0x1c, 0xc1]));
    }

    #[test]
    fn test_parse_arbitrum_specific_or_unsupported_type() {
        let raw = vec![0x64, 0x01, 0x02, 0x03]; // type 0x64 (Arbitrum Deposit Tx)
        let fields = parse_raw_signed_tx(&raw).expect("must tolerate arbitrary types");
        assert_eq!(fields.tx_type, 0x64);
        assert_eq!(fields.nonce, None);
        assert_eq!(fields.to, None);
        assert_eq!(fields.selector, None);
    }

    #[test]
    fn test_parse_empty_data_has_no_selector() {
        let to_addr = [0x44u8; 20];
        let items = vec![
            encode_u64(4663),       // 0: chainId
            encode_u64(7),          // 1: nonce
            encode_u64(1),          // 2: maxPriorityFee
            encode_u64(2),          // 3: maxFee
            encode_u64(21000),      // 4: gasLimit
            encode_bytes(&to_addr), // 5: to
            encode_u64(100),        // 6: value
            encode_bytes(&[]),      // 7: data = empty
            encode_list(&[]),
            encode_u64(0),
            encode_bytes(&[0; 32]),
            encode_bytes(&[0; 32]),
        ];
        let mut raw = vec![0x02];
        raw.extend_from_slice(&encode_list(&items));

        let fields = parse_raw_signed_tx(&raw).expect("must parse");
        assert_eq!(fields.tx_type, 2);
        assert_eq!(fields.selector, None);
    }
}
