include!("../rh_ctl/build_common.rs");

fn main() {
    println!("cargo:rerun-if-changed=build.rs");
    println!("cargo:rerun-if-changed=../rh_ctl/build_common.rs");
    rh_emit_build_env();
    rh_guard_test_features(&[
        ("CARGO_FEATURE_TEST_MOCK", "test-mock"),
    ]);
}
