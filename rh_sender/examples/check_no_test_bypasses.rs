#![allow(clippy::assertions_on_constants)]

use rh_sender::TEST_BYPASSES_COMPILED;

fn main() {
    rh_ctl::build_info::handle_build_info_flag(
        "check_no_test_bypasses",
        env!("CARGO_PKG_VERSION"),
        env!("RH_BUILD_PROFILE"),
        env!("RH_BUILD_OPT_LEVEL"),
        TEST_BYPASSES_COMPILED,
        &[
            #[cfg(feature = "test-mock")]
            "test-mock",
        ],
    );
    assert!(
        !TEST_BYPASSES_COMPILED,
        "CRITICAL SAFETY VIOLATION: TEST_BYPASSES_COMPILED is true in non-test binary!"
    );
    println!("VERIFY_NON_TEST_BUILD: TEST_BYPASSES_COMPILED = {}", TEST_BYPASSES_COMPILED);
}
