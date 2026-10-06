//! Test H1 Safety Requirement:
//! rh-ctl-harness must refuse at startup ANY path argument (--ctl-sock, --state-dir, --kill-file,
//! journal/flock/trace files, --synthetic-orders) whose realpath (or realpath of its existing
//! parent for not-yet-existing files) is /home/ubuntu/rh or under it;
//! never chmod/create anything there.

use rh_submit::path_safety::{
    is_path_forbidden, set_forbidden_prefixes_for_test, verify_paths_safe, DEFAULT_FORBIDDEN_PREFIX,
};
use std::fs;
use std::os::unix::fs::PermissionsExt;
use std::path::Path;
use std::process::Command;

#[test]
fn test_h1_path_safety_direct_unit() {
    let temp_root = tempfile::tempdir().unwrap();
    let sim_forbidden_dir = temp_root.path().join("simulated_rh_home");
    fs::create_dir_all(&sim_forbidden_dir).unwrap();
    // Record initial permissions
    let orig_perms = fs::metadata(&sim_forbidden_dir).unwrap().permissions().mode();

    // Configure forbidden prefix
    set_forbidden_prefixes_for_test(Some(vec![sim_forbidden_dir.clone()]));

    // 1. Direct path equal to forbidden dir
    assert!(is_path_forbidden(&sim_forbidden_dir));

    // 2. Existing sub-paths
    let sub_dir = sim_forbidden_dir.join("live_state_v2");
    fs::create_dir_all(&sub_dir).unwrap();
    assert!(is_path_forbidden(&sub_dir));

    // 3. Not-yet-existing files under forbidden dir
    let non_existent_sock = sim_forbidden_dir.join("ctl.sock");
    assert!(!non_existent_sock.exists());
    assert!(is_path_forbidden(&non_existent_sock));

    let deep_non_existent = sim_forbidden_dir.join("a").join("b").join("c.bin");
    assert!(is_path_forbidden(&deep_non_existent));

    // 4. Safe paths outside forbidden dir
    let safe_dir = temp_root.path().join("safe_test_dir");
    fs::create_dir_all(&safe_dir).unwrap();
    let safe_sock = safe_dir.join("ctl.sock");
    let safe_kill = safe_dir.join("LIVE_STOP");
    assert!(!is_path_forbidden(&safe_dir));
    assert!(!is_path_forbidden(&safe_sock));
    assert!(verify_paths_safe(&safe_sock, &safe_dir, &safe_kill, None).is_ok());

    // 5. verify_paths_safe rejects when any path is inside forbidden prefix
    assert!(verify_paths_safe(&non_existent_sock, &safe_dir, &safe_kill, None).is_err());
    assert!(verify_paths_safe(&safe_sock, &sim_forbidden_dir, &safe_kill, None).is_err());
    assert!(verify_paths_safe(&safe_sock, &safe_dir, &deep_non_existent, None).is_err());

    let synthetic_in_forbidden = sim_forbidden_dir.join("orders.jsonl");
    assert!(verify_paths_safe(
        &safe_sock,
        &safe_dir,
        &safe_kill,
        Some(&synthetic_in_forbidden)
    )
    .is_err());

    // 6. Production default prefix /home/ubuntu/rh
    set_forbidden_prefixes_for_test(None);
    assert!(is_path_forbidden(Path::new(DEFAULT_FORBIDDEN_PREFIX)));
    assert!(is_path_forbidden(Path::new("/home/ubuntu/rh/live_state_v2")));
    assert!(is_path_forbidden(Path::new("/home/ubuntu/rh/ctl.sock")));
    assert!(is_path_forbidden(Path::new(
        "/home/ubuntu/rh/live_state_v2/submitter_state.json.lock"
    )));
    // Sub-path string boundary check (should not match /home/ubuntu/rh_other)
    assert!(!is_path_forbidden(Path::new("/home/ubuntu/rh_other")));

    // 7. Verify simulated forbidden directory was NEVER chmodded or mutated
    let after_perms = fs::metadata(&sim_forbidden_dir).unwrap().permissions().mode();
    assert_eq!(
        orig_perms, after_perms,
        "Directory permissions must remain unchanged"
    );
}

#[test]
fn test_h1_harness_binary_refuses_forbidden_paths_at_startup() {
    let harness_bin = env!("CARGO_BIN_EXE_rh-ctl-harness");

    // 1. Refuse /home/ubuntu/rh directly
    let output = Command::new(harness_bin)
        .arg("--ctl-sock")
        .arg("/home/ubuntu/rh/ctl.sock")
        .arg("--state-dir")
        .arg("/tmp/rh_test_state")
        .arg("--mode")
        .arg("refuse")
        .output()
        .expect("run harness");

    assert!(
        !output.status.success(),
        "Harness must fail-closed when ctl-sock is in /home/ubuntu/rh"
    );
    let stderr = String::from_utf8_lossy(&output.stderr);
    assert!(
        stderr.contains("forbidden production directory /home/ubuntu/rh")
            || stderr.contains("Safety H1"),
        "Error message must specify Safety H1 refusal: {}",
        stderr
    );

    // 2. Refuse state-dir in /home/ubuntu/rh
    let output2 = Command::new(harness_bin)
        .arg("--ctl-sock")
        .arg("/tmp/safe/ctl.sock")
        .arg("--state-dir")
        .arg("/home/ubuntu/rh/live_state_v2")
        .arg("--mode")
        .arg("refuse")
        .output()
        .expect("run harness");

    assert!(
        !output2.status.success(),
        "Harness must fail-closed when state-dir is in /home/ubuntu/rh"
    );
    let stderr2 = String::from_utf8_lossy(&output2.stderr);
    assert!(
        stderr2.contains("forbidden production directory /home/ubuntu/rh")
            || stderr2.contains("Safety H1"),
        "Error message must specify Safety H1 refusal: {}",
        stderr2
    );

    // 3. Refuse synthetic-orders in /home/ubuntu/rh
    let output3 = Command::new(harness_bin)
        .arg("--ctl-sock")
        .arg("/tmp/safe/ctl.sock")
        .arg("--state-dir")
        .arg("/tmp/safe/state")
        .arg("--mode")
        .arg("refuse")
        .arg("--synthetic-orders")
        .arg("/home/ubuntu/rh/orders.jsonl")
        .output()
        .expect("run harness");

    assert!(
        !output3.status.success(),
        "Harness must fail-closed when synthetic-orders is in /home/ubuntu/rh"
    );
    let stderr3 = String::from_utf8_lossy(&output3.stderr);
    assert!(
        stderr3.contains("forbidden production directory /home/ubuntu/rh")
            || stderr3.contains("Safety H1"),
        "Error message must specify Safety H1 refusal: {}",
        stderr3
    );
}
