# SPEC B1_ATTRIB：Base Morpho 清算的"价格在哪里变的"归因 + 可清算窗口（只读测量）

你是执行器。**直接执行到交付，不要只输出计划、不要等待审阅、不要启动后台任务、不要询问是否继续。** 全部报告用简体中文；代码标识符英文。

## GOAL
对 30 天 Base Morpho Blue 净正清算样本，逐笔判定"让这个仓位变成可清算的那次变化发生在哪里"，并测出可清算状态在被清算前持续了多少个区块。只做历史数据的只读测量，不涉及任何发送、签名、执行设计。

背景（已确证，勿重测）：10/08 崩盘日前 100 笔大额清算，按 Morpho 自身 `liquidate` 只读调用在块 B−1 状态全部 `position is healthy`（0/98），且 `price(B−2)==price(B−1)`，即价格在清算所在块内部才变。但该结论只覆盖崩盘日；平静日与长尾**未测**。另有一份旧测量（同块预言机交易仅 1–5%）方法已被证不可靠，不要引用其结论。

## CONTEXT（自包含）
- 输入：本工作树 `reports/rhinc_t1r_20261019/BASE_EXIT_30D_agy/exit_rows_30d.jsonl`（1,483 行，每行一笔 Base Morpho 清算；字段含 `tx_hash, block_number, day_utc, borrower, caller, collateral_symbol, net_profit_usdc, is_net_positive, repaid_assets_usdc`）。**处理对象：全部 `is_net_positive == true` 的行（约 1,038 笔）。**
- 爆发日：`day_utc ∈ {2026-10-08, 2026-10-15}`；其余为平静日。所有汇总都要分"爆发日 / 平静日"两栏。
- 自检基准：`reports/rhinc_t1r_20261019/BASE_TIEBREAK_agy/tiebreak_8_rows.json`（8 笔，已知在 B−1 全部 healthy、链下 HF 1.0004–1.0109）。
- Morpho Blue（Base）：`0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb`（以回执中 `Liquidate` 日志的发出地址核对）。
  - `Liquidate(bytes32 indexed id, address indexed caller, address indexed borrower, uint256 repaidAssets, uint256 repaidShares, uint256 seizedAssets, uint256 badDebtAssets, uint256 badDebtShares)`
  - `idToMarketParams(bytes32)` → `(loanToken, collateralToken, oracle, irm, lltv)`；`position(bytes32,address)`；`market(bytes32)`
  - `liquidate((address,address,address,address,uint256) marketParams, address borrower, uint256 seizedAssets, uint256 repaidShares, bytes data)`；健康仓位回滚字符串为 `position is healthy`（`Error(string)`，选择器 `0x08c379a0`）。
- 预言机多为 `MorphoChainlinkOracleV2`：只读 `price()`、`BASE_FEED_1() / BASE_FEED_2() / QUOTE_FEED_1() / QUOTE_FEED_2() / BASE_VAULT() / QUOTE_VAULT()`。feed 多为 Chainlink 代理：`aggregator()`、`description()`、`latestRoundData()`；能读就读 `typeAndVersion()`。读不到的（非标准预言机）记 `oracle_kind=UNKNOWN` 并保留原始返回。
- 已知 topic：`AnswerUpdated(int256,uint256,uint256)` = `0x0559884fd3a460db3073b7fc896cc77986f16e378210ded43186175bf646fc5f`。其它事件签名（`Liquidate`、`NewTransmission`、`NewRound` 等）用 keccak256 现算，并用一条真实链上日志核对后再用；U26D 上若无 keccak 库，先查 `~/venvs/p4b` 是否有 `eth_hash`/`eth_utils`/`Crypto.Hash.keccak`，只用已装的，**不要 pip 安装任何东西**。

