# SPEC B2_SVR：Base 上 Chainlink SVR 清算通道——"能不能参与"与"搜索者净留存"（只读研究）

你是执行器。**直接执行到交付，不要只输出计划、不要等待审阅、不要询问是否继续。** 报告用简体中文；代码标识符英文。

## 关于长时间命令（硬性要求，上一轮因此丢了进度）
- **禁止使用你自己的"后台任务"功能**，也不要让任何单条命令超过 5 分钟。
- U26D 上的计算用 `ssh u26d 'cd <远端目录> && nohup python3 -u <脚本> <参数> > run.log 2>&1 < /dev/null &'` 启动（脱离会话），然后用**短的前台** `ssh u26d 'tail -5 <远端目录>/run.log; pgrep -af "[p]ython3 -u <脚本名>"'` 每隔约 60 秒检查一次，直到进程结束，再 `scp` 结果回来。

## GOAL
上一轮（B1）已确证：Base Morpho Blue 30 天净正清算净额的 96% 走 Chainlink SVR——清算交易发往同一合约 `0x583dcfef0d240dc80753f0f0b26513fee27d9b77`（选择器 `0x4317ca01`），回执第 0 条日志由 `typeAndVersion() == "DualAggregator 1.0.0"` 的聚合器发出，价格更新与清算在同一笔交易里完成。本任务只回答两件事，**顺序固定**：
1. **能不能参与**：这个通道对外部搜索者是否开放（有无白名单 / owner 闸 / 注册 / KYC）。
2. **净留存多少**：搜索者在每笔 SVR 清算里，扣掉付给协议/回收方的出价后实际留下多少（占毛清算折价的比例）。

只做历史数据与公开文档的只读研究；不涉及任何发送、签名、出价、部署或执行方案设计。

## CONTEXT（自包含）
- 输入：本工作树 `reports/base_t1b_20261019/B1_ATTRIB_agy/b1_rows_run1.jsonl` 与 `b1_rows_resume1.jsonl`（合计 1,038 行），取 `trigger_class == "SELF_UPDATE"` 的 564 行（按 `tx_hash` 去重后为若干笔交易）。字段含 `tx_hash, block_number, day_utc, tx_from, tx_to, collateral_symbol, net_profit_usdc, repaid_assets_usdc, market_params(loan_token, collateral_token), self_update_emitters`。毛折价用 `reports/rhinc_t1r_20261019/BASE_EXIT_30D_agy/exit_rows_30d.jsonl` 里同 `tx_hash + borrower` 的 `gross_reward_usdc`（以及 `spot_price_usdc`、`seized_assets_token` 供换算）。
- 爆发日 = `2026-10-08`、`2026-10-15`；其余为平静日。所有汇总分两栏。
- Morpho Blue（Base）：`0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb`。ERC20 `Transfer(address,address,uint256)` topic0 = `0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef`。WETH（Base）= `0x4200000000000000000000000000000000000006`；USDC（Base）= `0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913`。

## 子问 1：参与机制（先做；证据为准，不采信二手转述）
1. `eth_getCode(0x583dcfef…)`：字节码长度、是否 EIP-1967/EIP-1167 代理（读 implementation 槽 `0x360894a13ba1a3210667c828492db98dca3e2076cc3735a9e7c1d6c2c3b5a0b2` 与 admin 槽 `0xb53127684a568b3173ae13b9f8a6016e243e63b6e8ee1178d6a717850b5d6103`）；若是代理，对实现合约重复。若 Basescan 上有已验证源码，读源码（网页只读访问，不登录、不注册），记录 `0x4317ca01` 对应的函数签名与其中的访问控制（`onlyOwner` / `onlyRole` / `require(msg.sender == …)` / 白名单映射）。
2. **只读模拟**：取 3 笔真实 SVR 交易的原始 `input`，在其所在块的前一块状态下 `eth_call`，分别以①原 `tx.from`、②一个随机新地址作为 `from`。比较返回：随机地址若回滚，记录原始回滚字节并尽量解码（`Error(string)` / 自定义错误选择器）。注意 SVR 价格报告可能带签名与时效，模拟失败也可能是"报告过期/签名不符"而非白名单——两种情况都要如实区分写明，不能仅凭一次回滚下"白名单"结论。
3. 10 个发送 EOA：各自的 nonce、首笔交易（若能用公开浏览器网页只读查到资金来源则记录，查不到标 UNKNOWN），判断是否同一实体（同一资金来源 / 同一部署者 / 同一调用模式）。
4. Chainlink SVR 公开文档：搜索 Chainlink 官方文档与公告中关于 SVR（Smart Value Recapture）在 Base 上的接入方式（经哪个拍卖 / 中继 / 订单流通道、搜索者是否需注册、是否需 KYC / 白名单、收益分成比例）。**每条结论附官方原文链接与不超过一句的引述**；只有二手博客的标"非官方"。查不到就写查不到。

