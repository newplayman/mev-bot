unsafe extern "C" {
    fn getppid() -> i32;
}

fn main() {
    println!("cargo:rerun-if-changed=build.rs");
    if std::env::var("CARGO_FEATURE_TEST_MOCK").is_ok()
        && std::env::var("PROFILE").as_deref() == Ok("release")
    {
        // Detect if this is `cargo test` vs `cargo build`
        let mut pid = unsafe { getppid() };
        let mut is_cargo_test = false;
        for _ in 0..10 {
            if pid <= 1 {
                break;
            }
            if let Ok(out) = std::process::Command::new("ps")
                .arg("-o")
                .arg("ppid=,command=")
                .arg("-p")
                .arg(pid.to_string())
                .output()
            {
                let s = String::from_utf8_lossy(&out.stdout);
                let parts: Vec<&str> = s.split_whitespace().collect();
                if parts.is_empty() {
                    break;
                }
                if parts.len() > 2
                    && parts[1].ends_with("cargo")
                    && (parts[2] == "test" || parts[1..].contains(&"test"))
                {
                    is_cargo_test = true;
                    break;
                }
                if let Ok(next_pid) = parts[0].parse::<i32>() {
                    pid = next_pid;
                } else {
                    break;
                }
            } else {
                break;
            }
        }
        if !is_cargo_test {
            panic!("feature 'test-mock' cannot be enabled in non-test release builds");
        }
    }
}
