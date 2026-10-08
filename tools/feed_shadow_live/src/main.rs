use feed_shadow_live::auto_driver::{AutoFeedDriver, SequenceHeightMap};
use feed_shadow_live::{ObservationState, PrefetchBridge, MAX_LINE_BYTES, MAX_RUNTIME_SECS};
use serde_json::{json, Value};
use std::io::{self, BufRead, BufReader, Read, Write};
use std::process::{Child, Command, Stdio};
use std::sync::mpsc::{self, RecvTimeoutError};
use std::sync::{
    atomic::{AtomicBool, AtomicUsize, Ordering},
    Arc,
};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

const P4_DEFAULT: &str = "/data/census_work/P4_WINDOW";
const PIPE_BACKLOG_LIMIT: Duration = Duration::from_secs(1);
const CHANNELS_READY_TIMEOUT: Duration = Duration::from_secs(15);
const MAX_QUEUED_BYTES: usize = 32 * 1024 * 1024;
const BASE_COLLECTOR: &str = include_str!("../collector_readonly.py");
const ARBOS_PROBE: &str = include_str!("../../feed_arbos_probe/probe.py");
fn channels_ready_timed_out(has_collector: bool, channels_ready: bool, elapsed: Duration) -> bool {
    has_collector && !channels_ready && elapsed > CHANNELS_READY_TIMEOUT
}

const PROBE_BOOTSTRAP: &str = r#"import os,sys
fd=sys.stdin.fileno()
line=bytearray()
while not line.endswith(b"\n"):
    part=os.read(fd,1)
    if not part: raise SystemExit(70)
    line.extend(part)
n=int(line)
source=bytearray()
while len(source)<n:
    part=os.read(fd,n-len(source))
    if not part: raise SystemExit(71)
    source.extend(part)
sys.argv=["probe.py","--observer-ready-stdin"]
namespace={"__name__":"__main__","__file__":"probe.py"}
exec(compile(bytes(source),"probe.py","exec"),namespace,namespace)
"#;

#[derive(Debug)]
enum StreamMessage {
    Line {
        source: &'static str,
        bytes: Vec<u8>,
    },
    Error {
        source: &'static str,
        message: String,
    },
    Eof {
        source: &'static str,
    },
}

#[cfg(target_os = "linux")]
fn mono_ns(_start: Instant) -> u64 {
    #[repr(C)]
    struct Timespec {
        tv_sec: i64,
        tv_nsec: i64,
    }
    unsafe extern "C" {
        fn clock_gettime(clock_id: i32, tp: *mut Timespec) -> i32;
    }
    let mut ts = Timespec {
        tv_sec: 0,
        tv_nsec: 0,
    };
    let rc = unsafe { clock_gettime(1, &mut ts) }; // CLOCK_MONOTONIC on Linux
    assert_eq!(rc, 0, "CLOCK_MONOTONIC unavailable; fail closed");
    (ts.tv_sec as u64)
        .saturating_mul(1_000_000_000)
        .saturating_add(ts.tv_nsec as u64)
}
#[cfg(not(target_os = "linux"))]
fn mono_ns(start: Instant) -> u64 {
    start.elapsed().as_nanos().min(u64::MAX as u128) as u64
}
fn wall_ns() -> u128 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos()
}
fn emit(value: &Value) -> io::Result<()> {
    let mut o = io::stdout().lock();
    serde_json::to_writer(&mut o, value)?;
    o.write_all(b"\n")?;
    o.flush()
}
fn p4_present(path: &str) -> bool {
    std::path::Path::new(path).exists()
}

fn root_usage_pct() -> Option<u8> {
    let out = Command::new("df").args(["-P", "/"]).output().ok()?;
    if !out.status.success() {
        return None;
    }
    let text = String::from_utf8_lossy(&out.stdout);
    let line = text.lines().last()?;
    let pct = line
        .split_whitespace()
        .find(|v| v.ends_with('%'))?
        .trim_end_matches('%')
        .parse::<u8>()
        .ok()?;
    Some(pct)
}

fn safe_collector_body() -> Result<String, String> {
    let body = BASE_COLLECTOR.to_owned();
    if body.contains("args.p4_window_path=''") || body.contains("class T006Collector") {
        return Err("collector T006 exemption survived source trimming".into());
    }
    Ok(body)
}

