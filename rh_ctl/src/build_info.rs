//! `--build-info` support shared by every rh-hotpath binary (v0.4 defense-in-depth).
//!
//! Each binary passes ITS OWN crate's compile-time values (profile/opt-level captured by that
//! crate's build.rs via `rustc-env`), so the report describes the artifact itself, not rh_ctl.

/// True when test-only bypasses of the rh_ctl crate are compiled in.
pub const TEST_BYPASSES_COMPILED: bool = cfg!(any(test, feature = "test-helpers"));

/// Renders the single-line JSON build report. Format is stable and parsed (without a JSON
/// library) by ops/hotpath/preflight_release.sh, so keep: no spaces, fixed key order.
pub fn render_json(
    bin: &str,
    version: &str,
    profile: &str,
    opt_level: &str,
    test_bypasses_compiled: bool,
    features: &[&str],
) -> String {
    let feats: Vec<String> = features.iter().map(|f| format!("\"{}\"", f)).collect();
    format!(
        "{{\"bin\":\"{}\",\"version\":\"{}\",\"profile\":\"{}\",\"opt_level\":\"{}\",\"test_bypasses_compiled\":{},\"features\":[{}]}}",
        bin,
        version,
        profile,
        opt_level,
        test_bypasses_compiled,
        feats.join(",")
    )
}

/// If `--build-info` is present in the process args, prints the JSON and exits 0.
/// Call this FIRST in `main`, before any socket / file / state is touched.
pub fn handle_build_info_flag(
    bin: &str,
    version: &str,
    profile: &str,
    opt_level: &str,
    test_bypasses_compiled: bool,
    features: &[&str],
) {
    if std::env::args().skip(1).any(|a| a == "--build-info") {
        println!(
            "{}",
            render_json(bin, version, profile, opt_level, test_bypasses_compiled, features)
        );
        std::process::exit(0);
    }
}
