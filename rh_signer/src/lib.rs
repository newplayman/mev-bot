use k256::ecdsa::{SigningKey, Signature, RecoveryId};

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_k256_rfc6979_exact_match() {
        let key_bytes = hex::decode("1e99423a4ed27608a15a2616a2b0e9e52ced330ac530edcc32c8ffc6a526aedd").unwrap();
        let signing_key = SigningKey::from_slice(&key_bytes).unwrap();
        let sighash = hex::decode("204acf50c355eb5bbd91261d6cdfe9964aa386a849553d1338e0bd240b426145").unwrap();
        
        let (signature, recovery_id): (Signature, RecoveryId) = signing_key.sign_prehash_recoverable(&sighash).unwrap();
        
        // Normalize low-s if needed
        let (sig_norm, recid_norm) = if let Some(sig_low) = signature.normalize_s() {
            let flipped = RecoveryId::from_byte(recovery_id.to_byte() ^ 1).unwrap();
            (sig_low, flipped)
        } else {
            (signature, recovery_id)
        };

        let r_bytes = sig_norm.r().to_bytes();
        let s_bytes = sig_norm.s().to_bytes();
        let v = recid_norm.to_byte();

        assert_eq!(hex::encode(r_bytes), "a74ce81a017f3df14da43d94e15c734171f7405e7e100dd61ce06998419308a9");
        assert_eq!(hex::encode(s_bytes), "145f088f701072aa2f31f418e210addffd7cd00d4e2277ea94c056bf19117fb6");
        assert_eq!(v, 0);
    }
}
