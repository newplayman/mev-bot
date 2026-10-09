import subprocess
import json
import hashlib
from datetime import datetime, timezone
from pathlib import Path

SSH_TARGET = "ubuntu@18.191.158.48"
SSH_KEY = "/Users/bendu/.ssh/aws-rh.pem"
REMOTE_R = "/data/census_work/t009_uniswapx_nodepaired_20261008T1250Z"
LOCAL_DEST = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_nodepaired_final_windowclose")

FILES_TO_FETCH = [
    ("gate_final.json", "gate_final.json"),
    ("gate_pids.json", "gate_pids.json"),
    ("gate_stats.jsonl", "gate_stats.jsonl"),
    ("health.json", "health.json"),
    ("node_log_flags.log", "node_log_flags.log"),
    ("gate.log", "gate.log"),
    ("observer.log", "observer.log"),
    ("source_manifest.json", "source_manifest.json"),
    ("collector_source_manifest.json", "collector_source_manifest.json"),
    ("paired_observer/final.json", "paired_observer/final.json"),
    ("paired_observer/progress.json", "paired_observer/progress.json"),
    ("paired_observer/state.json", "paired_observer/state.json"),
]

def get_remote_sha(remote_path):
    cmd = [
        "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
        "-i", SSH_KEY, SSH_TARGET,
        f"shasum -a 256 '{remote_path}'"
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode == 0 and res.stdout.strip():
        return res.stdout.strip().split()[0]
    return f"ERROR: returncode={res.returncode}, stderr={res.stderr.strip()}"

def fetch_file(rel_remote, rel_local):
    remote_full = f"{REMOTE_R}/{rel_remote}"
    local_full = LOCAL_DEST / rel_local
    local_full.parent.mkdir(parents=True, exist_ok=True)
    
    t_start = datetime.now(timezone.utc).isoformat()
    remote_sha = get_remote_sha(remote_full)
    
    scp_cmd = [
        "scp", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
        "-i", SSH_KEY,
        f"{SSH_TARGET}:{remote_full}",
        str(local_full)
    ]
    scp_res = subprocess.run(scp_cmd, capture_output=True, text=True)
    t_end = datetime.now(timezone.utc).isoformat()
    
    status = "SUCCESS" if scp_res.returncode == 0 else "FAILED"
    local_sha = "UNKNOWN"
    sha_match = False
    
    if local_full.exists() and status == "SUCCESS":
        content = local_full.read_bytes()
        local_sha = hashlib.sha256(content).hexdigest()
        sha_match = (local_sha == remote_sha)
    else:
        status = "FAILED"
        
    return {
        "relative_path": rel_remote,
        "remote_path": remote_full,
        "local_path": str(local_full),
        "download_started_utc": t_start,
        "download_finished_utc": t_end,
        "scp_exit_code": scp_res.returncode,
        "remote_sha256": remote_sha,
        "local_sha256": local_sha,
        "sha_match": sha_match,
        "status": status,
        "error_message": scp_res.stderr.strip() if scp_res.returncode != 0 else None
    }

def main():
    print(f"Starting sequential non-atomic download to {LOCAL_DEST}")
    records = []
    for rel_rem, rel_loc in FILES_TO_FETCH:
        print(f"Fetching {rel_rem}...")
        rec = fetch_file(rel_rem, rel_loc)
        records.append(rec)
        print(f"  Status: {rec['status']}, SHA match: {rec['sha_match']}, SHA: {rec['local_sha256']}")
        
    manifest_path = LOCAL_DEST / "download_manifest.json"
    manifest_data = {
        "download_type": "sequential_non_atomic",
        "description": "Final small reports and filtered captures from T009 paired window close",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "total_files": len(records),
        "all_success": all(r["status"] == "SUCCESS" and r["sha_match"] for r in records),
        "files": records
    }
    manifest_path.write_text(json.dumps(manifest_data, indent=2))
    print(f"Manifest written to {manifest_path}")

if __name__ == "__main__":
    main()
