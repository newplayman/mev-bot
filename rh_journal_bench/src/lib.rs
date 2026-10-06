use std::collections::BTreeMap;
use std::fs::{File, OpenOptions};
use std::os::unix::fs::{FileExt, OpenOptionsExt};
use std::os::unix::io::AsRawFd;
use std::path::{Path, PathBuf};
use std::time::Duration;

use hdrhistogram::Histogram;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum BenchMode {
    Fdatasync,
    Fsync,
    Odsync,
    None,
    PrezeroFdatasync,
    PrezeroOdsync,
    OdirectDsync,
}

impl BenchMode {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Fdatasync => "fdatasync",
            Self::Fsync => "fsync",
            Self::Odsync => "odsync",
            Self::None => "none",
            Self::PrezeroFdatasync => "prezero_fdatasync",
            Self::PrezeroOdsync => "prezero_odsync",
            Self::OdirectDsync => "odirect_dsync",
        }
    }

    pub fn is_prezero(&self) -> bool {
        matches!(
            self,
            Self::PrezeroFdatasync | Self::PrezeroOdsync | Self::OdirectDsync
        )
    }

    pub fn is_linux_only(&self) -> bool {
        matches!(
            self,
            Self::PrezeroFdatasync | Self::PrezeroOdsync | Self::OdirectDsync
        )
    }
}

impl std::str::FromStr for BenchMode {
    type Err = String;

    fn from_str(s: &str) -> Result<Self, Self::Err> {
        match s.trim().to_ascii_lowercase().as_str() {
            "fdatasync" => Ok(Self::Fdatasync),
            "fsync" => Ok(Self::Fsync),
            "odsync" => Ok(Self::Odsync),
            "none" => Ok(Self::None),
            "prezero_fdatasync" => Ok(Self::PrezeroFdatasync),
            "prezero_odsync" => Ok(Self::PrezeroOdsync),
            "odirect_dsync" => Ok(Self::OdirectDsync),
            other => Err(format!(
                "Invalid mode '{}', expected one of fdatasync, fsync, odsync, none, prezero_fdatasync, prezero_odsync, odirect_dsync",
                other
            )),
        }
    }
}

impl std::fmt::Display for BenchMode {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{}", self.as_str())
    }
}

#[derive(Debug, Clone)]
pub struct BenchOptions {
    pub base_path: PathBuf,
    pub records: usize,
    pub record_bytes: usize,
    pub slot_bytes: usize,
    pub prealloc_mb: u64,
    pub interval_ms: u64,
    pub bg_writer_mbps: u64,
    pub bg_file_mb: u64,
    pub min_free_gb: u64,
    pub keep_files: bool,
    pub modes: Vec<BenchMode>,
}

