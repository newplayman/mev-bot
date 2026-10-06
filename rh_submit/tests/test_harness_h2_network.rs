//! Test H2 Safety Requirement:
//! In refuse/shadow AND mock-live modes the harness must NOT open any connection to the
//! real sequencer (no pre-warm, no eth_chainId keepalive): construct the Sender only against
//! the in-process loopback mock (mock-live) or not at all (refuse/shadow).
//! Add a runtime assertion + test that no socket to a non-loopback address is ever opened by the harness.

use regex::Regex;
use std::fs;
use std::os::unix::fs::PermissionsExt;
use std::path::Path;
use std::time::Duration;

#[test]
fn test_h2_source_scan_harness_no_real_sequencer_constructor() {
    let harness_src = Path::new("src/bin/rh_ctl_harness.rs");
    let content = fs::read_to_string(harness_src).expect("read rh_ctl_harness.rs");

    // 1. Assert Sender::new is strictly absent in the harness (whitespace-tolerant regex)
    let re_sender_new = Regex::new(r"Sender\s*::\s*new\s*\(").unwrap();
    assert!(
        !re_sender_new.is_match(&content),
        "CRITICAL SAFETY VIOLATION: Sender::new(..) constructor must NEVER be called by rh-ctl-harness"
    );

    // 2. Assert real sequencer domain string is not present in the harness
    assert!(
        !content.contains("sequencer.mainnet.chain.robinhood.com"),
        "CRITICAL SAFETY VIOLATION: real sequencer hostname string must not be present in rh-ctl-harness"
    );

    // 3. Assert default sequencer port 443 is not hardcoded for real connection
    let re_port_443 = Regex::new(r"port\s*:\s*443\b").unwrap();
    assert!(
        !re_port_443.is_match(&content),
        "CRITICAL SAFETY VIOLATION: port 443 real sequencer connection must not be configured"
    );

    // 4. Assert refuse and shadow branches do NOT call Sender::new or new_test_mock
    let re_refuse_to_mocklive = Regex::new(
        r"(?s)match\s+cli\.mode\s*\{.*?(HarnessMode::(?:Shadow|Refuse).*?)HarnessMode::MockLive"
    ).unwrap();
    let cap = re_refuse_to_mocklive
        .captures(&content)
        .expect("Must find Refuse/Shadow block before MockLive in match cli.mode");
    let refuse_shadow_block = &cap[1];
    let re_branch_backdoor = Regex::new(r"\b(?:Sender\s*::\s*new|new_test_mock|Sender\s*::\s*new_test_mock)\b").unwrap();
    assert!(
        !re_branch_backdoor.is_match(refuse_shadow_block),
        "CRITICAL SAFETY VIOLATION: Refuse/Shadow branch must not construct Sender or call new_test_mock:\n{}",
        refuse_shadow_block
    );
}

fn get_process_ip_sockets(pid: u32) -> Vec<String> {
    #[cfg(target_os = "macos")]
    {
        let out = std::process::Command::new("lsof")
            .arg("-nP")
            .arg("-a")
            .arg("-p")
            .arg(pid.to_string())
            .arg("-i")
            .output();
        if let Ok(output) = out {
            let stdout = String::from_utf8_lossy(&output.stdout);
            return stdout
                .lines()
                .skip(1) // Skip header line
                .map(|s| s.trim().to_string())
                .filter(|s| !s.is_empty())
                .collect();
        }
        Vec::new()
    }
    #[cfg(target_os = "linux")]
    {
        if let Ok(output) = std::process::Command::new("lsof")
            .arg("-nP")
            .arg("-a")
            .arg("-p")
            .arg(pid.to_string())
            .arg("-i")
            .output()
        {
            let stdout = String::from_utf8_lossy(&output.stdout);
            let lines: Vec<String> = stdout
                .lines()
                .skip(1)
                .map(|s| s.trim().to_string())
                .filter(|s| !s.is_empty())
                .collect();
            if !lines.is_empty() || output.status.success() {
                return lines;
            }
        }
        // Fallback on Linux: scan /proc/<pid>/fd for sockets in /proc/net/tcp, tcp6
        enumerate_linux_proc_sockets(pid)
    }
    #[cfg(not(any(target_os = "macos", target_os = "linux")))]
    {
        Vec::new()
    }
}

