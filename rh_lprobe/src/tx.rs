use crate::config::{COMPILED_MAX_FEE_PER_GAS_WEI, FIXED_CHAIN_ID, HARD_MAX_GAS_LIMIT};
use k256::ecdsa::{RecoveryId, Signature, SigningKey, VerifyingKey};
use rh_signer::key::RedactedKey;
use tiny_keccak::{Hasher, Keccak};

#[inline(always)]
pub fn keccak256(data: &[u8]) -> [u8; 32] {
    let mut keccak = Keccak::v256();
    let mut out = [0u8; 32];
    keccak.update(data);
    keccak.finalize(&mut out);
    out
}

#[derive(Debug, Clone)]
pub struct SignedProbeTx {
    pub nonce: u64,
    pub max_fee_per_gas: u128,
    pub max_priority_fee_per_gas: u128,
    pub raw_bytes: Vec<u8>,
    pub raw_hex: String,
    pub tx_hash: String,
    pub tx_hash_bytes: [u8; 32],
}

#[derive(Debug, thiserror::Error)]
pub enum TxBuildError {
    #[error("max_fee_per_gas {0} exceeds compile-time upper limit {COMPILED_MAX_FEE_PER_GAS_WEI}")]
    MaxFeeExceedsLimit(u128),
    #[error("tip {0} exceeds max_fee_per_gas {1}")]
    TipExceedsMaxFee(u128, u128),
    #[error("gas estimate is zero")]
    GasEstimateZero,
    #[error("gas estimate arithmetic overflow")]
    GasEstimateOverflow,
    #[error(
        "gas estimate {estimate} with 20% margin requires {gas_limit}, above hard cap {HARD_MAX_GAS_LIMIT}"
    )]
    GasLimitExceedsHardCap { estimate: u64, gas_limit: u64 },
    #[error("gas_limit {0} exceeds hard cap {HARD_MAX_GAS_LIMIT}")]
    GasLimitExceedsCap(u64),
    #[error("signing error: {0}")]
    SigningFailed(String),
    #[error("address decoding error: {0}")]
    AddressError(String),
    #[error("shape verification failed: {0}")]
    ShapeVerificationFailed(String),
}

/// Builds and signs an immutable, fixed-shape EIP-1559 0-value self-transfer transaction.
/// HARD RULE: to == from == expected_address, value == 0, data == [],
/// gas_limit <= 50,000, chain_id == 4663.
pub fn build_and_sign_probe_tx(
    key: &RedactedKey,
    expected_address: &[u8; 20],
    nonce: u64,
    gas_limit: u64,
    max_fee_per_gas: u128,
    tip_wei: u128,
) -> Result<SignedProbeTx, TxBuildError> {
    build_and_sign_probe_tx_with_verifier(
        key,
        expected_address,
        nonce,
        gas_limit,
        max_fee_per_gas,
        tip_wei,
        verify_probe_tx_shape,
    )
}

/// Builds a self-transfer carrying only the frozen comparison payload. This opt-in path pins
/// the payload digest and retains the same recipient, value, chain, gas, and fee checks.
pub fn build_and_sign_baseline_tx(
    key: &RedactedKey,
    expected_address: &[u8; 20],
    nonce: u64,
    gas_limit: u64,
    max_fee_per_gas: u128,
    tip_wei: u128,
    data: &[u8],
) -> Result<SignedProbeTx, TxBuildError> {
    use sha2::Digest;
    if data.len() != crate::compare::BASELINE_DATA_BYTES
        || hex::encode(sha2::Sha256::digest(data)) != crate::compare::BASELINE_DATA_SHA256
    {
        return Err(TxBuildError::ShapeVerificationFailed(
            "baseline payload mismatch".into(),
        ));
    }
    build_and_sign_data_tx(
        key,
        expected_address,
        nonce,
        gas_limit,
        max_fee_per_gas,
        tip_wei,
        data,
        |raw, address, n, gas, fee, tip| {
            verify_baseline_tx_shape(raw, address, n, gas, fee, tip, data)
        },
    )
}

fn build_and_sign_probe_tx_with_verifier<V>(
    key: &RedactedKey,
    expected_address: &[u8; 20],
    nonce: u64,
    gas_limit: u64,
    max_fee_per_gas: u128,
    tip_wei: u128,
    verify: V,
) -> Result<SignedProbeTx, TxBuildError>
where
    V: FnOnce(&[u8], &[u8; 20], u64, u64, u128, u128) -> Result<(), TxBuildError>,
{
    build_and_sign_data_tx(
        key,
        expected_address,
        nonce,
        gas_limit,
        max_fee_per_gas,
        tip_wei,
        &[],
        verify,
    )
}

