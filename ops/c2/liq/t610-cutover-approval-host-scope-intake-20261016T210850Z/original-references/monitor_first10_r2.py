#!/usr/bin/env python3
"""T597 R2 review draft. Not installed or run on the target host."""
import json
import math
import os
import pathlib
import signal
import statistics
import stat
import subprocess
import time
from collections import deque
from datetime import datetime, timezone

BASE = pathlib.Path("/home/ubuntu/ohio_research/g31e-20261016T200108Z")
EXPECTED_EXE = str(BASE / "bin/g2-live-shadow")
INTERVAL_S = 20.0
FIRST_REPORT_S = 600.0
SLOPE_LIMIT_MIB_MIN = 1.0
RSS_LATCH_MIB = 800.0
RSS_HARD_MIB = 1200.0
PAUSED_REASON = "node_unhealthy_paused"
PRE_HEALTH_REASONS = ("newheads_discontinuity_", "newheads_malformed")
PRE_HEALTH_EXACT = {"feed_hash_mismatch_same_block_number", "feed_number_mismatch_same_hash"}


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def read_regular(path):
    path = pathlib.Path(path)
    st = os.lstat(path)
    if not stat.S_ISREG(st.st_mode):
        raise RuntimeError(f"not_regular:{path}")
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        opened = os.fstat(fd)
        if (st.st_dev, st.st_ino) != (opened.st_dev, opened.st_ino):
            raise RuntimeError(f"inode_changed:{path}")
        chunks = []
        while True:
            buf = os.read(fd, 65536)
            if not buf:
                return b"".join(chunks).decode("utf-8")
            chunks.append(buf)
    finally:
        os.close(fd)


def proc_identity(pid):
    root = pathlib.Path(f"/proc/{pid}")
    raw = (root / "stat").read_text()
    fields_after_comm = raw[raw.rfind(")") + 2:].split()
    start_ticks = fields_after_comm[19]
    exe = os.readlink(root / "exe")
    status = (root / "status").read_text()
    rss_kib = next(int(line.split()[1]) for line in status.splitlines()
                   if line.startswith("VmRSS:"))
    return exe, start_ticks, rss_kib / 1024.0


def target_identity():
    pid_raw = read_regular(BASE / "run.pid").strip()
    if not pid_raw.isdecimal() or int(pid_raw) <= 1:
        raise RuntimeError("run.pid_not_one_decimal_pid")
    pid = int(pid_raw)
    runs = (BASE / "runs").resolve(strict=True)
    workdir = pathlib.Path(read_regular(BASE / "run.workdir").strip()).resolve(strict=True)
    if runs not in workdir.parents:
        raise RuntimeError("run.workdir_outside_this_BASE")
    exe, ticks, rss = proc_identity(pid)
    if exe != EXPECTED_EXE:
        raise RuntimeError("new_BASE_executable_mismatch")
    return {"pid": pid, "exe": exe, "start_ticks": ticks,
            "workdir": str(workdir), "rss_mib": rss}


def identity_matches(expected, observed):
    return all(expected.get(k) == observed.get(k)
               for k in ("pid", "exe", "start_ticks", "workdir"))


def guarded_term(expected, observed, send_signal):
    """Call send_signal only after all four run identity fields match."""
    if not identity_matches(expected, observed):
        return False
    send_signal(expected["pid"], signal.SIGTERM)
    return True


def latch_stop_reasons(latched, reasons):
    latched.update(reasons)
    return sorted(latched)


