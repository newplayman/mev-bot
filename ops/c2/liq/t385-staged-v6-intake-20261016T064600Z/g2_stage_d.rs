//! Stage-D offline contract boundary. Public construction is unarmed; network fixtures are test-only.
use crate::g2_stage_a_runtime as stage_a;
use rustls::pki_types::{CertificateDer, PrivateKeyDer, PrivatePkcs8KeyDer, ServerName};
use rustls::{ClientConfig, ClientConnection, RootCertStore, StreamOwned};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::fs::{self, File, OpenOptions};
use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::os::fd::AsRawFd;
use std::os::unix::fs::{MetadataExt, OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tiny_keccak::{Hasher, Keccak};

pub const STAGE_D_SCHEMA: &str = "g2-stage-d-token/v1";
pub const EXECUTOR: &str = "0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe";
pub const RUNTIME_SHA256: &str = "adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4";
pub const PRODUCTION_WALLET_LOCK: &str = "/home/ubuntu/ohio_research/probe-wallet.lock";
pub const PRODUCTION_BUDGET_LEDGER: &str = "/home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl";
pub const PRODUCTION_BUDGET_LEDGER_SCHEMA: &str = "rh-native-wei-ledger/v2";
pub const MAX_HTTP_HEADERS: usize = 8192;
pub const MAX_HTTP_BODY: usize = 16384;
pub const MAX_SIGNED_BYTES: usize = 131072;
pub const RECEIPT_POLL_INTERVAL: Duration = Duration::from_millis(300);
pub const RECEIPT_MAX_WAIT: Duration = Duration::from_secs(15);
pub const REQUIRED_CONFIRMATIONS: u64 = 15;

fn sha256(data: &[u8]) -> String {
    format!("{:x}", Sha256::digest(data))
}
fn valid_sha(s: &str) -> bool {
    s.len() == 64 && s.bytes().all(|b| b.is_ascii_hexdigit())
}
fn valid_tx_hash(s: &str) -> bool {
    s.len() == 66 && s.starts_with("0x") && s[2..].bytes().all(|b| b.is_ascii_hexdigit())
}
fn keccak256(data: &[u8]) -> [u8; 32] {
    let mut out = [0u8; 32];
    let mut hasher = Keccak::v256();
    hasher.update(data);
    hasher.finalize(&mut out);
    out
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct CandidateBinding {
    pub target: String,
    pub executor: String,
    pub value_wei: u128,
    pub chain_id: u64,
    pub runtime_sha256: String,
    pub source_sha256: String,
    pub max_block: u64,
    pub min_profit_wei: u128,
    pub core_candidate_sha256: String,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StageDToken {
    pub schema: String,
    pub core: stage_a::BudgetToken,
    pub binding: CandidateBinding,
    pub authorization_sha256: String,
}

#[derive(Clone, Debug)]
pub struct StageDCandidate {
    pub core: stage_a::Candidate,
    pub binding: CandidateBinding,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum GateReject {
    Schema,
    Binding,
    Runtime,
    Executor,
    Target,
    Value,
    Chain,
    Block,
    Profit,
    InvalidHash,
    Core(stage_a::Reject),
    Expired,
    Stop,
    Intent,
    SyncCount,
}

fn binding_sha(binding: &CandidateBinding) -> Result<String, GateReject> {
    serde_json::to_vec(binding)
        .map(|b| sha256(&b))
        .map_err(|_| GateReject::Binding)
}

fn validate_binding(
    token: &StageDToken,
    candidate: &StageDCandidate,
    expected_eoa: &str,
    current_block: u64,
) -> Result<stage_a::FeeCheck, GateReject> {
    if token.schema != STAGE_D_SCHEMA {
        return Err(GateReject::Schema);
    }
    if token.binding != candidate.binding {
        return Err(GateReject::Binding);
    }
    if token.binding.executor.to_ascii_lowercase() != EXECUTOR {
        return Err(GateReject::Executor);
    }
    if token.binding.target.to_ascii_lowercase() != EXECUTOR {
        return Err(GateReject::Target);
    }
    if token.binding.value_wei != 0 {
        return Err(GateReject::Value);
    }
    if token.binding.chain_id != 4663 || candidate.core.chain_id != 4663 {
        return Err(GateReject::Chain);
    }
    if token.binding.runtime_sha256 != RUNTIME_SHA256 {
        return Err(GateReject::Runtime);
    }
    if !valid_sha(&token.binding.source_sha256) || !valid_sha(&token.binding.core_candidate_sha256)
    {
        return Err(GateReject::InvalidHash);
    }
    if token.binding.max_block == 0 || current_block > token.binding.max_block {
        return Err(GateReject::Block);
    }
    if token.binding.min_profit_wei != token.core.min_profit_wei {
        return Err(GateReject::Profit);
    }
    let core_hash = candidate
        .core
        .authorized_sha256()
        .map_err(GateReject::Core)?;
    if token.binding.core_candidate_sha256 != core_hash || token.core.candidate_sha256 != core_hash
    {
        return Err(GateReject::Binding);
    }
    let calculated = binding_sha(&token.binding)?;
    if token.authorization_sha256 != calculated {
        return Err(GateReject::Binding);
    }
    token
        .core
        .authorize(&candidate.core, expected_eoa)
        .map_err(GateReject::Core)
}

pub struct PreparedGate<'a> {
    worker: &'a stage_a::StageAWorker,
    token: StageDToken,
    candidate: StageDCandidate,
    fee: stage_a::FeeCheck,
    permit: stage_a::InFlight<'a>,
}

/// This gate must be obtained before a caller reads a signer reference or signs.
pub fn authorize_before_key<'a>(
    worker: &'a stage_a::StageAWorker,
    token: &StageDToken,
    candidate: &StageDCandidate,
    expected_eoa: &str,
    current_block: u64,
) -> Result<PreparedGate<'a>, GateReject> {
    let fee = validate_binding(token, candidate, expected_eoa, current_block)?;
    let (worker_fee, permit) = worker
        .begin_candidate(&token.core, &candidate.core)
        .map_err(GateReject::Core)?;
    if worker_fee != fee {
        return Err(GateReject::Binding);
    }
    Ok(PreparedGate {
        worker,
        token: token.clone(),
        candidate: candidate.clone(),
        fee,
        permit,
    })
}

pub struct SecretBytes(Vec<u8>);
impl SecretBytes {
    fn new(bytes: Vec<u8>) -> Self {
        Self(bytes)
    }
    fn as_slice(&self) -> &[u8] {
        &self.0
    }
    fn as_mut_slice(&mut self) -> &mut [u8] {
        &mut self.0
    }
}
impl Drop for SecretBytes {
    fn drop(&mut self) {
        for byte in &mut self.0 {
            unsafe {
                std::ptr::write_volatile(byte, 0);
            }
        }
        std::sync::atomic::compiler_fence(std::sync::atomic::Ordering::SeqCst);
    }
}

/// Reads only a caller-supplied file reference and only after PreparedGate exists.
/// This function was not called against any production key path in this task.
pub fn read_key_ref_after_gate(_gate: &PreparedGate<'_>, path: &Path) -> io::Result<SecretBytes> {
    let meta = fs::symlink_metadata(path)?;
    if !meta.file_type().is_file()
        || meta.permissions().mode() & 0o777 != 0o600
        || meta.uid() != stage_a::current_uid()
        || meta.nlink() != 1
        || !(64..=67).contains(&(meta.len() as usize))
    {
        return Err(io::Error::new(
            io::ErrorKind::PermissionDenied,
            "signer reference must be a 64-67 byte owned 0600 regular file",
        ));
    }
    let mut options = OpenOptions::new();
    options.read(true);
    #[cfg(target_os = "linux")]
    options.custom_flags(0o400000);
    let mut file = options.open(path)?;
    let mut encoded = vec![0u8; meta.len() as usize];
    file.read_exact(&mut encoded)?;
    let (start, end) = match encoded.as_slice() {
        [b'0', b'x', rest @ ..] if rest.len() == 64 => (2, 66),
        [hex @ .., b'\n'] if hex.len() == 64 => (0, 64),
        [b'0', b'x', hex @ .., b'\n'] if hex.len() == 64 => (2, 66),
        [hex @ ..] if hex.len() == 64 => (0, 64),
        _ => {
            encoded.fill(0);
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "signer reference encoding",
            ));
        }
    };
    let mut decoded = Vec::with_capacity(32);
    for pair in encoded[start..end].chunks_exact(2) {
        let hi = (pair[0] as char).to_digit(16);
        let lo = (pair[1] as char).to_digit(16);
        match (hi, lo) {
            (Some(h), Some(l)) => decoded.push(((h << 4) | l) as u8),
            _ => {
                encoded.fill(0);
                decoded.fill(0);
                return Err(io::Error::new(
                    io::ErrorKind::InvalidData,
                    "signer reference hex",
                ));
            }
        }
    }
    encoded.fill(0);
    if decoded.len() != 32 {
        decoded.fill(0);
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "signer reference length",
        ));
    }
    Ok(SecretBytes::new(decoded))
}