## 每笔要测的（按顺序，前一步能定类就继续记录后续字段，不要提前跳过）
1. `eth_getTransactionReceipt(tx)`：`status`、`transactionIndex`(=liq_idx)、`from`、`to`、全部日志；找到 Morpho 的 `Liquidate` 日志 → `market_id`、`borrower`、`repaidShares`、`seizedAssets`。
2. 市场依赖集（按 market 缓存）：`idToMarketParams` → oracle；oracle 的各 feed / vault；各 feed 的 `aggregator()`、`description()`、`typeAndVersion()`。依赖地址集 D = {oracle, 非零 feeds, 各 aggregator, 非零 vaults}。
3. **自带更新（SELF_UPDATE）**：清算 tx 自己的回执里，在 `Liquidate` 日志之前，是否有 D 中地址发出的日志，或 topic0 属于价格更新类（AnswerUpdated / NewTransmission / NewRound / 任何非 Morpho、非 ERC20 Transfer/Approval 的日志都列出 emitter 与 topic0）。记 `self_update_emitters`。
4. **价格变化定位**：`oracle.price()` 在 `L−1` 与 `L`（L=清算块号）各读一次；记 `price_changed_in_L`。
5. **同块推价（SAME_BLOCK_PUSH）**：`eth_getLogs({blockHash: L 的哈希, address: [D 中各 aggregator 与 feed]})`；若有 `transactionIndex < liq_idx` 的价格日志 → 记最近一条的 `push_idx`、`gap = liq_idx − push_idx`、推价 tx 的 `from/to/前 4 字节选择器`（`eth_getTransactionByHash`），以及 `push_from == liq_from` 是否成立。
6. **块前可清算（PRE_BLOCK）**：在 `L−1` 状态做 Morpho `liquidate` 只读 `eth_call`：`from = 回执的 tx.from`、`to = Morpho`、参数用该笔真实的 `marketParams / borrower / seizedAssets=0 / repaidShares=真实值 / data=0x`。分类：回滚原因恰为 `position is healthy` → HEALTHY_AT_L−1；成功或任何其它回滚（如代币转账失败）→ 说明已通过健康检查 → LIQUIDATABLE_AT_L−1。**保留原始回滚字节**。同时用 `position/market/price(L−1)/lltv` 离线算 HF（不计应计利息，字段注明），两者不一致的列入 `inconsistent` 清单。
7. 若 LIQUIDATABLE_AT_L−1：在 `[L−1800, L−1]` 内二分查找首个可清算块 F（同一判定方法），`window_blocks = L − F`（Base 2 秒/块）；判定非单调时记 `non_monotonic=true` 并给出探测点。
8. 定类（每笔恰一个 `trigger_class`）：
   - `SELF_UPDATE`：第 3 步命中
   - `PRE_BLOCK`：第 6 步 LIQUIDATABLE_AT_L−1（附 window_blocks）
   - `SAME_BLOCK_PUSH`：第 6 步 HEALTHY 且第 5 步命中（附 gap）
   - `IN_BLOCK_UNEXPLAINED`：第 6 步 HEALTHY、`price_changed_in_L=true`、第 3/5 步都未命中——对其中最多 30 笔，取 `eth_getBlockByNumber(L, true)`，列出 `transactionIndex < liq_idx` 且 `to ∈ D` 或 `to` 与清算 tx 同发送者的交易
   - `HEALTHY_PRICE_UNCHANGED`：第 6 步 HEALTHY 且价格未变（可能是利息或其它）
   - `UNKNOWN`：非标准预言机或调用失败（写明原因）

## RPC 与连接纪律（硬约束，写进代码，不靠自觉）
- 只用 Base 公共免费端点轮询池，例如 `https://mainnet.base.org`、`https://base-rpc.publicnode.com`、`https://base.drpc.org`、`https://base.llamarpc.com`、`https://1rpc.io/base`、`https://base.meowrpc.com`、`https://base-mainnet.public.blastapi.io`。先对每个端点做**一次**历史状态探测（如 30 天前某块的 `eth_call`），只把支持历史状态的端点用于第 4/6/7 步。
- 每端点 ≤5 请求/秒、≤2 并发；全局 ≤20 请求/秒；总请求预算 ≤40,000，到上限即停止并按已完成部分出报告。
- 429：该端点指数退避 30 s→10 min；403 / Cloudflare 挑战页 / 任何 4xx 封禁迹象：该端点本次运行永久剔除，不重试探测。每个请求带显式 `User-Agent: mev-research-b1/1.0`。
- **不得**使用任何带 key 的端点：不读 `~/.config/ats/secrets.env`，不用 ATS_ALCHEMY_*，不用 dRPC key。
- 每次请求记一行到 `rpc_log.jsonl`：时间、端点主机名、method、状态、耗时（不得含 key，公共端点本无 key）。

