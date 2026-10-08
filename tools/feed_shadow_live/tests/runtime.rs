use std::io::Write;
use std::process::{Command, Stdio};

fn run_with(input: &str, p4: &str) -> String {
    let mut child = Command::new(env!("CARGO_BIN_EXE_feed_shadow_live"))
        .arg(format!("--p4-window-path={p4}"))
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .expect("run local fake-transport process");
    child
        .stdin
        .take()
        .unwrap()
        .write_all(input.as_bytes())
        .unwrap();
    let output = child.wait_with_output().unwrap();
    assert!(output.status.success());
    String::from_utf8(output.stdout).unwrap()
}

#[test]
fn p4_guard_refuses_before_consuming_fake_stream() {
    let output = run_with("{\"kind\":\"channels_ready\"}\n", "/dev/null");
    assert!(output.contains("P4_WINDOW_PRESENT_AT_START"));
    assert!(!output.contains("\"kind\":\"observed\""));
}

#[test]
fn pipe_close_before_ready_is_reported_incomplete() {
    let output = run_with("", "/dev/null/not-a-directory");
    assert!(output.contains("\"early_pipe_close\":true"));
    assert!(output.contains("\"decision_status\":\"DEGENERATE\""));
}

#[test]
fn simulation_arriving_before_channels_ready_is_refused() {
    let input = "{\"kind\":\"simulation_input\",\"input\":{}}\n";
    let output = run_with(input, "/dev/null/not-a-directory");
    assert!(output.contains("REFUSED_BEFORE_CHANNELS_READY"));
    assert!(!output.contains("\"kind\":\"rpc_plan\""));
}

#[test]
fn fake_transport_keeps_log_denominator_separate_from_predictions() {
    let input = concat!(
        "{\"kind\":\"channels_ready\",\"mono_ns\":1}\n",
        "{\"kind\":\"feed\",\"seq\":10,\"mono_ns\":2}\n",
        "{\"kind\":\"logs\",\"block\":\"0x20\",\"mono_ns\":3}\n",
        "{\"kind\":\"head\",\"block_number\":10,\"mono_ns\":4}\n",
        "{\"kind\":\"end\",\"status\":\"COMPLETED\"}\n",
    );
    let output = run_with(input, "/dev/null/not-a-directory");
    assert!(output.contains("\"actual_trigger_log_count\":1"));
    assert!(output.contains("\"actual_blocks_with_logs\":1"));
    assert!(output.contains("\"qualified_prediction_count\":0"));
    assert!(output.contains("\"actual_net_count\":null"));
    assert!(output.contains("\"actual_hitrate\":null"));
}
