//! Path safety validation for rh-ctl-harness (H1 safety requirement).
//!
//! Refuses at startup ANY path argument (--ctl-sock, --state-dir, --kill-file,
//! journal/flock/trace files, --synthetic-orders) whose realpath (or realpath of its
//! existing parent for not-yet-existing files) is /home/ubuntu/rh or under it.
#![allow(clippy::collapsible_if)]

use std::path::{Component, Path, PathBuf};

pub const DEFAULT_FORBIDDEN_PREFIX: &str = "/home/ubuntu/rh";

#[cfg(any(test, feature = "test-mock"))]
static TEST_FORBIDDEN_PREFIXES: std::sync::RwLock<Option<Vec<PathBuf>>> =
    std::sync::RwLock::new(None);

#[cfg(any(test, feature = "test-mock"))]
pub fn set_forbidden_prefixes_for_test(prefixes: Option<Vec<PathBuf>>) {
    let mut guard = TEST_FORBIDDEN_PREFIXES.write().unwrap();
    *guard = prefixes;
}

fn get_forbidden_prefixes() -> Vec<PathBuf> {
    #[allow(unused_mut)]
    let mut prefixes = vec![PathBuf::from(DEFAULT_FORBIDDEN_PREFIX)];
    #[cfg(any(test, feature = "test-mock"))]
    {
        if let Ok(guard) = TEST_FORBIDDEN_PREFIXES.read() {
            if let Some(ref test_prefixes) = *guard {
                prefixes.extend(test_prefixes.clone());
            }
        }
    }
    prefixes
}

pub fn strip_system_prefixes(p: &Path) -> PathBuf {
    let s = p.to_string_lossy();
    if let Some(stripped) = s.strip_prefix("/System/Volumes/Data") {
        PathBuf::from(stripped)
    } else if let Some(stripped) = s.strip_prefix("/private") {
        PathBuf::from(stripped)
    } else {
        p.to_path_buf()
    }
}

