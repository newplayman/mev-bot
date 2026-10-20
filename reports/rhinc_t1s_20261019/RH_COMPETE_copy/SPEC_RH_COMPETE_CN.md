# SPEC RH_COMPETE：RH Morpho 清算边界窗口"竞争者全量普查"（只读离线）

你是执行器。直接执行，不要只输出计划、不要等待审阅、不要后台运行。全部报告用简体中文。

## GOAL
对 RH 链（chain id 4663）近 30 天 Morpho 清算历史事件，在每个事件的边界窗口内做**全量交易 trace 普查**，找出所有针对同一仓位的尝试者（不只是赢家），回答"第二梯队边界前连发试探"这条路线的**真实命中率**，并纠正上一轮的口径缺口。

## CONTEXT（自包含，不要整读大文件）
- RH 是 Arbitrum Nitro 链，约 10 块/秒，`block.timestamp` 为**整秒**，同一秒约 10 块共享同一时间戳。
- Morpho Blue 合约：`0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010`。`liquidate(MarketParams,address borrower,uint256 seizedAssets,uint256 repaidShares,bytes data)` selector `0xd8eabcb8`；MarketParams = (loanToken, collateralToken, oracle, irm, lltv)，market id = `keccak256(abi.encode(MarketParams))`。Liquidate 事件签名 `Liquidate(bytes32 indexed id,address indexed caller,address indexed borrower,uint256 repaidAssets,uint256 repaidShares,uint256 seizedAssets,uint256 badDebtAssets,uint256 badDebtShares)`（topic0 自己算 keccak）。
- 输入事件表（在 amd-mi50 上）：`/data2/rh_boundary_20261019/boundary_rows.jsonl`，220 行，每行字段含 `tx_hash, log_index, event_block_N, event_ts_N, market_id, borrower, caller, winner_eoa, winner_to, winner_tx_index, category, T_star, B_star, B_star_ts, delta_B, status`。`category` 取值：`CATEGORY_2_TIME_PUSH`（171 有效，主分析对象）、`CATEGORY_1_AT_N_MINUS_1`（26，对照）、`CATEGORY_3_IN_BLOCK*`（只列不分析）。`status != "OK"` 的行单列为 UNKNOWN。
- 金额：`/data2/rhinc_b_lead/enriched_events_322.json`（list，322 个 30 天全部事件，字段含 `tx, log_index, market, loan_symbol, gross_incentive, seized_value, repaid_assets, timestamp`）。`gross_incentive` 是借出资产最小单位；`loan_symbol` 为 USDG/USDC 时按 6 位小数、1 USD 折算；其他借出资产先查该 token `decimals()`，无可靠价格则金额记 `UNKNOWN`（不得编价）。220 个样本是 322 个中按毛奖励分层抽的，报告里要写清样本覆盖：220 个样本毛奖励合计 / 322 个合计。
- **上一轮口径缺口（本任务要修正的）**：上一轮只统计"赢家本人（同 caller 或同 EOA）在它赢下的事件窗口内的 `status=0` 交易"，据此判定头号赢家"0 次失败 = 精确对时单发"。漏掉了：(a) `status=1` 的**空操作试探**（合约先读 Morpho 状态、判断健康则直接返回，不回滚）；(b) **输家**的尝试；(c) 同一实体用**多个 EOA** 喷射（例：合约 `0x1977174e0f1fd81e67514019107dde0790028fa4` 在②类赢 69 笔，但赢家 EOA 至少 7 个，最多的一个 EOA 仅 10 笔）。
- 上一轮折算口径：ETH 价格按 **2,490 USD** 折算 gas（T1R 用过的口径），报告中注明。

## TARGET
- 机器：`ssh d3-111-claude`（amd-mi50，家庭 RH Nitro 归档节点）。
- RPC：只用 `http://127.0.0.1:8547`（在 amd-mi50 本机）。`debug_traceBlockByNumber` + `{"tracer":"callTracer"}` 可用。
- 远端输出目录（新建）：`/data2/rh_compete_20261019/`。

