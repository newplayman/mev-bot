//! Defense-in-depth tests (v0.4 step 5): `--build-info`, TEST_BYPASSES_COMPILED consultation and the
//! shared `assert_backdoor_build_is_offline` helper. Runs under dev, perf and release profiles; every
//! expectation is derived from the profile directory of the binary actually under test.

#[cfg(any(feature = "live", feature = "test-mock"))]
use rh_submit::{assert_backdoor_build_is_offline_with, SubmitError, SubmitMode};
use std::path::PathBuf;
use std::process::Command;

fn harness_bin() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_rh-ctl-harness"))
}

/// Profile dir name of the binary under test ("release", "debug", "perf"), from its real path.
fn profile_dir_of(bin: &std::path::Path) -> String {
    // .../target[/<triple>]/<profile>/rh-ctl-harness
    bin.parent().unwrap().file_name().unwrap().to_string_lossy().to_string()
}

fn field<'a>(json: &'a str, key: &str) -> &'a str {
    let pat = format!("\"{}\":", key);
    let i = json.find(&pat).unwrap_or_else(|| panic!("key {} missing in {}", key, json));
    let rest = &json[i + pat.len()..];
    let end = rest.find([',', '}']).unwrap();
    rest[..end].trim_matches('"')
}

#[test]
fn test_harness_build_info_matches_actual_build() {
    let bin = harness_bin();
    let out = Command::new(&bin).arg("--build-info").output().expect("run --build-info");
    assert!(out.status.success(), "--build-info must exit 0: {:?}", out.status);
    let json = String::from_utf8(out.stdout).unwrap();
    let json = json.trim();

    let dir = profile_dir_of(&bin);
    assert_eq!(field(json, "profile"), dir, "profile in build-info vs binary dir ({})", json);
    let expected_opt = if dir == "debug" { "0" } else { "3" };
    assert_eq!(field(json, "opt_level"), expected_opt, "opt_level for profile {} ({})", dir, json);
    assert_eq!(
        field(json, "test_bypasses_compiled"),
        if cfg!(feature = "test-mock") { "true" } else { "false" },
        "test_bypasses_compiled must mirror the test-mock feature ({})",
        json
    );
    assert_eq!(
        json.contains("\"test-mock\""),
        cfg!(feature = "test-mock"),
        "features list must mirror feature set ({})",
        json
    );
    assert_eq!(
        json.contains("\"live\""),
        cfg!(feature = "live"),
        "features list must mirror live feature ({})",
        json
    );
    assert_eq!(rh_submit::TEST_BYPASSES_COMPILED, cfg!(feature = "test-mock"));
}

#[test]
fn test_build_info_prints_before_touching_anything() {
    // No other required args are given; --build-info must still succeed and print exactly one line.
    let out = Command::new(harness_bin()).arg("--build-info").output().unwrap();
    assert!(out.status.success());
    let s = String::from_utf8(out.stdout).unwrap();
    assert_eq!(s.lines().count(), 1, "exactly one JSON line, got: {:?}", s);
    assert!(out.stderr.is_empty(), "no stderr noise: {:?}", String::from_utf8_lossy(&out.stderr));
}

#[test]
#[cfg(any(feature = "live", feature = "test-mock"))]
fn test_backdoor_guard_table_when_bypasses_compiled() {
    let ok = |m, eps: &[&str]| assert_backdoor_build_is_offline_with(true, m, eps).is_ok();
    // allowed: refuse / shadow / mock-live with loopback-only endpoints
    assert!(ok(SubmitMode::Refuse, &[]));
    assert!(ok(SubmitMode::Shadow, &["127.0.0.1:18545"]));
    assert!(ok(SubmitMode::MockLive, &["127.0.0.1:1", "[::1]:2", "127.5.5.5"]));
    // refused: Live mode, regardless of endpoints
    assert!(!ok(SubmitMode::Live, &[]));
    assert!(!ok(SubmitMode::Live, &["127.0.0.1:1"]));
    // refused: any non-loopback / unspecified / hostname / garbage endpoint
    for bad in ["8.8.8.8:443", "0.0.0.0:80", "192.0.2.1:9", "[2001:db8::1]:80", "localhost:80", "example.com", "", "nonsense"] {
        let r = assert_backdoor_build_is_offline_with(true, SubmitMode::MockLive, &["127.0.0.1:1", bad]);
        assert!(
            matches!(r, Err(SubmitError::BackdoorBuildNotOffline(_))),
            "endpoint {:?} must be refused, got {:?}",
            bad,
            r
        );
    }
}

#[test]
#[cfg(any(feature = "live", feature = "test-mock"))]
fn test_backdoor_guard_is_noop_when_no_bypasses_compiled() {
    // A normal (production) build imposes no restriction here; the Live gate lives in Submitter::new.
    assert!(assert_backdoor_build_is_offline_with(false, SubmitMode::Live, &["8.8.8.8:443"]).is_ok());
}

#[test]
#[cfg(any(feature = "live", feature = "test-mock"))]
fn test_public_guard_follows_compiled_flag() {
    // The un-injected public entry point must agree with the injected one for THIS build.
    let a = rh_submit::assert_backdoor_build_is_offline(SubmitMode::Live, &["8.8.8.8:443"]);
    assert_eq!(a.is_err(), rh_submit::TEST_BYPASSES_COMPILED, "Live+public IP refused iff bypasses compiled");
}
