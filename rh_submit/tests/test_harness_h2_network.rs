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

struct ChildGuard(Option<std::process::Child>);

impl Drop for ChildGuard {
    fn drop(&mut self) {
        if let Some(mut child) = self.0.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

pub fn parse_endpoint_ip(endpoint: &str) -> Option<std::net::IpAddr> {
    let ep = endpoint.trim();
    if ep.is_empty() || ep == "*" || ep.starts_with("*:") {
        return None;
    }

    // Handle bracketed IPv6: [2001:db8::1]:80 or [::1]:80 or [::1]
    if let Some(stripped) = ep.strip_prefix('[')
        && let Some(end_bracket) = stripped.find(']')
    {
        let ip_str = &stripped[..end_bracket];
        return ip_str.parse::<std::net::IpAddr>().ok();
    }

    // Direct IpAddr parse (no port)
    if let Ok(ip) = ep.parse::<std::net::IpAddr>() {
        return Some(ip);
    }

    // Split at last colon for IPv4 IP:PORT
    if let Some(last_colon) = ep.rfind(':') {
        let ip_part = &ep[..last_colon];
        if let Ok(ip) = ip_part.parse::<std::net::IpAddr>() {
            return Some(ip);
        }
    }

    None
}

pub fn is_strict_loopback_ip(s: &str) -> bool {
    if let Some(ip) = parse_endpoint_ip(s) {
        ip.is_loopback()
    } else {
        false
    }
}

pub fn is_socket_line_strictly_loopback(s: &str) -> bool {
    let clean = s.trim();
    if clean.is_empty() {
        return false;
    }

    // If string is from Linux proc: local=HEXIP:PORT rem=HEXIP:PORT
    if clean.starts_with("local=") {
        for part in clean.split_whitespace() {
            if let Some(val) = part.strip_prefix("local=").or_else(|| part.strip_prefix("rem="))
                && let Some(colon) = val.find(':')
            {
                let hex_ip = &val[..colon];
                if hex_ip.len() == 8
                    && let Ok(num) = u32::from_str_radix(hex_ip, 16)
                {
                    let ip = std::net::Ipv4Addr::from(u32::from_be(num));
                    if part.starts_with("rem=") && ip == std::net::Ipv4Addr::UNSPECIFIED {
                        continue;
                    }
                    if !ip.is_loopback() {
                        return false;
                    }
                }
            }
        }
        return true;
    }

    // Extract address portion after TCP or UDP from lsof line
    let addr_part = if let Some(idx) = clean.find("TCP ").or_else(|| clean.find("UDP ")) {
        &clean[idx + 4..]
    } else {
        clean
    };

    // Strip state like (LISTEN) or (ESTABLISHED)
    let addr_clean = if let Some(idx) = addr_part.find('(') {
        addr_part[..idx].trim()
    } else {
        addr_part.trim()
    };

    let endpoints: Vec<&str> = addr_clean
        .split("->")
        .map(|e| e.trim())
        .filter(|e| !e.is_empty())
        .collect();
    if endpoints.is_empty() {
        return false;
    }

    for ep in endpoints {
        match parse_endpoint_ip(ep) {
            Some(ip) => {
                if !ip.is_loopback() {
                    return false;
                }
            }
            None => {
                return false;
            }
        }
    }

    true
}

fn get_process_ip_sockets(pid: u32) -> Result<Vec<String>, String> {
    #[cfg(target_os = "macos")]
    {
        let out = std::process::Command::new("lsof")
            .arg("-nP")
            .arg("-a")
            .arg("-p")
            .arg(pid.to_string())
            .arg("-i")
            .output()
            .map_err(|e| format!("lsof command execution failed: {}", e))?;

        if let Some(code) = out.status.code() {
            if code != 0 && code != 1 {
                return Err(format!("lsof failed with unexpected exit code: {}", code));
            }
        } else {
            return Err("lsof terminated by signal".to_string());
        }

        let stdout = String::from_utf8_lossy(&out.stdout);
        let lines: Vec<String> = stdout
            .lines()
            .skip(1) // Skip header line
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty())
            .collect();
        Ok(lines)
    }
    #[cfg(target_os = "linux")]
    {
        let lsof_res = std::process::Command::new("lsof")
            .arg("-nP")
            .arg("-a")
            .arg("-p")
            .arg(pid.to_string())
            .arg("-i")
            .output();

        if let Ok(output) = lsof_res {
            if let Some(code) = output.status.code() {
                if code == 0 || code == 1 {
                    let stdout = String::from_utf8_lossy(&output.stdout);
                    let lines: Vec<String> = stdout
                        .lines()
                        .skip(1)
                        .map(|s| s.trim().to_string())
                        .filter(|s| !s.is_empty())
                        .collect();
                    return Ok(lines);
                }
            }
        }

        // Fallback on Linux: scan /proc/<pid>/fd for sockets in /proc/net/tcp, tcp6
        enumerate_linux_proc_sockets(pid)
    }
    #[cfg(not(any(target_os = "macos", target_os = "linux")))]
    {
        Err("Unsupported operating system for socket enumeration".to_string())
    }
}

#[cfg(target_os = "linux")]
fn enumerate_linux_proc_sockets(pid: u32) -> Result<Vec<String>, String> {
    let fd_dir = format!("/proc/{}/fd", pid);
    let entries = std::fs::read_dir(&fd_dir)
        .map_err(|e| format!("cannot read /proc/{}/fd: {}", pid, e))?;

    let mut results = Vec::new();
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
        return Ok(results);
    }
    let net_tcp = std::fs::read_to_string("/proc/net/tcp")
        .map_err(|e| format!("cannot read /proc/net/tcp: {}", e))?;
    let net_tcp6 = std::fs::read_to_string("/proc/net/tcp6").unwrap_or_default();