## CWD
本地工作树：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t1s-rhcompete-20261019`。本地交付目录（新建）：`reports/rhinc_t1s_20261019/RH_COMPETE_agy/`。

## 方法（必须照做）
1. **窗口**：②类与 UNKNOWN 外的①类事件：`lo = min(B_star, event_block_N) − 20`，`hi = max(B_star, event_block_N) + 10`。①类若 `B_star` 远早于 N（delta_B > 20），改用 `[N − 20, N + 10]`。③类不跑。
2. **全块 trace**：窗口内每个块调用 `debug_traceBlockByNumber(hex, {"tracer":"callTracer"})`，同时 `eth_getBlockByNumber(hex,true)` 取 tx 列表与时间戳、`eth_getBlockReceipts`（不可用则逐笔 `eth_getTransactionReceipt`）取 `status, gasUsed, effectiveGasPrice, logs`。块级结果按块号缓存到 `/data2/rh_compete_20261019/cache/`（gz），断点可续跑。
3. **尝试归因**（对每笔 tx 递归遍历 call tree 的全部 frame，含 STATICCALL）：
   - `STRONG`：某 frame `to == Morpho` 且 selector == `0xd8eabcb8`，解码出的 borrower == 事件 borrower，且由 MarketParams 算出的 id == 事件 market_id。
   - `WEAK`：非 STRONG，但某 frame `to == Morpho` 且其 input 中含事件 borrower 的 32 字节左补零编码；或顶层 tx input 的十六进制中含 borrower 地址（去 0x 小写子串）。
   - `WINNER`：该 tx 的 receipt 中含该事件的 Liquidate log（topic 的 id 与 borrower 吻合）。
   - 每笔尝试记录：`event_key(tx_hash:log_index), tier, tx_hash, from(EOA), to(顶层合约), block, block_offset_vs_Bstar, ts_offset_vs_Tstar(秒), tx_index, block_tx_count, status, liquidated(bool), gas_used, gas_cost_wei, revert_reason(若有)`。
4. **实体聚类**：以顶层 `to` 合约为主键；同一 EOA 调过多个合约则把这些合约并为一个实体（union-find）；每个实体记录 EOA 数、合约列表。纯 EOA 直接调 Morpho 的，实体 = 该 EOA。
5. **事件级**：`n_entities_attempting`、赢家实体、赢家在本事件内是否有"先于获胜块的尝试"（有 = probe 型，无 = single 型）、输家实体及其位置（落在 B\* 同块且在赢家之后 / 更晚块）。
6. **实体级**：`events_attempted, events_won, hit_rate, 每事件尝试笔数中位数, 边界前尝试笔数中位数, 首次尝试相对 B* 的块偏移分布, n_EOAs, status=1 空操作笔数, status=0 回滚笔数, 总 gas 成本(wei/ETH/USD)`；风格：在其尝试过的事件中 ≥50% 有边界前尝试 → `PROBER`，否则 `SINGLE`。

## 必须回答的五个问题（报告第 1 节用表格回答，每个数字可由 summary.json 复算）
- **Q1** ②类胜出最多的 3 个实体：是否有边界前尝试（含 status=1 空操作）？是否输过（尝试了但没赢的事件数）？
- **Q2** 连发派命中率：所有 PROBER 实体 Σwon / Σattempted；按"该事件是否有 SINGLE 型实体也在尝试"分两列给出。
- **Q3** 无头部竞争切片：②类中前 3 大实体都没尝试的事件 → 笔数、毛奖励 USD 合计、按 market 分列。
- **Q4** 竞争深度：②类每事件尝试实体数分布（1 / 2 / 3 / ≥4）。
- **Q5** 新进入者粗估（**明确标注为估计，链上他人利润不是我方收益**）：假设新进入者对每个②类事件都连发试探，若赢家为 SINGLE 型则其胜率 p=0，否则 p = 1/(该事件 PROBER 实体数 + 1)；给出 Σp 笔数、Σp×毛奖励 USD（30 天与每天），并给 p 减半的敏感性。

## CONSTRAINTS（硬线，违反即任务失败）
- 只读：不读任何密钥、不签名、不构造或广播交易、不部署。
- 只连 amd-mi50 本机 `127.0.0.1:8547`。**禁止**连实盘机 18.188.1.151、Ohio 节点、任何官方 feed、任何外部 RPC。
- 并发 ≤4，单批 ≤20，`nice -n 10`，内存 ≤8 GB；若节点 head 落后 wall clock >50 块则暂停 10 秒再继续。
- 只新建、不删除：**禁止 `rm`/`rm -rf`/覆盖他人文件**；只写 `/data2/rh_compete_20261019/` 与本地交付目录；不修改 T1R 的任何文件与 `/data2/rh_boundary_20261019/`、`/data2/rhinc_b_lead/`。
- **不启动任何后台常驻进程**（禁止 setsid/nohup/&/tmux/screen/cron）。脚本在 ssh 前台跑；若单次太长就分段（按事件下标区间）多次前台调用，靠缓存续跑。
- 不 push。
- 缺数据一律 `UNKNOWN`，不得填 0。

## DELIVERABLES
远端 `/data2/rh_compete_20261019/`：`compete_census.py`（及辅助脚本）、`attempts.jsonl`、`events_compete.jsonl`、`entities.json`、`summary.json`、`run.log`。
本地 `reports/rhinc_t1s_20261019/RH_COMPETE_agy/`：
1. `REPORT_RH_COMPETE_CN.md`：第 1 节 Q1–Q5 表格答案；第 2 节方法与归因规则；第 3 节口径与局限（分层样本、WEAK 误归因风险、③类排除、ETH 价口径）；第 4 节自检记录；第 5 节文件清单与 sha256。
2. `summary.json`、`entities.json`、`events_compete.jsonl` 拷回本地；`attempts.jsonl` 若 ≤5 MB 拷回，否则只写 sha256 与行数。
3. 代码拷回本地。
4. 在本工作树 `git add` 交付目录与本 spec 并 `git commit -m "feat(t1s): RH Morpho boundary-window competitor census"`（本地提交，不 push）。

## VALIDATION（必须在报告第 4 节贴出原始输出）
1. 随机 5 个事件：你算出的赢家 tx 的 `tx_index` 与 `boundary_rows.jsonl` 的 `winner_tx_index` 一致；且该 tx receipt 含 Liquidate log。
2. 随机 5 笔非赢家尝试：打印匹配到的那个 frame（to、selector、解码出的 borrower/market id 或命中的 32 字节）。
3. status=1 空操作尝试：若存在，至少贴 2 例的 frame 证据；若不存在，明确写"按上述规则全窗口未发现"。
4. Q2、Q3 的数字用一段独立的 10 行以内脚本从 `attempts.jsonl` 复算并贴输出，与 summary.json 一致。
5. 运行结束时贴 `ls -la /data2/rh_compete_20261019/` 与 `wc -l` 各 jsonl。

最后一行输出：`TASK_STATUS: DONE` 或 `TASK_STATUS: PARTIAL <原因>`。