pub fn check_one_prefix(target: &Path, prefix: &Path) -> bool {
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

pub fn check_against_forbidden_prefixes(path: &Path) -> bool {
    let prefixes = get_forbidden_prefixes();
    prefixes.iter().any(|p| check_one_prefix(path, p))
}

/// Lexically normalizes a path, resolving '.' and '..' components without filesystem access.
pub fn lexical_normalize(path: &Path) -> PathBuf {
    let mut is_abs = false;
    let mut parts: Vec<std::ffi::OsString> = Vec::new();

    for comp in path.components() {
        match comp {
            Component::Prefix(_) => {}
            Component::RootDir => {
                is_abs = true;
                parts.clear();
            }
            Component::CurDir => {}
            Component::ParentDir => {
                if !parts.is_empty() && parts.last().map(|s| s != "..").unwrap_or(false) {
                    parts.pop();
                } else if !is_abs {
                    parts.push(std::ffi::OsString::from(".."));
                }
            }
            Component::Normal(c) => {
                parts.push(c.to_os_string());
            }
        }
    }

    let mut out = if is_abs {
        PathBuf::from("/")
    } else {
        PathBuf::new()
    };
    for p in parts {
        out.push(p);
    }
    out
}

/// Resolves realpath of an existing path or the realpath of its existing parent
/// plus remaining non-existing path components, properly tracking symlinks.
pub fn resolve_path_for_forbidden_check(path: &Path) -> PathBuf {
    let abs_path = if path.is_absolute() {
        path.to_path_buf()
    } else {
        std::env::current_dir()
            .map(|cwd| cwd.join(path))
            .unwrap_or_else(|_| path.to_path_buf())
    };
    let normalized = lexical_normalize(&abs_path);

    if let Ok(canon) = std::fs::canonicalize(&normalized) {
        return canon;
    }

    // Traverse up ancestors until an existing directory is found, using symlink_metadata
    let mut current = normalized;
    let mut non_existing_parts = Vec::new();
    while !current.as_os_str().is_empty() {
        match std::fs::symlink_metadata(&current) {
            Ok(meta) => {
                if meta.file_type().is_symlink() {
                    if let Ok(target) = std::fs::read_link(&current) {
                        let resolved_target = if target.is_absolute() {
                            target
                        } else {
                            current.parent().unwrap_or_else(|| Path::new("/")).join(target)
                        };
                        let mut final_path = lexical_normalize(&resolved_target);
                        for part in non_existing_parts.into_iter().rev() {
                            final_path.push(part);
                        }
                        return final_path;
                    }
                }
                break;
            }
            Err(_) => {
                if let Some(filename) = current.file_name() {
                    non_existing_parts.push(filename.to_os_string());
                }
                if let Some(parent) = current.parent() {
                    if parent == current {
                        break;
                    }
                    current = parent.to_path_buf();
                } else {
                    break;
                }
            }
        }
    }

    if let Ok(canon_ancestor) = std::fs::canonicalize(&current) {
        let mut resolved = canon_ancestor;
        for part in non_existing_parts.into_iter().rev() {
            resolved.push(part);
        }
        resolved
    } else {
        let mut resolved = current;
        for part in non_existing_parts.into_iter().rev() {
            resolved.push(part);
        }
        resolved
    }
}

/// Validates a single path against H1 safety rules:
/// 1. Reject any ParentDir ('..') components.
/// 2. Convert relative path to absolute path against current_dir first.
/// 3. Check for symlinks and reject if any symlink points into forbidden prefix or is dangling.
/// 4. Check canonicalized and resolved paths against forbidden prefix.
pub fn check_single_path_safety(name: &str, path: &Path) -> Result<(), String> {
    // 1. Reject any path containing a ParentDir ('..') component
    if path.components().any(|c| matches!(c, Component::ParentDir)) {
        return Err(format!(
            "path argument {} ({:?}) contains parent directory component '..' which is strictly forbidden (Safety H1)",
            name, path
        ));
    }

    // 2. Relative paths are made absolute against cwd first
    let abs_path = if path.is_absolute() {
        path.to_path_buf()
    } else {
        match std::env::current_dir() {
            Ok(cwd) => cwd.join(path),
            Err(e) => {
                return Err(format!(
                    "cannot determine current directory for path argument {} ({:?}): {} (Safety H1)",
                    name, path, e
                ));
            }
        }
    };

    // Re-check abs_path for ParentDir in case cwd contained it
    if abs_path.components().any(|c| matches!(c, Component::ParentDir)) {
        return Err(format!(
            "path argument {} ({:?}) resolved with parent directory component '..' which is strictly forbidden (Safety H1)",
            name, abs_path
        ));
    }

    // Direct check against forbidden prefixes
    if check_against_forbidden_prefixes(&abs_path) || check_against_forbidden_prefixes(path) {
        return Err(format!(
            "path argument {} ({:?}) is inside forbidden production directory /home/ubuntu/rh (Safety H1)",
            name, path
        ));
    }

    // 3. For every existing prefix, use symlink_metadata and follow links with read_link
    let mut current = PathBuf::new();
    for comp in abs_path.components() {
        match comp {
            Component::RootDir => current.push("/"),
            Component::Normal(c) => {
                current.push(c);
                match std::fs::symlink_metadata(&current) {
                    Ok(meta) => {
                        if meta.file_type().is_symlink() {
                            let link_target = match std::fs::read_link(&current) {
                                Ok(t) => t,
                                Err(e) => {
                                    return Err(format!(
                                        "path argument {} ({:?}) contains unreadable symlink {:?}: {} (Safety H1)",
                                        name, path, current, e
                                    ));
                                }
                            };
                            let resolved_target = if link_target.is_absolute() {
                                link_target
                            } else {
                                current.parent().unwrap_or_else(|| Path::new("/")).join(link_target)
                            };
                            let resolved_target_lexical = lexical_normalize(&resolved_target);

                            // Dangling links that point into a forbidden prefix -> reject
                            if check_against_forbidden_prefixes(&resolved_target)
                                || check_against_forbidden_prefixes(&resolved_target_lexical)
                            {
                                return Err(format!(
                                    "path argument {} ({:?}) contains symlink {:?} pointing into forbidden production directory {:?} (Safety H1)",
                                    name, path, current, resolved_target
                                ));
                            }

                            // Any dangling link -> reject
                            if !current.exists() {
                                return Err(format!(
                                    "path argument {} ({:?}) contains dangling symlink {:?} pointing to nonexistent {:?} (Safety H1)",
                                    name, path, current, resolved_target
                                ));
                            }

                            // Existing symlink target canonicalized
                            if let Ok(canon) = std::fs::canonicalize(&current) {
                                if check_against_forbidden_prefixes(&canon) {
                                    return Err(format!(
                                        "path argument {} ({:?}) symlink {:?} resolves to forbidden production directory {:?} (Safety H1)",
                                        name, path, current, canon
                                    ));
                                }
                            }
                        } else if meta.is_dir() {
                            if let Ok(canon) = std::fs::canonicalize(&current) {
                                if check_against_forbidden_prefixes(&canon) {
                                    return Err(format!(
                                        "path argument {} ({:?}) directory {:?} resolves to forbidden production directory {:?} (Safety H1)",
                                        name, path, current, canon
                                    ));
                                }
                            }
                        }
                    }
                    Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
                        // Nonexistent prefix. Preceding components were verified.
                        break;
                    }
                    Err(_) => {}
                }
            }
            _ => {}
        }
    }

    // 4. Check canonicalized abs_path if it exists
    if let Ok(canon) = std::fs::canonicalize(&abs_path) {
        if check_against_forbidden_prefixes(&canon) {
            return Err(format!(
                "path argument {} ({:?}) resolves to forbidden production directory /home/ubuntu/rh (Safety H1)",
                name, path
            ));
        }
    }

    // Check ancestor-resolved path
    let resolved = resolve_path_for_forbidden_check(&abs_path);
    if check_against_forbidden_prefixes(&resolved) {
        return Err(format!(
            "path argument {} ({:?}) resolves to forbidden production directory /home/ubuntu/rh (Safety H1)",
            name, path
        ));
    }

    Ok(())
}