#[allow(clippy::too_many_arguments)]
fn build_and_sign_data_tx<V>(
    key: &RedactedKey,
    expected_address: &[u8; 20],
    nonce: u64,
    gas_limit: u64,
    max_fee_per_gas: u128,
    tip_wei: u128,
    data: &[u8],
    verify: V,
) -> Result<SignedProbeTx, TxBuildError>
where
    V: FnOnce(&[u8], &[u8; 20], u64, u64, u128, u128) -> Result<(), TxBuildError>,
{
    // 1. Verify fee ceilings
    if max_fee_per_gas > COMPILED_MAX_FEE_PER_GAS_WEI {
        return Err(TxBuildError::MaxFeeExceedsLimit(max_fee_per_gas));
    }
    if tip_wei > max_fee_per_gas {
        return Err(TxBuildError::TipExceedsMaxFee(tip_wei, max_fee_per_gas));
    }
    if gas_limit > HARD_MAX_GAS_LIMIT {
        return Err(TxBuildError::GasLimitExceedsCap(gas_limit));
    }

    // 2. Transaction shape is fixed; gas limit is estimated with a bounded margin.
    let chain_id = FIXED_CHAIN_ID;
    let to = *expected_address;
    let value = 0u128;
    // 3. Encode unsigned payload: [0x02] + rlp([chain_id, nonce, tip, max_fee, gas_limit, to, value, data, []])
    let unsigned_bytes = rh_signer::rlp::encode_eip1559_unsigned_payload(
        chain_id,
        nonce,
        tip_wei,
        max_fee_per_gas,
        gas_limit,
        &to,
        value,
        data,
    );

    // 4. Calculate sighash
    let sighash = keccak256(&unsigned_bytes);

    // 5. Sign with zeroize protection
    let (sig_norm, recid_norm) = key.with_signing_key_for_lprobe(|signing_key: &SigningKey| {
        let (sig, recid): (Signature, RecoveryId) = signing_key
            .sign_prehash_recoverable(&sighash)
            .map_err(|e| TxBuildError::SigningFailed(e.to_string()))?;

        // Low-s normalization
        let (s_norm, r_norm) = if let Some(sig_low) = sig.normalize_s() {
            let flipped = RecoveryId::from_byte(recid.to_byte() ^ 1)
                .ok_or_else(|| TxBuildError::SigningFailed("recovery id flip failed".into()))?;
            (sig_low, flipped)
        } else {
            (sig, recid)
        };
        Ok::<(Signature, RecoveryId), TxBuildError>((s_norm, r_norm))
    })?;

    let y_parity = recid_norm.to_byte();
    let r_bytes: [u8; 32] = sig_norm.r().to_bytes().into();
    let s_bytes: [u8; 32] = sig_norm.s().to_bytes().into();

    // 6. Encode signed payload
    let raw_bytes = rh_signer::rlp::encode_eip1559_signed_payload(
        chain_id,
        nonce,
        tip_wei,
        max_fee_per_gas,
        gas_limit,
        &to,
        value,
        data,
        y_parity,
        &r_bytes,
        &s_bytes,
    );

    // 7. Verify shape independently before returning
    verify(
        &raw_bytes,
        expected_address,
        nonce,
        gas_limit,
        max_fee_per_gas,
        tip_wei,
    )?;

    let tx_hash_bytes = keccak256(&raw_bytes);
    let tx_hash = format!("0x{}", hex::encode(tx_hash_bytes));
    let raw_hex = format!("0x{}", hex::encode(&raw_bytes));

    Ok(SignedProbeTx {
        nonce,
        max_fee_per_gas,
        max_priority_fee_per_gas: tip_wei,
        raw_bytes,
        raw_hex,
        tx_hash,
        tx_hash_bytes,
    })
}

pub fn gas_limit_from_estimate(estimate: u64) -> Result<u64, TxBuildError> {
    if estimate == 0 {
        return Err(TxBuildError::GasEstimateZero);
    }
    let gas_limit = estimate
        .checked_mul(12)
        .and_then(|value| value.checked_add(9))
        .map(|value| value / 10)
        .ok_or(TxBuildError::GasEstimateOverflow)?;
    if gas_limit > HARD_MAX_GAS_LIMIT {
        return Err(TxBuildError::GasLimitExceedsHardCap {
            estimate,
            gas_limit,
        });
    }
    Ok(gas_limit)
}

