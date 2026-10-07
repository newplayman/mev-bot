# Robinhood 链全链套利机会普查（r3：Python 薄层）

**纯研究工具：只读、不签名、不发交易、不改动任何生产实盘代码。**

## P5 profit_census

P5 profit classification computes transaction USD net as the sum of all signed
beneficiary token balances through the shared attribution receipt/pricing
helpers. Any nonzero token balance without both a price and decimals is
UNPRICED, with original raw net quantities preserved in evidence; this takes
precedence over local cycle labels and cw amount overrides. A priced net at or
below zero is NOT_PROFITABLE, a directional net-flow bucket rather than a
strategy-loss measure. Its report summary contains counts only. Positive
unconfirmed net above `max(--implausible-floor-usd, priced_input_usd *
--implausible-input-fraction)` is placed in the separate IMPLAUSIBLE_PROFIT
review bucket (defaults: $1,000 and 50%) and excluded from headline totals;
the report lists at most 20 largest rows. Gas is charged as
gasUsed * effectiveGasPrice (the txmeta receipt basis); l1Fee is not added
again. USD/hour uses the first and last block timestamps observed in the window
and reports window_seconds plus the timestamp source; it stays null when the
window has no positive timestamp span.

The fixtures/p5_golden/records.json file contains three small records copied
from P3 seg1 raw receipt/shard and attribution outputs: a receipt-confirmed
CYCLIC transaction, a single-swap transaction, and a real V3 Mint log with all
four topics. It also contains a minimal UNPRICED regression reconstruction
using the supplied real transaction hash. That exact receipt was not found in
the local P3 seg1 extracts, so the unknown token address and raw amount are
synthetic and are explicitly not treated as source observations. The fixture
deliberately stores no machine-specific path.

`collect.py txmeta` remains resumable and defaults to the historical two-swap
filter. `--min-swaps 1` includes single-swap transactions even with a registry;
`--include-liquidity` also includes transactions with Mint/Burn/ModifyLiquidity
events. `--max-txs` reports both whether the cap was reached and how many
candidates were truncated. Results are appended in bounded gzip batches, and a
resume reads only completed hashes; receipt rows keep decoded Transfer and WETH
flows, not raw logs. Use `--pause-file`, `--stop-file`, and `--health-url` to
pause, stop, or wait while the RPC head timestamp is more than two seconds
behind. Txmeta, its health checks, topic census, and trace-sample share a
cross-process host token bucket capped at 25 total RPC attempts per second;
values above the cap are rejected.

```bash
python3 -m tools.chain_census.collect txmeta --rpc http://127.0.0.1:8547 --shards-dir /data/census_p3asN/logs --out /data/census_work/txmeta_p5.jsonl.gz --min-swaps 1 --include-liquidity --max-rps 20 --pause-file /data/census_work/PAUSE_P5 --stop-file /data/census_work/STOP_P5 --health-url http://127.0.0.1:8547
```

`block-receipts` samples blocks deterministically within equal-width strata,
prints an estimate before collection, and writes resumable per-block gzip rows
plus a manifest. `--with-tx` is enabled by default to preserve transaction
value/input-derived txmeta compatibility; `--no-with-tx` collects receipt-only
rows. The node command below first previews seg1 at 10%; remove `--dry-run` to
collect. Keep `--max-rps` at or below 20 and use the pause/stop files.

```bash
python3 -m tools.chain_census.collect block-receipts --rpc http://127.0.0.1:8547 --from-block 81709409 --to-block 81850663 --sample-frac 0.1 --strata 144 --with-tx --max-rps 20 --max-calls 30000 --out /data/census_work/seg1_receipts.jsonl.gz --manifest /data/census_work/seg1_receipts.manifest.json --pause-file /data/census_work/PAUSE_P5 --stop-file /data/census_work/STOP_P5 --health-url http://127.0.0.1:8547 --dry-run
```

`topic_census census` deterministically samples block numbers (10% by default),
calls unfiltered `eth_getLogs`, and binary-splits limited ranges. Completed
chunks are appended to JSONL gzip and recorded in a `.progress.json` file, so
the same command can resume. `event_fetch` fetches only the selected event
topics, defaults to Morpho/Aave/Compound liquidation and Chainlink
`AnswerUpdated`, and uses the same health gate plus shared token bucket. Both
commands support `--pause-file` and `--stop-file`; their rate ceiling defaults
to 5 RPC attempts/second and cannot exceed 5. Pass the resulting JSONL.GZ to
`profit_census classify --extra-logs` to make liquidation and oracle events
available to classification.
`profit_census classify` consumes local shards and txmeta only and writes JSON
and Markdown. Prices and decimals must be supplied for non-native tokens;
missing prices are preserved under UNPRICED. `trace-sample` is read-only, uses
callTracer and reports DEBUG_UNAVAILABLE without retrying. Its requests share
the same total RPC ceiling and health gate.

