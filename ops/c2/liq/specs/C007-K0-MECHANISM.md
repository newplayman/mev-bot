unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C007：R-046 "k=0 同块落地"机制复核（只读离线分析）

GOAL
用户质疑：对手套利与它的"触发 tx"落在同一块（k=0），对手凭什么能在触发上链前就做出反应？逐笔用数据回答 k=0 的机制，并给出"我方要进 k=0 需要什么"。交付 `ops/c2/liq/REPORT-C007-K0-MECHANISM.md`（≤30 行）+ 数据表。

已知事实（二级已核，直接用）
- RH 链约 8.8 块/s（约 110 ms/块），排序器先到先得，Timeboost 未启用。
- 官方 feed **每条消息 = 1 个 L2 块**，`seq` = L2 块号；同一消息里所有 tx 共用同一个 `recv_wall_ns`，只有 `ordinal` 区分先后；feed `ordinal` = 块内 `txIndex − 1`（txIndex 0 是系统 tx）。实测：tx 0x8d6a47…（seq 85716331, ordinal 0）↔ 块 85716331 txIndex 1。
- 推论（待你用数据检验，不得直接当结论）：feed 只在块封好后才发布，所以 k=0 的对手**不可能是看到 feed 里的触发再反应**。候选机制：
  - H1 同一 tx / 识别错配：触发 tx 就是套利 tx 自身，或触发是该套利 tx 的上一跳；
  - H2 同一实体：触发与套利的 from 相同或 to（合约）相同，或二者资金同源（同一 EOA 资助）；
  - H3 投机连发（spam）：对手在大量块里持续发 tx（含大量 revert / no-op），恰好排在触发之后的那笔被计为 k=0；
  - H4 共同外因：触发与套利都是对链下价格（CEX ETH 价格跳动）的反应，二者在同一块内先后到达；
  - H5 其他（如私有通道 / 预知 pending）——只有排除 H1–H4 后仍大量剩余才可提出，并给证据。

数据（全部只读）
- 对手套利逐笔表（已修正闭环口径）：
  - 周末 W0：amd-mi50 `~/mev-research/liq/r046-analysis-c2/opponent_full_c2fix/arbs.csv`（941 笔，k=0 186 笔），原始块/回执/trace：`~/mev-research/liq/r046-collection-1230/capture-1119/`（`raw_http.jsonl` 5.4 GB，流式读；`ledger.jsonl` 索引）。
  - 工作日 10/8、10/9：`~/mev-research/liq/r046-weekday-c2/S_*/arbs.csv`（合并表 `weekday_arbs_all.csv`，7,431 笔，k=0 1,927 笔），原始数据 `~/mev-research/liq/r046-weekday-c2/raw_S_*`（同格式）。
  - arbs.csv 字段：tx_hash, block_number, tx_index, pools, binding_source, k, trigger_tx, trigger_block, start_asset, gross/net_profit_native, profit_usd, same_pool_first。
  - 解析原始数据可参考 `tools/r046_full_stream_runner.py` 的流式读法（工作树 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-r046-analysis`，只读参考）。
- 历史 feed 录制（离线文件，**严禁连接任何 feed**）：amd-mi50 `~/mev-research/liq/r046-feedrec-090537Z/feed-20261011T*.jsonl.gz`（10 个小时文件，覆盖 10/11 09:05Z 起；字段 seq, ordinal, tx_hash, from, to, selector, calldata_length, recv_wall_ns, recv_monotonic_ns），本地副本 `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/r046/feed-record-090537Z/`。只覆盖周末 W0 部分时段。
- 补充链上读取：amd-mi50 家庭节点 `http://127.0.0.1:8547`（archive ≥约 80,000,000 块 + trace），例如取对手地址在邻近块的全部 tx（含 revert）以检验 H3、取资金来源以检验 H2。新鲜度闸门：`eth_syncing==false` 且最新块距今 ≤10 s，否则每 60 s 重试；并发 ≤8、batch ≤100、getLogs ≤10,000 块。
- CEX 价格（H4）：Binance 公共 REST `GET https://api.binance.com/api/v3/aggTrades?symbol=ETHUSDT&startTime=<ms>&endTime=<ms>`（无 key；从 Mac 调用，≤5 req/s，总 ≤2,000 次），只对抽样的 k=0 案例取块时间 ±3 s 窗口；块时间戳是秒级，用 feed `recv_wall_ns` 作 W0 的毫秒级时间参考。股票代币套利不适用 ETH 价格时写 N/A。

分析要求（W0 与工作日分开给，样本量不够就全量，否则每组抽 ≥300 笔 k=0）
1. 逐笔：触发 tx 与套利 tx 的块号、txIndex、差值（是否紧邻 +1）、二者 from / to；分类 H1（同 tx / 上一跳）、H2（同 from 或同 to，或一跳资金同源）、其他。
2. 到达时间：W0 中 k=0 案例在 feed 里的 seq / ordinal / recv_wall_ns，验证"同块 = 同一消息、时间差 0"；对 k=1 案例给"触发所在消息 → 对手所在消息"的 recv 时间差（ms）分布作对照（这才是真实的反应时间）。
3. H3 投机连发：对 k=0 对手地址统计 ±50 块内的发 tx 次数、revert 率、无 Swap 的 tx 比例、与触发无关的块占比；判断是否"每块都在发"。
4. H4：k=0 案例块时间前 0–2 s 内 CEX ETHUSDT 是否有 ≥X bps 跳动（X=2/5/10 三档），与随机块对照组比较命中率。
5. 按对手地址（from 与 to 合约）分组：每组 k=0 笔数 / $、k=0 份额、ordinal 差分布、H 分类占比；top10 列表。
6. 结论：k=0 的主导机制（给各 H 的笔数 / $ 占比）；"我方要进 k=0 需要什么"（是速度可解，还是需要成为触发者 / CEX 驱动预发 / 连发）。

纪律
- 只读；不发交易；不碰钱包/私钥；**不得连接任何 RH feed 或 websocket**。amd-mi50：`nice -n 10`，单作业 ≤4 GB，≤8 线程；禁止不带过滤的 `ps`/`ps aux`/读 `/proc/*/cmdline`。Mac 单进程 <300 MB。
- 禁止删除；数字来自原始数据，不知道写 UNKNOWN，不当 0；原始抽样与请求落盘并记 SHA256。
- do NOT use run_in_background / background shells; run everything in the foreground and finish.
- 工作树（当前目录）：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-k0`。不要 git push；`git add <具体路径>`，message 以 `liq: C007 k0` 开头。大文件放 `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/r046/k0/`，manifest 记 SHA256。

DELIVERABLES
1. `tools/r046_k0_mechanism.py` + 测试（覆盖 H1/H2 分类、ordinal↔txIndex 映射、k=1 反应时间计算、spam 统计、CEX 跳动判定）。
2. `out/k0/k0_cases_{w0,weekday}.csv`、`out/k0/by_address.csv`、`out/k0/reaction_ms_k1.csv`、`out/k0/cex_check.csv`、`out/k0/summary.json`。
3. `ops/c2/liq/REPORT-C007-K0-MECHANISM.md` ≤30 行：第一行 `[DONE]`/`[BLOCKED]`；各机制占比（笔数 / $）；k=1 真实反应时间分布（p10/p50/p90 ms）；top 对手画像；"我方需要多快 / 需要什么才能进 k=0"；UNKNOWN。

VALIDATION
- pytest 全过（贴输出）。附录：每类机制各 2 个实例（tx hash、块、txIndex、from/to、ordinal、recv_wall_ns），可人工复核。