#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct IntentRecord {
    schema: String,
    boot_id: String,
    event_id: String,
    sequence: u64,
    chain_id: u64,
    eoa: String,
    nonce: u64,
    target: String,
    executor: String,
    value_wei: u128,
    gas_limit: u64,
    max_fee_per_gas_wei: u128,
    worst_fee_wei: u128,
    min_profit_wei: u128,
    route: String,
    max_block: u64,
    runtime_sha256: String,
    source_sha256: String,
    calldata_sha256: String,
    signed_tx_sha256: String,
    tx_hash: String,
}
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct IntentEnvelope {
    record: IntentRecord,
    checksum_sha256: String,
}

#[derive(Debug, Clone)]
pub struct IntentEvidence {
    pub path: PathBuf,
    pub record_sha256: String,
    pub fdatasync_calls: u8,
    pub fdatasync_ns: u128,
    pub bytes: usize,
}

#[cfg(target_os = "linux")]
unsafe extern "C" {
    fn fdatasync(fd: i32) -> i32;
}
fn fdatasync_measured(file: &File) -> io::Result<u128> {
    let started = Instant::now();
    #[cfg(target_os = "linux")]
    {
        if unsafe { fdatasync(file.as_raw_fd()) } == 0 {
            return Ok(started.elapsed().as_nanos());
        }
        return Err(io::Error::last_os_error());
    }
    #[cfg(not(target_os = "linux"))]
    {
        let _ = file;
        Err(io::Error::new(
            io::ErrorKind::Unsupported,
            "fdatasync requires Linux",
        ))
    }
}

pub struct IntentStore {
    dir: PathBuf,
}
impl IntentStore {
    /// Directory and its durable parent entry must already exist; this constructor never creates it.
    pub fn open_existing(dir: PathBuf) -> io::Result<Self> {
        let md = fs::symlink_metadata(&dir)?;
        if !md.file_type().is_dir()
            || md.permissions().mode() & 0o777 != 0o700
            || md.uid() != stage_a::current_uid()
        {
            return Err(io::Error::new(
                io::ErrorKind::PermissionDenied,
                "intent directory must be owned 0700 real directory",
            ));
        }
        stage_a::statfs_guard(&dir)?;
        Ok(Self { dir })
    }
    fn persist(
        &self,
        token: &StageDToken,
        candidate: &StageDCandidate,
        signed_tx: &[u8],
        tx_hash: &str,
        fee: stage_a::FeeCheck,
    ) -> Result<IntentEvidence, GateReject> {
        if signed_tx.is_empty() || signed_tx.len() > MAX_SIGNED_BYTES || !valid_tx_hash(tx_hash) {
            return Err(GateReject::Intent);
        }
        let record = IntentRecord {
            schema: "g2-stage-d-intent/v1".into(),
            boot_id: token.core.boot_id.clone(),
            event_id: candidate.core.event_id.clone(),
            sequence: token.core.sequence,
            chain_id: candidate.core.chain_id,
            eoa: token.core.eoa.clone(),
            nonce: candidate.core.nonce,
            target: candidate.binding.target.clone(),
            executor: candidate.binding.executor.clone(),
            value_wei: candidate.core.value_wei,
            gas_limit: candidate.core.gas_limit,
            max_fee_per_gas_wei: candidate.core.max_fee_per_gas_wei,
            worst_fee_wei: fee.fee_wei,
            min_profit_wei: token.core.min_profit_wei,
            route: candidate.core.route.clone(),
            max_block: candidate.binding.max_block,
            runtime_sha256: candidate.binding.runtime_sha256.clone(),
            source_sha256: candidate.binding.source_sha256.clone(),
            calldata_sha256: sha256(&candidate.core.calldata),
            signed_tx_sha256: sha256(signed_tx),
            tx_hash: tx_hash.to_owned(),
        };
        let body = serde_json::to_vec(&record).map_err(|_| GateReject::Intent)?;
        if body.len() > 2048 {
            return Err(GateReject::Intent);
        }
        let checksum_sha256 = sha256(&body);
        let mut encoded = serde_json::to_vec(&IntentEnvelope {
            record,
            checksum_sha256,
        })
        .map_err(|_| GateReject::Intent)?;
        encoded.push(b'\n');
        if encoded.len() > 2048 {
            return Err(GateReject::Intent);
        }
        let event = sha256(candidate.core.event_id.as_bytes());
        let path = self.dir.join(format!(
            "intent-{}-{}-{}.json",
            token.core.sequence,
            candidate.core.nonce,
            &event[..16]
        ));
        let mut options = OpenOptions::new();
        options.write(true).create_new(true).mode(0o600);
        let mut file = options.open(&path).map_err(|_| GateReject::Intent)?;
        if file
            .metadata()
            .map_err(|_| GateReject::Intent)?
            .permissions()
            .mode()
            & 0o777
            != 0o600
        {
            return Err(GateReject::Intent);
        }
        file.write_all(&encoded).map_err(|_| GateReject::Intent)?;
        let fdatasync_ns = fdatasync_measured(&file).map_err(|_| GateReject::Intent)?;
        Ok(IntentEvidence {
            path,
            record_sha256: sha256(&encoded),
            fdatasync_calls: 1,
            fdatasync_ns,
            bytes: encoded.len(),
        })
    }
    pub fn recover_readonly(&self) -> Result<Vec<RecoveredIntent>, GateReject> {
        let mut results = Vec::new();
        for entry in fs::read_dir(&self.dir).map_err(|_| GateReject::Intent)? {
            let entry = entry.map_err(|_| GateReject::Intent)?;
            let path = entry.path();
            let md = fs::symlink_metadata(&path).map_err(|_| GateReject::Intent)?;
            if !md.file_type().is_file()
                || md.permissions().mode() & 0o777 != 0o600
                || md.uid() != stage_a::current_uid()
                || md.len() > 2048
            {
                return Err(GateReject::Intent);
            }
            let mut options = OpenOptions::new();
            options.read(true);
            #[cfg(target_os = "linux")]
            options.custom_flags(0o400000);
            let mut bytes = Vec::new();
            options
                .open(&path)
                .map_err(|_| GateReject::Intent)?
                .take(2049)
                .read_to_end(&mut bytes)
                .map_err(|_| GateReject::Intent)?;
            let envelope: IntentEnvelope =
                serde_json::from_slice(&bytes).map_err(|_| GateReject::Intent)?;
            let body = serde_json::to_vec(&envelope.record).map_err(|_| GateReject::Intent)?;
            if envelope.record.schema != "g2-stage-d-intent/v1"
                || envelope.record.chain_id != 4663
                || envelope.record.value_wei != 0
                || envelope.record.executor.to_ascii_lowercase() != EXECUTOR
                || envelope.record.runtime_sha256 != RUNTIME_SHA256
                || !valid_tx_hash(&envelope.record.tx_hash)
                || !valid_sha(&envelope.record.signed_tx_sha256)
                || sha256(&body) != envelope.checksum_sha256
            {
                return Err(GateReject::Intent);
            }
            results.push(RecoveredIntent {
                sequence: envelope.record.sequence,
                nonce: envelope.record.nonce,
                tx_hash: envelope.record.tx_hash,
                status: "UNKNOWN_REQUIRES_READONLY_RECONCILIATION".into(),
                automatic_resend: false,
            });
        }
        results.sort_by_key(|x| (x.sequence, x.nonce));
        Ok(results)
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct RecoveredIntent {
    pub sequence: u64,
    pub nonce: u64,
    pub tx_hash: String,
    pub status: String,
    pub automatic_resend: bool,
}

pub struct DurableSubmission<'a> {
    worker: &'a stage_a::StageAWorker,
    token: StageDToken,
    candidate: StageDCandidate,
    fee: stage_a::FeeCheck,
    _permit: stage_a::InFlight<'a>,
    signed_tx: SecretBytes,
    pub tx_hash: String,
    pub intent: IntentEvidence,
}

pub fn prepare_after_sign<'a>(
    gate: PreparedGate<'a>,
    store: &IntentStore,
    signed_tx: Vec<u8>,
) -> Result<DurableSubmission<'a>, GateReject> {
    let signed_tx = SecretBytes::new(signed_tx);
    let tx_hash = format!("0x{}", hex::encode(keccak256(signed_tx.as_slice())));
    let intent = store.persist(
        &gate.token,
        &gate.candidate,
        signed_tx.as_slice(),
        &tx_hash,
        gate.fee,
    )?;
    if intent.fdatasync_calls != 1 {
        return Err(GateReject::SyncCount);
    }
    gate.worker
        .check_before_submit()
        .map_err(|_| GateReject::Stop)?;
    if gate.token.core.expires_mono_ms
        <= stage_a::monotonic_ms().map_err(|_| GateReject::Expired)?
    {
        return Err(GateReject::Expired);
    }
    Ok(DurableSubmission {
        worker: gate.worker,
        token: gate.token,
        candidate: gate.candidate,
        fee: gate.fee,
        _permit: gate.permit,
        signed_tx,
        tx_hash,
        intent,
    })
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SubmitFailure {
    Unarmed,
    InvalidConfig,
    Connect,
    Tls,
    TcpNodelay,
    Stopped,
    NotDurable,
    Expired,
    Stop,
    WriteUnknown,
    ReadUnknown,
    Http4xx(u16),
    Cloudflare,
    Http5xx(u16),
    RpcError,
    WrongId,
    WrongHash,
    InvalidResponse,
    Ledger,
}

