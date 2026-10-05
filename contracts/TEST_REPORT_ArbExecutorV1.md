# ArbExecutorV1 合约级测试报告（A1 编译产物钉住 + B1 部分：Foundry fuzz / 不变量）

> **更新（F6 修复）**：FINDING-1 已由主脑批准修复（见第 4 节与 `ArbExecutorV1_NOTES.md` §(i)）。下文第 1 节的数值为**修复后**产物；修复前一版（commit b74da19）为 creation 13,363 B / runtime 13,277 B，差异原因见 `BUILD_INFO.json`。

分支 `r20/executor-tests`（基于 `origin/r20/s8-deploy@aecf0aa`）。本报告对应 `contracts/foundry/` 下的测试套件。
**未部署、未使用任何私钥、未向任何链发送交易**；`forge test` 全程只在本地 EVM 内执行；联网仅用于下载 solc 与 forge-std。
`tools/shadow/` 未改动；`contracts/ArbExecutorV1.sol` 仅在 F6 修复提交中改动（+8 行）。

## 1. A1：编译产物（contracts/build/）

| 项 | 值 |
|---|---|
| 编译器 | solc `0.8.26+commit.8a97fa7a`（macOS amd64 官方二进制，在 arm64 上经 Rosetta 运行） |
| solc 二进制 sha256 | `0ff016aef2396b12d1fc65429d8ea6cf53c2ee4b041bb8925644615ee1c30ab9`，与 `binaries.soliditylang.org/macosx-amd64/list.json` 官方值一致（Linux 官方值 `d5f23436…49ef` 也已写入脚本白名单） |
| 参数 | `--via-ir --optimize --optimize-runs 200`（NOTES 记载的 `solc --via-ir --optimize`，runs 取 solc 默认 200，与 `build/MinimalFlashArb.json` 记载一致）；EVM 版本为 0.8.26 默认（cancun） |
| 源文件 sha256 | `contracts/ArbExecutorV1.sol` = `29dc2da5b346a10e5ad1c28af9a15613596e8959121d9b0a0beb50edcafd97d8`；`ExecSimArbV4.sol` = `0dbd5295164e1fc475fd92d6e9745d8f3cce1632b019407d45df0630347430bb` |
| creation | **13649 B**，sha256（字节）`4e4ac688740f62687698cb2124c8d5afb9623195848fd8aba9402ebdae00c224` |
| runtime | **13563 B**，sha256（字节）`65414a67ec35dc3935d475626b13ec7790f79577d85e2b9be6912b88e28aabdc` |

产出文件：`ArbExecutorV1.creation.hex` / `.runtime.hex`（带 `0x` 前缀 + 换行）/ `.abi.json` / `BUILD_INFO.json` / 可复现脚本 `build_executor.py`（校验 solc sha256 后编译，写入全部产物）。

**与 NOTES 的差异解释**：修复前一版 runtime 13,277 B 与 NOTES（F1 追加修复后）完全一致；NOTES 里的 creation 12,408 B 是更早一轮（runtime 12,322 B）的数字，构造器开销恒为 86 B。F6 修复后 runtime/creation 各 +286 B（13,563 / 13,649 B）。Ohio 历史产物无法访问，未逐字节比对。

产出文件：`ArbExecutorV1.creation.hex` / `.runtime.hex`（带 `0x` 前缀 + 换行）/ `.abi.json` / `BUILD_INFO.json` / 可复现脚本 `build_executor.py`（校验 solc sha256 后编译，写入全部产物）。

**与 NOTES 的差异解释**：runtime 13,277 B 与 NOTES（F1 追加修复后）**完全一致**。NOTES 里的 creation 12,408 B 是更早一轮（ArbSys 修复后、F1/F2/F5 之前，当时 runtime 12,322 B）测得的 creation 长度；构造器开销恒为 86 B（12,408 − 12,322 = 86 = 13,363 − 13,277），所以当前 creation = 13,277 + 86 = 13,363 B，是 NOTES 该数字未随后续修复更新所致，不是产物不一致。Ohio 上的历史 `.bin-runtime.hex` 无法访问，未做逐字节比对；本地用同一源码/同一参数得到的 runtime 长度与 NOTES 完全吻合。

## 2. 测试框架与运行方式

