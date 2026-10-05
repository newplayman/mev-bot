use std::collections::BTreeMap;
use std::fs::{File, OpenOptions};
use std::os::unix::fs::{FileExt, OpenOptionsExt};
use std::os::unix::io::AsRawFd;
use std::path::{Path, PathBuf};
use std::time::Duration;

use hdrhistogram::Histogram;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum BenchMode {
    Fdatasync,
    Fsync,
    Odsync,
    None,
}

impl BenchMode {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Fdatasync => "fdatasync",
            Self::Fsync => "fsync",
            Self::Odsync => "odsync",
            Self::None => "none",
        }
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
            other => Err(format!(
                "Invalid mode '{}', expected one of fdatasync, fsync, odsync, none",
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
    pub prealloc_mb: u64,
    pub interval_ms: u64,
    pub modes: Vec<BenchMode>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Metadata {
    pub path: String,
    pub filesystem_type: String,
    pub device: String,
    pub record_bytes: usize,
    pub interval_ms: u64,
    pub prealloc_mb: u64,
    pub host_uname: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ModeResult {
    pub mode: String,
    pub path: String,
    pub n: u64,
    pub degenerate: bool,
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
    }
}

pub fn collect_metadata(base_path: &Path, opts: &BenchOptions) -> Metadata {
    let parent = base_path.parent().unwrap_or(Path::new("."));
    let probe_path = if base_path.exists() {
        base_path
    } else {
        parent
    };

    let filesystem_type = get_filesystem_type(probe_path);
    let device = get_device(probe_path);
    let host_uname = get_host_uname();

    Metadata {
        path: base_path.to_string_lossy().to_string(),
        filesystem_type,
        device,
        record_bytes: opts.record_bytes,
        interval_ms: opts.interval_ms,
        prealloc_mb: opts.prealloc_mb,
        host_uname,
    }
}

#[cfg(target_os = "linux")]
fn get_filesystem_type(path: &Path) -> String {
    use std::ffi::CString;
    use std::os::unix::ffi::OsStrExt;
    let cpath = match CString::new(path.as_os_str().as_bytes()) {
        Ok(c) => c,
        Err(_) => return "unknown".to_string(),
    };
    let mut stat: libc::statfs = unsafe { std::mem::zeroed() };
    let res = unsafe { libc::statfs(cpath.as_ptr(), &mut stat) };
    if res == 0 {
        format!("0x{:x}", stat.f_type)
    } else {
        "unknown".to_string()
    }
}

#[cfg(not(target_os = "linux"))]
fn get_filesystem_type(path: &Path) -> String {
    use std::ffi::CString;
    use std::os::unix::ffi::OsStrExt;
    let cpath = match CString::new(path.as_os_str().as_bytes()) {
        Ok(c) => c,
        Err(_) => return "unknown".to_string(),
    };
    let mut stat: libc::statfs = unsafe { std::mem::zeroed() };
    let res = unsafe { libc::statfs(cpath.as_ptr(), &mut stat) };
    if res == 0 {
        let name = unsafe { std::ffi::CStr::from_ptr(stat.f_fstypename.as_ptr()) };
        name.to_str().unwrap_or("unknown").to_string()
    } else {
        "unknown".to_string()
    }
}

#[cfg(target_os = "linux")]
fn get_device(path: &Path) -> String {
    let canonical = path.canonicalize().unwrap_or_else(|_| path.to_path_buf());
    let path_str = canonical.to_string_lossy();

    if let Ok(content) = std::fs::read_to_string("/proc/self/mountinfo") {
        let mut best_match: Option<(usize, String)> = None;
        for line in content.lines() {
            let parts: Vec<&str> = line.split_whitespace().collect();
            // Format: mount-id parent-id major:minor root mount-point ... - fstype mount-source super-options
            if parts.len() >= 10 {
                let mount_point = parts[4];
                if path_str.starts_with(mount_point) {
                    if let Some(sep_idx) = parts.iter().position(|&x| x == "-") {
                        if sep_idx + 2 < parts.len() {
                            let mount_source = parts[sep_idx + 2].to_string();
                            let match_len = mount_point.len();
                            if best_match.as_ref().map_or(true, |(len, _)| match_len > *len) {
                                best_match = Some((match_len, mount_source));
                            }
                        }
                    }
                }
            }
        }
        if let Some((_, dev)) = best_match {
            return dev;
        }
    }
    "unknown".to_string()
}

#[cfg(not(target_os = "linux"))]
fn get_device(path: &Path) -> String {
    use std::ffi::CString;
    use std::os::unix::ffi::OsStrExt;
    let cpath = match CString::new(path.as_os_str().as_bytes()) {
        Ok(c) => c,
        Err(_) => return "unknown".to_string(),
    };
    let mut stat: libc::statfs = unsafe { std::mem::zeroed() };
    let res = unsafe { libc::statfs(cpath.as_ptr(), &mut stat) };
    if res == 0 {
        let dev = unsafe { std::ffi::CStr::from_ptr(stat.f_mntfromname.as_ptr()) };
        dev.to_str().unwrap_or("unknown").to_string()
    } else {
        "unknown".to_string()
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

    let prealloc_bytes = opts.prealloc_mb.saturating_mul(1024 * 1024);
    let total_record_bytes = (opts.records as u64).saturating_mul(opts.record_bytes as u64);
    if total_record_bytes > prealloc_bytes {
        return Err(format!(
            "Total record bytes ({} bytes) exceeds preallocated size ({} bytes)",
            total_record_bytes, prealloc_bytes
        ));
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

    Ok(())
}

pub fn run_benchmark_for_mode(
    opts: &BenchOptions,
    mode: BenchMode,
) -> Result<ModeResult, Box<dyn std::error::Error>> {
    let mode_path = mode_file_path(&opts.base_path, mode);
    let file = open_mode_file(&mode_path, mode)?;

    let prealloc_bytes = opts.prealloc_mb * 1024 * 1024;
    preallocate_file(&file, prealloc_bytes)?;

    // Setup histogram: 1 ns to 1 hour, 3 significant digits
    let mut histogram = Histogram::<u64>::new_with_bounds(1, 3_600_000_000_000, 3)?;

    for seq in 0..opts.records {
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

    Ok(ModeResult {
        mode: mode.as_str().to_string(),
        path: mode_path.to_string_lossy().to_string(),
        n,
        degenerate,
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
    println!("{:=<90}", "");
    println!(
        "{:<11} {:>6} {:>10} {:>10} {:>10} {:>10} {:>10} {:>10} {:>10}",
        "Mode", "n", "p50 (µs)", "p90 (µs)", "p99 (µs)", "p999 (µs)", "max (µs)", "mean (µs)", "Degenerate"
    );
    println!("{:-<90}", "");
    for res in report.modes.values() {
        println!(
            "{:<11} {:>6} {:>10.2} {:>10.2} {:>10.2} {:>10.2} {:>10.2} {:>10.2} {:>10}",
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
    println!("{:=<90}", "");
}