#[derive(Clone)]
struct Endpoint {
    addr: SocketAddr,
    host: String,
    sni: String,
    path: String,
    roots: Vec<Vec<u8>>,
}
pub struct RealTlsTransport {
    endpoint: Option<Endpoint>,
}
impl RealTlsTransport {
    pub fn unarmed() -> Self {
        Self { endpoint: None }
    }
    #[cfg(test)]
    fn test_loopback(addr: SocketAddr, sni: String, roots: Vec<Vec<u8>>) -> Self {
        Self {
            endpoint: Some(Endpoint {
                addr,
                host: "localhost".into(),
                sni,
                path: "/".into(),
                roots,
            }),
        }
    }
    pub fn connect(
        &self,
        lease: stage_a::ConnectionLease,
    ) -> Result<RealTlsConnection, SubmitFailure> {
        let endpoint = self.endpoint.clone().ok_or(SubmitFailure::Unarmed)?;
        if endpoint.host.contains('\r')
            || endpoint.host.contains('\n')
            || endpoint.path.contains('\r')
            || endpoint.path.contains('\n')
            || !endpoint.path.starts_with('/')
        {
            return Err(SubmitFailure::InvalidConfig);
        }
        if !endpoint.addr.ip().is_loopback() {
            return Err(SubmitFailure::Unarmed);
        }
        let mut roots = RootCertStore::empty();
        for cert in endpoint.roots.iter() {
            roots
                .add(CertificateDer::from(cert.clone()))
                .map_err(|_| SubmitFailure::InvalidConfig)?;
        }
        let config = ClientConfig::builder()
            .with_root_certificates(roots)
            .with_no_client_auth();
        let name =
            ServerName::try_from(endpoint.sni.clone()).map_err(|_| SubmitFailure::InvalidConfig)?;
        let mut tcp = TcpStream::connect_timeout(&endpoint.addr, Duration::from_secs(2))
            .map_err(|_| SubmitFailure::Connect)?;
        tcp.set_nodelay(true)
            .map_err(|_| SubmitFailure::TcpNodelay)?;
        if !tcp.nodelay().map_err(|_| SubmitFailure::TcpNodelay)?
            || !tcp
                .peer_addr()
                .map_err(|_| SubmitFailure::Connect)?
                .ip()
                .is_loopback()
        {
            return Err(SubmitFailure::TcpNodelay);
        }
        let mut tls =
            ClientConnection::new(Arc::new(config), name).map_err(|_| SubmitFailure::Tls)?;
        while tls.is_handshaking() {
            tls.complete_io(&mut tcp).map_err(|_| SubmitFailure::Tls)?;
        }
        lease
            .record_success(stage_a::monotonic_ms().map_err(|_| SubmitFailure::Ledger)?)
            .map_err(|_| SubmitFailure::Ledger)?;
        Ok(RealTlsConnection {
            stream: StreamOwned::new(tls, tcp),
            endpoint,
            lease,
            stopped: false,
            next_id: 1,
        })
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct SubmitEvidence {
    pub request_id: u64,
    pub response_id: u64,
    pub request_method: String,
    pub param_sha256: String,
    pub param_bytes: usize,
    pub tx_hash: String,
    pub rpc_result_hash: String,
    pub request_sha256: String,
    pub request_bytes: usize,
    pub response_sha256: String,
    pub response_bytes: usize,
    pub http_status: u16,
    pub application_write_all_calls: u8,
    pub tcp_nodelay: bool,
    pub submit_to_ack_ns: u128,
}

pub struct RealTlsConnection {
    stream: StreamOwned<ClientConnection, TcpStream>,
    endpoint: Endpoint,
    lease: stage_a::ConnectionLease,
    stopped: bool,
    next_id: u64,
}
impl RealTlsConnection {
    /// Consumes the only durable submission; there is no retry, redirect, proxy, or reconnect path.
    pub fn submit_once(
        &mut self,
        submission: DurableSubmission<'_>,
    ) -> Result<SubmitEvidence, SubmitFailure> {
        if self.stopped {
            return Err(SubmitFailure::Stopped);
        }
        if submission.intent.fdatasync_calls != 1
            || submission.intent.bytes > 2048
            || submission.tx_hash.is_empty()
        {
            self.stopped = true;
            return Err(SubmitFailure::NotDurable);
        }
        submission
            .worker
            .check_before_submit()
            .map_err(|_| SubmitFailure::Stop)?;
        if submission.token.core.expires_mono_ms
            <= stage_a::monotonic_ms().map_err(|_| SubmitFailure::Expired)?
        {
            self.stopped = true;
            return Err(SubmitFailure::Expired);
        }
        let id = self.next_id;
        self.next_id = self.next_id.checked_add(1).ok_or(SubmitFailure::Stopped)?;
        let mut request = Vec::with_capacity(512 + submission.signed_tx.as_slice().len() * 2);
        let mut body = Vec::with_capacity(160 + submission.signed_tx.as_slice().len() * 2);
        body.extend_from_slice(
            b"{\"jsonrpc\":\"2.0\",\"method\":\"eth_sendRawTransaction\",\"params\":[\"0x",
        );
        const HEX: &[u8; 16] = b"0123456789abcdef";
        for byte in submission.signed_tx.as_slice() {
            body.push(HEX[(byte >> 4) as usize]);
            body.push(HEX[(byte & 15) as usize]);
        }
        body.extend_from_slice(b"\"],\"id\":");
        body.extend_from_slice(id.to_string().as_bytes());
        body.push(b'}');
        request.extend_from_slice(format!("POST {} HTTP/1.1\r\nHost: {}\r\nUser-Agent: rh-g2-stage-d/1\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: keep-alive\r\n\r\n", self.endpoint.path, self.endpoint.host, body.len()).as_bytes());
        request.extend_from_slice(&body);
        body.fill(0);
        let request = SecretBytes::new(request);
        let req_sha = sha256(request.as_slice());
        let req_len = request.as_slice().len();
        let started = Instant::now();
        if self.stream.write_all(request.as_slice()).is_err() {
            self.stopped = true;
            let _ = self.record_failure(None, false);
            return Err(SubmitFailure::WriteUnknown);
        }
        let response = match read_http_response(&mut self.stream) {
            Ok(x) => x,
            Err(_) => {
                self.stopped = true;
                let _ = self.record_failure(None, false);
                return Err(SubmitFailure::ReadUnknown);
            }
        };
        let response_sha = sha256(response.body.as_slice());
        let response_len = response.body.as_slice().len();
        let challenge = response.headers.iter().any(|(k, v)| {
            k == "cf-ray" || (k == "server" && v.to_ascii_lowercase().contains("cloudflare"))
        }) || response
            .body
            .as_slice()
            .windows(17)
            .any(|w| w.eq_ignore_ascii_case(b"Attention Required"));
        if challenge {
            self.stopped = true;
            let _ = self.record_failure(Some(response.status), true);
            return Err(SubmitFailure::Cloudflare);
        }
        if (400..500).contains(&response.status) {
            self.stopped = true;
            let _ = self.record_failure(Some(response.status), false);
            return Err(SubmitFailure::Http4xx(response.status));
        }
        if response.status >= 500 {
            self.stopped = true;
            let _ = self.record_failure(Some(response.status), false);
            return Err(SubmitFailure::Http5xx(response.status));
        }
        if response.status != 200 {
            self.stopped = true;
            let _ = self.record_failure(Some(response.status), false);
            return Err(SubmitFailure::InvalidResponse);
        }
        let value: serde_json::Value =
            serde_json::from_slice(response.body.as_slice()).map_err(|_| {
                self.stopped = true;
                let _ = self.record_failure(None, false);
                SubmitFailure::InvalidResponse
            })?;
        if value.get("id").and_then(serde_json::Value::as_u64) != Some(id) {
            self.stopped = true;
            let _ = self.record_failure(None, false);
            return Err(SubmitFailure::WrongId);
        }
        if value.get("error").is_some() {
            self.stopped = true;
            let _ = self.record_failure(None, false);
            return Err(SubmitFailure::RpcError);
        }
        let rpc_result_hash = value
            .get("result")
            .and_then(serde_json::Value::as_str)
            .filter(|x| *x == submission.tx_hash)
            .map(str::to_owned);
        let Some(rpc_result_hash) = rpc_result_hash else {
            self.stopped = true;
            let _ = self.record_failure(None, false);
            return Err(SubmitFailure::WrongHash);
        };
        Ok(SubmitEvidence {
            request_id: id,
            response_id: id,
            request_method: "eth_sendRawTransaction".into(),
            param_sha256: sha256(submission.signed_tx.as_slice()),
            param_bytes: submission.signed_tx.as_slice().len(),
            tx_hash: submission.tx_hash.clone(),
            rpc_result_hash,
            request_sha256: req_sha,
            request_bytes: req_len,
            response_sha256: response_sha,
            response_bytes: response_len,
            http_status: response.status,
            application_write_all_calls: 1,
            tcp_nodelay: self.stream.sock.nodelay().unwrap_or(false),
            submit_to_ack_ns: started.elapsed().as_nanos(),
        })
    }
    fn record_failure(&self, status: Option<u16>, challenge: bool) -> Result<(), SubmitFailure> {
        let now = stage_a::monotonic_ms().map_err(|_| SubmitFailure::Ledger)?;
        let permanent_expected = challenge || status.is_some_and(|s| (400..500).contains(&s));
        let permanent = self
            .lease
            .record_failure(now, status, challenge)
            .map_err(|_| SubmitFailure::Ledger)?;
        if permanent_expected && !permanent {
            return Err(SubmitFailure::Ledger);
        }
        Ok(())
    }
}

struct HttpResponse {
    status: u16,
    headers: Vec<(String, String)>,
    body: SecretBytes,
}
fn read_http_response<R: Read>(reader: &mut R) -> io::Result<HttpResponse> {
    let mut buffered = BufReader::new(reader);
    let mut line = String::new();
    let mut total = 0usize;
    buffered.read_line(&mut line)?;
    total += line.len();
    let mut status_parts = line.split_whitespace();
    if status_parts.next() != Some("HTTP/1.1") {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "http version"));
    }
    let status = status_parts
        .next()
        .and_then(|x| x.parse::<u16>().ok())
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "http status"))?;
    let mut headers = Vec::new();
    let mut content_length = None;
    loop {
        line.clear();
        let n = buffered.read_line(&mut line)?;
        total = total.saturating_add(n);
        if total > MAX_HTTP_HEADERS {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "headers too large",
            ));
        }
        if n == 0 {
            return Err(io::Error::new(io::ErrorKind::UnexpectedEof, "headers eof"));
        }
        if line == "\r\n" {
            break;
        }
        let (key, value) = line
            .trim_end()
            .split_once(':')
            .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "header syntax"))?;
        let key = key.trim().to_ascii_lowercase();
        let value = value.trim().to_owned();
        if key == "transfer-encoding" {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "chunked response refused",
            ));
        }
        if key == "content-length" {
            content_length = value.parse::<usize>().ok();
        }
        headers.push((key, value));
    }
    let len = content_length
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "content length required"))?;
    if len > MAX_HTTP_BODY {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "body too large"));
    }
    let mut body = SecretBytes::new(vec![0u8; len]);
    buffered.read_exact(body.as_mut_slice())?;
    Ok(HttpResponse {
        status,
        headers,
        body,
    })
}