#[cfg(test)]
mod verifier_tests {
    use super::*;
    use std::io::Write;

    #[test]
    fn signed_transaction_builder_propagates_shape_verifier_failure() {
        let dir = tempfile::tempdir().unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let mut permissions = std::fs::metadata(dir.path()).unwrap().permissions();
            permissions.set_mode(0o700);
            std::fs::set_permissions(dir.path(), permissions).unwrap();
        }
        let key_path = dir.path().join("fixture.key");
        let key_hex = "4c0883a69102937d6231471b5dbb6204fe5129617082792ae468d01a07472314";
        let expected_address = "0xd1ebb375c7a860d866ed9d8061f95ccbd525d510";
        let mut key_file = std::fs::File::create(&key_path).unwrap();
        key_file.write_all(key_hex.as_bytes()).unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let mut permissions = std::fs::metadata(&key_path).unwrap().permissions();
            permissions.set_mode(0o600);
            std::fs::set_permissions(&key_path, permissions).unwrap();
        }
        drop(key_file);

        let key = rh_signer::key::load_key_file_with_expected_address(&key_path, expected_address)
            .unwrap();
        let mut address = [0u8; 20];
        hex::decode_to_slice(&expected_address[2..], &mut address).unwrap();

        let result = build_and_sign_probe_tx_with_verifier(
            &key,
            &address,
            7,
            27_814,
            20_000_000,
            0,
            |_, _, _, _, _, _| {
                Err(TxBuildError::ShapeVerificationFailed(
                    "injected verifier rejection".into(),
                ))
            },
        );

        assert!(matches!(
            result,
            Err(TxBuildError::ShapeVerificationFailed(ref message))
                if message == "injected verifier rejection"
        ));
    }
}

/// Independent decoder and verifier for signed EIP-1559 probe transactions.
/// Ensures all fields match hard safety requirements.
pub fn verify_probe_tx_shape(
    raw_bytes: &[u8],
    expected_address: &[u8; 20],
    expected_nonce: u64,
    expected_gas_limit: u64,
    expected_max_fee: u128,
    expected_tip: u128,
) -> Result<(), TxBuildError> {
    verify_tx_shape_with_data(
        raw_bytes,
        expected_address,
        expected_nonce,
        expected_gas_limit,
        expected_max_fee,
        expected_tip,
        &[],
    )
}

pub fn verify_baseline_tx_shape(
    raw_bytes: &[u8],
    expected_address: &[u8; 20],
    expected_nonce: u64,
    expected_gas_limit: u64,
    expected_max_fee: u128,
    expected_tip: u128,
    expected_data: &[u8],
) -> Result<(), TxBuildError> {
    use sha2::Digest;
    if expected_data.len() != crate::compare::BASELINE_DATA_BYTES
        || hex::encode(sha2::Sha256::digest(expected_data)) != crate::compare::BASELINE_DATA_SHA256
    {
        return Err(TxBuildError::ShapeVerificationFailed(
            "baseline payload mismatch".into(),
        ));
    }
    verify_tx_shape_with_data(
        raw_bytes,
        expected_address,
        expected_nonce,
        expected_gas_limit,
        expected_max_fee,
        expected_tip,
        expected_data,
    )
}

