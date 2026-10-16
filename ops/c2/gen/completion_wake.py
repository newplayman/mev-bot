"""Notify primary and wake c2-gen after a retained completion proof exists."""
import argparse
import json
from pathlib import Path
import subprocess
from datetime import datetime, timezone

parser = argparse.ArgumentParser()
parser.add_argument("proof", type=Path)
parser.add_argument("receipt", type=Path)
parser.add_argument("message")
args = parser.parse_args()
proof = args.proof.resolve(strict=True)
root = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112")
if not proof.is_relative_to(root) or not args.receipt.resolve().is_relative_to(root):
    raise SystemExit("completion evidence must remain under c112 external storage")
state = json.loads(proof.read_text())
if "exit_code" not in state and type(state.get("worker_exit")) is int:
    state = {**state, "exit_code": state["worker_exit"]}
if "exit_code" not in state and state.get("status") not in {
        "ARTIFACT_READY_NOT_ACCEPTED", "DEADLINE_REVIEW_NEEDED"}:
    raise SystemExit("missing completion/deadline evidence")
message = "[DONE] 完成监视事实通知（待二级验收）：" + args.message
if "\n" in message or not 1 <= len(message) <= 390:
    raise SystemExit("message must be one bounded line")
results = []
for command in (["/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify", message],
                [str(Path(__file__).resolve().parents[1] / "bin/c2"), "send", "gen", message]):
    result = subprocess.run(command, capture_output=True, text=True, timeout=15)
    results.append({"exit": result.returncode, "stdout": result.stdout, "stderr": result.stderr})
with args.receipt.open("x") as stream:
    json.dump({"utc": datetime.now(timezone.utc).isoformat(), "proof": str(proof),
               "delivery": results}, stream, ensure_ascii=False, indent=2)
raise SystemExit(max(row["exit"] for row in results))
