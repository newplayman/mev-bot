unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# GOAL
On host `u26d` (ssh alias works, user u00), prepare and START a Polygon (chain 137) 2-hour N-C census, exactly like the finished PulseChain job. Read-only research, free public RPC only, NO keys, NO funds.

# CONTEXT (all paths on u26d under B=/home/u00/mev-research/nevm/t106_nc)
- Reference job: `$B/run_pulse.sh`, `$B/pulse_plan.json`, code copy `$B/code_pulse/` (already contains chain 369 in `tools/onchain_research/nc_rpc_pools.json`).
- Polygon free RPCs verified alive (eth_blockNumber + eth_getBlockReceipts OK on #1): 1) https://polygon-bor-rpc.publicnode.com 2) https://polygon.drpc.org 3) https://1rpc.io/matic . Do NOT use polygon-rpc.com or ankr (need keys). eth_getLogs on publicnode returned 403 once for a 100-block multi-topic query: probe each endpoint with a small getLogs (10 blocks, topic0 = Uniswap V2 Swap 0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822) and keep only endpoints that answer; learn a safe `max_range` per endpoint (try 10, 100, 500; keep the largest that works, rps<=1.5).
- Polygon: block time 2.0 s, native MATIC/POL, llama slug `polygon`, native_price `coingecko:polygon-ecosystem-token`. Verify the price with `curl https://coins.llama.fi/prices/current/coingecko:polygon-ecosystem-token` (must return a price; if not, try coingecko:matic-network).

# TASK
1. `cp -r $B/code_pulse $B/code_poly` (do NOT touch `code/` or `code_pulse/`). Add chain "137" to `$B/code_poly/tools/onchain_research/nc_rpc_pools.json` (same schema as the "369" entry: name, llama, native_price, native_symbol, block_time_s, endpoints[{alias,url,tier:0,rps,max_range}]). Keep valid JSON.
2. Write `$B/poly_plan.json` with ONE window: id `poly_20261011_12_14`, chain_id 137, from_utc 2026-10-11T12:00:00Z, to_utc 2026-10-11T14:00:00Z, status BLOCKS_REQUIRED (same shape as pulse_plan.json).
3. Write `$B/run_poly.sh` (chmod +x) copying run_pulse.sh but: code_poly, poly_plan.json, --data-dir $B/poly_data, `--max-hours 14.0 --max-requests 40000 --max-bytes 3221225472`, keep `ulimit -v 3145728` and `nice -n 10`.
4. Check `df -h /` on u26d first: abort and report if free < 15G.
5. Start: `cd $B && nohup ./run_poly.sh > poly.log 2>&1 &` and report the PID. Wait 90 s, then `tail -5 poly.log`.

# CONSTRAINTS
- Never delete anything. Never edit files outside the new names above. No secrets. Do not run any other census command. One process only.
- Do not use `pgrep -f` for anything you report (it self-matches); get the PID from `$!`.

# DELIVERABLES
Write `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/nevm/POLY/REPORT.md` (absolute path) (<=20 lines): endpoints kept + max_range, price check output, df output, PID, first poly.log lines.

# VALIDATION
`python3 -c "import json;json.load(open('<nc_rpc_pools.json>'))"` OK; `ps -p <PID>` alive on u26d; poly.log shows "[polygon] window blocks ..." line.