fn verify_tx_shape_with_data(
    raw_bytes: &[u8],
    expected_address: &[u8; 20],
    expected_nonce: u64,
    expected_gas_limit: u64,
    expected_max_fee: u128,
    expected_tip: u128,
    expected_data: &[u8],
) -> Result<(), TxBuildError> {
    if expected_gas_limit > HARD_MAX_GAS_LIMIT {
        return Err(TxBuildError::GasLimitExceedsCap(expected_gas_limit));
    }
    if raw_bytes.is_empty() || raw_bytes[0] != 0x02 {
        return Err(TxBuildError::ShapeVerificationFailed(
            "tx type is not 0x02".into(),
        ));
    }

    // Parse with rh_hotpath's parser for cross-check
    let parsed = rh_hotpath::rlp::parse_raw_signed_tx(raw_bytes)
        .map_err(|e| TxBuildError::ShapeVerificationFailed(format!("rlp parse error: {:?}", e)))?;

    if parsed.tx_type != 0x02 {
        return Err(TxBuildError::ShapeVerificationFailed(
            "parsed tx_type != 2".into(),
        ));
    }
    if parsed.nonce != Some(expected_nonce) {
        return Err(TxBuildError::ShapeVerificationFailed(format!(
            "nonce mismatch: got {:?}, expected {}",
            parsed.nonce, expected_nonce
        )));
    }
    if parsed.to.as_ref() != Some(expected_address) {
        return Err(TxBuildError::ShapeVerificationFailed(
            "to address != expected_address".into(),
        ));
    }

    // Also verify by decoding the full signed RLP list
    let rlp_payload = &raw_bytes[1..];
    let (items, _) = decode_rlp_list(rlp_payload).map_err(TxBuildError::ShapeVerificationFailed)?;

    if items.len() != 12 {
        return Err(TxBuildError::ShapeVerificationFailed(format!(
            "expected 12 items in EIP-1559 signed payload, got {}",
            items.len()
        )));
    }

    // items: [chain_id, nonce, tip, max_fee, gas_limit, to, value, data, access_list, y_parity, r, s]
    let chain_id = decode_rlp_uint(&items[0]);
    let nonce = decode_rlp_uint(&items[1]);
    let tip = decode_rlp_uint(&items[2]);
    let max_fee = decode_rlp_uint(&items[3]);
    let gas_limit = decode_rlp_uint(&items[4]);
    let to_bytes = &items[5];
    let value = decode_rlp_uint(&items[6]);
    let data = &items[7];
    let access_list = &items[8];

    if chain_id != FIXED_CHAIN_ID as u128 {
        return Err(TxBuildError::ShapeVerificationFailed(format!(
            "chain_id mismatch: {}",
            chain_id
        )));
    }
    if nonce != expected_nonce as u128 {
        return Err(TxBuildError::ShapeVerificationFailed(
            "nonce mismatch".into(),
        ));
    }
    if tip != expected_tip {
        return Err(TxBuildError::ShapeVerificationFailed("tip mismatch".into()));
    }
    if max_fee != expected_max_fee {
        return Err(TxBuildError::ShapeVerificationFailed(
            "max_fee mismatch".into(),
        ));
    }
    if gas_limit != expected_gas_limit as u128 {
        return Err(TxBuildError::ShapeVerificationFailed(format!(
            "gas_limit mismatch: got {}, expected {}",
            gas_limit, expected_gas_limit
        )));
    }
    if to_bytes.as_slice() != expected_address.as_slice() {
        return Err(TxBuildError::ShapeVerificationFailed(
            "to != expected_address".into(),
        ));
    }
    if value != 0 {
        return Err(TxBuildError::ShapeVerificationFailed(format!(
            "value must be 0, got {}",
            value
        )));
    }
    if data != expected_data {
        return Err(TxBuildError::ShapeVerificationFailed(
            "data payload mismatch".into(),
        ));
    }
    if !access_list.is_empty() {
        return Err(TxBuildError::ShapeVerificationFailed(
            "access_list must be empty".into(),
        ));
    }

    // Verify cryptographic signature recovers to expected_address
    let y_parity = decode_rlp_uint(&items[9]) as u8;
    let r_bytes = pad_to_32(&items[10]);
    let s_bytes = pad_to_32(&items[11]);

    let recid = RecoveryId::from_byte(y_parity)
        .ok_or_else(|| TxBuildError::ShapeVerificationFailed("invalid recovery id".into()))?;
    let sig = Signature::from_scalars(r_bytes, s_bytes)
        .map_err(|e| TxBuildError::ShapeVerificationFailed(e.to_string()))?;

    // Reconstruct unsigned sighash
    let unsigned_bytes = rh_signer::rlp::encode_eip1559_unsigned_payload(
        FIXED_CHAIN_ID,
        expected_nonce,
        expected_tip,
        expected_max_fee,
        expected_gas_limit,
        expected_address,
        0,
        expected_data,
    );
    let sighash = keccak256(&unsigned_bytes);

    let recovered_key = VerifyingKey::recover_from_prehash(&sighash, &sig, recid)
        .map_err(|e| TxBuildError::ShapeVerificationFailed(e.to_string()))?;
    let encoded_point = recovered_key.to_encoded_point(false);
    let pub_uncompressed = &encoded_point.as_bytes()[1..];
    let pub_hash = keccak256(pub_uncompressed);
    let mut recovered_addr = [0u8; 20];
    recovered_addr.copy_from_slice(&pub_hash[12..32]);

    if recovered_addr != *expected_address {
        return Err(TxBuildError::ShapeVerificationFailed(format!(
            "recovered address 0x{} != expected 0x{}",
            hex::encode(recovered_addr),
            hex::encode(expected_address)
        )));
    }

    Ok(())
}

