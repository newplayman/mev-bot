> **第 2 次执行说明（一级）**：第 1 次执行 42 分钟零产出（没有写出任何文件）。本次硬性要求**分阶段落盘**：
> - **阶段 1（开工 15 分钟内必须写出）**：`L1_LENDING_agy/l1_protocols_stage1.json`——下表候选地址逐个做链上核验（`eth_getCode` 长度、一个只读视图调用的返回、窗口内清算事件计数），核验不过的写明原因。**不要先花时间在网上查地址**；候选地址核验失败时，才去官方文档/官方地址簿仓库查找替代地址，每次查找限 5 分钟。
> - 阶段 2：在 U26D 上 nohup 运行逐笔归因，`l1_rows.jsonl` 边跑边写。
> - 阶段 3：报告。
>
> 候选地址（来自一级记忆，**必须链上核验，不可直接采信**）：
> - Aave v3 Base：Pool `0xA238Dd80C259a72e81d7e4664a9801593F98d1c5`、PoolAddressesProvider `0xe20fCBdBfFC4Dd138cE8b2E6FBb6CB49777ad64D`（用 `getPool()`/`getPriceOracle()` 交叉核对，Oracle 以 provider 返回为准）
> - Moonwell Base：Comptroller `0xfBb21d0380beE3312B33c4353c8936a0F13EF26C`（`getAllMarkets()` 取全部 mToken，`oracle()` 取喂价合约）
> - Compound v3 Base：cUSDCv3 `0xb125E6687d4313864e53df431d5425969c15Eb2F`、cWETHv3 `0x46e6b214b524310239732D51387075E0e70970bf`、cUSDbCv3 `0x9c4ec768c28520B50860ea7a15bd7213a9fF58bf`（`baseToken()` 核对；还有其它 Comet 市场可从官方 comet 仓库 deployments/base 补）
> - Seamless：Pool `0x8F44Fd754285aa6A2b8B9B97739B79746e0475a7`（Aave v3 分叉，同 LiquidationCall）
> - Fluid、Euler v2：无候选，限时 10 分钟查官方文档；查不到就在表里标 UNKNOWN，不阻塞其它协议。
>
> 时间预算：Moonwell 与 Aave v3 优先，其次 Compound v3、Seamless，最后 Fluid / Euler。

# SPEC L1_LENDING：Base 借贷协议清算归因（只读研究）

你是执行器。**直接执行到交付，不要只输出计划、不要等待审阅、不要询问是否继续。** 报告用简体中文；代码标识符英文。

## 长时间命令（硬性要求，前两轮因此丢过进度）
- **禁止使用你自己的"后台任务"功能**；任何单条命令不得超过 5 分钟。
- U26D 上的计算一律：`ssh u26d 'cd <远端目录> && nohup python3 -u <脚本> <参数> > run.log 2>&1 < /dev/null &'` 启动，然后用短的前台 `ssh u26d 'tail -5 <远端目录>/run.log; pgrep -af "[p]ython3 -u <脚本名>"'` 每约 60–120 秒查一次，直到结束，再 `scp` 结果回来。脚本必须支持断点续跑（已处理的行跳过）。

## GOAL
判定 Base 上除 Morpho 以外的借贷协议里，是否存在**不靠速度**的清算机会：清算不走 SVR/OEV 私有通道、在块前就能判定、且可清算状态持续 ≥2 个块。只做历史数据的只读测量与公开文档查证；不涉及任何发送、签名、部署或执行方案代码。