P5 classification keeps `CYCLIC` for cw `CONFIRMED` and `CONFIRMED_SINK`
only. A locally decoded cycle whose cw status is another state (including
`MAGNITUDE_MISMATCH`, `AMBIGUOUS`, or `UNCONFIRMED`) is `CYCLIC_UNCONFIRMED`
with evidence grade `推算`; it is excluded from the `CYCLIC` headline.
`UNWRAPPED_NATIVE` and `UNKNOWN_NATIVE` are separately decoded as swapper-side
same-transaction deltas from registry V2/V3 swap amounts and V4 `BalanceDelta`.
They are classified as `CLOSED_CYCLE`, `NOT_CLOSED`, or `UNRESOLVED_POOL`;
their summaries (including `drop_top5_clusters_usd`) stay outside the `CYCLIC`
headline. Closure uses attribution's 5% relative tolerance. A closed cycle's
economic profit is its positive residual currency value less receipt gas where
price and decimals exist. Beneficiary is always `UNKNOWN（无 trace）`; evidence
grade is `推算`, not trace-confirmed attribution.
`position_distribution` uses attribution episode `lag_blocks` for both cyclic
classes (`1` = qb+1, `>=2` = multiple blocks; zero is impossible), and trigger
event block minus profitable transaction block for `BACKRUN`, `SANDWICH`, and
`ORACLE_BACKRUN` (same block = 0). Classes without a trigger position report
`NOT_APPLICABLE`, rather than zero counts.

```bash
python3 -m tools.chain_census.topic_census census --rpc http://127.0.0.1:8547 --from-block 1 --to-block 100000 --chunk 50 --max-rps 5 --out /data/census_work/topic_census.json --pause-file /data/census_work/PAUSE_P5 --stop-file /data/census_work/STOP_P5
python3 -m tools.chain_census.topic_census event_fetch --rpc http://127.0.0.1:8547 --from-block 1 --to-block 100000 --chunk 1000 --max-rps 5 --events 'Morpho Blue Liquidate' 'Aave LiquidationCall' 'Compound LiquidateBorrow' 'Chainlink AnswerUpdated' --out /data/census_work/event_logs.jsonl.gz --pause-file /data/census_work/PAUSE_P5 --stop-file /data/census_work/STOP_P5
python3 -m tools.chain_census.profit_census classify --shards-dir /data/census_p3asN/logs --txmeta /data/census_work/txmeta_p5.jsonl.gz --extra-logs /data/census_work/event_logs.jsonl.gz --decimals /data/census_work/decimals.json --prices /data/census_work/prices.json --eth-usd 3000 --out /data/census_work/profit_census.json
```

Current strategy rules are evidence-bearing heuristics; protocol-specific
decoding and pure native ETH internal transfers without receipt logs remain
limitations. Missing prices/decimals remain UNPRICED. The new census RPC client
allows only read methods.

r3 架构裁决：机会的状态跟踪与报价由 rh-engine 的 shadow `--record-all` 负责（输出 `decisions.jsonl` 与 `final_state.json.gz`）。
Python 不再重建状态、不再报价，只做：窗口日志/对手交易元数据采集、末态逐池闸门、对手归因、episode/漏斗/覆盖缺口报告、运维护栏。

> `state_rebuild.py` / `replay.py` / `crosscheck.py`：**DEPRECATED (r3: superseded by rh-engine record-all)**，保留文件但不在流水线内，旧测试已标 skip。

## 模块

- `tools.chain_census.collect`：`collect`（窗口 getLogs，`--to-block head`、`--stop-file`、`stats.json`）、`txmeta`（同 tx ≥2 条 Swap 的交易拉 tx+receipt，可续拉）、`snapshot`（即 gate 的入口别名）。
- `tools.chain_census.gate`：末态逐池闸门，fail-closed。所有读钉在引擎最后处理块 L，Multicall3 aggregate3 批量读；V2 储备、V3/V4 sqrtPriceX96/tick/liquidity 必须完全相等；**tick 表不比对**（引擎窗口周期性 RPC 刷新，口径限制）。venue/factory 通过率 <0.99 → `STATE_UNVERIFIED`；无 final_state → `GATE_NOT_RUN`；`L < head-100` 拒绝运行（退出码 2）；引擎 `stop_reason=error` → `ENGINE_STOPPED_ON_ERROR`。
- `tools.chain_census.universe`：从工厂事件构建池全集（token0/token1 元数据供归因使用）。
- `tools.chain_census.episodes`：从 record-all decisions 构建 episode（key=(pool_cheap,pool_expensive)；同块无正利润信号且池被应用日志触及 → 当块关闭；窗口末仍开着 → `RIGHT_CENSORED`；样本缺 `pool` 字段 → `UNKNOWN_CLOSE`）。
- `tools.chain_census.attribution`：对手循环套利识别（V2/V3/PancakeV3/V4 Swap 解码，V4 为 6 个 data word、sender 在 topics[2]），与 episode 匹配（窗口 open+1..close 含，一对一，最早 open 优先）。
- `tools.chain_census.report`：中文报告 `census_report.json/.md`；n<20 标 DEGENERATE；结论句由数字拼装；金额只报窗口内合计，**禁止外推 24h**。
- `tools.chain_census.health_watch`：节点健康只读监控，持续落后自动写 stop-file 并退出码 4。

## 标准流程

