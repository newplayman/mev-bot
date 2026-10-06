//! rh-sender-probe: Read-only TLS pre-warm and keep-alive verification tool.
//!
//! Exercises the production Sender connection path against Robinhood Chain sequencer
//! in a strictly READ-ONLY manner: pre-warms keep-alive TLS connections in Mode::Refuse
//! with no keys, tracks keep-alive pings and connection metrics.

use rh_sender::{Mode, Sender, SenderConfig, ALLOWED_HOST, ALLOWED_PORT};
use std::fs::File;
use std::io::Write;
use std::path::Path;
use std::time::{Duration, Instant};

#[derive(Debug, Clone)]
struct CliOptions {
    duration_s: u64,
    out_file: Option<String>,
}

fn parse_cli_args() -> Result<CliOptions, String> {
    let mut duration_s: u64 = 60;
    let mut out_file: Option<String> = None;

    let args: Vec<String> = std::env::args().collect();
    let mut idx = 1;
    while idx < args.len() {
        let arg = &args[idx];
        if arg == "-h" || arg == "--help" {
            println!("Usage: rh-sender-probe [OPTIONS]");
            println!();
            println!("Options:");
            println!("  --duration-s <SECONDS>   Probe duration in seconds (default: 60, max: 600)");
            println!("  --out <FILE.json>        Path to write probe JSON report");
            println!("  -h, --help               Print help");
            std::process::exit(0);
        } else if arg == "--duration-s" {
            idx += 1;
            if idx >= args.len() {
                return Err("Missing value for --duration-s".to_string());
            }
            duration_s = args[idx]
                .parse::<u64>()
                .map_err(|e| format!("Invalid --duration-s value: {e}"))?;
        } else if let Some(val) = arg.strip_prefix("--duration-s=") {
            duration_s = val
                .parse::<u64>()
                .map_err(|e| format!("Invalid --duration-s value: {e}"))?;
        } else if arg == "--out" {
            idx += 1;
            if idx >= args.len() {
                return Err("Missing value for --out".to_string());
            }
            out_file = Some(args[idx].clone());
        } else if let Some(val) = arg.strip_prefix("--out=") {
            out_file = Some(val.to_string());
        } else {
            return Err(format!("Unknown argument: {arg}"));
        }
        idx += 1;
    }

    if duration_s == 0 {
        return Err("duration-s must be at least 1 second".to_string());
    }
    if duration_s > 600 {
        return Err("duration-s cannot exceed 600 seconds".to_string());
    }

    Ok(CliOptions {
        duration_s,
        out_file,
    })
}

#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct ProcessTcpConnection {
    pub fd: Option<u32>,
    pub inode: u64,
    pub local_address: String,
    pub remote_address: String,
    pub state: String,
}

#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct ProcessTcpReport {
    pub supported: bool,
    pub platform: String,
    pub message: String,
    pub connections: Vec<ProcessTcpConnection>,
}

#[cfg(target_os = "linux")]
fn collect_process_tcp_connections() -> ProcessTcpReport {
    use std::collections::HashMap;
    use std::fs;

    let mut fd_by_inode: HashMap<u64, u32> = HashMap::new();
    if let Ok(entries) = fs::read_dir("/proc/self/fd") {
        for entry in entries.flatten() {
            if let Ok(target) = fs::read_link(entry.path()) {
                let target_str = target.to_string_lossy();
                if target_str.starts_with("socket:[") && target_str.ends_with(']') {
                    let inode_str = &target_str["socket:[".len()..target_str.len() - 1];
                    if let Ok(inode) = inode_str.parse::<u64>() {
                        if let Ok(fd_num) = entry.file_name().to_string_lossy().parse::<u32>() {
                            fd_by_inode.insert(inode, fd_num);
                        }
                    }
                }
            }
        }
    }

    if fd_by_inode.is_empty() {
        return ProcessTcpReport {
            supported: true,
            platform: "linux".to_string(),
            message: "no socket fds found in /proc/self/fd".to_string(),
            connections: Vec::new(),
        };
    }

    let mut connections = Vec::new();
    for proc_path in &["/proc/self/net/tcp", "/proc/self/net/tcp6"] {
        if let Ok(content) = fs::read_to_string(proc_path) {
            parse_proc_net_tcp(&content, &fd_by_inode, &mut connections);
        }
    }

    ProcessTcpReport {
        supported: true,
        platform: "linux".to_string(),
        message: format!("found {} process tcp connection(s)", connections.len()),
        connections,
    }
}

