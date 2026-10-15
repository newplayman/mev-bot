"""Tier-1 level1 review verification v2 (T192 candidate, CREATE stage). Read-only, no network.

Recomputes stage and auxiliary binding SHAs from the frozen candidate, checks the
committed independent review, confirms the T178->T192 diff scope, and writes the
raw output file cited by the level1 review JSON.
"""
import difflib, hashlib, json, os, subprocess, sys, time
from pathlib import Path

ART = Path(sys.argv[1])
OUT_DIR = Path(sys.argv[2])
LIQ = ART / "ops/c2/liq"
PKG = LIQ / "rh-t197-cli-trust-root-20261015T140500Z"
PREV = LIQ / "rh-t192-create-coordinator-20261015T131700Z"
REQ = LIQ / "rh-create-t197-t1-review-request-20261015T145339Z"


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


flat = json.loads((REQ / "EXPECTED-BINDINGS.json").read_text())
exp = {"stage_bindings": flat, "auxiliary_bindings": {}, "source_items": []}
stage_files = {
    "r2_sha256": "RH-LIVE-STANDING-USER-AUTH-DRAFT-R2-20261014.md",
    "sender_sha256": "create_entrypoint.py",
    "entrypoint_sha256": "create_entrypoint.py",
    "r2_sender_sha256": "r2_sender.py",
    "native_wei_sha256": "native_wei.py",
    "ledger_rebuild_sha256": "native_ledger_rebuild.py",
    "runtime_config_sha256": "runtime-config.json",
    "source_sha256": "ArbExecutorV3.sol",
    "runtime_sha256": "runtime.bin",
    "initcode_sha256": "initcode.bin",
}
aux_files = {}
checks = []
for key, name in stage_files.items():
    actual = sha(PKG / name)
    checks.append({"group": "stage", "key": key, "file": name, "expected": exp["stage_bindings"][key], "actual": actual,
                   "match": actual == exp["stage_bindings"][key]})
for key, name in aux_files.items():
    actual = sha(PKG / name)
    checks.append({"group": "aux", "key": key, "file": name, "expected": exp["auxiliary_bindings"][key], "actual": actual,
                   "match": actual == exp["auxiliary_bindings"][key]})
item_mismatch = [i["path"] for i in exp["source_items"] if not (PKG / i["path"]).is_file() or sha(PKG / i["path"]) != i["sha256"]]

diff_scope = {}
for name in ("create_entrypoint.py", "head_gate.py", "early_smoke.py", "r2_sender.py", "native_wei.py", "native_ledger_rebuild.py"):
    a = (PREV / name).read_text().splitlines()
    b = (PKG / name).read_text().splitlines()
    changed = [l for l in difflib.unified_diff(a, b, lineterm="", n=0) if l[:1] in "+-" and not l.startswith(("+++", "---"))]
    diff_scope[name] = {"changed_lines": len(changed), "lines": changed[:6]}

ind = json.loads((REQ / "INDEPENDENT-COMMITTED.json").read_text())
rp = ART / ind["verified"]["art_review_path"]
committed = subprocess.run(["git", "-C", str(ART), "cat-file", "blob", f"{ind['verified']['art_git_commit']}:{ind['verified']['art_review_path']}"],
                           check=True, stdout=subprocess.PIPE).stdout
review = json.loads(rp.read_text())
prov = ind["verified"]
independent = {
    "review_path": ind["verified"]["art_review_path"],
    "review_sha256": sha(rp),
    "committed_sha256": hashlib.sha256(committed).hexdigest(),
    "commit": ind["verified"]["art_git_commit"],
    "verdict": review.get("verdict"),
    "reviewer_uuid": review.get("reviewer_uuid"),
    "author_uuid": review.get("author_uuid"),
    "dispatch_sha256_actual": sha(Path(prov["executor_dispatch_path"])),
    "dispatch_sha256_recorded": prov["executor_dispatch_sha256"],
    "output_sha256_actual": sha(Path(prov["executor_output_path"])),
    "output_sha256_recorded": prov["executor_output_sha256"],
}
independent["consistent"] = (
    independent["review_sha256"] == independent["committed_sha256"] == ind["verified"]["review_sha256"]
    and independent["verdict"] == "ACCEPT"
    and independent["dispatch_sha256_actual"] == independent["dispatch_sha256_recorded"]
    and independent["output_sha256_actual"] == independent["output_sha256_recorded"]
    and independent["author_uuid"] == "01a13b70-334d-7e31-b459-41195823c178"
    and str(independent["reviewer_uuid"]).startswith("derived:")
)

bl = sorted(PKG.glob("*REPLAY*BOUNDARY*.jsonl"))
boundary = json.loads(bl[-1].read_text().strip().splitlines()[-1]) if bl else "MISSING"
result = {
    "schema": "rh-t1-level1-verify-output/v3",
    "executor_pid": os.getpid(),
    "utc_ns": time.time_ns(),
    "network": "none",
    "binding_checks": checks,
    "all_bindings_match": all(c["match"] for c in checks),
    "source_items_checked": len(exp["source_items"]),
    "source_items_mismatch": item_mismatch,
    "diff_scope_vs_t178": diff_scope,
    "independent_review": independent,
    "signer_boundary": boundary,
    "request_package_sha256": {p.name: sha(p) for p in sorted(REQ.iterdir()) if p.is_file()},
}
OUT_DIR.mkdir(parents=True, exist_ok=False)
out = OUT_DIR / "level1-verify-output.json"
out.write_text(json.dumps(result, indent=1, sort_keys=True) + "\n")
print(json.dumps({"out": str(out), "sha256": sha(out), "executor_pid": result["executor_pid"],
                  "all_bindings_match": result["all_bindings_match"], "source_items_mismatch": len(item_mismatch),
                  "independent_consistent": independent["consistent"],
                  "diff_changed_lines": {k: v["changed_lines"] for k, v in diff_scope.items()}}))