fn start_collector(inputs_dir: &str, p4_path: &str) -> Result<Child, String> {
    let script = safe_collector_body()?;
    let mut child = Command::new("python3")
        .args([
            "-u",
            "-",
            "--duration",
            "1800",
            "--inputs-dir",
            inputs_dir,
            "--sample-target",
            "0",
            "--max-rps",
            "1.0",
            "--p4-window-path",
            p4_path,
        ])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .env("PYTHONDONTWRITEBYTECODE", "1")
        .spawn()
        .map_err(|e| format!("start python3 collector: {e}"))?;
    let mut stdin = child.stdin.take().ok_or("collector stdin unavailable")?;
    stdin
        .write_all(script.as_bytes())
        .map_err(|e| format!("write in-memory collector source: {e}"))?;
    drop(stdin);
    Ok(child)
}

fn start_probe(p4_path: &str, ready_event: &Value) -> Result<Child, String> {
    if p4_present(p4_path) {
        return Err("P4_WINDOW_PRESENT_BEFORE_PROBE".into());
    }
    match root_usage_pct() {
        Some(used) if used > 85 => {
            return Err(format!("ROOT_DISK_OVER_85_PERCENT_BEFORE_PROBE:{used}"))
        }
        None => return Err("ROOT_USAGE_UNAVAILABLE_BEFORE_PROBE".into()),
        _ => {}
    }
    spawn_inmemory_probe(ARBOS_PROBE, ready_event)
}

fn spawn_inmemory_probe(source: &str, ready_event: &Value) -> Result<Child, String> {
    spawn_inmemory_probe_with_bootstrap(source, ready_event, PROBE_BOOTSTRAP)
}

fn spawn_inmemory_probe_with_bootstrap(
    source: &str,
    ready_event: &Value,
    bootstrap: &str,
) -> Result<Child, String> {
    let mut child = Command::new("python3")
        .args(["-u", "-c", bootstrap])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .env("PYTHONDONTWRITEBYTECODE", "1")
        .spawn()
        .map_err(|e| format!("start in-memory ArbOS tx0 probe: {e}"))?;
    let setup = (|| -> Result<(), String> {
        let mut stdin = child.stdin.take().ok_or("probe stdin unavailable")?;
        write!(stdin, "{}\n", source.len()).map_err(|e| e.to_string())?;
        stdin
            .write_all(source.as_bytes())
            .map_err(|e| e.to_string())?;
        serde_json::to_writer(&mut stdin, ready_event).map_err(|e| e.to_string())?;
        stdin.write_all(b"\n").map_err(|e| e.to_string())?;
        drop(stdin);
        Ok(())
    })();
    if let Err(error) = setup {
        let _ = child.kill();
        let _ = child.wait();
        return Err(error);
    }
    Ok(child)
}

fn read_child_lines(
    mut stdout: impl Read + Send + 'static,
    source: &'static str,
    tx: mpsc::SyncSender<StreamMessage>,
    backlog: Arc<AtomicBool>,
    queued_bytes: Arc<AtomicUsize>,
    child_pid: Option<u32>,
) {
    thread::spawn(move || {
        let mut reader = BufReader::new(&mut stdout);
        loop {
            let mut line = Vec::new();
            let mut capped = reader.by_ref().take((MAX_LINE_BYTES + 1) as u64);
            match capped.read_until(b'\n', &mut line) {
                Ok(0) => {
                    send_bounded(&tx, StreamMessage::Eof { source }, &backlog, child_pid);
                    break;
                }
                Ok(_) if line.len() > MAX_LINE_BYTES => {
                    send_bounded(
                        &tx,
                        StreamMessage::Error {
                            source,
                            message: "line exceeds 16 MiB".into(),
                        },
                        &backlog,
                        child_pid,
                    );
                    break;
                }
                Ok(_) => {
                    let line_bytes = line.len();
                    let before = queued_bytes.fetch_add(line_bytes, Ordering::SeqCst);
                    if before.saturating_add(line_bytes) > MAX_QUEUED_BYTES {
                        queued_bytes.fetch_sub(line_bytes, Ordering::SeqCst);
                        backlog.store(true, Ordering::SeqCst);
                        stop_collector(child_pid);
                        break;
                    }
                    if !send_bounded(
                        &tx,
                        StreamMessage::Line {
                            source,
                            bytes: line,
                        },
                        &backlog,
                        child_pid,
                    ) {
                        queued_bytes.fetch_sub(line_bytes, Ordering::SeqCst);
                        break;
                    }
                }
                Err(e) => {
                    send_bounded(
                        &tx,
                        StreamMessage::Error {
                            source,
                            message: format!("pipe read: {e}"),
                        },
                        &backlog,
                        child_pid,
                    );
                    break;
                }
            }
        }
    });
}