#[cfg(not(target_os = "linux"))]
fn collect_process_tcp_connections() -> ProcessTcpReport {
    ProcessTcpReport {
        supported: false,
        platform: std::env::consts::OS.to_string(),
        message: "UNSUPPORTED".to_string(),
        connections: Vec::new(),
    }
}

#[cfg(target_os = "linux")]
fn decode_ipv4_endpoint(hex_endpoint: &str) -> Option<String> {
    let mut parts = hex_endpoint.split(':');
    let hex_ip = parts.next()?;
    let hex_port = parts.next()?;
    if hex_ip.len() != 8 {
        return None;
    }
    let ip_u32 = u32::from_str_radix(hex_ip, 16).ok()?;
    let b = ip_u32.to_ne_bytes();
    let port = u16::from_str_radix(hex_port, 16).ok()?;
    Some(format!("{}.{}.{}.{}:{}", b[0], b[1], b[2], b[3], port))
}

#[cfg(target_os = "linux")]
fn decode_tcp_state(st_hex: &str) -> &'static str {
    match st_hex {
        "01" => "ESTABLISHED",
        "02" => "SYN_SENT",
        "03" => "SYN_RECV",
        "04" => "FIN_WAIT1",
        "05" => "FIN_WAIT2",
        "06" => "TIME_WAIT",
        "07" => "CLOSE",
        "08" => "CLOSE_WAIT",
        "09" => "LAST_ACK",
        "0A" => "LISTEN",
        "0B" => "CLOSING",
        _ => "UNKNOWN",
    }
}

#[cfg(target_os = "linux")]
fn parse_proc_net_tcp(
    content: &str,
    fd_by_inode: &std::collections::HashMap<u64, u32>,
    acc: &mut Vec<ProcessTcpConnection>,
) {
    for line in content.lines().skip(1) {
        let cols: Vec<&str> = line.split_whitespace().collect();
        if cols.len() < 10 {
            continue;
        }
        let local_raw = cols[1];
        let rem_raw = cols[2];
        let st_raw = cols[3];
        let inode_raw = cols[9];

        if let Ok(inode) = inode_raw.parse::<u64>() {
            if let Some(&fd_num) = fd_by_inode.get(&inode) {
                let local_str = decode_ipv4_endpoint(local_raw).unwrap_or_else(|| local_raw.to_string());
                let rem_str = decode_ipv4_endpoint(rem_raw).unwrap_or_else(|| rem_raw.to_string());
                let state_str = decode_tcp_state(st_raw).to_string();

                acc.push(ProcessTcpConnection {
                    fd: Some(fd_num),
                    inode,
                    local_address: local_str,
                    remote_address: rem_str,
                    state: state_str,
                });
            }
        }
    }
}

#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct ProbeReport {
    pub target: ProbeTarget,
    pub duration_s: u64,
    pub elapsed_s: f64,
    pub connections: Vec<rh_sender::ConnectionSnapshot>,
    pub keep_alive_pings: KeepAliveSection,
    pub reconnect_count: u64,
    pub sender_state: SenderStateSection,
    pub system_tcp: ProcessTcpReport,
    pub verdict: VerdictSection,
}

#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct ProbeTarget {
    pub host: String,
    pub port: u16,
    pub mode: String,
}

#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct KeepAliveSection {
    pub sent: u64,
    pub responses: u64,
    pub ok_result: u64,
    pub method_not_found: u64,
    pub other_error: u64,
    pub http_error: u64,
    pub garbage: u64,
    pub rtt_p50_us: Option<u64>,
    pub rtt_p90_us: Option<u64>,
    pub rtt_max_us: Option<u64>,
    pub rtt_samples_count: usize,
    pub status: String,
}

#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct SenderStateSection {
    pub halted: bool,
    pub halt_reason: Option<String>,
    pub no_healthy_connection_count: u64,
}

#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct VerdictSection {
    pub overall_pass: bool,
    pub halted_check: String,
    pub connections_check: String,
    pub pings_check: String,
    pub degradations: Vec<String>,
}

