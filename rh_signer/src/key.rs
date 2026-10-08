use crate::error::{KeyFileError, SignRefused};
use k256::ecdsa::{RecoveryId, Signature, SigningKey};
use std::ffi::CString;
use std::fmt;
use std::fs::File;
use std::os::unix::fs::{MetadataExt, PermissionsExt};
use std::os::unix::io::FromRawFd;
use std::path::Path;
use zeroize::Zeroizing;

pub struct RedactedKey {
    signing_key: SigningKey,
}

impl Drop for RedactedKey {
    fn drop(&mut self) {
        // SigningKey zeroizes its internal scalar on drop in k256.
    }
}

impl fmt::Debug for RedactedKey {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "<redacted>")
    }
}

impl fmt::Display for RedactedKey {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "<redacted>")
    }
}

impl RedactedKey {
    pub fn ethereum_address(&self) -> [u8; 20] {
        let verifying_key = self.signing_key.verifying_key();
        let encoded_point = verifying_key.to_encoded_point(false);
        let pub_bytes = &encoded_point.as_bytes()[1..]; // uncompressed 64 bytes (without 0x04 tag)
        let hash = crate::abi::keccak256(pub_bytes);
        let mut addr = [0u8; 20];
        addr.copy_from_slice(&hash[12..32]);
        addr
    }

    pub fn verify_expected_address(&self, expected_address: &str) -> Result<(), KeyFileError> {
        let exp_clean = expected_address
            .strip_prefix("0x")
            .or_else(|| expected_address.strip_prefix("0X"))
            .unwrap_or(expected_address);

        if exp_clean.len() != 40 || !exp_clean.chars().all(|c| c.is_ascii_hexdigit()) {
            return Err(KeyFileError("invalid expected address format".into()));
        }

        let mut exp_bytes = [0u8; 20];
        if hex::decode_to_slice(exp_clean, &mut exp_bytes).is_err() {
            return Err(KeyFileError("invalid expected address format".into()));
        }

        let derived = self.ethereum_address();
        if derived != exp_bytes {
            return Err(KeyFileError(format!(
                "signer address mismatch: derived 0x{}, expected {}",
                hex::encode(derived),
                expected_address
            )));
        }

        // If expected address is mixed-case EIP-55 format, ensure checksum matches
        let has_lower = exp_clean
            .chars()
            .any(|c| c.is_ascii_lowercase() && c.is_alphabetic());
        let has_upper = exp_clean
            .chars()
            .any(|c| c.is_ascii_uppercase() && c.is_alphabetic());
        if has_lower && has_upper {
            let checksummed = crate::abi::to_checksum_address(&derived);
            if expected_address != checksummed {
                return Err(KeyFileError(format!(
                    "signer expected address checksum mismatch: expected {}, valid checksum is {}",
                    expected_address, checksummed
                )));
            }
        }

        Ok(())
    }

    pub(crate) fn sign_prehash_eip1559(
        &self,
        sighash: &[u8; 32],
    ) -> Result<(Signature, RecoveryId), SignRefused> {
        let (sig, recid): (Signature, RecoveryId) = self
            .signing_key
            .sign_prehash_recoverable(sighash)
            .map_err(|_| SignRefused("signing failed".into()))?;

        // Low-s normalization (BIP-146 / EIP-2)
        let (sig_norm, recid_norm) = if let Some(sig_low) = sig.normalize_s() {
            let flipped = RecoveryId::from_byte(recid.to_byte() ^ 1)
                .ok_or_else(|| SignRefused("signing failed".into()))?;
            (sig_low, flipped)
        } else {
            (sig, recid)
        };

        Ok((sig_norm, recid_norm))
    }
}

#[cfg(feature = "lprobe")]
impl RedactedKey {
    /// Generates an in-memory ephemeral key from the operating system RNG.
    /// This constructor is limited to lprobe offline rehearsal and never serializes key bytes.
    pub fn generate_ephemeral_for_lprobe() -> Result<Self, KeyFileError> {
        for _ in 0..16 {
            let mut secret = Zeroizing::new([0u8; 32]);
            getrandom::getrandom(secret.as_mut())
                .map_err(|_| KeyFileError("OS random source unavailable".into()))?;
            if let Ok(signing_key) = SigningKey::from_slice(secret.as_ref()) {
                return Ok(Self { signing_key });
            }
        }
        Err(KeyFileError(
            "OS random source did not yield a valid scalar".into(),
        ))
    }

    /// Narrow accessor strictly enabled under the `lprobe` feature for the landing probe tool.
    /// Exposes a temporary borrow of the signing key for signing pure probe transfers.
    /// Real engine and submit builds compile with default features (no `lprobe`).
    pub fn with_signing_key_for_lprobe<F, R>(&self, f: F) -> R
    where
        F: FnOnce(&k256::ecdsa::SigningKey) -> R,
    {
        f(&self.signing_key)
    }
}

#[cfg(test)]
impl RedactedKey {
    pub fn from_signing_key(signing_key: SigningKey) -> Self {
        Self { signing_key }
    }

    pub fn from_bytes(bytes: &[u8; 32]) -> Result<Self, KeyFileError> {
        let signing_key = SigningKey::from_slice(bytes)
            .map_err(|_| KeyFileError("invalid private key".into()))?;
        Ok(Self { signing_key })
    }
}

