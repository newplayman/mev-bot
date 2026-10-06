use crate::error::CtlError;
use crate::types::OrderSent;
use crc32fast::Hasher;
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet};
use std::fs::{File, OpenOptions};
use std::io::{Read, Seek, SeekFrom, Write};
use std::os::unix::fs::{MetadataExt, OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::sync::Mutex;

const MAGIC: [u8; 4] = *b"RHPJ";
const VERSION: u8 = 1;
const HEADER_LEN: usize = 24;
const DEFAULT_PREALLOC_CHUNK: u64 = 64 * 1024; // 64 KB chunks

#[repr(u8)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RecordType {
    Intent = 1,
    Outcome = 2,
    Aborted = 3,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct OutcomePayload {
    order_id: String,
    result: String,
    gas_spent_wei: u128,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct AbortedPayload {
    order_id: String,
    reason: String,
}

/// Thread-safe presend journal managing durable append-only write and recovery.
#[derive(Debug)]
pub struct PresendJournal {
    inner: Mutex<JournalInner>,
}

#[derive(Debug)]
struct JournalInner {
    path: PathBuf,
    file: File,
    write_pos: u64,
    current_len: u64,
    journal_seq: u64,
    prealloc_chunk: u64,
}

impl PresendJournal {
    /// Opens or creates the presend journal file with 0600 permissions.
    pub fn open(path: &Path) -> Result<Self, CtlError> {
        let current_uid = unsafe { libc::geteuid() };

        if let Some(parent) = path.parent() {
            if !parent.exists() {
                std::fs::create_dir_all(parent)?;
                let _ = std::fs::set_permissions(parent, std::fs::Permissions::from_mode(0o700));
            }
            let p_meta = std::fs::metadata(parent)?;
            let p_mode = p_meta.permissions().mode() & 0o777;
            if p_mode != 0o700 {
                return Err(CtlError::DirectoryPermission(format!(
                    "Parent directory {:?} permissions 0{:o} != 0700",
                    parent, p_mode
                )));
            }
            if p_meta.uid() != current_uid {
                return Err(CtlError::DirectoryPermission(format!(
                    "Parent directory {:?} uid {} != current uid {}",
                    parent,
                    p_meta.uid(),
                    current_uid
                )));
            }
            let p_file = File::open(parent)?;
            let _ = p_file.sync_all();
        }

        let is_new = !path.exists();
        let file = OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false)
            .mode(0o600)
            .open(path)?;

        let meta = file.metadata()?;
        let f_mode = meta.permissions().mode() & 0o777;
        if f_mode != 0o600 {
            return Err(CtlError::DirectoryPermission(format!(
                "Journal file {:?} permissions 0{:o} != 0600",
                path, f_mode
            )));
        }
        if meta.uid() != current_uid {
            return Err(CtlError::DirectoryPermission(format!(
                "Journal file {:?} uid {} != current uid {}",
                path,
                meta.uid(),
                current_uid
            )));
        }

        if is_new {
            if let Some(parent) = path.parent() {
                let p_file = File::open(parent)?;
                let _ = p_file.sync_all();
            }
        }

        let current_len = meta.len();

        let mut inner = JournalInner {
            path: path.to_path_buf(),
            file,
            write_pos: 0,
            current_len,
            journal_seq: 0,
            prealloc_chunk: DEFAULT_PREALLOC_CHUNK,
        };

        // Scan the file, establish write_pos and repair torn tails
        let _ = inner.scan_and_recover(false)?;

        Ok(Self {
            inner: Mutex::new(inner),
        })
    }

    /// Recovers uncompleted intents on startup for `hello.open_orders`.
    pub fn recover_open_orders(&self) -> Result<Vec<OrderSent>, CtlError> {
        let mut inner = self.inner.lock().unwrap();
        inner.scan_and_recover(true)
    }

    /// Appends an intent record and fdatasyncs before the permit can be committed.
    pub fn append_intent(&self, order: &OrderSent) -> Result<u64, CtlError> {
        let payload = serde_json::to_vec(order)?;
        let mut inner = self.inner.lock().unwrap();
        inner.write_record(RecordType::Intent, &payload)
    }

    /// Appends an outcome record and fdatasyncs.
    pub fn append_outcome(&self, order_id: &str, result: &str, gas_spent_wei: u128) -> Result<u64, CtlError> {
        let payload = serde_json::to_vec(&OutcomePayload {
            order_id: order_id.to_string(),
            result: result.to_string(),
            gas_spent_wei,
        })?;
        let mut inner = self.inner.lock().unwrap();
        inner.write_record(RecordType::Outcome, &payload)
    }

    /// Appends an abort record and fdatasyncs.
    pub fn append_aborted(&self, order_id: &str, reason: &str) -> Result<u64, CtlError> {
        let payload = serde_json::to_vec(&AbortedPayload {
            order_id: order_id.to_string(),
            reason: reason.to_string(),
        })?;
        let mut inner = self.inner.lock().unwrap();
        inner.write_record(RecordType::Aborted, &payload)
    }

    pub fn current_seq(&self) -> u64 {
        let inner = self.inner.lock().unwrap();
        inner.journal_seq
    }

    pub fn path(&self) -> PathBuf {
        let inner = self.inner.lock().unwrap();
        inner.path.clone()
    }
}

impl JournalInner {
    fn write_record(&mut self, record_type: RecordType, payload: &[u8]) -> Result<u64, CtlError> {
        let payload_len = payload.len() as u32;
        let mut payload_hasher = Hasher::new();
        payload_hasher.update(payload);
        let payload_crc = payload_hasher.finalize();

        let mut header_buf = [0u8; HEADER_LEN];
        header_buf[0..4].copy_from_slice(&MAGIC);
        header_buf[4] = VERSION;
        header_buf[5] = record_type as u8;
        header_buf[6..8].copy_from_slice(&0u16.to_le_bytes()); // reserved
        header_buf[8..12].copy_from_slice(&payload_len.to_le_bytes());
        header_buf[12..16].copy_from_slice(&payload_crc.to_le_bytes());

        let mut header_hasher = Hasher::new();
        header_hasher.update(&header_buf[0..16]);
        let header_crc = header_hasher.finalize();
        header_buf[16..20].copy_from_slice(&header_crc.to_le_bytes());
        header_buf[20..24].copy_from_slice(&0u32.to_le_bytes()); // padding

        let total_bytes = HEADER_LEN as u64 + payload_len as u64;

        // Ensure space is preallocated
        if self.write_pos + total_bytes > self.current_len {
            let new_len = self.write_pos + total_bytes + self.prealloc_chunk;
            self.file.set_len(new_len)?;
            self.current_len = new_len;
        }

        self.file.seek(SeekFrom::Start(self.write_pos))?;
        self.file.write_all(&header_buf)?;
        self.file.write_all(payload)?;

        // fdatasync / fsync to durable storage before returning
        self.file.sync_data()?;

        self.write_pos += total_bytes;
        self.journal_seq += 1;

        Ok(self.journal_seq)
    }

    /// Scans the journal, checks CRC checksums, detects and truncates torn tails,
    /// and returns uncompleted intents if `return_open` is true.
    fn scan_and_recover(&mut self, return_open: bool) -> Result<Vec<OrderSent>, CtlError> {
        self.file.seek(SeekFrom::Start(0))?;
        let file_len = self.file.metadata()?.len();
        self.current_len = file_len;

        let mut offset = 0u64;
        let mut intents: HashMap<String, OrderSent> = HashMap::new();
        let mut completed: HashSet<String> = HashSet::new();
        let mut seq = 0u64;

        while offset < file_len {
            let remaining = file_len - offset;
            if remaining < HEADER_LEN as u64 {
                // Not enough bytes for a full header: torn tail
                self.truncate_torn_tail(offset)?;
                break;
            }

            self.file.seek(SeekFrom::Start(offset))?;
            let mut header_buf = [0u8; HEADER_LEN];
            self.file.read_exact(&mut header_buf)?;

            // Check if this is unwritten preallocated space (all zeroes)
            if header_buf.iter().all(|&b| b == 0) {
                // Reached end of valid records in preallocated file
                break;
            }

            // Verify Magic
            if header_buf[0..4] != MAGIC {
                // If corrupted at tail, truncate torn tail
                if self.is_clean_tail(offset + HEADER_LEN as u64, file_len)? {
                    self.truncate_torn_tail(offset)?;
                    break;
                } else {
                    return Err(CtlError::JournalCorrupt(format!(
                        "Invalid magic {:?} at offset {}",
                        &header_buf[0..4],
                        offset
                    )));
                }
            }

            // Verify Header CRC
            let mut header_hasher = Hasher::new();
            header_hasher.update(&header_buf[0..16]);
            let expected_header_crc = header_hasher.finalize();
            let stored_header_crc = u32::from_le_bytes(header_buf[16..20].try_into().unwrap());

            if expected_header_crc != stored_header_crc {
                if self.is_clean_tail(offset + HEADER_LEN as u64, file_len)? {
                    self.truncate_torn_tail(offset)?;
                    break;
                } else {
                    return Err(CtlError::JournalCorrupt(format!(
                        "Header CRC mismatch at offset {}",
                        offset
                    )));
                }
            }

            let record_type_raw = header_buf[5];
            let payload_len = u32::from_le_bytes(header_buf[8..12].try_into().unwrap()) as u64;
            let stored_payload_crc = u32::from_le_bytes(header_buf[12..16].try_into().unwrap());

            if offset + HEADER_LEN as u64 + payload_len > file_len {
                // Payload was cut short (torn tail)
                self.truncate_torn_tail(offset)?;
                break;
            }

            let mut payload = vec![0u8; payload_len as usize];
            self.file.read_exact(&mut payload)?;

            // Verify Payload CRC
            let mut payload_hasher = Hasher::new();
            payload_hasher.update(&payload);
            let computed_payload_crc = payload_hasher.finalize();

            if computed_payload_crc != stored_payload_crc {
                if self.is_clean_tail(offset + HEADER_LEN as u64 + payload_len, file_len)? {
                    self.truncate_torn_tail(offset)?;
                    break;
                } else {
                    return Err(CtlError::JournalCorrupt(format!(
                        "Payload CRC mismatch at offset {}",
                        offset
                    )));
                }
            }

            // Valid record
            seq += 1;
            match record_type_raw {
                1 => {
                    // Intent
                    if let Ok(order) = serde_json::from_slice::<OrderSent>(&payload) {
                        intents.insert(order.order_id.clone(), order);
                    }
                }
                2 => {
                    // Outcome
                    if let Ok(outcome) = serde_json::from_slice::<OutcomePayload>(&payload) {
                        completed.insert(outcome.order_id);
                    }
                }
                3 => {
                    // Aborted
                    if let Ok(aborted) = serde_json::from_slice::<AbortedPayload>(&payload) {
                        completed.insert(aborted.order_id);
                    }
                }
                _ => {
                    return Err(CtlError::JournalCorrupt(format!(
                        "Unknown record type {} at offset {}",
                        record_type_raw, offset
                    )));
                }
            }

            offset += HEADER_LEN as u64 + payload_len;
        }

        self.write_pos = offset;
        self.journal_seq = seq;

        if return_open {
            let open_orders: Vec<OrderSent> = intents
                .into_iter()
                .filter(|(id, _)| !completed.contains(id))
                .map(|(_, v)| v)
                .collect();
            Ok(open_orders)
        } else {
            Ok(Vec::new())
        }
    }

    /// Truncates the file to `offset` to remove any torn tail and syncs.
    fn truncate_torn_tail(&mut self, offset: u64) -> Result<(), CtlError> {
        self.file.set_len(offset)?;
        self.file.sync_data()?;
        self.current_len = offset;
        self.write_pos = offset;
        Ok(())
    }

    /// Checks if the remaining bytes until EOF contain no valid magic (indicating it is just trailing torn data).
    fn is_clean_tail(&mut self, from: u64, file_len: u64) -> Result<bool, CtlError> {
        if from >= file_len {
            return Ok(true);
        }
        self.file.seek(SeekFrom::Start(from))?;
        let mut buf = vec![0u8; (file_len - from).min(4096) as usize];
        let n = self.file.read(&mut buf)?;
        // If buffer contains MAGIC, then there may be valid records later (mid-file corruption)
        for w in buf[..n].windows(4) {
            if w == MAGIC {
                return Ok(false);
            }
        }
        Ok(true)
    }
}