fn send_bounded<T>(
    tx: &mpsc::SyncSender<T>,
    mut message: T,
    backlog: &AtomicBool,
    child_pid: Option<u32>,
) -> bool {
    let blocked_at = Instant::now();
    loop {
        match tx.try_send(message) {
            Ok(()) => return true,
            Err(mpsc::TrySendError::Disconnected(_)) => return false,
            Err(mpsc::TrySendError::Full(returned)) => {
                message = returned;
                if blocked_at.elapsed() > PIPE_BACKLOG_LIMIT {
                    backlog.store(true, Ordering::SeqCst);
                    stop_collector(child_pid);
                    return false;
                }
                thread::sleep(Duration::from_millis(10));
            }
        }
    }
}

#[cfg(unix)]
fn stop_collector(pid: Option<u32>) {
    if let Some(pid) = pid {
        unsafe extern "C" {
            fn kill(pid: i32, signal: i32) -> i32;
        }
        unsafe {
            let _ = kill(pid as i32, 15);
        } // SIGTERM this runner's own collector child only
    }
}
#[cfg(not(unix))]
fn stop_collector(_pid: Option<u32>) {}

fn make_probe_ready_event(start: &Value, channels_ready: &Value, received_mono_ns: u64) -> Value {
    json!({
        "schema":"feed_shadow_live.event.v1",
        "kind":"observed",
        "received_mono_ns":received_mono_ns,
        "clock_domain":"host_monotonic",
        "collector":channels_ready,
        "collector_start":start,
    })
}

