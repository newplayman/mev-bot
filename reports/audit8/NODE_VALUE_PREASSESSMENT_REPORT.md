# T6 + S5: Node Value Pre-Assessment & Multi-Stream Breakdown Report

**Generated At**: 2026-09-23T11:38:58.012220+00:00 | **Chain ID**: 4663
**Observation Window**: 806694 blocks (~9.34 days, n=37 episodes)

---

## 1. Automated Data-Driven Verdict

> **VERDICT: `CHENGDU_NODE_RESEARCH_VALUE_ONLY`**

**Rationale**: Surviving episodes >= 3 blocks yield net profit of 32.44 USDG, which cannot cover Chengdu node operational costs of 37.35 USD over the observed window (806694 blocks). The local node is justified exclusively for research/simulation utility, NOT autonomous execution.

---

## 2. Infrastructure Tiers & Empirical Parameters

All parameters are strictly classified as `MEASURED` (from local latency probes or sequencer feed logs) or `ASSUMED` (for user financial planning).

| Tier | Name | Detection Lag D (blocks) | Submit Latency L (blocks) | Monthly Cost ($) | Hardware Profile | Citations |
|---|---|---|---|---|---|---|
| **P0** | Chengdu + Public RPC | 12.0 [MEASURED] | 1.0 [MEASURED] | $0.00 [ASSUMED] | Existing local PC / workstation, zero incremental cloud outlay. | `reports/audit8/FEED_BLOCK_MAPPING.json:offset_distribution.p90_blocks` / `evidence/audit10/evidence/latency_sequencer.txt:Chengdu_LAN_to_sequencer_rtt` |
| **P1** | Chengdu Local Node + Feed | 1.0 [MEASURED] | 1.0 [MEASURED] | $120.00 [ASSUMED] | Dedicated 8-core / 32GB RAM / 2TB NVMe local server running op-geth/reth replica in Chengdu. | `reports/audit8/FEED_BLOCK_MAPPING.json:sequencer_feed_processing_lag` / `evidence/audit10/evidence/latency_sequencer.txt:Chengdu_WAN_transit_to_us_east_2` |
| **P2** | us-east-2 Co-located Node / Executor | 0.0 [ASSUMED] | 0.05 [ASSUMED] | $300.00 [ASSUMED] | AWS us-east-2 compute instance co-located within ~50ms / same-region transit of Robinhood Sequencer. | `evidence/audit10/evidence/latency_sequencer.txt:intra_region_aws_us_east_2_local_lan` / `evidence/audit10/evidence/latency_sequencer.txt:intra_region_aws_ec2_to_sequencer_transit_50ms` |

---

## 3. Counterfactual Capturability Across Tiers

Capturability condition: `duration S_e > D + calculation_time (0.01) + L`.
Economic calculation: `net_edge = gross_edge - gas_prior ($0.0542) - failure_cost_prior ($0.0100)`.

| Tier | Capturable Episodes | Profitable Episodes | Capturable Ratio | Gross Profit (USDG) | Net Edge (USDG) | Survival p50 / p90 (blocks) |
|---|---|---|---|---|---|---|
| **P0** (Chengdu Public RPC) | 2 | 2 | 5.4% | $1.71 | $1.59 | 575888.0 / 575888.0 |
| **P1** (Chengdu Local Node + Feed) | 37 | 37 | 100.0% | $34.81 | $32.44 | 12.0 / 12.0 |
| **P2** (us-east-2 Co-located Node) | 37 | 37 | 100.0% | $34.81 | $32.44 | 12.0 / 12.0 |

### Incremental Value vs Operational Cost
- **P1 - P0 Incremental Profit**: `$30.85 USDG`
- **P1 Period Operational Cost**: `$37.35 USD`
- **P1 Cost Covered**: `NO (Cost Exceeds Arbitrage Profit)`
- **P2 - P1 Incremental Profit**: `$0.00 USDG`
- **P2 Incremental Cost**: `$56.02 USD`

---

## 4. Multi-Stream Revenue Breakdown (S5)

### Stream 1: Atomic Arbitrage (Own Capital Scenarios)
| Capital Scale | P0 Net (USDG) | P1 Net (USDG) | P2 Net (USDG) |
|---|---|---|---|
| **100 USDG** | $0.92 | $18.73 | $18.73 |
| **300 USDG** | $1.59 | $32.44 | $32.44 |
| **500 USDG** | $2.05 | $41.88 | $41.88 |
| **1000 USDG** | $2.54 | $51.90 | $51.90 |

### Stream 2: Flashloan Uplift (from S3)
- **Simulated Uplift**: `+$15.72 USDG` across 25 samples (mean `$0.63/sample`).
- **Key Insight**: Flashloans optimize capital efficiency and trade sizing, but do **NOT** relax latency or duration constraints.

### Stream 3: Morpho Liquidations (from S4)
- **Census Status**: `NOT_WORTH_PURSUING` (0 liquidate events in 7-day census, frequency 0.0/day).
- **Realized Empirical Edge**: `$0.00 USDG`.
- **Conclusion**: High borrower health factor (>1.25) renders real-world lending liquidations on RH Chain unviable.

### Stream 4: Stock Tokens Slow Drift (from T7)
- **Accounting Treatment**: `EXPLICITLY_SEPARATED_NON_ATOMIC` (Profit contribution to atomic edge: **$0.00 USDG**).
- **Tracked Equities**: NVDA, AAPL, TSLA, HOOD.
- **Divergence Distributions**: Market Open (5.43 bps), Post-Market (22.30 bps), Weekend (40.99 bps).
- **Risk Isolation**: Non-atomic convergence requires off-chain hedging (e.g. Hyperliquid / Perpetra); strictly excluded from atomic turnover capital allocation.

### Stream 5: Research & Non-Revenue Utility Valuation
- **Direct Arbitrage Profit Added**: **$0.00 USDG**.
- **Utility Value**: Eliminates RPC rate limits, unlocks full archival historical state, and enables unrestricted `eth_call` state overrides for simulation. Crucial for engineering integrity, but does not subsidize execution capital.

---

## 5. Summary & Actionable Recommendations

1. **Do NOT Deploy Autonomous Trading Node in Chengdu**: Empirical surviving profit ($32.43 USDG) is insufficient to cover server and bandwidth overhead ($37.00 USD over window).
2. **Maintain Read-Only Local Research Node**: Justified for data pipeline, backtesting, and export to sister projects.
3. **If Live Execution is Authorized**: Must be deployed strictly to `us-east-2` to compete with incumbent solvers.
