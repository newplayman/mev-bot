#!/usr/bin/env python3
"""c2-liq: pack v2 = feed-guard 9bc5566b (default backoff 300 s) + sidecar with UA rh-feed/1.0.
Built from the accepted 6ea9f29a packs into a NEW dir; never connects to any feed."""
import hashlib, json, re, shutil, sys
from pathlib import Path
R = Path("/home/ubuntu/ohio_research"); PREV = R / "r046-feedguard-6ea9f29a-20261011T1900Z"; STAGE = R / "feedguard-9bc5566b-stage"
BASE = Path(sys.argv[1]); NEW_REC, NEW_TRIG, NEW_RUN = BASE / "recorder-pack", BASE / "trigger-pack", BASE / "recorder-run"
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
assert not BASE.exists(), "target exists"
BIN = STAGE / "r040-rust-feed"; BIN_SHA = sha(BIN)
assert BIN_SHA == "4e935986ce27694fcf037d76450897040dc3a275ce3e9036543278dce5c8bb25", "binary sha mismatch"
BASE.mkdir(parents=True)
shutil.copytree(PREV / "recorder-pack", NEW_REC, symlinks=True); shutil.copytree(PREV / "trigger-pack", NEW_TRIG, symlinks=True)
log = {"guard_commit": "9bc5566b", "binary_sha256": BIN_SHA, "changes": {}}
PY = ["scripts/liq_wsnet/feed_conn_guard.py", "scripts/liq_wsnet/r046_runtime.py"]
for pack, binrel in ((NEW_REC, "r040-rust-feed"), (NEW_TRIG, "bin/r040-rust-feed")):
    for f in PY:
        old = sha(pack / f); shutil.copy2(STAGE / "src" / f, pack / f); log["changes"][f"{pack.name}/{f}"] = [old, sha(pack / f)]
    old = sha(pack / binrel); shutil.copy2(BIN, pack / binrel); (pack / binrel).chmod(0o755); log["changes"][f"{pack.name}/{binrel}"] = [old, BIN_SHA]
ctl = NEW_TRIG / "r046-trigger-controller.py"; c = ctl.read_text(); old_ctl = sha(ctl)
c2 = re.sub(r'^BINARY_SHA = "[0-9a-f]{64}"', f'BINARY_SHA = "{BIN_SHA}"', c, count=1, flags=re.M)
c2 = c2.replace(str(PREV / "recorder-pack"), str(NEW_REC)).replace(str(PREV / "recorder-run"), str(NEW_RUN))
assert c2.count(BIN_SHA) == 1 and c2.count(str(NEW_REC)) == 1 and c2.count(str(NEW_RUN)) == 1, "controller pin update failed"
ctl.write_text(c2); log["changes"]["trigger-pack/r046-trigger-controller.py"] = [old_ctl, sha(ctl)]
acc = NEW_TRIG / "recording-acceptance.json"; a = json.loads(acc.read_text()); ev = a["health"]["evidence"]
ev["runtime_sha256"] = sha(NEW_REC / "scripts/liq_wsnet/r046_runtime.py"); ev["binary_sha256"] = BIN_SHA
ev["c2_pin_note"] = "v2 pins: guard 9bc5566b runtime + UA sidecar 4e935986; original acceptance in recording-acceptance.orig.json; must be re-earned at tier-1 first connection"
acc.write_text(json.dumps(a, indent=2) + "\n")
man = NEW_TRIG / "deployment-manifest.json"; m = json.loads(man.read_text()); changed = {}
for rel in list(m["files"]):
    p = NEW_TRIG / rel; new = sha(p) if p.is_file() else None
    if new != m["files"][rel]: changed[rel] = [m["files"][rel], new]
    m["files"][rel] = new
m["feed_guard_commit"] = "9bc5566b"; m["sidecar_ua"] = "rh-feed/1.0"
man.write_text(json.dumps(m, indent=2) + "\n"); log["manifest_changed"] = changed; log["manifest_sha256"] = sha(man)
(BASE / "BUILD-LOG.json").write_text(json.dumps(log, indent=2) + "\n"); print(json.dumps(log, indent=1))