    for net_file_content in &[net_tcp, net_tcp6] {
        for line in net_file_content.lines().skip(1) {
            let parts: Vec<&str> = line.split_whitespace().collect();
            if parts.len() > 9 && inodes.contains(&parts[9].to_string()) {
                results.push(format!("local={} rem={}", parts[1], parts[2]));
            }
        }
    }
    Ok(results)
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
    if mode == "mock-live" {
        // Avoid a fixed port that may be occupied by an unrelated local tunnel.
        let listener = std::net::TcpListener::bind(("127.0.0.1", 0))
            .expect("reserve an ephemeral loopback mock RPC port");
        let mock_rpc_addr = listener.local_addr().expect("mock RPC local address");
        drop(listener);
        cmd.arg("--mock-rpc-addr").arg(mock_rpc_addr.to_string());
    }

    let child = cmd.spawn().expect("spawn harness");
    let mut guard = ChildGuard(Some(child));
    let pid = guard.0.as_ref().unwrap().id();

    // Read stdout until "rh-ctl-harness started:" line is observed
    let stdout = guard.0.as_mut().unwrap().stdout.take().expect("take child stdout");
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

    let started = rx.recv_timeout(Duration::from_secs(30)).unwrap_or(false);
    if !started {
        use std::io::Read;
        let child = guard.0.as_mut().expect("harness child");
        let status = child.try_wait().expect("check harness status");
        if status.is_none() {
            child.kill().expect("stop harness after startup timeout");
            let _ = child.wait();
        }
        let mut stderr = String::new();
        if let Some(mut pipe) = child.stderr.take() {
            let _ = pipe.read_to_string(&mut stderr);
        }
        panic!(
            "rh-ctl-harness in mode '{}' did not reach startup within 30s; status={status:?}; stderr={stderr}",
            mode
        );
    }

    // Bounded sleep to ensure any asynchronous network socket initialization would have occurred
    std::thread::sleep(Duration::from_millis(50));

