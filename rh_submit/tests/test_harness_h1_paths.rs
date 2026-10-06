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
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::Mutex;

static TEST_MUTEX: Mutex<()> = Mutex::new(());

#[test]
fn test_h1_path_safety_direct_unit() {
    let _guard = TEST_MUTEX.lock().unwrap();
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
    let _guard = TEST_MUTEX.lock().unwrap();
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

    // 4. Refuse ParentDir '..' component attempting traversal into forbidden prefix
    let output4 = Command::new(harness_bin)
        .arg("--ctl-sock")
        .arg("/tmp/safe/ctl.sock")
        .arg("--state-dir")
        .arg("/tmp/nx/../../home/ubuntu/rh/live_state_v2")
        .arg("--mode")
        .arg("refuse")
        .output()
        .expect("run harness");

    assert!(
        !output4.status.success(),
        "Harness must fail-closed when state-dir has '..' traversal"
    );
    let stderr4 = String::from_utf8_lossy(&output4.stderr);
    assert!(
        stderr4.contains("contains parent directory component '..' which is strictly forbidden (Safety H1)"),
        "Error message must specify exact ParentDir '..' refusal: {}",
        stderr4
    );

    // 5. Refuse link/../F/x at startup in binary
    let temp_root = tempfile::tempdir().unwrap();
    let link_to_root = temp_root.path().join("link_to_root");
    std::os::unix::fs::symlink("/", &link_to_root).unwrap();
    let link_dotdot_forbidden = link_to_root.join("../home/ubuntu/rh/live_state_v2");

    let output5 = Command::new(harness_bin)
        .arg("--ctl-sock")
        .arg("/tmp/safe/ctl.sock")
        .arg("--state-dir")
        .arg(&link_dotdot_forbidden)
        .arg("--mode")
        .arg("refuse")
        .output()
        .expect("run harness");

    assert!(
        !output5.status.success(),
        "Harness must fail-closed when path has link/../F/x"
    );
    let stderr5 = String::from_utf8_lossy(&output5.stderr);
    assert!(
        stderr5.contains("contains parent directory component '..' which is strictly forbidden (Safety H1)"),
        "Error message must specify exact ParentDir '..' refusal for link/../F/x: {}",
        stderr5
    );
}

