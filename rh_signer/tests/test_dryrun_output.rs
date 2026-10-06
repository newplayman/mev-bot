//! rh-signer-dryrun output hygiene: 0600 + create_new, refuses /tmp and world-writable dirs.
//! Uses only the deterministic TEST ONLY key. Scratch dirs live under the crate dir (never /tmp).
#[allow(dead_code)]
mod common;

use common::derive_test_key_bytes;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::process::Command;

const TEST_ADDR: &str = "0xeBbd172E9608706716E174b32C7DEeCa5aa6cD2C";

fn scratch() -> tempfile::TempDir {
    let d = tempfile::Builder::new()
        .prefix("dryrun_out_test_")
        .tempdir_in(env!("CARGO_MANIFEST_DIR"))
        .expect("scratch dir");
    std::fs::set_permissions(d.path(), std::fs::Permissions::from_mode(0o700)).unwrap();
    d
}

fn key_in(dir: &Path) -> PathBuf {
    let kd = dir.join("keydir");
    std::fs::create_dir(&kd).unwrap();
    std::fs::set_permissions(&kd, std::fs::Permissions::from_mode(0o700)).unwrap();
    let k = kd.join("k.txt");
    std::fs::write(&k, format!("0x{}\n", hex::encode(derive_test_key_bytes()))).unwrap();
    std::fs::set_permissions(&k, std::fs::Permissions::from_mode(0o600)).unwrap();
    k
}

fn orders() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap()
        .join("tools/live/golden/golden_60.jsonl")
}

fn run(key: &Path, out: &Path) -> std::process::Output {
    Command::new(env!("CARGO_BIN_EXE_rh-signer-dryrun"))
        .arg("--key-file").arg(key)
        .arg("--expected-address").arg(TEST_ADDR)
        .arg("--orders").arg(orders())
        .arg("--out").arg(out)
        .output()
        .expect("run dryrun")
}

#[test]
fn output_is_0600_and_never_overwritten() {
    let s = scratch();
    let key = key_in(s.path());
    let outdir = s.path().join("out");
    std::fs::create_dir(&outdir).unwrap();
    std::fs::set_permissions(&outdir, std::fs::Permissions::from_mode(0o700)).unwrap();
    let out = outdir.join("o.jsonl");

    // umask-independent: even under a permissive umask the file must be 0600
    let o = run(&key, &out);
    assert!(o.status.success(), "stderr: {}", String::from_utf8_lossy(&o.stderr));
    let mode = std::fs::metadata(&out).unwrap().permissions().mode() & 0o777;
    assert_eq!(mode, 0o600, "output file mode is {:04o}", mode);
    let n = std::fs::read_to_string(&out).unwrap().lines().count();
    assert_eq!(n, 60);

    // second run must refuse to overwrite and leave the file untouched
    let before = std::fs::read(&out).unwrap();
    let o2 = run(&key, &out);
    assert!(!o2.status.success(), "must refuse existing output");
    assert_eq!(std::fs::read(&out).unwrap(), before);
}

#[test]
fn refuses_world_writable_dir_and_tmp() {
    let s = scratch();
    let key = key_in(s.path());
    let ww = s.path().join("ww");
    std::fs::create_dir(&ww).unwrap();
    std::fs::set_permissions(&ww, std::fs::Permissions::from_mode(0o777)).unwrap();
    let out_ww = ww.join("o.jsonl");
    let o = run(&key, &out_ww);
    assert!(!o.status.success());
    assert!(!out_ww.exists(), "no file may be created in a world-writable dir");
    assert!(String::from_utf8_lossy(&o.stderr).contains("world-writable"));

    let tmp_out = Path::new("/tmp").join(format!("rh_dryrun_refuse_{}.jsonl", std::process::id()));
    let o = run(&key, &tmp_out);
    assert!(!o.status.success());
    assert!(!tmp_out.exists(), "no file may be created under /tmp");
    assert!(String::from_utf8_lossy(&o.stderr).contains("shared temp location"));
}
