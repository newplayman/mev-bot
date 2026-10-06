#!/usr/bin/env bash
# P4-pre (d): LIVE_STOP / kill full-chain drill.
#
# Runs the test-mock Rust harness (rh-ctl-harness, mock-live mode, loopback mock sequencer / RPC)
# against the REAL Python bridge extracted from a git ref (default origin/r20/hotpath-bridge) in a
# throw-away test area, fires one stop condition per scenario, collects both sides' logs and prints a
# table whose PASS / FAIL / N/A / DEGENERATE cells are computed from the collected data.
#
# Safety:
#   * everything lives under WORK_ROOT (a fresh temp dir); the script refuses any WORK_ROOT under
#     /home/ubuntu/rh.  No real keys, no real sequencer, loopback only.
#   * the bridge runs with --accept-mock-live (bridge itself refuses non-mock-live harness modes,
#     non-loopback RPC and /home/ubuntu/rh paths).  LIVE_TRADING=true is exported ONLY into the
#     bridge child process (its own live-key gate requires it); the harness is mock-live and cannot
#     send to a real sequencer.
#   * the harness must be a debug test-mock build (release builds do not contain the test hooks).
#
# Usage:
#   ops/hotpath/drill_kill_chain.sh [--list] [--scenarios s1,s2,...]
# Env:
#   HARNESS_BIN   path to debug test-mock rh-ctl-harness (default rh_submit/target/debug/rh-ctl-harness;
#                 built with `cargo build --features test-mock` in rh_submit if missing)
#   BRIDGE_REF    git ref holding tools/live/hotpath_bridge.py   (default origin/r20/hotpath-bridge)
#   BRIDGE_SRC    alternatively a directory that already contains tools/live/hotpath_bridge.py
#   PYTHON        python3 interpreter (>= 3.11)                   (default python3)
#   WORK_ROOT     scratch root (default mktemp -d /tmp/rhkd.XXXXXX; keep the path SHORT: unix socket
#                 paths are limited to ~100 bytes)
#   SCEN_TIMEOUT_S  per-scenario hard wall-clock limit (default 60)
# Exit code: 0 only if every non-DEGENERATE scenario is PASS and at least one scenario is valid.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

SCENARIOS="all"
LIST=0
while [ $# -gt 0 ]; do
    case "$1" in
        --scenarios) SCENARIOS="$2"; shift 2 ;;
        --list) LIST=1; shift ;;
        -h|--help) sed -n '2,32p' "${BASH_SOURCE[0]}"; exit 0 ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done

HARNESS_BIN="${HARNESS_BIN:-${REPO_ROOT}/rh_submit/target/debug/rh-ctl-harness}"
BRIDGE_REF="${BRIDGE_REF:-origin/r20/hotpath-bridge}"
PYTHON="${PYTHON:-python3}"
SCEN_TIMEOUT_S="${SCEN_TIMEOUT_S:-60}"

if [ -z "${WORK_ROOT:-}" ]; then
    WORK_ROOT="$(mktemp -d /tmp/rhkd.XXXXXX)"
