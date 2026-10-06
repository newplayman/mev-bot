mod common;

use common::{create_test_signer, TestEnv};
use rh_sender::types::LiveKeys;
use rh_submit::{SubmitError, SubmitMode, Submitter};
use std::sync::Arc;
// test-mock only: the harness must exit non-zero BEFORE creating any socket when an endpoint is not loopback.
use std::os::unix::fs::PermissionsExt;
use std::process::Command;

#[test]
fn test_harness_refuses_non_loopback_endpoint_before_any_socket() {
    let tmp = tempfile::tempdir().unwrap();
    let run = tmp.path().join("run");
    let state = tmp.path().join("state");
    std::fs::create_dir_all(&run).unwrap();
    std::fs::set_permissions(&run, std::fs::Permissions::from_mode(0o700)).unwrap();
    let sock = run.join("ctl.sock");

    let out = Command::new(env!("CARGO_BIN_EXE_rh-ctl-harness"))
        .arg("--ctl-sock").arg(&sock)
        .arg("--state-dir").arg(&state)
        .arg("--mode").arg("mock-live")
        .arg("--mock-rpc-addr").arg("192.0.2.1:18545")
        .output()
        .expect("spawn harness");
    // Refused either by CLI parsing (exit 1, "must be loopback") or by the shared
    // assert_backdoor_build_is_offline startup guard (exit 2, "non-loopback"): both are pre-socket.
    let code = out.status.code();
    assert!(matches!(code, Some(1) | Some(2)), "must exit non-zero (1|2), got {:?}", code);
    let stderr = String::from_utf8_lossy(&out.stderr);
    assert!(
        stderr.contains("loopback"),
        "stderr must name the reason: {}",
        stderr
    );
    assert!(!sock.exists(), "no control socket may be created");
    assert!(!state.exists(), "no state dir may be created before the guard");
}

#[test]
fn test_harness_accepts_loopback_mock_rpc_addr_guard_passes() {
    // Guard passes for a loopback addr: the harness proceeds past it (we only check it does not exit 2
    // immediately; terminate it right after the socket appears).
    let tmp = tempfile::tempdir().unwrap();
    let run = tmp.path().join("run");
    let state = tmp.path().join("state");
    std::fs::create_dir_all(&run).unwrap();
    std::fs::set_permissions(&run, std::fs::Permissions::from_mode(0o700)).unwrap();
    let sock = run.join("ctl.sock");
    let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let port = l.local_addr().unwrap().port();
    drop(l);
    let mut child = Command::new(env!("CARGO_BIN_EXE_rh-ctl-harness"))
        .arg("--ctl-sock").arg(&sock)
        .arg("--state-dir").arg(&state)
        .arg("--mode").arg("mock-live")
        .arg("--mock-rpc-addr").arg(format!("127.0.0.1:{}", port))
        .spawn()
        .unwrap();
    let t0 = std::time::Instant::now();
    while !sock.exists() {
        if let Some(st) = child.try_wait().unwrap() {
            panic!("harness exited early with {:?} although endpoint is loopback", st);
        }
        if t0.elapsed() > std::time::Duration::from_secs(60) {
            let _ = child.kill();
            panic!("socket not created");
        }
        std::thread::sleep(std::time::Duration::from_millis(20));
    }
    let _ = child.kill();
    let _ = child.wait();
}

#[test]
fn test_submitter_new_live_refused_when_bypasses_compiled() {
    // test-mock => TEST_BYPASSES_COMPILED == true => Submitter::new(Live) must refuse FIRST,
    // even with valid-looking keys and cli_confirmed.
    const { assert!(rh_submit::TEST_BYPASSES_COMPILED) };
    let env = TestEnv::new(0);
    let r = Submitter::new(
        env.gate.clone(),
        Arc::new(create_test_signer()),
        None,
        env.block_clock.clone(),
        Some(LiveKeys::new_test_token()),
        true,
        SubmitMode::Live,
    );
    assert!(matches!(r, Err(SubmitError::TestBypassesCompiled)), "got {:?}", r.err());
}