pub fn check_key_file_perms_with_uid(path: &Path, expected_uid: u32) -> Vec<String> {
    let mut problems = Vec::new();
    let meta = match std::fs::symlink_metadata(path) {
        Ok(m) => m,
        Err(_) => return vec!["key file does not exist or is not accessible".to_string()],
    };

    if meta.file_type().is_symlink() {
        return vec!["key file is a symlink".to_string()];
    }

    if !meta.is_file() {
        problems.push("key file is not a regular file".to_string());
    }

    let uid = meta.uid();
    if uid != expected_uid {
        problems.push("key file is not owned by the current user".to_string());
    }

    let mode = meta.permissions().mode() & 0o777;
    if mode != 0o600 {
        problems.push(format!("key file mode is {:04o}, must be 0600", mode));
    }

    let abs_path = if path.is_absolute() {
        path.to_path_buf()
    } else {
        std::env::current_dir()
            .map(|cwd| cwd.join(path))
            .unwrap_or_else(|_| path.to_path_buf())
    };

    let parent_dir = abs_path.parent().unwrap_or_else(|| Path::new("/"));
    match std::fs::metadata(parent_dir) {
        Ok(pst) => {
            let pmode = pst.permissions().mode() & 0o777;
            if pmode != 0o700 {
                problems.push(format!(
                    "key file parent directory mode is {:04o}, must be 0700",
                    pmode
                ));
            }
        }
        Err(_) => {
            problems.push("key file parent directory is not accessible".to_string());
        }
    }

    problems
}

pub fn check_key_file_perms(path: &Path) -> Vec<String> {
    let cur_uid = unsafe { libc::getuid() };
    check_key_file_perms_with_uid(path, cur_uid)
}

const SECPK1_N: [u8; 32] = [
    0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xfe,
    0xba, 0xae, 0xdc, 0xe6, 0xaf, 0x48, 0xa0, 0x3b, 0xbf, 0xd2, 0x5e, 0x8c, 0xd0, 0x36, 0x41, 0x41,
];

pub(crate) fn load_key_file(path: impl AsRef<Path>) -> Result<RedactedKey, KeyFileError> {
    let p = path.as_ref();
    if p.as_os_str().is_empty() {
        return Err(KeyFileError("key file path cannot be empty".into()));
    }

    let problems = check_key_file_perms(p);
    if !problems.is_empty() {
        return Err(KeyFileError(format!(
            "key file rejected: {}",
            problems.join("; ")
        )));
    }

    let abs_path = if p.is_absolute() {
        p.to_path_buf()
    } else {
        std::env::current_dir()
            .map(|cwd| cwd.join(p))
            .unwrap_or_else(|_| p.to_path_buf())
    };

    let c_path = CString::new(
        abs_path
            .to_str()
            .ok_or_else(|| KeyFileError("invalid path string".into()))?,
    )
    .map_err(|_| KeyFileError("path contains null byte".into()))?;

    let fd = unsafe { libc::open(c_path.as_ptr(), libc::O_RDONLY | libc::O_NOFOLLOW) };
    if fd < 0 {
        return Err(KeyFileError("cannot read key file".into()));
    }

    let mut st: libc::stat = unsafe { std::mem::zeroed() };
    if unsafe { libc::fstat(fd, &mut st) } != 0 {
        unsafe { libc::close(fd) };
        return Err(KeyFileError("cannot read key file".into()));
    }

    let cur_uid = unsafe { libc::getuid() };
    let is_reg = (st.st_mode as u32 & libc::S_IFMT as u32) == libc::S_IFREG as u32;
    let mode = st.st_mode as u32 & 0o777;
    let uid = st.st_uid;

    if !is_reg || mode != 0o600 || uid != cur_uid {
        unsafe { libc::close(fd) };
        return Err(KeyFileError(
            "key file rejected after open (type/mode/owner changed)".into(),
        ));
    }

    let file_size = st.st_size;
    if file_size <= 0 || file_size > 4096 {
        unsafe { libc::close(fd) };
        return Err(KeyFileError("key file is not 64 hex characters".into()));
    }

    let mut file = unsafe { File::from_raw_fd(fd) };
    use std::io::Read;
    let mut buf = Zeroizing::new(vec![0u8; 4096]);
    let n = file
        .read(&mut buf)
        .map_err(|_| KeyFileError("cannot read key file".into()))?;

    let content_slice = &buf[..n];
    let trimmed = match std::str::from_utf8(content_slice) {
        Ok(s) => s.trim(),
        Err(_) => {
            return Err(KeyFileError("key file is not 64 hex characters".into()));
        }
    };

    let hex_str = if let Some(stripped) = trimmed.strip_prefix("0x") {
        stripped
    } else if let Some(stripped) = trimmed.strip_prefix("0X") {
        stripped
    } else {
        trimmed
    };

    if hex_str.len() != 64 || !hex_str.chars().all(|c| c.is_ascii_hexdigit()) {
        return Err(KeyFileError("key file is not 64 hex characters".into()));
    }

    let mut key_bytes = Zeroizing::new([0u8; 32]);
    if hex::decode_to_slice(hex_str, key_bytes.as_mut_slice()).is_err() {
        return Err(KeyFileError("key file is not 64 hex characters".into()));
    }

    if *key_bytes == [0u8; 32] || *key_bytes >= SECPK1_N {
        return Err(KeyFileError("invalid private key".into()));
    }

    let signing_key = SigningKey::from_slice(&*key_bytes)
        .map_err(|_| KeyFileError("invalid private key".into()))?;

    Ok(RedactedKey { signing_key })
}

pub fn load_key_file_with_expected_address(
    path: impl AsRef<Path>,
    expected_address: &str,
) -> Result<RedactedKey, KeyFileError> {
    let key = load_key_file(path)?;
    key.verify_expected_address(expected_address)?;
    Ok(key)
}