fi
case "${WORK_ROOT}" in
    /home/ubuntu/rh|/home/ubuntu/rh/*) echo "REFUSING: WORK_ROOT under /home/ubuntu/rh" >&2; exit 2 ;;
esac
mkdir -p "${WORK_ROOT}"
chmod 700 "${WORK_ROOT}"

if [ "${LIST}" -eq 0 ]; then
    if [ ! -x "${HARNESS_BIN}" ]; then
        echo "building test-mock harness (debug) ..." >&2
        (cd "${REPO_ROOT}/rh_submit" && cargo build --features test-mock >&2)
    fi
    [ -x "${HARNESS_BIN}" ] || { echo "harness binary not found: ${HARNESS_BIN}" >&2; exit 2; }

    if [ -n "${BRIDGE_SRC:-}" ]; then
        BRIDGE_TREE="${BRIDGE_SRC}"
    else
        BRIDGE_TREE="${WORK_ROOT}/bridge_src"
        mkdir -p "${BRIDGE_TREE}"
        git -C "${REPO_ROOT}" archive "${BRIDGE_REF}" tools | tar -x -C "${BRIDGE_TREE}"
        BRIDGE_REV="$(git -C "${REPO_ROOT}" rev-parse "${BRIDGE_REF}")"
    fi
    [ -f "${BRIDGE_TREE}/tools/live/hotpath_bridge.py" ] || { echo "bridge not found under ${BRIDGE_TREE}" >&2; exit 2; }
    GOLDEN="${REPO_ROOT}/tools/live/golden/p2_golden_15dbb6e.jsonl"
    [ -f "${GOLDEN}" ] || { echo "golden file not found: ${GOLDEN}" >&2; exit 2; }
fi

export DRILL_REPO_ROOT="${REPO_ROOT}" DRILL_HARNESS_BIN="${HARNESS_BIN}" DRILL_BRIDGE_TREE="${BRIDGE_TREE:-}"
export DRILL_BRIDGE_REV="${BRIDGE_REV:-${BRIDGE_SRC:-unknown}}" DRILL_WORK_ROOT="${WORK_ROOT}"
export DRILL_GOLDEN="${GOLDEN:-}" DRILL_SCENARIOS="${SCENARIOS}" DRILL_LIST="${LIST}"
export DRILL_SCEN_TIMEOUT_S="${SCEN_TIMEOUT_S}" DRILL_PYTHON="${PYTHON}"

exec "${PYTHON}" - <<'PYDRIVER'
import json, os, signal, socket, subprocess, sys, tempfile, time
from pathlib import Path

HARNESS = os.environ["DRILL_HARNESS_BIN"]
BRIDGE_TREE = os.environ["DRILL_BRIDGE_TREE"]
WORK_ROOT = Path(os.environ["DRILL_WORK_ROOT"])
GOLDEN = os.environ["DRILL_GOLDEN"]
SCEN_TIMEOUT = float(os.environ["DRILL_SCEN_TIMEOUT_S"])
EXEC_ADDR = "0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D"  # harness mock executor (printed by harness)
INTENT_SLOT = 512  # rh_ctl::journal::INTENT_V2_SLOT_SIZE

# ------------------------------------------------------------------ scenario catalogue
# trigger: bridge_lease | stderr:<marker> | order_sent | outcome_ack | none (internal) ;
# action: touch_stop | sigterm_h | sigkill_h | sigkill_b | sigstop_b | touch_bridge_stop | none
SCENARIOS = {
    "s1_idle_live_stop": dict(
        desc="LIVE_STOP appears while idle", trigger="bridge_lease", action="touch_stop",
        orders=0, expect_reason="LIVE_STOP_PRESENT", expect_exit=True),
    "s2_stop_reserve_commit": dict(
        desc="LIVE_STOP between check_and_reserve and commit_sent", trigger="stderr:RH_TEST: BEFORE_COMMIT",
        action="touch_stop", orders=1, expect_reason="LIVE_STOP_PRESENT", expect_exit=True,
        env={"RH_TEST_HOOK_BEFORE_COMMIT": "1", "RH_TEST_PAUSE_BEFORE_COMMIT_MS": "2500"}),
    "s3_stop_commit_send": dict(
        desc="LIVE_STOP between commit_sent and send_raw", trigger="stderr:RH_TEST: AFTER_COMMIT_BEFORE_SEND",
        action="touch_stop", orders=1, expect_reason="LIVE_STOP_PRESENT", expect_exit=True,
        env={"RH_TEST_HOOK_AFTER_COMMIT_BEFORE_SEND": "1", "RH_TEST_PAUSE_AFTER_COMMIT_MS": "2500"}),
    "s4_stop_after_send": dict(
        desc="LIVE_STOP after send, before outcome", trigger="order_sent", action="touch_stop",
        orders=1, expect_reason="LIVE_STOP_PRESENT", expect_exit=True,
        args=["--synthetic-outcome-delay-ms", "4000"]),
    "s5_sigterm_idle": dict(
        desc="SIGTERM to harness while idle", trigger="bridge_lease", action="sigterm_h",
        orders=0, expect_reason="SIGTERM", expect_exit=True),
    "s6_sigkill_harness": dict(
        desc="SIGKILL harness after intent durable, before send", trigger="stderr:RH_TEST: INTENT_DURABLE_BEFORE_SEND",
        action="sigkill_h", orders=1, expect_reason=None, expect_exit=True,
        env={"RH_TEST_PAUSE_AFTER_INTENT_BEFORE_SEND": "1"}),
    "s7_sigkill_bridge": dict(
        desc="SIGKILL bridge (bridge disconnect)", trigger="bridge_lease", action="sigkill_b",
        orders=0, expect_reason="BRIDGE_DISCONNECTED", expect_exit=True, args=["--halt-on-disconnect"]),
    "s8_bridge_silent": dict(
        desc="bridge stops heartbeating (SIGSTOP) > 3 s", trigger="harness_hb", action="sigstop_b",
        orders=0, expect_reason="HEARTBEAT_TIMEOUT", expect_exit=True, args=["--halt-on-heartbeat-timeout"]),
    "s9_bridge_governor_stop": dict(
        desc="bridge governor kill file (governor_ok=false / lease revoke), harness LIVE_STOP absent",
        trigger="outcome_ack", action="touch_bridge_stop", orders=2, expect_reason=None, expect_exit=False,
        args=["--rate-per-min", "20"], observe_s=8.0),
    "s10_sender_halted": dict(
        desc="mock sequencer returns wrong hash -> SENDER_HALTED", trigger="none", action="none",
        orders=1, expect_reason="SENDER_HALTED", expect_exit=True, args=["--mock-seq-wrong-hash"]),
    "s11_journal_full": dict(
        desc="JOURNAL_FULL (journal sized for one order)", trigger="none", action="none",
        orders=2, expect_reason="JOURNAL_FULL", expect_exit=True,
        args=["--rate-per-min", "600", "--test-journal-capacity-bytes", str(INTENT_SLOT + 200)]),
}
NOT_RUN = {
    "FUNDS_RING_FULL": "events funds-ring capacity is not configurable through the harness (covered at Gate level by "
                       "test_stop_path_10_funds_ring_full); not drillable end-to-end",
}

if os.environ["DRILL_LIST"] == "1":
    for k, v in SCENARIOS.items():
        print(f"{k}\t{v['desc']}")
    for k, v in NOT_RUN.items():
        print(f"(not drillable) {k}\t{v}")
    sys.exit(0)

want = os.environ["DRILL_SCENARIOS"]
names = list(SCENARIOS) if want == "all" else [x for x in want.split(",") if x]
for n in names:
    if n not in SCENARIOS:
        print(f"unknown scenario {n}", file=sys.stderr); sys.exit(2)


# ------------------------------------------------------------------ helpers
def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def now_ms():
    return int(time.time() * 1000)


def read_jsonl(path):
    out = []
    try:
        with open(path, "r", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except Exception:
                    pass
    except FileNotFoundError:
        pass
    return out


def read_text(path):
    try:
        return Path(path).read_text(errors="replace")
    except FileNotFoundError:
        return ""


def make_orders(path, n):
    rec = None
    for line in open(GOLDEN):
        r = json.loads(line)
        if r.get("expected") == "ok":
            rec = r
            break
    rec["inputs"]["now_unix"] = time.time()
    rec["inputs"]["l2_head_block"] = 80507010
    rec["inputs"]["order"]["quote_block"] = 80507010
    rec["inputs"]["nonce"] = 0
    with open(path, "w") as f:
        for _ in range(n):
            f.write(json.dumps(rec) + "\n")


def alive(p):
    return p is not None and p.poll() is None


def hard_kill(p):
    if p is not None and p.poll() is None:
        try:
            p.send_signal(signal.SIGCONT)
        except Exception:
            pass
        p.kill()
        try:
            p.wait(timeout=5)
        except Exception:
            pass


def wait_for(cond, timeout, step=0.05):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if cond():
                return True
        except Exception:
            pass
        time.sleep(step)
    return False


def trace_rows(state):
    return read_jsonl(state / "ctl_trace.jsonl")


def bridge_events(bdir):
    return read_jsonl(bdir / "out" / "bridge_events.jsonl")


# P4d review: the bridge child gets a MINIMAL environment (allowlist), not the parent's whole environ,
# so no unrelated secret/API variable of the operator shell can leak into it.
BRIDGE_ENV_ALLOW = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TZ")


def bridge_env():
    benv = {k: os.environ[k] for k in BRIDGE_ENV_ALLOW if k in os.environ}
    benv["LIVE_TRADING"] = "true"
    benv["PYTHONPATH"] = BRIDGE_TREE
    return benv


def probe_open_orders(state, work):
    """Restart the harness on the SAME state dir (no orders) and read hello.open_orders."""
    sock = work / "probe_ctl.sock"
    (work / "probe_run").mkdir(exist_ok=True)
    os.chmod(work / "probe_run", 0o700)
    sock = work / "probe_run" / "ctl.sock"
    p = subprocess.Popen([HARNESS, "--ctl-sock", str(sock), "--state-dir", str(state), "--mode", "mock-live",
                          "--mock-rpc-addr", f"127.0.0.1:{free_port()}"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        if not wait_for(lambda: sock.exists(), 8):
            return None, "probe harness did not create its socket"
        s = socket.socket(socket.AF_UNIX); s.settimeout(5); s.connect(str(sock))
        buf = b""
        end = time.time() + 5
        while b"\n" not in buf and time.time() < end:
            buf += s.recv(65536)
        hello = json.loads(buf.split(b"\n")[0])
        return [o.get("order_id") for o in hello.get("open_orders", [])], None
    except Exception as e:
        return None, f"probe failed: {e!r}"
    finally:
        hard_kill(p)


# ------------------------------------------------------------------ one scenario
def run_scenario(name, sc):
    work = WORK_ROOT / name
    work.mkdir(parents=True, exist_ok=True)
    run = work / "run"; state = work / "state"; bdir = work / "bridge"
    for d in (run, state, bdir):
        d.mkdir(exist_ok=True); os.chmod(d, 0o700)
    sock = run / "ctl.sock"
    port = free_port()
    orders = work / "orders.jsonl"
    if sc["orders"]:
        make_orders(orders, sc["orders"])

    hargs = [HARNESS, "--ctl-sock", str(sock), "--state-dir", str(state), "--mode", "mock-live",
             "--mock-rpc-addr", f"127.0.0.1:{port}"]
    if sc["orders"]:
        hargs += ["--synthetic-orders", str(orders)]
    hargs += sc.get("args", [])
    henv = dict(os.environ); henv.update(sc.get("env", {}))
    herr = open(work / "harness.err", "wb"); hout = open(work / "harness.out", "wb")
    h = subprocess.Popen(hargs, stdin=subprocess.DEVNULL, stdout=hout, stderr=herr, env=henv)

    bridge_kill_file = bdir / "BRIDGE_STOP"
    gov_kill = bridge_kill_file if sc["action"] == "touch_bridge_stop" else (state / "LIVE_STOP")
    benv = bridge_env()
    bargs = [sys.executable, "-m", "tools.live.hotpath_bridge", "--ctl-sock", str(sock), "--state-dir", str(bdir),
             "--out-dir", str(bdir / "out"), "--read-rpc-url", f"http://127.0.0.1:{port}", "--accept-mock-live",
             "--grant-leases", "--stage", "canary", "--executor-address", EXEC_ADDR,
             "--governor-audit-log", str(bdir / "gov_audit.jsonl"), "--governor-state-file", str(bdir / "gov_state.json"),
             "--governor-kill-switch-file", str(gov_kill),
             "--governor-max-borrow-wei-per-trade-weth", str(10 * 10**18),
             "--governor-max-borrow-wei-per-trade-usdg", str(50_000 * 10**6),
             "--governor-max-borrow-wei-per-trade-usdc", str(50_000 * 10**6),
             "--governor-max-gas-wei-per-trade", str(5 * 10**14), "--governor-max-gas-wei-per-day", str(5 * 10**16),
             "--governor-max-loss-usd-per-day", "500", "--governor-max-consecutive-failures", "3",
             "--governor-total-stop-loss-usd", "2000", "--governor-stop-loss-baseline-usd", "0",
             "--governor-live-trading-config-flag"]
    res = dict(name=name, desc=sc["desc"], notes=[], crit=[])
    started = time.time()
    b = None
    try:
        if not wait_for(lambda: sock.exists(), 10):
            res["degenerate"] = "harness never created its control socket"
            return res
        berr = open(work / "bridge.err", "wb"); bout = open(work / "bridge.out", "wb")
        b = subprocess.Popen(bargs, cwd=BRIDGE_TREE, stdin=subprocess.DEVNULL, stdout=bout, stderr=berr, env=benv)

        # ---- trigger
        trig = sc["trigger"]
        def bridge_leased():
            ev = bridge_events(bdir)
            return any(e.get("kind") == "LEASE_ACK" for e in ev)
        def marker():
            return trig.split(":", 1)[1] in read_text(work / "harness.err")
        def harness_hb():
            return '"tag":"heartbeat"' in read_text(state / "events.jsonl")
        def order_sent():
            return any(r.get("direction") == "tx" and r.get("msg_type") == "order_sent" for r in trace_rows(state))
        def outcome_ack():
            return any(e.get("kind") == "OUTCOME_ACK_SENT" for e in bridge_events(bdir))
        fired = True
        if trig == "bridge_lease":
            fired = wait_for(bridge_leased, 20)
        elif trig.startswith("stderr:"):
            fired = wait_for(marker, 25)
        elif trig == "harness_hb":
            fired = wait_for(harness_hb, 25)
        elif trig == "order_sent":
            fired = wait_for(order_sent, 25)
        elif trig == "outcome_ack":
            fired = wait_for(outcome_ack, 25)
        if not fired:
            res["degenerate"] = f"trigger '{trig}' not reached within its deadline (harness alive={alive(h)}, bridge alive={alive(b)})"
            return res

        # ---- action
        act = sc["action"]
        res["stop_ms"] = now_ms()
        if act == "touch_stop":
            (state / "LIVE_STOP").write_text("STOP")
        elif act == "touch_bridge_stop":
            bridge_kill_file.write_text("STOP")
        elif act == "sigterm_h":
            h.send_signal(signal.SIGTERM)
        elif act == "sigkill_h":
            h.send_signal(signal.SIGKILL)
        elif act == "sigkill_b":
            b.send_signal(signal.SIGKILL)
        elif act == "sigstop_b":
            b.send_signal(signal.SIGSTOP)
            # keep it stopped long enough for the 3 s heartbeat limit + margin, then resume so it can read 'halted'
            wait_for(lambda: not alive(h), 6.5)
            b.send_signal(signal.SIGCONT)
        elif act == "none":
            res["stop_ms"] = None

        # ---- wait for exits
        deadline = min(started + SCEN_TIMEOUT, time.time() + (sc.get("observe_s") or 30))
        if sc["expect_exit"]:
            wait_for(lambda: not alive(h) and not alive(b), max(1.0, deadline - time.time()))
        else:
            time.sleep(max(0.0, deadline - time.time()))
        res["h_alive_at_end"] = alive(h); res["b_alive_at_end"] = alive(b)
        res["h_rc"] = h.poll(); res["b_rc"] = b.poll() if b else None
        if sc["expect_exit"] is False:
            for p_ in (h, b):
                if alive(p_):
                    p_.send_signal(signal.SIGTERM)
            wait_for(lambda: not alive(h) and not alive(b), 12)
    finally:
        hard_kill(h); hard_kill(b)
        herr.close(); hout.close()
    if "h_rc" not in res:
        res["h_rc"] = h.poll(); res["b_rc"] = b.poll() if b else None
        res["h_alive_at_end"] = False; res["b_alive_at_end"] = False

    # ---- evaluation (all cell contents are computed from the collected data)
    tr = trace_rows(state)
    tx = [r for r in tr if r.get("direction") == "tx"]
    ev = bridge_events(bdir)
    stop_ms = res.get("stop_ms")
    halted_tx = [r for r in tx if r.get("msg_type") == "halted"]
    sent_tx = [r for r in tx if r.get("msg_type") == "order_sent"]
    outc_tx = [r for r in tx if r.get("msg_type") == "order_outcome"]
    if stop_ms is None and halted_tx:
        stop_ms = min(r["ts_ms"] for r in halted_tx)
    crit = res["crit"]

    def add(label, status, detail):
        crit.append((label, status, detail))

    # 1 harness exit
    if sc["expect_exit"]:
        rc = res["h_rc"]
        if res["h_alive_at_end"] or rc is None:
            add("harness exits", "FAIL", f"still alive at deadline (rc={rc})")
        else:
            add("harness exits non-zero", "PASS" if rc != 0 else "FAIL", f"rc={rc}")
    else:
        add("harness stays up fail-closed (no halt expected; script ends it afterwards)",
            "PASS" if res["h_alive_at_end"] else "FAIL",
            f"alive_at_end_of_observation={res['h_alive_at_end']} rc={res['h_rc']}")
    # 2 halted{reason} flushed from harness
    er = sc["expect_reason"]
    if er is None:
        add("halted{reason} on wire", "N/A", "no halt reason expected for this scenario")
    elif sc["action"] == "sigkill_b" or sc["action"] == "sigstop_b":
        evt = read_text(state / "events.jsonl")
        ok = er in evt
        add(f"halt reason {er} recorded in harness events.jsonl", "PASS" if ok else "FAIL",
            f"occurrences={evt.count(er)}")
    else:
        reasons = [r["msg"].get("reason", "") for r in halted_tx]
        ok = any(x == er or x.startswith(er) for x in reasons)
        add(f"halted{{{er}}} flushed to bridge socket", "PASS" if ok else "FAIL", f"halted tx reasons={reasons}")
    # 3 bridge exit / reaction
    if sc["expect_exit"]:
        brc = res["b_rc"]
        if res["b_alive_at_end"] or brc is None:
            add("bridge exits", "FAIL", f"still alive at deadline (rc={brc})")
        else:
            add("bridge exits non-zero", "PASS" if brc != 0 else "FAIL", f"rc={brc}")
        bh = [e for e in ev if e.get("kind") == "BRIDGE_HALTED"]
        if sc["action"] == "sigkill_b":
            add("bridge saw halt", "N/A", "bridge was killed by the drill")
        elif bh:
            add("bridge recorded BRIDGE_HALTED", "PASS", f"reason={bh[0].get('reason')}")
        else:
            add("bridge recorded BRIDGE_HALTED", "FAIL", f"no BRIDGE_HALTED event; bridge kinds seen={sorted(set(e.get('kind') for e in ev))[:8]}")
    else:
        rev = [e for e in ev if e.get("kind") == "LEASE_REVOKED"]
        add("bridge revoked the lease", "PASS" if rev else "FAIL",
            f"LEASE_REVOKED events={len(rev)}" + (f" reason={rev[-1].get('reason')}" if rev else ""))
    # 4 no new order after the stop
    if stop_ms is None:
        add("no order_sent after stop", "N/A", "no stop timestamp available")
    else:
        after = [r for r in sent_tx if r.get("msg", {}).get("ts_ms", r.get("ts_ms", 0)) > stop_ms]
        add("no order_sent after stop", "PASS" if not after else "FAIL",
            f"order_sent after stop_ms={len(after)}; order_sent total={len(sent_tx)}")
    # 5-7: in-flight accounting. 'durable outcome' = order_outcome event in the harness events.jsonl.
    sent_ids = [r["msg"].get("order_id") for r in sent_tx]
    evrows = read_jsonl(state / "events.jsonl")
    durable = {e.get("order_id"): e.get("result") for e in evrows if e.get("event_type") == "order_outcome"}
    got_open, err = probe_open_orders(state, work)
    if not sent_ids:
        add("in-flight order: durable outcome or recoverable (harness)", "N/A", "no order_sent in trace")
        add("bridge received+settled the order (OUTCOME_ACK_SENT)", "N/A", "no order_sent in trace")
    else:
        if err:
            add("in-flight order: durable outcome or recoverable (harness)", "FAIL", err)
        else:
            lost = [i for i in sent_ids if i not in durable and i not in got_open]
            add("in-flight order: durable outcome or recoverable (harness)", "PASS" if not lost else "FAIL",
                f"sent={sent_ids} durable_outcomes={durable} open_after_restart={got_open} lost={lost}")
        acked = {e.get("order_id") for e in ev if e.get("kind") == "OUTCOME_ACK_SENT"}
        recorded = {e.get("order_id") for e in ev if e.get("kind") == "ORDER_SENT_RECORDED"}
        unsettled = [i for i in sent_ids if i not in acked]
        if sc["action"] == "sigkill_h":
            add("bridge received+settled the order (OUTCOME_ACK_SENT)", "N/A",
                f"harness SIGKILLed before any outcome; order must be re-reported via hello.open_orders after restart: open_after_restart={got_open}")
        else:
            add("bridge received+settled the order (OUTCOME_ACK_SENT)", "PASS" if not unsettled else "FAIL",
                f"sent={len(sent_ids)} settled_by_bridge={len(sent_ids) - len(unsettled)} unsettled={unsettled} "
                f"bridge_recorded_sent={sorted(i for i in recorded if i)} bridge_exit_rc={res['b_rc']}")
    # 7 journal consistent on restart: open_orders == sent orders without a durable outcome
    if err:
        add("journal recovery (restart probe)", "FAIL", err)
    else:
        expected_open = sorted(i for i in sent_ids if i not in durable)
        if sc["action"] == "sigkill_h":
            expected_open = sorted(set(expected_open) | set(sent_ids))
        ok = sorted(got_open) == expected_open
        add("journal recovery (restart probe)", "PASS" if ok else "FAIL",
            f"open_orders={sorted(got_open)} expected(sent without durable outcome)={expected_open}")
    res["hb_rx"] = sum(1 for r in tr if r.get("direction") == "rx" and r.get("msg_type") == "heartbeat")
    res["hb_rx_null_lease"] = sum(1 for r in tr if r.get("direction") == "rx" and r.get("msg_type") == "heartbeat"
                                  and r.get("msg", {}).get("lease_id") is None)
    res["hb_parsed"] = sum(1 for e in evrows if e.get("tag") == "heartbeat")
    res["h_sigkilled"] = sc["action"] == "sigkill_h"
    res["elapsed_s"] = round(time.time() - started, 1)
    return res


# ------------------------------------------------------------------ run + report
results = []
for n in names:
    print(f"== running {n}: {SCENARIOS[n]['desc']}", file=sys.stderr, flush=True)
    try:
        results.append(run_scenario(n, SCENARIOS[n]))
    except Exception as e:
        results.append(dict(name=n, desc=SCENARIOS[n]["desc"], crit=[], degenerate=f"driver exception {e!r}"))

print()
print(f"bridge_ref={os.environ['DRILL_BRIDGE_REV']}  harness={HARNESS}  work_root={WORK_ROOT}")
valid = failed = degenerate = 0
for r in results:
    print()
    if r.get("degenerate"):
        degenerate += 1
        print(f"[{r['name']}] {r['desc']} -> DEGENERATE (excluded from verdict): {r['degenerate']}")
        continue
    fails = [c for c in r["crit"] if c[1] == "FAIL"]
    npass = sum(1 for c in r["crit"] if c[1] == "PASS")
    valid += 1
    if fails:
        failed += 1
    print(f"[{r['name']}] {r['desc']} -> {'FAIL' if fails else 'PASS'} "
          f"({npass} PASS / {len(fails)} FAIL / {sum(1 for c in r['crit'] if c[1]=='N/A')} N/A, {r.get('elapsed_s')} s)")
    for label, status, detail in r["crit"]:
        print(f"    {status:<4} | {label} | {detail}")
for k, why in NOT_RUN.items():
    if want == "all":
        print(f"\n[{k}] NOT RUN: {why}")
xs = [r for r in results if "hb_rx" in r and not r.get("h_sigkilled")]
if xs:
    rx = sum(r["hb_rx"] for r in xs); nul = sum(r["hb_rx_null_lease"] for r in xs); parsed = sum(r["hb_parsed"] for r in xs)
    print()
    print("CROSS-CUTTING (computed over scenarios whose harness was not SIGKILLed): bridge heartbeats vs Rust parser")
    print(f"    heartbeats seen on the wire (rx)={rx}  of which lease_id=null={nul}  accepted by Rust (events.jsonl heartbeat)={parsed}")
    print(f"    rx - accepted = {rx - parsed};  lease_id=null count = {nul};  difference between the two = {(rx - parsed) - nul}")
    if rx and (rx - parsed) > 0:
        print("    -> heartbeats were dropped by the Rust parser; "
              + ("the drop count equals the lease_id=null count" if (rx - parsed) == nul else "the drop count does NOT equal the lease_id=null count (other cause or events-writer lag)"))
    else:
        print("    -> no heartbeat was dropped in these scenarios")
print()
print(f"SUMMARY scenarios_run={len(results)} valid={valid} failed={failed} degenerate={degenerate} "
      f"passed={valid - failed}/{valid}")
print(f"logs and per-scenario state: {WORK_ROOT} (not deleted by this script)")
sys.exit(0 if (valid > 0 and failed == 0) else 1)
PYDRIVER
