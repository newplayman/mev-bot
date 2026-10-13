unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# GOAL
On host `u26d` (ssh alias works, user u00), prepare and START an Avalanche C-Chain (chain 43114) 6-hour N-C census exactly like the finished Polygon job. Read-only research, free public RPC only, NO keys, NO funds.

# CONTEXT (B=/home/u00/mev-research/nevm/t106_nc on u26d)
- Reference: `$B/run_poly.sh`, `$B/poly_plan.json`, code copy `$B/code_poly/` (contains chain 137 in `tools/onchain_research/nc_rpc_pools.json`; schema = name, llama, native_price, native_symbol, block_time_s, endpoints[{alias,url,tier:0,rps,max_range}]).
- Avalanche blocks are SPARSE (sampled receipts ~2.4KB/block), so a 6h window is small (<100MB expected); keep 6h.
- Candidate free endpoints (probed 10/13): `https://avalanche-c-chain-rpc.publicnode.com` (eth_getBlockReceipts OK); `https://api.avax.network/ext/bc/C/rpc` (NO eth_getBlockReceipts; use for eth_getLogs/blocks if the census tool auto-disables unsupported methods per endpoint — check the usage JSON `disabled_methods` in a short test); `https://1rpc.io/avax/c` rejects eth_getBlockReceipts; `https://avax.drpc.org` 404 (drop). Probe each with eth_getLogs over 10/50/100/500/2048 blocks using topic0 = Uniswap V2 Swap `0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822` and keep the largest `max_range` that works. rps <= 1.0 per endpoint.
- Avalanche: block time ~2.0 s, native AVAX, llama slug `avax`, native_price `coingecko:avalanche-2` (verify via `curl https://coins.llama.fi/prices/current/coingecko:avalanche-2`).

# TASK
1. `df -h /` on u26d; abort and report if free < 15G.
2. `cp -r $B/code_poly $B/code_avax` (never touch code/, code_pulse/, code_poly/). Add chain "43114" to code_avax's nc_rpc_pools.json. Valid JSON.
3. `$B/avax_plan.json`: ONE window id `avax_20261011_12_18`, chain_id 43114, from_utc 2026-10-11T12:00:00Z, to_utc 2026-10-11T18:00:00Z, status BLOCKS_REQUIRED.
4. `$B/run_avax.sh` (chmod +x) copied from run_poly.sh with code_avax, avax_plan.json, --data-dir $B/avax_data, `--max-hours 14.0 --max-requests 40000 --max-bytes 3221225472`, keep ulimit -v 3145728 and nice -n 10.
5. Start `cd $B && nohup ./run_avax.sh > avax.log 2>&1 &`, take PID from `$!` (NOT pgrep -f), wait 90 s, `tail -5 avax.log`. If the tool errors because eth_getBlockReceipts is missing on the pool, stop and report the exact error (do not hack the tool).
6. After starting, you MUST write the report file below, then exit. Do not wait for the job.

# CONSTRAINTS
Never delete anything. Only create the new names above. No secrets. One census process only.

# DELIVERABLES
Write `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/nevm/AVAX/REPORT.md` (<=20 lines): endpoints kept + max_range, price check output, df output, PID, first avax.log lines. A missing REPORT.md = failed delivery.

# VALIDATION
JSON loads; `ssh u26d 'kill -0 <PID>'` OK; avax.log shows "[avalanche] window blocks ...".
