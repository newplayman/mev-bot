"""Adapt the accepted generator's new-directory contract without editing it."""
import shutil, subprocess, sys
from pathlib import Path
root = Path(sys.argv[1])
assert root.is_dir()
generated = root / "generated"
cmd = ["/home/ubuntu/ohio_research/feedguard-6ea9f29a/venv314/bin/python",
       "/home/ubuntu/ohio_research/probe-timed-06151d32-20261011T1900Z/make_timed_config.py", str(generated)]
subprocess.run(cmd, check=True, timeout=90)
for name in ("r028-live-config.json", "eth-usd-coinbase.raw.json"):
    shutil.copy2(generated/name, root/name)
