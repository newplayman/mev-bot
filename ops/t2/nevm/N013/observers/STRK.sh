#!/bin/sh
# N013 standby observation: one chain, one snapshot per UTC day; no RPC, no daemon.
# Reuses N011 DefiLlama reader. Volume proxy only, not arbitrage profit.
exec python3 - <<'PYOBS'
from pathlib import Path
import datetime,importlib.util,json
base=Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/standby/strk')
day=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d')
run=base/day
base.mkdir(parents=True,exist_ok=True)
try:run.mkdir()
except FileExistsError:
 print('STRK daily observation already attempted; not retrying');raise SystemExit(0)
sp=importlib.util.spec_from_file_location('n011_observe', '/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/nevm/N013/OBSERVE_SOURCE.py')
m=importlib.util.module_from_spec(sp);sp.loader.exec_module(m)
m.CACHE_DIR=str(run);m.CHAINS=[{'slug':'starknet','name':'Starknet','symbol':'STRK'}]
m.fetch_and_process()
PYOBS
