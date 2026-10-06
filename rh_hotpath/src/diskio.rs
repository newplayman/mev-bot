//! Small safe wrappers around Linux disk-write-out hints (D8, spec v0.4).
//!
//! `rh-engine` forbids `unsafe_code`, so the single `sync_file_range` syscall lives here.
//! On non-Linux targets the function is a no-op (returns `Ok(())`).

use std::fs::File;

/// Initiates write-out of the dirty pages of `file` WITHOUT committing metadata and without waiting
/// for the journal (`SYNC_FILE_RANGE_WRITE | SYNC_FILE_RANGE_WAIT_BEFORE`). It is meant for the aux
/// diag writer thread only, to batch write-out so it never competes with journal `fdatasync`.
pub fn sync_file_range_write(file: &File) -> std::io::Result<()> {
    #[cfg(target_os = "linux")]
    {
        use std::os::unix::io::AsRawFd;
        let fd = file.as_raw_fd();
        // SAFETY: fd is a valid open descriptor owned by `file` for the duration of the call;
        // offset 0 / nbytes 0 means "to end of file"; the call has no memory-safety implications.
        let rc = unsafe {
            libc::sync_file_range(
                fd,
                0,
                0,
                libc::SYNC_FILE_RANGE_WRITE | libc::SYNC_FILE_RANGE_WAIT_BEFORE,
            )
        };
        if rc == 0 {
            Ok(())
        } else {
            Err(std::io::Error::last_os_error())
        }
    }
    #[cfg(not(target_os = "linux"))]
    {
        let _ = file;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;

    #[test]
    fn test_sync_file_range_write_ok_on_regular_file() {
        let dir = tempfile::tempdir().unwrap();
        let mut f = File::create(dir.path().join("x.bin")).unwrap();
        f.write_all(&[7u8; 4096]).unwrap();
        assert!(sync_file_range_write(&f).is_ok());
    }
}