- Foundry `forge 1.7.1`，`contracts/foundry/`（forge-std v1.9.7 仅 src 已 vendoring，commit `77041d2c…`）。
- **被测对象就是钉住的产物**：测试 fixture 用 `contracts/build/ArbExecutorV1.creation.hex` 的字节码 `create` 部署（不是现场编译源码）；`Artifact.t.sol` 另外校验 部署后的 runtime == `runtime.hex`、BUILD_INFO 的 sha256/长度与文件一致、`type(ArbExecutorV1).creationCode`（forge 现编，via-ir/runs=200）去掉 metadata 尾巴后与钉住的 creation 一致。
- 外部依赖用 mock：Morpho（`flashLoan`/回调/`transferFrom` 回收）、PoolManager（带 flash accounting，delta 不净零则 `CurrencyNotSettled`）、可调“恶意度”的 V3 池、带 K 校验的 V2 pair、WETH、ArbSys（用 `vm.etch` 注入到 `0x…64`，块号可控）；Morpho/PM/WETH/ArbSys 用 `vm.etch` 放到合约硬编码地址上。
- 运行命令（在 worktree 内）：

```
cd contracts/foundry
SOLC_BIN=/path/to/solc-0.8.26 ./run_tests.sh          # 校验 solc sha256 后设 FOUNDRY_SOLC 并执行 forge test
python3 -m pytest tools/test_arb_executor_build.py -q # A1 产物一致性 + ABI 面检查（纯文件检查）
```

- 最终结果：`Ran 6 test suites: 92 tests passed, 0 failed, 0 skipped (92 total tests)`；fuzz 每个 1000 次（固定种子 `0x4172624578656356`），invariant 256 runs × depth 60（约 15,000 次调用/不变量，handler 0 revert）。

## 3. 场景结果