## TARGET / CWD
- 代码与交付写在本工作树：`reports/base_t1b_20261019/B1_ATTRIB_agy/`（自建）。
- 计算在 U26D 上跑：`ssh u26d`。远端工作目录 `/home/u00/mev-research/base/t1b_b1_attrib_20261019/`（只新建）。用 `scp` 传脚本与输入，**用前台 `ssh u26d '...'` 运行**（可在远端命令里打印进度），跑完 `scp` 结果回本工作树。U26D 是 Python 3.14、无 tmux；只用标准库 + 已装库。
- 本地 Mac 不跑重计算。

## CONSTRAINTS
- **禁止 `rm -rf` 与任何删除操作，本地与远端都只新建目录/文件。**
- 不连 `18.188.1.151`（实盘机）、不连任何 Ohio 节点、不连任何官方 feed；不读任何密钥文件；不签名、不发送交易、不部署。
- 不要 `git commit`、不要 `git push`、不要改本工作树里 `reports/base_t1b_20261019/B1_ATTRIB_agy/` 以外的文件。
- 不引用旧 BASE_ADJ 的分类结论；所有数字必须来自本次 RPC 实测或输入文件。

## DELIVERABLES（`reports/base_t1b_20261019/B1_ATTRIB_agy/`）
1. `b1_attrib.py`（主脚本）与 `test_b1_attrib.py`（离线单测：分类逻辑、回滚字节解析、二分查找、限速器；不联网）。
2. `b1_rows.jsonl`：每笔一行，含上面所有字段 + 原始回滚字节 + 用到的块号。
3. `b1_markets.json`：每个涉及市场的依赖集与 `description/typeAndVersion/oracle_kind`。
4. `b1_summary.json` 与 `REPORT_B1_ATTRIB_CN.md`，至少包含：
   - 表 1：`trigger_class` × {爆发日, 平静日} 的笔数与 `net_profit_usdc` 合计；
   - 表 2：同上再按 `collateral_symbol`（WETH / cbXRP / SOL / 其它）拆开；
   - 表 3：`PRE_BLOCK` 的 `window_blocks` 分布（=1、2–5、6–30、31–300、>300）及各档净额；
   - 表 4：`SAME_BLOCK_PUSH` 的 `gap` 分布、推价 tx 的 `to`/选择器前 5 名、`push_from==liq_from` 占比；
   - 表 5：`SELF_UPDATE` 的 emitter / topic0 前 10 名及对应市场；
   - 表 6：`IN_BLOCK_UNEXPLAINED` 抽查到的块内前序交易；
   - 一致性：第 6 步 eth_call 与离线 HF 不一致清单；
   - 抽查清单：每个 `trigger_class` 随机 3 笔，附 tx_hash 与原始 RPC 响应文件路径，供一级复核；
   - 运行统计：请求数、各端点成功率、429/403 次数、耗时。
5. `rpc_log.jsonl`、`run.log`（远端标准输出全文）。

## VALIDATION（交付前必须自己跑并把输出贴进报告末尾）
- `python3 -m pytest -q test_b1_attrib.py`（或 `python3 test_b1_attrib.py`）全部通过。
- 自检：对 `tiebreak_8_rows.json` 的 8 笔，第 6 步必须 8/8 得到 `position is healthy`（与已知结论一致）；不一致则先修脚本再跑全量。
- `b1_rows.jsonl` 行数 = 处理对象笔数；每个 `trigger_class` 计数之和 = 行数；表 1 净额合计 = 输入中净正行 `net_profit_usdc` 合计（误差 <0.01 USDC）。
- 报告末尾写 `TASK_STATUS: DONE` 或 `TASK_STATUS: PARTIAL（原因）`。