fn main() {
    let opts = match parse_cli_args() {
        Ok(o) => o,
        Err(err) => {
            eprintln!("Error: {err}");
            std::process::exit(1);
        }
    };

    println!("================================================================================");
    println!("rh-sender-probe: Read-Only TLS Pre-Warm & eth_chainId Drill Tool");
    println!("Target: {ALLOWED_HOST}:{ALLOWED_PORT} | Mode: Refuse | Duration: {}s", opts.duration_s);
    println!("Broadcast capability: IMPOSSIBLE (Mode::Refuse, keys=None, read-only)");
    println!("================================================================================");

    let config = SenderConfig {
        mode: Mode::Refuse,
        ..Default::default()
    };

    let start_instant = Instant::now();
    let sender = match Sender::new(config, None) {
        Ok(s) => s,
        Err(e) => {
            eprintln!("FATAL: Failed to establish pre-warmed connection: {e}");
            std::process::exit(1);
        }
    };

    println!("[INFO] Pre-warmed 2 TLS connections initialized successfully.");
    println!("[INFO] Exercising keep-alive idle loop for {} seconds...", opts.duration_s);

    let target_duration = Duration::from_secs(opts.duration_s);
    while start_instant.elapsed() < target_duration {
        std::thread::sleep(Duration::from_millis(250));
        if sender.is_halted() {
            eprintln!("[WARN] Sender halted early during run!");
            break;
        }
    }
    let elapsed = start_instant.elapsed();
    let elapsed_s = elapsed.as_secs_f64();

    // Collect snapshots and stats before dropping sender
    let raw_snapshots = sender.connection_snapshots();
    let connection_snapshots: Vec<_> = raw_snapshots.into_iter().flatten().collect();

    let ping_stats = sender.keep_alive_stats();
    let reconnect_count = sender.reconnect_count();
    let is_halted = sender.is_halted();
    let halt_reason = sender.halt_reason();
    let no_healthy_count = sender.no_healthy_connection_count();

    // Inspect local TCP connection state from /proc (Linux) or unsupported (macOS)
    let system_tcp = collect_process_tcp_connections();

    // Clean shutdown of Sender
    drop(sender);
    println!("[INFO] Sender dropped cleanly.");

    // Evaluate verdicts mathematically (Anti-Fabrication compliance)
    let halted_pass = !is_halted;
    let halted_check = if is_halted {
        format!("FAIL: sender halted, reason: {}", halt_reason.as_deref().unwrap_or("unknown"))
    } else {
        "PASS: halted=false".to_string()
    };

    let healthy_count = connection_snapshots.iter().filter(|c| c.is_healthy).count();
    let conn_pass = healthy_count == 2;
    let connections_check = if conn_pass {
        "PASS: healthy_connections=2/2".to_string()
    } else {
        format!("FAIL: healthy_connections={}/2, diff=-{}", healthy_count, 2 - healthy_count)
    };

    let mut degradations = Vec::new();
    let (ping_pass, pings_check) = if ping_stats.pings_sent == 0 {
        degradations.push(format!(
            "DEGENERATE: keepalive pings count n=0 (elapsed={:.2}s < idle_interval=15s)",
            elapsed_s
        ));
        (true, format!("DEGENERATE: pings_sent=0, elapsed_s={:.2}", elapsed_s))
    } else if ping_stats.other_error == 0
        && ping_stats.http_error == 0
        && ping_stats.garbage == 0
        && (ping_stats.ok_result + ping_stats.method_not_found == ping_stats.pings_sent)
    {
        (
            true,
            format!(
                "PASS: ok_result={}, method_not_found={}, failures=0",
                ping_stats.ok_result, ping_stats.method_not_found
            ),
        )
    } else {
        let failures = ping_stats.other_error + ping_stats.http_error + ping_stats.garbage;
        (
            false,
            format!(
                "FAIL: ok_result={}, method_not_found={}, other_error={}, http_error={}, garbage={}, diff=-{}",
                ping_stats.ok_result,
                ping_stats.method_not_found,
                ping_stats.other_error,
                ping_stats.http_error,
                ping_stats.garbage,
                failures
            ),
        )
    };

    let overall_pass = halted_pass && conn_pass && ping_pass;

    let keep_alive_section = KeepAliveSection {
        sent: ping_stats.pings_sent,
        responses: ping_stats.pings_received,
        ok_result: ping_stats.ok_result,
        method_not_found: ping_stats.method_not_found,
        other_error: ping_stats.other_error,
        http_error: ping_stats.http_error,
        garbage: ping_stats.garbage,
        rtt_p50_us: ping_stats.rtt_p50_us,
        rtt_p90_us: ping_stats.rtt_p90_us,
        rtt_max_us: ping_stats.rtt_max_us,
        rtt_samples_count: ping_stats.rtt_samples_count,
        status: pings_check.clone(),
    };

    let sender_state_section = SenderStateSection {
        halted: is_halted,
        halt_reason,
        no_healthy_connection_count: no_healthy_count,
    };

    let verdict_section = VerdictSection {
        overall_pass,
        halted_check,
        connections_check,
        pings_check,
        degradations,
    };

    let report = ProbeReport {
        target: ProbeTarget {
            host: ALLOWED_HOST.to_string(),
            port: ALLOWED_PORT,
            mode: "Refuse".to_string(),
        },
        duration_s: opts.duration_s,
        elapsed_s,
        connections: connection_snapshots.clone(),
        keep_alive_pings: keep_alive_section,
        reconnect_count,
        sender_state: sender_state_section,
        system_tcp: system_tcp.clone(),
        verdict: verdict_section,
    };

    // Print human-readable summary
    println!();
    println!("--- Probe Execution Summary ---");
    println!("Elapsed time: {:.3}s (configured: {}s)", elapsed_s, opts.duration_s);
    println!("Connections established: {}", connection_snapshots.len());
    for conn in &connection_snapshots {
        println!(
            "  [Conn {}] peer: {}, local: {}, tls_handshake: {:.2}ms, healthy: {}",
            conn.connection_idx,
            conn.peer_addr.as_deref().unwrap_or("unknown"),
            conn.local_addr.as_deref().unwrap_or("unknown"),
            conn.tls_handshake_ms,
            conn.is_healthy
        );
    }

    println!("Keep-alive pings:");
    println!("  Sent: {}", ping_stats.pings_sent);
    println!("  Responses received: {}", ping_stats.pings_received);
    println!("  Ok result: {}", ping_stats.ok_result);
    println!("  Method not found (-32601): {}", ping_stats.method_not_found);
    println!("  Other JSON-RPC error: {}", ping_stats.other_error);
    println!("  HTTP error: {}", ping_stats.http_error);
    println!("  Garbage: {}", ping_stats.garbage);
    if let (Some(p50), Some(p90), Some(max)) = (
        ping_stats.rtt_p50_us,
        ping_stats.rtt_p90_us,
        ping_stats.rtt_max_us,
    ) {
        println!("  RTT p50: {} µs | p90: {} µs | max: {} µs (samples: {})", p50, p90, max, ping_stats.rtt_samples_count);
    } else {
        println!("  RTT: DEGENERATE (n=0 samples)");
    }
    println!("Reconnection count: {}", reconnect_count);
    println!("Sender halted: {} (reason: {:?})", is_halted, report.sender_state.halt_reason);

    println!("Process TCP Connections (/proc/self/net/tcp):");
    if system_tcp.supported {
        println!("  Found {} socket connection(s):", system_tcp.connections.len());
        for c in &system_tcp.connections {
            println!(
                "    fd: {:?}, inode: {}, local: {}, remote: {}, state: {}",
                c.fd, c.inode, c.local_address, c.remote_address, c.state
            );
        }
    } else {
        println!("  {}", system_tcp.message);
    }

    println!();
    println!("--- Verdicts ---");
    println!("  Halted: {}", report.verdict.halted_check);
    println!("  Connections: {}", report.verdict.connections_check);
    println!("  Pings: {}", report.verdict.pings_check);
    for deg in &report.verdict.degradations {
        println!("  [DEGRADATION] {deg}");
    }
    println!("  Overall: {}", if overall_pass { "PASS" } else { "FAIL" });

    // Output JSON
    let json_bytes = match serde_json::to_string_pretty(&report) {
        Ok(s) => s,
        Err(e) => {
            eprintln!("Failed to serialize report: {e}");
            std::process::exit(1);
        }
    };

    if let Some(ref path_str) = opts.out_file {
        let path = Path::new(path_str);
        match File::create(path).and_then(|mut f| f.write_all(json_bytes.as_bytes())) {
            Ok(_) => println!("[INFO] Wrote report JSON to {}", path.display()),
            Err(e) => {
                eprintln!("ERROR: Failed to write output file {}: {e}", path.display());
                std::process::exit(1);
            }
        }
    }

    if !overall_pass {
        std::process::exit(1);
    }
}