### 节点机（低资源；禁止多实例并行 collect）
```bash
# 1. 健康监控（后台）：head 落后 >5s 连续 3 次 -> 创建 stop-file，退出码 4
python3 -m tools.chain_census.health_watch --rpc http://172.31.19.150:8547 --interval-s 60 --max-lag-s 5 --consecutive 3 --stop-file /var/lib/census/STOP --out /var/lib/census/health.jsonl
```
```text
# 2. 引擎侧（另一条线，不在本仓库 Python 内）：rh-engine shadow --record-all --no-tape，
#    输出 decisions.jsonl 与停止时的 final_state.json.gz。
```
```bash
# 3. 窗口日志采集（to-block 运行时解析并写入 manifest；stop-file 出现则写完当前分片后退出码 3）
python3 -m tools.chain_census.collect collect --rpc http://172.31.19.150:8547 --from-block 78600000 --to-block head --out /var/lib/census/shards --batch-blocks 50 --shard-blocks 1000 --max-rps 30 --stop-file /var/lib/census/STOP

# 4. 引擎停止后立即跑末态闸门（L < head-100 会拒绝）
python3 -m tools.chain_census.gate --rpc http://172.31.19.150:8547 --final-state /var/lib/census/final_state.json.gz --out /var/lib/census/gate_result.json --max-rps 30

# 5. 对手交易元数据（可续拉）
python3 -m tools.chain_census.collect txmeta --rpc http://172.31.19.150:8547 --shards-dir /var/lib/census/shards --out /var/lib/census/txmeta.jsonl.gz --max-rps 30 --max-txs 20000 --watchlist /var/lib/census/census_watchlist.json

# 6. 代币 decimals（节点本地 RPC，免费；固定在同一块，失败的 token 被省略并计数 -> usd=null）
python3 -m tools.chain_census.token_decimals --rpc http://172.31.19.150:8547 --watchlist /var/lib/census/census_watchlist.json --out /var/lib/census/token_decimals.json --max-rps 30
```

### 拷到 U26D / Mac 离线分析
```bash
# 6. 拷贝：shards、decisions.jsonl、final_state.json.gz、gate_result.json、txmeta.jsonl.gz（scp 自行执行）
python3 -m tools.chain_census.episodes --decisions data/decisions.jsonl.gz --shards-dir data/census_shards --out reports/episodes.json
python3 -m tools.chain_census.attribution --episodes reports/episodes.json --shards-dir data/census_shards --watchlist data/census_watchlist.json --registry data/pool_registry.json --decimals data/token_decimals.json --eth-usd 3000 --txmeta data/txmeta.jsonl.gz --out reports/attribution.json
python3 -m tools.chain_census.report --decisions data/decisions.jsonl.gz --shards-dir data/census_shards --gate-result data/gate_result.json --gate-pools data/gate_pools.jsonl.gz --watchlist data/census_watchlist.json --attribution reports/attribution.json --txmeta data/txmeta.jsonl.gz --final-state data/final_state.json.gz --out-json reports/census_report.json --out-md reports/census_report.md
```
> `attribution --window-end-block` 可指定右删失 episode 的匹配上界（默认右删失 episode 不匹配）。

## 资源预估（ESTIMATE，待 P1 bench 替换）

| 资源维度 | 10,000 块估算值 (ESTIMATE，待 P1 bench 替换) | 说明 |
| :--- | :--- | :--- |
| RPC 请求数 | 约 200 ~ 350 次 | 窗口日志分批 + 二分重试；实测以 `stats.json` 为准 |
| 磁盘 (gzip) | 约 3.0 ~ 10.0 MB | 视链上活跃度 |
| 节点机 CPU | 待 bench | 节点 IO 调度器为 none，ionice 无效；仅靠 nice 与限速 |

## 数据纪律
1. n<20 一律 `DEGENERATE`；结论句由数字拼装。
2. 金额只报采集窗口内实际合计，禁止外推 24h。
3. decimals 来自 registry，读不到填 null，禁止默认 18。
4. 闸门 fail-closed：未验证/未运行的 venue/factory 其 episode 从总判中排除并计数。

## r3c 增补（口径）
- gate 现在对 V3/V4 池额外校验引擎导出的 `tick_sample`（liquidityNet）与 `bitmap_sample`（tickBitmap 字），仍钉在 L；缺样本 → `NO_TICK_SAMPLE`（未验证，仍在分母）。tick 表只比样本，不是全表。
- report 可选输入：`--engine-metrics`（是否 `--census-eager-hooked`；打开时 hooked 池窗口与现网不一一对应，只用于排序）、`--pool-whitelist`（NOT_IN_WHITELIST 行）、`--registry`（unknown_pool 分类）。TAX_UNKNOWN 行取峰值信号 `tax_status != KNOWN`。
- episode 的 V3/V4 腿用 `leg_tick_spans` 对照 gate 已验证的 bitmap 字：越界 → `TICKS_BEYOND_SAMPLE`，缺失/不自洽 → `TICK_SPAN_UNKNOWN`，均不计入已验证总判。
- window_missing 归因：仅 `BOOTSTRAP_FAILED` 为真池失效，其余 `ra_window_cause` 为普查口径伪影。