fn pad_to_32(slice: &[u8]) -> [u8; 32] {
    let mut out = [0u8; 32];
    if slice.len() <= 32 {
        out[32 - slice.len()..].copy_from_slice(slice);
    }
    out
}

fn decode_rlp_uint(bytes: &[u8]) -> u128 {
    let mut val = 0u128;
    for &b in bytes {
        val = (val << 8) | (b as u128);
    }
    val
}

fn decode_rlp_list(data: &[u8]) -> Result<(Vec<Vec<u8>>, usize), String> {
    if data.is_empty() {
        return Err("empty rlp data".into());
    }
    let (payload, total_len) = if data[0] >= 0xc0 && data[0] <= 0xf7 {
        let len = (data[0] - 0xc0) as usize;
        if data.len() < 1 + len {
            return Err("truncated rlp list".into());
        }
        (&data[1..1 + len], 1 + len)
    } else if data[0] > 0xf7 {
        let len_of_len = (data[0] - 0xf7) as usize;
        if data.len() < 1 + len_of_len {
            return Err("truncated rlp list length".into());
        }
        let mut len = 0usize;
        for &b in &data[1..1 + len_of_len] {
            len = (len << 8) | (b as usize);
        }
        if data.len() < 1 + len_of_len + len {
            return Err("truncated rlp list body".into());
        }
        (
            &data[1 + len_of_len..1 + len_of_len + len],
            1 + len_of_len + len,
        )
    } else {
        return Err("not an rlp list".into());
    };

    let mut items = Vec::new();
    let mut offset = 0;
    while offset < payload.len() {
        let prefix = payload[offset];
        if prefix < 0x80 {
            items.push(vec![prefix]);
            offset += 1;
        } else if prefix <= 0xb7 {
            let len = (prefix - 0x80) as usize;
            offset += 1;
            if offset + len > payload.len() {
                return Err("truncated rlp string".into());
            }
            items.push(payload[offset..offset + len].to_vec());
            offset += len;
        } else if prefix < 0xc0 {
            let len_of_len = (prefix - 0xb7) as usize;
            offset += 1;
            let mut len = 0usize;
            for &b in &payload[offset..offset + len_of_len] {
                len = (len << 8) | (b as usize);
            }
            offset += len_of_len;
            if offset + len > payload.len() {
                return Err("truncated long rlp string".into());
            }
            items.push(payload[offset..offset + len].to_vec());
            offset += len;
        } else {
            // list item
            let (sublist, sublen) = decode_rlp_list(&payload[offset..])?;
            let mut flat = Vec::new();
            for it in sublist {
                flat.extend(it);
            }
            items.push(flat);
            offset += sublen;
        }
    }

    Ok((items, total_len))
}

#[cfg(test)]
mod tests {
    use super::*;
    use rh_signer::key::load_key_file_with_expected_address;
    use std::fs::File;
    use std::io::Write;
    #[cfg(unix)]
    use std::os::unix::fs::PermissionsExt;

    fn create_test_key_file() -> (tempfile::TempDir, RedactedKey, [u8; 20]) {
        let dir = tempfile::tempdir().unwrap();
        #[cfg(unix)]
        {
            let mut dir_perms = std::fs::metadata(dir.path()).unwrap().permissions();
            dir_perms.set_mode(0o700);
            std::fs::set_permissions(dir.path(), dir_perms).unwrap();
        }

        let key_hex = "4c0883a69102937d6231471b5dbb6204fe5129617082792ae468d01a07472314";
        let expected_addr_str = "0xd1ebb375c7a860d866ed9d8061f95ccbd525d510";
        let key_path = dir.path().join("test.key");
        {
            let mut f = File::create(&key_path).unwrap();
            f.write_all(key_hex.as_bytes()).unwrap();
            #[cfg(unix)]
            {
                let mut perms = std::fs::metadata(&key_path).unwrap().permissions();
                perms.set_mode(0o600);
                std::fs::set_permissions(&key_path, perms).unwrap();
            }
        }

        let key = load_key_file_with_expected_address(&key_path, expected_addr_str).unwrap();
        let mut addr = [0u8; 20];
        hex::decode_to_slice(&expected_addr_str[2..], &mut addr).unwrap();
        (dir, key, addr)
    }