| # | 需求场景 | 结果 | 对应测试（文件） |
|---|---|---|---|
| 1 | 仅 owner 可调 executeArb / withdraw / setPaused / transferOwnership | PASS | `Access.t.sol`：`test_executeArb_onlyOwner`、`test_withdraw_onlyOwner`、`test_setPaused_onlyOwner`、`test_transferOwnership_onlyOwner`、`test_pendingOwner_cannotActBeforeAccept` |
| 2 | 两步所有权（F5）：暂存/接受/事件/零地址/重新暂存/不可重放/新旧 owner 权限切换/withdraw 转给新 owner | PASS | `Access.t.sol`：`test_twoStep_*`、`test_acceptOwnership_*`、`test_transferOwnership_zeroAddressRejected`、`_restageOverridesPending`、`test_withdraw_goesToNewOwnerAfterTransfer` |
| 3 | paused 时拒绝 executeArb（withdraw 仍可用，取消暂停后恢复） | PASS | `test_paused_blocksExecuteArb_butNotWithdraw` |
| 4 | withdraw 只发给 owner（ERC20/ETH/max/余额不足/USDT 无返回值/返回 false/owner 拒收 ETH/owner receive 里重入） | PASS | `Access.t.sol`：`test_withdraw_*` |
| 5 | maxBlockNumber 用 ArbSys（mock 注入）：等于边界通过、+1 回滚；与 `block.number` 无关；ArbSys 缺失即失败闭合 | PASS | `Flows.t.sol`：`test_maxBlockNumber_usesArbSys_boundaryAndExpiry`、`_ignoresSolidityBlockNumber`、`test_arbSysMissing_failsClosed` |
| 6 | deadline：等于边界通过、+1 回滚 EXPIRED；amountIn==0 回滚 | PASS | `test_deadline_boundaryAndExpiry`、`test_zeroAmountIn_reverts` |
| 7 | minProfit 不满足回滚且无任何余额变化（exec/Morpho/PM/两池/owner 全部快照比对）；边界：等于利润通过、+1 wei 回滚；溢出下限；亏损但自带存量可还款仍回滚 INSUFFICIENT_PROFIT；无存量时 INSUFFICIENT_QUOTE_FOR_REPAY | PASS | `Flows.t.sol`：`test_minProfit_*`、`test_unprofitable_*` |
| 8 | 闪电贷回调只接受 Morpho 且仅在 executeArb 过程中：非 Morpho→ONLY_MORPHO；Morpho 地址但不在途→UNEXPECTED_FLASHLOAN；第三方经 Morpho 定向调用→拒；成功后标志已清；Morpho 报错数额→AMOUNT_MISMATCH | PASS | `Callbacks.t.sol`：`test_morphoCallback_*` |
| 9 | V3 六个具名回调 + fallback：无在途 swap 时，来自 attacker/owner/Morpho/PM/伪池一律 UNEXPECTED_CALLBACK_POOL；在途 swap 中第三方（同伙合约）回调被拒 | PASS | `test_v3Callbacks_*`、`test_v3_accomplice_*` |
| 10 | **F1**：恶意池自报超额金额（含 amountIn±1、执行器全部 Q 余额、1e24、int256.max）、要求在错误一侧付款、另一侧 delta>0、零/负付款、token 对自报不同 → 全部回滚且池/执行器无余额变化 | PASS | `test_F1_*`；fuzz `testFuzz_V3_invalidClaims_alwaysRevert`（1000 次，偏向“差一点”的 claim） |
| 11 | **F1 追加**：一次 swap 内重复回调：不吞 revert→整笔回滚；吞掉 revert（try/catch）→池只收到 1×amountIn，第 2/3 次回调被拒；回调被吞/池根本不回调→V3_CALLBACK_NOT_CALLED | PASS | `test_F1b_*` |
| 12 | 六个回调名 + fallback 选择子对诚实池都能走通；fallback 短 calldata（<68B / <4B）→INVALID_CALLBACK_DATA | PASS | `test_v3_everyCallbackSelectorAndFallback_workForHonestPool`、`test_v3_fallbackShortCalldata_rejected` |
| 13 | 池在回调窗口内尝试 withdraw/executeArb/setPaused/transferOwnership/acceptOwnership：非 owner 全失败；owner 恰好是池时，重入 withdraw 与重入 executeArb 被 REENTRANT_CALL 挡住 | PASS | `test_poolCannotCallOwnerFunctionsDuringSwap`、`test_ownerIsPool_reentrantWithdrawAndExecuteArbBlockedByLock` |
| 14 | **F2**（V4 结算量断言）：deltaIn 为正/0→V4_DELTA_IN_NOT_NEGATIVE；deltaIn 差 ±1 wei/2×→V4_DELTA_IN_MISMATCH；deltaOut≤0→V4_DELTA_OUT_NOT_POSITIVE；int128.min 也回滚；currency0/currency1 两种方向；诚实 delta 对照通过；V4 回调仅 PM 且仅在 unlock 中 | PASS | `test_F2_*`、`test_v4Callback_*`；fuzz `testFuzz_F2_v4_succeedsOnlyOnExactInputDeltas`（成功 ⇒ deltaIn==-amountIn 且 deltaOut>0） |
| 15 | 任何路径都不能把合约余额转给非 owner | PASS | fuzz `testFuzz_nonOwnerCalls_neverMoveFunds`（随机 EOA/Morpho/PM × 16 个真实选择子 × 随机参数）；invariant `noNonOwnerEoaEverHoldsTokens`、`executorBalancesNeverDecrease` |
| 16 | fuzz：随机金额+随机（恶意）池行为下，合约各币种余额只增不减或整笔回滚 | PASS | `testFuzz_honestPools_*`、`testFuzz_maliciousPools_*`（20 个维度：claim 模式、回调次数、吞 revert、输出缩放、选择子、同伙回调、池内攻击 owner 函数、V2 偷输入/少付/费率与 leg 不符…；成功路径≈31%，其余按 IIA / AMOUNT_MISMATCH / NOT_CALLED / INSUFFICIENT_PROFIT 等多种原因回滚） |
| 17 | 有状态不变量：交织非 owner 随机调用 + owner 对随机(恶意)池 arb + 暂停/时间/ArbSys 块号变动；每步后：余额单调不减、Morpho 余额不变且无残留 allowance、非 owner EOA 零持仓、owner/pendingOwner/paused 不被非 owner 改变、`_locked`/`_inFlashLoan`/`_inV4Unlock`/`_expectedV3*`/`_expectedV3Paid` 无泄漏 | PASS | `Invariant.t.sol`（5 个 invariant） |
| 18 | 覆盖面：V3→V2、V3→V4、V4→V2（两种 currency 顺序）、direction=2、20 字节 V3 leg、token 序反转、ETH 计价（V3+V4 原生 ETH，双向）、USDT 式无返回值 token、各类畸形 leg 回滚 | PASS | `Flows.t.sol` |
| 18b | **F6**：leg 输出代币绑定（双恶意池窃取 base 回滚；leg1/leg2/V4 三种单点变体回滚；诚实路径仍成功；WETH 计价+V4 原生 ETH 输出仍被接受；fee-on-send base 币触发 BASE_BALANCE_DECREASED） | PASS | `Callbacks.t.sol`：`test_F6_*`（7 个） |
| 19 | 产物一致性（A1 绑定） | PASS | `Artifact.t.sol`（3）+ `tools/test_arb_executor_build.py`（4，pytest） |