#[test]
fn test_h1_symlinks_dangling_traversal_and_toctou() {
    use rh_submit::path_safety::verify_paths_safe_post_create;

    let _guard = TEST_MUTEX.lock().unwrap();
    let temp_root = tempfile::tempdir().unwrap();
    let sim_forbidden = temp_root.path().join("sim_forbidden");
    fs::create_dir_all(&sim_forbidden).unwrap();

    set_forbidden_prefixes_for_test(Some(vec![sim_forbidden.clone()]));

    let safe_dir = temp_root.path().join("safe_dir");
    fs::create_dir_all(&safe_dir).unwrap();
    let safe_sock = safe_dir.join("ctl.sock");
    let safe_kill = safe_dir.join("LIVE_STOP");

    // 1. Existing symlink -> forbidden
    let target_inside = sim_forbidden.join("live_state_v2");
    fs::create_dir_all(&target_inside).unwrap();
    let symlink_to_existing = temp_root.path().join("link_to_existing_forbidden");
    std::os::unix::fs::symlink(&target_inside, &symlink_to_existing).unwrap();
    assert!(is_path_forbidden(&symlink_to_existing));
    assert!(verify_paths_safe(&safe_sock, &symlink_to_existing, &safe_kill, None).is_err());

    // 2. Dangling symlink -> forbidden
    let dangling_target = sim_forbidden.join("nonexistent_child");
    let dangling_symlink = temp_root.path().join("dangling_link_into_forbidden");
    std::os::unix::fs::symlink(&dangling_target, &dangling_symlink).unwrap();
    assert!(!dangling_symlink.exists(), "Symlink must be dangling");
    assert!(is_path_forbidden(&dangling_symlink));
    assert!(verify_paths_safe(&safe_sock, &dangling_symlink, &safe_kill, None).is_err());

    // Also dangling symlink pointing to an arbitrary nonexistent path outside
    let dangling_outside = temp_root.path().join("dangling_link_outside");
    std::os::unix::fs::symlink("/nonexistent_dummy_target_path", &dangling_outside).unwrap();
    assert!(verify_paths_safe(&safe_sock, &dangling_outside, &safe_kill, None).is_err());

    // 3. nonexistent/../../forbidden/... traversal
    let sim_rel = sim_forbidden.strip_prefix("/").unwrap();
    let traversal_sim = PathBuf::from("/tmp/nonexistent_prefix/../..")
        .join(sim_rel)
        .join("live_state_v2");
    assert!(is_path_forbidden(&traversal_sim));
    let err_sim = verify_paths_safe(&safe_sock, &traversal_sim, &safe_kill, None).unwrap_err();
    assert!(err_sim.contains("parent directory component '..'"));

    let traversal_prod = Path::new("/tmp/nx/../../home/ubuntu/rh/live_state_v2");
    assert!(is_path_forbidden(traversal_prod));
    let err_prod = verify_paths_safe(&safe_sock, traversal_prod, &safe_kill, None).unwrap_err();
    assert!(err_prod.contains("parent directory component '..'"));

    // 3b. Symlink followed by .. (link/../F/x)
    let some_dir = temp_root.path().join("some_dir");
    fs::create_dir_all(&some_dir).unwrap();
    let link_comp = temp_root.path().join("link_comp");
    std::os::unix::fs::symlink(&some_dir, &link_comp).unwrap();

    let link_traversal_sim = link_comp.join("../sim_forbidden/live_state_v2");
    assert!(is_path_forbidden(&link_traversal_sim));
    let err_link_sim = verify_paths_safe(&safe_sock, &link_traversal_sim, &safe_kill, None).unwrap_err();
    assert!(err_link_sim.contains("parent directory component '..'"));

    let link_traversal_prod = link_comp.join("../home/ubuntu/rh/live_state_v2");
    let err_link_prod = verify_paths_safe(&safe_sock, &link_traversal_prod, &safe_kill, None).unwrap_err();
    assert!(err_link_prod.contains("parent directory component '..'"));

    // 4. Relative path resolving into forbidden
    let orig_cwd = std::env::current_dir().unwrap();
    // Temporarily set current_dir into temp_root
    std::env::set_current_dir(temp_root.path()).unwrap();
    let rel_forbidden = std::path::PathBuf::from("sim_forbidden/live_state_v2");
    let rel_res = verify_paths_safe(&safe_sock, &rel_forbidden, &safe_kill, None);
    std::env::set_current_dir(orig_cwd).unwrap();
    assert!(rel_res.is_err(), "Relative path resolving into forbidden must be rejected");

    // 5. TOCTOU: directory created first, then swapped to symlink pointing to forbidden directory
    let toctou_target = temp_root.path().join("toctou_state_dir");
    // Initially toctou_target does not exist and is safe
    assert!(verify_paths_safe(&safe_sock, &toctou_target, &safe_kill, None).is_ok());

    // Directory is created
    fs::create_dir_all(&toctou_target).unwrap();

    // Attacker removes directory and swaps in a symlink pointing to sim_forbidden AFTER creation
    fs::remove_dir(&toctou_target).unwrap();
    std::os::unix::fs::symlink(&sim_forbidden, &toctou_target).unwrap();

    // The post-create re-check MUST catch it
    let post_res = verify_paths_safe_post_create(&safe_sock, &toctou_target, &safe_kill, None);
    assert!(
        post_res.is_err(),
        "Post-create re-check must catch symlink swapped into forbidden directory after creation"
    );

    // Clean up
    set_forbidden_prefixes_for_test(None);
}

#[test]
fn test_h1_post_create_wiring_catches_toctou_in_harness() {
    let _guard = TEST_MUTEX.lock().unwrap();

    let temp_root = tempfile::tempdir().unwrap();
    let safe_run = temp_root.path().join("run");
    fs::create_dir_all(&safe_run).unwrap();
    let _ = fs::set_permissions(&safe_run, fs::Permissions::from_mode(0o700));
    let sock_path = safe_run.join("ctl.sock");

    // Initially safe state_dir path (does not exist yet)
    let state_dir = temp_root.path().join("state_toctou");

    let harness_bin = env!("CARGO_BIN_EXE_rh-ctl-harness");
    let output = Command::new(harness_bin)
        .arg("--ctl-sock")
        .arg(&sock_path)
        .arg("--state-dir")
        .arg(&state_dir)
        .arg("--mode")
        .arg("shadow")
        .arg("--test-toctou-swap-target")
        .arg("/home/ubuntu/rh/live_state_v2")
        .output()
        .expect("execute harness with toctou swap hook");

    // Harness must fail at post-create check
    assert!(
        !output.status.success(),
        "Harness must fail when TOCTOU swap occurs before post-create check"
    );
    let stderr = String::from_utf8_lossy(&output.stderr);
    assert!(
        stderr.contains("post-create path safety check failed"),
        "Harness must report post-create path safety check failed, got stderr: {}",
        stderr
    );
}