    // Enumerate child's IP sockets while child is actively running
    let sockets = get_process_ip_sockets(pid)
        .expect("get_process_ip_sockets must succeed; missing lsof or unreadable /proc is a test ERROR");

    if expect_zero_ip_sockets {
        assert!(
            sockets.is_empty(),
            "Safety H2 violation: mode '{}' must have ZERO IP sockets, found: {:?}",
            mode,
            sockets
        );
    } else {
        // mock-live mode: sockets must strictly only be loopback
        for s in &sockets {
            assert!(
                is_socket_line_strictly_loopback(s),
                "Safety H2 violation: mock-live opened non-loopback IP socket: {}",
                s
            );
        }
    }

    // Clean up
    drop(guard);
    let _ = reader_handle.join();
}

#[test]
fn test_h2_loopback_ip_parsing_exact_and_negative_cases() {
    // 1. Negative case: 10.127.0.12 (contains 127, but is private non-loopback)
    assert!(!is_strict_loopback_ip("10.127.0.12"), "10.127.0.12 must NOT be loopback");
    assert!(!is_strict_loopback_ip("10.127.0.12:80"), "10.127.0.12:80 must NOT be loopback");
    let line_10 = "rh-ctl-harness 12345 user 3u IPv4 0x1 0t0 TCP 10.127.0.12:80 (LISTEN)";
    assert!(!is_socket_line_strictly_loopback(line_10), "10.127.0.12 socket line must be rejected");

    // 2. Negative case: 2001:db8::1 (contains ::1 suffix, but is documentation non-loopback)
    assert!(!is_strict_loopback_ip("2001:db8::1"), "2001:db8::1 must NOT be loopback");
    assert!(!is_strict_loopback_ip("[2001:db8::1]:80"), "[2001:db8::1]:80 must NOT be loopback");
    let line_db8 = "rh-ctl-harness 12345 user 3u IPv6 0x1 0t0 TCP [2001:db8::1]:80 (LISTEN)";
    assert!(!is_socket_line_strictly_loopback(line_db8), "2001:db8::1 socket line must be rejected");

    // 3. Positive case: 127.0.0.1
    assert!(is_strict_loopback_ip("127.0.0.1"), "127.0.0.1 must be loopback");
    assert!(is_strict_loopback_ip("127.0.0.1:8080"), "127.0.0.1:8080 must be loopback");
    let line_127 = "rh-ctl-harness 12345 user 3u IPv4 0x1 0t0 TCP 127.0.0.1:8080 (LISTEN)";
    assert!(is_socket_line_strictly_loopback(line_127), "127.0.0.1 socket line must be accepted");
    let line_conn = "rh-ctl-harness 12345 user 3u IPv4 0x1 0t0 TCP 127.0.0.1:8080->127.0.0.1:8081 (ESTABLISHED)";
    assert!(is_socket_line_strictly_loopback(line_conn), "127.0.0.1 connected socket line must be accepted");

    // 4. Positive case: ::1
    assert!(is_strict_loopback_ip("::1"), "::1 must be loopback");
    assert!(is_strict_loopback_ip("[::1]:8080"), "[::1]:8080 must be loopback");
    let line_v6 = "rh-ctl-harness 12345 user 3u IPv6 0x1 0t0 TCP [::1]:8080 (LISTEN)";
    assert!(is_socket_line_strictly_loopback(line_v6), "::1 socket line must be accepted");

    // 5. Positive case: 127.255.255.254 (valid loopback in 127.0.0.0/8)
    assert!(is_strict_loopback_ip("127.255.255.254"), "127.255.255.254 must be loopback");
    assert!(is_strict_loopback_ip("127.255.255.254:9000"), "127.255.255.254:9000 must be loopback");
    let line_edge = "rh-ctl-harness 12345 user 3u IPv4 0x1 0t0 TCP 127.255.255.254:9000 (LISTEN)";
    assert!(is_socket_line_strictly_loopback(line_edge), "127.255.255.254 socket line must be accepted");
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
