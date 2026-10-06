use std::time::Duration;

#[inline(always)]
pub fn mono_ns() -> u64 {
    #[cfg(unix)]
    {
        let mut ts = libc::timespec {
            tv_sec: 0,
            tv_nsec: 0,
        };
        unsafe {
            libc::clock_gettime(libc::CLOCK_MONOTONIC, &mut ts);
        }
        (ts.tv_sec as u64) * 1_000_000_000 + (ts.tv_nsec as u64)
    }
    #[cfg(not(unix))]
    {
        use std::time::Instant;
        static START: std::sync::OnceLock<Instant> = std::sync::OnceLock::new();
        let start = START.get_or_init(Instant::now);
        start.elapsed().as_nanos() as u64
    }
}

pub fn now_utc_rfc3339() -> String {
    chrono::Utc::now().to_rfc3339()
}

/// Waits until `target_ns` (monotonic).
/// Uses coarse sleep for the bulk of the duration, and busy-spins
/// for the final ~200 microseconds to minimize jitter on the trigger path.
pub fn spin_until(target_ns: u64) {
    const SPIN_THRESHOLD_NS: u64 = 200_000; // 200 µs
    const SLEEP_GUARD_NS: u64 = 300_000; // 300 µs

    loop {
        let now = mono_ns();
        if now >= target_ns {
            break;
        }
        let diff = target_ns - now;
        if diff > SLEEP_GUARD_NS {
            let sleep_ns = diff - SPIN_THRESHOLD_NS;
            std::thread::sleep(Duration::from_nanos(sleep_ns));
        } else {
            std::hint::spin_loop();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_mono_ns_increases() {
        let t1 = mono_ns();
        std::thread::sleep(Duration::from_millis(1));
        let t2 = mono_ns();
        assert!(t2 > t1);
    }

    #[test]
    fn test_spin_until() {
        let start = mono_ns();
        let target = start + 500_000; // 0.5 ms
        spin_until(target);
        let end = mono_ns();
        assert!(end >= target);
        assert!(end - target < 2_000_000); // within 2 ms margin
    }
}
