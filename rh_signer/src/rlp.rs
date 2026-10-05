pub fn to_min_be_bytes(val: u64) -> Vec<u8> {
    let be = val.to_be_bytes();
    let first_non_zero = be.iter().position(|&b| b != 0).unwrap_or(7);
    be[first_non_zero..].to_vec()
}

pub fn rlp_encode_bytes(bytes: &[u8], out: &mut Vec<u8>) {
    if bytes.len() == 1 && bytes[0] < 0x80 {
        out.push(bytes[0]);
    } else if bytes.len() <= 55 {
        out.push(0x80 + bytes.len() as u8);
        out.extend_from_slice(bytes);
    } else {
        let len_bytes = to_min_be_bytes(bytes.len() as u64);
        out.push(0xb7 + len_bytes.len() as u8);
        out.extend_from_slice(&len_bytes);
        out.extend_from_slice(bytes);
    }
}

pub fn rlp_encode_uint(val: u128, out: &mut Vec<u8>) {
    if val == 0 {
        out.push(0x80);
    } else {
        let be = val.to_be_bytes();
        let idx = be.iter().position(|&b| b != 0).unwrap();
        rlp_encode_bytes(&be[idx..], out);
    }
}

pub fn rlp_encode_u256(val: &[u8; 32], out: &mut Vec<u8>) {
    match val.iter().position(|&b| b != 0) {
        None => out.push(0x80),
        Some(idx) => rlp_encode_bytes(&val[idx..], out),
    }
}

pub fn rlp_encode_list(payload: &[u8], out: &mut Vec<u8>) {
    if payload.len() <= 55 {
        out.push(0xc0 + payload.len() as u8);
        out.extend_from_slice(payload);
    } else {
        let len_bytes = to_min_be_bytes(payload.len() as u64);
        out.push(0xf7 + len_bytes.len() as u8);
        out.extend_from_slice(&len_bytes);
        out.extend_from_slice(payload);
    }
}

#[allow(clippy::too_many_arguments)]
pub fn encode_eip1559_unsigned_payload(
    chain_id: u64,
    nonce: u64,
    max_priority_fee_per_gas: u128,
    max_fee_per_gas: u128,
    gas_limit: u64,
    to: &[u8; 20],
    value: u128,
    data: &[u8],
) -> Vec<u8> {
    let mut payload = Vec::new();
    rlp_encode_uint(chain_id as u128, &mut payload);
    rlp_encode_uint(nonce as u128, &mut payload);
    rlp_encode_uint(max_priority_fee_per_gas, &mut payload);
    rlp_encode_uint(max_fee_per_gas, &mut payload);
    rlp_encode_uint(gas_limit as u128, &mut payload);
    rlp_encode_bytes(to, &mut payload);
    rlp_encode_uint(value, &mut payload);
    rlp_encode_bytes(data, &mut payload);
    payload.push(0xc0); // accessList: []

    let mut tx = vec![0x02];
    rlp_encode_list(&payload, &mut tx);
    tx
}

#[allow(clippy::too_many_arguments)]
pub fn encode_eip1559_signed_payload(
    chain_id: u64,
    nonce: u64,
    max_priority_fee_per_gas: u128,
    max_fee_per_gas: u128,
    gas_limit: u64,
    to: &[u8; 20],
    value: u128,
    data: &[u8],
    v: u8,
    r: &[u8; 32],
    s: &[u8; 32],
) -> Vec<u8> {
    let mut payload = Vec::new();
    rlp_encode_uint(chain_id as u128, &mut payload);
    rlp_encode_uint(nonce as u128, &mut payload);
    rlp_encode_uint(max_priority_fee_per_gas, &mut payload);
    rlp_encode_uint(max_fee_per_gas, &mut payload);
    rlp_encode_uint(gas_limit as u128, &mut payload);
    rlp_encode_bytes(to, &mut payload);
    rlp_encode_uint(value, &mut payload);
    rlp_encode_bytes(data, &mut payload);
    payload.push(0xc0); // accessList: []
    rlp_encode_uint(v as u128, &mut payload);
    rlp_encode_u256(r, &mut payload);
    rlp_encode_u256(s, &mut payload);

    let mut tx = vec![0x02];
    rlp_encode_list(&payload, &mut tx);
    tx
}