## r3e 增补
- gate：V4 一律用常量 PoolManager `0x8366a39c…0951`（与引擎 `rh_replay/src/replay.rs:23` 一致），忽略 factory；`NO_ENGINE_STATE`（从未被触及的池）不进分母但计数；逐池 verdict 写入 `gate_pools.jsonl.gz`。venue 通过率仅作健康指标。
- report：按 episode 排除——任一腿池非 VERIFIED（含 TICK_NET_MISMATCH / NO_ENGINE_STATE / 不在 gate 中）即排除并按原因计数。`--shards-dir` 用于把 decisions 按 (block, logIndex) 联结 topic0：只有 Swap/Sync 算"触及"，Mint/Burn/Fee 不关闭 episode；联结失败 → uncertain(JOIN_MISS)；shards 不覆盖 decisions 区间 → `SHARDS_COVERAGE_GAP`。
- attribution：池元数据优先 `--watchlist`，其次 `--registry`，再 `--universe`；输出 legs_total/decoded/dropped_no_meta，覆盖 <0.9 → `ATTRIBUTION_LOW_COVERAGE`；`--window-end-block` 默认取 episodes.json 的 window_end_block；另计 `same_block_later_tx`。decimals 必须来自 `--decimals`（{token: int}），缺失则 usd=null。`--eth-usd 3000` 仅为示例，需换成窗口期实际价格。
- txmeta：只拉环路候选（有池元数据时先过滤），`--max-txs` 上限，单笔错误记录后继续，异常也会落盘。

## r3f 增补
- `episodes` 现在需要 `--shards-dir`（与 report 共用同一建模路径 `load_episodes`）；不给则拒绝运行（退出码 2），除非显式 `--no-touch-filter`（输出带 `SHARDS_NOT_GIVEN` 标记，attribution/report 会标 `EPISODES_UNFILTERED`）。
- report/attribution 的 episode_id 对不上 → `EPISODE_ID_MISMATCH` 标记与计数，不会静默当"未被吃"。
- `token_decimals`：节点机生成 `token_decimals.json`（含 `_meta`：块号、ok/failed、失败列表），给 attribution `--decimals`。
- gate：引擎 bitmap 多出的位若对应 tick_sample 中 liquidity_net=="0" 的 tick（链上该位为 0，已烧空），视为一致并计 `zero_net_stale_ticks`；缺位、净值非 0 或不在样本内仍为 BITMAP_MISMATCH。
- report：任一 venue 通过率 <0.99 → `VENUE_UNHEALTHY`（仅健康指标，不改变逐 episode 排除）；无 shards 时报告顶部有警告句。

## r3g 增补（方法学）
- **块末状态语义（头条口径）**：episode key 的块末状态由该块内、key 两池上**最后一条**触及日志（Swap/Sync）的信号决定：有正利润估值 → 块末仍开；usable 非正或无信号 → 当块关闭；仅不可用估值 → 状态不变（uncertain）。块内转正但块末已被抹平的机会**不建 episode**，单列为 `intra_block_only`（块内抹平：开/闭两端的 logIndex、tx_index、log/tx 间隔、same_tx 标记；不计入可捕获价值）。旧的"块内任一日志为正即开"仅作次要诊断 `any_positive_in_block`。
- **机会簇（头条价值）**：共享池且 [open, close) 区间重叠的 episode 并查集合并，簇价值=簇内峰值**最大值**（同一错位池只计一次，不求和；未实现按流动性拆分）；报告并列"pair 级(去重前,非独立)"与"簇级(去重后)"；簇级漏斗给出"全部被挡"与"任一被挡"。块内抹平同样按 (池, 块) 去重（去重前 12 → 去重后 1 的实例见测试 0x8803 / block 81647823）。
- hook 统计：hook_unmodeled / V4_HOOKS_NONZERO 信号数、涉及的不同 hooked 池/pair 数；attribution 额外输出触及 hooked V4 池的对手环路 tx 数与毛利 USD（池元数据 `hooks` 非零地址）。

## r3h 增补
- `--exclude-pools <json>`（list 或 `{"pools":[...],"reasons":{pool:reason}}`）与可重复的 `--prior-gate-pools`（早先运行的 gate_pools.jsonl.gz，TICK_NET_MISMATCH 的池自动记 `PRIOR_TICK_NET_MISMATCH`）：触及这些池的 episode/簇不计入任何头条指标，单列 `known_bad_pool_excluded`。
- TAX_UNKNOWN：峰值或任一正信号 tax_status != KNOWN 的 episode/簇/块内抹平记录，不计入头条、块内抹平、漏斗，单列"未核实税，不计入"。
- 稳健性：`clusters.ex_top5`（去掉前 5 个簇后的数值）、`time_series`（`--bucket-seconds` 默认 3600，用 shards 的 blockTimestamp，否则 decisions 的 recv_ns；含中位/最差桶）、`incumbent_actual_vs_theoretical`（对手实际毛利 vs 我方理论峰值，CONFIRMED 为头条，含未校验的另列）、簇级归因（簇被吃比例、簇内最小 lag）。
- 对手回执净流校验：txmeta 存 receipt 的 ERC20 Transfer（旧 txmeta 无该字段 → UNKNOWN）；attribution 的 `--dust-usd`（默认 1）：环路币对 {tx.from, tx.to, 末腿 recipient} 净流入 >0 且其他币未净买入超 dust（无价按任意 >0）才 CONFIRMED，否则 AMBIGUOUS / UNCONFIRMED；report 的对手毛利头条只计 CONFIRMED。
- 其它：decisions 的 logIndex 在块内非单调 → `LOGINDEX_NOT_MONOTONIC`；所有自动结论句带 `[降级: <report_flags>]` 前缀；`episode_builder.dropped_unopened_uncertain` 计数；块内抹平记录未按 hook/tick 过滤（caveat）。