/// Checks if a path falls inside forbidden directory /home/ubuntu/rh or test-configured prefix.
pub fn is_path_forbidden(path: &Path) -> bool {
    // 1. Direct or lexical check
    let lexical = lexical_normalize(path);
    if check_against_forbidden_prefixes(path) || check_against_forbidden_prefixes(&lexical) {
        return true;
    }

    // 2. Resolve relative to cwd
    let abs_path = if path.is_absolute() {
        path.to_path_buf()
    } else {
        std::env::current_dir()
            .map(|cwd| cwd.join(path))
            .unwrap_or_else(|_| path.to_path_buf())
    };
    let abs_lexical = lexical_normalize(&abs_path);
    if check_against_forbidden_prefixes(&abs_path) || check_against_forbidden_prefixes(&abs_lexical) {
        return true;
    }

    // 3. Symlink / dangling link inspection along the path
    let mut current = PathBuf::new();
    for comp in abs_lexical.components() {
        match comp {
            Component::RootDir => current.push("/"),
            Component::Normal(c) => {
                current.push(c);
                if let Ok(meta) = std::fs::symlink_metadata(&current) {
                    if meta.file_type().is_symlink() {
                        if let Ok(target) = std::fs::read_link(&current) {
                            let resolved_target = if target.is_absolute() {
                                target
                            } else {
                                current.parent().unwrap_or_else(|| Path::new("/")).join(target)
                            };
                            let resolved_target_lexical = lexical_normalize(&resolved_target);
                            if check_against_forbidden_prefixes(&resolved_target)
                                || check_against_forbidden_prefixes(&resolved_target_lexical)
                            {
                                return true;
                            }
                            // Dangling symlink: if target does not exist -> treat as forbidden/rejected
                            if !current.exists() {
                                return true;
                            }
                        }
                    }
                }
            }
            _ => {}
        }
    }

    // 4. Canonicalize or ancestor resolve
    let resolved = resolve_path_for_forbidden_check(&abs_lexical);
    check_against_forbidden_prefixes(&resolved)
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
        check_single_path_safety(name, &path)?;
    }

    Ok(())
}

/// Re-verifies all paths after create_dir_all and BEFORE any chmod, flock, or file opening.
/// Ensures realpath of created directory and all other paths are strictly outside forbidden directories.
pub fn verify_paths_safe_post_create(
    ctl_sock: &Path,
    state_dir: &Path,
    kill_file: &Path,
    synthetic_orders: Option<&Path>,
) -> Result<(), String> {
    // 1. Re-run complete verify_paths_safe
    verify_paths_safe(ctl_sock, state_dir, kill_file, synthetic_orders)?;

    // 2. Canonicalize state_dir (which now exists on disk) and re-verify against forbidden prefix
    let canon_state = match std::fs::canonicalize(state_dir) {
        Ok(c) => c,
        Err(e) => {
            return Err(format!(
                "state-dir ({:?}) canonicalization failed post-create: {} (Safety H1)",
                state_dir, e
            ));
        }
    };

    if check_against_forbidden_prefixes(&canon_state) {
        return Err(format!(
            "state-dir ({:?}) realpath {:?} is inside forbidden production directory /home/ubuntu/rh (Safety H1)",
            state_dir, canon_state
        ));
    }

    // 3. For all other paths, if they exist on disk, verify their canonical realpath
    let other_paths = [
        ("ctl-sock-parent", ctl_sock.parent()),
        ("kill-file", if kill_file.exists() { Some(kill_file) } else { None }),
        ("synthetic-orders", synthetic_orders),
    ];

    for (name, maybe_path) in other_paths {
        if let Some(p) = maybe_path {
            if let Ok(canon) = std::fs::canonicalize(p) {
                if check_against_forbidden_prefixes(&canon) {
                    return Err(format!(
                        "path argument {} ({:?}) realpath {:?} is inside forbidden production directory /home/ubuntu/rh (Safety H1)",
                        name, p, canon
                    ));
                }
            }
        }
    }

    Ok(())
}
