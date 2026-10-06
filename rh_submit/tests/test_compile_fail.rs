#[test]
fn test_permit_compile_fail_safety() {
    let t = trybuild::TestCases::new();
    t.compile_fail("tests/compile_fail/01_construct_permit_outside_crate.rs");
    t.compile_fail("tests/compile_fail/02_flip_committed.rs");
    t.compile_fail("tests/compile_fail/03_send_raw_without_permit.rs");
    t.compile_fail("tests/compile_fail/04_external_access_prewarmed_connection.rs");
}