def parse_event(row, state, now_mono_ns):
    """Consume one exact T570 nodestate event; return alerts and stop reasons."""
    alerts, stops = [], []
    for key in ("submit_attempts", "broadcast_count"):
        value = row.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            alerts.append(f"UNKNOWN:{key}")
        elif value > 0:
            stops.append(f"{key}_nonzero")

    reason = row.get("reason")
    outcome = row.get("outcome")
    end_ns = row.get("end_mono_ns")
    if row.get("path") != "nodestate" or not isinstance(reason, str) or not isinstance(outcome, str):
        alerts.append("UNKNOWN:node_pause_event_schema")
        return alerts, stops
    if not isinstance(end_ns, int) or isinstance(end_ns, bool) or end_ns <= 0:
        alerts.append("UNKNOWN:end_mono_ns")
        return alerts, stops

    prior_order = state.get("last_node_state_order_ns")
    if isinstance(prior_order, int) and end_ns <= prior_order:
        alerts.append("UNKNOWN:out_of_order_nodestate_event")
        return alerts, stops

    pre_health = reason in PRE_HEALTH_EXACT or reason.startswith(PRE_HEALTH_REASONS)
    if reason == PAUSED_REASON:
        if outcome != "NODESTATE_UNKNOWN":
            alerts.append("UNKNOWN:paused_event_outcome_mismatch")
        # end_mono_ns is the event's monotonic completion stamp. head_recv_* is
        # deliberately not used: new heads can arrive while the node is paused.
        if state["paused_since_mono_ns"] is None:
            state["paused_since_mono_ns"] = end_ns
            state["pause_clock_source"] = "nodestate_event_end_mono_ns"
        state["node_pause_state"] = "PAUSED"
        if isinstance(state["paused_since_mono_ns"], int):
            duration = max(0.0, (end_ns - state["paused_since_mono_ns"]) / 1e9)
            state["paused_elapsed_s"] = duration
            if duration > 60.0:
                stops.append("node_pause_gt60s")
    elif pre_health:
        if state.get("paused_since_mono_ns") is not None:
            alerts.append("UNKNOWN:pause_recovery_not_confirmed_pre_health_gate")
        state["last_event_mono_ns"] = end_ns
        state["last_node_state_order_ns"] = end_ns
        return alerts, stops
    else:
        # In g2_live_shadow.rs, ns_decide checks continuity and feed identity,
        # then node_paused, then basefee/state work. Reaching any later reason
        # proves the health check passed. Events from the reader path are not
        # accepted as recovery evidence.
        if state["paused_since_mono_ns"] is not None:
            duration = max(0.0, (end_ns - state["paused_since_mono_ns"]) / 1e9)
            state["last_node_pause_s"] = duration
            if duration > 60.0:
                stops.append("node_pause_gt60s_before_recovery")
            state["paused_since_mono_ns"] = None
            state["paused_elapsed_s"] = 0.0
            state["pause_clock_source"] = None
        state["node_pause_state"] = "RECOVERED_OR_NOT_PAUSED"
    state["last_event_mono_ns"] = end_ns
    state["last_node_state_order_ns"] = end_ns
    return alerts, stops


def parse_rollup_object(row):
    totals, node = row.get("totals"), row.get("node")
    if not isinstance(totals, dict) or not isinstance(node, dict):
        raise RuntimeError("UNKNOWN:rollup_schema")
    parsed = {"submit_attempts": totals.get("submit_attempts"),
              "broadcast_count": totals.get("broadcast_count"),
              "node_paused": node.get("paused"), "node_lag_s": node.get("lag_s")}
    if (not valid_counter(parsed["submit_attempts"]) or
            not valid_counter(parsed["broadcast_count"]) or
            not isinstance(parsed["node_paused"], bool) or
            not isinstance(parsed["node_lag_s"], (int, float)) or
            isinstance(parsed["node_lag_s"], bool)):
        raise RuntimeError("UNKNOWN:rollup_required_fields")
    parsed["window_end"] = row.get("window_end")
    parsed["order_mono_ns"] = rollup_order_mono_ns(parsed["window_end"])
    return parsed