## r3i 增补（回执校验）
- `UNKNOWN_NATIVE`：环路币为原生 ETH（零地址，V4 原生币池）——ERC20 Transfer 日志永远看不到，历史 trace 不可得，不再计为 UNCONFIRMED，单独计数/金额。
- `CONFIRMED_SINK`：actors（from/to/末腿 recipient）无净流入，但**非池地址**（排除 watchlist/registry 池地址、本笔腿的池、V4 PoolManager、Multicall3）的环路币净流入合计 ≥ 0.99×raw_profit，且这些地址没有净买入其他币超过 dust → 记 `profit_recipients`。注意规则按字面"≥0.99×raw_profit"无上界；净流入远大于 raw_profit 的情形也会通过（见 OPEN）。
- 对手毛利头条 = CONFIRMED + CONFIRMED_SINK；各状态（含 UNKNOWN_NATIVE）分别列出笔数与金额；hooked 对手环路按状态拆分，头条只计确认状态。
- attribution 把 txmeta（键 `hash`）join 回对手交易：`invoker_from/invoker_to` 用真实 tx.from/tx.to（不再是日志里的 sender/recipient，也不再是 "unknown"），输出 `summary.txmeta_join`。

## r3j 增补
- 时间序列：从第一个到最后一个桶**全部**输出（空桶为 0）；末尾不足 `bucket_seconds` 的桶标 `partial`（含实际秒数），单列 `partial_bucket`，不进中位/最差/最佳统计。
- 回执量级校验：CONFIRMED / CONFIRMED_SINK 要求确认净流入 N 满足 |N − raw_profit| ≤ max(1%·raw_profit, dust_raw)（dust_raw=dust_usd 按价格/decimals 换算，未知则 0），双向；否则 `MAGNITUDE_MISMATCH`（不计头条，记录 N/raw 比值 `net_over_raw`）。对手"实际毛利"用确认净流入 N 折算 USD，而不是 raw_profit。
- 簇级"对手实际毛利 vs 簇价值"：按簇汇总 CONFIRMED/CONFIRMED_SINK 对手的实际毛利，对比簇价值（取最大）；无确认对手的簇单列。
- `summary.sink_recipient_top`：sink 接收地址 Top20（按次数、按金额），用于审计路由/聚合器是否被当成 sink（尚无进一步规则）。

## r3k 增补
- 零地址 / 0x…dEaD 永不作为利润接收者；环路币（如 WETH）的主要正净额流向它们 → `UNWRAPPED_NATIVE`（解包为原生 ETH，不计头条，笔数与 USD 单列，含 `unwrapped_raw`/`unwrapped_usd`）。CONFIRMED_SINK 在排除它们后重新计算，量级校验照旧。

## r3l 增补
- 量级容差改为相对优先：|N − raw_profit| ≤ max(5%·raw_profit, dust_raw)，dust_raw=$0.01（`--dust-usd` 默认 0.01，价格/decimals 未知则为 0）；去掉原先 $1 的绝对地板。"其他币净买入"的 AMBIGUOUS 判定也用同一 $0.01。其他币检查只看 actors（from/to/末腿 recipient）和已识别的利润接收者，不看任意第三方（如 hook 费用接收者）。
- CONFIRMED_SINK 需同一主体证据：占 sink 合计 ≥10% 的接收者，在窗口内须从 ≥ `--sink-min-repeats`（默认 3）笔 tx.from 相同、或 tx.to 相同的交易里收到过利润，否则降级为 UNCONFIRMED（reason `SINK_NO_ENTITY_EVIDENCE`）；`summary.sink_entity_evidence` 给出各 sink 的证据计数。实例形态：车队合约 0x62fc8082… 把利润分给 0x28c3c789…，所有笔 tx.to 相同。
- report 的"差距瀑布"（`gap_waterfall`，需 attribution 输出 + `--txmeta` + `--eth-usd`）：对 CONFIRMED+CONFIRMED_SINK 对手算毛利、gas(gasUsed×effectiveGasPrice×ETH/USD)、净额，并按**互斥顺序**归类：hooked V4 > 3 腿及以上 > 覆盖缺口(腿池不在 watchlist) > 2 腿且匹配到我方块末 episode(可比) > 2 腿且与同池块内抹平记录同块更晚 tx > 未知。未知类不估份额；并列我方头条净理论值与块内抹平合计。