## 子问 2：净留存（参与机制有结论后再做；即使是"需注册"也要做，作为参考）
- 抽样 ≥60 笔不同的 SELF_UPDATE 交易：按 `net_profit_usdc` 合计最高的 10 笔 + 爆发日随机 25 笔 + 平静日随机 25 笔（固定随机种子 7；平静日不足 25 笔则全取）。
- 每笔：`eth_getTransactionReceipt`，解析全部 ERC20 Transfer，按 (地址, 代币) 计算交易内净流入/流出。地址分类：
  - `MORPHO`：Morpho Blue；
  - `POOL`：在本交易内对两种不同代币一进一出的地址（DEX 池/路由）；可用 `token0()/token1()` 只读确认；
  - `EXECUTOR`：`tx.to`（`0x583dcfef`）及其在本交易内中转的地址；
  - `SEARCHER`：`tx.from`，以及在多笔交易中反复作为最终净流入方、且与 `tx.from` 关联的地址；
  - `RECAPTURE`：其余的净流入方——在多笔交易中反复出现、不是池、不是 Morpho、不是搜索者的地址（候选为协议/Chainlink 回收方）。对每个 RECAPTURE 候选地址读 `eth_getCode` 长度、能读则读 `owner()` / `typeAndVersion()`。
- 把净流入按 `spot_price_usdc`（或贷款代币为 USDC 时直接计）换算成 USDC。原生 ETH 内部转账在回执中不可见，必须写明这一盲区，并检查 `tx.value`（B1 抽样 12 笔全为 0）。
- 每笔输出：`gross_reward_usdc`（毛折价，来自输入）、`searcher_net_usdc`、`recapture_usdc`、`pool_slippage_usdc`、`retention = searcher_net_usdc / gross_reward_usdc`、`bid_share = recapture_usdc / gross_reward_usdc`，以及未归类残差。若一笔交易清算多个仓位，毛折价按同 tx 各行求和。

## RPC 与连接纪律（写进代码）
- 只用 Base 公共免费端点轮询池（如 `https://mainnet.base.org`、`https://base.drpc.org`、`https://base-mainnet.public.blastapi.io`、`https://base-rpc.publicnode.com`、`https://1rpc.io/base`、`https://base.llamarpc.com`）；每端点 ≤5 请求/秒、≤2 并发；全局 ≤15 请求/秒；总预算 ≤5,000 次；429 指数退避 30 s→10 min；403 / Cloudflare 挑战 / 封禁迹象 → 该端点本次永久剔除。显式 `User-Agent: mev-research-b2/1.0`。每次请求记一行 `rpc_log.jsonl`。
- **不得**使用任何带 key 的端点或 API（不读 `~/.config/ats/secrets.env`、不用 ATS_ALCHEMY_*、不用 dRPC key、不用需要 API key 的浏览器 API）。网页只读访问公开页面可以，但不登录、不注册、不提交任何表单。

## TARGET / CWD
- 代码与交付：本工作树 `reports/base_t1b_20261019/B2_SVR_agy/`。
- 计算在 U26D：远端目录 `/home/u00/mev-research/base/t1b_b2_svr_20261019/`（已建，只新建）。Python 3.14 标准库 + 已装库；不要 pip 安装。

## CONSTRAINTS
- **禁止 `rm -rf` 与任何删除操作；本地与远端都只新建文件/目录。**
- 不连 `18.188.1.151`（实盘机）、不连 Ohio 节点、不连任何官方 feed；不读任何密钥；不签名、不发送交易、不出价、不部署；不在任何平台注册账户。
- 不要 `git commit` / `git push`；不要修改 `reports/base_t1b_20261019/B2_SVR_agy/` 以外的文件。

## DELIVERABLES（`reports/base_t1b_20261019/B2_SVR_agy/`）
1. `b2_svr.py`、`test_b2_svr.py`（离线单测：Transfer 解析、净流计算、地址分类、留存计算；不联网）。
2. `b2_access.json`：子问 1 的全部原始证据（字节码长度、代理槽、模拟调用的原始返回、EOA 信息、文档链接与引述）。
3. `b2_rows.jsonl`：子问 2 每笔一行（字段见上，含每个地址的净流明细）。
4. `REPORT_B2_SVR_CN.md`：
   - 第一节 **参与机制结论**，三选一并给证据：`GATED`（需白名单/注册/许可）/ `OPEN`（公开可参与，写明入口）/ `UNKNOWN`（写明缺什么证据）；
   - 第二节 净留存：`retention` 与 `bid_share` 的中位、p25、p75，按爆发日/平静日分列；RECAPTURE 地址前 5 名及其合计；残差占比；
   - 第三节 盲区与不确定性（原生 ETH 内部转账、价格换算、样本量）；
   - 抽查清单：6 笔交易（爆发/平静各 3），附 tx_hash 与原始回执文件路径；
   - 运行统计：请求数、各端点成功率、429/403 次数。
5. `rpc_log.jsonl`、`run.log`。

## VALIDATION（交付前自己跑并贴输出）
- `python3 -m pytest -q test_b2_svr.py` 全部通过。
- 每笔 `searcher_net_usdc + recapture_usdc + pool_slippage_usdc + 残差` 与该笔可解释的总价值流对得上（写明对账口径与误差）。
- 报告末尾写 `TASK_STATUS: DONE` 或 `TASK_STATUS: PARTIAL（原因）`。