    #[test]
    fn test_shape_and_signature_verification() {
        let (_dir, key, addr) = create_test_key_file();
        let tx = build_and_sign_probe_tx(&key, &addr, 5, 27_814, 20_000_000, 0).expect("build ok");
        assert_eq!(tx.nonce, 5);
        assert_eq!(tx.max_fee_per_gas, 20_000_000);
        assert!(tx.tx_hash.starts_with("0x"));
        assert_eq!(tx.tx_hash.len(), 66);
    }

    #[test]
    fn test_max_fee_ceiling_enforced() {
        let (_dir, key, addr) = create_test_key_file();
        let err =
            build_and_sign_probe_tx(&key, &addr, 0, 27_814, COMPILED_MAX_FEE_PER_GAS_WEI + 1, 0);
        assert!(matches!(err, Err(TxBuildError::MaxFeeExceedsLimit(_))));
    }

    #[test]
    fn test_tip_exceeds_max_fee_rejected() {
        let (_dir, key, addr) = create_test_key_file();
        let err = build_and_sign_probe_tx(&key, &addr, 0, 27_814, 10_000_000, 10_000_001);
        assert!(matches!(err, Err(TxBuildError::TipExceedsMaxFee(_, _))));
    }

    #[test]
    fn estimated_gas_gets_ceil_twenty_percent_margin() {
        assert_eq!(gas_limit_from_estimate(23_178).unwrap(), 27_814);
    }

    #[test]
    fn estimate_over_hard_gas_cap_is_rejected() {
        assert!(matches!(
            gas_limit_from_estimate(50_001),
            Err(TxBuildError::GasLimitExceedsHardCap { .. })
        ));
    }

    #[test]
    fn zero_estimate_does_not_fall_back_to_a_fixed_limit() {
        assert!(matches!(
            gas_limit_from_estimate(0),
            Err(TxBuildError::GasEstimateZero)
        ));
    }

    #[test]
    fn frozen_payload_shape_rejects_field_and_fixture_mutations() {
        let (_dir, key, addr) = create_test_key_file();
        let fixture = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("tests/fixtures/T028-calldata-baseline.json");
        let data = crate::compare::load_baseline(&fixture).unwrap();
        let tx = build_and_sign_baseline_tx(&key, &addr, 5, 50_000, 20_000_000, 0, &data).unwrap();
        verify_baseline_tx_shape(&tx.raw_bytes, &addr, 5, 50_000, 20_000_000, 0, &data).unwrap();
        let mut altered = data.clone();
        altered[0] ^= 1;
        assert!(
            build_and_sign_baseline_tx(&key, &addr, 5, 50_000, 20_000_000, 0, &altered).is_err()
        );
        assert!(
            verify_baseline_tx_shape(&tx.raw_bytes, &addr, 6, 50_000, 20_000_000, 0, &data)
                .is_err()
        );
        assert!(
            verify_baseline_tx_shape(&tx.raw_bytes, &addr, 5, 49_999, 20_000_000, 0, &data)
                .is_err()
        );
        assert!(
            verify_baseline_tx_shape(&tx.raw_bytes, &addr, 5, 50_000, 20_000_001, 0, &data)
                .is_err()
        );
        let mut other_address = addr;
        other_address[19] ^= 1;
        assert!(
            verify_baseline_tx_shape(
                &tx.raw_bytes,
                &other_address,
                5,
                50_000,
                20_000_000,
                0,
                &data
            )
            .is_err()
        );

        let (items, _) = decode_rlp_list(&tx.raw_bytes[1..]).unwrap();
        let parity = decode_rlp_uint(&items[9]) as u8;
        let r = pad_to_32(&items[10]);
        let s = pad_to_32(&items[11]);
        let mutated_chain = rh_signer::rlp::encode_eip1559_signed_payload(
            1, 5, 0, 20_000_000, 50_000, &addr, 0, &data, parity, &r, &s,
        );
        assert!(
            verify_baseline_tx_shape(&mutated_chain, &addr, 5, 50_000, 20_000_000, 0, &data)
                .is_err()
        );
        let mutated_value = rh_signer::rlp::encode_eip1559_signed_payload(
            FIXED_CHAIN_ID,
            5,
            0,
            20_000_000,
            50_000,
            &addr,
            1,
            &data,
            parity,
            &r,
            &s,
        );
        assert!(
            verify_baseline_tx_shape(&mutated_value, &addr, 5, 50_000, 20_000_000, 0, &data)
                .is_err()
        );
    }
}