#[derive(Debug, Clone)]
pub struct ReceiptProof {
    pub tx_hash: String,
    pub from: String,
    pub to: String,
    pub nonce: u64,
    pub status: u8,
    pub block_number: u64,
    pub block_hash: String,
    pub gas_used: u128,
    pub effective_gas_price: u128,
    pub gas_used_for_l1: Option<u128>,
}
pub trait ReceiptReader {
    fn receipt(&mut self, tx_hash: &str) -> Result<Option<ReceiptProof>, ()>;
    fn canonical_hash(&mut self, block: u64) -> Result<Option<String>, ()>;
    fn head_number(&mut self) -> Result<u64, ()>;
}
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ReceiptOutcome {
    NullUntilDeadline,
    Unknown,
    Reorg,
    Invalid,
    IncludedPendingFinality {
        block: u64,
        fee_wei: u128,
        gas_used_for_l1: Option<u128>,
    },
    ConfirmedNeedsSettlement {
        block: u64,
        fee_wei: u128,
        gas_used_for_l1: Option<u128>,
    },
}

pub fn first_receipt<R: ReceiptReader>(
    source: &mut R,
    tx_hash: &str,
    from: &str,
    to: &str,
    nonce: u64,
    max_polls: usize,
) -> ReceiptOutcome {
    let started = Instant::now();
    let mut saw_null = false;
    for attempt in 0..max_polls {
        if started.elapsed() >= RECEIPT_MAX_WAIT {
            break;
        }
        let receipt = match source.receipt(tx_hash) {
            Ok(x) => x,
            Err(_) => return ReceiptOutcome::Unknown,
        };
        match receipt {
            None => {
                saw_null = true;
            }
            Some(r) => {
                if !r.tx_hash.eq_ignore_ascii_case(tx_hash)
                    || !r.from.eq_ignore_ascii_case(from)
                    || !r.to.eq_ignore_ascii_case(to)
                    || r.nonce != nonce
                    || r.status > 1
                    || r.block_hash.is_empty()
                    || r.gas_used_for_l1.is_some_and(|x| x > r.gas_used)
                {
                    return ReceiptOutcome::Invalid;
                }
                let fee = match r.gas_used.checked_mul(r.effective_gas_price) {
                    Some(x) => x,
                    None => return ReceiptOutcome::Invalid,
                };
                let canonical = match source.canonical_hash(r.block_number) {
                    Ok(Some(x)) => x,
                    _ => return ReceiptOutcome::Unknown,
                };
                if !canonical.eq_ignore_ascii_case(&r.block_hash) {
                    return ReceiptOutcome::Reorg;
                }
                let head = match source.head_number() {
                    Ok(x) => x,
                    Err(_) => return ReceiptOutcome::Unknown,
                };
                let confirmations = head.saturating_sub(r.block_number).saturating_add(1);
                if confirmations < REQUIRED_CONFIRMATIONS {
                    return ReceiptOutcome::IncludedPendingFinality {
                        block: r.block_number,
                        fee_wei: fee,
                        gas_used_for_l1: r.gas_used_for_l1,
                    };
                }
                return ReceiptOutcome::ConfirmedNeedsSettlement {
                    block: r.block_number,
                    fee_wei: fee,
                    gas_used_for_l1: r.gas_used_for_l1,
                };
            }
        }
        if attempt + 1 < max_polls && RECEIPT_POLL_INTERVAL != Duration::ZERO {
            std::thread::sleep(RECEIPT_POLL_INTERVAL);
        }
    }
    if saw_null {
        ReceiptOutcome::NullUntilDeadline
    } else {
        ReceiptOutcome::Unknown
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ProductionPathReject {
    WalletLockMismatch,
    BudgetLedgerMismatch,
    MissingReviewedHostSubmitLedger,
    TestPathForbidden,
}
pub fn validate_production_paths(
    wallet_lock: &Path,
    budget_ledger: Option<&Path>,
    host_ledger: Option<&Path>,
    host_active_lock: Option<&Path>,
) -> Result<(), ProductionPathReject> {
    if wallet_lock != Path::new(PRODUCTION_WALLET_LOCK) {
        return Err(ProductionPathReject::WalletLockMismatch);
    }
    if wallet_lock.to_string_lossy().contains("testfixtures")
        || wallet_lock.to_string_lossy().contains("/tmp/")
    {
        return Err(ProductionPathReject::TestPathForbidden);
    }
    if budget_ledger != Some(Path::new(PRODUCTION_BUDGET_LEDGER)) {
        return Err(ProductionPathReject::BudgetLedgerMismatch);
    }
    if host_ledger.is_none() || host_active_lock.is_none() {
        return Err(ProductionPathReject::MissingReviewedHostSubmitLedger);
    }
    Err(ProductionPathReject::MissingReviewedHostSubmitLedger)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::g2_stage_a_runtime as stage_a;

    struct FakeReceipt {
        rows: Vec<Option<ReceiptProof>>,
        canonical: String,
        head: u64,
    }
    impl ReceiptReader for FakeReceipt {
        fn receipt(&mut self, _: &str) -> Result<Option<ReceiptProof>, ()> {
            if self.rows.is_empty() {
                Ok(None)
            } else {
                Ok(self.rows.remove(0))
            }
        }
        fn canonical_hash(&mut self, _: u64) -> Result<Option<String>, ()> {
            Ok(Some(self.canonical.clone()))
        }
        fn head_number(&mut self) -> Result<u64, ()> {
            Ok(self.head)
        }
    }
    fn receipt() -> ReceiptProof {
        ReceiptProof {
            tx_hash: "0x01".into(),
            from: "0x11".into(),
            to: EXECUTOR.into(),
            nonce: 7,
            status: 1,
            block_number: 100,
            block_hash: "0xaa".into(),
            gas_used: 100,
            effective_gas_price: 3,
            gas_used_for_l1: Some(20),
        }
    }

    #[test]
    fn production_constructor_rejects_missing_shared_submit_ledger_rule() {
        assert_eq!(
            validate_production_paths(
                Path::new(PRODUCTION_WALLET_LOCK),
                Some(Path::new(PRODUCTION_BUDGET_LEDGER)),
                None,
                None,
            ),
            Err(ProductionPathReject::MissingReviewedHostSubmitLedger)
        );
        assert_eq!(
            validate_production_paths(Path::new("/tmp/testfixtures/wallet.lock"), None, None, None,),
            Err(ProductionPathReject::WalletLockMismatch)
        );
        assert_eq!(RealTlsTransport::unarmed().connect_for_test_probe(), None);
    }

    #[test]
    fn receipt_null_then_canonical_gas_audit_and_reorg() {
        let mut src = FakeReceipt {
            rows: vec![None, Some(receipt())],
            canonical: "0xaa".into(),
            head: 120,
        };
        let out = first_receipt(&mut src, "0x01", "0x11", EXECUTOR, 7, 3);
        assert_eq!(
            out,
            ReceiptOutcome::ConfirmedNeedsSettlement {
                block: 100,
                fee_wei: 300,
                gas_used_for_l1: Some(20)
            }
        );
        let mut src = FakeReceipt {
            rows: vec![Some(receipt())],
            canonical: "0xbb".into(),
            head: 120,
        };
        assert_eq!(
            first_receipt(&mut src, "0x01", "0x11", EXECUTOR, 7, 1),
            ReceiptOutcome::Reorg
        );
        let mut src = FakeReceipt {
            rows: vec![None, None],
            canonical: "0xaa".into(),
            head: 100,
        };
        assert_eq!(
            first_receipt(&mut src, "0x01", "0x11", EXECUTOR, 7, 2),
            ReceiptOutcome::NullUntilDeadline
        );
    }

    #[test]
    fn receipt_identity_and_fee_overflow_fail_closed() {
        let mut bad = receipt();
        bad.nonce = 8;
        let mut src = FakeReceipt {
            rows: vec![Some(bad)],
            canonical: "0xaa".into(),
            head: 120,
        };
        assert_eq!(
            first_receipt(&mut src, "0x01", "0x11", EXECUTOR, 7, 1),
            ReceiptOutcome::Invalid
        );
        let mut overflow = receipt();
        overflow.gas_used = u128::MAX;
        overflow.effective_gas_price = 2;
        let mut src = FakeReceipt {
            rows: vec![Some(overflow)],
            canonical: "0xaa".into(),
            head: 120,
        };
        assert_eq!(
            first_receipt(&mut src, "0x01", "0x11", EXECUTOR, 7, 1),
            ReceiptOutcome::Invalid
        );
    }

    fn read_http_request(
        stream: &mut StreamOwned<rustls::ServerConnection, TcpStream>,
    ) -> io::Result<SecretBytes> {
        let mut reader = BufReader::new(stream);
        let mut line = String::new();
        let mut length = None;
        loop {
            line.clear();
            let n = reader.read_line(&mut line)?;
            if n == 0 {
                return Err(io::Error::new(io::ErrorKind::UnexpectedEof, "request eof"));
            }
            if line == "\r\n" {
                break;
            }
            if let Some((key, value)) = line.trim_end().split_once(':') {
                if key.eq_ignore_ascii_case("content-length") {
                    length = value.trim().parse::<usize>().ok();
                }
            }
        }
        let len = length
            .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "request content length"))?;
        if len > MAX_HTTP_BODY {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "request too large",
            ));
        }
        let mut body = vec![0u8; len];
        reader.read_exact(&mut body)?;
        Ok(SecretBytes::new(body))
    }

    fn find_bytes(haystack: &[u8], needle: &[u8]) -> Option<usize> {
        haystack
            .windows(needle.len())
            .position(|window| window == needle)
    }

    fn parse_test_request(body: &SecretBytes) -> io::Result<(u64, SecretBytes)> {
        let id_marker = b"\"id\":";
        let id_start = find_bytes(body.as_slice(), id_marker)
            .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "request id"))?
            + id_marker.len();
        let id_end = body.as_slice()[id_start..]
            .iter()
            .position(|b| !b.is_ascii_digit())
            .map(|n| id_start + n)
            .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "request id end"))?;
        let id = std::str::from_utf8(&body.as_slice()[id_start..id_end])
            .map_err(io::Error::other)?
            .parse::<u64>()
            .map_err(io::Error::other)?;
        let param_marker = b"\"params\":[\"0x";
        let start = find_bytes(body.as_slice(), param_marker)
            .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "request params"))?
            + param_marker.len();
        let end = body.as_slice()[start..]
            .windows(2)
            .position(|w| w == b"\"]")
            .map(|n| start + n)
            .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "request params end"))?;
        let encoded = &body.as_slice()[start..end];
        if encoded.len() % 2 != 0 {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "request raw length",
            ));
        }
        let mut raw = Vec::with_capacity(encoded.len() / 2);
        for pair in encoded.chunks_exact(2) {
            let hi = (pair[0] as char)
                .to_digit(16)
                .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "request raw hex"))?;
            let lo = (pair[1] as char)
                .to_digit(16)
                .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "request raw hex"))?;
            raw.push(((hi << 4) | lo) as u8);
        }
        Ok((id, SecretBytes::new(raw)))
    }

    fn percentile(values: &mut [u128], percentile: usize) -> u128 {
        values.sort_unstable();
        let index = ((values.len().saturating_sub(1)) * percentile) / 100;
        values[index]
    }

    fn write_private(path: &Path, bytes: &[u8]) -> io::Result<()> {
        let mut o = OpenOptions::new();
        o.write(true).create_new(true).mode(0o600);
        let mut f = o.open(path)?;
        f.write_all(bytes)
    }

    fn create_signing_key_file(path: &Path) -> io::Result<()> {
        let mut raw = [0u8; 32];
        File::open("/dev/urandom")?.read_exact(&mut raw)?;
        let mut encoded = [0u8; 64];
        const HEX: &[u8; 16] = b"0123456789abcdef";
        for (index, byte) in raw.iter().enumerate() {
            encoded[index * 2] = HEX[(byte >> 4) as usize];
            encoded[index * 2 + 1] = HEX[(byte & 15) as usize];
        }
        let result = write_private(path, &encoded);
        raw.fill(0);
        encoded.fill(0);
        result
    }

    fn make_candidate(i: u64) -> (stage_a::Candidate, StageDCandidate, StageDToken) {
        let core = stage_a::Candidate {
            event_id: format!("stage-d-event-{i}"),
            route: stage_a::ROUTE_V2_V3.into(),
            chain_id: 4663,
            nonce: i,
            value_wei: 0,
            gas_limit: 100_000,
            max_fee_per_gas_wei: 10,
            base_fee_wei: 2,
            priority_fee_per_gas_wei: 1,
            gross_profit_wei: 1_000_000,
            calldata: vec![0x12, 0x34, (i & 0xff) as u8],
        };
        let core_hash = core.authorized_sha256().unwrap();
        let binding = CandidateBinding {
            target: EXECUTOR.into(),
            executor: EXECUTOR.into(),
            value_wei: 0,
            chain_id: 4663,
            runtime_sha256: RUNTIME_SHA256.into(),
            source_sha256: "cd".repeat(32),
            max_block: 10_000,
            min_profit_wei: 1,
            core_candidate_sha256: core_hash,
        };
        let budget = stage_a::BudgetToken {
            schema: stage_a::TOKEN_SCHEMA.into(),
            boot_id: "offline-test-boot".into(),
            sequence: i + 1,
            expires_mono_ms: stage_a::monotonic_ms().unwrap() + 3_600_000,
            eoa: "0x1111111111111111111111111111111111111111".into(),
            candidate_sha256: core.authorized_sha256().unwrap(),
            chain_id: 4663,
            nonce: i,
            max_value_wei: 0,
            gas_limit: 100_000,
            max_fee_per_gas_wei: 10,
            base_fee_wei: 2,
            max_priority_fee_per_gas_wei: 1,
            min_profit_wei: 1,
            daily_available_wei: 1_000_000_000_000_000,
            cumulative_available_wei: 2_000_000_000_000_000,
            balance_wei: 1_000_000_000_000_000_000,
            minimum_balance_wei: 400_000_000_000_000,
        };
        let token = StageDToken {
            schema: STAGE_D_SCHEMA.into(),
            authorization_sha256: binding_sha(&binding).unwrap(),
            binding: binding.clone(),
            core: budget,
        };
        (core.clone(), StageDCandidate { core, binding }, token)
    }

    #[test]
    fn release_resident_tls_intent_and_ack_contract_1000_events() {
        use k256::ecdsa::signature::Signer;
        use std::os::unix::fs::PermissionsExt;
        use std::thread;
        let run = PathBuf::from(
            std::env::var_os("G2_STAGE_D_RUN_DIR").expect("private task run directory"),
        );
        let cert_der_path = run.join("localhost.der");
        let root_der_path = run.join("test-root-ca.der");
        let key_der_path = run.join("localhost-key.der");
        let cert = fs::read(&cert_der_path).unwrap();
        let root_cert = fs::read(&root_der_path).unwrap();
        let key_der = fs::read(&key_der_path).unwrap();
        let key_meta = fs::symlink_metadata(&key_der_path).unwrap();
        assert_eq!(key_meta.permissions().mode() & 0o777, 0o600);
        let server_config = rustls::ServerConfig::builder()
            .with_no_client_auth()
            .with_single_cert(
                vec![CertificateDer::from(cert.clone())],
                PrivateKeyDer::Pkcs8(PrivatePkcs8KeyDer::from(key_der)),
            )
            .unwrap();
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let addr = listener.local_addr().unwrap();
        let server = thread::spawn(move || {
            let (tcp, peer) = listener.accept().unwrap();
            assert!(peer.ip().is_loopback());
            let connection = rustls::ServerConnection::new(Arc::new(server_config)).unwrap();
            let mut stream = StreamOwned::new(connection, tcp);
            let mut first_three = Vec::new();
            for index in 0..1000 {
                let body = read_http_request(&mut stream).unwrap();
                let (id, raw) = parse_test_request(&body).unwrap();
                let hash = format!("0x{}", hex::encode(keccak256(raw.as_slice())));
                let reply = format!("{{\"jsonrpc\":\"2.0\",\"id\":{id},\"result\":\"{hash}\"}}");
                let wire = format!("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: keep-alive\r\n\r\n{}", reply.len(), reply);
                stream.write_all(wire.as_bytes()).unwrap();
                if index < 3 {
                    first_three.push((id, raw.as_slice().len(), sha256(raw.as_slice()), reply));
                }
            }
            first_three
        });

        let worker_root = run.join("worker");
        fs::create_dir(&worker_root).unwrap();
        fs::set_permissions(&worker_root, fs::Permissions::from_mode(0o700)).unwrap();
        let intents = worker_root.join("intents");
        fs::create_dir(&intents).unwrap();
        fs::set_permissions(&intents, fs::Permissions::from_mode(0o700)).unwrap();
        let wallet_dir = worker_root.join("wallet");
        fs::create_dir(&wallet_dir).unwrap();
        fs::set_permissions(&wallet_dir, fs::Permissions::from_mode(0o700)).unwrap();
        let stops = [
            worker_root.join("STOP1"),
            worker_root.join("STOP2"),
            worker_root.join("STOP3"),
        ];
        let eoa = "0x1111111111111111111111111111111111111111".to_owned();
        let worker = stage_a::StageAWorker::new(
            stage_a::current_uid(),
            "offline-test-boot".into(),
            1,
            0,
            stops,
            intents.clone(),
            wallet_dir.join("probe-wallet.lock"),
            eoa.clone(),
        )
        .unwrap();
        let store = IntentStore::open_existing(intents.clone()).unwrap();
        let key_path = run.join("synthetic-signing-key-0600.hex");
        create_signing_key_file(&key_path).unwrap();
        assert_eq!(fs::metadata(&key_path).unwrap().len(), 64);
        assert_eq!(
            fs::metadata(&key_path).unwrap().permissions().mode() & 0o777,
            0o600
        );
        let ledger_dir = worker_root.join("host-ledger");
        fs::create_dir(&ledger_dir).unwrap();
        fs::set_permissions(&ledger_dir, fs::Permissions::from_mode(0o700)).unwrap();
        let ledger = stage_a::SharedHostLedger::new(
            ledger_dir.join("host-connect.jsonl"),
            ledger_dir.join("host-active.lock"),
            "localhost-stage-d-test".into(),
        );
        let lease = ledger.acquire(stage_a::monotonic_ms().unwrap()).unwrap();
        let transport = RealTlsTransport::test_loopback(addr, "localhost".into(), vec![root_cert]);
        let tls_started = Instant::now();
        let mut session = transport.connect(lease).unwrap();
        let tls_handshake_ns = tls_started.elapsed().as_nanos();
        let evidence_path = run.join("req_resp_evidence.jsonl");
        let latency_path = run.join("latency.tsv");
        let mut evidence = OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(&evidence_path)
            .unwrap();
        let mut latency = OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(&latency_path)
            .unwrap();
        writeln!(latency, "event\tauthorize_ns\tkey_read_ns\tsign_ns\tintent_write_fdatasync_ns\tfdatasync_ns\tcandidate_to_submit_begin_ns\tsubmit_to_ack_ns\tfdatasync_calls").unwrap();
        let mut candidate_submit = Vec::with_capacity(1000);
        let mut ack = Vec::with_capacity(1000);
        let mut sync = Vec::with_capacity(1000);
        let mut keyread = Vec::with_capacity(1000);
        let mut sample_rows = Vec::with_capacity(3);
        for i in 0..1000u64 {
            let event_start = Instant::now();
            let (_, candidate, token) = make_candidate(i);
            let authorize_start = Instant::now();
            let gate = authorize_before_key(&worker, &token, &candidate, &eoa, 100).unwrap();
            let authorize_ns = authorize_start.elapsed().as_nanos();
            let key_start = Instant::now();
            let signing_key_bytes = read_key_ref_after_gate(&gate, &key_path).unwrap();
            let key_read_ns = key_start.elapsed().as_nanos();
            let sign_start = Instant::now();
            let signing_key =
                k256::ecdsa::SigningKey::from_slice(signing_key_bytes.as_slice()).unwrap();
            let message = candidate.binding.core_candidate_sha256.as_bytes();
            let signature: k256::ecdsa::Signature = signing_key.sign(message);
            let mut signed_payload = signature.to_bytes().to_vec();
            drop(signing_key);
            drop(signing_key_bytes);
            let sign_ns = sign_start.elapsed().as_nanos();
            let intent_start = Instant::now();
            let durable =
                prepare_after_sign(gate, &store, std::mem::take(&mut signed_payload)).unwrap();
            let intent_write_fdatasync_ns = intent_start.elapsed().as_nanos();
            let fdatasync_ns = durable.intent.fdatasync_ns;
            let fdatasync_calls = durable.intent.fdatasync_calls;
            let intent_sha256 = durable.intent.record_sha256.clone();
            let submit_begin = event_start.elapsed().as_nanos();
            let submitted = session.submit_once(durable).unwrap();
            candidate_submit.push(submit_begin);
            ack.push(submitted.submit_to_ack_ns);
            sync.push(fdatasync_ns);
            keyread.push(key_read_ns);
            if i < 3 {
                let sanitized_request = format!("{{\"jsonrpc\":\"2.0\",\"method\":\"eth_sendRawTransaction\",\"params\":[\"<redacted sha256={} bytes={}>\"],\"id\":{}}}", submitted.param_sha256, submitted.param_bytes, submitted.request_id);
                sample_rows.push(serde_json::json!({ "id": submitted.request_id, "request": sanitized_request, "request_wire_sha256": &submitted.request_sha256, "request_wire_bytes": submitted.request_bytes, "param_sha256": &submitted.param_sha256, "param_bytes": submitted.param_bytes, "response_id": submitted.response_id, "response_sha256": &submitted.response_sha256, "response_bytes": submitted.response_bytes, "result_hash": &submitted.rpc_result_hash, "intent_sha256": intent_sha256, "fdatasync_calls": fdatasync_calls }));
            }
            writeln!(
                latency,
                "{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}",
                i,
                authorize_ns,
                key_read_ns,
                sign_ns,
                intent_write_fdatasync_ns,
                fdatasync_ns,
                submit_begin,
                submitted.submit_to_ack_ns,
                fdatasync_calls
            )
            .unwrap();
            assert_eq!(submitted.application_write_all_calls, 1);
            assert!(submitted.tcp_nodelay);
            assert_eq!(submitted.http_status, 200);
            assert_eq!(submitted.tx_hash, submitted.rpc_result_hash);
            assert_eq!(fdatasync_calls, 1);
        }
        let mut server_samples = server.join().unwrap();
        for (sample, server_sample) in sample_rows.iter().zip(server_samples.iter()) {
            assert_eq!(sample["id"], server_sample.0);
            let record = serde_json::json!({ "id": sample["id"], "request": sample["request"], "request_wire_sha256": sample["request_wire_sha256"], "request_wire_bytes": sample["request_wire_bytes"], "param_sha256": sample["param_sha256"], "param_bytes": sample["param_bytes"], "response_id": sample["response_id"], "response": server_sample.3, "response_sha256": sample["response_sha256"], "response_bytes": sample["response_bytes"], "result_hash": sample["result_hash"], "intent_sha256": sample["intent_sha256"], "fdatasync_calls": sample["fdatasync_calls"] });
            writeln!(evidence, "{}", record).unwrap();
        }
        let n = candidate_submit.len();
        let status = if n < 1000 { "DEGENERATE" } else { "SAMPLED" };
        let p50_candidate = percentile(&mut candidate_submit.clone(), 50);
        let p99_candidate = percentile(&mut candidate_submit, 99);
        let p50_ack = percentile(&mut ack.clone(), 50);
        let p99_ack = percentile(&mut ack, 99);
        let p50_sync = percentile(&mut sync.clone(), 50);
        let p99_sync = percentile(&mut sync, 99);
        let p50_key = percentile(&mut keyread.clone(), 50);
        let p99_key = percentile(&mut keyread, 99);
        for (index, sample) in server_samples.drain(..).enumerate() {
            let path = run.join(format!("server-sample-{index}.json"));
            let record = serde_json::json!({"id": sample.0, "param_bytes": sample.1, "param_sha256": sample.2, "response": sample.3});
            write_private(&path, serde_json::to_string(&record).unwrap().as_bytes()).unwrap();
        }
        println!(
            "STAGE_D_METRICS {}",
            serde_json::json!({"n":n,"sample_status":status,"candidate_to_submit_begin_ns_p50":p50_candidate,"candidate_to_submit_begin_ns_p99":p99_candidate,"submit_to_ack_ns_p50":p50_ack,"submit_to_ack_ns_p99":p99_ack,"fdatasync_ns_p50":p50_sync,"fdatasync_ns_p99":p99_sync,"key_read_ns_p50":p50_key,"key_read_ns_p99":p99_key,"key_cache_cold":"UNKNOWN","tls_handshake_ns":tls_handshake_ns,"profile":"release","endpoint":"127.0.0.1","tls_sni":"localhost","application_write_all_calls_per_submit":1})
        );
        assert_eq!(n, 1000);
        assert_eq!(store.recover_readonly().unwrap().len(), 1000);
    }

    #[test]
    fn stage_d_token_binds_runtime_executor_target_and_block() {
        let core = stage_a::Candidate {
            event_id: "evt".into(),
            route: stage_a::ROUTE_V2_V3.into(),
            chain_id: 4663,
            nonce: 7,
            value_wei: 0,
            gas_limit: 100_000,
            max_fee_per_gas_wei: 10,
            base_fee_wei: 2,
            priority_fee_per_gas_wei: 1,
            gross_profit_wei: 1_000_000,
            calldata: vec![1, 2, 3],
        };
        let ch = core.authorized_sha256().unwrap();
        let binding = CandidateBinding {
            target: EXECUTOR.into(),
            executor: EXECUTOR.into(),
            value_wei: 0,
            chain_id: 4663,
            runtime_sha256: RUNTIME_SHA256.into(),
            source_sha256: "ab".repeat(32),
            max_block: 120,
            min_profit_wei: 1,
            core_candidate_sha256: ch,
        };
        let token = StageDToken {
            schema: STAGE_D_SCHEMA.into(),
            core: stage_a::BudgetToken {
                schema: stage_a::TOKEN_SCHEMA.into(),
                boot_id: "b".into(),
                sequence: 1,
                expires_mono_ms: stage_a::monotonic_ms().unwrap() + 30_000,
                eoa: "0x1111111111111111111111111111111111111111".into(),
                candidate_sha256: core.authorized_sha256().unwrap(),
                chain_id: 4663,
                nonce: 7,
                max_value_wei: 0,
                gas_limit: 100_000,
                max_fee_per_gas_wei: 10,
                base_fee_wei: 2,
                max_priority_fee_per_gas_wei: 1,
                min_profit_wei: 1,
                daily_available_wei: u128::MAX,
                cumulative_available_wei: u128::MAX,
                balance_wei: u128::MAX,
                minimum_balance_wei: 400_000_000_000_000,
            },
            authorization_sha256: binding_sha(&binding).unwrap(),
            binding: binding.clone(),
        };
        let candidate = StageDCandidate { core, binding };
        assert!(validate_binding(&token, &candidate, &token.core.eoa, 119).is_ok());
        assert_eq!(
            validate_binding(&token, &candidate, &token.core.eoa, 121),
            Err(GateReject::Block)
        );
        let mut bad = token.clone();
        bad.binding.runtime_sha256 = "00".repeat(32);
        assert_eq!(
            validate_binding(&bad, &candidate, &token.core.eoa, 119),
            Err(GateReject::Binding)
        );
    }

    #[test]
    fn wallet_and_host_locks_share_test_only_paths() {
        let root = PathBuf::from(std::env::var_os("T249_TMP_ROOT").expect("task test root"));
        let stamp = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let tag = format!("g2-d-lock-{}-{}", std::process::id(), stamp);
        let dir = root.join(tag);
        fs::create_dir(&dir).unwrap();
        fs::set_permissions(&dir, fs::Permissions::from_mode(0o700)).unwrap();
        let wallet = dir.join("probe-wallet.lock");
        let first = stage_a::WalletLifecycleLock::acquire(&wallet).unwrap();
        assert!(stage_a::WalletLifecycleLock::acquire(&wallet).is_err());
        drop(first);
        assert!(stage_a::WalletLifecycleLock::acquire(&wallet).is_ok());
        let ledger = stage_a::SharedHostLedger::new(
            dir.join("host-connect.jsonl"),
            dir.join("host-active.lock"),
            "localhost-test".into(),
        );
        let lease = ledger.acquire(stage_a::monotonic_ms().unwrap()).unwrap();
        assert!(matches!(
            ledger.acquire(stage_a::monotonic_ms().unwrap()),
            Err(stage_a::LedgerDeny::Concurrent)
        ));
        drop(lease);
    }

    #[test]
    fn real_tls_runner_records_single_submit_and_stops_on_rpc_failures() {
        use std::os::unix::fs::PermissionsExt;
        use std::thread;

        let run = PathBuf::from(std::env::var_os("G2_STAGE_D_RUN_DIR").unwrap());
        let cert = fs::read(run.join("localhost.der")).unwrap();
        let key_der = fs::read(run.join("localhost-key.der")).unwrap();
        let server_config = Arc::new(
            rustls::ServerConfig::builder()
                .with_no_client_auth()
                .with_single_cert(
                    vec![CertificateDer::from(cert)],
                    PrivateKeyDer::Pkcs8(PrivatePkcs8KeyDer::from(key_der)),
                )
                .unwrap(),
        );
        let cases = [
            "http-403",
            "http-500",
            "wrong-id",
            "wrong-hash",
            "rpc-error",
            "cloudflare",
        ];
        let mut results = Vec::new();

        for (index, case) in cases.iter().enumerate() {
            let case_root = run.join(format!("runner-failure-{index}"));
            fs::create_dir(&case_root).unwrap();
            fs::set_permissions(&case_root, fs::Permissions::from_mode(0o700)).unwrap();
            let worker_root = case_root.join("worker");
            fs::create_dir(&worker_root).unwrap();
            fs::set_permissions(&worker_root, fs::Permissions::from_mode(0o700)).unwrap();
            let intents = worker_root.join("intents");
            fs::create_dir(&intents).unwrap();
            fs::set_permissions(&intents, fs::Permissions::from_mode(0o700)).unwrap();
            let wallet = worker_root.join("wallet");
            fs::create_dir(&wallet).unwrap();
            fs::set_permissions(&wallet, fs::Permissions::from_mode(0o700)).unwrap();
            let eoa = "0x1111111111111111111111111111111111111111".to_owned();
            let worker = stage_a::StageAWorker::new(
                stage_a::current_uid(),
                format!("offline-failure-{index}"),
                1,
                0,
                [
                    worker_root.join("STOP1"),
                    worker_root.join("STOP2"),
                    worker_root.join("STOP3"),
                ],
                intents.clone(),
                wallet.join("probe-wallet.lock"),
                eoa.clone(),
            )
            .unwrap();
            let store = IntentStore::open_existing(intents).unwrap();
            let (_, candidate, token) = make_candidate(0);
            let gate = authorize_before_key(&worker, &token, &candidate, &eoa, 100).unwrap();
            let durable = prepare_after_sign(gate, &store, vec![0x5a; 64]).unwrap();

            let ledger_dir = worker_root.join("host-ledger");
            fs::create_dir(&ledger_dir).unwrap();
            fs::set_permissions(&ledger_dir, fs::Permissions::from_mode(0o700)).unwrap();
            let ledger_path = ledger_dir.join("host-connect.jsonl");
            let active_path = ledger_dir.join("host-active.lock");
            let ledger = stage_a::SharedHostLedger::new(
                ledger_path.clone(),
                active_path.clone(),
                format!("localhost-failure-{index}"),
            );
            let lease = ledger.acquire(stage_a::monotonic_ms().unwrap()).unwrap();
            let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
            let addr = listener.local_addr().unwrap();
            let server_mode = (*case).to_owned();
            let server_config = server_config.clone();
            let server = thread::spawn(move || {
                let (tcp, peer) = listener.accept().unwrap();
                assert!(peer.ip().is_loopback());
                let connection = rustls::ServerConnection::new(server_config).unwrap();
                let mut stream = StreamOwned::new(connection, tcp);
                let request = read_http_request(&mut stream).unwrap();
                let (id, raw) = parse_test_request(&request).unwrap();
                let tx_hash = format!("0x{}", hex::encode(keccak256(raw.as_slice())));
                let (status, status_text, extra_header, body) = match server_mode.as_str() {
                    "http-403" => (403, "Forbidden", "", "{}".to_owned()),
                    "http-500" => (500, "Server Error", "", "{}".to_owned()),
                    "wrong-id" => (200, "OK", "", format!("{{\"jsonrpc\":\"2.0\",\"id\":{},\"result\":\"{}\"}}", id + 1, tx_hash)),
                    "wrong-hash" => (200, "OK", "", format!("{{\"jsonrpc\":\"2.0\",\"id\":{},\"result\":\"0x{}\"}}", id, "00".repeat(32))),
                    "rpc-error" => (200, "OK", "", format!("{{\"jsonrpc\":\"2.0\",\"id\":{},\"error\":{{\"code\":-32000,\"message\":\"fixture\"}}}}", id)),
                    "cloudflare" => (200, "OK", "CF-RAY: offline-fixture\r\n", format!("{{\"jsonrpc\":\"2.0\",\"id\":{},\"result\":\"{}\"}}", id, tx_hash)),
                    _ => unreachable!(),
                };
                let response = format!("HTTP/1.1 {status} {status_text}\r\nContent-Type: application/json\r\n{extra_header}Content-Length: {}\r\nConnection: close\r\n\r\n{body}", body.len());
                stream.write_all(response.as_bytes()).unwrap();
                1usize
            });
            let transport = RealTlsTransport::test_loopback(
                addr,
                "localhost".into(),
                vec![fs::read(run.join("test-root-ca.der")).unwrap()],
            );
            let mut session = transport.connect(lease).unwrap();
            let outcome = session.submit_once(durable);
            let matched = match *case {
                "http-403" => matches!(outcome, Err(SubmitFailure::Http4xx(403))),
                "http-500" => matches!(outcome, Err(SubmitFailure::Http5xx(500))),
                "wrong-id" => matches!(outcome, Err(SubmitFailure::WrongId)),
                "wrong-hash" => matches!(outcome, Err(SubmitFailure::WrongHash)),
                "rpc-error" => matches!(outcome, Err(SubmitFailure::RpcError)),
                "cloudflare" => matches!(outcome, Err(SubmitFailure::Cloudflare)),
                _ => false,
            };
            assert!(matched, "case={case} outcome={outcome:?}");
            assert_eq!(server.join().unwrap(), 1);
            drop(session);
            let ledger_text = fs::read_to_string(&ledger_path).unwrap();
            let permanent_expected = *case == "http-403" || *case == "cloudflare";
            assert_eq!(ledger_text.contains("permanent_stop"), permanent_expected);
            if permanent_expected {
                let reopened = stage_a::SharedHostLedger::new(
                    ledger_path,
                    active_path,
                    format!("localhost-failure-{index}"),
                );
                assert!(matches!(
                    reopened.acquire(stage_a::monotonic_ms().unwrap()),
                    Err(stage_a::LedgerDeny::Permanent)
                ));
            }
            results.push(serde_json::json!({"case":case,"submit_count":1,"permanent_stop":permanent_expected,"matched":matched}));
        }
        println!(
            "STAGE_D_FAILURE_RESULTS {}",
            serde_json::json!({"cases":results})
        );
        assert_eq!(results.len(), cases.len());
    }

    #[test]
    fn tls_rejects_untrusted_root_and_wrong_sni_before_http_request() {
        use std::thread;

        let run = PathBuf::from(std::env::var_os("G2_STAGE_D_RUN_DIR").unwrap());
        let cert = fs::read(run.join("localhost.der")).unwrap();
        let key_der = fs::read(run.join("localhost-key.der")).unwrap();
        let root_cert = fs::read(run.join("test-root-ca.der")).unwrap();
        let server_config = Arc::new(
            rustls::ServerConfig::builder()
                .with_no_client_auth()
                .with_single_cert(
                    vec![CertificateDer::from(cert)],
                    PrivateKeyDer::Pkcs8(PrivatePkcs8KeyDer::from(key_der)),
                )
                .unwrap(),
        );
        let cases = [
            ("untrusted-root", "localhost", Vec::new()),
            ("wrong-sni", "wrong.localhost", vec![root_cert]),
        ];
        for (index, (label, sni, roots)) in cases.into_iter().enumerate() {
            let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
            let addr = listener.local_addr().unwrap();
            let server_config = server_config.clone();
            let server = thread::spawn(move || {
                let (tcp, peer) = listener.accept().unwrap();
                assert!(peer.ip().is_loopback());
                let connection = rustls::ServerConnection::new(server_config).unwrap();
                let mut stream = StreamOwned::new(connection, tcp);
                read_http_request(&mut stream).is_ok()
            });
            let case_root = PathBuf::from(std::env::var_os("G2_STAGE_D_RUN_DIR").unwrap())
                .join(format!("tls-reject-{index}"));
            std::fs::create_dir(&case_root).unwrap();
            std::fs::set_permissions(&case_root, std::fs::Permissions::from_mode(0o700)).unwrap();
            let ledger = stage_a::SharedHostLedger::new(
                case_root.join("host.jsonl"),
                case_root.join("active.lock"),
                format!("localhost-tls-{label}"),
            );
            let lease = ledger.acquire(stage_a::monotonic_ms().unwrap()).unwrap();
            let transport = RealTlsTransport::test_loopback(addr, sni.into(), roots);
            assert!(matches!(transport.connect(lease), Err(SubmitFailure::Tls)));
            assert!(!server.join().unwrap());
        }
    }

    trait UnarmedProbe {
        fn connect_for_test_probe(&self) -> Option<()>;
    }
    impl UnarmedProbe for RealTlsTransport {
        fn connect_for_test_probe(&self) -> Option<()> {
            self.endpoint.as_ref().map(|_| ())
        }
    }
}