## CONTEXT（自包含）
- 已知结论（勿重测）：Base 的 Morpho Blue 清算 96% 净额走 Chainlink SVR——清算 tx 发往 Atlas 合约 `0x583dcfef0d240dc80753f0f0b26513fee27d9b77`（`metacall`），回执第 0 条日志由 `typeAndVersion() == "DualAggregator 1.0.0"` 的聚合器发出（topic0 `0x8d530b9d…`），价格更新与清算同一笔 tx。可抓的"持续 ≥2 块"机会为 0。
- 方法模板：本工作树 `reports/base_t1b_20261019/B1_ATTRIB_agy/b1_attrib.py`（四分类与二分查找可参考复用；Morpho 专用的判定函数要换成各协议自己的健康度视图）。必须继承三条方法修正：①判定"块前状态"时显式用块号 `L−1`（清算块 L 的前一块）；②用该笔清算的真实参数，保留原始回滚字节/原始返回值；③先自检：对 3 笔已知清算，`L` 块状态（事后）与 `L−1` 状态的判定结果都要列出来人工可核。
- 时间窗：UTC `2026-09-20 00:00` 至 `2026-10-19 00:00`。爆发日 = `2026-10-08`、`2026-10-15`；其余为平静日。**所有金额都按平静日 / 爆发日分列；禁止用 30 天总额外推日收入。**
- 候选协议：Moonwell（Compound v2 式）、Aave v3、Compound v3（Comet，多个市场）、Seamless（Aave v3 分叉）、Fluid、Euler v2。**合约地址必须取自各协议官方文档或官方地址簿仓库，并链上核验**（`eth_getCode` 非空 + 窗口内确有清算事件）；每个地址写明来源链接。在 Base 上无部署或 30 天清算为 0 的协议，列出即可。
- 清算事件（topic0 用 keccak256 现算，并用一条真实链上日志核对后再用；U26D 上若无 keccak 库，先查 `~/venvs/p4b` 已装的 `eth_hash`/`eth_utils`/`Crypto.Hash.keccak`，**不要 pip 安装**）：
  - Aave v3 / Seamless：`LiquidationCall(address indexed collateralAsset, address indexed debtAsset, address indexed user, uint256 debtToCover, uint256 liquidatedCollateralAmount, address liquidator, bool receiveAToken)`（Pool 合约发出）
  - Moonwell：`LiquidateBorrow(address liquidator, address borrower, uint256 repayAmount, address cTokenCollateral, uint256 seizeTokens)`（被借 mToken 发出）
  - Compound v3：`AbsorbDebt(address indexed absorber, address indexed borrower, uint256 basePaidOut, uint256 usdValue)`、`AbsorbCollateral(...)`、`BuyCollateral(...)`（Comet 发出；注意 Comet 的"清算利润"在 buyCollateral 环节，归因以 absorb 为触发、buyCollateral 为获利，两者都要统计）
  - Euler v2：`Liquidate(address indexed liquidator, address indexed violator, address collateral, uint256 repayAssets, uint256 yieldBalance)`（vault 发出）
  - Fluid：以官方文档/合约为准；做不了就标 UNKNOWN 并写明原因
- 块前健康度视图（在 `L−1` 状态只读调用）：Aave/Seamless `getUserAccountData(user).healthFactor < 1e18`；Moonwell `Comptroller.getAccountLiquidity(account)` 的 shortfall > 0；Compound v3 `Comet.isLiquidatable(account)`；Euler v2 用 vault 的 `accountLiquidity`/`checkLiquidation`（以官方接口为准）；Fluid 做不了标 UNKNOWN。
- 预言机依赖集：Aave/Seamless 用 `AaveOracle.getSourceOfAsset(asset)` → feed（代理）→ `aggregator()`；Moonwell 从 Comptroller 的 `oracle()` 取喂价合约再找各 mToken 的 feed；Compound v3 用 `getAssetInfo(i).priceFeed` 与 `baseTokenPriceFeed()`；Euler v2 用 vault 的 oracle router。对每个 feed/aggregator 读 `typeAndVersion()`、`description()`，**以此给出"是否接 SVR（DualAggregator）"的链上证据**——特别是 Aave v3 Base，不得假定。

## 每笔清算要测的（照 B1 四分类）
1. 回执：`transactionIndex`(=liq_idx)、`from`、`to`、全部日志、清算事件字段。
2. `SELF_UPDATE`：清算 tx 自己的回执里，在清算事件之前有依赖集地址发出的日志，或 topic0 属于价格更新类（AnswerUpdated `0x0559884fd3a460db3073b7fc896cc77986f16e378210ded43186175bf646fc5f`、DualAggregator `0x8d530b9d…`（取完整值）、NewTransmission、Pyth/RedStone 等的更新事件）；或 `to == 0x583dcfef…`（Atlas）。
3. `PRE_BLOCK`：`L−1` 状态下健康度视图已判可清算 → 在 `[L−1800, L−1]` 二分找首个可清算块 F，`window_blocks = L − F`；同时记"赢家滞后块数 = L − F − 1"。
4. `SAME_BLOCK_PUSH`：`L−1` 健康，且 `eth_getLogs({blockHash: L, address: 依赖集})` 有 `transactionIndex < liq_idx` 的价格日志 → 记 `gap`、推价 tx 的 `to`/选择器、推价者是否等于清算者。
5. `IN_BLOCK_UNEXPLAINED`：`L−1` 健康、价格在 L 变了、2/4 都未命中。`UNKNOWN`：做不了的（写原因）。
6. 金额：`gross_bonus_usd = 扣押抵押品价值 − 偿还债务价值`（均按该协议自己的预言机在块 L 的价格）；`gas_usd`（含 Base L1 数据费，回执 `l1Fee` 字段若有）；`net_est_usd = gross_bonus_usd − gas_usd`。退出滑点不在这里扣，见交付 c。
- 样本量：某协议 30 天清算 ≤400 笔全做；>400 笔则爆发日按价值前 100 + 其余分层随机共 400 笔（固定种子 7），计数与总额仍用全量日志。

