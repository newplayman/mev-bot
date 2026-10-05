pub fn pin_current_thread(name: &str, requested_core: Option<usize>) -> Option<usize> {
    let core_id = requested_core?;
    #[cfg(target_os = "linux")]
    {
        let core_ids = core_affinity::get_core_ids().unwrap_or_default();
        if let Some(core) = core_ids.into_iter().find(|c| c.id == core_id) {
            if core_affinity::set_for_current(core) {
                eprintln!("[affinity] {} successfully pinned to core {}", name, core_id);
                return Some(core_id);
            } else {
                eprintln!("[affinity] WARNING: Failed to pin {} to core {}", name, core_id);
                return None;
            }
        } else {
            eprintln!(
                "[affinity] WARNING: Core {} not found in available cores for {}",
                core_id, name
            );
            return None;
        }
    }
    #[cfg(not(target_os = "linux"))]
    {
        eprintln!(
            "[affinity] WARNING: CPU core pinning to core {} for {} is unsupported on this platform (no-op)",
            core_id, name
        );
        None
    }
}
