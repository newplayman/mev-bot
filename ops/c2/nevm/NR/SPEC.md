unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# GOAL
Write `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/nevm/REPORT-NR-RECHECK.md` (Chinese, <=120 lines): re-judge every secondary-census chain under the user's NEW standard. Offline analysis only: read repo files; no ssh, no network, no trading, no keys.

# THE NEW STANDARD (user, 2026-10-13, verbatim gist)
"Low profit is NOT a reason to abandon. Look at: does it need heavy extra infrastructure, does it tie up large capital, then compare with profit. If the investment is small and net profit is positive, even if low, KEEP it as 'cast a net, harvest periodically'. Neither tier-1 nor tier-2 may abandon a chain merely because profit is low."
So per chain you must give 5 fields and a verdict. Verdict = one of: 结网 (keep cheaply, harvest periodically) / 待命 (watch, trigger-based) / 放弃. **放弃 is allowed ONLY if (incremental cost > reachable net profit) or (needs large capital) or (needs heavy infrastructure) — and the report must then write the numbers.** Do not abandon because of low $/day, high concentration, or small sample alone; those only lower the reachable-share range.

# FIELDS PER CHAIN
1. 增量基础设施: can it run on existing machines (U26D census box, Mac, existing live box) or does it need a new node / paid RPC; incremental $/month (state assumptions explicitly; existing machines = $0 incremental).
2. 资金占用: inventory needed (native/other tokens)? Can it be done with flash loans / flash swaps / atomic single-tx (no inventory)? lock-up risk. Mark each claim VERIFIED (source file/line in repo) or UNVERIFIED (general knowledge) — never present UNVERIFIED as fact.
3. 可达净收益 (new entrant's realistic share, NOT whole pool), after gas and failed-tx fees: give a range $/day with the arithmetic: low = equal split of the trimmed pool among the observed bot count; high = 15% of the trimmed pool. Quote the source numbers.
4. 开发量: how much of the existing engine can be reused (person-days, range). Read the pointers below to understand the existing engine; if you cannot establish it from the files, write UNKNOWN.
5. 结论三选一 + 1-3 sentence reason with numbers + the cheapest next step (e.g. "run daily 1h census on U26D", "add trigger").

# POINTERS (read, do not read the whole repo)
- Existing engine / live contract: docs/onchain-research/HANDOFF_20261013_AM_CN.md, docs/onchain-research/PROPOSAL_C112_S1_LIVE_CN.md, docs/onchain-research/S1_LIVE_RUNBOOK_CN.md, docs/onchain-research/PLAN_20261011_ADVISOR_CN.md (§ on cost / profit distance). Memory-level fact: a Rust hot-path engine exists for the RH chain and a Base S1 contract 0x67d8...8DaF is deployed (LIVE off).
- This line's evidence: ops/c2/nevm/REPORT-NC_PULSE.md, REPORT-NC_POLY.md, REPORT-NC_VERDICTS.md, REPORT-C-003.md, ops/c2/nevm/NC3/result_*.json (keys: headline_priced_excl_suspect, dust_excluded_trimmed_daily_net_usd, top1_contract_share_gross_excl_dust, top3_share_gross, distinct_bot_contracts_*).

# DATA TABLE (from the census results; quote, do not invent)
| chain | window | cyclic tx | trimmed net | bots | top1/top3 | notes |
| PulseChain 369 | 6h 10/11 12-18Z, stage1-3 complete | 5379 (5090 priced) | $124.4/6h after failed fees = $20.7/h = ~$498/day; untrimmed net $211/6h | 54 contracts / 727 EOA | top1 contract 0.41, top3 0.81 | avg gross $0.045/tx; failed fees $11.7 (8220 failed receipts); mostly UniswapV2-type (PulseX); PLS price 1e-5 USD; 10s blocks; 3 free public RPCs all work |
| Polygon 137 | 2h 10/11 12-14Z, stage1-3 complete | 55 | $41/2h after dropping the top 3 txs ($337 of $377 gross came from 3 txs) = ~$20.5/h; sampled window is DEGENERATE | 10 contracts / 38 EOA | top1 contract 0.89, top3 1.00 | 2s blocks; ~590KB receipts per block (heavy to scan); only 2 free RPCs usable (drpc max_range 100, 1rpc max_range 10) |
| Base 8453 | six 1h windows: 10/09 00Z $17/h, 10/10 00Z $222/h (outlier), 10/10 04Z $35.6/h, 08Z $29.7/h, 16Z $21.6/h, 20Z $14.4/h, 10/11 00Z $35/h, 10/11 12Z $53/h | 534-1234 per hour | median window ~$30/h (~$713/day), after failed cost ~$477/day | 40-52 bot contracts per window | top1 0.13-0.44 | bid-gas eats ~90% of gross in one sampled case; 2s blocks; a Base S1 contract is already deployed |
| HyperEVM 999 | 6h 10/11 12-18Z, stage3 incomplete | 230 | ~$22/day | UNKNOWN | top1 0.30 | LP-withdraw suspects removed (11+11) |
| Monad 143 | 6h 10/11 12-18Z | 1047 | ~$4/day | UNKNOWN | top1 0.23 | |
| Arc 5042 | 6h 10/12 00-06Z | 102 (only 11 priceable) | upper-bound ~$167/day, pricing gap (native USDC pseudo-address) | UNKNOWN | top1 ~0.55 | |
| Gnosis 100 | 14h, 3 windows partly | UNKNOWN | ~$0 after dropping top3; one hour at $41/h | UNKNOWN | UNKNOWN | |
| Avalanche 43114 | 6h 10/11 12-18Z, census still RUNNING | PENDING | PENDING | PENDING | PENDING | write "PENDING: fill from ops/c2/nevm/NC3/result_avax.json when finished"; give only the cost/capital/dev fields |
Marginal infra facts: U26D census box exists ($0 incremental, ~22G free disk, nice'd jobs); public RPC is free but rate-limited and not latency-competitive; a dedicated low-latency node costs real money (RH Nitro node was ~$16.8/day — find the source in docs/ or ops/ and quote it, otherwise UNKNOWN).

# DELIVERABLES
1. The report with: a summary table (chain x {incremental $/mo, capital, reachable $/day range, dev person-days, verdict}) at the top, then one short section per chain (<=10 lines). 2. A last section "统一结论": which chains are 结网 / 待命 / 放弃, and a cheapest-first order for a shared multi-chain 'net' (one engine, many chains).
Write the file, then exit. A missing file = failed delivery.

# CONSTRAINTS
Never delete anything; only create the report path above. Numbers must come from the table or repo files; otherwise UNKNOWN. Mark every assumption.
