# S1 主网冒烟规格与用户授权模板

> **c2 验收附注（10/13 03:1xZ，部分接受，待一级审）**：已抽查——三个 blob SHA = ART HEAD；`MorphoLiquidator.sol:148`；`s1_config.live.json:41` gas_limit 1,000,000；`NotLiquidatable()` 选择器 = 0xddeb79ba（用 cast sig 算出）。
> **阻断**：`s1_gates.py:11` 的 `ORACLES = {"chainlink","morpho_official_adapter"}`，而一期 30 个已批市场全是 `morpho_chainlink_v2`（见 `REPORT-S0-REPLAY-R2.md` 的 c2 核实节）。走真实 sender 路径时，`check_opportunity` 会在发送前拒掉任何已批市场的仓位，所以冒烟要么跑不通，要么只能绕过闸门（那就不算测了真实路径）。发送端修复后（codex）sender / s1_gates 的 blob SHA 会变，本文 §三 和授权原文要重钉。
> 费用估算未计 Base 的 L1 数据费（每笔通常不到 $0.01），$0.10 上限仍有余量。

- 状态：待执行；执行器为 codex t2-c112（按协议真实交易代码仅由 codex 发送，c2 仅验收）。
- 目的：验证真实发送路径全链路（签名 → 广播 → 上链 → 回执 → 对账 / 日闸计账）在 Base 主网可用，**不追求成交**。
- 前置核对：用户执行前需核对 runtime codehash 与当前状态，严禁在未预验证前广播。

## 一、注定早退调用设计与预验证机制

1. **机制原理**：
   - 目标合约：`MorphoLiquidator.sol`（`0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF`，部署于块 52512453）。
   - 早退位置：`MorphoLiquidator.sol:148`：`if (debtAssets <= maxBorrow) revert NotLiquidatable();`。
   - 调用对象：选择一个当前处于完全健康状态（$debtAssets \le maxBorrow$）的真实仓位。合约在 `accrueInterest` 并读取真实借贷与抵押后，直接判定不满足清算条件并回滚，不会调用 UniV3/AeroV2 交换，不碰池子。
   - 早退 Gas：实测 gasUsed 为 74,914–105,925（均值约 94.4k，远低于 `EARLY_REVERT_GAS_CAP = 130,000`）。
2. **发送前 eth_call 强预验证**：
   - 在构造 calldata 后，广播前必须通过只读 RPC 执行 `eth_call` 模拟。
   - **硬门槛**：`eth_call` 必须返回 revert 且错误选择器必须精准等于 `0xddeb79ba`（`NotLiquidatable()`）。若返回成功（status 1）或任何其他错误，立即阻断，绝对禁止广播。

## 二、批次上限与费用预算测算

1. **发送参数上限**：
   - 发送笔数：$\le 3$ 笔；nonce 从 1 开始严格连续（owner 当前 nonce 1，部署占 nonce 0）。
   - `gasLimit`：1,000,000（`s1_config.live.json:41`，实际消耗预估 ~95k）。
   - `maxPriorityFeePerGas`（tip）：0.001 gwei（早退测试无需抢跑，取极小优先费）。
   - `maxFeePerGas`：$2 \times baseFee + tip$。假设 Base 当前 base fee 为 0.005–0.02 gwei，maxFeePerGas 设定 $\le 0.05$ gwei。
2. **费用估算（保守假设）**：
   - 假设 ETH 价格为 $2,550，Base base fee 0.01 gwei，L1 fee 忽略或约 $0.0001。
   - 单笔消耗：$95,000 \times 0.011 \times 10^{-9} \text{ ETH} \approx 1.045 \times 10^{-6} \text{ ETH} \approx \$0.0027$。
   - 3 笔合计花费：约 $\$0.0081 < \$0.10$（预算上限设定为 $\$0.10$）。

## 三、代码与配置 SHA 绑定（Git Blob SHA）

执行前必须核验下列核心组件 Git Blob SHA：
- `tools/base_liq/sender/sender.py`：`e343de46235fcc50d685c44f714419936e0d7d6d`
- `tools/base_liq/sender/s1_gates.py`：`ae8b72293b178e78732e226e9bb7edfdb44cfec4`
- `tools/base_liq/sender/s1_config.live.json`：`27c6445960d1b41a3b220af2f7a04b5502c46cdc`
- 合约地址：`0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF`（源码 SHA-256：`53123de8e511dd43a8e2feab66eb75e84876699738a415651c8f47f2ea02aaa4`）
- 链上核对步骤：执行 `eth_getCode`，比对 runtime bytecode 去除 CBOR metadata 与 immutable 掩码后 SHA-256 必须等于 `f27ad9ff1a5a546b954258434dd23aca48752744ed22665f852b12cc89cc0532`。

## 四、触发立即停机条件（Fail-Closed）

出现以下任一情况，立即停止后续尝试，严禁重试：
1. 任一笔意外成交（status = 1）。
2. gasUsed $\ge 130,000$（触碰或超过早退判定上限）。
3. 单笔或累计花费超过预算（单笔 > $0.03 或累计 > $0.10）。
4. 热钱包余额下降超过 $0.10（当前余额约 0.019989 ETH）。
5. 广播后等待回执超过 15 个 Base 区块仍未确认。
6. 回执状态不是 status=0，或回滚选择器不是 `0xddeb79ba`。
7. 每日对账脚本 `reconcile_daily.py` 报错或账目不平。

## 五、验收证据清单

1. 3 笔交易的 tx hash 及其链上回执链接。
2. 回执中 `status == 0`、`gasUsed`（要求在 70k–120k 区间）、实际扣除的 total fee。
3. 只读回放重放得到的 revert 选择器（确认为 `0xddeb79ba`）。
4. `fees.jsonl`、`attempts.jsonl`、`results.jsonl` 中正确计入早退。
5. `reconcile_daily.py` 运行输出 JSON，显示 `reconciled: true`，代币变动为 0。
6. 热钱包地址 `0xA66a5FF884Cd651145dd0297CF61D77024C38Fa3` 前后 ETH 余额差。

---

## 六、用户授权原文（用户可直接复制到 t2-c112 发送）

```text
同意在 Base 主网执行 S1 冒烟测试：执行器 codex t2-c112；目标合约 0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF，热钱包 0xA66a5FF884Cd651145dd0297CF61D77024C38Fa3；仅限对当前健康仓位发送注定在 NotLiquidatable 早退的清算调用，发送前 eth_call 必须严格 revert 0xddeb79ba；最多发送 3 笔，nonce 从 1 起连续；总 gas 花费上限 $0.10，余额下降超 $0.10 立即停机；绑定 sender blob e343de46、s1_gates blob ae8b7229、config blob 27c64459；若出现 status=1、gasUsed>=130k、回执超时或对账不符立即停机且不重试；仅此一轮有效。
```
