# SPEC C112-B-CODE：Base Morpho 清算合约 + 发送端（只在 anvil fork 上测试）

- 批准：用户经一级于 2026-10-12 批准开发。**只在 fork 上测试；不部署主网，不发主网交易。** 上线另走 live-trading-gate。
- 方案依据：`ops/c2/gen/SPEC-C112-B-EXEC_CN.md` v2（崩盘日 k=1 抢位器）。派发：c2-gen。执行：codex t2-c112。
- 代码目录：`tools/base_liq/`，Foundry 项目用 `contracts/`，链下发送端用 `sender/`。

## B1 清算合约 `MorphoLiquidator.sol`
- Morpho Blue（Base）：`0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb`。
- 构造参数：`owner`（不可变）、`morpho`（不可变）。**不可升级，没有任意 call / delegatecall 入口。**
- `liquidate(MarketParams mp, address borrower, uint256 seizedAssets, Route route, uint256 minProfit)`：
  - 只有 owner 能调用。
  - 调用 `morpho.liquidate(mp, borrower, seizedAssets, 0, abi.encode(route, minProfit, mp))`。
- `onMorphoLiquidate(uint256 repaidAssets, bytes data)`：
  - 要求 `msg.sender == morpho`，且有重入锁标志（只能在本合约发起的 liquidate 过程中进入）。
  - 按 route 把收到的全部 seized 抵押品换成 loanToken。
  - 要求 `loanBal ≥ repaidAssets + minProfit`，否则 revert。
  - 对 morpho approve repaidAssets（Morpho 回调结束后会 transferFrom）。
- Route：1–3 跳，每跳 `{kind, pool, zeroForOne, tickSpacingOrFee}`。kind 有三种：
  - UNIV3_ABI：Uniswap V3、Slipstream，以及工厂 `0xf8f2eb49…061ef` 的 uniV3-ABI 池；直接调 `pool.swap`。
  - AERO_V2：Aerodrome v2 `pool.swap`，先转账后 swap。
  - 第三种保留但不实现。
- swap 回调（`uniswapV3SwapCallback` 及 Slipstream 同签名回调）：只认本次 route 中正在执行的那个池（存在 transient 或 storage 槽里）。按 delta 把 token 付给该池。
- `withdraw(token, to, amount)`：只有 owner 能调用。合约内不留授权余量（每次 approve 精确数额）。
- 事件：`Liquidated(marketId, borrower, seized, repaid, profit)`。

## B2 fork 测试（forge test，fork 模式）
- fork RPC 走环境变量 `BASE_FORK_URL`，代码里不写任何 key。c2-gen 会在本地起一个计数代理（≤3 rps，记账 CU，上限 30k CU）后，把代理地址提供给你；你不需要自己连 Alchemy。
- 用例（fork 在 B0，即预言机更新块；这时 HF<1，可清算）：
  1. idx128：B0=50293053，市场 `0xd4a903dc6d949519060c7707f9604fdc9772c046e05c2e3a8fce0bd7196e4109`（cbXRP / USDC），借款人 `0x9a2485f7d51e658c910d04ebb3e40f2135e5bcf4`，seized 41243783207（cbXRP 原始单位）。路由同赢家：cbXRP→WETH 走池 `0xb90fe999be6869af0afc557dccfbe169ea3403d6`，WETH→USDC 走池 `0x6c561b446416e1a00e8e93e221854d6ea4171372`。预期利润（USDC，未扣 gas）≈ 6.4k，与回测（赢家实得摊分）偏差 <30%。
  2. idx824：B0=51357174，同市场，借款人 `0x4491e562afc290572ca4d99ff66ec08d10afd062`，seized 23828280115。路由：`0xb90fe999…` 加 `0x3fe04a59ebd38cf06080a6f60a98d124eb59392a`。回测下该事件为负，预期会因 minProfit 而 revert。这个用例验证保护机制。
  3. idx94：B0=50191666，市场 `0x5dffffc7d75dc5abfa8dbe6fad9cbdadf6680cbe1428bafe661497520c84a94c`（cbBTC / WETH），借款人 `0x1a1e7a3b925476a3d81fddaa113dceb94257e88a`，seized 6027321。路由走 Uni V3 直连 cbBTC/WETH，具体池由你在 fork 上查工厂得到。
  4. 负面用例：非 owner 调用 liquidate 或 withdraw；外部直接调 onMorphoLiquidate；swap 回调来自非 route 池；minProfit 过高导致 revert。
- 先用纯本地 anvil（无 fork）配合 mock Morpho 和 mock 池做单元测试；fork 用例只跑上面 3 个，每个只 fork 1 个块。

## B3 链下发送端 `sender/`（Python，与 C112-A 观测器同栈）
- 输入：判定器输出的机会记录 JSON：`{market_params, borrower, seized_assets, route, est_profit_usd, signal:{block, fb_index, recv_ns}}`。判定器由三级另行实现，不在本任务内；测试时用固定样例。
- 行为：
  - 构造对合约 `liquidate` 的调用，然后签名。
  - 优先费 = min(est_profit × `PRIORITY_FRACTION`（默认 0.2）/ gas, `PRIORITY_CAP_WEI`)。
  - 同一 (market, borrower) 在 `DEDUP_BLOCKS`（默认 3）个块内只发 1 次。
  - 多端点并发发送：列表来自配置，同一笔已签名交易发往多个端点。
- 安全阀：
  - 停止开关文件 `SEND_STOP` 存在即不发。
  - 每日 gas 上限（USD），按收据累计。
  - 连续 3 次 revert 就熔断，写原因并退出。
  - 钱包余额低于下限也退出。
- **主网锁**：只要配置的 chain_id 不是 31337（anvil），或端点不是 127.0.0.1，就拒绝启动，除非同时满足：
  1. 环境变量 `C112_LIVE_GATE_TOKEN` 等于 `~/base/secrets/live_gate_token` 文件的内容；
  2. `--i-have-live-gate-approval` 参数存在。
  本任务不创建该 token 文件。
- 私钥只从文件读取（路径来自配置，权限必须为 600，否则拒绝），不打印、不写日志。
- 测试：对 anvil fork（B0 状态）用 anvil 测试账户部署合约，喂入 idx128 的样例机会，发送端发出交易后，断言上链成功、利润入账、各安全阀生效。

## 交付顺序
- B1+B2 单元测试 → REPORT-B1（`[DONE]` / `[BLOCKED]`）。
- c2-gen 提供 fork 代理后跑 fork 用例 → REPORT-B2。
- B3 → REPORT-B3。
- 每份报告都要写：测试命令、通过数、gas 用量、与回测的偏差、未决问题。