#[cfg(target_os = "linux")]
fn enumerate_linux_proc_sockets(pid: u32) -> Vec<String> {
    let mut results = Vec::new();
    let fd_dir = format!("/proc/{}/fd", pid);
    let Ok(entries) = std::fs::read_dir(fd_dir) else {
        return results;
    };
    let mut inodes = Vec::new();
    for entry in entries.flatten() {
        if let Ok(target) = std::fs::read_link(entry.path()) {
            let target_str = target.to_string_lossy();
            if let Some(rest) = target_str.strip_prefix("socket:[") {
                if let Some(inode) = rest.strip_suffix(']') {
                    inodes.push(inode.to_string());
                }
            }
        }
    }
    if inodes.is_empty() {
        return results;
    }
    for net_file in &["/proc/net/tcp", "/proc/net/tcp6"] {
        if let Ok(content) = std::fs::read_to_string(net_file) {
            for line in content.lines().skip(1) {
                let parts: Vec<&str> = line.split_whitespace().collect();
                if parts.len() > 9 && inodes.contains(&parts[9].to_string()) {
                    results.push(format!("local={} rem={}", parts[1], parts[2]));
                }
            }
        }
    }
    results
}

fn assert_child_started_and_check_sockets(
    harness_bin: &str,
    mode: &str,
    expect_zero_ip_sockets: bool,
) {
    let temp = tempfile::tempdir().unwrap();
    // 0700 permissions on tempdir (H1 & Server verify_parent_dir requirement)
    std::fs::set_permissions(temp.path(), std::fs::Permissions::from_mode(0o700)).unwrap();

    let sock = temp.path().join("ctl.sock");
    let state = temp.path().join("state");
    std::fs::create_dir_all(&state).unwrap();
    std::fs::set_permissions(&state, std::fs::Permissions::from_mode(0o700)).unwrap();

    let mut cmd = std::process::Command::new(harness_bin);
    cmd.arg("--ctl-sock")
        .arg(&sock)
        .arg("--state-dir")
        .arg(&state)
        .arg("--mode")
        .arg(mode)
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped());

    let mut child = cmd.spawn().expect("spawn harness");
    let pid = child.id();

    // Read stdout until "rh-ctl-harness started:" line is observed
    let stdout = child.stdout.take().expect("take child stdout");
    let (tx, rx) = std::sync::mpsc::channel();
    let reader_handle = std::thread::spawn(move || {
        use std::io::BufRead;
        let reader = std::io::BufReader::new(stdout);
        let mut started_seen = false;
        for line in reader.lines() {
            if let Ok(l) = line {
                if l.contains("rh-ctl-harness started:") {
                    let _ = tx.send(true);
                    started_seen = true;
                    break;
                }
            } else {
                break;
            }
        }
        started_seen
    });

    let started = rx.recv_timeout(Duration::from_secs(5)).unwrap_or(false);
    assert!(
        started,
        "rh-ctl-harness in mode '{}' must reach 'rh-ctl-harness started:' line within 5s",
        mode
    );

    // Bounded sleep to ensure any asynchronous network socket initialization would have occurred
    std::thread::sleep(Duration::from_millis(50));

    // Enumerate child's IP sockets while child is actively running
    let sockets = get_process_ip_sockets(pid);

    if expect_zero_ip_sockets {
        assert!(
            sockets.is_empty(),
            "Safety H2 violation: mode '{}' must have ZERO IP sockets, found: {:?}",
            mode,
            sockets
        );
    } else {
        // mock-live mode: sockets must strictly only be loopback (127.0.0.1 or ::1)
        for s in &sockets {
            let is_loopback = s.contains("127.0.0.1") || s.contains("::1") || s.contains("localhost");
            assert!(
                is_loopback,
                "Safety H2 violation: mock-live opened non-loopback IP socket: {}",
                s
            );
        }
    }

    // Terminate child cleanly
    let _ = child.kill();
    let _ = child.wait();
    let _ = reader_handle.join();
}

#[test]
fn test_h2_refuse_mode_harness_zero_network_sockets_opened() {
    let harness_bin = env!("CARGO_BIN_EXE_rh-ctl-harness");
    assert_child_started_and_check_sockets(harness_bin, "refuse", true);
}

#[test]
fn test_h2_shadow_mode_harness_zero_network_sockets_opened() {
    let harness_bin = env!("CARGO_BIN_EXE_rh-ctl-harness");
    assert_child_started_and_check_sockets(harness_bin, "shadow", true);
}

#[test]
#[cfg(feature = "test-mock")]
fn test_h2_mock_live_mode_harness_loopback_sockets_only() {
    let harness_bin = env!("CARGO_BIN_EXE_rh-ctl-harness");
    assert_child_started_and_check_sockets(harness_bin, "mock-live", false);
}
