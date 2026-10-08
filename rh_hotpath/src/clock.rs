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

/// Parses an RFC3339 timestamp (e.g. 2026-09-28T01:53:27.546439+00:00 or 2026-09-28T01:53:27Z)
/// using chrono, strictly validating leap days, invalid dates (e.g. Feb 31), and timezones.
pub fn parse_rfc3339_timestamp(s: &str) -> Option<u64> {
    if let Ok(dt) = chrono::DateTime::parse_from_rfc3339(s) {
        return Some(dt.timestamp().max(0) as u64);
    }
    if let Ok(dt) = chrono::NaiveDateTime::parse_from_str(s, "%Y-%m-%dT%H:%M:%SZ") {
        return Some(dt.and_utc().timestamp().max(0) as u64);
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_mono_ns_advances() {
        let t1 = mono_ns();
        std::thread::sleep(std::time::Duration::from_millis(2));
        let t2 = mono_ns();
        assert!(t2 > t1, "mono_ns should advance: t1={}, t2={}", t1, t2);
    }

    #[test]
    fn test_parse_rfc3339_timestamp_strict_validation() {
        // Valid RFC3339 UTC
        assert_eq!(
            parse_rfc3339_timestamp("2026-09-28T01:53:27Z"),
            Some(1790560407)
        );
        // Valid with fractional seconds and +00:00
        assert_eq!(
            parse_rfc3339_timestamp("2026-09-28T01:53:27.546439+00:00"),
            Some(1790560407)
        );
        // Valid leap day: 2024 is a leap year
        assert!(parse_rfc3339_timestamp("2024-02-29T12:00:00Z").is_some());

        // Negative: Invalid calendar dates (e.g. Feb 31, April 31)
        assert_eq!(parse_rfc3339_timestamp("2026-02-31T00:00:00Z"), None);
        assert_eq!(parse_rfc3339_timestamp("2026-04-31T12:00:00Z"), None);

        // Negative: Non-leap year Feb 29 (2026 is not a leap year)
        assert_eq!(parse_rfc3339_timestamp("2026-02-29T00:00:00Z"), None);

        // Negative: Out-of-bounds month or day
        assert_eq!(parse_rfc3339_timestamp("2026-13-01T00:00:00Z"), None);
        assert_eq!(parse_rfc3339_timestamp("2026-00-10T00:00:00Z"), None);
        assert_eq!(parse_rfc3339_timestamp("2026-05-32T00:00:00Z"), None);

        // Negative: Missing timezone suffix (missing Z or offset)
        assert_eq!(parse_rfc3339_timestamp("2026-09-28T01:53:27"), None);
        assert_eq!(parse_rfc3339_timestamp("2026-09-28 01:53:27"), None);

        // Negative: Invalid timezone offset or invalid time components
        assert_eq!(parse_rfc3339_timestamp("2026-09-28T01:53:27+25:00"), None);
        assert_eq!(parse_rfc3339_timestamp("2026-09-28T25:00:00Z"), None);
        assert_eq!(parse_rfc3339_timestamp("not-a-timestamp"), None);
        assert_eq!(parse_rfc3339_timestamp(""), None);
    }
}