## RPC 与连接纪律（写进代码）
- 只用 Base 公共免费端点轮询池（如 `https://mainnet.base.org`、`https://base.drpc.org`、`https://base-mainnet.public.blastapi.io`、`https://base-rpc.publicnode.com`、`https://1rpc.io/base`、`https://base.llamarpc.com`）；每端点 ≤3 请求/秒、≤2 并发；429/5xx 指数退避 30 s→10 min；403 / Cloudflare 挑战 / 额度类报错 → 该端点本次永久剔除；`eth_getLogs` 按地址过滤、分块（起始 2,000 块，遇范围错误自动减半）并断点续跑；总预算 ≤60,000 次；显式 `User-Agent: mev-research-l1/1.0`；每次请求记一行 `rpc_log.jsonl`（时间、端点主机名、method、状态、耗时）。
- **不得**使用任何带 key 的端点：不读 `~/.config/ats/secrets.env`、不用 ATS_ALCHEMY_*、不用 dRPC key、不用需要 API key 的浏览器 API。公开网页（官方文档、GitHub 地址簿）只读访问可以，不登录、不注册。

## TARGET / CWD
- 代码与交付：本工作树 `reports/base_t1b_20261019/L1_LENDING_agy/`。
- 计算在 U26D：远端目录 `/home/u00/mev-research/base/t1b_next_l1_20261019/`（自建，只新建）。先 `ssh u26d 'df -h ~'`，产物 <1 GB。Python 3.14 标准库 + 已装库。

## CONSTRAINTS
- **只新建；禁止 `rm`、`rm -rf`、`git clean`、`git reset` 及任何删除操作（本地与远端）。**
- 不连 `18.188.1.151`（实盘机）、不连 Ohio 节点、不开 8548/9642、不连任何官方 feed；不读任何密钥；不签名、不发送、不部署；不重启任何 Base 进程。
- 不要 `git commit` / `git push`；不要修改 `reports/base_t1b_20261019/L1_LENDING_agy/` 以外的文件。
- 每条结论附数据文件与脚本名；数字只来自本次 RPC 实测或官方文档。

## DELIVERABLES（`reports/base_t1b_20261019/L1_LENDING_agy/`）
1. `l1_lending.py`、`test_l1_lending.py`（离线单测：事件解码、四分类、二分查找、金额计算、限速器）。
2. `l1_protocols.json` + 报告表 a：协议 / 合约地址（附官方来源链接）/ 预言机类型（Chainlink 标准 / SVR-DualAggregator / Pyth / 其他，附 typeAndVersion 原始返回）/ 30 天清算笔数（平静日 / 爆发日）/ 不同清算人数 / 头号清算人份额（按笔数与按 gross）。
3. `l1_rows.jsonl`：逐笔四分类结果（字段同 B1 风格 + 协议名）。
4. `REPORT_L1_LENDING_CN.md`，至少包含：
   - 表 a（上）；
   - 表 b：对 30 天清算 ≥20 笔的每个协议：各类笔数与 `net_est_usd`（平静日 / 爆发日分列）、SELF_UPDATE 占比、PRE_BLOCK 的 `window_blocks` 分布（=1、2–5、6–30、31–300、>300）与赢家滞后块数分布；
   - 表 c：可退出性——对满足判定前两条的协议的主要抵押品，用链上报价合约（如 Uniswap V3 QuoterV2、Aerodrome Router `getAmountsOut`）给 1k / 10k USDC 单笔滑点与所用池；未测标 UNKNOWN；
   - 判定：任一协议满足【非 SELF_UPDATE 且 `window_blocks ≥ 2` 的 `net_est_usd` ≥ 150 USDC/天（平静日口径：平静日合计 ÷ 27 个平静日）且 ≥30% 该协议平静日净额，清算人 ≥3、头号 <60%】→ 标 `CANDIDATE`；全部不满足 → 写"关闭 Base 借贷清算全类"；
   - Aave v3 Base 是否接 SVR：给链上证据；
   - 抽查清单：每个 `trigger_class` 随机 3 笔（tx_hash + 原始响应文件路径）；
   - 运行统计：请求数、各端点成功率、429/403 次数、耗时。
5. `rpc_log.jsonl`、`run.log`。

## VALIDATION（交付前自己跑并贴输出）
- `python3 -m pytest -q test_l1_lending.py` 全部通过。
- 自检 3 笔（见 CONTEXT ③）的 `L` 与 `L−1` 判定结果贴进报告。
- 每个协议：`l1_rows` 各类计数之和 = 该协议样本数；全量日志计数与样本计数分别写明。
- 报告末尾写 `TASK_STATUS: DONE` 或 `TASK_STATUS: PARTIAL（原因）`。
