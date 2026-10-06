use std::ffi::CString;
use std::os::unix::ffi::OsStrExt;
use std::path::{Path, PathBuf};

/// Default flock file path matching Python engine (tools/live/live_submitter.py).
pub const DEFAULT_LIVE_STATE_FILE: &str = "/home/ubuntu/rh/live_state_v2/submitter_state.json";
pub const DEFAULT_LIVE_LOCK_PATH: &str = "/home/ubuntu/rh/live_state_v2/submitter_state.json.lock";

/// RAII handle holding flock(LOCK_EX | LOCK_NB) on `<submitter_state_file>.lock`.
/// Matches the Python convention from `tools/live/live_submitter.py`.
#[derive(Debug)]
pub struct StateFlock {
    lock_path: PathBuf,
    fd: libc::c_int,
    held: bool,
}

impl StateFlock {
    /// Acquires the lock on the default production flock path.
    pub fn acquire_default_live() -> Self {
        Self::acquire(Path::new(DEFAULT_LIVE_STATE_FILE))
    }
    /// Attempts to acquire an exclusive non-blocking lock on `<submitter_state_file>.lock`.
    pub fn acquire(submitter_state_file: &Path) -> Self {
        let lock_path = match submitter_state_file.as_os_str().to_str() {
            Some(s) => PathBuf::from(format!("{}.lock", s)),
            None => {
                let mut os = submitter_state_file.as_os_str().to_os_string();
                os.push(".lock");
                PathBuf::from(os)
            }
        };

        // Ensure parent directory exists if possible
        if let Some(parent) = lock_path.parent() {
            let _ = std::fs::create_dir_all(parent);
        }

        let c_path = match CString::new(lock_path.as_os_str().as_bytes()) {
            Ok(c) => c,
            Err(_) => {
                return Self {
                    lock_path,
                    fd: -1,
                    held: false,
                };
            }
        };

        let flags = libc::O_RDWR | libc::O_CREAT | libc::O_NOFOLLOW;
        let fd = unsafe { libc::open(c_path.as_ptr(), flags, 0o600) };
        if fd < 0 {
            return Self {
                lock_path,
                fd: -1,
                held: false,
            };
        }

        let ret = unsafe { libc::flock(fd, libc::LOCK_EX | libc::LOCK_NB) };
        if ret != 0 {
            unsafe { libc::close(fd) };
            return Self {
                lock_path,
                fd: -1,
                held: false,
            };
        }

        Self {
            lock_path,
            fd,
            held: true,
        }
    }

    /// For tests: create a mock handle with explicit held state.
    #[cfg(test)]
    pub fn mock(held: bool) -> Self {
        Self {
            lock_path: PathBuf::from("/mock/state.json.lock"),
            fd: -1,
            held,
        }
    }

    #[inline]
    pub fn is_held(&self) -> bool {
        self.held
    }

    pub fn lock_path(&self) -> &Path {
        &self.lock_path
    }
}

impl Drop for StateFlock {
    fn drop(&mut self) {
        if self.fd >= 0 {
            unsafe {
                libc::flock(self.fd, libc::LOCK_UN);
                libc::close(self.fd);
            }
            self.fd = -1;
            self.held = false;
        }
    }
}