fn process_events(
    rx: mpsc::Receiver<StreamMessage>,
    tx: mpsc::SyncSender<StreamMessage>,
    mut child: Option<Child>,
    p4_path: &str,
    same_host_candidate: bool,
    launch_probe: bool,
    sequence_mapping: Option<SequenceHeightMap>,
    backlog: Arc<AtomicBool>,
    queued_bytes: Arc<AtomicUsize>,
) -> Result<(), String> {
    let started = Instant::now();
    let mut state = ObservationState::new(false);
    let mut prefetch = PrefetchBridge::default();
    let mut collector_start: Option<Value> = None;
    let mut auto_feed = AutoFeedDriver::new(sequence_mapping);
    let mut probe: Option<Child> = None;
    let mut end_seen = false;
    let mut input_closed = false;
    let mut next_disk_check = Instant::now();
    emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"runner_start","mono_ns":mono_ns(started),"wall_ns":wall_ns(),"same_host_clock":false,"same_host_clock_candidate":same_host_candidate,"duration_limit_s":MAX_RUNTIME_SECS,"max_line_bytes":MAX_LINE_BYTES,"rpc_methods_allowlist":feed_shadow_live::PREFETCH_RPC_ALLOWLIST,"simulation_status":"AUTO_FEED_INPUT_DIAGNOSTIC_ONLY","sequence_mapping_configured":auto_feed.mapping_configured()})).map_err(|e| e.to_string())?;
    if p4_present(p4_path) {
        emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"P4_WINDOW_PRESENT_AT_START","path":p4_path,"mono_ns":mono_ns(started)})).map_err(|e| e.to_string())?;
        if let Some(mut c) = child {
            let _ = c.kill();
            let _ = c.wait();
        }
        return Ok(());
    }
    loop {
        if channels_ready_timed_out(child.is_some(), state.channels_ready, started.elapsed()) {
            emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"CHANNELS_READY_TIMEOUT","timeout_s":CHANNELS_READY_TIMEOUT.as_secs(),"mono_ns":mono_ns(started)})).map_err(|e| e.to_string())?;
            if let Some(c) = child.as_mut() {
                let _ = c.kill();
            }
            if let Some(p) = probe.as_mut() {
                let _ = p.kill();
            }
            break;
        }
        if let Some((heads, age)) = state.check_head_lag(mono_ns(started)) {
            emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"HEAD_LAG_OVER_1S","head_count":heads,"age_ns":age,"mono_ns":mono_ns(started)})).map_err(|e| e.to_string())?;
            if let Some(c) = child.as_mut() {
                let _ = c.kill();
            }
            if let Some(p) = probe.as_mut() {
                let _ = p.kill();
            }
            break;
        }
        if backlog.load(Ordering::SeqCst) {
            emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"INPUT_PIPE_BACKLOG_OVER_1S","mono_ns":mono_ns(started)})).map_err(|e| e.to_string())?;
            if let Some(c) = child.as_mut() {
                let _ = c.kill();
            }
            if let Some(p) = probe.as_mut() {
                let _ = p.kill();
            }
            break;
        }
        if started.elapsed() >= Duration::from_secs(MAX_RUNTIME_SECS) {
            emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"MAX_RUNTIME_30M","mono_ns":mono_ns(started)})).map_err(|e| e.to_string())?;
            if let Some(c) = child.as_mut() {
                let _ = c.kill();
            }
            if let Some(p) = probe.as_mut() {
                let _ = p.kill();
            }
            break;
        }
        if p4_present(p4_path) {
            emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"P4_WINDOW_DETECTED","path":p4_path,"mono_ns":mono_ns(started)})).map_err(|e| e.to_string())?;
            if let Some(c) = child.as_mut() {
                let _ = c.kill();
            }
            if let Some(p) = probe.as_mut() {
                let _ = p.kill();
            }
            break;
        }
        if Instant::now() >= next_disk_check {
            next_disk_check = Instant::now() + Duration::from_secs(2);
            match root_usage_pct() {
                Some(used) if used > 85 => {
                    emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"ROOT_DISK_OVER_85_PERCENT","root_used_pct":used,"mono_ns":mono_ns(started)})).map_err(|e| e.to_string())?;
                    if let Some(c) = child.as_mut() {
                        let _ = c.kill();
                    }
                    if let Some(p) = probe.as_mut() {
                        let _ = p.kill();
                    }
                    break;
                }
                None if child.is_some() => {
                    emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"ROOT_USAGE_UNAVAILABLE","mono_ns":mono_ns(started)})).map_err(|e| e.to_string())?;
                    if let Some(c) = child.as_mut() {
                        let _ = c.kill();
                    }
                    if let Some(p) = probe.as_mut() {
                        let _ = p.kill();
                    }
                    break;
                }
                _ => {}
            }
        }
        match rx.recv_timeout(Duration::from_millis(200)) {
            Ok(StreamMessage::Line { source, bytes }) => {
                queued_bytes.fetch_sub(bytes.len(), Ordering::SeqCst);
                let receive = mono_ns(started);
                let event: Value = match serde_json::from_slice(&bytes) {
                    Ok(v) => v,
                    Err(e) => {
                        if source == "arbos_probe" {
                            emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"probe_protocol_error","source":"arbos_probe","error":e.to_string(),"mono_ns":receive})).map_err(|x| x.to_string())?;
                            if let Some(p) = probe.as_mut() {
                                let _ = p.kill();
                            }
                            continue;
                        }
                        emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"protocol_error","source":source,"error":e.to_string(),"mono_ns":receive})).map_err(|x| x.to_string())?;
                        if let Some(c) = child.as_mut() {
                            let _ = c.kill();
                        }
                        if let Some(p) = probe.as_mut() {
                            let _ = p.kill();
                        }
                        break;
                    }
                };
                if source == "arbos_probe" {
                    emit(&feed_shadow_live::probe_event_envelope(event, receive))
                        .map_err(|e| e.to_string())?;
                    continue;
                }
                let kind = event.get("kind").and_then(Value::as_str).unwrap_or("");
                if kind == "start" && same_host_candidate {
                    state.same_host_clock =
                        event.get("clock_implementation").and_then(Value::as_str)
                            == Some("clock_gettime(CLOCK_MONOTONIC)");
                }
                if kind == "start" {
                    collector_start = Some(event.clone());
                }
                state.on_event(&event, receive).map_err(|e| e.to_string())?;
                if kind == "end" {
                    end_seen = true;
                }
                emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"observed","received_mono_ns":receive,"clock_domain":"host_monotonic","collector":event})).map_err(|e| e.to_string())?;
                if kind == "head" {
                    match auto_feed.observe_head(&event) {
                        Ok(Some(join)) => emit(&join).map_err(|e| e.to_string())?,
                        Ok(None) => {}
                        Err(reason) => emit(&json!({"schema":"feed_shadow_live.auto_input.v1","kind":"head_context_error","reason":reason,"received_mono_ns":receive})).map_err(|e| e.to_string())?,
                    }
                }
                if kind == "feed" {
                    if state.channels_ready {
                        emit(&auto_feed.on_feed(&event, receive)).map_err(|e| e.to_string())?;
                    } else {
                        emit(&json!({"schema":"feed_shadow_live.auto_input.v1","kind":"automatic_input_status","status":"BLOCKED_CHANNELS_NOT_READY","qualified":false,"prediction_counted":false,"net_counted":false,"input_emitted_at_feed_arrival":true,"feed_received_mono_ns":receive,"feed_source_mono_ns":event.get("mono_ns"),"simulation_input":null})).map_err(|e| e.to_string())?;
                    }
                }
                if kind == "channels_ready" && launch_probe && probe.is_none() {
                    let ready = make_probe_ready_event(
                        collector_start.as_ref().unwrap_or(&Value::Null),
                        &event,
                        receive,
                    );
                    let feed_host = ready
                        .pointer("/collector_start/feed_host")
                        .and_then(Value::as_str);
                    if feed_host != Some("feed.mainnet.chain.robinhood.com") {
                        emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"probe_start_skipped","source":"arbos_probe","reason":"OBSERVER_FEED_HOST_UNKNOWN_OR_MISMATCH","observed_feed_host":feed_host})).map_err(|e| e.to_string())?;
                    } else if p4_present(p4_path) {
                        emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"P4_WINDOW_PRESENT_BEFORE_PROBE"})).map_err(|e| e.to_string())?;
                        if let Some(c) = child.as_mut() {
                            let _ = c.kill();
                        }
                        break;
                    } else {
                        match start_probe(p4_path, &ready) {
                            Ok(mut p) => {
                                let pid = p.id();
                                let stdout = p.stdout.take().ok_or("probe stdout unavailable")?;
                                read_child_lines(
                                    stdout,
                                    "arbos_probe",
                                    tx.clone(),
                                    backlog.clone(),
                                    queued_bytes.clone(),
                                    Some(pid),
                                );
                                emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"probe_started","source":"arbos_probe","runtime_limit_s":30,"max_blocks":3,"observer_ready":ready})).map_err(|e| e.to_string())?;
                                probe = Some(p);
                            }
                            Err(reason) => {
                                emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"probe_start_skipped","source":"arbos_probe","reason":reason})).map_err(|e| e.to_string())?;
                                if reason.starts_with("P4_WINDOW")
                                    || reason.starts_with("ROOT_DISK")
                                    || reason.starts_with("ROOT_USAGE")
                                {
                                    if let Some(c) = child.as_mut() {
                                        let _ = c.kill();
                                    }
                                    break;
                                }
                            }
                        }
                    }
                }
                if kind == "simulation_input" {
                    if state.channels_ready {
                        if let Some(input) = feed_shadow_live::parse_simulation_input(&event) {
                            let result = feed_shadow_live::evaluate_simulation_input(&input);
                            state
                                .on_event(&result, receive)
                                .map_err(|e| e.to_string())?;
                            state.record_internal_simulation_result(&result, receive);
                            emit(&result).map_err(|e| e.to_string())?;
                            match prefetch.plan_for_simulation(&input, &result) {
                                Ok(Some(plan)) => emit(&plan).map_err(|e| e.to_string())?,
                                Ok(None) => {}
                                Err(e) => emit(&json!({"kind":"rpc_plan_error","error":e}))
                                    .map_err(|e| e.to_string())?,
                            }
                        } else {
                            emit(&json!({"kind":"simulation_result","status":"INPUT_ERROR","qualified":false,"reason":"simulation_input.input_missing"})).map_err(|e| e.to_string())?;
                        }
                    } else {
                        emit(&json!({"kind":"simulation_result","status":"REFUSED_BEFORE_CHANNELS_READY","qualified":false})).map_err(|e| e.to_string())?;
                    }
                }
                if kind == "rpc_response_batch" {
                    match prefetch.apply_responses(&event) {
                        Ok(Some((result, input))) => {
                            state
                                .on_event(&result, receive)
                                .map_err(|e| e.to_string())?;
                            state.record_internal_simulation_result(&result, receive);
                            emit(&result).map_err(|e| e.to_string())?;
                            match prefetch.plan_for_simulation(&input, &result) {
                                Ok(Some(plan)) => emit(&plan).map_err(|e| e.to_string())?,
                                Ok(None) => {}
                                Err(e) => emit(&json!({"kind":"rpc_plan_error","error":e}))
                                    .map_err(|e| e.to_string())?,
                            }
                        }
                        Ok(None) => {}
                        Err(e) => emit(&json!({"kind":"rpc_response_error","error":e}))
                            .map_err(|e| e.to_string())?,
                    }
                }
                if let Some((seq, age)) = state.check_head_lag(receive) {
                    emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"HEAD_LAG_OVER_1S","feed_seq":seq,"age_ns":age,"mono_ns":receive})).map_err(|e| e.to_string())?;
                    if let Some(c) = child.as_mut() {
                        let _ = c.kill();
                    }
                    if let Some(p) = probe.as_mut() {
                        let _ = p.kill();
                    }
                    break;
                }
            }
            Ok(StreamMessage::Error {
                source: "arbos_probe",
                message,
            }) => {
                emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"probe_protocol_error","source":"arbos_probe","error":message,"mono_ns":mono_ns(started)})).map_err(|e|e.to_string())?;
                if let Some(p) = probe.as_mut() {
                    let _ = p.kill();
                }
            }
            Ok(StreamMessage::Error { source, message }) => {
                emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"protocol_error","source":source,"error":message,"mono_ns":mono_ns(started)})).map_err(|e|e.to_string())?;
                if let Some(c) = child.as_mut() {
                    let _ = c.kill();
                }
                if let Some(p) = probe.as_mut() {
                    let _ = p.kill();
                }
                break;
            }
            Ok(StreamMessage::Eof {
                source: "arbos_probe",
            }) => {
                if let Some(mut p) = probe.take() {
                    if p.try_wait().ok().flatten().is_none() {
                        let _ = p.kill();
                    }
                    let status = p.wait().map_err(|e| e.to_string())?;
                    emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"probe_exit","source":"arbos_probe","status":status.code(),"successful":status.success()})).map_err(|e|e.to_string())?;
                }
            }
            Ok(StreamMessage::Eof {
                source: "collector",
            }) => {
                input_closed = true;
                state.closed_early = !state.channels_ready || !end_seen;
                if let Some(c) = child.as_mut() {
                    let _ = c.kill();
                }
                if let Some(p) = probe.as_mut() {
                    let _ = p.kill();
                }
                break;
            }
            Ok(StreamMessage::Eof { source }) => {
                emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"protocol_eof","source":source,"mono_ns":mono_ns(started)})).map_err(|e|e.to_string())?;
            }
            Err(RecvTimeoutError::Timeout) => continue,
            Err(RecvTimeoutError::Disconnected) => {
                input_closed = true;
                state.closed_early = !state.channels_ready || !end_seen;
                if let Some(c) = child.as_mut() {
                    let _ = c.kill();
                }
                if let Some(p) = probe.as_mut() {
                    let _ = p.kill();
                }
                break;
            }
        }
    }
    if let Some(mut c) = child {
        let status = c.wait().map_err(|e| e.to_string())?;
        emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"collector_exit","status":status.code(),"successful":status.success()})).map_err(|e| e.to_string())?;
    }
    if let Some(mut p) = probe {
        let _ = p.kill();
        let status = p.wait().map_err(|e| e.to_string())?;
        emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"probe_exit","source":"arbos_probe","status":status.code(),"successful":status.success()})).map_err(|e| e.to_string())?;
    }
    emit(&json!({"schema":"feed_shadow_live.event.v1","kind":"summary","input_closed":input_closed,"result":state.summary()})).map_err(|e| e.to_string())?;
    Ok(())
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let launch = args.iter().any(|x| x == "--launch-collector");
    let p4_path = args
        .iter()
        .find_map(|x| x.strip_prefix("--p4-window-path="))
        .unwrap_or(P4_DEFAULT);
    if launch && p4_path != P4_DEFAULT {
        emit(
            &json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"P4_PATH_OVERRIDE_REFUSED_IN_LAUNCH_MODE","required_path":P4_DEFAULT,"provided_path":p4_path}),
        )?;
        return Ok(());
    }
    let inputs_dir = args
        .iter()
        .find_map(|x| x.strip_prefix("--inputs-dir="))
        .unwrap_or("/home/ubuntu/rhlive/inputs");
    let sequence_mapping = match args
        .iter()
        .find_map(|x| x.strip_prefix("--sequence-height-evidence-json="))
    {
        Some(path) => {
            let bytes = std::fs::read(path)?;
            if bytes.len() > 1024 * 1024 {
                emit(
                    &json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"SEQUENCE_HEIGHT_EVIDENCE_FILE_OVER_1MIB"}),
                )?;
                return Ok(());
            }
            match SequenceHeightMap::from_json(&bytes) {
                Ok(map) => Some(map),
                Err(reason) => {
                    emit(
                        &json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"SEQUENCE_HEIGHT_EVIDENCE_INVALID","detail":reason}),
                    )?;
                    return Ok(());
                }
            }
        }
        None => None,
    };
    if args.iter().any(|x| x == "--help" || x == "-h") {
        println!("feed_shadow_live [--launch-collector] [--p4-window-path=PATH] [--inputs-dir=PATH] [--sequence-height-evidence-json=PATH]\nDefault reads a JSONL fake/outer-collector stream on stdin. Launch mode starts the vendored base observer with its T006-only exemption removed and sample-target=0; it opens one official-feed and one 8548 observer connection. Sequence mapping is blocked unless explicit adjacent hash-linked evidence is supplied.");
        return Ok(());
    }
    if p4_present(p4_path) {
        let started = Instant::now();
        emit(
            &json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"P4_WINDOW_PRESENT_AT_START","path":p4_path,"mono_ns":mono_ns(started)}),
        )?;
        return Ok(());
    }
    if launch {
        match root_usage_pct() {
            Some(used) if used > 85 => {
                emit(
                    &json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"ROOT_DISK_OVER_85_PERCENT","root_used_pct":used}),
                )?;
                return Ok(());
            }
            None => {
                emit(
                    &json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"ROOT_USAGE_UNAVAILABLE"}),
                )?;
                return Ok(());
            }
            _ => {}
        }
    }
    let (tx, rx) = mpsc::sync_channel(128);
    let backlog = Arc::new(AtomicBool::new(false));
    let queued_bytes = Arc::new(AtomicUsize::new(0));
    let child = if launch {
        if p4_present(p4_path) {
            emit(
                &json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"P4_WINDOW_PRESENT_BEFORE_SPAWN","path":p4_path}),
            )?;
            return Ok(());
        }
        match root_usage_pct() {
            Some(used) if used > 85 => {
                emit(
                    &json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"ROOT_DISK_OVER_85_PERCENT_BEFORE_SPAWN","root_used_pct":used}),
                )?;
                return Ok(());
            }
            None => {
                emit(
                    &json!({"schema":"feed_shadow_live.event.v1","kind":"guard_trip","reason":"ROOT_USAGE_UNAVAILABLE_BEFORE_SPAWN"}),
                )?;
                return Ok(());
            }
            _ => {}
        }
        let mut c = start_collector(inputs_dir, p4_path).map_err(io::Error::other)?;
        let child_pid = c.id();
        let stdout = c.stdout.take().ok_or("collector stdout unavailable")?;
        read_child_lines(
            stdout,
            "collector",
            tx.clone(),
            backlog.clone(),
            queued_bytes.clone(),
            Some(child_pid),
        );
        Some(c)
    } else {
        let stdin = io::stdin();
        read_child_lines(
            stdin,
            "collector",
            tx.clone(),
            backlog.clone(),
            queued_bytes.clone(),
            None,
        );
        None
    };
    // Launch mode is only a same-host candidate; the collector's reported clock implementation must match.
    process_events(
        rx,
        tx,
        child,
        p4_path,
        launch && cfg!(target_os = "linux"),
        launch,
        sequence_mapping,
        backlog,
        queued_bytes,
    )
    .map_err(io::Error::other)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn channels_ready_has_bounded_startup_grace_only() {
        assert!(!channels_ready_timed_out(
            true,
            false,
            CHANNELS_READY_TIMEOUT
        ));
        assert!(channels_ready_timed_out(
            true,
            false,
            CHANNELS_READY_TIMEOUT + Duration::from_nanos(1)
        ));
        assert!(!channels_ready_timed_out(
            true,
            true,
            CHANNELS_READY_TIMEOUT + Duration::from_secs(1)
        ));
        assert!(!channels_ready_timed_out(
            false,
            false,
            CHANNELS_READY_TIMEOUT + Duration::from_secs(1)
        ));
    }

    #[test]
    fn vendored_collector_has_normal_p4_guard_and_no_8547_sampler() {
        let script = safe_collector_body().unwrap();
        assert!(script.contains("check_p4_window(self.guard_path)"));
        assert!(!script.contains("args.p4_window_path=''"));
        assert!(!script.contains("class T006Collector"));
        assert!(!script.contains("eth_getBlockByNumber"));
        assert!(script.contains("\"feed_host\": self.args.feed_host"));
        let source = include_str!("main.rs");
        assert!(source.contains("\"--sample-target\",\n            \"0\""));
        assert!(source.contains("\"--max-rps\",\n            \"1.0\""));
    }

    #[test]
    fn saturated_pipe_is_declared_stop_after_one_second() {
        let (tx, _rx) = mpsc::sync_channel::<u8>(0);
        let backlog = AtomicBool::new(false);
        let mut child = Command::new("python3")
            .args(["-c", "import time; time.sleep(30)"])
            .spawn()
            .expect("start disposable local pipe-race child");
        let start = Instant::now();
        assert!(!send_bounded(&tx, 1, &backlog, Some(child.id())));
        assert!(backlog.load(Ordering::SeqCst));
        assert!(start.elapsed() >= PIPE_BACKLOG_LIMIT);
        assert!(start.elapsed() < Duration::from_secs(2));
        let status = child.wait().unwrap();
        assert!(
            !status.success(),
            "backlogged collector child must be terminated"
        );
    }

    #[test]
    fn fake_probe_receives_channels_ready_handshake_and_isolated_exit() {
        let start = json!({"kind":"start","feed_host":"feed.mainnet.chain.robinhood.com"});
        let ready = json!({"kind":"channels_ready","mono_ns":123});
        let handshake = make_probe_ready_event(&start, &ready, 456);
        assert_eq!(handshake["collector"]["kind"], "channels_ready");
        assert_eq!(
            handshake["collector_start"]["feed_host"],
            "feed.mainnet.chain.robinhood.com"
        );
        assert_eq!(handshake["received_mono_ns"], 456);
        let fake_source = r#"
import json,sys
event=json.loads(sys.stdin.readline())
assert event["collector"]["kind"] == "channels_ready"
assert event["collector_start"]["feed_host"] == "feed.mainnet.chain.robinhood.com"
print(json.dumps({"kind":"probe_stop","reason":"FAKE_COMPLETED","retry_count":0}),flush=True)
"#;
        let mut child = spawn_inmemory_probe(fake_source, &handshake).unwrap();
        let mut output = String::new();
        child
            .stdout
            .take()
            .unwrap()
            .read_to_string(&mut output)
            .unwrap();
        let status = child.wait().unwrap();
        assert!(status.success());
        let probe_record: Value = serde_json::from_str(output.trim()).unwrap();
        let envelope = feed_shadow_live::probe_event_envelope(probe_record, 789);
        assert_eq!(envelope["source"], "arbos_probe");
        assert_eq!(envelope["probe"]["kind"], "probe_stop");
        let state = ObservationState::new(true);
        assert_eq!(state.summary()["feed_count"], 0);
        assert_eq!(state.summary()["actual_trigger_log_count"], 0);
        assert_eq!(state.summary()["qualified_prediction_count"], 0);
        assert_eq!(state.summary()["actual_net_count"], Value::Null);
    }

    #[test]
    fn failed_fake_probe_exit_is_waited_and_not_a_health_event() {
        let handshake = make_probe_ready_event(
            &json!({"feed_host":"feed.mainnet.chain.robinhood.com"}),
            &json!({"kind":"channels_ready","mono_ns":1}),
            2,
        );
        let fake_source = "import json,sys; json.loads(sys.stdin.readline()); print(json.dumps({'kind':'probe_stop','reason':'FAKE_ERROR'}),flush=True); sys.exit(2)";
        let mut child = spawn_inmemory_probe(fake_source, &handshake).unwrap();
        let mut output = String::new();
        child
            .stdout
            .take()
            .unwrap()
            .read_to_string(&mut output)
            .unwrap();
        let status = child.wait().unwrap();
        assert_eq!(status.code(), Some(2));
        let state = ObservationState::new(true);
        assert_eq!(state.feed_count, 0);
        assert_eq!(state.head_count, 0);
        assert_eq!(state.cache_miss_count, 0);
    }

    #[test]
    fn vendored_real_probe_rejects_wrong_feed_handshake_before_rpc() {
        let handshake = make_probe_ready_event(
            &json!({"kind":"start","feed_host":"wrong.example"}),
            &json!({"kind":"channels_ready","mono_ns":1}),
            2,
        );
        // Keep the vendored probe source intact; only make its disk gate deterministic in this
        // local fixture. The HTTP transport remains real code but receives no valid handshake,
        // so its call method cannot be reached.
        let bootstrap = PROBE_BOOTSTRAP.replace(
            "fd=sys.stdin.fileno()",
            "os.statvfs=lambda _: type('Stat',(),{'f_blocks':1000,'f_bfree':500,'f_bavail':500})()\nfd=sys.stdin.fileno()",
        );
        let mut child =
            spawn_inmemory_probe_with_bootstrap(ARBOS_PROBE, &handshake, &bootstrap).unwrap();
        let mut output = String::new();
        child
            .stdout
            .take()
            .unwrap()
            .read_to_string(&mut output)
            .unwrap();
        let status = child.wait().unwrap();
        assert_eq!(status.code(), Some(1));
        let record: Value = serde_json::from_str(output.trim()).unwrap();
        assert_eq!(record["kind"], "probe_stop");
        assert_eq!(record["reason"], "OBSERVER_FEED_HOST_UNKNOWN_OR_MISMATCH");
        assert_eq!(record["retry_count"], 0);
        // The probe's only RPC calls occur after read_ready_event validates this handshake.
        assert!(!output.contains("rpc_call"));
    }
}