**测试有效性自检（变异测试）**：把 `ArbExecutorV1.sol` 的单个安全检查删掉/改弱后重编，用同一套测试跑——21 个变异体（原 19 个 + F6 新增 2 个：去掉 `LEG_TOKEN_OUT_MISMATCH` 校验、去掉 `BASE_BALANCE_DECREASED` 校验）**全部被杀**（至少 2 个用例失败）：去掉 F1 追加的 `_expectedV3MaxPay = 0`、去掉 F2 三个 require、withdraw 去 onlyOwner / 去 nonReentrant / 改 tx.origin、`arbBlockNumber`→`block.number`、去最终利润下限、去 `_inFlashLoan` / `ONLY_MORPHO` / `ONLY_PM` / `_inV4Unlock` / 池地址校验 / `_expectedV3Paid` 校验 / otherDelta 校验、付款改 `<=`、acceptOwnership 去校验、executeArb 去 whenNotPaused / 去 deadline、approve 改成 max。（变异体仅在临时目录编译，产物已还原，`creation.hex` sha256 比对一致。）

## 4. 发现的问题（只报告，未改合约；合约修改需主脑批准）

**FINDING-1（中）——已修复（F6）：leg 的输出代币未与 `plan.tokenBase` 绑定，利润下限只校验 tokenQuote**
- 原问题：`_executeLeg` 的 V2/V3 分支用池自报的 token0/token1 作为输出币，`_adaptTokenOut` 只做 WETH/ETH 互转；两个攻击者池可把执行器持有的 tokenBase 余额卖掉而 `executeArb` 仍成功（原刻画测试复现：3e18 base 被全部卖给 pool2）。需 owner 签名含恶意池的 plan 且执行器持有 base 余额，非 owner 无法直接利用。
- 修复（主脑批准）：`_adaptTokenOut` 的 else 分支要求 `poolCurrencyOut == tokenExpected`（ETH↔WETH 适配不变），否则 `LEG_TOKEN_OUT_MISMATCH`；`executeArb` 末尾追加 `_balanceOf(tokenBase) >= baseBefore`，否则 `BASE_BALANCE_DECREASED`。
- 验证：原刻画测试改为 expectRevert（`test_F6_bothMaliciousPools_drainAttemptReverts`），另有 variantA/B/C、诚实对照、WETH 适配对照、base 递减用例；两个“去掉新校验”的变异体均被杀。

**观察项（信息级，无需修复即可上线，但建议知悉）**
1. `int256(amountIn)` / `-int256(amountIn)` 对 ≥2^255 的 amountIn 会回绕（V3 变成 exact-output，V4 变成 exact-input 的反号）。第 1 条腿受 Morpho 实际可借额约束、第 2 条腿 amountIn 为实测余额差，诚实代币下不可达；恶意代币的 `balanceOf` 理论上可构造，需 owner 把恶意代币放进 plan。未测（无法在不伪造恶意代币语义的前提下有意义地测）。
2. `withdraw` 在 paused 状态下仍可用（设计如此，测试已固化）；`setPaused/transferOwnership` 无 `nonReentrant`，当 owner 本身是合约（如池/多签合约）时可在回调窗口内被调用——这是 owner 受信假设，非非 owner 路径。
3. `executeArb` 的还款检查 `balanceOf(flashToken) >= assets` 使用**总余额**，因此执行器自带存量时，亏损腿也能先通过还款检查；最终 `INSUFFICIENT_PROFIT` 会整笔回滚（已测 `test_unprofitable_withSeededBalance_…`），无静默亏损。

## 5. 未覆盖项 / 局限

- 所有外部协议均为 mock，**不覆盖真实主网状态**：真实 Morpho Blue 的权限/手续费/回调细节、真实 Uniswap V3/V4（含真实 hook、`unlock` 嵌套、`CurrencyNotSettled` 的完整语义）、真实 V2 fork 差异、真实 WETH 实现、Arbitrum ArbSys 的 gas/行为差异均未验证（mock 的 V4 ledger 只做了与合约交互所需的最小语义）。NOTES 中的 60/60 历史重放仍是这方面的唯一真实证据。
- 手续费/重基/黑名单/暂停型 ERC-20（fee-on-transfer、rebasing、transfer 可被 owner 暂停）未建模；仅测了标准、USDT 式无返回值、返回 false 三种。
- Morpho 重复回调（恶意 Morpho 在同一次 flashLoan 内多次回调 executor）未测——Morpho 地址为受信常量，视为信任假设。
- 与 Gas 相关的行为（out-of-gas、深度调用栈、区块 gas 限制）、前置/抢跑/MEV、真实时间与块号漂移（ArbSys 与 timestamp 的相对关系）未覆盖。
- 未做形式化验证 / 符号执行；fuzz 与 invariant 是随机的有限样本（见上方运行次数）。
- 本套测试不是第三方审计的替代；它为“是否接受未经第三方审计的风险”提供的是：F1/F1追加/F2/F5/L2 块号这些已修漏洞的回归证据 + 单点变异均被检出 + 一条新发现（FINDING-1）。
