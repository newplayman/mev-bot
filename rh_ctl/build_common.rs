// Shared build-script helpers (v0.4 defense-in-depth, M1).
// Included via `include!` by rh_ctl/build.rs, rh_sender/build.rs and rh_submit/build.rs so all
// crates apply the SAME guards. This file is not a crate target.

/// Directory name of the cargo profile output dir ("release", "debug", "perf", ...), derived
/// from OUT_DIR = <target>[/<triple>]/<profile>/build/<pkg>-<hash>/out.
#[allow(dead_code)]
fn rh_profile_dir() -> String {
    let out = std::env::var("OUT_DIR").unwrap_or_default();
    let p = std::path::Path::new(&out);
    p.ancestors()
        .nth(3)
        .and_then(|a| a.file_name())
        .map(|s| s.to_string_lossy().to_string())
        .unwrap_or_else(|| "unknown".to_string())
}

/// Exports RH_BUILD_PROFILE (profile dir name) and RH_BUILD_OPT_LEVEL to the crate being built,
/// for `--build-info`.
#[allow(dead_code)]
fn rh_emit_build_env() {
    println!("cargo:rustc-env=RH_BUILD_PROFILE={}", rh_profile_dir());
    println!(
        "cargo:rustc-env=RH_BUILD_OPT_LEVEL={}",
        std::env::var("OPT_LEVEL").unwrap_or_else(|_| "unknown".to_string())
    );
    println!("cargo:rerun-if-env-changed=RH_ALLOW_PERF_TEST_BUILD");
}

/// Refuses test-only features in release builds (PROFILE=release or profile dir "release"), and in
/// perf builds unless RH_ALLOW_PERF_TEST_BUILD=1 is set explicitly.
/// `features`: (CARGO_FEATURE_* env var name, feature name).
#[allow(dead_code)]
fn rh_guard_test_features(features: &[(&str, &str)]) {
    let profile = std::env::var("PROFILE").unwrap_or_default();
    let dir = rh_profile_dir();
    let out = std::env::var("OUT_DIR").unwrap_or_default();
    if std::env::var("CARGO_FEATURE_LIVE").is_ok() {
        let is_perf = dir == "perf" || out.contains("/perf/");
        if is_perf {
            panic!("feature 'live' cannot be enabled in perf builds");
        }
        for (env_name, feat) in features {
            if std::env::var(env_name).is_ok() {
                panic!("feature 'live' is mutually exclusive with '{}'", feat);
            }
        }
        if std::env::var("CARGO_FEATURE_TEST_HELPERS").is_ok() {
            panic!("feature 'live' is mutually exclusive with 'test-helpers'");
        }
    }
    for (env_name, feat) in features {
        if std::env::var(env_name).is_err() {
            continue;
        }
        if profile == "release" || dir == "release" {
            panic!("feature '{}' cannot be enabled in release builds", feat);
        }
        let is_perf = dir == "perf" || out.contains("/perf/");
        if is_perf && std::env::var("RH_ALLOW_PERF_TEST_BUILD").as_deref() != Ok("1") {
            panic!(
                "feature '{}' in a perf-profile build requires explicit RH_ALLOW_PERF_TEST_BUILD=1 \
                 (perf artifacts must never be deployed; see ops/hotpath/preflight_release.sh)",
                feat
            );
        }
    }
}
