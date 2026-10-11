#!/usr/bin/env python3
"""Reviewable one-shot T106 boundary, immutable final sync, validation, and launch controller."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

UTC = dt.timezone.utc
DEADLINE = dt.datetime.fromisoformat("2026-10-12T06:50:21.650437+00:00")
TASK = Path(__file__).resolve().parents[2] / "ops/t2/nevm/MIGRATE_T106"
SRC = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3")
DATA = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nc/20261011T055925Z/campaign_20261011T064927Z")
REMOTE = "/home/u00/mev-research/nevm/t106_nc"
REMOTE_DATA = f"{REMOTE}/snapshot_final/data"
REMOTE_CODE = f"{REMOTE}/code"
MAX_REQUESTS = 300000
MAX_BYTES = 8589934592
DATA_LIMIT = 10737418240
CODE_FILES = (
    "nc_launch.py", "nc_campaign.py", "evm_arb_census.py", "nc_arc_prepare.py",
)


def run(args: list[str], *, capture: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(args, check=True, text=True, stdout=subprocess.PIPE if capture else None,
                          stderr=subprocess.PIPE if capture else None)


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def utc_now() -> dt.datetime:
    return dt.datetime.now(UTC)


def remaining(deadline: dt.datetime, now: dt.datetime) -> tuple[int, float]:
    seconds = int((deadline - now).total_seconds())
    if seconds <= 0 or seconds > 86400:
        raise ValueError(f"deadline remaining seconds out of bounds: {seconds}")
    return seconds, seconds / 3600


def json_read(path: Path) -> dict:
    return json.loads(path.read_text())


def build_bundle(stamp: str) -> tuple[Path, dict]:
    bundle = TASK / f"final_bundle_{stamp}"
    map_py = Path(__file__).with_name("nevm_migrate_t106_map.py")
    run([sys.executable, str(map_py), "--manifest", str(DATA / "manifest.json"),
         "--ledger", str(DATA / "request_ledger.json"), "--out-dir", str(bundle),
         "--old-data", str(DATA), "--new-data", REMOTE_DATA, "--old-code", str(SRC), "--new-code", REMOTE_CODE])
    manifest = json_read(DATA / "manifest.json")
    ledger = json_read(DATA / "request_ledger.json")
    n = ledger.get("requests_used")
    if not isinstance(n, int) or n < 0 or n >= MAX_REQUESTS:
        raise ValueError(f"durable request count invalid or exhausted: {n!r}")
    if int(manifest.get("requests_used", n)) > n:
        raise ValueError("manifest requests_used exceeds durable request ledger")
    files = []
    for path in sorted(p for p in DATA.rglob("*") if p.is_file()):
        rel = path.relative_to(DATA).as_posix()
        if rel in {"manifest.json", "request_ledger.json"}:
            continue
        files.append({"path": rel, "bytes": path.stat().st_size, "sha256": sha(path)})
    data_bytes = sum(x["bytes"] for x in files)
    if data_bytes > MAX_BYTES:
        raise ValueError(f"source data bytes exceed task max: {data_bytes} > {MAX_BYTES}")
    local_free = shutil.disk_usage(DATA).free
    if local_free < data_bytes + 2 * 1024**3:
        raise RuntimeError(f"external filesystem lacks raw return-copy bytes plus 2GiB headroom: free={local_free} required={data_bytes + 2 * 1024**3}")
    (bundle / "raw_sha256.json").write_text(json.dumps({"files": files, "bytes": data_bytes}, indent=2) + "\n")
    return bundle, {"manifest": manifest, "ledger": ledger, "data_bytes": data_bytes, "files": files}


def remote(command: str) -> str:
    return run(["ssh", "u26d", command]).stdout


def check_remote_capacity(reserve_bytes: int, other_bytes: int) -> int:
    rows = remote(
        f"set -e; test \"$(hostname)\" = U26D; test ! -e '{REMOTE}/snapshot_final'; "
        f"awk '/MemAvailable:/ {{print $2}}' /proc/meminfo; df -Pk '{REMOTE}' | tail -1; "
        f"du -sb '{REMOTE}' | awk '{{print $1}}'"
    ).splitlines()
    if len(rows) < 3:
        raise RuntimeError(f"remote capacity probe returned incomplete rows: {rows}")
    mem_kb = int(rows[0])
    df = rows[1].split()
    free_kb = int(df[3])
    tree_bytes = int(rows[2])
    if mem_kb < 2097152 or free_kb * 1024 < reserve_bytes + 2 * 1024**3:
        raise RuntimeError(f"remote preflight below reserve: MemAvailable_kb={mem_kb}, disk_free_bytes={free_kb*1024}, required_bytes={reserve_bytes + 2*1024**3}")
    if other_bytes + tree_bytes + reserve_bytes > DATA_LIMIT:
        raise RuntimeError(f"reviewed nevm data cap exceeded: other={other_bytes} + task_root={tree_bytes} + reserve={reserve_bytes} > {DATA_LIMIT}")
    return tree_bytes


def verify_source_stable() -> tuple[str, str]:
    a = (sha(DATA / "manifest.json"), sha(DATA / "request_ledger.json"))
    time.sleep(1)
    b = (sha(DATA / "manifest.json"), sha(DATA / "request_ledger.json"))
    if a != b:
        raise RuntimeError("manifest or ledger SHA changed between stable reads")
    return b


def execute(a: argparse.Namespace) -> int:
    if a.reviewed_other_nevm_data_bytes is None or a.reviewed_other_nevm_data_bytes < 0:
        raise ValueError("second-level reviewed baseline for other nevm data is required before any boundary signal")
    if a.reviewed_other_nevm_data_bytes > DATA_LIMIT:
        raise ValueError(f"reviewed other-nevm data already exceeds cap: {a.reviewed_other_nevm_data_bytes} > {DATA_LIMIT}")
    # Reserve the full accepted campaign data ceiling and headroom before stopping Mac.
    check_remote_capacity(MAX_BYTES, a.reviewed_other_nevm_data_bytes)
    # The handover utility performs immediate PID/PPID/start-time/command pinning.
    handover = Path(__file__).with_name("nevm_migrate_t106_handover.py")
    # T116: handover already stopped the source; never repeat signals after an audit abort.
    if a.source_already_stopped:
        from nevm_migrate_t106_handover import ProcTable
        table = ProcTable()
        if any(table.get(pid) is not None for pid in (a.runner, a.launcher, a.child)):
            raise RuntimeError("source-stopped resume requires all three original PIDs absent; no signals")
        print("source_already_stopped=VERIFIED; handover skipped; no process signal sent", flush=True)
    else:
        run([sys.executable, str(handover), "--execute", str(a.runner), str(a.launcher), str(a.child),
             "--max-wait", str(a.child_wait), "--aggregate-wait", str(a.aggregate_wait)], capture=False)

    sec, hrs = remaining(DEADLINE, utc_now())
    manifest_sha, ledger_sha = verify_source_stable()
    stamp = utc_now().strftime("%Y%m%dT%H%M%SZ")
    bundle, info = build_bundle(stamp)
    remote_existing = check_remote_capacity(info["data_bytes"], a.reviewed_other_nevm_data_bytes)
    if remote_existing + info["data_bytes"] > DATA_LIMIT:
        raise RuntimeError(f"remote nevm data cap exceeded: existing={remote_existing} + final={info['data_bytes']} > {DATA_LIMIT}")
    if a.reviewed_other_nevm_data_bytes + remote_existing + info["data_bytes"] > DATA_LIMIT:
        raise RuntimeError(f"reviewed nevm data cap exceeded: other={a.reviewed_other_nevm_data_bytes} + task_existing={remote_existing} + final={info['data_bytes']} > {DATA_LIMIT}")

    remote(f"mkdir -p '{REMOTE}/snapshot_final/data' && test -z \"$(find '{REMOTE}/snapshot_final/data' -mindepth 1 -print -quit)\"")
    run(["rsync", "-a", "--partial", "--exclude=/manifest.json", "--exclude=/request_ledger.json",
         str(DATA) + "/", f"u26d:{REMOTE_DATA}/"], capture=False)
    # Push only the new mapped manifest/ledger plus evidence list into the empty final snapshot.
    for name in ("manifest.original.json", "manifest.json", "request_ledger.original.json", "request_ledger.json", "raw_sha256.json"):
        run(["rsync", "-a", str(bundle / name), f"u26d:{REMOTE_DATA}/{name}"], capture=False)
    # Remote comparison checks every raw file, exact original manifest bytes, carried ledger, mapped IDs, and code subset.
    audit = f'''python3 - '{REMOTE_DATA}' '{REMOTE_DATA}/manifest.original.json' '{REMOTE_DATA}/manifest.json' '{REMOTE_DATA}/request_ledger.original.json' '{REMOTE_DATA}/request_ledger.json' '{REMOTE_DATA}/raw_sha256.json' '{manifest_sha}' '{ledger_sha}' '{DATA}' '{SRC}' <<'PY'
import hashlib,json,os,sys
d,origp,mp,lop,lp,fp,expected_orig_sha,expected_ledger_sha,old_data,old_code=sys.argv[1:]
orig=json.load(open(origp)); mapped=json.load(open(mp)); ledger=json.load(open(lp)); listing=json.load(open(fp))
checks=[]
checks.append(hashlib.sha256(open(origp,'rb').read()).hexdigest()==expected_orig_sha)
checks.append(hashlib.sha256(open(lop,'rb').read()).hexdigest()==expected_ledger_sha)
checks.append(open(lop,'rb').read()==open(lp,'rb').read())
checks.append(ledger==json.load(open(os.path.join(d,'request_ledger.json'))))
checks.append([x.get('id') for x in orig.get('completed',[])]==[x.get('id') for x in mapped.get('completed',[])])
checks.append([x.get('id') for x in orig.get('pending',[])]==[x.get('id') for x in mapped.get('pending',[])])
checks.append(mapped.get('data_dir')==d)
for window in mapped.get('completed',[]):
 path=window.get('result')
 if path is not None: checks.append(path.startswith(d+'/') and os.path.isfile(path))
for window in mapped.get('pending',[]):
 path=window.get('address_file')
 if path is not None: checks.append(path.startswith(d+'/') and os.path.isfile(path))
def check_paths(value):
 if isinstance(value,dict):
  for v in value.values():check_paths(v)
 elif isinstance(value,list):
  for v in value:check_paths(v)
 elif isinstance(value,str):
  checks.append(not value.startswith(old_data) and not value.startswith(old_code))
check_paths(mapped)
for x in listing['files']:
 p=os.path.join(d,x['path']); h=hashlib.sha256()
 with open(p,'rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 checks.append(h.hexdigest()==x['sha256'])
checks.append(ledger['requests_used']==json.load(open(os.path.join(d,'request_ledger.json')))['requests_used'])
verified=all(checks)
result='PASS' if verified else 'FAIL'
print('final_raw_verification=%s checks=%d files=%d bytes=%d requests_used=%d completed=%d pending=%d'%(result,len(checks),len(listing['files']),listing['bytes'],ledger['requests_used'],len(mapped.get('completed',[])),len(mapped.get('pending',[]))))
if not verified: raise SystemExit(5)
PY'''
    verified = remote(audit)
    print(verified, end="")
    if "final_raw_verification=PASS" not in verified:
        raise RuntimeError("remote final raw SHA audit did not produce expected marker")
    for name in CODE_FILES:
        src = SRC / "tools/onchain_research" / name
        if not src.is_file():
            raise RuntimeError(f"required source code dependency missing: {src}")
        local_hash = sha(src)
        remote_hash = remote(f"sha256sum '{REMOTE_CODE}/tools/onchain_research/{name}'").split()[0]
        if local_hash != remote_hash:
            raise RuntimeError(f"remote code SHA mismatch: {name} local={local_hash} remote={remote_hash}")
    for local, remote_path, label in (
        (TASK / "nc_rpc_pools.public.json", f"{REMOTE_CODE}/tools/onchain_research/nc_rpc_pools.json", "sanitized public RPC config"),
        (TASK / "CAMPAIGN_PLAN_T086_T106.remote.json", f"{REMOTE_CODE}/ops/t2/nevm/NC/CAMPAIGN_PLAN_T086_T106.json", "mapped campaign plan"),
    ):
        if sha(local) != remote(f"sha256sum '{remote_path}'").split()[0]:
            raise RuntimeError(f"remote SHA mismatch: {label}")
    # Do not reset request counts or extend the campaign deadline.
    start_script = Path(__file__).with_name("nevm_migrate_t106_start_remote.sh")
    run(["rsync", "-a", str(start_script), f"u26d:{REMOTE_CODE}/tools/onchain_research/nevm_migrate_t106_start_remote.sh"], capture=False)
    run(["rsync", "-a", str(Path(__file__).with_name("nevm_migrate_t106_remote_guard.sh")), f"u26d:{REMOTE_CODE}/tools/onchain_research/nevm_migrate_t106_remote_guard.sh"], capture=False)
    remote(f"chmod 755 '{REMOTE_CODE}/tools/onchain_research/nevm_migrate_t106_start_remote.sh' '{REMOTE_CODE}/tools/onchain_research/nevm_migrate_t106_remote_guard.sh'")
    launch = remote(f"/bin/bash '{REMOTE_CODE}/tools/onchain_research/nevm_migrate_t106_start_remote.sh' --execute {a.reviewed_other_nevm_data_bytes}")
    print(launch, end="")
    guard = next((line.split("=", 1)[1] for line in launch.splitlines() if line.startswith("started_guard_pid=")), None)
    collector = next((line.split("=", 1)[1] for line in launch.splitlines() if line.startswith("collector_pid=")), None)
    if not guard or not collector:
        raise RuntimeError("remote start returned without guard and collector PID evidence")
    watch = Path(__file__).with_name("nevm_migrate_t106_watch.sh")
    return_root = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nc/t106_return_" + stamp)
    if return_root.exists():
        raise RuntimeError(f"watcher return directory already exists: {return_root}")
    watch_dir = TASK / f"watch_{stamp}"
    watch_dir.mkdir()
    log_path = watch_dir / "watch.log"
    log = log_path.open("x")
    p = subprocess.Popen(["/bin/bash", str(watch), guard, str(return_root), str(min(sec, 72000))],
                         stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    (watch_dir / "watch.pid").write_text(str(p.pid) + "\n")
    print(f"source_manifest_sha256={manifest_sha} source_ledger_sha256={ledger_sha}")
    print(f"final_bundle={bundle} data_bytes={info['data_bytes']} files={len(info['files'])} remaining_seconds={sec} remaining_hours={hrs:.8f}")
    print(f"remote_guard_pid={guard} remote_collector_pid={collector} watcher_pid={p.pid} watcher_log={log_path}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source-already-stopped", action="store_true", help="T116 audited stop completed; require all original PIDs absent before final sync")
    ap.add_argument("--execute", action="store_true", help="run boundary stop, final sync, validation, and bounded remote start")
    ap.add_argument("--reviewed-by-t2", action="store_true", help="explicit second-level authorization gate")
    ap.add_argument("--runner", type=int)
    ap.add_argument("--launcher", type=int)
    ap.add_argument("--child", type=int)
    ap.add_argument("--child-wait", type=int, default=7200)
    ap.add_argument("--aggregate-wait", type=int, default=240)
    ap.add_argument("--reviewed-other-nevm-data-bytes", type=int,
                    help="second-level read-only accounting of nevm data outside this task-owned directory")
    a = ap.parse_args()
    sec, hrs = remaining(DEADLINE, utc_now())
    print(f"mode={'EXECUTE' if a.execute else 'DRY_RUN'} deadline_utc={DEADLINE.isoformat()} remaining_seconds={sec} remaining_hours={hrs:.8f}")
    print(f"source_data={DATA} remote_final_data={REMOTE_DATA} max_requests={MAX_REQUESTS} max_bytes={MAX_BYTES} remote_data_cap={DATA_LIMIT}")
    print("steps=pin runner/launcher/child; STOP launcher only; await exact child Z; queue TERM+CONT launcher; wait runner+launcher exit; stable manifest+ledger SHA; snapshot raw; map+verify; bounded U26D launch; start finite SSH watcher")
    print("execute_requires=--reviewed-other-nevm-data-bytes (second-level baseline outside task-owned remote directory; this worker does not inspect sibling directories)")
    if not a.execute:
        if a.runner and a.launcher and a.child:
            handover = Path(__file__).with_name("nevm_migrate_t106_handover.py")
            run([sys.executable, str(handover), "--dry-run", str(a.runner), str(a.launcher), str(a.child), "--max-wait", str(a.child_wait)], capture=False)
        return 0
    if not a.reviewed_by_t2 or not all((a.runner, a.launcher, a.child)) or a.reviewed_other_nevm_data_bytes is None:
        ap.error("--execute requires --reviewed-by-t2, fresh --runner/--launcher/--child PIDs, and --reviewed-other-nevm-data-bytes")
    try:
        return execute(a)
    except Exception as exc:
        print(f"controller=BLOCKED type={type(exc).__name__} reason={exc}", file=sys.stderr)
        return 20


if __name__ == "__main__":
    raise SystemExit(main())
