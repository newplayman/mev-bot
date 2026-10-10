#!/usr/bin/env python3
"""
R044 Alchemy 10-Block Range Root Controller Template (for root acceptance & autonomous execution).
Strict safety rules:
1. Sources /home/ubuntu/ohio_research/r044-shadow/secrets/alchemy_rh.env with 0600 permissions.
2. Does NOT print, echo, copy, log, or pass RPC URLs or secrets in CLI argv.
3. Gate reads upstream via --upstream-env RPC_RH_ALCHEMY_HTTP.
4. Reads range ledger and independently recalculates union coverage >= 95% with strict <= 10 block spans.
5. If smoke acceptance produces PASS, notifies primary and starts 7200s formal run.
6. If smoke fails, latches stop marker, notifies stop with BLOCKED/FAIL evidence, and halts (no retry).
"""

from pathlib import Path
import subprocess
import json
import os
import datetime

REMOTE_DIR = os.environ.get("REMOTE_DIR", "/home/ubuntu/ohio_research/r044-shadow/run-alchemy")
RUN_ID = os.environ.get("RUN_ID", datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
LOCAL_LOG_DIR = Path(os.environ.get("LOCAL_LOG_DIR", "."))
SSH_KEY = Path.home() / ".ssh/aws-rh.pem"
SSH_TARGET = os.environ.get("SSH_TARGET", "ubuntu@3.18.104.246")
SSH_BASE = [
    "ssh", "-i", str(SSH_KEY),
    "-o", "BatchMode=yes",
    "-o", "ConnectTimeout=15",
    "-o", "ServerAliveInterval=15",
    "-o", "ServerAliveCountMax=3",
    SSH_TARGET
]
NOTIFY_BIN = os.environ.get("T2_NOTIFY_BIN", "/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify")

def notify(msg: str):
    if Path(NOTIFY_BIN).is_file() and os.access(NOTIFY_BIN, os.X_OK):
        subprocess.run([NOTIFY_BIN, msg], timeout=30, check=True)
    else:
        # Strictly fail-closed: notifier unavailability MUST halt execution; never continue silently
        raise RuntimeError(f"NOTIFIER_UNAVAILABLE: {NOTIFY_BIN} is missing or not executable")

def run_remote(cmd: str, log_name: str, timeout_s: int) -> int:
    log_file = LOCAL_LOG_DIR / f"{RUN_ID}-{log_name}.log"
    with open(log_file, "w") as f:
        res = subprocess.run(SSH_BASE + [cmd], stdout=f, stderr=subprocess.STDOUT, timeout=timeout_s)
    return res.returncode

def write_state(phase: str, **kwargs):
    record = {
        "run_id": RUN_ID,
        "phase": phase,
        "controller_pid": os.getpid(),
        "utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "remote_dir": REMOTE_DIR,
        **kwargs
    }
    (LOCAL_LOG_DIR / f"{RUN_ID}-root-run-state.json").write_text(json.dumps(record, indent=2) + "\n")

def build_verify_script(remote_dir: str) -> str:
    """Builds clean, self-contained verification Python script with 10-block range ledger union coverage check."""
    return (
        "import json, pathlib, sys\n"
        f"p = pathlib.Path('{remote_dir}/smoke/level_0')\n"
        "acc = json.loads((p / 'ACCEPTANCE.json').read_text())\n"
        "verdict = acc.get('verdict')\n"
        "if verdict != 'PASS':\n"
        "    sys.exit('smoke verdict not PASS: ' + str(verdict))\n"
        "crit = acc.get('criteria', {})\n"
        "if not crit.get('coverage_ge_95'):\n"
        "    sys.exit('criteria coverage_ge_95 failed')\n"
        "gate = json.loads((p / 'gate.metrics.json').read_text())\n"
        "if gate.get('rolling_1s_peak', 999) > 12:\n"
        "    sys.exit('gate rolling_1s_peak > 12')\n"
        "if gate.get('hard_stop_latched') is True:\n"
        "    sys.exit('gate hard_stop_latched is True')\n"
        "if gate.get('quota_errors', -1) != 0:\n"
        "    sys.exit('gate quota_errors != 0')\n"
        "# Independent recalculation of range ledger union coverage and span <= 10\n"
        "bridge = json.loads((p / 'bridge.metrics.json').read_text())\n"
        "sb = bridge.get('window_start_block')\n"
        "eb = bridge.get('window_end_block')\n"
        "if sb is None or eb is None or eb < sb:\n"
        "    sys.exit('invalid bridge observation window')\n"
        "chain_blocks = eb - sb + 1\n"
        "ledger_file = p / 'bridge.range_ledger.jsonl'\n"
        "if not ledger_file.is_file():\n"
        "    ledger_file = p / 'bridge.ledger.jsonl'\n"
        "if not ledger_file.is_file():\n"
        "    sys.exit('missing range ledger file')\n"
        "delivered_set = set()\n"
        "for line in ledger_file.read_text().splitlines():\n"
        "    if not line.strip():\n"
        "        continue\n"
        "    row = json.loads(line)\n"
        "    fb = int(row.get('from_block', row.get('block', 0)))\n"
        "    tb = int(row.get('to_block', row.get('block', 0)))\n"
        "    span = tb - fb + 1\n"
        "    if span > 10:\n"
        "        sys.exit(f'illegal getLogs span {span} > 10 in ledger')\n"
        "    if row.get('delivery_completion') and row.get('fetch_success', True):\n"
        "        for b in range(max(fb, sb), min(tb, eb) + 1):\n"
        "            delivered_set.add(b)\n"
        "ratio = len(delivered_set) / chain_blocks\n"
        "if ratio < 0.95:\n"
        "    sys.exit(f'independent range union coverage {ratio:.4f} < 0.95')\n"
        "print(str(p))\n"
    )

def main():
    PREFIX = (
        f"set -a; . /home/ubuntu/ohio_research/r044-shadow/secrets/alchemy_rh.env; set +a; "
        f"cd {REMOTE_DIR} && "
        f"export PYTHONPATH={REMOTE_DIR}/vendor "
        f"R044_PACK_DIR={REMOTE_DIR}/pack "
        f"INPUTS_DIR={REMOTE_DIR}/pack/inputs "
        f"ENGINE_BIN={REMOTE_DIR}/pack/bin/rh-engine-aarch64-unknown-linux-musl-tri3-9c89292 "
        f"GATE_PORT=18600 BRIDGE_PORT=18601; "
    )

    write_state("SMOKE_RUNNING")
    try:
        # Phase 1: 900s effective observation smoke run (outer wall timeout 1800s, kill-after 10s)
        smoke_cmd = (
            f"{PREFIX} R044_OUTPUT_DIR={REMOTE_DIR}/smoke "
            f"timeout --signal=TERM --kill-after=10s 1800 bash {REMOTE_DIR}/runtime/tools/r044_run_smoke.sh"
        )
        rc = run_remote(smoke_cmd, "smoke", 1840)
        if rc != 0:
            raise RuntimeError(f"SMOKE_EXIT_{rc}")

        # Verification of smoke ACCEPTANCE.json: must be measured PASS, span <= 10, and range coverage >= 0.95
        verify_py = build_verify_script(REMOTE_DIR)
        verify_cmd = f"python3 - <<'EOF'\n{verify_py}\nEOF"
        check_proc = subprocess.run(SSH_BASE + [verify_cmd], capture_output=True, text=True, timeout=30, check=True)
        pass_dir = check_proc.stdout.strip()
        assert pass_dir.startswith(f"{REMOTE_DIR}/smoke/level_") and "\n" not in pass_dir

        write_state("SMOKE_PASS", pass_smoke_dir=pass_dir)
        notify(f"[STATUS] R044 Alchemy 10-Block 12rps单次Ohio冒烟实测PASS（range union coverage>=95%，无hook模型）；run={RUN_ID}，PASS目录={pass_dir}；现在启动7200s正式运行（先通知后启动）。本条根自动监督状态。")

        # Phase 2: 7200s effective observation formal run (outer wall timeout 8100s, kill-after 10s)
        write_state("FORMAL_RUNNING", pass_smoke_dir=pass_dir)
        formal_cmd = (
            f"{PREFIX} PASS_SMOKE_DIR={pass_dir} R044_OUTPUT_DIR={REMOTE_DIR}/formal "
            f"timeout --signal=TERM --kill-after=10s 8100 bash {REMOTE_DIR}/runtime/tools/r044_run_2h.sh"
        )
        rc_formal = run_remote(formal_cmd, "formal", 8140)
        if rc_formal != 0:
            raise RuntimeError(f"FORMAL_EXIT_{rc_formal}")

        write_state("FORMAL_FINISHED_NEEDS_RECONCILIATION", pass_smoke_dir=pass_dir)
        notify(f"[DONE] R044根自动监督：7200s影子已退出0，待根回收原始数据、N..N+3对手采集和B离线分析；run={RUN_ID}，不代表研究指标完成。")

    except Exception as e:
        write_state("BLOCKED", reason=str(e))
        notify(f"[BLOCKED] R044 Alchemy单次运行停止（不含hook模型）：{str(e)}；run={RUN_ID}；原始输出保留；不重试额度/UNKNOWN、不起正式运行或新feed。")
        raise

if __name__ == "__main__":
    main()
