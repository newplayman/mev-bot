//! Path safety validation for rh-ctl-harness (H1 safety requirement).
//!
//! Refuses at startup ANY path argument (--ctl-sock, --state-dir, --kill-file,
//! journal/flock/trace files, --synthetic-orders) whose realpath (or realpath of its
//! existing parent for not-yet-existing files) is /home/ubuntu/rh or under it.

use std::path::{Path, PathBuf};

pub const DEFAULT_FORBIDDEN_PREFIX: &str = "/home/ubuntu/rh";

#[cfg(any(test, feature = "test-mock"))]
static TEST_FORBIDDEN_PREFIXES: std::sync::RwLock<Option<Vec<PathBuf>>> =
    std::sync::RwLock::new(None);

#[cfg(any(test, feature = "test-mock"))]
pub fn set_forbidden_prefixes_for_test(prefixes: Option<Vec<PathBuf>>) {
    let mut guard = TEST_FORBIDDEN_PREFIXES.write().unwrap();
    *guard = prefixes;
}

/// Resolves realpath of an existing path or the realpath of its existing parent
/// plus remaining non-existing path components.
pub fn resolve_path_for_forbidden_check(path: &Path) -> PathBuf {
    if let Ok(canon) = std::fs::canonicalize(path) {
        return canon;
    }

    // Traverse up ancestors until an existing directory is found
    let mut current = path.to_path_buf();
    let mut non_existing_parts = Vec::new();
    while !current.exists() {
        if let Some(filename) = current.file_name() {
            non_existing_parts.push(filename.to_os_string());
        }
        if let Some(parent) = current.parent() {
            current = parent.to_path_buf();
        } else {
            break;
        }
    }

    if let Ok(canon_ancestor) = std::fs::canonicalize(&current) {
        let mut resolved = canon_ancestor;
        for part in non_existing_parts.into_iter().rev() {
            resolved.push(part);
        }
        resolved
    } else {
        std::env::current_dir()
            .map(|cwd| cwd.join(path))
            .unwrap_or_else(|_| path.to_path_buf())
    }
}

fn strip_system_prefixes(p: &Path) -> PathBuf {
    let s = p.to_string_lossy();
    if let Some(stripped) = s.strip_prefix("/System/Volumes/Data") {
        PathBuf::from(stripped)
    } else if let Some(stripped) = s.strip_prefix("/private") {
        PathBuf::from(stripped)
    } else {
        p.to_path_buf()
    }
}

fn check_one_prefix(target: &Path, prefix: &Path) -> bool {
    let t_clean = strip_system_prefixes(target);
    let p_clean = strip_system_prefixes(prefix);

    if t_clean == p_clean || t_clean.starts_with(&p_clean) {
        return true;
    }
    let t_str = t_clean.to_string_lossy();
    let p_str = p_clean.to_string_lossy();
    if t_str == p_str || t_str.starts_with(&format!("{}/", p_str)) {
        return true;
    }
    false
}

/// Checks if a path falls inside forbidden directory /home/ubuntu/rh or test-configured prefix.
pub fn is_path_forbidden(path: &Path) -> bool {
    let resolved = resolve_path_for_forbidden_check(path);

    #[cfg(any(test, feature = "test-mock"))]
    {
        if let Ok(guard) = TEST_FORBIDDEN_PREFIXES.read()
            && let Some(ref prefixes) = *guard
        {
            return prefixes.iter().any(|prefix| {
                check_one_prefix(path, prefix) || check_one_prefix(&resolved, prefix)
            });
        }
    }

    let forbidden_base = Path::new(DEFAULT_FORBIDDEN_PREFIX);
    check_one_prefix(path, forbidden_base) || check_one_prefix(&resolved, forbidden_base)
}

/// Verifies that all paths to be touched by rh-ctl-harness are strictly outside forbidden directories.
pub fn verify_paths_safe(
    ctl_sock: &Path,
    state_dir: &Path,
    kill_file: &Path,
    synthetic_orders: Option<&Path>,
) -> Result<(), String> {
    let mut paths_to_check = vec![
        ("ctl-sock", ctl_sock.to_path_buf()),
        ("state-dir", state_dir.to_path_buf()),
        ("kill-file", kill_file.to_path_buf()),
        (
            "submitter_state.json",
            state_dir.join("submitter_state.json"),
        ),
        (
            "submitter_state.json.lock",
            state_dir.join("submitter_state.json.lock"),
        ),
        ("presend_intent.bin", state_dir.join("presend_intent.bin")),
        ("events.jsonl", state_dir.join("events.jsonl")),
        ("ctl_trace.jsonl", state_dir.join("ctl_trace.jsonl")),
    ];

    if let Some(syn) = synthetic_orders {
        paths_to_check.push(("synthetic-orders", syn.to_path_buf()));
    }

    for (name, path) in paths_to_check {
        if is_path_forbidden(&path) {
            return Err(format!(
                "path argument {} ({:?}) is inside forbidden production directory /home/ubuntu/rh (Safety H1)",
                name, path
            ));
        }
    }

    Ok(())
}
