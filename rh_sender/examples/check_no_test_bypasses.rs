#![allow(clippy::assertions_on_constants)]

use rh_sender::TEST_BYPASSES_COMPILED;

fn main() {
    assert!(
        !TEST_BYPASSES_COMPILED,
        "CRITICAL SAFETY VIOLATION: TEST_BYPASSES_COMPILED is true in non-test binary!"
    );
    println!("VERIFY_NON_TEST_BUILD: TEST_BYPASSES_COMPILED = {}", TEST_BYPASSES_COMPILED);
}