## r3m 增补
- 同主体证据分两档：**头条**只认同一 `tx.from`（真正的发起者）≥ `--sink-min-repeats`（默认 3）笔 → `CONFIRMED_SINK`；**次要**：同一 `tx.to` ≥3 次，且该 `tx.to` 在窗口内把 ≥80%（按 tx 数）的 sink 候选利润都送给同一个 sink（专用车队合约，非公共路由）→ `CONFIRMED_SINK_CONTRACT`（单列，不进任何确认合计）；都不满足 → UNCONFIRMED（`SINK_NO_ENTITY_EVIDENCE`）。实例：0x28c3c789 从 10 笔 tx.to=0x62fc8082、10 个不同 tx.from 的交易收款 → 仅次要档。`summary.sink_entity_evidence` 另给 `per_contract`（候选笔数、集中度）。
- report 瀑布新增：`comparable_denominator`（2 腿·非 hook·腿池全在 watchlist = 类 4+5+6 的对手净额，作为可比分母）、`matched_to_our_block_end_episodes`（仅类 4）、`concentration_all_confirmed` / `concentration_hooked_confirmed`（Top1/3/5 笔占比与 Top3 发起者 tx.from 占比；每笔取净额，gas 未知取毛利）、`listed_separately_not_in_totals`（CONFIRMED_SINK_CONTRACT / UNWRAPPED_NATIVE / UNCONFIRMED / AMBIGUOUS / MAGNITUDE_MISMATCH / UNKNOWN* 的笔数与金额，不计入确认合计）。所有对手合计（头条、瀑布、实际 vs 理论、簇级）均只含 CONFIRMED + CONFIRMED_SINK。

## r3n 增补：全链对手侧（模型无关）
运行（节点机：采集 → 全链 txmeta → 离线 attribution/report）。**txmeta 用 `--registry`、不给 `--watchlist`**（候选按 registry 元数据预过滤环路；两者都不给则拉取所有 ≥2 swap 的交易；`--max-txs` 默认 200000；可续拉）：
```bash
python3 -m tools.chain_census.collect txmeta --rpc http://172.31.19.150:8547 --shards-dir /var/lib/census/shards --out /var/lib/census/txmeta_chainwide.jsonl.gz --max-rps 30 --registry /var/lib/census/pool_registry.json --max-txs 200000
python3 -m tools.chain_census.attribution --episodes reports/episodes.json --shards-dir data/census_shards --registry data/pool_registry.json --decimals data/token_decimals.json --eth-usd 3000 --txmeta data/txmeta_chainwide.jsonl.gz --out reports/attribution_chainwide.json
python3 -m tools.chain_census.report --decisions data/decisions.jsonl.gz --shards-dir data/census_shards --gate-result data/gate_result.json --gate-pools data/gate_pools.jsonl.gz --attribution reports/attribution_chainwide.json --txmeta data/txmeta_chainwide.jsonl.gz --eth-usd 3000 --out-json reports/census_report_chainwide.json --out-md reports/census_report_chainwide.md
```
- attribution 池元数据优先级：watchlist > registry > universe > **窗口内 PoolManager `Initialize` 事件**（补 currency0/currency1/fee/tickSpacing/hooks；topic 与解码复用 `universe.TOPIC_V4_INITIALIZE` / `parse_v4_initialize`，后者校验 keccak(PoolKey)==poolId；不一致的跳过并计数）。`summary.coverage` 区分 `meta_from_watchlist / meta_from_registry / meta_from_initialize_event / meta_from_universe / meta_missing`。
- report 新节"全链已实现套利（对手侧，模型无关）"（`chainwide_realized`，代码在 `chainwide.py`）：只用 CONFIRMED + CONFIRMED_SINK。合计（笔数/毛利/gas/净利）、按小时序列（补空桶，尾部 partial 单列）、结构拆分（腿数 2/3/4+、是否触及 hooked V4、venue 组合、环路币 Top10 —— 这些维度相互重叠，**各自给出、不跨维度相加**）、主体（tx.to Top10 / tx.from Top10：笔数、净利、占比，按"净（gas 已知）否则毛利"的值排序）、集中度（前 1/3/5 笔）、与我方口径衔接（差距瀑布类 4/5/6 净额占本节合计之比）。n<20 标 DEGENERATE，不外推，降级前缀照旧。

## r3o 增补
- **对账**（report 新节 `reconciliation`，代码 `reconcile.py`）：对同一批对手，按累计规则步骤重算头条总额并逐步归因：S0 旧规则（量级 `--old-rel-tol`/`--old-dust-usd`，默认 1% 与 $1；同 tx.from **或**同 tx.to ≥3；基线元数据覆盖）→ (a) sink 规则收紧为"仅同 tx.from"（同时给出移入车队合约档的金额/笔数）→ (b) 量级容差改为 5% 与 $0.01 → (c) 覆盖扩展到全部（仅靠 Initialize 事件等非基线元数据解码出的对手）= 新总额；并与存储状态直算的头条核对（residual）。车队合约档（CONFIRMED_SINK_CONTRACT，含最大单笔）与头条并列，`additive_to_headline=false`，"可与头条相加：否（不同证据档）"。局限已写入输出 `limitations`：只重算由量级/同主体证据逻辑产生的状态；dust 需价格+decimals（`--decimals`/`--token-prices`）；旧规则下从未被记为 sink 候选的交易无法复原；旧版 attribution 输出缺 `meta_sources` 时覆盖步骤跳过。
- 全链节新增 hooked 子集（及非 hooked）的集中度（前 1/3/5 笔、前 3 发起者）与去尾稳健性（去掉前 5 笔后的余额；整体前 5 笔里 hooked 的个数）。
- attribution `summary.coverage.missing_legs`：未解码腿按原因（dropped_no_meta / dropped_other）、事件类别（V2/V3/V4）、venue 类别、是否 hooked（无元数据的 V4 记 unknown）、所在 tx 的 swap 数（1/2/3/4+）拆分，并给出含缺失腿的 tx 数（及 ≥2 swap 者），用于检验缺失是否偏向 hooked / 多腿；每笔对手输出 `meta_sources`。

