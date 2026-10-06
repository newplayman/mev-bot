use crate::affinity::pin_current_thread;
use crate::event::HotpathEvent;
use crate::stats::StatsCollector;
use crossbeam_channel::Receiver;
use std::fs::File;
use std::io::{BufWriter, Write};
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

#[cfg(unix)]
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt, PermissionsExt};

pub fn init_out_dir(out: &Path) -> anyhow::Result<()> {
    if out.exists() {
        if !out.is_dir() {
            anyhow::bail!("Output path {:?} exists but is not a directory", out);
        }
        let mut entries = std::fs::read_dir(out)?;
        if entries.next().is_some() {
            anyhow::bail!("Output directory {:?} already exists and is non-empty", out);
        }
        #[cfg(unix)]
        {
            std::fs::set_permissions(out, std::fs::Permissions::from_mode(0o700))?;
        }
    } else {
        #[cfg(unix)]
        {
            let mut builder = std::fs::DirBuilder::new();
            builder.recursive(true);
            builder.mode(0o700);
            builder.create(out)?;
        }
        #[cfg(not(unix))]
        {
            std::fs::create_dir_all(out)?;
        }
    }
    Ok(())
}

pub fn open_file_0600(path: &Path) -> anyhow::Result<File> {
    #[cfg(unix)]
    {
        let file = std::fs::OpenOptions::new()
            .write(true)
            .create(true)
            .truncate(true)
            .mode(0o600)
            .open(path)?;
        Ok(file)
    }
    #[cfg(not(unix))]
    {
        let file = std::fs::OpenOptions::new()
            .write(true)
            .create(true)
            .truncate(true)
            .open(path)?;
        Ok(file)
    }
}

pub fn write_fatal_marker(out_dir: &Path, msg: &str) -> anyhow::Result<()> {
    let fatal_path = out_dir.join("FATAL");
    let mut file = open_file_0600(&fatal_path)?;
    let utc = chrono::Utc::now().to_rfc3339();
    let content = format!(
        "{{\"timestamp\":\"{}\",\"fatal\":\"{}\"}}\n{}\n",
        utc,
        msg.replace('"', "\\\"").replace('\n', " "),
        msg
    );
    file.write_all(content.as_bytes())?;
    file.flush()?;
    Ok(())
}

pub fn run_writer(
    out_dir: &Path,
    writer_core: Option<usize>,
    rx: Receiver<HotpathEvent>,
    stop_flag: Arc<AtomicBool>,
    stats: Arc<Mutex<StatsCollector>>,
    health: Option<crate::health::HealthTracker>,
) -> anyhow::Result<()> {
    if let Some(ref h) = health {
        h.mark_started(crate::health::WorkerId::Writer);
    }
    let _ = pin_current_thread("writer", writer_core);

    let events_path = out_dir.join("events.jsonl");
    let file = open_file_0600(&events_path)?;
    let mut writer = BufWriter::with_capacity(128 * 1024, file);

    let mut last_flush = Instant::now();
    let flush_interval = Duration::from_millis(200);

    let process_event = |ev: HotpathEvent,
                         w: &mut BufWriter<File>,
                         st: &Arc<Mutex<StatsCollector>>|
     -> anyhow::Result<()> {
        st.lock().unwrap().record_event(&ev);
        serde_json::to_writer(&mut *w, &ev)?;
        w.write_all(b"\n")?;
        Ok(())
    };

    while !stop_flag.load(Ordering::Relaxed) {
        match rx.recv_timeout(Duration::from_millis(50)) {
            Ok(event) => {
                process_event(event, &mut writer, &stats)?;
                if last_flush.elapsed() >= flush_interval {
                    writer.flush()?;
                    last_flush = Instant::now();
                }
            }
            Err(crossbeam_channel::RecvTimeoutError::Timeout) => {
                if last_flush.elapsed() >= flush_interval {
                    writer.flush()?;
                    last_flush = Instant::now();
                }
            }
            Err(crossbeam_channel::RecvTimeoutError::Disconnected) => {
                break;
            }
        }
    }

    // Drain all remaining events
    while let Ok(event) = rx.try_recv() {
        process_event(event, &mut writer, &stats)?;
    }

    writer.flush()?;
    if let Some(ref h) = health {
        let stop_requested = stop_flag.load(Ordering::Relaxed);
        h.mark_exited(crate::health::WorkerId::Writer, stop_requested);
    }
    Ok(())
}
