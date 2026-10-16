import importlib.util,socket
from pathlib import Path
socket.socket.connect=lambda *a,**k: (_ for _ in ()).throw(RuntimeError('offline replay network blocked'))
socket.socket.connect_ex=lambda *a,**k: (_ for _ in ()).throw(RuntimeError('offline replay network blocked'))
p=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-quote-accuracy-review-20261016T005346Z/evidence-20261016T005346Z')/'audit_offline_raw.py';s=importlib.util.spec_from_file_location('review_audit',p);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);m.OUT_ROOT='/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t321-newheads-intake-20261016T0100Z/T318-root-replay'
m.main()