## 链上精确报价旁路（onchain_quoter，步骤 2）
对引擎估不了价的信号（hooked V4 / 窗口未初始化 / 费率未验证 / 搜索撞上限）在节点上用 `eth_call` + state override 注入 `contracts/UniversalOpportunityQuoter.sol`（地址 0x…4663）做**精确两腿往返**（`quoteLeg`：cheap 池用计价币买入、expensive 池卖出，引擎方向；不用 `quoteRoundtripUniversal` 因其只返回两个方向里最优者）。hook 在 eth_call 里真实执行。只读：仅 eth_call / eth_blockNumber / eth_getBlockByNumber（白名单，其它方法直接拒绝）。
- 字节码：`--quoter-bytecode-file`（预编译 runtime hex）或 `RH_BYTECODE_DIR/UniversalOpportunityQuoter.bin-runtime.hex`（与 radar_full_scanner 同机制），都没有才回退 solc（节点无 solc 时必须预先提供）。
- 限速/保护：`--max-rps`（默认 150，所有方法合计，令牌桶）；`--quiet-file`（存在则降到 `--quiet-rps` 默认 20）；`--pause-file`（存在则全停）；每 10 s 轮询 head 滞后（复用 health_watch.sample/is_breach），> `--pause-lag-s`（2.0）连续 3 次自动暂停，连续 3 次健康恢复，事件含时间戳写入 stats；`--stop-file` 结束。
- 对照组：`--control-sample-pct`（默认 2）抽 estimate.ok 信号，在引擎同一 amount_in 上对比 gross；report 的 `--onchain-quotes` 节给出一致性，符号一致率 < 95% 整节标 `ONCHAIN_QUOTER_DISAGREES`。金额全为理论值。
- 吞吐（fix1/2）：队列按 (cheap,expensive) 只留最新一条（旧的记 SUPERSEDED，无 RPC）、最新块优先；`--pair-min-interval-blocks`（默认 10）同一对每 N 块最多报一次（THROTTLED_PAIR）；先报粗网格 `--coarse-sizes-usd`（30,300,3000），仅当粗网格有正利润才在最优粗尺寸的邻域内细化其余 size；`--workers`（默认 4）线程共享全局令牌桶；过期（STALE）信号入队前即丢弃，不发 RPC。V4 池报价前校验 keccak256(abi.encode(PoolKey)) == pool id，不符记 POOLKEY_MISMATCH（不花 RPC）；tick_spacing / tickSpacing 两种键名均可。stats 按类别给 eligible_unique_pairs、quoted_pairs、coverage_pairs / coverage_signals、calls_per_quoted_pair。
- V4 腿的 `quoteLeg` pool 参数传零地址（合约 V4 分支只解 PoolKey，32 字节 pool id 放进 address 字对会让 ABI 解码空数据 revert）；编码器对非 20 字节地址直接拒绝。revert 数据解析：PoolManager WrappedError(0x90bfb865) -> `HOOK_REVERT`（hook_address / hook_selector / inner_reason_selector），其它自定义错误 `REVERT_<selector>`，空 `REVERT_EMPTY`；stats 与 report 的 HOOKED 节按状态及 (hook, 内部原因) top20 拆分，并给出成功报价的 hooked 对数。HOOK_REVERT = hook 拒绝我方调用者（可能为白名单/限制交易者），对我方不可达。
- 存量/流量（report `--onchain-quotes` + `--shards-dir` + `--static-min-blocks` 默认 600）：池状态版本=窗口 shards 里该池最近一条 Swap/Sync/Mint/Burn/ModifyLiquidity 日志 (block, logIndex)（V4 池用 topics[1]），无则 PRE_WINDOW；同 (cheap 版本, expensive 版本, 方向) 只计一次取最大；deciding 池=版本较旧者，同版本持续 >= N 块或窗口内无触及日志 → STATIC_INVENTORY，单列为存量（一次性，取最大），不入流量。另给 flow / stock 的 top10 池与 top1/top3 集中度。未给 shards 则标“未区分存量/流量”。HttpRpcClient 的 HTTP 重试经 BucketLimiter 从同一全局令牌桶扣令牌（stats.rpc_http 统计 attempts/retries/errors）。
- hook 额外 gas 未建模（`--hook-gas-extra` 默认 0，行内 `hook_gas_not_modeled`）。

```bash
python3 -m tools.chain_census.onchain_quoter --follow-glob '/data/census_p3as*/eng/decisions.jsonl' --watchlist /data/census_work/watchlist.json --registry /data/census_work/pool_registry.json --rpc http://127.0.0.1:8547 --out /data/census_work/onchain/onchain_quotes.jsonl.gz --stop-file /data/census_work/STOP_ONCHAIN
```