def rollup_order_mono_ns(window_end):
    if not isinstance(window_end, str):
        raise RuntimeError("UNKNOWN:rollup_window_end")
    try:
        stamp = datetime.fromisoformat(window_end.replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            raise ValueError("timezone_missing")
        utc_stamp = stamp.astimezone(timezone.utc)
        delta = utc_stamp - datetime(1970, 1, 1, tzinfo=timezone.utc)
        wall_ns = ((delta.days * 86400 + delta.seconds) * 1_000_000_000
                   + delta.microseconds * 1000)
    except (ValueError, OverflowError, OSError) as exc:
        raise RuntimeError("UNKNOWN:rollup_window_end") from exc
    return wall_ns - (time.time_ns() - time.monotonic_ns())


def apply_rollup_state(parsed, state, observed_mono_ns):
    """Rollups are hourly; use them as explicit state evidence, never infer onset."""
    alerts = []
    order_ns = parsed.get("order_mono_ns")
    if not isinstance(order_ns, int) or isinstance(order_ns, bool):
        return ["UNKNOWN:rollup_timestamp_unorderable"]
    prior_order = state.get("last_node_state_order_ns")
    if isinstance(prior_order, int) and order_ns <= prior_order:
        return ["UNKNOWN:stale_or_ambiguous_rollup_snapshot"]
    prior = state.get("rollup_node_paused")
    state["last_node_state_order_ns"] = order_ns
    state["rollup_node_paused"] = parsed["node_paused"]
    if parsed["node_paused"]:
        state["node_pause_state"] = "PAUSED_ROLLUP_UNKNOWN_ONSET"
        if state.get("paused_since_mono_ns") is None:
            state["paused_since_mono_ns"] = order_ns
            state["pause_clock_source"] = "rollup_observed_lower_bound"
            alerts.append("UNKNOWN:rollup_pause_onset_not_observed")
    elif (prior is True and state.get("paused_since_mono_ns") is not None
          and state.get("pause_clock_source") == "rollup_observed_lower_bound"):
        duration = max(0.0, (order_ns - state["paused_since_mono_ns"]) / 1e9)
        state["last_node_pause_s"] = duration
        if duration > 60.0:
            state["rollup_pause_exceeded_60s"] = True
        state["paused_since_mono_ns"] = None
        state["paused_elapsed_s"] = 0.0
        state["pause_clock_source"] = None
        state["node_pause_state"] = "RECOVERED_BY_ROLLUP"
    elif (prior is True and state.get("paused_since_mono_ns") is not None
          and state.get("pause_clock_source") == "nodestate_event_end_mono_ns"):
        alerts.append("UNKNOWN:rollup_recovery_without_healthy_event")
    return alerts


def order_state_observations(event_rows, rollup_rows):
    """Merge event and rollup snapshots by their source timestamps; unknown time stays unordered."""
    ordered, unordered_events, unordered_rollups, alerts = [], [], [], []
    for row in event_rows:
        stamp = row.get("end_mono_ns")
        if isinstance(stamp, int) and not isinstance(stamp, bool) and stamp > 0:
            ordered.append((stamp, 0, "event", row))
        else:
            unordered_events.append(row)
    for row in rollup_rows:
        try:
            parsed = parse_rollup_object(row)
            ordered.append((parsed["order_mono_ns"], 1, "rollup", parsed))
        except Exception as exc:
            alerts.append(f"UNKNOWN:rollup_order:{type(exc).__name__}")
            totals = row.get("totals") if isinstance(row, dict) else None
            if isinstance(totals, dict):
                unordered_rollups.append(totals)
    ordered.sort(key=lambda item: (item[0], item[1]))
    return ordered, unordered_events, unordered_rollups, alerts


def evaluate_sample(state, sample, slope):
    reasons = []
    if slope is not None and slope > SLOPE_LIMIT_MIB_MIN:
        state["slope_latched"] = True
    if sample.get("submit_nonzero") is True:
        reasons.append("submit_nonzero")
    ports = ("connections_9642", "connections_8548")
    for key in ports:
        value = sample.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            reasons.append(f"UNKNOWN:{key}")
        elif value > 1:
            reasons.append(f"{key}_gt1")
    if any(reason.startswith("UNKNOWN:connections_") for reason in reasons):
        reasons.append("UNKNOWN:connection_sample")
    if not isinstance(sample.get("rss_mib"), (int, float)):
        reasons.append("UNKNOWN:rss_sample")
    elif sample["rss_mib"] > RSS_HARD_MIB:
        reasons.append("rss_gt1200_mib")
    if not isinstance(sample.get("load1"), (int, float)):
        reasons.append("UNKNOWN:load_sample")
    else:
        state["load_streak"] = state["load_streak"] + 1 if sample["load1"] > 1.8 else 0
    if state["load_streak"] >= 3:
        reasons.append("load_gt1_8_three_samples")
    if sample.get("permanent_stop") is True or sample.get("run_stop") is True:
        reasons.append("STOP_flag")
    if sample.get("rollup_node_paused") is True:
        state["rollup_node_paused_seen"] = True
    if sample.get("node_pause_elapsed_s") is not None and sample["node_pause_elapsed_s"] > 60.0:
        reasons.append("node_pause_gt60s")
    if state["slope_latched"] and sample.get("rss_mib", 0) >= RSS_LATCH_MIB:
        reasons.append("latched_slope_gt1_and_rss_ge800")
    return list(dict.fromkeys(reasons))


def report_due(elapsed_s, run_alive, state):
    """Emit first-window report once; do not stop monitoring a live run."""
    emit = elapsed_s >= FIRST_REPORT_S and not state["first_report_done"]
    if emit:
        state["first_report_done"] = True
    return emit, bool(run_alive)


def ols_slope(points):
    if len(points) < 3:
        return None
    xs = [(t - points[0][0]) / 60.0 for t, _ in points]
    ys = [rss for _, rss in points]
    xm, ym = statistics.mean(xs), statistics.mean(ys)
    denom = sum((x - xm) ** 2 for x in xs)
    if denom == 0:
        return None
    return sum((x - xm) * (y - ym) for x, y in zip(xs, ys)) / denom


def endpoint_slope(points):
    if len(points) < 2 or points[-1][0] <= points[0][0]:
        return None
    return (points[-1][1] - points[0][1]) / ((points[-1][0] - points[0][0]) / 60.0)


class JsonlTail:
    """Incremental reader for one fixed file; no rglob and no own-output scan."""
    def __init__(self, path):
        self.path = pathlib.Path(path)
        self.fd = None
        self.inode = None
        self.offset = 0
        self.partial = b""

    def read_new(self):
        if self.fd is None:
            st = os.lstat(self.path)
            if not stat.S_ISREG(st.st_mode):
                raise RuntimeError(f"not_regular:{self.path}")
            self.fd = os.open(self.path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            opened = os.fstat(self.fd)
            if (st.st_dev, st.st_ino) != (opened.st_dev, opened.st_ino):
                raise RuntimeError("jsonl_inode_changed_on_open")
            self.inode = (st.st_dev, st.st_ino)
        st = os.lstat(self.path)
        if not stat.S_ISREG(st.st_mode) or (st.st_dev, st.st_ino) != self.inode:
            raise RuntimeError("jsonl_path_replaced_or_not_regular")
        raw = os.pread(self.fd, max(0, st.st_size - self.offset), self.offset)
        self.offset += len(raw)
        data = self.partial + raw
        lines = data.split(b"\n")
        self.partial = lines.pop()
        rows = []
        for line in lines:
            if line:
                rows.append(json.loads(line))
        return rows


def read_rollup(path):
    """Exact T570 rollup schema: totals.submit_attempts/broadcast_count, node.paused/lag_s."""
    row = json.loads(pathlib.Path(path).read_text())
    return parse_rollup_object(row)


def valid_counter(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def read_summary(path):
    """Exact T570 exit summary schema: root counters and nodestate.nodews.permanent_stop."""
    row = json.loads(read_regular(path))
    ns = row.get("nodestate")
    nodews = ns.get("nodews") if isinstance(ns, dict) else None
    return read_summary_from_object(row)


def read_summary_from_object(row):
    """Parse the exact LIVE_SHADOW_SUMMARY JSON emitted by the frozen runner."""
    ns = row.get("nodestate")
    nodews = ns.get("nodews") if isinstance(ns, dict) else None
    result = {"submit_attempts": row.get("submit_attempts"),
              "broadcast_count": row.get("broadcast_count"),
              "permanent_stop": nodews.get("permanent_stop") if isinstance(nodews, dict) else None,
              "exit_reason": row.get("exit_reason")}
    if (not valid_counter(result["submit_attempts"]) or
            not valid_counter(result["broadcast_count"]) or
            not isinstance(result["permanent_stop"], bool) or
            not isinstance(result["exit_reason"], str)):
        raise RuntimeError("UNKNOWN:summary_required_fields")
    return result


def connection_count(port):
    result = subprocess.run(
        ["ss", "-Htn", "state", "established", f"( dport = :{port} )"],
        capture_output=True, text=True, timeout=3, check=False)
    if result.returncode:
        raise RuntimeError(f"UNKNOWN:ss_{port}_rc_{result.returncode}")
    return sum(bool(line.strip()) for line in result.stdout.splitlines())


def write_record(fd, value):
    data = (json.dumps(value, sort_keys=True) + "\n").encode("utf-8")
    os.write(fd, data)
    os.fsync(fd)


def read_tail_regular(path, limit=32768):
    path = pathlib.Path(path)
    before = os.lstat(path)
    if not stat.S_ISREG(before.st_mode):
        raise RuntimeError(f"not_regular:{path}")
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        opened = os.fstat(fd)
        if (before.st_dev, before.st_ino) != (opened.st_dev, opened.st_ino):
            raise RuntimeError(f"inode_changed:{path}")
        start = max(0, opened.st_size - limit)
        return os.pread(fd, opened.st_size - start, start).decode("utf-8", "replace")
    finally:
        os.close(fd)


def finalize_after_exit(workdir, run_id, fd, final_window_s=5.0, flag_path=None,
                        monotonic_fn=time.monotonic, sleep_fn=time.sleep):
    """Observe only the exact run summary/logs and delayed launcher flag for 5s."""
    deadline = monotonic_fn() + final_window_s
    flag = pathlib.Path(flag_path) if flag_path else BASE / "PERMANENT_STOP.flag"
    summary_path = pathlib.Path(workdir) / "summary.json"
    out_path, err_path = BASE / "logs" / f"{run_id}.out", BASE / "logs" / f"{run_id}.err"
    summary = None
    summary_error = None
    flag_present = False
    while monotonic_fn() <= deadline:
        flag_present = flag_present or os.path.lexists(flag)
        try:
            if summary_path.exists() and not summary_path.is_symlink():
                summary = read_summary(summary_path)
                summary_error = None
        except Exception as exc:
            summary = None
            summary_error = f"UNKNOWN:summary:{type(exc).__name__}"
        sleep_fn(min(0.25, max(0.0, deadline - monotonic_fn())))
    flag_present = flag_present or os.path.lexists(flag)
    outputs = {}
    for label, path in (("out_tail", out_path), ("err_tail", err_path)):
        try:
            st = os.lstat(path)
            if not stat.S_ISREG(st.st_mode):
                outputs[label] = "UNKNOWN:not_regular"
            else:
                outputs[label] = read_tail_regular(path)
        except FileNotFoundError:
            outputs[label] = "UNKNOWN:missing"
    logged_summary = None
    logged_summary_error = None
    if isinstance(outputs.get("out_tail"), str):
        for line in reversed(outputs["out_tail"].splitlines()):
            prefix = "LIVE_SHADOW_SUMMARY "
            if line.startswith(prefix):
                try:
                    logged_summary = read_summary_from_object(json.loads(line[len(prefix):]))
                except Exception as exc:
                    logged_summary_error = f"UNKNOWN:LIVE_SHADOW_SUMMARY:{type(exc).__name__}"
                break
    alerts = []
    if summary is None:
        alerts.append(summary_error or "UNKNOWN:summary.json_missing_or_unreadable")
    if logged_summary is None:
        alerts.append(logged_summary_error or "UNKNOWN:LIVE_SHADOW_SUMMARY_missing_or_unreadable")
    for label, value in outputs.items():
        if not isinstance(value, str):
            alerts.append(f"UNKNOWN:{label}")
        elif value.startswith("UNKNOWN:"):
            alerts.append(value)
    write_record(fd, {"run_end_utc": utc_now(), "final_window_s": 5,
                      "permanent_stop_flag": flag_present,
                      "summary_file": summary, "summary_stdout": logged_summary,
                      "alerts": alerts,
                      "out": outputs["out_tail"], "err": outputs["err_tail"],
                      "auto_restart": False})


def main():
    ident = target_identity()
    pid, workdir = ident["pid"], pathlib.Path(ident["workdir"])
    run_id = workdir.name
    log_path = workdir / "monitor-first10-r2.jsonl"
    fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    event_tail = JsonlTail(workdir / "nodestate-events.jsonl")
    rollup_tail = JsonlTail(workdir / "rollup.jsonl")
    state = {"paused_since_mono_ns": None, "paused_elapsed_s": None,
             "last_node_pause_s": None, "last_event_mono_ns": None,
             "node_pause_state": "UNKNOWN", "slope_latched": False,
             "first_report_done": False, "load_streak": 0}
    start = time.monotonic()
    samples, first_window, slope_window = [], [], deque()
    event_seen = False
    term_sent = False
    latched_stop_reasons = set()
    try:
        while True:
            elapsed = time.monotonic() - start
            try:
                observed = target_identity()
                if not identity_matches(ident, observed):
                    write_record(fd, {"utc": utc_now(), "alert": "UNKNOWN:target_identity_changed",
                                      "expected": ident, "observed": observed, "signal_sent": False})
                    return
            except FileNotFoundError:
                if pathlib.Path(f"/proc/{pid}").exists():
                    write_record(fd, {"utc": utc_now(), "alert": "UNKNOWN:run_identity_file_missing_while_pid_alive",
                                      "signal_sent": False})
                    return
                finalize_after_exit(workdir, run_id, fd)
                return
            except ProcessLookupError:
                finalize_after_exit(workdir, run_id, fd)
                return
            except Exception as exc:
                write_record(fd, {"utc": utc_now(), "alert": f"UNKNOWN:target_identity:{type(exc).__name__}",
                                  "signal_sent": False})
                return

            alerts, event_stops = [], []
            try:
                rows = event_tail.read_new()
            except FileNotFoundError:
                rows = []
                alerts.append("UNKNOWN:nodestate-events.jsonl_missing")
            except Exception as exc:
                rows = []
                alerts.append(f"UNKNOWN:nodestate-events.jsonl:{type(exc).__name__}")

            try:
                rollups = rollup_tail.read_new()
            except FileNotFoundError:
                rollups = []
                alerts.append("UNKNOWN:rollup.jsonl_not_yet_seen")
            except Exception as exc:
                rollups = []
                alerts.append(f"UNKNOWN:rollup.jsonl:{type(exc).__name__}")

            ordered, unordered_events, unordered_rollups, order_alerts = order_state_observations(rows, rollups)
            alerts.extend(order_alerts)
            for _, _, kind, item in ordered:
                if kind == "event":
                    event_seen = True
                    a, s = parse_event(item, state, time.monotonic_ns())
                    alerts.extend(a); event_stops.extend(s)
                else:
                    alerts.extend(apply_rollup_state(item, state, time.monotonic_ns()))
                    if item["submit_attempts"] > 0 or item["broadcast_count"] > 0:
                        event_stops.append("rollup_submit_or_broadcast_nonzero")
            for item in unordered_events:
                event_seen = True
                a, s = parse_event(item, state, time.monotonic_ns())
                alerts.extend(a); event_stops.extend(s)
            for totals in unordered_rollups:
                for key in ("submit_attempts", "broadcast_count"):
                    value = totals.get(key)
                    if valid_counter(value) and value > 0:
                        event_stops.append("rollup_submit_or_broadcast_nonzero")

            rss = observed.get("rss_mib")
            load = c9642 = c8548 = None
            try:
                load = float(pathlib.Path("/proc/loadavg").read_text().split()[0])
            except Exception as exc:
                alerts.append(f"UNKNOWN:load_sample:{type(exc).__name__}")
            try:
                c9642 = connection_count(9642)
            except Exception as exc:
                alerts.append(f"UNKNOWN:connections_9642:{type(exc).__name__}")
            try:
                c8548 = connection_count(8548)
            except Exception as exc:
                alerts.append(f"UNKNOWN:connections_8548:{type(exc).__name__}")

            mono_now = time.monotonic()
            sample = {"utc": utc_now(), "elapsed_s": elapsed, "rss_mib": rss, "load1": load,
                      "connections_9642": c9642, "connections_8548": c8548,
                      "event_rows_seen": event_seen, "node_pause_state": state["node_pause_state"],
                      "node_pause_elapsed_s": ((time.monotonic_ns() - state["paused_since_mono_ns"]) / 1e9
                                                if isinstance(state["paused_since_mono_ns"], int) else None),
                      "permanent_stop": os.path.lexists(BASE / "PERMANENT_STOP.flag"),
                      "run_stop": os.path.lexists(workdir / "STOP"),
                      "rollup_node_paused": state.get("rollup_node_paused"), "alerts": alerts}
            sample["submit_nonzero"] = "submit_attempts_nonzero" in event_stops or "broadcast_count_nonzero" in event_stops or "rollup_submit_or_broadcast_nonzero" in event_stops
            latch_stop_reasons(latched_stop_reasons, event_stops)
            if state.get("rollup_pause_exceeded_60s"):
                latched_stop_reasons.add("node_pause_gt60s_rollup_observed")
            if not event_seen:
                sample["alerts"].append("UNKNOWN:no_nodestate_events_yet")
            samples.append((mono_now, rss))
            if elapsed <= FIRST_REPORT_S:
                first_window.append((mono_now, rss))
            slope_window.append((mono_now, rss))
            while slope_window and mono_now - slope_window[0][0] > FIRST_REPORT_S:
                slope_window.popleft()
            slope = ols_slope(list(slope_window))
            ep_slope = endpoint_slope(list(slope_window))
            reasons = evaluate_sample(state, sample, slope)
            reasons.extend(sorted(latched_stop_reasons))
            write_record(fd, {"sample": sample, "ols_mib_min": slope,
                              "endpoint_mib_min": ep_slope, "slope_latched": state["slope_latched"],
                              "node_pause_event_alerts": alerts, "stop_reasons": reasons})
            actionable_reasons = [r for r in reasons if not r.startswith("UNKNOWN:")]
            if actionable_reasons and not term_sent:
                # Refresh all required identity fields immediately before the sole permitted signal.
                try:
                    current = target_identity()
                except Exception as exc:
                    write_record(fd, {"utc": utc_now(), "alert": "UNKNOWN:pre_TERM_identity_read",
                                      "error": type(exc).__name__, "signal_sent": False})
                    return
                try:
                    term_ok = guarded_term(ident, current, lambda p, sig: os.kill(p, sig))
                except Exception as exc:
                    write_record(fd, {"utc": utc_now(), "alert": f"UNKNOWN:TERM:{type(exc).__name__}",
                                      "signal_sent": False})
                    return
                if not term_ok:
                    write_record(fd, {"utc": utc_now(), "alert": "TERM_REFUSED_identity_mismatch",
                                      "signal_sent": False})
                    return
                term_sent = True
                write_record(fd, {"utc": utc_now(), "term": "SIGTERM", "reasons": actionable_reasons,
                                  "pid": pid, "exe": ident["exe"], "start_ticks": ident["start_ticks"],
                                  "auto_restart": False})

            emit, keep_monitoring = report_due(elapsed, True, state)
            if emit:
                first_slope = ols_slope(first_window)
                first_endpoint = endpoint_slope(first_window)
                write_record(fd, {"first_window_report_utc": utc_now(), "sample_n": len(first_window),
                                  "rss_first_mib": first_window[0][1], "rss_last_mib": first_window[-1][1],
                                  "rss_min_mib": min(v for _, v in first_window),
                                  "rss_max_mib": max(v for _, v in first_window),
                                  "ols_mib_min": first_slope, "endpoint_mib_min": first_endpoint,
                                  "warmup": "UNKNOWN; full-window OLS used conservatively",
                                  "slope_latched": state["slope_latched"],
                                  "monitor_continues_until_run_end": True})
            if not keep_monitoring:
                break
            time.sleep(INTERVAL_S)
    finally:
        os.close(fd)


if __name__ == "__main__":
    main()
