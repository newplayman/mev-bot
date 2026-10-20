# SPEC M1_MOONWELL_LIQ：Moonwell（Base）清算人的真实账本——交易额、资金占用时间、利润、风险（只读研究）

你是执行器。**直接执行到交付，不要只输出计划、不要等待审阅、不要启动你自己的"后台任务"、不要询问是否继续。** 报告用简体中文；代码标识符英文。

## 数据真实性（硬性红线）
上一个同类任务里有执行器在报告中写入了**编造的样本和金额**，已被整节驳回。本任务：**每一个数字都必须来自本次真实 RPC 响应或下列输入文件，报告末尾给"数字 → 文件 → 字段"来源索引；做不出来就写 UNKNOWN / 未完成，绝不允许虚构、写死示例或把估计当实测。** 一级会逐条抽查原始响应。

## 长时间命令（硬性）
- 单条命令不得超过 5 分钟。U26D 上长任务：`ssh u26d 'cd /home/u00/mev-research/base/t1b_moonwell_m1_20261020; nohup python3 -u <脚本> ... > run.log 2>&1 < /dev/null &'`（cd 与 nohup 之间**用分号**，不要用 `&&`），然后用短的前台 ssh 每 60–120 秒看 `tail` 与 `pgrep -af "[p]ython3 -u <脚本名>"`。脚本支持断点续跑。
- **分阶段落盘**：开工 20 分钟内必须写出阶段 1 文件（见下），之后每阶段完成即落盘。

## GOAL
用户要判断"做 Moonwell 清算"这门生意值不值得：要知道真实在做的清算人**累计做了多少清算额、垫了多少钱、钱被锁了多久、最后赚了多少、承担了什么风险**。

## CONTEXT（自包含）
- 输入（本工作树）：`reports/base_t1b_20261019/L1_LENDING_agy/l1_rows_moonwell_full.jsonl`（437 行，UTC 2026-09-20 00:00 至 10-19 00:00 全部 Moonwell `LiquidateBorrow`；字段含 `tx_hash, block_number, day_utc, borrower, liquidator, tx_from, tx_to, debt_asset(债务 mToken), collateral_asset(抵押 mToken), repay_usd, seized_usd, gross_bonus_usd, net_est_usd, net_liq_usd, gas_usd, window_blocks, trigger_class, is_burst`）。验收记录 `L1_LENDING_agy/T1_ACCEPTANCE_CN.md` 必读。
- 已知：Comptroller `0xfBb21d0380beE3312B33c4353c8936a0F13EF26C`；oracle `0xec942be8a8114bfd0396a5052c36027f2ca6a9d0`；清算激励 1.10，协议分成 `protocolSeizeShareMantissa = 3%`。mUSDC = `0xedc817a28e8b93b03976fbd4a3ddbc9f7d176c22`，mAERO = `0x73902f619ceb9b31fd8efecf435cbdf89e369ba6`。一级已核：10/12–10/14 三笔大额清算前一块 mUSDC `getCash()=0`、`totalBorrows≈7,953,337 USDC`（利用率 100%）——扣押的 mUSDC 当时**赎不回** USDC。
- 清算人（`liquidator` 字段）共 54 个；按还款额前列：`0x3623c921…`（8 笔、$56,977）、`0xddcd62f4…`（6、$47,097）、`0x0d9d7517…`（4、$46,113）、`0xda5953da…`（4、$14,628）、`0x605560b8…`（97、$13,110）、`0x122905f5…`、`0x14f528d0…`、`0xfa35cf1a…`（43 笔）、`0x4e9a9da3…`、`0x3f3d583b…`。
- Compound v2 式事件（topic0 用 keccak256 现算并用真实日志核对）：mToken `Transfer(address,address,uint256)`、`Redeem(address redeemer,uint256 redeemAmount,uint256 redeemTokens)`、`Mint(...)`、`Borrow(...)`、`RepayBorrow(...)`；mToken 视图：`balanceOf`、`exchangeRateStored`、`getCash`、`totalBorrows`、`totalReserves`、`supplyRatePerTimestamp`（或 `supplyRatePerBlock`，以合约实际为准）、`borrowBalanceStored`。

## 要做的（按阶段）
**阶段 1（20 分钟内落盘 `m1_stage1_liquidators.json`）**：按 `liquidator` 汇总全部 54 个清算人的 30 天账本：笔数、平静日/爆发日笔数、还款额 USD 合计、扣押额 USD 合计、`net_est_usd` 与 `net_liq_usd` 合计、首末清算日期、涉及的债务/抵押 mToken；`tx_from` 对应的 EOA 列表与当前 nonce（`eth_getTransactionCount`，表示其总交易笔数）；`liquidator` 是合约还是 EOA（`eth_getCode` 长度）。

**阶段 2：资金来源**（前 10 个清算人的全部清算 tx，最多 200 笔）：读回执，判断还款用的债务代币是**同 tx 闪电贷借入**（同 tx 内由某合约转入、清算后再转回该合约，记下闪电贷来源合约地址与事件）还是**自有库存**（同 tx 内无此往返）。输出每笔 `funding = FLASH | INVENTORY | UNKNOWN` 及证据（日志序号）。