## 三角环路实时扫描（tri_scanner，步骤 3）
对"刚被触及的池"枚举以 USDG / WETH 为首尾的 3 腿环路，用链上 `contracts/TriangularQuoter.sol` 的 `quoteTriangular(pools[3], poolKeys[3], tokens[3], amountsIn[])` 做精确报价（`eth_call` + state override 注入到 0x…4663，**一次调用评估所有 size**，钉在同一个 head；hook 在 eth_call 内真实执行）。只读：仅 eth_call / eth_blockNumber / eth_getBlockByNumber，不签名不发送。独立进程，与 onchain_quoter 共用令牌桶 / quiet / pause / 滞后暂停 / stop 机制。
- 池图：`--registry` + `--watchlist`（registry 为底，watchlist 非空字段覆盖；`usd_volume` 来自 watchlist），只留 status=RESOLVED、费率已知、venue ∈ {v2, v3 类, v4（含 hooked）} 的池；**含单池币对**；每个币对按 usd_volume 取前 `--max-pools-per-pair`（3）。V2 无可信费率的池默认丢弃（`--v2-fee-bps` > 0 才按假设费率保留并标 v2_fee_assumed）；V4 池报价前校验 keccak(PoolKey)==pool id（tick_spacing / tickSpacing 皆可），不符不入图。
- 触发：decisions 中 `applied=true` 的日志取其 `pool`；另每 `--sweep-interval-blocks`（300）对 Top-`--sweep-top-k`（50）池做一次全量扫。
- 环路：`--bases`（USDG,WETH）。被触及池 P 不含 base：base→X→Y→base 与 base→Y→X→base（P 为中腿）；P 含 base：base→x→z→base（P 为首腿）与 base→z→x→base（P 为末腿），z 取同时与 x、base 有池的币，按流动性取前 `--max-z`（5）。每条边按池序取组合，单次触发最多 `--max-cycles-per-trigger`（12），去重键 (三个池, 币序, 触发块)。
- 节流：同一环路每 `--cycle-min-interval-blocks`（10）最多报一次（THROTTLED_CYCLE）；队列只留同环路最新触发（SUPERSEDED）；STALE（head − 触发块 > `--max-lag-blocks` 20）不报价。
- 报价与 gas：sizes `--sizes-usd`（30,100,300,1000,3000）换算成 base（ETH/USD 取 WETH/USDG 池 slot0）；毛利 = bestAmountOut − bestAmountIn；gas = `--gas-units-tri`（默认 2 腿 MEDIAN_GAS_USED × 1.5，**ESTIMATE**，未实测 3 腿）× baseFee × ETH/USD；hooked 腿每条另加 `--hook-gas-extra`（0 = hook gas 未建模，行内 `hook_gas_not_modeled`）。毛利>0 的在 head 前进至少 1 块后复报最优 size（一次调用），记 `still_positive_next_block`。
- revert 分类：`LegQuoteFailed`（含 leg 序号、池、内部原因；内部是 WrappedError 则 HOOK_REVERT 并带 hook 地址/选择子）/ `ZeroLegOutput` / `NoValidQuotes` / `REVERT_EMPTY` / `REVERT_<selector>` / `ERROR`（传输错误）。V4 腿的 `address pool` 槽位传零地址（32 字节 pool id 会令 ABI 解码空数据 revert）。
- 限速：`--max-rps` 默认 50（旁路合计 ≤ 150：onchain_quoter 100 + tri 50），`--quiet-rps` 10，`--workers` 2；ONCHAIN_QUIET / ONCHAIN_PAUSE / 滞后 > 2 s 连续 3 次暂停；HTTP 重试也从全局桶扣令牌。
- 字节码：节点无 solc → 用 `--quoter-bytecode-file`（solc 0.8.26 `--optimize --bin-runtime` 预编译的 runtime hex），或 `RH_BYTECODE_DIR/TriangularQuoter.bin-runtime.hex`，都没有才回退 solc。可附 `--quoter-bytecode-sha256`；给定值必须等于解码后 runtime bytes 的 SHA-256，否则启动失败。当前 `ops/census/TriangularQuoter.bin-runtime.hex` 实测 SHA-256：`e6d19e9c0347458cd8b6f32f4bbc7b32436e95f23231832c13d56617cffa6f46`。
- 输出：`tri_quotes.jsonl.gz`（每个被报价环路一行）与同目录 `tri_stats.json`（触发数 / 枚举与 eligible 环路 / coverage_cycles / 丢弃状态占比 / 分钟状态序列 / 实测 calls_per_cycle 外推的 ESTIMATE rps / 实际 rps / bytecode SHA-256 / 暂停事件 / 图统计）。
- report：`--tri-quotes tri_quotes.jsonl.gz [--tri-stats ...] [--shards-dir ...]` 增加"三角环路（链上精确报价）"节：报价 / 正利润条数、存量 / 流量拆分（状态版本取三池中最旧者为 deciding，复用 onchain_stock_flow）、next-block 仍正占比、按 hooked 腿数 / venue 组合 / 中间币 Top10 / Top 池集中度拆分、HOOK_REVERT 按 hook 地址 Top10；并列展示对手 3 腿及以上已实现净利（口径不同，**不得相加**）。

```bash
python3 -m tools.chain_census.tri_scanner --follow-glob '/data/census_p3as*/eng/decisions.jsonl' --watchlist /data/census_work/watchlist.json --registry /data/census_work/pool_registry.json --rpc http://127.0.0.1:8547 --quoter-bytecode-file /data/census_work/TriangularQuoter.bin-runtime.hex --out /data/census_work/onchain/tri_quotes.jsonl.gz --stop-file /data/census_work/STOP_ONCHAIN
```
