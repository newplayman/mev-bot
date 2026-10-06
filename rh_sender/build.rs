fn main() {
    println!("cargo:rerun-if-changed=build.rs");
    if std::env::var("CARGO_FEATURE_TEST_MOCK").is_ok()
        && std::env::var("PROFILE").as_deref() == Ok("release")
    {
        panic!("feature 'test-mock' cannot be enabled in release builds");
    }
}
