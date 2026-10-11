#!/usr/bin/env python3
"""c2-liq: rebuild recorder/trigger packs with feed guard @6ea9f29a. New dirs only; never connects to feed."""
import hashlib, json, shutil, sys
from pathlib import Path
R = Path("/home/ubuntu/ohio_research"); SRC = R / "feedguard-6ea9f29a/src"; BASE = Path(sys.argv[1])
OLD_REC, OLD_TRIG = R / "r046-record-20261011T090537Z/pack", R / "r046-trigger-20261011T1456Z/pack"
NEW_REC, NEW_TRIG, NEW_RUN = BASE / "recorder-pack", BASE / "trigger-pack", BASE / "recorder-run"
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
assert not BASE.exists(), "target exists"
BASE.mkdir(parents=True)
shutil.copytree(OLD_REC, NEW_REC, symlinks=True); shutil.copytree(OLD_TRIG, NEW_TRIG, symlinks=True)
G = ["scripts/liq_wsnet/feed_conn_guard.py", "scripts/liq_wsnet/feed_spill_queue.py"]
REC_SWAP = ["scripts/liq_wsnet/r046_runtime.py", "scripts/liq_wsnet/r046_recorder.py"] + G
TRIG_SWAP = REC_SWAP + ["scripts/liq_wsnet/r040_sidecar_provider.py", "scripts/liq_wsnet/r028_feed_provider.py",
                        "scripts/liq_wsnet/r028_phase2.py", "tools/feed_recorder.py"]
log = {"source_commit": "6ea9f29acc6972bd94e543f44f15d383fc734b67", "recorder_pack": {}, "trigger_pack": {}}
for pack, files, key in ((NEW_REC, REC_SWAP, "recorder_pack"), (NEW_TRIG, TRIG_SWAP, "trigger_pack")):
    for f in files:
        old = sha(pack / f) if (pack / f).is_file() else None
        shutil.copy2(SRC / f, pack / f); log[key][f] = {"old": old, "new": sha(pack / f)}
# controller pins: recorder pack/run paths -> new dirs
ctl = NEW_TRIG / "r046-trigger-controller.py"; c = ctl.read_text(); old_ctl = sha(ctl)
c2 = c.replace(f'RECORDER_RUN = Path("{OLD_REC.parent}/run")', f'RECORDER_RUN = Path("{NEW_RUN}")') \
      .replace(f'RECORDER_PACK = Path("{OLD_REC}")', f'RECORDER_PACK = Path("{NEW_REC}")')
assert c2.count(str(NEW_REC)) == 1 and c2.count(str(NEW_RUN)) == 1, "controller constant replace failed"
ctl.write_text(c2); log["trigger_pack"]["r046-trigger-controller.py"] = {"old": old_ctl, "new": sha(ctl), "change": "RECORDER_PACK/RECORDER_RUN -> new dirs"}
# recording-acceptance runtime pin -> new runtime (original kept)
acc = NEW_TRIG / "recording-acceptance.json"; shutil.copy2(acc, NEW_TRIG / "recording-acceptance.orig.json")
a = json.loads(acc.read_text()); ev = a["health"]["evidence"]
ev["runtime_sha256"] = sha(NEW_REC / "scripts/liq_wsnet/r046_runtime.py")
ev["c2_pin_note"] = "runtime pin updated to feed-guard 6ea9f29a recorder-pack; binary pin unchanged; original in recording-acceptance.orig.json; this acceptance must be re-earned at tier-1 first connection"
acc.write_text(json.dumps(a, indent=2) + "\n")
assert sha(NEW_REC / "r040-rust-feed") == ev["binary_sha256"], "recorder binary pin mismatch"
# deployment-manifest: recompute every listed file + add new guard files
man = NEW_TRIG / "deployment-manifest.json"; m = json.loads(man.read_text()); shutil.copy2(man, NEW_TRIG / "deployment-manifest.orig.json")
for f in G: m["files"].setdefault(f, None)
changed = {}
for rel in list(m["files"]):
    p = NEW_TRIG / rel; new = sha(p) if p.is_file() else None
    if new != m["files"][rel]: changed[rel] = {"old": m["files"][rel], "new": new}
    m["files"][rel] = new
m["feed_guard_commit"] = log["source_commit"]
man.write_text(json.dumps(m, indent=2) + "\n")
log["manifest_changed"] = changed; log["manifest_sha256"] = sha(man)
(BASE / "BUILD-LOG.json").write_text(json.dumps(log, indent=2) + "\n")
print(json.dumps(log, indent=1))
