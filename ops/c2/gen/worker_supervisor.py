"""Own process-exit evidence outside the worker-writable output directory."""
import sys, subprocess, json, os
from pathlib import Path
from datetime import datetime, timezone
out, control, cwd = map(Path, sys.argv[1:4])
model, limit = sys.argv[4], int(sys.argv[5])
command = ["agy-cpa", "--model", model, "--effort", model.rsplit("-", 1)[-1], "--mode", "accept-edits", "--dangerously-skip-permissions", "--print-timeout", f"{max(1, limit-30)}s", "--output-format", "stream-json", "--print", "第一工具必须run_command并用cat读取下面SPEC全文，禁止view_file（它只回行数字节数）。ROOT已批准执行，无需再次计划确认。执行完整SPEC，所有写入仅worker OUT；禁止写任何supervisor/guard/ENDED/完成通知文件："+str(out/"SPEC.md")]
result = {"pid": None, "exit_code": 127, "worker_out": str(out)}
try:
    with (control/"worker.stdout").open("x") as log:
        proc = subprocess.Popen(command, cwd=cwd, stdout=log, stderr=subprocess.STDOUT)
        result["pid"] = proc.pid
        with (control/"STARTED.json").open("x") as stream: json.dump({"pid": proc.pid, "utc": datetime.now(timezone.utc).isoformat()}, stream)
        try: proc.wait(timeout=limit)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try: proc.wait(timeout=15)
            except subprocess.TimeoutExpired: proc.kill(); proc.wait()
            result["deadline_exceeded"] = True
        result["exit_code"] = proc.returncode
except Exception as exc: result["supervisor_error"] = type(exc).__name__
result["utc"] = datetime.now(timezone.utc).isoformat()
proof = control/"PROCESS-EXIT.json"
with proof.open("x") as stream: json.dump(result, stream, ensure_ascii=False, indent=2)
subprocess.run([sys.executable, str(Path(__file__).with_name("completion_wake.py")), str(proof), str(control/"DUAL-WAKE-RECEIPT.json"), f"worker PID {result['pid']} exit={result['exit_code']}，待二级验收；{out}"], check=False)