impl Default for BenchOptions {
    fn default() -> Self {
        Self {
            base_path: PathBuf::new(),
            records: 2000,
            record_bytes: 256,
            slot_bytes: 4096,
            prealloc_mb: 64,
            interval_ms: 20,
            bg_writer_mbps: 0,
            bg_file_mb: 2048,
            min_free_gb: 10,
            keep_files: false,
            modes: vec![
                BenchMode::Fdatasync,
                BenchMode::Fsync,
                BenchMode::Odsync,
                BenchMode::None,
            ],
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Metadata {
    pub path: String,
    pub filesystem_type: String,
    pub device: String,
    pub record_bytes: usize,
    pub slot_bytes: usize,
    pub interval_ms: u64,
    pub prealloc_mb: u64,
    pub bg_writer_mbps: u64,
    pub bg_file_mb: u64,
    pub min_free_gb: u64,
    pub host_uname: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ModeResult {
    pub mode: String,
    pub slot_bytes: usize,
    pub interval_ms: u64,
    pub bg_writer_mbps: u64,
    pub bg_writer_achieved_mbps: f64,
    pub path: String,
    pub n: u64,
    pub degenerate: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub reason: Option<String>,
    pub p50: f64,
    pub p90: f64,
    pub p99: f64,
    pub p999: f64,
    pub max: f64,
    pub mean: f64,
    pub p50_us: f64,
    pub p90_us: f64,
    pub p99_us: f64,
    pub p999_us: f64,
    pub max_us: f64,
    pub mean_us: f64,
    pub filesystem_type: String,
    pub device: String,
}

#[derive(Debug)]
pub enum BenchError {
    InvalidInput(String),
    FloorViolated(Box<ModeResult>),
    Io(std::io::Error),
    Other(String),
}

impl std::fmt::Display for BenchError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::InvalidInput(msg) => write!(f, "Invalid input: {}", msg),
            Self::FloorViolated(res) => {
                let reason = res.reason.as_deref().unwrap_or("Free-space floor violated");
                write!(f, "Floor violated: {}", reason)
            }
            Self::Io(e) => write!(f, "I/O error: {}", e),
            Self::Other(msg) => write!(f, "{}", msg),
        }
    }
}

impl std::error::Error for BenchError {}

impl From<std::io::Error> for BenchError {
    fn from(e: std::io::Error) -> Self {
        Self::Io(e)
    }
}

impl From<String> for BenchError {
    fn from(s: String) -> Self {
        Self::Other(s)
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BenchmarkReport {
    pub metadata: Metadata,
    pub modes: BTreeMap<String, ModeResult>,
}

pub fn mode_file_path(base_path: &Path, mode: BenchMode) -> PathBuf {
    let mode_str = mode.as_str();
    let filename = match base_path.file_name() {
        Some(name) => format!("{}.{}", name.to_string_lossy(), mode_str),
        None => mode_str.to_string(),
    };
    base_path.with_file_name(filename)
}

#[inline(always)]
pub fn monotonic_ns() -> u64 {
    let mut ts = libc::timespec {
        tv_sec: 0,
        tv_nsec: 0,
    };
    unsafe {
        libc::clock_gettime(libc::CLOCK_MONOTONIC, &mut ts);
    }
    (ts.tv_sec as u64) * 1_000_000_000 + (ts.tv_nsec as u64)
}

#[inline(always)]
pub fn slot_offset(seq: usize, slot_bytes: usize) -> u64 {
    (seq as u64) * (slot_bytes as u64)
}

#[inline(always)]
pub fn prezero_size_bytes(prealloc_mb: u64) -> u64 {
    prealloc_mb.saturating_mul(1024 * 1024)
}

pub fn build_record(mono_ns: u64, seq: u64, record_bytes: usize) -> Vec<u8> {
    if record_bytes == 0 {
        return Vec::new();
    }
    let mut buf = Vec::with_capacity(record_bytes);
    use std::io::Write;
    write!(&mut buf, "{} {} ", mono_ns, seq).ok();
    if buf.len() + 1 > record_bytes {
        buf.truncate(record_bytes - 1);
    } else {
        let pad_len = (record_bytes - 1) - buf.len();
        buf.resize(buf.len() + pad_len, b'x');
    }
    buf.push(b'\n');
    buf
}

pub struct AlignedBuffer {
    ptr: *mut u8,
    size: usize,
    align: usize,
}

unsafe impl Send for AlignedBuffer {}
unsafe impl Sync for AlignedBuffer {}

impl AlignedBuffer {
    pub fn new(size: usize, align: usize) -> Result<Self, std::io::Error> {
        if size == 0 {
            return Err(std::io::Error::new(
                std::io::ErrorKind::InvalidInput,
                "size must be greater than 0",
            ));
        }
        if align == 0 || (align & (align - 1)) != 0 || !align.is_multiple_of(std::mem::size_of::<*mut ()>()) {
            return Err(std::io::Error::new(
                std::io::ErrorKind::InvalidInput,
                "alignment must be a power of two and multiple of pointer size",
            ));
        }

        let mut ptr: *mut libc::c_void = std::ptr::null_mut();
        let ret = unsafe { libc::posix_memalign(&mut ptr, align, size) };
        if ret != 0 {
            return Err(std::io::Error::from_raw_os_error(ret));
        }

        unsafe {
            std::ptr::write_bytes(ptr as *mut u8, 0, size);
        }

        Ok(Self {
            ptr: ptr as *mut u8,
            size,
            align,
        })
    }

    #[inline(always)]
    pub fn as_slice(&self) -> &[u8] {
        unsafe { std::slice::from_raw_parts(self.ptr, self.size) }
    }

    #[inline(always)]
    pub fn as_mut_slice(&mut self) -> &mut [u8] {
        unsafe { std::slice::from_raw_parts_mut(self.ptr, self.size) }
    }

    #[inline(always)]
    pub fn as_ptr(&self) -> *const u8 {
        self.ptr
    }

    #[inline(always)]
    pub fn size(&self) -> usize {
        self.size
    }

    #[inline(always)]
    pub fn align(&self) -> usize {
        self.align
    }
}

impl Drop for AlignedBuffer {
    fn drop(&mut self) {
        if !self.ptr.is_null() {
            unsafe {
                libc::free(self.ptr as *mut libc::c_void);
            }
        }
    }
}

pub struct BackgroundWriter {
    stop_flag: std::sync::Arc<std::sync::atomic::AtomicBool>,
    total_written: std::sync::Arc<std::sync::atomic::AtomicU64>,
    handle: Option<std::thread::JoinHandle<std::io::Result<u64>>>,
    start_time: std::time::Instant,
    file_path: PathBuf,
}

impl BackgroundWriter {
    pub fn start(dir: &Path, rate_mbps: u64, cap_mb: u64) -> std::io::Result<Self> {
        let stop_flag = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
        let flag_clone = std::sync::Arc::clone(&stop_flag);
        let total_written = std::sync::Arc::new(std::sync::atomic::AtomicU64::new(0));
        let total_written_clone = std::sync::Arc::clone(&total_written);

        let cap_bytes: u64 = if cap_mb == 0 {
            1024 * 1024
        } else {
            cap_mb.saturating_mul(1024 * 1024)
        };

        let file_path = dir.join(format!(
            ".rh_bg_writer_{}_{}.tmp",
            std::process::id(),
            monotonic_ns()
        ));

        let file = OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(true)
            .mode(0o600)
            .open(&file_path)?;

        let handle = std::thread::spawn(move || {
            use std::io::{Seek, SeekFrom, Write};

            let target_bytes_per_sec = rate_mbps * 1024 * 1024;
            let base_chunk_size = if target_bytes_per_sec >= 200 * 1024 * 1024 {
                1024 * 1024
            } else if target_bytes_per_sec >= 50 * 1024 * 1024 {
                256 * 1024
            } else {
                64 * 1024
            };
            let chunk_size = std::cmp::min(base_chunk_size as u64, cap_bytes) as usize;
            let chunk_size = std::cmp::max(chunk_size, 1);

            let chunk = vec![0xa5u8; chunk_size];
            let chunk_duration = Duration::from_secs_f64(
                (chunk_size as f64) / (target_bytes_per_sec as f64),
            );

            let sync_threshold: u64 = 64 * 1024 * 1024; // 64 MiB
            let mut current_offset: u64 = 0;
            let mut bytes_since_sync: u64 = 0;
            let mut mut_file = file;

            let mut next_write = std::time::Instant::now();

            while !flag_clone.load(std::sync::atomic::Ordering::Relaxed) {
                let now = std::time::Instant::now();
                if now < next_write {
                    std::thread::sleep(next_write - now);
                }
                if flag_clone.load(std::sync::atomic::Ordering::Relaxed) {
                    break;
                }

                if current_offset >= cap_bytes {
                    mut_file.seek(SeekFrom::Start(0))?;
                    current_offset = 0;
                }

                let to_write = std::cmp::min(chunk.len() as u64, cap_bytes - current_offset) as usize;

                mut_file.write_all(&chunk[..to_write])?;
                current_offset += to_write as u64;
                total_written_clone.fetch_add(to_write as u64, std::sync::atomic::Ordering::Relaxed);
                bytes_since_sync += to_write as u64;

                let file_len = mut_file.metadata()?.len();
                assert!(
                    file_len <= cap_bytes,
                    "Background writer file size {} exceeded cap {}",
                    file_len,
                    cap_bytes
                );

                if bytes_since_sync >= sync_threshold {
                    #[cfg(target_os = "linux")]
                    unsafe {
                        let ret = libc::fdatasync(mut_file.as_raw_fd());
                        if ret != 0 {
                            return Err(std::io::Error::last_os_error());
                        }
                    }
                    #[cfg(not(target_os = "linux"))]
                    unsafe {
                        let ret = libc::fsync(mut_file.as_raw_fd());
                        if ret != 0 {
                            return Err(std::io::Error::last_os_error());
                        }
                    }
                    bytes_since_sync = 0;
                }

                next_write += chunk_duration;
                if next_write < std::time::Instant::now() {
                    next_write = std::time::Instant::now();
                }
            }

            let thread_written = total_written_clone.load(std::sync::atomic::Ordering::Relaxed);
            Ok(thread_written)
        });

        // Brief warm-up to ensure background thread starts writing before measurement loop starts
        std::thread::sleep(Duration::from_millis(20));

        Ok(Self {
            stop_flag,
            total_written,
            handle: Some(handle),
            start_time: std::time::Instant::now(),
            file_path,
        })
    }

    pub fn total_bytes_written(&self) -> u64 {
        self.total_written.load(std::sync::atomic::Ordering::Relaxed)
    }

    pub fn file_path(&self) -> &Path {
        &self.file_path
    }

    pub fn stop(&mut self) -> f64 {
        self.stop_flag.store(true, std::sync::atomic::Ordering::Relaxed);
        let thread_written = if let Some(h) = self.handle.take() {
            h.join().unwrap_or(Ok(0)).unwrap_or(0)
        } else {
            0
        };
        let total_written = std::cmp::max(thread_written, self.total_bytes_written());
        let elapsed = self.start_time.elapsed().as_secs_f64();
        let _ = std::fs::remove_file(&self.file_path);

        if elapsed > 0.0 && total_written > 0 {
            (total_written as f64) / (1024.0 * 1024.0) / elapsed
        } else {
            0.0
        }
    }
}

impl Drop for BackgroundWriter {
    fn drop(&mut self) {
        if self.handle.is_some() {
            self.stop();
        }
    }
}

#[cfg(target_os = "linux")]
fn pwrite_exact(fd: std::os::unix::io::RawFd, buf: &[u8], offset: u64) -> std::io::Result<()> {
    let ret = unsafe {
        libc::pwrite(
            fd,
            buf.as_ptr() as *const libc::c_void,
            buf.len(),
            offset as libc::off_t,
        )
    };
    if ret < 0 {
        return Err(std::io::Error::last_os_error());
    }
    if ret as usize != buf.len() {
        return Err(std::io::Error::new(
            std::io::ErrorKind::WriteZero,
            format!("pwrite incomplete: expected {}, wrote {}", buf.len(), ret),
        ));
    }
    Ok(())
}

#[cfg(target_os = "linux")]
fn prezero_file(file: &File, total_bytes: u64) -> std::io::Result<()> {
    if total_bytes == 0 {
        return Ok(());
    }
    use std::io::Write;
    let chunk_size = 1024 * 1024;
    let chunk = vec![0u8; chunk_size];
    let mut remaining = total_bytes;
    let mut f = file;
    while remaining > 0 {
        let to_write = std::cmp::min(remaining, chunk_size as u64) as usize;
        f.write_all(&chunk[..to_write])?;
        remaining -= to_write as u64;
    }
    unsafe {
        let ret = libc::fsync(f.as_raw_fd());
        if ret != 0 {
            return Err(std::io::Error::last_os_error());
        }
    }
    Ok(())
}

#[cfg(target_os = "linux")]
fn preallocate_file(file: &File, prealloc_bytes: u64) -> std::io::Result<()> {
    if prealloc_bytes == 0 {
        return Ok(());
    }
    let fd = file.as_raw_fd();
    let ret = unsafe { libc::fallocate(fd, 0, 0, prealloc_bytes as libc::off_t) };
    if ret != 0 {
        return Err(std::io::Error::last_os_error());
    }
    Ok(())
}

#[cfg(not(target_os = "linux"))]
fn preallocate_file(file: &File, prealloc_bytes: u64) -> std::io::Result<()> {
    if prealloc_bytes == 0 {
        return Ok(());
    }
    use std::io::Write;
    let chunk_size = 1024 * 1024;
    let chunk = vec![0u8; chunk_size];
    let mut remaining = prealloc_bytes;
    let mut f = file;
    while remaining > 0 {
        let to_write = std::cmp::min(remaining, chunk_size as u64) as usize;
        f.write_all(&chunk[..to_write])?;
        remaining -= to_write as u64;
    }
    f.sync_all()?;
    Ok(())
}

fn open_mode_file(path: &Path, mode: BenchMode) -> std::io::Result<File> {
    let mut opts = OpenOptions::new();
    opts.read(true).write(true).create_new(true).mode(0o600);

    #[cfg(target_os = "linux")]
    if mode == BenchMode::Odsync {
        opts.custom_flags(libc::O_DSYNC);
    }

    #[cfg(not(target_os = "linux"))]
    if mode == BenchMode::Odsync {
        opts.custom_flags(libc::O_SYNC);
    }

    let file = opts.open(path)?;
    use std::os::unix::fs::PermissionsExt;
    let perms = std::fs::Permissions::from_mode(0o600);
    file.set_permissions(perms)?;
    Ok(file)
}

#[inline(always)]
fn sync_mode_record(file: &File, mode: BenchMode) -> std::io::Result<()> {
    match mode {
        BenchMode::Fdatasync => {
            #[cfg(target_os = "linux")]
            unsafe {
                let ret = libc::fdatasync(file.as_raw_fd());
                if ret != 0 {
                    return Err(std::io::Error::last_os_error());
                }
            }
            #[cfg(not(target_os = "linux"))]
            unsafe {
                let ret = libc::fsync(file.as_raw_fd());
                if ret != 0 {
                    return Err(std::io::Error::last_os_error());
                }
            }
            Ok(())
        }
        BenchMode::Fsync => {
            unsafe {
                let ret = libc::fsync(file.as_raw_fd());
                if ret != 0 {
                    return Err(std::io::Error::last_os_error());
                }
            }
            Ok(())
        }
        BenchMode::Odsync => {
            // Already opened with O_DSYNC / O_SYNC; write itself is durable
            Ok(())
        }
        BenchMode::None => {
            // No sync
            Ok(())
        }
        BenchMode::PrezeroFdatasync | BenchMode::PrezeroOdsync | BenchMode::OdirectDsync => {
            // Handled separately in Linux loop
            Ok(())
        }
    }
}

pub fn collect_metadata(base_path: &Path, opts: &BenchOptions) -> Metadata {
    let parent = base_path.parent().unwrap_or(Path::new("."));
    let probe_path = if base_path.exists() {
        base_path
    } else {
        parent
    };

    let (filesystem_type, device) = get_fs_and_device(probe_path);
    let host_uname = get_host_uname();

    Metadata {
        path: base_path.to_string_lossy().to_string(),
        filesystem_type,
        device,
        record_bytes: opts.record_bytes,
        slot_bytes: opts.slot_bytes,
        interval_ms: opts.interval_ms,
        prealloc_mb: opts.prealloc_mb,
        bg_writer_mbps: opts.bg_writer_mbps,
        bg_file_mb: opts.bg_file_mb,
        min_free_gb: opts.min_free_gb,
        host_uname,
    }
}

#[cfg(target_os = "linux")]
fn get_fs_and_device(path: &Path) -> (String, String) {
    let canonical = path.canonicalize().unwrap_or_else(|_| path.to_path_buf());
    let path_str = canonical.to_string_lossy();

    let mut fs_type_mountinfo = None;
    let mut dev_mountinfo = None;

    if let Ok(content) = std::fs::read_to_string("/proc/self/mountinfo") {
        let mut best_match: Option<(usize, String, String)> = None;
        for line in content.lines() {
            let parts: Vec<&str> = line.split_whitespace().collect();
            // Format: mount-id parent-id major:minor root mount-point ... - fstype mount-source super-options
            if parts.len() >= 10 {
                let mount_point = parts[4];
                if path_str.starts_with(mount_point) {
                    if let Some(sep_idx) = parts.iter().position(|&x| x == "-") {
                        if sep_idx + 2 < parts.len() {
                            let fstype = parts[sep_idx + 1].to_string();
                            let mount_source = parts[sep_idx + 2].to_string();
                            let match_len = mount_point.len();
                            if best_match.as_ref().map_or(true, |(len, _, _)| match_len > *len) {
                                best_match = Some((match_len, fstype, mount_source));
                            }
                        }
                    }
                }
            }
        }
        if let Some((_, fstype, dev)) = best_match {
            fs_type_mountinfo = Some(fstype);
            dev_mountinfo = Some(dev);
        }
    }

    use std::ffi::CString;
    use std::os::unix::ffi::OsStrExt;
    let statfs_magic = if let Ok(cpath) = CString::new(path.as_os_str().as_bytes()) {
        let mut stat: libc::statfs = unsafe { std::mem::zeroed() };
        let res = unsafe { libc::statfs(cpath.as_ptr(), &mut stat) };
        if res == 0 {
            Some(format!("0x{:x}", stat.f_type))
        } else {
            None
        }
    } else {
        None
    };

    let fs_type = match (fs_type_mountinfo, statfs_magic) {
        (Some(m_fs), Some(magic)) => format!("{} ({})", m_fs, magic),
        (Some(m_fs), None) => m_fs,
        (None, Some(magic)) => magic,
        (None, None) => "unknown".to_string(),
    };

    let device = dev_mountinfo.unwrap_or_else(|| "unknown".to_string());

    (fs_type, device)
}

#[cfg(not(target_os = "linux"))]
fn get_fs_and_device(path: &Path) -> (String, String) {
    use std::ffi::CString;
    use std::os::unix::ffi::OsStrExt;
    let cpath = match CString::new(path.as_os_str().as_bytes()) {
        Ok(c) => c,
        Err(_) => return ("unknown".to_string(), "unknown".to_string()),
    };
    let mut stat: libc::statfs = unsafe { std::mem::zeroed() };
    let res = unsafe { libc::statfs(cpath.as_ptr(), &mut stat) };
    if res == 0 {
        let fs_name = unsafe { std::ffi::CStr::from_ptr(stat.f_fstypename.as_ptr()) };
        let dev_name = unsafe { std::ffi::CStr::from_ptr(stat.f_mntfromname.as_ptr()) };
        (
            fs_name.to_str().unwrap_or("unknown").to_string(),
            dev_name.to_str().unwrap_or("unknown").to_string(),
        )
    } else {
        ("unknown".to_string(), "unknown".to_string())
    }
}

fn get_host_uname() -> String {
    let mut u: libc::utsname = unsafe { std::mem::zeroed() };
    let res = unsafe { libc::uname(&mut u) };
    if res == 0 {
        let sysname = unsafe { std::ffi::CStr::from_ptr(u.sysname.as_ptr()) }.to_string_lossy();
        let nodename = unsafe { std::ffi::CStr::from_ptr(u.nodename.as_ptr()) }.to_string_lossy();
        let release = unsafe { std::ffi::CStr::from_ptr(u.release.as_ptr()) }.to_string_lossy();
        let machine = unsafe { std::ffi::CStr::from_ptr(u.machine.as_ptr()) }.to_string_lossy();
        format!("{} {} {} {}", sysname, nodename, release, machine)
    } else {
        "unknown".to_string()
    }
}

#[allow(clippy::unnecessary_cast)]
pub fn get_available_space_bytes(path: &Path) -> Result<u64, String> {
    let probe_path = if path.exists() {
        path.to_path_buf()
    } else {
        path.parent().unwrap_or(Path::new(".")).to_path_buf()
    };

    use std::ffi::CString;
    use std::os::unix::ffi::OsStrExt;

    let c_path = CString::new(probe_path.as_os_str().as_bytes())
        .map_err(|e| format!("Invalid path for statvfs: {}", e))?;

    let mut stat: libc::statvfs = unsafe { std::mem::zeroed() };
    let ret = unsafe { libc::statvfs(c_path.as_ptr(), &mut stat) };
    if ret != 0 {
        return Err(format!(
            "statvfs failed on {}: {}",
            probe_path.display(),
            std::io::Error::last_os_error()
        ));
    }

    let block_size = if stat.f_frsize > 0 {
        stat.f_frsize as u64
    } else {
        stat.f_bsize as u64
    };

    Ok((stat.f_bavail as u64).saturating_mul(block_size))
}

pub fn calculate_planned_usage_bytes(opts: &BenchOptions) -> u64 {
    let bg_cap_bytes = if opts.bg_writer_mbps > 0 {
        opts.bg_file_mb.saturating_mul(1024 * 1024)
    } else {
        0
    };
    let prealloc_bytes = opts.prealloc_mb.saturating_mul(1024 * 1024);
    let record_slot_bytes = (opts.records as u64).saturating_mul(opts.slot_bytes as u64);
    bg_cap_bytes
        .saturating_add(prealloc_bytes)
        .saturating_add(record_slot_bytes)
}

struct ModeFileGuard {
    path: PathBuf,
    keep: bool,
}

impl Drop for ModeFileGuard {
    fn drop(&mut self) {
        if !self.keep && self.path.exists() {
            let _ = std::fs::remove_file(&self.path);
        }
    }
}

pub fn validate_options(opts: &BenchOptions) -> Result<(), String> {
    if opts.base_path.exists() {
        return Err(format!(
            "Base path already exists: {}",
            opts.base_path.display()
        ));
    }
    let parent = opts.base_path.parent().unwrap_or(Path::new("."));
    if !parent.exists() {
        return Err(format!(
            "Parent directory does not exist: {}",
            parent.display()
        ));
    }
    if !parent.is_dir() {
        return Err(format!(
            "Parent path is not a directory: {}",
            parent.display()
        ));
    }

    if opts.record_bytes == 0 {
        return Err("record-bytes must be greater than 0".to_string());
    }

    if opts.slot_bytes != 512 && opts.slot_bytes != 4096 {
        return Err(format!(
            "slot-bytes must be 512 or 4096, got {}",
            opts.slot_bytes
        ));
    }

    if opts.record_bytes > opts.slot_bytes {
        return Err(format!(
            "record-bytes ({}) cannot exceed slot-bytes ({})",
            opts.record_bytes, opts.slot_bytes
        ));
    }

    if opts.bg_file_mb > 4096 {
        return Err(format!(
            "bg-file-mb ({}) exceeds maximum allowed 4096",
            opts.bg_file_mb
        ));
    }

    if opts.bg_writer_mbps > 0 && opts.bg_file_mb == 0 {
        return Err("bg-file-mb must be greater than 0 when bg-writer-mbps > 0".to_string());
    }

    for mode in &opts.modes {
        if *mode == BenchMode::OdirectDsync && opts.slot_bytes != 4096 {
            return Err("odirect requires slot-bytes to be 4096".to_string());
        }
    }

    let prealloc_bytes = opts.prealloc_mb.saturating_mul(1024 * 1024);
    for mode in &opts.modes {
        let bytes_per_record = if mode.is_prezero() {
            opts.slot_bytes as u64
        } else {
            opts.record_bytes as u64
        };
        let total_bytes = (opts.records as u64).saturating_mul(bytes_per_record);
        if total_bytes > prealloc_bytes {
            return Err(format!(
                "Total bytes for mode {} ({} bytes) exceeds preallocated size ({} bytes)",
                mode, total_bytes, prealloc_bytes
            ));
        }
    }

    for mode in &opts.modes {
        let mode_path = mode_file_path(&opts.base_path, *mode);
        if mode_path.exists() {
            return Err(format!(
                "Mode file already exists: {}",
                mode_path.display()
            ));
        }
    }

    // Free-space guard before starting any run
    let available_bytes = get_available_space_bytes(&opts.base_path)?;
    let planned_usage = calculate_planned_usage_bytes(opts);
    let min_free_bytes = opts.min_free_gb.saturating_mul(1024 * 1024 * 1024);

    if available_bytes.saturating_sub(planned_usage) < min_free_bytes {
        return Err(format!(
            "Free-space guard refused run on {}: available space is {} bytes ({:.2} GB), planned usage is {} bytes ({:.2} GB), projected remaining space is {} bytes ({:.2} GB), which drops below required floor of {} bytes ({} GB)",
            opts.base_path.display(),
            available_bytes,
            available_bytes as f64 / (1024.0 * 1024.0 * 1024.0),
            planned_usage,
            planned_usage as f64 / (1024.0 * 1024.0 * 1024.0),
            available_bytes.saturating_sub(planned_usage),
            available_bytes.saturating_sub(planned_usage) as f64 / (1024.0 * 1024.0 * 1024.0),
            min_free_bytes,
            opts.min_free_gb,
        ));
    }

    Ok(())
}

#[cfg(target_os = "linux")]
pub fn run_benchmark_for_mode(
    opts: &BenchOptions,
    mode: BenchMode,
) -> Result<ModeResult, Box<dyn std::error::Error>> {
    let mode_path = mode_file_path(&opts.base_path, mode);
    let _file_guard = ModeFileGuard {
        path: mode_path.clone(),
        keep: opts.keep_files,
    };
    let prealloc_bytes = opts.prealloc_mb * 1024 * 1024;

    let file = if mode.is_prezero() {
        // Startup: fully write with zeros + fsync
        {
            let mut init_opts = OpenOptions::new();
            init_opts.read(true).write(true).create_new(true).mode(0o600);
            let init_file = init_opts.open(&mode_path)?;
            prezero_file(&init_file, prealloc_bytes)?;
        }
        let mut open_opts = OpenOptions::new();
        open_opts.read(true).write(true);
        if mode == BenchMode::PrezeroOdsync {
            open_opts.custom_flags(libc::O_DSYNC);
        } else if mode == BenchMode::OdirectDsync {
            open_opts.custom_flags(libc::O_DIRECT | libc::O_DSYNC);
        }
        open_opts.open(&mode_path)?
    } else {
        let f = open_mode_file(&mode_path, mode)?;
        preallocate_file(&f, prealloc_bytes)?;
        f
    };

    let parent_dir = mode_path.parent().unwrap_or(Path::new("."));
    let mut bg_writer = if opts.bg_writer_mbps > 0 {
        Some(BackgroundWriter::start(parent_dir, opts.bg_writer_mbps, opts.bg_file_mb)?)
    } else {
        None
    };

    let min_free_floor_bytes = opts.min_free_gb.saturating_mul(1024 * 1024 * 1024);
    let mut last_space_check = std::time::Instant::now();

    // Setup histogram: 1 ns to 1 hour, 3 significant digits
    let mut histogram = Histogram::<u64>::new_with_bounds(1, 3_600_000_000_000, 3)?;

    if mode.is_prezero() {
        let mut slot_buf = AlignedBuffer::new(opts.slot_bytes, 4096)
            .map_err(|e| std::io::Error::new(std::io::ErrorKind::Other, e.to_string()))?;
        let fd = file.as_raw_fd();

        for seq in 0..opts.records {
            if last_space_check.elapsed() >= Duration::from_secs(5) {
                let curr_free = get_available_space_bytes(parent_dir)
                    .map_err(std::io::Error::other)?;
                if curr_free < min_free_floor_bytes {
                    let achieved = if let Some(ref mut bg) = bg_writer {
                        bg.stop()
                    } else {
                        0.0
                    };
                    drop(file);
                    let n = histogram.len();
                    let (p50_us, p90_us, p99_us, p999_us, max_us, mean_us) = if n == 0 {
                        (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
                    } else {
                        (
                            histogram.value_at_quantile(0.50) as f64 / 1_000.0,
                            histogram.value_at_quantile(0.90) as f64 / 1_000.0,
                            histogram.value_at_quantile(0.99) as f64 / 1_000.0,
                            histogram.value_at_quantile(0.999) as f64 / 1_000.0,
                            histogram.max() as f64 / 1_000.0,
                            histogram.mean() / 1_000.0,
                        )
                    };
                    let (filesystem_type, device) = get_fs_and_device(parent_dir);

                    let abort_result = ModeResult {
                        mode: mode.as_str().to_string(),
                        slot_bytes: opts.slot_bytes,
                        interval_ms: opts.interval_ms,
                        bg_writer_mbps: opts.bg_writer_mbps,
                        bg_writer_achieved_mbps: achieved,
                        path: mode_path.to_string_lossy().to_string(),
                        n,
                        degenerate: true,
                        reason: Some(format!(
                            "Free space {} bytes ({:.2} GB) dropped below floor {} bytes ({} GB)",
                            curr_free,
                            curr_free as f64 / (1024.0 * 1024.0 * 1024.0),
                            min_free_floor_bytes,
                            opts.min_free_gb
                        )),
                        p50: p50_us,
                        p90: p90_us,
                        p99: p99_us,
                        p999: p999_us,
                        max: max_us,
                        mean: mean_us,
                        p50_us,
                        p90_us,
                        p99_us,
                        p999_us,
                        max_us,
                        mean_us,
                        filesystem_type,
                        device,
                    };
                    return Err(Box::new(BenchError::FloorViolated(Box::new(abort_result))));
                }
                last_space_check = std::time::Instant::now();
            }

            let offset = slot_offset(seq, opts.slot_bytes);
            let record = build_record(monotonic_ns(), seq as u64, opts.record_bytes);
            slot_buf.as_mut_slice()[..opts.record_bytes].copy_from_slice(&record);
            slot_buf.as_mut_slice()[opts.record_bytes..].fill(0);

            let t0 = monotonic_ns();
            pwrite_exact(fd, slot_buf.as_slice(), offset)?;
            if mode == BenchMode::PrezeroFdatasync {
                unsafe {
                    let ret = libc::fdatasync(fd);
                    if ret != 0 {
                        return Err(std::io::Error::last_os_error().into());
                    }
                }
            }
            let t1 = monotonic_ns();

            let lat_ns = t1.saturating_sub(t0);
            histogram.record(lat_ns)?;

            if opts.interval_ms > 0 && seq + 1 < opts.records {
                std::thread::sleep(Duration::from_millis(opts.interval_ms));
            }
        }
    } else {
        for seq in 0..opts.records {
            if last_space_check.elapsed() >= Duration::from_secs(5) {
                let curr_free = get_available_space_bytes(parent_dir)
                    .map_err(std::io::Error::other)?;
                if curr_free < min_free_floor_bytes {
                    let achieved = if let Some(ref mut bg) = bg_writer {
                        bg.stop()
                    } else {
                        0.0
                    };
                    drop(file);
                    let n = histogram.len();
                    let (p50_us, p90_us, p99_us, p999_us, max_us, mean_us) = if n == 0 {
                        (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
                    } else {
                        (
                            histogram.value_at_quantile(0.50) as f64 / 1_000.0,
                            histogram.value_at_quantile(0.90) as f64 / 1_000.0,
                            histogram.value_at_quantile(0.99) as f64 / 1_000.0,
                            histogram.value_at_quantile(0.999) as f64 / 1_000.0,
                            histogram.max() as f64 / 1_000.0,
                            histogram.mean() / 1_000.0,
                        )
                    };
                    let (filesystem_type, device) = get_fs_and_device(parent_dir);

                    let abort_result = ModeResult {
                        mode: mode.as_str().to_string(),
                        slot_bytes: opts.slot_bytes,
                        interval_ms: opts.interval_ms,
                        bg_writer_mbps: opts.bg_writer_mbps,
                        bg_writer_achieved_mbps: achieved,
                        path: mode_path.to_string_lossy().to_string(),
                        n,
                        degenerate: true,
                        reason: Some(format!(
                            "Free space {} bytes ({:.2} GB) dropped below floor {} bytes ({} GB)",
                            curr_free,
                            curr_free as f64 / (1024.0 * 1024.0 * 1024.0),
                            min_free_floor_bytes,
                            opts.min_free_gb
                        )),
                        p50: p50_us,
                        p90: p90_us,
                        p99: p99_us,
                        p999: p999_us,
                        max: max_us,
                        mean: mean_us,
                        p50_us,
                        p90_us,
                        p99_us,
                        p999_us,
                        max_us,
                        mean_us,
                        filesystem_type,
                        device,
                    };
                    return Err(Box::new(BenchError::FloorViolated(Box::new(abort_result))));
                }
                last_space_check = std::time::Instant::now();
            }

            let offset = (seq as u64) * (opts.record_bytes as u64);
            let record = build_record(monotonic_ns(), seq as u64, opts.record_bytes);

            let t0 = monotonic_ns();
            file.write_all_at(&record, offset)?;
            sync_mode_record(&file, mode)?;
            let t1 = monotonic_ns();

            let lat_ns = t1.saturating_sub(t0);
            histogram.record(lat_ns)?;

            if opts.interval_ms > 0 && seq + 1 < opts.records {
                std::thread::sleep(Duration::from_millis(opts.interval_ms));
            }
        }
    }

    let bg_writer_achieved_mbps = if let Some(ref mut bg) = bg_writer {
        bg.stop()
    } else {
        0.0
    };

    drop(file);

    let n = histogram.len();
    let degenerate = n < 30;

    let (p50_us, p90_us, p99_us, p999_us, max_us, mean_us) = if n == 0 {
        (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    } else {
        (
            histogram.value_at_quantile(0.50) as f64 / 1_000.0,
            histogram.value_at_quantile(0.90) as f64 / 1_000.0,
            histogram.value_at_quantile(0.99) as f64 / 1_000.0,
            histogram.value_at_quantile(0.999) as f64 / 1_000.0,
            histogram.max() as f64 / 1_000.0,
            histogram.mean() / 1_000.0,
        )
    };

    let (filesystem_type, device) = get_fs_and_device(parent_dir);

    Ok(ModeResult {
        mode: mode.as_str().to_string(),
        slot_bytes: opts.slot_bytes,
        interval_ms: opts.interval_ms,
        bg_writer_mbps: opts.bg_writer_mbps,
        bg_writer_achieved_mbps,
        path: mode_path.to_string_lossy().to_string(),
        n,
        degenerate,
        reason: None,
        p50: p50_us,
        p90: p90_us,
        p99: p99_us,
        p999: p999_us,
        max: max_us,
        mean: mean_us,
        p50_us,
        p90_us,
        p99_us,
        p999_us,
        max_us,
        mean_us,
        filesystem_type,
        device,
    })
}

#[cfg(not(target_os = "linux"))]
pub fn run_benchmark_for_mode(
    opts: &BenchOptions,
    mode: BenchMode,
) -> Result<ModeResult, Box<dyn std::error::Error>> {
    if mode.is_linux_only() {
        println!("{}: UNSUPPORTED", mode);
        return Err(format!("Mode {} is UNSUPPORTED on non-Linux platforms", mode).into());
    }

    let mode_path = mode_file_path(&opts.base_path, mode);
    let _file_guard = ModeFileGuard {
        path: mode_path.clone(),
        keep: opts.keep_files,
    };
    let file = open_mode_file(&mode_path, mode)?;

    let prealloc_bytes = opts.prealloc_mb * 1024 * 1024;
    preallocate_file(&file, prealloc_bytes)?;

    let parent_dir = mode_path.parent().unwrap_or(Path::new("."));
    let mut bg_writer = if opts.bg_writer_mbps > 0 {
        Some(BackgroundWriter::start(parent_dir, opts.bg_writer_mbps, opts.bg_file_mb)?)
    } else {
        None
    };

    let min_free_floor_bytes = opts.min_free_gb.saturating_mul(1024 * 1024 * 1024);
    let mut last_space_check = std::time::Instant::now();

    // Setup histogram: 1 ns to 1 hour, 3 significant digits
    let mut histogram = Histogram::<u64>::new_with_bounds(1, 3_600_000_000_000, 3)?;

    for seq in 0..opts.records {
        if last_space_check.elapsed() >= Duration::from_secs(5) {
            let curr_free = get_available_space_bytes(parent_dir)
                .map_err(std::io::Error::other)?;
            if curr_free < min_free_floor_bytes {
                let achieved = if let Some(ref mut bg) = bg_writer {
                    bg.stop()
                } else {
                    0.0
                };
                drop(file);
                let n = histogram.len();
                let (p50_us, p90_us, p99_us, p999_us, max_us, mean_us) = if n == 0 {
                    (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
                } else {
                    (
                        histogram.value_at_quantile(0.50) as f64 / 1_000.0,
                        histogram.value_at_quantile(0.90) as f64 / 1_000.0,
                        histogram.value_at_quantile(0.99) as f64 / 1_000.0,
                        histogram.value_at_quantile(0.999) as f64 / 1_000.0,
                        histogram.max() as f64 / 1_000.0,
                        histogram.mean() / 1_000.0,
                    )
                };
                let (filesystem_type, device) = get_fs_and_device(parent_dir);

                let abort_result = ModeResult {
                    mode: mode.as_str().to_string(),
                    slot_bytes: opts.slot_bytes,
                    interval_ms: opts.interval_ms,
                    bg_writer_mbps: opts.bg_writer_mbps,
                    bg_writer_achieved_mbps: achieved,
                    path: mode_path.to_string_lossy().to_string(),
                    n,
                    degenerate: true,
                    reason: Some(format!(
                        "Free space {} bytes ({:.2} GB) dropped below floor {} bytes ({} GB)",
                        curr_free,
                        curr_free as f64 / (1024.0 * 1024.0 * 1024.0),
                        min_free_floor_bytes,
                        opts.min_free_gb
                    )),
                    p50: p50_us,
                    p90: p90_us,
                    p99: p99_us,
                    p999: p999_us,
                    max: max_us,
                    mean: mean_us,
                    p50_us,
                    p90_us,
                    p99_us,
                    p999_us,
                    max_us,
                    mean_us,
                    filesystem_type,
                    device,
                };
                return Err(Box::new(BenchError::FloorViolated(Box::new(abort_result))));
            }
            last_space_check = std::time::Instant::now();
        }

        let offset = (seq as u64) * (opts.record_bytes as u64);
        let record = build_record(monotonic_ns(), seq as u64, opts.record_bytes);

        let t0 = monotonic_ns();
        file.write_all_at(&record, offset)?;
        sync_mode_record(&file, mode)?;
        let t1 = monotonic_ns();

        let lat_ns = t1.saturating_sub(t0);
        histogram.record(lat_ns)?;

        if opts.interval_ms > 0 && seq + 1 < opts.records {
            std::thread::sleep(Duration::from_millis(opts.interval_ms));
        }
    }

    let bg_writer_achieved_mbps = if let Some(ref mut bg) = bg_writer {
        bg.stop()
    } else {
        0.0
    };

    drop(file);

    let n = histogram.len();
    let degenerate = n < 30;

    let (p50_us, p90_us, p99_us, p999_us, max_us, mean_us) = if n == 0 {
        (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    } else {
        (
            histogram.value_at_quantile(0.50) as f64 / 1_000.0,
            histogram.value_at_quantile(0.90) as f64 / 1_000.0,
            histogram.value_at_quantile(0.99) as f64 / 1_000.0,
            histogram.value_at_quantile(0.999) as f64 / 1_000.0,
            histogram.max() as f64 / 1_000.0,
            histogram.mean() / 1_000.0,
        )
    };

    let (filesystem_type, device) = get_fs_and_device(parent_dir);

    Ok(ModeResult {
        mode: mode.as_str().to_string(),
        slot_bytes: opts.slot_bytes,
        interval_ms: opts.interval_ms,
        bg_writer_mbps: opts.bg_writer_mbps,
        bg_writer_achieved_mbps,
        path: mode_path.to_string_lossy().to_string(),
        n,
        degenerate,
        reason: None,
        p50: p50_us,
        p90: p90_us,
        p99: p99_us,
        p999: p999_us,
        max: max_us,
        mean: mean_us,
        p50_us,
        p90_us,
        p99_us,
        p999_us,
        max_us,
        mean_us,
        filesystem_type,
        device,
    })
}

pub fn run_benchmark(opts: &BenchOptions) -> Result<BenchmarkReport, Box<dyn std::error::Error>> {
    validate_options(opts).map_err(|e| std::io::Error::new(std::io::ErrorKind::InvalidInput, e))?;

    let metadata = collect_metadata(&opts.base_path, opts);
    let mut modes_map = BTreeMap::new();

    for &mode in &opts.modes {
        let result = run_benchmark_for_mode(opts, mode)?;
        modes_map.insert(mode.as_str().to_string(), result);
    }

    Ok(BenchmarkReport {
        metadata,
        modes: modes_map,
    })
}

pub fn print_summary_table(report: &BenchmarkReport) {
    println!("{:=<105}", "");
    println!(
        "{:<20} {:>6} {:>10} {:>10} {:>10} {:>10} {:>10} {:>10} {:>10}",
        "Mode", "n", "p50 (µs)", "p90 (µs)", "p99 (µs)", "p999 (µs)", "max (µs)", "mean (µs)", "Degenerate"
    );
    println!("{:-<105}", "");
    for res in report.modes.values() {
        println!(
            "{:<20} {:>6} {:>10.2} {:>10.2} {:>10.2} {:>10.2} {:>10.2} {:>10.2} {:>10}",
            res.mode,
            res.n,
            res.p50_us,
            res.p90_us,
            res.p99_us,
            res.p999_us,
            res.max_us,
            res.mean_us,
            res.degenerate
        );
    }
    println!("{:=<105}", "");
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_slot_offset_math() {
        assert_eq!(slot_offset(0, 4096), 0);
        assert_eq!(slot_offset(1, 4096), 4096);
        assert_eq!(slot_offset(10, 4096), 40960);
        assert_eq!(slot_offset(0, 512), 0);
        assert_eq!(slot_offset(1, 512), 512);
        assert_eq!(slot_offset(15, 512), 7680);
    }

    #[test]
    fn test_prezero_size_math() {
        assert_eq!(prezero_size_bytes(0), 0);
        assert_eq!(prezero_size_bytes(1), 1_048_576);
        assert_eq!(prezero_size_bytes(64), 67_108_864);
        assert_eq!(prezero_size_bytes(100), 104_857_600);
    }

    #[test]
    fn test_aligned_buffer_alignment() {
        let buf_4k = AlignedBuffer::new(4096, 4096).expect("allocate 4k aligned buffer");
        assert_eq!(buf_4k.size(), 4096);
        assert_eq!(buf_4k.align(), 4096);
        let ptr_addr = buf_4k.as_ptr() as usize;
        assert_eq!(ptr_addr % 4096, 0, "Buffer address must be 4096-byte aligned");

        let buf_512 = AlignedBuffer::new(512, 4096).expect("allocate 512 buffer aligned to 4096");
        assert_eq!(buf_512.size(), 512);
        let ptr_addr_512 = buf_512.as_ptr() as usize;
        assert_eq!(ptr_addr_512 % 4096, 0, "512 buffer must be 4096-byte aligned");

        let mut buf_mut = AlignedBuffer::new(4096, 4096).unwrap();
        buf_mut.as_mut_slice()[0] = 0x42;
        buf_mut.as_mut_slice()[4095] = 0x99;
        assert_eq!(buf_mut.as_slice()[0], 0x42);
        assert_eq!(buf_mut.as_slice()[4095], 0x99);
    }

    #[cfg(not(target_os = "linux"))]
    #[test]
    fn test_new_modes_unsupported_on_macos() {
        let dir = tempfile::tempdir().expect("create tempdir");
        let base_path = dir.path().join("macos_unsupported");
        let opts = BenchOptions {
            base_path,
            records: 50,
            record_bytes: 256,
            slot_bytes: 4096,
            prealloc_mb: 1,
            interval_ms: 0,
            bg_writer_mbps: 0,
            bg_file_mb: 2048,
            min_free_gb: 0,
            keep_files: false,
            modes: vec![BenchMode::PrezeroFdatasync],
        };
        let err = run_benchmark(&opts).expect_err("new mode must return error on macOS");
        assert!(err.to_string().contains("UNSUPPORTED"));
    }

    #[test]
    fn test_circular_background_writer_wrap() {
        let dir = tempfile::tempdir().expect("create tempdir");
        let cap_mb = 1; // 1 MiB cap
        let cap_bytes = 1024 * 1024;
        let rate_mbps = 50; // 50 MB/s

        let mut bg = BackgroundWriter::start(dir.path(), rate_mbps, cap_mb)
            .expect("start background writer with 1MB cap");

        let target_written = 3 * cap_bytes;
        let start_wait = std::time::Instant::now();
        let timeout = std::time::Duration::from_secs(5);

        while bg.total_bytes_written() <= target_written {
            if start_wait.elapsed() > timeout {
                panic!(
                    "Timed out waiting for background writer to write {} bytes (wrote {} bytes)",
                    target_written,
                    bg.total_bytes_written()
                );
            }
            std::thread::sleep(std::time::Duration::from_millis(5));
        }

        let file_path = bg.file_path().to_path_buf();
        assert!(file_path.exists(), "Background writer file must exist");
        let meta = std::fs::metadata(&file_path).expect("read metadata");
        assert_eq!(
            meta.len(),
            cap_bytes,
            "Background writer file size ({}) must equal cap ({}) after circular wrap",
            meta.len(),
            cap_bytes
        );

        let total_written = bg.total_bytes_written();
        assert!(
            total_written > target_written,
            "Total written ({}) must be > 3x cap ({})",
            total_written,
            target_written
        );

        let achieved_mbps = bg.stop();
        assert!(
            achieved_mbps > 0.0,
            "Achieved MB/s must be > 0.0, got {}",
            achieved_mbps
        );
        assert!(!file_path.exists(), "File must be deleted after stop()");
    }

    #[test]
    fn test_free_space_guard_refuses_when_min_free_absurdly_high() {
        let dir = tempfile::tempdir().expect("create tempdir");
        let base_path = dir.path().join("guard_refusal");

        let opts = BenchOptions {
            base_path,
            records: 50,
            record_bytes: 256,
            slot_bytes: 4096,
            prealloc_mb: 1,
            interval_ms: 0,
            bg_writer_mbps: 0,
            bg_file_mb: 2048,
            min_free_gb: 999_999,
            keep_files: false,
            modes: vec![BenchMode::None],
        };

        let err = run_benchmark(&opts).expect_err("must refuse when min-free is set absurdly high");
        let err_msg = err.to_string();
        assert!(
            err_msg.contains("Free-space guard refused"),
            "Error message must indicate free-space guard refusal, got: {}",
            err_msg
        );
    }

    #[test]
    fn test_bg_file_mb_validation() {
        let dir = tempfile::tempdir().expect("create tempdir");
        let base_path = dir.path().join("bg_file_mb_val");

        // Cap > 4096 must be rejected
        let opts_overflow = BenchOptions {
            base_path: base_path.clone(),
            records: 50,
            record_bytes: 256,
            slot_bytes: 4096,
            prealloc_mb: 1,
            interval_ms: 0,
            bg_writer_mbps: 0,
            bg_file_mb: 4097,
            min_free_gb: 0,
            keep_files: false,
            modes: vec![BenchMode::None],
        };
        let err = run_benchmark(&opts_overflow).expect_err("must reject bg_file_mb > 4096");
        assert!(err.to_string().contains("bg-file-mb (4097) exceeds maximum allowed 4096"));

        // Cap == 0 when bg_writer_mbps > 0 must be rejected
        let opts_zero = BenchOptions {
            base_path,
            records: 50,
            record_bytes: 256,
            slot_bytes: 4096,
            prealloc_mb: 1,
            interval_ms: 0,
            bg_writer_mbps: 50,
            bg_file_mb: 0,
            min_free_gb: 0,
            keep_files: false,
            modes: vec![BenchMode::None],
        };
        let err2 = run_benchmark(&opts_zero).expect_err("must reject bg_file_mb == 0 with writer active");
        assert!(err2.to_string().contains("bg-file-mb must be greater than 0"));
    }
}