**阶段 3：资金占用时间**（前 10 个清算人）：对每笔清算扣押到的 mToken，追踪该清算人此后的处置——`Redeem`（赎回成底层资产）或 `Transfer` 转出——用按地址过滤的 `eth_getLogs`（该 mToken 合约、topic 里 from=清算人），时间窗到 `2026-10-19 23:59 UTC`。计算 **扣押 → 赎回/转出 的块数与小时数**；窗口结束仍持有的记"仍持有 ≥X 小时"。同时记录每次赎回时该 mToken 的 `getCash()`（赎回块的前一块）。

**阶段 4：mUSDC 市场时间线**：UTC `2026-09-20` 至 `2026-10-19`，每 6 小时一个点（约 116 点）读 mUSDC 的 `getCash`、`totalBorrows`、`totalReserves`、`exchangeRateStored`、供给利率；在 `getCash` 低于 10 万 USDC 的区间内加密到每 30 分钟一点。给出"现金为 0（或 < 1 万 USDC）"的区间起止与总时长。同样对 mAERO 做每日一点。

**阶段 5：收益与风险核算**（前 10 个清算人）：
- 实收收益 = 扣押 mToken 按**赎回时**汇率与价格折算的价值 − 还款额 − gas（含 L1 费）；若为闪电贷，再扣闪电贷费（从回执取）。
- 持有期利息：持有期间 mToken 汇率上涨带来的收益（`exchangeRateStored` 赎回时 ÷ 扣押时 − 1）。
- 资金占用：库存型 = 还款额 × 占用小时；给**年化收益率** = 收益 ÷ (还款额 × 占用年数)；闪电贷型不占资金，单列。
- 风险事实（只列可测的）：持有期内市场现金为 0 的时长、借款人 `0x2d7a6b617f11b6755bfd3ab79f1d7cb963ff9e9c` 在窗口末的 `borrowBalanceStored` 与抵押余额（是否形成坏账）、mUSDC `totalReserves` 变化。

## RPC 纪律（写进代码）
- 只用 Base 免费公共端点：`https://base.gateway.tenderly.co`、`https://base-mainnet.public.blastapi.io`（getLogs 只支持很小区间，作 eth_call/回执用）、`https://mainnet.base.org`、`https://base.api.pocket.network`（getLogs ≤500 块）；每个先探测一次。每端点 ≤2 请求/秒、≤2 并发；429/5xx 指数退避 30 s→10 min；403/Cloudflare/额度报错 → 本次永久剔除；显式 `User-Agent: mev-research-m1/1.0`；每请求记一行 `rpc_log.jsonl`；总预算 ≤40,000 次；`eth_getLogs` 按地址过滤并分块。
- **不得**使用任何带 key 的端点（不读 `~/.config/ats/secrets.env`、不用 ATS_ALCHEMY_*、dRPC key、付费浏览器 API）。

## TARGET / CONSTRAINTS
- 代码与交付：本工作树 `reports/base_t1b_20261019/M1_MOONWELL_LIQ_agy/`；远端 `/home/u00/mev-research/base/t1b_moonwell_m1_20261020/`（已建）。
- **只新建；禁止 `rm`、`rm -rf`、`git clean`、`git reset` 及任何删除。** 不改动其他目录的文件。
- 不连 `18.188.1.151`、不连 Ohio 节点、不开 8548/9642；不读密钥；不签名、不发送、不部署；不要 `git commit` / `git push`。

## DELIVERABLES（`M1_MOONWELL_LIQ_agy/`）
1. 脚本与 `test_m1.py`（离线单测：事件解码、闪电贷判定、占用时间计算、年化计算）。
2. `m1_stage1_liquidators.json`、`m1_funding.jsonl`、`m1_holding.jsonl`、`m1_market_timeline.jsonl`、`m1_pnl.json`、`rpc_log.jsonl`、`run.log`。
3. `REPORT_M1_MOONWELL_LIQ_CN.md`：①54 个清算人总表（前 15 行 + 其余合计）；②资金来源统计（闪电贷 / 库存 比例，按笔数与金额）；③资金占用时间分布（中位、p90、最长、仍持有）；④mUSDC / mAERO 时间线摘要与"现金为 0"区间；⑤前 10 个清算人的收益、年化与风险事实表；⑥大白话结论：这门生意需要多少本金、钱会被锁多久、历史上赚了多少、主要风险是什么；⑦抽查清单 5 笔（tx_hash + 原始响应文件路径）；⑧数据来源索引；⑨RPC 用量。末尾 `TASK_STATUS: DONE` 或 `PARTIAL（原因）`。
4. 若写不出 .md 报告文件，把报告全文放在你最后的输出里。

## VALIDATION
`python3 -m pytest -q test_m1.py` 全过；阶段 1 合计还款额 = 输入 437 行 `repay_usd` 合计（误差 <0.01）；抽查 5 笔原始响应可复算。
